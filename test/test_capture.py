#!/usr/bin/env python3
"""The network capture: reading a capture file, the sidecar a session joins,
and what --trace shows of it."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest.mock
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from harness import FOLDS_CASE, LauncherTest, Result, prompts_at
from packets import (
    UNNAMED,
    answer,
    asked_for,
    client_hello,
    dns_failure,
    dns_message_of,
    dns_over,
    dns_query,
    dns_response,
    ipv4,
    ipv6,
    knock,
    lookups_under,
    pcap_file,
    read_parts,
    sample_capture,
    segment,
    taken_up,
    tcp,
    tcp_header,
    udp,
)

from claude_airlock import cli, errors, launcher, settings, state
from claude_airlock.action import Action
from claude_airlock.dashboard.host.maker_start import Maker
from claude_airlock.events import Event
from claude_airlock.recording import records, sidecar, started
from claude_airlock.recording.net import (
    address,
    egress_log,
    model_api,
    payloads,
    pcap,
)
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net import lookups as lookups_module
from claude_airlock.recording.net.pcap_file import (
    PCAP_READ_SIZE,
    Ended,
    PcapReader,
    ring_joined,
)
from claude_airlock.recording.proc import processes
from claude_airlock.recording.reader import NotThis
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.report import layout
from claude_airlock.report.records import net_events
from claude_airlock.report.records.predicates import part_of
from claude_airlock.report.records.recorded import Recorded
from claude_airlock.sandbox.ending import Ending
from claude_airlock.sandbox.mounts import home
from claude_airlock.sandbox.net import egress_proxy
from claude_airlock.sandbox.net.networks import Reach
from claude_airlock.sandbox.runtime import DOCKERS_OWN


def within(source: str, sent: tuple[int, int, int, bytes, int]) -> bytes:
    """A packet the session sends from an address of its own to that same
    address: by its protocol, port, flags of TCP, what it carries and its
    sequence number."""
    protocol, port, flags, payload, sequence = sent
    if protocol == 17:
        carried = udp(port)
    else:
        carried = segment((40000 + port, port), flags, sequence) + payload
    return (ipv6 if ":" in source else ipv4)(protocol, source, source, carried)


class CaptureFileTest:
    def read(self, data: bytes, most_packets: int | None = None):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, "capture.pcap")
            file.write_bytes(data)
            return pcap.read_capture(file, most_packets=most_packets)

    def test_a_capture_of_more_packets_than_allowed_is_given_up_on_early(self):
        # A session can fill every part of its capture, hundreds of
        # megabytes to read before a trace with little of its budget left
        # would let go of it: it stops a read of a file past the most
        packets = [
            (1000.0 + n / 1000, tcp("198.51.100.7", 443, sequence=n), True)
            for n in range(10_000)
        ]
        data = pcap_file(packets)
        assert len(data) > 8 * PCAP_READ_SIZE
        whole = self.read(data)
        with pytest.raises(pcap.TooManyPackets) as given_up:
            self.read(data, most_packets=10)
        assert 10 < given_up.value.packets < whole.packets / 4
        # As many as it is allowed, it is read whole
        assert self.read(data, most_packets=whole.packets).packets == whole.packets

    def test_connections_names_and_lookups_are_read(self):
        for link_type in (276, 113):
            found = self.read(sample_capture(1000.0, link_type))
            assert [(c.when, c.address, c.port) for c in found.connections] == [
                (1002.0, "198.51.100.7", 443),
                (1004.0, "10.0.0.7", 5432),
                (1005.0, "203.0.113.9", UNNAMED),
            ]
            assert found.names == {
                "198.51.100.7": "good.test",
                "203.0.113.9": "sni.test",
            }
            looked_up = payloads.Lookup(1001.0, "good.test", "A", ("198.51.100.7",), "")
            assert found.dns.lookups == [looked_up]
            assert found.packets == 11

    def test_an_answer_the_session_sent_out_names_nothing(self):
        forged = ipv4(
            17, "172.20.0.5", "192.0.2.1", dns_response("bank.test", "6.6.6.6")[20:]
        )
        found = self.read(
            pcap_file([(1.0, forged, True), (2.0, tcp("6.6.6.6", 443), True)])
        )
        assert found.names == {}
        assert [c.address for c in found.connections] == ["6.6.6.6"]

    def test_what_is_sent_after_the_other_side_closed_is_counted(self):
        there, port = "198.51.100.7", 443
        giga = 1 << 30
        sent = 5 * giga + 12345

        def number(count: int) -> int:
            """The sequence number after so many bytes from 1000."""
            return (1001 + count) % (1 << 32)

        packets = [
            (10.0, tcp(there, port, sequence=1000), True),
            (10.1, answer(there, port, sequence=5000, acknowledged=1001), False),
            # The server has nothing to say, and says so before the upload
            (10.2, answer(there, port, 0x11, sequence=5001, acknowledged=1001), False),
            # A packet of every gigabyte, as the capture takes them
            *(
                (
                    20.0 + at,
                    tcp(there, port, 0x10, b"x" * 1000, number(at * giga)),
                    True,
                )
                for at in range(1, 6)
            ),
            (90.0, tcp(there, port, 0x11, b"", number(sent), 5002), True),
        ]
        (upload,) = self.read(pcap_file(packets)).connections
        assert (upload.outcome, upload.seconds) == ("closed", 80.0)
        assert (upload.sent, upload.received) == (sent, 0)
        # As far as the first FIN told, while it is all there is
        (so_far,) = self.read(pcap_file(packets[:3])).connections
        assert (so_far.outcome, so_far.sent, so_far.received) == ("closed", 0, 0)
        # The acknowledgement of a FIN is no byte, and a reset ends it
        packets[-1] = (90.0, answer(there, port, 0x14, sequence=5002), False)
        (reset,) = self.read(pcap_file(packets)).connections
        assert (reset.sent, reset.received) == (5 * giga + 1000, 0)
        # The next connection from the same port is another
        again = [*packets[:3], (95.0, tcp(there, port, sequence=77), True)]
        first, following = self.read(pcap_file(again)).connections
        assert (first.sent, following.outcome) == (0, "")

    def test_the_filters_take_what_they_say(self):
        if not shutil.which("tcpdump"):
            pytest.skip("no tcpdump here")
        there, window = "198.51.100.7", 3 << 30
        direct = ipv4(17, "172.20.0.5", "9.9.9.9", udp(53))
        hello = client_hello("sni.test")
        # Outside the packet of every gigabyte
        unsampled = 1 << 16
        # The packet of every gigabyte of what goes from port 53 anywhere,
        # which a session can bind, and to it: in no part of its own
        from_53 = [
            ipv4(6, "172.20.0.5", there, segment((53, 443), 0x18, window) + b"x")
        ]
        from_53 += [
            sent(6, source, destination, segment(ports, 0x18, window) + b"\x00\x01x")
            for sent, source, destination in (
                (ipv4, "172.20.0.5", "9.9.9.9"),
                (ipv6, "2001:db8::5", "2001:db8::9"),
            )
            for ports in ((40053, 53), (53, 40053))
        ]
        packets = {
            "tcp": [
                tcp(there, 443),
                tcp(there, 443, 0x11),
                tcp("9.9.9.9", 53),
                tcp("9.9.9.9", 53, 0x11),
                *from_53,
                tcp(there, 443, 0x10, b"x" * 100, sequence=window + 65535),
                tcp(there, 443, 0x18, hello, unsampled),
                tcp(there, 80, 0x18, b"GET / HTTP/1.1\r\n\r\n", unsampled),
                # A hello whose header is sent on its own, and the rest
                tcp(there, 443, 0x18, hello[:5], unsampled),
                tcp(there, 443, 0x18, hello[5:], unsampled),
                *(
                    ipv6(
                        6,
                        "2001:db8::5",
                        "2001:db8::9",
                        segment((40443, 443), 0x18, unsampled) + sent,
                    )
                    for sent in (hello, hello[:5], hello[5:])
                ),
            ],
            "dns": [dns_query("a.test"), dns_response("a.test", there)],
            # What ends a connection to port 53 with its last bytes is
            # read with those before it, see Lookups
            "direct": [
                direct,
                tcp("9.9.9.9", 53, 0x18, b"\x00\x01x", unsampled),
                tcp("9.9.9.9", 53, 0x19, b"\x00\x01x", unsampled),
                tcp("9.9.9.9", 53, 0x04, b"\x00\x01x", unsampled),
            ],
            "flows": [ipv4(17, "172.20.0.5", there, udp(4433))],
            # What is sent to the model's API, outside what is sampled,
            # and the same to anywhere else
            "uploads": [
                tcp("160.79.104.10", 443, 0x10, b"x" * 100, sequence=window + 65536)
            ],
            "elsewhere": [tcp(there, 443, 0x10, b"x" * 100, sequence=window + 65536)],
            # A packet with nothing in it
            "": [tcp(there, 443, 0x10, b"", sequence=window)],
        }
        # What the session sends within itself, each term of each filter:
        # over loopback and from its own address to that, IPv4 and IPv6,
        # as it comes in on loopback and as it would be sent
        own = [
            within(source, packet)
            for source in ("127.0.0.1", "172.20.0.5", "::1", "2001:db8::5")
            for packet in (
                (6, 443, 0x02, b"", 0),
                (6, 443, 0x11, b"", 0),
                (6, UNNAMED, 0x14, b"", 0),
                (6, 443, 0x10, b"x" * 100, window + 65535),
                (6, 443, 0x18, hello, 0),
                (6, 443, 0x18, hello[:5], 0),
                (6, 80, 0x18, b"GET / HTTP/1.1\r\n\r\n", 0),
                (6, 53, 0x18, b"\x00\x01x", 0),
                (6, 53, 0x02, b"", 0),
                (6, 443, 0x18, b"y" * 100, 0x12005678),
                (17, 53, 0, b"", 0),
                (17, 4433, 0, b"", 0),
            )
        ]
        own.append(ipv4(6, "127.0.0.1", "127.0.0.53", tcp_header(443, 0x02)))
        # And of what comes in: all the model's API sends back, and from
        # anywhere else what is in the first 64 kB of every 16 MB
        model, sampled = "160.79.104.10", 0x12005678
        came_in = {
            "answers": [
                answer(model, 443, 0x18, window + 70000, payload=b"y" * 100),
                answer(model, 443, 0x18, sampled, payload=b"y" * 100),
            ],
            "downloads": [answer(there, 443, 0x18, sampled, payload=b"y" * 100)],
            # Outside the sample, and with nothing in it. And what the
            # session sends to its own address, which is as much as it
            # likes. What it sends anywhere else is in the parts above
            "": [
                answer(there, 443, 0x18, sampled + 65536, payload=b"y" * 100),
                answer(there, 443, 0x10, sampled),
                answer("172.20.0.5", 443, 0x18, sampled, payload=b"y" * 100),
            ],
        }
        # What is sent anywhere but to port 53 is in its part whatever else
        # has it: the packets of that part are read for when they went and
        # how long they were alone, and not as those of the others are
        carrying = packets["tcp"][4 + len(from_53) :] + packets["elsewhere"]
        every = [(packet, True) for some in packets.values() for packet in some]
        every += [(packet, False) for some in came_in.values() for packet in some]
        every += [(packet, sent) for packet in own for sent in (False, True)]
        frames = [(1.0 + at, *packet) for at, packet in enumerate(every)]
        packets.update({part: some for part, some in came_in.items() if part})
        with tempfile.TemporaryDirectory() as directory:
            whole = Path(directory, "all.pcap")
            whole.write_bytes(pcap_file(frames, link_type=113, asked=False))
            taken: dict[str, list[bytes]] = {}
            for part in capture_module.PARTS:
                kept = Path(directory, part.name)
                subprocess.run(
                    ["tcpdump", "-r", str(whole), "-w", str(kept), part.filter],
                    check=True,
                    capture_output=True,
                )
                taken[part.name] = [
                    frame[16:] for _, _, frame in PcapReader().feed(kept.read_bytes())
                ]
        # Each packet in the part that is to have it, and in no other. The
        # latest has of the TCP part what starts and ends a connection and
        # the packet of every gigabyte, not the hellos and requests
        assert taken.pop("elsewhere") == carrying
        assert taken.pop("latest") == packets["tcp"][: 5 + len(from_53)]
        del packets["elsewhere"]
        assert taken == {part: some for part, some in packets.items() if part}

    def test_what_goes_from_port_53_is_counted_as_from_any(self, tmp_path: Path):
        if not shutil.which("tcpdump"):
            pytest.skip("no tcpdump here")
        # 4 GB and 1000 bytes from the session's port 53, which it can
        # bind, to a port of HTTPS: each packet in the parts whose filters
        # take it, the stream's packet of each gigabyte among them
        there, giga, start = "203.0.113.9", 1 << 30, 1 << 20
        sent = 4 * giga + 1000

        def out(when: float, flags: int, at: int, payload: bytes = b"") -> tuple:
            header = segment((53, 443), flags, at % (1 << 32), 5001)
            return when, ipv4(6, "172.20.0.5", there, header + payload), True

        frames = [
            out(1.0, 0x02, start),
            (1.1, ipv4(6, there, "172.20.0.5", segment((443, 53), 0x12, 5000, start + 1)), False),
            *(out(2.0 + at, 0x18, start + 1 + at * 1000, b"x" * 1000) for at in range(9)),
            *(out(100.0 * at, 0x18, at * giga, b"y" * 1000) for at in range(1, 5)),
            out(900.0, 0x11, start + 1 + sent),
        ]  # fmt: skip
        whole, main = tmp_path / "all.pcap", tmp_path / "c.pcap"
        whole.write_bytes(pcap_file(frames, link_type=113, asked=False))
        for part in capture_module.PARTS:
            run_tcpdump(whole, main.with_name(main.name + part.suffix), part.filter)
        capture = capture_module.read_parts(main)
        (went,) = capture.connections
        assert (went.port, went.sent, went.uncounted) == (443, sent, (False, False))
        assert capture.part_packets == {"tcp": 7, "direct": 9}
        # A query to port 53 whose numbers go past a gigabyte: its packet
        # there is in the TCP part, and read before the one ahead of it,
        # which is said, not passed over
        query = dns_message_of(dns_query("crossed.test"))
        asked = struct.pack("!H", len(query)) + query
        frames = [
            (1.0 + at, tcp("9.9.9.9", 53, 0x18, piece, number, 1), True)
            for at, (piece, number) in enumerate(
                ((asked[:10], giga - 10), (asked[10:], giga))
            )
        ]
        whole.write_bytes(pcap_file(frames, link_type=113, asked=False))
        for part in capture_module.PARTS:
            run_tcpdump(whole, main.with_name(main.name + part.suffix), part.filter)
        capture = capture_module.read_parts(main)
        assert capture.part_packets == {"tcp": 1, "direct": 1}
        assert (capture.dns.lookups, capture.dns.cut) == ([], 2)

    def test_the_name_of_an_address_is_found_among_any_number_of_answers(self):
        capture = pcap.Capture()
        share = lookups_module._Share()
        count = 50_000
        for at in range(count):
            lookup = payloads.Lookup(
                float(at), f"n{at}.test", "A", ("198.51.100.7",), ""
            )
            capture.dns._keep(lookup, None, share)
        started = time.monotonic()
        for at in range(count):
            assert capture.name_of("198.51.100.7", at + 0.5) == f"n{at}.test"
        assert time.monotonic() - started < 10
        assert capture.name_of("198.51.100.7") == f"n{count - 1}.test"
        assert capture.name_of("198.51.100.7", -1.0) is None
        # One that comes out of its turn is put where its time is
        late = payloads.Lookup(9.7, "late.test", "A", ("198.51.100.7",), "")
        capture.dns._keep(late, None, share)
        assert capture.name_of("198.51.100.7", 9.8) == "late.test"
        assert capture.name_of("198.51.100.7", 9.6) == "n9.test"

    def test_a_connection_says_how_it_went(self):
        ok, shut, slow = "198.51.100.7", "198.51.100.8", "198.51.100.9"
        found = self.read(
            pcap_file(
                [
                    (10.0, tcp(ok, 443, sequence=1000), True),
                    (10.1, answer(ok, 443, sequence=5000, acknowledged=1001), False),
                    # 1500 bytes out by then, 20000 in, and 4 more with the FIN
                    (
                        12.0,
                        tcp(ok, 443, 0x11, b"last", sequence=2501, acknowledged=25001),
                        True,
                    ),
                    (12.1, answer(ok, 443, 0x11, sequence=25001), False),
                    (20.0, tcp(shut, 80), True),
                    (20.0, answer(shut, 80, flags=0x14), False),
                    (30.0, tcp(slow, 22), True),
                    (31.0, tcp(slow, 22), True),
                    (40.0, tcp(ok, 8080), True),
                    (40.1, answer(ok, 8080), False),
                ]
            )
        )
        closed, refused, unanswered, left = found.connections
        # Closed once both sides have said so
        assert (closed.outcome, closed.seconds) == ("closed", 2.1)
        assert (closed.sent, closed.received) == (1504, 20000)
        assert (refused.outcome, refused.failed) == ("refused", True)
        assert (unanswered.outcome, unanswered.failed) == ("no answer", True)
        assert (left.outcome, left.sent) == ("open", None)
        assert [(what, c.address) for _, what, c in found.endings] == [
            ("closed", ok),
            ("refused", shut),
            ("no answer", slow),
        ]

    def test_a_connection_that_is_reset_still_says_how_much_went(self):
        there = "198.51.100.7"
        found = self.read(
            pcap_file(
                [
                    (1.0, tcp(there, 443, sequence=1000), True),
                    (1.1, answer(there, 443, sequence=5000, acknowledged=1001), False),
                    # Reset by the session in place of a FIN, 1500 bytes out
                    # and 20000 in by then
                    (
                        2.0,
                        tcp(there, 443, 0x14, sequence=2501, acknowledged=25001),
                        True,
                    ),
                    (3.0, tcp(there, 80, sequence=10), True),
                    (3.1, answer(there, 80, sequence=70, acknowledged=11), False),
                    # Reset by the other end, which says what it sent alone
                    (4.0, answer(there, 80, 0x04, sequence=171), False),
                ]
            )
        )
        mine, theirs = found.connections
        assert (mine.outcome, mine.sent, mine.received) == ("closed", 1500, 20000)
        assert (theirs.sent, theirs.received) == (None, 100)

    def test_the_other_end_closing_first_says_as_much(self):
        there = "198.51.100.7"
        found = self.read(
            pcap_file(
                [
                    (1.0, tcp(there, 443, sequence=2**32 - 10), True),
                    (1.1, answer(there, 443, sequence=70), False),
                    (
                        3.0,
                        answer(there, 443, 0x11, sequence=171, acknowledged=41),
                        False,
                    ),
                ]
            )
        )
        (closed,) = found.connections
        # 100 in, and 50 out across the wrap of the sequence numbers
        assert (closed.sent, closed.received) == (50, 100)

    def test_a_plain_http_request_is_read(self):
        asked = b"GET /a?b=1 HTTP/1.1\r\nUser-Agent: x\r\nhOst: plain.test\r\n\r\n"
        found = self.read(
            pcap_file(
                [
                    (1.0, tcp("198.51.100.7", 80, 0x18, asked), True),
                    (
                        2.0,
                        tcp("198.51.100.7", 80, 0x18, b"GET nothing of the kind"),
                        True,
                    ),
                    (
                        3.0,
                        tcp("198.51.100.7", 80, 0x18, b"BREW /pot HTTP/1.1\r\n"),
                        True,
                    ),
                    # To the egress proxy, whose log has it
                    (
                        4.0,
                        tcp("172.20.0.2", 3128, 0x18, b"GET http://x/ HTTP/1.1\r\n"),
                        True,
                    ),
                ]
            )
        )
        (request,) = found.requests
        assert request.url == "http://plain.test/a?b=1"
        assert (request.method, request.address) == ("GET", "198.51.100.7")

    def test_no_more_plain_http_requests_are_kept_than_the_most(self):
        there = "198.51.100.7"
        long = b"/" + b"a" * 1900
        asked = b"GET " + long + b" HTTP/1.1\r\nHost: " + b"h" * 400 + b"\r\n\r\n"
        with unittest.mock.patch.object(pcap, "MOST_REQUESTS", 2):
            found = self.read(
                pcap_file(
                    [(1.0 + n, tcp(there, 80, 0x18, asked), True) for n in range(5)]
                )
            )
        assert [request.when for request in found.requests] == [1.0, 2.0]
        assert (found.unkept_requests, found.unkept_since) == (3, 3.0)
        (request, _) = found.requests
        assert request.target == long.decode()[: pcap.ASKED_LENGTH] + "..."
        assert request.host == "h" * pcap.ASKED_LENGTH
        assert found.marks().unkept_requests == 3
        *_, unkept = net_events.capture_events(found, verbose=False)
        assert unkept.when == 3.0
        assert unkept.details == [
            "http 3 more requests in the clear NOT KEPT, past the first 2"
        ]
        assert unkept.fields == {"protocol": "http", "unkept": 3}
        # Of a capture read as it grows, once, when the first is
        past = found.marks()._replace(unkept_requests=0)
        (again,) = net_events.capture_events(found, False, past)
        assert again.details == [
            "http more requests in the clear NOT KEPT, past the first 2"
        ]
        assert net_events.capture_events(found, False, found.marks()) == []

    def test_what_a_packet_carries_is_read_whatever_else_the_packet_is(self):
        there, fast = "198.51.100.7", "203.0.113.9"
        asked = b"POST /upload?x=1 HTTP/1.1\r\nHost: plain.test\r\n\r\n"
        found = self.read(
            pcap_file(
                [
                    (1.0, tcp(there, 80, sequence=1000), True),
                    (1.1, answer(there, 80, sequence=5000, acknowledged=1001), False),
                    # Sent whole with the end of its connection, as what is
                    # written and shut in one go is
                    (
                        1.2,
                        tcp(there, 80, 0x19, asked, sequence=1001, acknowledged=5001),
                        True,
                    ),
                    # And a hello with the start of one, opened fast
                    (2.0, tcp(fast, 443, 0x02, client_hello("fast.test")), True),
                ]
            )
        )
        (request,) = found.requests
        assert (request.method, request.url) == ("POST", "http://plain.test/upload?x=1")
        assert found.names == {fast: "fast.test"}
        closed, opened = found.connections
        assert (closed.outcome, closed.sent) == ("closed", len(asked))
        assert (opened.address, opened.outcome) == (fast, "")

    def test_a_lookup_says_what_was_asked_and_what_came_back(self):
        found = self.read(pcap_file([(1.0, dns_failure("nope.test", 28), False)]))
        assert found.dns.lookups == [
            payloads.Lookup(1.0, "nope.test", "AAAA", (), "no such name")
        ]
        assert found.names == {}

    def test_a_damaged_file_is_read_as_far_as_it_goes(self):
        whole = sample_capture(1000.0)
        cut = self.read(whole[:-30])
        assert len(cut.connections) == 3
        # Said, with how far it was read: not a capture with less in it
        (ended,) = cut.unread.values()
        assert ended == pcap.PartEnded(Ended.CUT, 10, 1006.0)
        assert self.read(b"not a capture at all, really").packets == 0
        assert self.read(b"not a capture at all, really").unread == {
            "tcp": pcap.PartEnded(Ended.NOT_PCAP, 0, None)
        }
        assert self.read(b"").unread["tcp"].ended == Ended.EMPTY
        assert self.read(whole).unread == {}

    def test_a_capture_with_a_hole_in_it_is_said_damaged_where_it_is(self):
        # As tcpdump leaves a file whose writes failed for a while, on a
        # full disk: a packet cut, those after it written on
        frames = [(1.0 + n, tcp("198.51.100.7", 1000 + n), True) for n in range(1000)]
        whole = pcap_file(frames)
        middle = len(whole) // 2
        for lost in (9, 4096):
            found = self.read(whole[:middle] + whole[middle + lost :])
            ended, packets, last = found.unread["tcp"]
            assert (ended, packets, last) == (Ended.DAMAGED, 500, 500.0)
            assert len(found.connections) == 499
            said = "\n".join(net_events.capture_summary(found, False))
            assert "its capture is DAMAGED, its part tcp after 500 packets" in said
            assert "what came later of it is missing" in said

    def test_a_reader_stops_at_what_tcpdump_does_not_write(self):
        good = pcap_file([(1.0, tcp("198.51.100.7", 443), True)])
        record = struct.Struct("<IIII")
        frame = good[24 + 16 :]
        for seconds, fraction, kept, length in (
            # Longer than the file keeps of a packet, longer than the
            # packet was, of no length, at a fraction of a second past one
            (2, 0, 262145, 262145),
            (2, 0, len(frame), len(frame) - 1),
            (2, 0, 0, 0),
            (2, 1_000_000, len(frame), len(frame)),
        ):
            reader = PcapReader()
            damaged = good + record.pack(seconds, fraction, kept, length) + frame
            assert len(list(reader.feed(damaged + good[24:]))) == 1
            assert (reader.ended, reader.frames, reader.last) == (
                Ended.DAMAGED,
                1,
                1.0,
            )
            # Nothing more is read once it is
            assert list(reader.feed(good[24:])) == []
        # Of a file that says it keeps less, a packet longer than that
        short = bytearray(good)
        short[16:20] = (len(frame) - 1).to_bytes(4, "little")
        reader = PcapReader()
        assert list(reader.feed(bytes(short))) == []
        assert reader.ended == Ended.DAMAGED
        # And a file read as it grows is cut until its packet is whole
        reader = PcapReader()
        assert list(reader.feed(good[:-3])) == []
        assert reader.ended == Ended.CUT
        assert len(list(reader.feed(good[-3:]))) == 1
        assert reader.ended == Ended.WHOLE

    def test_a_dns_name_that_points_at_itself_ends(self):
        loop = struct.pack("!HHHHHH", 7, 0x8180, 1, 0, 0, 0) + b"\xc0\x0c"
        with pytest.raises(NotThis):
            payloads.dns_message(0.0, loop)

    def test_the_names_of_the_answers_are_not_followed(self):
        # Each answer named by a pointer to a chain of a hundred more, in
        # the data of a record ahead of them: followed, each would take
        # as long to read as a hundred names
        question = b"\x01a\x04test\x00" + struct.pack("!HH", 1, 1)
        data_at = 12 + len(question) + 12
        chain, previous = b"", 12
        for _ in range(120):
            at = data_at + len(chain)
            chain += struct.pack("!H", 0xC000 | previous)
            previous = at
        holder = b"\xc0\x0c" + struct.pack("!HHIH", 16, 1, 60, len(chain)) + chain
        record = struct.pack("!HHHIH", 0xC000 | previous, 1, 1, 60, 4)
        record += socket.inet_aton("198.51.100.7")
        message = struct.pack("!HHHHHH", 7, 0x8180, 1, 45, 0, 0)
        message += question + holder + record * 44
        with unittest.mock.patch.object(
            payloads, "_dns_labels", wraps=payloads._dns_labels
        ) as named:
            found = payloads.dns_message(1.0, message).answered()
        assert found.addresses == ("198.51.100.7",) * 44
        # The question's alone
        assert named.call_count == 1


class ToldOfConnectionsTest:
    """What a capture tells of a connection besides where it went: who
    made it, what it asked a proxy for, whether its hello asks for the
    name it was reached by, and what is spoken on it."""

    THEM = "172.20.0.9"
    THERE = "198.51.100.7"
    PROXY = "172.20.0.2"

    def test_a_connection_made_to_the_session_is_read(self):
        them = self.THEM
        found = read_parts(
            [
                (10.0, knock(them, 8080, sequence=700), False),
                (10.0, taken_up(them, 8080, sequence=900, acknowledged=701), True),
                # 500 bytes from them by then, and 300 back
                (12.0, knock(them, 8080, 0x11, 1201, acknowledged=1201), False),
                (12.1, taken_up(them, 8080, 0x11, 1201, acknowledged=1202), True),
                # A port nothing waits on, which the session's kernel refuses
                (20.0, knock(them, 9000), False),
                (20.0, taken_up(them, 9000, 0x14), True),
                # And one never answered
                (30.0, knock(them, 9001, sequence=5), False),
                (31.0, knock(them, 9001, sequence=5), False),
                # From its own loopback, which nobody else reaches
                (40.0, knock("127.0.0.1", 8080), False),
            ]
        )
        assert found.connections == []
        taken, refused, unanswered = found.inbound
        assert (taken.address, taken.port, taken.source_port) == (them, 8080, 50000)
        assert (taken.outcome, taken.seconds) == ("closed", 2.1)
        assert (taken.sent, taken.received) == (300, 500)
        assert (refused.outcome, unanswered.outcome) == ("refused", "no answer")
        assert [what for _, what, _ in found.endings] == [
            "closed",
            "refused",
            "no answer",
        ]
        # What the session did on the network counts both ways
        assert found.carried() == (300, 500)

    def test_who_reached_the_session_is_a_line_of_its_own(self):
        them = self.THEM
        capture = read_parts(
            [
                (1.0, dns_response("other.test", them), False),
                (10.0, knock(them, 8080, sequence=700), False),
                (10.0, taken_up(them, 8080, sequence=900, acknowledged=701), True),
                (20.0, knock("172.20.0.77", 9000), False),
                (20.0, taken_up("172.20.0.77", 9000, 0x14), True),
            ]
        )
        opened, taken, refused = net_events.capture_events(capture, verbose=False)
        # Taken, it opened, and was still open as the capture ended
        made = "tcp IN from other.test (172.20.0.9) to its port 8080"
        assert opened.details == [f"{made}  opened"]
        assert (opened.when, part_of(opened)) == (10.0, "open")
        assert taken.details == [f"{made}  left open"]
        assert (taken.when, part_of(taken)) == (20.0, "left open")
        assert taken.fields["inbound"] is True
        assert (taken.fields["port"], taken.fields["peer_port"]) == (8080, 50000)
        # Nothing went wrong for the session when it took none, which is
        # one line: it never opened
        assert refused.details == ["tcp IN from 172.20.0.77 to its port 9000  refused"]
        assert not layout.went_wrong(refused)
        assert part_of(refused) is None
        said = net_events.capture_summary(capture, verbose=False)
        assert "  tcp IN from other.test (172.20.0.9) to its port 8080 x1" in said
        # The process that took it is the one that holds its socket
        record = processes.ProcessRecord()
        for line in (
            {"t": 9.0, "pid": 812, "ppid": 1, "exe": "/usr/bin/node", "argv": ["n"]},
            {"t": 10.0, "port": 8080, "to": them, "to_port": 50000, "pids": [812]},
        ):
            record.take(json.dumps(line))
        net_events.name_processes([opened, taken], record)
        assert opened.notes == taken.notes == ["by: [812] node"]

    def test_a_connection_never_answered_is_one_line_however_it_ended(self):
        # Given up on by the session, which ends it unanswered: it never
        # opened, its one line says how it went
        there = self.THERE
        capture = read_parts(
            [
                (2.0, tcp(there, 443, sequence=100), True),
                (23.0, tcp(there, 443, 0x04, sequence=101), True),
            ]
        )
        (given_up,) = capture.connections
        assert (given_up.outcome, given_up.answered) == ("closed", False)
        (event,) = net_events.capture_events(capture, verbose=False)
        assert "stage" not in event.fields
        assert "closed after 21.0s" in event.details[0]
        assert "opened" not in event.details[0]
        assert part_of(event) is None

    def connected(self, *sent: bytes, port: int = 443, to: str = "") -> list:
        """A connection to a port and what the session then sent on it,
        each thing after the last."""
        there = to or self.THERE
        packets = [
            (2.0, tcp(there, port, sequence=100), True),
            (2.0, answer(there, port, sequence=500, acknowledged=101), False),
        ]
        at = 101
        for number, payload in enumerate(sent):
            packet = tcp(there, port, 0x18, payload, sequence=at)
            packets.append((2.1 + number / 10, packet, True))
            at += len(payload)
        return packets

    def test_the_header_names_the_busiest_with_what_stands_out_first(self):
        # A few hundred kB of packets to distinct places would have it
        # thousands of lines long, what stands out after all of them
        many = net_events.MOST_HEADED + 70
        places = [f"198.51.{n // 250}.{n % 250 + 1}" for n in range(many)]
        packets = [(1.0, tcp(there, UNNAMED), True) for there in places]
        packets += [
            (1.5, ipv4(17, "172.20.0.5", there, udp(UNNAMED)), True)
            for there in places[: net_events.MOST_HEADED + 10]
        ]
        shut = "203.0.113.9"
        packets += [(2.0, tcp(shut, 443), True), (2.0, answer(shut, 443, 0x14), False)]
        lines = net_events.capture_summary(read_parts(packets), verbose=False)
        assert lines[0] == "  1 connections REFUSED or without an answer"
        listed = [line for line in lines if line.endswith(" x1")]
        assert len(listed) == net_events.MOST_HEADED
        assert "  and 71 more destinations connected to, each in the trace" in lines
        assert (
            "  and 10 more destinations sent to otherwise, each in the trace" in lines
        )
        assert len(lines) < 2 * net_events.MOST_HEADED + 10

    def test_a_count_that_does_not_tell_all_says_so_on_its_line(self):
        there, giga, space = self.THERE, 1 << 30, 1 << 32
        reset = (3.0, answer(there, 443, 0x04, 9999), False)
        after = [
            (10.0, tcp(there, 443, 0x18, b"x" * 100, giga, 501), True),
            (60.0, tcp(there, 443, 0x11, b"", (101 + 2 * giga) % space, 501), True),
        ]
        capture = read_parts([*self.connected(), reset, *after])
        opened, event = net_events.capture_events(capture, verbose=False)
        at = datetime.fromtimestamp(3.0)
        assert event.details[0].endswith(
            f"closed after 58.0s, 2.1 GB out, 9 kB in,"
            f" SENT ON after it was reset at {at:%H:%M:%S}"
        )
        assert event.fields["sent_after_reset"] == 10.0
        assert event.wrong
        # The line of it as it opened says none of that, the line of what
        # became of it does, as they are followed
        assert opened.details[0] == f"tcp/https {there}:443  opened"
        assert not opened.wrong
        assert "sent_after_reset" not in opened.fields
        followed = net_events.capture_events(capture, False, pcap.Marks())
        assert [one.details for one in followed] == [opened.details, event.details]
        lost = (60.0, tcp(there, 443, 0x11, b"", 101 + 3 * giga, 501), True)
        capture = read_parts([*self.connected(), lost])
        _, event = net_events.capture_events(capture, verbose=False)
        assert event.details[0].endswith(
            "closed after 58.0s, at least 0 B out, 0 B in, how much more NOT KNOWN"
        )
        assert event.fields["uncounted"] == ["out"]

    def test_what_a_connection_asked_a_proxy_for_is_read(self):
        asked = b"CONNECT good.test:443 HTTP/1.1\r\nHost: good.test:443\r\n\r\n"
        capture = read_parts(
            [
                (1.0, dns_response("claude-egress-proxy", self.PROXY), False),
                *self.connected(
                    asked,
                    client_hello("good.test"),
                    # Within the tunnel, what reads as another request
                    b"CONNECT evil.test:443 HTTP/1.1\r\n\r\n",
                    port=3128,
                    to=self.PROXY,
                ),
            ]
        )
        (tunnel,) = capture.connections
        assert (tunnel.asked, tunnel.speaks) == ("good.test:443", "http")
        assert capture.noticed == []
        opened, event = net_events.capture_events(capture, verbose=False)
        where = "tcp/proxy claude-egress-proxy (172.20.0.2):3128"
        assert opened.details == [f"{where}  asked for good.test:443  opened"]
        assert event.details == [f"{where}  asked for good.test:443  left open"]
        assert opened.fields["asked"] == event.fields["asked"] == "good.test:443"

    def test_a_hello_for_another_name_than_the_proxy_was_asked_for_is_noted(self):
        asked = b"CONNECT good.test:443 HTTP/1.1\r\n\r\n"
        capture = read_parts(
            self.connected(asked, client_hello("evil.test"), port=3128, to=self.PROXY)
        )
        ((when, what, tunnel),) = capture.noticed
        assert what == "its hello asks for evil.test, it was reached as good.test"
        assert (when, tunnel.asked) == (2.2, "good.test:443")
        _, _, flagged = net_events.capture_events(capture, verbose=False)
        assert flagged.details == [f"tcp/proxy 172.20.0.2:3128  FLAGGED: {what}"]
        assert layout.went_wrong(flagged)
        assert flagged.fields["opened"] == 2.0
        # Not when what was asked of the proxy was not seen: the name of
        # the proxy is no name a hello would ask for
        unseen = read_parts(
            [
                (1.0, dns_response("claude-egress-proxy", self.PROXY), False),
                *self.connected(client_hello("good.test"), port=3128, to=self.PROXY),
            ]
        )
        assert unseen.noticed == []
        # Nor a hello for the name the proxy was asked for with the dot a
        # name can end with, which a hello leaves out
        dotted = b"CONNECT Good.test.:443 HTTP/1.1\r\n\r\n"
        sent = self.connected(
            dotted, client_hello("good.test"), port=3128, to=self.PROXY
        )
        assert read_parts(sent).noticed == []

    def test_a_hello_is_held_against_the_name_its_address_was_looked_up_under(self):
        looked_up = (1.0, dns_response("good.test", self.THERE), False)
        for hello, noted in (
            (client_hello("good.test"), []),
            (client_hello("GOOD.test"), []),
            (
                client_hello("other.test"),
                ["its hello asks for other.test, it was reached as good.test"],
            ),
            (
                client_hello(""),
                ["its hello names no server, it was reached as good.test"],
            ),
            # Cut before its end, it may name its server past the cut
            (
                client_hello("", ("h2", "http/1.1"))[:-4],
                ["its hello could not be read, it was reached as good.test"],
            ),
        ):
            capture = read_parts([looked_up, *self.connected(hello)])
            assert [what for _, what, _ in capture.noticed] == noted
        # An address that was not looked up has no name to hold it
        # against, the hello is all that names it
        bare = read_parts(self.connected(client_hello("other.test")))
        assert bare.noticed == []
        assert bare.names == {self.THERE: "other.test"}
        # Under any of the names the address was given
        both = read_parts(
            [
                looked_up,
                (1.5, dns_response("cdn.test", self.THERE), False),
                *self.connected(client_hello("good.test")),
            ]
        )
        assert both.noticed == []
        # A name that was only looked up after the hello is not one
        late = read_parts(
            [
                looked_up,
                *self.connected(client_hello("other.test")),
                (9.0, dns_response("other.test", self.THERE), False),
            ]
        )
        assert len(late.noticed) == 1

    def test_the_lookups_of_another_part_are_known_when_a_hello_is_held_up(self):
        # The lookups are in a part of their own, read after the hellos
        answered = dns_response("good.test", self.THERE)
        capture = read_parts(
            self.connected(client_hello("other.test")),
            dns=[(1.0, asked_for(answered), False), (1.0, answered, False)],
        )
        assert [what for _, what, _ in capture.noticed] == [
            "its hello asks for other.test, it was reached as good.test"
        ]

    def test_a_hello_without_a_name_is_noted_on_the_port_of_https_alone(self):
        looked_up = (1.0, dns_response("db.test", self.THERE), False)
        capture = read_parts([looked_up, *self.connected(client_hello(""), port=5432)])
        assert capture.noticed == []

    @staticmethod
    def in_records(hello: bytes, at: int) -> bytes:
        """A hello of one record of TLS in two, the first with so many
        bytes of what it holds."""
        body = hello[5:]
        return b"".join(
            b"\x16\x03\x01" + struct.pack("!H", len(part)) + part
            for part in (body[:at], body[at:])
        )

    def test_a_hello_is_read_however_it_is_cut(self):
        looked_up = (1.0, dns_response("cdn.test", self.THERE), False)
        hello = client_hello("other.test")
        noted = ["its hello asks for other.test, it was reached as cdn.test"]
        # In two records, which a server joins: read as one, the header
        # of the second would be taken for bytes of the hello
        for at in (1, 4, 40, len(hello) - 10):
            records = self.in_records(hello, at)
            assert payloads.tls_hello(records) == payloads.Hello(
                "other.test", (), whole=True
            )
            capture = read_parts([looked_up, *self.connected(records)])
            assert [what for _, what, _ in capture.noticed] == noted, at
        # Behind as many empty records as its sender likes, each read once
        empty = b"\x16\x03\x01\x00\x00"
        assert payloads.tls_hello(empty * 2000 + hello) == payloads.Hello(
            "other.test", (), whole=True
        )
        # The header of its record sent on its own, then the rest: the
        # capture takes both, and they are read together
        capture = read_parts([looked_up, *self.connected(hello[:5], hello[5:])])
        assert [what for _, what, _ in capture.noticed] == noted
        # Sent a few bytes at a time: the capture has its start in the
        # part of all that is sent alone, and nothing of its name
        pieces = [hello[at : at + 7] for at in range(0, len(hello), 7)]
        sent = self.connected(*pieces)
        capture = read_parts([looked_up, *sent[:2]], elsewhere=sent[2:])
        (connection,) = capture.connections
        assert (connection.speaks, connection.hello) == ("tls", None)
        assert [what for _, what, _ in capture.noticed] == [
            "its hello could not be read, it was reached as cdn.test"
        ]
        # Cut by the capture before its name
        cut = tcp(self.THERE, 443, 0x18, hello, sequence=101)
        kept = pcap.parse_packet(2.1, 276, pcap_file([(2.1, cut, True)])[40:])
        capture = pcap.Capture()
        for packet in (*self.connected(), looked_up):
            frames = PcapReader().feed(pcap_file([packet]))
            pcap.take_frames(capture, frames)
        capture.add(kept._replace(payload=kept.payload[:60]))
        capture.look_at_hellos(over=True)
        assert [what for _, what, _ in capture.noticed] == [
            "its hello could not be read, it was reached as cdn.test"
        ]
        # Not where nothing is said of a hello: an address that was not
        # looked up, lookups that may be missing, another port than that
        # of HTTPS
        assert read_parts(sent[:2], elsewhere=sent[2:]).noticed == []
        missing = read_parts([looked_up, *sent[:2]], False, elsewhere=sent[2:])
        assert missing.noticed == []
        elsewhere = self.connected(*pieces, port=UNNAMED)
        capture = read_parts([looked_up, *elsewhere[:2]], elsewhere=elsewhere[2:])
        assert capture.noticed == []

    def test_a_hello_sent_once_the_capture_stopped_is_not_flagged_unread(self):
        # Its start in the part of all that is sent alone, as above, the
        # part that has hellos whole having stopped at its packet limit
        # first: the header says the hellos after then are missing
        looked_up = (1.0, dns_response("cdn.test", self.THERE), False)
        hello = client_hello("other.test")
        sent = self.connected(*(hello[at : at + 7] for at in range(0, len(hello), 7)))
        with unittest.mock.patch.object(pcap, "PACKET_LIMIT", 3):
            capture = read_parts([looked_up, *sent[:2]], elsewhere=sent[2:])
            assert capture.known_until(pcap.FIRST_PART) == 2.0
        assert capture.noticed == []
        # Flagged where the part has all there was
        capture = read_parts([looked_up, *sent[:2]], elsewhere=sent[2:])
        assert [what for _, what, _ in capture.noticed] == [
            "its hello could not be read, it was reached as cdn.test"
        ]

    def test_what_stands_out_past_what_is_kept_is_counted_and_said(self):
        plain = b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"
        sent = [
            packet
            for n in range(5)
            for packet in self.connected(plain, to=f"198.51.100.{n + 1}")
        ]
        with unittest.mock.patch.object(pcap, "MOST_NOTICED", 2):
            capture = read_parts(sent)
        assert len(capture.noticed) == 2
        assert (capture.unnoticed, capture.unnoticed_since) == (3, 2.1)
        lines = net_events.capture_summary(capture, verbose=False)
        assert "  2 connections FLAGGED, see --failed" in lines
        assert "  3 more connections FLAGGED NOT KEPT, past the first 2" in lines
        (said,) = [
            event
            for event in net_events.capture_events(capture, verbose=False)
            if "NOT KEPT" in event.details[0]
        ]
        assert said.details == [
            "tcp 3 more connections FLAGGED NOT KEPT, past the first 2"
        ]
        assert (said.when, said.fields["unkept"]) == (2.1, 3)
        assert layout.went_wrong(said)
        # Followed, once, by when the first stood out
        followed = net_events.capture_events(capture, False, pcap.Marks())
        assert [e.details[0] for e in followed if "NOT KEPT" in e.details[0]] == [
            "tcp more connections FLAGGED NOT KEPT, past the first 2"
        ]
        assert not [
            event
            for event in net_events.capture_events(capture, False, capture.marks())
            if "NOT KEPT" in event.details[0]
        ]

    def test_a_hello_longer_than_the_capture_keeps_is_said_not_flagged(self):
        # As a browser's: keys of more than a kilobyte ahead of its name,
        # begun in a packet as long as a link carries. The rest goes on
        # mid-key, which the part of what starts a connection does not take
        looked_up = (1.0, dns_response("cdn.test", self.THERE), False)
        hello = client_hello("other.test", shared=1600)
        sent = self.connected(hello[:1448], hello[1448:])
        capture = read_parts([looked_up, *sent[:3]], elsewhere=sent[3:])
        assert capture.noticed == []
        (connection,) = capture.connections
        assert connection.hello_unread == "cdn.test"
        for event in net_events.capture_events(capture, verbose=False):
            assert "its hello is longer than the capture keeps" in event.details[0]
            assert not layout.went_wrong(event)
            assert event.fields["hello_unread"] is True
        # One of a few bytes at a time is flagged, however long it is
        pieces = [hello[:5], *(hello[at : at + 7] for at in range(5, len(hello), 7))]
        sent = self.connected(*pieces)
        capture = read_parts([looked_up, *sent[:3]], elsewhere=sent[3:])
        assert [what for _, what, _ in capture.noticed] == [
            "its hello could not be read, it was reached as cdn.test"
        ]
        assert capture.connections[0].hello_unread == ""

    def test_a_hello_is_waited_for_while_a_capture_grows(self):
        # The part of all that is sent is read after that of what starts
        # a connection, and can have a packet the other does not yet
        looked_up = (1.0, dns_response("cdn.test", self.THERE), False)
        hello = tcp(self.THERE, 443, 0x18, client_hello("cdn.test"), sequence=101)
        capture = pcap.Capture()

        def take(packets: list, part: str) -> None:
            frames = PcapReader().feed(pcap_file(packets, asked=part == "tcp"))
            pcap.take_frames(capture, frames, part)

        take([looked_up, *self.connected()], "tcp")
        take([(2.1, hello, True)], "elsewhere")
        capture.look_at_hellos()
        take([(2.1, hello, True)], "tcp")
        capture.look_at_hellos()
        assert capture.connections[0].hello.name == "cdn.test"
        assert capture.noticed == []

    def test_a_hello_through_a_tunnel_is_read_however_it_is_cut(self):
        asked = b"CONNECT cdn.test:443 HTTP/1.1\r\nHost: cdn.test:443\r\n\r\n"
        hello = client_hello("other.test")
        pieces = [hello[at : at + 7] for at in range(0, len(hello), 7)]
        tunnel = self.connected(asked, *pieces, port=3128, to=self.PROXY)
        # The request in the part of what starts a connection, the hello
        # in that of all that is sent alone
        capture = read_parts(tunnel[:3], elsewhere=tunnel[3:])
        assert [what for _, what, _ in capture.noticed] == [
            "its hello could not be read, it was reached as cdn.test"
        ]
        records = self.in_records(hello, 40)
        capture = read_parts(self.connected(asked, records, port=3128, to=self.PROXY))
        assert [what for _, what, _ in capture.noticed] == [
            "its hello asks for other.test, it was reached as cdn.test"
        ]
        # Not of one the proxy refused, through which nothing went
        assert read_parts(tunnel[:3]).noticed == []
        # Nor of one to an address or to another port, where a hello has
        # no name to give
        for target in (b"203.0.113.7:443", b"cdn.test:22"):
            request = b"CONNECT " + target + b" HTTP/1.1\r\n\r\n"
            sent = self.connected(request, *pieces, port=3128, to=self.PROXY)
            assert read_parts(sent[:3], elsewhere=sent[3:]).noticed == [], target

    def test_what_a_proxy_was_asked_for_is_read_however_it_is_cut(self):
        asked = b"CONNECT good.test:443 HTTP/1.1\r\nHost: good.test:443\r\n\r\n"
        hello = client_hello("evil.test")
        for cuts in ([8], [3, 8, 20], [len(asked) - 3]):
            starts = [0, *cuts]
            pieces = [asked[a:b] for a, b in zip(starts, [*cuts, None], strict=True)]
            sent = self.connected(*pieces, hello, port=3128, to=self.PROXY)
            # The first piece and the hello in the part of what starts a
            # connection, every piece in that of all that is sent
            capture = read_parts([*sent[:3], sent[-1]], elsewhere=sent[2:])
            (tunnel,) = capture.connections
            assert tunnel.asked == "good.test:443", cuts
            assert [what for _, what, _ in capture.noticed] == [
                "its hello asks for evil.test, it was reached as good.test"
            ], cuts
        # A target longer than is read, or one whose rest never came
        long = b"CONNECT " + b"a" * 2000 + b".test:443 HTTP/1.1\r\n\r\n"
        for sent in ((long[:900], long[900:1800], long[1800:]), (b"CONNECT ",)):
            capture = read_parts(self.connected(*sent, port=3128, to=self.PROXY))
            (tunnel,) = capture.connections
            assert tunnel.asked == ""
            assert [what for _, what, _ in capture.noticed] == [
                "what it asked the proxy for could not be read"
            ]
        # Not of a request that asks the proxy for a page
        plain = b"GET http://good.test/ HTTP/1.1\r\nHost: good.test\r\n\r\n"
        capture = read_parts(self.connected(plain, port=3128, to=self.PROXY))
        assert capture.noticed == []

    def test_what_the_session_sent_is_counted_by_its_own_packets(self):
        there = self.THERE
        sent = [
            (
                3.0 + at / 100,
                tcp(there, 443, 0x18, b"x" * 1000, sequence=101 + at * 1000),
                True,
            )
            for at in range(5)
        ]
        # Of a connection whose answer the capture does not have
        unanswered = [
            (2.0, tcp(there, 443, sequence=100), True),
            (9.0, tcp(there, 443, 0x11, b"", 5101), True),
        ]
        (went,) = read_parts(unanswered, elsewhere=sent).connections
        assert (went.sent, went.received) == (5000, None)
        # A server the session runs says it got some 2 GB more than it was
        # sent: not taken, the capture has all the session sent
        lying = answer(there, 443, 0x11, 501, 101 + (1 << 31) - 10)
        ended = [*self.connected(), (4.0, lying, False)]
        (went,) = read_parts(ended, elsewhere=sent).connections
        assert (went.sent, went.received) == (5000, 0)
        # What the start itself carries (TCP Fast Open) counts in
        banner = b"SSH-2.0-OpenSSH_9.6\r\n"
        fast = [
            (2.0, tcp(there, 22, 0x02, banner, sequence=100), True),
            (2.0, answer(there, 22, sequence=500, acknowledged=122), False),
        ]
        (went,) = read_parts(fast, elsewhere=fast[:1]).connections
        assert went.so_far == (len(banner), None)

    def test_what_a_hello_offers_to_speak_is_read(self):
        hello = payloads.tls_hello(client_hello("sni.test", ("h2", "http/1.1")))
        assert hello == payloads.Hello("sni.test", ("h2", "http/1.1"), whole=True)
        assert payloads.tls_hello(client_hello("")) == payloads.Hello("", (), True)
        assert payloads.tls_hello(b"GET / HTTP/1.1") is None
        assert payloads.tls_hello(client_hello("sni.test")[:30]) is None
        capture = read_parts(self.connected(client_hello("a.test", ("h2",))))
        for event in net_events.capture_events(capture, verbose=False):
            assert (event.fields["hello"], event.fields["offered"]) == (
                "a.test",
                ["h2"],
            )
            assert event.fields["speaks"] == "tls"

    def test_what_the_first_bytes_of_a_connection_speak_is_told(self):
        for sent, speaks in (
            (client_hello("a.test"), "tls"),
            (b"SSH-2.0-OpenSSH_9.6\r\n", "ssh"),
            (b"GET / HTTP/1.1\r\n", "http"),
            (b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n", "http"),
            (b"\x00\x00\x00\x08\x04\xd2\x16\x2f and more", "other"),
            # Something else that begins as a record of TLS does
            (b"\x16\x03\x01\x00\x05\x02 and more", "other"),
            # Too few bytes to tell
            (b"GET", ""),
            (b"\x16\x03", ""),
        ):
            assert payloads.spoken(sent) == speaks

    def test_a_port_that_speaks_something_else_than_its_use_is_noted(self):
        banner = b"SSH-2.0-OpenSSH_9.6\r\n"
        for port, sent, noted in (
            (443, banner, ["speaks SSH, not TLS"]),
            (443, b"here is what I found: " * 3, ["does not speak TLS"]),
            (80, banner, ["speaks SSH, not HTTP"]),
            (22, client_hello("a.test"), ["speaks TLS, not SSH"]),
            (22, banner, []),
            (80, b"GET / HTTP/1.1\r\n\r\n", []),
            # A port without a use that is beyond doubt
            (UNNAMED, banner, []),
        ):
            # What a connection sends first is in the part of what is
            # sent, by its headers and the bytes after them
            opened = self.connected(port=port)
            first = (2.1, tcp(self.THERE, port, 0x18, sent, sequence=101), True)
            capture = read_parts(opened, elsewhere=[first])
            assert [what for _, what, _ in capture.noticed] == noted, port
        # Only the first bytes are looked at, whatever comes later
        later = (2.1, tcp(self.THERE, 443, 0x18, banner, sequence=4000), True)
        capture = read_parts(self.connected(), elsewhere=[later])
        assert (capture.noticed, capture.connections[0].speaks) == ([], "")

    def test_what_is_spoken_is_said_where_the_port_does_not(self):
        port = UNNAMED
        capture = read_parts(self.connected(client_hello("a.test"), port=port))
        opened, event = net_events.capture_events(capture, verbose=False)
        where = f"tcp a.test (198.51.100.7):{port}  speaks TLS"
        assert opened.details == [f"{where}  opened"]
        assert event.details[0].startswith(f"{where}  left open")
        # Not where the port says it
        usual = read_parts(self.connected(client_hello("a.test")))
        for event in net_events.capture_events(usual, verbose=False):
            assert "speaks" not in event.details[0]

    def test_a_connection_left_open_says_how_much_it_carried_at_least(self):
        there = self.THERE
        sent = [
            (
                3.0 + at / 100,
                tcp(there, 443, 0x18, b"x" * 1000, sequence=101 + at * 1000),
                True,
            )
            for at in range(5)
        ]
        came = [
            (4.0, answer(there, 443, 0x18, 501 + (1 << 24), 5101, b"y" * 400), False)
        ]
        capture = read_parts(self.connected(), elsewhere=sent, downloads=came)
        (left,) = capture.connections
        assert left.so_far == (5000, (1 << 24) + 400)
        opened, event, _ = net_events.capture_events(capture, verbose=False)
        said = "tcp/https 198.51.100.7:443  left open, at least 5 kB out, 17 MB in"
        assert event.details == [f"{said}, 1 uploads"]
        # As it opened it had carried nothing, nor sent anything
        assert opened.details == ["tcp/https 198.51.100.7:443  opened"]
        assert "bytes_out" not in opened.fields
        assert "uploads" not in opened.fields
        assert capture.carried() == (5000, (1 << 24) + 400)
        # What ended it says how much it carried, the packets before do not
        ended = [
            *self.connected(),
            (9.0, tcp(there, 443, 0x11, b"", 6101, 901), True),
            (9.1, answer(there, 443, 0x11, 901, 6102), False),
        ]
        closed = read_parts(ended, elsewhere=sent)
        assert closed.carried() == (6000, 400)

    def test_what_is_sent_once_a_connection_is_taken_to_have_ended_counts(self):
        # A reset from the other end that the session's kernel did not take,
        # not at the number it waits for: the session sends on
        there = self.THERE
        reset = [*self.connected(), (3.0, answer(there, 443, 0x04, 9999), False)]
        sent = [
            (
                5.0 + at / 100,
                tcp(there, 443, 0x18, b"x" * 1000, sequence=101 + at * 1000),
                True,
            )
            for at in range(5)
        ]
        (went,) = read_parts(reset, elsewhere=sent).connections
        assert (went.outcome, went.sent) == ("closed", 5000)
        # Which is noted, by when it was reset and when it was seen to send
        # on after that
        assert (went.reset, went.sent_after_reset) == (3.0, 5.0)
        # Not of what left in the moment after the reset came in, which
        # the session's stack had put on its way
        racing = [(3.5, *sent[0][1:]), *sent[1:]]
        (went,) = read_parts(reset, elsewhere=racing).connections
        assert (went.sent, went.sent_after_reset) == (5000, pytest.approx(5.01))
        # And one the other end half ended, with any number of others half
        # ended after it: no reset, nothing noted
        others = [
            packet
            for at in range(3)
            for packet in (
                *self.connected(to=f"198.51.100.{10 + at}"),
                (3.1, answer(f"198.51.100.{10 + at}", 443, 0x11, 500), False),
            )
        ]
        closed = [
            *self.connected(),
            (3.0, answer(there, 443, 0x11, 500), False),
            *others,
        ]
        went, *_ = read_parts(closed, elsewhere=sent).connections
        assert (went.sent, went.reset, went.sent_after_reset) == (5000, None, None)
        # Not what comes after the session's own end
        ended = [*self.connected(), (3.0, tcp(there, 443, 0x11, b"", 101), True)]
        (went,) = read_parts(ended, elsewhere=sent).connections
        assert (went.sent, went.sent_after_reset) == (0, None)

    def test_what_the_tcp_part_has_after_a_connection_ended_counts(self):
        # The other end resets the connection, not at the number the
        # session's kernel waits for, or ends its side, and the session
        # sends 5 GB on: of what it sends, that part has the first packets
        # alone, it stopped at its limit. The packet of every gigabyte, and
        # the end of the connection, are in the part of what starts and
        # ends connections, and tell how much it was
        there, giga, space = self.THERE, 1 << 30, 1 << 32
        sent = 5 * giga
        first = [
            (4.0 + at / 100, tcp(there, 443, 0x18, b"x" * 88, 101 + at * 88), True)
            for at in range(5)
        ]
        after = [
            *(
                (
                    10.0 * at,
                    tcp(there, 443, 0x18, b"x" * 100, at * giga % space, 501),
                    True,
                )
                for at in range(1, 6)
            ),
            (60.0, tcp(there, 443, 0x11, b"", (101 + sent) % space, 501), True),
        ]
        for ending, reset in (
            (answer(there, 443, 0x04, 9999), 3.0),
            (answer(there, 443, 0x11, 501, 101), None),
        ):
            packets = [*self.connected(), (3.0, ending, False), *after]
            (went,) = read_parts(packets, elsewhere=first).connections
            # Ended by the session's FIN, the last
            assert (went.outcome, went.seconds, went.sent) == ("closed", 58.0, sent)
            assert went.uncounted == (False, False)
            assert (went.reset, went.sent_after_reset) == (
                reset,
                None if reset is None else 10.0,
            )
        # Of any number of other connections half ended in between
        others = [
            packet
            for at in range(50)
            for packet in (
                (3.1, tcp(there, 1000 + at, sequence=7), True),
                (3.1, answer(there, 1000 + at, sequence=9, acknowledged=8), False),
                (3.1, answer(there, 1000 + at, 0x11, 10, 8), False),
            )
        ]
        half = (3.0, answer(there, 443, 0x11, 501, 101), False)
        packets = [*self.connected(), half, *others, *after]
        went = read_parts(packets, elsewhere=first).connections[0]
        assert (went.seconds, went.sent) == (58.0, sent)
        # And a reset in place of an answer, which its kernel did not take
        # either: the answer comes after it, and the upload
        refused = [
            (2.0, tcp(there, 443, sequence=100), True),
            (2.0, answer(there, 443, 0x04), False),
            (2.1, answer(there, 443, sequence=500, acknowledged=101), False),
            *after,
        ]
        (went,) = read_parts(refused).connections
        assert (went.outcome, went.sent) == ("refused", sent)
        assert (went.reset, went.sent_after_reset) == (2.0, 10.0)

    def test_a_step_that_cannot_be_told_leaves_the_count_not_known(self):
        # Two numbers of what the session sent seen two gigabytes or more
        # apart: the packets of every gigabyte between them were lost, as
        # where a part stopped or the kernel dropped them, and how many
        # times four gigabytes went with them is not known. The count is
        # the least it carried, and said to be no more than that
        there, giga, space = self.THERE, 1 << 30, 1 << 32
        step = (10.0, tcp(there, 443, 0x18, b"x" * 100, 101 + 2 * giga + 5, 501), True)
        (went,) = read_parts([*self.connected(), step]).connections
        assert (went.so_far, went.uncounted) == ((0, 0), (True, False))
        # Its end three gigabytes on, which no packet sent again is
        end = (60.0, tcp(there, 443, 0x11, b"", 101 + 3 * giga, 501), True)
        (went,) = read_parts([*self.connected(), end]).connections
        assert (went.sent, went.uncounted) == (0, (True, False))
        # Not a packet sent again, behind by what can be in flight
        again = [
            *self.connected(b"x" * 1000, b"y" * 1000),
            (3.0, tcp(there, 443, 0x18, b"x" * 1000, 101, 501), True),
        ]
        (went,) = read_parts(again).connections
        assert (went.so_far[0], went.uncounted) == (2000, (False, False))
        # Nor steps of a gigabyte, as the capture takes them
        steady = [
            *self.connected(),
            *(
                (
                    10.0 * at,
                    tcp(there, 443, 0x18, b"x" * 100, at * giga % space, 501),
                    True,
                )
                for at in range(1, 6)
            ),
        ]
        (went,) = read_parts(steady).connections
        assert (went.so_far[0], went.uncounted) == (5 * giga - 1, (False, False))

    def test_the_first_bytes_are_those_of_the_start_or_of_several_packets(self):
        # Carried by the start itself (TCP Fast Open), or a byte at a time:
        # what is spoken is told by them all the same
        there, banner = self.THERE, b"SSH-2.0-OpenSSH_9.6\r\n"
        fast = [
            (2.0, tcp(there, 443, 0x02, banner, sequence=100), True),
            (2.0, answer(there, 443, sequence=500, acknowledged=122), False),
        ]
        capture = read_parts(fast)
        assert [what for _, what, _ in capture.noticed] == ["speaks SSH, not TLS"]
        pieces = [banner[:1], banner[1:5], banner[5:]]
        capture = read_parts(self.connected(*pieces))
        assert [what for _, what, _ in capture.noticed] == ["speaks SSH, not TLS"]
        short = [b"h", b"ere is what I found: " * 3]
        capture = read_parts(self.connected(*short))
        assert [what for _, what, _ in capture.noticed] == ["does not speak TLS"]
        # In their turn alone: one that skips ahead is no first byte
        skipped = [
            *self.connected(b"h"),
            (2.5, tcp(there, 443, 0x18, banner, 120), True),
        ]
        capture = read_parts(skipped)
        assert capture.noticed == []

    def test_what_was_sent_early_is_not_read_as_gigabytes_further_on(self):
        # The parts are read one after the other, each from its start: a
        # packet of the first minute comes after those of every gigabyte
        there, giga = self.THERE, 1 << 30
        sampled = [
            (
                20.0 + at,
                answer(there, 443, 0x10, 501 + at * giga, 601, b"y" * 1000),
                False,
            )
            for at in range(1, 4)
        ]
        early = tcp(there, 443, 0x18, b"x" * 500, sequence=101, acknowledged=501)
        capture = read_parts(
            [*self.connected(), *sampled], elsewhere=[(3.0, early, True)]
        )
        (left,) = capture.connections
        assert left.so_far == (500, 3 * giga + 1000)
        assert capture.carried() == (500, 3 * giga + 1000)

    def test_a_hello_is_held_against_nothing_when_lookups_may_be_missing(self):
        # An address many sites share is looked up under one name, then
        # another: with the second lookup lost, a hello for it would
        # read as one for a name the address never had
        packets = [
            (1.0, dns_response("files.test", self.THERE), False),
            *self.connected(client_hello("pypi.test")),
        ]
        assert len(read_parts(packets).noticed) == 1
        # The recorder of the capture ended early, or lost packets
        assert read_parts(packets, whole=False).noticed == []
        # Or the part that has the lookups ran into its limit
        answered = dns_response("files.test", self.THERE)
        looked_up = [(1.0, asked_for(answered), False), (1.0, answered, False)]
        with unittest.mock.patch.object(capture_module, "PACKET_LIMIT", 2):
            cut = read_parts(packets[1:], dns=looked_up)
        assert (cut.lookups_whole, cut.noticed) == (False, [])
        assert cut.names == {self.THERE: "files.test"}

    def test_a_hello_is_held_against_the_lookups_that_were_all_read_by_then(self):
        packets = [
            (1.0, dns_response("files.test", self.THERE), False),
            *self.connected(client_hello("pypi.test")),
        ]

        def cut_at(when: float) -> tuple[float, bytes, bool]:
            # Sent to a server of the session's own over TCP, longer than
            # the capture keeps of a packet
            sent = bytearray(dns_over("172.20.0.5", "9.9.9.9", b"q" * 20, (40053, 53)))
            sent[2:4] = struct.pack("!H", 2000)
            return when, bytes(sent), True

        # What could not be read after the hello says nothing of it
        later = read_parts(packets, direct=[cut_at(5.0)])
        assert later.dns.cut == 1
        assert len(later.noticed) == 1
        # What could not be read before it may have named the address
        earlier = read_parts(packets, direct=[cut_at(0.5)])
        assert earlier.dns.cut == 1
        assert earlier.noticed == []

    def test_lookups_elsewhere_do_not_use_up_those_of_the_resolver(self):
        def message(when: float, payload: bytes, sent: bool) -> pcap.Packet:
            ends = ("172.20.0.5", "127.0.0.11")
            ports = (40000, 53)
            if not sent:
                ends, ports = ends[::-1], ports[::-1]
            return pcap.Packet(when, sent, 17, *ends, *ports, 0, payload, length=1)

        dns = lookups_module.Lookups()
        query = dns_message_of(dns_query("good.test"))
        response = dns_message_of(dns_response("good.test", self.THERE))
        most = 2 * lookups_module.LEAST_CHARGED
        with unittest.mock.patch.object(lookups_module, "MOST_DNS_BYTES", most):
            # Messages of a header alone to a server of the session's own,
            # over TCP, more than are read: as the parts are read in turn,
            # while a session is followed, ahead of what the resolver said
            flood = (b"\0\x0c" + bytes(12)) * 20
            dns.add(
                pcap.Packet(
                    1.0, True, 6, "172.20.0.5", "9.9.9.9", 40053, 53,
                    pcap.TcpFlag.ACK, flood, 1, 0, len(flood),
                )
            )  # fmt: skip
            dns.add(message(2.0, query, True))
            dns.add(message(2.1, response, False))
        assert dns.unread == 1
        assert [lookup.name for lookup in dns.lookups] == ["good.test"]
        assert dns.whole_by(0.5)
        assert not dns.whole_by(1.0)

    def test_whether_an_address_had_a_name_is_told_without_going_through_them(self):
        looked_up = lookups_module.LookedUp()
        for at in range(50_000):
            looked_up.add(float(at), f"N{at}.Test.")
        started = time.monotonic()
        for at in range(50_000):
            assert looked_up.had(f"n{at}.test", at + 0.5)
        assert time.monotonic() - started < 5
        assert not looked_up.had("n7.test", 6.5)
        assert not looked_up.had("other.test", 1e9)

    def test_what_is_sent_before_its_connection_is_read_is_looked_at_again(self):
        # As a capture grows, the part that has what is sent is read a
        # moment after the one that has what starts a connection
        banner = tcp(self.THERE, 443, 0x18, b"SSH-2.0-OpenSSH_9.6\r\n", sequence=101)
        capture = pcap.Capture()

        def take(packets: list, part: str) -> None:
            frames = PcapReader().feed(pcap_file(packets, asked=False))
            pcap.take_frames(capture, frames, part)

        take([(2.1, banner, True)], "elsewhere")
        capture.look_at_hellos()
        assert capture.noticed == []
        take(self.connected(), "tcp")
        capture.look_at_hellos()
        assert [what for _, what, _ in capture.noticed] == ["speaks SSH, not TLS"]
        assert capture.connections[0].so_far == (21, 0)
        # No more of it is kept for that than a little, nor for long
        for port in range(1000, 1000 + 2 * pcap.MOST_UNPLACED):
            take([(3.0, tcp(self.THERE, port, 0x18, b"x" * 20, 1), True)], "elsewhere")
        assert len(capture._unplaced) == pcap.MOST_UNPLACED
        for _ in range(pcap.LATE_TRIES + 1):
            capture.look_at_hellos()
        assert capture._unplaced == []

    def test_what_the_session_sends_to_who_connected_to_it_is_counted(self):
        them = self.THEM
        sent = [
            (
                11.0 + at / 100,
                taken_up(them, 8080, 0x18, 901 + at * 1000, 701, b"x" * 1000),
                True,
            )
            for at in range(5)
        ]
        capture = read_parts(
            [
                (10.0, knock(them, 8080, sequence=700), False),
                (10.0, taken_up(them, 8080, sequence=900, acknowledged=701), True),
            ],
            elsewhere=sent,
        )
        (taken,) = capture.inbound
        assert taken.so_far == (5000, 0)
        assert capture.carried() == (5000, 0)
        _, event = net_events.capture_events(capture, verbose=False)
        made = "tcp IN from 172.20.0.9 to its port 8080"
        assert event.details == [f"{made}  left open, at least 5 kB out, 1 uploads"]
        # What is spoken is told of the connections the session makes
        assert (taken.speaks, capture.noticed) == ("", [])


def run_tcpdump(source: Path, target: Path, part_filter: str, *options: str) -> None:
    """Have tcpdump write what a filter takes of a capture file, as the
    sidecar does of what it sees, with those options."""
    subprocess.run(
        ["tcpdump", "-r", str(source), "-w", str(target), *options, part_filter],
        check=True,
        capture_output=True,
    )


class LatestPartTest:
    """What starts and ends connections, kept as the first of it up to a
    limit and as the latest of it in a ring."""

    @staticmethod
    def connected(capture: pcap.Capture) -> list[str]:
        return [found.address for found in capture.connections]

    def test_the_latest_is_taken_past_what_the_first_has(self):
        made = [(float(n), tcp(f"192.0.2.{n}", 443), True) for n in range(1, 10)]
        # The first stopped after five, the latest went round its ring
        # once: what both have is taken once, not as a SYN sent again
        found = read_parts(made[:5], latest=made[3:])
        assert self.connected(found) == [f"192.0.2.{n}" for n in range(1, 10)]
        assert not any(connection.retried for connection in found.connections)
        assert found.gap is None
        assert found.part_packets == {"tcp": 5, "latest": 4}
        # Of one whose first part did not stop, the latest has nothing more
        whole = read_parts(made, latest=made[6:])
        assert self.connected(whole) == self.connected(found)
        assert "latest" not in whole.part_packets

    def test_what_neither_part_kept_is_a_gap_said_with_its_span(self):
        made = [(float(n), tcp(f"192.0.2.{n}", 443), True) for n in range(1, 10)]
        found = read_parts(made[:5], latest=made[7:])
        assert self.connected(found) == [
            *(f"192.0.2.{n}" for n in (1, 2, 3, 4, 5, 8, 9))
        ]
        assert found.gap == (5.0, 8.0)
        said = "\n".join(net_events.capture_summary(found, False))
        since, until = (datetime.fromtimestamp(at) for at in (5.0, 8.0))
        assert (
            f"its capture has a GAP from {since:%H:%M:%S} to {until:%H:%M:%S}" in said
        )

    def test_packets_of_the_moment_the_first_stopped_are_told_apart(self):
        # Two connections made in the same instant, the first part
        # stopped after the first of them
        made = [(1.0, tcp("192.0.2.1", 443), True), (5.0, tcp("192.0.2.5", 443), True)]
        same = [(5.0, tcp("192.0.2.6", 443), True), (6.0, tcp("192.0.2.7", 443), True)]
        found = read_parts(made, latest=[made[1], *same])
        assert self.connected(found) == [
            "192.0.2.1",
            *(f"192.0.2.{n}" for n in (5, 6, 7)),
        ]
        assert found.gap is None

    def test_the_files_of_a_ring_are_one_capture_in_the_order_written(self):
        files = [
            pcap_file([(float(n), tcp(f"192.0.2.{n}", 443), True)]) for n in (1, 2, 3)
        ]
        # The one written last was made a moment ago, with nothing in it yet
        newest = files[0][:24]
        joined = ring_joined([newest, files[2], files[1], b""])
        reader = PcapReader()
        assert [when for when, _, _ in reader.feed(joined)] == [2.0, 3.0]
        assert reader.ended == Ended.WHOLE
        assert ring_joined([]) == b""
        # One that is not of the same kind is kept as it is, and read as
        # damaged where it begins
        other = bytearray(pcap_file([(2.5, tcp("192.0.2.9", 443), True)]))
        other[20:24] = (113).to_bytes(4, "little")
        reader = PcapReader()
        assert (
            len(list(reader.feed(ring_joined([files[2], bytes(other), files[1]])))) == 1
        )
        assert (reader.ended, reader.last) == (Ended.DAMAGED, 2.0)

    def test_a_flood_early_or_late_leaves_the_other_connections_recorded(
        self, tmp_path: Path
    ):
        if not shutil.which("tcpdump"):
            pytest.skip("no tcpdump here")
        early, late = tcp("192.0.2.1", 443), tcp("192.0.2.2", 443)
        # Connects to a closed port somewhere, one after the other, some
        # three files of the ring and more
        flood = [
            (
                2.0 + n / 1e5,
                ipv4(
                    6, "172.20.0.5", "203.0.113.9", segment((n % 60000 + 1024, 9), 0x02)
                ),
                True,
            )
            for n in range(45_000)
        ]
        for name, made in (
            ("early", [*flood, (3.0, late, True)]),
            ("late", [(1.0, early, True), *flood]),
        ):
            source = tmp_path / f"{name}.pcap"
            source.write_bytes(pcap_file(made, asked=False))
            main = tmp_path / f"{name}.c.pcap"
            # The first part with a limit of its own, the latest as the
            # sidecar keeps it, of files of 1 MB
            run_tcpdump(source, main, capture_module.TCP_FILTER, "-c", "1000")
            ring = tmp_path / f"{name}.ring.pcap"
            run_tcpdump(
                source, ring, capture_module.LATEST_FILTER, "-C", "1", "-W", "3"
            )
            files = sorted(tmp_path.glob(f"{name}.ring.pcap[0-9]"))
            assert len(files) == 3
            latest = main.with_name(main.name + ".latest")
            latest.write_bytes(ring_joined(file.read_bytes() for file in files))
            found = capture_module.read_parts(main)
            addresses = set(self.connected(found))
            assert addresses == {
                "192.0.2.2" if name == "early" else "192.0.2.1",
                "203.0.113.9",
            }
            # Said where the flood was, what came between the first and the
            # latest is not known
            assert found.gap is not None
            assert 2.0 < found.gap[0] < found.gap[1] < 2.45

    def test_what_the_session_sends_within_itself_uses_up_nothing(self, tmp_path: Path):
        if not shutil.which("tcpdump"):
            pytest.skip("no tcpdump here")
        # Connects to a closed port of its own address and of loopback,
        # answered by the kernel's reset, as many as a part takes
        flood = []
        for n in range(2000):
            for own in ("172.20.0.5", "127.0.0.1"):
                ports = (n + 1024, 9)
                flood.append((1.0, ipv4(6, own, own, segment(ports, 0x02)), False))
                flood.append(
                    (1.0, ipv4(6, own, own, segment(ports[::-1], 0x14)), False)
                )
        source = tmp_path / "all.pcap"
        made = [*flood, (2.0, tcp("192.0.2.2", 443), True)]
        source.write_bytes(pcap_file(made, asked=False))
        main = tmp_path / "c.pcap"
        run_tcpdump(source, main, capture_module.TCP_FILTER, "-c", "1000")
        assert self.connected(capture_module.read_parts(main)) == ["192.0.2.2"]


class DnsTrustTest:
    """What is taken for a name of an address: only what the resolver said
    of what the session asked it."""

    def read(self, packets: list[tuple[float, bytes, bool]], asked: bool = True):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, "capture.pcap")
            file.write_bytes(pcap_file(packets, asked=asked))
            return pcap.read_capture(file)

    def test_an_answer_from_somewhere_else_on_loopback_names_nothing(
        self, subtests: pytest.Subtests
    ):
        for source in ("127.0.0.1", "127.0.0.2"):
            forged = ipv4(
                17, source, "127.0.0.1", dns_response("a.test", "6.6.6.6")[20:]
            )
            for sent in (True, False):
                with subtests.test(source=source, sent=sent):
                    found = self.read(
                        [
                            (0.5, dns_query("a.test"), True),
                            (1.0, forged, sent),
                            (2.0, tcp("6.6.6.6", 443), True),
                        ],
                        asked=False,
                    )
                    assert found.names == {}
                    assert found.dns.lookups[0].error == "no answer"

    def test_no_more_lookups_are_kept_than_a_capture_may_have(self):
        packets = []
        for number in range(5):
            name = f"n{number}.test"
            packets += [
                (number + 0.1, dns_query(name), True),
                (number + 0.2, dns_response(name, "6.6.6.6"), False),
            ]
        with unittest.mock.patch.object(lookups_module, "MOST_LOOKUPS", 2):
            found = self.read(packets, asked=False)
        assert [lookup.name for lookup in found.dns.lookups] == ["n0.test", "n1.test"]
        # The messages past them are counted, and said
        assert found.dns.unread == 6
        said = net_events.capture_summary(found, False)
        assert (
            "  dns 6 more messages NOT READ, past the 2 lookups that are kept" in said
        )
        # Nor more addresses than so many in all, whatever the lookups
        with unittest.mock.patch.object(lookups_module, "MOST_ADDRESSES", 3):
            found = self.read(packets, asked=False)
        assert [lookup.name for lookup in found.dns.lookups] == [
            "n0.test",
            "n1.test",
            "n2.test",
        ]
        assert found.dns.unread == 2

    def test_no_more_messages_are_read_than_a_capture_may_have(self):
        def over(payload: bytes, sent: bool = True) -> bytes:
            ports, ends = (40053, 53), ("172.20.0.5", "9.9.9.9")
            if not sent:
                ports, ends = ports[::-1], ends[::-1]
            header = segment(ports, 0x18)
            return ipv4(6, *ends, header + payload)

        query = dns_message_of(dns_query("after.test"))
        response = dns_message_of(dns_response("after.test", "198.51.100.7"))
        # A hundred messages of no length at all ahead of a query: a
        # resolver passes them over and answers the query
        none = b"\0" * 200
        packets = [
            (1.0, over(none + struct.pack("!H", len(query)) + query), True),
            (1.1, over(struct.pack("!H", len(response)) + response, sent=False), False),
        ]
        found = self.read(packets, asked=False)
        assert found.name_of("198.51.100.7") == "after.test"
        assert found.dns.unread == 0

        def packet(frame: bytes) -> pcap.Packet:
            return pcap.parse_packet(1.0, 276, pcap_file([(1.0, frame, True)])[40:])

        # Past as many bytes as are read, what is left of a packet is
        # counted as one message that was not, and no longer looked into
        headers = (b"\0\x0c" + bytes(12)) * 10
        # Each charged at the least there is, see LEAST_CHARGED
        most = 50 * lookups_module.LEAST_CHARGED
        with unittest.mock.patch.object(lookups_module, "MOST_DNS_BYTES", most):
            found = self.read(packets, asked=False)
            assert found.dns.unread == 0
            charged = max(len(query), lookups_module.LEAST_CHARGED)
            with unittest.mock.patch.object(
                lookups_module, "MOST_DNS_BYTES", charged - 1
            ):
                found = self.read(packets, asked=False)
            assert (found.dns.lookups, found.dns.unread) == ([], 2)
            capture = pcap.Capture()
            with unittest.mock.patch.object(
                lookups_module, "dns_message", wraps=payloads.dns_message
            ) as read:
                for _ in range(300):
                    capture.add(packet(over(headers)))
        assert read.call_count == 50
        assert capture.dns.unread == 295
        said = net_events.capture_summary(capture, False)
        assert (
            "  dns 295 more messages NOT READ, past the 0 lookups that are kept" in said
        )

    def test_messages_shorter_than_a_header_use_up_nothing(self):
        # Hundreds of messages of no length in each packet to the resolver
        # over TCP, then a lookup: they are no messages, and are not read
        nothing = segment((40000, 53), 0x18) + b"\0" * 980
        flood = ipv4(6, "127.0.0.1", "127.0.0.11", nothing)
        packets = [(1.0 + at / 1000, flood, False) for at in range(1000)]
        packets.append((3.0, dns_response("after.test", "198.51.100.7"), False))
        with unittest.mock.patch.object(
            lookups_module, "dns_message", wraps=payloads.dns_message
        ) as read:
            found = self.read(packets)
        assert read.call_count == 2
        assert found.name_of("198.51.100.7") == "after.test"
        assert (found.dns.unread, found.dns.cut) == (0, 0)
        assert found.dns.whole_by(3.0)
        # And what is read is counted by its bytes, not by its number, each
        # at the least LEAST_CHARGED
        assert found.dns._shares[True].read == sum(
            max(len(dns_message_of(sent)), lookups_module.LEAST_CHARGED)
            for sent in (asked_for(packets[-1][1]), packets[-1][1])
        )

    def test_the_addresses_of_an_answer_are_read_once_it_is_one_that_was_asked(self):
        response = dns_response("a.test", "6.6.6.6")
        unread = payloads.dns_message(1.0, dns_message_of(response))
        assert (unread.lookup.name, unread.lookup.addresses) == ("a.test", ())
        assert unread.answered().addresses == ("6.6.6.6",)
        answered = payloads.DnsMessage.answered
        with (
            unittest.mock.patch.object(
                lookups_module, "dns_message", wraps=payloads.dns_message
            ) as read,
            unittest.mock.patch.object(
                payloads.DnsMessage, "answered", autospec=True, side_effect=answered
            ) as addresses,
        ):
            # A session can send any number of answers nobody asked for
            self.read([(1.0, response, False)], asked=False)
            assert (read.call_count, addresses.call_count) == (1, 0)
            read.reset_mock()
            # And one that was asked is read once, its addresses after
            found = self.read([(1.0, response, False)])
            assert (read.call_count, addresses.call_count) == (2, 1)
        assert found.name_of("6.6.6.6") == "a.test"

    def test_an_answer_nobody_asked_for_names_nothing(self):
        found = self.read(
            [(1.0, dns_response("a.test", "6.6.6.6"), False)], asked=False
        )
        assert found.names == {}
        assert found.dns.lookups == []
        # Nor one for another name, or with another id
        for query in (dns_query("b.test"), dns_query("a.test", ident=9)):
            found = self.read(
                [(0.5, query, True), (1.0, dns_response("a.test", "6.6.6.6"), False)],
                asked=False,
            )
            assert found.names == {}

    def test_what_is_looked_up_later_does_not_rename_what_was_reached(self):
        found = self.read(
            [
                (1.0, dns_response("good.test", "198.51.100.7"), False),
                (2.0, tcp("198.51.100.7", 443), True),
                (3.0, dns_response("github.com", "198.51.100.7"), False),
            ]
        )
        address = "198.51.100.7"
        assert found.name_of(address, 0.5) is None
        assert found.name_of(address, 2.0) == "good.test"
        assert found.name_of(address, 3.5) == "github.com"
        assert found.name_of(address) == "github.com"
        # What the hello says is only for what has no answer before it
        assert (
            self.read(
                [
                    (1.0, tcp("203.0.113.9", 443, 24, client_hello("sni.test")), True),
                    (2.0, dns_response("later.test", "203.0.113.9"), False),
                ]
            ).name_of("203.0.113.9", 1.0)
            == "sni.test"
        )

    def test_a_query_that_was_never_answered_is_a_lookup_without_one(self):
        found = self.read([(1.0, dns_query("lost.test", 28), True)], asked=False)
        (lookup,) = found.dns.lookups
        assert (
            lookup.when,
            lookup.name,
            lookup.kind,
            lookup.addresses,
            lookup.error,
        ) == (1.0, "lost.test", "AAAA", (), "no answer")

    def test_a_query_is_given_up_on_as_the_capture_goes_on(self):
        capture = pcap.Capture()
        pcap.take_frames(
            capture,
            PcapReader().feed(
                pcap_file([(1.0, dns_query("slow.test"), True)], asked=False)
            ),
        )
        assert capture.dns.lookups == []
        later = pcap_file([(20.0, dns_query("other.test"), True)], asked=False)
        pcap.take_frames(capture, PcapReader().feed(later))
        assert [lookup.name for lookup in capture.dns.lookups] == ["slow.test"]
        # The answer when it does come is still the answer
        late = pcap_file(
            [(21.0, dns_response("slow.test", "198.51.100.7"), False)], asked=False
        )
        pcap.take_frames(capture, PcapReader().feed(late))
        assert capture.name_of("198.51.100.7", 22.0) == "slow.test"

    def test_an_answer_cut_short_by_the_capture_keeps_what_came_before(self):
        name = "big.test"
        labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
        question = labels + b"\x00" + struct.pack("!HH", 1, 1)
        addresses = [f"198.51.100.{n}" for n in range(1, 6)]
        records = b"".join(
            b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(a)
            for a in addresses
        )
        message = struct.pack("!HHHHHH", 7, 0x8180, 1, 5, 0, 0) + question + records
        # Cut in the middle of the fourth record
        cut = message[: len(message) - 16 - 5]
        datagram = struct.pack("!HHHH", 41234, 50000, 8 + len(cut), 0) + cut
        found = self.read([(1.0, ipv4(17, "127.0.0.11", "127.0.0.1", datagram), False)])
        (lookup,) = found.dns.lookups
        assert lookup.addresses == tuple(addresses[:3])
        assert found.name_of(addresses[0]) == name

    def test_dns_over_tcp_is_read(self):
        query = dns_message_of(dns_query("tcp.test"))
        response = dns_message_of(dns_response("tcp.test", "198.51.100.7"))
        packets = [
            (1.0, dns_over("127.0.0.1", "127.0.0.11", query, (40000, 53)), True),
            (1.1, dns_over("127.0.0.11", "127.0.0.1", response, (53, 40000)), False),
        ]
        found = self.read(packets, asked=False)
        assert found.name_of("198.51.100.7") == "tcp.test"
        assert [lookup.name for lookup in found.dns.lookups] == ["tcp.test"]
        # The same from somewhere that is not a resolver, by no port of one
        elsewhere = [
            (1.0, dns_over("127.0.0.1", "127.0.0.1", query, (40000, 5353)), True),
            (1.1, dns_over("127.0.0.1", "127.0.0.1", response, (5353, 40000)), True),
        ]
        assert self.read(elsewhere, asked=False).dns.lookups == []

    def test_dns_over_tcp_is_read_however_it_is_cut_into_packets(self):
        def over(
            payload: bytes, ports: tuple[int, int], at: str, to: str, sequence: int = 0
        ) -> bytes:
            header = segment(ports, 0x18, sequence)
            return ipv4(6, at, to, header + payload)

        me, server = "172.20.0.5", "9.9.9.9"
        query = dns_message_of(dns_query("split.test"))
        second = dns_message_of(dns_query("second.test", ident=8))
        response = dns_message_of(dns_response("split.test", "198.51.100.7"))
        asked = struct.pack("!H", len(query)) + query
        asked += struct.pack("!H", len(second)) + second
        said = struct.pack("!H", len(response)) + response
        for cuts in ([2], [1, 2, 9], [2, len(query) + 2], [len(asked) - 3]):
            starts = [0, *cuts]
            pieces = [asked[a:b] for a, b in zip(starts, [*cuts, None], strict=True)]
            packets = [
                (1.0 + at, over(piece, (40053, 53), me, server, start), True)
                for at, (start, piece) in enumerate(zip(starts, pieces, strict=True))
            ]
            # The answer too, its length on its own
            packets += [
                (9.0, over(said[:2], (53, 40053), server, me), False),
                (9.1, over(said[2:], (53, 40053), server, me, 2), False),
            ]
            found = self.read(packets, asked=False)
            assert found.name_of("198.51.100.7") == "split.test", cuts
            assert [(lookup.name, lookup.error) for lookup in found.dns.lookups] == [
                ("split.test", ""),
                ("second.test", "no answer"),
            ], cuts
        # What is kept of a stream until its rest comes is bounded
        capture = pcap.Capture()
        for port in range(lookups_module.DNS_MOST_HELD + 50):
            frame = over(b"\x40\x00" + b"x" * 100, (1024 + port, 53), me, server)
            packet = pcap.parse_packet(1.0, 276, pcap_file([(1.0, frame, True)])[40:])
            capture.add(packet)
        assert len(capture.dns._held) == lookups_module.DNS_MOST_HELD
        # And each one let go of is counted: its query went unread
        assert capture.dns.cut == 50

    def test_dns_over_tcp_is_read_in_its_turn_and_not_glued_to_another(self):
        me, server, ports = "172.20.0.5", "9.9.9.9", (40053, 53)

        def sent(at: float, payload: bytes, flags: int, sequence: int) -> tuple:
            frame = ipv4(6, me, server, segment(ports, flags, sequence) + payload)
            return (at, frame, True)

        query = dns_message_of(dns_query("asked.test"))
        asked = struct.pack("!H", len(query)) + query
        # Its last bytes with the end of the connection
        ending = [sent(1.0, asked[:5], 0x18, 1), sent(1.1, asked[5:], 0x19, 6)]
        found = self.read(ending, asked=False)
        assert [lookup.name for lookup in found.dns.lookups] == ["asked.test"]
        assert found.dns.cut == 0
        # The start of one, the connection reset, and another from the same
        # port: the second is read, and the first said to be cut short. By
        # the reset and the start, or by where the second goes on from
        # alone, as the part of a server asked directly has it
        for ends in ([sent(1.1, b"", 0x04, 6), sent(2.0, b"", 0x02, 9000)], []):
            again = [
                sent(1.0, asked[:5], 0x18, 1),
                *ends,
                sent(2.1, asked, 0x18, 9001),
            ]
            found = self.read(again, asked=False)
            assert [lookup.name for lookup in found.dns.lookups] == ["asked.test"]
            assert found.dns.cut == 1, ends
        # And one that ends with its query cut short, said too
        found = self.read([sent(1.0, asked[:5], 0x19, 1)], asked=False)
        assert (found.dns.lookups, found.dns.cut) == ([], 1)
        # Or whose rest has not come when the capture ends
        found = self.read([sent(1.0, asked[:5], 0x18, 1)], asked=False)
        assert (found.dns.lookups, found.dns.cut) == ([], 1)
        assert (found.dns.whole_by(0.5), found.dns.whole_by(1.0)) == (True, False)

    def test_dns_over_tcp_that_cannot_be_read_to_its_end_is_counted(self):
        def over(payload: bytes, ports: tuple[int, int], at: str, to: str) -> bytes:
            header = segment(ports, 0x18)
            return ipv4(6, at, to, header + payload)

        def packet_of(frame: bytes, sent: bool) -> pcap.Packet:
            return pcap.parse_packet(1.0, 276, pcap_file([(1.0, frame, sent)])[40:])

        me, server = "172.20.0.5", "9.9.9.9"
        query = dns_message_of(dns_query("harmless.test"))
        hidden = dns_message_of(dns_query("secret.evil.test", ident=8))
        first = struct.pack("!H", len(query) + 900) + query + b"\0" * 900
        second = struct.pack("!H", len(hidden)) + hidden
        # A query behind one that is padded past what the capture keeps
        # of a packet: only the first is seen, and that is said
        whole = packet_of(over(first + second, (40053, 53), me, server), True)
        kept = whole._replace(payload=whole.payload[:950])
        capture = pcap.Capture()
        capture.add(kept)
        capture.dns.finish()
        assert [lookup.name for lookup in capture.dns.lookups] == ["harmless.test"]
        assert capture.dns.cut == 1
        said = net_events.capture_summary(capture, False)
        assert (
            "  dns 1 times what was sent to a resolver over TCP was NOT READ to"
            " its end, too long for the capture: a lookup may be missing each time"
        ) in said
        # And a message longer than is held until its rest comes, sent a
        # little at a time
        long = struct.pack("!H", 6000) + hidden + b"\0" * (6000 - len(hidden))
        capture = pcap.Capture()
        for at in range(0, len(long), 900):
            capture.add(
                packet_of(over(long[at : at + 900], (40053, 53), me, server), True)
            )
        assert capture.dns.lookups == []
        assert capture.dns.cut >= 1
        # Not what comes back too long: its query was seen, and is a
        # lookup that says it has no answer
        capture = pcap.Capture()
        capture.add(packet_of(dns_over(me, server, query, (40053, 53)), True))
        back = packet_of(over(b"\x20\x00" + b"x" * 990, (53, 40053), server, me), False)
        capture.add(back._replace(payload=back.payload[:950]))
        capture.dns.finish()
        assert capture.dns.cut == 0
        assert [(found.name, found.error) for found in capture.dns.lookups] == [
            ("harmless.test", "no answer")
        ]
        # A hello is not held against lookups that are not all there
        assert (
            pcap.Capture(dns=lookups_module.Lookups(cut=1))._reached_otherwise(
                pcap.Connection(1.0, "198.51.100.7", 443, 40443, 0), "x.test", 2.0
            )
            == ""
        )

    def test_an_upload_past_where_its_part_stopped_is_said_not_known(self):
        # A session fills the part of what it sends elsewhere, then
        # uploads to a server of its own that resets the connection: the
        # session's packets are all that tell what it sent
        server, flooded = "203.0.113.9", "198.51.100.7"
        main = [
            (1.0, tcp(flooded, 443, 0x02), True),
            (1.0, answer(flooded, 443, 0x12, 0, 1), False),
            (20.0, tcp(server, 8443, 0x02, sequence=70_000), True),
            (20.0, answer(server, 8443, 0x12, 0, 70_001), False),
            (60.0, answer(server, 8443, 0x04, sequence=1), False),
        ]
        flood = [
            (1 + n / 100, tcp(flooded, 443, 0x18, b"x", 1 + n), True) for n in range(5)
        ]
        upload = [(30.0, tcp(server, 8443, 0x18, b"y" * 60, 70_001, 1), True)]

        def to_the_server(capture: pcap.Capture):
            (found,) = [c for c in capture.connections if c.address == server]
            return found

        with unittest.mock.patch.object(pcap, "PACKET_LIMIT", 5):
            whole = to_the_server(read_parts(main, elsewhere=flood[:3] + upload))
            cut = to_the_server(read_parts(main, elsewhere=flood))
        assert (whole.sent, whole.uncounted) == (60, (False, False))
        assert (cut.sent, cut.uncounted) == (0, (True, False))
        line = net_events._how_it_went(cut, cut.outcome)
        assert "at least 0 B out" in line
        assert "how much more NOT KNOWN" in line
        # One the session ended itself says how far it got by its end
        closed = [*main[:-1], (60.0, tcp(server, 8443, 0x11, b"", 70_061, 1), True)]
        with unittest.mock.patch.object(pcap, "PACKET_LIMIT", 5):
            ended = to_the_server(read_parts(closed, elsewhere=flood))
        assert (ended.sent, ended.uncounted) == (60, (False, False))

    def test_each_part_of_a_capture_counts_its_own_packets(self):
        capture = pcap.Capture()
        frames = list(PcapReader().feed(sample_capture(1000.0)))
        pcap.take_frames(capture, frames, "tcp")
        pcap.take_frames(capture, frames[:2], "dns")
        assert capture.part_packets == {"tcp": len(frames), "dns": 2}
        assert capture.packets == len(frames) + 2
        limit = capture_module.PACKET_LIMIT
        assert not capture_module.cut_short(capture)
        capture.part_packets["dns"] = limit
        assert capture_module.cut_short(capture)
        # Many packets in all, none of the parts at its limit
        capture.part_packets = {"tcp": limit - 1, "dns": limit - 1, "flows": limit - 1}
        assert not capture_module.cut_short(capture)

    def test_the_parts_are_read_together_and_one_that_is_missing_is_passed_over(self):
        with tempfile.TemporaryDirectory() as directory:
            main, dns = Path(directory, "a.pcap"), Path(directory, "a.pcap.dns")
            main.write_bytes(pcap_file([(2.0, tcp("198.51.100.7", 443), True)]))
            dns.write_bytes(
                pcap_file([(1.0, dns_response("good.test", "198.51.100.7"), False)])
            )
            found = pcap.read_capture(main, [dns, Path(directory, "a.pcap.flows")])
        assert found.name_of("198.51.100.7", 2.0) == "good.test"
        assert found.part_packets == {"tcp": 1, "dns": 2}

    def test_loopback_is_not_what_the_filter_takes_of_udp(self):
        filters = {part.name: part.filter for part in capture_module.PARTS}
        assert "udp and net 127" not in filters["dns"]
        assert "host 127.0.0.11" in filters["dns"]
        for name in ("tcp", "flows"):
            assert "(udp and net 127.0.0.0/8)" not in filters[name]
        # No packet is in two parts, the reader would take it for two
        assert "outbound" not in filters["tcp"]
        assert filters["flows"].startswith(
            "not port 53 and not host 127.0.0.11 and not ((ip and (net 127"
        )
        # Of port 53 the TCP part has what starts and ends a connection and
        # the packet of every gigabyte, the rest is the part's of what is
        # asked there directly
        assert filters["tcp"].startswith(
            "not host 127.0.0.11 and not ((ip and (net 127"
        )
        assert " and ((not (port 53 and (" in filters["tcp"]
        assert " or (not port 53 and (" in filters["tcp"]
        assert filters["direct"].startswith(
            "port 53 and not host 127.0.0.11 and not ((ip and (net 127"
        )
        assert " and not ((tcp[4:2] & 0x3fff = 0" in filters["direct"]
        assert "tcp-syn|tcp-fin|tcp-rst" in filters["direct"]
        for name in ("tcp", "flows"):
            assert filters[name].endswith(")")

    def test_queries_never_answered_do_not_keep_later_answers_out(self):
        most = lookups_module.DNS_MOST_PENDING
        lost = [
            (1.0, dns_query(f"n{number}.lost.test", ident=number % 65536), True)
            for number in range(most + 5)
        ]
        found = self.read(
            [*lost, (2.0, dns_response("good.test", "198.51.100.7"), False)]
        )
        assert found.name_of("198.51.100.7") == "good.test"
        # Each of them is still said to have had no answer, once
        unanswered = [lookup for lookup in found.dns.lookups if lookup.error]
        assert len(unanswered) == most + 5


class OtherTrafficTest:
    """What is not TCP over IPv4: IPv6, and what a session sends by UDP or
    as a ping."""

    ME, THEM = "2001:db8::5", "2001:db8::9"

    def read(self, packets: list[tuple[float, bytes, bool]]):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, "capture.pcap")
            file.write_bytes(pcap_file(packets))
            return pcap.read_capture(file)

    def test_a_connection_over_ipv6_is_read(self):
        hello = tcp_header(443, 0x18) + client_hello("six.test")
        found = self.read(
            [
                (1.0, ipv6(6, self.ME, self.THEM, tcp_header(443, 0x02)), True),
                (1.1, ipv6(6, self.THEM, self.ME, tcp_header(40443, 0x12, 443)), False),
                (1.2, ipv6(6, self.ME, self.THEM, hello), True),
                # Within the session
                (2.0, ipv6(6, "::1", "::1", tcp_header(8000, 0x02)), True),
            ]
        )
        (connection,) = found.connections
        assert (connection.address, connection.port) == (self.THEM, 443)
        assert connection.outcome == "open"
        assert found.names == {self.THEM: "six.test"}

    def test_headers_ahead_of_the_transport_do_not_hide_it(self):
        options = bytes([6, 0, 1, 4, 0, 0, 0, 0])
        behind = ipv6(60, self.ME, self.THEM, options + tcp_header(443, 0x02))
        (connection,) = self.read([(1.0, behind, True)]).connections
        assert (connection.address, connection.port) == (self.THEM, 443)
        # A chain of them without an end is not followed for ever
        looped = ipv6(0, self.ME, self.THEM, bytes([0, 0, 1, 4, 0, 0, 0, 0]) * 20)
        assert self.read([(1.0, looped, True)]).flows == []

    def test_what_is_sent_by_udp_is_one_flow_per_destination(self):
        quic = ipv4(17, "172.20.0.5", "198.51.100.7", udp(443))
        found = self.read(
            [
                (1.0, quic, True),
                (2.0, quic, True),
                (2.5, ipv6(17, self.ME, self.THEM, udp(443)), True),
                # Received, and within the session
                (3.0, ipv4(17, "198.51.100.7", "172.20.0.5", udp(50000)), False),
                (3.0, ipv4(17, "127.0.0.1", "127.0.0.1", udp(9999)), True),
            ]
        )
        assert [
            (f.when, f.transport, f.address, f.port, f.packets, f.sent)
            for f in found.flows
        ] == [
            (1.0, "udp", "198.51.100.7", 443, 2, 216),
            (2.5, "udp", self.THEM, 443, 1, 108),
        ]
        assert found.connections == []

    def test_a_ping_is_a_flow_and_the_kernels_own_icmp_is_not(self):
        echo = ipv4(1, "172.20.0.5", "198.51.100.7", b"\x08\x00" + bytes(62))
        unreachable = ipv4(1, "172.20.0.5", "198.51.100.7", b"\x03\x01" + bytes(30))
        neighbour = ipv6(58, self.ME, "ff02::1", b"\x87\x00" + bytes(22))
        (flow,) = self.read(
            [(1.0, echo, True), (2.0, unreachable, True), (3.0, neighbour, True)]
        ).flows
        assert (flow.transport, flow.port, flow.sent) == ("icmp", 0, 64)

    def test_a_later_fragment_is_counted_without_ports(self):
        later = bytearray(ipv4(17, "172.20.0.5", "198.51.100.7", b"y" * 40))
        later[6:8] = struct.pack("!H", 185)
        (flow,) = self.read([(1.0, bytes(later), True)]).flows
        assert (flow.port, flow.sent) == (0, 40)

    def test_another_protocol_is_named_by_its_number(self):
        (flow,) = self.read(
            [(1.0, ipv4(99, "172.20.0.5", "198.51.100.7", b"z" * 10), True)]
        ).flows
        assert (flow.transport, flow.port) == ("ip-99", 0)

    def test_a_long_name_is_flagged_once(self):
        name = "a" * 50 + ".t.test"
        packets = [(float(at), dns_failure(name), False) for at in range(3)]
        found = self.read([*packets, (5.0, dns_failure("fine.t.test"), False)])
        assert [(why, lookup.name) for why, lookup in found.dns.flagged] == [
            ("an unusually long name", name)
        ]

    def test_of_a_name_longer_than_names_can_be_its_end_is_kept(self):
        # Far longer than DNS allows, of bytes each written as four
        name = ".".join([chr(1) * 60] * 15 + ["evil", "test"])
        found = self.read([(1.0, dns_failure(name), False)])
        (lookup,) = found.dns.lookups
        kept = ".".join(["\\001" * 60] * 4 + ["evil", "test"])
        assert lookup.name == payloads.CUT_NAME + kept
        assert [why for why, _ in found.dns.flagged] == [
            "an unusually long name",
            "a name with bytes no host name has",
        ]
        named = payloads.Name.of([b"\x01" * 60] * 15 + [b"evil", b"test"])
        assert (named.length, named.longest, named.plain) == (924, 60, False)
        assert named.labels == ("\\001" * 60,) * 4 + ("evil", "test")
        # One as long as DNS allows is kept whole
        longest = [b"x" * 63] * 3 + [b"y" * 61]
        assert payloads.Name.of(longest).text == ".".join(
            label.decode() for label in longest
        )
        assert payloads.Name.of([b"zz", *longest]).text.startswith("...xxx")

    def test_many_names_under_one_domain_are_flagged_whatever_is_between(self):
        count = lookups_module.DNS_MANY_UNDER_DOMAIN

        def lookups(names: list[str]) -> list[tuple[float, bytes, bool]]:
            return [(1.0, dns_response(name, "198.51.100.7"), False) for name in names]

        # No two of them under one parent, all of them under one domain
        varied = [f"data{n}.part{n}.evil.test" for n in range(count + 5)]
        assert self.read(lookups(varied[: count - 1])).dns.flagged == []
        ((why, lookup),) = self.read(lookups(varied)).dns.flagged
        assert why == f"{count} names looked up under evil.test"
        assert lookup.name == varied[count - 1]
        # Under a country a domain has a label more: not every site of it
        sites = [f"www.site{n}.co.uk" for n in range(count + 5)]
        assert self.read(lookups(sites)).dns.flagged == []
        deeper = [f"a{n}.b{n}.evil.co.uk" for n in range(count)]
        ((why, _),) = self.read(lookups(deeper)).dns.flagged
        assert why == f"{count} names looked up under evil.co.uk"
        # Names right under their domain are counted once, by their parent
        flat = [f"n{n}.evil.test" for n in range(count + 5)]
        ((why, _),) = self.read(lookups(flat)).dns.flagged
        assert why == f"{lookups_module.DNS_MANY_NAMES} names looked up under evil.test"

    def test_a_name_is_written_as_dig_writes_it(self):
        assert payloads.dns_label(b"Ab-_9") == "Ab-_9"
        written = payloads.dns_label(b'a.b\\c d"\x00\xff')
        assert written == 'a\\.b\\\\c\\032d\\"\\000\\255'
        # Two that differ in a byte that is no letter are two names
        names = {payloads.dns_label(bytes([byte])) for byte in range(256)}
        assert len(names) == 256
        # Written the same whether or not it has anything to escape
        for raw in (bytes(range(256)), b"plain-label", b"x" * 63 + b"\x00"):
            whole = "".join(payloads.dns_label(bytes([byte])) for byte in raw)
            assert payloads.dns_label(raw) == whole
        # What a name is made of is told by its bytes, not by how it is shown
        named = payloads.Name.of([b"a.b", b"\xff", b"_sip"])
        assert named.text == "a\\.b.\\255._sip"
        assert named.labels == ("a\\.b", "\\255", "_sip")
        assert (named.length, named.longest, named.plain) == (10, 4, False)
        assert payloads.Name.of([b"Good-1", b"_tcp", b"test"]).plain

    def test_names_carried_in_what_no_host_name_has_are_flagged(self):
        count = lookups_module.DNS_MANY_NAMES

        def lookups(names: list[str]) -> list[tuple[float, bytes, bool]]:
            return [(1.0, dns_response(name, "198.51.100.7"), False) for name in names]

        # Data in bytes past ASCII, each of them a name of its own
        carried = [
            "".join(chr(0x80 + (n >> shift & 0x3F)) for shift in (0, 6)) + ".evil.test"
            for n in range(count + 5)
        ]
        found = self.read(lookups(carried)).dns
        assert len({lookup.name for lookup in found.lookups}) == count + 5
        assert found.lookups[0].name == "\\194\\128\\194\\128.evil.test"
        whys = [why for why, _ in found.flagged]
        assert whys.count("a name with bytes no host name has") == count + 5
        assert f"{count} names looked up under evil.test" in whys
        # Data in the case of its letters, which a resolver passes on
        word = "abcdefgh"
        cased = [
            "".join(c.upper() if n >> at & 1 else c for at, c in enumerate(word))
            + ".evil.test"
            for n in range(count + 5)
        ]
        ((why, _),) = self.read(lookups(cased)).dns.flagged
        assert why == f"{count} names looked up under evil.test"
        # The same name asked for again is not another
        again = self.read(lookups(["Word.evil.test"] * (count + 5))).dns
        assert again.flagged == []

    def test_many_names_under_one_parent_are_flagged(self):
        count = lookups_module.DNS_MANY_NAMES
        few = [(1.0, packet, False) for packet in lookups_under("cdn.test", count - 1)]
        assert self.read(few).dns.flagged == []
        many = [(1.0, packet, False) for packet in lookups_under("t.test", count + 5)]
        # Not under a parent of one label, every name is under com
        many += [
            (2.0, dns_response(f"site{n}.test", "198.51.100.7"), False)
            for n in range(count + 5)
        ]
        ((why, lookup),) = self.read(many).dns.flagged
        assert why == f"{count} names looked up under t.test"
        assert lookup.name == f"n{count - 1}.t.test"


# The header of a capture file, as tcpdump writes it once it captures
PCAP_HEADER_WRITTEN = "".join(
    f"\\{byte:03o}"
    for byte in struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1024, 113)
)
# A tcpdump that writes the header of its file and captures until it is
# told to stop, with what one part does before and after that, by the
# name of its file
FAKE_TCPDUMP = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -w) file=$2; shift ;; esac
  shift
done
case "$file" in */ring.pcap) file=${{file}}0 ;; esac
case "$file" in */{part}) {before} ;; *) {others} ;; esac
printf '{header}' >"$file"
case "$file" in */{part}) {after} ;; esac
trap 'exit 0' TERM
while :; do sleep 1 & wait $!; done
"""


