"""The launcher's own copy of a session's transcript, and what --trace
makes of the two.

The transcript is written from inside the sandbox, a session could rewrite
its own and take out what it did. So while a session runs, the launcher
copies what the project's transcripts gain to its state directory, which is
not mounted into any session, a moment after it is written. Those of the
subagents too, what a subagent ran is in a transcript of its own. --trace reads
the transcript, and says what the copy has that the transcript no longer
does, and what the transcript has where it was copied that the copy never
did. The copies of a transcript are kept as long as it is there, and when
the launcher copied it, by its own clock, is what --trace looks through
its records for.

A copy is the transcript's bytes from its first one on, so how long the
copy is says where to go on, whichever launcher does: a transcript is
copied by every session of its project that runs while it is written. One
that got shorter than its copy was rewritten, the copy is then put aside
and a new one started. Past MOST_PUT_ASIDE of those, what a copy held is
added to the last one put aside, as long as that has room, and the new
copy starts all the same: what is written after any number of rewrites is
still copied, and what could not be kept is counted (see Beyond).

Which transcripts a session writes to is not taken from when they say
they were written, that is the session's to set: one whose length has
changed is copied too, and one whose copy is not as long as it is. Nor is
a time ahead of the launcher's clock taken for a write at all, see
MOST_AHEAD.

A session can make any number of transcripts, each as long as it likes.
So a launcher adds no more to its copies in one session than
MOST_A_SESSION, to all of them together, and what it adds it adds a turn
at a time, to the transcripts in the order they were first written to
(see Copier). A copy that stopped short for it is noted to have, and
--trace says so of its transcript. Nor does it follow more transcripts
than MOST_FOLLOWED, nor look at more of the others than MOST_CHECKED at a
time, nor list them all at every look when that takes long (see
LISTING_SHARE): a session that makes many does not have the looks come
far apart. One written to once as many are followed as can be is still
looked at in its turn, and said when the session is over.

A session owns its transcripts as the launcher does. It can close one, or
its directory, to the launcher, or move the directory and leave a link,
and go on writing where the launcher does not see: what it does then,
and takes back before it lets the launcher see again, is in no copy. A
transcript followed that a look cannot see (see Unopened of files.py) is
noted next to its copy as not seen from when to when (see Unseen), which
--trace says, and the launcher says so when the session is over. Where it
can, it gives the read right back first, never through a link. A
transcript moved to a directory of a worktree of the project, as Claude
Code does for a session in one, is followed there against the same copy,
see copy_path. So is that of a session moved to another working
directory (/cd), which Claude Code moves to the directory of projects
named after that one: found there by which file it is, see Copier._seek,
and said when the session is over.

What this does not give: a line a session takes back within the moment
before it is copied, what is written once a launcher has no room left or
follows as many transcripts as it can, and anything of a session run
without the launcher."""

from __future__ import annotations

import array
import bisect
import contextlib
import dataclasses
import glob
import itertools
import json
import os
import re
import stat
import threading
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from ..background import in_background
from ..events import flat
from ..files import (
    LINE_LIMIT,
    READ_FILE,
    Unopened,
    add_from,
    digested_lines,
    json_object,
    line_read,
    open_locked,
    open_plain,
    plain_below,
    plain_or_why,
    private_dir,
    unopened,
    write_whole,
)
from ..notice import warn
from ..projects import (
    MOST_SUBAGENT_DEPTH,
    MOST_WORKTREES,
    SUBAGENT_PREFIX,
    SUBAGENTS_DIR,
    TRANSCRIPT_SUFFIX,
    Listed,
    directory_names,
    listed_transcripts,
    moved_session,
    own_dir_name,
    own_transcript_dirs,
    projects_dir,
    same_file,
    subagent_files,
    subagent_session,
    transcript_files,
    worktree_of,
)
from ..sandbox.history import prompt_history
from ..settings import Host
from .records import moment

# Seconds between two looks at the transcripts
LOOK_EVERY = 0.5
# A transcript whose file says it was written further ahead of the
# launcher's clock than this is not taken to have been written then, nor
# at all, see written_to: the sandbox has the host's clock, a time ahead
# is one the session set, and one set years ahead would have it pass for
# written to in every session after
MOST_AHEAD = 10.0
# Read and written at a time
CHUNK = 1 << 20
# A copy stops at this size, and a transcript is put aside at most this
# many times, the last of those no larger than a copy either: what a
# session can make the launcher keep is bounded
MOST_COPIED = 512 * 1024 * 1024
MOST_PUT_ASIDE = 5
# Nor does one launcher add more than this to its copies in one session,
# to all of them together: a session can make any number of transcripts,
# each a hole that takes no room on its disk and all of its length on the
# launcher's. Far more than the transcripts of a session come to, those
# of its subagents with them.
MOST_A_SESSION = 2 * 1024 * 1024 * 1024
# The copies of the transcripts written in one session, with those put
# aside, are said when it is over where they take more than this on the
# disk, which is the session's to make: more than a hundred times what
# the largest session here wrote, and of each the copies stay as long as
# its transcript is there, see let_go_of_old_copies
LARGE_COPIES = 256 * 1024 * 1024
# And no more than this to one copy before the others have their turn: a
# transcript that gained a lot at once, or was made to, does not keep the
# next one waiting for all of it
MOST_A_TURN = 16 * 1024 * 1024
# No more transcripts than this are followed in one session, and no more
# of those that are not followed are looked at in one look, the new ones
# first, then the others in their turn: each takes a look at its length,
# and a session can make any number of them, which would have the looks
# come as far apart as it likes and its own transcript copied as late.
# Far more than a session and its subagents write to.
MOST_FOLLOWED = 2000
MOST_CHECKED = 2000
# Nor are they all listed again at every look, for those written to
# since, when that takes long: no sooner than this many times as long as
# the last listing took, so that those that are followed have their turns
# as often as they would. How long a listing takes is the session's to
# make, with the transcripts it makes or left from before: one written to
# meanwhile is found that much later. And no more once as many are
# followed as can be, nothing more is taken in then.
LISTING_SHARE = 10
# A transcript of more lines than this, of those that are not blank, is
# not compared with its copies: each has its place held, to be compared
# in order. And of the lines found gone or put in no more is held than
# this, all of them together, as the entries they are once read (see
# held_size): both are a session's to make large
MOST_COMPARED = 1_000_000
MOST_GONE_HELD = 256 * 1024 * 1024
ASIDE_SUFFIX = ".was"
# Of the file next to a copy that says its transcript was found gone, by
# its own time, see let_go_of_old_copies
GONE_SUFFIX = ".gone"
# Of the file that says what the copies of a transcript do not hold, next
# to its copy, see Beyond. No more of it is read than this, which the
# times a transcript was not seen it keeps are well within
BEYOND_SUFFIX = ".beyond"
BEYOND_BYTES = 4096
# Of the times a transcript was not seen (see Unseen), as many as are
# noted, those past them are counted: a session can close it and give it
# back at every look
MOST_UNSEEN_NOTED = 20
# Of the transcripts of sessions a launcher saw written while its session
# ran, as many as it names to the record of starts, see first_written
MOST_WRITTEN_NAMED = 10
# Of the directories of transcripts that could not be listed, as many as
# are named when the session is over
MOST_UNLISTED_SHOWN = 5
# Of the transcripts of sessions gone from where they were followed, as
# many as are looked for at once in the other directories of projects,
# and in no more of those than this, those made while the session ran
# first: each is a look at a file in each, and a session can make any
# number of either, see Copier._seek
MOST_SOUGHT = 16
MOST_SEARCHED = 2000
# Of the file that says when a launcher first added to the copies of a
# transcript, by its own clock, next to its copy, see copied_between. No
# more of it is read than this
FIRST_SUFFIX = ".first"
FIRST_BYTES = 64
# Of the directory the copies of a session's subagents are kept in
SUBAGENTS_SUFFIX = ".subagents"
# The name of a file the copies of a transcript are kept in, with the
# name of the copy it goes with: the copy itself, one put aside (see
# put_aside), or a note next to it, also one a launcher that was killed
# left half made (see Beyond.note)
_OF_A_COPY = re.compile(
    rf"(?P<copy>.+{re.escape(TRANSCRIPT_SUFFIX)})"
    rf"(?:\.[0-9]+{re.escape(ASIDE_SUFFIX)}"
    rf"|(?:{re.escape(BEYOND_SUFFIX)}|{re.escape(FIRST_SUFFIX)}"
    rf"|{re.escape(GONE_SUFFIX)})(?:\.[0-9]+)?)?"
)
# That of a copy put aside, with when it was, see _start_anew
_PUT_ASIDE = re.compile(rf"(?P<copy>.+)\.(?P<at>[0-9]+){re.escape(ASIDE_SUFFIX)}")


def copy_path(host: Host, transcript: Path) -> Path:
    """Where the copy of a transcript is kept: by the names of its
    directory and of its file, which are Claude Code's and hold no path.
    That of a directory of a worktree of the project by the project's own
    (see own_dir_name): Claude Code moves a session's transcript there and
    back as it enters a worktree and leaves it, and it is the same
    transcript, followed against the same copy. That of a subagent
    (PROJECT/SESSION/subagents/NAME) is kept in PROJECT/SESSION.subagents,
    which is the copy of no transcript: those end in .jsonl. One in a
    directory below that (a workflow's, subagents/workflows/RUN/NAME) in
    one of each of those names with the same ending, which no copy or
    note of one has: what a session names a directory never takes the
    place of a copy."""
    session = subagent_session(transcript)
    if session is None:
        kept = own_dir_name(host, transcript.parent.name)
        return Path(host.state.transcript_copies_dir, kept, transcript.name)
    below = transcript.relative_to(session / SUBAGENTS_DIR).parts
    return Path(
        host.state.transcript_copies_dir,
        own_dir_name(host, session.parent.name),
        f"{session.name}{SUBAGENTS_SUFFIX}",
        *(f"{name}{SUBAGENTS_SUFFIX}" for name in below[:-1]),
        below[-1],
    )


