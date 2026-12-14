"""What a chat writes, laid out as a trace is, through the console the
lines are read at (see console.py): the one place a chat writes through,
and what it says above the prompt of the line being read."""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Sequence

from ...events import Event, clean, labelled
from ...report.layout import (
    DIM,
    GUTTER,
    NARROWEST,
    Layout,
    Piece,
    Shown,
    Style,
    Styled,
    painted,
    prefixed,
    rows,
)
from .console import Console
from .plain import (
    LINES_LEFT_OUT,
    REPLIES_LEFT_OUT,
    STOPS_LEFT_OUT,
    TOLD_LEFT_OUT,
    Window,
)
from .screen import first_row

# A terminal gives each thing said above the head, how far the subagents
# are and the latest of claude's thinking, no more than one part in so
# many of its height: what is above the prompt is erased and written
# again by the rows it takes, and no more of them can be than are on the
# screen
HEIGHT_PART = 3
# The columns the prompt of a line takes ahead of what is typed, where
# the rows of the two are counted, see Page._room_above
PROMPT_COLUMNS = 2
# Of the height of a terminal, what a question of claude's takes above
# its prompt at the most (see Page.question_room): all but one part in
# so many, which is left to what the session writes while it waits, for
# the user to read what comes as they answer. Two thirds, 16 rows of a
# terminal of 80 by 24, hold the most claude asks at once as Claude Code
# has it, four options with two rows of what each means. Those rows are
# erased and written again with each line written meanwhile, measured at
# 0.4 ms and 900 bytes a line at 80 by 24, 1.1 ms and 2.8 kB with the 38
# rows of 203 by 57. Nor more than the rows its prompt and what is typed
# after it leave, with one for what comes
QUESTION_PART = 3
# Nor fewer rows than so many where the terminal has them, with a row for
# the prompt and one for what comes: the row that says what it is, the
# first rows of the question, and the row that says how many more it has
FEWEST_QUESTION_ROWS = 6


