"""The launcher's state directory, $XDG_STATE_HOME/claude-airlock: where
each thing it keeps is, and the one way each kind of it is locked, written
and read.

Launchers of one project and of several work there at once, and none of
it is a session's to write but for what is mounted into one (see
State.top). What is kept there is of three kinds:

  Lines     a record of JSON lines, a note at a time, the latest kept.
            Of a project, in a file of its own, or of every project.
  Document  one JSON object, read, changed and written whole.
  Lock      what one launcher at a time does, whatever it is done to.

Each is locked by a file of its own next to it, which is never removed:
one that is removed could be locked by two. What is written there is
written whole under another name and then given its own (see
write_whole), or added a line at a time, whole or not at all (see
append_line), never cut short in place. A record that cannot be read is
not one that is not there: Lines read as none and say why when asked
(see Lines.unread), a Document says why (see Unread), and one that
cannot be read is set aside, not written over (see Document.set_aside).

What sessions are given, and what the launcher claims while it runs (the
name of a session, the use of a proxy), are directories here too, see
the properties of State. Each says what the dashboard's container, which
is given the state directory read-only, has of it, see Seen."""

from __future__ import annotations

import contextlib
import enum
import json
import math
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

from .files import (
    Unopened,
    append_line,
    bounded_lines,
    json_object,
    lock_within,
    locked,
    plain_or_why,
    private_dir,
    stamp_settled,
    stat_stamp,
    write_whole,
)
from .paths import project_slug

# What the file that locks a record is called, after the record's name
LOCKED = ".lock"
# What a Document that cannot be read is set aside as, after its name and
# before when, see Document.set_aside
SET_ASIDE = ".unreadable-"
# Where each project's records of Lines are, a directory for each
RECORDS = "records"
# The name of each project's record of how its sessions were started, see
# State.starts: the dashboard looks for it in every directory of RECORDS
STARTS_FILE = "session-starts.jsonl"
# The longest line a record of Lines is written or read with. Well past
# the longest note (LONGEST_NOTE of recording/notes.py) with the path of
# its project, as JSON escapes it
LONGEST_LINE = 64 << 10
# In each line of a record of Lines, when it was added by the launcher's
# clock, to the millisecond
T = "t"
# What the line a record of Lines starts with once it let go of its
# oldest holds: how many it let go of in all. Its time is that of the
# latest of them, see Lines.let_go. And, where it last let go of them by
# their age, the days it kept
LET_GO = "let_go"
LET_GO_DAYS = "days"
# What a line is stamped to: the millisecond
STAMP_PER_SECOND = 1000
# The seconds of a day, by which what sessions left is kept (see
# State.kept_from)
DAY = 86400
# What the check of a session that has yet to run is kept as, see
# PendingCheck of sandbox/check/tamper.py
PENDING_CHECK = ".json"


def stamped(when: float) -> float:
    """A time as a line is stamped with it: down to the millisecond. A
    record read from some time is read from that time stamped so: a line
    written in the same millisecond after it is stamped before it, and
    would be missed."""
    return math.floor(when * STAMP_PER_SECOND) / STAMP_PER_SECOND


def stamp_now() -> float:
    """The time a line is stamped with: to the millisecond, and never
    past now. Rounded, it could be up to half of one later than a time
    read right after it, and a line asked for up to that time missed."""
    return stamped(time.time())


# How much of a record of Lines is read at a time as its lines are
# counted, see Lines.add
COUNTED_AT_ONCE = 1 << 20
# How a record of Lines is opened to let go of its oldest lines by their
# age: never through a link, a record of the launcher's is none
_READ_RECORD = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
# How long past the days kept the oldest line of a record of Lines waits
# for those after it to go together, at most, see Lines.let_go_of_older:
# a record noted to every day would otherwise be written anew at every
# launch, for the few lines that got old since the last
LINES_WAIT = DAY
# And at most this part of the days kept, where that is less
LINES_WAIT_PART = 10
# How many bytes of records of Lines a launcher keeps what it read of,
# see _Read: a run that traces many sessions reads the same few records
# of their project for each, a few MB at most, whose objects take several
# times that
MOST_READ_KEPT = 16 << 20


@dataclass(frozen=True)
class Kept:
    """What a record of Lines keeps: its latest so many lines, none longer
    than so many bytes, and whether those go by their age too, see
    Lines.let_go_of_older."""

    lines: int
    longest: int = LONGEST_LINE
    aged: bool = True

    @property
    def past(self) -> int:
        """How many lines a record holds before the oldest are let go of:
        a quarter more than it keeps, for a note not to have all of the
        others written anew, see Lines.add."""
        return self.lines + self.lines // 4


