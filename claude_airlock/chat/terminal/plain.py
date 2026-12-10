"""What the session writes besides what claude says in a conversation: a
line of its errors, a line of its output that is no message (see Agent),
and the lines of claude's that could not be read.

Each is written as it comes, cleaned, the session's own word under the
gutter (see Page.said). Not without end: a process of the session writes
to the errors of the first as fast as it likes (yes > /proc/1/fd/2), and
what the user is to read, a question among it, would be gone from the
screen before they could. So can it write replies of claude's, to the
output claude speaks on (/proc/1/fd/1), as long as it likes.
No more rows than can be read are shown of those that come together,
of these lines and of the replies alike (see Window), and of the rest it
is said how many lines there were. Nor of the lines the chat writes of
its own for each thing claude says, which the same process can have it
write, a line a message."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .page import Page

# No more rows than this are shown of those that come within WINDOW
# seconds, a row being one of the terminal's. More than is written at
# once by a command of claude's that the launcher does not know yet, its
# help or a list, which is shown as it writes it (see NO_CONVERSATION of
# claude_args.py), and than claude writes of a reply in that time, a few
# dozen rows. Past it they are counted, and a line says how many once
# the window is over. While they keep coming at more than that, no more
# than FEW rows of each window are shown, enough to tell what is being
# written
MOST = 500
WINDOW = 5.0
FEW = 5
# What is said of the lines a window left out, after how many: of those
# the session writes that are no message, of replies, of what the chat
# says for each thing claude says of the session, and of the turns that
# were stopped for what claude read (see guard.py)
LINES_LEFT_OUT = "of the session, it writes them faster than they can be read"
REPLIES_LEFT_OUT = "of replies, they come faster than they can be read"
TOLD_LEFT_OUT = (
    "about what claude says of the session, they come faster than they can be read"
)
STOPS_LEFT_OUT = "about turns that were stopped, they come faster than they can be read"
# What is said of a line of claude's that was not read, see Unread of
# pipe.py: a request it made in it has no answer, and the end of a turn
# said in it is not known
UNREAD = (
    "a line of the session was too long to read: if claude waits for an"
    " answer to it, none can be given, Ctrl-C stops the turn"
)


class Window:
    """How much is shown of the session's word that comes as fast as the
    session likes: the lines it writes that are no message of claude's
    (see PlainLines), or the replies of claude's (see ReplyStream), each
    of which a process of the session can write, a reply as long as 64
    MB of text. No more rows than MOST of those that come within WINDOW
    seconds, then FEW of each window while they keep coming that fast.
    One for each of the two on a page (see Page.lines_window), which
    every writer of it goes through: a session that floods its errors is
    not to keep claude's replies from being shown, nor the other way.
    And one for the lines the chat writes of its own for what claude
    says (see Page.put_told): each is a row or a few, and as many come as
    the session writes messages. That one is written through by the
    thread that listens to claude and by the one that asks the user, so
    what a window counts is changed under a lock.

    Rows, not lines, at a terminal: a line longer than a row is shown in
    several, and one line of the session's could be thousands of rows.
    And no fewer rows are counted for a line than one for each row of
    its characters (see characters): a character of no width takes no
    room on the screen, but is laid out all the same, and a line can be
    nothing but those. So a line is laid out no further than what the
    rows left can hold, the rest of it left out. In a file, where a line
    is as long as it is and nothing is laid out, a line is a row.

    What is not shown is counted, as lines that were not shown at all
    and lines that were cut, and said once the window is over (see
    say_left_out). What is past the room is not laid out to be counted:
    a writer asks for the room first, and counts what it leaves out."""

    def __init__(
        self, note: Callable[[str], None], width: Callable[[], int | None], of: str
    ):
        # Where what was left out is said and what of, after how many, and
        # how many characters a row holds, none in a file
        self._note = note
        self._of = of
        self._width = width
        # When the window that is counted in started, and which it is of
        # those there were, how many rows it may show, how many it
        # showed, and how many lines it left out and cut
        self._started = -math.inf
        self.number = 0
        self._most = MOST
        self._shown = 0
        self._left_out = 0
        self._cut = 0
        self._counting = threading.Lock()
        # How many lines it left out or cut in all, since it was made:
        # for what writes through it to tell whether all of what it wrote
        # was shown, see ReplyStream
        self.dropped = 0

    @property
    def room(self) -> int:
        """How many more rows may be shown now. Of a window that is over,
        what it left out is said first and the next one started, see
        say_left_out."""
        self.say_left_out()
        return max(self._most - self._shown, 0)

    def characters(self, rows: int) -> int | None:
        """How many characters so many rows are counted to hold, no more
        of a line is laid out than that. None in a file."""
        width = self._width()
        return None if width is None else rows * width

    def fitted[Row](
        self, rows: list[Row], length: int, whole: bool = True
    ) -> list[Row]:
        """Of the rows a line of the session's was laid out in, those
        there is room for, counted as shown. The line is counted as left
        out when there was room for none of them, cut when for some, or
        when whole says that only the first length characters of it were
        laid out. It takes as many rows as it is shown in, and as many as
        its length is rows of characters when that is more."""
        self.say_left_out()
        width = self._width()
        taken = (
            len(rows) if width is None else max(len(rows), math.ceil(length / width))
        )
        with self._counting:
            room = max(self._most - self._shown, 0)
            shown = rows[:room]
            self._shown += min(taken, room)
            if len(shown) < len(rows) or not whole:
                self.dropped += 1
                if shown:
                    self._cut += 1
                else:
                    self._left_out += 1
        return shown

    def left_out(self, lines: int) -> None:
        """Count lines that were not shown, nor laid out."""
        with self._counting:
            self._left_out += lines
            self.dropped += lines

    def say_left_out(self, now: bool = False) -> None:
        """Say how many lines were left out, once the window they came
        in is over, and start the next one. Or now, when the session has
        ended. Called at every look at what the session did: a session
        that stops writing is not waited for to write again."""
        with self._counting:
            if not now and time.monotonic() - self._started < WINDOW:
                return
            left_out, cut = self._left_out, self._cut
            # At least as many rows came as were shown, and a row of each
            # line that was not shown whole
            came = self._shown + left_out + cut
            self._most = FEW if came > MOST else MOST
            self._started = time.monotonic()
            self.number += 1
            self._shown = self._left_out = self._cut = 0
        # Not under the lock: what says it writes, and waits for the
        # console
        if left_out or cut:
            self._note(_left_out(left_out, cut, self._of))


def _left_out(lines: int, cut: int, of: str) -> str:
    """What is said of the lines that were left out of a window, and of
    those whose end was, of what of says."""
    if not lines:
        line = "line" if cut == 1 else "lines"
        return f"left out the end of {cut} {line} {of}"
    more = "1 more line" if lines == 1 else f"{lines} more lines"
    if cut:
        more += " and the end of 1" if cut == 1 else f" and the ends of {cut}"
    return f"left out {more} {of}"


class PlainLines:
    """Writes the lines of a session that are no message of claude's,
    through the window of the page for them (see Window), which counts
    those it leaves out."""

    def __init__(self, page: Page):
        self._page = page
        # The window in which a line of claude's was said to be unread,
        # see unread
        self._unread = -1

    def heard(self, line: str) -> None:
        """Write a line the session wrote, as much of it as the window has
        room for: none, and it is counted, not laid out."""
        window = self._page.lines_window
        room = window.room
        if not room:
            window.left_out(1)
            return
        text = line.rstrip()
        most = window.characters(room)
        laid = text if most is None else text[:most]
        shown = window.fitted(self._page.said([laid]), len(laid), laid == text)
        self._page.put(shown)

    def unread(self) -> None:
        """Say that a line of claude's could not be read, once for all
        those of a window, the others counted: what it may mean is the
        same for each. Whatever else the session writes meanwhile, this
        is not what is left out for it."""
        window = self._page.lines_window
        window.say_left_out()
        if self._unread == window.number:
            window.left_out(1)
            return
        self._unread = window.number
        self._page.note("chat", UNREAD)

    def say_left_out(self, now: bool = False) -> None:
        """Say how many lines were left out, of these and of the replies,
        see Page.say_left_out."""
        self._page.say_left_out(now)
