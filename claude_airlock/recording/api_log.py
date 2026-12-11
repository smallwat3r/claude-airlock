"""What Claude Code sends to the model and what the model answers, kept
when CLAUDE_AIRLOCK_API_LOG is on.

A transcript tells what a session did, not all of what the model was given
to do it with: the system prompt, the definitions of the tools, what
Claude Code adds to a prompt on its own, and the requests it makes besides
the conversation (a title, a summary, what a page it fetched says). Claude
Code writes all of it out when told to (OTEL_LOG_RAW_API_BODIES=file:DIR):
the request of each call as a file, its answer as another, and a line of
an index once the answer is whole, with the ids a transcript knows the
step by.

It writes them from inside the sandbox. So a session is given a directory
for them, its drop, mounted into that session alone, and the launcher
takes each request out of it as its line of the index comes (see Keeper):
it measures the two files, copies them to a directory no session has, lets
go of them in the drop, and notes the request in a record of its own (see
api_calls.py), a line per request. That line is what line mode, --trace
and what follows the sessions show (see report/records/api_events.py). The drop
is gone with the session. That of a session whose launcher ended without
it, killed, is taken by the next launcher before it goes, into the record
of the project the session was of, as the launcher noted it next to the
drop (see DropNote): what its launcher had not taken yet is there.

Three things, each with one part in it. The Drop is all that touches what
a session wrote. The Shelf is where the launcher keeps the bodies, and the
record of api_calls.py what it notes of each request. The Keeper takes a
request from the first to the other two.

What this is: the session's own word, as a transcript is. Claude Code
writes the files, and anything else a session runs can write there too.
The launcher adds when it saw each request, and a copy made within a
moment, which a session cannot take back. What did go over the network is
told by the capture, not by this.

What a session can make the launcher read and keep is bounded. A body
longer than MOST_BODY is neither read nor kept, no more than
MOST_READ_A_SESSION of bodies is read of one session, no more than
MOST_A_SESSION of them kept and MOST_SESSION_CALLS requests noted, and of
the index no more is read at a look than MOST_INDEX_A_LOOK. A request
past one of those is noted by how long its files are, without its bodies,
or counted, and said. What is kept goes after the days set
(CLAUDE_AIRLOCK_KEEP_DAYS), the oldest sessions first once there is more
than MOST_KEPT in all: a body holds everything the session read up to it,
and is kept as a transcript is, for the user alone."""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import itertools
import json
import os
import re
import shutil
import threading
import time
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..background import in_background
from ..docker import Origin, RunArg, bind, container_gone, env_arg
from ..errors import Fatal
from ..files import (
    LineTail,
    held_object,
    json_object,
    open_plain,
    open_up,
    private_dir,
    try_lock_file,
    write_whole,
)
from ..notice import warn
from ..settings import CONTAINER_HOME, Host, Settings, variable
from ..state import Lock
from .api_calls import (
    Call,
    Part,
    SessionCalls,
    Tokens,
    call_record,
    count,
    noted_text,
    unrecorded,
)

# Where a session has its drop, and what tells Claude Code to write there
DROP_TARGET = f"{CONTAINER_HOME}/.local/state/api-log"
WRITE_BODIES = "OTEL_LOG_RAW_API_BODIES"
# The index Claude Code adds a line to with each answer
INDEX = "index.jsonl"
# Seconds between two looks at the drop
LOOK_EVERY = 0.5
# Of the index, as much as one look takes in, and the last one of a
# session that is over. A line of it is a few hundred bytes, one longer
# than INDEX_LINE is none of Claude Code's
MOST_INDEX_A_LOOK = 1 << 20
MOST_INDEX_AT_LAST = 16 << 20
INDEX_LINE = 16 * 1024
# A body longer than this is neither read nor kept: the API takes no
# request of more than 32 MB
MOST_BODY = 48 << 20
# Seconds a line of the index is given for its answer to be whole in its
# file: Claude Code writes the two at once, and the line can be first
ANSWER_WAIT = 2.0
# The lines of the index that wait for their answer at once
MOST_WAITING = 1000
# Seconds within which a request is noted once its answer is in the
# transcript, as a rule: what looks for the requests of a span of time
# looks this much past its end, see report/records/api_events.py
NOTED_WITHIN = ANSWER_WAIT + 2 * LOOK_EVERY
# No more of bodies than this is kept of one session, each request holds
# the conversation up to it again. And no more than this is read of them,
# to be measured: past it a request is noted by how long its files are
MOST_A_SESSION = 1 << 30
MOST_READ_A_SESSION = 4 << 30
# And no more of them is kept in all, the oldest sessions' going first
MOST_KEPT = 4 << 30
# No more names of a drop than this are looked at for the requests that
# had no answer, the drop is the session's to fill
MOST_LISTED = 10_000
# What the name of a drop ends with that was put aside, see _fresh_drop
ASIDE_SUFFIX = ".left"
# What the name of the launcher's note of a drop starts and ends with,
# with that of its session between, see DropNote: no session's name
# starts with a dot. And no more of one is read than this.
NOTE_PREFIX = "."
NOTE_SUFFIX = ".project"
NOTE_BYTES = 8192
# What a body says in the place of what Claude Code did not write out
WITHHELD = "not_recorded"
# Where the API says how many of the tokens written were thinking
OUTPUT_DETAILS = "output_tokens_details"


