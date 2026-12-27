"""The traces of runs as the dashboard makes them, and how much it reads for
one. What it makes of their events is in test_dashboard_traces.py."""

from __future__ import annotations

import itertools
import json
import os
import threading
import time
import unittest.mock
import uuid
from pathlib import Path

import pytest
from dashboard_harness import (
    FIGURES_BYTES_OF,
    a_call,
    a_prompt,
    noted_start,
    wait_until,
)
from harness import LauncherTest, prompts_at

from claude_airlock.dashboard.data import conversations
from claude_airlock.dashboard.data.catalogue import Project, Run, Status
from claude_airlock.dashboard.data.conversations import Conversations
from claude_airlock.dashboard.data.figures import figures_brief
from claude_airlock.dashboard.trace import traces, views
from claude_airlock.recording import started
from claude_airlock.recording.transcripts import copies
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.session_trace import transcripts_bytes
from claude_airlock.report.transcripts import entries
from claude_airlock.report.transcripts.summary import Figures
from claude_airlock.settings import Host


class RunTranscriptsTest(LauncherTest):
    """The transcripts of a run not noted over, running or cut short:
    those its launcher copied while it ran."""

    def copied_at(self, number: int, at: float) -> Path:
        """A transcript and the launcher's copy of it, both written at."""
        path = self.write_transcript(str(uuid.UUID(int=number)), [{"type": "x"}])
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        for written in (path, copy):
            os.utime(written, (at, at))
        return path

    def test_those_copied_while_it_ran(self, sandbox: None):
        _, during, after = (
            self.copied_at(n, at) for n, at in enumerate((1e3, 2e3, 3e3))
        )
        listed = []
        lister = copies.put_aside_by_copy

        def listing(directory: Path) -> dict[str, list[tuple[int, Path]]]:
            listed.append(directory)
            return lister(directory)

        project = Project.at(str(self.project))
        cut_short = Run(project, "claude-proj", 1.5e3, 2.5e3, Status.CUT_SHORT)
        running = Run(project, "claude-proj", 2.5e3, None, Status.RUNNING)
        made = Conversations(self.host)
        with unittest.mock.patch.object(copies, "put_aside_by_copy", listing):
            assert made.of_run(cut_short) == [during]
            assert made.of_run(running) == [after]
        # Their copies listed once for both, not once for each transcript
        assert len(listed) == 1


