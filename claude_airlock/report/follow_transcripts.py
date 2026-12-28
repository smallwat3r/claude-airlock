"""The transcripts of the sessions of a project as they are written, for
--trace --follow (see follow.py): every one that is written to, so a
session started, resumed or cleared while following is picked up, and
those of the subagents of each. One that is quiet for some minutes is let
go of until it grows again, for a follow of days to read what runs. Each
is read by a tail, see TranscriptTail of tails.py."""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import itertools
import os
import time
from collections.abc import Callable, Collection, Sized
from dataclasses import dataclass
from pathlib import Path

from ..events import flat, labelled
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
from ..recording.transcripts.copies import copy_path, copy_rank
from ..settings import Host
from .rounds import NOT_ALL_FOLLOWED, Round
from .tails import (
    LAST_OF_HISTORY,
    MOST_HELD,
    MOST_POLLED,
    UNSEEN,
    Seen,
    TranscriptTail,
)
from .transcripts.transcript import WalkOptions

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
