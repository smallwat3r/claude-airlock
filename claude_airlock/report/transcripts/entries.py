"""The entries of the transcript Claude Code keeps of each session in
~/.claude/projects: finding the transcripts, reading one, and what an
entry holds, each value taken with care.

The transcript is written from inside the sandbox, so nothing in it is
trusted here, see events.py: a value is what it should be or it is none,
a count is one a session could reach, a list and a text are bounded."""

from __future__ import annotations

import enum
import functools
import hashlib
import json
import os
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, NamedTuple

from ...budget import Budget
from ...errors import Fatal
from ...events import Who, clean, flat
from ...files import (
    Unopened,
    Unreadable,
    bounded_lines,
    file_id,
    held_object,
    line_read,
    plain_below,
    plain_or_why,
)
from ...projects import listed_transcripts, projects_dir_of, transcript_dirs
from ...recording.transcripts.compared import (
    Compared,
    HeldRoom,
    compare,
    left_uncompared,
)
from ...recording.transcripts.copies import copy_path, copy_rank, length, put_aside
from ...settings import Host
from ..brief import between
from ..worked import Worked
from .kinds import Block, Entry

# The times an entry can say it was written at, as seconds since the
# epoch: any other is not one a session ran at, and not one every
# platform and time zone can show as a date
EARLIEST, LATEST = 86400.0, 2e11
# How many seconds a line of a transcript can be dated before the latest
# line ahead of it, and still be taken as written in that order: Claude
# Code writes the entries of a conversation as they happen, those of the
# transcripts here at most 1.6 s apart from that order (a subagent's
# step written after what was attached ahead of it, the results of its
# calls run side by side, 0.9 s for a call). One dated further back was
# not written when it says, or what came ahead of it was not (see
# written_order): a session can add lines to its transcript, dated as
# it likes. Within it a line is placed where it was written all the
# same, so this is also how far a line dated ahead of when it was
# written moves the lines after it unsaid.
DATED_BACK_WITHIN = 3.0
# And how far after now: further than the clock of a container drifts
# from the host's, as Docker Desktop's can while the Mac sleeps. A time
# further ahead is not one the session has run at yet.
DATED_AHEAD_WITHIN = 3600.0
# What Claude Code writes out of the order of its time, see
# written_order: what the user queued while claude worked, as an entry
# (Entry.QUEUE_OPERATION of kinds.py) and as the attachment it is given
# to the model in
QUEUED_COMMAND = "queued_command"
# What a step of the model read, as the API counts it: not cached, newly
# put in the cache, and read from it
INPUT_TOKENS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
# Of one list a transcript gives (files, names, messages), how much is
# read and shown
MOST_LISTED = 50
# Of a path or a name that is kept to tell a change by
KEPT_WIDTH = 4096
# More than a session could count: a number above it is not a count
MOST_COUNTED = 10**15
# Of a transcript, as much as is read: what the launcher copies of one at
# most (see copies.py). What is said in the place of the rest.
MOST_READ = 512 * 1024 * 1024
NOT_ALL_READ = f"(the rest of the transcript, past {MOST_READ >> 20} MB, was not read)"
# How much of a transcript is read at once for its digest, see read_digest
DIGESTED_AT_ONCE = 1 << 20
# The fewest bytes of a line whose entry is kept from one making to the
# next, see _worked_entry_of. Measured on a conversation of 72 MB of
# transcripts: the entry of a shorter line holds four to six times its
# length and is read again in 2 to 7 microseconds, 7 ms a making for the
# 15% of its lines that are shorter, where keeping those of 200,000 lines
# of a few bytes adds 240 MB to the making and saves no time that shows.
# Twice this would read again its 42% of lines of 1 to 2 KB, 50 ms more.
LEAST_KEPT = 1024
# Nor more of it than takes this much once read, as held_size counts it:
# about what a transcript of MOST_READ takes that Claude Code wrote. A line that is
# not read takes none of it.
MOST_HELD = 2 << 30
NOT_ALL_HELD = "(the rest of the transcript was not read, it holds too much to keep)"
# What is said in the place of the rest of a transcript that the reading of
# all the transcripts of a whole left, with why as its budget says it, see
# Reading
NOT_ALL_TAKEN = "(the rest of the transcript was not read, the reading is {})"
# The kinds of entry whose blocks a walk makes events of, see events_of:
# a prompt or a result, and a reply
OF_BLOCKS = (Entry.USER, Entry.ASSISTANT)
# Of a session id, as much as names it in a line
SHORT_ID = 8
# Of the title of a session, as much as is shown
TITLE_WIDTH = 70
# How Claude Code records a command the user gave it (/model sonnet): its
# name and its arguments in tags. Each is found by where it starts and
# where it then ends, see between
_COMMAND_NAME = ("<command-name>", "</command-name>")
_COMMAND_ARGS = ("<command-args>", "</command-args>")
# What such a command said, when that is all a text holds: what it wrote
# to its output and to its errors, each in tags of its own, and nothing
# between them. Possessive, a text the session made long is gone over once
_COMMAND_OUTPUT = re.compile(
    r"\s*+(?:<local-command-(stdout|stderr)>"
    r"(?:(?!</local-command-\1>).)*+</local-command-\1>\s*+)++",
    re.DOTALL,
)
# A session id as Claude Code makes them, which names its session alone
_WHOLE_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# Of the directories of transcripts that could not be listed, as many as
# are said when none of them could be
MOST_UNLISTED_SAID = 5
# Of the session ids a name clashes with, as many as are said, and as much
# of an id as is shown where it is to be told apart from others, see
# name_clash and ids_apart: a session can name its files as it likes
MOST_CLASHING = 3
ID_SHOWN = 40
# Where a prompt came from, as Claude Code names it in its origin: the
# user's own typing, and what Claude Code made itself, a task that ended
# or fired on its schedule, what the agent that started a subagent tells
# it, a turn it goes on with by itself, what an agent that watches the
# session says. Any other came from outside the session: another session
# (peer), an MCP server (channel), a caller over the network (remote), a
# plugin, a voice call, or what Claude Code could not place.
FROM_USER = "human"
FROM_CLAUDE_CODE = frozenset(
    {
        "task-notification",
        "coordinator",
        "auto-continuation",
        "observer",
        "observer-activity",
    }
)


