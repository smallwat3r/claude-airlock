"""The record the watcher writes, a JSON object per line (see the package),
and what keeps it within its size: the launcher writes its records of a
session from outside the same way, see host_health.py."""

from __future__ import annotations

import enum
import json
import os
import time
from contextlib import suppress
from typing import Protocol

# The record stops at this size, which bounds what a session can make the
# sidecar write
MOST_BYTES = 20 * 1024 * 1024
# Of that, what is kept for the connections and the sockets that wait for
# them, and for how the session is doing, once the processes have used up
# the rest: which process made a connection is what the record is for, and
# a session that starts processes without end must not be rid of it, nor
# of how it was doing then, that way
RESERVED = 4 * 1024 * 1024
# Of that again, what is kept for the record to say that it is full: its
# last line, whichever part filled first
LAST_WORD = 256


# Seconds between two notes that the writer of a record is still there,
# see Note.ALIVE
HEARTBEAT_EVERY = 30.0
# The decimals of a second a line of a record says when it was to,
# rounded, see lined
STAMP_DIGITS = 3


class Note(enum.StrEnum):
    """The notes a record can hold about itself, as the value of "note"
    in a line."""

    # The first line: the watcher got as far as watching
    STARTED = "started"
    # The record reached its size limit. Said aloud too, once, see
    # Watch.note of watcher.py
    FULL = "full"
    # The watcher could not see which process holds a socket
    UNREADABLE = "unreadable"
    # The watcher, or the launcher of a record of its own, is still there:
    # said every HEARTBEAT_EVERY seconds, so that a record that stops being
    # written to for want of one (killed, crashed, a disk full to the end)
    # is told from a session with nothing to note
    ALIVE = "alive"
    # Said aloud alone, as the last of what is said there of connections
    # and their processes, see MOST_ALOUD of watcher.py: the record has
    # the rest
    HUSHED = "hushed"
    # And as the last of what is said there of the programs started, see
    # MOST_ALOUD_STARTED of watcher.py
    STARTS_HUSHED = "starts hushed"
    # Of the files of secrets opened and their processes, see
    # MOST_ALOUD_OPENED there
    OPENED_HUSHED = "opened hushed"
    # And of the sockets that wait for connections and their processes,
    # see MOST_ALOUD_WAITING there
    LISTENERS_HUSHED = "listeners hushed"
    # There were more sockets at once than are kept, see MOST_SOCKETS of
    # tables.py: the processes of the rest were not looked for
    TOO_MANY_SOCKETS = "too many sockets"
    # Lines that could not be written to the record (a full disk, which a
    # session can bring about), said once one can again: how many, from
    # when and until when, see Watch._write of watcher.py
    UNWRITTEN = "unwritten"
    # More files of a kind of secrets ("secret") were seen open than are
    # noted, see MOST_OPENED of rules.py: those past them were not. Said
    # once for each kind, as its bound is reached
    TOO_MANY_OPENED = "too many opened"
    # A process had more descriptors than are looked through, see
    # MOST_DESCRIPTORS of proc.py, with the first that did ("pid"): a
    # socket or a file of secrets it held past them was not seen
    TOO_MANY_DESCRIPTORS = "too many descriptors"
    # More files of secrets were found than are known by what the kernel
    # knows them by, or were in a directory of them than are looked at,
    # see MOST_LINKED and MOST_IN_DIRECTORY of linked.py: one past them
    # that a process held under another name, a hard link or the name it
    # was moved to, was not seen to be one. Said once
    TOO_MANY_FOUND = "too many found"
    # Not the watcher's: the runtime began to tell the launcher what runs
    # in the session, see gvisor.py
    MONITORED = "monitored"
    # Not the watcher's either: the first line of the file it says aloud
    # to, which the launcher writes before it starts the watcher, with the
    # session the file is of ("session"), its project ("project") and when
    # that was ("start"). The file is named by the session's container
    # alone, which the next session takes, see said_aloud of processes.py
    WHOSE = "whose"


def stamped(**said: object) -> str:
    """A line of a record: what is said, and now."""
    return lined(time.time(), said)


def lined(when: float, said: dict) -> str:
    """A line of a record: what is said, and when it was so."""
    return json.dumps({"t": round(when, STAMP_DIGITS), **said}) + "\n"


def stamped_before(when: float) -> float:
    """A time every line said at when or later is stamped after, for
    what reads a record from a time on: rounded, a line said in the same
    half millisecond after it can be stamped before it, and would be
    missed. So can one said up to a millisecond before it be taken in."""
    return round(when, STAMP_DIGITS) - 10.0**-STAMP_DIGITS


