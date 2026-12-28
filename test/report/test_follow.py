#!/usr/bin/env python3
"""--trace --follow: what a session does, shown as it does it, from its
transcript as it grows."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from datetime import UTC, datetime
from unittest import mock

import pytest
from follow_harness import DONE, Following, add
from harness import LauncherTest
from packets import pcap_file
from transcribed import at, call, prompt, result

from claude_airlock import projects
from claude_airlock.events import Event, Kind, Stage, Who, labelled
from claude_airlock.recording import changes, notes
from claude_airlock.recording.transcripts.copier import catch_up
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import follow, rounds, stream, tails
from claude_airlock.report.layout import Layout
from claude_airlock.report.records import noted
from claude_airlock.report.transcripts import transcript
from claude_airlock.report.transcripts.transcript import Renewed, WalkOptions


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
        output.write(rounds.Round(events=[(None, net)]))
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
            for _ in range(rounds.LOOK_EVERY + 1):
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
            for _ in range(rounds.LOOK_EVERY + 1):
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
            for _ in range(rounds.LOOK_EVERY + 1):
                follower.poll()
            assert follower.agents == {"a3c": "a1"}
            add(theirs / "agent-a9e.jsonl", call("s1", "Bash", command="pytest"))
            for _ in range(rounds.LOOK_EVERY + 1):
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
            looks = [follower.poll() for _ in range(2 * rounds.LOOK_EVERY + 1)]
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
            looks = [follower.poll() for _ in range(rounds.LOOK_EVERY + 1)]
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
            looks(rounds.LOOK_EVERY + 1)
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
            looks(2 * rounds.LOOK_EVERY + 1)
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
        about = {
            "project": str(self.project),
            "start": time.time() - 60,
            "pid": 1,
            "launched": "",
        }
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
                for _ in range(rounds.LOOK_EVERY + 1):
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
        about = {"project": "/elsewhere", "start": 5, "pid": 1, "launched": ""}
        ps = "claude-other.capture\t" + json.dumps(about)
        following = Following(self, FAKE_PS=ps)
        shown = following.until("fix the build")
        following.stop()
        assert "# network     no session of this project is recorded" in shown
        assert [c for c in self.calls() if c[0] != "ps"] == []
