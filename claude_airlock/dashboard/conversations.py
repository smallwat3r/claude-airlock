"""The conversations of the projects: the transcripts Claude Code keeps of
each session (see projects.py), with those the launcher has a copy of
that are no longer there, as --trace has them.

Three things are asked of them, each at its own cost, and each kept
while the files it was made of are as they were (see stamp):

  - a row of each, as --trace list says it: its title, when it last did
    something, its latest prompt (see session_list.py). Of the start and
    the end of a transcript alone.
  - its figures: prompts, calls, what failed, tokens and cost (see
    Figures of summary.py). Of the whole transcript and its subagents',
    so made one at a time on a thread of their own (see FiguresMaker),
    and a page is given them once they are there.
  - its trace, whole (see traces.py). Made when a page asks for it, one
    at a time: a trace can take seconds and several times the memory of
    the transcript, and a page asks for few of them.

A session writes its transcripts, as long as it likes, and the dashboard
runs in a container: the figures and the trace are each read within a
budget of the dashboard's own (see TRACE_BYTES), never both at once, and
the traces kept are bounded by what they hold (see held_bytes).

Which conversations are a run's: those its launcher noted when it was
over (see note_end of started.py), the run's own first, and of one that
is not noted over, those the launcher copied since it started (see
copied_between), as the header of a trace picks one."""

from __future__ import annotations

import functools
import os
import pickle
import re
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..budget import Budget
from ..errors import Fatal
from ..projects import project_root, subagent_files
from ..recording.transcripts.copies import (
    CopyTimes,
    copy_path,
    copy_rank,
    removed_transcripts,
)
from ..report.session_list import SessionRow, session_rows
from ..report.session_trace import TRACE_STEPS, traced_session
from ..report.transcripts.entries import Reading, session_files
from ..report.transcripts.summary import Figures, session_figures
from ..settings import Host
from .catalogue import Run
from .kept import Kept, Maker
from .traces import TraceView, made_view

# What a conversation's id is, the name of its transcript: Claude Code
# names one by a UUID, and a page names one by it. Nothing else is
# looked for, a path is never made of what a request says.
CONVERSATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
# Seconds the transcripts a project has are kept as listed
LISTED_SECONDS = 2.0
# Of a running run, seconds a trace is kept while its transcript is as it
# was, and while it is not: what the launcher records of the network
# grows without the transcript
LIVE_TRACE_SECONDS = 15.0
LIVE_TRACE_CHANGED_SECONDS = 3.0
# Seconds the figures of a conversation that is written to are kept
LIVE_FIGURES_SECONDS = 30.0
# What the transcripts of one conversation may take as they are read,
# for its trace and for its figures, where --trace has TRACE_BYTES of
# session_trace.py: the dashboard runs in a container of 1024 MB (see
# DASHBOARD_MEMORY of sidecar.py), which this is held to. Counted as a
# Reading counts what is read and held. Measured, of resident memory: a
# transcript of nothing but lines of a few bytes, which a session can
# write, takes 1.3 times its count as its trace is made, one of Claude
# Code's a third of it, and 37 MB of one count for 176 MB. One reading
# runs at a time (see Conversations), so the most held at once is a
# trace in the making, about 370 MB, next to the traces kept. Past it
# the header of a trace says what was not read, as --trace does, and the
# figures say they were cut. The seconds are for what no count foresees,
# several times what a reading at its count takes.
TRACE_BYTES = 256 << 20
TRACE_SECONDS = 60.0
FIGURES_BYTES = 128 << 20
FIGURES_SECONDS = 30.0
# The most bytes of traces kept, as held_bytes counts them, the least
# lately asked for let go first
MOST_TRACES_BYTES = 128 << 20
# What an event of a view takes besides its strings: what holds them,
# its tuples and its numbers
EVENT_BYTES = 512

type Stamp = tuple[int, int, int] | None


def stamp(path: Path) -> Stamp:
    """What tells a file from itself as it was: its length, when it was
    written and its inode. None for one that is not there."""
    try:
        about = os.stat(path)
    except OSError:
        return None
    return about.st_size, about.st_mtime_ns, about.st_ino


def stamps(host: Host, path: Path) -> tuple[Stamp, Stamp]:
    """The stamps of a transcript and of the launcher's copy of it."""
    return stamp(path), stamp(copy_path(host, path))


def conversation_files(host: Host) -> list[Path]:
    """The transcripts of a project, the latest first (see copy_rank): its
    own, and those the launcher has a copy of that are no longer there,
    each by where it was. None for a project without any."""
    removed = removed_transcripts(host)
    try:
        files = session_files(host)
    except Fatal:
        files = []
    return sorted(
        [*files, *removed], key=functools.partial(copy_rank, host), reverse=True
    )


