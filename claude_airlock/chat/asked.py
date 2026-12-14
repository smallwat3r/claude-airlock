"""What claude asked the user and has no answer to yet, and the thread
that puts it to them: one question at a time, each answer given back to
claude, whoever listens to claude going on listening meanwhile.

Claude may ask again before it has an answer, a subagent of its does
while another waits, and it may withdraw what it asked: what waits is
held until it is answered (see Unanswered), bounded in number and in
bytes (see MOST_WAITING), and counted for the row with each question
that says how many more wait to be asked after it (see Asked.behind).
How each is put and what the user says to it is the asker's, see
asking.py."""

from __future__ import annotations

import contextlib
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from ..events import flat
from ..files import HELD_BY_LINE, HELD_BY_VALUE, held_by
from .terminal.page import Page

if TYPE_CHECKING:
    from .asking import Asker

# What claude is told of what it asked that the user refused, or that
# was not put to them: of a turn given up on since, see Asked._answered
REFUSED = {"behavior": "deny", "message": "The user refused this call."}
# What a question shows of what claude asks about, at the most: so many
# rows as they are written, and so many characters of them in all. A
# question is answered once what it asks about was read, and a call of
# thousands of lines is not read, nor one line of megabytes: past either
# what claude asks is refused unasked, too long to be read, and both
# claude and the user are told why (see TOO_LONG of asking.py). A file
# of a few thousand lines that claude writes whole is still asked about.
# Nor is what claude asks laid out at all once it holds more than
# MOST_ASKED_HELD (see waiting_size), which one too long to be read does
# long before. Nor in rows once its lines are more than MOST_ASKED_ROWS,
# or hold more than MOST_ASKED_CHARS (see Asker._too_much): its rows are
# no fewer
MOST_ASKED_ROWS = 5000
MOST_ASKED_CHARS = 1 << 20
MOST_ASKED_HELD = 8 << 20
# What is said of a question claude withdrew while it was before the user
WITHDRAWN = "claude no longer asks that, it is not answered"
# What is said of an answer to what claude asked that could not be said
# to it, a session that has long read nothing it is told: it waits for
# that answer, and its turn with it, until it is stopped
NOT_ANSWERED = (
    "the answer to claude was not sent, the session does not read what it"
    " is told: Ctrl-C stops it"
)
# No more of what claude asked than this waits for its turn to be put,
# the one being put too, nor more bytes of it than MOST_WAITING_BYTES as
# it is held (see waiting_size): what comes past either is refused at
# once. A session can ask any number of times while the first question
# waits for the user, each time with an input as large as a line may
# be. One alone is always kept, however large: it is bounded as a line
MOST_WAITING = 100
MOST_WAITING_BYTES = 256 << 20


def waiting_size(request: dict, most: int = MOST_WAITING_BYTES) -> int:
    """About how many bytes what claude asked takes as it waits, as
    held_size counts what was read: for each character of a text as
    many as held_by says of it, and so many for each value. Counted no
    further than past most: what is larger is not kept anyway, and one
    of a great many small values would else be gone through whole. A
    value at a time, not a level of it at a time by calling itself: what
    was read can be nested deeper than that goes."""
    held = HELD_BY_LINE
    left: list[object] = [request]
    while left and held <= most:
        value = left.pop()
        held += HELD_BY_VALUE
        if isinstance(value, str):
            held += held_by(value) * len(value)
        elif isinstance(value, dict):
            left += value.keys()
            left += value.values()
        elif isinstance(value, list):
            left += value
    return held


@dataclass(frozen=True)
class Unanswered:
    """What claude asked under an id and has no answer to yet, and
    whether it withdrew it since (control_cancel_request), which it then
    waits for no answer to. What it withdrew is not put while it waits
    for its turn, nor any longer while it is put, a line says so when
    its question was before the user, and it is not answered."""

    asked: str
    request: dict
    # How often the asker had given up when it was asked, see attend
    asked_at: int
    # How large it is as it waits, see waiting_size
    size: int
    withdrawn: threading.Event = field(default_factory=threading.Event)


class Answered(Protocol):
    """Who is given the answer to what it asked under an id, each time
    whether it could be: claude, see Agent."""

    def respond(self, asked: str, decision: dict) -> bool: ...

    def refuse(self, asked: str, why: str) -> bool: ...


