"""What stops a turn of a chat for what claude was given to read: the
result of a call that shows a sign of being written to instruct it, see
planted.py.

Looked for in what claude says over the pipe, where a result is as soon
as claude has it: a line of the transcript comes later, and the model
needs no longer than that for its next call. The turn is stopped before
that call where it can be, nothing is taken back: claude has read the
text, and whether it goes on with it in the conversation is the user's
to say. What they said yes to is not asked of again, see Guard. How the
turn is stopped, and the user asked, is Brake's to do."""

from __future__ import annotations

import enum
import hashlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from ..events import clean, labelled
from ..report.layout import ALERT, Layout, Shown
from ..report.transcripts.calls import SERVER_CALLS
from ..report.transcripts.entries import block_text, content_blocks
from ..report.transcripts.kinds import Block, Entry
from ..report.transcripts.outcomes import (
    SERVER_RESULTS,
    read_source,
    result_planted,
    said_source,
    server_output,
)
from ..report.transcripts.planted import Planted
from .asking import ASKED_STYLE, said_yes
from .followed import ASK_SETTLE
from .parts import Parts
from .said import NAME_KEPT, keep_open, kept_id
from .tasks import Running, still_running
from .terminal.page import Page
from .turn import READY_STYLE, Turn

# The blocks of what the model replied that are calls: of a tool of
# Claude Code's, and of one that ran on Anthropic's side, whose result
# comes in what the model replied too, next to it (see SERVER_RESULTS)
CALLS = frozenset({Block.TOOL_USE, *SERVER_CALLS})
# Of where a call reads from that is kept to be said, see said_source: a
# command can be of any length
SOURCE_WIDTH = 1000
# The signs the user went on with that are remembered, each with where
# it was read
MOST_ACCEPTED = 10_000
# What the user is asked once a turn was stopped, where there is one to
# answer, and when the answer is no yes: the conversation is cleared for
# a yes to the second alone, it cannot be brought back
GO_ON = "go on with it in the conversation? [y/N] "
CLEAR = "clear the conversation, and what claude read with it? [y/N] "
# What is said where the user is not asked, or gave no answer: what
# claude is told next does not take the text back
STILL_READ = "what it read stays in the conversation, only /clear takes it out"
# Said once the user answered for a turn that was stopped and the
# conversation is kept, in the colour of a turn that is over: nothing
# goes on until they type. And how it is said while what claude left
# running in the background still runs, which it was asked to stop
WAITING = "nothing runs, claude waits for you: type how to go on, or continue"
WAITING_THOUGH = (
    "claude waits for you though {left}: a turn it starts by itself is"
    " stopped, type how to go on, or continue"
)
# Said of what claude left running once a turn that was stopped is over,
# which it is asked to stop, and of a turn claude starts with nothing sent
# since a stop, which is stopped too
LEFT_RUNNING = "stopping what claude left running, {left}"
OWN_TURN = (
    "STOPPED a turn claude started after the stop, with nothing sent since:"
    " it waits for you"
)
# Seconds a turn that was stopped is given to end, before the
# conversation is cleared, and claude is given to say that it cleared it
# once asked: /clear is a command of Claude Code's own, done at once
STOP_QUIET = 10.0
CLEAR_WAIT = 10.0
# What is said where the conversation is not cleared though the user said
# to: what claude read is still in it
NOT_CLEARED = "NOT cleared, what claude read is still in the conversation"
# The texts found that are shown with why a turn was stopped, the rest
# counted: the question is about all of them, and each is shown again with
# the result it was found in, once the transcript has that
MOST_EXCERPTS = 3


def excerpts_said(page: Page, found: tuple[Planted, ...]) -> list[Shown]:
    """What was read where the signs a turn is stopped for were found,
    as the session's word (see Page.said): the user is asked about it
    before the transcript has the result it is in, which a look of what
    is followed shows later. Each text once, under where it was read and
    what was found when there are several, no more than MOST_EXCERPTS
    of them, the rest counted."""
    first: dict[str, Planted] = {}
    for sign in found:
        if sign.excerpt:
            first.setdefault(sign.excerpt, sign)
    signs = list(first.values())
    several = len(signs) > 1
    shown: list[Shown] = []
    for sign in signs[:MOST_EXCERPTS]:
        if several:
            where = f" in {sign.where}" if sign.source else ""
            shown += page.header([labelled("chat", f"read{where}, {sign.sign}:")])
        shown += page.said([sign.excerpt])
    more = len(signs) - MOST_EXCERPTS
    if more > 0:
        shown += page.header([labelled("chat", f"and {more} more, --trace has them")])
    return shown