class BodyKind(enum.StrEnum):
    """Which of the two files of a request one is, by what its name
    ends with, in a drop and where the launcher keeps it."""

    REQUEST = "request"
    RESPONSE = "response"

    def file_name(self, stem: str) -> str:
        """The name of the file of this kind that starts so."""
        return f"{stem}.{self.value}.json"

    def names(self, value: object) -> str:
        """A name Claude Code gives a file of this kind, empty for
        anything that is not such a name: an id, never a path."""
        if not isinstance(value, str):
            return ""
        named = _BODY_NAME.fullmatch(value)
        return value if named and named.group(1) == self.value else ""


_BODY_NAME = re.compile(
    rf"[A-Za-z0-9_-]{{1,128}}\.({'|'.join(BodyKind)})\.json", re.ASCII
)


def api_log_args(drop: str) -> list[RunArg]:
    """What gives a session its drop and has Claude Code write there."""
    return [
        bind(drop, DROP_TARGET, Origin.LAUNCHER, "z"),
        env_arg(WRITE_BODIES, f"file:{DROP_TARGET}"),
        # The session is told the setting, see docker/CLAUDE-airlock.md
        env_arg(variable("api_log"), 1),
    ]


@dataclass(frozen=True)
class Claimed:
    """A line of the index: the request as Claude Code tells of it, and
    the names of its two files, each empty when the line names none."""

    call: Call
    request_file: str = ""
    response_file: str = ""

    @classmethod
    def of(cls, line: bytes) -> Claimed | None:
        """What a line of the index tells of, none for a line that names
        neither a request nor an answer."""
        said = json_object(line)
        if said is None:
            return None
        call = Call(
            source=noted_text(said.get("query_source")),
            model=noted_text(said.get("model")),
            claude_session=noted_text(said.get("session_id")),
            request_id=noted_text(said.get("request_id")),
            message_id=noted_text(said.get("message_id")),
            message_uuid=noted_text(said.get("message_uuid")),
            # A line comes once the answer has
            answered=True,
        )
        claimed = cls(
            call,
            BodyKind.REQUEST.names(said.get("request_file")),
            BodyKind.RESPONSE.names(said.get("response_file")),
        )
        return claimed if claimed.files else None

    @property
    def files(self) -> tuple[str, ...]:
        """The names of the files it has."""
        return tuple(filter(None, (self.request_file, self.response_file)))


@dataclass(frozen=True)
class Body:
    """The file of a request or of an answer as it was found in a drop:
    how long it is, when it says it was written, what it holds unless
    that was too long to read, and the object that is when it reads as
    one."""

    size: int = 0
    written: float | None = None
    data: bytes | None = None
    held: dict | None = None
    # How long the file was and when it was last written, to the
    # nanosecond, when it was read: what tells it is still the same
    version: tuple[int, int] | None = field(default=None, compare=False)

    @classmethod
    def read(cls, path: Path, most: int, earlier: Body | None = None) -> Body:
        """The body at a path, nothing for one that is not there or is
        no plain file (see open_plain). A session wrote it: one longer
        than most is not read, and one is not taken apart when that
        would hold more than a line of a transcript may (see
        held_object of files.py). The one it was read as earlier when
        the file is as it was then, without reading it again: an answer
        that does not read whole yet is looked at again at every look,
        and can be of many megabytes."""
        file = open_plain(path)
        if file is None:
            return cls()
        try:
            with file:
                about = os.fstat(file.fileno())
                size, written = about.st_size, round(about.st_mtime, 3)
                version = (size, about.st_mtime_ns)
                if earlier is not None and earlier.version == version:
                    return earlier
                if size > most:
                    return cls(size, written)
                # As long as it was when measured: what it gains meanwhile
                # is not read, a session can go on writing for ever
                data = file.read(size)
        except OSError:
            return cls()
        return cls(len(data), written, data, held_object(data)[0], version)


