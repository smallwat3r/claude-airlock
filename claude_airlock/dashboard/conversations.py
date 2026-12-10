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
    at a time on a thread of its own (see TraceMaker): a trace can take
    seconds and several times the memory of the transcript, and a page
    asks for few of them. A request waits a moment for one, then is told
    it is being read.

A session writes its transcripts, as long and as many as it likes, and
the dashboard runs in a container: the figures and the trace are each
read within a budget of the dashboard's own (see TRACE_BYTES), never both
at once, the traces kept are bounded by what they hold (see held_bytes),
and of a project the latest MOST_LISTED are listed, with how many are
not (see Listed). Any of them is still found by its id.

Which conversations are a run's: those its launcher noted when it was
over (see note_end of started.py), the run's own first, and of one that
is not noted over, those the launcher copied since it started (see
copied_between), as the header of a trace picks one."""

from __future__ import annotations

import functools
import heapq
import os
import pickle
import re
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

from ..budget import Budget
from ..errors import Fatal
from ..projects import listed_transcripts, project_root, subagent_files
from ..recording.transcripts.copies import (
    CopyTimes,
    copy_path,
    copy_rank,
    removed_subagents,
    removed_transcripts,
)
from ..report.session_list import SessionRow, session_rows
from ..report.session_trace import TRACE_STEPS, traced_session
from ..report.transcripts.entries import Reading
from ..report.transcripts.summary import Figures, session_figures
from ..settings import Host
from .catalogue import Run
from .kept import Grouped, Kept, Maker
from .traces import TraceView, made_view

# What a conversation's id is, the name of its transcript: Claude Code
# names one by a UUID, and a page names one by it. Nothing else is
# looked for, a path is never made of what a request says. A session
# names its transcripts as it likes: one named otherwise is listed, as
# --trace names it, and said not to open (see opens), a page has no
# address for it and gives no command with its name in it.
CONVERSATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
# Seconds the transcripts a project has are kept as listed, and how many
# times what listing them took at the least: the directory is a session's
# to fill, 20,000 transcripts take seconds to list, and they are listed
# whenever the runs are looked at, every few seconds
LISTED_SECONDS = 2.0
LISTED_TIMES_TOOK = 10
# The most transcripts of a project that are listed, the latest: each
# listed is looked at with the runs, and has its row and figures kept
MOST_LISTED = 2000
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


def opens(conversation: str) -> bool:
    """Whether a page can open a conversation by that id: whether it is
    one, see CONVERSATION_ID, which Conversations.find then looks for."""
    return CONVERSATION_ID.fullmatch(conversation) is not None


def stamps(host: Host, path: Path) -> tuple[Stamp, Stamp]:
    """The stamps of a transcript and of the launcher's copy of it."""
    return stamp(path), stamp(copy_path(host, path))


def every_conversation(host: Host) -> list[Path]:
    """The transcripts of a project, in no order: its own, and those the
    launcher has a copy of that are no longer there, each by where it
    was. None for a project without any."""
    return [*listed_transcripts(host).transcripts, *removed_transcripts(host)]


def conversation_files(host: Host) -> tuple[list[Path], int]:
    """The latest transcripts of a project, the latest first (see
    copy_rank), no more than MOST_LISTED of them, and how many more it
    has, see every_conversation. Each is ranked once."""
    files = every_conversation(host)
    ranked = functools.partial(copy_rank, host)
    latest = heapq.nlargest(MOST_LISTED, files, key=ranked)
    return latest, len(files) - len(latest)


def trace_budget() -> Budget:
    """What the trace of one conversation may take here, see TRACE_BYTES."""
    return Budget(TRACE_SECONDS, most_bytes=TRACE_BYTES, most_steps=TRACE_STEPS)


def figures_budget() -> Budget:
    """What the figures of one conversation may take, see TRACE_BYTES."""
    return Budget(FIGURES_SECONDS, most_bytes=FIGURES_BYTES)


def _known_entries(host: Host, path: Path, reading: Reading) -> list[dict]:
    """The entries a transcript is known to hold, as a trace has them (see
    ReadTranscript.known of recorded.py) but for comparing it with what
    was copied of it: its own, or those of the launcher's copy of one
    that holds none, gone or emptied."""
    entries = reading.transcript(path).entries
    return entries or reading.transcript(copy_path(host, path)).entries