def put_aside(copy: Path) -> list[Path]:
    """The earlier copies of a transcript, from before it was rewritten,
    the first put aside first, see _put_aside_when."""
    return [path for _, path in _put_aside_when(copy)]


def _put_aside_when(copy: Path) -> list[tuple[int, Path]]:
    """The earlier copies of a transcript, each with when it was put
    aside, by the launcher's clock in nanoseconds, the first first. Told
    by the whole of their names: that of the copy of another transcript
    can start with the name of this one's, and what is put aside of it is
    not this one's to be compared with."""
    found = []
    for path in copy.parent.glob(f"{glob.escape(copy.name)}.*{ASIDE_SUFFIX}"):
        named = _PUT_ASIDE.fullmatch(path.name)
        if named and named["copy"] == copy.name:
            found.append((int(named["at"]), path))
    return sorted(found)


@dataclass(frozen=True)
class Unseen:
    """A time a launcher could not see a transcript it followed while its
    session ran, by its own clock: from when it last saw it to when it
    saw it again, or when it stopped looking, none until then (a launcher
    that was killed leaves none), and why, the words of Unopened. What
    the session wrote then and took out before the launcher saw it again
    is in no copy."""

    since: float
    until: float | None
    why: str

    @classmethod
    def from_note(cls, said: object) -> Unseen | None:
        """As noted next to a copy, none for what does not hold up."""
        if not isinstance(said, dict):
            return None
        since, until, why = said.get("since"), said.get("until"), said.get("why")
        began = moment(since)
        ended = None if until is None else moment(until)
        known = {reason.value for reason in Unopened}
        if began is None or (until is not None and ended is None) or why not in known:
            return None
        return cls(began, ended, why)

    def said(self) -> str:
        """When and why, as a trace says it."""
        since = f"{datetime.fromtimestamp(self.since):%Y-%m-%d %H:%M:%S}"
        if self.until is None:
            return f"from {since} on, {self.why}"
        return (
            f"from {since} to {datetime.fromtimestamp(self.until):%H:%M:%S}, {self.why}"
        )


@dataclass(frozen=True)
class Beyond:
    """What the copies of a transcript do not hold. Of one that was
    rewritten more often than copies are put aside: how many times more,
    and how many bytes of what its copies held then could not be kept.
    Whether a launcher stopped adding to its copy with more to copy, for
    want of room (see MOST_A_SESSION): what was written from then on was
    not copied as it came, also where a later launcher took it up. And
    the times a launcher could not see it while its session ran (see
    Unseen), no more than MOST_UNSEEN_NOTED, and how many more."""

    rewrites: int = 0
    dropped: int = 0
    no_room: bool = False
    unseen: tuple[Unseen, ...] = ()
    more_unseen: int = 0

    @classmethod
    def of(cls, copy: Path) -> Beyond:
        """As noted next to a copy, nothing of one that has no note or
        one that does not hold up: the file is the launcher's own, and
        may be cut off by one that was killed."""
        try:
            with open(f"{copy}{BEYOND_SUFFIX}", "rb") as note:
                said = json_object(note.read(BEYOND_BYTES)) or {}
        except OSError:
            return cls()
        rewrites, dropped = said.get("rewrites"), said.get("dropped")
        # Not in a note of before a launcher had a bound on its room, nor
        # of before it said what it did not see
        no_room = said.get("no_room", False)
        noted, more = said.get("unseen", []), said.get("more_unseen", 0)
        if (
            type(rewrites) is not int
            or type(dropped) is not int
            or type(no_room) is not bool
            or type(more) is not int
            or not isinstance(noted, list)
        ):
            return cls()
        unseen = [Unseen.from_note(one) for one in noted[:MOST_UNSEEN_NOTED]]
        if None in unseen:
            return cls()
        return cls(
            max(0, rewrites),
            max(0, dropped),
            no_room,
            tuple(one for one in unseen if one is not None),
            max(0, more),
        )

    def note(self, copy: Path) -> None:
        """Keep it next to a copy, in place of what was noted before."""
        write_whole(f"{copy}{BEYOND_SUFFIX}", json.dumps(dataclasses.asdict(self)))

    def with_unseen(self, began: Unseen | None, now: Unseen) -> Beyond:
        """This, with a time it was not seen noted as now: in the place of
        what it was noted as when it began, where that is noted, a new
        one where it is none. Past MOST_UNSEEN_NOTED of them, a new one is
        counted, and one that was counted stays so."""
        if began in self.unseen:
            unseen = tuple(now if one == began else one for one in self.unseen)
            return dataclasses.replace(self, unseen=unseen)
        if len(self.unseen) < MOST_UNSEEN_NOTED:
            return dataclasses.replace(self, unseen=(*self.unseen, now))
        if began is None:
            return dataclasses.replace(self, more_unseen=self.more_unseen + 1)
        return self