def _written_size(value: object) -> int:
    """How many bytes a value of a body takes written out, as Claude
    Code writes it, 0 for one that cannot be."""
    try:
        written = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (ValueError, RecursionError):
        return 0
    return len(written.encode("utf-8", "replace"))


def _length(asked: Mapping, part: Part) -> int | None:
    """How many there are of a part of a request that is a list, none
    for one that is not."""
    listed = asked.get(part)
    return len(listed) if isinstance(listed, list) else None


def with_request(call: Call, request: Body) -> Call:
    """A request with what its body measures: how long it is and when
    it was written out, which is when it was sent, and once it is read
    how much of it the definitions of the tools, the system prompt and
    the conversation take, how many tools and messages there are, and
    whether Claude Code says it left the body out. The model of one no
    line of the index named is the one its body names."""
    asked = request.held
    call = dataclasses.replace(call, asked=request.written)
    if asked is None:
        return dataclasses.replace(call, sent=request.size or None)
    return dataclasses.replace(
        call,
        sent=request.size,
        parts={part: _written_size(asked[part]) for part in Part if part in asked},
        tool_count=_length(asked, Part.TOOLS),
        message_count=_length(asked, Part.MESSAGES),
        withheld=WITHHELD in asked,
        model=call.model or noted_text(asked.get("model")),
    )


def with_answer(call: Call, answer: Body) -> Call:
    """A request with what its answer measures: how long it is, and once
    it is read what the API says the request used and why the model
    stopped."""
    answered = answer.held
    if answered is None:
        return dataclasses.replace(call, received=answer.size or None)
    given = answered.get("usage")
    usage = given if isinstance(given, dict) else {}
    details = usage.get(OUTPUT_DETAILS)
    thinking = details.get(Tokens.THINKING) if isinstance(details, dict) else None
    said = {**usage, Tokens.THINKING: thinking}
    return dataclasses.replace(
        call,
        received=answer.size,
        used={
            kind: used for kind in Tokens if (used := count(said.get(kind))) is not None
        },
        stop=noted_text(answered.get("stop_reason")),
    )


class IndexTail:
    """The index of a drop read as it grows, a line at a time (see
    LineTail). It is the session's to write: no more of it is read at
    once than asked for, a line longer than INDEX_LINE is passed over,
    not held, and one found written anew is read on from where it ends
    then, see _from_its_end."""

    def __init__(self, path: Path) -> None:
        self._lines = LineTail(path, INDEX_LINE, self._from_its_end)
        # The lines passed over for being too long
        self.too_long = 0

    @staticmethod
    def _from_its_end(size: int) -> int:
        """Where an index found written anew (emptied, cut short, another
        put in its place or written over where it was read) is read on
        from: where it ends now, size bytes in. What it holds then is the
        session's doing, Claude Code only adds to it, and read again it
        would have the requests already taken noted twice, from a copy
        of the lines that told of them. One that a line passed over this
        way told of is still in the drop, and taken at the last look as
        a request that had no answer."""
        return size

    def new_lines(self, most: int) -> list[bytes]:
        """The lines completed since the last time, of no more than most
        bytes of it: the rest is for the next time. None while it is not
        a plain file that can be read, nor past what of it could not be
        read. A blank one is passed over."""
        found: list[bytes] = []
        with contextlib.suppress(OSError):
            for line in self._lines.new_lines(most):
                if line is None or len(line) > INDEX_LINE:
                    self.too_long += 1
                elif line.strip():
                    found.append(line)
        return found


def _open_up(top: str) -> None:
    """Have a drop and the directories in it be the launcher's to read
    and to empty again, see open_up. A session can take that away, it
    owns them as the launcher does: with a mode of none on its drop
    nothing would be taken from it, and nothing of it removed. No more
    directories than MOST_LISTED."""
    open_up(top, MOST_LISTED)


def _removed(drop: str) -> bool:
    """Remove a drop with all a session left in it, never through a
    link. Whether it is gone."""
    _open_up(drop)
    shutil.rmtree(drop, ignore_errors=True)
    return not os.path.lexists(drop)


