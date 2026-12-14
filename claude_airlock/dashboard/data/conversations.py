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
  - the view of its trace, whole (see views.py). The one the launcher
    kept while it is the one to give (see stored.py), else made when a
    page asks for it, one at a time on a thread of its own (see
    TraceMaker): a trace can take seconds and several times the memory
    of the transcript, and a page asks for few of them. A request waits
    a moment for one, then is told it is being read.

A session writes its transcripts, as long and as many as it likes, and
the dashboard runs in a container: the figures and the trace are each
read within a budget of the dashboard's own (see TRACE_BYTES of
views.py), never both at once, the views kept are bounded by what they
hold in memory (see TraceView.bytes) and by their count, and of a
project the latest MOST_LISTED are listed, with how many are not (see
Listed). Any of them is still found by its id.

Which conversations are a run's: those its launcher noted when it was
over (see note_end of started.py), the run's own first, and of one that
is not noted over, those the launcher copied since it started (see
copied_between), as the header of a trace picks one."""

from __future__ import annotations

import functools
import heapq
import math
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent import futures
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ...budget import Budget
from ...files import stat_stamp
from ...projects import listed_transcripts, project_root, subagent_files
from ...recording.transcripts.copies import (
    CopyTimes,
    copy_path,
    copy_rank,
    removed_subagents,
    removed_transcripts,
)
from ...report.session_list import SessionRow, session_rows
from ...report.transcripts.entries import Reading
from ...report.transcripts.summary import Figures, session_figures
from ...settings import Host
from ..trace.views import Remade, TraceView, made_trace
from .catalogue import Run
from .kept import Grouped, Kept, Maker
from .mix import Mix, mix_of
from .stored import made_of_files, stored_view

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
# Of a running run, seconds a trace is kept while it is not behind, and
# while it is (see _KeptTrace.changed): the readings of its health grow it
# all the same
LIVE_TRACE_SECONDS = 15.0
LIVE_TRACE_CHANGED_SECONDS = 1.0
# Of a running run, how many times as long as its last making took a
# trace is kept at the least: a page that follows a conversation asks for
# it again as soon as its session writes, and its makings then take no
# more than a quarter of the time. The largest conversation here, 37 MB,
# takes 0.6 s to make again
LIVE_MADE_EVERY = 4.0
# Of a running run, seconds a look waits for the trace in the making
# before it is given the one kept: one made with what the last making
# worked out (see Remade) takes 0.8 s for the largest conversation here,
# 72 MB of transcripts, where one made from nothing takes 2.3 s
LIVE_WAIT_SECONDS = 2.0
# Seconds what the makings of a running run's conversation worked out is
# held after the last, past the 15 s a page reads a trace again every and
# the 30 s figures are kept. And the most held of all conversations, as a
# Reading counts what it holds, and how many are held, those that hold
# too much among them (see Remembering). Two of the largest conversations
# here count 257 MB and 215 MB, and are each made again in under a second
# while both are held, where each takes over two from nothing. What is
# held is no more than what is counted, 0.92 times of it of nothing but
# lines of a few bytes, about half of Claude Code's: it is held next to the
# one reading that runs at a time, 660 MB at the most at its budget, a
# full capture given up on as soon as it would pass it (see CAPTURE_HELD of
# recorded.py), the views kept (MOST_TRACES_BYTES) and the 90 MB the
# process takes before it reads anything, within the 2048 MB of the
# dashboard (see TRACE_BYTES of views.py, which says what they come to
# together).
REMEMBERED_SECONDS = 60.0
MOST_REMEMBERED_BYTES = 512 << 20
MOST_REMEMBERED = 64
# Seconds the figures of a conversation that is written to are kept
LIVE_FIGURES_SECONDS = 30.0
# What the transcripts of one conversation may take as they are read for
# its figures, as for its trace (see TRACE_BYTES of views.py): a long
# session counts as much for one as for the other, and one reading runs
# at a time. Past it the figures say they were cut. Figures are made of
# no events: the worst transcripts built took at most 0.8 times their
# count as their figures were read, 610 MB at this.
FIGURES_BYTES = 768 << 20
FIGURES_SECONDS = 30.0
# The most bytes of the views kept in memory, as TraceView.bytes counts
# them and STORED_HELD those the launcher kept, and the most views kept,
# those the launcher kept among them, each of which holds a file open: the
# least lately asked for let go first. The one just kept is kept past it,
# alone, and a view made at the budget of its trace holds 164 MB at the
# most of the worst transcripts built, within it too
MOST_TRACES_BYTES = 256 << 20
MOST_TRACES_KEPT = 64
# What a view the launcher kept holds in memory, as kept: what SQLite
# keeps of its file once read, STORED_CACHE_KIB of views.py of pages,
# which came to 0.84 MB each of 64 opened and searched whole, 54 MB of the
# 64 kept at the most, and the few values of its about it holds (see
# HELD_ABOUT of views.py), 4 kB of a conversation of 1,000 turns whose
# about is 4.4 MB: the rest is read from its file as a page asks for it
STORED_HELD = 1 << 20

type Stamp = tuple[int, ...] | None


def stamp(path: Path) -> Stamp:
    """What tells a file from itself as it was, see stat_stamp: by when
    what is known of it changed too, a session can write its transcript
    over in place and put the time it was written back. None for one
    that is not there."""
    try:
        about = os.stat(path)
    except OSError:
        return None
    return stat_stamp(about)


def opens(conversation: str) -> bool:
    """Whether a page can open a conversation by that id: whether it is
    one, see CONVERSATION_ID, which Conversations.find then looks for."""
    return CONVERSATION_ID.fullmatch(conversation) is not None


def stamps(host: Host, path: Path) -> tuple[Stamp, Stamp]:
    """The stamps of a transcript and of the launcher's copy of it: what
    the row of its conversation is made of."""
    return stamp(path), stamp(copy_path(host, path))


def run_stamps(host: Host) -> tuple[Stamp, Stamp]:
    """The stamps of the records a trace tells by whether a session that
    ran in its time is over (see Recorded.settled): that of the
    project's starts, which notes each over, and that of the sessions
    whose network and processes were kept, which has a line of each as
    its records are copied out at its end."""
    return stamp(Path(host.state.starts.path)), stamp(
        Path(host.state.traced_sessions.path)
    )


def all_stamps(host: Host, path: Path) -> tuple[tuple[Path, Stamp], ...]:
    """The stamps of every file the trace and the figures of a
    conversation are made of, see made_of_files, each with its path: a
    later session can write those of its subagents."""
    transcripts, copies = made_of_files(host, path)
    return tuple((file, stamp(file)) for file in (*transcripts, *copies))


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


def figures_budget() -> Budget:
    """What the figures of one conversation may take, see FIGURES_BYTES."""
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
        "agents": figures.subagents,
        "last": figures.last.timestamp() if figures.last else None,
        "cut": cut,
    }


class Remembering:
    """What the makings of running runs' conversations worked out (see
    Remade), their traces' and their figures', kept for the next making
    of either: the transcripts of each grow with each step, and the next
    reads them again as far as what they wrote since. Within
    MOST_REMEMBERED_BYTES of all of them and MOST_REMEMBERED, the least
    lately made let go of first, and each let go of once it was not made
    within REMEMBERED_SECONDS, by a thread that waits for that while it
    holds some. One that holds more than all may is noted, and made with
    nothing while it is, not with what would then be let go of. A making
    takes what it is made with out (see taken), and gives it back once
    made (see kept): no other making uses it meanwhile."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Told as what was made is kept, which the thread waits for
        self._kept_more = threading.Condition(self._lock)
        # By the key of each conversation, the least lately made first,
        # what its makings worked out, none for one that holds too much,
        # and when it was last taken or kept, by the clock that never
        # goes back
        self._kept: OrderedDict[str, tuple[Remade | None, float]] = OrderedDict()
        self._thread: threading.Thread | None = None

    @property
    def bytes(self) -> int:
        """What is held, see Remade.bytes."""
        with self._lock:
            return self._held()

    def _held(self) -> int:
        return sum(remade.bytes for remade, _ in self._kept.values() if remade)

    def taken(self, key: str) -> Remade | None:
        """What the makings of a conversation worked out, by its key, for
        the next to be made with, nothing yet for one not kept. None for
        one that holds too much, made with nothing."""
        with self._lock:
            remade, _ = self._kept.pop(key, (Remade(), 0.0))
            if remade is None:
                self._kept[key] = (None, time.monotonic())
            return remade

    def kept(self, key: str, remade: Remade) -> None:
        """Keep what a making of a conversation worked out, for the next,
        and let go of the least lately made past what may be held. One
        that holds more than MOST_REMEMBERED_BYTES alone is noted so."""
        with self._lock:
            too_much = remade.bytes > MOST_REMEMBERED_BYTES
            self._kept[key] = (None if too_much else remade, time.monotonic())
            while len(self._kept) > MOST_REMEMBERED or (
                self._held() > MOST_REMEMBERED_BYTES
            ):
                self._kept.popitem(last=False)
            self._kept_more.notify()
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._linger, name="dashboard-remembered", daemon=True
                )
                self._thread.start()

    def _linger(self) -> None:
        """Let go of each conversation once it was not made within
        REMEMBERED_SECONDS, and end once none is held: the next kept
        starts another."""
        with self._lock:
            while self._kept:
                _, last = next(iter(self._kept.values()))
                left = last + REMEMBERED_SECONDS - time.monotonic()
                if left <= 0:
                    self._kept.popitem(last=False)
                else:
                    self._kept_more.wait(left)
            self._thread = None