# What each record of Lines keeps. Of a record a session adds to, one
# session can have far fewer lines than are kept (see MOST_SESSION_USES
# of doors.py and MOST_SESSION_CALLS of api_calls.py): one that could fill
# it would be rid of what it, or another, did before.
#   The uses of the doors, see doors.py
DOOR_USES = Kept(5000)
#   What chats found changed in what Claude Code says, a few each at most
#   (see MOST_SAID of chat/drift.py), see changes.py
CHANGES = Kept(1000)
#   How each session's sandbox was started, and when it ended, see
#   started.py
STARTS = Kept(2000)
#   The sessions started with --unlisted, which /resume does not offer,
#   see unlisted.py. Not by their age: a line says what is not to be
#   offered as long as its transcript is there, which Claude Code keeps
#   for days of its own
UNLISTED_SESSIONS = Kept(2000, aged=False)
#   The requests to the model, see api_calls.py
CALLS = Kept(5000)
#   The sessions with something recorded besides their transcript, of
#   every project, see records.py: seven lines for each session whose
#   capture and record of processes are kept at most (see KEPT_CAPTURES
#   of capture.py and KEPT_RECORDS of processes.py), its capture, its
#   capture again with what it reached new, its processes, and of a
#   filtered one each address it had, one of IPv6 too where the daemon
#   gives those, and each again with what the proxy let it through to
#   new, which is past what the egress proxy's log holds
TRACED_SESSIONS = Kept(14000)
# The names of the records of Lines of each project, in its directory of
# RECORDS, see the properties of State
DOOR_USE_FILE = "door-use.jsonl"
CHANGES_FILE = "claude-code-changes.jsonl"
UNLISTED_FILE = "unlisted-sessions.jsonl"
CALLS_FILE = "api-calls.jsonl"
# The longest Document of what each project's sessions reached, see
# digest.py: KEPT_DESTINATIONS of a name each, no longer than DNS has one,
# with its port and when, as JSON escapes it, twice over
DESTINATIONS_BYTES = 8 << 20
# The longest Document of what earlier launches left (see remembered.py):
# a list for each directory where links were found, each of no more than
# MOST_REMEMBERED paths of 4096 bytes, each written as JSON escapes it,
# six for one, with as much for the directories written
REMEMBERED_BYTES = 2 * 1000 * 6 * 4096


class Seen(enum.Enum):
    """What the dashboard's container has of a place of the state
    directory, which it is given whole and read-only, less what is
    covered (see dashboard/host/sidecar.py). Each place State names says
    which, see seen: one that said nothing would be given because nobody
    thought of it."""

    # It reads it, or what holds it
    READ = "read"
    # It is kept from it: a directory of the top, or what is in one,
    # covered by an empty directory. What a session's secrets would be
    # reached through, and what it has no need of
    COVERED = "covered"
    # A file of the top it reads nothing of, which stays in its sight: a
    # file is not covered for long, the mount over one is gone once the
    # launcher writes the file anew (under another name first, see
    # write_whole). Never a key, a login or a socket
    IN_SIGHT = "in sight"


def seen[Place: Callable[..., object]](how: Seen) -> Callable[[Place], Place]:
    """Say what the dashboard has of the place a property of State
    names, under the property itself, see Seen."""

    def said(place: Place) -> Place:
        place.seen = how  # type: ignore[attr-defined]
        return place

    return said


class Lock(enum.StrEnum):
    """What one launcher at a time does, by the file it is locked with in
    the state directory."""

    # What is done to the proxies the sessions of every project share, and
    # to their networks, see sidecars_locked of sandbox/net/proxy_use.py
    SIDECARS = "sidecars.lock"
    # Making and dropping the directories the egress proxy asks through,
    # see asked_hosts.py
    ASKED_HOSTS = "asked-hosts.lock"
    # A look at the login of the host and of the sandbox, which reads
    # both, what was noted of them, and writes, see LoginPair.settle of
    # sandbox/login.py
    LOGIN = "login.lock"
    # Collecting what sessions that ended without their launcher left
    # behind: what their sidecars recorded, see collect_all_left_behind
    # of cli.py, and their requests to the model, see
    # let_go_of_left_drops of recording/api_log.py
    LEFT_BEHIND = "left-behind.lock"
    # Rotating the egress proxy's log, see rotate_access_log of
    # sandbox/net/egress_proxy.py
    ACCESS_LOG = "access-log.lock"
    # What is done to the dashboard's containers and networks, which the
    # sessions of every project share, and the build of its image, each
    # held on its own: a build takes minutes, see dashboard/host/sidecar.py
    DASHBOARD = "dashboard.lock"
    DASHBOARD_IMAGE = "dashboard-image.lock"