class Drop:
    """The drop of one session, where Claude Code leaves its requests
    and answers. All that touches what a session wrote is here: a name
    is one of the drop and never a path, nothing is read through a link,
    and no more is read of the bodies of a session than
    MOST_READ_A_SESSION, of one no more than MOST_BODY."""

    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._index = IndexTail(self._path / INDEX)
        # How much of bodies may still be read, of each that was read and
        # not let go of yet how much was counted, and the last that did
        # not read whole, by its name, see body
        self._readable = MOST_READ_A_SESSION
        self._counted: dict[str, int] = {}
        self._not_whole: tuple[str, Body] | None = None
        # Whether it could not be listed when that was last tried
        self.closed = False

    def open_up(self) -> None:
        """Have it be the launcher's to read again, see _open_up: for
        the last look, at what a session closed while it ran."""
        _open_up(str(self._path))

    @property
    def unread(self) -> int:
        """The lines of the index that were too long to be one."""
        return self._index.too_long

    def claimed(self, most: int) -> list[Claimed]:
        """What the index gained since the last time, of no more than
        most bytes of it, see IndexTail."""
        lines = self._index.new_lines(most)
        return [claimed for claimed in map(Claimed.of, lines) if claimed]

    def body(self, name: str) -> Body:
        """The body of a name, nothing for no name, as far as there is
        room left to read it. Counted once, at the longest it was read:
        an answer that does not read whole yet is looked at again at the
        next look, and a session must not have its room used up for each
        time. Nor read again while its file has not changed, see
        Body.read: the last that did not read whole is held for that,
        one at a time, it is the one at the head of those that wait."""
        if not name:
            return Body()
        counted = self._counted.get(name, 0)
        earlier = None
        if self._not_whole and self._not_whole[0] == name:
            earlier = self._not_whole[1]
        most = min(MOST_BODY, self._readable + counted)
        body = Body.read(self._path / name, most, earlier)
        read = len(body.data or b"")
        if read > counted:
            self._readable -= read - counted
            self._counted[name] = read
        self._not_whole = (name, body) if body.held is None else None
        return body

    def let_go(self, *names: str) -> None:
        """Remove what was taken: Claude Code does not read it again,
        and left there a request would be kept twice, or pass for one
        that had no answer."""
        for name in filter(None, names):
            self._counted.pop(name, None)
            if self._not_whole and self._not_whole[0] == name:
                self._not_whole = None
            with contextlib.suppress(OSError):
                # Never through a link: the name is removed, whatever it is
                os.unlink(self._path / name)

    def requests_left(self) -> list[str]:
        """The names of the requests that are still there, the first
        written first as far as the files say. Of no more names than
        MOST_LISTED, the drop is the session's to fill."""
        found: list[tuple[float, str]] = []
        try:
            with os.scandir(self._path) as entries:
                for entry in itertools.islice(entries, MOST_LISTED):
                    if not BodyKind.REQUEST.names(entry.name):
                        continue
                    with contextlib.suppress(OSError):
                        written = entry.stat(follow_symlinks=False).st_mtime
                        found.append((written, entry.name))
        except OSError:
            self.closed = True
            return []
        self.closed = False
        return [name for _, name in sorted(found)]


class Shelf:
    """Where the launcher keeps the bodies of one session, out of every
    session's reach: a directory of its own, the bodies of each request
    under a number of their own, in the order they came. No more than
    MOST_A_SESSION in all, each request holds the conversation up to it
    again."""

    def __init__(self, host: Host, session: str, started: float) -> None:
        self._all = host.state.api_bodies_dir
        # Under a name no other session has: its container and when it
        # started, a later moment when one of that very second was there
        moment = int(started)
        while os.path.lexists(os.path.join(self._all, f"{session}-{moment}")):
            moment += 1
        self._name = f"{session}-{moment}"
        self._room = MOST_A_SESSION
        # The number given last
        self._number = 0
        # The requests whose bodies had no room left
        self.unkept = 0

    @property
    def directory(self) -> str:
        """Where the bodies are, made when the first one is kept."""
        return os.path.join(self._all, self._name)

    def keep(self, bodies: Mapping[BodyKind, Body]) -> str:
        """Keep the bodies of a request, those that were read, under the
        next number. What they are kept as, empty when there is nothing
        to keep or no room left for it. Raises OSError when they cannot
        be written: the number is used up all the same, what was written
        under it is never taken for a body of the next request."""
        read = {kind: body.data for kind, body in bodies.items() if body.data}
        wanted = sum(map(len, read.values()))
        if not wanted:
            return ""
        if wanted > self._room:
            self.unkept += 1
            return ""
        self._number += 1
        directory = private_dir(self.directory)
        stem = f"{self._number:06d}"
        for kind, data in read.items():
            write_whole(os.path.join(directory, kind.file_name(stem)), data)
        self._room -= wanted
        return f"{self._name}/{stem}"


