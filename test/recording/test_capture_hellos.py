#!/usr/bin/env python3
"""What a capture tells of the names connections ask for: of a proxy, and in
their hellos, held against the lookups."""

from __future__ import annotations

import struct
import time
import unittest.mock

from capture_harness import ConnectedTest
from packets import (
    UNNAMED,
    asked_for,
    client_hello,
    dns_message_of,
    dns_over,
    dns_query,
    dns_response,
    pcap_file,
    read_parts,
    tcp,
)

from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net import lookups as lookups_module
from claude_airlock.recording.net import payloads, pcap
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.report import layout
from claude_airlock.report.records import net_events


class HellosTest(ConnectedTest):
    """What a connection asked a proxy for, and whether its hello asks
    for the name it was reached by."""

    PROXY = "172.20.0.2"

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