@dataclass(frozen=True)
class Unread:
    """Why a Document could not be read."""

    why: str


def _time_of(said: Mapping[str, object]) -> float | None:
    """The time of a line of a record of Lines, none for what is not
    one."""
    when = said.get(T)
    if isinstance(when, bool) or not isinstance(when, (int, float)):
        return None
    return float(when) if math.isfinite(when) and when > 0 else None


def _lines_in(descriptor: int) -> int:
    """How many lines an open file holds, by their ends, read a piece at a
    time and not held."""
    count, offset = 0, 0
    while piece := os.pread(descriptor, COUNTED_AT_ONCE, offset):
        count += piece.count(b"\n")
        offset += len(piece)
    return count


@dataclass(frozen=True)
class LetGo:
    """What the first line of a record of Lines says once it let go of its
    oldest (see LET_GO): when the latest of those was added, how many it
    let go of in all, and the days it kept as it last let go of some, by
    their age, none when that was by their count."""

    until: float | None
    count: int = 0
    days: int | None = None

    @classmethod
    def of(cls, said: Mapping[str, object] | None) -> LetGo | None:
        """What a line says it let go of, none for a line that is not
        one that says so."""
        if said is None or LET_GO not in said:
            return None
        count, days = said[LET_GO], said.get(LET_GO_DAYS)
        return cls(
            _time_of(said),
            count if type(count) is int and count > 0 else 0,
            days if type(days) is int and days > 0 else None,
        )

    def within(self, start: float, end: float) -> float | None:
        """How far what was let go of reaches into a span of time: when the
        latest of it was added, none where that is before start as a line
        is stamped (see stamped), end where it is past it. Lines added
        from start on and up to then may be among it, those added later
        are all kept."""
        if self.until is None or self.until < stamped(start):
            return None
        return min(self.until, end)

    def line(self) -> bytes:
        """The line that says it, first in the record."""
        said: dict[str, object] = {T: self.until or stamp_now(), LET_GO: self.count}
        if self.days is not None:
            said[LET_GO_DAYS] = self.days
        return json.dumps(said).encode() + b"\n"


def _older(lines: list[bytes], oldest: float, now: float) -> tuple[int, float | None]:
    """How many lines a record of Lines starts with that are older than a
    time, and when the latest of them was added: up to the last stamped
    before it, and none from the first stamped since on. A line that says
    no time, or one past now, which no line was added at (a clock set
    wrong for a while), is not known to be old: it goes with older ones
    after it, never alone, and holds none back."""
    gone, until = 0, None
    for at, line in enumerate(lines):
        when = _time_of(json_object(line) or {})
        if when is None or when > now:
            continue
        if when >= oldest:
            break
        gone, until = at + 1, max(until or when, when)
    return gone, until