class Page:
    """What a chat writes, laid out as a trace is (see Layout), and when
    it last wrote. The one place a chat writes through: it takes lines
    that were laid out (see Shown of layout.py), which are the launcher's
    own as a header line or an event, or the session's word, as said and
    replied make them.

    The session's word is cleaned, and in no style but those given it
    here: the code and what is bold of a reply, and the dim of claude's
    thinking and of its notes, among the lines and above the prompt
    (see THINKING_STYLE of reply.py), as dim as a header line is. So
    its style does not tell it from a line of the chat's own, the gutter
    does. Each row of it starts with the gutter (GUTTER of
    layout.py), dimmed in colour, at a terminal, in a shell buffer of
    Emacs and in a file alike: a reply of claude's or a line the session
    wrote is the session's to fill, and one that started where a line of
    the chat's own starts could be that line byte for byte, a header
    line or a question. At a terminal a line of it that is longer than
    a row is cut into rows that each have the gutter, a row the terminal
    wrapped would start in its first column. So a row that starts
    otherwise is the launcher's.

    The layout it is given lays its events out at the width of the
    console (see Layout.width), as it wraps the session's word, and no
    more of a line of one than a trace does (see events).

    What the session writes as fast as it likes, the lines that are no
    message of claude's and claude's replies, goes through a window of
    the page for each (see Window of plain.py): no more of it is shown
    than can be read. Not what a question is about (see put_about),
    which is shown whole or refused. So does what the chat says of its
    own for each thing claude says over the pipe, which is as many lines
    as the session writes messages there (see put_told)."""

    def __init__(self, console: Console, layout: Layout):
        self._console = console
        # With no more of a line of an event than a trace lays out, see
        # events
        self.layout = dataclasses.replace(layout, width=lambda: self.width, cut=True)
        # When a line was last written, for a turn that then writes
        # nothing to say that it still runs
        self.wrote = time.monotonic()
        # What is said above the head while it holds, each as it is
        # written: that a turn still runs, how far the subagents are, and
        # the latest of claude's thinking
        self._working: list[str] = []
        self._progress: list[str] = []
        self._glimpse: list[str] = []
        # How many rows the head has, under them
        self._head_rows = 0
        # How much is shown of what the session writes as fast as it
        # likes, its rows as wide as said_width: of the lines that are no
        # message of claude's, and of the replies, each in a window of its
        # own, that a flood of one does not keep the other from being shown
        self.lines_window = self._window(LINES_LEFT_OUT)
        self.reply_window = self._window(REPLIES_LEFT_OUT)
        # And of the lines the chat makes of what claude says, see
        # put_told. Those that say a turn was stopped for what claude read
        # in a window of their own: no flood of the others keeps the user
        # from being told why they are asked, see Brake of guard.py
        self.told_window = self._window(TOLD_LEFT_OUT)
        self.stops_window = self._window(STOPS_LEFT_OUT)

    def _window(self, of: str) -> Window:
        """A window of what is shown, see Window: what it left out said as
        a line of the chat's own, as of what of says."""
        return Window(lambda text: self.note("chat", text), lambda: self.said_width, of)

    def say_left_out(self, now: bool = False) -> None:
        """Say what the windows left out, once each is over, or now: at
        every look at what the session did, and once it ended. See
        Window.say_left_out."""
        self.lines_window.say_left_out(now)
        self.reply_window.say_left_out(now)
        self.told_window.say_left_out(now)
        self.stops_window.say_left_out(now)

    @property
    def width(self) -> int | None:
        """What prose is wrapped to: the terminal, where a reader sits at
        one. None in a file, where a line is as long as it is."""
        if not self.layout.compact:
            return None
        return max(NARROWEST, self._console.columns() - 1)

    @property
    def said_width(self) -> int | None:
        """What the session's word is wrapped to: the width less the
        gutter ahead of each of its rows, see said. None in a file."""
        width = self.width
        return None if width is None else width - len(GUTTER)

    def said(
        self, texts: list[str], style: Callable[[str], Style] | None = None
    ) -> list[Shown]:
        """Texts of the session's own word as the rows they are written
        as, each under the gutter (see the class): cleaned here, whatever
        was done to them before, a line for each line of one that holds a
        line break, and at a terminal a row for each part of a line that
        a row holds. With style, each line in the style that gives for
        it, in colour."""
        lines = prefixed("", [clean(text) for text in texts])
        if style and self.layout.colour:
            lines = [painted(style(line), line) for line in lines]
        return self._guttered(lines)

    def replied(self, lines: list[Styled]) -> list[Shown]:
        """Lines of a reply of claude's as the rows they are written as,
        each under the gutter, as said has them: cleaned and styled by
        what made them, see ReplyWriter, which wraps them to said_width."""
        return self._guttered(prefixed("", list(lines)))

    def _guttered(self, lines: list[str]) -> list[Shown]:
        """Lines of the session's word as rows, each under the gutter, see
        said. Those of a line longer than said_width hold it at a
        terminal, cut at its edge as the terminal would have, not at a
        space: prose is wrapped before it comes here, the code of a reply
        is not (see rows and ReplyWriter)."""
        width = self.said_width
        gutter = GUTTER
        if self.layout.colour:
            # The mark dimmed, not the space after it, which a row with
            # nothing on it is left without
            mark = GUTTER.rstrip()
            gutter = painted(DIM, mark) + GUTTER.removeprefix(mark)
        return [
            Shown((gutter + row).rstrip())
            for line in lines
            for row in ([line] if width is None else rows(line, width, at_spaces=False))
        ]

    def _row(self, line: str) -> str:
        """No more of a line than a row of the terminal, see first_row.
        As it is in a file, where a line is as long as it is."""
        width = self.width
        return line if width is None else first_row(line, width)

    def put(self, lines: list[Shown]) -> None:
        """Write lines as they were laid out, by header, said, replied
        or events: at a terminal no longer than a row each, in a file as
        long as each is. A piece at a time, see Console.write."""
        if lines:
            self._console.write(lines)
            self.touched()

    def put_said(self, texts: list[str]) -> None:
        """Write texts of the session's own word, see said."""
        self.put(self.said(texts))

    def put_about(self, label: str, heading: str, said: list[Shown]) -> None:
        """Write what a question is about, on the rows above it, at once:
        a header line of the chat's own under a label, which says what
        follows, and under it what the session gave, laid out by said or
        replied, with what the chat says of that in header lines of its
        own. These rows are written once and stay where they are.
        The prompt of the question is erased and written again by the
        rows it is counted to take, and a character whose width
        terminals disagree on would have it counted wrong, rows above it
        erased with each line written while it waits: so a question says
        here what it asks about, and its prompt names nothing the session
        chose, see as_prompt. The rows written with the prompt say again
        what it asks about, see Asker.ask."""
        self.put([*self.header([labelled(label, heading)]), *said])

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
        session named, could have the rows above it erased. What is said
        above them has the rows they leave it, see _above_head."""
        self._head_rows = len(lines)
        self._above_head()
        self._console.set_head([self._row(line) for line in lines])

    @property
    def height(self) -> int:
        """How many rows the terminal has, see Console.height."""
        return self._console.height()

    def rows_above(self, most: int) -> int:
        """How many rows a thing said above the head may take: no more
        than most, nor than its part of the terminal (see HEIGHT_PART),
        one at least."""
        return max(1, min(most, self.height // HEIGHT_PART))

    def question_room(self, prompt: str) -> int:
        """How many rows a question may take above its prompt at a
        terminal, in place of the head: its part of the height (see
        QUESTION_PART), no more than the prompt and what is typed after
        it leave, with a row for what comes, FEWEST_QUESTION_ROWS where
        the terminal has them, as many as it has otherwise, one at
        least. A row above the prompt that scrolled off the top is not
        gone back to, it is left in the scrollback once more with each
        line written: a line of many rows typed or pasted as the question
        waits takes them from it, as from what is said above the head,
        see _room_above."""
        height = self.height
        part = height - height // QUESTION_PART
        left = height - self._typed_rows(len(prompt)) - 1
        most = max(min(part, left), FEWEST_QUESTION_ROWS)
        return max(1, min(most, height - 2))

    def working(self, line: str) -> None:
        """Say that a turn still runs above the head, as a header line,
        or no longer when empty. See Console.set_working."""
        self._working = self.above_prompt([line] if line else [])
        self._above_head()

    def progress(self, rows: list[str]) -> None:
        """Say how far the subagents of claude are above the head, under
        the line that says a turn still runs, as header lines, or no
        longer when there are none. See Console.set_working."""
        self._progress = self.above_prompt(rows)
        self._above_head()

    def glimpse(self, rows: Sequence[str]) -> None:
        """Show the latest of claude's thinking right above the head, as
        the rows it was laid out in, none of them wider than a row of the
        terminal, or no longer when there are none. See glimpse.py."""
        self._glimpse = [self._row(row) for row in rows]
        self._above_head()

    def _room_above(self) -> int:
        """How many rows the terminal has for what is said above the
        head: those it has, less the head and the rows the prompt takes
        with what is typed after it, see _typed_rows. None where those
        take them all."""
        below = self._typed_rows(PROMPT_COLUMNS)
        return max(0, self.height - self._head_rows - below)

    def _typed_rows(self, prompt: int) -> int:
        """How many rows a prompt of so many columns takes with what is
        typed after it, in the terminal that shows that widest."""
        columns = max(1, self._console.columns())
        typed = (" " * prompt + self._console.typed()).split("\n")
        return sum(len(rows(line, columns, at_spaces=False)) for line in typed)

    def _above_head(self) -> None:
        """Have what is said above the head written there, see
        Console.set_working, in no more rows than the terminal has for
        all of it (see _room_above). Each thing said there takes its part
        of the height at most (see rows_above), and together with the
        head and the line typed they can be more rows than a small
        terminal has: what is above the prompt is erased by going up the
        rows it takes, and one that scrolled off the top is not gone
        back to, it stays in the scrollback, once more with each line
        written. The line that says a turn runs comes first, then how
        far the subagents are, as many of their rows as there is room
        for. Of claude's thinking, in what is left: its latest rows
        under the row that says what they are, none without room for
        two."""
        room = self._room_above()
        working = self._working[:room]
        progress = self._progress[: room - len(working)]
        left = room - len(working) - len(progress)
        glimpse = self._glimpse
        if left < 2:
            glimpse = []
        elif len(glimpse) > left:
            glimpse = [glimpse[0], *glimpse[len(glimpse) - left + 1 :]]
        self._console.set_working([*working, *progress, *glimpse])

    def above_prompt(self, texts: list[str]) -> list[str]:
        """Texts of the chat's own as the header lines that are written
        above a prompt and erased with it, no more of each than a row of
        the terminal, as of the head itself, see head: what runs now,
        above the head, and what a question asks about, in its place (see
        Console.ask). Each is cleaned and on one line, it can name what
        the session gave, see Layout.header_lines."""
        return [self._row(line) for line in self.layout.header_lines(texts)]

    def header(self, texts: list[str], style: Style = DIM) -> list[Shown]:
        """Texts of the launcher's own as header lines, in a style of their
        own when given one, at a terminal in as many rows as each takes,
        see Layout.header."""
        return self.layout.header(texts, style)

    def header_pieces(self, lines: list[list[Piece]]) -> list[Shown]:
        """Header lines made of pieces, each in a style of its own, see
        Layout.header_pieces."""
        return self.layout.header_pieces(lines)

    def say(self, notes: list[str]) -> None:
        """Lines about the chat itself, as the header lines of a trace,
        see header."""
        self.put(self.header(notes))

    def note(self, label: str, text: str) -> None:
        """A line about the chat itself under a label, see labelled."""
        self.say([labelled(label, text)])

    def put_told(self, lines: list[Shown]) -> None:
        """Write lines the chat makes of one thing claude says over the
        pipe, as put writes them: a task that starts, a plugin that is
        installed, a request a chat cannot answer, a turn that is over.
        As many of them as the window for them has room for (see Window
        of plain.py), the others counted there. Each is a row or a few of
        the chat's own, but a process of the session can write claude's
        output, as many messages as it likes: a line a message is then as
        many rows as the session likes, with none of its words on them
        for the other windows to count."""
        self.put(self.told_window.fitted(lines, 0))

    def say_told(self, notes: list[str]) -> None:
        """Lines about the chat itself, as say has them, of what claude
        says over the pipe: see put_told."""
        self.put_told(self.header(notes))

    def note_told(self, label: str, text: str) -> None:
        """A line under a label, as note has it, of what claude says over
        the pipe: see put_told."""
        self.say_told([labelled(label, text)])

    def events(self, events: list[Event], whole: bool = False) -> list[Shown]:
        """Events as their lines, see Layout.events. No more of a line of
        one than a trace lays out without --verbose (see Layout.cut): an
        event goes through no window, and a reason, a path or a line the
        session wrote can be megabytes long, tens of thousands of rows
        that are written while nothing else is. Whole, each line is as
        long as it is: for what the user asked to see whole (see
        whole.py), and for a reply of claude's in a file, which went
        through its window (see said_whole of reply.py)."""
        if not whole:
            return self.layout.events(events)
        layout = dataclasses.replace(self.layout, cut=False)
        lines = layout.events(events)
        # With the day it said last, for what is laid out next
        self.layout = dataclasses.replace(layout, cut=True)
        return lines