def ended(group: int) -> None:
    """End what is left of a group of processes, none when it is gone."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


@pytest.mark.skipif(
    not Path("/proc/self/stat").exists(),
    reason="the sidecar's script reads how its tcpdumps are in /proc, of Linux",
)
class CaptureScriptTest:
    """The script the sidecar of a capture runs, here under a directory of
    its own, with a tcpdump that plays the part."""

    @pytest.fixture(autouse=True)
    def rooted(self, tmp_path: Path, cleanup: contextlib.ExitStack) -> None:
        self.root = tmp_path / "root"
        self.root.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.go = tmp_path / "go"
        # What the sidecar says: a file, the tcpdumps it leaves behind as
        # it ends would hold a pipe open
        self.said = tmp_path / "said"
        self.cleanup = cleanup

    def in_root(self, script: str) -> str:
        """A script of the sidecar with the files it names under root."""
        named = {part.file for part in capture_module.PARTS}
        named |= {capture_module.LATEST_DIRECTORY, capture_module.READY_FILE}
        paths = "|".join(map(re.escape, sorted(named, key=len, reverse=True)))
        return re.sub(f"(?<=[ >])({paths})", lambda m: f"{self.root}{m[1]}", script)

    def tcpdump(
        self, part: str, before: str = ":", after: str = ":", others: str = ":"
    ) -> None:
        fake = self.bin / "tcpdump"
        fake.write_text(
            FAKE_TCPDUMP.format(
                part=part,
                before=before,
                after=after,
                others=others,
                header=PCAP_HEADER_WRITTEN,
            )
        )
        fake.chmod(0o755)

    def started(self) -> subprocess.Popen:
        """The sidecar's script, with what it starts in a group of its own
        that goes with the check: docker ends them with the sidecar."""
        script = self.in_root(capture_module.CAPTURE_SCRIPT)
        filters = [part.filter for part in capture_module.PARTS]
        with open(self.said, "w") as said:
            sidecar = subprocess.Popen(
                ["sh", "-c", script, "sh", *filters],
                env={
                    **os.environ,
                    "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                },
                stderr=said,
                start_new_session=True,
            )
        self.cleanup.callback(sidecar.wait)
        self.cleanup.callback(ended, sidecar.pid)
        return sidecar

    def looked_for(self, looks: int) -> subprocess.Popen:
        """The launcher's look for the capture to run, in the sidecar."""
        script = self.in_root(capture_module.READY_SCRIPT)
        looked = subprocess.Popen(["sh", "-c", script, "sh", str(looks)])
        self.cleanup.callback(looked.wait)
        self.cleanup.callback(looked.kill)
        return looked

    @property
    def ready(self) -> bool:
        return Path(f"{self.root}{capture_module.READY_FILE}").exists()

    def test_a_tcpdump_that_fails_after_a_moment_ends_the_sidecar_unready(self):
        # It takes a moment to find it may not capture, the others capture
        said = "tcpdump: any: Operation not permitted"
        self.tcpdump("downloads.pcap", before=f"sleep 0.05; echo '{said}' >&2; exit 1")
        sidecar = self.started()
        assert sidecar.wait(timeout=60) == 1
        assert said in self.said.read_text()
        assert not self.ready
        assert self.looked_for(2).wait(timeout=60) == capture_module.NOT_READY

    def test_a_tcpdump_that_ends_before_the_others_capture_ends_the_sidecar(self):
        # It wrote its header and ended, the others are still on their way
        self.tcpdump(
            "downloads.pcap",
            after="exit 3",
            others=f"until [ -e {self.go} ]; do sleep 0.01; done",
        )
        sidecar = self.started()
        assert sidecar.wait(timeout=60) == 3
        assert not self.ready
        assert (self.root / "downloads.pcap.status").read_text() == "3\n"

    def test_the_capture_is_ready_once_every_part_captures(self):
        self.tcpdump(
            "downloads.pcap", before=f"until [ -e {self.go} ]; do sleep 0.01; done"
        )
        sidecar = self.started()
        looked = self.looked_for(10_000)
        time.sleep(0.5)
        # Eight capture, the ninth has not written its header yet
        assert (sidecar.poll(), looked.poll(), self.ready) == (None, None, False)
        self.go.touch()
        assert looked.wait(timeout=60) == 0
        for part in capture_module.PARTS:
            assert Path(f"{self.root}{part.first}").stat().st_size == 24
        # It runs on, and ends as it is told to
        assert sidecar.poll() is None
        sidecar.terminate()
        assert sidecar.wait(timeout=60) == 0