class Keeper:
    """Takes the requests of one session out of its drop, a look at a
    time, in the order the index has them: each is measured, its bodies
    put on the shelf, and noted.

    A request is taken once its answer reads whole, or has had
    ANSWER_WAIT to: Claude Code writes the line of the index and the
    file of the answer at once, either can be first. When the session is
    over the requests still in the drop are those that had no answer (a
    turn that was interrupted, a request that failed): each is noted as
    that.

    With noted, the ids of the requests noted already, of a drop taken
    up again (see _take_left): a line of the index that names one of
    those is let go of with its files, not noted twice. One without ids
    is never one of them.

    Not used from several threads."""

    def __init__(
        self,
        drop: Drop,
        shelf: Shelf,
        calls: SessionCalls,
        noted: frozenset[tuple[str, str, str]] = frozenset(),
    ) -> None:
        self._drop = drop
        self._shelf = shelf
        self._calls = calls
        self._noted = noted
        # The requests whose answer is waited for, each with since when
        self._waiting: deque[tuple[Claimed, float]] = deque()
        # The requests that could not be taken, and why the last one was
        # not
        self.failed = 0
        self.problem = ""

    @classmethod
    def of(cls, host: Host, session: str, drop: str, started: float) -> Keeper:
        """What takes the requests of the session of a container out of
        its drop, started at that time."""
        return cls(
            Drop(drop), Shelf(host, session, started), SessionCalls(host, session)
        )

    @property
    def unkept(self) -> int:
        """The requests whose bodies had no room left."""
        return self._shelf.unkept

    @property
    def noted(self) -> int:
        """The requests noted one by one."""
        return self._calls.noted

    @property
    def unread(self) -> int:
        """The lines of the index that were too long to be one."""
        return self._drop.unread

    @property
    def closed(self) -> bool:
        """Whether the drop could not be read at the last look: what
        the session left there was not taken."""
        return self._drop.closed

    def look(self, last: bool = False) -> None:
        """Take what the index gained since the last look, and the
        requests that waited for their answer. At the last look of a
        session that is over nothing is waited for any more, and what is
        left in the drop is taken as the requests that had no answer."""
        most = MOST_INDEX_AT_LAST if last else MOST_INDEX_A_LOOK
        if last:
            # What a session closed to the launcher while it ran: its
            # index is then read from where it was left
            self._drop.open_up()
        for claimed in self._drop.claimed(most):
            ids = _ids(claimed.call)
            if ids is not None and ids in self._noted:
                self._drop.let_go(*claimed.files)
                continue
            if len(self._waiting) >= MOST_WAITING:
                self._count(claimed)
                continue
            self._waiting.append((claimed, time.monotonic()))
        while self._waiting:
            claimed, since = self._waiting[0]
            waited = time.monotonic() - since >= ANSWER_WAIT
            if not self._attempt(claimed, whatever=last or waited):
                break
            self._waiting.popleft()
        if last:
            self._take_unanswered()
            self._calls.close()

    def _attempt(self, claimed: Claimed, whatever: bool) -> bool:
        """Take a request, see _take. One that cannot be taken for what
        the disk says is counted and let go of: the session goes on
        without, and it is said once it is over."""
        try:
            return self._take(claimed, whatever)
        except OSError as problem:
            self._failed(problem)
            self._drop.let_go(*claimed.files)
            return True

    def _failed(self, problem: OSError) -> None:
        self.failed += 1
        self.problem = str(problem)

    def _take(self, claimed: Claimed, whatever: bool) -> bool:
        """Note a request of the index and keep its bodies. Whether it
        was taken: not while its answer does not read whole, unless told
        to take it whatever is there. Raises OSError when it cannot be
        kept or noted."""
        if self._calls.full:
            self._count(claimed)
            return True
        answer = self._drop.body(claimed.response_file)
        if answer.held is None and not whatever:
            return False
        request = self._drop.body(claimed.request_file)
        self._note(with_answer(claimed.call, answer), request, answer)
        self._drop.let_go(*claimed.files)
        return True

    def _note(self, call: Call, request: Body, answer: Body) -> None:
        """Add a request to the record, with what its body measures and
        where its bodies are kept. Raises OSError when they cannot be
        kept, or the record not written."""
        bodies = {BodyKind.REQUEST: request, BodyKind.RESPONSE: answer}
        kept = self._shelf.keep(bodies)
        self._calls.note(dataclasses.replace(with_request(call, request), kept=kept))

    def _count(self, claimed: Claimed) -> None:
        """Count a request of the index that is not noted on its own,
        and let go of its files unread."""
        self._calls.count()
        self._drop.let_go(*claimed.files)

    def _take_unanswered(self) -> None:
        """Note the requests that are still in the drop once the session
        is over: no line of the index came for them, so no answer did."""
        for name in self._drop.requests_left():
            if self._calls.full:
                self._calls.count()
                continue
            try:
                self._note(Call(), self._drop.body(name), Body())
            except OSError as problem:
                self._failed(problem)


