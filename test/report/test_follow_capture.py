#!/usr/bin/env python3
"""The capture of a running session, read as it grows."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

from follow_harness import MockedHostTest
from packets import (
    answer,
    dns_response,
    knock,
    pcap_file,
    read_parts,
    sample_capture,
    tcp,
)

from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import records
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net import pcap
from claude_airlock.recording.net.model_api import ModelPlaces
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.report import follow, follow_network, rounds, stream, tails
from claude_airlock.report.records import net_events
from claude_airlock.settings import EGRESS_PORT


class CaptureTailTest(MockedHostTest):
    """The capture of a running session as it is read, without docker:
    what it holds is given."""

    THERE = "198.51.100.7"

    def test_every_part_is_read_by_one_command_from_where_it_was_read_to(self):
        read = capture_module.captured_since
        offsets = {"/capture.pcap": 24, "/dns.pcap": 0, "/flows.pcap": 7}
        with mock.patch.object(capture_module, "docker_bytes") as asked:
            # How many bytes each has more, then those bytes
            asked.return_value = b"3\nab\n0\n5\n12345"
            found, whole = read("claude-proj.capture", offsets)
            assert found == {
                "/capture.pcap": b"ab\n",
                "/dns.pcap": b"",
                "/flows.pcap": b"12345",
            }
            assert whole
            (command,) = asked.call_args_list
            assert command.args[:3] == ("exec", "claude-proj.capture", "sh")
            assert command.args[-4:] == (
                str(capture_module.READ_MOST),
                "/capture.pcap:24",
                "/dns.pcap:0",
                "/flows.pcap:7",
            )
            # What is cut short, or is no such thing, is read as far as it
            # holds up, and a sidecar that cannot be asked has nothing
            asked.return_value = b"3\nabc9\nx"
            assert read("claude-proj.capture", offsets)[0]["/dns.pcap"] == b"x"
            for said in (b"nothing of the kind", b"", None):
                asked.return_value = said
                found, _ = read("claude-proj.capture", offsets)
                assert set(found.values()) == {b""}
            # As much as one reading takes: there is more to come
            with mock.patch.object(capture_module, "READ_MOST", 8):
                asked.return_value = b"8\n12345678" + b"0\n" * 2
                assert read("claude-proj.capture", offsets)[1] is False

    def test_one_reading_takes_no_more_than_it_is_to_and_the_parts_in_order(self):
        # A session can fill every part to its limit: whoever starts to
        # follow it then reads that in turns, and no part ahead of the
        # ones before it
        directory = Path(tempfile.mkdtemp())
        try:
            first, second = directory / "a.pcap", directory / "b.pcap"
            first.write_bytes(b"0123456789")
            second.write_bytes(b"abcdefghij")

            def read(most: int, *offsets: int) -> bytes:
                wanted = [
                    f"{file}:{at}"
                    for file, at in zip((first, second, "/none"), offsets, strict=True)
                ]
                return subprocess.run(
                    ["sh", "-c", capture_module.READ_SCRIPT, "sh", str(most), *wanted],
                    capture_output=True,
                    check=True,
                ).stdout

            assert read(100, 0, 0, 0) == b"10\n012345678910\nabcdefghij0\n"
            assert read(100, 4, 10, 0) == b"6\n4567890\n0\n"
            assert read(12, 0, 0, 0) == b"10\n01234567892\nab0\n"
            assert read(4, 0, 0, 0) == b"4\n01230\n0\n"
        finally:
            shutil.rmtree(directory)

    def tail(self, **more: Any) -> tails.CaptureTail:
        return tails.CaptureTail("claude-proj.capture", verbose=False, **more)

    def fed(self, tail: tails.CaptureTail, packets: list) -> list[Event]:
        """What a look gives when the capture has these packets more."""
        frames = pcap_file(packets, asked=False)
        offset = tail._offsets["tcp"]
        more = frames if not offset else frames[24:]
        read = {part.file: b"" for part in tails.PARTS}
        read["/capture.pcap"] = more
        with mock.patch.object(tails, "captured_since", return_value=(read, True)):
            return tail.poll()

    def test_a_connection_is_shown_once_it_has_had_its_moment(self):
        tail = self.tail()
        now = time.time()
        opening = [
            (now, tcp(self.THERE, 443, sequence=100), True),
            (now, answer(self.THERE, 443, sequence=500, acknowledged=101), False),
            (now, tcp(self.THERE, 443, 0x11, sequence=101, acknowledged=501), True),
            # One made a while ago is shown at once
            (now - 5, tcp("192.0.2.44", 6379), True),
        ]
        # Made this instant: what tells of it may be yet to come
        (old,) = self.fed(tail, [opening[3]])
        assert old.fields["address"] == "192.0.2.44"
        assert self.fed(tail, opening[:3]) == []
        # At the next look it is there, and what became of it after it
        opened, closed = self.fed(tail, [])
        assert (opened.fields["stage"], closed.fields["stage"]) == ("open", "outcome")
        assert closed.fields["opened"] == opened.when
        # What became of it is tied to the line that said it opened
        assert (old.link, opened.link, closed.link) == ("n1", "n2", "n2")
        assert self.fed(tail, []) == []

    def test_what_is_known_a_moment_later_is_on_the_line_of_the_connection(self):
        tail = self.tail()
        now = time.time()
        proxy = "172.20.0.2"
        asked = b"CONNECT good.test:443 HTTP/1.1\r\n\r\n"
        assert (
            self.fed(
                tail,
                [
                    (now, tcp(proxy, 3128, sequence=100), True),
                    (now, answer(proxy, 3128, sequence=500), False),
                ],
            )
            == []
        )
        (opened,) = self.fed(
            tail, [(now + 0.01, tcp(proxy, 3128, 0x18, asked, sequence=101), True)]
        )
        assert opened.details == [
            "tcp/proxy 172.20.0.2:3128  asked for good.test:443  opened"
        ]

    def test_what_a_filtered_session_asks_the_proxy_for_is_new_not_the_proxy(self):
        now = time.time() - 5
        proxy = "172.20.0.2"
        known = frozenset({net_events.destination_key("tcp", "good.test", "", 443)})

        def asked(tail: tails.CaptureTail, host: str) -> Event:
            """The line of a connection that asks the proxy for a host,
            as it opened."""
            ask = f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()
            (opened,) = self.fed(
                tail,
                [
                    (now, tcp(proxy, 3128, sequence=100), True),
                    (now, answer(proxy, 3128, sequence=500), False),
                    (now + 0.01, tcp(proxy, 3128, 0x18, ask, sequence=101), True),
                ],
            )
            return opened

        # Behind the filter, what it asked for, as a session without the
        # filter knows that host
        assert asked(self.tail(known=known, filtered=True), "good.test").notes == []
        new = asked(self.tail(known=known, filtered=True), "paste.test")
        assert new.notes == [net_events.NEW]
        # The proxy of a session without the filter is a place of its own
        own = asked(self.tail(known=known), "good.test")
        assert own.notes == [net_events.NEW]

    def test_a_connection_that_is_still_open_says_how_far_it_has_got(self):
        tail = self.tail()
        step = tails.PROGRESS_STEP
        opened = [
            (10.0, tcp(self.THERE, 443, sequence=100), True),
            (10.0, answer(self.THERE, 443, sequence=500, acknowledged=101), False),
        ]

        def came(reached: int) -> tuple:
            packet = answer(
                self.THERE, 443, 0x18, 501 + reached - 100, payload=b"y" * 100
            )
            return (11.0, packet, False)

        tail.capture = read_parts(opened, downloads=[came(step + 5_000)])
        now = [1000.0]
        with mock.patch.object(follow_network.time, "monotonic", lambda: now[0]):
            (event,) = tail._still_open()
            assert event.details[0].startswith(
                "tcp/https 198.51.100.7:443  still open after "
            )
            assert event.details[0].endswith("s, 0 B out, 17 MB in so far")
            assert (event.fields["stage"], event.fields["bytes_in"]) == (
                "progress",
                step + 5_000,
            )
            # Not again until it has carried as much more, and not sooner
            # than a while after
            assert tail._still_open() == []
            more = PcapReader().feed(pcap_file([came(3 * step)], asked=False))
            pcap.take_frames(tail.capture, more, "downloads")
            now[0] += tails.PROGRESS_EVERY - 1
            assert tail._still_open() == []
            now[0] += 2
            (later,) = tail._still_open()
            assert later.fields["bytes_in"] == 3 * step
            # Each by the number of the connection
            assert (event.link, later.link) == ("n1", "n1")
        # A line of its own is not what a call is said to have made
        timeline = stream.Timeline()
        timeline.take(event)
        assert event.notes == []

    def test_a_tunnel_still_open_is_the_model_s_behind_the_filter_alone(self):
        # Behind the filter a tunnel to the model's host is not said to
        # be still open, each thing sent there has a line of its own. A
        # session without the filter can ask any proxy it reaches for
        # any name, one on the port of the egress proxy too: what it
        # holds open there is said like any other connection
        proxy, step = "172.20.0.2", tails.PROGRESS_STEP
        ask = b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n"
        opened = [
            (10.0, tcp(proxy, EGRESS_PORT, sequence=100), True),
            (10.0, answer(proxy, EGRESS_PORT, sequence=500, acknowledged=101), False),
            (10.1, tcp(proxy, EGRESS_PORT, 0x18, ask, 101, 501), True),
        ]
        came = answer(proxy, EGRESS_PORT, 0x18, 501 + step, payload=b"y" * 100)
        said = {}
        for filtered in (True, False):
            tail = self.tail(filtered=filtered)
            tail.capture = read_parts(opened, downloads=[(11.0, came, False)])
            said[filtered] = len(tail._still_open())
        assert said == {True: 0, False: 1}

    def test_what_the_session_did_on_the_network_is_summed_since_it_was_asked(self):
        tail = self.tail()
        there, them = self.THERE, "172.20.0.9"
        sent = [
            (3.0 + at / 100, tcp(there, 443, 0x18, b"x" * 1000, 101 + at * 1000), True)
            for at in range(5)
        ]
        tail.capture = read_parts(
            [
                (1.0, dns_response("good.test", there), False),
                (2.0, tcp(there, 443, sequence=100), True),
                (2.0, answer(there, 443, sequence=500, acknowledged=101), False),
                (4.0, tcp("10.0.0.7", 5432), True),
                (4.0, answer("10.0.0.7", 5432, flags=0x14), False),
                (5.0, knock(them, 8080), False),
            ],
            elsewhere=sent,
        )
        summed = tail.traffic()
        assert summed == tails.Traffic(
            connections=2, hosts=2, failed=1, inbound=1, sent=5000
        )
        assert summed.said == (
            "2 connections to 2 hosts, 5 kB out, 0 B in, 1 FAILED,"
            " 1 made to it from outside"
        )
        # Nothing since
        assert not tail.traffic()
        assert tail.traffic().said == ""
        assert tails.Traffic(connections=1, hosts=1, denied=2).said == (
            "1 connection to 1 host, 2 DENIED"
        )

    def test_a_connection_that_fails_after_it_was_summed_is_counted_then(self):
        tail = self.tail()
        self.fed(tail, [(4.0, tcp("10.0.0.7", 5432), True)])
        assert tail.traffic().said == "1 connection to 1 host"
        # Refused once the summary was said: counted with the next
        self.fed(tail, [(4.1, answer("10.0.0.7", 5432, flags=0x14), False)])
        assert tail.traffic() == tails.Traffic(failed=1)
        assert not tail.traffic()
        # And one that is not answered, once it is found not to be
        self.fed(tail, [(5.0, tcp("10.0.0.8", 5432, sequence=7), True)])
        assert tail.traffic().failed == 0
        self.fed(tail, [(6.0, tcp("10.0.0.8", 5432, sequence=7), True)])
        assert tail.traffic().failed == 1

    def test_a_follower_sums_what_its_sessions_did(self):
        follower = follow.Follower(mock.Mock(project_dir="/proj"), verbose=False)
        tail = self.tail()
        tail.capture = read_parts([(2.0, tcp(self.THERE, 443), True)])
        follower.network._captures[(tail.sidecar, 1.0)] = tail
        follower.network._denied = 3
        assert follower.traffic() == tails.Traffic(connections=1, hosts=1, denied=3)
        assert not follower.traffic()

    def test_a_tunnel_to_the_model_has_no_line_of_how_far_it_got(self):
        proxy, step = "172.20.0.2", tails.PROGRESS_STEP

        def tunnel(port: int, host: str) -> list:
            asked = f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()
            return [
                (10.0, tcp(proxy, port, sequence=100), True),
                (10.0, answer(proxy, port, sequence=500, acknowledged=101), False),
                (10.1, tcp(proxy, port, 0x18, asked, sequence=101), True),
                (20.0, tcp(proxy, port, 0x10, b"x" * 1000, 101 + 2 * step), True),
            ]

        tail = self.tail(filtered=True)
        tail.capture = read_parts(
            [*tunnel(3128, "api.anthropic.com"), *tunnel(3128 + 1, "big.test")]
        )
        # Both go to the proxy's address: one is told by what it asked for
        tail.capture.connections[1].port = 3128
        (event,) = tail._still_open()
        assert "asked for big.test:443  still open after" in event.details[0]
        assert event.fields["asked"] == "big.test:443"

    def test_a_tunnel_to_the_users_own_model_host_has_no_line_of_how_far_it_got(
        self,
    ):
        proxy, step, gateway = "172.20.0.2", tails.PROGRESS_STEP, "llm-gw.corp.test"
        asked = f"CONNECT {gateway}:443 HTTP/1.1\r\n\r\n".encode()
        packets = [
            (10.0, tcp(proxy, 3128, sequence=100), True),
            (10.0, answer(proxy, 3128, sequence=500, acknowledged=101), False),
            (10.1, tcp(proxy, 3128, 0x18, asked, sequence=101), True),
            (20.0, tcp(proxy, 3128, 0x10, b"x" * 1000, 101 + 2 * step), True),
        ]
        ours = self.tail(filtered=True, places=ModelPlaces(frozenset({gateway})))
        ours.capture = read_parts(packets)
        anyones = self.tail(filtered=True)
        anyones.capture = read_parts(packets)
        # The host of a base URL the user gave Claude Code is the model's,
        # each thing sent there has a line of its own
        assert ours._still_open() == []
        # Anyone else's is a connection like any other
        (event,) = anyones._still_open()
        assert f"asked for {gateway}:443  still open after" in event.details[0]

    def test_what_a_watcher_said_is_taken_once_and_a_line_once_it_is_whole(
        self, tmp_path: Path
    ):
        said = tmp_path / "aloud.jsonl"
        listening = json.dumps(
            {"t": 100.0, "listen": 8080, "on": "0.0.0.0", "pids": []}
        )
        health = json.dumps({"t": 100.5, "health": {"mem": [1, 2]}})
        hushed = json.dumps({"t": 101.0, "note": "hushed"})
        tail = tails.WatcherTail("claude-proj.procs", str(said))
        # Nothing while the file is not there
        assert tail.poll() == []
        said.write_text(listening + "\n" + health[:10])
        assert len(tail.poll()) == 1
        assert tail.record.samples == []
        with said.open("a") as more:
            more.write(health[10:] + "\n")
        assert tail.poll() == []
        with said.open("a") as more:
            more.write(hushed + "\n")
        tail.poll()
        assert len(tail.record.listeners) == len(tail.record.samples) == 1
        assert tail.newly_hushed()

    def test_what_is_known_of_a_session_is_asked_again_as_it_comes_up(self):
        host = mock.Mock(project_dir="/proj", claude_dir="/proj/.claude")
        follower = follow.Follower(host, verbose=False)
        sidecar = [("claude-proj.capture", 5.0)]
        known = [frozenset({"tcp good.test 443"}), frozenset({"tcp new.test 443"})]
        with (
            mock.patch.object(tails.CaptureSidecar, "running", return_value=sidecar),
            mock.patch.object(
                follow_network.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow_network.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow_network, "known_destinations", side_effect=known),
            mock.patch.object(follow_network, "running_stay", return_value=None),
            mock.patch.object(follow_network, "stays_between", return_value=[]),
            mock.patch.object(follow_network, "read_traced_sessions", return_value=[]),
        ):
            follower.network.look(rounds.Round(), first=True)
            (tail,) = follower.network._captures.values()
            assert tail.new.known == known[0]
            # What the project is known to reach is as the session before
            # left it
            sidecar[0] = ("claude-proj.capture", 9.0)
            follower.network.look(rounds.Round(), first=False)
            later = follower.network._captures[sidecar[0]]
            assert later.new.known == known[1]

    def test_a_capture_that_ended_is_let_go_of_after_a_last_look(self, tmp_path: Path):
        host = mock.Mock(project_dir="/proj", claude_dir="/proj/.claude")
        host.state.captures_dir = str(tmp_path)
        follower = follow.Follower(host, verbose=False)
        sidecar = [("claude-proj.capture", 5.0)]
        with (
            mock.patch.object(tails.CaptureSidecar, "running") as running,
            mock.patch.object(
                follow_network.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow_network.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow_network, "known_destinations", return_value=None),
            mock.patch.object(follow_network, "running_stay", return_value=None),
            mock.patch.object(follow_network, "stays_between", return_value=[]),
            mock.patch.object(follow_network, "read_traced_sessions") as noted,
        ):
            running.return_value, noted.return_value = sidecar, []
            began = rounds.Round()
            follower.network.look(began, first=True)
            assert [note.split(maxsplit=1)[1] for note in began.notes] == [
                "following the capture of claude-proj"
            ]
            (tail,) = follower.network._captures.values()
            # Docker did not answer, past the first look: it is followed on
            # as it was, not taken to have ended and read again from its
            # start
            running.return_value = None
            unanswered = rounds.Round()
            follower.network.look(unanswered, first=False)
            assert unanswered.notes == []
            assert list(follower.network._captures.values()) == [tail]
            running.return_value = sidecar
            follower.network.look(rounds.Round(), first=False)
            assert list(follower.network._captures.values()) == [tail]
            # Its session is over, its sidecar stopped: kept until the
            # copy its launcher makes of it is noted
            sidecar.clear()
            stopped = rounds.Round()
            follower.network.look(stopped, first=False)
            assert (stopped.notes, list(follower.network._captures.values())) == (
                [],
                [tail],
            )
            # Which has what the sidecar did not give by then
            now = time.time()
            copy = tmp_path / "claude-proj.capture-5.pcap"
            there = "198.51.100.7"
            copy.write_bytes(
                pcap_file(
                    [
                        (now, tcp(there, 443), True),
                        (now, answer(there, 443), False),
                    ]
                )
            )
            noted.return_value = [
                records.TracedSession(
                    "claude-proj", "/proj", 5.0, capture=copy.name, end=now
                )
            ]
            ended = rounds.Round()
            follower.network.look(ended, first=False)
        assert follower.network._captures == {}
        said = [note.split(maxsplit=1)[1] for note in ended.notes]
        assert said == ["the capture of claude-proj ended"]
        assert [event.kind for _, event in ended.events] == [Kind.NET]

    def test_the_last_look_says_what_the_copy_is_missing(self, tmp_path: Path):
        host = mock.Mock(project_dir="/proj", claude_dir="/proj/.claude")
        host.state.captures_dir = str(tmp_path)
        follower = follow.Follower(host, verbose=False)
        sidecar = [("claude-proj.capture", 5.0)]
        now = time.time()
        copy = tmp_path / "claude-proj.capture-5.pcap"
        copy.write_bytes(pcap_file([(now, tcp("198.51.100.7", 443), True)]))
        # The latest of what starts and ends connections, kept as a ring
        # that went round since the first part stopped
        latest = copy.with_name(copy.name + ".latest")
        latest.write_bytes(pcap_file([(now + 60, tcp("192.0.2.9", 443), True)]))
        noted = records.TracedSession(
            "claude-proj",
            "/proj",
            5.0,
            capture=copy.name,
            end=now + 90,
            ended_early=now + 80,
            how_ended="exited 137, out of memory",
        )
        with (
            mock.patch.object(tails.CaptureSidecar, "running", return_value=sidecar),
            mock.patch.object(
                follow_network.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow_network.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow_network, "known_destinations", return_value=None),
            mock.patch.object(follow_network, "running_stay", return_value=None),
            mock.patch.object(follow_network, "stays_between", return_value=[]),
            mock.patch.object(
                follow_network, "read_traced_sessions", return_value=[noted]
            ),
        ):
            follower.network.look(rounds.Round(), first=True)
            sidecar.clear()
            ended = rounds.Round()
            follower.network.look(ended, first=False)
        said = [note.split(maxsplit=1)[1] for note in ended.notes]
        since, until, gone = map(datetime.fromtimestamp, (now, now + 60, now + 80))
        assert said == [
            "the capture of claude-proj ended",
            (
                f"the capture of claude-proj is INCOMPLETE from {gone:%H:%M:%S}, its"
                " sidecar ended before the session did: exited 137, out of memory"
            ),
            (
                f"the capture of claude-proj has a GAP from {since:%H:%M:%S} to"
                f" {until:%H:%M:%S}: connections made or ended then are missing,"
                " the first and the latest are kept"
            ),
        ]
        # Both connections are shown, that of the ring too
        shown = [event.fields["address"] for _, event in ended.events]
        assert shown == ["198.51.100.7", "192.0.2.9"]

    def test_a_part_at_its_limit_is_said_with_what_is_kept_of_it(self):
        tail = tails.CaptureTail("claude-proj.capture", verbose=False)
        tail.capture.part_packets = {"dns": capture_module.PACKET_LIMIT}
        assert follow_network._cut_short(tail) == (
            "the capture of claude-proj STOPPED at its packet limit (dns), what"
            " comes later of that is missing"
        )
        tail.capture.part_packets["tcp"] = capture_module.PACKET_LIMIT
        assert follow_network._cut_short(tail) == (
            "the capture of claude-proj STOPPED at its packet limit (tcp, dns),"
            " what comes later of that is missing: of what starts and ends a"
            " connection the latest is kept, and shown once the session ended"
        )

    def test_what_goes_on_holds_back_none_of_what_is_over_after_it(self):
        over = [False, True, True]
        told = tails.NewlyOver[int]()
        items = [0, 1, 2]
        assert told.of(items, lambda item: over[item]) == [1, 2]
        # Each once, the one that goes on too when it is over
        over += [True]
        items.append(3)
        assert told.of(items, lambda item: over[item]) == [3]
        over[0] = True
        assert told.of(items, lambda item: over[item]) == [0]
        assert told.of(items, lambda item: over[item]) == []

    def test_a_capture_whose_copy_does_not_come_is_let_go_of_all_the_same(self):
        host = mock.Mock(project_dir="/proj", claude_dir="/proj/.claude")
        follower = follow.Follower(host, verbose=False)
        sidecar = [("claude-proj.capture", 5.0)]
        with (
            mock.patch.object(tails.CaptureSidecar, "running", return_value=sidecar),
            mock.patch.object(
                follow_network.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow_network.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow_network, "known_destinations", return_value=None),
            mock.patch.object(follow_network, "running_stay", return_value=None),
            mock.patch.object(follow_network, "stays_between", return_value=[]),
            mock.patch.object(follow_network, "read_traced_sessions", return_value=[]),
            mock.patch.object(follow_network, "LAST_LOOK_WAIT", 0.0),
        ):
            follower.network.look(rounds.Round(), first=True)
            sidecar.clear()
            ended = rounds.Round()
            follower.network.look(ended, first=False)
        assert follower.network._captures == {}
        assert ended.events == []
        said = [note.split(maxsplit=1)[1] for note in ended.notes]
        assert "the capture of claude-proj ended" in said

    def test_a_capture_noted_lost_is_said_to_be_without_waiting_for_its_copy(self):
        host = mock.Mock(project_dir="/proj", claude_dir="/proj/.claude")
        follower = follow.Follower(host, verbose=False)
        sidecar = [("claude-proj.capture", 5.0)]

        def lost(start: float) -> records.TracedSession:
            return records.TracedSession(
                "claude-proj", "/proj", start, end=start + 1, capture_lost=True
            )

        with (
            mock.patch.object(tails.CaptureSidecar, "running", return_value=sidecar),
            mock.patch.object(
                follow_network.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow_network.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow_network, "known_destinations", return_value=None),
            mock.patch.object(follow_network, "running_stay", return_value=None),
            mock.patch.object(follow_network, "stays_between", return_value=[]),
            mock.patch.object(follow_network, "read_traced_sessions") as noted,
        ):
            # That of a session of the same name before it says nothing of it
            noted.return_value = [lost(1.0)]
            follower.network.look(rounds.Round(), first=True)
            sidecar.clear()
            waited = rounds.Round()
            follower.network.look(waited, first=False)
            assert (waited.notes, len(follower.network._captures)) == ([], 1)
            noted.return_value = [lost(1.0), lost(5.0)]
            ended = rounds.Round()
            follower.network.look(ended, first=False)
        assert follower.network._captures == {}
        assert ended.events == []
        (said,) = (note.split(maxsplit=1)[1] for note in ended.notes)
        assert said == (
            "the capture of claude-proj was LOST as the session ended, it could"
            " not be copied out of its sidecar"
        )


class PcapReaderTest:
    def test_a_capture_fed_in_pieces_reads_as_the_whole(self):
        whole = sample_capture(1000.0)
        for size in (1, 7, 4096):
            reader, found = PcapReader(), pcap.Capture()
            for start in range(0, len(whole), size):
                pcap.take_frames(found, reader.feed(whole[start : start + size]))
            assert len(found.connections) == 3
            assert found.packets == 11

    def test_nothing_is_read_past_what_is_not_a_capture(self):
        reader = PcapReader()
        assert list(reader.feed(b"not a capture at all, really")) == []
        assert list(reader.feed(sample_capture(1000.0))) == []


class RepeatedHoldersTest:
    @staticmethod
    def net(link: str, holder: str) -> Event:
        return Event(0.0, Who.SANDBOX, Kind.NET, ["tcp"], {}, link, notes=[holder])

    def test_a_process_is_said_again_of_another_connection_or_session_alone(self):
        holders = net_events.RepeatedHolders()
        first, later, other, theirs, changed = (
            self.net("n1", "by: [8] curl"),
            self.net("n1.4", "by: [8] curl"),
            self.net("n2", "by: [8] curl"),
            self.net("n1", "by: [8] curl"),
            self.net("n1", "by: [9] wget"),
        )
        holders.drop("claude-proj", [first, later, other])
        holders.drop("claude-other", [theirs])
        holders.drop("claude-proj", [changed])
        assert first.notes == other.notes == theirs.notes == ["by: [8] curl"]
        assert later.notes == []
        # A connection whose number is given anew says its own process
        assert changed.notes == ["by: [9] wget"]

    def test_only_the_latest_connections_are_remembered(self, monkeypatch):
        monkeypatch.setattr(net_events.RepeatedHolders, "MOST_CONNECTIONS", 2)
        holders = net_events.RepeatedHolders()
        holders.drop("s", [self.net(f"n{n}", "by: [8] curl") for n in (1, 2, 3)])
        again = [self.net(f"n{n}.1", "by: [8] curl") for n in (1, 3)]
        holders.drop("s", again)
        assert [event.notes for event in again] == [["by: [8] curl"], []]