def trace_budget() -> Budget:
    """What the trace of one conversation may take here, see TRACE_BYTES."""
    return Budget(TRACE_SECONDS, most_bytes=TRACE_BYTES, most_steps=TRACE_STEPS)


def figures_budget() -> Budget:
    """What the figures of one conversation may take, see TRACE_BYTES."""
    return Budget(FIGURES_SECONDS, most_bytes=FIGURES_BYTES)


def light_figures(host: Host, path: Path, reading: Reading | None = None) -> Figures:
    """The figures of a conversation's transcripts, its subagents' too, as
    the header of its trace says them, without the rest of a trace: of
    the transcript, or of the launcher's copy of one that is gone. Read
    within the budget of a reading, which then says what it left out, the
    dashboard's own without one (see figures_budget)."""
    reading = reading or Reading(figures_budget())
    source = path if path.exists() else copy_path(host, path)
    entries = reading.transcript(source).entries
    for subagent in subagent_files(path):
        entries += reading.transcript(subagent).entries
    return session_figures(entries, project_root(path, host))


def figures_brief(figures: Figures, cut: bool = False) -> dict:
    """What a list says of the figures of a conversation, and whether
    they are of a part of its transcripts alone, the rest past what is
    read of them (see FIGURES_BYTES)."""
    tokens = figures.tokens
    return {
        "prompts": figures.prompts,
        "calls": sum(figures.calls.values()),
        "failed": figures.outcomes.failed,
        "refused": figures.outcomes.refused,
        "tokens": {
            "out": tokens.out,
            "in": tokens.read,
            "cached": tokens.cached,
            "steps": tokens.steps,
        },
        "cost": figures.cost,
        "last": figures.last.timestamp() if figures.last else None,
        "cut": cut,
    }


class FiguresMaker(Maker[dict]):
    """Makes the figures of conversations one at a time, on a thread of
    its own, and keeps what a list says of them (see figures_brief): a
    page is given those that are there, and told once more are, by done.
    Not the Figures themselves, which hold every file a session wrote
    and every name it gave a tool. reading is held while one is read:
    what else reads a conversation whole takes it too."""

    def __init__(
        self,
        done: Callable[[], None] = lambda: None,
        reading: threading.Lock | None = None,
    ):
        super().__init__("dashboard-figures", done=done)
        self._reading = reading or threading.Lock()

    def figures(self, host: Host, path: Path, live: bool) -> dict | None:
        """The figures of a conversation as last made, none before they
        first are. Made anew once its files changed, of a conversation
        written to no more often than LIVE_FIGURES_SECONDS."""

        def make() -> tuple[object, dict]:
            with self._reading:
                made_of = stamps(host, path)
                reading = Reading(figures_budget())
                figures = light_figures(host, path, reading)
            return made_of, figures_brief(figures, bool(reading.cut or reading.left))

        kept_for = LIVE_FIGURES_SECONDS if live else 0.0
        return self.get(str(path), stamps(host, path), make, kept_for)


def held_bytes(view: TraceView) -> int:
    """About how much a view holds, for those kept to be bounded by:
    each of its strings as it is held, a text with one character past
    Latin-1 at two or four bytes a character, which is a session's to
    write, and EVENT_BYTES an event."""
    whole = sum(sys.getsizeof(one) for one in view.full if one is not None)
    listed = sum(
        sys.getsizeof(shown.text) + sum(map(sys.getsizeof, shown.lines))
        for shown in view.shown
    )
    return whole + listed + EVENT_BYTES * len(view.shown) + view.commands.bytes


def _traced_view(host: Host, path: Path, made_of: object) -> TraceView:
    """The view of the trace of a conversation, read within trace_budget:
    of one that could not be traced, the view that says why."""
    now = time.time()
    try:
        traced = traced_session(path, host, True, trace_budget())
    except Fatal as problem:
        return TraceView(path, now, why=str(problem), made_of=made_of)
    return made_view(path, traced, now, made_of)


def made_trace(host: Host, path: Path, made_of: object) -> TraceView:
    """The view of the trace of a conversation, see _traced_view, made
    anew of its own pickle once all its making read is let go. A view is
    made among the entries and the events of its transcripts, and what
    it keeps stays spread over the memory those took, which is then not
    given back. Measured, of 76,000 calls: a view of 60 MB held 270 MB
    resident, and 60 MB made anew, in half a second."""
    packed = pickle.dumps(_traced_view(host, path, made_of), pickle.HIGHEST_PROTOCOL)
    return pickle.loads(packed)  # noqa: S301, of the line above


@dataclass(frozen=True)
class _KeptTrace:
    """A view kept, and how much it holds, counted once."""

    view: TraceView
    bytes: int