@dataclass(frozen=True)
class Lines:
    """A record of JSON lines, an object a line, in the order they were
    added and each with when (T), by the launcher's clock. Its latest
    lines are kept, see Kept, those of so many days where they go by
    their age too (see let_go_of_older), and once it let go of its
    oldest, its first line says so, see let_go.

    earlier is the file of every project's lines an earlier version of
    the launcher kept the record in, read before path while it is there
    and never written."""

    path: str
    kept: Kept
    earlier: str = ""

    def add(self, said: Mapping[str, object]) -> None:
        """Add a line, stamped with the time under the lock: by that time
        the lines are in the order they were added, which what follows
        them goes by (see NewNotes of recording/notes.py). Past
        Kept.past lines, the latest that are kept are written anew
        without the rest, see _let_go, or by the next add where that
        fails: the line is in. Raises ValueError for a line longer than
        the record keeps, which a reader would pass over, and OSError
        when it cannot be written."""
        private_dir(os.path.dirname(self.path))
        with locked(self.path + LOCKED):
            line = json.dumps({**said, T: stamp_now()})
            if len(line) > self.kept.longest:
                raise ValueError(
                    f"a line of {len(line)} bytes, past the {self.kept.longest}"
                    f" {self.path} keeps"
                )
            flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC
            descriptor = os.open(self.path, flags, 0o600)
            try:
                # From its end, as appending will: macOS holds a write to
                # the bound on a file's size (RLIMIT_FSIZE) by where the
                # descriptor is before it appends, and lets one from the
                # start pass that bound whole
                os.lseek(descriptor, 0, os.SEEK_END)
                append_line(descriptor, line)
                if _lines_in(descriptor) > self.kept.past:
                    with contextlib.suppress(OSError):
                        self._let_go(descriptor)
            finally:
                os.close(descriptor)

    def _let_go(self, descriptor: int) -> None:
        """Write the record anew with the latest lines it keeps, under the
        lock, see _written_without."""
        before, lines = self._marked(descriptor)
        gone, until = max(len(lines) - self.kept.lines, 0), None
        for line in reversed(lines[:gone]):
            said = json_object(line)
            if said is not None and (until := _time_of(said)) is not None:
                break
        self._written_without(before, lines, gone, until)

    def let_go_of_older(self, oldest: float, days: int) -> None:
        """Let go of the lines added before oldest, given the days kept
        (see State.kept_from), where they go by their age (see
        Kept.aged): those the record starts with, see _older, written anew
        under the lock as when the oldest go by their count, with the
        days. Once the first of them is older still, by LINES_WAIT: those
        that got old since go with it. Of a record whose first line is
        not that old no more is read than that, as a rule, and nothing is
        locked. Never through a link, the launcher's records are none.
        Raises OSError when the record cannot be read or written."""
        now = time.time()
        wait = min(LINES_WAIT, days * DAY / LINES_WAIT_PART)
        if not self.kept.aged or not self._starts_before(oldest - wait, now):
            return
        with locked(self.path + LOCKED):
            descriptor = os.open(self.path, _READ_RECORD)
            try:
                before, lines = self._marked(descriptor)
            finally:
                os.close(descriptor)
            gone, until = _older(lines, oldest, now)
            if gone:
                self._written_without(before, lines, gone, until, days)

    def _starts_before(self, oldest: float, now: float) -> bool:
        """Whether the first line of the record that says a time it can
        have been added at says one before oldest: none is let go of by
        its age otherwise, see _older. False of a record not there."""
        try:
            descriptor = os.open(self.path, _READ_RECORD)
        except FileNotFoundError:
            return False
        with os.fdopen(descriptor, "rb") as file:
            for line in bounded_lines(file, self.kept.longest):
                said = json_object(line) if line else None
                when = None if said is None or LET_GO in said else _time_of(said)
                if when is not None and when <= now:
                    return when < oldest
        return False

    def _marked(self, descriptor: int) -> tuple[LetGo | None, list[bytes]]:
        """What the record let go of so far, as its first line says, and
        its other lines, read whole from an open file of it."""
        with os.fdopen(os.dup(descriptor), "rb") as file:
            file.seek(0)
            lines = [line for line in bounded_lines(file, self.kept.longest) if line]
        before = LetGo.of(json_object(lines[0])) if lines else None
        return before, lines[1:] if before is not None else lines

    def _written_without(
        self,
        before: LetGo | None,
        lines: list[bytes],
        gone: int,
        until: float | None,
        days: int | None = None,
    ) -> None:
        """Write the record anew without the first so many of its lines
        (gone), first a line that says how many it let go of in all, with
        the time of the latest of them (until): none noted later is gone.
        And the days kept, where they went by their age. Written whole,
        see write_whole: cut short in place, a record would be left empty
        by a launcher that is killed, or a disk that is full, before they
        are written back."""
        if before is not None and before.until is not None:
            until = max(before.until, until or before.until)
        staying = lines[gone:]
        if until is None and staying:
            # None of what goes says when: none before the oldest kept
            until = _time_of(json_object(staying[0]) or {})
        marker = LetGo(until, (before.count if before else 0) + gone, days)
        ended = [line if line.endswith(b"\n") else line + b"\n" for line in staying]
        write_whole(self.path, marker.line() + b"".join(ended))

    def read(self) -> list[dict]:
        """The objects of the lines, in the order they were added: those
        of earlier first, while it is there. What holds none is passed
        over, as a line longer than the record keeps, and the line that
        says what was let go of. Nothing of a file that cannot be read,
        see unread for why. Read once while its files are as they were,
        see _Read, each object a copy for what a caller does with it not
        to be what the next read gives."""
        paths = (self.earlier, self.path) if self.earlier else (self.path,)
        key = (paths, self.kept.longest)
        looked = _looked_at(paths)
        found = _READ.get(key, looked[0]) if looked else None
        if found is None:
            found = self._read(paths)
            if looked:
                _READ.keep(key, *looked, found)
        return [dict(said) for said in found]

    def _read(self, paths: tuple[str, ...]) -> list[dict]:
        """The objects of the lines of these files, see read."""
        found = []
        for path in paths:
            try:
                with open(path, "rb") as file:
                    for line in bounded_lines(file, self.kept.longest):
                        said = json_object(line) if line else None
                        if said is not None and LET_GO not in said:
                            found.append(said)
            except OSError:
                continue
        return found

    def let_go(self) -> LetGo | None:
        """What the record let go of, as its first line says: past when
        the latest of it was added (LetGo.until), it has every line it was
        given. None when it let go of none, or cannot be read."""
        try:
            with open(self.path, "rb") as file:
                first = next(bounded_lines(file, self.kept.longest), None)
        except OSError:
            return None
        said = LetGo.of(json_object(first) if first else None)
        return said if said is not None and said.until is not None else None

    def unread(self) -> str:
        """Why the record cannot be read, empty when it can or is not
        there: none of it was added yet."""
        try:
            with open(self.path, "rb"):
                return ""
        except FileNotFoundError:
            return ""
        except OSError as problem:
            return problem.strerror or type(problem).__name__