class FiguresMade(NamedTuple):
    """What is kept of the figures of a conversation as they were made:
    what a list says of them (see figures_brief), and what they add to
    their project's sums (see Mix)."""

    brief: dict
    mix: Mix


class FiguresMaker(Maker[FiguresMade]):
    """Makes the figures of conversations one at a time, on a thread of
    its own, and keeps what a list says of them (see figures_brief) and
    what they add to their project's sums (see Mix): a page is given
    those that are there, and told once more are, by done. Not the
    Figures themselves, which hold every file a session wrote and every
    name it gave a tool. reading is held while one is read:
    what else reads a conversation whole takes it too. Of a running
    run's, read with what the last making of it worked out, its trace's
    or its figures', see Remembering."""

    def __init__(
        self,
        done: Callable[[], None] = lambda: None,
        reading: threading.Lock | None = None,
        remembering: Remembering | None = None,
    ):
        super().__init__("dashboard-figures", done=done)
        self._reading = reading or threading.Lock()
        self._remembering = remembering or Remembering()

    def made(self, host: Host, path: Path, live: bool) -> FiguresMade | None:
        """The figures of a conversation as last made, none before they
        first are. Made anew once its files changed, of a conversation
        written to no more often than LIVE_FIGURES_SECONDS."""

        def make() -> tuple[object, FiguresMade]:
            with self._reading:
                made_of = all_stamps(host, path)
                reading, figures = self._read(host, path, live)
            brief = figures_brief(figures, bool(reading.cut or reading.left))
            return made_of, FiguresMade(brief, mix_of(figures))

        kept_for = LIVE_FIGURES_SECONDS if live else 0.0
        made_of = all_stamps(host, path)
        return self.get(str(path), made_of, make, kept_for, host.project_dir)

    def _read(self, host: Host, path: Path, live: bool) -> tuple[Reading, Figures]:
        """The figures of a conversation and the reading they were read
        by, see light_figures: of a running run's, each line read before
        as it was then, see Remembering. The same figures as from
        nothing, the lines take from the budget all the same."""
        key = str(path)
        remade = self._remembering.taken(key) if live else None
        if remade is None:
            reading = Reading(figures_budget())
            return reading, light_figures(host, path, reading)
        reading = Reading(figures_budget(), remade.trace.lines)
        with remade.trace.lines.making():
            figures = light_figures(host, path, reading)
        self._remembering.kept(key, remade)
        return reading, figures


