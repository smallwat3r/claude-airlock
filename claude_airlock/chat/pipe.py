"""Claude Code at the other end of a pipe: the process a chat talks to,
what it is told, and what it says as it comes.

Claude Code runs in its print mode and speaks JSON Lines over its standard
input and output, the protocol of the Agent SDK. A line each way is one
object: a prompt, a request (to interrupt, to change the mode) or the
answer to one of its own going in, what it does and asks coming out.

What comes out is the session's to write, as its transcript is. It is
bounded as it is read here, and what is taken from it is checked for being
what it should be in said.py."""

from __future__ import annotations

import collections
import contextlib
import enum
import itertools
import json
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..docker import docker_popen, unstartable
from ..events import clean
from ..files import MOST_LINE_HELD, bounded_lines, held_object
from ..notice import warn
from ..report.layout import GUTTER
from ..report.transcripts.kinds import Block, Entry
from .said import given

# What claude is run with: print mode, JSON Lines both ways, its questions
# about permissions asked over the same pipe, and a reply told as it is made
CHAT_ARGS = (
    "--print",
    "--verbose",
    "--input-format=stream-json",
    "--output-format=stream-json",
    "--permission-prompt-tool=stdio",
    "--include-partial-messages",
)
# A line longer than this is not taken in, nor is one that holds more
# once read than a line may (MOST_LINE_HELD): Unread stands for it. No
# more than so many wait to be taken in, nor more bytes of them than
# BACKLOG_BYTES, as they are held (see held_size): a line can be long, a
# result with a picture in it is, but not a thousand of them at once
LINE_LIMIT = 64 << 20
BACKLOG = 1000
BACKLOG_BYTES = 256 << 20
# No more than so many lines wait to be said to claude, see Agent.send,
# and room for so many more that answer what it asked, see Agent.respond:
# claude waits for each answer, and its turn with it, a user who typed
# ahead of a session that did not read is not to leave it without one
SAID_BACKLOG = 256
ANSWERS_ROOM = 128
# Nor more bytes than this together, but for one line alone: an answer
# gives back what claude asked with, as large as a line of it can be, and
# a session can stop claude from reading what it is told while it goes on
# asking
SAID_BYTES = 64 << 20
# Of a line claude writes that is no object, what is shown
PLAIN_WIDTH = 2000
# No more lines than this are shown of what a session still writes to its
# errors once claude has ended, when nobody listens to them any more: a
# session that wrote there faster than it was listened to leaves as much
# behind as its pipe and what reads it hold, tens of thousands of lines.
# Enough for what docker says of how the session ended
LAST_WORDS = 20
# What is said of the rest of them, once
NO_MORE = "the session wrote more to its errors as it ended, which is not shown"
# Seconds a session whose pipes cannot all be read is given to end at
# each step of stopping it, see Agent._stop
STOP_STEP = 2.0
# Seconds claude is given to answer a request of the chat's, which it
# does at once: past them the user is told that no answer came (see
# Agent.late), and what waits for one in its place waits no longer (see
# rewind.py)
ANSWER_DUE = 10.0
# What a request was refused for when claude gives no reason
REFUSED = "claude refused"


@dataclass(frozen=True)
class Answer:
    """What claude answered to a request of the chat's, read in the one
    place there is (see read): whether it did what was asked, why not,
    as a line of the chat's says it (see given) and never empty for a
    refusal, what it gave with its answer, nothing when it gave none,
    and when it was asked, as time.monotonic has it. All of it is the
    session's to write: a process of it can answer what the chat asks
    with anything."""

    ok: bool
    reason: str
    result: dict
    asked: float

    @classmethod
    def read(cls, response: dict, asked: float) -> Answer:
        """The answer a response of claude's is, to what was asked then."""
        ok = response.get("subtype") == "success"
        result = response.get("response")
        reason = "" if ok else given(response.get("error")) or REFUSED
        return cls(ok, reason, result if isinstance(result, dict) else {}, asked)

    def refused(self, why: object) -> str:
        """Why what was asked was not done, for an answer that says yes
        and gives what says no (see rewind.py): the reason it gives
        there, as a line of the chat's says it."""
        return self.reason or given(why) or REFUSED


