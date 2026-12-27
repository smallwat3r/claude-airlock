#!/usr/bin/env python3
"""The lookups of a capture, and what else it has that is not TCP."""

from __future__ import annotations

import socket
import struct
import tempfile
import unittest.mock
from pathlib import Path

import pytest
from packets import (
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
    lookups_under,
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
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.report.records import net_events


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
