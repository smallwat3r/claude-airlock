"""Keeping the launcher's copies up with the transcripts while a session
runs: what a look adds to a copy (see catch_up), which transcripts a
launcher follows and the turn each has (see Copier), and what is said of
it all when the session is over (see transcripts_copied). How the copies
are kept is in copies.py."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ...background import in_background
from ...events import flat
from ...files import (
    READ_FILE,
    Unopened,
    add_from,
    open_locked,
    plain_below,
    plain_or_why,
    private_dir,
    unopened,
    write_whole,
)
from ...notice import warn
from ...projects import (
    MOST_WORKTREES,
    TRANSCRIPT_SUFFIX,
    Listed,
    directory_names,
    listed_transcripts,
    moved_session,
    own_dir_name,
    own_transcript_dirs,
    projects_dir,
    same_file,
    subagent_session,
    worktree_of,
)
from ...sandbox.mounts.history import prompt_history
from ...settings import Host
from .copies import (
    ASIDE_SUFFIX,
    FIRST_SUFFIX,
    MOST_A_SESSION,
    MOST_COPIED,
    MOST_NAME,
    MOST_PUT_ASIDE,
    NAME_MAX,
    OF_A_COPY,
    SUBAGENTS_SUFFIX,
    Beyond,
    Twice,
    Unseen,
    copied_at,
    copy_path,
    kept_as_named,
    length,
    plain_entry,
    put_aside,
)
from .old_copies import let_go_of_old_copies

# Seconds between two looks at the transcripts
LOOK_EVERY = 0.5
# A transcript whose file says it was written further ahead of the
# launcher's clock than this is not taken to have been written then, nor
# at all, see written_to: the sandbox has the host's clock, a time ahead
# is one the session set, and one set years ahead would have it pass for
# written to in every session after
MOST_AHEAD = 10.0
# The copies of the transcripts written in one session, with those put
# aside, are said when it is over where they take more than this on the
# disk, which is the session's to make: more than a hundred times what
# the largest session here wrote, and of each the copies stay as long as
# its transcript is there, see let_go_of_old_copies
LARGE_COPIES = 256 * 1024 * 1024
# A look adds no more than this to one copy before the others have their
# turn: a transcript that gained a lot at once, or was made to, does not
# keep the next one waiting for all of it. And a launcher no more to all
# of them in one session than MOST_A_SESSION of copies.py.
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


def _note_beyond(copy: Path, change: Callable[[Beyond], Beyond]) -> None:
    """Note next to a copy what it does not hold, as change makes it of
    what is noted: a time a launcher could not see its transcript (see
    Beyond.with_unseen), or found it in two places (see with_twice). Under
    the lock of the copy, as _note_no_room notes."""
    private_dir(str(copy.parent))
    with open_locked(copy):
        change(Beyond.of(copy)).note(copy)


def _note_first(copy: Path) -> None:
    """Note next to a copy that a launcher first added to it now, by its
    own clock, unless that was noted before: of a copy started anew for
    a transcript that was rewritten, it was. Under the lock of the copy,
    the note is made whole or not at all."""
    write_whole(f"{copy}{FIRST_SUFFIX}", repr(time.time()), replace=False)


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


@dataclass
class _Sight:
    """Of a transcript a copier follows: when it last saw it, the time it
    does not see it now, none while it does, and the time it is found in
    two places now, none while it is not."""

    seen: float
    unseen: Unseen | None = None
    twice: Twice | None = None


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
    listed as the file it was (see _where): one moved to the directory of
    a worktree, and back, is the same one. One found in two places at
    once is noted so next to its copy (see Twice), and counted. One a
    look cannot see, closed to the launcher, gone, or a link in its place
    or in that of a directory on its way, is noted not seen next to its
    copy until a look sees it again (see Unseen), and counted. Both are
    said when the session is over, and so is a directory that could not
    be listed.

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
        # Of those, the order they are looked at in when not followed, see
        # _in_turn: those a launcher added to the copy of last first, by
        # its own clock, a resumed session adds to one of those as a rule
        recent = sorted(there, key=lambda path: copied_at(host, path), reverse=True)
        self._turn_of = {path: at for at, path in enumerate(recent)}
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
        # Whether one was written to once MOST_FOLLOWED were followed,
        # and those written to that are not followed for a name too long
        # for their copies, no more of them than MOST_FOLLOWED, see
        # _too_long
        self.unfollowed = False
        self.too_long: set[tuple[str, ...]] = set()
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
        # those found in two of the project's directories at once (the
        # file last seen is followed on, see _where), the
        # directories of worktrees past MOST_WORKTREES, and the most
        # directories a look found that may be the project's worktrees' or
        # another project's (see Listed.untold)
        self.unseen: set[tuple[str, ...]] = set()
        self.unlisted: dict[Path, Unopened] = {}
        self.twice: set[tuple[str, ...]] = set()
        self.passed_over = 0
        self.untold: list[Path] = []
        # Of each transcript followed, which file it was when last seen,
        # by its device and inode: what tells it where it was moved to,
        # see _where, and of a session's elsewhere, see _seek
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
                of = OF_A_COPY.fullmatch(entry.name)
                if of and of["copy"] in names and plain_entry(entry):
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
            self._list(whole)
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

    def _list(self, whole: bool = False) -> None:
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
        now = time.time()
        for key, followed in self._followed.items():
            here = places.get(key, [])
            self._found_twice(key, len(here) > 1, now)
            stuck = self._written.get(followed)
            # Moved, see copy_path, or back where it was
            self._followed[key] = self._where(key, followed, here)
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
            [paths[0] for key, paths in places.items() if key not in self._followed],
            whole,
        )

    def _where(self, key: tuple[str, ...], followed: Path, here: list[Path]) -> Path:
        """Where a transcript followed is followed on, of the places it is
        listed in now (here, see _key): the one that is the file it was
        when last seen, by its device and inode (see same_file), wherever
        that is, as Claude Code moves a transcript to the directory of a
        worktree and back by renaming it. Else where it was: a file there
        in its place is it rewritten, see catch_up, and one of its name
        elsewhere is another file, which a session can make, a copy of it
        for the launcher to follow while it writes on in the one it took
        out of sight. That is then not seen, see _sighted, which --trace
        says, until it is back."""
        if here == [followed]:
            return followed
        identity = self._identity.get(key)
        if identity is not None:
            for path in here:
                if same_file(self._top, path, identity):
                    return path
        return followed

    def _take_in(self, transcripts: list[Path], whole: bool = False) -> None:
        """Follow those of the transcripts there that were written to, see
        written_to, as long as fewer than MOST_FOLLOWED are. Of those that
        are not followed yet, no more are looked at than MOST_CHECKED:
        those that were not there when the session started first, they
        are what was written since, then the others in their turn, a
        resumed session adds to one of those. So too once as many are
        followed as can be, a session can have them be that many before
        it resumes one, until one of them is found to be written to,
        which is then said (see unfollowed): nothing more is listed then,
        see look. One of a name too long for its copies is not followed,
        see _too_long."""
        new = [path for path in transcripts if path not in self._lengths][:MOST_CHECKED]
        old = sorted(
            (path for path in transcripts if path in self._lengths),
            key=self._turn_of.__getitem__,
        )
        # All of them at the last look, which sees no more: one written
        # to in its turn after it would not be copied at all
        later = old if whole else self._in_turn(old, new)
        for transcript in [*new, *later]:
            if not kept_as_named(self._copy_of(transcript)):
                self._too_long(transcript)
            elif self.written_to(transcript):
                if len(self._followed) >= MOST_FOLLOWED:
                    self.unfollowed = True
                    return
                self._follow(transcript)

    def _follow(self, transcript: Path) -> None:
        """Follow a transcript written to from now on, see _take_in."""
        key = self._key(transcript)
        self._written[transcript] = None
        self._followed[key] = transcript
        self._sights[key] = _Sight(time.time())
        # Which file it is from the first, see _where: one moved before its
        # first turn is known where it went
        with contextlib.suppress(OSError):
            about = transcript.lstat()
            self._identity[key] = (about.st_dev, about.st_ino)
        if subagent_session(transcript) is None:
            self._first[key] = transcript

    def _too_long(self, transcript: Path) -> None:
        """Count a transcript whose copy cannot be kept for its name, see
        kept_as_named, when it was written to while the session ran: by
        its length and the time of its file, see written_to, not by a
        copy, which an earlier launcher may have made. No more of them
        than MOST_FOLLOWED, a session can make any number. Said when the
        session is over: it is not copied, and a later launch that does
        not see it written to says nothing of it."""
        key = self._key(transcript)
        if key in self.too_long or len(self.too_long) >= MOST_FOLLOWED:
            return
        try:
            about = transcript.lstat()
        except OSError:
            return
        grown = about.st_size != self._lengths.get(transcript)
        if grown or self._since <= about.st_mtime <= time.time() + MOST_AHEAD:
            self.too_long.add(key)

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
        look at, it is listed only now and then (see LISTING_SHARE).

        Why it is not seen is what the first look found, but gone gives
        way to the first thing a later look finds in its place: a session
        that moves a transcript away and leaves a link takes two steps,
        and a look between them finds nothing there."""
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
            elif sight.unseen.why == Unopened.GONE.value and why is not Unopened.GONE:
                self._unseen_for(key, sight.unseen, why)
        if last:
            for key, sight in self._sights.items():
                if sight.unseen is not None:
                    self._note(key, sight.unseen, now)
                    sight.unseen = None
                self._twice_ends(key, now)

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
        now = dataclasses.replace(unseen, until=until)
        self._noted(key, lambda beyond: beyond.with_unseen(began, now))

    def _unseen_for(self, key: tuple[str, ...], began: Unseen, why: Unopened) -> None:
        """Note next to the copy of a transcript that the time it is not
        seen, as it began, goes on for another reason, see _sighted."""
        told = self._sights[key].unseen = dataclasses.replace(began, why=why.value)
        self._noted(key, lambda beyond: beyond.with_unseen(began, told))

    def _found_twice(self, key: tuple[str, ...], twice: bool, now: float) -> None:
        """Note next to the copy of a transcript the time it is found in
        two places at once, from the listing that first finds it so to
        the one that no longer does (see Twice), and count it."""
        sight = self._sights[key]
        if not twice:
            self._twice_ends(key, now)
        elif sight.twice is None:
            began = sight.twice = Twice(now, None)
            self.twice.add(key)
            self._noted(key, lambda beyond: beyond.with_twice(None, began))

    def _twice_ends(self, key: tuple[str, ...], now: float) -> None:
        """Note next to the copy of a transcript that the time it was
        found in two places ended now, where it was."""
        sight = self._sights[key]
        began, sight.twice = sight.twice, None
        if began is not None:
            ended = dataclasses.replace(began, until=now)
            self._noted(key, lambda beyond: beyond.with_twice(began, ended))

    def _noted(self, key: tuple[str, ...], change: Callable[[Beyond], Beyond]) -> None:
        """Note next to the copy of a transcript what it does not hold, see
        _note_beyond. One that fails is counted, and said when the session
        is over."""
        try:
            _note_beyond(self._copy_of(self._followed[key]), change)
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
        if copier.too_long:
            _warn_too_long(len(copier.too_long))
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


def _warn_too_long(count: int) -> None:
    """Say that so many transcripts written to were not copied for their
    names, see Copier._too_long: Claude Code names none so, a session
    can, and the launch that follows is not to fail on them."""
    more = " or more" if count >= MOST_FOLLOWED else ""
    directory = NAME_MAX - len(SUBAGENTS_SUFFIX)
    warn(
        f"{count}{more} transcripts written to were not copied, their names"
        f" are longer than the {MOST_NAME} bytes a launcher copies, or those"
        f" of their directories than {directory}: what the session took out"
        " of them is not known",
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
            " launcher copied one, the file it last saw there, and what was"
            " written to the other then is in no copy, --trace says IN TWO"
            " PLACES of each",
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