def _ids(call: Call) -> tuple[str, str, str] | None:
    """The ids a request is known by, none when it has none, see
    Keeper. The session's word: a line of the index can name those of a
    request noted already, and what it names is then let go of, as a
    session can let go of anything in its drop."""
    ids = (call.request_id, call.message_id, call.message_uuid)
    return ids if any(ids) else None


@dataclass(frozen=True)
class DropNote:
    """What the launcher notes of the drop of a session, next to it and
    out of the session's reach: the project the session is of, and
    whether what the drop holds was taken. The name of a container is
    the last part of the project's path, and one ended without its
    launcher is taken by a later one, of any project, see
    let_go_of_left_drops."""

    project: str
    taken: bool = False

    @staticmethod
    def path(host: Host, session: str) -> str:
        """Where the note of the drop of a session is."""
        return os.path.join(
            host.state.api_drop_dir, f"{NOTE_PREFIX}{session}{NOTE_SUFFIX}"
        )

    @classmethod
    def of(cls, path: str) -> tuple[DropNote, float] | None:
        """As noted at a path, with when it was, by the launcher's clock:
        none without a note, or of one that does not hold up."""
        try:
            with open(path, "rb") as file:
                said = json_object(file.read(NOTE_BYTES)) or {}
                when = os.fstat(file.fileno()).st_mtime
        except OSError:
            return None
        project, taken = said.get("project"), said.get("taken", False)
        if not isinstance(project, str) or not os.path.isabs(project):
            return None
        if type(taken) is not bool:
            return None
        return cls(project, taken), when

    def write(self, path: str) -> None:
        """Note it at a path, in the place of what was noted. Raises
        OSError when it cannot be written."""
        write_whole(path, json.dumps(dataclasses.asdict(self)))


def _session_over(host: Host, name: str) -> bool:
    """Whether the session of a name is over: no launcher has it any
    more, by the claim each holds on its name while it runs (see
    container_name of sandbox/session.py), and its container is gone, as
    session_alive has it. A container can outlive a launcher that was
    killed, and goes on writing to its drop. Not when that cannot be
    told."""
    try:
        claim = try_lock_file(os.path.join(host.state.names_dir, name))
    except OSError:
        return False
    if claim is None:
        return False
    os.close(claim)
    return container_gone(name)


def let_go_of_left_drops(host: Host, session: str | None = None) -> None:
    """Take what the drops of the sessions that ended without their
    launcher hold, and remove them, see _let_go_of_left: what such a
    drop still holds was the last moment of its session. That of a
    session whose launcher has its name now (session) is one, its
    launcher took the name once no container had it, and so is one put
    aside, see _fresh_drop. A note left without its drop goes once its
    session is over. One launcher at a time, under Lock.LEFT_BEHIND: two
    started together would each take what a drop holds, and note every
    request in it twice. The second finds nothing left. Most launches
    find nothing at all, and wait for no other launcher."""
    top = host.state.api_drop_dir
    if not _names_in(top):
        return
    with host.state.locked(Lock.LEFT_BEHIND, _waiting_for_left):
        _let_go_of_left_in(host, top, session)


def _waiting_for_left() -> None:
    """Said by a launcher that let_go_of_left_drops has wait for another."""
    warn(
        "waiting for another launcher to take the requests to the model of"
        " sessions that ended without their launcher"
    )


def _names_in(directory: str) -> list[str]:
    """The names in a directory, none of one that cannot be listed."""
    try:
        with os.scandir(directory) as entries:
            return [entry.name for entry in entries]
    except OSError:
        return []


