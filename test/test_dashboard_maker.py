"""The maker that keeps the views of a session as it runs
(dashboard/host/maker.py), and the budget it holds to."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest
from dashboard_harness import SESSION, a_call, noted_start, recorded_session, wait_until
from harness import LauncherTest, prompts_at
from packets import sample_capture
from transcribed import prompt, result
from views_harness import (
    CAPTURED,
    CONVERSATION,
    PADDING,
    a_capture,
    a_session_recorded,
    everything,
    figures_read,
    files_of,
    given_back,
    long_session,
    reached,
)

from claude_airlock.budget import Budget
from claude_airlock.dashboard.data import stored
from claude_airlock.dashboard.data.conversations import Conversations
from claude_airlock.dashboard.data.records import Why, conversation_records
from claude_airlock.dashboard.host import maker, maker_start
from claude_airlock.dashboard.trace import views
from claude_airlock.events import Kind
from claude_airlock.recording import records, started
from claude_airlock.recording.net.capture import capture_files, read_parts
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import session_trace
from claude_airlock.report.records import recorded
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts import entries
from claude_airlock.settings import DashboardRuns, Host, Settings

# The maker, held to so much address space past what it takes as it is
# held to it (see _bounded of maker.py): where that starts is the machine's
BOUNDED = """
import sys
sys.path.append(sys.argv[1])
from claude_airlock.dashboard.host import maker

bounded = maker._bounded


def _bounded(most):
    with open("/proc/self/status") as status:
        size = next(int(line.split()[1]) for line in status if line.startswith("VmSize:"))
    bounded((size << 10) + most)


