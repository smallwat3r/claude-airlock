#!/usr/bin/env python3
"""What a capture tells of the connections in it."""

from __future__ import annotations

import json
import unittest.mock
from datetime import datetime

import pytest
from capture_harness import ConnectedTest
from packets import (
    UNNAMED,
    answer,
    client_hello,
    dns_response,
    ipv4,
    knock,
    pcap_file,
    read_parts,
    taken_up,
    tcp,
    udp,
)

from claude_airlock.recording.net import payloads, pcap
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.recording.proc import processes
from claude_airlock.report import layout
from claude_airlock.report.records import net_events
from claude_airlock.report.records.predicates import part_of


class ToldOfConnectionsTest(ConnectedTest):
    """What a capture tells of a connection besides where it went: who
    made it, what is spoken on it, and how much it carried."""

    THEM = "172.20.0.9"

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