class Interrupt(enum.Enum):
    """What came of asking claude to stop, see Brake: asked in a turn
    that was known to run, asked between turns, or not asked, as what is
    said to a session that does not read what it is told is not."""

    IN_TURN = enum.auto()
    BETWEEN_TURNS = enum.auto()
    NOT_SENT = enum.auto()


# What is said in the place of a stop that could not be asked for, and
# what the user can do about it
NOT_STOPPED = "COULD NOT STOP claude"
NOT_SENT = (
    "the request to stop was not sent, the session does not read what it is"
    " told: Ctrl-C twice stops it in a turn, /exit then Ctrl-C between turns"
)


def stop_said(found: tuple[Planted, ...], stop: Interrupt, asked: bool) -> list[str]:
    """What a chat says of claude stopped for these signs, in a turn or
    between two, or that it could not be: why, and what is the user's to
    do unless they are asked."""
    why = ", ".join(dict.fromkeys(sign.sign for sign in found))
    sources = ", ".join(dict.fromkeys(sign.where for sign in found if sign.source))
    where = f" in {sources}" if sources else ""
    what = {
        Interrupt.IN_TURN: "STOPPED the turn",
        Interrupt.BETWEEN_TURNS: "STOPPED claude between turns",
        Interrupt.NOT_SENT: NOT_STOPPED,
    }[stop]
    said = [f"{what}: what claude was given to read{where} {why}"]
    if stop is Interrupt.NOT_SENT:
        said.append(NOT_SENT)
    if not asked:
        said.append(STILL_READ)
    return [labelled("chat", line) for line in said]


@dataclass(frozen=True)
class Called:
    """A call that has no result yet: its tool, what it reads as it is
    remembered by (see _source_of), and where that is said to be from
    (see said_source)."""

    tool: str
    source: str
    said: str


def _source_of(tool: str, given: object) -> str:
    """What a call reads, as what it is remembered by: the file or the
    page when it names one, else all it was called with. No longer than a
    digest, a command can be of any length."""
    what = read_source(given) or clean(given)
    return _digest(f"{tool}\0{what}")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _key(source: str, sign: Planted, read: str) -> tuple[str, str, str]:
    """What a sign the user answered for is remembered by: where it was
    read, which sign, and all of what was read there, by its digest. Not
    the place the sign was found at alone, which is the first of them: a
    text that has the same one and more after it, a second place written
    to instruct claude, is not the text the user went on with."""
    return source, sign.sign, read


