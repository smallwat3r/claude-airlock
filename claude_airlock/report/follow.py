"""Watching sessions as they run (--trace --follow): the lines of --trace,
written as things happen and until interrupted.

Four records are read as they grow. The transcripts Claude Code keeps of
the project's sessions, every one that is written to, so a session started,
resumed or cleared while following is picked up, and those of the subagents
of each: one that is quiet for some minutes is let go of until it grows
again, for a follow of days to read what runs. The capture of each of the
project's running sessions, read out of its sidecar. For a filtered
session the egress proxy's log. And what the launcher notes of the use of
the SSH agent and the Docker socket (see doors.py). Not the record of the
processes, which stays in its sidecar until the session is over: of what
the watcher of the processes notes, what it says aloud, how the session
is doing (see health.py) and which process holds each connection and
each socket that waits for them (see procwatch/tables.py).

Three things differ from the trace of a session that is over. A tool call
is shown when it is issued and its result when that comes, as an event of
its own, the two having the same number, those of a subagent after the
number of the subagent (see Walk). Of a prompt or a reply only the
first line is shown, whoever follows is after what the session does, what
it says is on its own screen. And a connection is shown half a second
after it was made, with what is known of it by then: the process that
made it, what it asked a proxy for, the name its hello gives an address
that was not looked up. What comes later than that is on the line of what
became of it. A tunnel through the egress proxy is logged when it closes,
so the proxy's line shows then, at the time it began.

Some things are only said of a session that runs. A destination no
session of the project was noted to reach before is NEW, by the record
the digest of a session keeps (see digest.py): behind the egress filter
what a connection asked the proxy for, as it is made, or the proxy's log
where no capture is read. A connection that is still open says how much
it has carried each time that is 16 MB more, no more often than every
ten seconds. And what the sessions did on the network since it was last
asked is summed, for a chat to say after each turn (see Traffic of
tails.py, where each record has the tail that reads it).

Of what the latest transcript held before the following began, the last
few events are shown, and no more than its end is read for them (see
TranscriptTail.latest of tails.py): a transcript is the session's to make as long as
the disk.

The transcripts are followed by a TranscriptFollower, the other records
by a NetworkFollower, and a Follower puts what the two give together.
What is read by docker is read less often while nothing comes of what
is followed (see Pace), and docker that fails is said, and asked again
later, see NetworkFollower. What reaches docker through a proxy that
lets it list containers alone, as the dashboard does, follows without
reading into the sidecars: neither the captures nor the proxy's log,
which the trace of a session has once it is over.

What is said in transcript.py of whom to trust holds here too: the transcript is
the session's own word, the capture and the proxy's log are the launcher's."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import itertools
import math
import os
import sys
import time
from collections.abc import Callable, Collection, Iterable, Sequence, Sized
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..docker import docker_answer, patient
from ..errors import Fatal
from ..events import Event, Kind, clean, flat, labelled
from ..files import Held
from ..projects import (
    Unread,
    project_root,
    session_transcripts,
    subagent_files,
    subagent_id,
    subagents_unread,
    transcript_files,
)
from ..recording.net.capture import CaptureSidecar, parts_cut_short
from ..recording.net.model_api import ModelPlaces
from ..recording.net.pcap import FIRST_PART
from ..recording.proc.host_health import running_health
from ..recording.proc.processes import ProcessRecord, Watcher, aloud_path
from ..recording.records import (
    TracedSession,
    read_traced_sessions,
    recorded_sessions,
)
from ..recording.started import Start, running_stay, stays_between
from ..recording.transcripts.copies import copy_path, copy_rank
from ..settings import Host
from ..state import stamped
from .digest import known_destinations
from .layout import Layout, event_json
from .records.net_events import (
    CAPTURE_LOST,
    RepeatedHolders,
    name_container,
    name_processes,
)
from .records.noted import NewlyNoted, name_on_their_lines
from .session_trace import traced_secrets
from .shown import GAP, sidecar_ended
from .stream import (
    EVERYTHING,
    Filter,
    Timeline,
    ordered,
    record_event,
    wants_record,
)
from .tails import (
    LAST_OF_HISTORY,
    MOST_HELD,
    MOST_POLLED,
    UNSEEN,
    CaptureTail,
    HealthSource,
    HealthTail,
    NewPlaces,
    ProcessTail,
    ProxyTail,
    RecordTail,
    Seen,
    Traffic,
    TranscriptTail,
    WatcherTail,
)
from .trace_args import ALL, LIST, STATS, USAGE, picked_session, trace_options
from .transcripts.entries import name_clash, session_files, sessions_named
from .transcripts.transcript import Renewed, WalkOptions

# Seconds between two looks at what is followed
INTERVAL = 1.0
# Every so many of those, a look for what else there is to follow: new
# transcripts, and of every so many reads of the network (see Pace), the
# sessions that started or ended
LOOK_EVERY = 3
# Seconds between two reads of the network while nothing comes of what
# is followed, at first and at the most. A read is a docker command for
# each capture followed and one more into the egress proxy when a session
# is filtered, and every LOOK_EVERY reads a docker ps or two, each a trip
# into the virtual machine of Docker Desktop, at every look of a follow
# or a chat for as long as either lasts: some a second while a turn runs.
# Twice as long after each read that found nothing, and at every look
# again once something comes, of the network or of a transcript: what a
# session that was quiet for a while does on the network is shown that
# much later at the most, a turn that runs has it read at every look
QUIET_FIRST = 1.0
QUIET_MOST = 5.0
# Seconds each docker command of a read of the network is given, in place
# of the minute of docker.py (see patient): a read of a capture takes in
# READ_MOST of capture.py at the most, 64 MB, a few seconds through docker
# exec on Docker Desktop, and the reads run on the thread a chat listens
# to claude on, Ctrl-C included
FOLLOW_SECONDS = 15.0
# Seconds the network is left unread once a docker command of a read did
# not end in its time, the daemon hanging: each read would wait as long
# again. Five times that time, for the reads to hold that thread a sixth
# of the time at the most while it hangs
UNANSWERED_WAIT = 5 * FOLLOW_SECONDS
# The most of why docker failed that is said, its own words: they hold
# what it was given, names a session chose
SAID_MOST = 200
# The events from before the start that are shown, as tail -f would
HISTORY = 10
# Of the transcripts that are written to, how many are followed: those of
# sessions, and those of their subagents, all of them together. A session
# can write any number into the directory Claude Code keeps them in, and
# each that is followed is read at every look. Those let go of for being
# quiet (see QUIET) are counted with them, and forgotten to make room
# for one written to, see TranscriptFollower._room.
MOST_FOLLOWED = 100
MOST_FOLLOWED_SUBAGENTS = 1000
# Seconds a transcript followed may go without growing before it is let
# go of: no longer read at every look, nor counted among those followed
# against the bounds above, and taken up again where it was once it
# grows. A follow of days in a busy project would else read every
# transcript written to since it began at every look, and show no
# session after the hundredth. Longer than claude runs a call without a
# line in the transcript of its session: a command of its Bash tool runs
# for ten minutes at most, and a subagent writes its own as it works
QUIET = 15 * 60.0
# What a line starts with that says some of them are not followed
NOT_ALL_FOLLOWED = "NOT ALL FOLLOWED"
# Seconds a capture whose session ended is waited for to be copied out of
# its sidecar, for a last look at what the sidecar no longer gives: its
# tcpdump is given 10 seconds to stop, then the copy is made
LAST_LOOK_WAIT = 30.0

# A transcript that is followed, with that of the session it is of
type Followed = tuple[Path, TranscriptTail]


@dataclass(frozen=True)
class Resting:
    """A transcript let go of for being quiet (see QUIET): its tail as it
    was, with the walk of what it held, for it to be taken up again where
    it was once it grows, the calls it was told of known, and how long it
    was and which file when it was let go of, which tell that it grew.
    Of a subagent, with the transcript of its session."""

    tail: TranscriptTail
    seen: Seen
    session: Path | None = None


# What a running session is followed by on the network: the name of its
# sidecar, of its watcher or of the record of it, and when that started
type Started = tuple[str, float]


@dataclass
class Round:
    """What one look at everything gave: lines to say, and events with the
    transcript each is from, none for one of the network."""

    notes: list[str] = field(default_factory=list)
    events: list[tuple[Path | None, Event]] = field(default_factory=list)


class TranscriptFollower:
    """Follows the transcripts of the sessions of a project, or just the
    one of a transcript when only names it, and those of the subagents of
    each: which are followed and how long the others were when last
    looked at, what each gained since the last look, the turn each has
    in a look, and what is to be said of how they are read (see
    _note_behind and _note_once). Each walked as walked says. What all of
    them hold together of lines whose end has not come is bounded as
    one (see MOST_HELD): a session can write as many as are followed.

    One that has not grown for QUIET seconds is let go of (see
    _let_go_quiet) and taken up again as it was once it grows, see
    _wake: a follow can last for days, and those followed are bounded,
    see MOST_FOLLOWED."""

    def __init__(self, host: Host, walked: WalkOptions, only: Path | None = None):
        self._host = host
        self._walked = walked
        self._only = only
        # What the transcripts followed hold together, see Held
        self._held = Held(MOST_HELD)
        # The transcript of each session that is followed
        self.tails: dict[Path, TranscriptTail] = {}
        # The transcript of each subagent that is followed, with that of
        # the session it is of
        self._subagents: dict[Path, Followed] = {}
        # The transcripts of sessions and of subagents let go of for being
        # quiet, each in the order it was let go of, see _let_go_quiet
        self._resting: dict[Path, Resting] = {}
        self._resting_subagents: dict[Path, Resting] = {}
        # How long each transcript without a tail was when last looked at,
        # and each of the subagents of one when the following began
        self._seen: dict[Path, Seen] = {}
        self._subagents_seen: dict[Path, Seen] = {}
        # Of each session that has more subagents than are read, the path
        # of its transcript, once that was said
        self._said_unfollowed: set[Path] = set()
        # When it was last said that more transcripts of sessions, or of
        # subagents, are written to than are followed, by what they are
        # of, while that lasts: see _say_capped
        self._capped: dict[str, float] = {}
        # Of the transcripts followed but the first, the one the next look
        # starts with, see _in_turn
        self._turn = 0
        # The subagents that are followed, each numbered when it first
        # does something: a number is used once in what is shown, see Walk
        self._agents = itertools.count(1)

    def title(self, path: Path) -> str:
        """The title of the session of a transcript followed, or let go
        of: the session of a subagent that is followed always is one of
        those, it is let go of only with the last of them."""
        tail = self.tails.get(path)
        resting = self._resting.get(path)
        if tail is None and resting is not None:
            tail = resting.tail
        return tail.title if tail else ""

    @property
    def cut(self) -> bool:
        """Whether of a transcript followed, not all that it held when it
        was begun to be followed was looked at, see TranscriptTail.cut."""
        return any(tail.cut for tail in self.tails.values())

    @property
    def agents(self) -> dict[str, str]:
        """What the events of each subagent followed are tied by (a3), by
        the id Claude Code gives it (see subagent_id), of those that did
        something since they were begun to be followed. Those let go of
        for being quiet too: they keep it, and may still run."""
        return {subagent_id(tail.path): tail.agent for tail in self._agent_tails()}

    @property
    def agent_transcripts(self) -> dict[str, Path]:
        """The transcript of each subagent followed, by what its events
        are tied by (a3), of those agents has."""
        return {tail.agent: tail.path for tail in self._agent_tails()}

    def _agent_tails(self) -> list[TranscriptTail]:
        """The tails of the subagents followed that did something since
        they were begun to be followed, those let go of for being quiet
        too, see agents."""
        tails = [tail for _, tail in self._subagents.values()]
        tails += [resting.tail for resting in self._resting_subagents.values()]
        return [tail for tail in tails if tail.agent]

    def follow_only(self, path: Path) -> bool:
        """Follow the session of another transcript from here on, and no
        longer the one before: a session that is cleared goes on in a new
        transcript. Whether it is another: not the same one where Claude
        Code moved it, which is read on from where it was read to, see
        _follow_moved."""
        if path == self._only:
            return False
        if self._only in self.tails and copy_path(self._host, path) == copy_path(
            self._host, self._only
        ):
            tail = self.tails.pop(self._only)
            tail.moved(path)
            self.tails[path] = tail
            self._only = path
            return False
        self._only = path
        # What those before held is no longer theirs to hold
        subagents = [tail for _, tail in self._subagents.values()]
        resting = [*self._resting.values(), *self._resting_subagents.values()]
        for tail in [
            *self.tails.values(),
            *subagents,
            *(rest.tail for rest in resting),
        ]:
            tail.let_go()
        self.tails.clear()
        self._subagents.clear()
        self._resting.clear()
        self._resting_subagents.clear()
        self._tail(path)
        return True

    def look(self, found: Round, first: bool) -> None:
        """Start to follow the transcripts that were written to, of the
        sessions and of their subagents, the first look at them as first
        says, see _look_for_transcripts and _look_for_subagents. Those
        that have been quiet are let go of first, see _let_go_quiet."""
        if not first:
            self._let_go_quiet()
        self._look_for_transcripts(found, first)
        self._look_for_subagents(found, first)

    def _let_go_quiet(self) -> None:
        """Let go of the transcripts followed that have not grown for
        QUIET seconds: they are no longer read at every look, but kept as
        they were for when they grow again (see _wake), while there is
        room for them, see _room. That of a subagent on its own, that of
        a session once those of its subagents are let go of too: what a
        subagent does is shown under its session. Not the transcript of
        the session followed alone, a chat's: claude may say nothing for
        hours, and it is one."""
        for path, (session, tail) in list(self._subagents.items()):
            if tail.quiet(QUIET):
                del self._subagents[path]
                seen = _seen_now(path, Path.lstat)
                self._resting_subagents[path] = Resting(tail, seen, session)
        working = {session for session, _ in self._subagents.values()}
        for path, tail in list(self.tails.items()):
            if path != self._only and path not in working and tail.quiet(QUIET):
                del self.tails[path]
                self._resting[path] = Resting(tail, _seen_now(path, Path.stat))

    def _wake(self, path: Path, resting: Resting, session: Path | None = None) -> None:
        """Follow again a transcript that was let go of for being quiet,
        once it grew or another file was put in its place: as it was, from
        where it was read to and with the calls it was told of known, as
        if it had never been let go of. Of a subagent, under its session
        as that is now."""
        if resting.tail.path != path:
            resting.tail.moved(path)
        if session is None:
            del self._resting[path]
            self.tails[path] = resting.tail
        else:
            del self._resting_subagents[path]
            self._subagents[path] = (session, resting.tail)

    def _room(self, followed: Sized, resting: dict[Path, Resting], most: int) -> bool:
        """Whether one more transcript can be followed, with those that
        are and those let go of, most in all. The one let go of first is
        forgotten to make room when there is none: what it held is given
        back, and how long it was and which file is kept for it to be
        followed from where it was once it grows, as one that was never
        followed (see _seen), its calls numbered anew."""
        if len(followed) + len(resting) < most:
            return True
        if not resting:
            return False
        path, gone = next(iter(resting.items()))
        del resting[path]
        gone.tail.let_go()
        if gone.session is None:
            self._seen[path] = gone.seen
        else:
            self._subagents_seen[path] = gone.seen
        return True

    def _say_capped(self, found: Round, about: str, capped: bool, said: str) -> None:
        """Say that transcripts of what about says are written to that are
        not followed, there being as many followed as may be (see
        MOST_FOLLOWED), when capped: once it starts, and again every QUIET
        seconds while it lasts, a line said once is soon off the screen
        of a follow that lasts. And once all of them are followed again,
        from where they were."""
        if not capped:
            if self._capped.pop(about, None) is not None:
                again = "all those written to are followed again, from where they were"
                found.notes.append(labelled(about, again))
            return
        now = time.monotonic()
        last = self._capped.get(about)
        if last is None or now - last >= QUIET:
            self._capped[about] = now
            found.notes.append(labelled(about, f"{NOT_ALL_FOLLOWED}: {said}"))

    def poll(self, found: Round, first: bool) -> None:
        """What the transcripts followed gained since the last look. At
        the first, all that the end of the latest one holds, for the
        events before now (see TranscriptTail.latest). Later no more of
        all of them together than a look is to take, in turn (see
        _in_turn): a session can write to as many as are followed, and
        one that is left some of is said to be late. One that is no
        longer where it was is first looked for where it was moved to,
        see _follow_moved."""
        self._follow_moved()
        most = None if first else MOST_POLLED
        ahead, others, turn = self._in_turn()
        for session, tail in ahead:
            most = self._poll_one(session, tail, most, found)
        # The next look starts with the one after that which had the last
        # of it, unless that was the first: what that one left waits for
        # its turn
        self._turn = turn
        for place, (session, tail) in enumerate(others, 1):
            left = self._poll_one(session, tail, most, found)
            if most and not left:
                self._turn = turn + place
            most = left

    def _poll_one(
        self, session: Path, tail: TranscriptTail, most: int | None, found: Round
    ) -> int | None:
        """What a transcript followed gained since the last look, of no
        more than most bytes, and what is to be said of how it is read,
        see _note_behind. What is left of most for the others, none when
        there is no most."""
        found.events += [(session, event) for event in tail.poll(most)]
        self._note_behind(tail, found)
        return None if most is None else max(most - tail.polled, 0)

    def _in_turn(self) -> tuple[list[Followed], list[Followed], int]:
        """The transcripts followed, each with that of the session it is
        of, in the order a look reads them: first that of the session
        followed alone, or else of the session begun to be followed last.
        Then the others, from the one after that which the look before
        ran out of what it is to take with, so that each has its turn.
        And where that one is among them, in the order they were begun
        to be followed."""
        sessions = list(self.tails.values())
        first = [(tail.path, tail) for tail in sessions[-1:]]
        others = [(tail.path, tail) for tail in sessions[:-1]]
        others += self._subagents.values()
        turn = self._turn % len(others) if others else 0
        return first, others[turn:] + others[:turn], turn

    @staticmethod
    def _note_behind(tail: TranscriptTail, found: Round) -> None:
        """Say that a transcript is written faster than it is read, when
        a look first leaves some of it unread, that one was written anew,
        when it is found so, and that one can no longer be read at all,
        when it first cannot."""
        if tail.newly_behind():
            late = (
                f"{flat(tail.path.name)} is written faster than it is read,"
                " what is shown of it is LATE"
            )
            found.notes.append(labelled("transcript", late))
        if tail.newly_rewritten():
            start = f"where {LAST_OF_HISTORY} begin" if tail.cut else "its start"
            anew = (
                f"{flat(tail.path.name)} was WRITTEN ANEW (emptied, cut short or"
                f" replaced): it is read again from {start},"
                " --trace says what was taken out of it"
            )
            found.notes.append(labelled("transcript", anew))
        if tail.newly_unread():
            gone = (
                f"{flat(tail.path.name)} is no longer a file that can be read"
                " (moved, removed, or a link put in its place): what its"
                " session does from here on is NOT SHOWN"
            )
            found.notes.append(labelled("transcript", gone))

    def _tail(self, path: Path, seen: Seen | None = None) -> None:
        """Start to follow a transcript from where it ended when it was
        seen, as the file it was then, without that from where its latest
        events are, see TranscriptTail.latest."""
        project_dir = project_root(path, self._host)
        if seen is None:
            tail = TranscriptTail.latest(path, project_dir, self._walked, self._held)
        else:
            tail = TranscriptTail(
                path,
                project_dir,
                self._walked,
                held=self._held,
                offset=seen.size,
                file=seen.file,
            )
        self.tails[path] = tail
        self._seen.pop(path, None)

    def _look_for_transcripts(self, found: Round, first: bool) -> None:
        """Start to follow the transcripts that were written to. At the
        first look the latest one from where its latest events are, for
        those before now, the others from where they end, see
        _begin_with."""
        if self._only:
            if not self.tails:
                self._tail(self._only)
            return
        there = self._transcripts_there()
        if first:
            self._begin_with(there, found)
            return
        self._seen = self._carried(self._seen, there)
        self._resting = self._carried(self._resting, there)
        capped = False
        for path, about in there.items():
            if path in self.tails:
                continue
            now = Seen.of(about)
            resting = self._resting.get(path)
            if resting is not None:
                if resting.seen.changed(now):
                    self._wake(path, resting)
                continue
            seen = self._seen.get(path, UNSEEN)
            if not seen.changed(now):
                continue
            if not self._room(self.tails, self._resting, MOST_FOLLOWED):
                capped = True
                continue
            # Grown, or another file put in its place, which is said to be
            # written anew, or new and so read from its start
            self._tail(path, seen)
        said = (
            f"more than {MOST_FOLLOWED} were written to within"
            f" {QUIET / 60:.0f} minutes, what the sessions of the others do is"
            " not shown until fewer are"
        )
        self._say_capped(found, "transcripts", capped, said)

    def _transcripts_there(self) -> dict[Path, os.stat_result]:
        """The project's transcripts, each as it is now, but those that
        are gone since they were listed."""
        there = {}
        for path in transcript_files(self._host):
            with contextlib.suppress(OSError):
                there[path] = path.stat()
        return there

    def _begin_with(self, there: dict[Path, os.stat_result], found: Round) -> None:
        """At the first look, follow the transcript of the latest session
        (see copy_rank of copies.py), and note how long each of the
        others is and those of their subagents: each is followed from
        there once it is written to."""
        if not there:
            found.notes.append("no session of this project yet, waiting for one")
            return
        self._tail(max(there, key=functools.partial(copy_rank, self._host)))
        for path, about in there.items():
            if path not in self.tails:
                self._seen[path] = Seen.of(about)
                self._note_subagents(path)

    def _note_once(self, found: Round, key: Path, about: str, said: str) -> None:
        """Say that some transcripts are not followed, once for the
        session key is the transcript of: what is done in them is in no
        line."""
        if key not in self._said_unfollowed:
            self._said_unfollowed.add(key)
            found.notes.append(labelled(about, f"{NOT_ALL_FOLLOWED}: {said}"))

    def _look_for_subagents(self, found: Round, first: bool) -> None:
        """Start to follow what the subagents of the followed sessions
        do. Claude Code keeps a transcript of each next to that of its
        session, in SESSION/subagents. At the first look from where they
        end, as of a session that is not the latest. Later from where
        they ended when the following began, as the files they were then,
        as their session is, see _note_subagents: what a subagent did
        before that is not shown as done now, once it grows. One that is
        new is read from its start. One let go of for being quiet is taken
        up again once it grows, see _wake. A session with more of them
        than are read is said to have them, once, and that the sessions
        have more than MOST_FOLLOWED_SUBAGENTS written to is said as
        _say_capped says."""
        found_of = {session: subagent_files(session) for session in self.tails}
        every = {path for theirs in found_of.values() for path in theirs}
        self._subagents_seen = self._carried(self._subagents_seen, every)
        self._resting_subagents = self._carried(self._resting_subagents, every)
        capped = False
        for session, theirs in found_of.items():
            if session not in self._said_unfollowed:
                unread = subagents_unread(session)
                if unread:
                    self._note_unfollowed(session, unread, found)
            for path in theirs:
                if path not in self._subagents:
                    capped = self._look_at_subagent(session, path, first, capped)
        said = (
            f"more than {MOST_FOLLOWED_SUBAGENTS} of the sessions followed were"
            f" written to within {QUIET / 60:.0f} minutes, what the subagents of"
            " the others do is not shown until fewer are"
        )
        self._say_capped(found, "subagents", capped, said)

    def _look_at_subagent(
        self, session: Path, path: Path, first: bool, capped: bool
    ) -> bool:
        """Follow the transcript of a subagent of a session that is
        followed, which itself is not, as _look_for_subagents says, with
        capped when the bound of those followed was reached at this look:
        past it, a new one is not looked at. Whether the bound is reached
        once it was looked at."""
        resting = self._resting_subagents.get(path)
        noted = self._subagents_seen.get(path)
        if capped and resting is None and noted is None:
            return True
        try:
            now = Seen.of(path.lstat())
        except OSError:
            return capped
        if resting is not None:
            if resting.seen.changed(now):
                self._wake(path, resting, session)
            return capped
        if not first and noted is not None and not noted.changed(now):
            return capped
        if not self._room(
            self._subagents, self._resting_subagents, MOST_FOLLOWED_SUBAGENTS
        ):
            return True
        self._subagents_seen.pop(path, None)
        seen = now if first else (noted or UNSEEN)
        # A result always names its call: the calls of a subagent are
        # numbered on their own, after the number it is given
        tail = TranscriptTail(
            path,
            project_root(session, self._host),
            dataclasses.replace(self._walked, name_results=True),
            held=self._held,
            offset=seen.size,
            agents=self._agents,
            file=seen.file,
        )
        self._subagents[path] = (session, tail)
        return capped

    def _note_unfollowed(self, session: Path, unread: Unread, found: Round) -> None:
        """Say that a session has transcripts of subagents that are not
        followed, and what of them (see Unread): what those subagents do
        is in no line."""
        said = (
            f"of {flat(session.stem)}, {unread.said()}: what those subagents"
            " do is not shown"
        )
        self._note_once(found, session, "subagents", said)

    def _follow_moved(self) -> None:
        """Go on with the transcripts followed that are no longer where
        they were, where Claude Code moved them: a session that enters a
        worktree of the project has its transcript and those of its
        subagents moved to a directory of the worktree's, and back as it
        leaves (see transcript_dirs). Each is found by the launcher's copy
        of it, which is the same one (see copy_path), and read on from
        where it was read to (see TranscriptTail.moved): what it held is
        not shown again. Looked for only when one is not there."""
        gone = [path for path in [*self.tails, *self._subagents] if not path.exists()]
        if not gone:
            return
        there = {
            copy_path(self._host, path): path
            for path in session_transcripts(self._host)
        }
        if not there:
            return
        moved: dict[Path, Path] = {}
        for path in gone:
            now = there.get(copy_path(self._host, path))
            if now is not None and now not in self.tails and now not in self._subagents:
                moved[path] = now
        if not moved:
            return
        tails: dict[Path, TranscriptTail] = {}
        for path, tail in self.tails.items():
            if path in moved:
                tail.moved(moved[path])
            tails[moved.get(path, path)] = tail
        subagents: dict[Path, Followed] = {}
        for path, (session, tail) in self._subagents.items():
            if path in moved:
                tail.moved(moved[path])
            subagents[moved.get(path, path)] = (moved.get(session, session), tail)
        self.tails, self._subagents = tails, subagents
        if self._only is not None:
            self._only = moved.get(self._only, self._only)

    def _carried[Known](
        self, seen: dict[Path, Known], there: Collection[Path]
    ) -> dict[Path, Known]:
        """What is known of the transcripts in seen, how long they were or
        those let go of, each where it is now: one Claude Code moved (see
        _follow_moved) is no new one, and is read on from where it was
        when it is written to."""
        gone = {copy_path(self._host, path): path for path in seen if path not in there}
        if not gone:
            return seen
        carried = dict(seen)
        for path in there:
            was = None if path in seen else gone.get(copy_path(self._host, path))
            if was is not None:
                carried[path] = carried.pop(was)
        return carried

    def _note_subagents(self, session: Path) -> None:
        """Note how long the transcripts of the subagents of a session
        are, one that is not followed yet."""
        for path in subagent_files(session):
            with contextlib.suppress(OSError):
                self._subagents_seen[path] = Seen.of(path.lstat())


def _seen_now(path: Path, stat: Callable[[Path], os.stat_result]) -> Seen:
    """How long a transcript is now and which file, by stat as the looks
    for transcripts have it: what was not there is UNSEEN."""
    try:
        return Seen.of(stat(path))
    except OSError:
        return UNSEEN


class Pace:
    """When the network is read next, by docker: at every look while
    something comes, then at waits twice as long after each read that
    found nothing, from QUIET_FIRST up to QUIET_MOST, and at every look
    again as soon as something comes, see stir. Or after a wait of its
    own, see hold."""

    def __init__(self) -> None:
        self._wait = 0.0
        # When it is read next, by the monotonic clock
        self._next = 0.0

    def due(self) -> bool:
        return time.monotonic() >= self._next

    def read(self, came: bool) -> None:
        """It was read, and something came of it or not."""
        wait = min(max(2 * self._wait, QUIET_FIRST), QUIET_MOST)
        self.hold(0.0 if came else wait)

    def hold(self, seconds: float) -> None:
        """Leave it unread for so many seconds, and from QUIET_MOST on
        after that while nothing comes."""
        self._wait = seconds
        self._next = time.monotonic() + seconds

    def stir(self) -> None:
        """Something came of what else is followed: it is read at the
        next look, and at every one while something comes."""
        self.hold(0.0)


class NetworkFollower:
    """Follows what the running sessions of a project do on the network
    and how they are doing: the capture of each, until a last look at the
    copy its launcher makes once it ended, what its watcher of the
    processes says or the record its launcher keeps of them from outside,
    each looked at a last time once the session is over, the egress
    proxy's log for those that are filtered, and what the
    launchers note of them. With container, only what the session in the
    container of that name does. Where a session starts in timeline, no
    call from before it runs in it. Without into_sidecars, not what is
    read out of a sidecar by docker exec (the captures and the proxy's
    log): docker is asked to list containers alone, see paced. The proxy's
    log is read as a file where the host says its volume is mounted, as
    in the dashboard, see Host.egress_log.

    What is read by docker is read as often as the pace says, see paced.
    Docker that fails is said once while it does, with its own words,
    and asked again at later reads: one source it fails for does not end
    the read of the others, nor the follow or the chat, see _asked."""

    def __init__(
        self,
        host: Host,
        verbose: bool,
        timeline: Timeline,
        container: str | None = None,
        into_sidecars: bool = True,
    ):
        self._host = host
        self._verbose = verbose
        self._timeline = timeline
        self._into_sidecars = into_sidecars
        # The one session whose network and doors are followed, by the
        # name of its container, when not all of the project's are
        self._container = container
        # What was said of the process behind each connection, not said
        # again of its later lines unless verbose
        self._holders = RepeatedHolders()
        self._captures: dict[Started, CaptureTail] = {}
        # Those whose session ended, until when the copy of each is waited
        # for, see _last_looks
        self._ending: dict[Started, float] = {}
        self._health: dict[Started, HealthTail] = {}
        # What the watcher of each session says aloud
        self._watchers: dict[Started, WatcherTail] = {}
        # The records the launchers write of the sessions they record from
        # outside, by their path and start time, see host_health.py
        self._records: dict[Started, RecordTail] = {}
        # Of either, those whose session ended, until the last look at
        # each, see _last_process_looks
        self._over: list[ProcessTail] = []
        # The requests the egress filter refused since it was last
        # asked, see traffic
        self._denied = 0
        # What says the destinations new to the project of each filtered
        # session followed without a capture, by its container: see
        # _say_new
        self._uncaptured: dict[str, NewPlaces] = {}
        self._proxy = ProxyTail(host.egress_log)
        # Of the project's filtered sessions that are running, with the
        # name of the container each is of
        self._addresses: dict[str, str] = {}
        # When the network is read next, and how many reads there were,
        # see paced
        self._pace = Pace()
        self._reads = 0
        # Why docker failed at this read, empty when it did not, whether
        # a command of it did not end in its time, and whether that it
        # fails was said, see _say_failed
        self._failing = ""
        self._unanswered = False
        self._said_failed = False
        # The containers of the project's sessions that run by the
        # record of starts, of those followed: as of the last look, and
        # those whose start was noted since, see _several
        self._started: set[str] = set()
        # What the launchers note of the sessions, shown from now: how
        # the sandbox of one was started, the uses of the SSH agent and
        # the Docker socket, and what a chat found changed in what Claude
        # Code says
        self._noted = NewlyNoted(host, container)
        # What of it was taken ahead of a read of the network, until
        # poll_notes gives it, see _take_notes
        self._taken: list[Event] = []
        # What the connections of the captures are numbered by, all of
        # them by one count: a number is used once in what is shown, see
        # links.py
        self._numbers = itertools.count(1)

    def ours(self, session: str) -> bool:
        """Whether what a session does on the network and with the
        doors is followed, by the name of its container."""
        return self._container in (None, session)

    def paced(self, found: Round, first: bool, stirred: bool) -> None:
        """Read what is followed of the network when its pace says (see
        Pace), with a look for the sessions that started or ended every
        LOOK_EVERY reads, and at each while docker fails, for it to be
        known when it no longer does. With stirred, something came of
        what else is followed, which has it read now, unless a docker
        command of the read before did not end in its time: each would
        wait as long again. What is read without docker, of the watchers
        and of the records of sessions, is read at every look, and has
        the network read at the next once something comes of it."""
        self._take_notes()
        if not self._into_sidecars:
            self._paced_listing(found)
            return
        if stirred and not self._unanswered:
            self._pace.stir()
        before = len(found.events)
        if not self._pace.due():
            self.poll(found, read=False)
            if len(found.events) > before and not self._unanswered:
                self._pace.stir()
            return
        looked = self._reads % LOOK_EVERY == 0 or self._said_failed
        self._reads += 1
        self._failing, self._unanswered = "", False
        with patient(FOLLOW_SECONDS):
            if looked:
                self.look(found, first)
            took = self.poll(found)
        self._say_failed(found, looked)
        if self._unanswered:
            self._pace.hold(UNANSWERED_WAIT)
        else:
            self._pace.read(took or len(found.events) > before)

    def _paced_listing(self, found: Round) -> None:
        """paced without into_sidecars: what is read without docker at
        every look, the proxy's log where it is mounted among it, and
        every LOOK_EVERY of them (at each while docker fails) which
        sessions are watched, and which are filtered, by what docker
        lists."""
        looked = self._reads % LOOK_EVERY == 0 or self._said_failed
        self._reads += 1
        if looked:
            self._failing, self._unanswered = "", False
            self._started = self._running_by_starts()
            with patient(FOLLOW_SECONDS):
                if self._proxy.mounted:
                    self._addresses = self._filtered_addresses()
                self._follow_health(self._health_sources(), found)
            self._say_failed(found, looked)
        self.poll(found, read=False)

    def _asked[Given](self, ask: Callable[[], Given], otherwise: Given) -> Given:
        """What a docker command of a read of the network gives, otherwise
        when docker could not be started (see unstartable of docker.py):
        not found, not to be run, or a process it could not be given. And
        otherwise without asking, once a command of the read did not end
        in its time, the daemon hanging: each would wait as long again.
        Either is noted to be said, see _say_failed, and one source of
        what is followed that fails does not end the read of the others."""
        if self._unanswered:
            return otherwise
        began = time.monotonic()
        try:
            return ask()
        except Fatal as problem:
            self._failed(flat(str(problem))[:SAID_MOST])
            return otherwise
        finally:
            if time.monotonic() - began >= FOLLOW_SECONDS:
                self._unanswered = True
                self._failed(
                    f"docker did not answer within {FOLLOW_SECONDS:.0f} seconds"
                )

    def _failed(self, why: str) -> None:
        """Note why docker failed at this read, the first reason of it."""
        self._failing = self._failing or why

    def _listed[Listed](self, ask: Callable[[], Listed | None]) -> Listed | None:
        """What a docker ps of a look lists, none when docker did not say,
        which is no list of nothing running: noted as failed."""
        listed = self._asked(ask, None)
        if listed is None:
            self._failed("docker ps failed")
        return listed

    def _running(self) -> set[str] | None:
        """The names of the containers running now, none when docker did
        not say, see _listed."""
        said = self._listed(lambda: docker_answer("ps", "--format={{.Names}}"))
        return None if said is None else set(said.split())

    def _say_failed(self, found: Round, looked: bool) -> None:
        """Say that docker failed at this read, and why, once while it
        does: it is asked again at later reads. And once a look had all it
        asked answered again: what the captures and the proxy's log hold
        is read on from where it was read to, of a session that ended
        meanwhile from the copy its launcher made."""
        if self._failing:
            if not self._said_failed:
                self._said_failed = True
                said = (
                    f"{NOT_ALL_FOLLOWED} while docker fails ({self._failing}),"
                    " it is asked again later"
                )
                found.notes.append(labelled("network", said))
        elif looked and self._said_failed:
            self._said_failed = False
            again = "all followed again, from where it was: docker answers"
            found.notes.append(labelled("network", again))

    def look(self, found: Round, first: bool) -> None:
        """Start to follow the captures and the watchers of the project's
        sessions that started, let go of those that ended, and note the
        addresses of its filtered sessions that run. At the first look,
        say so when none is recorded. What docker did not say of is kept
        as it was, see _asked."""
        project_dir = self._host.project_dir
        listed = self._listed(lambda: CaptureSidecar.running(project_dir))
        self._started = self._running_by_starts()
        self._addresses = self._filtered_addresses()
        watched = self._health_sources()
        running = self._follow_captures(listed, found)
        self._follow_health(watched, found)
        if first and not self._failing and not running and not self._addresses:
            found.notes.append(
                labelled(
                    "network",
                    "no session of this project is recorded now"
                    " (none runs, CLAUDE_AIRLOCK_NET_LOG=0, or not sandboxed)",
                )
            )

    def _follow_captures(
        self, listed: list[Started] | None, found: Round
    ) -> list[Started]:
        """Start to follow the captures of the project's sessions that
        are listed to run, and let go of those that ended (see
        _last_looks). Which are running. With listed none, Docker did
        not say: what is followed is kept as it is, it is not taken to
        have ended, to be read again from its start."""
        running = (
            [key for key in self._captures if key not in self._ending]
            if listed is None
            else [key for key in listed if self.ours(CaptureSidecar.session_of(key[0]))]
        )
        for sidecar, started in running:
            if (sidecar, started) not in self._captures:
                # What the project was noted to reach before, for what is
                # new to be said: as it is now, a session notes its own
                # when it ends
                known = known_destinations(self._host)
                tail = CaptureTail(sidecar, self._verbose, known, numbers=self._numbers)
                # Its own start alone, one noted since its capture was
                # started, which a launch starts first. After a launcher
                # was killed the session before is the one of the name
                # that runs, by the record, until this one's start is
                # noted: this capture is none of that one's
                stay = running_stay(self._host, tail.session)
                if stay is not None and stay.start >= stamped(started):
                    _as_started(tail, stay.filtered, stay.model_hosts)
                self._captures[(sidecar, started)] = tail
                # No call from before it was started runs in it
                self._timeline.began(tail.session, started)
                name = clean(tail.session)
                found.notes.append(
                    labelled("network", f"following the capture of {name}")
                )
        now = time.monotonic()
        for key in running:
            self._ending.pop(key, None)
        for key in set(self._captures) - set(running) - set(self._ending):
            # Its launcher copies it out as the session ends, and notes
            # the copy once it is made
            self._ending[key] = now + LAST_LOOK_WAIT
        self._last_looks(found, now)
        return running

    def _follow_health(
        self, watched: dict[Started, tuple[str, HealthSource]], found: Round
    ) -> None:
        """Start to follow how each of the sessions watched is doing, and
        let go of those no longer watched, with what was said of each up
        to its end (see _last_process_looks): without a word on the
        following of it, unless what said so is gone and the session is
        not, as far as docker says."""
        several = self._several()
        self._last_process_looks(several, found)
        gone = [self._health.pop(key) for key in set(self._health) - set(watched)]
        left = (self._running() if gone else None) or set()
        for health in gone:
            events = health.last_look()
            name_container(events, health.session, several)
            found.events += [(None, event) for event in events]
            if health.session in left:
                found.notes.append(
                    labelled(
                        "processes",
                        f"the record of {clean(health.session)} is INCOMPLETE,"
                        " its watcher ended before the session did",
                    )
                )
        for key, (session, source) in watched.items():
            if key not in self._health:
                self._health[key] = HealthTail(session, source)

    def _last_process_looks(self, several: bool, found: Round) -> None:
        """Let go of what is read of the processes of the sessions that
        ended (see _health_sources), each with a last look for what was
        said after it was last read: the record a launcher wrote from
        outside as it is kept, all of it, and what a watcher said aloud
        where its launcher has not let go of the file yet (see
        ProcessTail.last_look)."""
        for tail in self._over:
            events = tail.last_look()
            name_container(events, tail.session, several)
            found.events += [(None, event) for event in events]
        self._over.clear()

    def _last_looks(self, found: Round, now: float) -> None:
        """Let go of the captures whose session ended, each once the copy
        its launcher made of it is noted, with a last look at that copy
        for what the sidecar no longer gave (see CaptureTail.last_look).
        Or once it is noted LOST, the copy could not be made and none is
        to come, or once the copy was waited for LAST_LOOK_WAIT. A lost
        one is known by its session and the second it started, which its
        copy would be named by."""
        if not self._ending:
            return
        noted = read_traced_sessions(self._host)
        copies = {session.capture: session for session in noted if session.capture}
        lost = {
            (session.name, int(session.start))
            for session in noted
            if session.capture_lost
        }
        for key, until in list(self._ending.items()):
            sidecar, started = key
            copy = f"{sidecar}-{int(started)}.{CaptureSidecar.EXTENSION}"
            gone = (CaptureSidecar.session_of(sidecar), int(started)) in lost
            if copy not in copies and not gone and now < until:
                continue
            del self._ending[key]
            tail = self._captures.pop(key)
            if copy in copies:
                events = tail.last_look(Path(self._host.state.captures_dir, copy))
                name_container(events, tail.session, self._several())
                found.events += [(None, event) for event in events]
            name = clean(tail.session)
            said = CAPTURE_LOST if gone else "ended"
            found.notes.append(labelled("network", f"the capture of {name} {said}"))
            if copy in copies:
                self._note_incomplete(tail, copies[copy], found)

    @staticmethod
    def _note_incomplete(tail: CaptureTail, noted: TracedSession, found: Round) -> None:
        """Say what the copy of a capture whose session ended has found
        missing, at the last look at it: the span its parts of what
        starts and ends a connection did not keep (see Capture.gap), and
        that its sidecar ended before the session did, as its line of
        the record says."""
        name = f"the capture of {clean(tail.session)}"
        said = sidecar_ended(name, noted)
        if tail.capture.gap:
            since, until = map(datetime.fromtimestamp, tail.capture.gap)
            said.append(GAP.format(name, since, until))
        found.notes += [labelled("network", line) for line in said]

    def _health_sources(self) -> dict[Started, tuple[str, HealthSource]]:
        """The source of health readings for each running session of the
        project: its watcher sidecar, or the record its launcher writes
        when there is no watcher (see host_health.py). Each key is the
        watcher's name or the record's path, with the start time. Each
        value is the session's name and what reads it.
        Those that are gone are kept aside for a last look, see
        _last_process_looks."""
        sources: dict[Started, tuple[str, HealthSource]] = {}
        project_dir = self._host.project_dir
        listed = self._listed(lambda: Watcher.running(project_dir))
        # As for the captures, see _follow_captures
        running = (
            set(self._watchers)
            if listed is None
            else {
                (watcher, started)
                for watcher, started in listed
                if self.ours(Watcher.session_of(watcher))
            }
        )
        for gone in set(self._watchers) - running:
            self._over.append(self._watchers.pop(gone))
        for key in running:
            if key not in self._watchers:
                aloud = aloud_path(self._host, key[0])
                self._watchers[key] = WatcherTail(key[0], aloud)
            tail = self._watchers[key]
            sources[key] = (tail.session, tail)
        written = running_health(self._host)
        kept = {(record, started) for record, _, started in written}
        for gone in set(self._records) - kept:
            self._over.append(self._records.pop(gone))
        for record, session, started in written:
            read = self._records.setdefault(
                (record, started), RecordTail(record, session)
            )
            sources[(record, started)] = (session, read)
        return {key: asked for key, asked in sources.items() if self.ours(asked[0])}

    def _filtered_addresses(self) -> dict[str, str]:
        """The addresses of the project's filtered sessions that are
        running, the proxy's log tells its requests apart by them, each
        with the name of its session's container. As they were when
        docker did not say which run."""
        now = time.time()
        recorded = [
            session for session in recorded_sessions(self._host, now, now) if session.ip
        ]
        if not recorded:
            return {}
        # A filtered session has the address of its sidecar when it is
        # captured, either way it runs while a container of its name does
        running = self._running()
        if running is None:
            return self._addresses
        filtered = [
            session
            for session in recorded
            if session.name in running and self.ours(session.name)
        ]
        for session in filtered:
            # As of a captured one: no call from before it runs in it
            self._timeline.began(session.name, session.start)
        return {session.ip: session.name for session in filtered}

    def _running_by_starts(self) -> set[str]:
        """The containers of the project's sessions the record of starts
        has running now, of those followed."""
        running = stays_between(self._host, time.time(), math.inf)
        return {
            stay.container
            for stay in running
            if stay.over is None and self.ours(stay.container)
        }

    def _several(self) -> bool:
        """Whether more than one of the project's sessions is followed,
        so that each line has to say which it is of, what is read of the
        network and what the launchers noted alike: those followed on
        the network, and those the record of starts has running (see
        _started). By the starts too, as a trace goes (see
        Recorded.several): a session of which nothing is recorded uses
        the doors all the same."""
        names = {capture.session for capture in self._captures.values()}
        names.update(health.session for health in self._health.values())
        names.update(self._addresses.values())
        return len(names | self._started) > 1

    def poll(self, found: Round, read: bool = True) -> bool:
        """What the sessions followed did on the network since the last
        look, and how they are doing. Without read, only what is read
        without docker: what the watchers said, the launchers wrote of
        the sessions they record from outside, and the proxy logged where
        its log is mounted. Whether a capture took in anything, which may
        be shown at a later look only (see SETTLE of tails.py)."""
        several = self._several()
        # What the watchers said first: which process made a connection
        # is said with the connection
        records = self._poll_processes(several, found)
        took = read and self._poll_captures(records, several, found)
        if (read or self._proxy.mounted) and self._addresses:
            addresses = self._addresses
            requests: list[Event] = self._asked(
                lambda: self._proxy.poll(addresses, several), []
            )
            self._denied += sum(bool(event.fields["denied"]) for event in requests)
            self._say_new(requests)
            found.events += [(None, event) for event in requests]
        self._poll_health(several, found)
        return took

    def _say_new(self, requests: list[Event]) -> None:
        """Say which of the hosts the egress proxy let the sessions
        through to are new to the project, see NewPlaces: by that of a
        session's capture where one is followed, for what its capture
        and the proxy's log both tell of to be said once. Of a session
        followed without one, by one of its own, made as the proxy first
        logs a request of it and kept while its address is."""
        running = set(self._addresses.values())
        self._uncaptured = {
            session: new
            for session, new in self._uncaptured.items()
            if session in running
        }
        captured = {tail.session: tail.new for tail in self._captures.values()}
        for event in requests:
            session = str(event.fields["container"])
            new = captured.get(session) or self._uncaptured.get(session)
            if new is None:
                new = self._uncaptured[session] = NewPlaces(
                    known_destinations(self._host)
                )
            new.say([event], filtered=True)

    def _poll_processes(self, several: bool, found: Round) -> dict[str, ProcessRecord]:
        """What was said of the processes of the sessions since the last
        look, by their watchers and in the records of those recorded from
        outside, and what each was said to run so far, by its session.
        With what a watcher says no more of from now on, once it said as
        much of it as it says aloud, see NoMore of net_events.py."""
        records: dict[str, ProcessRecord] = {}
        tails: list[ProcessTail] = [*self._watchers.values(), *self._records.values()]
        for tail in tails:
            events = tail.poll()
            records[tail.session] = tail.record
            name_container(events, tail.session, several)
            found.events += [(None, event) for event in events]
            found.notes += [
                labelled("processes", no_more.told(tail.session))
                for no_more in tail.newly_hushed()
            ]
        return records

    def _poll_captures(
        self, records: dict[str, ProcessRecord], several: bool, found: Round
    ) -> bool:
        """What the captures of the running sessions took since the last
        look, each connection with the process its record says made it,
        and that one is INCOMPLETE or STOPPED, once it is found so.
        Whether any took in anything."""
        took = False
        for key, capture in self._captures.items():
            if key in self._ending:
                # Stopped, its copy is waited for
                continue
            events: list[Event] = self._asked(capture.poll, [])
            took = took or capture.taken > 0
            brief = not self._verbose
            if capture.session in records:
                name_processes(events, records[capture.session], brief=brief)
            if brief:
                self._holders.drop(capture.session, events)
            name_container(events, capture.session, several)
            found.events += [(None, event) for event in events]
            dead = self._asked(capture.newly_died, "")
            if dead:
                found.notes.append(
                    labelled(
                        "network",
                        f"the capture of {clean(capture.session)} is INCOMPLETE,"
                        f" a recorder ended before the session did: {flat(dead)}",
                    )
                )
            if capture.newly_cut_short():
                found.notes.append(labelled("network", _cut_short(capture)))
        return took

    def _poll_health(self, several: bool, found: Round) -> None:
        """How the sessions are doing, as far as was said since the last
        look, and that the record of one is INCOMPLETE, once nothing was
        said of it for too long (see HealthTail.newly_silent)."""
        for health in self._health.values():
            events = health.poll()
            name_container(events, health.session, several)
            found.events += [(None, event) for event in events]
            silent = health.newly_silent()
            if silent is not None:
                found.notes.append(
                    labelled(
                        "processes",
                        f"the record of {clean(health.session)} is INCOMPLETE,"
                        f" its watcher said nothing for {silent:.0f}s",
                    )
                )

    def _take_notes(self) -> None:
        """Take what the launchers of the project's sessions noted since
        the last time, kept for poll_notes to give, and tell each capture
        how its session was started, see _as_started. Ahead of each read
        of the network: a start is noted before anything of its session
        is in the capture, so is told before that is shown."""
        noted = self._noted.poll()
        captures = {tail.session: tail for tail in self._captures.values()}
        for event in noted:
            if event.kind is not Kind.STARTED:
                continue
            container = str(event.fields.get("container"))
            self._started.add(container)
            tail = captures.get(container)
            if tail:
                start = Start.from_note(event.fields)
                _as_started(tail, start.net_filter, start.model_hosts)
        self._taken += noted

    def poll_notes(self, found: Round) -> None:
        """What the launchers of the project's sessions noted since the
        last time: the starts, the uses of the doors, the changes chats
        found and the requests to the model, each of those with where
        the capture of its session saw it go. Each says on its line
        which session it is of where several are followed, as what is
        read of the network does, see _several."""
        self._take_notes()
        noted, self._taken = self._taken, []
        captures = {tail.session: tail for tail in self._captures.values()}
        for event in noted:
            tail = captures.get(str(event.fields.get("container")))
            if event.kind is Kind.REQUEST and tail:
                tail.wire.place(event, tail.seen)
        name_on_their_lines(noted, self._several())
        found.events += [(None, event) for event in noted]

    def traffic(self) -> Traffic:
        """What the followed sessions did on the network since this was
        last asked, as far as their captures and the egress proxy's log
        were read by now."""
        summed = Traffic(denied=self._denied)
        self._denied = 0
        for capture in self._captures.values():
            summed += capture.traffic()
        return summed


def _as_started(tail: CaptureTail, filtered: bool, model_hosts: Iterable[str]) -> None:
    """Tell the capture of a session how the session was started, as its
    start noted (see CaptureTail.started): whether behind the egress
    filter, and where its model's API is besides Anthropic's own, by the
    hosts of its base URLs (see Recorded.places). The start is noted
    after the capture is started and before anything of the session's is
    in it: told as the capture begins to be followed where it is noted by
    then, else from the note as it comes, ahead of the next read of the
    capture."""
    tail.started(filtered, ModelPlaces(frozenset(model_hosts)))


def _cut_short(tail: CaptureTail) -> str:
    """What is said of the capture of a running session once a part of it
    stopped at its packet limit. What comes later of that part is missing,
    but of what starts and ends a connection: its latest is kept in the
    sidecar, and read once the session ended."""
    cut = parts_cut_short(tail.capture)
    said = (
        f"the capture of {clean(tail.session)} STOPPED at its packet limit"
        f" ({', '.join(cut)}), what comes later of that is missing"
    )
    if FIRST_PART in cut:
        said += (
            ": of what starts and ends a connection the latest is kept, and"
            " shown once the session ended"
        )
    return said


class Follower:
    """Follows the sessions of a project, or just the one of a transcript
    when only names it, and gives of what they do the events chosen: of
    their transcripts (see TranscriptFollower) and of the network (see
    NetworkFollower), together in the order they happened. With
    container, of the network and the doors only what the session in the
    container of that name does, as a chat wants of its own. With steps,
    what each step of the model used is told without verbose too. Without
    lines, the events are for their values alone, see WalkOptions.
    Without into_sidecars, docker is asked to list containers alone, see
    NetworkFollower."""

    def __init__(
        self,
        host: Host,
        verbose: bool,
        only: Path | None = None,
        chosen: Filter = EVERYTHING,
        container: str | None = None,
        steps: bool = False,
        lines: bool = True,
        into_sidecars: bool = True,
    ):
        self._chosen = chosen
        # The calls running, of the transcripts, and when each session
        # began, of the network
        self._timeline = Timeline()
        self._rounds = 0
        # Whether the launchers noted something at the last look
        self._noted = False
        # How the transcripts are walked. With events left out a result
        # may come without its call, so it names it. The files of secrets
        # are made once for every transcript followed, those of the
        # project alone: which directories a session has next to it is
        # not known when its transcript is first read. And so is what
        # comparing the sides of their Edits may take, all of them
        # together, renewed every while, see Renewed.
        walked = WalkOptions(
            verbose,
            live=True,
            name_results=bool(chosen),
            steps=steps,
            lines=lines,
            secrets=traced_secrets(host),
            budget=Renewed(),
        )
        # What is followed, in two parts that each are read on their own
        self.transcripts = TranscriptFollower(host, walked, only)
        self.network = NetworkFollower(
            host, verbose, self._timeline, container, into_sidecars
        )

    def title(self, path: Path) -> str:
        return self.transcripts.title(path)

    @property
    def agents(self) -> dict[str, str]:
        """What the events of each subagent are tied by, by its id, see
        TranscriptFollower.agents."""
        return self.transcripts.agents

    @property
    def agent_transcripts(self) -> dict[str, Path]:
        """The transcript of each subagent, by what its events are tied
        by, see TranscriptFollower.agent_transcripts."""
        return self.transcripts.agent_transcripts

    def follow_only(self, path: Path) -> None:
        """Follow the session of another transcript from here on, and no
        longer the one before, see TranscriptFollower.follow_only."""
        if self.transcripts.follow_only(path):
            # The calls of the one before are not running in this one
            self._timeline.let_go()

    def poll(self) -> Round:
        """What was done since the last look, of the transcripts first:
        what they gave at this look, and what the launchers noted at the
        one before, has the network read now, see NetworkFollower.paced."""
        found = Round()
        first = self._rounds == 0
        if self._rounds % LOOK_EVERY == 0:
            self.transcripts.look(found, first)
        self.transcripts.poll(found, first)
        self.network.paced(found, first, bool(found.events) or self._noted)
        before = len(found.events)
        self.network.poll_notes(found)
        self._noted = len(found.events) > before
        found.events = ordered(
            found.events, lambda shown: shown[1], self._timeline, self._chosen
        )
        if first:
            self._keep_latest(found)
        self._rounds += 1
        return found

    def traffic(self) -> Traffic:
        """What the followed sessions did on the network since this was
        last asked, see NetworkFollower.traffic."""
        return self.network.traffic()

    def _keep_latest(self, found: Round) -> None:
        """Of what happened before the following began, the last few, and
        a note of what that leaves out: the events before them, and what
        a transcript holds before the end that was looked at for them.
        The note says when they happened, for it is read away from them
        too, in the notes of a dashboard."""
        earlier = len(found.events) - HISTORY
        unread = f"what the transcript holds before {LAST_OF_HISTORY}"
        if earlier > 0:
            del found.events[:earlier]
            events, are = (
                ("1 event", "is") if earlier == 1 else (f"{earlier} events", "are")
            )
            said = (
                f"{events} from before following began {are} not shown,"
                f" only the last {HISTORY}"
            )
            if self.transcripts.cut:
                said += f", nor {unread}"
        elif self.transcripts.cut:
            said = f"{unread} is not shown"
        else:
            return
        found.notes.append(f"{said}, see claude-airlock --trace")


class Output:
    """Writes what is found, as the lines of --trace or as JSON Lines."""

    def __init__(self, follower: Follower, layout: Layout | None):
        self._follower = follower
        # None for JSON Lines
        self._layout = layout
        # The transcript of the event written last
        self._session: Path | None = None
        self._chosen = EVERYTHING

    def start(self, project_dir: str, chosen: Filter) -> None:
        """Say what is followed and what of it is shown, which a stream
        that is filtered must say: in JSON Lines in the record it starts
        with, as a trace does (see render_json). Not with --only unless
        it names the record, see wants_record: a stream that does not
        start with one was narrowed by it."""
        self._chosen = chosen
        about = labelled("following", f"{flat(project_dir)}, until interrupted")
        header = [about, *chosen.header()]
        self._say([*header, self._layout.columns] if self._layout else header)

    def write(self, found: Round) -> None:
        self._say(found.notes)
        lines: list[str] = []
        # The events since the last line about their session
        together: list[Event] = []
        for path, event in found.events:
            # By its id: a transcript Claude Code moved is the session's
            if path and (self._session is None or path.stem != self._session.stem):
                # Those of the session before, while it is still the one
                lines += self._shown(together)
                together = []
                self._session = path
                about = labelled(
                    "session", f"{flat(path.stem)}  {self._follower.title(path)}"
                )
                lines += self._layout.header([about]) if self._layout else []
            together.append(event)
        self._put(lines + self._shown(together))

    def _shown(self, events: list[Event]) -> list[str]:
        if self._layout:
            return [*self._layout.events(events)]
        # An event of the network is put with the session that wrote
        # last, as good a guess as the trace makes
        session = self._session.stem if self._session else ""
        return [event_json(session, event) for event in events]

    def _say(self, notes: list[str]) -> None:
        """Lines about the following itself and about the records it
        reads, in JSON Lines as an event of their own: among them is
        what says that a record is LATE, INCOMPLETE or STOPPED."""
        if self._layout:
            self._put(self._layout.header(notes))
        elif notes and wants_record(self._chosen):
            session = self._session.stem if self._session else ""
            self._put([event_json(session, record_event(time.time(), notes))])

    @staticmethod
    def _put(lines: Sequence[str]) -> None:
        if lines:
            sys.stdout.write("\n".join(lines) + "\n")
            sys.stdout.flush()


def follow(host: Host, args: list[str]) -> int:
    """Show what the sessions of this project do, as they do it and until
    interrupted. With the start of a session id only that session, with
    --json as JSON Lines, with --only and --failed the events they
    choose."""
    options, name, chosen, _ = trace_options(args, ("--follow", "--verbose", "--json"))
    if name in (LIST, ALL, STATS):
        raise Fatal(USAGE)
    as_json = "--json" in options
    only = _named(session_files(host), name) if name else None
    verbose = as_json or "--verbose" in options
    follower = Follower(host, verbose, only, chosen, lines=not as_json)
    layout = Layout.for_output(os.environ, cut=not verbose)
    output = Output(follower, None if as_json else layout)
    try:
        output.start(host.project_dir, chosen)
        while True:
            output.write(follower.poll())
            time.sleep(INTERVAL)
    except KeyboardInterrupt:
        # How following ends, or with the reader leaving, see cli.py
        return 0


def _named(files: list[Path], name: str) -> Path:
    """The one transcript whose session id starts with name, see
    picked_session, the latest of those of one session in two of the
    project's directories at once. A name that is the whole id of one
    and the start of another is refused saying which, as --trace says,
    see name_clash."""
    found = sessions_named(files, name)
    if found and all(path.stem == found[0].stem for path in found):
        return found[0]
    clash = name_clash(found, name)
    if clash:
        raise Fatal(clash)
    return picked_session(files, name)