def _keep_with_last(copy: Path, last: Path) -> int:
    """Add what a copy holds to the last copy that was put aside, as far
    as that has room (see MOST_COPIED). From a line of its own on: a
    copy can end within a line. A hole as a hole, see add_from. How
    many bytes had no room. The last one made anew for the user alone
    where it is gone meanwhile, as every file of the copies is."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC
    with (
        open(copy, "rb") as held,
        os.fdopen(os.open(last, flags, 0o600), "ab") as aside,
    ):
        left = os.fstat(held.fileno()).st_size
        room = MOST_COPIED - aside.tell()
        if left and room > 0:
            aside.write(b"\n")
            left -= add_from(aside, held, 0, min(left, room - 1))
    return left


def _start_anew(copy: Path, kept: int) -> None:
    """Have a copy start over for a transcript that was rewritten, with
    what it held kept. Put aside as it is the first MOST_PUT_ASIDE times,
    a new one then starts with the next look. After that it is emptied in
    its place, what it held added to the last one put aside, and what
    that had no room for counted. Called with the copy locked, by its
    open file."""
    aside = put_aside(copy)
    if len(aside) < MOST_PUT_ASIDE:
        os.replace(copy, f"{copy}.{time.time_ns()}{ASIDE_SUFFIX}")
        return
    before = Beyond.of(copy)
    dropped = _keep_with_last(copy, aside[-1])
    # Noted before the copy is emptied: a launcher killed between the two
    # leaves a rewrite counted twice, not one that is not said
    dataclasses.replace(
        before, rewrites=before.rewrites + 1, dropped=before.dropped + dropped
    ).note(copy)
    os.ftruncate(kept, 0)


def _note_no_room(copy: Path) -> None:
    """Note next to a copy that a launcher stopped adding to it with more
    to copy, for want of room (see MOST_A_SESSION). Under the lock of the
    copy, which is made as needed: the launchers of other sessions note
    what became of it too, see _start_anew."""
    private_dir(str(copy.parent))
    with open_locked(copy):
        before = Beyond.of(copy)
        if not before.no_room:
            dataclasses.replace(before, no_room=True).note(copy)


def _note_unseen(copy: Path, began: Unseen | None, now: Unseen) -> None:
    """Note next to a copy a time a launcher could not see its
    transcript, as it is now, see Beyond.with_unseen. Under the lock of
    the copy, as _note_no_room notes."""
    private_dir(str(copy.parent))
    with open_locked(copy):
        Beyond.of(copy).with_unseen(began, now).note(copy)


def _note_first(copy: Path) -> None:
    """Note next to a copy that a launcher first added to it now, by its
    own clock, unless that was noted before: of a copy started anew for
    a transcript that was rewritten, it was. Under the lock of the copy,
    the note is made whole or not at all."""
    write_whole(f"{copy}{FIRST_SUFFIX}", repr(time.time()), replace=False)


def _first_copied(copy: Path) -> float | None:
    """When a launcher first added to the copies of a transcript, as
    noted next to its copy, none without a note or one that does not hold
    up: copies made before it was noted have none."""
    try:
        with open(f"{copy}{FIRST_SUFFIX}", "rb") as note:
            said = note.read(FIRST_BYTES).decode("ascii")
        return moment(float(said))
    except (OSError, ValueError):
        return None


def catch_up(
    transcript: Path, copy: Path, most: int = MOST_COPIED, top: Path | None = None
) -> int | Unopened:
    """Add to a copy what its transcript has gained, no more than most
    bytes of it, and return how many that was, or why the transcript
    could not be opened. Under a lock, the launchers of other sessions of
    the project copy it too. With top, the directory of projects it is
    in, by each directory from there (see plain_below), and the read
    right given back where a session took it away, as a copier does. A
    hole of a sparse transcript is kept as a hole, see add_from: it is
    counted in what was added all the same, the copy is as long as the
    transcript was."""
    if top is None:
        source = plain_or_why(transcript)
    else:
        source = plain_below(top, transcript, give_back=True)
    if isinstance(source, Unopened):
        return source
    private_dir(str(copy.parent))
    # The copy that is there once locked: one put aside by the launcher
    # that had the lock is let go of, see open_locked
    with source, open_locked(copy) as kept:
        have = os.fstat(kept.fileno()).st_size
        if os.fstat(source.fileno()).st_size < have:
            # Rewritten. What it held is kept, and a new copy starts with
            # the next look, however often that has happened.
            _start_anew(copy, kept.fileno())
            return 0
        added = add_from(kept, source, have, max(0, min(most, MOST_COPIED - have)))
        if added and not have:
            _note_first(copy)
    return added


def length(path: Path) -> int | None:
    """How long a file is, none for one that is not there. Not through a
    link: what is in a transcript's place is the session's to choose."""
    try:
        return path.lstat().st_size
    except OSError:
        return None


@dataclass
class _Sight:
    """Of a transcript a copier follows: when it last saw it, and the
    time it does not see it now, none while it does."""

    seen: float
    unseen: Unseen | None = None


class Copier:
    """Keeps the launcher's copies up with the project's transcripts that
    are written to while a session runs.

    Each of them has its turn at every look, in the order they were first
    seen to be written to, and a turn adds no more to a copy than
    MOST_A_TURN. The transcript of a session is there before anything the
    session runs can make another: it is not kept waiting by those that
    came after it, however many they are and however long. In all no more
    is added than MOST_A_SESSION. A copy that has more to take once that
    is used up stops short, which is noted next to it for --trace to say
    (see Beyond), and counted, to be said when the session is over. Not a
    copy that goes on growing: the launcher of another session of the
    project is adding to it then, and has room.

    A transcript is followed by which it is (see _key), wherever it is
    listed: one moved to the directory of a worktree, and back, is the
    same one. One a look cannot see, closed to the launcher, gone, or a
    link in its place or in that of a directory on its way, is noted not
    seen next to its copy until a look sees it again (see Unseen), and
    counted, to be said when the session is over. So is a directory that
    could not be listed.

    No more transcripts are followed than MOST_FOLLOWED, and of those that
    are not, no more than MOST_CHECKED are looked at in one look, see
    _take_in: a look takes as long as the transcripts it looks at, and a
    session can make any number. Nor are they all listed at every look,
    see LISTING_SHARE. One written to once there are as many as are
    followed is not copied, a new one or one that was there before, which
    is said when the session is over, and they are no longer listed
    then."""

    def __init__(self, host: Host, since: float) -> None:
        self._host = host
        # Where every transcript is gone to from, see plain_below
        self._top = projects_dir(host)
        # A transcript written just before is the one a resumed session
        # adds to
        self._since = since
        # Where the copy of each transcript seen goes, worked out once,
        # and which directory of the project's own each of its
        # directories is (see own_dir_name)
        self._copies: dict[Path, Path] = {}
        self._owned: dict[str, str] = {}
        there = listed_transcripts(host, subagents=True, give_back=True).transcripts
        # How long each transcript was when the session started
        self._lengths = {path: length(path) for path in there}
        # Those an earlier launcher had no room to copy all of, left as
        # they are until they change length: taken up again for being
        # behind, what one session left would use up the room of every
        # session after it
        self._left = {
            path for path in there if Beyond.of(copy_path(host, path)).no_room
        }
        # The transcripts seen to be written to, the first seen first,
        # each by where it is followed now. Each with how long its copy
        # was when it was last found to have more to take than there is
        # room for, none while it never was
        self._written: dict[Path, int | None] = {}
        # Each transcript followed by which it is, with where it is now,
        # also while it is not seen, and when it was seen
        self._followed: dict[tuple[str, ...], Path] = {}
        self._sights: dict[tuple[str, ...], _Sight] = {}
        # What this look found of each: seen (none) or why not
        self._looked: dict[tuple[str, ...], Unopened | None] = {}
        # Of those of sessions, not of their subagents, each with where it
        # was first seen, in that order, see first_written
        self._first: dict[tuple[str, ...], Path] = {}
        # Of the transcripts that were there when the session started and
        # are not followed, where the next look goes on looking at them,
        # see _take_in, and when they are next listed, see LISTING_SHARE
        self._next_checked = 0
        self._list_at = 0.0
        # Whether one was written to once MOST_FOLLOWED were followed
        self.unfollowed = False
        # How much may still be added to the copies, see MOST_A_SESSION
        self._room = MOST_A_SESSION
        # The transcripts whose copy this launcher noted to stop short
        # for want of room, and how many they are by now
        self._short: set[tuple[str, ...]] = set()
        self.stopped = 0
        # The looks at a transcript that failed, and why the last one did
        self.failed = 0
        self.problem = ""
        # The transcripts noted not seen at some look, the directories that
        # could not be listed at some look, each with why it last was not,
        # those found in two of the project's directories at once (one of
        # each is followed), the directories of worktrees past
        # MOST_WORKTREES, and the most directories a look found that may
        # be the project's worktrees' or another project's (see
        # Listed.untold)
        self.unseen: set[tuple[str, ...]] = set()
        self.unlisted: dict[Path, Unopened] = {}
        self.twice: set[tuple[str, ...]] = set()
        self.passed_over = 0
        self.untold: list[Path] = []
        # Of each transcript of a session followed, which file it was when
        # last seen, by its device and inode: what tells it where it was
        # moved to, see _seek
        self._identity: dict[tuple[str, ...], tuple[int, int]] = {}
        # Of each session whose transcript was found moved to a directory
        # of projects that is not the project's, by that directory and the
        # session's id, the project's own directory it is kept as
        self._homes: dict[tuple[str, str], str] = {}
        # Those looked for since they were last seen
        self._sought: set[tuple[str, ...]] = set()
        # The directories of projects there as the session started, none
        # when they could not be listed: one Claude Code makes for a
        # session moved elsewhere is made while it runs. And how many
        # there were past MOST_SEARCHED at the most, not looked through.
        there_then = directory_names(host)
        self._dirs_at_start = there_then if isinstance(there_then, set) else None
        self.unsearched = 0

    @property
    def lengths(self) -> dict[Path, int]:
        """How long each transcript was when the session started, of
        those that were there: what one holds past that was added since,
        by this session or another of the project that ran meanwhile."""
        return {
            path: length for path, length in self._lengths.items() if length is not None
        }

    def taken(self) -> int:
        """How much room on the disk the copies of the transcripts
        followed take, those put aside and the notes next to them too: a
        hole takes none where the system keeps it as one, see add_from.
        Each directory of copies listed once."""
        named: dict[Path, set[str]] = {}
        # As they are now, of a copier still at its last look, see
        # in_background
        for transcript in list(self._followed.values()):
            copy = self._copy_of(transcript)
            named.setdefault(copy.parent, set()).add(copy.name)
        taken = 0
        for directory, names in named.items():
            try:
                with os.scandir(directory) as listed:
                    entries = list(listed)
            except OSError:
                continue
            for entry in entries:
                of = _OF_A_COPY.fullmatch(entry.name)
                if of and of["copy"] in names and _plain_entry(entry):
                    with contextlib.suppress(OSError):
                        taken += entry.stat(follow_symlinks=False).st_blocks * 512
        return taken

    def first_written(self) -> tuple[list[str], int]:
        """The transcripts of sessions seen to be written to, in the order
        they first were, each by where it then was below the directory of
        projects, no more than MOST_WRITTEN_NAMED of them, and how many
        they were. The first is the session's own, unless another session
        of the project wrote to its own first: nothing a session runs can
        write before Claude Code does, see note_end of started.py."""
        # As they are now, of a copier still at its last look, see
        # in_background
        first = list(self._first.values())
        named = [str(path.relative_to(self._top)) for path in first]
        return named[:MOST_WRITTEN_NAMED], len(named)

    def written_to(self, transcript: Path) -> bool:
        """Whether a transcript was written to since the session started:
        it is new or of another length than it was, it says so, or the
        launcher's copy of it is not as long as it is. Of one an earlier
        launcher left with a copy that stopped short, the first alone. It
        says so by the time of its file, not where that is ahead of the
        launcher's clock, see MOST_AHEAD."""
        try:
            about = transcript.lstat()
        except OSError:
            return False
        if about.st_size != self._lengths.get(transcript):
            return True
        if transcript in self._left:
            return False
        if self._since <= about.st_mtime <= time.time() + MOST_AHEAD:
            return True
        copied = length(self._copy_of(transcript))
        return copied is not None and copied != about.st_size

    def _copy_of(self, transcript: Path) -> Path:
        copy = self._copies.get(transcript)
        if copy is None:
            directory, *below = self._key(transcript)
            kept_as = self._top.joinpath(directory, *below)
            copy = self._copies[transcript] = copy_path(self._host, kept_as)
        return copy

    def _key(self, transcript: Path) -> tuple[str, ...]:
        """Which transcript it is, wherever it is: by its path below its
        directory, and the project's own directory that is or that it is
        of a worktree of, as its copy is kept, see copy_path. Of a session
        found moved to another directory of projects (see _seek), and of
        its subagents there, the project's own it was moved from."""
        directory, *below = transcript.relative_to(self._top).parts
        home = self._homes.get((directory, below[0].removesuffix(TRANSCRIPT_SUFFIX)))
        if home is not None:
            return (home, *below)
        own = self._owned.get(directory)
        if own is None:
            own = self._owned[directory] = own_dir_name(self._host, directory)
        return (own, *below)

    def look(self, whole: bool = False) -> bool:
        """Give each transcript that was written to its turn, the first
        seen first, see _turn: all it has to copy when told so, of a
        session that is over. Returns whether a turn left more to copy
        that there is room for, the next look is then due at once. The
        transcripts are listed for those written to since when that is
        due, see LISTING_SHARE, at the last look too. One a turn finds
        gone is looked for again at once (see _moved), and what the look
        saw and did not is noted, see _sighted."""
        self._looked = {}
        if not self.unfollowed and (whole or time.monotonic() >= self._list_at):
            started = time.monotonic()
            self._list()
            took = time.monotonic() - started
            # One that is quick at every look
            slow = took * LISTING_SHARE > LOOK_EVERY
            self._list_at = started + took * (LISTING_SHARE + 1) if slow else 0.0
        more = self._turns(list(self._written), whole)
        more |= self._moved(whole)
        self._sighted(whole)
        return more and self._room > 0

    def _turns(self, transcripts: list[Path], whole: bool) -> bool:
        """Give each of the transcripts its turn, see _turn. Whether one
        left more to copy."""
        more = False
        for transcript in transcripts:
            try:
                more |= self._turn(transcript, whole)
            except OSError as problem:
                # A full disk or the like: the session goes on without,
                # and it is said once it is over
                self.failed += 1
                self.problem = str(problem)
        return more

    def _moved(self, whole: bool) -> bool:
        """List the transcripts again, once, when a turn found one gone,
        and give a turn to each of those found elsewhere: Claude Code
        moves a session's transcript to the directory of a worktree, and
        one moved since the listing is not one out of sight. Those of
        sessions still not found are looked for elsewhere, see _seek:
        each once as it goes out of sight, and at the last look. Whether
        a turn left more to copy."""
        gone = [key for key, why in self._looked.items() if why is Unopened.GONE]
        if not gone or self.unfollowed:
            return False
        before = {key: self._followed[key] for key in gone}
        if any(path in self._written for path in before.values()):
            self._list()
        unsought = [
            key
            for key in gone
            if self._followed[key] == before[key] and (whole or key not in self._sought)
        ]
        if self._seek(unsought):
            self._list()
        found = [
            self._followed[key] for key in gone if self._followed[key] != before[key]
        ]
        return self._turns(found, whole)

    def _seek(self, keys: list[tuple[str, ...]]) -> bool:
        """Look for the transcripts of sessions not found where they were
        followed in the other directories of projects, by their names:
        one there that is the same file as it was when last seen (see
        same_file) was moved there, as Claude Code moves a session's
        transcript to the directory of the one the session is moved to
        (/cd, set_cwd of the SDK), and is followed there from then on,
        with those of its subagents (see moved_session), against the same
        copies. Of no more than MOST_SOUGHT at once, in no more than
        MOST_SEARCHED of them, those not there as the session started
        first: under covers (see history.py) the others are not the
        session's to move to. Whether one was found."""
        sought = [
            (key, self._identity[key])
            for key in keys
            if len(key) == 2 and key in self._identity
        ][:MOST_SOUGHT]
        self._sought.update(key for key, _ in sought)
        names = directory_names(self._host) if sought else set()
        if not sought or not isinstance(names, set):
            return False
        owned = {directory.name for directory in own_transcript_dirs(self._host)}
        at_start = self._dirs_at_start or set()
        others = sorted(
            (name in at_start, name)
            for name in names
            if not any(name == own or worktree_of(name, own) for own in owned)
        )
        self.unsearched = max(self.unsearched, len(others) - MOST_SEARCHED)
        found = False
        for (own, name), identity in sought:
            for _, directory in others[:MOST_SEARCHED]:
                if same_file(self._top, self._top / directory / name, identity):
                    session = name.removesuffix(TRANSCRIPT_SUFFIX)
                    self._homes[(directory, session)] = own
                    found = True
                    break
        return found

    def _listed(self) -> Listed:
        """The project's transcripts, see listed_transcripts, with those
        of the sessions found moved elsewhere where they are now, see
        _seek."""
        listed = listed_transcripts(self._host, subagents=True, give_back=True)
        for directory, session in list(self._homes):
            transcript = self._top / directory / f"{session}{TRANSCRIPT_SUFFIX}"
            theirs = moved_session(self._host, transcript, give_back=True)
            listed.transcripts += theirs.transcripts
            listed.unlisted.update(theirs.unlisted)
        return listed

    @property
    def away(self) -> list[str]:
        """The directories of projects transcripts of sessions were found
        moved to and followed in, see _seek. As they are now, of a copier
        still at its last look, see in_background."""
        return sorted({directory for directory, _ in list(self._homes)})

    def made(self) -> list[str] | None:
        """The directories of projects made while the session ran that
        are not the project's and that no transcript was followed in,
        none where that cannot be told: Claude Code makes one as a session
        is moved to another working directory, and writes there what
        follows, which is not copied. Another session can have made it
        too."""
        now = directory_names(self._host)
        if self._dirs_at_start is None or not isinstance(now, set):
            return None
        owned = {directory.name for directory in own_transcript_dirs(self._host)}
        return sorted(
            name
            for name in now - self._dirs_at_start - set(self.away)
            if not any(name == own or worktree_of(name, own) for own in owned)
        )

    def _list(self) -> None:
        """List the transcripts that are there, follow each that is
        followed where it is now, and take in those that were written to,
        see _take_in. One followed that is not listed is not seen, by why
        its directory could not be listed or as gone. Those that are gone
        are let go of, a session can make any number, but for those that
        are followed: one that is back is seen again."""
        listed = self._listed()
        self.unlisted.update(listed.unlisted)
        self.passed_over = max(self.passed_over, listed.passed_over)
        if len(listed.untold) > len(self.untold):
            self.untold = listed.untold
        places: dict[tuple[str, ...], list[Path]] = {}
        for transcript in listed.transcripts:
            places.setdefault(self._key(transcript), []).append(transcript)
        # Each with its turn where it is now, in the order first seen
        written: dict[Path, int | None] = {}
        for key, followed in self._followed.items():
            here = places.get(key, [])
            if len(here) > 1:
                self.twice.add(key)
            stuck = self._written.get(followed)
            if here and followed not in here:
                # Moved, see copy_path, or back where it was
                self._followed[key] = here[0]
            if self._followed[key] in here:
                written[self._followed[key]] = stuck
            else:
                self._looked[key] = _why_unlisted(followed, listed.unlisted)
        self._written = written
        kept = {*listed.transcripts, *self._followed.values()}
        self._copies = {
            transcript: copy
            for transcript, copy in self._copies.items()
            if transcript in kept
        }
        self._take_in(
            [paths[0] for key, paths in places.items() if key not in self._followed]
        )

    def _take_in(self, transcripts: list[Path]) -> None:
        """Follow those of the transcripts there that were written to, see
        written_to, as long as fewer than MOST_FOLLOWED are. Of those that
        are not followed yet, no more are looked at than MOST_CHECKED:
        those that were not there when the session started first, they
        are what was written since, then the others in their turn, a
        resumed session adds to one of those. So too once as many are
        followed as can be, a session can have them be that many before
        it resumes one, until one of them is found to be written to,
        which is then said (see unfollowed): nothing more is listed then,
        see look."""
        new = [path for path in transcripts if path not in self._lengths][:MOST_CHECKED]
        old = [path for path in transcripts if path in self._lengths]
        for transcript in filter(self.written_to, [*new, *self._in_turn(old, new)]):
            if len(self._followed) >= MOST_FOLLOWED:
                self.unfollowed = True
                return
            key = self._key(transcript)
            self._written[transcript] = None
            self._followed[key] = transcript
            self._sights[key] = _Sight(time.time())
            if subagent_session(transcript) is None:
                self._first[key] = transcript

    def _in_turn(self, old: list[Path], new: list[Path]) -> list[Path]:
        """Of the transcripts that were there when the session started
        and are not followed, those to be looked at with the new ones,
        from where the look before left off: as many as there is room for
        next to those, see MOST_CHECKED."""
        room = MOST_CHECKED - len(new)
        if not old or room <= 0:
            return []
        start = self._next_checked % len(old)
        turn = (old[start:] + old[:start])[:room]
        self._next_checked = start + len(turn)
        return turn

    def _turn(self, transcript: Path, whole: bool) -> bool:
        """Add to the copy of a transcript what it has gained: as much as
        a turn takes, or all of it when told so, and never more than
        there is room for. One that has more to copy with no room left
        stops short, see _stop_short. Returns whether the turn left more
        to copy. Notes whether it was seen, see _sighted: one that has
        nothing to copy is seen by a look at it, as a plain file the
        launcher may read, one closed to it is opened, which gives the
        read right back. Raises OSError as catch_up does."""
        key, copy = self._key(transcript), self._copy_of(transcript)
        try:
            about = transcript.lstat()
        except OSError as problem:
            self._looked[key] = unopened(problem, transcript)
            return False
        if not stat.S_ISREG(about.st_mode):
            link = stat.S_ISLNK(about.st_mode)
            self._looked[key] = Unopened.LINK if link else Unopened.OTHER
            return False
        if len(key) == 2:
            self._identity[key] = (about.st_dev, about.st_ino)
            self._sought.discard(key)
        there, have = about.st_size, length(copy) or 0
        closed = not about.st_mode & READ_FILE
        if not closed and (there == have or MOST_COPIED <= have < there):
            # All copied, or copied as far as a copy goes
            self._looked[key] = None
            return False
        if have < there and not self._room:
            self._looked[key] = None
            self._stop_short(transcript, copy, have, whole)
            return False
        # Of one that got shorter than its copy too, which takes no room
        most = self._room if whole else min(self._room, MOST_A_TURN)
        added = catch_up(transcript, copy, most, self._top)
        if isinstance(added, Unopened):
            self._looked[key] = added
            return False
        self._looked[key] = None
        self._room -= added
        left = min(there, MOST_COPIED) - have - added
        if left > 0 and not self._room:
            self._stop_short(transcript, copy, have + added, whole)
        # Not of a turn that added nothing, whatever kept it from: the
        # next look would be due at once, and add nothing either
        return left > 0 and added > 0

    def _stop_short(self, transcript: Path, copy: Path, have: int, last: bool) -> None:
        """Note next to the copy of a transcript that it stopped short
        for want of room, once: have is how long the copy is. Not the
        first time it is found so, unless that is at the last look: a
        copy that is longer by the next look is added to by the launcher
        of another session of the project, and is short of nothing."""
        key = self._key(transcript)
        if key in self._short:
            return
        if last or self._written[transcript] == have:
            _note_no_room(copy)
            self._short.add(key)
            self.stopped += 1
        self._written[transcript] = have

    def _sighted(self, last: bool) -> None:
        """Note what this look saw of the transcripts followed and did not:
        next to its copy, the time one is not seen from when it was last
        seen, and to when it is seen again, or to the last look, which
        sees no more (see Unseen). Kept as it is of one this look did not
        look at, it is listed only now and then (see LISTING_SHARE)."""
        now = time.time()
        for key, why in self._looked.items():
            sight = self._sights.get(key)
            if sight is None:
                continue
            if why is None:
                if sight.unseen is not None:
                    self._note(key, sight.unseen, now)
                    sight.unseen = None
                sight.seen = now
            elif sight.unseen is None:
                sight.unseen = Unseen(sight.seen, None, why.value)
                self.unseen.add(key)
                self._note(key, None, None)
        if last:
            for key, sight in self._sights.items():
                if sight.unseen is not None:
                    self._note(key, sight.unseen, now)
                    sight.unseen = None

    def _note(
        self, key: tuple[str, ...], began: Unseen | None, until: float | None
    ) -> None:
        """Note next to the copy of a transcript the time it is not seen,
        as it began (none for one that begins now) and to until, none
        while it goes on, see Beyond.with_unseen."""
        sight = self._sights[key]
        unseen = began or sight.unseen
        if unseen is None:
            return
        try:
            _note_unseen(
                self._copy_of(self._followed[key]),
                began,
                dataclasses.replace(unseen, until=until),
            )
        except OSError as problem:
            self.failed += 1
            self.problem = str(problem)