# What tells the files of a record from the same written since, see
# _looked_at
type Stamps = tuple[tuple[int, ...] | None, ...]
# A record of Lines as _Read knows it: its files, and the longest line
# they are read with
type ReadKey = tuple[tuple[str, ...], int]


def _looked_at(paths: tuple[str, ...]) -> tuple[Stamps, int] | None:
    """The stamps of files (see stat_stamp), none for one that is not
    there, and how many bytes they hold in all. None when one cannot be
    looked at, or changed too lately for its stamp to tell it from what is
    written next, see stamp_settled."""
    stamps: list[tuple[int, ...] | None] = []
    size = 0
    for path in paths:
        try:
            about = os.stat(path)
        except FileNotFoundError:
            stamps.append(None)
            continue
        except OSError:
            return None
        if not stamp_settled(about):
            return None
        stamps.append(stat_stamp(about))
        size += about.st_size
    return tuple(stamps), size


class _Read:
    """What Lines.read read of records, each while its files are as they
    were then (see _looked_at), for a trace of many sessions not to read
    and parse the records of their project again for each one. Up to most
    bytes of them, the least lately read let go of first."""

    def __init__(self, most: int = MOST_READ_KEPT) -> None:
        self._most = most
        self._kept: OrderedDict[ReadKey, tuple[Stamps, int, list[dict]]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def get(self, key: ReadKey, stamps: Stamps) -> list[dict] | None:
        """What was read of a record, None when it was not, or its files
        changed since."""
        with self._lock:
            found = self._kept.get(key)
            if found is None or found[0] != stamps:
                return None
            self._kept.move_to_end(key)
            return found[2]

    def keep(self, key: ReadKey, stamps: Stamps, size: int, read: list[dict]) -> None:
        """Keep what was read of a record of size bytes, in the place of
        what was of it before."""
        with self._lock:
            was = self._kept.pop(key, None)
            if was is not None:
                self._bytes -= was[1]
            if size > self._most:
                return
            while self._kept and self._bytes + size > self._most:
                _, (_, gone, _) = self._kept.popitem(last=False)
                self._bytes -= gone
            self._kept[key] = (stamps, size, read)
            self._bytes += size


_READ = _Read()


@dataclass(frozen=True)
class Document:
    """A JSON object of the launcher's, no longer than most bytes, read
    whole, and changed and written whole under its lock."""

    path: str
    most: int

    @contextmanager
    def locked(self) -> Iterator[None]:
        """One launcher at a time for what reads the Document to write it
        anew, for as long as the block lasts."""
        private_dir(os.path.dirname(self.path))
        with locked(self.path + LOCKED):
            yield

    def read(self) -> dict | Unread | None:
        """What it holds, none when it is not there yet. Why not for one
        that cannot be read, holds no JSON object or is longer than most:
        that is neither one that is empty nor one that is not there."""
        opened = plain_or_why(self.path)
        if opened is Unopened.GONE:
            return None
        if isinstance(opened, Unopened):
            return Unread(opened.value)
        try:
            with opened:
                content = opened.read(self.most + 1)
        except OSError as problem:
            return Unread(problem.strerror or type(problem).__name__)
        if len(content) > self.most:
            return Unread(f"longer than the {self.most >> 20} MB it is read to")
        said = json_object(content)
        return Unread("it holds no JSON object") if said is None else said

    def write(self, said: Mapping | str) -> None:
        """Write it whole, in the place of what was there, see write_whole.
        Raises ValueError for more than read takes back. On the disk before
        it has its name: one the power left empty cannot be read, and an
        unreadable remembered.json ends every launch (see remembered.py)."""
        text = said if isinstance(said, str) else json.dumps(said)
        if len(text.encode()) > self.most:
            raise ValueError(f"{self.path} would be longer than {self.most} bytes")
        private_dir(os.path.dirname(self.path))
        write_whole(self.path, text, durable=True)

    def set_aside(self) -> str:
        """Move one that cannot be read out of the way, under its name with
        SET_ASIDE and when after it, for the user to look into: never
        written over. Returns where it is now, empty when it could not be
        moved or is gone."""
        aside = f"{self.path}{SET_ASIDE}{time.time_ns()}"
        try:
            os.rename(self.path, aside)
        except OSError:
            return ""
        return aside


@dataclass(frozen=True)
class Aging:
    """When what the sessions left goes by its age, as a launch looks
    (see State.aging): the days it is kept, when it looked, and from when
    what goes by its age is kept, none of what a session that runs wrote
    going (see State.kept_from). What lets go of what sessions left by
    its age goes by this, made as it starts, not by the days and the
    clock: none is then to let go of what a session that runs still
    has."""

    days: int
    now: float
    since: float

    @property
    def days_ago(self) -> float:
        """So many days before now: from when what is of sessions that
        are over is kept, as what a sidecar recorded, which comes once
        its session ended. Of nothing a session that runs may have
        written."""
        return self.now - self.days * DAY


@dataclass(frozen=True)
class State:
    """The state directory, top, and the project of the launch, whose
    records of Lines are kept apart from those of the others: one
    project's sessions cannot have another's let go of."""

    top: str
    project: str

    def made(self) -> str:
        """The state directory, made for the user alone as needed."""
        return private_dir(self.top)

    @contextmanager
    def locked(
        self, lock: Lock, waiting: Callable[[], None] | None = None
    ) -> Iterator[None]:
        """Hold a Lock, once whoever holds it lets go, for as long as the
        block lasts. waiting is called first when another holds it, for
        the launcher to say why it waits."""
        with locked(os.path.join(self.made(), lock.value), waiting):
            yield

    @contextmanager
    def locked_within(
        self, lock: Lock, seconds: float, every: float, waiting: Callable[[], None]
    ) -> Iterator[bool]:
        """Hold a Lock for as long as the block lasts, waiting for whoever
        holds it no longer than so many seconds, see lock_within of
        files.py: whether it is held. waiting is called first when
        another holds it, for the launcher to say what it waits for."""
        path = os.path.join(self.made(), lock.value)
        held = lock_within(path, seconds, every, waiting)
        try:
            yield held is not None
        finally:
            if held is not None:
                os.close(held)

    def kept_from(self, days: int, now: float) -> float:
        """From when what the sessions left is kept by its age, given the
        days it is kept: so many days before now, or from when the check
        of a session that runs was taken, where that is earlier. Each
        launcher writes the check of its session before it starts, and
        it is removed once the session is over and checked (see
        pending_checks_dir): what a session that runs wrote, it wrote
        since. So is a check that could not be run, kept for a later
        launch, which holds back what goes by age until it has run."""
        oldest = now - days * DAY
        try:
            with os.scandir(self.pending_checks_dir) as listed:
                for entry in listed:
                    if entry.name.endswith(PENDING_CHECK):
                        with contextlib.suppress(OSError):
                            taken = entry.stat(follow_symlinks=False).st_mtime
                            oldest = min(oldest, taken)
        except FileNotFoundError:
            pass
        except OSError:
            # Nothing is known of what runs, nothing goes by age
            return -math.inf
        return oldest

    def aging(self, days: int) -> Aging:
        """When what the sessions left goes by its age as of now, given
        the days it is kept, see Aging."""
        now = time.time()
        return Aging(days, now, self.kept_from(days, now))

    def covered(self) -> list[str]:
        """The directories of the top the dashboard's container is kept
        from, each once: that of each place that says so (see
        Seen.COVERED), or the one that holds it."""
        tops = set()
        for name, place in vars(State).items():
            if not isinstance(place, property):
                continue
            if getattr(place.fget, "seen", None) is Seen.COVERED:
                inside = os.path.relpath(getattr(self, name), self.top)
                tops.add(os.path.join(self.top, inside.split(os.sep)[0]))
        return sorted(tops)

    def _of_project(self, name: str, kept: Kept) -> Lines:
        """The record of Lines of a name for this project, and the one of
        every project an earlier version kept."""
        directory = os.path.join(self.top, RECORDS, project_slug(self.project))
        return Lines(os.path.join(directory, name), kept, os.path.join(self.top, name))

    def aged_records(self) -> list[Lines]:
        """The records of Lines whose lines go by their age too (see
        Kept.aged), of every project: those of each directory of RECORDS,
        a project's, and the one of all of them. Not what an earlier
        version kept, which is never written."""
        named = (
            (DOOR_USE_FILE, DOOR_USES),
            (CHANGES_FILE, CHANGES),
            (STARTS_FILE, STARTS),
            (UNLISTED_FILE, UNLISTED_SESSIONS),
            (CALLS_FILE, CALLS),
        )
        aged = [(name, kept) for name, kept in named if kept.aged]
        found = [self.traced_sessions]
        try:
            with os.scandir(os.path.join(self.top, RECORDS)) as listed:
                projects = [e.path for e in listed if e.is_dir(follow_symlinks=False)]
        except OSError:
            return found
        for project in sorted(projects):
            found += [Lines(os.path.join(project, name), kept) for name, kept in aged]
        return found

    @property
    @seen(Seen.READ)
    def door_uses(self) -> Lines:
        # Each use of the SSH agent and of the Docker socket, see doors.py
        return self._of_project(DOOR_USE_FILE, DOOR_USES)

    @property
    @seen(Seen.READ)
    def changes(self) -> Lines:
        # What chats found changed in what Claude Code says, see changes.py
        return self._of_project(CHANGES_FILE, CHANGES)

    @property
    @seen(Seen.READ)
    def starts(self) -> Lines:
        # How each session's sandbox was started, see started.py
        return self._of_project(STARTS_FILE, STARTS)

    @property
    @seen(Seen.READ)
    def unlisted_sessions(self) -> Lines:
        # The sessions started with --unlisted, see unlisted.py
        return self._of_project(UNLISTED_FILE, UNLISTED_SESSIONS)

    @property
    @seen(Seen.READ)
    def calls(self) -> Lines:
        # A line per request to the model, see api_log.py
        return self._of_project(CALLS_FILE, CALLS)

    @property
    @seen(Seen.READ)
    def traced_sessions(self) -> Lines:
        # A line per session with a network record, of every project: what
        # tells which session had an address is which had it next, see
        # records.py
        return Lines(os.path.join(self.top, "net-sessions.jsonl"), TRACED_SESSIONS)

    @property
    @seen(Seen.READ)
    def destinations(self) -> Document:
        # What the project's sessions are known to reach, see digest.py
        directory = os.path.join(self.top, RECORDS, project_slug(self.project))
        return Document(
            os.path.join(directory, "destinations.json"), DESTINATIONS_BYTES
        )

    @property
    @seen(Seen.READ)
    def destinations_earlier(self) -> str:
        # Where an earlier version kept them for every project, read for
        # the project's until it has a Document of its own
        return os.path.join(self.top, "destinations.json")

    @property
    @seen(Seen.IN_SIGHT)
    def remembered(self) -> Document:
        # What earlier launches left that a session could have turned to
        # its use since, see remembered.py
        return Document(os.path.join(self.top, "remembered.json"), REMEMBERED_BYTES)

    @property
    @seen(Seen.COVERED)
    def sandbox_claude_dir(self) -> str:
        # The ~/.claude of the sandboxed sessions, see home.py. Mounted
        # into every session, with the named parts of the host's on top.
        return os.path.join(self.top, "home")

    @property
    @seen(Seen.IN_SIGHT)
    def users_file(self) -> str:
        # The passwd of a session whose user is not the image's, see
        # user_args of session.py, mounted into it read-only
        return os.path.join(self.top, "passwd")

    @property
    @seen(Seen.COVERED)
    def history_dir(self) -> str:
        # What the sessions of each project remember, see history.py.
        # Mounted into a session too, a project's own store into its
        # sessions.
        return os.path.join(self.top, "history")

    @property
    @seen(Seen.COVERED)
    def history_store(self) -> str:
        # The project's own store of history_dir, named like its cache
        # volume
        return os.path.join(self.history_dir, project_slug(self.project))

    @property
    @seen(Seen.COVERED)
    def empty_dir(self) -> str:
        # A directory with nothing in it, mounted read-only over one that
        # a session is not to see into, see hidden.py
        return os.path.join(self.history_dir, "empty")

    @property
    @seen(Seen.COVERED)
    def unnamed_dir(self) -> str:
        # Where a file of sandbox_claude_dir is before it has its name
        # there, the login among them: no session has it, as each has
        # that, see first_in of write_whole
        return os.path.join(self.history_dir, "unnamed")

    @property
    @seen(Seen.COVERED)
    def line_mode_history(self) -> str:
        # The lines typed in line mode in the project, for its next chat,
        # see chat/talk.py
        return os.path.join(self.top, "line-mode-history", project_slug(self.project))

    @property
    @seen(Seen.COVERED)
    def line_mode_copy(self) -> str:
        # What /copy took last in line mode in the project, for where the
        # terminal's clipboard cannot be reached, see chat/commands/copied.py
        return os.path.join(self.top, "line-mode-copy", project_slug(self.project))

    @property
    @seen(Seen.IN_SIGHT)
    def login_synced_file(self) -> str:
        # The login the host and the sandbox last had in common, see
        # login.py
        return os.path.join(self.top, "login-synced")

    @property
    @seen(Seen.READ)
    def transcript_copies_dir(self) -> str:
        # The launcher's copy of each transcript, see recording/transcripts
        return os.path.join(self.top, "transcripts")

    @property
    @seen(Seen.READ)
    def process_records_dir(self) -> str:
        # What ran in each session, see processes.py
        return os.path.join(self.top, "processes")

    @property
    @seen(Seen.READ)
    def views_dir(self) -> str:
        # The view of each conversation the launcher made for the
        # dashboard, and what made them, see dashboard/data/stored.py
        return os.path.join(self.top, "views")

    @property
    @seen(Seen.COVERED)
    def gvisor_dir(self) -> str:
        # What gVisor is told to send what runs in a session to, and where
        # the launcher listens for it, see gvisor.py
        return os.path.join(self.top, "gvisor")

    @property
    @seen(Seen.COVERED)
    def pod_init_config(self) -> str:
        # The file a runtime of gVisor is registered to read as a sandbox
        # starts (--pod-init-config), see gvisor.py
        return os.path.join(self.gvisor_dir, "pod-init.json")

    @property
    @seen(Seen.COVERED)
    def tmux_dir(self) -> str:
        # The socket of the tmux each session of CLAUDE_AIRLOCK_TMUX runs
        # in, named after it, see tmux.py
        return os.path.join(self.top, "tmux")

    @property
    @seen(Seen.COVERED)
    def agent_sockets_dir(self) -> str:
        # Where the sessions' way to the SSH agent listens, see ssh_agent.py
        return os.path.join(self.top, "agents")

    @property
    @seen(Seen.COVERED)
    def pending_checks_dir(self) -> str:
        # A session's starting point for the check of tamper.py
        return os.path.join(self.top, "pending-checks")

    @property
    @seen(Seen.COVERED)
    def checks_dir(self) -> str:
        # The whole of what a check named in part, see tampered.py
        return os.path.join(self.top, "checks")

    @property
    @seen(Seen.COVERED)
    def names_dir(self) -> str:
        # The names the running launchers have claimed for their sessions,
        # see container_name in session.py
        return os.path.join(self.top, "names")

    @property
    @seen(Seen.COVERED)
    def proxies_dir(self) -> str:
        # What a launcher holds while a session of its uses a proxy, see
        # proxy_use.py
        return os.path.join(self.top, "proxies")

    @property
    @seen(Seen.READ)
    def dashboard_dir(self) -> str:
        # The key to the dashboard, what a launcher holds while it wants
        # the dashboard up, and how its image was last built, see
        # dashboard/host/sidecar.py
        return os.path.join(self.top, "dashboard")

    @property
    @seen(Seen.COVERED)
    def asked_hosts_dir(self) -> str:
        # What the egress filter asks the user about, and what they said,
        # see asked_hosts.py. Mounted into the egress proxy, never into a
        # session.
        return os.path.join(self.top, "asked-hosts")

    @property
    @seen(Seen.IN_SIGHT)
    def access_log_rotated(self) -> str:
        # When a launcher last rotated the egress proxy's log, by when the
        # file was written, see rotate_access_log of egress_proxy.py
        return os.path.join(self.top, "access-log-rotated")

    @property
    @seen(Seen.COVERED)
    def proxy_files_dir(self) -> str:
        # What of the checkout each shared proxy was started from, see
        # shared_proxy.py. Mounted into that proxy, never into a session.
        return os.path.join(self.top, "proxy-files")

    @property
    @seen(Seen.COVERED)
    def watcher_files_dir(self) -> str:
        # The copy of the checkout's watcher each sidecar that records the
        # processes of a session runs, see processes.py. Mounted into that
        # sidecar, never into a session.
        return os.path.join(self.top, "watcher-files")

    @property
    @seen(Seen.READ)
    def captures_dir(self) -> str:
        # What the capture of each session recorded, see capture.py
        return os.path.join(self.top, "captures")

    @property
    @seen(Seen.COVERED)
    def api_drop_dir(self) -> str:
        # Where Claude Code leaves what it sends to the model and what
        # is answered, see api_log.py: a directory for each session,
        # mounted into that session alone and gone with it, and next to
        # it, the launcher's own, a note of which project it is of
        # (.SESSION.project), for a later launch to take what a killed
        # launcher left into that project's record
        return os.path.join(self.top, "api-drop")

    @property
    @seen(Seen.READ)
    def api_bodies_dir(self) -> str:
        # What the launcher took out of there, never mounted into a
        # session
        return os.path.join(self.top, "api-log")