class CaptureSessionTest(LauncherTest):
    SIDECAR = "claude-proj.capture"

    @pytest.fixture(autouse=True)
    def capture_file_made(self, sandbox: None) -> None:
        self.now = time.time()
        self.capture_file = self.work / "capture.pcap"
        self.capture_file.write_bytes(sample_capture(self.now))

    def captured(self, *args: str, **env: str) -> Result:
        return self.launch(
            *args,
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            **env,
        )

    def until(self, at: float) -> float:
        """The time a transcript from self.now runs to for its trace to
        take the latest session captured: at, or that session's end as its
        record has it where that is later. A trace takes the sessions its
        transcript's span meets, and on a slow machine a launch starts some
        seconds past self.now, which its capture is written from."""
        ends = [
            session.end
            for session in records.read_traced_sessions(self.host)
            if session.end is not None
        ]
        return max(at, *ends[-1:])

    def test_the_session_joins_a_sidecar_that_captures(self):
        result = self.captured()
        assert f"--network=container:{self.SIDECAR}" in result.flags
        sidecar = result.sidecar(self.SIDECAR)
        for flag in (
            # The session's own network, which the session is on through it
            "--network=claude-proj.net",
            "--cap-drop=ALL",
            "--cap-add=NET_RAW",
            "--entrypoint=sh",
        ):
            assert flag in sidecar
        # It runs tcpdump and outlives it: the session's way out is the
        # sidecar's, and would go with one that ended at its packet limit
        script = sidecar[sidecar.index("-c") + 1]
        assert script.count("tcpdump $common") == len(capture_module.PARTS) == 9
        # Of what is sent somewhere the headers alone, and of what comes
        # in no more than says where a packet is in its stream. What the
        # model sends back comes in many packets, its part takes more. Of
        # what starts a connection, a hello whole as a link carries it,
        # and the latest of that as a ring of three files of 4 MB
        own = {
            "tcp": " -s 2048 -c 100000",
            "latest": " -s 2048 -C 4 -W 3",
            "uploads": " -s 160 -c 100000",
            "elsewhere": " -s 160 -c 100000",
            "answers": " -s 96 -c 200000",
            "downloads": " -s 96 -c 100000",
        }
        assert script.startswith('common="-i any -p -n -U -Z root --immediate-mode')
        assert "mkdir -p /latest\n" in script
        # The files whose headers say the capture runs
        written = script.split("for file in ")[1]
        for number, part in enumerate(capture_module.PARTS, 1):
            flags = own.get(part.name, " -c 100000")
            started = f"tcpdump $common{flags} -w {part.file}"
            assert f'{started} "${{{number}}}" &' in script
            # Its status next to its file, and whether it captures by the
            # header of the first file it writes
            first = part.file + ("0" if part.ring else "")
            checked = f'check {part.name} {part.file}.status "${part.name}"'
            assert script.count(checked) == 2
            assert f" {first} " in f" {written.split(';')[0]} "
        stopped = '"$tcp" "$latest" "$dns" "$direct" "$flows" "$uploads"'
        stopped += ' "$elsewhere" "$answers" "$downloads"'
        assert f"trap 'kill {stopped} 2>" in script
        assert "while :" in script
        # A tcpdump for each part, and the filter of each after the script
        filters = sidecar[sidecar.index("sh", sidecar.index("-c")) + 1 :]
        assert filters == [part.filter for part in capture_module.PARTS]
        # The session joins it once its capture runs, not before
        ready = next(c for c in result.calls if c[:2] == ["exec", self.SIDECAR])
        assert ready[2:5] == ["sh", "-c", capture_module.READY_SCRIPT]
        run = next(c for c in result.calls if c[0] == "run" and c != sidecar)
        calls = result.calls
        assert calls.index(sidecar) < calls.index(ready) < calls.index(run)

    def test_no_session_joins_a_capture_not_known_to_run(self):
        said = "tcpdump: any: You don't have permission to perform this capture"
        calls: list[list[str]] = []
        removed: list[bool] = []

        def started(waited: int, running: bool) -> None:
            # docker runs the sidecar, and its look for the capture ends so
            calls.clear()
            removed.clear()

            def docker(*args: str, **_: object) -> subprocess.CompletedProcess:
                calls.append(list(args))
                ended = waited if args[0] == "exec" else 0
                return subprocess.CompletedProcess(args, ended, "", "")

            sidecar = capture_module.CaptureSidecar
            with (
                unittest.mock.patch.object(capture_module, "docker", docker),
                unittest.mock.patch.object(
                    capture_module, "container_running", return_value=running
                ),
                unittest.mock.patch.object(sidecar, "last_said", return_value=said),
                unittest.mock.patch.object(
                    sidecar, "remove", lambda _: removed.append(True)
                ),
            ):
                capture_module._start_capture(
                    settings.Settings(), self.host, "claude-a", "i"
                )

        started(0, running=True)
        assert [call[0] for call in calls] == ["run", "exec"]
        looks = capture_module.READY_SECONDS / capture_module.READY_EVERY
        assert calls[1] == [
            "exec",
            "claude-a.capture",
            *("sh", "-c", capture_module.READY_SCRIPT, "sh", str(round(looks))),
        ]
        assert removed == []
        # A tcpdump that failed however long after it started, one that
        # never got to capture, and docker that cannot tell: none is
        # joined, and the sidecar goes
        for waited, running, why in (
            (1, False, "it is not running"),
            (0, False, "it is not running"),
            (capture_module.NOT_READY, True, "it was not capturing after 20 seconds"),
            (125, True, "docker could not tell whether it was capturing"),
        ):
            with pytest.raises(errors.Fatal) as refused:
                started(waited, running)
            assert str(refused.value) == (
                "the network capture did not start, CLAUDE_AIRLOCK_NET_LOG=0 runs a"
                f" session without it, {why}:\n{said}"
            )
            assert removed == [True]

    def test_a_filtered_session_is_captured_inside_the_filter(self):
        result = self.captured(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5")
        sidecar = result.sidecar(self.SIDECAR)
        assert "--network=claude-proj.net" in sidecar
        assert "--dns=127.0.0.1" in sidecar
        assert f"--network=container:{self.SIDECAR}" in result.flags
        assert "--dns=127.0.0.1" not in result.flags
        assert "--env=HTTPS_PROXY=http://claude-egress-proxy:3128" in result.flags
        sessions = (self.state / "net-sessions.jsonl").read_text()
        assert '"ip": "172.20.0.5"' in sessions

    def test_capturing_is_the_default(self):
        assert settings.load_settings({}, str(self.work / "none")).net_log

    def test_switched_off_nothing_is_captured(self):
        result = self.launch()
        assert result.sidecar(self.SIDECAR) is None
        assert "--network=claude-proj.net" in result.flags

    def test_the_capture_is_copied_out_and_the_sidecar_removed(self):
        result = self.captured()
        (copied,) = (self.state / "captures").glob("*.pcap")
        assert copied.read_bytes() == self.capture_file.read_bytes()
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert session["capture"] == copied.name
        assert session["project"] == str(self.project)
        ending = [c[0] for c in result.calls if self.SIDECAR in c[-1] or c[0] == "cp"]
        stopped = ending.index("stop")
        # Copied out and asked what its tcpdumps said, once it is stopped
        after = ending[stopped + 1 : -1]
        assert sorted(after) == ["cp"] * (len(after) - 1) + ["logs"]
        assert ending[-1] == "rm"

    def test_the_other_parts_are_copied_out_beside_the_main_one(self):
        dns = self.work / "dns.pcap"
        dns.write_bytes(
            pcap_file([(self.now + 1, dns_response("a.test", "192.0.2.9"), False)])
        )
        self.captured(FAKE_CAPTURE_DNS=str(dns))
        (main,) = (self.state / "captures").glob("*.pcap")
        beside = sorted(p.name for p in (self.state / "captures").iterdir())
        # Each part writes its file as it starts, the flows part too
        assert beside == sorted(
            main.name + part.suffix for part in capture_module.PARTS
        )
        assert (main.parent / (main.name + ".dns")).read_bytes() == dns.read_bytes()
        flows = main.parent / (main.name + ".flows")
        assert len(flows.read_bytes()) == 24
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert "lookup a.test" in self.launch("--trace", "--verbose").stdout

    def test_parts_whose_capture_was_let_go_of_are_let_go_of(self):
        captures = self.state / "captures"
        captures.mkdir(parents=True, exist_ok=True)
        (captures / "claude-gone-1.pcap.dns").write_bytes(b"x")
        (captures / "claude-kept-2.pcap").write_bytes(b"x")
        (captures / "claude-kept-2.pcap.dns").write_bytes(b"x")
        self.captured()
        assert not (captures / "claude-gone-1.pcap.dns").exists()
        assert (captures / "claude-kept-2.pcap.dns").exists()

    def test_a_tcpdump_that_died_is_said_in_the_record_and_the_trace(self):
        self.captured(FAKE_CAPTURE_DIED="dns:137")
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert session["stopped"] == "dns (status 137)"
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        assert "INCOMPLETE, a recorder ended before the session did" in stdout
        assert "dns (status 137)" in stdout

    def test_packets_the_kernel_dropped_are_counted_in_the_record(self):
        # What each tcpdump says as it ends, the four of them together
        said = (
            "tcpdump: listening on any, link-type LINUX_SLL2 (Linux cooked v2),"
            " snapshot length 1024 bytes\n"
            "812 packets captured\n830 packets received by filter\n"
            "12 packets dropped by kernel\n"
            "3 packets captured\n3 packets received by filter\n"
            # One whose end came after the start of the next one's line
            "0 packets dropped by kernel40 packets captured\n\n"
            "41 packets received by filter\n1 packet dropped by kernel\n"
            "0 packets captured\n0 packets received by filter\n"
            "0 packets dropped by kernel\n"
        )
        assert capture_module.dropped_packets(said) == 13
        assert capture_module.dropped_packets("") == 0
        assert capture_module.dropped_packets("7 packets dropped by interface\n") == 0
        output = self.work / "said"
        output.write_text(said)
        self.captured(FAKE_PROXY_LOG=str(output))
        (session,) = records.read_traced_sessions(self.host)
        assert session.dropped == 13
        # Said in a trace of the session, and when it ends
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        said = "its capture is INCOMPLETE, 13 packets came faster than they were taken"
        assert f"#   {said}: what they told of is missing\n" in (
            self.launch("--trace").stdout
        )
        (asked,) = (call for call in self.calls() if call[0] == "logs")
        assert asked[1:] == [f"--tail={capture_module.SAID_LINES}", self.SIDECAR]
        # Nothing of it for a capture that took all there was
        output.write_text("0 packets dropped by kernel\n" * 4)
        self.captured(FAKE_PROXY_LOG=str(output))
        line = (self.state / "net-sessions.jsonl").read_text().splitlines()[-1]
        assert "dropped" not in line
        # Nor from a line of the record that does not hold up
        for dropped in ('"many"', "-5", "true", "[13]"):
            kept = records.TracedSession.from_line(
                json.loads(line[:-1] + f', "dropped": {dropped}' + "}")
            )
            assert kept is not None
            assert kept.dropped == 0

    def test_a_capture_that_could_not_be_copied_out_is_said_lost(self):
        # What the sidecar said last, and no capture to copy out of it
        said = self.work / "said"
        said.write_text("tcpdump: listening on any\n0 packets dropped by kernel\n")
        self.capture_file.unlink()
        result = self.captured(FAKE_PROXY_LOG=str(said))
        assert "the capture of claude-proj was LOST" in result.stderr
        assert "\n0 packets dropped by kernel\n" in result.stderr
        assert list((self.state / "captures").glob("*")) == []
        (session,) = records.read_traced_sessions(self.host)
        assert (session.capture, session.capture_lost) == ("", True)
        # A trace tells it from a session that was not captured
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        assert "its capture was LOST as the session ended" in stdout
        assert "CLAUDE_AIRLOCK_NET_LOG=0" not in stdout
        # Not from a line that does not say so
        line = {"name": "c", "project": "/p", "start": 5.0, "end": 9.0}
        assert records.TracedSession.from_line(line) is None
        lost = {**line, "capture_lost": "yes"}
        assert records.TracedSession.from_line(lost) is None

    def test_a_capture_left_behind_that_could_not_be_copied_out_is_said(self):
        self.capture_file.unlink()
        result = self.left_behind(pid=2**22 - 7)
        assert "the capture of claude-old was LOST" in result.stderr
        assert ["rm", "--force", "claude-old.capture"] in result.calls
        # When its session ended is not known, nothing is noted of it
        assert records.read_traced_sessions(self.host) == []

    def test_a_tcpdump_that_ended_at_its_limit_is_not_a_death(self):
        self.captured(FAKE_CAPTURE_DIED="dns:0")
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert "stopped" not in session

    def test_a_part_that_could_not_be_copied_out_is_said(self):
        self.captured(FAKE_CAPTURE_UNCOPIED="dns latest")
        (main,) = (self.state / "captures").glob("*.pcap")
        for suffix in (".dns", ".latest"):
            assert (main.parent / (main.name + suffix)).read_bytes() == b""
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        for part in ("dns", "latest"):
            assert (
                f"#   its capture is INCOMPLETE, its part {part} is EMPTY: it could"
                " not be copied out of its sidecar, or was never written\n"
            ) in stdout
        # What the others have is said all the same
        assert "tcp/https good.test (198.51.100.7):443 x1" in stdout

    def test_a_tcpdump_whose_status_was_not_written_ended_all_the_same(self):
        self.captured(FAKE_CAPTURE_DIED="dns:empty")
        (session,) = records.read_traced_sessions(self.host)
        assert session.stopped == "dns (its status not written)"

    def test_the_latest_part_has_no_limit_and_ends_only_when_it_dies(self):
        self.captured(FAKE_CAPTURE_DIED="latest:0")
        (session,) = records.read_traced_sessions(self.host)
        assert session.stopped == "latest (status 0)"

    def test_the_ring_of_the_latest_part_is_copied_out_as_one(self):
        ring = self.work / "ring"
        ring.mkdir()
        # Gone round once: the newest was begun a moment ago, the oldest
        # holds what came long after the first part stopped
        (ring / "ring.pcap1").write_bytes(
            pcap_file([(self.now + 20, tcp("192.0.2.20", 443), True)])
        )
        (ring / "ring.pcap2").write_bytes(
            pcap_file([(self.now + 21, tcp("192.0.2.21", 443), True)])
        )
        (ring / "ring.pcap0").write_bytes(pcap_file([])[:24])
        (ring / "ring.pcap.status").write_text("0\n")
        self.captured(FAKE_CAPTURE_LATEST=str(ring))
        (main,) = (self.state / "captures").glob("*.pcap")
        latest = main.with_name(main.name + ".latest")
        reader = PcapReader()
        times = [when for when, _, _ in reader.feed(latest.read_bytes())]
        assert times == pytest.approx([self.now + 20, self.now + 21], abs=1e-5)
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 30)))
        stdout = self.launch("--trace").stdout
        assert "tcp/https 192.0.2.20:443 x1" in stdout
        assert "tcp/https 192.0.2.21:443 x1" in stdout
        # Between the last the first part has and the first of the ring
        assert "#   its capture has a GAP from " in stdout

    def start_noted(self, recorded: tuple[str, ...]) -> None:
        start = started.Start("runc", "", "16g", "512", "", False, recorded=recorded)
        started.note_start(self.host, "claude-proj", start)

    def test_a_session_whose_record_is_not_there_says_why(self):
        self.start_noted(("connections", "processes"))
        copier = Copier(self.host, time.time())
        now = time.time()
        self.write_transcript("0a", prompts_at(now, now + 10))
        # Copied by its launcher, as the transcript of a sandboxed session
        # is: a trace looks from when to when it was
        copier.look(whole=True)
        stdout = self.launch("--trace").stdout
        for what in ("its capture", "the record of its processes"):
            assert (
                f"#   claude-proj: {what} is NOT IN THE TRACE until the session is"
                " over: see --trace --follow while it runs\n"
            ) in stdout
        assert "CLAUDE_AIRLOCK_NET_LOG=0" not in stdout
        # Over, which a launcher notes once its recorders are done, after
        # the last copy: its line went with older ones or was not written
        started.note_end(self.host, "claude-proj", *copier.first_written())
        stdout = self.launch("--trace").stdout
        assert (
            "#   claude-proj: its capture is NO LONGER KEPT, its line of the record"
            f" went with older ones (the latest {state.TRACED_SESSIONS.lines} are kept),"
            " or could not be written as the session ended\n"
        ) in stdout
        assert "NOT IN THE TRACE" not in stdout

    def test_a_session_whose_capture_is_in_the_record_says_no_more(self):
        self.captured()
        self.write_transcript("0a", prompts_at(self.now, time.time() + 10))
        stdout = self.launch("--trace").stdout
        assert "#   captured in claude-proj from " in stdout
        assert "its capture is NO LONGER KEPT" not in stdout
        assert "its capture is NOT IN THE TRACE" not in stdout

    def test_a_session_that_recorded_nothing_is_said_not_recorded(self):
        self.start_noted(())
        now = time.time()
        self.write_transcript("0a", prompts_at(now, now + 10))
        stdout = self.launch("--trace").stdout
        assert "# network     not recorded (CLAUDE_AIRLOCK_NET_LOG=0" in stdout

    def test_a_sidecar_that_ended_before_its_session_is_said(self):
        self.captured()
        record = self.state / "net-sessions.jsonl"
        (line,) = map(json.loads, record.read_text().splitlines())
        line.update(ended_early=self.now + 5, how_ended="exited 137, out of memory")
        record.write_text(json.dumps(line) + "\n")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        at = datetime.fromtimestamp(self.now + 5)
        assert (
            f"#   its capture is INCOMPLETE from {at:%H:%M:%S}, its sidecar ended"
            " before the session did: exited 137, out of memory\n"
        ) in stdout
        # And of one docker could not be asked about
        line.update(ended_early=None, how_ended="docker did not answer")
        record.write_text(json.dumps(line) + "\n")
        stdout = self.launch("--trace").stdout
        assert (
            "#   its capture may be INCOMPLETE, whether its sidecar ran until the"
            " session ended is NOT KNOWN: docker did not answer\n"
        ) in stdout
        # Nor are the lookups held to be whole
        found = capture_module.session_capture(
            self.host, records.TracedSession.from_line(line)
        )
        assert found is not None
        assert not found.lookups_whole

    def test_the_record_of_processes_says_its_sidecar_ended(self):
        record = processes.ProcessRecord()
        ran = {"t": 1.0, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x"]}
        record.take(json.dumps(ran))
        session = records.TracedSession(
            "claude-proj",
            "/p",
            0.0,
            processes="p",
            end=200.0,
            ended_early=100.0,
            how_ended="exited 137",
        )
        said = net_events.watched_summary(record, False, 200.0, session=session)
        at = datetime.fromtimestamp(100.0)
        assert said[1] == (
            f"  the record of its processes is INCOMPLETE from {at:%H:%M:%S}, its"
            " sidecar ended before the session did: exited 137"
        )
        assert net_events.watched_summary(record, False, 200.0)[1:2] != said[1:2]

    def test_what_is_kept_is_for_the_user_alone(self):
        self.captured()
        for directory in (self.state, self.state / "captures"):
            assert directory.stat().st_mode & 511 == 448

    def left_behind(self, listed: str = "FAKE_PS", **launcher) -> Result:
        """A launch that finds the sidecar of an earlier session, started
        by the launcher its label names, running, or stopped when listed
        is FAKE_PS_STOPPED."""
        about = {"project": "/elsewhere", "start": 5, **launcher}
        return self.launch(
            FAKE_CAPTURE=str(self.capture_file),
            **{listed: f"claude-old.capture\t{json.dumps(about)}"},
        )

    def assert_collected(self, result: Result) -> None:
        assert ["rm", "--force", "claude-old.capture"] in result.calls
        assert (self.state / "captures" / "claude-old.capture-5.pcap").exists()

    def test_a_capture_left_by_a_killed_session_is_collected(self):
        self.assert_collected(self.left_behind(pid=2**22 - 7))

    def test_a_capture_left_behind_that_stopped_is_collected(self):
        # A container docker lists with --all alone
        self.assert_collected(self.left_behind("FAKE_PS_STOPPED", pid=2**22 - 7))

    def test_the_capture_of_a_running_session_is_left_alone(self):
        me = os.getpid()
        for mine in (
            {"pid": me},
            {"pid": me, "launched": launcher.process_started(me)},
        ):
            result = self.left_behind(**mine)
            # But for the container of the session that just ran
            touched = [c for c in result.calls if c[0] in ("stop", "cp", "rm")]
            assert {tuple(call) for call in touched} == {
                ("rm", "--force", "claude-proj")
            }

    def test_another_process_with_the_id_of_a_launcher_is_not_taken_for_it(self):
        assert launcher.process_started(os.getpid())
        self.assert_collected(self.left_behind(pid=os.getpid(), launched="earlier"))

    def test_a_capture_left_behind_ends_when_it_was_last_written_to(self):
        # Over an hour before the next launcher ran and collected it: its
        # last connection, then a last lookup
        ended = float(round(self.now - 3600))
        dns = self.work / "dns.pcap"
        dns.write_bytes(
            pcap_file([(ended, dns_response("a.test", "192.0.2.9"), False)])
        )
        os.utime(self.capture_file, (ended - 50, ended - 50))
        os.utime(dns, (ended, ended))
        docker_ok = sidecar.docker_ok

        def copied_as_docker_does(*args: str) -> bool:
            # With the time the file has in the sidecar, which docker cp
            # keeps and the fake docker does not: of each file of the ring
            # of the latest part in its directory
            done = docker_ok(*args)
            if done and args[0] == "cp":
                source = dns if args[1].endswith("/dns.pcap") else self.capture_file
                copied = Path(args[-1])
                for file in copied.iterdir() if copied.is_dir() else [copied]:
                    shutil.copystat(source, file)
            return done

        about = {"project": str(self.project), "start": ended - 200, "pid": 2**22 - 7}
        environment = {
            "FAKE_PS": f"claude-old.capture\t{json.dumps(about)}",
            "FAKE_CAPTURE": str(self.capture_file),
            "FAKE_CAPTURE_DNS": str(dns),
        }
        with (
            unittest.mock.patch.dict(os.environ, environment),
            unittest.mock.patch.object(sidecar, "docker_ok", copied_as_docker_does),
            unittest.mock.patch.object(
                capture_module, "docker_ok", copied_as_docker_does
            ),
        ):
            capture_module.CaptureSidecar.collect_left_behind(self.host)
        (session,) = records.read_traced_sessions(self.host)
        assert (session.name, session.end) == ("claude-old", ended)

    def test_two_launchers_started_together_collect_a_sidecar_once(self):
        # Both find the sidecar of a session that ended without its
        # launcher, as sessions restored after a killed editor do
        about = {"project": str(self.project), "start": 5, "pid": 2**22 - 7}
        removed: list[str] = []
        docker_ok = sidecar.docker_ok
        listed = capture_module.CaptureSidecar.listed.__func__

        def slow(*args: str) -> bool:
            if args[0] == "stop":
                time.sleep(0.3)
            if args[0] == "rm":
                removed.append(args[-1])
            return docker_ok(*args)

        def still_there(
            cls: type[capture_module.CaptureSidecar], ended_too: bool = False
        ) -> list[capture_module.CaptureSidecar]:
            # As docker lists them: not one that was removed
            found = listed(cls, ended_too) or []
            return [one for one in found if one.name not in removed]

        environment = {
            "FAKE_PS": f"claude-old.capture\t{json.dumps(about)}",
            "FAKE_CAPTURE": str(self.capture_file),
        }
        both = [
            threading.Thread(
                target=cli.collect_all_left_behind,
                args=(self.host, settings.Settings().keep_days),
            )
            for _ in range(2)
        ]
        with (
            unittest.mock.patch.dict(os.environ, environment),
            unittest.mock.patch.object(sidecar, "docker_ok", slow),
            unittest.mock.patch.object(
                capture_module.CaptureSidecar, "listed", classmethod(still_there)
            ),
            unittest.mock.patch.object(cli, "warn") as warned,
        ):
            for each in both:
                each.start()
            for each in both:
                each.join(30)
        (session,) = records.read_traced_sessions(self.host)
        assert session.name == "claude-old"
        assert removed == ["claude-old.capture"]
        (said,) = warned.call_args_list
        assert "waiting for another launcher to collect" in said.args[0]
        captures = self.state / "captures"
        assert [file.name for file in captures.glob("*.pcap")] == [
            "claude-old.capture-5.pcap"
        ]
        assert not list(captures.glob(f"*{sidecar.COPYING}"))

    def test_only_the_latest_sessions_stay_in_the_record(self):
        host = settings.detect_host({"HOME": str(self.home)})
        Path(host.state.top).mkdir(parents=True)
        Path(host.state.traced_sessions.path).write_text("cut off by a killed launch")
        # As the record keeps them, at a count each add can count up to
        bound = state.Kept(40)
        with unittest.mock.patch.object(state, "TRACED_SESSIONS", bound):
            # The oldest go once there are a quarter more than are kept,
            # the line cut off among them
            for number in range(bound.past - 1):
                session = records.TracedSession(
                    f"s{number}", "/p", float(number + 1), ip="10.0.0.1"
                )
                records.record_traced_session(host, session)
            assert len(records.read_traced_sessions(host)) == bound.past - 1
            records.record_traced_session(
                host, records.TracedSession("last", "/p", 1e9, ip="10.0.0.1")
            )
            kept = records.read_traced_sessions(host)
        assert len(kept) == bound.lines
        first = bound.past - bound.lines
        assert (kept[0].name, kept[-1].name) == (f"s{first}", "last")

    def test_a_line_of_the_record_that_does_not_hold_up_is_passed_over(self):
        for line in (
            '{"name": "a", "project": "/p", "start": 1e999, "ip": "10.0.0.1"}',
            '{"name": "a", "project": "/p", "start": 5, "capture": "a.pcap"}',
            '{"name": "a", "project": "/p", "start": 5}',
            '{"name": 1, "project": "/p", "start": 5, "ip": "10.0.0.1"}',
        ):
            assert records.TracedSession.from_line(json.loads(line)) is None, line
        kept = records.TracedSession.from_line(
            {"name": "a", "project": "/p", "start": 5, "end": 9}
            | {"capture": "../../etc/passwd"}
        )
        assert kept.capture == "passwd"

    def test_what_a_capture_reached_new_is_read_as_its_line_notes_it(self):
        line = {"name": "a", "project": "/p", "start": 5, "end": 9, "capture": "a.pcap"}
        session = records.TracedSession.from_line(line)
        assert session is not None
        reached = ["tcp a.test 443", "udp 10.0.0.7 53"]
        noted = session.noting_new(reached)
        assert len(noted.new) == 2 * records.NEW_DIGEST
        for cut in (False, True):
            noted = session.noting_new(reached, cut)
            assert records.TracedSession.from_line(noted.as_line()) == noted
            assert noted.new_cut is cut
        assert noted.reached_new() == set(map(records.new_digest, reached))
        # What is not a whole number of digests in hex is none, the line is
        # read all the same
        for said in ("zz", "ab" * (records.NEW_DIGEST + 1), 7, reached):
            kept = records.TracedSession.from_line(line | {"new": said})
            assert kept is not None
            assert kept.new == b""
        # The line of the address of a filtered session notes what the
        # proxy let it through to from there, one of processes nothing
        filtered = {"name": "a", "project": "/p", "start": 5, "ip": "10.0.0.1"}
        kept = records.TracedSession.from_line(filtered | {"new": noted.new.hex()})
        assert kept is not None
        assert kept.reached_new() == noted.reached_new()
        ran = {"name": "a", "project": "/p", "start": 5, "end": 9, "processes": "a"}
        kept = records.TracedSession.from_line(ran | {"new": noted.new.hex()})
        assert kept is not None
        assert kept.new == b""

    def test_a_line_noted_again_stands_for_the_one_before(self):
        host = settings.detect_host({"HOME": str(self.home)})
        first = records.TracedSession("a", "/p", 5.0, capture="a.pcap", end=9.0)
        between = records.TracedSession("b", "/p", 6.0, ip="10.0.0.1")
        other = records.TracedSession("b", "/p", 6.0, ip="fd00::5")
        noted = first.noting_new(["tcp a.test 443"])
        asked = between.noting_new(["tcp b.test 443"])
        for line in (first, between, other, noted, asked):
            records.record_traced_session(host, line)
        assert records.read_traced_sessions(host) == [noted, asked, other]

    def test_a_place_is_known_alike_behind_the_filter_and_without(self):
        # Behind the egress filter every connection goes to the proxy:
        # where a session went is what it asked the proxy for, known as a
        # connection straight to that host is, and the proxy is no place
        proxy = "172.20.0.2"
        ask = b"CONNECT Paste.test:443 HTTP/1.1\r\nHost: Paste.test:443\r\n\r\n"
        tunnel = [
            (10.0, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
            (
                10.1,
                answer(proxy, settings.EGRESS_PORT, sequence=5000, acknowledged=1001),
                False,
            ),
            (10.2, tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001), True),
        ]
        silent = [(11.0, tcp(proxy, settings.EGRESS_PORT), True)]
        straight = [
            (9.0, dns_response("paste.test", "203.0.113.9"), False),
            (10.0, tcp("203.0.113.9", 443), True),
        ]

        def reached(frames: list, filtered: bool) -> list[str | None]:
            made = net_events.capture_events(read_parts(frames), verbose=False)
            return [net_events.reached_key(event, filtered) for event in made]

        place = net_events.destination_key("tcp", "paste.test", "203.0.113.9", 443)
        assert reached(straight, filtered=False) == [place]
        # As it opened, not by what became of it
        assert reached(tunnel, filtered=True) == [place, None]
        assert reached(silent, filtered=True) == [None]
        # A proxy a session without the filter chose is a place like any
        assert reached(tunnel, filtered=False) == [
            net_events.destination_key("tcp", None, proxy, settings.EGRESS_PORT),
            None,
        ]

        def logged(url: str, denied: bool = False) -> Event:
            request = egress_log.ProxyRequest(
                12.0, 1.0, "172.20.0.5", denied, "CONNECT", url, 500, 100
            )
            return net_events.proxy_event(request)

        let_through, refused = logged("paste.test:443"), logged("evil.test:443", True)
        assert net_events.reached_key(let_through, filtered=True) == place
        assert net_events.reached_key(refused, filtered=True) is None
        # Said new once of all that tells of it, where it was first reached
        (opened, left), said = (
            net_events.capture_events(read_parts(tunnel), False),
            set(),
        )
        net_events.say_new(
            [let_through, refused, opened, left], lambda key: True, said, filtered=True
        )
        assert said == {place}
        assert opened.notes[-1] == net_events.NEW
        assert not any("new" in other.fields for other in (let_through, refused, left))

    def test_a_place_is_one_however_a_session_writes_its_name(self):
        # What a connection asks the proxy for is the session's to write,
        # and what the proxy logs of a request is what the session sent:
        # no way of writing it has a place be another, pass for a known
        # one, or be known by a name of any length
        proxy = "172.20.0.2"

        def asked(target: bytes) -> str | None:
            ask = b"CONNECT " + target + b" HTTP/1.1\r\n\r\n"
            tunnel = [
                (10.0, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
                (10.2, tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001), True),
            ]
            made, *_ = net_events.capture_events(read_parts(tunnel), verbose=False)
            return net_events.reached_key(made, filtered=True)

        def logged(url: str, method: str = "CONNECT") -> str | None:
            line = f"12.000 5 172.20.0.5 TCP_TUNNEL/200 50 {method} {url} - - - 9"
            request = egress_log.parse_proxy_request(line.encode())
            assert request is not None
            return net_events.reached_key(net_events.proxy_event(request), True)

        def place(name: str, port: int = 443) -> str:
            return net_events.destination_key("tcp", name, "", port)

        # The dot a name can end with names the same host, and the
        # zeros a port can start with the same port
        for written in ("paste.test.:443", "paste.test:000443"):
            assert asked(written.encode()) == logged(written) == place("paste.test")
        assert asked(b"[2001:DB8::1]:443") == place("2001:db8::1")
        # The host is all there is ahead of the last colon, in what a
        # connection asks for and in the line the proxy logs of it alike,
        # and brackets come off an address alone
        for written in (
            "http://known.test/",
            "known.test#@paste.test",
            "known.test#.paste.test",
            "known.test/@paste.test",
            "[known.test",
            "[known.test]",
        ):
            target = f"{written}:443"
            assert asked(target.encode()) == logged(target) == place(written)
            assert place(written) != place("known.test")
        # What names no host or no port there is, is no place
        for nowhere in (
            ":443",
            "...:443",
            "paste.test",
            "paste.test:",
            "paste.test:x",
            "paste.test:0",
            "paste.test:65536",
            "paste.test:99999999999",
        ):
            assert asked(nowhere.encode()) is None, nowhere
            assert logged(nowhere) is None, nowhere
        # Nor digits that are not those of ASCII, or more of them than a
        # number is read from, which the log has as the session sent them
        for nowhere in ("paste.test:\u0664\u0664\u0663", f"paste.test:{'9' * 5000}"):
            assert logged(nowhere) is None, nowhere[:20]
        # A page asked of the proxy is the place its URL names, its
        # port read as one asked for is
        for page in ("http://Paste.test./x", "http://paste.test:000080/x"):
            assert logged(page, "GET") == place("paste.test", 80), page
        for nowhere in (
            "http:///x",
            "http://[@paste.test/",
            "http://.../x",
            "http://paste.test:0/",
            "http://paste.test:65536/",
            "http://paste.test:80:90/",
        ):
            assert logged(nowhere, "GET") is None, nowhere
        # Nor is what the proxy writes of a request it could not read
        assert logged("error:invalid-request", "NONE") is None
        # A name of dots alone is none, its place is known by its address
        there = "203.0.113.9"
        assert net_events.destination_key(
            "tcp", "..", there, 443
        ) == net_events.destination_key("tcp", None, there, 443)
        # A name longer than a host name can be is known by that much
        longest = len(place("n" * model_api.LONGEST_HOST))
        assert len(logged(f"http://{'n' * 20_000}.test:443/", "GET") or "") == longest

    def test_a_place_reached_through_the_proxy_and_straight_is_new_where_first(self):
        # A session behind the filter reaches what is on its own network
        # straight, and can ask the proxy for it too: its trace knows
        # what a connection asked the proxy for as the place it is, and
        # says it new on the first line that reached it
        proxy = "172.20.0.2"
        ask = f"CONNECT {proxy}:{UNNAMED} HTTP/1.1\r\n\r\n".encode()
        through = [
            (self.now + 1, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
            (
                self.now + 1.2,
                tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001),
                True,
            ),
        ]
        straight = (self.now + 2, tcp(proxy, UNNAMED), True)
        self.capture_file.write_bytes(pcap_file([*through, straight]))
        # Not the first session of the project, whose places are all new
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({"tcp usual.test 443": 1}))
        self.captured(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        events = map(json.loads, self.launch("--trace", "--json").stdout.splitlines())
        new = [
            (event.get("asked"), event["port"]) for event in events if "new" in event
        ]
        assert new == [(f"{proxy}:{UNNAMED}", settings.EGRESS_PORT)]

    def trace(self, *args: str) -> str:
        self.captured()
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        result = self.launch("--trace", *args)
        assert result.status == 0, result.stderr
        return result.stdout

    def test_the_trace_lists_what_was_reached(self):
        stdout = self.trace()
        for expected in (
            "#   captured in claude-proj from ",
            "#   tcp/https good.test (198.51.100.7):443 x1",
            "#   tcp/postgres 10.0.0.7:5432 x1",
            f"#   tcp sni.test (203.0.113.9):{UNNAMED} x1",
            "#   dns 1 names looked up",
            # The second connection that was made
            "sandbox  net         [n2] tcp/postgres 10.0.0.7:5432",
        ):
            assert expected in stdout
        assert ":8000" not in stdout
        assert ":9000" not in stdout
        assert "lookup" not in stdout

    def test_the_trace_shows_what_was_sent_other_than_by_tcp(self):
        tunnel = "a" * 50 + ".t.test"
        self.capture_file.write_bytes(
            pcap_file(
                [
                    (self.now + 1, dns_response("quic.test", "198.51.100.8"), False),
                    (
                        self.now + 2,
                        ipv4(17, "172.20.0.5", "198.51.100.8", udp(443)),
                        True,
                    ),
                    (
                        self.now + 3,
                        ipv6(6, "2001:db8::5", "2001:db8::9", tcp_header(443, 0x02)),
                        True,
                    ),
                    (self.now + 4, dns_failure(tunnel), False),
                ]
            )
        )
        stdout = self.trace()
        for expected in (
            "#   udp/https quic.test (198.51.100.8):443  1 packet, 108 B out",
            "#   tcp/https [2001:db8::9]:443 x1",
            "#   dns 1 lookups FLAGGED, see --failed",
            "sandbox  net         udp/https quic.test (198.51.100.8):443  1 packet, 108 B out",
            "sandbox  net         [n1] tcp/https [2001:db8::9]:443",
            f"sandbox  dns         lookup {tunnel} A FLAGGED: an unusually long name",
        ):
            assert expected in stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "FLAGGED" in failed
        assert "quic.test" not in failed.split("# time")[1]

    def test_verbose_adds_the_lookups(self):
        looked_up = "sandbox  dns         lookup good.test A -> 198.51.100.7"
        assert looked_up in self.trace("--verbose")

    def detailed(self, *args: str, **env: str) -> str:
        """The trace of a session that ran curl, with what the capture
        has of two connections during it and one after."""
        ok, shut = "198.51.100.7", "198.51.100.8"
        asked = b"GET /a HTTP/1.1\r\nHost: plain.test\r\n\r\n"
        packets = [
            (self.now + 2, tcp(ok, 80, sequence=1000), True),
            (self.now + 2, answer(ok, 80, sequence=5000), False),
            (self.now + 2, tcp(ok, 80, 0x18, asked, sequence=1001), True),
            (self.now + 3, tcp(ok, 80, 0x11, sequence=2501, acknowledged=25001), True),
            (self.now + 4, tcp(shut, 443), True),
            (self.now + 4, answer(shut, 443, flags=0x14), False),
            (self.now + 8, dns_failure("nope.test"), False),
            (self.now + 9, tcp(ok, 22), True),
        ]
        self.capture_file.write_bytes(pcap_file(packets))
        self.captured()
        first, last = prompts_at(self.now, self.until(self.now + 10))
        stamp = datetime.fromtimestamp
        ran: dict[str, object] = {"type": "tool_use", "id": "t1", "name": "Bash"}
        ran["input"] = {"command": "curl plain.test/a"}
        call = {"type": "assistant", "message": {"content": [ran]}}
        call["timestamp"] = stamp(self.now + 1, UTC).isoformat()
        done = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
        result = {"type": "user", "message": {"content": [done]}}
        result["timestamp"] = stamp(self.now + 5, UTC).isoformat()
        self.write_transcript("0a", [first, call, result, last])
        traced = self.launch("--trace", *args, **env)
        assert traced.status == 0, traced.stderr
        return traced.stdout

    def test_a_connection_says_how_it_went_and_during_which_call(self):
        stdout = self.detailed("--verbose")
        # The call by its number, as its own line has it
        during = "  during: [1] $ curl plain.test/a\n"
        for expected in (
            # Each connection by its number, in the order they were made:
            # one that opened as it did, during the call, then as it closed
            "[n1] tcp/http 198.51.100.7:80  opened" + during,
            "[n1] tcp/http 198.51.100.7:80  closed after 1.0s, 2 kB out, 20 kB in\n",
            "net         http GET http://plain.test/a" + during,
            "[n2] tcp/https 198.51.100.8:443  REFUSED" + during,
            "[n3] tcp/ssh 198.51.100.7:22  (no call running)\n",
            "dns         lookup nope.test A FAILED: no such name\n",
            "#   1 connections REFUSED or without an answer",
            "#   http 1 requests in the clear",
        ):
            assert expected in stdout

    def test_what_went_wrong_on_the_network_stands_out(self):
        coloured = self.detailed("--verbose", FORCE_COLOR="1")
        alert = "\x1b[1;31msandbox  "
        assert (
            alert + "net         [n2] tcp/https 198.51.100.8:443  REFUSED" in coloured
        )
        assert alert + "dns         lookup nope.test" in coloured

    def test_json_has_how_a_connection_went(self):
        events = [json.loads(line) for line in self.detailed("--json").splitlines()]
        opened, asked, closed, refused, left = (e for e in events if e["what"] == "net")
        # One that opened has a line for that and one for how it went
        assert (opened["stage"], closed["stage"]) == ("open", "outcome")
        assert closed["opened"] == opened["time"]
        assert "outcome" not in opened
        assert "bytes_out" not in opened
        assert (closed["outcome"], closed["seconds"]) == ("closed", 1.0)
        assert (closed["bytes_out"], closed["bytes_in"]) == (1500, 20000)
        # The calls it was made during are those of its opening
        assert (opened["during"], left["during"]) == (["t1"], [])
        assert "during" not in closed
        assert "stage" not in refused
        assert (asked["method"], asked["url"]) == ("GET", "http://plain.test/a")
        assert (refused["outcome"], left.get("outcome")) == ("refused", None)
        (call,) = (e for e in events if e.get("tool") == "Bash")
        assert call["id"] == "t1"
        (failed,) = (e for e in events if e["what"] == "dns")
        assert (failed["type"], failed["error"]) == ("A", "no such name")

    def test_json_has_connections_and_lookups(self):
        events = [json.loads(line) for line in self.trace("--json").splitlines()]
        # Each connection by its line as it opened, or the one line of one
        # that never did
        reached = [
            e for e in events if e["what"] == "net" and e.get("stage") != "outcome"
        ]
        assert [
            (e["protocol"], e["name"], e["address"], e["port"]) for e in reached
        ] == [
            ("tcp/https", "good.test", "198.51.100.7", 443),
            ("tcp/postgres", None, "10.0.0.7", 5432),
            ("tcp", "sni.test", "203.0.113.9", UNNAMED),
        ]
        (lookup,) = (e for e in events if e["what"] == "dns")
        assert (lookup["who"], lookup["name"]) == ("sandbox", "good.test")

    def test_the_trace_says_what_was_new_to_the_project_as_the_session_ended(self):
        # Of the three places, the project's earlier sessions were noted
        # to reach one: a name and an address are new
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({f"tcp sni.test {UNNAMED}": 1}))
        stdout = self.trace()
        new = [line for line in stdout.splitlines() if "NEW" in line]
        assert len(new) == 2
        # Each where it was first reached, as --trace --follow says it
        opened = "[n1] tcp/https good.test (198.51.100.7):443  opened  NEW for this"
        assert opened in new[0]
        assert "[n2] tcp/postgres 10.0.0.7:5432  NEW for this" in new[1]
        traced = self.launch("--trace", "--json").stdout
        events = [json.loads(line) for line in traced.splitlines()]
        marked = [(e["name"], e["address"]) for e in events if e.get("new")]
        assert marked == [("good.test", "198.51.100.7"), (None, "10.0.0.7")]
        # A fact once the session is over: what later sessions note does
        # not change it
        known.write_text(json.dumps({}))
        assert self.launch("--trace").stdout.count("NEW for this project") == 2
        known.unlink()
        assert self.launch("--trace").stdout.count("NEW for this project") == 2

    def test_a_session_noted_before_what_it_reached_new_was_says_none_new(self):
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({"tcp good.test 443": 1}))
        self.captured()
        # As the record of a launcher that noted none, or of a session
        # whose launcher ended before it could say
        lines = Path(self.host.state.traced_sessions.path)
        noted = [json.loads(line) for line in lines.read_text().splitlines()]
        assert [line.get("new") for line in noted] == [None, unittest.mock.ANY]
        lines.write_text(json.dumps(noted[0]) + "\n")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert "NEW" not in self.launch("--trace").stdout


