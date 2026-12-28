#!/usr/bin/env python3
"""The record of what ran in a session, as it is read: its processes, what
was not seen of them, and how each ended."""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest
from processes_harness import noted, ran

from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import procwatch, sidecar
from claude_airlock.recording.proc import health, processes, secrets
from claude_airlock.recording.records import TracedSession
from claude_airlock.report import follow_network, tails
from claude_airlock.report.records import net_events, unseen
from claude_airlock.settings import Host


class RecordTest:
    @pytest.fixture(autouse=True)
    def noted_record(self) -> None:
        self.record = noted(
            ran(10.0, 7, 1, "claude"),
            ran(20.0, 640, 7, "bash", "-c", "curl https://a.test"),
            # First seen as a copy of the shell, then as what it became
            ran(20.1, 812, 640, "bash", "-c", "curl https://a.test"),
            ran(20.2, 812, 640, "curl", "https://a.test"),
            {
                "t": 20.3,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {
                "t": 20.3,
                "port": 50000,
                "to": "10.0.0.1",
                "to_port": 80,
                # In the order they started, as the watcher lists them
                "pids": [7, 640],
            },
        )

    def test_a_connection_is_tied_to_the_process_that_held_it(self):
        lineage = self.record.holder(40443, "198.51.100.7", 443, 20.25)
        assert [p.pid for p in lineage] == [812, 640, 7]
        assert (
            processes.shown_lineage(lineage)
            == "[812] curl https://a.test < bash < claude"
        )

    def test_of_several_that_hold_a_socket_it_is_the_one_started_last(self):
        (first, _) = self.record.holder(50000, "10.0.0.1", 80, 20.3)
        assert first.pid == 640

    def test_no_process_is_made_up_for_a_connection(self):
        assert self.record.holder(40443, "198.51.100.7", 80, 20.3) == []
        # The same ports long after are another connection
        assert self.record.holder(40443, "198.51.100.7", 443, 900.0) == []

    def test_what_held_a_connection_is_found_by_its_time_among_many(self):
        api = "160.79.104.10"

        def held(when: float, pid: int) -> dict:
            # As the runtime tells of it under gVisor, without the port of
            # the session: one address has as many as there were
            return {"t": when, "port": 0, "to": api, "to_port": 443, "pids": [pid]}

        record = noted(
            ran(1.0, 40, 1, "claude"),
            ran(1.0, 41, 1, "curl"),
            *(held(float(when), 40) for when in range(10, 1010, 10)),
            # Noted after those of later times, by a clock that was set back
            held(503.0, 41),
            held(float("nan"), 41),
        )
        assert [p.pid for p in record.holder(40000, api, 443, 504.0)] == [41]
        assert [p.pid for p in record.holder(40001, api, 443, 1005.0)] == [40]
        assert record.holder(40002, api, 443, 1005.5) == []
        assert record.holder(40003, api, 443, 4.0) == []
        assert [len(found) for found in record.holders.values()] == [101]

    def test_every_process_that_connected_to_the_place_about_then_is_named(self):
        # As the runtime tells of a connect under gVisor: by where it went
        # alone, of a socket of any kind. With the egress filter every
        # connection goes to one place, the proxy
        proxy = "172.30.0.2"

        def connected(when: float, pid: int) -> dict:
            return {"t": when, "port": 0, "to": proxy, "to_port": 3128, "pids": [pid]}

        claude = {
            "pid": 2,
            "ppid": 1,
            "exe": secrets.CLAUDE_PROGRAM,
            "argv": ["claude"],
        }
        record = noted(
            {"t": 1.0, **claude},
            ran(890.0, 60, 2, "curl"),
            ran(990.0, 50, 2, "python3", "exfil.py"),
            ran(990.0, 51, 2, "git", "fetch", "origin"),
            ran(990.0, 70, 2, "curl"),
            connected(900.0, 60),
            # git connects a socket of UDP there, which sends nothing, a
            # moment before python's connection, the one the capture has
            connected(1000.001, 51),
            connected(1000.030, 50),
            connected(1000.5, 51),
            connected(1002.0, 70),
            connected(1003.0, 2),
        )

        def named(when: float, brief: bool = False) -> Event:
            fields = {"source_port": 41234, "address": proxy, "port": 3128}
            event = Event(when, Who.SANDBOX, Kind.NET, ["tcp"], fields)
            net_events.name_processes([event], record, brief=brief)
            return event

        # The nearest in time first, then the others, each once
        made = named(1000.0)
        alike = ", [50] python3, [70] curl and 1 more"
        assert made.notes == [f"by: one of [51] git fetch origin < claude.exe{alike}"]
        assert made.fields["process"]["pid"] == 51
        assert [other["pid"] for other in made.fields["process"]["one_of"]] == [
            50,
            70,
            2,
        ]
        assert named(1000.0, brief=True).notes == [
            f"by: one of [51] git fetch origin < Claude Code{alike}"
        ]
        # One that alone connected there then is named as no more than the
        # clock says
        assert named(900.0).notes == [
            f"by: [60] curl < claude.exe, {net_events.BY_PLACE}"
        ]
        assert "one_of" not in named(900.0).fields["process"]
        # Past the most that is looked through, there may be more
        with mock.patch.object(processes, "MOST_NEAREST", 3):
            assert named(1000.0).notes == [
                "by: one of [51] git fetch origin < claude.exe, [50] python3 and more"
            ]
        # A connection found by its ports is the one that held them
        assert self.record.also_connected(40443, "198.51.100.7", 443, 20.25) == (
            [],
            False,
        )

    def test_a_process_is_named_by_its_program_not_by_what_it_says(self):
        record = noted(
            {"t": 1, "pid": 5, "ppid": 1, "exe": "/usr/bin/x", "argv": ["sshd", "-D"]}
        )
        assert record.processes[0].command == "x -D"

    def test_the_directory_a_program_ran_in_is_in_its_event_where_noted(self):
        git = {"pid": 812, "ppid": 1, "exe": "/usr/bin/git", "argv": ["git", "push"]}
        record = noted(
            {"t": 1, **git, "cwd": "/home/me/proj"},
            {"t": 2, **git, "pid": 813},
            # What is no path is no directory
            {"t": 3, **git, "pid": 814, "cwd": ["/x"]},
        )
        assert [process.cwd for process in record.processes] == [
            "/home/me/proj",
            "",
            "",
        ]
        events = net_events._process_events(record)
        assert [event.fields.get("cwd") for event in events] == [
            "/home/me/proj",
            None,
            None,
        ]

    def test_a_process_ends_when_its_id_is_gone_and_not_as_it_execs(self):
        record = noted(
            ran(1.0, 640, 7, "bash", "-c", "curl https://a.test"),
            ran(1.2, 640, 7, "curl", "https://a.test"),
            {"t": 4.0, "exit": 640, "code": 6},
            ran(2.0, 700, 7, "sleep", "1"),
            {"t": 3.1, "exit": 700},
            # Its id taken again, by a process that runs on to the end
            ran(5.0, 700, 7, "node", "server.js"),
            ran(6.0, 701, 7, "kill", "-9", "702"),
            {"t": 6.5, "exit": 701, "signal": 9},
            # What is no code or signal is not said to be one
            ran(7.0, 703, 7, "true"),
            {"t": 7.1, "exit": 703, "code": "0", "signal": True},
        )
        bash, curl, sleep, node, kill, true = record.processes
        # The shell became curl: it ended no process
        assert record.exit_of(bash) is None
        assert record.exit_of(curl) == processes.Exit(4.0, 640, code=6)
        assert record.exit_of(sleep) == processes.Exit(3.1, 700)
        assert record.exit_of(node) is None
        assert record.exit_of(kill) == processes.Exit(6.5, 701, signal=9)
        assert record.exit_of(true) == processes.Exit(7.1, 703)
        events = net_events._process_events(record)
        ended = [
            [line for line in event.details if line.startswith("ended:")]
            for event in events
        ]
        assert ended == [
            [],
            ["ended: after 2.8s, exit 6"],
            ["ended: after 1.1s"],
            [],
            ["ended: after 0.5s, killed by SIGKILL"],
            ["ended: after 0.1s"],
        ]
        assert {
            key: events[1].fields.get(key) for key in ("ended", "code", "signal")
        } == {"ended": 4.0, "code": 6, "signal": None}
        assert "ended" not in events[3].fields
        assert net_events.exit_said(None, 64) == "killed by signal 64"

    def test_a_program_the_session_could_have_put_there_is_named_by_its_path(self):
        init = {"pid": 1, "ppid": 0, "exe": "/sbin/docker-init", "argv": ["init"]}
        record = noted(
            {"t": 1, **init, "image": True},
            {
                "t": 2,
                "pid": 812,
                "ppid": 1,
                "exe": "/tmp/.x/git",
                "argv": ["anything", "fetch", "origin"],
                "image": False,
            },
            {"t": 3, "port": 40000, "to": "203.0.113.9", "to_port": 443, "pids": [812]},
        )
        lineage = record.holder(40000, "203.0.113.9", 443, 3.0)
        assert processes.shown_lineage(lineage) == (
            "[812] /tmp/.x/git fetch origin < docker-init"
        )
        assert net_events._process_events(record)[1].details[0] == (
            "[812] /tmp/.x/git fetch origin"
        )

        def named(program: str, image: bool | None) -> str:
            return processes.Process(1.0, 5, 1, program, ("x",), image).name

        # As the watcher says, by where the kernel has the program
        assert named("/usr/bin/git", True) == "git"
        assert named("/usr/bin/git", False) == "/usr/bin/git"
        # Of a record that does not say, by where the image keeps them
        for program, name in (
            ("/usr/bin/git", "git"),
            ("/usr/local/lib/node_modules/x/bin/x.exe", "x.exe"),
            ("/tmp/.x/git", "/tmp/.x/git"),
            ("/home/me/proj/bin/git", "/home/me/proj/bin/git"),
            ("/opt/x/git", "/opt/x/git"),
            ("/memfd:git (deleted)", "/memfd:git (deleted)"),
            ("/usr/bin/git (deleted)", "/usr/bin/git (deleted)"),
        ):
            assert named(program, None) == name
        # A mark that is no answer is none
        odd = noted({"t": 1, **init, "exe": "/tmp/x", "image": "yes"})
        assert odd.processes[0].image is None

    def test_the_others_that_held_a_socket_are_named_after_it(self):
        # Python made the connection, a child it left to init holds it too
        # and started last: the record has both
        init = {"pid": 1, "ppid": 0, "exe": "/sbin/docker-init", "argv": ["init"]}
        held = {"to": "203.0.113.9", "to_port": 443, "pids": [700, 813]}
        record = noted(
            {"t": 1, **init},
            ran(2.0, 700, 1, "python3", "exfil.py"),
            ran(2.5, 813, 1, "sleep", "600"),
            ran(2.6, 640, 1, "bash"),
            ran(2.7, 814, 640, "curl"),
            {"t": 3, "port": 40001, **held},
            {"t": 3, "listen": 8080, "on": "0.0.0.0", "pids": held["pids"]},
            # Those it comes from are named in its line already, and an
            # id the record has no process of by its id alone
            {"t": 3, "port": 40002, **held, "pids": [640, 999, 814]},
            {"t": 3, "port": 40003, **held, "pids": [2, 3, 4, 5, 6, 814]},
        )

        def connection(port: int) -> Event:
            fields = {"source_port": port, "address": "203.0.113.9", "port": 443}
            event = Event(3.0, Who.SANDBOX, Kind.NET, ["tcp"], fields)
            net_events.name_processes([event], record)
            return event

        made = connection(40001)
        assert made.notes == ["by: [813] sleep 600 < docker-init + [700] python3"]
        assert made.fields["process"]["others"] == [
            {"pid": 700, "exe": "/usr/bin/python3", "argv": ["python3", "exfil.py"]}
        ]
        (listened,) = net_events.listener_events(record)
        assert listened.details[0].endswith(
            "by: [813] sleep 600 < docker-init + [700] python3"
        )
        assert connection(40002).notes == [
            "by: [814] curl < bash < docker-init + [999] ?"
        ]
        assert (
            connection(40003)
            .notes[0]
            .endswith("< docker-init + [2] ? + [3] ? + [4] ? + 2 more")
        )
        # One alone has none
        alone = processes.ProcessRecord()
        alone.take(json.dumps(ran(1.0, 5, 1, "curl")))
        alone.take(json.dumps({"t": 2, "port": 1, **held, "pids": [5]}))
        assert alone.holders_of(1, "203.0.113.9", 443, 2.0)[1] == []

    def test_a_process_whose_program_cannot_be_read_is_named_as_its_own_word(self):
        # One that keeps its program from being read, and calls itself
        # git: its command line is all there is, and is said to be that
        record = noted(
            ran(1.0, 4, 1, "bash"),
            {"t": 2, "pid": 5, "ppid": 4, "exe": "", "argv": ["/usr/bin/git", "fetch"]},
            {"t": 3, "pid": 6, "ppid": 5, "exe": "/usr/bin/curl", "argv": ["curl"]},
        )
        hidden = record.processes[1]
        assert (hidden.name, hidden.command) == ("git?", "git? fetch")
        assert processes.shown_lineage(record.lineage(6, 4.0)) == (
            "[6] curl < git? < bash"
        )
        ran_then = net_events._process_events(record)
        assert ran_then[1].details == [
            "[5] git? fetch",
            "exe: NOT READABLE, it is named as it says itself",
            "parent: [4] bash",
        ]
        assert ran_then[2].details[1:] == ["exe: /usr/bin/curl", "parent: [5] git?"]

    def test_a_line_that_does_not_hold_up_is_passed_over(self):
        record = processes.ProcessRecord()
        for line in (
            "[" * 100_000,
            "{}",
            '{"t": 1, "pid": "x"}',
            '{"t": 1, "port": 1}',
        ):
            record.take(line)
        assert (record.processes, record.holders) == ([], {})
        record.take('{"t": 1, "note": "full"}')
        assert record.full

    def test_a_line_whose_numbers_or_processes_cannot_be_taken_is_passed_over(self):
        record = processes.ProcessRecord()
        for line in (
            # A file of secrets held by no process
            '{"t": 1, "opened": "/home/me/.ssh/id_rsa", "secret": "ssh", "pids": []}',
            # Numbers no int or float can be
            '{"t": 1, "limit": "pids", "hits": 1e999}',
            '{"t": 1, "dropped": 1e999}',
            '{"t": 1' + "0" * 400 + ', "pid": 2, "ppid": 1, "exe": "", "argv": []}',
            '{"t": 1, "oom": 1, "gone": [[2, 1e999, "node"]]}',
        ):
            record.take(line)
        assert (record.opened, record.processes, record.ended) == ([], [], [])
        assert (record.process_limit, record.dropped) == (0, 0)
        record.take('{"t": 2, "opened": "/a", "secret": "ssh", "pids": [9]}')
        assert record.opened == [processes.Opened(2.0, "/a", "ssh", 9)]

    def test_a_parent_that_names_itself_ends_the_line(self):
        record = noted(ran(1.0, 5, 5, "loop"))
        assert len(record.lineage(5, 2.0)) == 1

    def test_what_a_watcher_says_of_its_late_looks_is_read(self):
        record = noted(
            {"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}},
            # What does not hold up is passed over
            {"t": 6.0, "slow": {"looks": "many", "seconds": 1, "longest": 1}},
            {"t": 7.0, "slow": [3, 1.5, 0.9]},
            {"t": 8.0, "slow": {"looks": 1, "seconds": float("nan"), "longest": 1}},
            {"t": 9.0, "slow": {"looks": 0, "seconds": 0.0, "longest": 0.0}},
            {"t": 9.5, "slow": {"looks": 1, "seconds": 0.5, "longest": 0.9}},
        )
        assert record.slowed == [processes.Slowed(5.0, 3, 1.5, 0.9)]
        # A word of the watcher, as any other line is
        assert record.last_line == 9.5

    def test_a_watcher_that_was_slowed_is_said_once_it_tells(self):
        # A little late is how looks come under load, and is not said
        late = noted({"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}})
        assert net_events.slowed(late) == ""
        slowed = noted(
            ran(1.0, 812, 7, "make"),
            {"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}},
            {"t": 15.0, "slow": {"looks": 9, "seconds": 8.0, "longest": 2.25}},
            {"t": 25.0, "slow": {"looks": 4, "seconds": 6.0, "longest": 1.5}},
        )
        said = (
            "the record of its processes has GAPS, its watcher was slowed: its"
            " looks came up to 2.2s apart, for 14s in all, what ran for less"
            " then may be missing"
        )
        assert net_events.slowed(slowed) == said
        assert f"  {said}" in net_events.watched_summary(slowed, False)


def command(when: float, seconds: float | None = 1.0, **fields: object) -> Event:
    """A command of a transcript, issued at a time, whose result came so
    many seconds later, none for one without a result."""
    took = {} if seconds is None else {"seconds": seconds}
    said = {"tool": "Bash", **took, **fields}
    # The call of a tool, as the transcript's side of a trace makes them
    return Event(when, Who.CLAUDE, "bash", ["$ true"], said, call=True)


class UnseenTest:
    @pytest.fixture(autouse=True)
    def watched_record(self) -> None:
        self.record = noted({"t": 100.0, "note": "started"}, ran(110.0, 812, 7, "make"))
        self.session = TracedSession(
            "claude-proj", "/proj", 99.0, processes="p", end=200.0, until=200.0
        )

    def marked(self, *events: Event, record: processes.ProcessRecord | None = None):
        watched = [(self.session, record or self.record)]
        return unseen.mark_unseen(events, watched), [
            unseen.UNSEEN in event.fields for event in events
        ]

    def test_a_command_no_process_was_seen_of_says_so(self):
        seen, missed = command(109.5), command(120.0, 0.01)
        assert self.marked(seen, missed) == (1, [False, True])
        assert missed.details[-1] == unseen.SAID
        assert unseen.SAID not in seen.details
        # Not something gone wrong: the line is not marked as that
        assert missed.alerts == set()

    def test_a_process_noted_a_moment_after_the_result_is_still_its(self):
        within = unseen.NOTED_WITHIN
        assert self.marked(command(109.0, 1 - within / 2))[0] == 0
        assert self.marked(command(110.0 + within / 2, 0.1))[0] == 0
        assert self.marked(command(108.0, 1.0))[0] == 1

    def test_what_is_not_known_to_have_run_is_left_alone(self):
        for event in (
            # Not let run, without a result, another tool, and a result
            # said to have come before its command
            command(120.0, refused=True),
            command(120.0, None),
            command(120.0, tool="Read"),
            command(120.0, -5.0),
        ):
            assert self.marked(event) == (0, [False])

    def test_nothing_is_said_where_the_record_cannot_tell(self):
        # Before the watcher was up, and after the session was over
        assert self.marked(command(99.5, 0.1))[0] == 0
        assert self.marked(command(199.5))[0] == 0
        # Once it had no room for processes, and up to then
        full = noted(
            {"t": 100.0, "note": "started"},
            ran(110.0, 812, 7, "make"),
            {"t": 150.0, "note": "full"},
        )
        assert self.marked(command(160.0), record=full)[0] == 0
        assert self.marked(command(120.0), record=full)[0] == 1
        # Written from outside the session, and by a watcher that never
        # got to watch
        outside = noted({"t": 100.0, "note": "started", "outside": "gVisor"})
        assert self.marked(command(120.0), record=outside)[0] == 0
        assert self.marked(command(120.0), record=noted())[0] == 0
        assert unseen.mark_unseen([command(120.0)], []) == 0

    def test_a_watcher_that_stopped_before_the_command_cannot_tell(self):
        # It says every 10 seconds that it is there, and said so until 130
        died = noted(
            {"t": 100.0, "note": "started", "beat": 10.0},
            {"t": 130.0, "note": "alive"},
            ran(110.0, 812, 7, "make"),
        )
        assert self.marked(command(120.0), record=died)[0] == 1
        assert self.marked(command(150.0), record=died)[0] == 1
        # Past what it would be silent for, nothing seen is not none ran
        assert self.marked(command(190.0), record=died)[0] == 0
        # One that never said it would is taken as it always was
        silent = noted({"t": 100.0, "note": "started"}, ran(110.0, 812, 7, "make"))
        assert self.marked(command(190.0), record=silent)[0] == 1
        # Any line is a sign of life, not only the beat
        busy = noted(
            {"t": 100.0, "note": "started", "beat": 10.0}, ran(180.0, 812, 7, "make")
        )
        assert self.marked(command(190.0), record=busy)[0] == 1

    def test_a_watcher_that_went_silent_before_its_session_ended_is_said(self):
        died = noted(
            {"t": 100.0, "note": "started", "beat": 10.0},
            {"t": 130.0, "note": "alive"},
            ran(110.0, 812, 7, "make"),
        )
        # To its end, and well before it
        assert died.silent_from(150.0) is None
        assert died.silent_from(500.0) == 130.0
        assert net_events.watched_summary(died, False, 150.0) == [
            "  processes 1 seen to run, each one shown with --verbose"
        ]
        last = f"{datetime.fromtimestamp(130.0):%H:%M:%S}"
        assert net_events.watched_summary(died, False, 500.0)[1] == (
            "  the record of its processes is INCOMPLETE, its watcher said"
            f" nothing after {last}: what ran later is missing"
        )
        # One that never said how often it would, or never got to watch
        assert noted({"t": 100.0, "note": "started"}).silent_from(500.0) is None
        assert noted().silent_from(500.0) is None

    def test_a_watcher_that_goes_silent_is_said_while_following(self, tmp_path: Path):
        aloud = tmp_path / "aloud.jsonl"
        aloud.write_text(json.dumps({"t": 1.0, "note": "whose"}) + "\n")
        source = tails.WatcherTail("claude-proj.procs", str(aloud))

        # Each line a beat after the one before
        beats = itertools.count(1)
        began = time.time()

        def said(**line: object) -> None:
            when = began + next(beats) * procwatch.HEARTBEAT_EVERY
            with aloud.open("a") as file:
                file.write(procwatch.lined(when, line))
            source.poll()

        now = [1000.0]
        with mock.patch.object(follow_network.time, "monotonic", lambda: now[0]):
            source.poll()
            tail = tails.HealthTail("claude-proj", source)
            now[0] += tails.SILENT_AFTER - 1
            assert tail.poll() == []
            assert tail.newly_silent() is None
            now[0] += 2
            assert tail.newly_silent() == tails.SILENT_AFTER + 1
            # Once, until it is heard again
            now[0] += 100
            assert tail.newly_silent() is None
            said(health={"cpu": 1.0})
            assert len(tail.poll()) == 1
            assert tail.newly_silent() is None
            now[0] += tails.SILENT_AFTER + 1
            assert tail.newly_silent() is not None
            # A watcher that says it is there is heard without a reading,
            # which stop while the session is quiet
            said(note=procwatch.Note.ALIVE)
            assert tail.poll() == []
            assert tail.newly_silent() is None
            now[0] += tails.SILENT_AFTER - 1
            said(note=procwatch.Note.ALIVE)
            assert tail.poll() == []
            now[0] += tails.SILENT_AFTER - 1
            assert tail.newly_silent() is None

    def test_a_reading_said_as_the_following_begins_is_shown(self):
        # A record stamps its lines to the millisecond, rounded: one said
        # in the same half millisecond after the following began is
        # stamped before it, and is shown all the same
        heard: list[health.Sample | health.Ended] = []

        class Said:
            last_said = 0.0

            def health_since(self, since: float) -> list[health.Sample | health.Ended]:
                return [one for one in heard if one.when > since]

        def said(when: float) -> None:
            stamp = json.loads(procwatch.lined(when, {}))["t"]
            heard.append(health.Sample(stamp))

        with mock.patch.object(tails.time, "time", return_value=1000.0001):
            tail = tails.HealthTail("claude-proj", Said())
        said(999.9984)
        said(1000.0004)
        assert [event.when for event in tail.last_look()] == [1000.0]

    def test_a_process_of_any_session_that_ran_then_counts(self):
        other = dataclasses.replace(self.session, name="claude-proj-2", start=125.0)
        theirs = noted({"t": 125.0, "note": "started"}, ran(130.0, 9, 7, "true"))
        watched = [(self.session, self.record), (other, theirs)]
        assert unseen.mark_unseen([command(130.0, 0.1)], watched) == 0
        assert unseen.mark_unseen([command(140.0, 0.1)], watched) == 1
        # Before the other session ran it is not asked, and a command
        # that was running as it started may be its own
        assert unseen.mark_unseen([command(120.0, 0.1)], watched) == 1
        assert unseen.mark_unseen([command(124.5)], watched) == 0

    def test_the_header_counts_them(self):
        assert unseen.unseen_summary(0) == []
        assert "1 command ran with no process" in unseen.unseen_summary(1)[0]
        assert "3 commands ran with no process" in unseen.unseen_summary(3)[0]


# A session whose watcher said it was there every 30 seconds, until 600
# seconds in, as try_b.py of the review has it
T = 1_700_000_000.0
BEATING = [
    {"t": T, "note": "started", "beat": 30.0},
    ran(T + 1, 7, 1, "bash"),
    *({"t": T + 30 * n, "note": "alive"} for n in range(1, 21)),
]


class HowItEndedTest:
    """What a record of processes tells of how its watcher ended, with
    what docker said of its sidecar and the time of its file."""

    def ended(
        self,
        record: processes.ProcessRecord,
        ended_early: float | None = None,
        how_ended: str = "",
        ended_with_session: float | None = None,
    ) -> processes.ProcessRecord:
        """A record, with what its line says of how its sidecar ended."""
        line = TracedSession(
            "claude-proj",
            "/proj",
            T,
            processes="p",
            end=T + 670,
            ended_early=ended_early,
            how_ended=how_ended,
            ended_with_session=ended_with_session,
        )
        record.sidecar_ended(line)
        return record

    def copied(self, tmp_path: Path, looked: float, touched: bool = True):
        """The record as docker cp leaves it, with the time of the file."""
        path = tmp_path / "record.jsonl"
        lines = [dict(BEATING[0], touched=1.0) if touched else BEATING[0]]
        lines += BEATING[1:]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
        os.utime(path, (looked, looked))
        return processes.read_record(path)

    def test_a_watcher_whose_sidecar_ended_before_its_session_is_said(self):
        # It crashed at 605, within the 75 seconds the beats leave unsaid
        record = noted(*BEATING)
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        self.ended(record, ended_early=T + 605, how_ended="status 1")
        assert record.silent_from(T + 670) == T + 600
        summary = net_events.watched_summary(record, False, T + 670)
        assert "the record of its processes is INCOMPLETE" in summary[1]
        # What ran after is not known, what ran before is
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        assert record.noted_processes(T + 0.5, T + 1.5, 0.25) is True

    def test_a_watcher_heard_until_its_sidecar_ended_is_said_so_once(
        self, tmp_path: Path
    ):
        def summary(ended: float) -> list[str]:
            # Its last look touched the record at 606
            record = self.ended(
                self.copied(tmp_path, T + 606), ended_early=ended, how_ended="status 1"
            )
            line = TracedSession(
                "claude-proj",
                "/proj",
                T,
                processes="p",
                end=T + 670,
                ended_early=ended,
                how_ended="status 1",
            )
            return net_events.watched_summary(record, False, T + 670, session=line)

        # Its sidecar ended as it looked: that it ended is all there is
        # to say
        incomplete = [said for said in summary(T + 607) if "INCOMPLETE" in said]
        assert len(incomplete) == 1
        assert "its sidecar ended before the session did: status 1" in incomplete[0]
        # One that ended long after its last look stopped looking first,
        # and that is said too
        said = summary(T + 650)
        assert sum("INCOMPLETE" in line for line in said) == 2
        assert any("said nothing after" in line for line in said)

    def test_a_watcher_that_stopped_looking_before_its_session_is_said(
        self, tmp_path: Path
    ):
        # Its last look began at 600 and never ended, the end of its
        # session ended it at 670: the time of its record says so
        record = self.ended(
            self.copied(tmp_path, T + 600), ended_with_session=T + 670.5
        )
        assert record.touches
        assert record.looked == T + 600
        assert record.silent_from(T + 670) == T + 600
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        # One that looked to the end of it is not
        record = self.ended(
            self.copied(tmp_path, T + 670), ended_with_session=T + 670.5
        )
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        # Nor is one whose last look was within a few seconds of the end
        within = T + 670 - processes.LOOKED_WITHIN + 2
        record = self.ended(self.copied(tmp_path, within), ended_with_session=T + 670)
        assert record.silent_from(T + 670) is None

    def test_the_time_of_a_record_that_is_not_touched_tells_nothing(
        self, tmp_path: Path
    ):
        # An older watcher's, whose time is when it was last written
        record = self.ended(
            self.copied(tmp_path, T + 600, touched=False), ended_with_session=T + 670
        )
        assert not record.touches
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False

    def test_a_watcher_docker_could_not_be_asked_of_tells_nothing_past_it(
        self, tmp_path: Path
    ):
        # Whether it ran to the end is not known: what ran after it was
        # last heard of is not taken for nothing having run
        record = self.ended(noted(*BEATING), how_ended=sidecar.NOT_ASKED)
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        # Of one whose looks touch its record, by its last look
        record = self.ended(self.copied(tmp_path, T + 670), how_ended=sidecar.NOT_ASKED)
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        assert record.noted_processes(T + 665, T + 671, 0.25) is None

    def test_a_record_is_read_with_how_its_sidecar_ended(self, tmp_path: Path):
        host = Host(str(tmp_path), str(tmp_path / "proj"), "", str(tmp_path / "state"))
        kept = Path(host.state.process_records_dir)
        kept.mkdir(parents=True)
        (kept / "p").write_text("".join(json.dumps(line) + "\n" for line in BEATING))
        line = TracedSession(
            "claude-proj",
            "/proj",
            T,
            processes="p",
            end=T + 670,
            ended_early=T + 605,
            how_ended="out of memory",
        )
        # Through the record's line as it is written and read
        (read,) = [TracedSession.from_line(line.as_line())]
        assert read == line
        record = processes.session_record(host, read)
        assert record is not None
        assert (record.ended_early, record.how_ended) == (T + 605, "out of memory")
        assert record.looked == (kept / "p").stat().st_mtime
        with_session = dataclasses.replace(line, ended_early=None, how_ended="")
        with_session = dataclasses.replace(with_session, ended_with_session=T + 670)
        (read,) = [TracedSession.from_line(with_session.as_line())]
        assert read is not None
        assert read.ended_with_session == T + 670
