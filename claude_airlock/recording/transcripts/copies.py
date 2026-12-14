"""The launcher's copies of the transcripts as they are kept: where the
copy of a transcript is (see copy_path), what is put aside of it and noted
next to it (see Beyond), how much a session can make the launcher keep,
when a transcript was copied, and which of those the launcher has a copy
of are no longer where they were. Written by copier.py, read by whatever
shows a session."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from ...files import (
    Unopened,
    json_object,
    plain_below,
    plain_or_why,
    write_whole,
)
from ...projects import (
    MOST_SUBAGENT_DEPTH,
    SUBAGENT_PREFIX,
    SUBAGENTS_DIR,
    TRANSCRIPT_SUFFIX,
    listed_transcripts,
    own_dir_name,
    own_transcript_dirs,
    projects_dir,
    subagent_files,
    subagent_session,
    transcript_files,
)
from ...settings import Host
from ..records import moment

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


ASIDE_SUFFIX = ".was"


# The longest name a file can have where the copies are kept, in bytes,
# and of that the longest a transcript's can be for it to be copied: the
# name of a copy put aside adds the most to it (a dot, the time in
# nanoseconds, 19 digits, and ASIDE_SUFFIX), the notes next to it less
# with what write_whole adds while it writes them. A transcript of a
# longer name, or in a directory too long to be named with
# SUBAGENTS_SUFFIX, is not copied, see kept_as_named: Claude Code names
# none so, a session can, and its copy could be neither put aside nor
# noted, a launch failing on it at every look.
NAME_MAX = 255


MOST_NAME = NAME_MAX - len(f".{10**18}{ASIDE_SUFFIX}")


# Of the file next to a copy that says its transcript was found gone, by
# its own time, see old_copies.py
GONE_SUFFIX = ".gone"


# Of the file that says what the copies of a transcript do not hold, next
# to its copy, see Beyond. No more of it is read than this, which the
# times a transcript was not seen it keeps are well within
BEYOND_SUFFIX = ".beyond"


BEYOND_BYTES = 4096


# Of the times a transcript was not seen (see Unseen), and of those it was
# found in two places (see Twice), as many of each as are noted, those
# past them are counted: a session can close it and give it back at every
# look, or make the other and take it away
MOST_UNSEEN_NOTED = 20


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
OF_A_COPY = re.compile(
    rf"(?P<copy>.+{re.escape(TRANSCRIPT_SUFFIX)})"
    rf"(?:\.[0-9]+{re.escape(ASIDE_SUFFIX)}"
    rf"|(?:{re.escape(BEYOND_SUFFIX)}|{re.escape(FIRST_SUFFIX)}"
    rf"|{re.escape(GONE_SUFFIX)})(?:\.[0-9]+)?)?"
)

# That of a copy put aside, with when it was, see _start_anew of copier.py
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


def kept_as_named(copy: Path) -> bool:
    """Whether a copy can be kept where copy_path puts it, with all that
    goes with it, see MOST_NAME: its name no longer than that, and the
    name of each directory it is in no longer than NAME_MAX."""
    *directories, name = copy.parts
    return len(os.fsencode(name)) <= MOST_NAME and all(
        len(os.fsencode(part)) <= NAME_MAX for part in directories
    )


def put_aside(copy: Path) -> list[Path]:
    """The earlier copies of a transcript, from before it was rewritten,
    the first put aside first, see _put_aside_when."""
    return [path for _, path in _put_aside_when(copy)]


def _put_aside_when(copy: Path) -> list[tuple[int, Path]]:
    """The earlier copies of a transcript, each with when it was put
    aside, by the launcher's clock in nanoseconds, the first first."""
    return put_aside_by_copy(copy.parent).get(copy.name, [])


def put_aside_by_copy(directory: Path) -> dict[str, list[tuple[int, Path]]]:
    """The copies put aside in a directory of copies, by the name of the
    copy each was, with when it was put aside as _put_aside_when says it:
    one listing of the directory for all of its copies. Told by the whole
    of their names: that of the copy of another transcript can start with
    the name of this one's, and what is put aside of it is not this one's
    to be compared with."""
    found: dict[str, list[tuple[int, Path]]] = {}
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                named = _PUT_ASIDE.fullmatch(entry.name)
                if named:
                    aside = (int(named["at"]), Path(entry.path))
                    found.setdefault(named["copy"], []).append(aside)
    except OSError:
        return {}
    return {copy: sorted(aside) for copy, aside in found.items()}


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
        when, why = _when(said), said.get("why")
        if when is None or why not in {reason.value for reason in Unopened}:
            return None
        return cls(*when, why)

    def said(self) -> str:
        """When and why, as a trace says it."""
        return f"{_from_to(self.since, self.until)}, {self.why}"