def _let_go_of_left_in(host: Host, top: str, session: str | None) -> None:
    """let_go_of_left_drops, under its lock: what is in top is listed
    again, another launcher may have taken it meanwhile."""
    names = _names_in(top)
    for name in names:
        drop = os.path.join(top, name)
        if name.startswith(NOTE_PREFIX):
            of = name.removeprefix(NOTE_PREFIX).removesuffix(NOTE_SUFFIX)
            aside = of.endswith(ASIDE_SUFFIX)
            if of not in names and (aside or _session_over(host, of)):
                with contextlib.suppress(OSError):
                    os.unlink(drop)
        elif name.endswith(ASIDE_SUFFIX):
            _let_go_of_left(host, drop, aside=True)
        elif name == session or _session_over(host, name):
            _let_go_of_left(host, drop)


def _let_go_of_left(host: Host, drop: str, aside: bool = False) -> bool:
    """Take what the drop of a session that ended without its launcher
    holds, see _take_left, and remove it, with its note once it is gone:
    tried again by the next launcher when it could not be. Not removed
    when what it holds could not be taken, it is for the next launcher
    to take. Whether it is gone."""
    try:
        _take_left(host, drop, aside)
    except OSError as problem:
        warn(
            f"what a session left in {drop} as its launcher ended could not"
            f" be taken, the next launch tries again: {problem}"
        )
        return False
    if not _removed(drop):
        return False
    with contextlib.suppress(OSError):
        os.unlink(DropNote.path(host, os.path.basename(drop)))
    return True


def _take_left(host: Host, drop: str, aside: bool = False) -> None:
    """Take what the drop of a session that ended without its launcher
    holds, into the record of the project it was of, as its launcher
    noted it (see DropNote), as a launcher takes it at the end of a
    session: the requests its launcher had not taken yet, and those
    that had no answer. Not those it noted already, from the time of its
    note on, see Keeper. Nothing of one noted taken, its launcher was
    killed as it removed it. What was taken is said, and so is a drop
    that is not noted, made by a launcher before notes were kept: which
    project it was of is not known, what it holds is not taken. Not of
    one put aside (aside) by such a launcher, which said so then. Raises
    OSError when it cannot be noted taken."""
    session = os.path.basename(drop)
    found = DropNote.of(DropNote.path(host, session))
    if found is None:
        if aside:
            return
        warn(
            f"what a session left in {drop} as its launcher ended was not"
            " taken, which project it was of is not noted"
        )
        return
    note, since = found
    if note.taken:
        return
    theirs = dataclasses.replace(host, project_dir=note.project)
    # From a moment before the note, by the clock of the file's time,
    # which may tick coarsely: a request of another session of that name
    # noted then has ids of its own
    noted = [
        said
        for said in call_record(theirs).read(
            note.project, since - 1, time.time() + 60, session
        )
        if unrecorded(said) is None
    ]
    calls = SessionCalls(theirs, session)
    calls.noted = len(noted)
    ids = frozenset(
        known for said in noted if (known := _ids(Call.from_note(said))) is not None
    )
    keeper = Keeper(Drop(drop), Shelf(theirs, session, since), calls, ids)
    keeper.look(last=True)
    dataclasses.replace(note, taken=True).write(DropNote.path(host, session))
    if keeper.noted > len(noted):
        warn(
            f"{keeper.noted - len(noted)} requests to the model a session of"
            f" {note.project} left in {drop} as its launcher ended were taken,"
            " --trace shows them"
        )
    _say_what_is_missing(keeper)


def _fresh_drop(host: Host, session: str) -> str:
    """Make the drop of a session, empty, noted to be of its project
    (see DropNote): one left under its name is of a session that ended
    without its launcher, taken and removed first (see _let_go_of_left).
    One that cannot be is put aside under a name no session has, with
    its note, for a later launcher to take and remove, and said: left in
    its place, no later session of that name could have its requests
    kept. Raises OSError when the drop cannot be made or noted."""
    drop = os.path.join(private_dir(host.state.api_drop_dir), session)
    if os.path.lexists(drop) and not _let_go_of_left(host, drop):
        aside = f"{drop}.{time.time_ns()}{ASIDE_SUFFIX}"
        os.rename(drop, aside)
        with contextlib.suppress(FileNotFoundError):
            os.replace(
                DropNote.path(host, session),
                DropNote.path(host, os.path.basename(aside)),
            )
        warn(
            f"what a session left in {aside} cannot be removed, it is yours to,"
            " a later launch takes what it holds and tries again"
        )
    # Noted before it is made: a drop is never there without its note
    DropNote(host.project_dir).write(DropNote.path(host, session))
    os.mkdir(drop, 0o700)
    return drop