def session_files(host: Host) -> list[Path]:
    """The project's transcripts, the latest session first, see
    copy_rank. Fatal for none, saying so of a directory of them that
    could not be listed: a session can close one to the launcher, or put
    a link in its place, and what is in it is not none."""
    ranked = functools.partial(copy_rank, host)
    listed = listed_transcripts(host)
    files = sorted(listed.transcripts, key=ranked, reverse=True)
    if not files:
        looked = ", ".join(map(str, transcript_dirs(host)))
        unlisted = [
            f"{flat(str(path))}, {why.value}"
            for path, why in list(listed.unlisted.items())[:MOST_UNLISTED_SAID]
        ]
        if unlisted:
            raise Fatal(
                "no session of this project could be listed, its transcripts"
                f" CANNOT BE READ: {'; '.join(unlisted)}"
            )
        raise Fatal(f"no session recorded for this project (looked in {looked})")
    return files


def sessions_named(files: list[Path], name: str) -> list[Path]:
    """The transcripts whose session id starts with name. A whole id as
    Claude Code makes them names its session alone: a session can leave
    a transcript whose name starts with its own, which could then no
    longer be named. Any other name names every one it is the start of,
    also where it is the whole name of one, for the caller to refuse: a
    session can leave a transcript named as the start of another's id,
    which is what the list and the digest name a session by, to be taken
    for that one."""
    if _WHOLE_ID.fullmatch(name):
        whole = [path for path in files if path.stem == name]
        if whole:
            return whole
    return [path for path in files if path.stem.startswith(name)]


def name_clash(found: list[Path], name: str) -> str:
    """What is said of a name that is the whole id of one session and the
    start of another's, of the transcripts it names (found, see
    sessions_named), empty for one that is not: which they are, the first
    so many, and how to name one. A session can leave a transcript named
    as the start of another's id, as the list and the digest name a
    session, to be taken for that one."""
    ids = list(dict.fromkeys(path.stem for path in found))
    if name not in ids or len(ids) < 2:
        return ""
    shown = ", ".join(flat(one)[:ID_SHOWN] for one in ids[:MOST_CLASHING])
    more = f", and {len(ids) - MOST_CLASHING} more" if len(ids) > MOST_CLASHING else ""
    return (
        f"{flat(name)[:ID_SHOWN]} is the id of one session and the start of"
        f" another ({shown}{more}): name the one meant by more of its id, see"
        " claude-airlock --trace list"
    )


def ids_apart(files: list[Path]) -> dict[Path, str]:
    """As much of the session id of each transcript as tells it apart
    from those of the others, for a list of them: the first SHORT_ID
    characters, or more where another starts the same, up to ID_SHOWN. A
    session can name a transcript as the start of another's id, the two
    are then shown as far as they differ, the shorter whole. By their ids
    in order, each next to those it is most like."""
    ids = sorted({path.stem for path in files})
    needed: dict[str, int] = {}
    for at, one in enumerate(ids):
        alike = [
            _common(one, other) for other in (ids[at - 1 : at] + ids[at + 1 : at + 2])
        ]
        needed[one] = min(max([SHORT_ID - 1, *alike]) + 1, len(one), ID_SHOWN)
    return {path: flat(path.stem[: needed[path.stem]]) for path in files}


def _common(one: str, other: str) -> int:
    """How long the start the two have in common is."""
    length = 0
    for mine, theirs in zip(one, other, strict=False):
        if mine != theirs:
            break
        length += 1
    return length


def short_id(path: Path) -> str:
    """The start of the session id of a transcript, enough to name the
    session in a line and to --trace."""
    return flat(path.stem)[:SHORT_ID]


