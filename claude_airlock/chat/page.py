"""What a chat writes, laid out as a trace is, through the console the
lines are read at (see console.py): the one place a chat writes through,
and what it says above the prompt of the line being read."""

from __future__ import annotations

import time
from collections.abc import Callable

from ..events import Event, clean, labelled
from ..report.layout import Layout, Shown, Styled, painted, prefixed
from .console import Console
from .screen import first_row

# A terminal narrower than this is written to as if it were so wide
NARROWEST = 20


class Page:
    """What a chat writes, laid out as a trace is (see Layout), and when
    it last wrote. The one place a chat writes through: it takes lines
    that were laid out (see Shown of layout.py), which are the launcher's
    own as a header line or an event, or the session's word, as said and
    replied make them.

    The session's word is cleaned, and in no style but those given it
    here: a line of it is never dimmed as a header line is, nor in the
    colour of an event. Nothing else tells it from a line of the chat's
    own, without colour one written as a header line or as a question
    reads as one."""

    def __init__(self, console: Console, layout: Layout):
        self._console = console
        self.layout = layout
        # When a line was last written, for a turn that then writes
        # nothing to say that it still runs
        self.wrote = time.monotonic()
        # What is said above the head while it holds, each as it is
        # written: that a turn still runs, and how far the subagents are
        self._working: list[str] = []
        self._progress: list[str] = []

    @property
    def width(self) -> int | None:
        """What prose is wrapped to: the terminal, where a reader sits at
        one. None in a file, where a line is as long as it is."""
        if not self.layout.compact:
            return None
        return max(NARROWEST, self._console.columns() - 1)

    def said(
        self, texts: list[str], style: Callable[[str], str] | None = None
    ) -> list[Shown]:
        """Texts of the session's own word as the lines they are written
        as: cleaned here, whatever was done to them before, and a line
        for each line of one that holds a line break. With style, each
        line in the style that gives for it, in colour."""
        lines = prefixed("", [clean(text) for text in texts])
        if style and self.layout.colour:
            lines = [painted(style(line), line) for line in lines]
        return [Shown(line) for line in lines]

    def replied(self, lines: list[Styled]) -> list[Shown]:
        """Lines of a reply of claude's as they are written: cleaned and
        styled by what made them, see ReplyWriter."""
        return [Shown(line) for line in prefixed("", list(lines))]

    def _row(self, line: str) -> str:
        """No more of a line than a row of the terminal, see first_row.
        As it is in a file, where a line is as long as it is."""
        width = self.width
        return line if width is None else first_row(line, width)

    def put(self, lines: list[Shown]) -> None:
        """Write lines, each as long as it is: one longer than the
        terminal is wide is the terminal's to wrap."""
        if lines:
            self._console.write(lines)
            self.touched()

    def put_said(self, texts: list[str]) -> None:
        """Write texts of the session's own word, see said."""
        self.put(self.said(texts))

    def touched(self) -> None:
        """Something was written, or read, that is no line of the page:
        what the user typed, a question that was put."""
        self.wrote = time.monotonic()

    @property
    def redrawn(self) -> bool:
        """Whether what is above the prompt is written again in its place
        when it changes, see Console.redrawn."""
        return self._console.redrawn

    def head(self, lines: list[str]) -> None:
        """Have these lines above the prompt, see Console.set_head. No
        more of each than a row of the terminal: what is erased with the
        prompt is counted in rows, and a line of more, long by what the
        session named, could have the rows above it erased."""
        self._console.set_head([self._row(line) for line in lines])

    @property
    def height(self) -> int:
        """How many rows the terminal has, see Console.height."""
        return self._console.height()

    def working(self, line: str) -> None:
        """Say that a turn still runs above the head, as a header line,
        or no longer when empty. See Console.set_working."""
        self._working = self._above_head([line] if line else [])
        self._console.set_working([*self._working, *self._progress])

    def progress(self, rows: list[str]) -> None:
        """Say how far the subagents of claude are above the head, under
        the line that says a turn still runs, as header lines, or no
        longer when there are none. See Console.set_working."""
        self._progress = self._above_head(rows)
        self._console.set_working([*self._working, *self._progress])

    def _above_head(self, texts: list[str]) -> list[str]:
        """Texts of the chat's own as the header lines that are written
        above the head, no more of each than a row of the terminal, as
        of the head itself, see head."""
        return [self._row(line) for line in self.layout.header(texts)]

    def say(self, notes: list[str]) -> None:
        """Lines about the chat itself, as the header lines of a trace."""
        self.put(self.layout.header(notes))

    def note(self, label: str, text: str) -> None:
        """A line about the chat itself under a label, see labelled."""
        self.say([labelled(label, text)])

    def events(self, events: list[Event]) -> list[Shown]:
        return self.layout.events(events)