def _why_unlisted(transcript: Path, unlisted: dict[Path, Unopened]) -> Unopened:
    """Why a transcript followed is not listed: as a directory on its way
    could not be listed, gone where none could not."""
    for directory, why in unlisted.items():
        if directory in transcript.parents:
            return why
    return Unopened.GONE


def let_go_of_old_copies(host: Host, days: int) -> None:
    """Let go of the copies of the transcripts that are no longer there,
    so many days after a launch first found them gone (see
    Settings.transcript_days). The copies of one
    transcript go together, and none while it is there: one put aside is
    never written again, and it is what says the transcript was
    rewritten as long as that can be traced. Nor those of the subagents
    of a session while its transcript is there, its trace shows what
    they did from them (see removed_subagents). Those of a transcript
    that was removed are what says it was, see removed_transcripts, and
    what it did: not counted from when they were last added to, a
    session can remove the transcript of one that ran long ago. A
    transcript is there in the directory of a worktree of its project
    too (see copy_path), and one that cannot be opened is not gone: a
    session can close it to the launcher."""
    oldest = time.time() - days * 86400
    projects = projects_dir(host)
    try:
        with os.scandir(projects) as listed:
            names = [entry.name for entry in listed]
    except FileNotFoundError:
        names = []
    except OSError:
        # Nothing is known gone of a directory of projects that cannot be
        # listed
        return
    # By the directory Claude Code keeps a project's transcripts in
    for kept in Path(host.state.transcript_copies_dir).glob("*"):
        there = [
            projects / name
            for name in names
            if name == kept.name or worktree_of(name, kept.name)
        ]
        _let_go_of_old(projects, kept, there, oldest)
        for theirs in kept.glob(f"*{SUBAGENTS_SUFFIX}"):
            session = theirs.name.removesuffix(SUBAGENTS_SUFFIX)
            if all(
                _gone(projects, place / f"{session}{TRANSCRIPT_SUFFIX}")
                for place in there
            ):
                places = [place / session / SUBAGENTS_DIR for place in there]
                _let_go_of_old_subagents(projects, theirs, places, oldest)
            with contextlib.suppress(OSError):
                # Once it is empty
                theirs.rmdir()