def light_figures(host: Host, path: Path, reading: Reading | None = None) -> Figures:
    """The figures of a conversation's transcripts as the header of its
    trace says them, without the rest of a trace: of its own and of its
    subagents', those still there and those the launcher has a copy of
    that a session removed, as traced_session of session_trace.py takes
    them. Read within the budget of a reading, which then says what it
    left out, the dashboard's own without one (see figures_budget)."""
    reading = reading or Reading(figures_budget())
    of_subagents = [*subagent_files(path), *removed_subagents(host, path)]
    entries: list[dict] = []
    for transcript in (path, *of_subagents):
        entries += _known_entries(host, transcript, reading)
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
        made_of = stamps(host, path)
        return self.get(str(path), made_of, make, kept_for, host.project_dir)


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


class BeingRead(Exception):
    """The trace asked for is in the making, and was not made within what
    the request waits for one: asked for again in a moment, it is there,
    or nearer."""


@dataclass(frozen=True)
class _KeptTrace:
    """A view kept: how much it holds, counted once, when its making
    ended, by the clock that never goes back, and how long that took."""

    view: TraceView
    bytes: int
    at: float
    took: float

    def fresh(self, made_of: object, live: bool, now: float) -> bool:
        """Whether the view is still the one to give: while the files it
        was made of are as they were, and of a running run's (live) no
        longer than LIVE_TRACE_SECONDS, its network grows without its
        transcript, nor than LIVE_TRACE_CHANGED_SECONDS once they
        changed. None is made again sooner than its making took: a trace
        that takes long would be in the making for good, and never
        given."""
        age = now - self.at
        if age < self.took:
            return True
        same = self.view.made_of == made_of
        if not live:
            return same
        return age < LIVE_TRACE_CHANGED_SECONDS or (same and age < LIVE_TRACE_SECONDS)


@dataclass(frozen=True)
class _Asked:
    """A trace asked for: of which conversation, and what those who wait
    for it are given once it is made."""

    host: Host
    path: Path
    making: Future[TraceView]


class TraceMaker:
    """Makes the traces of conversations one at a time, on a thread of
    its own that runs while some are asked for, and keeps the latest
    within MOST_TRACES_BYTES. Who asks waits for one as long as it says,
    then is told it is being read (see BeingRead): a trace at its budget
    takes a minute, and a request that waited it out held a thread of
    the server, as many as pages asked. reading is held while one is
    made, see FiguresMaker."""

    def __init__(self, reading: threading.Lock):
        self._reading = reading
        self._kept: OrderedDict[str, _KeptTrace] = OrderedDict()
        # Those asked for and not made yet, the first asked first
        self._asked: dict[str, _Asked] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def trace(
        self, host: Host, path: Path, live: bool, wait: float | None = None
    ) -> TraceView:
        """The trace of a conversation, see TraceView: the one kept while
        it is fresh (see _KeptTrace.fresh), else made anew, and waited
        for up to wait seconds, as long as it takes without. BeingRead
        for one not made by then, which is made all the same."""
        found = self._fresh_or_asked(host, path, live)
        if isinstance(found, TraceView):
            return found
        try:
            return found.result(wait)
        except TimeoutError:
            if found.done():
                raise
            raise BeingRead("the conversation is being read") from None

    def _fresh_or_asked(
        self, host: Host, path: Path, live: bool
    ) -> TraceView | Future[TraceView]:
        """The view kept of a conversation while it is fresh, else its
        making, asked for unless it is already."""
        key = str(path)
        made_of = stamps(host, path)
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None:
                self._kept.move_to_end(key)
                if kept.fresh(made_of, live, time.monotonic()):
                    return kept.view
            asked = self._asked.get(key)
            if asked is None:
                asked = self._asked[key] = _Asked(host, path, Future())
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._make, name="dashboard-traces", daemon=True
                )
                self._thread.start()
            return asked.making

    def _make(self) -> None:
        """Make what is asked for until nothing is: the thread ends then,
        and the next trace asked for starts another."""
        while True:
            with self._lock:
                asked = next(iter(self._asked.values()), None)
                if asked is None:
                    self._thread = None
                    return
            self._made(asked)

    def _made(self, asked: _Asked) -> None:
        """Make one trace, keep it and give it to those who wait for it.
        Asked for until it is kept: who asks meanwhile waits for this
        one."""
        key = str(asked.path)
        try:
            with self._reading:
                began = time.monotonic()
                made_of = stamps(asked.host, asked.path)
                view = made_trace(asked.host, asked.path, made_of)
                now = time.monotonic()
        except Exception as problem:  # noqa: BLE001, said to who waits, the next is made
            with self._lock:
                del self._asked[key]
            asked.making.set_exception(problem)
            return
        kept = _KeptTrace(view, held_bytes(view), now, now - began)
        with self._lock:
            del self._asked[key]
            self._keep(key, kept)
        asked.making.set_result(view)

    def _keep(self, key: str, kept: _KeptTrace) -> None:
        """Keep a view, and let go of those least lately asked for past
        MOST_TRACES_BYTES, but the one just made."""
        self._kept[key] = kept
        self._kept.move_to_end(key)
        while (
            len(self._kept) > 1
            and sum(one.bytes for one in self._kept.values()) > MOST_TRACES_BYTES
        ):
            self._kept.popitem(last=False)