class Room:
    """The room a record has, see MOST_BYTES, in two parts: what is not
    reserved (a process, what is on the session's own loopback) leaves
    RESERVED for what is (a connection, a socket others can reach, how the
    session is doing, a word of the watcher's own), a session must not be
    rid of those by what it makes the others fill. The record says
    that it is full when the first part is, and again as its last line
    when the reserved part is too, which a session can fill as well: one
    that ends without a word reads as a session with nothing more to
    note. The launcher's records from outside a session are kept the same
    way, see host_health.py."""

    def __init__(self) -> None:
        self._written = 0
        # Whether the part of what is not reserved is full, and whether
        # all of it is: nothing more is written then
        self._full = False
        self._ended = False
        # The word that the record is full, as it was last given in the
        # place of a line, and whether that line was reserved
        self._word: tuple[str, bool] | None = None

    def fitted(self, line: str, reserved: bool) -> str | None:
        """What to write of a line of a part: the line while there is
        room for it, the word that the record is full in its place once
        that part has filled, and nothing once that was written, see
        took."""
        if self._ended or (self._full and not reserved):
            return None
        most = MOST_BYTES - (LAST_WORD if reserved else RESERVED)
        if self._written + len(line) <= most:
            return line
        word = stamped(note=Note.FULL)
        self._word = word, reserved
        return word

    def took(self, line: str) -> None:
        """Count a line that was written. The word that a part is full
        too: given and not written, on a disk that was full just then, it
        is given again for the next line there is no room for, or the
        record would stop without a word."""
        self._written += len(line)
        word, reserved = self._word or (None, False)
        if line is word:
            self._full, self._ended = True, reserved


class Lines(Protocol):
    """Where the lines of a record go: a LineFile, or a file of text."""

    def write(self, line: str, /) -> object: ...

    def flush(self) -> None: ...


class Unwritten:
    """The lines of a record that could not be written, see write."""

    def __init__(self) -> None:
        # How many since the last that was, and the times of the first and
        # of the last of them
        self._gap: tuple[int, float, float] | None = None

    def write(self, out: Lines, room: Room, line: str) -> None:
        """Write a line to a record with the room it has. One that cannot
        be written (a full disk, which a session can bring about) is
        counted, with when, and what writes goes on: once one can be
        again, a line says how many were not and between which times
        (see Note.UNWRITTEN), ahead of it. A record that would stop at
        the first is one a session could have written no more of, for as
        long as it runs, by filling the disk for a moment. The watcher's
        and the launcher's of a session from outside alike, see
        host_health.py."""
        try:
            self._say(out, room)
            out.write(line)
            out.flush()
        except OSError:
            now = round(time.time(), 3)
            lines, since, _ = self._gap or (0, now, now)
            self._gap = (lines + 1, since, now)
            return
        room.took(line)

    def end(self, out: Lines, room: Room) -> tuple[int, float, float] | None:
        """Say how many lines could not be written, as the last line of a
        record that is over: no line comes after it to bring that. What
        still cannot be said, how many and between which times, none when
        all is."""
        with suppress(OSError):
            self._say(out, room)
        return self._gap

    def _say(self, out: Lines, room: Room) -> None:
        """Write how many lines could not be written, when some could not,
        see write. Raises OSError when it cannot be written either."""
        if self._gap:
            lines, since, until = self._gap
            gap = stamped(note=Note.UNWRITTEN, lines=lines, since=since, until=until)
            out.write(gap)
            out.flush()
            room.took(gap)
            self._gap = None


class Made(enum.Enum):
    """How a LineFile comes by its file, as what it is opened with: made
    when it is not there, made and only where there is none yet, or never
    made, the one another made and gave it, and then never through a
    link: a file that is not there, or a link in its place, is not to be
    written."""

    AS_NEEDED = os.O_CREAT
    NEW = os.O_CREAT | os.O_EXCL
    NEVER = os.O_NOFOLLOW


class LineFile:
    """A file of lines as it is written, a record or what is said aloud:
    each line straight to its file, none held back to be written later,
    which would come out in the middle of another once it could. A line
    that cannot be written whole raises OSError, and what of it did go in
    is ended by the next line that is written, which starts with an end
    of line of its own: the part reads as a line that does not hold up,
    which the reader passes over, and the one after it is whole. Made
    with the given mode as made says: raises OSError when it cannot be,
    or is not to be. Once closed, a line raises ValueError, as it does of
    a closed file, and goes to no other that was given its descriptor
    since."""

    def __init__(
        self, path: str, mode: int = 0o644, made: Made = Made.AS_NEEDED
    ) -> None:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CLOEXEC | made.value
        self._file: int | None = os.open(path, flags, mode)
        # Whether a line was cut short in the file, see write
        self._cut = False

    def write(self, line: str) -> None:
        if self._file is None:
            raise ValueError("a line written to a file that is closed")
        data = ("\n" if self._cut else "").encode() + line.encode()
        while data:
            written = os.write(self._file, data)
            if not written:
                raise OSError("nothing could be written to the file")
            data = data[written:]
            self._cut = True
        self._cut = False

    def flush(self) -> None:
        """Nothing to do, every line is written as it comes."""

    def fileno(self) -> int:
        """Its descriptor, as a file gives it. Once closed, ValueError, as
        of a closed file."""
        if self._file is None:
            raise ValueError("the descriptor of a file that is closed")
        return self._file

    def close(self) -> None:
        """Close it, once: what is closed again is closed already."""
        file, self._file = self._file, None
        if file is not None:
            os.close(file)