def _let_go_of_old_subagents(
    top: Path, kept: Path, there: list[Path], oldest: float, depth: int = 0
) -> None:
    """Let go of the old copies of the subagents of a session that are in
    a directory of them (kept), and in those below it, see copy_path,
    down to MOST_SUBAGENT_DEPTH: those whose transcripts are in none of
    the places they could be (there), see _let_go_of_old."""
    _let_go_of_old(top, kept, there, oldest)
    if depth >= MOST_SUBAGENT_DEPTH:
        return
    try:
        with os.scandir(kept) as listed:
            below = [entry.name for entry in listed if _directory_entry(entry)]
    except OSError:
        return
    for name in below:
        if not name.endswith(SUBAGENTS_SUFFIX):
            continue
        theirs = name.removesuffix(SUBAGENTS_SUFFIX)
        places = [place / theirs for place in there]
        _let_go_of_old_subagents(top, kept / name, places, oldest, depth + 1)
        with contextlib.suppress(OSError):
            (kept / name).rmdir()


def _let_go_of_old(top: Path, kept: Path, there: list[Path], oldest: float) -> None:
    """Let go of the copies in a directory of them whose transcripts are
    gone from each of the places they could be (there), each with those
    put aside and the notes next to it, where the latest of those was
    last written before oldest. The first time a transcript is found
    gone, a note of it is made next to its copy (see GONE_SUFFIX), and
    it is one of those: its copies are counted from then. Found there
    again, the note goes, a transcript removed later is counted from
    then. A file that is of no copy goes by its own time."""
    for copy, files in _copies_in(kept).items():
        gone = Path(f"{copy}{GONE_SUFFIX}")
        try:
            if not all(_gone(top, place / copy.name) for place in there):
                gone.unlink(missing_ok=True)
                continue
            if copy.name.endswith(TRANSCRIPT_SUFFIX) and gone not in files:
                # Never in place of one that is there, it says when it
                # was first found gone
                write_whole(str(gone), repr(time.time()), replace=False)
                continue
            if max(file.stat().st_mtime for file in files) >= oldest:
                continue
            for file in files:
                file.unlink(missing_ok=True)
        except OSError:
            continue


def _copies_in(kept: Path) -> dict[Path, list[Path]]:
    """The files of a directory of copies, by the copy each goes with,
    see _OF_A_COPY: a file that is of none by itself."""
    found: dict[Path, list[Path]] = {}
    try:
        with os.scandir(kept) as listed:
            names = [entry.name for entry in listed if _plain_entry(entry)]
    except OSError:
        return {}
    for name in names:
        of = _OF_A_COPY.fullmatch(name)
        found.setdefault(kept / (of["copy"] if of else name), []).append(kept / name)
    return found