@dataclass(frozen=True)
class Listed:
    """The transcripts of a project as listed at a time: the latest of
    them, the latest first, how many more it has (see conversation_files),
    and when each was written and copied, read once for the listing as
    they are asked for: what tells the runs not noted over from each
    other (see of_run). And how long listing them took."""

    files: tuple[Path, ...]
    left_out: int
    times: CopyTimes
    took: float = 0.0

    def fresh(self, age: float) -> bool:
        """Whether a listing so many seconds old is still the one to
        give: see LISTED_SECONDS."""
        return age < max(LISTED_SECONDS, LISTED_TIMES_TOOK * self.took)


class Conversations:
    """The conversations of every project, see the module, for one host:
    its listings, rows, figures and traces, each kept as long as what it
    was made of is as it was, the rows and the figures of each project
    apart (see Grouped)."""

    def __init__(self, base: Host):
        self._base = base
        self._listed: Kept[str, Listed] = Kept()
        # One listing at a time: who asks meanwhile is given that one
        self._listing = threading.Lock()
        self._rows: Grouped[str, SessionRow] = Grouped()
        # One trace made at a time, and no figures meanwhile, see the
        # module
        self._making = threading.Lock()
        self.figures_maker = FiguresMaker(reading=self._making)
        self.trace_maker = TraceMaker(self._making)

    def files(self, host: Host) -> list[Path]:
        """The latest transcripts of a project, see listed."""
        return list(self.listed(host).files)

    def listed(self, host: Host) -> Listed:
        """The transcripts of a project, see Listed, listed again once
        that is no longer fresh."""
        with self._listing:
            found = self._listed.get(host.project_dir)
            if found is not None and found.value.fresh(time.time() - found.at):
                return found.value
            began = time.monotonic()
            files, left_out = conversation_files(host)
            took = time.monotonic() - began
            listed = Listed(tuple(files), left_out, CopyTimes(host), took)
            self._listed.keep(host.project_dir, None, listed)
            return listed

    def find(self, host: Host, conversation: str) -> Path | None:
        """The transcript of a project by its whole id, none for an id that
        is not one or names none of the project's. One that is not among
        the latest is looked for among all of them, listed for it."""
        if not opens(conversation):
            return None
        listed = self.listed(host)
        files = listed.files
        found = next((path for path in files if path.stem == conversation), None)
        if found is not None or not listed.left_out:
            return found
        every = every_conversation(host)
        return next((path for path in every if path.stem == conversation), None)

    def row(self, host: Host, path: Path) -> SessionRow:
        """A conversation as --trace list says it, see SessionRow."""
        made_of = stamps(host, path)
        rows = self._rows.of(host.project_dir)
        found = rows.get(str(path))
        if found is not None and found.made_of == made_of:
            return found.value
        row = session_rows([path], host)[0]
        rows.keep(str(path), made_of, row)
        return row

    def figures(self, host: Host, path: Path, live: bool) -> dict | None:
        """What a list says of the figures of a conversation, see
        figures_brief, none before they were made."""
        return self.figures_maker.figures(host, path, live)

    def of_run(self, run: Run) -> list[Path]:
        """The transcripts of a run, its own first, see the module. Of one
        not noted over, by when they were written and copied as of their
        listing, so those of them among the latest of the project: no
        more than LISTED_SECONDS old, and read once for every run of the
        project."""
        host = run.project.host(self._base)
        if run.written is not None:
            return run.transcripts(self._base)
        until = run.over if run.over is not None else time.time()
        listed = self.listed(host)
        found = []
        for path in listed.files:
            if listed.times.written(path) < run.start:
                continue
            copied = listed.times.copied(path)
            if copied is not None and copied[1] >= run.start and copied[0] <= until:
                found.append((copied[0], path))
        return [path for _, path in sorted(found)]

    def trace(
        self, host: Host, path: Path, live: bool, wait: float | None = None
    ) -> TraceView:
        """The trace of a conversation, see TraceMaker.trace."""
        return self.trace_maker.trace(host, path, live, wait)