class TranscriptRead(NamedTuple):
    """The entries read of a transcript, and whether that is all of it:
    said by the reading, which no entry the session writes can say."""

    entries: list[dict]
    whole: bool


def read_transcript(path: Path, most: int | None = None) -> TranscriptRead:
    """The transcript's entries, none for one that cannot be read. Of one
    longer than MOST_READ, or that holds more than MOST_HELD once it is
    read, those of its start, then an entry that says the rest was not
    read, and it is not read whole: a session can make its transcript as
    long as the disk, and all of it is held here, a line of a few bytes
    as an entry of hundreds. With most, those of its first so many bytes
    and no word of the rest, for what only asks how it starts. Of one
    of the transcripts of a whole, a trace or what is said as a session
    ends, see Reading: what bounds one does not bound them all."""
    file = _opened(path)
    if file is None:
        return TranscriptRead([], True)
    with file:
        read, _ = _entries_in(file, most)
    return read


def _opened(path: Path) -> BinaryIO | None:
    """A transcript opened to be read, none for one that cannot be: by
    each directory from the directory of projects it was listed in on,
    never through a link (see projects_dir_of), one elsewhere as
    open_plain opens it."""
    top = projects_dir_of(path)
    opened = plain_or_why(path) if top is None else plain_below(top, path)
    return None if isinstance(opened, Unopened) else opened


def read_entries(path: Path, most: int | None = None) -> list[dict]:
    """The entries of a transcript, see read_transcript."""
    return read_transcript(path, most).entries


def read_digest(path: Path, most: int) -> tuple[str, int] | None:
    """What tells what read_transcript reads of a transcript from all
    else it could hold, whatever its length and times say: a digest of
    its first MOST_READ bytes, opened as it opens one, with how many
    bytes those are. A session can write its transcript over in place
    and put its times back. Empty, of none, for one that cannot be
    opened, and none for one that holds more than most of those, which
    is as far as it is read."""
    file = _opened(path)
    if file is None:
        return "", 0
    digest = hashlib.sha256()
    # One byte past most tells one that holds more
    limit = min(MOST_READ, most + 1)
    read = 0
    with file:
        while read < limit and (
            piece := file.read(min(limit - read, DIGESTED_AT_ONCE))
        ):
            digest.update(piece)
            read += len(piece)
    return None if read > most else (digest.hexdigest(), read)


def entries_with(path: Path, text: str, most: int) -> list[dict]:
    """The entries of a transcript whose line holds a text, as JSON
    writes it, the first so many: for what is after the entries of one
    call, read in a transcript that can be as long as the disk. The
    others are passed over unread and not held, and so is what is past
    MOST_READ, as read_transcript does. Which of them is the one asked
    for is the caller's to check, a text can be in any entry."""
    file = _opened(path)
    if file is None:
        return []
    # As Claude Code writes it, which escapes no letter of another script
    sought = json.dumps(text, ensure_ascii=False)[1:-1].encode()
    found: list[dict] = []
    with file:
        for line in _lines_from(file, 0):
            if line is not None and sought in line:
                entry, _ = _entry_of(line)
                if entry:
                    found.append(entry)
                    if len(found) >= most:
                        break
            if file.tell() >= MOST_READ:
                break
    return found


def _lines_from(file: BinaryIO, start: int) -> Iterator[bytes | None]:
    """The lines of an open transcript as bounded_lines has them, those
    after the one the byte before start is in."""
    if not start:
        return bounded_lines(file)
    file.seek(start - 1)
    lines = bounded_lines(file)
    # The rest of the line the byte before start is in, which is no more
    # than its end where start is where a line begins
    next(lines, None)
    return lines


def _entry_of(line: bytes | None) -> tuple[dict | None, int]:
    """The entry a line read of a transcript holds, see line_read, with
    what it takes once read. A last line may be half written by a
    running session, and is none until it is whole."""
    if line is not None and not line.endswith(b"\n"):
        entry, takes = held_object(line)
        return entry, takes if entry else 0
    return line_read(line)


def _worked_entry_of(
    line: bytes | None, worked: Worked[bytes, tuple[dict | None, int]] | None
) -> tuple[dict | None, int]:
    """The entry a line holds, see _entry_of, as it was read before when
    it is kept in worked, by the digest of its bytes, which a session
    cannot make two lines share. The same entry, not one like it: of a
    line that is as it was, the next making of a running session's trace
    takes what the last one was given. So whatever reads an entry leaves
    it as it is, its blocks and all it holds (no setdefault, no value put
    in the place of another), or the next trace would differ from one
    made anew, as nothing says. Of a line shorter than LEAST_KEPT, read
    anew each time: keeping it would cost more than it saves."""
    if worked is None or line is None or len(line) < LEAST_KEPT:
        return _entry_of(line)
    return worked.of(hashlib.sha256(line).digest(), lambda: _entry_of(line))