class Guard:
    """Reads what claude and its subagents say and are given, and finds
    the results a turn is stopped for. Not those the user went on with
    before: a source is asked of once for a sign and the text that was
    read there, all of it, the trace flags it each time. A page that
    reads otherwise the next time is asked of again, in whatever part: it
    can change between two reads, and what was shown of it is the first
    place a sign is at, not what came to be written after that."""

    def __init__(self) -> None:
        # Each call that has no result yet, by its id, see keep_open
        self._calls: dict[str, Called] = {}
        # Whether the user is asked, or about to be, if claude goes on
        # with what the turns were stopped for
        self._asking = False
        # Each sign a turn was stopped for with its source and what was
        # read (see _key), those the user has not answered for yet and
        # those they went on with
        self._asked: set[tuple[str, str, str]] = set()
        self._accepted: set[tuple[str, str, str]] = set()
        # Heard by who listens to claude, answered by who asks the user:
        # what is found is either answered for with the rest or asked of
        # anew, never neither
        self._lock = threading.Lock()
        # Whether claude was heard to call a tool of Claude Code's, and to
        # be given the result of one, see blind
        self._called = False
        self._given_any = False

    def heard(self, message: dict) -> tuple[Planted, ...]:
        """Take in what claude said or was given. The signs a turn is
        stopped for, of the results it was given with it: of a call of
        Claude Code's in what claude is given, and of a call that ran on
        Anthropic's side in what the model replied, as the trace reads
        it (see server_output)."""
        replied = message.get("type") == Entry.ASSISTANT
        found: list[Planted] = []
        for block in content_blocks(message):
            kind = block.get("type")
            if not isinstance(kind, str):
                continue
            if replied and kind in CALLS:
                self._called_with(block)
            elif replied and kind in SERVER_RESULTS:
                output, _ = server_output(block)
                found += self._given(block.get("tool_use_id"), output)
            elif not replied and kind == Block.TOOL_RESULT:
                self._given_any = True
                output = block_text(block.get("content"))
                found += self._given(block.get("tool_use_id"), output)
        return tuple(found)

    def question(self) -> bool:
        """Whether the user is to be asked if claude goes on with what a
        turn was just stopped for: not while they are asked already, the
        answer to that is for all that was found until it is given."""
        with self._lock:
            asking, self._asking = self._asking, True
        return not asking

    def answered(self, went_on: bool) -> None:
        """The user answered for what the turns were stopped for. Gone
        on with, none is stopped again for the same sign of the same
        source that reads the same throughout. Not gone on with, or not
        answered, it stops a turn the next time too."""
        with self._lock:
            if went_on:
                if len(self._accepted) + len(self._asked) > MOST_ACCEPTED:
                    # Asked of again, rather than kept without end
                    self._accepted.clear()
                self._accepted |= self._asked
            self._asked.clear()
            self._asking = False

    @property
    def blind(self) -> bool:
        """Whether claude was heard to call a tool of Claude Code's and
        never to be given a result: a version of Claude Code that no
        longer says the results over the pipe would leave nothing to stop
        a turn for, and nothing else would tell."""
        return self._called and not self._given_any

    def _called_with(self, block: dict) -> None:
        """Remember a call until its result is given, see keep_open. Not
        one whose id cannot be kept: its result is looked at as that of a
        call that was not seen. Its tool no longer than a name is kept,
        a longer one is of no tool whose result is passed over."""
        if block.get("type") == Block.TOOL_USE:
            self._called = True
        call = kept_id(block.get("id"))
        if call is None:
            return
        tool, given = str(block.get("name"))[:NAME_KEPT], block.get("input")
        said = said_source(given)[:SOURCE_WIDTH]
        keep_open(self._calls, call, Called(tool, _source_of(tool, given), said))

    def _given(self, said: object, output: str) -> tuple[Planted, ...]:
        """The signs that a turn is stopped for in what a call gave claude
        to read, by the id of the call its result names, of any tool when
        the call was not seen: its source is not known then, and nothing
        is remembered of it."""
        call = self._calls.pop(str(said), None)
        if call is None:
            return tuple(sign for sign in result_planted("", output) if sign.stops)
        found = tuple(
            sign for sign in result_planted(call.tool, output, call.said) if sign.stops
        )
        if not found:
            return ()
        # Of all that was read, once for the signs found in it
        read = _digest(output)
        with self._lock:
            new = tuple(
                sign
                for sign in found
                if _key(call.source, sign, read) not in self._accepted
            )
            if len(self._asked) < MOST_ACCEPTED:
                self._asked.update(_key(call.source, sign, read) for sign in new)
        return new