maker._bounded = _bounded
maker.MOST_MEMORY = int(sys.argv[2])
sys.exit(maker.main())
"""


class HeldToItsBudgetTest(LauncherTest):
    """What the making of a view holds is held to its budget, however the
    session wrote its transcript."""

    def test_a_line_takes_from_the_budget_for_each_event_it_is_made_into(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A session writes as many results in a line as it likes, each of
        # them an event of the trace and a row of its view, which take
        # more than the few bytes of the line it is
        results = [result(f"t{n}", "x") for n in range(1000)]
        parts = [part for line in results for part in line["message"]["content"]]
        many = {"type": "user", "message": {"role": "user", "content": parts}}
        path = self.write_transcript(CONVERSATION, [prompt("go"), *[many] * 40])
        monkeypatch.setattr(views, "TRACE_BYTES", 16 << 20)
        view = views.made_trace(self.host, path).view
        assert 0 < view.count <= views.TRACE_BYTES // session_trace.EVENT_HELD
        # As many as it has blocks a walk makes an event of, one for an
        # entry of none
        kinds = session_trace.EVENTS_MADE.kinds
        assert entries.events_of(many, kinds) == 1000
        assert entries.events_of(prompt("go"), kinds) == 1
        none = {"type": "user", "message": {"content": []}}
        assert entries.events_of(none, kinds) == 1
        assert entries.events_of({"type": "system", "message": "go"}, kinds) == 1
        reply = [{"type": "thinking"}, {"type": "text"}, {"type": "tool_use"}, {}, []]
        made = {"type": "assistant", "message": {"content": reply}}
        assert entries.events_of(made, kinds) == 2
        assert entries.events_of({**made, "type": "system"}, kinds) == 1

    def captured(self, between: tuple[dict, ...] = ()) -> Path:
        """A conversation of a session whose capture is kept, of two
        prompts with what the session wrote between them."""
        now = time.time() - 600
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        (captures / CAPTURED).write_bytes(sample_capture(now))
        session = TracedSession(
            "claude-proj", str(self.project), now, capture=CAPTURED, end=now + 60
        )
        records.record_traced_session(self.host, session)
        entries = [*prompts_at(now + 1), *between, *prompts_at(now + 2)]
        return self.write_transcript(CONVERSATION, entries)

    def counted(self, path: Path, most: int | None = None) -> tuple[int, SessionTrace]:
        """What a trace of a conversation took from a budget of so many
        bytes, and the trace."""
        budget = Budget(600, most_bytes=most)
        traced = session_trace.traced_session(path, self.host, True, budget)
        return budget._bytes, traced

    def test_a_capture_takes_from_the_budget_for_each_of_its_packets(
        self, sandbox: None
    ):
        # A session sends what it likes, as many packets as its capture
        # takes, and there are as many captures as sessions ran with the
        # conversation
        path = self.captured()
        capture = Path(self.host.state.captures_dir, CAPTURED)
        packets = read_parts(capture).packets
        assert packets > 0
        with_it, traced = self.counted(path)
        assert any(event.kind == Kind.NET for event in traced.events)
        moved = capture.rename(capture.with_name("elsewhere.pcap"))
        without, _ = self.counted(path)
        assert with_it - without == recorded.CAPTURE_HELD * packets
        # One that does not fit what is left is let go of, and said
        moved.rename(capture)
        took, traced = self.counted(path, with_it - 1)
        assert took == without
        assert not any(event.kind == Kind.NET for event in traced.events)
        assert any(
            "its capture is NOT READ, the trace is past its limit of" in line
            for line in traced.header
        )

    def test_a_capture_is_read_however_the_transcripts_spent_theirs(
        self, sandbox: None
    ):
        # A session writes its transcript to take all a trace has, a line
        # of a thousand tiny results, each an event, and what it sent from
        # the sandbox is to be told all the same
        results = [result(f"t{n}", "x") for n in range(1000)]
        parts = [part for line in results for part in line["message"]["content"]]
        junk = {"type": "user", "message": {"role": "user", "content": parts}}
        path = self.captured((junk,))
        packets = read_parts(Path(self.host.state.captures_dir, CAPTURED)).packets
        # The line takes more than the captures' share of a budget it fills
        assert len(parts) > session_trace.CAPTURES_SHARE * packets
        whole, traced = self.counted(path)
        assert any(event.kind == Kind.NET for event in traced.events)
        # Within what the transcripts alone take: they are read within
        # all of it but the captures' share, the capture within the rest
        most = whole - recorded.CAPTURE_HELD * packets
        took, traced = self.counted(path, most)
        assert took <= most
        assert any(event.kind == Kind.NET for event in traced.events)
        assert not any("its capture is NOT READ" in line for line in traced.header)
        (said,) = [line for line in traced.header if "NOT ALL READ" in line]
        part = session_trace.transcripts_budget(Budget(600, most_bytes=most))
        assert part.most_bytes == most - most // session_trace.CAPTURES_SHARE
        assert f"past its limit of {part.bytes_said()}: 1 in part" in said


class MadeByTest:
    """What tells the code that makes the views from another."""

    def test_what_a_module_imports_is_named_from_where_it_is(self):
        source = (
            b"from . import a\n"
            b"from ..b import c\n"
            b"from claude_airlock.d import e\n"
            b"import claude_airlock.f.g, json\n"
            b"from os import path\n"
            b"def later():\n"
            b"    from .h import i\n"
        )
        assert list(stored._imported(source, ("x", "y"), False)) == [
            ("x",),
            ("x", "a"),
            ("b",),
            ("b", "c"),
            ("d",),
            ("d", "e"),
            ("f", "g"),
            ("x", "h"),
            ("x", "h", "i"),
        ]
        # Those of a package from the package itself
        assert list(stored._imported(b"from . import a", ("x",), True)) == [
            ("x",),
            ("x", "a"),
        ]

    def test_it_changes_with_a_module_the_views_are_made_with_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        package = tmp_path / "claude_airlock"
        (package / "dashboard" / "trace").mkdir(parents=True)
        (package / "dashboard" / "data").mkdir()
        for name, source in {
            "__init__.py": "",
            "dashboard/__init__.py": "",
            "dashboard/trace/__init__.py": "",
            "dashboard/data/__init__.py": "",
            "dashboard/trace/views.py": "from ...events import Event\n",
            "dashboard/data/stored.py": "from ..trace.views import made\n",
            "events.py": "Event = 1\n",
            "cli.py": "from .dashboard.data import stored\n",
        }.items():
            (package / name).write_text(source)
        monkeypatch.setattr(stored, "PACKAGE", package)
        first = stored.made_by.__wrapped__()
        (package / "cli.py").write_text("from .dashboard.trace import views\n")
        assert stored.made_by.__wrapped__() == first
        (package / "events.py").write_text("Event = 2\n")
        assert stored.made_by.__wrapped__() != first

    def test_it_is_the_same_with_any_unicode_that_reads_alike(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The maker runs the launcher's Python, 3.13 or later, the
        # dashboard its image's 3.15: a view made with the tables of any
        # of them is given, one made with later tables is not
        def made_with(version: str) -> str:
            monkeypatch.setattr(
                stored, "unicodedata", types.SimpleNamespace(unidata_version=version)
            )
            return stored.made_by.__wrapped__()

        alike = {made_with(version) for version in ("15.1.0", "16.0.0", "17.0.0")}
        assert len(alike) == 1
        unlike = [made_with(version) for version in ("15.0.0", "17.0.1", "18.0.0")]
        assert len({*alike, *unlike}) == 4

    def test_it_is_of_the_modules_of_the_views_and_what_they_import(self):
        names = {
            file.relative_to(stored.PACKAGE).as_posix() for file in stored._made_from()
        }
        assert {
            "__init__.py",
            "dashboard/__init__.py",
            "dashboard/trace/views.py",
            "dashboard/data/stored.py",
            "dashboard/trace/traces.py",
            "dashboard/trace/sections/commands.py",
            "events.py",
            "report/session_trace.py",
        } <= names
        assert "dashboard/host/maker.py" not in names


class MakerTest(LauncherTest):
    """The launcher's maker of the views of a project's conversations."""

    def test_the_view_of_a_short_conversation_is_not_kept(self, sandbox: None):
        # Made at once as it is asked for, its figures kept
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert maker.make_views(self.host) == maker.Kept(views=0, figures=1)
        assert not stored.view_file(self.host, path).exists()
        assert stored.stored_figures(self.host, path) is not None
        # Not made again while its files are as they were
        assert maker.make_views(self.host) == maker.Kept(views=0, figures=0)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        stop = threading.Event()
        stop.set()
        assert maker.make_views(self.host, stop).figures == 0
        assert maker.make_views(self.host).figures == 1
        # Those of a long one too, with its view
        with open(path, "a") as transcript:
            transcript.write(json.dumps(PADDING) + "\n")
        assert maker.make_views(self.host) == maker.Kept(views=1, figures=1)
        assert stored.stored_figures(self.host, path) is not None

    def test_the_figures_of_conversations_no_longer_listed_are_let_go_of(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert maker.make_views(self.host).figures == 1
        kept = stored.figures_file(self.host, path)
        gone = kept.with_name(f"{uuid.UUID(int=8)}{stored.FIGURES_SUFFIX}")
        gone.write_bytes(b"")
        assert maker.make_views(self.host).figures == 0
        assert set(kept.parent.iterdir()) == {kept}

    def test_figures_that_cannot_be_made_are_said_and_made_again(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        # At the next pass, a reading of them is bounded as the dashboard's
        path = recorded_session(self, "claude-proj", CONVERSATION)

        def broken(*_given: object) -> bool:
            raise RuntimeError("no figures of this one")

        def short(*_given: object) -> bool:
            raise MemoryError

        monkeypatch.setattr(maker, "store_figures", broken)
        assert maker.make_views(self.host).figures == 0
        said = capsys.readouterr().err
        assert f"the figures of {path} were not made" in said
        assert "RuntimeError: no figures of this one" in said
        monkeypatch.setattr(maker, "store_figures", short)
        assert maker.make_views(self.host).figures == 0
        said = capsys.readouterr().err
        assert f"the figures of {path} were not made, it takes more memory" in said
        monkeypatch.setattr(maker, "store_figures", stored.store_figures)
        assert maker.make_views(self.host).figures == 1

    def test_what_a_conversation_holds_is_of_all_its_transcripts(self, sandbox: None):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        own = path.stat().st_size
        assert stored.transcripts_bytes(files_of(self, path)) == own
        theirs = path.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        theirs.write_bytes(b"{}\n" * 10)
        assert stored.transcripts_bytes(files_of(self, path)) == own + 30
        # Those gone, by the launcher's copies of them
        for transcript in (path, theirs):
            copy = copy_path(self.host, transcript)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(transcript.read_bytes())
            transcript.unlink()
        assert stored.transcripts_bytes(files_of(self, path)) == own + 30
        assert not stored.long_to_make(
            files_of(self, path), stored.RecordsHeld(self.host)
        )
        copy_path(self.host, path).write_bytes(b"x" * stored.KEPT_FROM_BYTES)
        assert stored.long_to_make(files_of(self, path), stored.RecordsHeld(self.host))

    def test_what_is_recorded_of_a_conversation_is_of_the_sessions_of_its_time(
        self, sandbox: None
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        assert stored.RecordsHeld(self.host).of(files_of(self, path)) == 0
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        main, part, *_ = capture_files(captures / CAPTURED)
        main.write_bytes(b"x" * 100)
        part.write_bytes(b"x" * 20)
        a_session_recorded(self, path, 30, capture=CAPTURED)
        assert stored.RecordsHeld(self.host).of(files_of(self, path)) == 120
        processes = Path(self.host.state.process_records_dir)
        processes.mkdir(parents=True, exist_ok=True)
        (processes / "claude-proj.jsonl").write_bytes(b"x" * 3)
        a_session_recorded(self, path, 30, processes="claude-proj.jsonl")
        assert stored.RecordsHeld(self.host).of(files_of(self, path)) == 123
        # Not those of a session over before the conversation began, nor
        # of one whose files are gone, nor of another project's
        (captures / "before.pcap").write_bytes(b"x" * 1000)
        a_session_recorded(self, path, 3600, capture="before.pcap")
        a_session_recorded(self, path, 30, capture="gone.pcap")
        copied = copy_path(self.host, path).stat().st_mtime
        elsewhere = TracedSession(
            "claude-other", "/elsewhere", copied - 30, capture=CAPTURED, end=copied
        )
        records.record_traced_session(self.host, elsewhere)
        assert stored.RecordsHeld(self.host).of(files_of(self, path)) == 123
        # Nor any of a conversation the launcher has no copy of: it ran
        # outside the sandbox
        copy_path(self.host, path).unlink()
        assert stored.RecordsHeld(self.host).of(files_of(self, path)) == 0

    def test_the_view_of_one_whose_sessions_recorded_much_is_kept(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path).stat().st_size
        monkeypatch.setattr(stored, "KEPT_FROM_RECORDED_BYTES", capture + 1)
        assert not stored.long_to_make(
            files_of(self, path), stored.RecordsHeld(self.host)
        )
        assert maker.make_views(self.host).views == 0
        monkeypatch.setattr(stored, "KEPT_FROM_RECORDED_BYTES", capture)
        assert stored.long_to_make(files_of(self, path), stored.RecordsHeld(self.host))
        assert maker.make_views(self.host).views == 1
        view = stored.stored_view(self.host, path)
        assert view is not None
        assert reached(view)

    def test_the_view_of_one_no_longer_long_to_make_is_let_go_of(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # It holds what the launcher let go of
        path = recorded_session(self, "claude-proj", CONVERSATION)
        capture = a_capture(self, path)
        monkeypatch.setattr(stored, "KEPT_FROM_RECORDED_BYTES", capture.stat().st_size)
        assert maker.make_views(self.host).views == 1
        capture.unlink()
        assert maker.make_views(self.host).views == 0
        assert not stored.view_file(self.host, path).exists()

    def test_a_pass_makes_the_views_not_kept(self, sandbox: None):
        path = long_session(self, "claude-proj")
        assert maker.make_views(self.host).views == 1
        assert stored.stored_view(self.host, path) is not None
        assert maker.make_views(self.host).views == 0
        # Stopped, it makes none more
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        stop = threading.Event()
        stop.set()
        assert maker.make_views(self.host, stop).views == 0
        assert maker.make_views(self.host).views == 1

    def test_the_views_of_conversations_no_longer_listed_are_let_go_of(
        self, sandbox: None
    ):
        path = long_session(self, "claude-proj")
        assert maker.make_views(self.host).views == 1
        place = stored.view_file(self.host, path).parent
        gone = place / f"{uuid.UUID(int=8)}{stored.VIEW_SUFFIX}"
        gone.write_bytes(b"")
        gone.with_suffix(stored.UNSETTLED_SUFFIX).write_bytes(b"")
        # What a saving cut short left, and SQLite beside what it wrote
        cut_short = place / f"{views.SAVING_PREFIX}x{views.SAVING_SUFFIX}"
        for beside in ("", "-journal", "-wal", "-shm"):
            Path(f"{cut_short}{beside}").write_bytes(b"")
        # Not what is no view, nor that of another project
        other = Path(self.host.state.views_dir, "-elsewhere", gone.name)
        other.parent.mkdir()
        for left in (place / "notes.txt", place / "x.making-journal", other):
            left.write_bytes(b"")
        assert maker.make_views(self.host).views == 0
        assert set(place.iterdir()) == {
            place / "notes.txt",
            place / "x.making-journal",
            stored.view_file(self.host, path),
            stored.figures_file(self.host, path),
        }
        assert other.exists()
        # Nor once the transcript is gone, while the launcher has its copy:
        # made again of that
        path.unlink()
        assert maker.make_views(self.host).views == 1
        assert stored.stored_view(self.host, path) is not None

    def made_counted(self, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
        """The transcripts the maker makes the views of, from now on."""
        made: list[Path] = []
        made_trace = stored.made_trace

        def counted(
            host: Host, path: Path, seconds: float | None = None
        ) -> views.MadeTrace:
            made.append(path)
            return made_trace(host, path, seconds)

        monkeypatch.setattr(stored, "made_trace", counted)
        return made

    def figures_counted(self, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
        """The transcripts the maker makes the figures of, from now on."""
        made: list[Path] = []
        store_figures = maker.store_figures

        def counted(host: Host, path: Path) -> bool:
            made.append(path)
            return store_figures(host, path)

        monkeypatch.setattr(maker, "store_figures", counted)
        return made

    def kept_bytes(self, path: Path) -> int:
        """What the maker keeps of the conversation of a transcript takes on
        disk."""
        kept = stored.kept_files(self.host, path, True)
        return sum(file.stat().st_size for file in kept if file.exists())

    def test_a_file_of_many_names_is_made_once_a_pass(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        # A session gives a long transcript more names by hard link, at no
        # cost of disk, as conversations and as a subagent of another: each
        # would be read, made and kept apart. Its latest name alone is
        path = long_session(self, "claude-proj")
        names = [
            path.with_name(f"{uuid.UUID(int=number)}.jsonl") for number in range(20, 25)
        ]
        for name in names:
            os.link(path, name)
        latest = names[-1]
        copy = copy_path(self.host, latest)
        copy.write_bytes(path.read_bytes())
        later = copy_path(self.host, path).stat().st_mtime + 60
        os.utime(copy, (later, later))
        other = self.write_transcript(str(uuid.UUID(int=30)), list(SESSION))
        theirs = other.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        os.link(path, theirs)
        viewed = self.made_counted(monkeypatch)
        figured = self.figures_counted(monkeypatch)
        kept = maker.make_views(self.host)
        assert kept == maker.Kept(views=1, figures=1, named_again=6)
        assert viewed == figured == [latest]
        store = Path(self.host.state.views_dir)
        assert {one for one in store.rglob("*") if one.is_file()} == {
            stored.view_file(self.host, latest),
            stored.figures_file(self.host, latest),
        }
        # Nor at the next pass, which says so once, not a line a name
        maker._passed(self.host, None, maker_start.OVER)
        said = capsys.readouterr().err
        assert said.count("nothing kept of 6 conversations whose files are") == 1
        assert viewed == figured == [latest]
        # The dashboard makes the view and the figures of another name as a
        # page asks for them, as of a short conversation
        assert stored.stored_view(self.host, path) is None
        assert stored.stored_figures(self.host, path) is None
        made = Conversations(self.host)
        view = made.trace(self.host, path, False)
        assert view.bytes > 0
        fresh = views.made_trace(self.host, path).view
        assert json.dumps(everything(view)) == json.dumps(everything(fresh))
        wait_until(lambda: made.made(self.host, path, False) is not None)
        assert made.made(self.host, path, False) == figures_read(self.host, path)

    def test_what_is_kept_past_the_room_of_a_project_is_let_go_of(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        # A session writes as many long conversations as it likes, each
        # made into a view: the latest kept first, and none made past them
        paths = [
            recorded_session(
                self,
                f"claude-{number}",
                str(uuid.UUID(int=number)),
                (*SESSION, PADDING),
            )
            for number in range(1, 5)
        ]
        copied = [copy_path(self.host, path).stat().st_mtime for path in paths]
        assert copied == sorted(set(copied))
        assert maker.make_views(self.host) == maker.Kept(views=4, figures=4)
        latest, second, *older = reversed(paths)
        held = {path: self.kept_bytes(path) for path in paths}
        bound = held[latest] + held[second] // 2
        every = stored.MOST_STORED.every
        monkeypatch.setattr(stored, "MOST_STORED", stored.StoreBound(bound, every))
        with open(older[-1], "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        made = self.made_counted(monkeypatch)
        assert maker.make_views(self.host) == maker.Kept(views=0, figures=0, past=2)
        assert made == []
        assert [self.kept_bytes(path) for path in older] == [0, 0]
        for path in (latest, second):
            assert stored.stored_view(self.host, path) is not None
            assert stored.stored_figures(self.host, path) is not None
        # Past its bound by the last one kept alone
        place = stored.view_file(self.host, latest).parent
        assert sum(one.stat().st_size for one in place.iterdir()) - held[second] < bound
        # A later one is made, and the oldest kept let go of, said
        newest = recorded_session(
            self, "claude-5", str(uuid.UUID(int=5)), (*SESSION, PADDING)
        )
        maker._passed(self.host, None, maker_start.OVER)
        assert made == [newest]
        assert self.kept_bytes(second) == 0
        for path in (newest, latest):
            assert stored.stored_view(self.host, path) is not None
        said = capsys.readouterr().err
        assert "1 views and the figures of 1 conversations kept" in said
        assert "nothing kept of 3 conversations past the latest" in said

    def test_other_projects_stores_give_room_the_least_lately_run_first(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # As many projects as the user has: past the room of all, what a
        # project no session ran in lately keeps goes first, whole, the one
        # whose session runs has the room of one
        path = long_session(self, "claude-proj")
        began = time.time() - 3600
        stores = {}
        for name, passed in (("-lately", 300), ("-idle", 0), ("-between", 200)):
            place = Path(self.host.state.views_dir, name)
            place.mkdir(parents=True)
            stores[name] = [
                place / f"{uuid.UUID(int=40)}{suffix}"
                for suffix in (stored.VIEW_SUFFIX, stored.FAILED_SUFFIX)
            ]
            # Its files written after the others', which is not what goes
            for file in stores[name]:
                file.write_bytes(b"x" * 1000)
                os.utime(file, (began + 1000 - passed, began + 1000 - passed))
        # Nor what is not kept of a conversation, or a saving underway
        idle = Path(self.host.state.views_dir, "-idle")
        others = [idle / "notes.txt", idle / f".x{views.SAVING_SUFFIX}"]
        for file in others:
            file.write_bytes(b"x" * 1000)
        # When the maker of each last passed there
        for name, passed in (("-lately", 300), ("-idle", 0), ("-between", 200)):
            place = Path(self.host.state.views_dir, name)
            os.utime(place, (began + passed, began + passed))
        most = 1 << 30
        monkeypatch.setattr(stored, "MOST_STORED", stored.StoreBound(most, most + 4500))
        kept = maker.make_views(self.host)
        assert kept == maker.Kept(views=1, figures=1, elsewhere=1)
        assert [file.exists() for file in stores["-idle"]] == [False, False]
        for name in ("-lately", "-between"):
            assert all(file.exists() for file in stores[name])
        assert all(file.exists() for file in others)
        assert stored.stored_view(self.host, path) is not None
        # Its own store passed now, which goes last
        own = stored.view_file(self.host, path).parent
        assert own.stat().st_mtime > began + 3000
        said = maker._not_kept(kept)
        assert len(said) == 1
        assert said[0].startswith("what 1 other projects kept of their views")

    def test_one_a_session_of_its_time_still_runs_is_made_once_while_it_does(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # One whose launcher was killed is over only once another session
        # takes the name of its container, which may be never
        noted_start(self, "claude-proj-2")
        path = long_session(self, "claude-proj")
        made = self.made_counted(monkeypatch)
        for _ in range(3):
            assert maker.make_views(self.host).views == 0
        assert made == [path]
        assert stored.still_unsettled(self.host, path)
        # Nor when another session starts and ends, which ran later
        recorded_session(self, "claude-proj-3", str(uuid.UUID(int=9)))
        assert maker.make_views(self.host).views == 0
        assert made == [path]
        # Made again once its files change
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        for _ in range(2):
            assert maker.make_views(self.host).views == 0
        assert made == [path, path]
        # And kept once the session is over, what was noted let go of
        started.note_end(self.host, "claude-proj-2")
        assert maker.make_views(self.host).views == 1
        assert made == [path] * 3
        assert not stored.unsettled_file(self.host, path).exists()
        assert stored.stored_view(self.host, path) is not None

    def test_what_is_noted_of_one_not_kept_is_taken_only_as_it_was_written(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        noted_start(self, "claude-proj-2")
        path = long_session(self, "claude-proj")
        assert maker.make_views(self.host).views == 0
        note = stored.unsettled_file(self.host, path)
        written = json.loads(note.read_bytes())
        assert stored.still_unsettled(self.host, path)
        for broken in (
            b"",
            b"\xff not JSON",
            b"[]",
            b"[" * 100_000,
            json.dumps({**written, "span": ["0", 1]}).encode(),
            json.dumps({**written, "span": [0.0]}).encode(),
            json.dumps({**written, "made_by": "other code"}).encode(),
            json.dumps({**written, "made_of": []}).encode(),
            json.dumps({**written, "pad": "x" * stored.MOST_NOTED}).encode(),
        ):
            note.write_bytes(broken)
            assert not stored.still_unsettled(self.host, path)
        # Nor through a link
        aside = note.with_name("aside")
        aside.write_text(json.dumps(written))
        note.unlink()
        note.symlink_to(aside)
        assert not stored.still_unsettled(self.host, path)
        # Made again each time, as without one
        made = self.made_counted(monkeypatch)
        assert maker.make_views(self.host).views == 0
        assert made == [path]

    def test_one_that_cannot_be_made_is_said_and_passed_over(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        path = long_session(self, "claude-proj")

        def broken(*_given: object) -> bool:
            raise RuntimeError("no view of this one")

        monkeypatch.setattr(maker, "store_view", broken)
        assert maker.make_views(self.host).views == 0
        said = capsys.readouterr().err
        assert f"the view of {path} was not made" in said
        assert "RuntimeError: no view of this one" in said

    def test_one_whose_making_failed_is_made_again_once_its_files_change(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A making can take a minute, of every pass of every session's maker
        path = long_session(self, "claude-proj")
        tried: list[Path] = []
        store_view = maker.store_view

        def broken(host: Host, transcript: Path, seconds: float) -> bool:
            tried.append(transcript)
            raise RuntimeError("no view of this one")

        monkeypatch.setattr(maker, "store_view", broken)
        for _ in range(3):
            assert maker.make_views(self.host).views == 0
        assert tried == [path]
        view, _ = conversation_records(self.host, path)[2].records
        assert view.note == Why.FAILED
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        assert maker.make_views(self.host).views == 0
        assert tried == [path, path]
        # Nor is a note taken but as it was written, by this code
        monkeypatch.setattr(maker, "store_view", store_view)
        note = stored.failed_file(self.host, path)
        written = json.loads(note.read_bytes())
        for broken_note in (
            b"\xff not JSON",
            json.dumps({**written, "made_of": []}).encode(),
            json.dumps({**written, "made_by": "other code"}).encode(),
        ):
            note.write_bytes(broken_note)
            assert not stored.failed_before(self.host, path)
        # Made then, and kept, what was noted let go of
        assert maker.make_views(self.host).views == 1
        assert not note.exists()
        assert stored.stored_view(self.host, path) is not None

    def test_a_conversation_no_page_can_open_is_not_made(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A name of 255 bytes, which the file system takes, of which that
        # of the view would be 256, and one with a space in it
        for name in ("a" * 249, "my notes"):
            self.write_transcript(name, [*SESSION, PADDING])
        made = self.made_counted(monkeypatch)
        assert maker.make_views(self.host).views == 0
        assert made == []
        views_dir = Path(self.host.state.views_dir)
        assert not [one for one in views_dir.rglob("*") if one.is_file()]

    def test_one_that_takes_more_memory_than_it_may_is_passed_over(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        # The next made all the same, and nothing kept of the one
        path = long_session(self, "claude-proj")
        other = recorded_session(
            self, "claude-other", str(uuid.UUID(int=9)), (*SESSION, PADDING)
        )
        store_view = maker.store_view

        def short(host: Host, transcript: Path, seconds: float) -> bool:
            if transcript == other:
                raise MemoryError
            return store_view(host, transcript, seconds)

        monkeypatch.setattr(maker, "store_view", short)
        assert maker.make_views(self.host).views == 1
        assert stored.stored_view(self.host, path) is not None
        said = capsys.readouterr().err
        assert f"the view of {other} was not made, it takes more memory" in said
        # Not made again until its files change
        assert stored.failed_before(self.host, other)
        with open(other, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        # As one whose failure cannot be said for want of it
        monkeypatch.setattr(maker, "store_view", lambda *_: 1 / 0)
        monkeypatch.setattr(maker, "_said_why", lambda *_: False)
        assert maker.make_views(self.host).views == 0
        said = capsys.readouterr().err
        assert f"the view of {other} was not made, it takes more memory" in said

    @pytest.mark.skipif(
        sys.platform == "darwin", reason="macOS holds no process to RLIMIT_AS"
    )
    def test_it_is_held_to_its_bound_the_making_of_one_view_failing_alone(
        self, sandbox: None
    ):
        # A session writes as many tiny lines as it likes, which take far
        # more once read than written: made first, as the latest
        path = long_session(self, "claude-proj")
        tiny = (given_back(number, "x") for number in range(60_000))
        hostile = recorded_session(
            self, "claude-other", str(uuid.UUID(int=9)), (*SESSION, *tiny)
        )
        told = json.dumps(
            {name: getattr(self.host, name) for name in maker_start.HOST_FIELDS}
        )
        Path(self.host.state.views_dir).mkdir(mode=0o700, parents=True)
        # With 32 MB more than it takes as it is held to it, where those
        # lines take about 100 MB to make. Told the session is over as it
        # starts: the last of its passes makes them
        ran = subprocess.run(
            [sys.executable, "-c", BOUNDED, maker_start.CHECKOUT_DIR, str(32 << 20)],
            input=f"{told}\n".encode(),
            capture_output=True,
            check=False,
            timeout=600,
        )
        assert ran.returncode == 0, ran.stderr
        said = ran.stderr.decode()
        assert f"the view of {hostile} was not made, it takes more memory" in said
        assert stored.stored_view(self.host, path) is not None
        kept = stored.view_file(self.host, path)
        figures = stored.figures_file(self.host, path)
        failed = stored.failed_file(self.host, hostile)
        assert {one.name for one in kept.parent.iterdir()} == {
            kept.name,
            figures.name,
            failed.name,
        }
        assert stored.failed_before(self.host, hostile)

    def test_it_ends_once_told_the_session_is_over_with_the_views_made(
        self, sandbox: None
    ):
        path = long_session(self, "claude-proj")
        with maker_start.views_made(Settings(), self.host) as made:
            made.ready()
            # It makes them while the session runs
            wait_until(lambda: stored.stored_view(self.host, path) is not None, 60)
            process = made._process
            assert process is not None
        assert process.wait(60) == 0
        log = Path(maker_start.project_file(self.host, maker_start.LOG_SUFFIX))
        said = log.read_text()
        assert f"{maker_start.STARTED}, 1 views and the figures of 1" in said
        assert f"{maker_start.OVER}, 0 views and the figures of 0" in said
        assert Path(self.host.state.views_dir).stat().st_mode & 0o077 == 0

    def test_a_session_that_starts_the_dashboard_has_the_views_made(
        self, sandbox: None
    ):
        # Which the launch waits for, see LauncherTest.launch
        path = long_session(self, "claude-before")
        result = self.launch("-p", "hi", CLAUDE_AIRLOCK_DASHBOARD="1")
        assert result.status == 0, result.stderr
        assert self.views_made() == 1
        assert stored.stored_view(self.host, path) is not None
        # And none with it off
        assert self.launch("-p", "hi").status == 0
        assert self.views_made() == 1

    def test_what_it_says_is_let_go_of_once_it_is_not_waited_for(self, sandbox: None):
        # As when the launch fails before the session would start: it is
        # let go of, out of the launcher's reach until it ends
        with maker_start.views_made(Settings(), self.host) as made:
            process = made._process
            assert process is not None
        assert process.stdout is not None
        assert process.stdin is not None
        assert process.stdout.closed
        assert process.stdin.closed
        assert process.wait(60) == 0

    def test_one_told_no_host_ends_at_once(self, sandbox: None):
        told = subprocess.run(
            maker_start._command(),
            input=b"no host\n",
            capture_output=True,
            check=False,
        )
        assert (told.returncode, told.stdout) == (2, b"")
        assert b"the maker of the views was told no host" in told.stderr

    def test_one_that_never_says_it_is_ready_is_ended_and_said(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        # As one that says something else, or ends first
        for says in ("import sys; sys.stdin.read()", "print('ready?')", "pass"):
            monkeypatch.setattr(
                maker_start, "_command", lambda says=says: [sys.executable, "-c", says]
            )
            monkeypatch.setattr(maker_start, "READY_SECONDS", 0.5)
            with maker_start.views_made(Settings(), self.host) as made:
                process = made._process
                assert process is not None
                made.ready()
                assert made._process is None
            assert process.returncode is not None
            said = capsys.readouterr().err
            assert "the views of the conversations are not made" in said
            assert "their maker did not start within 0.5 seconds" in said

    def test_a_session_without_the_dashboard_starts_none(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        def started(*_given: object) -> None:
            raise AssertionError("started")

        monkeypatch.setattr(maker_start.Maker, "started", started)
        with maker_start.views_made(
            Settings(dashboard=DashboardRuns.OFF), self.host
        ) as made:
            made.ready()

    def test_one_that_cannot_be_started_is_said(
        self,
        sandbox: None,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ):
        nothing = [str(self.home / "nothing")]
        monkeypatch.setattr(maker_start, "_command", lambda: nothing)
        with maker_start.views_made(Settings(), self.host) as made:
            made.ready()
        assert "the views of the conversations are not made" in capsys.readouterr().err