@dataclass(frozen=True)
class Twice:
    """A time a launcher found a transcript it followed in two of the
    project's directories at once while its session ran, its own and a
    worktree's, by its own clock: from the listing that first found it
    so to the one that no longer did, or to when it stopped looking, none
    until then. It copied the file it followed, the one it last saw (see
    _where of copier.py), not the other. Claude Code writes on by the
    path it knows: where a session moved its transcript away, that is a
    new file, which the session can take out of sight before it moves
    its own back. What was written to the other then is in no copy."""

    since: float
    until: float | None

    @classmethod
    def from_note(cls, said: object) -> Twice | None:
        """As noted next to a copy, none for what does not hold up."""
        when = _when(said) if isinstance(said, dict) else None
        return None if when is None else cls(*when)

    def said(self) -> str:
        """When, as a trace says it."""
        return _from_to(self.since, self.until)


def _when(said: dict) -> tuple[float, float | None] | None:
    """From when to when, as noted next to a copy, none for what does
    not hold up."""
    since, until = said.get("since"), said.get("until")
    began = moment(since)
    ended = None if until is None else moment(until)
    if began is None or (until is not None and ended is None):
        return None
    return began, ended


def _from_to(since: float, until: float | None) -> str:
    """From when to when, as a trace says it, on for to none."""
    began = f"{datetime.fromtimestamp(since):%Y-%m-%d %H:%M:%S}"
    if until is None:
        return f"from {began} on"
    return f"from {began} to {datetime.fromtimestamp(until):%H:%M:%S}"


@dataclass(frozen=True)
class Beyond:
    """What the copies of a transcript do not hold. Of one that was
    rewritten more often than copies are put aside: how many times more,
    and how many bytes of what its copies held then could not be kept.
    Whether a launcher stopped adding to its copy with more to copy, for
    want of room (see MOST_A_SESSION): what was written from then on was
    not copied as it came, also where a later launcher took it up. And
    the times a launcher could not see it while its session ran (see
    Unseen), and found it in two places at once (see Twice), no more of
    each than MOST_UNSEEN_NOTED, and how many more."""

    rewrites: int = 0
    dropped: int = 0
    no_room: bool = False
    unseen: tuple[Unseen, ...] = ()
    more_unseen: int = 0
    twice: tuple[Twice, ...] = ()
    more_twice: int = 0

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
        # of before it said what it did not see, or found in two places
        no_room = said.get("no_room", False)
        unseen = said.get("unseen", [])
        twice = said.get("twice", [])
        more_unseen, more_twice = said.get("more_unseen", 0), said.get("more_twice", 0)
        if (
            type(rewrites) is not int
            or type(dropped) is not int
            or type(no_room) is not bool
            or type(more_unseen) is not int
            or type(more_twice) is not int
            or not isinstance(unseen, list)
            or not isinstance(twice, list)
        ):
            return cls()
        times = [Unseen.from_note(one) for one in unseen[:MOST_UNSEEN_NOTED]]
        found = [Twice.from_note(one) for one in twice[:MOST_UNSEEN_NOTED]]
        if None in times or None in found:
            return cls()
        return cls(
            max(0, rewrites),
            max(0, dropped),
            no_room,
            tuple(one for one in times if one is not None),
            max(0, more_unseen),
            tuple(one for one in found if one is not None),
            max(0, more_twice),
        )

    def note(self, copy: Path) -> None:
        """Keep it next to a copy, in place of what was noted before."""
        write_whole(f"{copy}{BEYOND_SUFFIX}", json.dumps(dataclasses.asdict(self)))

    def with_unseen(self, began: Unseen | None, now: Unseen) -> Beyond:
        """This, with a time it was not seen noted as now, see _with_time."""
        unseen, more = _with_time(self.unseen, self.more_unseen, began, now)
        return dataclasses.replace(self, unseen=unseen, more_unseen=more)

    def with_twice(self, began: Twice | None, now: Twice) -> Beyond:
        """This, with a time it was in two places noted as now, see
        _with_time."""
        twice, more = _with_time(self.twice, self.more_twice, began, now)
        return dataclasses.replace(self, twice=twice, more_twice=more)