class BeingRead(Exception):
    """The trace asked for is in the making, and was not made within what
    the request waits for one: asked for again in a moment, it is there,
    or nearer."""


@dataclass(frozen=True)
class _KeptTrace:
    """A view kept: how much it holds in memory, when its making ended or
    it was found kept by the launcher, by the clock that never goes back,
    how long its making took, and the stamps of the files it is of and of
    the records of the runs as they were then (see all_stamps and
    run_stamps)."""

    view: TraceView
    bytes: int
    at: float
    took: float
    made_of: object
    runs: object = None

    def fresh(
        self,
        made_of: object,
        runs: object,
        live: bool,
        now: float,
        written_at: float = -math.inf,
    ) -> bool:
        """Whether the view is still the one to give: while the files it
        was made of are as they were, and of a running run's (live) until
        it is made anew, see renewed and changed. Of one made while a
        session of its time ran (see TraceView.settled), while the records
        of the runs are as they were too: once that session is over, what
        the launcher copied out of it is in the next, and its health no
        longer runs to the time it was made. Not for each look until
        then, a session whose launcher was killed is never noted over.
        None is made again sooner than its making took: a trace that
        takes long would be in the making for good, and never given."""
        if live:
            return now < self.renewed(self.changed(made_of, written_at))
        if now - self.at < self.took:
            return True
        same = self.made_of == made_of
        return same and (self.view.settled or self.runs == runs)

    def changed(self, made_of: object, written_at: float) -> bool:
        """Whether a running run's view is behind: the files it was made of
        changed, or the run wrote something but its health since its
        making began, when the live feed last saw it do so (written_at,
        see RunLive.written_at of live.py). What its sandbox records goes
        in the view without its transcripts changing."""
        return self.made_of != made_of or written_at > self.at - self.took

    def renewed(self, changed: bool) -> float:
        """When a look makes a running run's view anew, by the clock that
        never goes back: LIVE_TRACE_SECONDS after its making,
        LIVE_TRACE_CHANGED_SECONDS once it is behind (changed), and no
        sooner than LIVE_MADE_EVERY times its making took."""
        every = LIVE_TRACE_CHANGED_SECONDS if changed else LIVE_TRACE_SECONDS
        return self.at + max(every, LIVE_MADE_EVERY * self.took)