# What is told the answer claude gives to a request of the chat's
type OnAnswer = Callable[[Answer], None]
# What asks claude for something a line of the user's asks of it, given
# the subtype of the request, what is told its answer and what more it
# says, and gives the id the answer will name, see Chat._request
type Request = Callable[..., str]


@dataclass
class Asked:
    """A request of the chat's that waits for its answer: what it asked
    for (its subtype), what is told the answer, when it was asked, and
    whether it was said to be late, see Agent.late."""

    subtype: str
    take: OnAnswer
    at: float
    late: bool = False


class Errors(Protocol):
    """Where what the session still writes to its errors once claude has
    ended is written, see Agent._read_errors: the page of the chat, which
    writes it among its lines (see Page), or the launcher's own errors.
    The session's word, and a line of the launcher's own under a label."""

    def put_said(self, texts: list[str]) -> None: ...

    def note(self, label: str, text: str) -> None: ...


class LauncherErrors:
    """The launcher's own errors, where what the session writes there is
    written when no chat is to write it: each line of it behind the
    gutter, as a chat writes it (see Page.said), not where a line of the
    launcher's starts."""

    def put_said(self, texts: list[str]) -> None:
        for text in texts:
            for line in clean(text).splitlines() or [""]:
                print(GUTTER + line, file=sys.stderr)

    def note(self, _label: str, text: str) -> None:
        warn(text)


class Unread(enum.Enum):
    """What stands, among what claude said, for a line of its that was
    not taken in: too long, or holding too much once read. Nothing is
    known of what it said, which may be a request claude waits for the
    answer to, or the end of a turn: that there was such a line is not
    to go without a word."""

    LINE = enum.auto()


# What claude said, as it waits to be taken in: an object, the text of a
# line that is none, what stands for a line that was not read, then None
# when claude has ended
type Said = dict | str | Unread | None


class Backlog:
    """What claude said and waits to be taken in, bounded by how many and
    by how large they are together: past either, what is to be added
    waits, and claude with it on a pipe that is no longer read. What is
    said is the session's to write, and to write a lot of."""

    def __init__(self, most: int = BACKLOG, most_bytes: int = BACKLOG_BYTES) -> None:
        self._most = most
        self._most_bytes = most_bytes
        self._held: collections.deque[tuple[Said, int]] = collections.deque()
        self._bytes = 0
        self._changed = threading.Condition()

    def _full(self, size: int) -> bool:
        # One alone always fits, however large: it is bounded as a line
        if not self._held:
            return False
        return len(self._held) >= self._most or self._bytes + size > self._most_bytes

    def put(self, item: Said, size: int = 0, timeout: float | None = None) -> None:
        """Add what was said, of so many bytes as it was read. Waits for
        room, raises queue.Full when there is none within the timeout."""
        with self._changed:
            if not self._changed.wait_for(lambda: not self._full(size), timeout):
                raise queue.Full
            self._held.append((item, size))
            self._bytes += size
            self._changed.notify_all()

    def get(self, timeout: float | None = None) -> Said:
        """Take the oldest, raises queue.Empty when there is none within
        the timeout."""
        with self._changed:
            if not self._changed.wait_for(lambda: bool(self._held), timeout):
                raise queue.Empty
            item, size = self._held.popleft()
            self._bytes -= size
            self._changed.notify_all()
            return item


def _line(message: dict) -> bytes | None:
    """A message to claude as the line it is said in, none for one that
    cannot be written as JSON: what claude gave back as it gave it,
    nested as deep as could just be read."""
    try:
        return json.dumps(message).encode() + b"\n"
    except (ValueError, TypeError, RecursionError):
        return None