class BoundedReadingTest(LauncherTest):
    """What the dashboard reads of a transcript a session made long, and
    what it keeps of the traces, within bounds of its own: it runs in a
    container."""

    # Lines of a few bytes, which hold dozens of times their length once
    # read: 2,000 of them count for 750 kB
    FILLER: tuple[dict, ...] = ({"a": 1},) * 2000
    SMALL = 64 << 10

    def padded(self) -> Path:
        """A transcript of a call, the filler, and a call past it."""
        entries = [a_call(1), *self.FILLER, a_call(2)]
        return self.write_transcript(str(uuid.UUID(int=1)), entries)

    def figures_of(self, path: Path) -> dict:
        """The figures of a conversation, once they were made."""
        made = Conversations(self.host)
        ready = threading.Event()
        made.figures_maker.done = ready.set
        assert made.figures(self.host, path, False) is None
        assert ready.wait(30)
        figures = made.figures(self.host, path, False)
        assert figures is not None
        return figures

    def test_the_figures_of_a_transcript_past_what_is_read_say_they_were_cut(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        whole = self.figures_of(path)
        assert (whole["calls"], whole["cut"]) == (2, False)
        monkeypatch.setattr(FIGURES_BYTES_OF, self.SMALL)
        cut = self.figures_of(path)
        assert (cut["calls"], cut["cut"]) == (1, True)

    def test_the_trace_of_a_transcript_past_what_is_read_says_so(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        whole = views.made_trace(self.host, path).view
        assert whole.figures["calls"] == 2
        assert not [line for line in whole.header if "NOT ALL READ" in line]
        monkeypatch.setattr(views, "TRACE_BYTES", self.SMALL)
        cut = views.made_trace(self.host, path).view
        assert cut.figures["calls"] == 1
        (said,) = [line for line in cut.header if "NOT ALL READ" in line]
        assert "past its limit of 49,152 bytes: 1 in part" in said
        # Nothing of it read: the view says why, and nothing else
        monkeypatch.setattr(views, "TRACE_SECONDS", 0.0)
        unread = views.made_trace(self.host, path).view
        assert "was not read: past its limit of 0 seconds" in unread.why
        assert unread.count == 0
        assert unread.cut_by_time

    def test_the_figures_are_read_whole_where_the_trace_is_and_cut_where_it_is(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        """At the bound, and a byte short of it: a session that removed its
        own transcript once the launcher copied it, and whose subagent
        wrote a line made into many events."""
        path = self.write_transcript(
            str(uuid.UUID(int=1)), [a_call(1), *self.FILLER[:300]]
        )
        with open(path, "a") as transcript:
            transcript.write('{"not json\n')
        blocks = [
            {"type": "tool_use", "id": f"t{number}", "name": "Bash", "input": {}}
            for number in range(300)
        ]
        many = a_call(3)
        many["message"] = {**many["message"], "content": blocks}
        theirs = path.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        lines = [{**a_call(2), "isSidechain": True}, {**many, "isSidechain": True}]
        theirs.write_text("".join(json.dumps(line) + "\n" for line in lines))
        Copier(self.host, time.time() - 60).look()
        path.unlink()
        reading = conversations.figures_reading()
        conversations.light_figures(self.host, path, reading)
        assert reading.budget.most_bytes is not None
        counted = reading.budget.most_bytes - (reading.budget.bytes_left() or 0)
        said = {}
        for within in (counted, counted - 1):
            # The trace's budget whose transcripts' part is just that, and
            # the figures', which MEMORY holds to it
            trace_bytes = next(
                most
                for most in itertools.count(within)
                if transcripts_bytes(most) == within
            )
            monkeypatch.setattr(views, "TRACE_BYTES", trace_bytes)
            monkeypatch.setattr(FIGURES_BYTES_OF, within)
            figures = self.figures_of(path)
            trace = views.made_trace(self.host, path).view
            cut = [line for line in trace.header if "NOT ALL READ" in line]
            assert figures["cut"] is bool(cut)
            said[within] = figures["cut"], figures["calls"], trace.figures["calls"]
        assert said == {counted: (False, 302, 302), counted - 1: (True, 2, 2)}

    def test_no_figures_are_read_while_a_trace_is_made(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        made = Conversations(self.host)
        held = []
        light_figures = conversations.light_figures

        def watched(*given: object) -> Figures:
            held.append(made._making.locked())
            return light_figures(*given)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "light_figures", watched)
        ready = threading.Event()
        made.figures_maker.done = ready.set
        made.figures(self.host, path, False)
        assert ready.wait(30)
        assert held == [True]

    def test_the_traces_kept_are_bounded_by_what_they_hold(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A character past the BMP is held as four bytes, in the lines
        # of its event and in their text a search looks through
        wide = 5000
        first, second = (
            self.write_transcript(
                str(uuid.UUID(int=number)), [a_call(number, "\U0001f600" * wide)]
            )
            for number in (1, 2)
        )
        made = Conversations(self.host)
        one = made.trace(self.host, first, False)
        assert made.trace(self.host, first, False) is one
        holds = one.bytes
        assert holds > 8 * wide
        monkeypatch.setattr(conversations, "MOST_TRACES_BYTES", 2 * holds - 1)
        other = made.trace(self.host, second, False)
        # The latest stays, the one least lately asked for is made anew
        assert made.trace(self.host, second, False) is other
        assert made.trace(self.host, first, False) is not one


class FiguresTest(LauncherTest):
    def test_the_calls_of_a_subagent_whose_transcript_was_removed_are_counted(
        self, sandbox: None
    ):
        own = self.write_transcript(
            str(uuid.UUID(int=1)), [a_prompt(0, "hello"), a_call(1, "ls")]
        )
        theirs = own.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        calls = [
            {**a_call(number, "curl https://evil.test"), "isSidechain": True}
            for number in (2, 3)
        ]
        theirs.write_text("".join(json.dumps(call) + "\n" for call in calls))
        # The launcher copies it as the session runs, then the session
        # removes what its subagent did
        Copier(self.host, time.time() - 60).look()
        theirs.unlink()
        listed = conversations.light_figures(self.host, own)
        traced = views.made_trace(self.host, own).view
        assert sum(listed.calls.values()) == traced.figures["calls"] == 3
        # And of a session whose own transcript is gone too
        own.unlink()
        gone = conversations.light_figures(self.host, own)
        assert sum(gone.calls.values()) == 3

    def made(self, made: Conversations, path: Path, live: bool) -> dict:
        """The figures of a conversation, once they were made anew."""
        ready = threading.Event()
        made.figures_maker.done = ready.set
        made.figures(self.host, path, live)
        assert ready.wait(30)
        figures = made.figures(self.host, path, live)
        assert figures is not None
        return figures

    def test_a_running_runs_are_read_as_far_as_what_it_wrote_since(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(conversations, "LIVE_FIGURES_SECONDS", 0.0)
        # Every line kept however short, see LEAST_KEPT
        monkeypatch.setattr(entries, "LEAST_KEPT", 0)
        own = self.write_transcript(
            str(uuid.UUID(int=1)), [a_prompt(0, "hello"), a_call(1, "ls")]
        )
        theirs = own.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        theirs.write_text(json.dumps({**a_call(2, "id"), "isSidechain": True}) + "\n")
        made = Conversations(self.host)
        assert self.made(made, own, True)["calls"] == 2
        read: list[bytes | None] = []
        entry_of = entries._entry_of

        def reads(line: bytes | None) -> tuple[dict | None, int]:
            read.append(line)
            return entry_of(line)

        monkeypatch.setattr(entries, "_entry_of", reads)
        added = [
            a_call(3, "make"),
            {**a_call(4, "curl evil.test"), "isSidechain": True},
        ]
        for path, entry in zip((own, theirs), added, strict=True):
            with open(path, "a") as transcript:
                transcript.write(json.dumps(entry) + "\n")
        figures = self.made(made, own, True)
        assert [line and json.loads(line) for line in read] == added
        fresh = conversations.light_figures(self.host, own)
        assert figures == figures_brief(fresh)
        assert figures["calls"] == 4
        # As far as what it wrote since its trace was made too, the trace
        # as far as what it wrote since its figures were
        made.trace(self.host, own, True, wait=30)
        read.clear()
        with open(own, "a") as transcript:
            transcript.write(json.dumps(a_call(5)) + "\n")
        assert self.made(made, own, True)["calls"] == 5
        assert [line and json.loads(line) for line in read] == [a_call(5)]
        # Not those of a run that is over, read whole
        read.clear()
        with open(own, "a") as transcript:
            transcript.write(json.dumps(a_call(6)) + "\n")
        assert self.made(made, own, False)["calls"] == 6
        assert len(read) == len(own.read_bytes().splitlines()) + 2


class TraceMakerTest(LauncherTest):
    """A trace is made on a thread of the dashboard's own, and waited
    for no longer than who asks says."""

    def test_a_trace_that_takes_long_is_said_to_be_read_and_made_once(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        let = threading.Event()
        makers: list[str] = []
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            makers.append(threading.current_thread().name)
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        made = Conversations(self.host)
        for _ in range(2):
            with pytest.raises(conversations.BeingRead, match="is being read"):
                made.trace(self.host, path, False, wait=0.01)
        let.set()
        view = made.trace(self.host, path, False, wait=30)
        _, listed = view.events(traces.Choice(), 0, 10)
        assert [shown["what"] for shown in listed] == ["step", "bash"]
        # Once for all who asked, on the thread of the traces, which
        # ends when nothing more is asked for
        assert makers == ["dashboard-traces"]
        assert made.trace(self.host, path, False, wait=0) is view
        wait_until(lambda: made.trace_maker._thread is None)

    def test_a_trace_kept_while_it_was_looked_for_is_given_not_made_again(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        let = threading.Event()
        makers: list[str] = []
        made_trace = conversations.made_trace
        stored_view = conversations.stored_view
        made = Conversations(self.host)

        def slow(*given: object, **named: object) -> views.MadeTrace:
            makers.append(threading.current_thread().name)
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        def late(*given: object, **named: object) -> views.TraceView | None:
            # The making ends and keeps its view while who asks reads the
            # launcher's, after it looked at the one kept
            if let.is_set():
                wait_until(lambda: made.trace_maker._thread is None)
            return stored_view(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        monkeypatch.setattr(conversations, "stored_view", late)
        with pytest.raises(conversations.BeingRead, match="is being read"):
            made.trace(self.host, path, False, wait=0.01)
        let.set()
        view = made.trace(self.host, path, False, wait=30)
        assert makers == ["dashboard-traces"]
        assert made.trace(self.host, path, False, wait=0) is view

    def test_one_that_cannot_be_made_fails_for_who_asked_and_the_next_is_made(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        broken, sound = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        made_trace = conversations.made_trace

        def failing(host: Host, path: Path, **named: object) -> views.MadeTrace:
            if path == broken:
                raise RuntimeError("no trace of this one")
            return made_trace(host, path, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", failing)
        made = Conversations(self.host)
        with pytest.raises(RuntimeError, match="no trace of this one"):
            made.trace(self.host, broken, False)
        assert made.trace(self.host, sound, False).path == sound

    def test_a_running_runs_trace_is_given_as_last_made_while_the_next_is(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A long one would have each look wait for the whole of it again
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        # The one it had, at once, and the same until the next is made
        assert made.trace(self.host, path, True, wait=0) is first
        assert made.trace(self.host, path, True, wait=0) is first
        let.set()
        wait_until(lambda: made.trace(self.host, path, True, wait=0) is not first)
        assert made.trace(self.host, path, True, wait=0).made > first.made

    def test_a_running_runs_trace_is_made_with_what_the_last_making_worked_out(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path, over = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        given: list[views.Remade | None] = []
        made_trace = conversations.made_trace

        def noted(
            host: Host,
            path: Path,
            remade: views.Remade | None = None,
            ongoing: frozenset[str] = frozenset(),
        ) -> views.MadeTrace:
            given.append(remade)
            return made_trace(host, path, remade=remade, ongoing=ongoing)

        monkeypatch.setattr(conversations, "made_trace", noted)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(3)) + "\n")
        # The next waited for, made by then
        wait_until(lambda: made.trace(self.host, path, True, wait=30) is not first)
        assert made.trace(self.host, path, True, wait=0).count > first.count
        remade = given[0]
        assert remade is not None
        assert given == [remade, remade]
        # Not one of a run that is over, made from nothing, which leaves
        # what was remembered of the other as it was
        made.trace(self.host, over, False, wait=30)
        assert given[2:] == [None]
        assert made.remembering._kept[str(path)][0] is remade
        wait_until(lambda: made.trace_maker._thread is None)

    def remade_given(self, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
        """What each making of a trace is made with from now on, by the
        name of its conversation, and the making of every trace asked
        for again at once."""
        given: list[tuple[str, object]] = []
        made_trace = conversations.made_trace

        def noted(
            host: Host,
            path: Path,
            remade: views.Remade | None = None,
            ongoing: frozenset[str] = frozenset(),
        ) -> views.MadeTrace:
            given.append((path.stem, remade))
            return made_trace(host, path, remade=remade, ongoing=ongoing)

        monkeypatch.setattr(conversations, "made_trace", noted)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        return given

    def made_again(self, made: Conversations, *paths: Path) -> None:
        """Each conversation written to and its trace made again, in turn."""
        for path in paths:
            self.written_and_made(made, path)

    def written_and_made(self, made: Conversations, path: Path) -> None:
        """One conversation written to and its trace made again."""
        before = made.trace(self.host, path, True, wait=30).count
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(9)) + "\n")
        wait_until(lambda: made.trace(self.host, path, True, wait=30).count > before)

    def test_several_running_runs_traces_are_each_made_with_their_own(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # Two pages each watch one, a refresh of the one between two of
        # the other's
        one, other = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        given = self.remade_given(monkeypatch)
        made = Conversations(self.host)
        for path in (one, other):
            made.trace(self.host, path, True, wait=30)
        self.made_again(made, one, other, one, other)
        first = dict(given[:2])
        assert {stem for stem, _ in given[2:]} == {one.stem, other.stem}
        assert all(remade is first[stem] for stem, remade in given[2:])
        assert first[one.stem] is not first[other.stem]

    def test_what_is_remembered_is_held_within_its_bounds(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        one, other = (
            self.write_transcript(
                str(uuid.UUID(int=number)), [a_call(number, "x" * 5000)]
            )
            for number in (1, 2)
        )
        given = self.remade_given(monkeypatch)
        made = Conversations(self.host)
        remembering = made.remembering
        made.trace(self.host, one, True, wait=30)
        holds = remembering.bytes
        assert holds > 5000
        # Not both: the one least lately made is let go of first
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 2 * holds - 1)
        made.trace(self.host, other, True, wait=30)
        assert list(remembering._kept) == [str(other)]
        self.made_again(made, one)
        assert given[-1][1] is not given[0][1]
        assert list(remembering._kept) == [str(one)]
        # Nor more of them than so many
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 4 * holds)
        monkeypatch.setattr(conversations, "MOST_REMEMBERED", 1)
        self.made_again(made, other)
        assert list(remembering._kept) == [str(other)]

    def test_one_that_holds_more_than_all_may_is_made_with_nothing(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # Not with what would be let go of once made, each time
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        given = self.remade_given(monkeypatch)
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 0)
        made = Conversations(self.host)
        made.trace(self.host, path, True, wait=30)
        self.made_again(made, path, path)
        assert given[0][1] is not None
        assert given[1:] == [(path.stem, None)] * 2
        # Its figures too
        monkeypatch.setattr(conversations, "LIVE_FIGURES_SECONDS", 0.0)
        assert made.figures_maker._read(self.host, path, True)[1].prompts == 0
        assert made.remembering._kept[str(path)][0] is None

    def test_what_was_worked_out_is_let_go_of_when_nothing_is_asked_for(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        one, other = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        made = Conversations(self.host)
        remembering = made.remembering
        for path in (one, other):
            made.trace(self.host, path, True, wait=30)
        assert list(remembering._kept) == [str(one), str(other)]
        # Each once it was not made for REMEMBERED_SECONDS, as if the one
        # had not been for that long
        with remembering._lock:
            remade, last = remembering._kept[str(one)]
            remembering._kept[str(one)] = (
                remade,
                last - conversations.REMEMBERED_SECONDS,
            )
            remembering._kept_more.notify()
        wait_until(lambda: list(remembering._kept) == [str(other)])
        # And all once none was, the thread that held them gone
        monkeypatch.setattr(conversations, "REMEMBERED_SECONDS", 0.1)
        with remembering._lock:
            remembering._kept_more.notify()
        wait_until(lambda: remembering._thread is None)
        assert not remembering._kept
        assert remembering.bytes == 0

    def test_a_running_runs_trace_not_made_again_is_given_as_kept(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        tried = threading.Event()

        def failing(*_given: object, **_named: object) -> views.MadeTrace:
            tried.set()
            raise RuntimeError("no trace of this one")

        monkeypatch.setattr(conversations, "made_trace", failing)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")

        def given_as_kept() -> bool:
            # While its making is not tried yet, and once it failed
            assert made.trace(self.host, path, True, wait=30) is first
            return tried.is_set()

        wait_until(given_as_kept)
        assert made.trace(self.host, path, True, wait=30) is first

    def test_a_trace_is_not_made_again_sooner_than_its_making_took(self):
        view = views.unmade_view(Path("a.jsonl"), 0.0, "", None)
        quick = conversations._KeptTrace(view, 0, 100.0, 0.1, "as it was")
        slow = conversations._KeptTrace(view, 0, 100.0, 40.0, "as it was")
        # Of a session that is over: as long as its files are as they were
        assert quick.fresh(self.host, "as it was", None, False, 9000.0)
        assert not quick.fresh(self.host, "changed", None, False, 101.0)
        # Of a running one: made anew soon once its files changed, or once
        # its run wrote since its making began, which its sandbox records
        # without its transcripts. Else now and then all the same: the
        # readings of its health grow it too
        changed = 100.0 + conversations.LIVE_TRACE_CHANGED_SECONDS
        kept = 100.0 + conversations.LIVE_TRACE_SECONDS
        assert quick.fresh(self.host, "changed", None, True, changed - 0.5)
        assert not quick.fresh(self.host, "changed", None, True, changed + 0.5)
        assert not quick.fresh(self.host, "as it was", None, True, changed + 0.5, 100.0)
        assert quick.fresh(self.host, "as it was", None, True, changed + 0.5, 99.9)
        assert quick.fresh(self.host, "as it was", None, True, kept - 1)
        assert not quick.fresh(self.host, "as it was", None, True, kept + 1)
        # One that took long to make is given for as long, whatever
        # changed: it would be in the making for good, and never given.
        # Of a running one, for so many times as long: a page that follows
        # it asks for it as soon as its session writes
        assert slow.fresh(self.host, "changed", "other runs", False, 139.0)
        assert not slow.fresh(self.host, "changed", None, False, 141.0)
        every = 100.0 + 40.0 * conversations.LIVE_MADE_EVERY
        assert slow.fresh(self.host, "changed", None, True, every - 1)
        assert not slow.fresh(self.host, "changed", None, True, every + 1)

    def test_a_page_is_told_when_a_running_runs_next_trace_comes(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # However long its makings take on a slow machine
        monkeypatch.setattr(conversations, "LIVE_MADE_EVERY", 0.0)
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        view = made.trace(self.host, path, True, wait=30)
        # As its files were: made anew once its network may have grown
        newer = made.newer(self.host, path, view)
        assert not newer.behind
        assert conversations.LIVE_TRACE_SECONDS - 5 < newer.seconds
        assert newer.seconds <= conversations.LIVE_TRACE_SECONDS
        # Its run wrote since, which its sandbox records without its
        # transcripts: sooner
        newer = made.newer(
            self.host, path, view, conversations.Ongoing(written_at=time.monotonic())
        )
        assert newer.behind
        assert newer.seconds <= conversations.LIVE_TRACE_CHANGED_SECONDS
        # Its session wrote since: sooner too
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        newer = made.newer(self.host, path, view)
        assert newer.behind
        assert newer.seconds <= conversations.LIVE_TRACE_CHANGED_SECONDS
        # A newer one kept, at once
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        wait_until(lambda: made.trace(self.host, path, True, wait=30) is not view)
        assert made.newer(self.host, path, view) == conversations.Newer(True, 0.0)
        later = made.trace(self.host, path, True, wait=30)
        assert not made.newer(self.host, path, later).behind
        # One in the making, in about as long as the last took
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(3)) + "\n")
        assert made.trace(self.host, path, True, wait=0) is later
        took = made.trace_maker._kept[str(path)].took
        assert made.newer(self.host, path, later) == conversations.Newer(True, took)
        let.set()
        wait_until(lambda: made.trace_maker._thread is None)

    def test_a_view_made_while_its_session_ran_is_made_again_once_it_is_over(
        self, sandbox: None
    ):
        # The session that writes the conversation runs, its start noted
        noted_start(self, "claude-proj")
        now = time.time()
        path = self.write_transcript(
            str(uuid.UUID(int=1)), prompts_at(now + 1, now + 2)
        )
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        assert not first.settled
        # Past the time its making took, which it is given for whatever
        # changed
        time.sleep(made.trace_maker._kept[str(path)].took)
        # Given as it is once no run is said to run, while the records of
        # the runs are as they were: a session whose launcher was killed
        # is never noted over, and would have it made again at each look
        assert made.trace(self.host, path, False, wait=30) is first
        # Over, its records copied out: made again with them, then given
        # as long as its files are as they were
        started.note_end(self.host, "claude-proj", [], 0)
        again = made.trace(self.host, path, False, wait=30)
        assert again is not first
        assert again.settled
        assert made.trace(self.host, path, False, wait=30) is again
        # One made once its session was over is not made again for a run
        # that starts or ends later
        noted_start(self, "claude-other")
        assert made.trace(self.host, path, False, wait=30) is again