def _plain_entry(entry: os.DirEntry[str]) -> bool:
    """Whether an entry of a directory is a plain file, not through a
    link."""
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def _directory_entry(entry: os.DirEntry[str]) -> bool:
    """Whether an entry of a directory is a directory, not through a
    link."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def _keep_copying(copier: Copier, stop: threading.Event) -> None:
    more = False
    while True:
        # Without the wait after a look whose turns left more to copy: a
        # transcript that gained more than a turn takes is caught up with
        # as fast as it would be in one go, the others in between
        last = stop.wait(0 if more else LOOK_EVERY)
        # Once more after the session has ended, for its last lines, and
        # then all there is of each: nothing is written to them any more
        more = copier.look(whole=last)
        if last:
            return


@contextmanager
def transcripts_copied(host: Host, days: int) -> Iterator[Copier]:
    """While a session runs, keep the launcher's copies of the project's
    transcripts up with them, those of the transcripts gone kept so many
    days (see let_go_of_old_copies). Gives what copies them, which knows
    how long each was when the session started. A prompt typed in the
    session with no transcript seen written is said, see
    _warn_none_written."""
    let_go_of_old_copies(host, days)
    prompts = prompt_history(host)
    typed_before = _size(prompts)
    copier = Copier(host, time.time() - 1)
    try:
        with in_background(_keep_copying, copier):
            yield copier
    finally:
        if copier.failed:
            # What was written and taken back meanwhile is not in the
            # copy, and a session can be what made the copying fail
            warn(
                "the transcripts could not be copied at"
                f" {copier.failed} looks, what the session took out of them"
                f" meanwhile is not known: {copier.problem}",
            )
        if copier.stopped:
            # A session can be what used the room up, with transcripts
            # that are none
            warn(
                f"{copier.stopped} transcripts were not all copied, the"
                f" launcher copies no more than {MOST_A_SESSION >> 20} MB in"
                " one session: what the session took out of them after"
                " that is not known, --trace says NOT ALL COPIED of each",
            )
        if copier.unfollowed:
            # A session can be what made them that many
            warn(
                "the transcripts written to were more than the"
                f" {MOST_FOLLOWED} a launcher follows in one session, those"
                " found after that were not copied: what the session took out"
                " of them is not known",
            )
        _warn_unseen(copier)
        if _size(prompts) > typed_before:
            _warn_none_written(copier)
        _warn_large(copier, host, days)


def _size(path: Path) -> int:
    """How long a file is, none when it is not there or cannot be told."""
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _warn_none_written(copier: Copier) -> None:
    """Say that the launcher saw no transcript of a session written while
    the session ran, though a prompt was typed in it (the project's prompt
    history grew): --trace has nothing of it but what the launcher recorded
    itself. Claude Code writes one once something is said, and none where
    it cannot write: a session it moved (/cd, set_cwd of the SDK) before it
    wrote into the directory of another project, which is covered
    read-only in a session (see history.py), keeps none at all. Not of a
    session in which nothing was typed, which keeps none either, nor of
    line mode, whose prompts are not in that history. One moved into a
    directory of projects made meanwhile writes there, which is said of
    those (see _warn_moved)."""
    if copier.first_written()[1]:
        return
    warn(
        "a prompt was typed in this session and the launcher saw no transcript"
        " of it written, --trace has none of it: Claude Code keeps none of a"
        " session moved (/cd) into the directory of another project, which is"
        " read-only in a session",
    )


def _warn_large(copier: Copier, host: Host, days: int) -> None:
    """Say how much room the copies of the transcripts written in the
    session take on the disk, where it is more than LARGE_COPIES: a
    session can make its transcripts as large as the launcher copies
    them, and remove them, the copies then stay so many days."""
    taken = copier.taken()
    if taken > LARGE_COPIES:
        warn(
            "the launcher's copies of the transcripts written in this session"
            f" take {taken >> 20} MB on the disk, in"
            f" {host.state.transcript_copies_dir}: a session can make them that"
            " large, and they stay as long as the transcripts are there and"
            f" {days} {'day' if days == 1 else 'days'} after",
        )


def _named(names: list[str]) -> str:
    """Names of directories as the end of a session says them, the first
    MOST_UNLISTED_SHOWN and how many more."""
    named = ", ".join(flat(name) for name in names[:MOST_UNLISTED_SHOWN])
    more = len(names) - MOST_UNLISTED_SHOWN
    return named + (f", and {more} more" if more > 0 else "")


def _warn_moved(copier: Copier) -> None:
    """Say where the transcripts of sessions were found moved to, out of
    the project's directories, and the directories of projects made
    while the session ran that no transcript was followed in: what
    Claude Code writes after a session is moved to another working
    directory (/cd) is there."""
    if copier.away:
        warn(
            "transcripts of sessions were moved to other directories of"
            f" projects ({_named(copier.away)}), as Claude Code moves one to"
            " that of the directory a session is moved to (/cd): the launcher"
            " followed them there by which file each is, --trace shows them"
            " from its copies as REMOVED",
        )
    made = copier.made()
    if made:
        warn(
            f"{len(made)} directories of projects that are not the project's"
            f" were made while the session ran ({_named(made)}), as Claude Code"
            " makes one for a session moved to another working directory"
            " (/cd): what was written there is not copied, nor known",
        )
    if copier.unsearched:
        warn(
            f"{copier.unsearched} directories of projects were not looked"
            " through for the transcripts that were gone, past the"
            f" {MOST_SEARCHED} a launcher looks through: one moved to them is"
            " not copied from then on",
        )


def _warn_unseen(copier: Copier) -> None:
    """Say what a copier could not see while the session ran: a session
    owns its transcripts and their directories as the launcher does, and
    can be what made them so."""
    if copier.unseen:
        warn(
            f"{len(copier.unseen)} transcripts could not be seen at times"
            " while the session ran (closed to the launcher, gone, or a link"
            " in their place): what the session wrote and took out of them"
            " then is not known, --trace says NOT SEEN of each",
        )
    if copier.unlisted:
        shown = sorted(copier.unlisted.items())[:MOST_UNLISTED_SHOWN]
        named = "; ".join(f"{flat(str(path))}, {why.value}" for path, why in shown)
        more = len(copier.unlisted) - len(shown)
        warn(
            f"{len(copier.unlisted)} directories of transcripts could not be"
            f" listed at times while the session ran ({named}"
            + (f"; and {more} more" if more > 0 else "")
            + "): what the session wrote there is not known",
        )
    if copier.twice:
        warn(
            f"{len(copier.twice)} transcripts were found in two of the"
            " project's directories at once, its own and a worktree's: the"
            " launcher copied one of each, --trace list shows both",
        )
    if copier.passed_over:
        warn(
            f"the project has {copier.passed_over} more directories of"
            f" worktrees than the {MOST_WORKTREES} a launcher lists, what the"
            " session wrote in those is not known",
        )
    _warn_moved(copier)
    if copier.untold:
        named = "; ".join(
            flat(str(path)) for path in copier.untold[:MOST_UNLISTED_SHOWN]
        )
        more = len(copier.untold) - MOST_UNLISTED_SHOWN
        warn(
            f"{len(copier.untold)} directories of transcripts may be those of"
            " the project's worktrees or another project's, Claude Code names"
            f" them alike for a path this long ({named}"
            + (f"; and {more} more" if more > 0 else "")
            + "): the launcher copies none of them, what the session wrote"
            " there is not known",
        )


def _lines_of(path: Path) -> Iterator[tuple[bytes, bytes | None]]:
    """The lines of a copy, one at a time, each as what stands for it and
    the line itself, none for a file that cannot be read. A last line
    without its end too, as it would stand with its end (see
    digested_lines): what reads the transcript takes it for an entry,
    and a copy put aside, or that of a transcript that is gone, is never
    added to again. Of a line too long to be held there is what stands
    for it alone: it is compared like any other, by that."""
    file = open_plain(path)
    if file is None:
        return
    with file:
        yield from digested_lines(file, LINE_LIMIT, last=True)


def _lines_within(file: BinaryIO, end: int) -> Iterator[tuple[bytes, bytes | None]]:
    """The lines of an open transcript from where it is, as _lines_of has
    them, that end within its first end bytes."""
    # Where each line ends, by its length: asked of the file only for one
    # that is not held, too long or with a hole that was not read
    ends = file.tell()
    for digest, line in digested_lines(file, LINE_LIMIT, last=True):
        ends = file.tell() if line is None else ends + len(line)
        if ends > end:
            return
        yield digest, line


def _blank(line: bytes | None) -> bool:
    """Whether a line holds nothing but blanks, and so no entry (see
    line_read): such lines are counted and not compared, a session can
    write any number of them at a byte each, and none is shown."""
    return line is not None and not line.strip()


class _Placed:
    """The lines of a transcript, each by what stands for it (see
    digested_lines), with its places among them, the first first: as
    many as it has of that line. Of those that are not blank, see
    _blank."""

    def __init__(self) -> None:
        self._places: dict[bytes, int | list[int]] = {}
        self.count = 0

    @classmethod
    def of(cls, file: BinaryIO, most: int) -> _Placed | None:
        """Those of an open transcript, from where it is. None for one of
        more than so many: they are not all held to be compared with, a
        transcript can be made of lines of a few bytes each."""
        placed = cls()
        for digest, line in digested_lines(file, LINE_LIMIT, last=True):
            if _blank(line):
                continue
            if placed.count >= most:
                return None
            had = placed._places.get(digest)
            if had is None:
                placed._places[digest] = placed.count
            elif isinstance(had, int):
                placed._places[digest] = [had, placed.count]
            else:
                had.append(placed.count)
            placed.count += 1
        return placed

    def __contains__(self, digest: bytes) -> bool:
        return digest in self._places

    def take(self, digest: bytes, taken: dict[bytes, int]) -> int | None:
        """The place of the first line that stands as digest and is not
        taken yet, by how many of them are (taken), which this takes.
        None when there is no such line left: a line a copy has twice is
        one the transcript must have twice."""
        had = self._places.get(digest)
        if had is None:
            return None
        used = taken.get(digest, 0)
        if isinstance(had, int):
            if used:
                return None
            taken[digest] = 1
            return had
        if used >= len(had):
            return None
        taken[digest] = used + 1
        return had[used]


class _Current:
    """The copy a transcript is copied to now, read to be compared with
    it in order: the transcript's bytes from its first one on, as far as
    they were copied. Its last line without its end is the start of the
    transcript's line there where the transcript has the same bytes
    there and more after them, written as the copy was made, or cut by
    the copy's limit: no line of the copy, the transcript's is compared
    once it is copied. Otherwise it is one, as _lines_of has it."""

    def __init__(self, copy: Path, transcript: BinaryIO) -> None:
        self._copy = copy
        self._transcript = transcript
        # How far into the transcript the lines read go: each line of the
        # transcript that ends within it, the copy had where it has it
        self.covered = 0

    def lines(self) -> Iterator[tuple[bytes, bytes | None]]:
        """Its lines, one at a time, as _lines_of gives them."""
        file = open_plain(self._copy)
        if file is None:
            return
        with file:
            for digest, line in digested_lines(file, LINE_LIMIT, last=True):
                end = file.tell()
                if not _ended(file, line, end) and _goes_on(
                    file, self._transcript, self.covered, end
                ):
                    return
                self.covered = end
                yield digest, line


def _ended(file: BinaryIO, line: bytes | None, end: int) -> bool:
    """Whether a line of an open file, read up to end, has its end: by
    the byte before end for one that is not held."""
    if line is not None:
        return line.endswith(b"\n")
    return end > 0 and os.pread(file.fileno(), 1, end - 1) == b"\n"


def _goes_on(copy: BinaryIO, transcript: BinaryIO, start: int, end: int) -> bool:
    """Whether a transcript goes on past end, with the bytes a copy has
    from start to end where it has them."""
    if os.fstat(transcript.fileno()).st_size <= end:
        return False
    while start < end:
        size = min(CHUNK, end - start)
        ours = os.pread(copy.fileno(), size, start)
        if not ours or ours != os.pread(transcript.fileno(), size, start):
            return False
        start += len(ours)
    return True


def _rising(places: Sequence[int]) -> bytearray:
    """Which of the places, each a different one, are those of the
    longest run of them that rises, one for each in their order: of the
    lines of a copy the transcript has (see _Placed.take), those it has
    in the same order. At once where they all rise, as they do in a
    transcript as it was copied, else by patience sorting (n log n)."""
    count = len(places)
    if all(one < next_one for one, next_one in itertools.pairwise(places)):
        return bytearray(b"\x01") * count
    # Of each length of a run found so far, which place ends the one that
    # ends lowest, and that end; of each place, the one before it in its
    # run
    ends: list[int] = []
    lowest: list[int] = []
    before = array.array("q", [-1]) * count
    for at, place in enumerate(places):
        run = bisect.bisect_left(lowest, place)
        if run:
            before[at] = ends[run - 1]
        if run == len(ends):
            ends.append(at)
            lowest.append(place)
        else:
            ends[run] = at
            lowest[run] = place
    kept = bytearray(count)
    at = ends[-1] if ends else -1
    while at >= 0:
        kept[at] = 1
        at = before[at]
    return kept


def opened_transcript(host: Host, transcript: Path) -> BinaryIO | Unopened:
    """A transcript opened to be read, by each directory from the
    directory of projects on, never through a link, or why it was not:
    one that cannot be opened is not one that is gone (see Unopened).
    One elsewhere as open_plain opens it."""
    top = projects_dir(host)
    if top not in transcript.parents:
        return plain_or_why(transcript)
    return plain_below(top, transcript)


def unread_why(host: Host, transcript: Path) -> Unopened | None:
    """Why a transcript cannot be read, none when it can, see
    opened_transcript."""
    opened = opened_transcript(host, transcript)
    if isinstance(opened, Unopened):
        return opened
    opened.close()
    return None


def removed_transcripts(host: Host) -> list[Path]:
    """The transcripts of the project's sessions the launcher has a copy
    of that are not listed now (see listed_transcripts), each by where it
    was, in the project's own directory: a session can remove its own,
    and with it everything that lists the transcripts would no longer
    know of the session. Removed, moved where the launcher does not look,
    or in a directory that cannot be listed, see unread_why: a session can
    close one to the launcher. One moved to the directory of a worktree
    of the project is listed there, see copy_path."""
    listed = {copy_path(host, path) for path in transcript_files(host)}
    removed = []
    for directory in own_transcript_dirs(host):
        kept = Path(host.state.transcript_copies_dir, directory.name)
        for copy in kept.glob(f"*{TRANSCRIPT_SUFFIX}"):
            if copy not in listed and copy.is_file():
                removed.append(directory / copy.name)
    return removed


def removed_since(host: Host, since: float, there: Iterable[Path]) -> list[Path]:
    """The transcripts not listed now of those that were there as a
    session started (there, see Copier.lengths), of sessions and of their
    subagents, and of those of sessions a launcher added to the copies of
    since a time: what a session removed while it ran, also of one that
    ran before it and that it did not write to. Each once, by where it
    was, those of there first in their order: one moved to the directory
    of a worktree is listed there, see copy_path. Removed, moved where the
    launcher does not look, or in a directory that cannot be listed, see
    unread_why."""
    listed = listed_transcripts(host, subagents=True).transcripts
    now = {copy_path(host, path) for path in listed}
    copied = [
        path for path in removed_transcripts(host) if copied_at(host, path) >= since
    ]
    found: dict[Path, Path] = {}
    for path in [*there, *copied]:
        copy = copy_path(host, path)
        if copy not in now:
            found.setdefault(copy, path)
    return list(found.values())


def removed_subagents(host: Host, transcript: Path) -> list[Path]:
    """The same of the subagents of one session, by its transcript, those
    of a workflow's too, in the order of their copies' paths: those the
    launcher has a copy of that subagent_files does not give."""
    session = transcript.with_suffix("") / SUBAGENTS_DIR
    copies = copy_path(host, session / "any").parent
    listed = {copy_path(host, path) for path in subagent_files(transcript)}
    return [
        session.joinpath(*below)
        for copy, below in _subagent_copies(copies, ())
        if copy not in listed
    ]


def _subagent_copies(
    kept: Path, below: tuple[str, ...]
) -> list[tuple[Path, tuple[str, ...]]]:
    """The copies of the transcripts of subagents in a directory of them
    and in those below it (see copy_path), down to MOST_SUBAGENT_DEPTH,
    each with its path below SESSION/subagents, in the order of those."""
    try:
        with os.scandir(kept) as listed:
            entries = sorted(
                (entry.name, _plain_entry(entry), _directory_entry(entry))
                for entry in listed
            )
    except OSError:
        return []
    found = []
    for name, plain, directory in entries:
        if (
            plain
            and name.startswith(SUBAGENT_PREFIX)
            and name.endswith(TRANSCRIPT_SUFFIX)
        ):
            found.append((kept / name, (*below, name)))
        elif (
            directory
            and name.endswith(SUBAGENTS_SUFFIX)
            and len(below) < MOST_SUBAGENT_DEPTH
        ):
            theirs = name.removesuffix(SUBAGENTS_SUFFIX)
            found += _subagent_copies(kept / name, (*below, theirs))
    return found


def _gone(top: Path, transcript: Path) -> bool:
    """Whether a transcript is not there, by each directory from top on,
    see plain_below: not one that cannot be opened, a session can close
    it to the launcher."""
    opened = plain_below(top, transcript)
    if isinstance(opened, Unopened):
        return opened is Unopened.GONE
    opened.close()
    return False


def copied_at(host: Host, transcript: Path) -> float:
    """When the launcher last added to its copy of a transcript, 0
    without one."""
    try:
        return copy_path(host, transcript).stat().st_mtime
    except OSError:
        return 0.0


def copy_rank(host: Host, transcript: Path) -> tuple[bool, float]:
    """What a transcript is ranked by among those of the project, the
    latest last, for what is the latest session: one the launcher copied
    by when it last added to that copy, by its own clock, and one it has
    no copy of, of a session run outside the sandbox, by the time of its
    file and below all of those. That time is the session's to set, as
    far ahead as it likes, and one set ahead would have another
    transcript pass for the latest."""
    copied = copied_at(host, transcript)
    if copied:
        return True, copied
    try:
        return False, transcript.stat().st_mtime
    except OSError:
        return False, 0.0


def last_written(host: Host, transcript: Path) -> float:
    """When a transcript was last written, 0 for one that is gone and was
    never copied: by the time of the file or by that of the launcher's
    copy, whichever is later. The first is the session's to set, and one
    set back would have its transcript pass for an older session's."""
    try:
        written = transcript.stat().st_mtime
    except OSError:
        written = 0.0
    return max(written, copied_at(host, transcript))