class SessionEndTest(LauncherTest):
    """What is done once a session is over, the session run through
    named_session in this process with each step noted as it is taken:
    what is said of it (its digest), its end noted, the maker of the views
    told it is over."""

    @pytest.fixture(autouse=True)
    def steps_noted(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        self.steps: list[str] = []
        # Whether the record had what the session reached new as its end
        # was noted
        self.new_by_its_end = False
        digest, note_end, over = cli.report_session, cli.note_end, Maker.over

        def digested(*args: Any, **kwargs: Any) -> None:
            self.steps.append("digest")
            digest(*args, **kwargs)

        def ended(*args: Any) -> None:
            self.steps.append("end")
            traced = records.read_traced_sessions(self.host)
            self.new_by_its_end = any(session.new for session in traced)
            note_end(*args)

        def told(maker: Maker) -> None:
            self.steps.append("maker")
            over(maker)

        monkeypatch.setattr(cli, "report_session", digested)
        monkeypatch.setattr(cli, "note_end", ended)
        monkeypatch.setattr(Maker, "over", told)

    def ended(self, **env: str) -> int:
        """Run a session of the project, with the settings of a launch of
        the harness (see LauncherTest.launch) and those of env. Its exit
        status."""
        environ = {
            **FOLDS_CASE,
            "CLAUDE_AIRLOCK_DASHBOARD": "0",
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_PROC_LOG": "0",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            **env,
        }
        launch = settings.load_settings(environ, os.devnull)
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        ending = Ending("claude-proj")
        return cli.named_session(plan, "claude-proj", ending, DOCKERS_OWN, Reach.OPEN)

    def test_a_session_is_said_of_before_its_end_is_noted_and_the_maker_told(self):
        assert self.ended() == 0
        assert self.steps == ["digest", "end", "maker"]

    def test_a_session_whose_recorder_failed_is_not_said_of_and_still_ends(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # One that fails on its way out, a full disk: what the session's
        # records hold is not whole
        @contextlib.contextmanager
        def failing(*_: object) -> Iterator[None]:
            yield
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(cli, "login_shared", failing)
        with pytest.raises(OSError, match="No space left on device"):
            self.ended()
        assert self.steps == ["end", "maker"]

    def test_what_a_session_reached_new_is_noted_before_its_end(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The views of a session's conversation are made once its end is
        # noted: what was new to the project is in the record by then
        capture = self.work / "capture.pcap"
        capture.write_bytes(sample_capture(time.time()))
        monkeypatch.setenv("FAKE_CAPTURE", str(capture))
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({"tcp good.test 443": 1}))
        assert self.ended(CLAUDE_AIRLOCK_NET_LOG="1") == 0
        assert self.new_by_its_end


class EgressLogTest(LauncherTest):
    """The egress proxy's log: read within bounds, and kept within its
    limit for as long as a filtered session adds to it."""

    @pytest.fixture(autouse=True)
    def access_log(self, sandbox: None) -> None:
        self.log = self.work / "access.log"
        self.lines = [
            f"{1000 + n}.000 0 172.20.0.5 TCP_DENIED/403 9 CONNECT n{n}.test:443 - -\n"
            for n in range(40)
        ]
        self.log.write_text("".join(self.lines[20:]))
        self.rotated = self.work / "access.log.0"
        self.rotated.write_text("".join(self.lines[:20]))

    def end_of_log(self, most: int) -> subprocess.CompletedProcess:
        """What the proxy's container would give of the log."""
        script = egress_log.end_of_log(str(self.log), most)
        return subprocess.run(["sh", "-c", script], capture_output=True, check=False)

    def test_no_more_than_the_end_of_the_log_is_read(self):
        whole = "".join(self.lines).encode()
        assert self.end_of_log(len(whole) + 1).stdout == whole
        # The end of the two files together, the rotated one first
        most = len(whole) // 2 + 30
        assert self.end_of_log(most).stdout == whole[-most:]
        self.rotated.unlink()
        assert self.end_of_log(len(whole)).stdout == self.log.read_bytes()
        self.log.unlink()
        assert self.end_of_log(len(whole)).returncode != 0

    def test_the_proxy_is_asked_for_no_more_than_is_read(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with unittest.mock.patch.dict(os.environ, {"FAKE_ACCESS_LOG": str(self.log)}):
            requests = egress_log.logged_requests()
        assert requests is not None
        assert [request.host for request in requests] == [
            f"n{n}.test" for n in range(20, 40)
        ]
        (asked,) = (call for call in self.calls() if call[0] == "exec")
        assert asked[-1].endswith(f"| tail -c {egress_log.MOST_READ + 1}")
        # As the user that owns the log, root there has not the
        # capabilities it would take to read it
        assert asked[:3] == ["exec", "--user=proxy", "claude-egress-proxy"]
        assert capsys.readouterr().err == ""

    def test_a_log_longer_than_is_read_is_said_to_be(
        self, capsys: pytest.CaptureFixture[str]
    ):
        most = len("".join(self.lines)) // 2 + 30
        # A byte more than is read is asked for, which tells
        given = self.end_of_log(most + 1).stdout
        with unittest.mock.patch.object(egress_log, "MOST_READ", most):
            read = egress_log._whole(given).decode()
            assert egress_log._whole(given[1:]) == given[1:]
        # From the first line that is all there
        assert read.splitlines(keepends=True) == self.lines[-len(read.splitlines()) :]
        assert 15 < len(read.splitlines()) < 25
        said = capsys.readouterr().err
        assert said.count("the egress proxy's log is longer than") == 1

    def test_what_was_logged_since_is_read_a_bounded_piece_at_a_time(self):
        logged = self.log.read_bytes()

        def since(*offset: str, most: int = 10**6) -> bytes:
            script = egress_log.log_since(most)
            asked = ["sh", "-c", script, "sh", str(self.log), *offset]
            return subprocess.run(asked, capture_output=True, check=True).stdout

        assert since() == f"{len(logged)}\n".encode()
        assert since("100") == b"100\n" + logged[100:]
        assert since("100", most=250) == b"100\n" + logged[100:350]
        # Rotated since: from its start
        assert since(str(len(logged) + 5), most=250) == b"0\n" + logged[:250]

        with (
            unittest.mock.patch.object(egress_log, "MOST_READ", 250),
            unittest.mock.patch.object(egress_log, "docker_bytes") as given,
        ):
            given.return_value = b"100\n" + logged[100:350]
            offset, requests = egress_log.logged_since(100)
            # As the user that owns the log, see the read of its end
            assert given.call_args.args[:3] == (
                "exec",
                "--user=proxy",
                "claude-egress-proxy",
            )
            # As far as the last line that is all there
            assert offset == 100 + logged[100:350].rfind(b"\n") + 1
            assert len(requests) == logged[100:offset].count(b"\n") - 1
            # What is no line at all is passed over, not asked for again
            given.return_value = b"100\n" + b"x" * 250
            assert egress_log.logged_since(100) == (350, [])
            given.return_value = b"100\n" + b"x" * 249
            assert egress_log.logged_since(100) == (100, [])

    def test_where_it_is_mounted_it_is_read_as_in_the_proxys_container(self):
        # As the dashboard reads it, from its volume: what the script of
        # logged_since gives, at its end, past a place, and rotated since
        logged = self.log.read_bytes()
        path = str(self.log)
        with (
            unittest.mock.patch.object(egress_log, "MOST_READ", 250),
            unittest.mock.patch.object(egress_log, "docker_bytes") as given,
        ):
            for offset in (None, 100, len(logged) + 5):
                asked = [] if offset is None else [str(offset)]
                script = ["sh", "-c", egress_log.log_since(250), "sh", path, *asked]
                given.return_value = subprocess.run(
                    script, capture_output=True, check=True
                ).stdout
                mounted = egress_log.logged_since_in(path, offset)
                assert mounted == egress_log.logged_since(offset)
            # Without docker
            assert given.call_count == 3
        assert egress_log.logged_since_in(f"{path}.none", 0) is None

    def test_where_it_is_mounted_its_end_is_read_as_the_proxys_shell_reads_it(self):
        # As a trace in the dashboard reads it, from its volume: what
        # end_of_log gives, marked, of both files cut anywhere, of the
        # current one alone, and none without it
        whole = len("".join(self.lines))
        current = self.log.stat().st_size
        path = str(self.log)

        def shell(most: int) -> bytes | None:
            script = egress_log.end_of_log(path, most, marked=True)
            ran = subprocess.run(["sh", "-c", script], capture_output=True, check=False)
            return ran.stdout if ran.returncode == 0 else None

        for most in (10, current, current + 1, current + 75, whole, whole + 10):
            assert egress_log._end_in(path, most) == shell(most)
        self.rotated.unlink()
        assert egress_log._end_in(path, whole) == shell(whole) == self.log.read_bytes()
        with unittest.mock.patch.object(egress_log, "docker") as asked:
            read = egress_log.proxy_log(mounted=path)
        assert asked.call_count == 0
        assert (len(read.requests), read.shortened) == (20, False)
        self.log.unlink()
        assert egress_log._end_in(path, whole) is shell(whole) is None
        assert egress_log.raw_log(mounted=path) is None

    def test_a_trace_reads_the_log_where_the_host_has_it_mounted(self):
        # As the dashboard's traces do: a filtered session's requests
        # while it runs, without docker
        session = records.TracedSession(
            "claude-proj", str(self.project), 1010.0, "172.20.0.5"
        )
        mounted = dataclasses.replace(self.host, egress_log=str(self.log))
        with unittest.mock.patch.object(egress_log, "docker") as asked:
            recorded = Recorded(mounted, [session], 1010.0, 1030.0)
            made = [request.url for request, _ in recorded.requests or []]
        assert asked.call_count == 0
        # Of the rotated file too
        assert made == [f"n{n}.test:443" for n in range(10, 31)]

    def test_a_log_that_was_rotated_says_so_ahead_of_what_it_holds(self):
        whole = "".join(self.lines).encode()
        script = egress_log.end_of_log(str(self.log), len(whole), marked=True)

        def given(_stderr: int | None = None, _mounted: str | None = None) -> bytes:
            asked = ["sh", "-c", script]
            return subprocess.run(asked, capture_output=True, check=True).stdout

        assert given() == b"# rotated\n" + whole
        with unittest.mock.patch.object(egress_log, "raw_log", given):
            read = egress_log.proxy_log()
        assert (len(read.requests), read.shortened) == (40, True)
        assert read.begins == 1000.0
        # One that was not holds all that was logged, as far as is known
        self.rotated.unlink()
        assert given() == self.log.read_bytes()
        with unittest.mock.patch.object(egress_log, "raw_log", given):
            read = egress_log.proxy_log()
        assert (len(read.requests), read.shortened, read.begins) == (20, False, None)

    def test_a_line_is_told_apart_by_the_whitespace_of_ascii_alone(self):
        # A URL the session wrote with what text takes for a space or for
        # the end of a line: the line says how much was sent all the same
        logged = b"".join(
            b"1000.000 50 172.20.0.5 TCP_MISS/200 9 POST http://up.test/a"
            + odd.encode()
            + b"b - HIER_DIRECT/192.0.2.1 text/plain 3000059\n"
            for odd in map(chr, (0xA0, 0x2028, 0x85, 0x1C, 0x3000))
        )
        with unittest.mock.patch.object(egress_log, "raw_log", lambda *_: logged):
            read = egress_log.proxy_log()
        assert [(r.method, r.sent) for r in read.requests] == [("POST", 3000059)] * 5
        with unittest.mock.patch.object(
            egress_log, "docker_bytes", return_value=b"0\n" + logged
        ):
            _, requests = egress_log.logged_since(0)
        assert [request.sent for request in requests] == [3000059] * 5
        (first, *_) = logged.split(b"\n")
        url = f"http://up.test/a{chr(0xA0)}b"
        assert egress_log.parse_proxy_request(first).url == url

    def test_a_request_is_of_the_session_it_began_in(self):
        # A tunnel is logged as it closes: one of a session that ended,
        # logged once the next was given its address, is still the first's
        address = "172.20.0.5"
        first = records.TracedSession("one", "/p", 100.0, address, until=200.0)
        second = records.TracedSession("two", "/p", 200.0, address)
        logged = [
            egress_log.parse_proxy_request(
                f"{ended:.3f} {lasted} {address} TCP_TUNNEL/200 9 CONNECT"
                f" {name}.test:443 - -".encode()
            )
            for ended, lasted, name in (
                (250, 100_000, "old"),
                (260, 5000, "new"),
                # Begun a moment before the first started, by the clock
                # of the proxy, which is not the launcher's
                (100.05, 100, "early"),
            )
        ]
        for sessions in ([first, second], [second, first]):
            made = egress_log.requests_made(logged, sessions, 0.0, 1000.0)
            assert [(request.host, by.name) for request, by in made] == [
                ("old.test", "one"),
                ("new.test", "two"),
                ("early.test", "one"),
            ]
        # And of the time it was open in
        assert list(egress_log.requests_made(logged[:1], [first], 260.0, 1e3)) == []

    def rotations(self) -> list[list[str]]:
        return [call for call in self.calls() if "squid -k rotate" in call[-1]]

    def test_the_log_is_kept_within_its_limit_while_a_filtered_session_runs(self):
        often = unittest.mock.patch.object(egress_proxy, "ROTATE_EVERY", 0.1)
        address_given = unittest.mock.patch.dict(os.environ, {"FAKE_IP": "172.20.0.5"})
        session = ("claude-proj", "claude-proj")
        # Not for a session the proxy logs nothing of
        unfiltered = settings.Settings(net_filter=False)
        recorded = address.session_address_recorded(unfiltered, self.host, *session)
        with often, address_given, recorded:
            time.sleep(0.4)
        assert self.rotations() == []
        filtered = settings.Settings(net_filter=True)
        recorded = address.session_address_recorded(filtered, self.host, *session)
        with often, address_given, recorded:
            deadline = time.monotonic() + 20
            while len(self.rotations()) < 3 and time.monotonic() < deadline:
                time.sleep(0.05)
        # Again and again for as long as it runs, when over the limit
        assert len(self.rotations()) >= 3
        assert f"-gt {egress_proxy.EGRESS_LOG_LIMIT} ]" in self.rotations()[0][-1]

    def test_two_launchers_have_the_log_rotated_once(self):
        # Squid rotates once told, not as it is: a second launcher
        # that looked in between would find the log still over the limit,
        # and a second rotation drop the full one just rotated out
        both = [
            threading.Thread(target=egress_proxy.rotate_access_log, args=(self.host,))
            for _ in range(2)
        ]
        for each in both:
            each.start()
        for each in both:
            each.join(10)
        assert len(self.rotations()) == 1
        # Again once ROTATE_EVERY is past, by whichever launcher
        with unittest.mock.patch.object(egress_proxy, "ROTATE_EVERY", 0.0):
            egress_proxy.rotate_access_log(self.host)
        assert len(self.rotations()) == 2

    def test_a_session_is_known_by_every_address_it_was_given(self):
        # On a daemon that gives its networks IPv6 too a session has an
        # address of each kind, and asks the proxy from the one it likes
        began = time.time()
        self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5 FD00:0:0::5")
        sessions = records.recorded_sessions(self.host, began - 1, time.time() + 1)
        assert [(session.name, session.ip) for session in sessions] == [
            ("claude-proj", "172.20.0.5"),
            ("claude-proj", "fd00::5"),
        ]
        callers = {
            "172.20.0.5": "four",
            "fd00::5": "six",
            "fd00:0:0:0::5": "six-written-long",
            "fd00::9": "theirs",
        }
        # Asked once the session had started, however long that took
        asked = time.time()
        logged = [
            egress_log.parse_proxy_request(
                f"{asked:.3f} 0 {caller} TCP_DENIED/403 9 CONNECT {name}.test:443 - -".encode()
            )
            for caller, name in callers.items()
        ]
        made = egress_log.requests_made(logged, sessions, began - 1, asked + 60)
        assert [request.host for request, _ in made] == [
            "four.test",
            "six.test",
            "six-written-long.test",
        ]


class ProxySummaryTest:
    def test_what_was_asked_of_the_proxy_is_named_the_refused_first(self):
        def logged(name: str, denied: bool) -> egress_log.ProxyRequest:
            how = "TCP_DENIED/403" if denied else "TCP_TUNNEL/200"
            line = f"1.000 0 172.20.0.5 {how} 9 CONNECT {name}:443 - -"
            request = egress_log.parse_proxy_request(line.encode())
            assert request is not None
            return request

        refused = [logged(f"r{n}.test", denied=True) for n in range(55)]
        let_through = [logged(f"a{n}.test", denied=False) for n in range(10)]
        lines = net_events._proxy_summary([*let_through, *refused], [])
        named = [line for line in lines if line.startswith("  DENIED")]
        assert len(named) == net_events.MOST_HEADED
        assert lines[-1] == (
            "  and 15 more asked for, 5 of them refused, each in the trace"
        )


class CaptureSidecarEndedTest(LauncherTest):
    """How the capture's sidecar ended, as docker says before it is
    stopped, on the line its capture is noted with: one that ended by
    itself does not read as a capture of the whole session."""

    @pytest.fixture(autouse=True)
    def capture_file_made(self, sandbox: None) -> None:
        self.now = time.time()
        self.capture_file = self.work / "capture.pcap"
        self.capture_file.write_bytes(sample_capture(self.now))

    def captured(self, ended: dict | None) -> records.TracedSession:
        """The line of a captured session whose sidecar docker says is
        so, none for one docker does not answer of."""
        self.launch(
            session="sleep 0.5",
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            FAKE_SIDECAR_ENDED=json.dumps({"capture": ended}),
        )
        (line,) = records.read_traced_sessions(self.host)
        assert line.capture
        return line

    def test_a_sidecar_that_ended_by_itself_is_noted_so(self):
        finished = datetime.fromtimestamp(int(self.now), UTC).isoformat()
        ended = {
            "Status": "exited",
            "Running": False,
            "ExitCode": 137,
            "OOMKilled": True,
            "FinishedAt": finished.replace("+00:00", ".5Z"),
        }
        line = self.captured(ended)
        assert line.how_ended == "out of memory"
        assert line.ended_early is not None
        assert line.ended_with_session is None

    def test_a_sidecar_that_ran_until_it_was_stopped_is_not(self):
        line = self.captured({})
        assert (line.ended_early, line.how_ended) == (None, "")

    def test_a_sidecar_docker_could_not_be_asked_of_is_not_known_to_have_run(self):
        line = self.captured(None)
        assert line.ended_early is None
        assert line.how_ended == sidecar.NOT_ASKED

    def test_a_lost_capture_says_how_its_sidecar_ended(self):
        # What ended the sidecar may be what lost the capture
        self.capture_file.unlink()
        finished = datetime.fromtimestamp(int(self.now), UTC).isoformat()
        ended = {
            "Status": "exited",
            "Running": False,
            "ExitCode": 1,
            "OOMKilled": False,
            "FinishedAt": finished.replace("+00:00", "Z"),
        }
        self.launch(
            session="sleep 0.5",
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            FAKE_SIDECAR_ENDED=json.dumps({"capture": ended}),
        )
        (line,) = records.read_traced_sessions(self.host)
        assert (line.capture, line.capture_lost) == ("", True)
        assert line.ended_early is not None
        assert line.how_ended