def _kept_size(directory: Path) -> int:
    """How much the bodies kept of one session take."""
    total = 0
    with contextlib.suppress(OSError), os.scandir(directory) as entries:
        for entry in entries:
            with contextlib.suppress(OSError):
                total += entry.stat(follow_symlinks=False).st_size
    return total


def let_go_of_old_bodies(host: Host, days: int) -> None:
    """Remove what is kept of the sessions last added to more than so
    many days ago, none of a session that still runs (see
    State.kept_from), and of the oldest ones once there is more than
    MOST_KEPT in all. By when each was last added to: one that is still
    running was just now, as a rule."""
    kept: list[tuple[float, Path]] = []
    try:
        with os.scandir(host.state.api_bodies_dir) as entries:
            for entry in entries:
                with contextlib.suppress(OSError):
                    if entry.is_dir(follow_symlinks=False):
                        kept.append((entry.stat().st_mtime, Path(entry.path)))
    except OSError:
        return
    oldest = host.state.kept_from(days, time.time())
    room = MOST_KEPT
    # The latest first, each as long as there is room for it
    for written, directory in sorted(kept, reverse=True):
        room -= _kept_size(directory)
        if written < oldest or room < 0:
            shutil.rmtree(directory, ignore_errors=True)


def _keep_taking(keeper: Keeper, stop: threading.Event) -> None:
    while True:
        # Once more after the session has ended, for its last requests
        # and for those that had no answer
        last = stop.wait(LOOK_EVERY)
        keeper.look(last=last)
        if last:
            return


def _say_what_is_missing(keeper: Keeper) -> None:
    """Say what of a session's requests was not kept as asked, once it
    is over."""
    if keeper.failed:
        warn(
            f"{keeper.failed} requests to the model could not be kept: {keeper.problem}"
        )
    if keeper.unkept:
        warn(
            f"{keeper.unkept} requests to the model were noted without"
            " their bodies, the launcher keeps no more than"
            f" {MOST_A_SESSION >> 20} MB of them in one session"
        )
    if keeper.closed:
        warn(
            "the requests to the model could not be taken, the session"
            " closed the directory they are left in: what it sent is not"
            " known"
        )
    if keeper.unread:
        warn(
            f"{keeper.unread} lines of the index of the requests to the"
            " model were too long to be read, what they told of is not"
            " noted"
        )


@contextmanager
def api_logged(settings: Settings, host: Host, session: str) -> Iterator[list[RunArg]]:
    """While a session runs, take what Claude Code sends to the model and
    what is answered out of the session's drop, see the module. Gives the
    options of docker run that have the session write there, none unless
    CLAUDE_AIRLOCK_API_LOG is on."""
    # Also when it is off: what was kept while it was on goes all the
    # same, a body is not kept for longer because nothing is added
    let_go_of_old_bodies(host, settings.keep_days)
    let_go_of_left_drops(host, session)
    if not settings.api_log:
        yield []
        return
    try:
        drop = _fresh_drop(host, session)
    except OSError as problem:
        # Asked for and not to be had: not a session without it
        raise Fatal(f"the requests to the model cannot be kept: {problem}") from problem
    keeper = Keeper.of(host, session, drop, time.time())
    taking: threading.Thread | None = None
    try:
        with in_background(_keep_taking, keeper) as taking:
            yield api_log_args(drop)
    finally:
        _say_what_is_missing(keeper)
        _let_go_of_own(host, session, drop, taking)


def _let_go_of_own(
    host: Host, session: str, drop: str, taking: threading.Thread | None
) -> None:
    """Remove the drop of a session that is over, with its note, once
    what takes from it is done: noted taken first, nothing is taken of it
    again whether it goes or not. One that what takes from it is still
    at is left as it is, noted not taken, for the next launch to take
    what it holds, see let_go_of_left_drops."""
    if taking is not None and taking.is_alive():
        warn(
            f"what the session left in {drop} is left there, the next launch"
            " takes what the launcher did not"
        )
        return
    note = DropNote.path(host, session)
    with contextlib.suppress(OSError):
        DropNote(host.project_dir, taken=True).write(note)
    if _removed(drop):
        with contextlib.suppress(OSError):
            os.unlink(note)
    else:
        warn(f"what the session left in {drop} cannot be removed, it is yours to")
