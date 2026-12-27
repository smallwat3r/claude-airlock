#!/usr/bin/env python3
"""Reading a capture file, and the part of a capture that has the latest of
it."""

from __future__ import annotations

import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest.mock
from datetime import datetime
from pathlib import Path

import pytest
from packets import (
    UNNAMED,
    answer,
    client_hello,
    dns_failure,
    dns_message_of,
    dns_query,
    dns_response,
    ipv4,
    ipv6,
    pcap_file,
    read_parts,
    sample_capture,
    segment,
    tcp,
    tcp_header,
    udp,
)

from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net import lookups as lookups_module
from claude_airlock.recording.net import payloads, pcap
from claude_airlock.recording.net.pcap_file import (
    PCAP_READ_SIZE,
    Ended,
    PcapReader,
    ring_joined,
)
from claude_airlock.recording.reader import NotThis
from claude_airlock.report.records import net_events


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