def _with_time[T](
    noted: tuple[T, ...], more: int, began: T | None, now: T
) -> tuple[tuple[T, ...], int]:
    """Times noted and how many more, with one noted as now: in the place
    of what it was noted as when it began, where that is noted, a new one
    where it is none. Past MOST_UNSEEN_NOTED of them, a new one is
    counted, and one that was counted stays so."""
    if began in noted:
        return tuple(now if one == began else one for one in noted), more
    if len(noted) < MOST_UNSEEN_NOTED:
        return (*noted, now), more
    return noted, (more + 1 if began is None else more)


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


def length(path: Path) -> int | None:
    """How long a file is, none for one that is not there. Not through a
    link: what is in a transcript's place is the session's to choose."""
    try:
        return path.lstat().st_size
    except OSError:
        return None


def plain_entry(entry: os.DirEntry[str]) -> bool:
    """Whether an entry of a directory is a plain file, not through a
    link."""
    try:
        return entry.is_file(follow_symlinks=False)
    except OSError:
        return False


def directory_entry(entry: os.DirEntry[str]) -> bool:
    """Whether an entry of a directory is a directory, not through a
    link."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def opened_transcript(host: Host, transcript: Path) -> BinaryIO | Unopened:
    """A transcript opened to be read, by each directory from the
    directory of projects on, never through a link, or why it was not:
    one that cannot be opened is not one that is gone (see Unopened).
    One elsewhere as open_plain of files.py opens it."""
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
    """The transcripts not listed now of those that were there as a session
    started (there, see Copier.lengths of copier.py), of sessions and of
    their subagents, and of those of sessions a launcher added to the
    copies of since a time: what a session removed while it ran, also of
    one that ran before it and that it did not write to. Each once, by
    where it was, those of there first in their order: one moved to the
    directory of a worktree is listed there, see copy_path. Removed, moved
    where the launcher does not look, or in a directory that cannot be
    listed, see unread_why."""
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
                (entry.name, plain_entry(entry), directory_entry(entry))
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


def transcript_gone(top: Path, transcript: Path) -> bool:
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
    """From when to when launchers copied a transcript, by their own clock:
    from when one first added to its copies (see _note_first of copier.py)
    to when one last added to them, put one aside or noted what they do not
    hold, by the times of its own files. Of copies made before the first
    was noted, from the earliest of those. None without a copy. What a
    session wrote there was copied in that time, which the session cannot
    move: the times its entries give are its own to write."""
    copy = copy_path(host, transcript)
    return _copied_between(copy, _put_aside_when(copy))


def _copied_between(
    copy: Path, aside: list[tuple[int, Path]]
) -> tuple[float, float] | None:
    """copied_between of the copy of a transcript and those of it put
    aside, see _put_aside_when."""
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


class CopyTimes:
    """When transcripts were last written and from when to when launchers
    copied them (see last_written and copied_between), each read when
    first asked for and kept: for those of many transcripts at once, as
    they were then. A directory of copies is listed once for what was put
    aside, not once for each of its transcripts. Two threads that ask at
    once can both read the same, and keep it alike."""

    def __init__(self, host: Host):
        self._host = host
        self._written: dict[Path, float] = {}
        self._copied: dict[Path, tuple[float, float] | None] = {}
        self._aside: dict[Path, dict[str, list[tuple[int, Path]]]] = {}

    def written(self, transcript: Path) -> float:
        """last_written of a transcript."""
        found = self._written.get(transcript)
        if found is None:
            found = self._written[transcript] = last_written(self._host, transcript)
        return found

    def copied(self, transcript: Path) -> tuple[float, float] | None:
        """copied_between of a transcript."""
        if transcript in self._copied:
            return self._copied[transcript]
        copy = copy_path(self._host, transcript)
        aside = self._aside.get(copy.parent)
        if aside is None:
            aside = self._aside[copy.parent] = put_aside_by_copy(copy.parent)
        found = _copied_between(copy, aside.get(copy.name, []))
        self._copied[transcript] = found
        return found
