"""A transcript next to the launcher's copies of it (see copies.py): what
they have that it no longer does, and what it has that they never did
where it was copied, line by line (see compare), and the lines of a
trace's header that say how far the transcript is to be believed (see
Compared)."""

from __future__ import annotations

import array
import bisect
import itertools
import math
import os
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from ...budget import Budget
from ...files import (
    LINE_LIMIT,
    Unopened,
    digested_lines,
    line_read,
    open_plain,
)
from ...settings import Host
from .copies import (
    MOST_A_SESSION,
    MOST_COPIED,
    Beyond,
    Twice,
    Unseen,
    copy_path,
    length,
    opened_transcript,
    put_aside,
)

# Of a copy and its transcript, as much as is read of each at a time to
# tell whether they hold the same, see _goes_on
CHUNK = 1 << 20
# A transcript of more lines than this, of those that are not blank, is
# not compared with its copies: each has its place held, to be compared
# in order. And of the lines found gone or put in no more is held than
# this, all of them together, as the entries they are once read (see
# held_size), by a comparing that is given no room (see Room): both are
# a session's to make large
MOST_COMPARED = 1_000_000
MOST_GONE_HELD = 256 * 1024 * 1024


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
    # no more of them than there was room for, see Room
    more_gone: int = 0
    # The entries of the lines the transcript has, where its copy holds
    # what it had, that its copy does not have there: put in later, in
    # the place of what was copied or between, or moved from where they
    # were, in the order they are in it
    put_in: list[dict] = field(default_factory=list)
    # How many more lines were put in than the entries of put_in, which
    # holds no more of them than the room gone left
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
    # The times a launcher found it in two places at once while its
    # session ran, and how many more than those, see Twice
    twice: tuple[Twice, ...] = ()
    more_twice: int = 0
    # Why it was not compared with its copies at all, empty when it was:
    # past what a trace may read, see Reading.compared of entries.py
    not_compared: str = ""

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
        short += [*self._unseen_lines(name, it), *self._twice_lines(name, it)]
        if self.not_compared:
            said = (
                f"{name}NOT COMPARED with the launcher's copies, {self.not_compared}:"
                f" what was taken out of {it} or put in is not known"
            )
            return [said, *short]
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
        said = (
            f"{name}NOT SEEN {first_and_more(self.unseen, self.more_unseen)}:"
            f" what the session wrote and took out of {it} then is in no copy"
        )
        return [said]

    def _twice_lines(self, name: str, it: str) -> list[str]:
        """The line of the header that says when a launcher found the
        transcript in two places at once while its session ran, none
        when it never did: the first time, and how many more."""
        if not self.twice:
            return []
        said = (
            f"{name}IN TWO PLACES {first_and_more(self.twice, self.more_twice)}:"
            " the launcher copied one, what was written to the other then is"
            " in no copy"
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
            twice=self.twice + other.twice,
            more_twice=self.more_twice + other.more_twice,
            not_compared=self.not_compared or other.not_compared,
        )


def first_and_more(times: Sequence[Unseen | Twice], more: int) -> str:
    """The first of some times noted next to a copy as a trace says it,
    and how many more there were, those noted and those counted."""
    count = len(times) - 1 + more
    return times[0].said() + (f", and {count} more times" if count else "")


def _held_alone(_entry: dict) -> int:
    """What an entry takes besides what it holds read, where nothing is
    made of it: none."""
    return 0


@dataclass(frozen=True)
class Room:
    """What the entries of the lines found gone or put in may take once
    read, taken from a budget: each what it holds read, a line of small
    values takes dozens of times its length (see held_size), and what
    cost says it takes besides. Once the budget is spent the lines after
    are counted and not held. A comparing of its own, which lets go of
    them before the next, holds them within MOST_GONE_HELD (see alone).
    The reading of a whole holds those of all its transcripts with the
    rest of what it reads, and makes events of them, within its budget,
    see Reading of entries.py."""

    budget: Budget
    cost: Callable[[dict], int] = _held_alone

    @classmethod
    def alone(cls) -> Room:
        """The room of a comparing of its own, see MOST_GONE_HELD."""
        return cls(Budget(math.inf, most_bytes=MOST_GONE_HELD))

    def held(self, line: bytes | None) -> tuple[dict | None, bool]:
        """A line that is not blank as the entry it holds, and whether
        there was room for it, which it then takes. One that holds no
        entry is one too, as that, and so is one too long to be read (see
        line_read). Not read once the budget is spent."""
        if self.budget.spent is not None:
            return None, False
        entry, size = line_read(line)
        if entry and not self.budget.take(size=size + self.cost(entry)):
            return None, False
        return entry, True


def left_uncompared(host: Host, transcript: Path, why: str) -> Compared:
    """A transcript not compared with the launcher's copies of it, for
    why: what is noted next to its copy alone, see Beyond."""
    beyond = Beyond.of(copy_path(host, transcript))
    return Compared(
        copied=True,
        rewritten=len(put_aside(copy_path(host, transcript))) + beyond.rewrites,
        dropped=beyond.dropped,
        no_room=beyond.no_room,
        unseen=beyond.unseen,
        more_unseen=beyond.more_unseen,
        twice=beyond.twice,
        more_twice=beyond.more_twice,
        not_compared=why,
    )


def compare(host: Host, transcript: Path, room: Room | None = None) -> Compared:
    """What the launcher's copies of a transcript have that it no longer
    does, line by line, and what it has that they never did where its
    copy holds what it had: a session that edits its transcript can do
    so in place, without making it shorter, and can put a line in among
    those that were copied, or write the same lines back in another
    order. The copy it is copied to now is compared in order, see
    _gone_from_current, those put aside line by line, see
    _gone_from_aside. One that cannot be read is not one that is gone,
    see opened_transcript: what the copies hold of it is all that is
    known of it, as of one that was removed. The entries of the lines
    found gone or put in are held within room, one of its own without
    (see Room.alone), and the rest counted."""
    copy = copy_path(host, transcript)
    aside = put_aside(copy)
    beyond = Beyond.of(copy)
    found = Compared(
        rewritten=len(aside) + beyond.rewrites,
        dropped=beyond.dropped,
        no_room=beyond.no_room,
        unseen=beyond.unseen,
        more_unseen=beyond.more_unseen,
        twice=beyond.twice,
        more_twice=beyond.more_twice,
    )
    if not any(length(path) for path in [*aside, copy]):
        # Nothing to compare with, the transcript is not read for it: a
        # session can make any number that were never copied
        return found
    opened = opened_transcript(host, transcript)
    room = Room.alone() if room is None else room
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
    room: Room,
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
    room: Room,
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
    room: Room,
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


def _add_gone(found: Compared, line: bytes | None, room: Room) -> None:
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
    room: Room,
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