class Brake:
    """Stops a turn for what claude was just given to read, as Guard
    finds it, and asks the user whether claude goes on with it. Given the
    parts of the chat it writes to and asks through, and what it steers
    of the chat: interrupt asks claude to stop, whether a turn is known
    to run or not, and says what came of it, send gives claude a prompt,
    gone says whether there is nobody left to ask, or to ask for, and
    stopped is told once claude was stopped and that was said.

    Claude goes on with nothing until the user sends a prompt: what it
    left running in the background is stopped once the turn is over, and
    a turn it starts meanwhile is stopped too (see turn_over, own_turn).
    Asked between turns, claude stops what runs in the background, and
    takes up what one gives when it ends: a turn of its own, with what it
    read in it."""

    def __init__(
        self,
        guard: Guard,
        parts: Parts,
        interrupt: Callable[[], Interrupt],
        send: Callable[[str], None],
        gone: Callable[[], bool],
        stopped: Callable[[], None] = lambda: None,
    ):
        self._guard = guard
        self._parts = parts
        self._interrupt = interrupt
        self._send = send
        self._gone = gone
        self._told_stopped = stopped
        # Set when a turn was stopped and cleared when the user sends a
        # prompt, see stopped: by the thread that listens to claude, the
        # one that reads the user and the one that asks them
        self._stopped = threading.Event()
        # Set once claude says it cleared the conversation, see cleared
        self._cleared = threading.Event()

    @property
    def stopped(self) -> bool:
        """Whether a turn was stopped and the user sent nothing since."""
        return self._stopped.is_set()

    def sent(self) -> None:
        """The user sent claude a prompt: what comes of it is theirs."""
        self._stopped.clear()

    def cleared(self) -> None:
        """Claude said that it cleared the conversation, see _start_anew."""
        self._cleared.set()

    def heard(self, message: dict) -> None:
        """Take in what claude or a subagent of its said, or was given,
        and stop the turn for what of it Guard finds."""
        found = self._guard.heard(message)
        if found:
            self._stop(found)

    def _say(self, lines: list[Shown]) -> bool:
        """Write what is said of a stop, as many of its lines as the
        window of the page for them has room for (see Page.stops_window),
        and whether any was written: a process of the session can write
        what claude is given to read over the pipe, a result to stop for
        with each line, as fast as it likes."""
        page = self._parts.page
        shown = page.stops_window.fitted(lines, 0)
        page.put(shown)
        return bool(shown)

    def _stop(self, found: tuple[Planted, ...]) -> None:
        """Stop the turn for what claude was just given to read: first of
        all, its next call may be a moment away. Claude has read the
        text, so whether it goes on with it is the user's to say, and
        what it asked meanwhile is refused: the question before the user
        goes at once. Then why is said, under the call it is of as far as
        it is shown by then, waiting for no more of it, with what was read
        (see excerpts_said): the result it is in may not be in the
        transcript yet, which the question would come before. The user is
        asked where there is one to answer, once for all that is found
        until they did, under the rest of what the turn did, and what they
        type until that question comes was typed for the one that went
        (see Asker.give_up): a y among it is no prompt."""
        parts = self._parts
        stop = self._interrupt()
        self._stopped.set()
        if parts.turns.running:
            parts.turns.current.guarded = True
        asks = parts.console.interactive
        first = self._guard.question() if asks else True
        if first:
            # Not the question of an earlier stop, which is for this too
            parts.asker.give_up(replaced=asks)
        parts.followed.show(now=True)
        why, *then = stop_said(found, stop, asks)
        page = parts.page
        # Why, what was read, then what is the user's to do: all of it
        # ahead of the question, which is about what was read
        excerpts = excerpts_said(page, found)
        said = [*page.header([why], ALERT), *excerpts, *page.header(then, ALERT)]
        if self._say(said):
            parts.console.bell()
        self._told_stopped()
        if asks and first:
            parts.followed.settle(ASK_SETTLE)
            parts.asked.then(self._ask_to_go_on)

    def blind(self, turn: Turn) -> bool:
        """Whether the brake cannot see what claude reads, as a turn that
        is over tells: one that ended as turns do, with calls made in the
        chat and no result given, see Guard.blind. Not one that was
        stopped or interrupted, whose call may have had no result."""
        return not turn.stopped and self._guard.blind

    def turn_over(self, turn: Turn) -> None:
        """A turn is over. Once one that was stopped is, what claude left
        running in the background still reads, and claude would take up
        what it gives when it ends: claude is asked again to stop, now
        between turns, and that is said. Not once the user has sent a
        prompt since, which goes on as they say."""
        left = still_running(self._parts.tasks.running)
        if not (turn.guarded and self.stopped and left):
            return
        said = LEFT_RUNNING.format(left=left)
        if self._interrupt() is Interrupt.NOT_SENT:
            said = f"{NOT_STOPPED} from what it left running, {left}: {NOT_SENT}"
        self._say(self._parts.page.header([labelled("chat", said)]))

    def own_turn(self) -> None:
        """Claude starts a turn that no prompt sent just then started: as
        it does when what it left running ends, with what it read in it,
        or for a prompt that was sent before a turn was stopped and
        waited for it to end, written before anyone knew. Not while it is
        stopped: what it goes on with is the user's to say. Stopped too,
        and said."""
        if not self.stopped:
            return
        parts = self._parts
        sent = self._interrupt() is not Interrupt.NOT_SENT
        parts.turns.current.guarded = True
        said = [OWN_TURN] if sent else [f"{NOT_STOPPED} in a turn of its own", NOT_SENT]
        self._say(parts.page.header([labelled("chat", s) for s in said], ALERT))

    def _ask_to_go_on(self) -> None:
        """Ask whether claude goes on with what a turn was stopped for in
        the conversation. A yes keeps it, and is remembered for what was
        read (see Guard). Anything else asks whether the conversation is
        cleared, which a yes alone does: the text is in it until then,
        whatever claude is told, and what is cleared is not brought back.
        No answer, the user interrupted or left, leaves it as it is. The
        turn was stopped either way, so a conversation that is kept says
        that the next line is the user's to type, and what still runs
        that claude left running."""
        went_on, clears = None, None
        try:
            went_on = self._said_yes(GO_ON)
            if went_on is False:
                clears = self._said_yes(CLEAR)
        finally:
            # Whatever came of it: a question that is never answered for
            # would be the last one put
            self._guard.answered(bool(went_on))
        if self._gone():
            return
        if clears:
            self._start_anew()
            return
        if went_on:
            kept = "kept: not asked again for what it read"
        elif clears is None:
            kept = f"not answered: {STILL_READ}"
        else:
            kept = f"not cleared: {STILL_READ}"
        page = self._parts.page
        # Written together: the prompt that comes back is under both
        said = page.header([labelled("chat", kept)])
        page.put([*said, *waiting_lines(page.layout, self._parts.tasks.running)])

    def _said_yes(self, question: str) -> bool | None:
        """Put a question of a turn that was stopped, where it is not
        missed, answered by a line typed once it came (see Asker.ask): a
        y that was not keeps the conversation, or clears it. Whether it
        was answered with a yes, none for no answer."""
        typed = self._parts.asker.ask(question, ASKED_STYLE, typed_since=True)
        return said_yes(typed)

    def _start_anew(self) -> None:
        """Clear the conversation, once the turn that was stopped is
        over: what claude read goes with it. Not into a turn that has not
        ended, which would take /clear for a prompt. Said to be cleared
        once claude says it is, and NOT_CLEARED when it does not within
        CLEAR_WAIT: the user said to because of what claude read, and is
        not to believe it gone when it is not."""
        if not self._waited(lambda: self._parts.turns.running, STOP_QUIET):
            return
        page = self._parts.page
        if self._parts.turns.running:
            why = "the turn that was stopped has not ended: /clear once it has"
            page.put(page.header([labelled("chat", f"{NOT_CLEARED}, {why}")], ALERT))
            return
        page.note("chat", "clearing the conversation, what claude read with it")
        self._cleared.clear()
        self._send("/clear")
        if not self._waited(lambda: not self._cleared.is_set(), CLEAR_WAIT):
            return
        if not self._cleared.is_set():
            why = f"claude did not say it cleared it within {CLEAR_WAIT:.0f}s"
            said = [labelled("chat", f"{NOT_CLEARED}: {why}, /clear again or leave")]
            page.put(page.header(said, ALERT))

    def _waited(self, until_not: Callable[[], bool], seconds: float) -> bool:
        """Wait while until_not holds, no longer than so many seconds.
        Whether there is still someone to say anything to, see gone."""
        patience = time.monotonic() + seconds
        while until_not() and time.monotonic() < patience:
            if self._gone():
                return False
            time.sleep(0.05)
        return not self._gone()


def waiting_lines(layout: Layout, running: Running | None = None) -> list[Shown]:
    """The line that says a turn that was stopped is not gone on with
    until the user types, as a turn that is over is said, in the rows it
    takes (see Layout.header). With what
    claude left running that still runs, that too: it was asked to stop,
    and what it gives when it ends is not gone on with either."""
    left = still_running(running) if running else ""
    said = WAITING_THOUGH.format(left=left) if left else WAITING
    return layout.header([labelled("chat", said)], READY_STYLE)