class Asked:
    """What claude asked and has no answer to yet, put to the user one
    question after the other on a thread of its own, and each answer
    given to claude. No more of it waits than MOST_WAITING says: it is
    held until it is answered, and the user answers one at a time."""

    def __init__(self, asker: Asker, page: Page):
        self._asker = asker
        self._page = page
        # Each what claude asked, or what the chat itself has to ask, then
        # None when nothing more is asked
        self._waiting: queue.Queue[Unanswered | Callable[[], None] | None] = (
            queue.Queue()
        )
        # The same in the same order, until each is taken to be put: for
        # how many more wait to be counted, see behind
        self._lined_up: deque[Unanswered | Callable[[], None]] = deque()
        # How many of them have no answer yet, the one being put too
        self._count = 0
        self._counting = threading.Lock()
        # What claude asked and has no answer yet, by the id it asked
        # under, for it to be withdrawn by, see cancel
        self._unanswered: dict[str, Unanswered] = {}
        # How many of what claude asked have no answer yet, and how large
        # they are together, see MOST_WAITING: counted apart from the
        # ids, claude can ask under one of them twice
        self._kept = 0
        self._kept_bytes = 0
        asker.behind = self.behind

    def start(self, claude: Answered) -> None:
        """Have what is asked from now on put, and claude given each
        answer, until nothing more is asked, see close."""
        threading.Thread(target=self._decide, args=(claude,), daemon=True).start()

    def put(self, asked: str, request: dict) -> bool:
        """Keep what claude asked under an id until its turn comes, and
        whether it is: not past MOST_WAITING, which claude is to be
        refused at once. Whoever listens to claude is not held up by it."""
        size = waiting_size(request)
        unanswered = Unanswered(asked, request, self._asker.given_up, size)
        with self._counting:
            full = self._kept >= MOST_WAITING
            if self._kept and (full or self._kept_bytes + size > MOST_WAITING_BYTES):
                return False
            self._kept += 1
            self._kept_bytes += size
            self._count += 1
            self._unanswered[asked] = unanswered
            self._line_up(unanswered)
        return True

    def cancel(self, asked: str) -> None:
        """Claude no longer asks what it asked under an id, and waits for
        no answer to it (control_cancel_request): see Unanswered."""
        with self._counting:
            unanswered = self._unanswered.get(asked)
        if unanswered is not None:
            unanswered.withdrawn.set()

    def then(self, ask: Callable[[], None]) -> None:
        """Have the chat ask something of its own when its turn comes,
        on the thread the questions of claude are put on: one question
        waits for a line at a time."""
        with self._counting:
            self._count += 1
            self._line_up(ask)

    def _line_up(self, waiting: Unanswered | Callable[[], None]) -> None:
        """Have something wait for its turn to be put, counted as it waits
        (see behind): with _counting held, for the two to keep one
        order."""
        self._lined_up.append(waiting)
        self._waiting.put(waiting)

    def behind(self) -> int:
        """How many more wait to be asked after the question being put,
        claude's and the chat's own, said with it: not what claude
        withdrew, nor what it asked of a turn that was interrupted since,
        nor a call of a tool the user allowed, which are not put, see
        Asker.attend and Asker.puts."""
        with self._counting:
            return sum(map(self._put_in_turn, self._lined_up))

    def _put_in_turn(self, waiting: Unanswered | Callable[[], None]) -> bool:
        """Whether what waits is put to the user when its turn comes, see
        behind: what the chat asks itself is."""
        if not isinstance(waiting, Unanswered):
            return True
        asker = self._asker
        attended = waiting.asked_at == asker.given_up
        return (
            attended and not waiting.withdrawn.is_set() and asker.puts(waiting.request)
        )

    def close(self) -> None:
        """Nothing more is asked: claude has ended."""
        self._waiting.put(None)

    def answered_within(self, seconds: float) -> bool:
        """Whether all that claude asked has its answer, once that long
        was waited for it at most."""
        patience = time.monotonic() + seconds
        while self._count and time.monotonic() < patience:
            time.sleep(0.05)
        return not self._count

    def _decide(self, claude: Answered) -> None:
        """Put each question and give claude its answer. One that cannot
        be put is refused: claude waits for an answer to each. Whatever
        becomes of one, the next is put: a thread that ended here would
        put no question again, of claude's or of the chat's own."""
        while True:
            waiting = self._next()
            if waiting is None:
                return
            try:
                if isinstance(waiting, Unanswered):
                    self._answered(claude, waiting)
                else:
                    self._own(waiting)
            except Exception as error:  # noqa: BLE001
                with contextlib.suppress(Exception):
                    self._page.note_told(
                        "chat", f"FAILED to answer: {flat(repr(error))}"
                    )
            finally:
                with self._counting:
                    self._count -= 1

    def _next(self) -> Unanswered | Callable[[], None] | None:
        """What is to be put next, once it comes. Meanwhile what is typed
        for a question that went is looked at when it is time to, see
        Asker.look_back."""
        while True:
            try:
                waiting = self._waiting.get(timeout=self._asker.look_back())
            except queue.Empty:
                continue
            if waiting is not None:
                with self._counting:
                    self._lined_up.popleft()
            return waiting

    def _answered(self, claude: Answered, unanswered: Unanswered) -> None:
        """Put what claude asked and give it the answer. What it asked
        of a turn the user interrupted since is refused unseen, as the
        question that was on the screen then was: claude waits for an
        answer to each. Unless it withdrew what it asked, see Unanswered.
        An answer that could not be said to it is said not to be."""
        asked, withdrawn = unanswered.asked, unanswered.withdrawn
        try:
            wanted = self._asker.attend(unanswered.asked_at, unanswered)
            decision = self._asker.decide(unanswered.request) if wanted else REFUSED
            if not withdrawn.is_set() and not claude.respond(asked, decision):
                self._page.note_told("chat", NOT_ANSWERED)
        except Exception as error:  # noqa: BLE001
            self._page.note_told("chat", f"FAILED to ask, refused: {flat(repr(error))}")
            if not withdrawn.is_set() and not claude.refuse(
                asked, "the question could not be put"
            ):
                self._page.note_told("chat", NOT_ANSWERED)
        finally:
            with self._counting:
                self._kept -= 1
                self._kept_bytes -= unanswered.size
                if self._unanswered.get(asked) is unanswered:
                    del self._unanswered[asked]

    def _own(self, ask: Callable[[], None]) -> None:
        """Put what the chat itself asks. One that fails is said, the
        questions after it are still put."""
        try:
            self._asker.attend(None)
            ask()
        except Exception as error:  # noqa: BLE001
            self._page.note("chat", f"FAILED to ask: {flat(repr(error))}")