def copied_between(host: Host, transcript: Path) -> tuple[float, float] | None:
    """From when to when launchers copied a transcript, by their own
    clock: from when one first added to its copies (see _note_first) to
    when one last added to them, put one aside or noted what they do not
    hold, by the times of its own files. Of copies made before the first
    was noted, from the earliest of those. None without a copy. What a
    session wrote there was copied in that time, which the session
    cannot move: the times its entries give are its own to write."""
    copy = copy_path(host, transcript)
    aside = _put_aside_when(copy)
    files = [copy, Path(f"{copy}{BEYOND_SUFFIX}"), *(path for _, path in aside)]
    noted = [_first_copied(copy), *(moment(at / 1e9) for at, _ in aside)]
    times = [*_written_at(files), *(when for when in noted if when is not None)]
    return (min(times), max(times)) if times else None


def _written_at(files: Iterable[Path]) -> list[float]:
    """When each of the launcher's files was last written, of those that
    are there."""
    times = []
    for file in files:
        with contextlib.suppress(OSError):
            times.append(file.stat().st_mtime)
    return times


@dataclass
class Compared:
    """A transcript next to the launcher's copies of it."""

    # Whether the launcher has a copy at all
    copied: bool = False
    # How many lines the copies hold
    lines: int = 0
    # The entries the copies have and the transcript no longer does where
    # they had them, in the order they were copied
    gone: list[dict] = field(default_factory=list)
    # How often it was rewritten shorter while a launcher watched
    rewritten: int = 0
    # Whether the transcript itself is no longer there
    removed: bool = False
    # Whether the copy stopped at its size limit with more to copy: what
    # the transcript holds past it has nothing to be compared with
    cut_short: bool = False
    # How many more lines are gone than the entries of gone, which holds
    # no more than MOST_GONE_HELD of them
    more_gone: int = 0
    # The entries of the lines the transcript has, where its copy holds
    # what it had, that its copy does not have there: put in later, in
    # the place of what was copied or between, or moved from where they
    # were, in the order they are in it
    put_in: list[dict] = field(default_factory=list)
    # How many more lines were put in than the entries of put_in, which
    # holds no more than MOST_GONE_HELD leaves of them after gone
    more_put_in: int = 0
    # Whether the transcript has more lines than are compared: what was
    # taken out of it or put in is then not known
    uncompared: bool = False
    # How many bytes of what the copies held when it was rewritten could
    # not be kept, see Beyond: what was taken out among them is not known
    dropped: int = 0
    # Whether a launcher stopped adding to the copy with more to copy,
    # for want of room, see Beyond: what was written from then on was not
    # copied as it came
    no_room: bool = False
    # Why the transcript is there and cannot be read, in the words of
    # Unopened, empty when it can or is gone: a session can close it to
    # the launcher, or put a link in its place or that of its directory
    unread: str = ""
    # The times a launcher could not see it while its session ran, and
    # how many more than those, see Beyond
    unseen: tuple[Unseen, ...] = ()
    more_unseen: int = 0

    @property
    def missing(self) -> int:
        """How many lines the copies have that the transcript no longer
        does."""
        return len(self.gone) + self.more_gone

    @property
    def uncopied(self) -> int:
        """How many lines the transcript has that its copy does not have
        there, where it holds what it had."""
        return len(self.put_in) + self.more_put_in

    def header(self, subagents: int = 0) -> list[str]:
        """The line of a trace that says how far its transcript is to be
        believed, or those of so many subagents taken together."""
        name = f"subagents   {subagents}, " if subagents else "transcript  "
        it = "them" if subagents else "it"
        full = (
            f"{name}NOT ALL COPIED: a launcher copies no more than"
            f" {MOST_A_SESSION >> 20} MB in one session, what was taken out"
            f" of {it} after that is not known"
        )
        short = [full] if self.no_room else []
        short += self._unseen_lines(name, it)
        if not self.copied:
            if subagents:
                said = f"{name}as they are now, the launcher has not copied them all"
            else:
                said = f"{name}as it is now, the launcher has no copy of it to compare"
            return [said, *short]
        stopped = (
            f"{name}NOT ALL COPIED: the launcher stops at"
            f" {MOST_COPIED >> 20} MB, what came later cannot be compared"
        )
        limit = [*([stopped] if self.cut_short else []), *short]
        if self.uncompared:
            limit.append(
                f"{name}NOT COMPARED: more than {MOST_COMPARED} lines, what was"
                f" taken out of {it} or put in is not known"
            )
        if self.dropped:
            limit.append(
                f"{name}NOT ALL KEPT: rewritten {self.rewritten} times, of what"
                f" the launcher had copied {self.dropped} bytes had no room"
                f" left, what was taken out of {it} with them is not known"
            )
        said = f"the {self.lines} lines the launcher copied are shown as REMOVED"
        if self.removed and not subagents:
            return [f"{name}REMOVED, it is no longer there: {said}", *limit]
        if self.unread and not subagents:
            return [f"{name}CANNOT BE READ, {self.unread}: {said}", *limit]
        changed = self._changed(name, it)
        if not changed:
            said = f"{name}as the launcher copied {it} ({self.lines} lines)"
            return limit or [said]
        return [*changed, *limit]

    def _unseen_lines(self, name: str, it: str) -> list[str]:
        """The line of the header that says when a launcher could not see
        the transcript while its session ran, none when it always could:
        the first time, and how many more."""
        if not self.unseen:
            return []
        more = len(self.unseen) - 1 + self.more_unseen
        times = f", and {more} more times" if more else ""
        said = (
            f"{name}NOT SEEN {self.unseen[0].said()}{times}: what the"
            f" session wrote and took out of {it} then is in no copy"
        )
        return [said]

    def _changed(self, name: str, it: str) -> list[str]:
        """The lines of the header that say what the copies have that the
        transcript no longer does, and what it has that they never did,
        none when it is as they are."""
        changed = []
        if self.missing or self.rewritten:
            said = f"{self.missing} lines the launcher copied are gone or altered"
            if self.rewritten:
                said += f", rewritten {self.rewritten} times"
            changed.append(f"{name}CHANGED: {said}, they are shown as REMOVED")
        if self.uncopied:
            changed.append(
                f"{name}CHANGED: {self.uncopied} lines in the part the launcher"
                f" copied are not in the copy of {it}, or not in that order,"
                " they are shown as PUT IN"
            )
        return changed

    def with_(self, other: Compared) -> Compared:
        """The two as one: copied when both are, and what either lost or
        had put in."""
        return Compared(
            copied=self.copied and other.copied,
            lines=self.lines + other.lines,
            gone=self.gone + other.gone,
            rewritten=self.rewritten + other.rewritten,
            removed=self.removed or other.removed,
            cut_short=self.cut_short or other.cut_short,
            more_gone=self.more_gone + other.more_gone,
            put_in=self.put_in + other.put_in,
            more_put_in=self.more_put_in + other.more_put_in,
            uncompared=self.uncompared or other.uncompared,
            dropped=self.dropped + other.dropped,
            no_room=self.no_room or other.no_room,
            unread=self.unread or other.unread,
            unseen=self.unseen + other.unseen,
            more_unseen=self.more_unseen + other.more_unseen,
        )