class Agent:
    """Claude Code in its container, spoken to over the pipes of the
    docker command that runs it. With run, what starts that command in
    docker's place, given what docker_popen is. With late, where what
    the session writes to its errors once claude has ended is written,
    see _read_errors."""

    def __init__(
        self,
        docker_args: list[str],
        on_end: Callable[[], None],
        run: Callable[..., subprocess.Popen] = docker_popen,
        late: Errors | None = None,
    ):
        try:
            # A session of its own: Ctrl-C at the terminal is for the chat
            # to pass on as an interrupt, not for docker to end claude with
            self._process = run(
                *docker_args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                # Read and cleaned as the rest is, see _read_errors
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as problem:
            raise unstartable(problem, docker_args) from None
        self._on_end = on_end
        self._late = late or LauncherErrors()
        # What is to be said to claude, a line each, then None when no
        # more is: written by a thread of its own, see _write. Added to
        # one at a time, how many wait is what may be added, see _say
        self._to_say: queue.Queue[bytes | None] = queue.Queue(
            SAID_BACKLOG + ANSWERS_ROOM
        )
        self._saying = threading.Lock()
        # How many bytes wait to be said, see _say
        self._waiting_bytes = 0
        # Set once nothing more is written to claude: its input was closed
        # or could not be written to, see _write
        self._unwritten = threading.Event()
        self._requests = itertools.count(1)
        # What waits for the answer to a request of the chat's, by the id
        # it was asked under
        self._answers: dict[str, Asked] = {}
        # Those of them the chat does not wait for the answer to
        self._unwaited: set[str] = set()
        self._asking = threading.Lock()
        # What claude said, see Said
        self.messages = Backlog()
        self.ended = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._errors = threading.Thread(target=self._read_errors, daemon=True)
        self._writer = threading.Thread(target=self._write, daemon=True)
        try:
            self._errors.start()
            self._reader.start()
            self._writer.start()
        except BaseException:
            # A thread that cannot be started, the launcher may be at
            # its limit of them: the session it has started is not left
            # running with nothing to talk to it, nor to stop it
            self._stop()
            raise

    def _stop(self) -> None:
        """End a session the chat has no way to talk to: told that no
        more prompts come, by its input closed, then its docker command
        ended, see end_command."""
        with contextlib.suppress(OSError, ValueError):
            if self._process.stdin:
                self._process.stdin.close()
        if not self.over_within(STOP_STEP):
            self.end_command()

    def end_command(self) -> bool:
        """End the docker command that runs the session, for one docker
        did not stop: terminated, which docker passes on to claude as a
        signal, then killed. Whether it has ended. What becomes of its
        container is the launcher's, which removes it once the session
        is over, and leaves the check of what it left for a launch that
        sees it gone (see recorded_session)."""
        for end in (self._process.terminate, self._process.kill):
            with contextlib.suppress(OSError):
                end()
            if self.over_within(STOP_STEP):
                return True
        return False

    def _write(self) -> None:
        """Say to claude what waits to be said, in the order it was
        given. In a thread of its own: a session that stops reading what
        it is told, and goes on asking, would otherwise hold whoever
        answers it on a pipe that is full, the thread that listens and
        acts on Ctrl-C, and with it the chat."""
        pipe = self._process.stdin
        try:
            while pipe:
                line = self._to_say.get()
                if line is not None:
                    with self._saying:
                        self._waiting_bytes -= len(line)
                try:
                    if line is None:
                        pipe.close()
                        return
                    pipe.write(line)
                    pipe.flush()
                except (OSError, ValueError):
                    # One that has ended: nothing more is said to it. Closed
                    # here, what is left in its buffer with it: else written
                    # when the chat ends, and said to have failed then
                    with contextlib.suppress(OSError, ValueError):
                        pipe.close()
                    return
        finally:
            # What is given from here on is not said, and is told so
            self._unwritten.set()

    def _read(self) -> None:
        """Take in what claude says, a line each, until it has ended. A
        line that is too long, or holds too much once read, is not: what
        stands for it is, once for the whole of it (see Unread)."""
        out = self._process.stdout
        try:
            for line in bounded_lines(out, LINE_LIMIT) if out else ():
                # What it takes once read, which is what waits: a line
                # of small values takes dozens of times its length
                found, held = (None, 0) if line is None else held_object(line)
                if line is None or held > MOST_LINE_HELD:
                    self.messages.put(Unread.LINE)
                    continue
                # Not an object: claude run for something else than a
                # conversation, which is then shown as it is written
                plain = line[:PLAIN_WIDTH].decode("utf-8", "replace")
                self.messages.put(plain if found is None else found, held)
        finally:
            # What it had to say for itself as it ended comes first
            self._errors.join(1.0)
            self.ended.set()
            self._on_end()
            self.messages.put(None)

    def _read_errors(self) -> None:
        """Pass on what the session writes to its errors, as lines that
        are no object: docker's own word when it cannot run the session,
        and whatever a process of the session writes there, which is not
        to reach the terminal as it is. Once claude has ended, written
        where late says, as the session's word: the chat may still read
        a line, and what is written goes above it."""
        errors = self._process.stderr
        # How many lines came once nobody listened any more
        late = 0
        while errors:
            line = errors.readline(PLAIN_WIDTH)
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip("\n")
            if not text.strip() or self._passed_on(text, len(line)):
                continue
            # Nobody listens any more, and nothing counts what is left
            # out as PlainLines does: the first of them are shown, the
            # rest is said to be there. Read to the end all the same,
            # for docker not to wait on a pipe that is full
            late += 1
            if late <= LAST_WORDS:
                self._late.put_said([text])
            elif late == LAST_WORDS + 1:
                self._late.note("chat", NO_MORE)

    def _passed_on(self, text: str, size: int) -> bool:
        """Have a line of the errors wait to be taken in with what claude
        said. Whether it does: not once claude has ended. Without room
        for it, it waits for some, and whatever writes there waits with
        it on a pipe that is no longer read, as claude does. Written
        around a listener that is slow, it would be on the terminal
        among the lines of the chat wherever it came, and for as long
        as a session cares to write."""
        while not self.ended.is_set():
            with contextlib.suppress(queue.Full):
                self.messages.put(text, size, timeout=1.0)
                return True
        return False

    def send(self, message: dict) -> bool:
        """Say something to claude, nothing to one that has ended. It is
        said in its turn, see _write. Whether it is: not once as much
        waits to be said as SAID_BACKLOG, to a session that does not
        read it, nor once nothing more is written to it (see _write),
        nor what cannot be written as JSON, see _line."""
        line = _line(message)
        return line is not None and self._say(line, SAID_BACKLOG)

    def _say(self, line: bytes, most: int) -> bool:
        """Have a line said in its turn, unless as many wait to be said
        as most, or as many bytes as SAID_BYTES would with it, or nothing
        more is written to claude. Whether it is."""
        with self._saying:
            if self._unwritten.is_set() or self._to_say.qsize() >= most:
                return False
            if self._to_say.qsize() and self._waiting_bytes + len(line) > SAID_BYTES:
                return False
            try:
                self._to_say.put_nowait(line)
            except queue.Full:
                # Taken by the None of close, which has no room kept
                return False
            self._waiting_bytes += len(line)
        return True

    def prompt(self, text: str, given_as: str = "") -> bool:
        """Give claude what the user asks, whether it could be, see
        send. With the id claude is to know it by, see rewind.py."""
        content = [{"type": Block.TEXT, "text": text}]
        message = {"role": "user", "content": content}
        said = {"type": Entry.USER, "message": message}
        return self.send({**said, "uuid": given_as} if given_as else said)

    def request(
        self,
        subtype: str,
        on_answer: OnAnswer | None = None,
        waited: bool = True,
        **more: object,
    ) -> str:
        """Ask claude for something of its own doing. The id its answer
        will name, which on_answer is given when it comes, see answered,
        empty when it could not be asked (see send): nothing then waits
        for an answer. Not waited for when the chat goes on the same
        without the answer, see pending."""
        asked = f"chat-{next(self._requests)}"
        request = {"subtype": subtype, **more}
        if on_answer:
            # Before it is asked: the answer may come at once
            with self._asking:
                self._answers[asked] = Asked(subtype, on_answer, time.monotonic())
                if not waited:
                    self._unwaited.add(asked)
        said = {"type": "control_request", "request_id": asked, "request": request}
        if self.send(said):
            return asked
        with self._asking:
            self._answers.pop(asked, None)
            self._unwaited.discard(asked)
        return ""

    def answered(self, message: dict) -> None:
        """Take in what claude answers to a request of the chat's, for
        what waits for it, which is told it as it is read here, see
        Answer. Nothing waits for the answer to an interrupt, which
        shows in how its turn ends."""
        response = message.get("response")
        asked = response.get("request_id") if isinstance(response, dict) else None
        if not isinstance(response, dict) or not isinstance(asked, str):
            return
        with self._asking:
            waits = self._answers.pop(asked, None)
            self._unwaited.discard(asked)
        if waits:
            waits.take(Answer.read(response, waits.at))

    @property
    def pending(self) -> bool:
        """Whether a request of the chat's waits for its answer, of
        those that are waited for."""
        with self._asking:
            return bool(self._answers.keys() - self._unwaited)

    def late(self, after: float = ANSWER_DUE) -> list[str]:
        """What the chat asked claude for and waits for that has had no
        answer for so many seconds, each by what it asked for (its
        subtype) and told once: for the user to be told that no answer
        came, see Chat. Its answer is still told when it comes."""
        now = time.monotonic()
        with self._asking:
            late = [
                waits
                for asked, waits in self._answers.items()
                if asked not in self._unwaited
                and not waits.late
                and now - waits.at >= after
            ]
            for waits in late:
                waits.late = True
        return [waits.subtype for waits in late]

    def respond(self, asked: str, decision: dict) -> bool:
        """Answer what claude asked under an id, whether the answer is
        said. Said while what else is told waits, in the room kept for
        answers past SAID_BACKLOG (see ANSWERS_ROOM): claude waits for
        it, and its turn with it. An answer that cannot be written as
        JSON, one that gives back an input too deep to be, is a refusal,
        for the same reason."""
        response = {"request_id": asked, "subtype": "success", "response": decision}
        line = _line({"type": "control_response", "response": response})
        if line is None:
            return self.refuse(asked, "the answer could not be said")
        if self._say(line, SAID_BACKLOG + ANSWERS_ROOM):
            return True
        # One too large to wait with the others is a refusal, which is not
        # (see SAID_BYTES): claude is not left without an answer
        self.refuse(asked, "the answer could not be said with what waits")
        return False

    def refuse(self, asked: str, why: str) -> bool:
        """Say that what claude asked under an id is not answered, as an
        answer is said (see respond), and whether it is."""
        response = {"request_id": asked, "subtype": "error", "error": why}
        line = _line({"type": "control_response", "response": response})
        return line is not None and self._say(line, SAID_BACKLOG + ANSWERS_ROOM)

    def close(self) -> None:
        """Say that no more prompts come, which is how claude is left,
        once what waits to be said was. Not waited for: a session that
        does not read is ended by stopping it."""
        with contextlib.suppress(queue.Full):
            self._to_say.put_nowait(None)

    def drain(self) -> bool:
        """Let go of what claude still says, for it not to wait on a full
        pipe. Whether it may say more."""
        with contextlib.suppress(queue.Empty):
            self.messages.get(timeout=0.1)
        return self._reader.is_alive()

    def status(self) -> int:
        return self._process.wait()

    def over_within(self, seconds: float) -> bool:
        """Whether the session has ended, once that long was waited."""
        try:
            self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return True
