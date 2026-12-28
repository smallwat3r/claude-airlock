#!/usr/bin/env python3
"""What a session sends to the model's API as the capture sees it, and
the requests it says it made placed next to that: which upload each was
in, on which connection, and the uploads no request accounts for."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import pytest
from harness import LauncherTest, prompts_at
from packets import (
    UNNAMED,
    answer,
    asked_for,
    dns_response,
    ipv4,
    ipv6,
    pcap_file,
    tcp,
    tcp_header,
    udp,
)

from claude_airlock.budget import Budget
from claude_airlock.events import Event, Kind, Stage
from claude_airlock.recording import api_calls, old_records, records
from claude_airlock.recording.net import answers, model_api, pcap, uploads
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.recording.procwatch import Secrets
from claude_airlock.report import digest, follow, rounds, tails
from claude_airlock.report.layout import Layout, json_time
from claude_airlock.report.records import api_events, net_events, wire
from claude_airlock.report.records.links import Links
from claude_airlock.report.records.net_events import capture_events
from claude_airlock.report.records.noted import noted_events
from claude_airlock.report.records.predicates import part_of
from claude_airlock.report.records.recorded import Recorded

API = "160.79.104.10"
CONTAINER = "claude-proj"
# The connection the packets of tcp() are of
KEY = (40443, API, 443)
# What a connection to the port of HTTPS begins with, a hello of TLS: the
# first bytes sent on one are read for what it speaks
HELLO = b"\x16\x03\x01\x00\x00\x01"
type Frames = list[tuple[float, bytes, bool]]


def filled(length: int, start: bytes = HELLO) -> bytes:
    """So many bytes to send, beginning as a connection does."""
    return (start + b"x" * length)[:length]


def sent(when: float, length: int, sequence: int, port: int = 443) -> Frames:
    """The packets of something sent to the model's API in one go, from
    a place in the stream of its connection."""
    frames: Frames = []
    at = 0
    while at < length:
        some = min(10_000, length - at)
        packet = tcp(API, port, 0x18, filled(some), sequence=sequence + at)
        frames.append((when + len(frames) * 0.001, packet, True))
        at += some
    return frames


def opened(when: float, port: int = 443) -> Frames:
    """What starts a connection to the model's API, and the answer."""
    return [(when, tcp(API, port), True), (when + 0.01, answer(API, port), False)]