@dataclass(frozen=True)
class Newer:
    """Of the view given of a running run's conversation: whether it is
    behind (see _KeptTrace.changed), and in how many seconds a look makes
    it anew (see _KeptTrace.renewed). A page that follows the
    conversation asks for it again then. Where a newer view is kept or in
    the making, behind, as soon as that one is."""

    behind: bool
    seconds: float


@dataclass(frozen=True)
class Ongoing:
    """What the dashboard knows of the runs of a project that run now, for
    the trace of a conversation they may still write to: the containers
    they run in, whose records the trace takes up to now and not only to
    its last entry (see Recorded.stay of recorded.py), and when the live
    feed last saw one of them write something but its health, see
    _KeptTrace.changed."""

    containers: frozenset[str] = frozenset()
    written_at: float = -math.inf


# Nothing known of the runs that run
NOTHING_ONGOING = Ongoing()


@dataclass(frozen=True)
class _Asked:
    """A trace asked for: of which conversation, whether a running run
    may still write to it, the containers known to run then (see
    Ongoing), and what those who wait for it are given once it is
    made."""

    host: Host
    path: Path
    live: bool
    making: Future[TraceView]
    ongoing: frozenset[str] = frozenset()


def _made_within(
    making: Future[TraceView], kept: TraceView, seconds: float
) -> TraceView:
    """The view in the making when it is made within so many seconds,
    else the one kept: as it is when its making failed, which the next
    look asks for again."""
    done, _ = futures.wait([making], seconds)
    if not done or making.exception() is not None:
        return kept
    return making.result()