def _entries_in(
    file: BinaryIO,
    most: int | None = None,
    budget: Budget | None = None,
    start: int = 0,
    worked: Worked[bytes, tuple[dict | None, int]] | None = None,
    made: EventsMade | None = None,
) -> tuple[TranscriptRead, bool]:
    """The entries of an open transcript as read_transcript has them, of
    the lines after the one the byte before start is in, with whether
    the budget left some unread. With a budget each line takes from it
    what it holds once read (see held_size), or how far the reading went
    past it when that is more, of one too long to hold that is read
    through all the same, and what the events its entry is made into
    take, as made counts them: once that would spend it, an entry says
    the rest was not read and why, see NOT_ALL_TAKEN. The entry of each
    line as worked has it, see _worked_entry_of."""
    entries: list[dict] = []
    held = 0
    limit = start + (MOST_READ if most is None else min(most, MOST_READ))
    lines = _lines_from(file, start)
    at = file.tell()
    for line in lines:
        entry, takes = _worked_entry_of(line, worked)
        held += takes
        if held > MOST_HELD:
            entries.append(Unreadable(NOT_ALL_HELD))
            return TranscriptRead(entries, False), False
        moved, at = file.tell() - at, file.tell()
        events = made.taken(entry) if made and entry else 0
        if budget is not None and not budget.take(size=max(moved, takes) + events):
            entries.append(Unreadable(NOT_ALL_TAKEN.format(budget.said())))
            return TranscriptRead(entries, False), True
        if entry:
            entries.append(entry)
        if file.tell() >= limit:
            if most is not None:
                return TranscriptRead(entries, False), False
            if file.read(1):
                entries.append(Unreadable(NOT_ALL_READ))
                return TranscriptRead(entries, False), False
            break
    return TranscriptRead(entries, True), False


@dataclass(frozen=True)
class EventsMade:
    """What a reading whose entries are made into events takes from its
    budget for those, over what each line holds read (see Reading): held
    for each event, and the kinds of block a walk makes an event of,
    those of BLOCK_READERS of transcript.py, see events_of."""

    held: int
    kinds: frozenset[str]

    def taken(self, entry: dict) -> int:
        """What the events a walk makes of an entry take, see events_of."""
        return self.held * events_of(entry, self.kinds)


def events_of(entry: dict, kinds: frozenset[str]) -> int:
    """About how many events a trace makes of an entry: one for each
    block of its message of one of those kinds, one for an entry of
    none. A walk reads the blocks of the entries of OF_BLOCKS alone, by
    their kind, as _untold_kind of transcript.py tells them, and makes
    nothing of the rest of what a message holds: a line of a million {}
    is to take from a budget what it holds read, not a million events.
    Every line read is counted, in one pass over its blocks."""
    content = message_content(entry)
    if not isinstance(content, list) or entry.get("type") not in OF_BLOCKS:
        return 1
    told = (block.get("type") for block in content if isinstance(block, dict))
    return max(1, sum(isinstance(kind, str) and kind in kinds for kind in told))


class Taken(NamedTuple):
    """A transcript as the reading of a whole took it, see Reading: its
    entries, whether that is all of it, and whether the budget of the
    reading left some of it unread, said by the reading as whole is."""

    entries: list[dict]
    whole: bool
    cut: bool = False