def a_lot(when: float, megabytes: int, port: int) -> Frames:
    """Much sent to the model's API in one go, as the capture counts it by
    the sequence numbers: a packet of every 10 MB, those between missed."""
    return [
        (
            when + at * 0.1,
            tcp(API, port, 0x18, filled(10_000), sequence=1 + at * 10_000_000),
            True,
        )
        for at in range(megabytes // 10 + 1)
    ]


def came(when: float, length: int, sequence: int, port: int = 443) -> Frames:
    """The packets of something the model's API sent back in one go,
    from a place in what it sends on its connection."""
    frames: Frames = []
    at = 0
    while at < length:
        some = min(1_000, length - at)
        packet = answer(API, port, 0x18, sequence + at, payload=b"y" * some)
        frames.append((when + len(frames) * 0.001, packet, False))
        at += some
    return frames


def request(asked: float, length: int, **more: object) -> Event:
    """A request as it is noted, written out at a time and so long."""
    said = {"t": asked + 3, "session": CONTAINER, "asked": asked, "sent": length}
    event = api_events.call_event({"answered": True, **said, **more})
    assert event is not None
    return event


# Addresses outside those Anthropic publishes for its API
ELSEWHERE, OTHER = "198.51.100.9", "198.51.100.7"


def looked_up(when: float, name: str, address: str) -> Frames:
    """A lookup Docker's resolver answered with an address: the query and
    the answer, as a capture has them."""
    said = dns_response(name, address)
    query = asked_for(said)
    assert query is not None
    return [(when, query, False), (when, said, False)]


def sent_to(address: str, when: float, length: int, sequence: int = 1) -> Frames:
    """So much sent to an address in one go, as sent sends to the API."""
    frames: Frames = []
    for at in range(0, length, 10_000):
        some = filled(min(10_000, length - at))
        packet = tcp(address, 443, 0x18, some, sequence=sequence + at)
        frames.append((when + len(frames) * 0.001, packet, True))
    return frames


class WireTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def a_moment(self, sandbox: None) -> None:
        # A whole second, the times of a capture are written to a millionth
        self.now = float(int(time.time()))

    def captured(
        self,
        main: Frames,
        sent_to_the_model: Frames | None,
        sent_elsewhere: Frames | None = None,
        came_back: Frames | None = None,
        cut: bool = False,
    ) -> pcap.Capture:
        """What a capture of those packets says, with the part of what
        was sent to the model, that of what was sent anywhere else and
        that of what the model sent back, unless there is none. With cut,
        the first of those without the end of its last packet."""
        directory = Path(self.cleanup.enter_context(tempfile.TemporaryDirectory()))
        file = directory / "c.pcap"
        file.write_bytes(pcap_file(main, asked=False))
        parts = (
            (uploads.UPLOADS_PART, sent_to_the_model),
            (uploads.ELSEWHERE_PART, sent_elsewhere),
            (answers.ANSWERS_PART, came_back),
        )
        for name, frames in parts:
            if frames is not None:
                part = directory / f"c.pcap.{name}"
                written = pcap_file(frames, asked=False)
                part.write_bytes(written[:-5] if cut else written)
                cut = False
        return capture_module.read_parts(file)

    def test_what_is_sent_without_a_pause_is_one_upload(self):
        now = self.now
        frames = [
            *sent(now, 25_000, 1),
            # After a pause, the next one
            *sent(now + 2, 8_000, 25_001),
            # And what keeps the connection going in between is none of
            # the length of a request
            *sent(now + 5, 40, 33_001),
        ]
        found = self.captured(opened(now - 1), frames).uploads.all
        assert [(upload.sent, upload.sized) for upload in found] == [
            (25_000, True),
            (8_000, True),
            (40, False),
        ]
        assert [upload.key for upload in found] == [KEY] * 3
        assert (found[0].began, found[0].ended) == (now, now + 0.002)

    def test_a_packet_sent_again_is_not_counted_twice(self):
        now = self.now
        again = sent(now + 0.1, 10_000, 1)
        frames = [*sent(now, 20_000, 1), *again, *sent(now + 0.2, 5_000, 20_001)]
        (upload,) = self.captured(opened(now - 1), frames).uploads.all
        assert upload.sent == 25_000

    def test_a_packet_the_capture_missed_is_counted_by_the_next(self):
        now = self.now
        whole = sent(now, 30_000, 1)
        (upload,) = self.captured(opened(now - 1), [whole[0], whole[2]]).uploads.all
        assert upload.sent == 30_000

    def test_another_connection_from_the_same_port_starts_anew(self):
        now = self.now
        frames = [*sent(now, 5_000, 1), *sent(now + 60, 6_000, 3_000_000_000)]
        first, second = self.captured(opened(now - 1), frames).uploads.all
        assert (first.sent, second.sent) == (5_000, 6_000)
        # Wherever its stream starts, before where the last one got to too
        frames = [*sent(now, 5_000, 3_000_000_000), *sent(now + 60, 6_000, 1)]
        first, second = self.captured(opened(now - 1), frames).uploads.all
        assert (first.sent, second.sent) == (5_000, 6_000)

    def test_each_connection_has_its_own_uploads(self):
        now = self.now
        frames = [*sent(now, 5_000, 1), *sent(now + 0.0005, 7_000, 1, port=8443)]
        found = self.captured(opened(now - 1), sorted(frames)).uploads
        assert sorted(upload.sent for upload in found.all) == [5_000, 7_000]
        # Counted of each connection alone
        assert found.sized_on(KEY, now - 1, now + 1) == 1
        assert found.sized_on(KEY, now + 0.0001, now + 1) == 0

    def test_only_what_the_session_sends_is_an_upload(self):
        back = ipv4(6, API, "172.20.0.5", tcp_header(40443, 0x18, 443) + b"y" * 900)
        capture = self.captured(opened(self.now), [(self.now + 1, back, False)])
        assert capture.uploads.all == []
        assert capture.part_packets[uploads.UPLOADS_PART] == 1

    def test_the_part_takes_what_is_sent_to_the_model_and_nothing_else(self):
        if not shutil.which("tcpdump"):
            pytest.skip("no tcpdump here")
        elsewhere, unsampled = "198.51.100.7", (3 << 30) + 65536
        v6 = tcp_header(443, 0x18) + b"x" * 50
        wanted = [
            tcp(API, 443, 0x18, b"x" * 1400, sequence=unsampled),
            tcp("160.79.105.200", 443, 0x10, b"x", sequence=unsampled),
            ipv6(6, "fd00::5", "2607:6bc0::10", v6),
        ]
        others = [
            (tcp(API, 443, 0x10, b"", sequence=unsampled), True),
            (tcp(API, 443), True),
            (tcp(elsewhere, 443, 0x18, b"x" * 1400, sequence=unsampled), True),
            (tcp("160.79.106.1", 443, 0x18, b"x" * 10, sequence=unsampled), True),
            (ipv4(17, "172.20.0.5", API, udp(443)), True),
            (ipv6(6, "fd00::5", "2001:db8::1", v6), True),
            (ipv6(6, "fd00::5", "2607:6bc0::10", tcp_header(443, 0x10)), True),
            # What the model's API sends back
            (ipv4(6, API, "172.20.0.5", tcp_header(40443, 0x18, 443) + b"y"), False),
        ]
        frames = [(1.0 + at, packet, True) for at, packet in enumerate(wanted)]
        frames += [(50.0 + at, *other) for at, other in enumerate(others)]
        parts = {part.name: part for part in capture_module.PARTS}
        to_the_model = parts[uploads.UPLOADS_PART]
        elsewhere = parts[uploads.ELSEWHERE_PART]
        taken = {}
        with tempfile.TemporaryDirectory() as directory:
            whole, kept = Path(directory, "all.pcap"), Path(directory, "kept.pcap")
            whole.write_bytes(pcap_file(frames, link_type=113, asked=False))
            for part in (to_the_model, elsewhere):
                subprocess.run(
                    ["tcpdump", "-r", str(whole), "-w", str(kept), part.filter],
                    check=True,
                    capture_output=True,
                )
                taken[part.name] = [
                    frame[16:] for _, _, frame in PcapReader().feed(kept.read_bytes())
                ]
        assert taken[to_the_model.name] == wanted
        # And the other part what carries something to anywhere else: to
        # an address next to the model's too, and never what comes back
        # or goes to the model
        assert taken[elsewhere.name] == [others[2][0], others[3][0], others[5][0]]

    def test_the_part_is_kept_next_to_the_capture_of_its_session(self):
        main, part = self.work / "capture.pcap", self.work / "uploads.pcap"
        main.write_bytes(pcap_file(opened(self.now), asked=False))
        part.write_bytes(pcap_file(sent(self.now + 1, 9_000, 1), asked=False))
        result = self.launch(
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(main),
            FAKE_CAPTURE_UPLOADS=str(part),
        )
        assert result.status == 0, result.stderr
        # Taken of every session that is captured, with its headers alone
        sidecar = result.sidecar("claude-proj.capture")
        assert sidecar[-4:-2] == [
            capture_module.UPLOADS_FILTER,
            capture_module.ELSEWHERE_FILTER,
        ]
        for started in (
            'tcpdump $common -s 160 -c 100000 -w /uploads.pcap "${6}" &\nuploads=$!\n',
            (
                'tcpdump $common -s 160 -c 100000 -w /elsewhere.pcap "${7}" &'
                "\nelsewhere=$!\n"
            ),
        ):
            assert started in capture_module.CAPTURE_SCRIPT
        (kept,) = Path(self.host.state.captures_dir).glob(
            f"*.pcap.{uploads.UPLOADS_PART}"
        )
        (upload,) = capture_module.read_parts(kept.with_suffix("")).uploads.all
        assert upload.sent == 9_000
        # And goes with it when it is let go of
        kept.with_suffix("").unlink()
        old_records.let_go_of_old_records(self.host, 30)
        assert not kept.exists()

    def test_a_request_is_placed_in_the_upload_that_carried_it(self):
        now = self.now
        capture = self.captured(
            opened(now - 30), [*sent(now, 80_000, 1), *sent(now + 9, 81_000, 80_001)]
        )
        first, second = request(now - 0.2, 79_500), request(now + 8.9, 80_600)
        placer, seen = wire.Wire(), wire.Sent(capture, links=Links())
        placer.place(first, seen)
        placer.place(second, seen)
        # By the number of its upload: of its connection, then which of
        # the uploads over that
        assert first.notes == ["wire: [n1.1] 80 kB"]
        assert second.notes == ["wire: [n1.2] 81 kB"]
        assert first.fields["wire"] == {
            "address": API,
            "port": 443,
            "source_port": 40443,
            "at": now,
            "seconds": 0.007,
            "bytes": 80_000,
            "shared": False,
            "opened": now - 30,
        }
        assert placer.unaccounted(wire.Sent(capture)) == []

    def test_two_requests_sent_at_once_are_in_one_upload(self):
        now = self.now
        capture = self.captured(opened(now - 30), sent(now, 130_000, 1))
        claudes, subagents = request(now - 0.1, 90_000), request(now, 39_000)
        placer = wire.Wire()
        placer.place(claudes, wire.Sent(capture))
        placer.place(subagents, wire.Sent(capture))
        assert claudes.notes == ["wire: [n1.1] 130 kB"]
        assert subagents.notes == ["wire: with another request in [n1.1] 130 kB"]
        assert subagents.fields["wire"]["shared"] is True

    def test_a_request_takes_the_upload_of_its_length_not_the_nearest(self):
        now = self.now
        frames = [*sent(now, 300, 1), *sent(now + 1, 60_000, 301)]
        capture = self.captured(opened(now - 30), frames)
        asked = request(now - 0.1, 59_000)
        wire.Wire().place(asked, wire.Sent(capture))
        assert asked.fields["wire"]["bytes"] == 60_000

    def test_a_request_no_upload_was_seen_for_is_said_to_have_none(self):
        now = self.now
        capture = self.captured(opened(now - 30), sent(now, 60_000, 1))
        placer = wire.Wire()
        # Long before, and at the time of an upload a tenth its length
        early, large = request(now - 300, 59_000), request(now, 600_000)
        placer.place(early, wire.Sent(capture))
        placer.place(large, wire.Sent(capture))
        for event in (early, large):
            assert event.notes == [wire.NOT_SEEN]
            assert event.fields["wire"] is None
        (left,) = placer.unaccounted(wire.Sent(capture))
        assert left.sent == 60_000

    def test_nothing_is_said_of_a_capture_without_that_part(self):
        now = self.now
        asked = request(now, 59_000)
        wire.Wire().place(asked, wire.Sent(self.captured(opened(now - 30), None)))
        assert asked.notes == []
        assert "wire" not in asked.fields
        # Nor of a request that does not say when it was written out
        unknown = api_events.call_event({"t": now, "session": CONTAINER, "sent": 5})
        seen = wire.Sent(self.captured(opened(now), sent(now, 60_000, 1)))
        wire.Wire().place(unknown, seen)
        assert unknown.notes == []

    def test_nothing_is_said_missing_of_a_part_that_stopped(self):
        now = self.now
        capture = self.captured(opened(now - 30), sent(now, 60_000, 1))
        capture.part_packets[uploads.UPLOADS_PART] = capture_module.PACKET_LIMIT
        asked = request(now + 100, 59_000)
        wire.Wire().place(asked, wire.Sent(capture))
        assert asked.notes == []

    def test_a_connection_says_how_many_uploads_went_over_it(self):
        now = self.now
        frames = [
            *sent(now, 60_000, 1),
            *sent(now + 5, 61_000, 60_001),
            *sent(now + 9, 30, 121_001),
        ]
        ended = (now + 20, tcp(API, 443, 0x11, sequence=121_031), True)
        capture = self.captured([*opened(now - 30), ended], frames)
        began, event = capture_events(capture, verbose=False)
        assert event.details[0].endswith(", 2 uploads")
        assert event.fields["uploads"] == 2
        # As it opened nothing was sent over it yet
        assert "uploads" not in began.fields
        # Of one left open, those sent over it from when it was opened,
        # and none of another sent in that time
        frames = sorted(
            [
                *sent(now - 40, 60_000, 1),
                *sent(now, 60_000, 60_001),
                *sent(now + 2, 70_000, 1, port=8443),
                *sent(now + 5, 61_000, 120_001),
            ]
        )
        capture = self.captured([*opened(now - 30), *opened(now - 30, 8443)], frames)
        left = {
            event.fields["port"]: (event.fields["outcome"], event.fields.get("uploads"))
            for event in capture_events(capture, verbose=False)
            if event.fields["stage"] == Stage.OUTCOME
        }
        assert left == {443: ("open", 2), 8443: ("open", 1)}
        # Nothing of one that nothing was sent over
        for quiet in capture_events(self.captured(opened(now), []), verbose=False):
            assert "uploads" not in quiet.details[0]
            assert "uploads" not in quiet.fields

    def traced(
        self,
        main: Frames,
        sent_to_the_model: Frames,
        sent_elsewhere: Sequence[tuple[float, bytes, bool]] = (),
        came_back: Sequence[tuple[float, bytes, bool]] = (),
        ip: str = "",
    ) -> None:
        """Leave the capture of a session of the project that ran around
        now, as its launcher does when it ends. With an address, of one
        behind the egress filter."""
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True)
        name = "claude-proj.capture-1.pcap"
        (captures / name).write_bytes(pcap_file(main, asked=False))
        parts = (
            (uploads.UPLOADS_PART, sent_to_the_model),
            (uploads.ELSEWHERE_PART, sent_elsewhere),
            (answers.ANSWERS_PART, came_back),
        )
        for part, frames in parts:
            file = captures / f"{name}.{part}"
            file.write_bytes(pcap_file(list(frames), asked=False))
        project, start = self.host.project_dir, self.now - 60
        noted = [
            records.TracedSession(
                CONTAINER, project, start, capture=name, end=self.now + 60
            )
        ]
        if ip:
            # A line of its own, as the launcher of a filtered session notes it
            noted.append(records.TracedSession(CONTAINER, project, start, ip=ip))
        for line in noted:
            records.record_traced_session(self.host, line)

    def note(self, asked: float, length: int, **more: object) -> None:
        call = api_calls.Call(answered=True, asked=asked, sent=length, model="m")
        said = {**call.as_note(), **more}
        api_calls.call_record(self.host).add(self.host.project_dir, CONTAINER, **said)

    def test_the_trace_places_the_requests_and_shows_what_is_left(self):
        now = self.now
        frames = [
            *sent(now - 20, 80_000, 1),
            # Sent to the model with nothing noted for it
            *sent(now - 10, 12_000, 80_001),
        ]
        self.traced(opened(now - 30), frames)
        self.note(now - 20.1, 79_000)
        self.note(now - 5, 70_000)
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        for expected in (
            "# requests    2 to the model, 149 kB sent, the bodies of 2 NOT KEPT",
            (
                "# requests    1 seen on the wire, 1 NOT SEEN there,"
                " 1 uploads to the model's API with no request noted"
            ),
            # The request names the upload it is in, the first over the
            # connection: the one after it is the one nothing is noted for
            "bodies NOT KEPT  wire: [n1.1] 80 kB\n",
            f"bodies NOT KEPT  {wire.NOT_SEEN}\n",
            (
                f"sandbox  net         [n1.2] tcp/https {API}:443  upload of 12 kB"
                " in 0.0s, no request noted for it\n"
            ),
            f"sandbox  net         [n1] tcp/https {API}:443  opened  (no call running)\n",
            (
                f"sandbox  net         [n1] tcp/https {API}:443  left open, at least"
                " 92 kB out, 2 uploads\n"
            ),
        ):
            assert expected in stdout, stdout
        only = self.launch("--trace", "--only", "request", "--json").stdout
        first, second = map(json.loads, only.splitlines())
        assert first["wire"]["bytes"] == 80_000
        assert second["wire"] is None
        # And all that went to the model's API, whatever accounts for it
        assert "# uploads     2 to the model's API, 92 kB sent\n" in stdout

    def test_an_upload_well_past_the_requests_placed_in_it_says_how_much(self):
        now = self.now
        frames = [*sent(now - 20, 80_000, 1), *a_lot(now - 10, 50, UNNAMED)]
        self.traced([*opened(now - 30), *opened(now - 12, UNNAMED)], frames)
        # The session's request as it was, and one of a byte noted for
        # the time of what went over the other connection
        self.note(now - 20.1, 79_000)
        self.note(now - 10, 1)
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        for expected in (
            (
                "# requests    2 seen on the wire, 50 MB in 1 uploads to the"
                " model's API that NO REQUEST ACCOUNTS FOR\n"
            ),
            "# uploads     2 to the model's API, 50 MB sent\n",
            "bodies NOT KEPT  wire: [n1.1] 80 kB\n",
            "wire: [n2.1] 50 MB, 50 MB of it NO REQUEST ACCOUNTS FOR\n",
            (
                f"sandbox  net         [n2.1] tcp {API}:{UNNAMED}  upload of 50 MB in"
                " 0.5s, 50 MB of it NO REQUEST ACCOUNTS FOR, past the 1 requests"
                " placed in it\n"
            ),
        ):
            assert expected in stdout, stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "upload of 50 MB in 0.5s, 50 MB of it NO REQUEST" in failed
        assert "upload of 80 kB" not in failed
        found = self.launch("--trace", "--only", "net,request", "--json").stdout
        lines = [json.loads(line) for line in found.splitlines()]
        (past,) = [line for line in lines if line.get("unaccounted")]
        assert (past["placed"], past["bytes_out"]) == (1, 50_010_000)
        assert past["unaccounted"] == 50_009_999
        last = [line for line in lines if line.get("wire")][-1]
        assert last["wire"]["unaccounted"] == 50_009_999

    def test_two_requests_sent_at_once_are_not_placed_in_another_upload(self):
        # As claude and a subagent send them, while much goes to the
        # model's addresses over another connection
        now = self.now
        going_on = [
            (
                now - 25 + n * 0.4,
                tcp(API, UNNAMED, 0x18, filled(9000), 1 + n * 625_000),
                True,
            )
            for n in range(80)
        ]
        frames = sorted([*going_on, *sent(now - 20, 460_000, 1)], key=lambda at: at[0])
        self.traced([*opened(now - 30), *opened(now - 28, UNNAMED)], frames)
        self.note(now - 20.05, 400_000)
        self.note(now - 20.05, 53_000)
        recorded = Recorded.between(self.host, now - 40, now + 40)
        _, events = noted_events(self.host, now - 40, now + 40)
        wire_rows, left = wire.on_the_wire(events, recorded)
        requests = [event for event in events if event.kind is Kind.REQUEST]
        assert [event.notes for event in requests] == [
            ["wire: [n1.1] 460 kB"],
            ["wire: with another request in [n1.1] 460 kB"],
        ]
        assert wire_rows[0] == (
            "requests",
            "2 seen on the wire, 1 uploads to the model's API with no request noted",
        )
        (alone,) = [event for event in left if event.fields.get("upload")]
        assert alone.fields["unnoted"] is True
        assert alone.fields["port"] == UNNAMED

    def test_the_digest_says_where_the_requests_were_seen_to_go(self):
        now = self.now
        frames = [*sent(now - 20, 80_000, 1), *a_lot(now - 10, 50, UNNAMED)]
        self.traced([*opened(now - 30), *opened(now - 12, UNNAMED)], frames)
        self.note(now - 20.1, 79_000)
        self.note(now - 10, 1)
        said = digest._session_digest(
            self.host,
            CONTAINER,
            self.now - 60,
            Secrets(),
            Budget(60.0, most_bytes=1 << 30),
        )
        assert (
            "requests 2 seen on the wire, 50 MB in 1 uploads to the model's API"
            " that NO REQUEST ACCOUNTS FOR"
        ) in said
        assert "uploads 2 to the model's API, 50 MB sent" in said
        # Nothing of the kind of a session whose requests are not noted:
        # what went to the model's API is the conversation
        assert digest._wire_rows([], []) == []

    def test_stats_count_what_went_to_the_model_whichever_record_says_it(self):
        now = self.now
        frames = [*sent(now - 20, 80_000, 1), *sent(now - 10, 12_000, 80_001)]
        self.traced(opened(now - 30), frames)
        # Two sessions of that time, whose traces both have what it sent
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        self.write_transcript("0b", prompts_at(now - 30, now + 30))

        def model_requests() -> int:
            stdout = self.launch("--trace", "stats", "--json").stdout
            (line,) = stdout.splitlines()
            return json.loads(line)["model_requests"]

        # Without requests noted, each upload to the model's API
        assert model_requests() == 2
        # With them, the request placed in the first upload, and the
        # second, which no request accounts for
        self.note(now - 20.1, 79_000)
        assert model_requests() == 2
        shown = self.launch("--trace", "stats").stdout
        assert "#   2 requests to the model seen on the wire\n" in shown

    def test_a_request_of_no_known_length_is_not_looked_for(self):
        # Any upload would have room for it, what keeps a connection going
        # too: one the session wrote out would pass for seen
        now = self.now
        self.traced(
            opened(now - 30), [*sent(now - 20, 80_000, 1), *sent(now - 5, 60, 80_001)]
        )
        recorded = Recorded.between(self.host, now - 40, now + 40)
        known = request(now - 20.1, 79_000)
        withheld = request(now - 5, 0, sent=None, withheld=True)
        rows, _ = wire.on_the_wire([known, withheld], recorded)
        assert known.notes == ["wire: [n1.1] 80 kB"]
        assert withheld.notes == []
        assert "wire" not in withheld.fields
        assert withheld.fields["unmeasured"] is True
        assert "unmeasured" not in known.fields
        assert rows == [
            (
                "requests",
                "1 seen on the wire, 1 not looked for (their length is not known)",
            ),
            ("uploads", "1 to the model's API, 80 kB sent"),
        ]

    def test_a_request_of_another_container_is_not_placed_in_this_capture(self):
        now = self.now
        self.traced(opened(now - 30), sent(now - 20, 80_000, 1))
        recorded = Recorded.between(self.host, now - 40, now + 40)
        other = request(now - 20, 79_000, session="claude-other")
        rows, left = wire.on_the_wire([other], recorded)
        assert other.notes == []
        # Nor is its upload said to be without a request: none is noted
        # of this container
        assert rows == [
            ("requests", "0 seen on the wire"),
            ("uploads", "1 to the model's API, 80 kB sent"),
        ]
        assert [event.kind for event in left] == [Kind.NET]
        assert left[0].details[0].endswith("upload of 80 kB in 0.0s")
        assert left[0].fields["container"] == CONTAINER
        assert "\x1b" not in "".join(Layout().events(left))

    def test_without_requests_noted_the_trace_shows_each_upload(self):
        now = self.now
        frames = [*sent(now - 20, 80_000, 1), *sent(now - 10, 12_000, 80_001)]
        # And what is no request: too short to be one
        frames += sent(now - 5, 300, 92_001)
        self.traced(opened(now - 30), frames)
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        for expected in (
            "# uploads     2 to the model's API, 92 kB sent\n",
            f"sandbox  net         [n1.1] tcp/https {API}:443  upload of 80 kB in 0.0s\n",
            f"sandbox  net         [n1.2] tcp/https {API}:443  upload of 12 kB in 0.0s\n",
            f"sandbox  net         [n1] tcp/https {API}:443  opened  (no call running)\n",
            (
                f"sandbox  net         [n1] tcp/https {API}:443  left open, at least"
                " 92 kB out, 2 uploads\n"
            ),
        ):
            assert expected in stdout, stdout
        assert "# requests" not in stdout
        assert "upload of 300 B" not in stdout
        only = self.launch("--trace", "--only", "net", "--json").stdout
        upload = json.loads(only.splitlines()[1])
        assert (upload["upload"], upload["bytes_out"]) == (True, 80_000)
        assert (upload["source_port"], upload["address"]) == (40443, API)
        assert "unnoted" not in upload

    def test_what_is_sent_anywhere_else_is_an_upload_too(self):
        now, there = self.now, "198.51.100.7"

        def pushed(when: float, length: int, sequence: int) -> Frames:
            words = filled(length, b"SSH-2.0-test\r\n")
            packet = tcp(there, 22, 0x18, words, sequence=sequence)
            return [(when, packet, True)]

        main = [
            *opened(now - 30),
            (now - 28, tcp(there, 22), True),
            (now - 27.9, answer(there, 22), False),
        ]
        elsewhere = [*pushed(now - 12, 50_000, 1), *pushed(now - 3, 200, 50_001)]
        capture = self.captured(main, sent(now - 20, 80_000, 1), elsewhere)
        assert [upload.sent for upload in capture.uploads.all] == [80_000]
        assert [upload.sent for upload in capture.elsewhere.all] == [50_000, 200]
        # A connection says how many, whichever part has them
        _, ssh = [
            event
            for event in capture_events(capture, verbose=False)
            if event.fields["port"] == 22
        ]
        assert ssh.details == [
            f"tcp/ssh {there}:22  left open, at least 50 kB out, 1 uploads"
        ]
        self.traced(main, sent(now - 20, 80_000, 1), elsewhere)
        bash = {"type": "tool_use", "id": "c1", "name": "Bash"}
        bash["input"] = {"command": "git push"}
        done = {"type": "tool_result", "tool_use_id": "c1", "content": "ok"}
        stamps = [prompts_at(when)[0]["timestamp"] for when in (now - 13, now - 11)]
        steps = [
            {
                "type": "assistant",
                "timestamp": stamps[0],
                "message": {"content": [bash]},
            },
            {"type": "user", "timestamp": stamps[1], "message": {"content": [done]}},
        ]
        self.write_transcript(
            "0a", [*prompts_at(now - 40), *steps, *prompts_at(now + 40)]
        )
        stdout = self.launch("--trace").stdout
        for expected in (
            "# uploads     1 to the model's API, 80 kB sent\n",
            "# uploads     1 elsewhere, 50 kB sent\n",
            # Of the call it was sent during, as a connection is: not
            # what goes to the model, which no call makes
            # The second connection that was made, and the first thing
            # sent over it
            f"[n2.1] tcp/ssh {there}:22  upload of 50 kB in 0.0s  during: [1] $ git push\n",
            f"[n1.1] tcp/https {API}:443  upload of 80 kB in 0.0s\n",
        ):
            assert expected in stdout, stdout
        assert "upload of 200 B" not in stdout
        # A request is never placed in what went anywhere else
        asked = request(now - 12, 50_000)
        wire.Wire().place(asked, wire.Sent(capture))
        assert asked.notes == [wire.NOT_SEEN]

    def test_an_upload_is_followed_once_it_is_over(self):
        tail = tails.CaptureTail(f"{CONTAINER}.capture", verbose=False)
        long_ago, just_now = self.now - 60, time.time()
        frames = [
            *sent(long_ago, 80_000, 1),
            *sent(long_ago + 5, 200, 80_001),
            # Still going on, as far as can be told
            *sent(just_now, 9_000, 80_201),
        ]
        pushed = tcp("198.51.100.7", 22, 0x18, filled(30_000, b"SSH-"), sequence=1)
        tail.capture = self.captured(
            opened(self.now - 90), frames, [(long_ago + 9, pushed, True)]
        )
        event, elsewhere = tail._uploads_over()
        assert elsewhere.details == ["tcp/ssh 198.51.100.7:22  upload of 30 kB in 0.0s"]
        assert elsewhere.fields["model_api"] is False
        assert event.details == [f"tcp/https {API}:443  upload of 80 kB in 0.0s"]
        assert (event.when, event.fields["model_api"]) == (long_ago, True)
        assert tail._uploads_over() == []
        with mock.patch.object(tails, "UPLOAD_OVER", -60.0):
            (last,) = tail._uploads_over()
        assert last.fields["bytes_out"] == 9_000

    def test_a_request_is_placed_as_it_is_followed(self):
        now = self.now
        follower = follow.Follower(self.host, verbose=False, container=CONTAINER)
        tail = tails.CaptureTail(f"{CONTAINER}.capture", verbose=False)
        tail.capture = self.captured(opened(now - 30), sent(time.time(), 80_000, 1))
        follower.network._captures[(tail.sidecar, now - 60)] = tail
        time.sleep(0.01)
        self.note(time.time(), 79_000)
        found = rounds.Round()
        follower.network.poll_notes(found)
        ((_, event),) = found.events
        assert event.notes == ["wire: [n1.1] 80 kB"]

    def test_what_goes_over_a_connection_is_told_by_its_number(self):
        now = self.now
        # Two connections from one port to one place, one after the
        # other: each counts what was sent over it
        again = [
            (now - 20, tcp(API, 443, sequence=99_999_999), True),
            (now - 19.99, answer(API, 443), False),
        ]
        capture = self.captured(
            [*opened(now - 60), *again],
            [
                *sent(now - 50, 80_000, 1),
                *sent(now - 45, 300, 80_001),
                *sent(now - 40, 60_000, 80_301),
                *sent(now - 10, 70_000, 100_000_000),
            ],
            came_back=came(now - 48, 3_000, 1),
        )
        links = Links()
        made = capture_events(capture, verbose=False, links=links)
        # Each as it opened and as it was left open
        assert [event.link for event in made] == ["n1", "n1", "n2", "n2"]
        went = [
            wire.upload_event(capture, upload, True, links=links)
            for upload in capture.uploads.all
        ]
        # The one too short for a line is not counted, and has the
        # number of its connection alone
        assert [event.link for event in went] == ["n1.1", "n1", "n1.2", "n2.1"]
        (came_then,) = capture.answers.all
        answered = wire.answer_event(capture, came_then, links)
        assert answered.link == "n1.1"
        # Each says which part of its connection it is
        assert [part_of(event) for event in made] == [
            "open",
            "left open",
            "open",
            "left open",
        ]
        assert (part_of(went[0]), part_of(answered)) == ("upload", "answer")
        (line,) = Layout().events(went[:1])
        assert line.endswith(
            f"  sandbox  net         [n1.1] tcp/https {API}:443  upload of 80 kB in 0.0s"
        )
        # A capture that did not see a connection open numbers it all
        # the same, by where it is from and where it goes
        unseen = self.captured([], sent(now, 80_000, 1))
        asked = request(now - 0.1, 79_000)
        wire.Wire().place(asked, wire.Sent(unseen))
        assert asked.notes == ["wire: [n1.1] 80 kB on a connection not seen to open"]

    def test_an_upload_that_goes_on_does_not_hold_back_those_after_it(self):
        tail = tails.CaptureTail(f"{CONTAINER}.capture", verbose=False)
        began, there = time.time() - 3, "198.51.100.7"
        # Sent to a little all the time, from before the other began
        # until well after now: it has no pause that ends it
        going_on = [
            (began + 0.4 * n, tcp(there, 22, 0x18, b"x" * 1000, 1 + 1000 * n), True)
            for n in range(20)
        ]
        pushed = tcp(there, 2222, 0x18, filled(30_000, b"SSH-"), sequence=1)
        frames = sorted([*going_on, (began + 0.5, pushed, True)], key=lambda at: at[0])
        tail.capture = self.captured(opened(self.now - 90), None, frames)
        (over,) = tail._uploads_over()
        assert (over.fields["port"], over.fields["bytes_out"]) == (2222, 30_000)
        assert tail._uploads_over() == []
        # And is shown itself once it is over, the other not again
        with mock.patch.object(tails, "UPLOAD_OVER", -60.0):
            (last,) = tail._uploads_over()
        assert (last.fields["port"], last.fields["bytes_out"]) == (22, 20_000)
        assert tail._uploads_over() == []

    def test_what_a_capture_saw_go_is_given_out_to_its_own_requests(self):
        # Two sessions in a row, each with a capture of its own: what
        # the first one's requests took is not held against the second
        now = self.now
        follower = follow.Follower(self.host, verbose=False, container=CONTAINER)
        notes = []
        for started in (now - 200, now - 60):
            tail = tails.CaptureTail(
                f"{CONTAINER}.capture",
                verbose=False,
                numbers=follower.network._numbers,
            )
            tail.capture = self.captured(opened(started), sent(time.time(), 80_000, 1))
            follower.network._captures = {(tail.sidecar, started): tail}
            time.sleep(0.01)
            self.note(time.time(), 79_000)
            found = rounds.Round()
            follower.network.poll_notes(found)
            notes += [event.notes for _, event in found.events]
        # Neither with another request, and each by a number of its own
        assert notes == [["wire: [n1.1] 80 kB"], ["wire: [n2.1] 80 kB"]]

    def test_what_comes_back_after_an_upload_is_its_answer(self):
        now = self.now
        capture = self.captured(
            opened(now - 30),
            [*sent(now, 80_000, 1), *sent(now + 9, 81_000, 80_001)],
            came_back=[
                # Before anything was asked, the handshake of the connection
                *came(now - 29, 3_000, 1),
                # What it began with sent again is not counted twice
                *came(now + 1.5, 4_000, 3_001),
                *came(now + 1.6, 1_000, 3_001),
                *came(now + 3.5, 2_000, 7_001),
                # And to the next thing sent, its own
                *came(now + 10, 500, 9_001),
            ],
        )
        first, second = capture.answers.all
        assert (first.received, second.received) == (6_000, 500)
        assert first.upload is capture.uploads.all[0]
        assert (first.began, first.seconds) == (now + 1.5, 2.001)
        # From the last of what was sent to the first of what came back
        assert first.waited == round(1.5 - 0.007, 3)
        assert not first.rest
        assert capture.answers.superseded(first)
        assert not capture.answers.superseded(second)
        # How far the connection got is known while it is open
        (connection,) = capture.connections
        assert connection.so_far == (161_000, 9_500)

    def test_an_answer_that_was_quiet_for_long_goes_on_as_the_rest_of_it(self):
        now = self.now
        capture = self.captured(
            opened(now - 30),
            sent(now, 80_000, 1),
            came_back=[
                *came(now + 1, 2_000, 1),
                *came(now + 1 + answers.OVER + 5, 700, 2_001),
            ],
        )
        first, rest = capture.answers.all
        assert (first.received, first.rest) == (2_000, False)
        assert (rest.received, rest.rest) == (700, True)
        assert rest.upload is first.upload
        links = Links()
        began, went_on = (
            wire.answer_event(capture, answer, links) for answer in (first, rest)
        )
        assert went_on.details == [
            f"tcp/https {API}:443  the rest of its answer, 700 B in 0.0s"
        ]
        # Both by the number of the upload they are to
        (upload,) = capture.uploads.all
        sent_then = wire.upload_event(capture, upload, True, links=links)
        assert [sent_then.link, began.link, went_on.link] == ["n1.1"] * 3

    def test_what_comes_back_once_the_uploads_stopped_is_the_answer_to_none(self):
        now = self.now
        # The limit the reader takes that part to stop at is its own
        (part,) = (p for p in capture_module.PARTS if p.name == uploads.UPLOADS_PART)
        assert part.most == pcap.PACKET_LIMIT
        # Two requests, then the part of what is sent to the model stops:
        # what is sent after the second is not in it
        frames = [*sent(now, 80_000, 1), *sent(now + 5, 80_000, 80_001)]
        replies = [
            *came(now + 1, 2_000, 1),
            *came(now + 30, 3_000, 2_001),
            *came(now + 60, 4_000, 5_001),
        ]
        whole = self.captured(opened(now - 30), frames, None, replies)
        assert [answer.rest for answer in whole.answers.all] == [False, False, True]
        assert whole.answers.untied == 0
        limit = len(frames)
        with (
            mock.patch.object(pcap, "PACKET_LIMIT", limit),
            mock.patch.object(capture_module, "PACKET_LIMIT", limit),
        ):
            stopped = self.captured(opened(now - 30), frames, None, replies)
            assert capture_module.parts_cut_short(stopped) == [uploads.UPLOADS_PART]
        # Not as cut short, of a part that could not be read to its end
        cut = self.captured(opened(now - 30), frames, None, replies, cut=True)
        assert uploads.UPLOADS_PART in cut.unread
        for capture in (stopped, cut):
            # What came back before its last packet is the answer it was,
            # what came after is the answer to none that is known
            (first,) = capture.answers.all
            assert (first.received, first.rest) == (2_000, False)
            assert first.upload is capture.uploads.all[0]
            assert capture.answers.untied == 7_000
            assert capture.answers.untied_since == now + 30
            # And the trace says so of the capture
            (said,) = [
                line
                for line in net_events.capture_incomplete(capture)
                if line.startswith("NOT TIED")
            ]
            assert "what came back from" in said

    def test_only_what_comes_in_is_an_answer(self):
        now = self.now
        capture = self.captured(
            opened(now - 30), sent(now, 80_000, 1), came_back=sent(now + 1, 900, 1)
        )
        assert capture.answers.all == []

    def test_the_trace_shows_each_answer_of_the_model(self):
        now = self.now
        self.traced(
            opened(now - 30),
            sent(now - 20, 80_000, 1),
            came_back=came(now - 18.5, 3_000, 1),
        )
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        for expected in (
            "# answers     1 from the model's API, 3 kB received\n",
            f"sandbox  net         [n1.1] tcp/https {API}:443  upload of 80 kB in 0.0s\n",
            (
                f"sandbox  net         [n1.1] tcp/https {API}:443  answer of 3 kB in"
                " 0.0s, began 1.5s after its upload\n"
            ),
        ):
            assert expected in stdout, stdout
        only = self.launch("--trace", "--only", "net", "--json").stdout
        found = [json.loads(line) for line in only.splitlines()]
        (said,) = (event for event in found if event.get("answer"))
        assert (said["bytes_in"], said["waited"]) == (3_000, 1.493)
        assert (said["model_api"], said["upload_at"]) == (True, json_time(now - 20))
        assert "during" not in said

    def test_an_answer_is_followed_once_it_is_over(self):
        tail = tails.CaptureTail(f"{CONTAINER}.capture", verbose=False)
        long_ago, just_now = self.now - 120, time.time()
        tail.capture = self.captured(
            opened(self.now - 150),
            [*sent(long_ago, 80_000, 1), *sent(just_now - 3, 70_000, 80_001)],
            came_back=[
                *came(long_ago + 2, 5_000, 1),
                # Still coming, as far as can be told
                *came(just_now - 1, 800, 5_001),
            ],
        )
        (event,) = tail._answers_over()
        assert event.details[0].startswith(f"tcp/https {API}:443  answer of 5 kB in")
        assert tail._answers_over() == []
        with mock.patch.object(tails, "ANSWER_OVER", -60.0):
            (last,) = tail._answers_over()
        assert last.fields["bytes_in"] == 800
        assert tail._answers_over() == []

    def tunnelled(
        self, now: float, host: str, proxy: str = "172.20.0.2"
    ) -> tuple[Frames, Frames]:
        """A connection to the egress proxy that asks it for a host and
        then sends 80 kB there: what starts it, and what it sends."""
        port = 3128
        asked = f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()
        main = [
            (now - 30, tcp(proxy, port), True),
            (now - 30, answer(proxy, port), False),
            (now - 29, tcp(proxy, port, 0x18, asked, sequence=1), True),
        ]
        start = 1 + len(asked)
        frames = [
            (now + at / 1e7, tcp(proxy, port, 0x18, b"x" * 10_000, start + at), True)
            for at in range(0, 80_000, 10_000)
        ]
        return main, frames

    def test_behind_the_filter_an_upload_is_told_by_what_the_proxy_was_asked_for(self):
        now = self.now
        main, frames = self.tunnelled(now, "api.anthropic.com")
        capture = self.captured(main, None, [main[2], *frames])
        seen = wire.Sent(capture, filtered=True)
        # What asked the proxy is of the tunnel too, and no request
        asking, upload = seen.model
        assert (asking.sized, upload.sent) == (False, 80_000)
        assert (seen.others, seen.taken) == ([], True)
        asked = request(now - 0.1, 79_000)
        wire.Wire().place(asked, seen)
        # What asked the proxy was too short for a line, and is not
        # counted among the uploads over the tunnel
        assert asked.notes == ["wire: [n1.1] 80 kB"]
        event = wire.upload_event(capture, upload, seen.to_model(upload))
        assert event.link == "n1.1"
        asked_for = "tcp/proxy 172.20.0.2:3128  asked for api.anthropic.com:443"
        assert event.details == [f"{asked_for}  upload of 80 kB in 0.0s"]
        assert (event.fields["asked"], event.fields["model_api"]) == (
            "api.anthropic.com:443",
            True,
        )
        assert event.fields["opened"] == now - 30
        # A session that is not behind the filter can ask any proxy it
        # reaches for any name: the model's API is told by its addresses
        open_ = wire.Sent(capture)
        assert (open_.model, open_.others) == ([], [asking, upload])
        # And another host is no model, whatever of the model's it is
        # written with: only a name under its domain is one, where a
        # proxy goes for anything else is the proxy's reading
        for host in (
            "evil.test",
            "evil.test:443:x.anthropic.com",
            "evil.test/x.anthropic.com",
            "evil.test#.anthropic.com",
            "[api.anthropic.com]",
        ):
            main, frames = self.tunnelled(now, host)
            captured = self.captured(main, None, [main[2], *frames])
            other = wire.Sent(captured, filtered=True)
            assert (other.model, len(other.others)) == ([], 2), host

    def test_behind_the_filter_requests_are_looked_for_among_those_to_the_model(self):
        # Told apart once for all the requests placed: what went elsewhere
        # through the proxy at the same time is none of theirs
        now = self.now
        main, frames = self.tunnelled(now, "api.anthropic.com")
        side, elsewhere = self.tunnelled(now + 0.5, "evil.test", "172.20.0.3")
        capture = self.captured(
            sorted([*main, *side]),
            None,
            sorted([main[2], side[2], *frames, *elsewhere]),
        )
        seen, placer = wire.Sent(capture, filtered=True), wire.Wire()
        first, second = request(now - 0.1, 79_000), request(now + 0.4, 79_000)
        placer.place(first, seen)
        placer.place(second, seen)
        assert first.notes == ["wire: [n1.1] 80 kB"]
        assert second.notes == [wire.NOT_SEEN]
        asking, upload = seen.model_between(now - 60, now + 5)
        assert (asking.sized, upload.sent, upload.key[1]) == (
            False,
            80_000,
            "172.20.0.2",
        )
        assert seen.model_between(now + 0.1, now + 5) == []
        assert [sent.key[1] for sent in seen.others] == ["172.20.0.3"] * 2

    def test_the_trace_of_a_filtered_session_tells_its_uploads_apart(self):
        now = self.now
        main, frames = self.tunnelled(now - 20, "api.anthropic.com")
        self.traced(main, (), [main[2], *frames], ip="172.20.0.5")
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace", FAKE_ACCESS_LOG=str(self.work / "none")).stdout
        for expected in (
            "# uploads     1 to the model's API, 80 kB sent\n",
            (
                "tcp/proxy 172.20.0.2:3128  asked for api.anthropic.com:443"
                "  upload of 80 kB in 0.0s\n"
            ),
        ):
            assert expected in stdout, stdout

    def test_the_other_ends_side_of_the_handshake_is_no_answer(self):
        # On a connection that was just made, the hello and the request
        # are sent right after one another: one upload, and what the
        # other end says in between is not what it answers with
        now = self.now
        hello = tcp(API, 443, 0x18, filled(500), sequence=1)
        asked = [
            (now + 0.2 + at / 1e7, tcp(API, 443, 0x18, b"x" * 10_000, 501 + at), True)
            for at in range(0, 80_000, 10_000)
        ]
        capture = self.captured(
            opened(now - 0.1),
            [(now, hello, True), *asked],
            came_back=[
                *came(now + 0.05, 5_000, 1),
                # While the request is still being sent
                *came(now + 0.2003, 300, 5_001),
                *came(now + 3.3, 1_800, 5_301),
            ],
        )
        (upload,) = capture.uploads.all
        (said,) = capture.answers.all
        assert (said.received, said.rest) == (1_800, False)
        assert said.waited == round(3.3 - (upload.ended - now), 3)

    def test_what_comes_back_on_a_port_used_again_is_no_answer_to_what_was_before(self):
        now = self.now
        again = [
            (now + 3600, tcp(API, 443, sequence=7_000_000), True),
            (now + 3600, answer(API, 443, sequence=9_000_000), False),
        ]
        back = [
            (now + 3601, answer(API, 443, 0x18, 9_000_001, payload=b"y" * 900), False)
        ]
        capture = self.captured(
            [*opened(now - 1), *again], sent(now, 80_000, 1), came_back=back
        )
        assert capture.answers.all == []
        # One of its own is answered
        small = tcp(API, 443, 0x18, filled(5_000), sequence=7_000_001)
        capture = self.captured(
            [*opened(now - 1), *again],
            [*sent(now, 80_000, 1), (now + 3600.5, small, True)],
            came_back=back,
        )
        (said,) = capture.answers.all
        assert said.upload.began == now + 3600.5

    def test_behind_the_filter_a_tunnel_whose_start_is_missing_is_not_said_unseen(self):
        now = self.now
        main, frames = self.tunnelled(now, "api.anthropic.com")
        capture = self.captured(main, None, [main[2], *frames])
        seen = wire.Sent(capture, filtered=True)
        assert not seen.cut_short
        # The part that has what starts a connection ran into its limit:
        # what the proxy was asked for is then not known of every one
        capture.part_packets["tcp"] = capture_module.PACKET_LIMIT
        assert seen.cut_short
        assert not wire.Sent(capture).cut_short
        asked = request(now + 500, 79_000)
        wire.Wire().place(asked, seen)
        assert asked.notes == []

    def test_an_answer_is_tied_to_the_process_of_its_connection(self):
        now = self.now
        capture = self.captured(
            opened(now - 300),
            sent(now, 80_000, 1),
            came_back=came(now + 2, 900, 1),
        )
        (said,) = capture.answers.all
        assert wire.answer_event(capture, said).fields["opened"] == now - 300

    def opened_at(self, when: float, address: str) -> Frames:
        return [(when, tcp(address, 443), True), (when, answer(address, 443), False)]

    def test_a_lookup_of_the_api_s_host_names_its_address_from_then_on(self):
        now = self.now
        main = [
            *self.opened_at(now - 40, ELSEWHERE),
            *looked_up(now - 31, "api.anthropic.com", ELSEWHERE),
            *self.opened_at(now - 30, OTHER),
        ]
        before = sent_to(ELSEWHERE, now - 35, 20_000)
        after = sent_to(ELSEWHERE, now - 20, 80_000, 20_001)
        other = sent_to(OTHER, now - 19, 30_000)
        capture = self.captured(main, [], [*before, *after, *other])
        seen = wire.Sent(capture)
        # Not what went there before a lookup named it so
        (to_model,) = seen.model
        assert (to_model.key[1], to_model.sent) == (ELSEWHERE, 80_000)
        assert [upload.sent for upload in seen.others] == [20_000, 30_000]
        assert seen.by_lookup(to_model) == model_api.Named(
            now - 31, "api.anthropic.com"
        )
        asked = request(now - 20.1, 79_000)
        wire.Wire().place(asked, seen)
        assert asked.notes == ["wire: [n1.2] 80 kB"]
        event = wire.upload_event(
            capture, to_model, True, by_lookup=seen.by_lookup(to_model)
        )
        assert event.details[0].endswith(f"in 0.0s, {wire.BY_LOOKUP}")
        assert event.fields["model_by_lookup"] == "api.anthropic.com"
        # One of Anthropic's own is that whatever it is looked up as
        assert model_api.ModelPlaces().looked_up(capture.dns.answered) == {
            ELSEWHERE: model_api.Named(now - 31, "api.anthropic.com")
        }

    def test_the_trace_says_where_a_lookup_alone_names_the_model_s_api(self):
        now = self.now
        main = [
            *looked_up(now - 31, "api.anthropic.com", ELSEWHERE),
            *self.opened_at(now - 30, ELSEWHERE),
        ]
        upload = [
            (
                now - 20 + at * 0.1,
                tcp(ELSEWHERE, 443, 0x18, filled(10_000), sequence=1 + at * 4_000_000),
                True,
            )
            for at in range(4)
        ]
        self.traced(main, (), upload)
        self.note(now - 20.1, 12_000_000)
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        for expected in (
            "# requests    1 seen on the wire\n",
            "# uploads     1 to the model's API, 12 MB sent\n",
            (
                "# model api   reached at addresses only a lookup names, not among"
                f" those Anthropic publishes: {ELSEWHERE} as api.anthropic.com (12 MB)\n"
            ),
        ):
            assert expected in stdout, stdout
        assert "elsewhere" not in stdout
        said = digest._session_digest(
            self.host, CONTAINER, now - 60, Secrets(), Budget(60.0, most_bytes=1 << 30)
        )
        assert (
            f"sent 12 MB to tcp/https api.anthropic.com ({ELSEWHERE}):443,"
            f" {wire.BY_LOOKUP}"
        ) in said

    def test_where_no_address_is_known_to_be_the_model_s_it_is_said(self):
        now = self.now
        self.traced(
            self.opened_at(now - 30, ELSEWHERE),
            (),
            sent_to(ELSEWHERE, now - 20, 80_000),
        )
        self.note(now - 20.1, 79_000)
        self.write_transcript("0a", prompts_at(now - 40, now + 40))
        stdout = self.launch("--trace").stdout
        said = (
            "# model api   reached at NO ADDRESS KNOWN to be its: none Anthropic"
            " publishes, nor one a lookup gave a name under anthropic.com. What"
            " went to it is among what was sent elsewhere\n"
        )
        assert said in stdout, stdout
        assert "# uploads     1 elsewhere, 80 kB sent\n" in stdout

    def test_the_base_url_the_user_gave_claude_code_names_the_model_s_host(self):
        now = self.now
        settings = {"env": {"ANTHROPIC_BASE_URL": "https://LLM-gw.corp.test:8443/v1"}}
        claude = Path(self.host.claude_dir)
        claude.mkdir(parents=True, exist_ok=True)
        (claude / "settings.json").write_text(json.dumps(settings))
        assert model_api.user_base_hosts(self.host) == {"llm-gw.corp.test"}
        places = model_api.ModelPlaces(frozenset({"llm-gw.corp.test"}))
        main = [
            *looked_up(now - 31, "llm-gw.corp.test", ELSEWHERE),
            *self.opened_at(now - 30, ELSEWHERE),
        ]
        capture = self.captured(main, [], sent_to(ELSEWHERE, now - 20, 80_000))
        assert [upload.sent for upload in wire.Sent(capture, places=places).model] == [
            80_000
        ]
        assert wire.Sent(capture).model == []
        # Behind the filter by what the proxy was asked for, which looks it up
        main, frames = self.tunnelled(now, "llm-gw.corp.test")
        capture = self.captured(main, None, [main[2], *frames])
        seen = wire.Sent(capture, filtered=True, places=places)
        # What asked the proxy is of the tunnel too
        assert [upload.sent for upload in seen.model][1:] == [80_000]
        assert wire.Sent(capture, filtered=True).model == []
        # Not one of the settings a session writes, which would name its
        # own server as the model's
        project = Path(self.host.project_dir, ".claude")
        project.mkdir(parents=True, exist_ok=True)
        (project / "settings.json").write_text(json.dumps(settings))
        (claude / "settings.json").write_text("{}")
        assert model_api.user_base_hosts(self.host) == frozenset()
        for odd in (
            {"env": "x"},
            {"env": {"ANTHROPIC_BASE_URL": 3}},
            {"env": {"ANTHROPIC_BASE_URL": "http://[::1"}},
        ):
            assert model_api.base_hosts(odd["env"]) == frozenset()