class TraceMaker:
    """Gives the view of the trace of a conversation: the one the
    launcher kept while it is the one to give (see stored_view), else one
    made here, one at a time on a thread of its own that runs while some
    are asked for. Keeps the latest within MOST_TRACES_BYTES and
    MOST_TRACES_KEPT. Who asks waits for one to be made as long as it
    says, then is told it is being read (see BeingRead): a trace at its
    budget takes a minute, and a request that waited it out held a
    thread of the server, as many as pages asked. reading is held while
    one is made, see FiguresMaker.

    The trace of a running run's conversation is made with what the last
    making of it worked out (see Remade), but for what its latest lines
    hold, see Remembering."""

    def __init__(self, reading: threading.Lock, remembering: Remembering | None = None):
        self._reading = reading
        self._remembering = remembering or Remembering()
        self._kept: OrderedDict[str, _KeptTrace] = OrderedDict()
        # Those asked for and not made yet, the first asked first
        self._asked: dict[str, _Asked] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def trace(
        self,
        host: Host,
        path: Path,
        live: bool,
        wait: float | None = None,
        ongoing: Ongoing = NOTHING_ONGOING,
    ) -> TraceView:
        """The view of the trace of a conversation: the one kept while it
        is fresh (see _KeptTrace.fresh, and Ongoing for ongoing), else the
        launcher's of one that is not running (live), else made anew, and
        waited for up to wait seconds, as long as it takes without.
        BeingRead for one not made by then, which is made all the same. Of
        a running run's, the one kept is given as it is unless the next is
        made within LIVE_WAIT_SECONDS: its transcript grows with each step,
        and a long one would have each look wait for the whole of it again.
        Its view says when it was made, and the next look has the next."""
        found = self._fresh_or_asked(host, path, live, ongoing)
        if isinstance(found, TraceView):
            return found
        making, kept = found
        if kept is not None:
            within = LIVE_WAIT_SECONDS if wait is None else min(wait, LIVE_WAIT_SECONDS)
            return _made_within(making, kept, within)
        try:
            return making.result(wait)
        except TimeoutError:
            if making.done():
                raise
            raise BeingRead("the conversation is being read") from None

    def newer(
        self,
        host: Host,
        path: Path,
        view: TraceView,
        ongoing: Ongoing = NOTHING_ONGOING,
    ) -> Newer:
        """Of a view given of a running run's conversation, when a newer
        one comes, see Newer: of one in the making, in about as long as
        the last making took. ongoing as for trace."""
        key = str(path)
        made_of = all_stamps(host, path)
        with self._lock:
            kept = self._kept.get(key)
            making = key in self._asked
        if kept is None or kept.view is not view:
            return Newer(True, 0.0)
        if making:
            return Newer(True, kept.took)
        behind = kept.changed(made_of, ongoing.written_at)
        return Newer(behind, max(kept.renewed(behind) - time.monotonic(), 0.0))

    def _fresh_or_asked(
        self, host: Host, path: Path, live: bool, ongoing: Ongoing
    ) -> TraceView | tuple[Future[TraceView], TraceView | None]:
        """The view kept of a conversation while it is fresh, else the
        launcher's, else its making, asked for unless it is already: of a
        running run's, with the view kept, given while it is made."""
        key = str(path)
        made_of, runs = all_stamps(host, path), run_stamps(host)
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None:
                self._kept.move_to_end(key)
                now = time.monotonic()
                if kept.fresh(made_of, runs, live, now, ongoing.written_at):
                    return kept.view
        # Read with no lock held: a file to open, which a disk can be slow
        # to give
        stored = None if live else stored_view(host, path)
        with self._lock:
            if stored is not None:
                found = _KeptTrace(
                    stored, STORED_HELD, time.monotonic(), 0.0, made_of, runs
                )
                self._keep(key, found)
                return stored
            asked = self._asked.get(key)
            if asked is None:
                asked = self._asked[key] = _Asked(
                    host, path, live, Future(), ongoing.containers
                )
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._make, name="dashboard-traces", daemon=True
                )
                self._thread.start()
            return asked.making, (kept.view if kept is not None and live else None)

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

    def _remade_for(self, asked: _Asked) -> Remade | None:
        """What the making of a trace asked for is made with: of a running
        run's, what the last making of it worked out, see Remembering.
        None for another, made from nothing."""
        return self._remembering.taken(str(asked.path)) if asked.live else None

    def _made(self, asked: _Asked) -> None:
        """Make one trace, keep it and give it to those who wait for it.
        Asked for until it is kept: who asks meanwhile waits for this
        one."""
        key = str(asked.path)
        remade = self._remade_for(asked)
        try:
            with self._reading:
                began = time.monotonic()
                made_of = all_stamps(asked.host, asked.path)
                runs = run_stamps(asked.host)
                view = made_trace(
                    asked.host, asked.path, remade=remade, ongoing=asked.ongoing
                )
                now = time.monotonic()
        except Exception as problem:  # noqa: BLE001, said to who waits, the next is made
            with self._lock:
                del self._asked[key]
            asked.making.set_exception(problem)
            return
        kept = _KeptTrace(view, view.bytes, now, now - began, made_of, runs)
        if remade is not None:
            self._remembering.kept(key, remade)
        with self._lock:
            del self._asked[key]
            self._keep(key, kept)
        asked.making.set_result(view)

    def _keep(self, key: str, kept: _KeptTrace) -> None:
        """Keep a view, and let go of those least lately asked for past
        MOST_TRACES_BYTES and MOST_TRACES_KEPT, but the one just kept. One
        let go of is closed once nothing asks it any more."""
        self._kept[key] = kept
        self._kept.move_to_end(key)
        while len(self._kept) > 1 and (
            len(self._kept) > MOST_TRACES_KEPT
            or sum(one.bytes for one in self._kept.values()) > MOST_TRACES_BYTES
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
        # module, with what the makings of each worked out
        self._making = threading.Lock()
        self.remembering = Remembering()
        self.figures_maker = FiguresMaker(
            reading=self._making, remembering=self.remembering
        )
        self.trace_maker = TraceMaker(self._making, self.remembering)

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

    def made(self, host: Host, path: Path, live: bool) -> FiguresMade | None:
        """The figures of a conversation as last made, see FiguresMade,
        none before they were: what a list says of them and what they add
        to their project's sums, of one making."""
        return self.figures_maker.made(host, path, live)

    def figures(self, host: Host, path: Path, live: bool) -> dict | None:
        """What a list says of the figures of a conversation, see
        figures_brief, none before they were made."""
        made = self.made(host, path, live)
        return None if made is None else made.brief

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
        self,
        host: Host,
        path: Path,
        live: bool,
        wait: float | None = None,
        ongoing: Ongoing = NOTHING_ONGOING,
    ) -> TraceView:
        """The trace of a conversation, see TraceMaker.trace."""
        return self.trace_maker.trace(host, path, live, wait, ongoing)

    def newer(
        self,
        host: Host,
        path: Path,
        view: TraceView,
        ongoing: Ongoing = NOTHING_ONGOING,
    ) -> Newer:
        """When a newer view of a running run's conversation comes than
        the one given, see TraceMaker.newer."""
        return self.trace_maker.newer(host, path, view, ongoing)