@dataclass
class _Room:
    """How much more the entries of the lines found gone or put in may
    take once read, see MOST_GONE_HELD."""

    left: int

    def held(self, line: bytes | None) -> tuple[dict | None, bool]:
        """A line as the entry it holds, and whether there was room for
        it, which an entry then takes: what it takes once read, a line of
        small values takes dozens of times its length. One that holds no
        entry is one too, as that, and so is one too long to be read (see
        line_read). An empty line is none."""
        entry, size = line_read(line)
        if size > self.left:
            return None, False
        if entry:
            self.left -= size
        return entry, True


def compare(host: Host, transcript: Path) -> Compared:
    """What the launcher's copies of a transcript have that it no longer
    does, line by line, and what it has that they never did where its
    copy holds what it had: a session that edits its transcript can do
    so in place, without making it shorter, and can put a line in among
    those that were copied, or write the same lines back in another
    order. The copy it is copied to now is compared in order, see
    _gone_from_current, those put aside line by line, see
    _gone_from_aside. One that cannot be read is not one that is gone,
    see opened_transcript: what the copies hold of it is all that is
    known of it, as of one that was removed."""
    copy = copy_path(host, transcript)
    aside = put_aside(copy)
    beyond = Beyond.of(copy)
    found = Compared(
        rewritten=len(aside) + beyond.rewrites,
        dropped=beyond.dropped,
        no_room=beyond.no_room,
        unseen=beyond.unseen,
        more_unseen=beyond.more_unseen,
    )
    if not any(length(path) for path in [*aside, copy]):
        # Nothing to compare with, the transcript is not read for it: a
        # session can make any number that were never copied
        return found
    opened = opened_transcript(host, transcript)
    room = _Room(MOST_GONE_HELD)
    # The lines found gone of those put aside, each once
    seen: set[bytes] = set()
    if isinstance(opened, Unopened):
        found.removed = opened is Unopened.GONE
        found.unread = "" if found.removed else opened.value
        for path in [*aside, copy]:
            _gone_from_aside(found, _lines_of(path), _Placed(), seen, room)
        found.copied = found.lines > 0
        return found
    with opened:
        # Neither side is held whole: the copies are read a line at a
        # time, against what stands for each line of the transcript, then
        # the transcript against what of it its copy was found to have
        placed = _Placed.of(opened, MOST_COMPARED)
        for path in aside:
            _gone_from_aside(found, _lines_of(path), placed, seen, room)
        had, covered = _gone_from_current(found, copy, opened, placed, seen, room)
        if had is not None:
            opened.seek(0)
            _find_put_in(found, opened, had, covered, room)
        size = os.fstat(opened.fileno()).st_size
    found.copied = found.lines > 0
    found.uncompared = placed is None
    found.cut_short = (length(copy) or 0) >= MOST_COPIED and size > (length(copy) or 0)
    return found


def _gone_from_aside(
    found: Compared,
    lines: Iterable[tuple[bytes, bytes | None]],
    placed: _Placed | None,
    seen: set[bytes],
    room: _Room,
) -> None:
    """Count the lines of a copy put aside, and add to what was found the
    entries of those the transcript has nowhere (placed, none when it is
    not compared), each once of all the copies (seen), as far as there is
    room. One put aside holds what the transcript held before it was
    rewritten, which is said, and the last one may hold what several
    copies did, one after the other: what it has is looked for anywhere
    in the transcript, not in its order."""
    for digest, line in lines:
        found.lines += 1
        if placed is None or _blank(line) or digest in placed or digest in seen:
            continue
        if len(seen) < MOST_COMPARED:
            seen.add(digest)
        _add_gone(found, line, room)


def _gone_from_current(
    found: Compared,
    copy: Path,
    transcript: BinaryIO,
    placed: _Placed | None,
    seen: set[bytes],
    room: _Room,
) -> tuple[bytearray | None, int]:
    """Count the lines of the copy a transcript is copied to now (see
    _Current), and add to what was found the entries of those that are
    not where the transcript has them, as far as there is room: all but
    the longest run of them it has in the same order, see _rising. Claude
    Code only adds to a transcript, the same lines in another order are
    not what was copied. Not one a copy put aside was found to have that
    the transcript has nowhere (seen), it is the same line. Returns which
    lines of the transcript the copy has where it has them, by their
    place, none when it is not compared (placed), and how far into it
    the copy's lines go."""
    current = _Current(copy, transcript)
    if placed is None:
        found.lines += sum(1 for _ in current.lines())
        return None, current.covered
    taken: dict[bytes, int] = {}
    places = array.array("q")
    read = compared = 0
    for digest, line in current.lines():
        read += 1
        if _blank(line):
            continue
        compared += 1
        place = placed.take(digest, taken)
        if place is not None:
            places.append(place)
    found.lines += read
    kept = _rising(places)
    if len(places) == compared and 0 not in kept:
        had = bytearray(placed.count)
        for place in places:
            had[place] = 1
        return had, current.covered
    # Read again for the entries of those that are not, none is held
    # meanwhile: no further than before, a launcher may be adding to it
    again = itertools.islice(_Current(copy, transcript).lines(), read)
    return _gone_out_of_order(found, again, placed, kept, seen, room), current.covered


def _gone_out_of_order(
    found: Compared,
    lines: Iterable[tuple[bytes, bytes | None]],
    placed: _Placed,
    kept: bytearray,
    seen: set[bytes],
    room: _Room,
) -> bytearray:
    """Add to what was found the entries of the lines of the copy a
    transcript is copied to now that are not where it has them, as far as
    there is room: those it has no place left for, but for one found gone
    of a copy put aside (seen), and those whose place is not kept, see
    _rising. Which lines of the transcript the copy has where it has
    them, by their place."""
    had = bytearray(placed.count)
    taken: dict[bytes, int] = {}
    matched = 0
    for digest, line in lines:
        if _blank(line):
            continue
        place = placed.take(digest, taken)
        if place is None:
            if digest in seen:
                continue
        else:
            matched += 1
            if matched <= len(kept) and kept[matched - 1]:
                had[place] = 1
                continue
        _add_gone(found, line, room)
    return had


def _add_gone(found: Compared, line: bytes | None, room: _Room) -> None:
    """Add a line found gone to what was found, as its entry where there
    is room for it, else counted."""
    entry, held = room.held(line)
    if not held:
        found.more_gone += 1
    elif entry:
        found.gone.append(entry)


def _find_put_in(
    found: Compared,
    transcript: BinaryIO,
    had: bytearray,
    covered: int,
    room: _Room,
) -> None:
    """Add to what was found the entries of the lines of a transcript
    that its copy does not have where it has them (had, by their place,
    see _gone_from_current), of those within its first so many bytes
    (covered), as far as there is room: its copy holds what it had
    there. What it has past those was written after the copy stopped,
    which is said otherwise (see Beyond and cut_short), or is still to be
    copied. Not read again when the copy has every line it has where it
    has it."""
    if 0 not in had:
        return
    place = 0
    for _, line in _lines_within(transcript, covered):
        if _blank(line):
            continue
        if place >= len(had):
            # Written since it was first read
            return
        if not had[place]:
            entry, held = room.held(line)
            if not held:
                found.more_put_in += 1
            elif entry:
                found.put_in.append(entry)
        place += 1