class Reading:
    """The reading of all the transcripts of one whole, a trace or what
    is said as a session ends, under one budget, see budget.py. A bound
    on each transcript does not bound them all: a session can make as
    many as Claude Code lets it have, each written to take many times
    its length once read, or each another name of one file, as many
    gigabytes held as there are names of a few megabytes on disk. So
    each line takes from the budget (see _entries_in), and so does the
    comparing of a transcript with the launcher's copies of it, and each
    file is read once, by its device and inode: another name of a file
    read already holds the same entries. Claude Code gives a transcript
    one name.

    It counts what it left out: the transcripts it did not read at all
    for the budget (left, see compared), those it read in part (cut),
    and the names of a file read before (again).

    With worked, the entry of a line read before is taken as it was
    read, see _worked_entry_of: each line takes from the budget all the
    same. With made, each line takes too what the events its entry is
    made into take (see EventsMade), for a reading that makes them: what
    a line holds read does not bound them, a line of many small blocks
    is made into as many events, each of which takes more than its part
    of the line. And so do the lines the comparing finds gone or put in,
    which such a reading holds and makes events of too, see _compare."""

    def __init__(
        self,
        budget: Budget,
        worked: Worked[bytes, tuple[dict | None, int]] | None = None,
        made: EventsMade | None = None,
    ) -> None:
        self.budget = budget
        self._worked = worked
        self._made = made
        self._files: set[tuple[int, int]] = set()
        self.left = 0
        # Those read in part, see cut
        self._cut: set[Path] = set()
        self.again = 0

    @property
    def cut(self) -> int:
        """How many transcripts it read in part, each once: of their
        lines, or of what their copies hold that they no longer do."""
        return len(self._cut)

    def said(self) -> str:
        """Why it read some in part, see Budget.said: its budget was spent,
        or, with some left, what lines changed since they were copied may
        take of it, see _compare. Empty while it read all."""
        if self._cut and self.budget.spent is None:
            return (
                "past what lines changed since they were copied may take of"
                f" its limit of {self.budget.bytes_said()}"
            )
        return self.budget.said()

    def compared(self, host: Host, path: Path) -> Compared | None:
        """A transcript next to the launcher's copies of it, see compare,
        once what that reads is taken from the budget: the copies, and
        the transcript where there are any, which it is read again to be
        compared with. What it holds of them is taken as it is held, see
        _compare. Where what it reads is more than is left of the budget,
        not compared and said so, see left_uncompared, the budget left as
        it is, for the transcript to be read within it: a session can
        make its transcript as long as it likes, a hole takes no room on
        the disk, and nothing of its trace would be shown. None once the
        budget is spent: nothing of it is then compared, and it is not to
        be read either, what comes after the point the budget is spent at
        is left out whole."""
        if self.budget.spent is None:
            copy = copy_path(host, path)
            copies = sum(length(one) or 0 for one in (*put_aside(copy), copy))
            size = (length(path) or 0) if copies else 0
            if not self.budget.fits(copies + size):
                why = (
                    "it and the copies are past the limit of"
                    f" {self.budget.bytes_said()} of what is read"
                )
                return left_uncompared(host, path, why)
            if self.budget.take(size=copies + size):
                return self._compare(host, path)
        self.left += 1
        return None

    def _compare(self, host: Host, path: Path) -> Compared:
        """A transcript next to the launcher's copies of it, see compare.
        Of a reading that makes events, the entries of the lines found
        gone or put in take from the budget what they hold read and what
        the events made of them take, as the lines of a transcript do:
        such a reading holds them with all else it reads, of every
        transcript, a few megabytes of copies can be made into gigabytes
        of events, and a session has up to a thousand subagents. Those
        past the budget are counted, and the transcript is one read in
        part. They take no more than half of what is left of it: the
        transcript's own lines are read after them, and lines a session
        wrote late and removed are not to crowd out those it kept from
        before. Of a reading that makes none, as what is said as a session
        ends reads one transcript at a time and lets go of each, they are
        held within a room of the comparing's own, see HeldRoom.alone."""
        if self._made is None:
            return compare(host, path)
        left = self.budget.bytes_left()
        share = self.budget if left is None else self.budget.short_of(left // 2)
        found = compare(host, path, HeldRoom(share, self._made.taken))
        if found.more_gone or found.more_put_in:
            self._cut.add(path)
        return found

    def transcript(self, path: Path, start: int = 0) -> Taken:
        """The entries of a transcript as read_transcript has them, of
        the lines after the one the byte before start is in (all of them
        without), within the budget. No entries of a name of a file read
        already, which are told under the name it was read by (see
        again), and that is all there is of it."""
        file = _opened(path)
        if file is None:
            return Taken([], True)
        with file:
            this = file_id(os.fstat(file.fileno()))
            if this in self._files:
                self.again += 1
                return Taken([], True)
            self._files.add(this)
            read, cut = _entries_in(
                file,
                budget=self.budget,
                start=start,
                worked=self._worked,
                made=self._made,
            )
        if cut:
            self._cut.add(path)
        return Taken(read.entries, read.whole, cut)


def counted(value: object) -> int | None:
    """A count a transcript gives, none for what is not one."""
    if type(value) is not int or not 0 <= value <= MOST_COUNTED:
        return None
    return value


def measured(value: object) -> float | None:
    """A count, a cost or a length of time Claude Code gives, in a
    transcript or to a chat, none for what is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    # Not a number and the infinities are not within it either
    return float(value) if 0 <= value <= MOST_COUNTED else None


def seconds(value: object) -> float | None:
    """Milliseconds a transcript gives as seconds, none for what is not
    a length of time."""
    spent = measured(value)
    return None if spent is None else spent / 1000


def kept(value: object) -> str:
    """A text as it is kept to tell a change by, empty for what is none."""
    return value[:KEPT_WIDTH] if isinstance(value, str) else ""


def every(value: object) -> list:
    """A list a transcript gives, empty for what is none."""
    return value if isinstance(value, list) else []


def listed(value: object) -> list:
    """The start of a list a transcript gives, empty for what is none."""
    return every(value)[:MOST_LISTED]


def claude_of(entry: dict) -> Who:
    """Which of the two an entry of the model's side is of: a subagent,
    whose entries Claude Code marks, or claude itself."""
    return Who.AGENT if entry.get("isSidechain") else Who.CLAUDE


def local_time(entry: dict) -> datetime | None:
    stamp = entry.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        when = datetime.fromisoformat(stamp)
        # Both can fail on a date too far from now for the platform
        if not EARLIEST <= when.timestamp() <= LATEST:
            return None
        return when.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


class Dated(enum.Enum):
    """How the time a line of a transcript gives stands to the lines
    ahead of it, see written_order."""

    IN_ORDER = "in order"
    # Before the latest line ahead of it, by more than DATED_BACK_WITHIN
    BACK = "back"
    # After now, by more than DATED_AHEAD_WITHIN
    AHEAD = "ahead"


class Dating(NamedTuple):
    """When a line of a transcript is dated, next to the lines ahead of
    it, see written_order."""

    # The time it gives, none for none
    stamp: datetime | None
    # That time, or that of the line before it where it gives none, as a
    # walk of the transcript dates its events (see Walk): 0 before any
    when: float
    # The latest time of the lines ahead of it that are in order, none
    # before the first
    ahead: float | None
    dated: Dated
    # Whether it is what the user queued while claude worked, as it is
    # given to the model, which Claude Code dates back itself
    queued: bool = False


def _queued(entry: dict) -> bool:
    """Whether a line is what was queued while claude worked, as it is
    given to the model with the next result, dated when it was queued: a
    prompt the user typed, a task that ended, what came from outside
    meanwhile, see typed_while_working of told.py."""
    given = entry.get("attachment") if entry.get("type") == Entry.ATTACHMENT else None
    return isinstance(given, dict) and given.get("type") == QUEUED_COMMAND


def written_order(
    entries: Iterable[dict], now: float | None = None
) -> Iterator[Dating]:
    """How each line of a transcript is dated, in the order of its lines.
    A transcript is the session's to add to, with lines dated as it
    likes: two written last and dated back would pass for what was done
    then, and one dated decades away for a session that ran all that
    time. A line is in order where it is dated no more than
    DATED_BACK_WITHIN before the latest of those ahead of it, and not
    more than DATED_AHEAD_WITHIN after now, else it is dated back or
    ahead (see Dated), and its time is not where it is in the order. One
    without a time of its own is dated as the line before it, as a walk
    of the transcript dates its events.

    Claude Code writes two kinds of line out of the order of their times,
    which take no part in what is ahead of the next: what the user typed
    while claude worked, as it was queued (Entry.QUEUE_OPERATION, dated
    then, ahead of the lines of the step being written), and as it is given
    to the model with the next result (see _queued), dated back to when it
    was typed. The second is said to be."""
    after = (time.time() if now is None else now) + DATED_AHEAD_WITHIN
    latest: float | None = None
    before = Dating(None, 0.0, None, Dated.IN_ORDER)
    for entry in entries:
        stamp = local_time(entry)
        if stamp is None:
            # Dated as the line before it, and standing as that does
            yield before._replace(stamp=None)
            continue
        when = stamp.timestamp()
        dated = Dated.IN_ORDER
        if when > after:
            dated = Dated.AHEAD
        elif latest is not None and when < latest - DATED_BACK_WITHIN:
            dated = Dated.BACK
        queued = _queued(entry)
        before = Dating(stamp, when, latest, dated, queued)
        yield before
        takes_part = not queued and entry.get("type") != Entry.QUEUE_OPERATION
        if dated is Dated.IN_ORDER and takes_part:
            latest = when if latest is None else max(latest, when)


def entry_times(entries: list[dict]) -> list[datetime]:
    """When each entry that says so was written, in order: of those of a
    transcript in the order of its lines, not the time of one dated back
    or ahead (see written_order). Not the first and the last either, one
    dated within DATED_BACK_WITHIN before those ahead of it is in order.
    Of several transcripts one after the other, one dated before the end
    of those ahead of it is left out as well, which takes neither the
    earliest nor the latest from them."""
    return [
        dating.stamp
        for dating in written_order(entries)
        if dating.stamp and dating.dated is Dated.IN_ORDER
    ]


def message_content(entry: dict) -> object:
    """The content of the message of a user or assistant entry as it is
    written: a string, a list of blocks, or what the session put there
    instead. None for an entry without a message."""
    message = entry.get("message")
    return message.get("content") if isinstance(message, dict) else None


def text_blocks(content: object) -> object:
    """Of the content of a prompt, which is a string or a list of blocks,
    what is its text: a string as it is, of a list its text blocks alone
    and none of a result of a call. Anything else as it is, it holds no
    text, see block_text."""
    if not isinstance(content, list):
        return content
    return [
        block
        for block in content
        if isinstance(block, dict) and block.get("type") == Block.TEXT
    ]


def content_blocks(entry: dict) -> list[dict]:
    """The content of a user or assistant entry as blocks, a prompt typed
    as plain text becoming one text block."""
    content = message_content(entry)
    if isinstance(content, str):
        return [{"type": Block.TEXT, "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def block_text(content: object) -> str:
    """The text of a tool result, which is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = (b.get("text", "") for b in content if isinstance(b, dict))
        return "\n".join(part for part in parts if isinstance(part, str) and part)
    return ""


def call_input(block: dict) -> dict:
    tool_input = block.get("input")
    return tool_input if isinstance(tool_input, dict) else {}


# Of what an origin names as having sent a prompt, the first there is
SENDERS = ("from", "server", "name", "hostName", "callerSessionId")
# The kind of an origin that is not one
NO_KIND = "?"


class Origin(NamedTuple):
    """Where a prompt came from, as the origin Claude Code gives it says
    (see FROM_USER): its kind, and who it names as having sent it, empty
    when it names none. An entry without an origin is the user's."""

    kind: str = FROM_USER
    sender: str = ""

    @property
    def users(self) -> bool:
        return self.kind == FROM_USER

    @property
    def claude_codes(self) -> bool:
        """Whether Claude Code made it itself."""
        return self.kind in FROM_CLAUDE_CODE

    @property
    def outside(self) -> bool:
        """Whether it came from outside the session, neither the user's
        nor Claude Code's own: what Claude Code does not name is that."""
        return not self.users and not self.claude_codes


def origin_of(given: dict) -> Origin:
    """Where the prompt of an entry or of a queued command came from.
    One whose origin is no object with a kind is of no kind there is,
    and so from outside: Claude Code writes none such."""
    origin = given.get("origin")
    if origin is None:
        return Origin()
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if not isinstance(kind, str) or not kind:
        return Origin(NO_KIND)
    named = (origin.get(key) for key in SENDERS)
    sender = next((name for name in named if isinstance(name, str) and name), "")
    return Origin(kept(kind), kept(sender))


# What Claude Code writes in the user's name when a turn was stopped, each
# as a text of its own, as Claude Code 2.1.326 has them: the user stopped
# it (Esc), while a tool ran or not, or the session or what ran it ended,
# which no one asked for. None of them is something the user asked.
INTERRUPTED_BY_USER = frozenset(
    {"[Request interrupted by user]", "[Request interrupted by user for tool use]"}
)
INTERRUPTS = INTERRUPTED_BY_USER | {
    (
        "[Request interrupted: the session ended before this agent finished."
        " Nobody asked it to stop.]"
    ),
    (
        "[Request interrupted: the system running this conversation stopped"
        " before this turn finished. Nobody asked to stop this turn.]"
    ),
}


def is_compact_summary(entry: dict) -> bool:
    """Whether an entry is the summary Claude Code puts before the model
    of a conversation it compacted: in the user's name and without
    isMeta, though the model wrote it, of all it had read."""
    return entry.get("type") == Entry.USER and bool(entry.get("isCompactSummary"))


def _is_as_the_users(entry: dict) -> bool:
    """Whether an entry is written as what the user asked is: not what
    Claude Code marks as its own, the summary of a compaction among it,
    not what came from outside the session (see origin_of), and not what
    a subagent is asked, which is in the call that started it."""
    return (
        entry.get("type") == Entry.USER
        and not entry.get("isMeta")
        and not entry.get("isSidechain")
        and not is_compact_summary(entry)
        and origin_of(entry).users
    )


def said_by_command(entry: dict) -> str | None:
    """What a command of Claude Code's said (/compact), in its tags, when
    an entry is written as the user's and is that alone: Claude Code
    records some commands so, and others in an entry of the system. None
    for any other entry, a prompt that holds more than the tags too."""
    content = message_content(entry)
    if not isinstance(content, str) or not _is_as_the_users(entry):
        return None
    return content if _COMMAND_OUTPUT.fullmatch(content) else None


def is_prompt(entry: dict) -> bool:
    """Whether an entry is something the user asked, see
    _is_as_the_users, and not what a command they gave said, see
    said_by_command. Of its text blocks, not one that says a turn was
    stopped, see interrupt_of."""
    return _is_as_the_users(entry) and said_by_command(entry) is None


def interrupt_of(block: dict) -> str | None:
    """What a text block of the user's side says of a turn that was
    stopped, when it is one of INTERRUPTS, none for any other: one that
    only starts as those do is a prompt like any."""
    text = block.get("text")
    if block.get("type") != Block.TEXT or not isinstance(text, str):
        return None
    return text if text in INTERRUPTS else None


def is_told(entry: dict) -> bool:
    """Whether an entry of the user's side is a prompt that did not come
    from the user, of the session or of a subagent: one with an origin
    that is not theirs. Not what Claude Code puts in their name without
    one, which is no prompt (a caveat, what a skill holds)."""
    return entry.get("type") == Entry.USER and not origin_of(entry).users


def given_by_call(entry: dict) -> str | None:
    """The id of the call an entry of the user's side was given the model
    by, besides the result of that call: what the Skill tool gives, the
    content of the skill, which Claude Code puts in the user's name with
    isMeta after the result and ties to the call. None for any other
    entry, and for one whose id is no text."""
    if entry.get("type") != Entry.USER or not entry.get("isMeta"):
        return None
    if is_compact_summary(entry) or not origin_of(entry).users:
        return None
    call = entry.get("sourceToolUseID")
    return call if isinstance(call, str) and call else None


def tool_calls(entries: list[dict]) -> list[tuple[dict, dict]]:
    """Every tool call with the entry it is in, in order."""
    return [
        (entry, block)
        for entry in entries
        if entry.get("type") == Entry.ASSISTANT
        for block in content_blocks(entry)
        if block.get("type") == Block.TOOL_USE
    ]


def calls_issued(entries: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Each tool call and the entry it is in, by its id."""
    return {
        str(block.get("id")): (entry, block) for entry, block in tool_calls(entries)
    }


def every_result(entries: list[dict]) -> list[tuple[dict, dict]]:
    """Every tool result with the entry it is in, in order. All of
    them, a call can be given any number: what is counted of results is
    counted here, where a line added to a transcript takes nothing from
    it."""
    return [
        (entry, block)
        for entry in entries
        if entry.get("type") == Entry.USER
        for block in content_blocks(entry)
        if block.get("type") == Block.TOOL_RESULT
    ]


def tool_results(entries: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Each tool result and the entry it is in, by the id of its call:
    the last of them when a call has several, see every_result for what
    is to count each."""
    return {
        str(block.get("tool_use_id")): (entry, block)
        for entry, block in every_result(entries)
    }


def prompts(entries: list[dict]) -> list[str]:
    """The text of each prompt the user gave, see is_prompt. Not of a
    block whose text is no text: the transcript is the session's to
    write, and what is made of a prompt takes it for one."""
    texts = (
        block.get("text", "")
        for entry in entries
        if is_prompt(entry)
        for block in content_blocks(entry)
        if block.get("type") == Block.TEXT and interrupt_of(block) is None
    )
    return [text for text in texts if isinstance(text, str)]


def typed_command(text: str) -> str | None:
    """A prompt that is a command of Claude Code's as the user typed it
    (/model opus), none for any other: a command is recorded as its name
    and its arguments in tags."""
    if not text.lstrip().startswith("<command-"):
        return None
    name = between(text, *_COMMAND_NAME)
    if name is None:
        return None
    args = between(text, *_COMMAND_ARGS) or ""
    return f"{name.strip()} {args.strip()}".strip()


def as_typed(text: str) -> str:
    """A prompt as the user typed it: a command of Claude Code's as its
    name and arguments (see typed_command), anything else as it is."""
    command = typed_command(text)
    return text if command is None else command


def first_prompt(entries: list[dict]) -> str | None:
    """The first prompt the user gave that is no command of Claude
    Code's, else the first command as typed, none for no prompt: a
    command sets the session up (/effort high, /clear) and says nothing
    of what it is about."""
    asked = prompts(entries)
    told = next((text for text in asked if typed_command(text) is None), None)
    return as_typed(asked[0]) if told is None and asked else told


def title(entries: list[dict]) -> str:
    """Claude's own title for the session, else the start of its first
    prompt, see first_prompt."""
    titles = [e.get("aiTitle") for e in entries if e.get("type") == Entry.AI_TITLE]
    first = first_prompt(entries)
    text = titles[-1] if titles else "(no prompt)" if first is None else first
    lines = clean(text).strip().splitlines() or [""]
    return lines[0][:TITLE_WIDTH]


# What Claude Code names the model of a message it wrote itself, an error
# of the API say, no model's answer
SYNTHETIC = "<synthetic>"


def model_of(entry: dict) -> str | None:
    """The model that wrote an entry of Claude's, as the entry names it,
    none for one that names none or that Claude Code wrote itself."""
    message = entry.get("message")
    if entry.get("type") != Entry.ASSISTANT or not isinstance(message, dict):
        return None
    model = message.get("model")
    return model if isinstance(model, str) and model and model != SYNTHETIC else None


def step_of(entry: dict) -> str | None:
    """The step of the model an entry of Claude's is part of, by its id,
    none for an entry that names none. A step is one answer of the
    model: what it thought, said and called before it was given results.
    Each of those is an entry of its own."""
    message = entry.get("message")
    if entry.get("type") != Entry.ASSISTANT or not isinstance(message, dict):
        return None
    step = message.get("id") or entry.get("requestId")
    return step if isinstance(step, str) else None


def step_usage(entry: dict) -> tuple[str, dict] | None:
    """The step an entry of Claude's is part of (see step_of) and what
    the API said that step used, none for an entry without: each entry
    of a step repeats the usage of the whole step."""
    step = step_of(entry)
    usage = entry["message"].get("usage") if step else None
    return (step, usage) if step and isinstance(usage, dict) else None


def tokens(usage: object, kind: str) -> int:
    """A count of tokens in what the API said was used, 0 without one."""
    count = usage.get(kind) if isinstance(usage, dict) else None
    return counted(count) or 0


def step_tokens(usage: dict) -> dict[str, int]:
    """What a step used, under the names the API has for it: the tokens
    it wrote, how many of those thinking, and the ones it read, which is
    the whole conversation so far, as those not cached, those newly put
    in the cache and those read from it."""
    return {
        "output_tokens": tokens(usage, "output_tokens"),
        "thinking_tokens": tokens(
            usage.get("output_tokens_details"), "thinking_tokens"
        ),
        **{kind: tokens(usage, kind) for kind in INPUT_TOKENS},
    }


def unreadable_lines(entries: list[dict]) -> int:
    """How many of the lines entries were read from cannot be read, see
    Unreadable of files.py: not an entry a session wrote to say so."""
    return sum(isinstance(entry, Unreadable) for entry in entries)