@dataclass(frozen=True)
class _Listed:
    """The transcripts of a project as listed at a time, and when each was
    written and copied, read once for the listing as they are asked for:
    what tells the runs not noted over from each other (see of_run)."""

    at: float
    files: tuple[Path, ...]
    times: CopyTimes


class Conversations:
    """The conversations of every project, see the module, for one host:
    its listings, rows, figures and traces, each kept as long as what it
    was made of is as it was."""

    def __init__(self, base: Host):
        self._base = base
        self._listed: Kept[str, _Listed] = Kept()
        self._rows: Kept[str, SessionRow] = Kept()
        # One trace made at a time, and no figures meanwhile, see the
        # module
        self._making = threading.Lock()
        self.figures_maker = FiguresMaker(reading=self._making)
        self._traces: OrderedDict[str, _KeptTrace] = OrderedDict()
        self._traces_lock = threading.Lock()

    def files(self, host: Host) -> list[Path]:
        """The transcripts of a project, see conversation_files, listed
        again once LISTED_SECONDS old."""
        return list(self._listing(host).files)

    def _listing(self, host: Host) -> _Listed:
        found = self._listed.get(host.project_dir)
        if found is not None and time.time() - found[2].at < LISTED_SECONDS:
            return found[2]
        files = tuple(conversation_files(host))
        listed = _Listed(time.time(), files, CopyTimes(host))
        self._listed.keep(host.project_dir, None, listed)
        return listed

    def find(self, host: Host, conversation: str) -> Path | None:
        """The transcript of a project by its whole id, none for an id that
        is not one or names none of the project's."""
        if not CONVERSATION_ID.fullmatch(conversation):
            return None
        return next(
            (path for path in self.files(host) if path.stem == conversation), None
        )

    def row(self, host: Host, path: Path) -> SessionRow:
        """A conversation as --trace list says it, see SessionRow."""
        made_of = stamps(host, path)
        found = self._rows.get(str(path))
        if found is not None and found[0] == made_of:
            return found[2]
        row = session_rows([path], host)[0]
        self._rows.keep(str(path), made_of, row)
        return row

    def rows(self, host: Host) -> list[SessionRow]:
        return [self.row(host, path) for path in self.files(host)]

    def figures(self, host: Host, path: Path, live: bool) -> dict | None:
        """What a list says of the figures of a conversation, see
        figures_brief, none before they were made."""
        return self.figures_maker.figures(host, path, live)

    def of_run(self, run: Run) -> list[Path]:
        """The transcripts of a run, its own first, see the module. Of one
        not noted over, by when they were written and copied as of their
        listing: no more than LISTED_SECONDS old, and read once for every
        run of the project."""
        host = run.project.host(self._base)
        if run.written is not None:
            return run.transcripts(self._base)
        until = run.over if run.over is not None else time.time()
        listed = self._listing(host)
        found = []
        for path in listed.files:
            if listed.times.written(path) < run.start:
                continue
            copied = listed.times.copied(path)
            if copied is not None and copied[1] >= run.start and copied[0] <= until:
                found.append((copied[0], path))
        return [path for _, path in sorted(found)]

    def trace(self, host: Host, path: Path, live: bool) -> TraceView:
        """The trace of a conversation, see TraceView, made anew once its
        files changed, and of a running run's once LIVE_TRACE_SECONDS
        old: its network grows without its transcript."""
        made_of = stamps(host, path)
        found = self._fresh(path, made_of, live)
        if found is not None:
            return found
        with self._making:
            found = self._fresh(path, made_of, live)
            if found is not None:
                return found
            view = made_trace(host, path, made_of)
        self._keep(view)
        return view

    def _keep(self, view: TraceView) -> None:
        """Keep a view, and let go of those least lately asked for past
        MOST_TRACES_BYTES, but the one just made."""
        key = str(view.path)
        with self._traces_lock:
            self._traces[key] = _KeptTrace(view, held_bytes(view))
            self._traces.move_to_end(key)
            while (
                len(self._traces) > 1
                and sum(one.bytes for one in self._traces.values()) > MOST_TRACES_BYTES
            ):
                self._traces.popitem(last=False)

    def _fresh(self, path: Path, made_of: tuple, live: bool) -> TraceView | None:
        with self._traces_lock:
            kept = self._traces.get(str(path))
            if kept is None:
                return None
            view = kept.view
            self._traces.move_to_end(str(path))
        age = time.time() - view.made
        same = view.made_of == made_of
        if live:
            fresh = age < LIVE_TRACE_CHANGED_SECONDS or (
                same and age < LIVE_TRACE_SECONDS
            )
        else:
            fresh = same
        return view if fresh else None
