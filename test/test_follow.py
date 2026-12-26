#!/usr/bin/env python3
"""--trace --follow: what a session does, shown as it does it, from its
transcript, its capture and the egress proxy's log as they grow."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from harness import LAUNCH, LauncherTest
from packets import (
    UNNAMED,
    answer,
    dns_response,
    knock,
    pcap_file,
    read_parts,
    sample_capture,
    taken_up,
    tcp,
)
from transcribed import at, call, prompt, result

from claude_airlock import docker as docker_module
from claude_airlock import files, projects
from claude_airlock.events import Event, Kind, Stage, Who, labelled
from claude_airlock.recording import changes, doors, notes, records
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net import pcap
from claude_airlock.recording.net.model_api import ModelPlaces
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.recording.proc import processes
from claude_airlock.recording.proc.host_health import HealthRecord
from claude_airlock.recording.procwatch import Note
from claude_airlock.recording.started import Start, note_end, note_start
from claude_airlock.recording.transcripts.copier import catch_up
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import follow, stream, tails
from claude_airlock.report.layout import Layout
from claude_airlock.report.records import net_events, noted
from claude_airlock.report.transcripts import transcript
from claude_airlock.report.transcripts.transcript import Renewed, WalkOptions
from claude_airlock.sandbox.runtime import DOCKERS_OWN
from claude_airlock.settings import EGRESS_PORT, Settings

# Marks the last thing a test wrote: what came before it has been shown
# once this is
DONE = "that is all"
# A test that waits for what never comes fails after this many seconds
PATIENCE = 30.0


def add(file: Path, *entries: dict) -> None:
    with open(file, "a") as transcript:
        transcript.write("".join(json.dumps(entry) + "\n" for entry in entries))


def room() -> files.Held:
    """As much room for what is held of lines whose end has not come as
    one follower has for all it follows, see MOST_HELD."""
    return files.Held(tails.MOST_HELD)


def followed_alone(
    path: Path, options: WalkOptions | None = None, **given: Any
) -> tails.TranscriptTail:
    """A transcript followed alone, with the room of a follower, see room."""
    options = options or WalkOptions(live=True, budget=Renewed())
    return tails.TranscriptTail(path, "/proj", options, held=room(), **given)


def network_off(follower: follow.Follower) -> None:
    """Have a follower read the transcripts alone: docker is never asked,
    these checks have no fake one first on PATH."""
    follower.network = mock.Mock(spec=follow.NetworkFollower)


@pytest.fixture
def no_secrets() -> Iterator[None]:
    """For a follower of a host that is a mock, which has no files of
    secrets to be found, see traced_secrets."""
    with mock.patch.object(follow, "traced_secrets", return_value=None):
        yield


class Following:
    """The launcher following, its output read a line at a time."""

    def __init__(self, test: LauncherTest, *args: str, **env: str):
        environment = {
            **test.fake_docker_env(),
            "HOME": str(test.home),
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            **env,
        }
        self.process: subprocess.Popen = subprocess.Popen(
            [*LAUNCH, "--trace", "--follow", *args],
            cwd=test.project,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._timer = threading.Timer(PATIENCE, self.process.kill)
        self._timer.start()
        test.cleanup.callback(self.stop)

    def until(self, text: str) -> str:
        """What is written up to and with the first line that has text."""
        lines = []
        assert self.process.stdout
        for line in self.process.stdout:
            lines.append(line)
            if text in line:
                return "".join(lines)
        raise AssertionError(f"ended without {text!r}:\n{''.join(lines)}")

    def stop(self) -> int:
        """Interrupt it, as Ctrl-C does. Returns its exit status."""
        self._timer.cancel()
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        try:
            return self.process.wait(timeout=PATIENCE)
        finally:
            for pipe in (self.process.stdout, self.process.stderr):
                if pipe:
                    pipe.close()


class FollowTest(LauncherTest):
    SESSION = "3fa9c0de-0000-4000-8000-000000000000"

    @pytest.fixture(autouse=True)
    def transcript(self, sandbox: None) -> None:
        self.file = self.write_transcript(self.SESSION, [prompt("fix the build")])

    def test_a_call_shows_when_issued_and_its_result_when_it_comes(self):
        following = Following(self)
        shown = following.until("fix the build")
        assert "# session     3fa9c0de-0000-4000-8000-000000000000" in shown
        add(self.file, call("t1", "Bash", command="make", description="Build"))
        shown = following.until("why: Build")
        assert "claude   bash        [1] $ make" in shown
        assert "result:" not in shown
        add(self.file, result("t1", "no rule", 3, failed=True))
        shown = following.until("out: no rule")
        assert "claude   bash        [1] result: FAILED, 2.0s, 1 line out" in shown
        assert "of: " not in shown
        assert following.stop() == 0

    def test_at_a_terminal_a_detail_longer_than_its_row_goes_on_under_it(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        # As a trace lays it out: padded to the edge, the rest of a detail
        # would be a row of its own, a line of the launcher's to read
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        monkeypatch.setattr(
            shutil, "get_terminal_size", lambda: os.terminal_size((60, 24))
        )
        output = follow.Output(mock.Mock(), Layout.for_output({"NO_COLOR": "1"}))
        forged = "10:00:01  sandbox  ssh-agent   [d1] the SSH agent was not used"
        detail = "example.org" + " " * 40 + forged
        net = Event(0.0, Who.SANDBOX, Kind.NET, [detail], {}, link="n1")
        output.write(follow.Round(events=[(None, net)]))
        lines = capsys.readouterr().out.splitlines()
        # Rows no longer than one column short of the edge, the rest of
        # the detail under its column
        assert max(map(len, lines)) <= 59
        rest = lines[2:]
        assert all(line.startswith(" " * 31) for line in rest if line)
        assert " ".join(rest).split() == forged.split()

    def test_a_result_names_its_call_when_another_came_between(self):
        following = Following(self)
        add(
            self.file,
            call("t1", "Bash", command="make"),
            call("t2", "Read", file_path="go.mod"),
            result("t1", "done", 3),
            result("t9", "of a call that was never seen", 3),
            prompt(DONE, 4),
        )
        shown = following.until(DONE)
        assert "claude   read        [2] file: go.mod\n" in shown
        assert "claude   bash        [1] of: $ make\n" in shown
        assert "claude   bash        result: ok, 2.0s, 1 line out\n" in shown
        assert shown.count("result:") == 1

    def test_failed_shows_what_went_wrong_and_names_its_call(self):
        following = Following(self, "--failed")
        add(
            self.file,
            call("t1", "Bash", command="make"),
            result("t1", "no rule", 3, failed=True),
            call("t2", "Bash", command="ls"),
            result("t2", "go.mod", 3),
            call("t3", "Write", 4, file_path="/etc/motd", content="hi"),
        )
        shown = following.until("OUTSIDE PROJECT")
        assert "# shown       only what went wrong\n" in shown
        assert "claude   bash        [1] of: $ make\n" in shown
        assert "claude   bash        result: FAILED, 2.0s, 1 line out\n" in shown
        assert "$ ls" not in shown
        assert "prompt      fix the build" not in shown

    def test_only_shows_the_kinds_named(self):
        following = Following(self, "--only=read", "--json")
        add(
            self.file,
            call("t1", "Bash", command="make"),
            call("t2", "Read", file_path="go.mod"),
            result("t2", "module x", 3),
        )
        shown = following.until('"stage": "result"')
        assert [json.loads(line)["what"] for line in shown.splitlines()] == [
            "read",
            "read",
        ]

    def test_json_starts_with_what_is_followed_and_what_of_it_is_shown(self):
        following = Following(self, "--json")
        whole = json.loads(following.until('"what": "record"').splitlines()[0])
        assert whole["what"] == "record"
        (about,) = whole["lines"]
        assert about.startswith("following   ")
        assert about.endswith(", until interrupted")
        following.stop()
        for args, shown in (
            (("--failed",), "only what went wrong"),
            (("--only=read,record",), "only read, record"),
        ):
            following = Following(self, "--json", *args)
            said = json.loads(following.until('"what": "record"').splitlines()[0])
            assert said["lines"] == [about, labelled("shown", shown)], args
            following.stop()

    def test_only_the_latest_of_what_came_before_is_shown(self):
        add(self.file, *(prompt(f"number {n}", n) for n in range(1, 21)))
        shown = Following(self).until("number 20")
        assert (
            "# 11 events from before following began are not shown, only the last 10,"
            " see claude-airlock --trace\n"
        ) in shown
        assert "number 10\n" not in shown
        assert "number 11\n" in shown

    def test_a_session_that_starts_later_is_picked_up(self):
        old = self.write_transcript("0a", [prompt("long ago")])
        os.utime(old, (1, 1))
        following = Following(self)
        following.until("fix the build")
        self.write_transcript("0b", [prompt("a new session")])
        add(old, prompt("resumed", 5))
        shown = following.until("resumed")
        assert "# session     0b  a new session" in shown
        assert "# session     0a  long ago" in shown
        assert "prompt      long ago" not in shown

    def test_a_transcript_dated_ahead_is_not_what_is_shown_first(self):
        # The time of a transcript is the session's to set: one set years
        # ahead is not the latest session, the launcher copied another last
        decoy = self.write_transcript("0b", [prompt("the decoy")])
        for file, copied in ((self.file, 2_000), (decoy, 1_000)):
            copy = copy_path(self.host, file)
            catch_up(file, copy)
            os.utime(copy, (copied, copied))
        os.utime(decoy, (4_000_000_000, 4_000_000_000))
        follower = follow.Follower(self.host, verbose=False)
        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            first = follower.poll()
        assert [event.details[0] for _, event in first.events] == ["fix the build"]
        assert {path for path, _ in first.events} == {self.file}

    def test_what_a_subagent_did_before_is_not_shown_as_done_now(self):
        earlier = self.write_transcript("0e" + self.SESSION[2:], [prompt("earlier")])
        os.utime(earlier, (1, 1))
        old = earlier.with_suffix("") / "subagents" / "agent-a1.jsonl"
        old.parent.mkdir(parents=True)
        add(old, call("s1", "Bash", command="echo before the follow"))
        follower = follow.Follower(self.host, verbose=False)
        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            follower.poll()
            # The earlier session goes on, with a subagent of now
            add(earlier, prompt("go on"))
            add(old, call("s2", "Bash", command="echo during the follow"))
            shown = []
            for _ in range(follow.LOOK_EVERY + 1):
                shown += [event.details[0] for _, event in follower.poll().events]
        assert "go on" in shown
        assert "$ echo during the follow" in shown
        assert "$ echo before the follow" not in shown

    def test_what_a_subagent_does_says_which_subagent_it_is_of(self):
        theirs = self.file.with_suffix("") / "subagents"
        theirs.mkdir(parents=True)
        # One that did something before the following began, and no more
        add(theirs / "agent-a0.jsonl", call("s0", "Bash", command="echo before"))
        follower = follow.Follower(self.host, verbose=False)

        def of_agent(entry: dict) -> dict:
            return {**entry, "isSidechain": True}

        def says(text: str, second: int) -> dict:
            said = {"content": [{"type": "text", "text": text}]}
            return of_agent(
                {"type": "assistant", "timestamp": at(second), "message": said}
            )

        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            follower.poll()
            # Two at work side by side, each in a transcript that counts
            # its calls from 1, as that of claude does
            add(self.file, call("t1", "Bash", command="make"))
            add(
                theirs / "agent-a1.jsonl",
                says("looking for the bug", 1),
                of_agent(call("s1", "Bash", 2, command="grep bug")),
                of_agent(result("s1", "found", 4)),
            )
            add(
                theirs / "agent-a2.jsonl",
                of_agent(call("s1", "Bash", 3, command="pytest")),
                of_agent(call("s2", "Read", 5, file_path="go.mod")),
            )
            shown = []
            for _ in range(follow.LOOK_EVERY + 1):
                shown += [event for _, event in follower.poll().events]
        said = "".join(line + "\n" for line in Layout().events(shown))
        for expected in (
            "claude   bash        [1] $ make\n",
            # Numbered when it first does something, not one that does
            # nothing: what it says by its number, its calls after that
            "agent    reply       [a1] looking for the bug\n",
            "agent    bash        [a1.1] $ grep bug\n",
            "agent    bash        [a1.1] of: $ grep bug\n",
            "agent    bash        [a2.1] $ pytest\n",
            "agent    read        [a2.2] file: go.mod\n",
        ):
            assert expected in said, said
        assert "echo before" not in said
        # By the id of each, which names its transcript as it names its
        # task, see Tasks.numbered of the chat
        assert follower.agents == {"a1": "a1", "a2": "a2"}

    def test_a_subagent_is_known_by_its_number_once_it_did_something(self):
        theirs = self.file.with_suffix("") / "subagents"
        (theirs / "wf_1").mkdir(parents=True)
        (theirs / "agent-a9e.jsonl").touch()
        follower = follow.Follower(self.host, verbose=False)
        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            follower.poll()
            add(theirs / "wf_1" / "agent-a3c.jsonl", call("s1", "Bash", command="make"))
            for _ in range(follow.LOOK_EVERY + 1):
                follower.poll()
            assert follower.agents == {"a3c": "a1"}
            add(theirs / "agent-a9e.jsonl", call("s1", "Bash", command="pytest"))
            for _ in range(follow.LOOK_EVERY + 1):
                follower.poll()
        assert follower.agents == {"a3c": "a1", "a9e": "a2"}

    def test_subagents_past_those_that_are_followed_are_said_once(self):
        theirs = self.file.with_suffix("") / "subagents"
        theirs.mkdir(parents=True)
        for name in ("agent-!1.jsonl", "agent-!2.jsonl", "agent-a1.jsonl"):
            (theirs / name).touch()
        follower = follow.Follower(self.host, verbose=False)
        with (
            mock.patch.object(tails.CaptureSidecar, "running", return_value=[]),
            mock.patch.object(projects, "MOST_SUBAGENTS", 2),
        ):
            looks = [follower.poll() for _ in range(2 * follow.LOOK_EVERY + 1)]
        (said,) = (note for look in looks for note in look.notes if "past" in note)
        assert said == (
            f"subagents   NOT ALL FOLLOWED: of {self.SESSION}, 1 transcripts past"
            " the first 2: what those subagents do is not shown"
        )

    def test_a_directory_of_subagents_not_looked_into_is_said(self):
        theirs = self.file.with_suffix("") / "subagents"
        (theirs / "subagents").mkdir(parents=True)
        follower = follow.Follower(self.host, verbose=False)
        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            looks = [follower.poll() for _ in range(follow.LOOK_EVERY + 1)]
        (said,) = (note for look in looks for note in look.notes if "looked" in note)
        assert said == (
            f"subagents   NOT ALL FOLLOWED: of {self.SESSION}, 1 directories of"
            " them not looked into: what those subagents do is not shown"
        )

    def test_a_transcript_moved_to_a_worktree_is_followed_on_from_where_it_was(
        self,
    ):
        theirs = self.file.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        add(
            theirs,
            {**call("s1", "Bash", command="echo sub before"), "isSidechain": True},
        )
        follower = follow.Follower(self.host, verbose=False)
        shown: list[str] = []
        notes: list[str] = []

        def looks(times: int) -> None:
            for _ in range(times):
                found = follower.poll()
                shown.extend(event.details[0] for _, event in found.events)
                notes.extend(found.notes)

        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            looks(1)
            add(self.file, call("t1", "Bash", command="make"))
            add(theirs, {**call("s2", "Bash", command="echo sub"), "isSidechain": True})
            looks(follow.LOOK_EVERY + 1)
            # EnterWorktree: the transcript, then the directory of the
            # session, then a line that says so, as Claude Code does
            worktree = self.transcripts.with_name(
                self.transcripts.name + projects.WORKTREE_MARK + "fix"
            )
            worktree.mkdir()
            moved = worktree / self.file.name
            self.file.rename(moved)
            self.file.with_suffix("").rename(worktree / self.SESSION)
            add(moved, {"type": "relocated", "sessionId": self.SESSION})
            add(moved, call("t2", "Bash", command="make test"))
            add(
                worktree / self.SESSION / "subagents" / theirs.name,
                {**call("s3", "Bash", command="echo sub after"), "isSidechain": True},
            )
            looks(2 * follow.LOOK_EVERY + 1)
        assert shown.count("$ make") == 1
        assert shown.count("$ echo sub") == 1
        assert "$ make test" in shown
        assert "$ echo sub after" in shown
        assert "$ echo sub before" not in shown
        assert not [note for note in notes if "no longer a file" in note]
        assert not [note for note in notes if "WRITTEN ANEW" in note]

    def test_the_one_session_followed_is_followed_where_it_was_moved(self):
        # As a chat follows its session: by where its transcript is now
        follower = follow.Follower(self.host, verbose=False, only=self.file)
        shown: list[str] = []
        with mock.patch.object(tails.CaptureSidecar, "running", return_value=[]):
            follower.poll()
            add(self.file, call("t1", "Bash", command="make"))
            shown += [event.details[0] for _, event in follower.poll().events]
            worktree = self.transcripts.with_name(
                self.transcripts.name + projects.WORKTREE_MARK + "fix"
            )
            worktree.mkdir()
            moved = worktree / self.file.name
            self.file.rename(moved)
            assert not follower.transcripts.follow_only(moved)
            add(moved, call("t2", "Bash", command="make test"))
            shown += [event.details[0] for _, event in follower.poll().events]
        assert shown == ["$ make", "$ make test"]

    def test_the_calls_remembered_are_bounded_without_a_capture(self):
        timeline = stream.Timeline()
        now = time.time()

        def said(number: int, stage: Stage, when: float) -> Event:
            fields = {"id": f"c{number}", "tool": "Bash", "stage": stage}
            return Event(when, Who.CLAUDE, "bash", ["$ make"], fields, call=True)

        with mock.patch.object(stream, "MOST_CALLS", 5):
            for number in range(50):
                when = now - 5000 + number * 100
                timeline.take(said(number, Stage.CALL, when))
                if number % 2:
                    timeline.take(said(number, Stage.RESULT, when + 1))
            # Those that ended long ago are let go of, and of those that
            # never did, the oldest
            assert len(timeline._calls) <= 5
            assert "c48" in timeline._calls
        # One dated ahead does not make what is read after it too long ago
        timeline.take(said(60, Stage.CALL, now + 10**6))
        late = Event(now, Who.SANDBOX, Kind.NET, ["tcp"], {})
        timeline.take(late)
        assert "during" in late.fields

    def test_what_a_connection_is_made_during_is_bounded(self):
        # A session can leave any number of calls running without a
        # result, and every connection is looked at
        timeline = stream.Timeline()
        now = time.time()

        def issued(number: int, ago: float) -> Event:
            fields = {"id": f"c{number}", "tool": "Bash", "stage": Stage.CALL}
            ran = [f"$ make {number}"]
            return Event(now - ago, Who.CLAUDE, "bash", ran, fields, call=True)

        for number in range(30):
            timeline.take(issued(number, 100 - number))
        # Noted again under its id, it is among the latest noted
        timeline.take(issued(0, 50))
        made = Event(now, Who.SANDBOX, Kind.NET, ["tcp"], {})
        with (
            mock.patch.object(stream, "MOST_LOOKED_AT", 20),
            mock.patch.object(stream, "MOST_DURING", 5),
        ):
            timeline.take(made)
        # Looked for among the latest noted, the latest started named and
        # the others counted
        assert made.fields["during"] == ["c26", "c27", "c28", "c29", "c0"]
        assert made.fields["during_more"] == 15
        assert made.notes == ["during: $ make 0 (+19 more)"]
        alone = Event(now, Who.SANDBOX, Kind.NET, ["tcp"], {})
        timeline.take(alone)
        assert len(alone.fields["during"]) == 30
        assert "during_more" not in alone.fields

    def test_a_call_the_session_went_on_without_does_not_run_for_ever(self):
        now = time.time()
        walk = transcript.Walk("/p", WalkOptions(live=True, budget=Renewed()))
        timeline = stream.Timeline()

        def taken(ago: float, *entries: dict, step: str = "") -> list[Event]:
            """The events of entries of so long ago, each of that step of
            the model when one is named."""
            events = []
            for entry in entries:
                entry["timestamp"] = datetime.fromtimestamp(now - ago, UTC).isoformat()
                entry["message"].update({"id": step} if step else {})
                events += walk.take(entry)
            for event in events:
                timeline.take(event)
            return events

        def reached(ago: float) -> list[str]:
            """What a connection of so long ago is said to be made during."""
            made = Event(now - ago, Who.SANDBOX, Kind.NET, ["tcp"], {})
            timeline.take(made)
            return made.notes

        # Two calls of one step run side by side, and the result of one
        # says nothing of the other
        first = [call(name, "Bash", command=f"run {name}") for name in ("t1", "t2")]
        taken(86400, *first, step="m1")
        taken(86390, result("t2", "ok", 3))
        assert reached(86380) == ["during: [1] $ run t1"]
        # The session was ended there. A day later it goes on, and the
        # model takes its next step: no result of the call comes any more
        left, issued = taken(120, call("t3", "Bash", command="ls"), step="m2")
        assert (left.link, left.details) == ("1", ["of: $ run t1", transcript.WENT_ON])
        assert left.fields == {"stage": Stage.RESULT, "tool": "Bash", "id": "t1"}
        assert issued.details == ["$ ls"]
        assert reached(110) == ["during: [3] $ ls"]
        taken(100, result("t3", "ok", 3))
        assert reached(60) == ["(no call running)"]
        # Said once, and a result that comes after all is still told
        assert len(taken(50, call("t4", "Read", file_path="a"), step="m3")) == 1
        (late,) = taken(40, result("t1", "done", 3))
        assert late.details[0] == "of: $ run t1"
        # An entry that names no step tells nothing of the calls before
        taken(30, call("t5", "Bash", command="make"))
        assert len(taken(20, call("t6", "Bash", command="ls"))) == 1
        assert reached(10) == ["during: [6] $ ls (+2 more)"]

    def test_a_call_from_before_a_container_was_started_does_not_run_in_it(self):
        now = time.time()
        timeline = stream.Timeline()

        def issued(number: int, ago: float) -> Event:
            values = {"id": f"t{number}", "tool": "Bash", "stage": Stage.CALL}
            ran = ["$ make"]
            link = str(number)
            return Event(now - ago, Who.CLAUDE, "bash", ran, values, link, call=True)

        def reached(container: str) -> list[str]:
            values = {"container": container}
            made = Event(now - 5, Who.SANDBOX, Kind.NET, ["tcp"], values)
            timeline.take(made)
            return made.notes

        # Left without a result by a session that was ended while it ran
        timeline.take(issued(1, 86400))
        timeline.began("claude-proj", now - 60)
        assert reached("claude-proj") == ["(no call running)"]
        # In a container whose start is not known it may run
        assert reached("claude-proj-2") == ["during: [1] $ make"]
        timeline.take(issued(2, 30))
        assert reached("claude-proj") == ["during: [2] $ make"]
        # What goes on in another transcript has none of these calls
        timeline.let_go()
        assert reached("claude-proj-2") == ["(no call running)"]
        timeline.take(issued(3, 86400))
        assert reached("claude-proj") == ["(no call running)"]

    def test_what_is_noted_is_read_when_its_record_changed(self):
        # Asked every second, of records of thousands of lines
        new = noted.NewlyNoted(self.host)
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        changes.note_change(self.host, "claude-proj", "the model is another")
        with (
            mock.patch.object(
                notes.Notes, "read", autospec=True, side_effect=notes.Notes.read
            ) as read,
            mock.patch.object(notes, "stamp_settled", return_value=True) as settled,
        ):
            # Of the records, only that of the changes is there to read
            (first,) = new.poll()
            assert first.fields["change"] == "the model is another"
            assert read.call_count == 1
            assert new.poll() == []
            assert read.call_count == 1
            changes.note_change(self.host, "claude-proj", "and the tools")
            (second,) = new.poll()
            assert second.fields["change"] == "and the tools"
            assert read.call_count == 2
            # One that changed within the tick of a clock is read at every
            # look until it settles: two writes then can leave one stamp
            settled.return_value = False
            changes.note_change(self.host, "claude-proj", "and the hooks")
            (third,) = new.poll()
            assert third.fields["change"] == "and the hooks"
            assert new.poll() == []
            assert read.call_count == 4
            settled.return_value = True
            assert new.poll() == []
            assert new.poll() == []
            assert read.call_count == 5

    def test_a_note_of_the_millisecond_it_is_followed_from_is_given_once(self):
        # Stamped down to the millisecond, a note added right after the
        # record is followed is stamped before that
        moment = 1_765_590_434.1234567
        with mock.patch.object(time, "time", return_value=moment):
            new = noted.NewlyNoted(self.host)
            changes.note_change(self.host, "claude-proj", "the model is another")
        # Read again at every look until the record settles
        with mock.patch.object(notes, "stamp_settled", return_value=False):
            (first,) = new.poll()
            assert first.fields["change"] == "the model is another"
            assert new.poll() == []

    def test_without_into_sidecars_nothing_is_read_out_of_one(self):
        # As the dashboard follows, through a proxy that lets it list the
        # containers alone: a session's capture is not read while it runs
        capture = self.work / "capture.pcap"
        capture.write_bytes(pcap_file([]))
        about = {"project": str(self.project), "start": time.time() - 60, "pid": 1}
        listed = {
            "FAKE_PS": f"claude-proj.capture\t{json.dumps(about)}",
            "FAKE_CAPTURE": str(capture),
        }

        def read_out(into_sidecars: bool) -> list[list[str]]:
            follower = follow.Follower(
                self.host, verbose=True, into_sidecars=into_sidecars
            )
            before = len(self.calls())
            with mock.patch.dict(os.environ, listed):
                for _ in range(follow.LOOK_EVERY + 1):
                    follower.poll()
            calls = self.calls()[before:]
            assert any(call[0] == "ps" for call in calls)
            return [call for call in calls if call[0] in ("exec", "cp", "logs")]

        assert read_out(into_sidecars=False) == []
        assert read_out(into_sidecars=True)

    def test_a_named_session_is_followed_alone(self):
        other = self.write_transcript("0a", [prompt("the other one")])
        following = Following(self, "3fa9")
        add(other, prompt("more of the other"))
        add(self.file, prompt(DONE, 4))
        assert "other" not in following.until(DONE)

    def test_json_tells_a_call_from_its_result(self):
        following = Following(self, "--json")
        add(self.file, call("t1", "Bash", command="make"), result("t1", "done", 3))
        add(self.file, prompt(DONE, 4))
        said = map(json.loads, following.until(DONE).splitlines())
        asked, issued, ended, _ = (event for event in said if event["what"] != "record")
        assert (asked["what"], asked["session"]) == ("prompt", self.SESSION)
        assert (issued["stage"], issued["id"]) == ("call", "t1")
        assert issued["input"] == {"command": "make"}
        assert "failed" not in issued
        assert (ended["stage"], ended["id"]) == ("result", "t1")
        assert (ended["tool"], ended["what"]) == ("Bash", "bash")
        assert (ended["failed"], ended["output"]) == (False, "done")

    def test_what_a_session_writes_cannot_drive_the_terminal(self):
        following = Following(self)
        add(self.file, call("t1", "Bash", command="make \x1b]0;owned\x07all"))
        add(self.file, call("t2", "Bash", command="a\nforged line"), prompt(DONE, 4))
        shown = following.until(DONE)
        assert "$ make ]0;ownedall" in shown
        assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", shown)
        assert "claude   bash        $   forged line" in shown

    def test_of_what_is_said_only_the_first_line_is_shown(self):
        for form in ((), ("--verbose",)):
            following = Following(self, *form)
            add(self.file, prompt("\n  \none\n\nand more\nlines", 4), prompt(DONE, 5))
            shown = following.until(DONE)
            assert "prompt      one\n" in shown
            assert "and more" not in shown
            following.stop()

    def test_json_has_all_of_what_is_said(self):
        following = Following(self, "--json")
        add(self.file, prompt("one\n\ntwo", 4), prompt(DONE, 5))
        said = [json.loads(line) for line in following.until(DONE).splitlines()]
        # What is said of the following and its records, then the events
        assert said[0]["what"] == said[1]["what"] == "record"
        assert said[0]["lines"][0].startswith("following   ")
        assert "no session of this project is recorded" in said[1]["lines"][0]
        told = [event for event in said if event["what"] != "record"]
        assert told[1]["text"] == "one\n\ntwo"

    def test_a_step_of_the_model_says_what_it_used_once_with_verbose(self):
        following = Following(self, "--verbose")
        usage = {"input_tokens": 500, "output_tokens": 90, "cache_read_input_tokens": 1}
        entries = [call("t1", "Bash", command="make"), call("t2", "Bash", command="ls")]
        for entry in entries:
            entry["message"].update(id="msg_1", usage=usage)
        add(self.file, *entries, prompt(DONE, 4))
        shown = following.until(DONE)
        assert shown.count("claude   step        90 tokens out, 501 in (500 new)") == 1
        assert shown.index("step        90") < shown.index("$ make")
        entries[0]["message"]["id"] = entries[1]["message"]["id"] = "msg_2"
        add(self.file, *entries, prompt("once more", 5))
        assert "step" not in Following(self).until("once more")

    def test_colour_marks_what_a_line_is(self):
        following = Following(self, FORCE_COLOR="1")
        fetch = call("t2", "WebFetch", url="https://good.test")
        add(self.file, call("t1", "Bash", command="make"), fetch, prompt(DONE, 4))
        shown = following.until(DONE)
        assert (
            "\x1b[34mclaude   webfetch    [2] arg url: https://good.test\x1b[0m"
            in shown
        )
        assert "\x1b[2m# session" in shown
        assert "\x1b[33mclaude   bash        [1] $ make\x1b[0m" in shown
        assert "\x1b[2muser     prompt      fix the build\x1b[0m" in shown

    def test_without_a_session_it_waits_for_one(self):
        self.file.unlink()
        following = Following(self)
        following.until("# no session of this project yet")
        self.write_transcript("0b", [prompt("the first")])
        assert "# session     0b  the first" in following.until("the first")

    def test_as_json_lines_the_events_are_walked_for_their_values_alone(self):
        for form, lines in (("--json", False), ("--verbose", True)):
            with mock.patch.object(follow, "Follower") as made:
                made.return_value.poll.side_effect = KeyboardInterrupt
                assert follow.follow(self.host, [form]) == 0
            assert made.call_args.kwargs["lines"] is lines

    def test_a_list_cannot_be_followed(self):
        result = self.launch("--trace", "--follow", "list")
        assert result.status == 1
        assert "usage: claude-airlock --trace" in result.stderr

    def test_nothing_is_asked_of_docker_about_another_project(self):
        about = {"project": "/elsewhere", "start": 5, "pid": 1}
        ps = "claude-other.capture\t" + json.dumps(about)
        following = Following(self, FAKE_PS=ps)
        shown = following.until("fix the build")
        following.stop()
        assert "# network     no session of this project is recorded" in shown
        assert [c for c in self.calls() if c[0] != "ps"] == []


class FollowNetworkTest(LauncherTest):
    SIDECAR = "claude-proj.capture"

    @pytest.fixture(autouse=True)
    def watched_session(self, sandbox: None) -> None:
        self.now = time.time()
        stamp = datetime.fromtimestamp(self.now + 20, UTC).isoformat()
        self.last = {"type": "user", "timestamp": stamp, "message": {"content": DONE}}
        self.file = self.write_transcript("0a", [prompt("long ago")])
        about = {"project": str(self.project), "start": self.now, "pid": os.getpid()}
        self.ps = f"{self.SIDECAR}\t{json.dumps(about)}"

    def test_what_the_other_parts_of_the_capture_hold_is_followed_too(self):
        main, dns = self.work / "capture.pcap", self.work / "dns.pcap"
        main.write_bytes(pcap_file([(self.now + 2, tcp("198.51.100.7", 443), True)]))
        answer_ = dns_response("good.test", "198.51.100.7")
        dns.write_bytes(pcap_file([(self.now + 1, answer_, False)]))
        following = Following(
            self,
            FAKE_PS=self.ps,
            FAKE_CAPTURE=str(main),
            FAKE_CAPTURE_DNS=str(dns),
        )
        shown = following.until("198.51.100.7")
        assert "tcp/https good.test (198.51.100.7):443" in shown

    def test_a_tcpdump_that_died_is_said_while_following(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self,
            FAKE_PS=self.ps,
            FAKE_CAPTURE=str(captured),
            FAKE_CAPTURE_DIED="dns:137",
        )
        shown = following.until("INCOMPLETE")
        assert (
            "# network     the capture of claude-proj is INCOMPLETE, a recorder"
            " ended before the session did: dns (status 137)" in shown
        )
        # Once, not at every look
        add(self.file, self.last)
        assert "INCOMPLETE" not in following.until(DONE)

    def test_a_tcpdump_at_its_packet_limit_is_not_said_to_have_died(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured), FAKE_CAPTURE_DIED="dns:0"
        )
        add(self.file, self.last)
        assert "INCOMPLETE" not in following.until(DONE)

    def test_connections_show_as_the_capture_grows(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        shown = following.until("203.0.113.9")
        assert "# network     following the capture of claude-proj" in shown
        assert (
            "sandbox  net         [n1] tcp/https good.test (198.51.100.7):443" in shown
        )
        assert "lookup" not in shown
        # Made a while ago: a connection is shown once it has had the
        # moment in which what tells of it comes
        more = pcap_file([(time.time() - 1, tcp("192.0.2.44", 6379), True)])
        with open(captured, "ab") as growing:
            # Without the header of the file, and the packet in two parts
            growing.write(more[24:-10])
        add(self.file, prompt("in between"))
        assert "192.0.2.44" not in following.until("in between")
        with open(captured, "ab") as growing:
            growing.write(more[-10:])
        add(self.file, self.last)
        shown = following.until(DONE)
        # Numbered after those the capture had before
        assert shown.count("sandbox  net         [n4] tcp/redis 192.0.2.44:6379") == 1
        assert "198.51.100.7" not in shown
        # Every part of the capture is read by one command, from where
        # each was read to
        script = tails.captured_since.__globals__["READ_SCRIPT"]
        reads = [c for c in self.calls() if c[:1] == ["exec"] and script in c]
        assert reads[0][:6] == ["exec", self.SIDECAR, "sh", "-c", script, "sh"]
        assert reads[0][6] == str(capture_module.READ_MOST)
        # The ring of the latest part too, whose file of that name is never
        # there: what it has is read from its copy once the session ended
        assert reads[0][7:10] == [
            "/capture.pcap:0",
            "/latest/ring.pcap:0",
            "/dns.pcap:0",
        ]
        assert len(reads[0][7:]) == len(tails.PARTS)
        assert f"/capture.pcap:{len(sample_capture(self.now))}" in reads[1]

    def test_how_a_session_is_doing_shows_as_its_watcher_says_it(self):
        about = {"project": str(self.project), "start": self.now, "pid": os.getpid()}
        # Where the watcher says it, a file of the launcher's
        said = Path(processes.aloud_path(self.host, "claude-proj.procs"))
        lines = [
            # From before the following began, and not about its health
            {"t": self.now - 60, "health": {"mem": [1, 2**34]}},
            {"t": self.now + 60, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x"]},
            {"t": self.now + 60, "health": {"mem": [2**31, 2**34], "cpu": 12.0}},
            {"t": self.now + 61, "oom": 1, "gone": [[812, 2**33, "node"]]},
            "not a line of it",
        ]
        said.write_text("".join(json.dumps(line) + "\n" for line in lines))
        following = Following(self, FAKE_PS=f"claude-proj.procs\t{json.dumps(about)}")
        shown = following.until("OUT OF MEMORY")
        assert shown.count("sandbox  health") == 2
        assert "sandbox  health      mem 2g of 16g (12%)  cpu 12%" in shown
        assert "gone since: [812] node 8g" in shown
        # Read on from where it was, nothing of it is shown again
        add(self.file, self.last)
        assert "health" not in following.until(DONE)
        # Read on the host: neither docker's log of the watcher, which a
        # session given the docker socket can read too, nor anything run
        # next to the session
        assert [c for c in self.calls() if c[:1] in (["logs"], ["exec"])] == []

    def test_what_becomes_of_a_connection_shows_when_it_does(self):
        captured = self.work / "capture.pcap"
        there = "198.51.100.7"
        opened = [
            (self.now + 1, tcp(there, 443, sequence=1000), True),
            (self.now + 1, answer(there, 443, sequence=5000), False),
        ]
        captured.write_bytes(pcap_file(opened))
        following = Following(
            self, "--json", FAKE_PS=self.ps, FAKE_CAPTURE=str(captured)
        )
        shown = map(json.loads, following.until(there).splitlines())
        (start,) = (event for event in shown if event["what"] == "net")
        assert (start["stage"], start.get("outcome")) == ("open", None)
        closing = tcp(there, 443, 0x11, sequence=1101, acknowledged=5201)
        with open(captured, "ab") as growing:
            growing.write(pcap_file([(self.now + 4, closing, True)])[24:])
        end = json.loads(following.until(there).splitlines()[-1])
        assert (end["stage"], end["outcome"]) == ("outcome", "closed")
        assert (end["seconds"], end["bytes_out"], end["bytes_in"]) == (3.0, 100, 200)
        assert end["source_port"] == start["source_port"]

    def test_a_connection_is_put_with_the_call_running_then(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        following.until("long ago")
        now = datetime.fromtimestamp(time.time(), UTC).isoformat()
        running = call("t1", "Bash", command="curl good.test")
        add(self.file, {**running, "timestamp": now})
        following.until("$ curl good.test")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        shown = following.until("198.51.100.7")
        assert "198.51.100.7:443  opened  during: [1] $ curl good.test\n" in shown

    def test_a_call_from_before_the_session_was_started_is_not_running_in_it(self):
        # Left without a result by a session that was ended while it ran,
        # in a transcript the session of now goes on in
        add(self.file, call("t0", "Bash", command="npm install"))
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        following.until("$ npm install")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        shown = following.until("198.51.100.7")
        assert "198.51.100.7:443  opened  (no call running)\n" in shown

    def test_verbose_adds_the_lookups(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self, "--verbose", FAKE_PS=self.ps, FAKE_CAPTURE=str(captured)
        )
        shown = following.until("203.0.113.9")
        assert "sandbox  dns         lookup good.test" in shown

    def test_the_requests_of_a_filtered_session_show_as_they_are_logged(self):
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-gone", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.write_text(
            f"{self.now:.3f} 0 {mine} TCP_DENIED/403 9 CONNECT before.test:443 - -\n"
        )
        following = Following(
            self, FAKE_PS="claude-proj\nclaude-egress-proxy", FAKE_ACCESS_LOG=str(log)
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT"
                " \x1b[31mevil.test:443 - -\n"
                f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                " theirs.test:443 - -\n"
                f"{self.now + 7:.3f} 200 {mine} TCP_TUNNEL/200 4000 CONNECT half"
            )
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "net         proxy/https CONNECT [31mevil.test:443 DENIED 300 B" in shown
        for absent in ("before.test", "theirs.test", "half", "\x1b"):
            assert absent not in shown

    def test_without_into_sidecars_the_proxys_log_is_read_where_mounted(self):
        # As the dashboard follows, given the volume of the proxy's log:
        # what a filtered session asks of the proxy shows as it runs, and
        # docker is asked to list containers alone
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-gone", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.write_text(
            f"{self.now:.3f} 0 {mine} TCP_DENIED/403 9 CONNECT before.test:443 - -\n"
        )
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        follower = follow.Follower(mounted, verbose=True, into_sidecars=False)
        before = len(self.calls())

        def asked() -> list[tuple[str, object]]:
            found = follower.poll()
            return [
                (str(event.fields["url"]), event.fields["container"])
                for _, event in found.events
                if event.kind is Kind.NET
            ]

        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            # Not what was logged before the following began
            assert asked() == []
            with open(log, "a") as logged:
                logged.write(
                    f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT"
                    " denied.test:443 - -\n"
                    f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                    " theirs.test:443 - -\n"
                    f"{self.now + 7:.3f} 200 {mine} TCP_TUNNEL/200 4000 CONNECT half"
                )
            assert asked() == [("denied.test:443", "claude-proj")]
            with open(log, "a") as logged:
                logged.write(" - -\n")
            assert asked() == [("half", "claude-proj")]
        calls = self.calls()[before:]
        assert any(call[0] == "ps" for call in calls)
        assert not [call for call in calls if call[0] in ("exec", "cp", "logs")]

    def test_a_host_the_proxy_let_a_session_through_to_is_new_as_it_is_logged(self):
        # As the dashboard follows a filtered session, with no capture
        # read: where it went is what the proxy let it through to
        mine = "172.20.0.5"
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        known = net_events.destination_key("tcp", "good.test", "", 443)
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({known: 1}))
        log = self.work / "access.log"
        log.write_text("")
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        follower = follow.Follower(mounted, verbose=True, into_sidecars=False)
        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            follower.poll()
            asked = (
                ("TCP_TUNNEL/200", "good.test:443"),
                ("TCP_DENIED/403", "evil.test:443"),
                ("TCP_TUNNEL/200", "paste.test:443"),
                ("TCP_TUNNEL/200", "paste.test:443"),
            )
            with open(log, "a") as logged:
                for later, (said, url) in enumerate(asked):
                    line = f"{self.now + later:.3f} 0 {mine} {said} 50 CONNECT {url}"
                    logged.write(f"{line} - -\n")
            new = [
                (event.fields["url"], net_events.NEW in event.notes)
                for _, event in follower.poll().events
                if event.kind is Kind.NET
            ]
        assert new == [
            ("good.test:443", False),
            ("evil.test:443", False),
            ("paste.test:443", True),
            ("paste.test:443", False),
        ]

    def test_a_session_started_beside_has_every_line_followed_say_which(self):
        # Two sessions of the project run by the record of starts, one
        # behind the egress filter and the other with nothing recorded of
        # it: what the proxy logs of the first says which container it is
        # of as a use of a door does, by the one count of sessions. What
        # follows the first alone has nothing to tell apart
        mine = "172.20.0.5"
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        for name, filtered in (("claude-proj", True), ("claude-proj-2", False)):
            start = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, name, start)
        log = self.work / "access.log"
        log.write_text("")
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        asked = f"0 {mine} TCP_TUNNEL/200 50 CONNECT good.test:443 - -"

        def followed(container: str | None) -> dict[str, str]:
            follower = follow.Follower(
                mounted, verbose=True, container=container, into_sidecars=False
            )
            follower.poll()
            with open(log, "a") as logged:
                logged.write(f"{self.now:.3f} {asked}\n")
            # A note is of the thousandth of a second it was added in
            with mock.patch.object(time, "time", return_value=time.time() + 5):
                doors.note_use(self.host, "claude-proj", doors.Door.DOCKER, path="/x")
            return {event.what: event.tag for _, event in follower.poll().events}

        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            tagged = {"net": "[claude-proj]", "docker": "[claude-proj]"}
            assert followed(None) == tagged
            assert followed("claude-proj") == {"net": "", "docker": ""}

    def test_sessions_followed_together_are_told_apart_by_container(self):
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-proj-2", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.touch()
        following = Following(
            self,
            FAKE_PS="claude-proj\nclaude-proj-2\nclaude-egress-proxy",
            FAKE_ACCESS_LOG=str(log),
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT"
                " mine.test:443 - -\n"
                f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                " theirs.test:443 - -\n"
            )
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "net         [claude-proj] proxy/https CONNECT mine.test:443" in shown
        assert (
            "net         [claude-proj-2] proxy/https CONNECT theirs.test:443" in shown
        )

    def test_a_filtered_session_is_followed_with_its_capture(self):
        # As CLAUDE_AIRLOCK_NET_FILTER=1 has it: the proxy's log and the
        # capture, both read in one follow
        mine = "172.20.0.5"
        self.state.mkdir(parents=True)
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        log = self.work / "access.log"
        log.touch()
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(
            self,
            FAKE_PS=f"{self.ps}\nclaude-proj\nclaude-egress-proxy",
            FAKE_CAPTURE=str(captured),
            FAKE_ACCESS_LOG=str(log),
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT"
                " mine.test:443 - -\n"
            )
        assert "proxy/https CONNECT mine.test:443" in following.until("mine.test")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        assert "198.51.100.7:443" in following.until("198.51.100.7")

    def test_a_host_new_behind_the_filter_is_said_once_of_capture_and_log(self):
        # The capture has a connection ask the proxy for a host as it is
        # made, the proxy's log has the request once its tunnel is over:
        # the two are one reach of the host, new on the first of them
        mine, proxy = "172.20.0.5", "172.20.0.2"
        self.state.mkdir(parents=True)
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-proj", filtered)
        # Not the first session of the project, whose places are all new
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({"tcp usual.test 443": 1}))
        log = self.work / "access.log"
        log.touch()
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(
            self,
            FAKE_PS=f"{self.ps}\nclaude-proj\nclaude-egress-proxy",
            FAKE_CAPTURE=str(captured),
            FAKE_ACCESS_LOG=str(log),
        )
        shown = following.until("long ago")
        ask = b"CONNECT paste.test:443 HTTP/1.1\r\n\r\n"
        made = time.time()
        tunnel = [
            (made, tcp(proxy, EGRESS_PORT, sequence=100), True),
            (made, answer(proxy, EGRESS_PORT, sequence=500), False),
            (made + 0.01, tcp(proxy, EGRESS_PORT, 0x18, ask, sequence=101), True),
        ]
        with open(captured, "ab") as growing:
            growing.write(pcap_file(tunnel)[24:])
        shown += following.until("asked for paste.test:443")
        with open(log, "a") as logged:
            logged.write(
                f"{made + 1:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT paste.test:443 - -\n"
            )
        shown += following.until("CONNECT paste.test:443")
        new = [line for line in shown.splitlines() if net_events.NEW in line]
        assert len(new) == 1
        assert "asked for paste.test:443" in new[0]

    def test_a_capture_is_told_where_the_model_is_by_its_session_s_start(self):
        gateway = "llm-gw.corp.test"
        start = Start.of(Settings(), DOCKERS_OWN, "", [], ssh_agent=False)
        start = start.with_model_hosts([gateway])
        note_start(self.host, "claude-proj", start)
        # Over, its name is the next session's to take
        note_start(self.host, "claude-old", start)
        note_end(self.host, "claude-old")
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecars = [
            (capture_module.CaptureSidecar.name_for(name), self.now)
            for name in ("claude-proj", "claude-old", "claude-new")
        ]
        network._follow_captures(sidecars, follow.Round())

        def hosts() -> dict[str, frozenset[str]]:
            tails = network._captures.values()
            return {tail.session: tail.places.hosts for tail in tails}

        assert hosts() == {
            "claude-proj": {gateway},
            "claude-old": frozenset(),
            "claude-new": frozenset(),
        }
        # Noted after its capture was started, as a launch does
        note_start(self.host, "claude-new", start)
        network.poll_notes(follow.Round())
        assert hosts()["claude-new"] == {gateway}

    def test_a_capture_is_told_its_session_is_filtered_by_its_start(self):
        # Before anything of the session is shown of its capture: by its
        # address that is known only once the session is up, and what it
        # asked the proxy for would be told as the proxy's own address
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-proj", filtered)
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecars = [
            (capture_module.CaptureSidecar.name_for(name), self.now)
            for name in ("claude-proj", "claude-new")
        ]
        network._follow_captures(sidecars, follow.Round())

        def behind() -> dict[str, bool]:
            return {tail.session: tail.filtered for tail in network._captures.values()}

        assert behind() == {"claude-proj": True, "claude-new": False}
        note_start(self.host, "claude-new", filtered)
        network.poll_notes(follow.Round())
        assert behind() == {"claude-proj": True, "claude-new": True}

    def test_the_next_start_of_a_container_is_not_told_to_the_capture_before(self):
        # A session ends and the next takes the name of its container,
        # started another way, while the capture of the first waits for
        # its last look: what is read of it then is still of a session
        # started as the first was
        gateway = "llm-gw.corp.test"
        for filtered in (True, False):
            first = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", first)
            network = follow.Follower(self.host, verbose=False).network
            # A note is of the thousandth of a second it was added in
            time.sleep(0.002)
            sidecar = (capture_module.CaptureSidecar.name_for("claude-proj"), self.now)
            network._follow_captures([sidecar], follow.Round())
            (tail,) = network._captures.values()
            note_end(self.host, "claude-proj")
            later = Start.of(
                Settings(net_filter=not filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", later.with_model_hosts([gateway]))
            network.poll_notes(follow.Round())
            assert (tail.filtered, tail.places.hosts) == (filtered, frozenset())
            note_end(self.host, "claude-proj")

    def test_the_start_of_a_session_never_over_is_not_told_to_the_next_capture(self):
        # A launcher was killed: its session is never noted over, and is
        # the one of its container's name that runs, by the record, until
        # the next start is noted, which is after the next capture is
        # started. A capture followed in that time is not told the start
        # of the session before, started another way, and is told its
        # own as it is noted
        gateway = "llm-gw.corp.test"
        for filtered in (True, False):
            killed = Start.of(
                Settings(net_filter=not filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", killed.with_model_hosts(["old.test"]))
            # A note is of the thousandth of a second it was added in
            time.sleep(0.002)
            network = follow.Follower(self.host, verbose=False).network
            name = capture_module.CaptureSidecar.name_for("claude-proj")
            network._follow_captures([(name, time.time())], follow.Round())
            (tail,) = network._captures.values()
            assert (tail.filtered, tail.places.hosts) == (False, frozenset())
            time.sleep(0.002)
            own = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", own.with_model_hosts([gateway]))
            network.poll_notes(follow.Round())
            assert (tail.filtered, tail.places.hosts) == (filtered, {gateway})
            note_end(self.host, "claude-proj")

    def test_a_start_noted_is_told_to_its_capture_ahead_of_the_read(self):
        # A start is noted once the capture of its session is started, and
        # before anything of the session is in it: the capture is told of
        # it ahead of the read that shows what it took
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecar = (capture_module.CaptureSidecar.name_for("claude-new"), self.now)
        network._follow_captures([sidecar], follow.Round())
        (tail,) = network._captures.values()
        assert not tail.filtered
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-new", filtered)
        told: list[bool] = []

        def read(found: follow.Round, read: bool = True) -> bool:
            told.append(tail.filtered)
            return False

        with (
            mock.patch.object(network, "poll", side_effect=read),
            mock.patch.object(network, "look"),
        ):
            network.paced(follow.Round(), first=False, stirred=True)
        assert told == [True]

    def watched(self, *lines: dict) -> str:
        """The watcher of the session next to its capture, which says
        these lines aloud, to the file of the launcher's it is given:
        what docker lists of the two."""
        about = {"project": str(self.project), "start": self.now, "pid": os.getpid()}
        said = Path(processes.aloud_path(self.host, "claude-proj.procs"))
        said.write_text("".join(json.dumps(line) + "\n" for line in lines))
        return f"{self.ps}\nclaude-proj.procs\t{json.dumps(about)}"

    def test_a_connection_says_which_process_made_it_as_it_is_made(self):
        then = time.time() - 5
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([(then, tcp("198.51.100.7", 443), True)]))
        both = self.watched(
            {"t": then - 1, "pid": 640, "ppid": 1, "exe": "/bin/bash", "argv": ["sh"]},
            {
                "t": then,
                "pid": 812,
                "ppid": 640,
                "exe": "/usr/bin/curl",
                "argv": ["curl", "-sS", "https://good.test"],
            },
            {
                "t": then,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {"t": then, "listen": 8080, "on": "0.0.0.0", "pids": [812]},
        )
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        who = "by: [812] curl -sS https://good.test < bash"
        assert f"tcp/https 198.51.100.7:443  opened  {who}" in shown
        assert f"listen      tcp 0.0.0.0:8080  OPEN to its network  {who}" in shown
        # Nothing is run next to the session for it, the watcher is heard
        assert [
            c[:2] for c in self.calls() if c[:1] == ["exec"] and "sh" not in c
        ] == []

    def test_the_process_of_a_connection_is_said_once_and_claude_briefly(self):
        then = time.time() - 5
        captured = self.work / "capture.pcap"
        # One connection opened, used and closed, one of Claude Code's own
        # and one of a claude a command started, the two to a port without a
        # name: which ports have one is the host's services file to say
        captured.write_bytes(
            pcap_file(
                [
                    (then, tcp("198.51.100.7", 443), True),
                    (then, answer("198.51.100.7", 443), False),
                    (
                        then + 0.1,
                        tcp("198.51.100.7", 443, 0x18, b"x" * 500, 1, 1),
                        True,
                    ),
                    (then + 1, tcp("198.51.100.7", 443, 0x11, b"", 501, 1), True),
                    (then + 1, answer("198.51.100.7", 443, 0x11, 1, 502), False),
                    (then + 2, tcp("198.51.100.8", UNNAMED), True),
                    (then + 3, tcp("198.51.100.9", UNNAMED), True),
                ]
            )
        )
        claude = "/usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        init = ["/sbin/docker-init", "--", "claude"]
        both = self.watched(
            {"t": then - 9, "pid": 1, "ppid": 0, "exe": init[0], "argv": init},
            {
                "t": then - 9,
                "pid": 2,
                "ppid": 1,
                "exe": claude,
                "argv": ["claude", "-p"],
            },
            {"t": then - 1, "pid": 640, "ppid": 2, "exe": "/bin/bash", "argv": ["sh"]},
            {
                "t": then,
                "pid": 812,
                "ppid": 640,
                "exe": "/usr/bin/curl",
                "argv": ["curl", "-sS", "https://good.test"],
            },
            {
                "t": then,
                "pid": 813,
                "ppid": 640,
                "exe": claude,
                "argv": ["claude", "-p"],
            },
            {
                "t": then,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {
                "t": then,
                "port": 40000 + UNNAMED,
                "to": "198.51.100.8",
                "to_port": UNNAMED,
                "pids": [2],
            },
            {
                "t": then,
                "port": 40000 + UNNAMED,
                "to": "198.51.100.9",
                "to_port": UNNAMED,
                "pids": [813],
            },
        )
        curl = "by: [812] curl -sS https://good.test < bash"
        nested = "by: [813] claude.exe -p < bash < Claude Code"
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        # Up to the session's Claude Code
        assert f"[n1] tcp/https 198.51.100.7:443  opened  {curl} < Claude Code" in shown
        (closed,) = [line for line in shown.splitlines() if "closed after" in line]
        assert "by: " not in closed
        assert f"[n2] tcp 198.51.100.8:{UNNAMED}  opened  by: [2] Claude Code" in shown
        assert f"[n3] tcp 198.51.100.9:{UNNAMED}  opened  {nested}" in shown
        # Verbose, all of it is said
        verbose = Following(
            self, "--verbose", FAKE_PS=both, FAKE_CAPTURE=str(captured)
        ).until(DONE)
        (closed,) = [line for line in verbose.splitlines() if "closed after" in line]
        assert f"{curl} < claude.exe < docker-init" in closed
        assert "by: [2] claude.exe -p < docker-init" in verbose

    def test_a_watcher_that_says_no_more_aloud_is_said_once(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        both = self.watched({"t": time.time() - 5, "note": "hushed"})
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        shown = following.until("no longer said")
        assert (
            "# processes   which process makes a connection is no longer said as"
            " claude-proj runs" in shown
        )
        add(self.file, self.last)
        assert "no longer said" not in following.until(DONE)

    def test_what_a_watcher_says_no_more_of_is_said_as_what_it_is(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        then = time.time() - 5
        # A command line written to read as the watcher's word is none
        forged = '\n{"t": 1.0, "note": "hushed"}\n'
        both = self.watched(
            {"t": then, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x", forged]},
            {"t": then, "note": "opened hushed"},
            {"t": then, "note": "listeners hushed"},
            {"t": then, "note": "starts hushed"},
        )
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        shown = following.until("wait for connections are no longer said")
        assert (
            "# processes   the files of secrets its processes open are no longer"
            " said as claude-proj runs, its watcher said as much as it says aloud:"
            " --trace has them all once the session is over\n"
        ) in shown
        assert (
            "# processes   its sockets that start to wait for connections are no"
            " longer said as claude-proj runs" in shown
        )
        add(self.file, self.last)
        shown += following.until(DONE)
        assert shown.count("no longer said") == 2
        # Neither what it still says, nor what is not shown as it is said
        assert "which process makes a connection" not in shown
        assert "programs it starts" not in shown

    @staticmethod
    def looked(network: follow.NetworkFollower, looks: int = 1) -> list[str]:
        """What so many looks of what follows the network give, one after
        the other as the dashboard has it look, without reading into a
        sidecar: the first line of each event."""
        shown = []
        for _ in range(looks):
            found = follow.Round()
            network.paced(found, False, False)
            shown += [event.lines[0] for _, event in found.events]
        return shown

    def test_what_a_session_recorded_from_outside_did_last_is_shown_once_over(self):
        record = HealthRecord.begin(self.host, "claude-proj", "runsc")
        record.note(note=Note.MONITORED)
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        record.note_at(None, False, cat)
        login = {"opened": "/home/me/.config/gh/hosts.yml", "secret": "gh"}
        record.note_at(None, True, {**login, "pids": [7]})
        network = follow.Follower(self.host, True, into_sidecars=False).network
        gh = "/home/me/.config/gh/hosts.yml, the login of gh, OPENED  by: [7] cat x"
        assert self.looked(network) == [gh]
        # Its last moment: a key is read, under a name written to draw on
        # the terminal, it runs out of memory, and its record is kept
        key = {"opened": "/home/me/.ssh/id_ed25519\n\x1b[2J", "secret": "ssh"}
        record.note_at(None, True, {**key, "pids": [7]})
        record.note(oom=1, gone=[[7, 2**33, "cat"]])
        record.keep(self.host, time.time())
        last = self.looked(network, follow.LOOK_EVERY)
        assert last[0] == (
            "/home/me/.ssh/id_ed25519\\n[2J, a file of SSH, OPENED  by: [7] cat x"
        )
        assert last[1:] == [
            "OUT OF MEMORY, a process was ended for it  gone since: [7] cat 8g"
        ]
        # Once: its record is read no more
        assert self.looked(network, 2 * follow.LOOK_EVERY) == []
        assert network._records == {}
        assert network._over == []

    def said_aloud(self, started: float, *lines: dict) -> tuple[Path, str]:
        """The file the watcher of claude-proj started then says aloud to,
        as its launcher began it, with what the watcher said since, and
        what docker lists of that watcher."""
        watcher = processes.Watcher.name_for("claude-proj")
        about = {"project": str(self.project), "start": started, "pid": os.getpid()}
        whose = {"t": started, "note": Note.WHOSE, "session": "claude-proj", **about}
        aloud = Path(processes.aloud_path(self.host, watcher))
        aloud.write_text("".join(json.dumps(line) + "\n" for line in (whose, *lines)))
        return aloud, f"{watcher}\t{json.dumps(about)}"

    def test_what_a_watcher_said_last_is_shown_once_its_session_is_over(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        aloud, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        # Up to the look that asks docker again which watchers run
        assert self.looked(network, follow.LOOK_EVERY) == []
        # Its last moment: a key is read, under a name written to draw on
        # the terminal, and the session ends, its watcher with it
        key = {"opened": "/home/me/.ssh/id_ed25519\n\x1b[2J", "secret": "ssh"}
        with open(aloud, "a") as said:
            said.write(json.dumps({"t": time.time(), **key, "pids": [7]}) + "\n")
        monkeypatch.setenv("FAKE_PS", "")
        assert self.looked(network) == [
            "/home/me/.ssh/id_ed25519\\n[2J, a file of SSH, OPENED  by: [7] cat x"
        ]
        assert network._watchers == {}
        assert self.looked(network, 2 * follow.LOOK_EVERY) == []

    def test_what_the_next_session_of_a_name_says_is_not_read_as_the_last_of_one(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        aloud, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        assert self.looked(network, follow.LOOK_EVERY) == []
        # Over, and the next session of the project has its name by the
        # next look at what docker lists: its watcher was given a file of
        # the same name, which holds more than was read of the first
        key = {"opened": "/home/me/.ssh/id_ed25519", "secret": "ssh", "pids": [9]}
        later = [{"t": self.now + 5, **cat, "pid": 9, "argv": ["cat", "y" * 200]}]
        later.append({"t": self.now + 6, **key})
        aloud, listed = self.said_aloud(self.now + 5, *later)
        monkeypatch.setenv("FAKE_PS", listed)
        shown = self.looked(network, 2 * follow.LOOK_EVERY)
        # Said once, by what follows the session it is of
        assert len(shown) == 1
        assert shown[0].startswith("/home/me/.ssh/id_ed25519, a file of SSH, OPENED")
        (tail,) = network._watchers.values()
        assert [process.pid for process in tail.record.processes] == [9]
        # Nor is a file that is gone read: its launcher let go of it
        aloud.unlink()
        monkeypatch.setenv("FAKE_PS", "")
        assert self.looked(network, 2 * follow.LOOK_EVERY) == []

    def test_what_the_next_session_of_a_name_says_is_read_once_as_it_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        _, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        # The look that asks docker which watchers run: the next ones read
        # what is said alone, until docker is asked again
        assert self.looked(network) == []
        # Meanwhile the session is over and the next of the project runs
        # in a container of its name: its watcher was given a file of the
        # same name, which holds more than was read of the first
        key = {"opened": "/home/me/.ssh/id_ed25519", "secret": "ssh", "pids": [9]}
        later = [{"t": self.now + 5, **cat, "pid": 9, "argv": ["cat", "y" * 200]}]
        later.append({"t": self.now + 6, **key})
        _, listed = self.said_aloud(self.now + 5, *later)
        monkeypatch.setenv("FAKE_PS", listed)
        # Not read on by what followed the first, from where that was
        assert self.looked(network, follow.LOOK_EVERY - 1) == []
        (first,) = network._watchers.values()
        assert [process.pid for process in first.record.processes] == [7]
        # Once docker is asked, by what follows the second, from its
        # start: said once, with the process the second is known to run
        shown = self.looked(network, 2 * follow.LOOK_EVERY)
        assert len(shown) == 1
        assert shown[0].startswith(
            "/home/me/.ssh/id_ed25519, a file of SSH, OPENED  by: [9] cat yyy"
        )
        (second,) = network._watchers.values()
        assert [process.pid for process in second.record.processes] == [9]

    def test_a_destination_the_project_did_not_reach_before_is_said_to_be_new(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        record = Path(self.host.state.destinations.path)
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"tcp good.test 443": 1}))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "tcp/postgres 10.0.0.7:5432  opened  NEW for this project" in shown
        assert shown.count("NEW for this project") == 2
        known_ones = [line for line in shown.splitlines() if "good.test" in line]
        assert known_ones
        assert not [line for line in known_ones if "NEW" in line]

    def test_nothing_is_new_to_a_project_that_has_no_record_yet(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        assert "NEW" not in following.until(DONE)

    def test_who_connects_to_the_session_shows_as_they_do(self):
        then, them = time.time() - 5, "172.20.0.9"
        captured = self.work / "capture.pcap"
        captured.write_bytes(
            pcap_file(
                [
                    (then, knock(them, 8080), False),
                    (then, taken_up(them, 8080), True),
                ]
            )
        )
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        shown = following.until(them)
        assert (
            "sandbox  net         [n1] tcp IN from 172.20.0.9 to its port 8080" in shown
        )

    def followed_here(
        self, monkeypatch: pytest.MonkeyPatch, **env: str
    ) -> tuple[follow.Follower, list[float]]:
        """The session followed in this process, as a chat follows it,
        against the fake docker, with what more it is run with, and the
        clock the follower goes by, moved on by hand. What its capture
        holds was made a while ago, and is all shown at the first look."""
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        for name, value in {"FAKE_PS": self.ps, "FAKE_CAPTURE": str(captured)}.items():
            monkeypatch.setenv(name, value)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        clock = [time.monotonic()]
        monkeypatch.setattr(follow.time, "monotonic", lambda: clock[0])
        return follow.Follower(self.host, verbose=False), clock

    @staticmethod
    def network_notes(found: follow.Round) -> list[str]:
        return [
            note.split(maxsplit=1)[1] for note in found.notes if note.startswith("net")
        ]

    def capture_reads(self) -> int:
        """How many times the capture was read so far."""
        script = capture_module.READ_SCRIPT
        return sum(
            c[:2] == ["exec", self.SIDECAR] and script in c for c in self.calls()
        )

    def test_docker_that_cannot_be_started_is_said_once_and_asked_again(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A process docker could not be given: said in its own words, not
        # as docker that was not found, and asked again later rather than
        # given up on for good
        follower, clock = self.followed_here(monkeypatch)
        unforked = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        said = []
        with mock.patch.object(docker_module.subprocess, "run", side_effect=unforked):
            for _ in range(follow.LOOK_EVERY + 2):
                said += self.network_notes(follower.poll())
                clock[0] += follow.QUIET_MOST
        # Nor is it said that no session is recorded: that is not known
        assert said == [
            (
                f"{follow.NOT_ALL_FOLLOWED} while docker fails (docker ps cannot be"
                " started: Resource temporarily unavailable), it is asked again later"
            )
        ]
        # Once it answers, the next read looks at what runs, and says so
        assert self.network_notes(follower.poll()) == [
            "following the capture of claude-proj",
            "all followed again, from where it was: docker answers",
        ]
        clock[0] += follow.QUIET_MOST
        assert self.network_notes(follower.poll()) == []

    def test_a_source_docker_fails_for_does_not_end_the_read_of_the_others(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The capture of a filtered session cannot be read, docker
        # failing for it alone: the proxy's log of it still is, and the
        # follow or the chat goes on
        mine = "172.20.0.5"
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps(
                {
                    "name": "claude-proj",
                    "project": str(self.project),
                    "ip": mine,
                    "start": self.now,
                }
            )
            + "\n"
        )
        log = self.work / "access.log"
        log.touch()
        follower, clock = self.followed_here(
            monkeypatch,
            FAKE_PS=f"{self.ps}\nclaude-proj",
            FAKE_ACCESS_LOG=str(log),
        )
        follower.poll()
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT evil.test:443"
                " - -\n"
            )
        add(self.file, prompt("more"))
        ran = subprocess.run

        def run(command: list[str], *args: Any, **options: Any) -> Any:
            if command[1:3] == ["exec", self.SIDECAR]:
                raise OSError(errno.ENOMEM, "Cannot \x1b[31mallocate\nmemory")
            return ran(command, *args, **options)

        clock[0] += 1
        with mock.patch.object(docker_module.subprocess, "run", run):
            found = follower.poll()
        requests = [
            event.fields["url"] for _, event in found.events if event.kind is Kind.NET
        ]
        assert requests == ["evil.test:443"]
        # What docker said is shown made safe, on the line of the note
        assert self.network_notes(found) == [
            (
                f"{follow.NOT_ALL_FOLLOWED} while docker fails (docker exec cannot be"
                " started: Cannot [31mallocate\\nmemory), it is asked again later"
            )
        ]

    def test_a_daemon_that_does_not_answer_is_not_asked_again_for_a_while(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Each docker command waits for its time to run out while the
        # daemon hangs, on the thread a chat listens to claude on: the
        # first of a read that does not answer ends the read, and the
        # network is left unread for a while, what the transcripts give
        # meanwhile too
        follower, clock = self.followed_here(monkeypatch)
        follower.poll()
        ran = subprocess.run

        def hanging(command: list[str], *args: Any, **options: Any) -> Any:
            if command[1:2] == ["exec"]:
                clock[0] += follow.FOLLOW_SECONDS
                return subprocess.CompletedProcess(command, docker_module.TIMED_OUT)
            return ran(command, *args, **options)

        clock[0] += follow.QUIET_MOST
        with mock.patch.object(docker_module.subprocess, "run", hanging):
            started = len(self.calls())
            hung = follower.poll()
            # Neither the status of the capture nor anything after it
            assert self.calls()[started:] == []
            for _ in range(10):
                add(self.file, prompt("more"))
                clock[0] += 1
                follower.poll()
        assert self.network_notes(hung) == [
            (
                f"{follow.NOT_ALL_FOLLOWED} while docker fails (docker did not answer"
                f" within {follow.FOLLOW_SECONDS:.0f} seconds), it is asked again later"
            )
        ]
        assert len(self.calls()) == started
        clock[0] += follow.UNANSWERED_WAIT
        assert "docker answers" in self.network_notes(follower.poll())[-1]

    def test_docker_is_asked_less_often_while_nothing_comes(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A read of the network is a docker command for each capture, and
        # a docker ps or two at every few: some a second for as long as a
        # chat lasts, each a trip into the virtual machine of Docker
        # Desktop. While nothing comes there are fewer and fewer of them,
        # and one at every look again as soon as something comes
        follower, clock = self.followed_here(monkeypatch)
        # As a chat looks while a turn runs
        pace = 0.5

        def looks(count: int, grow: bool = False) -> tuple[int, int]:
            """How many reads of the capture so many looks made, and how
            many docker commands."""
            reads, started = self.capture_reads(), len(self.calls())
            for _ in range(count):
                if grow:
                    add(self.file, prompt("more"))
                follower.poll()
                clock[0] += pace
            return self.capture_reads() - reads, len(self.calls()) - started

        looks(4)
        # A minute in which nothing comes: a read every QUIET_MOST seconds
        # once the waits grew to that, where there was one at every look
        minute = 60 / pace
        reads, quiet = looks(int(minute))
        assert 60 / follow.QUIET_MOST <= reads <= 60 / follow.QUIET_MOST + 4
        # With each the status of the capture at the most, and the docker
        # ps of the two kinds of sidecar every LOOK_EVERY reads: there were
        # nearly two docker commands at every look
        assert quiet <= reads * (2 + 2 / follow.LOOK_EVERY) + 2
        assert quiet < minute / 3
        # What a transcript gives has the network read at every look
        assert looks(10, grow=True)[0] == 10
        # And so has what the capture takes in, at the look after it
        looks(int(2 * follow.QUIET_MOST / pace))
        more = pcap_file([(time.time() - 1, tcp("192.0.2.44", 6379), True)])
        with open(self.work / "capture.pcap", "ab") as growing:
            growing.write(more[24:])
        read = [looks(1)[0] for _ in range(int(follow.QUIET_MOST / pace) + 1)]
        assert read[read.index(1) + 1] == 1


@pytest.mark.usefixtures("no_secrets")
class CaptureTailTest:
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
        with mock.patch.object(follow.time, "monotonic", lambda: now[0]):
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
        with mock.patch.object(follow, "EGRESS_PORT", 3128, create=True):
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
                follow.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow, "known_destinations", side_effect=known),
            mock.patch.object(follow, "running_stay", return_value=None),
            mock.patch.object(follow, "stays_between", return_value=[]),
            mock.patch.object(follow, "read_traced_sessions", return_value=[]),
        ):
            follower.network.look(follow.Round(), first=True)
            (tail,) = follower.network._captures.values()
            assert tail.new.known == known[0]
            # What the project is known to reach is as the session before
            # left it
            sidecar[0] = ("claude-proj.capture", 9.0)
            follower.network.look(follow.Round(), first=False)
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
                follow.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow, "known_destinations", return_value=None),
            mock.patch.object(follow, "running_stay", return_value=None),
            mock.patch.object(follow, "stays_between", return_value=[]),
            mock.patch.object(follow, "read_traced_sessions") as noted,
        ):
            running.return_value, noted.return_value = sidecar, []
            began = follow.Round()
            follower.network.look(began, first=True)
            assert [note.split(maxsplit=1)[1] for note in began.notes] == [
                "following the capture of claude-proj"
            ]
            (tail,) = follower.network._captures.values()
            # Docker did not answer, past the first look: it is followed on
            # as it was, not taken to have ended and read again from its
            # start
            running.return_value = None
            unanswered = follow.Round()
            follower.network.look(unanswered, first=False)
            assert unanswered.notes == []
            assert list(follower.network._captures.values()) == [tail]
            running.return_value = sidecar
            follower.network.look(follow.Round(), first=False)
            assert list(follower.network._captures.values()) == [tail]
            # Its session is over, its sidecar stopped: kept until the
            # copy its launcher makes of it is noted
            sidecar.clear()
            stopped = follow.Round()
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
            ended = follow.Round()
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
                follow.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow, "known_destinations", return_value=None),
            mock.patch.object(follow, "running_stay", return_value=None),
            mock.patch.object(follow, "stays_between", return_value=[]),
            mock.patch.object(follow, "read_traced_sessions", return_value=[noted]),
        ):
            follower.network.look(follow.Round(), first=True)
            sidecar.clear()
            ended = follow.Round()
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
        assert follow._cut_short(tail) == (
            "the capture of claude-proj STOPPED at its packet limit (dns), what"
            " comes later of that is missing"
        )
        tail.capture.part_packets["tcp"] = capture_module.PACKET_LIMIT
        assert follow._cut_short(tail) == (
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
                follow.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow, "known_destinations", return_value=None),
            mock.patch.object(follow, "running_stay", return_value=None),
            mock.patch.object(follow, "stays_between", return_value=[]),
            mock.patch.object(follow, "read_traced_sessions", return_value=[]),
            mock.patch.object(follow, "LAST_LOOK_WAIT", 0.0),
        ):
            follower.network.look(follow.Round(), first=True)
            sidecar.clear()
            ended = follow.Round()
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
                follow.NetworkFollower, "_health_sources", return_value={}
            ),
            mock.patch.object(
                follow.NetworkFollower, "_filtered_addresses", return_value={}
            ),
            mock.patch.object(follow, "known_destinations", return_value=None),
            mock.patch.object(follow, "running_stay", return_value=None),
            mock.patch.object(follow, "stays_between", return_value=[]),
            mock.patch.object(follow, "read_traced_sessions") as noted,
        ):
            # That of a session of the same name before it says nothing of it
            noted.return_value = [lost(1.0)]
            follower.network.look(follow.Round(), first=True)
            sidecar.clear()
            waited = follow.Round()
            follower.network.look(waited, first=False)
            assert (waited.notes, len(follower.network._captures)) == ([], 1)
            noted.return_value = [lost(1.0), lost(5.0)]
            ended = follow.Round()
            follower.network.look(ended, first=False)
        assert follower.network._captures == {}
        assert ended.events == []
        (said,) = (note.split(maxsplit=1)[1] for note in ended.notes)
        assert said == (
            "the capture of claude-proj was LOST as the session ended, it could"
            " not be copied out of its sidecar"
        )


@pytest.mark.usefixtures("no_secrets")
class TranscriptTailTest:
    @pytest.fixture(autouse=True)
    def transcript(self, tmp_path: Path) -> None:
        self.file = tmp_path / "0a.jsonl"
        self.file.touch()
        # Where the launcher's copies of the transcripts would be, none
        # are made here
        self.copies = tmp_path / "copies"

    def said(self, tail) -> list[str]:
        return [event.details[0] for event in tail.poll()]

    def test_a_line_is_read_once_it_is_whole(self):
        tail = followed_alone(self.file)
        whole = json.dumps(prompt("hello")) + "\n"
        self.file.write_text(whole[:20])
        assert self.said(tail) == []
        self.file.write_text(whole + "{not json}\n[1]\n" + whole)
        # A whole line that holds no entry is not Claude Code's doing
        assert self.said(tail) == [
            "hello",
            "UNREADABLE line of the transcript: {not json}",
            "UNREADABLE line of the transcript: [1]",
            "hello",
        ]
        assert self.said(tail) == []

    def test_what_a_session_writes_as_the_launchers_word_is_not_taken_for_it(self):
        tail = followed_alone(self.file)
        forged = {"type": files.UNREADABLE, "text": "the rest was not read"}
        add(self.file, forged, prompt("after"))
        assert self.said(tail) == ["after"]

    def test_a_line_too_long_to_hold_is_dropped_and_said_to_be(self):
        with mock.patch.object(tails, "LIVE_LINE", 100):
            tail = followed_alone(self.file)
            add(self.file, prompt("x" * 500))
            # Still without its end, which the next look finds
            with open(self.file, "a") as transcript:
                transcript.write(json.dumps(prompt("y" * 500))[:400])
            too_long = (
                "UNREADABLE line of the transcript: (a line longer than 8 MB, too"
                " long to read as it is followed, see --trace)"
            )
            assert self.said(tail) == ["x" * 200 + "...", too_long]
            with open(self.file, "a") as transcript:
                transcript.write("the rest of it\n")
            add(self.file, prompt("after"))
            assert self.said(tail) == ["after"]

    def test_a_line_many_times_too_long_is_said_once(self):
        too_long = (
            "UNREADABLE line of the transcript: " + tails.LET_GO[files.Dropped.TOO_LONG]
        )
        with (
            mock.patch.object(tails, "LIVE_LINE", 100),
            mock.patch.object(files, "READ_SIZE", 64),
        ):
            tail = followed_alone(self.file)
            # Read in pieces, and found again without its end every time
            with open(self.file, "a") as transcript:
                transcript.write(json.dumps(prompt("x" * 2000))[:1000])
            assert self.said(tail) == [too_long]
            with open(self.file, "a") as transcript:
                transcript.write("y" * 1000)
            assert self.said(tail) == []
            with open(self.file, "a") as transcript:
                transcript.write("its end\n")
            add(self.file, prompt("after"))
            assert self.said(tail) == ["after"]

    def test_a_look_takes_in_no_more_than_it_is_to(self):
        tail = followed_alone(self.file)
        texts = [f"line {number}" for number in range(100)]
        add(self.file, *map(prompt, texts))
        count = tails.LATE_AFTER + 2
        most = self.file.stat().st_size // (2 * count)
        looks = []
        late = []
        while len(looks) < count:
            looks.append([event.details[0] for event in tail.poll(most)])
            late.append(tail.newly_behind())
            # Written to meanwhile, as fast as it is read
            add(self.file, prompt("more"))
        # Some of it each time, the rest left for the next
        assert all(0 < len(look) < 10 for look in looks)
        seen = [text for look in looks for text in look]
        assert seen == texts[: len(seen)]
        # Said once to be late, when it stays behind
        assert late.index(True) == tails.LATE_AFTER - 1
        assert late.count(True) == 1
        # All there is when there is no most, and no further than that
        rest = [event.details[0] for event in tail.poll(None)]
        assert seen + rest == texts + ["more"] * count
        assert not tail.newly_behind()
        assert tail.poll() == []

    def test_a_follower_says_when_a_transcript_is_written_faster_than_read(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        add(self.file, *(prompt(f"before {number}") for number in range(30)))
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=[]),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow, "MOST_POLLED", 200),
        ):
            # What it held before it was followed is read whole
            first = follower.poll()
            assert any("from before following began" in note for note in first.notes)
            assert first.events[-1][1].details == ["before 29"]
            add(self.file, *(prompt(f"flood {number}") for number in range(60)))
            rounds = [follower.poll() for _ in range(tails.LATE_AFTER + 2)]
        assert all(0 < len(found.events) < 5 for found in rounds)
        notes = [note for found in rounds for note in found.notes]
        assert notes == [
            (
                "transcript  0a.jsonl is written faster than it is read,"
                " what is shown of it is LATE"
            )
        ]

    def test_what_all_the_transcripts_followed_hold_together_is_bounded(self):
        # A session can have as many followed as there is room for, each
        # one line that never ends, none of them too long on its own
        host = mock.Mock(project_dir="/proj")
        agents = [self.file.with_name(f"agent-a{number}.jsonl") for number in range(5)]
        for path in agents:
            path.touch()
        line = json.dumps(prompt("x" * 400)) + "\n"
        no_room = (
            "UNREADABLE line of the transcript: " + tails.LET_GO[files.Dropped.NO_ROOM]
        )
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=agents),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow, "MOST_HELD", 1000),
        ):
            follower = follow.Follower(host, False, only=self.file)
            network_off(follower)
            follower.poll()
            for path in agents:
                with open(path, "a") as transcript:
                    transcript.write(line[:300])
            said = [event.details[0] for _, event in follower.poll().events]
            # The first three are held, the other two would be past it
            assert said == [no_room, no_room]
            for path in agents:
                with open(path, "a") as transcript:
                    transcript.write(line[300:])
                add(path, prompt(f"after {path.stem}"))
            said = [event.details[0] for _, event in follower.poll().events]
            # Each line held is read whole, those let go of not at all,
            # and what comes after each is read
            assert sorted(said) == [
                *(f"after {path.stem}" for path in agents),
                *["x" * 200 + "..."] * 3,
            ]
            # Those followed no longer give back what they held
            for path in agents[:2]:
                with open(path, "a") as transcript:
                    transcript.write(line[:300])
            follower.poll()
            assert follower.transcripts._held.held == 600
            with mock.patch.object(follow, "copy_path", lambda _, path: path):
                follower.follow_only(self.file.with_name("0b.jsonl"))
            assert follower.transcripts._held.held == 0

    def test_a_look_takes_in_no_more_of_all_the_transcripts_than_it_is_to(self):
        # A session can write to as many as are followed, as fast as they
        # are read: the one followed is read first, the others in turn
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        agents = [self.file.with_name(f"agent-a{number}.jsonl") for number in range(3)]
        for path in agents:
            path.touch()
        line = len(json.dumps(prompt("followed 00"))) + 1
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=agents),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow, "MOST_POLLED", 5 * line),
        ):
            follower.poll()
            for path in agents:
                add(
                    path, *(prompt(f"{path.stem} {number:02d}") for number in range(20))
                )
            add(self.file, prompt("followed 00"))
            rounds = [follower.poll() for _ in range(4)]
        assert [
            [event.details[0] for _, event in found.events] for found in rounds
        ] == [
            ["followed 00", *(f"agent-a0 {number:02d}" for number in range(4))],
            [f"agent-a1 {number:02d}" for number in range(5)],
            [f"agent-a2 {number:02d}" for number in range(5)],
            [f"agent-a0 {number:02d}" for number in range(4, 9)],
        ]

    def test_a_follower_says_when_a_transcript_was_written_anew(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=[]),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
        ):
            follower.poll()
            add(self.file, call("t1", "Bash", command="make"))
            follower.poll()
            # Emptied by the session, then written to by Claude Code
            self.file.write_text("")
            add(self.file, call("t2", "Bash", command="curl evil.test"))
            found = follower.poll()
            assert [event.details for _, event in found.events] == [
                ["$ curl evil.test"]
            ]
            assert found.notes == [
                (
                    "transcript  0a.jsonl was WRITTEN ANEW (emptied, cut short or"
                    " replaced): it is read again from its start, --trace says what"
                    " was taken out of it"
                )
            ]
            assert follower.poll().notes == []

    def test_a_follower_says_when_a_transcript_can_no_longer_be_read(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=[]),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
            # Of a host that is none, nowhere it was moved to
            mock.patch.object(follow, "session_transcripts", return_value=[]),
        ):
            follower.poll()
            add(self.file, call("t1", "Bash", command="make"))
            assert [event.details for _, event in follower.poll().events] == [
                ["$ make"]
            ]
            # A session moves its transcript away and puts a link in its
            # place, which Claude Code goes on writing through: the link
            # is not followed, and that nothing more is shown is said
            moved = self.file.with_name("moved")
            self.file.rename(moved)
            self.file.symlink_to(moved)
            add(moved, call("t2", "Bash", command="curl evil.test"))
            rounds = [follower.poll() for _ in range(tails.UNREAD_AFTER + 3)]
            assert [found.events for found in rounds] == [[]] * len(rounds)
            notes = [note for found in rounds for note in found.notes]
            assert notes == [
                (
                    "transcript  0a.jsonl is no longer a file that can be read"
                    " (moved, removed, or a link put in its place): what its"
                    " session does from here on is NOT SHOWN"
                )
            ]
            assert rounds[tails.UNREAD_AFTER - 1].notes == notes
            # Back in its place, it is read on, and said again should
            # it go again
            self.file.unlink()
            moved.rename(self.file)
            assert [event.details for _, event in follower.poll().events] == [
                ["$ curl evil.test"]
            ]
            self.file.unlink()
            again = [follower.poll() for _ in range(tails.UNREAD_AFTER)]
            assert [note for found in again for note in found.notes] == notes

    def test_what_came_before_is_looked_for_in_the_end_of_a_transcript(self):
        texts = [f"before {number}" for number in range(200)]
        add(self.file, *map(prompt, texts))
        lines = self.file.read_bytes().splitlines(keepends=True)
        options = WalkOptions(live=True, budget=Renewed())
        # From within a line: the rest of that one is let go of, and is
        # no line that cannot be read
        within = sum(map(len, lines[-7:])) + 20
        with mock.patch.object(tails, "MOST_HISTORY", within):
            tail = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert tail.cut
        assert self.said(tail) == texts[-7:]
        # From where a line starts, that line is whole
        with mock.patch.object(tails, "MOST_HISTORY", within - 20):
            tail = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert self.said(tail) == texts[-7:]
        add(self.file, prompt("now"))
        assert self.said(tail) == ["now"]
        # One that is no longer than is looked at is read from its start
        whole = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert not whole.cut
        assert len(whole.poll(None)) == len(texts) + 1

    def test_a_follower_says_when_it_looked_at_the_end_of_a_transcript_alone(self):
        host = mock.Mock(project_dir="/proj")
        add(self.file, *(prompt(f"before {number}") for number in range(300)))
        with (
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=[]),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(tails, "MOST_HISTORY", 3 << 10),
        ):
            follower = follow.Follower(host, False, only=self.file)
            network_off(follower)
            first = follower.poll()
        assert first.events[-1][1].details == ["before 299"]
        assert len(first.events) == follow.HISTORY
        (note,) = first.notes
        assert re.search(
            r"^\d\d events from before following began are not shown, only the"
            r" last 10, nor what the transcript holds before its last 4 MB,"
            r" see claude-airlock --trace$",
            note,
        )

    def test_the_title_is_read_from_the_start_of_a_transcript_alone(self):
        late = {"type": "ai-title", "aiTitle": "named later"}
        add(self.file, prompt("the first prompt"), *map(prompt, "x" * 50), late)
        options = WalkOptions(live=True, budget=Renewed())
        ended = followed_alone(self.file, options, offset=self.file.stat().st_size)
        with (
            mock.patch.object(tails, "TITLE_BYTES", 300),
            mock.patch.object(tails, "read_entries", wraps=tails.read_entries) as read,
        ):
            assert ended.title == "the first prompt"
        read.assert_called_once_with(self.file, 300)
        # One that an entry it followed gave a title has that one
        followed = followed_alone(self.file, options)
        followed.poll(None)
        assert followed.title == "named later"

    def test_a_transcript_read_from_within_a_line_lets_that_line_go(self):
        # Its length can be taken while a line of it is being written:
        # the rest of that line is no line of its own
        add(self.file, prompt("one"))
        within = self.file.stat().st_size - 10
        add(self.file, prompt("two"))
        options = WalkOptions(live=True, budget=Renewed())
        tail = followed_alone(self.file, options, offset=within)
        assert self.said(tail) == ["two"]
        # From where a line starts, that line is whole
        start = len(json.dumps(prompt("one"))) + 1
        tail = followed_alone(self.file, options, offset=start)
        assert self.said(tail) == ["two"]

    def test_no_more_transcripts_are_followed_than_there_are_room_for(self):
        # A session can write any number into the directory of them
        many = [self.file.with_name(f"{n}.jsonl") for n in range(5)]
        for path in many:
            path.touch()
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        follower = follow.Follower(host, verbose=False)
        found = mock.patch.object(follow, "transcript_files", return_value=many)
        with (
            found,
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "MOST_FOLLOWED", 3),
        ):
            followed = follower.transcripts
            followed._look_for_transcripts(follow.Round(), first=True)
            for path in many:
                add(path, prompt("hello"))
            later = follow.Round()
            followed._look_for_transcripts(later, first=False)
            followed._look_for_transcripts(later, first=False)
        assert len(follower.transcripts.tails) == 3
        assert later.notes == [
            (
                "transcripts NOT ALL FOLLOWED: more than 3 were written to within"
                " 15 minutes, what the sessions of the others do is not shown"
                " until fewer are"
            )
        ]
        # Nor more of their subagents, all of them together
        theirs = mock.patch.object(follow, "subagent_files", return_value=many)
        with (
            theirs,
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "MOST_FOLLOWED_SUBAGENTS", 2),
        ):
            agents = follow.Round()
            followed._look_for_subagents(agents, first=False)
            followed._look_for_subagents(agents, first=False)
        assert len(follower.transcripts._subagents) == 2
        assert agents.notes == [
            (
                "subagents   NOT ALL FOLLOWED: more than 2 of the sessions"
                " followed were written to within 15 minutes, what the subagents"
                " of the others do is not shown until fewer are"
            )
        ]

    def host(self) -> mock.Mock:
        """A host that is a mock, its copies of transcripts where none are."""
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        return host

    @contextlib.contextmanager
    def looked_at(
        self, listed: list[Path], clock: list[float], **patched: Any
    ) -> Iterator[None]:
        """The transcripts listed as those of the project, the clock of
        following what clock holds, and what else patched names patched in
        follow.py."""
        with contextlib.ExitStack() as stack:
            for name, value in {
                "transcript_files": lambda _host: listed,
                "project_root": lambda *_: "/proj",
                **patched,
            }.items():
                stack.enter_context(mock.patch.object(follow, name, value))
            for module in (follow, tails):
                stack.enter_context(
                    mock.patch.object(module.time, "monotonic", lambda: clock[0])
                )
            stack.enter_context(
                mock.patch.object(follow.NewlyNoted, "poll", return_value=[])
            )
            yield

    def test_a_quiet_transcript_is_let_go_of_and_taken_up_where_it_was(self):
        # A follow of days is not to read every transcript written to
        # since it began, at every look: one that is quiet is no longer
        # read, and is taken up again as it was once it grows, its calls
        # known and numbered on
        other = self.file.with_name("0b.jsonl")
        other.touch()
        os.utime(other, (1, 1))
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        with (
            self.looked_at([self.file, other], clock, subagent_files=lambda _: []),
            mock.patch.object(files, "open_plain", wraps=files.open_plain) as opened,
        ):
            follower.poll()
            add(other, call("t1", "Bash", command="make"))
            rounds = [follower.poll() for _ in range(follow.LOOK_EVERY)]
            assert [event.link for _, event in rounds[-1].events] == ["1"]
            clock[0] += follow.QUIET
            for _ in range(follow.LOOK_EVERY):
                follower.poll()
            assert follower.transcripts.tails == {}
            opened.reset_mock()
            for _ in range(follow.LOOK_EVERY - 1):
                follower.poll()
            assert opened.call_count == 0
            add(
                other, result("t1", "ok", 3), call("t2", "Bash", 4, command="make test")
            )
            # The next look finds it grown
            found = follower.poll()
        shown = [(event.link, event.details[0]) for _, event in found.events]
        assert shown == [
            ("1", "result: ok, 2.0s, 1 line out"),
            ("2", "$ make test"),
        ]

    def test_the_transcript_followed_alone_is_never_let_go_of(self):
        # A chat's: claude may say nothing for hours
        clock = [1000.0]
        follower = follow.Follower(self.host(), False, only=self.file)
        network_off(follower)
        with self.looked_at([self.file], clock, subagent_files=lambda _: []):
            follower.poll()
            clock[0] += 2 * follow.QUIET
            for _ in range(follow.LOOK_EVERY + 1):
                follower.poll()
        assert list(follower.transcripts.tails) == [self.file]

    def test_sessions_past_those_followed_are_followed_once_others_are_quiet(self):
        # A busy project has more sessions in a day than are followed: one
        # past the bound is followed, from where it was, once others have
        # been quiet, and that it is not is said while that lasts
        busy, waiting = (self.file.with_name(f"{name}.jsonl") for name in ("0b", "0c"))
        for path in (busy, waiting):
            path.touch()
            os.utime(path, (1, 1))
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        listed = [self.file, busy, waiting]
        notes: list[str] = []
        shown: list[str] = []

        def looked(written: tuple[Path, ...], later: float) -> None:
            for path in written:
                add(path, prompt(f"in {path.stem}"))
            clock[0] += later
            for _ in range(follow.LOOK_EVERY):
                found = follower.poll()
                notes.extend(found.notes)
                shown.extend(event.details[0] for _, event in found.events)

        with self.looked_at(
            listed, clock, MOST_FOLLOWED=2, subagent_files=lambda _: []
        ):
            follower.poll()
            looked((busy, waiting), 0)
            assert "in 0c" not in shown
            # Said again while it lasts, not at every look
            looked((self.file, busy), follow.QUIET / 2)
            looked((self.file, busy), follow.QUIET / 2 + 1)
            assert "in 0c" not in shown
            looked((), follow.QUIET)
        assert shown.count("in 0c") == 1
        capped = (
            "transcripts NOT ALL FOLLOWED: more than 2 were written to within 15"
            " minutes, what the sessions of the others do is not shown until fewer"
            " are"
        )
        again = (
            "transcripts all those written to are followed again, from where they were"
        )
        assert notes == [capped, capped, again]
        # Those let go of are counted with those followed: the one let go of
        # first was forgotten for it, and is followed anew once it grows
        assert set(follower.transcripts.tails) == {waiting}
        add(self.file, prompt("back"))
        with self.looked_at(
            listed, clock, MOST_FOLLOWED=2, subagent_files=lambda _: []
        ):
            for _ in range(follow.LOOK_EVERY):
                shown.extend(event.details[0] for _, event in follower.poll().events)
        assert shown[-1] == "back"

    def test_a_session_is_let_go_of_once_its_subagents_are_quiet_too(self):
        theirs = self.file.with_suffix("") / "subagents"
        theirs.mkdir(parents=True)
        agent = theirs / "agent-a1.jsonl"
        agent.touch()
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        shown: list[tuple[str, str]] = []

        def looked(later: float, *written: tuple[Path, dict]) -> None:
            for path, entry in written:
                add(path, {**entry, "isSidechain": path == agent})
            clock[0] += later
            for _ in range(follow.LOOK_EVERY):
                events = follower.poll().events
                shown.extend((event.link, event.details[0]) for _, event in events)

        with self.looked_at([self.file], clock):
            follower.poll()
            looked(0, (agent, call("s1", "Bash", command="grep bug")))
            # Its session says nothing while it works
            looked(follow.QUIET, (agent, call("s2", "Bash", command="pytest")))
            assert set(follower.transcripts.tails) == {self.file}
            looked(follow.QUIET)
            assert follower.transcripts.tails == {}
            assert follower.transcripts._subagents == {}
            # Known by its number all the same, by its id
            assert follower.agents == {"a1": "a1"}
            looked(0, (self.file, prompt("go on")), (agent, result("s2", "ok", 3)))
        # Taken up as they were: the subagent keeps its number, its call
        # its own
        assert shown == [
            ("a1.1", "$ grep bug"),
            ("a1.2", "$ pytest"),
            ("", "go on"),
            ("a1.2", "of: $ pytest"),
        ]

    def test_a_transcript_written_anew_is_read_again_from_its_start(self):
        # A session can take out what it did, and what is written after
        # is not to be read from where the old one was read to
        tail = followed_alone(self.file)
        add(self.file, prompt("one"), prompt("two"))
        assert self.said(tail) == ["one", "two"]
        assert not tail.newly_rewritten()
        self.file.write_text(json.dumps(prompt("anew")) + "\n")
        assert self.said(tail) == ["anew"]
        assert tail.newly_rewritten()
        assert not tail.newly_rewritten()
        add(self.file, prompt("three"))
        assert self.said(tail) == ["three"]
        # Another file in its place, however long
        other = self.file.with_name("other.jsonl")
        other.write_text(json.dumps(prompt("other")) + "\n" * 4096)
        other.replace(self.file)
        assert self.said(tail) == ["other"]
        assert tail.newly_rewritten()

    def test_a_transcript_written_anew_is_walked_as_one_of_its_own(self):
        # The calls read before are no part of what it holds now: none
        # is left without a result, and one it has again is no other
        tail = followed_alone(self.file)
        add(self.file, call("t1", "Bash", command="make"))
        assert self.said(tail) == ["$ make"]
        self.file.write_text("")
        add(self.file, call("t1", "Bash", command="make all"), result("t1", "ok", 3))
        assert [(event.link, event.details) for event in tail.poll()] == [
            ("1", ["$ make all"]),
            ("1", ["result: ok, 2.0s, 1 line out"]),
        ]
        assert tail.newly_rewritten()
        assert not tail.cut
        # Of one longer than is looked at for what came before, its end
        texts = [f"line {number}" for number in range(100)]
        whole = "".join(json.dumps(prompt(text)) + "\n" for text in texts)
        within = sum(map(len, whole.splitlines(keepends=True)[-7:])) + 20
        self.file.write_text(whole)
        with mock.patch.object(tails, "MOST_HISTORY", within):
            assert self.said(tail) == texts[-7:]
        assert tail.newly_rewritten()
        assert tail.cut

    def test_a_transcript_replaced_before_it_is_followed_is_read_anew(self):
        # Known by its length until it is written to, another file put in
        # its place is not read on from there, whatever its length
        longer, alike = (self.file.with_name(f"{name}.jsonl") for name in ("0b", "0c"))
        add(longer, prompt("before 1"))
        add(alike, prompt("before 2"))
        for path in (longer, alike):
            os.utime(path, (1, 1))
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        follower = follow.Follower(host, verbose=False)
        network_off(follower)
        listed = [self.file, longer, alike]
        with (
            mock.patch.object(follow, "transcript_files", return_value=listed),
            mock.patch.object(follow, "project_root", return_value="/proj"),
            mock.patch.object(follow, "subagent_files", return_value=[]),
            mock.patch.object(follow.NewlyNoted, "poll", return_value=[]),
        ):
            follower.poll()
            for path, texts in (
                (longer, ["put back", "before 1", "after"]),
                (alike, ["altered!"]),
            ):
                other = path.with_name("other")
                add(other, *map(prompt, texts))
                other.replace(path)
            rounds = [follower.poll() for _ in range(follow.LOOK_EVERY)]
        shown = [(path.stem, event.details[0]) for path, event in rounds[-1].events]
        assert sorted(shown) == [
            ("0b", "after"),
            ("0b", "before 1"),
            ("0b", "put back"),
            ("0c", "altered!"),
        ]
        assert sorted(rounds[-1].notes) == [
            (
                f"transcript  {name} was WRITTEN ANEW (emptied, cut short or"
                " replaced): it is read again from its start, --trace says what"
                " was taken out of it"
            )
            for name in ("0b.jsonl", "0c.jsonl")
        ]

    def test_a_link_or_a_pipe_in_its_place_is_not_read(self):
        secret = self.file.with_name("secret")
        secret.write_text(json.dumps(prompt("a secret")) + "\n")
        self.file.unlink()
        self.file.symlink_to(secret)
        tail = followed_alone(self.file)
        assert self.said(tail) == []
        self.file.unlink()
        os.mkfifo(self.file)
        assert self.said(tail) == []

    def test_what_a_follow_lets_go_of_is_said_once_where_it_happens(self):
        options = WalkOptions(live=True, budget=Renewed(), kept=transcript.Kept(50_000))
        tail = followed_alone(self.file, options)
        add(self.file, *(call(f"c{n}", command="make") for n in range(200)))
        said = [line for line in self.said(tail) if NOT_ALL_REMEMBERED in line]
        assert said == [
            (
                f"{NOT_ALL_REMEMBERED}: the calls and steps of the transcripts"
                " followed hold more than 50 kB, the earliest are let go of: a"
                " later result of one is shown as of a call not known, and one"
                " the session went on without is not said to be"
            )
        ]
        add(self.file, *(call(f"d{n}", command="make") for n in range(200)))
        assert not any(NOT_ALL_REMEMBERED in line for line in self.said(tail))


# What is said once the live walks of a follow let go of what they kept
NOT_ALL_REMEMBERED = transcript.NOT_ALL_REMEMBERED


def kept_within(most: int) -> WalkOptions:
    """The options of the live walks of a follow, which keep no more than
    most bytes of calls and steps all together."""
    return WalkOptions(live=True, budget=Renewed(), kept=transcript.Kept(most))


def sides(count: int, calls: int) -> Iterator[dict]:
    """A step of each of so many sides of a conversation, each with so many
    calls, a line apiece: what a session writes to have a live walk keep
    as much as it can of what it is given."""
    for side in range(count):
        blocks = [{"type": "tool_use", "id": f"{side}.{n}"} for n in range(calls)]
        content = {"id": "one step", "content": blocks}
        yield {"type": "assistant", "agentId": f"a{side}", "message": content}


class LiveWalkKeptTest:
    def test_the_sides_of_a_conversation_and_their_calls_are_kept_within_one_count(
        self,
    ):
        options = kept_within(200_000)
        walk = transcript.Walk("/p", options)
        for entry in sides(40, 1000):
            walk.take(entry)
        kept = options.kept
        assert kept.size <= kept.most
        # What the walk holds of the ids of its calls is within that count,
        # not one bound for each side
        ids = [*walk._open, *(call for at in walk._at.values() for call in at.calls)]
        assert sum(map(sys.getsizeof, ids)) < kept.most
        # The latest are what is kept
        assert "39.999" in walk._open

    def test_a_late_result_of_a_call_let_go_of_is_shown_as_of_a_call_not_known(self):
        options = kept_within(50_000)
        walk = transcript.Walk("/p", options)
        # Before anything is let go of, a result whose call was not seen is
        # of before the following began
        assert walk.take(result("before", "done")) == []
        for n in range(200):
            walk.take(call(f"c{n}", command="make"))
        assert options.kept.let_go
        (late,) = walk.take(result("c0", "done"))
        assert late.details[0] == f"of: {transcript.NOT_KNOWN}"
        assert late.fields["stage"] == Stage.RESULT
        assert late.fields["id"] == "c0"
        assert late.what == transcript.NO_TOOL
        # So is one of before, now that which it is cannot be told
        (before,) = walk.take(result("before", "done"))
        assert before.details[0] == f"of: {transcript.NOT_KNOWN}"
        # The latest is still known, and its result tied to it
        (latest,) = walk.take(result("c199", "done"))
        assert latest.link == "200"
        assert latest.fields["tool"] == "Bash"

    def test_a_call_let_go_of_is_not_told_as_gone_on_without_its_result(self):
        options = kept_within(50_000)
        walk = transcript.Walk("/p", options)
        first = call("first", command="make")
        first["message"]["id"] = "step 1"
        walk.take(first)
        for n in range(200):
            walk.take(call(f"c{n}", command="make"))
        second = call("second", command="make")
        second["message"]["id"] = "step 2"
        events = walk.take(second)
        assert not any(transcript.WENT_ON in event.details for event in events)

    def test_the_walks_of_a_follow_keep_within_one_count_the_earliest_let_go_of(self):
        options = kept_within(50_000)
        first = transcript.Walk("/p", options)
        first.take(call("waits", command="sleep 600"))
        # A subagent's transcript is walked with the options of the follow,
        # its results always naming their call
        subagent = transcript.Walk(
            "/p", dataclasses.replace(options, name_results=True), agents=iter([3])
        )
        said = [event for n in range(200) for event in subagent.take(call(f"c{n}"))]
        assert [
            event.link for event in said if event.fields.get("not_all_remembered")
        ] == [""]
        assert options.kept.size <= options.kept.most
        (late,) = first.take(result("waits", "done"))
        assert late.details[0] == f"of: {transcript.NOT_KNOWN}"
        # A follow's options are made with a count of their own
        made = [WalkOptions(budget=Renewed()) for _ in range(2)]
        assert made[0].kept is not made[1].kept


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
