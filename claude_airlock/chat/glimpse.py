"""The latest of claude's thinking, above the prompt while it comes, for
/thinking live (see commands/thinking.py): a summary of it as for
/thinking on, but none of it among the lines that stay.

At a terminal, the rows above the prompt are written again in their place
(see Console.set_working). Its latest sentences go there, as many as
ROWS holds, and the latest one whole however many rows it takes, up to
MOST_ROWS: a sentence cut short is hard to make sense of. Under a line
that says what they are and under the gutter of what the session wrote
(see Page.said), as among the lines: below the other rows there, right
above the status, written again as more of it comes, at most every
EVERY seconds. Once claude stops thinking they stay
LINGER seconds, for the user to read them between the steps of a turn,
then go: sooner when it thinks again, the new thinking in their place,
and at once when the turn ends, rows still above the prompt then would
pass for a turn that runs (see ReplyStream.turn_over).

Nowhere else: a shell buffer of Emacs or a file keeps every line written,
and the thinking would be there whole, as with /thinking on."""

from __future__ import annotations

import math
import re
import textwrap
import time
from collections.abc import Callable

from ..events import clean
from ..report.layout import Shown, Style
from .terminal.page import Page

# The rows of it above the prompt, under the line that says what they
# are: as many of its latest sentences as fit in them
ROWS = 3
# The most rows the latest sentence takes, shown whole where it is longer
# than ROWS, and fewer at a terminal without the rows for them (see
# Page.rows_above), ROWS at least. Of one that is longer still, its end
MOST_ROWS = 8
# Seconds it stays once claude stopped thinking, while the turn runs:
# long enough to read ROWS rows of it
LINGER = 10.0
# Seconds between two times it is written again while it comes, at the
# least: each time the rows above the prompt are erased and written anew
EVERY = 0.25
# The most of the thinking kept, in characters: its end is shown, a
# summary can be as long as claude makes it
KEPT = 4096
# What stands for the start of a sentence that has no room
CUT = "..."
# Where a sentence ends and the next starts
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_SPACES = re.compile(r"\s+")


def latest(
    text: str, rows: Callable[[str], list[Shown]], room: int, most: int = ROWS
) -> list[Shown]:
    """The rows of the latest sentences of a text, given what lays a text
    out in rows of that many characters: as many sentences as ROWS holds,
    the latest whole in as many rows as it takes up to most, and of one
    longer than that its end after CUT, in most rows. None of an empty
    text."""
    sentences = [s for s in _SENTENCE_END.split(text) if s]
    shown: list[Shown] = []
    for start in range(len(sentences) - 1, -1, -1):
        laid = rows(" ".join(sentences[start:]))
        if len(laid) > (most if start == len(sentences) - 1 else ROWS):
            break
        shown = laid
    if shown or not sentences:
        return shown
    last = sentences[-1]
    room = max(1, room)
    # A row broken at a space holds less than its room: less and less of
    # the sentence until what is left fits
    keep = most * room - len(CUT)
    while keep > 0:
        end = last[-keep:]
        if keep < len(last) and not last[-keep - 1].isspace():
            # From the first whole word on
            end = end.partition(" ")[2] or end
        laid = rows(CUT + end.lstrip())
        if len(laid) <= most:
            return laid
        keep -= max(1, room // 4)
    return rows(CUT)[:most]


class Glimpse:
    """What is shown of claude's thinking above the prompt, see the
    module. Told by the replies (see ReplyStream) when a block of
    thinking starts, what comes of it and when it stops, and looked at
    often (see look), for it to go in time."""

    def __init__(
        self,
        page: Page,
        label: str,
        style: Style,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._page = page
        # What the first row says it is, and how its rows look in colour
        self._label = label
        self._style = style
        self._clock = clock
        # What came of the thinking that is shown, its latest KEPT
        self._text = ""
        # When it was last written, and when it goes: none while claude
        # thinks, nor while nothing is shown
        self._written = -math.inf
        self._until: float | None = None
        self._shown = False

    def start(self) -> None:
        """Claude starts to think: what is shown stays until the first of
        the new thinking comes, and does not go meanwhile."""
        self._text = ""
        self._until = None

    def take(self, text: str) -> None:
        """More of the thinking came: shown, unless it was a moment ago."""
        self._text = (self._text + text)[-KEPT:]
        if self._clock() - self._written >= EVERY:
            self._show()

    def stop(self) -> None:
        """Claude stopped thinking: all of it shown, for LINGER seconds."""
        if self._text:
            self._show()
        if self._shown:
            self._until = self._clock() + LINGER

    def look(self) -> None:
        """Have it go once its time is up."""
        if self._until is not None and self._clock() >= self._until:
            self.clear()

    def clear(self) -> None:
        """Have nothing of the thinking shown, at once."""
        self._text = ""
        self._until = None
        if self._shown:
            self._shown = False
            self._page.glimpse([])

    def _show(self) -> None:
        """Write the latest of the thinking above the prompt, cleaned and
        on one line before it is laid out: a sentence of it is told in
        pieces, its line breaks are no more than spaces here."""
        self._written = self._clock()
        text = _SPACES.sub(" ", clean(self._text)).strip()
        if not text:
            return
        room = self._page.said_width or len(text)
        most = max(ROWS, self._page.rows_above(MOST_ROWS))
        rows = latest(text, self._rows, room, most)
        if rows:
            self._page.glimpse([*self._page.above_prompt([self._label]), *rows])
        self._shown = bool(rows)

    def _rows(self, text: str) -> list[Shown]:
        """A text as the rows it takes at the terminal, each under the
        gutter, wrapped at its spaces."""
        width = self._page.said_width
        lines = textwrap.wrap(text, width) if width else [text]
        return self._page.said(lines, lambda _line: self._style)
