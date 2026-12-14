"""A reply of claude as the lines a chat shows of it, and the replies
written as claude makes them (see ReplyStream).

Claude writes its replies in Markdown, which a terminal does not show as
such. In colour the marks that read worst as text are taken for what they
mean: the code of a fenced block and of a span between backticks is in a
colour of its own, a heading and what is between two pairs of asterisks
are bold, and the marks themselves are left out. Lists and links are left
as written, they read well enough.

A table is laid out in columns, in colour or not (see tables.py): its
rows are held until the line after them comes, or the reply ends, and
given together. Not one of more rows than MOST_TABLE_ROWS, nor of more
characters than MOST_TABLE_CHARACTERS or may be looked at, nor one wider
than there is room for, or than MOST_MARKED in a file: its rows are
given as written.

Without colour nothing is taken out: the marks are then all there is to
tell code from prose by, in a file as in a terminal.

Either way the lines of a fenced block are never wrapped at their spaces,
code that is broken where it was not is no longer the code that was
written. At a terminal one longer than a row goes on in the next, as the
terminal would wrap it, under the gutter every row of a reply has (see
Page.said).

A run of empty lines is shown as one. And what is shown goes through the
window of the page for replies (see Window of plain.py), as what the
session writes besides goes through one of its own: a reply is the
session's to write as well, a process of it can write claude's output,
and a piece of a reply can hold millions of lines. Past the window's
room, the lines are counted without being looked at."""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import re
import textwrap
import time
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol

from ..events import Event, Kind, Who, clean
from ..report.layout import (
    BLANK,
    BOLD,
    DIM,
    GREEN,
    Shown,
    Style,
    Styled,
    columns_at_most,
    painted,
    together,
)
from ..report.transcripts.entries import content_blocks
from ..report.transcripts.kinds import Block, Streamed
from ..report.transcripts.transcript import bounded_id
from ..settings import ThinkingShown
from .glimpse import Glimpse
from .tables import is_row, table_of
from .terminal.page import Page
from .terminal.plain import Window
from .terminal.screen import columns_of

CODE = GREEN
# What stands for the start and the end of a span until its line is
# wrapped: an escape would count as text that takes room. Neither is in a
# text that has been through clean.
_CODE_MARK = "\x01"
_BOLD_MARK = "\x02"
_STYLE_OF = {_CODE_MARK: CODE, _BOLD_MARK: BOLD}
_MARKS = re.compile(f"([{_CODE_MARK}{_BOLD_MARK}])")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"(\s*)#{1,6}\s+(\S.*)")
_TICKS = re.compile(r"`+")
# The first character of a text that is not a space
_FIRST_SHOWN = re.compile(r"\s*(\S)")
# Lines with nothing but spaces on them, one after the other: a run of
# them is one, found at once whatever its length, and with nothing kept
# for each to go back to, which a group repeated would
_EMPTY_LINES = re.compile(r"\s*\n")
_BOLD = "**"
# A line longer than this is not looked through for marks, it is the
# model's to write and no prose, nor wrapped at its spaces: it is cut into
# rows as wide as there is room for, see wrapped. A shorter one is looked
# through once, however many of its marks are opened and not closed: see
# _code_spans and _bold_spans
MOST_MARKED = 4000
# No more of a line whose end has not come is held than this, in
# characters: what came of it is a line of its own past it
LONGEST_HELD = 64 * 1024
# The most rows of a table that are held to be laid out together, and
# the most characters they hold: a table is the session's to write, and
# laid out, each row is as wide as the widest of all
MOST_TABLE_ROWS = 100
MOST_TABLE_CHARACTERS = 64 * 1024
# Where lines are written once a reply is whole, in a file, no more of
# them are kept than so many, nor more characters: past either, those
# kept are written, a reply can be as long as the session makes it
KEPT_LINES = 1000
KEPT_CHARACTERS = 1 << 20
# Seconds a reply that is being written keeps what the session did from
# being written into it, since it started or last made way for that, and
# since its last piece: past either, what the session did comes between
# two of its lines (see make_way). Else a reply that is left open, its end
# never told, would keep the launcher's own lines from being written
HOLD_OPEN = 5.0
HOLD_QUIET = 2.0
# What the summary of claude's thinking is shown as, see Voice: under a
# line of its own, dimmed, the session's word all the same. Not in
# italics, which a display without them shows underlined, as Emacs does
THINKING = "thinking"
THINKING_STYLE = DIM
# The notes claude writes between its calls, what it found and what it
# does next: blocks of thinking too, told as such by the display Claude
# Code says it asked for them under, or by where they are (see
# _voice_of). Shown as thinking is, under a line of their own
PROGRESS = "progress"
UPDATES = "updates"
# No more of the text of a reply written from its pieces is kept than
# this, in characters, for its whole to be compared with and for /copy
# (see copied.py): a reply is as long as the session makes it
MOST_TOLD = 1 << 20
# The blocks of one message written from their pieces that are remembered
# until the whole of each comes, the latest: a message has as many as the
# session starts
MOST_OWED = 1000


def wrapped(line: str, width: int, under: str | None = None) -> list[str]:
    """A line as the lines that fit a width, each indented as it is, or
    those after the first by what they are to be under. One past
    MOST_MARKED as rows of the width cut wherever they fall, what is not
    prose is not broken at its spaces: textwrap takes dozens of times
    the length of a line to do that, and the session gives the length."""
    indent = line[: len(line) - len(line.lstrip())] if under is None else under
    if len(line) > MOST_MARKED:
        return _rows(line, width, indent)
    return textwrap.wrap(
        line,
        width,
        subsequent_indent=indent,
        break_long_words=False,
        break_on_hyphens=False,
    ) or [""]


def _rows(line: str, width: int, indent: str) -> list[str]:
    """A line as rows of a width, the first as wide as that and each of
    the others under an indent. No more indent than half the width, an
    indent is the session's to make as long as the line."""
    under = indent[: width // 2]
    room = max(1, width - len(under))
    rest = line[width:]
    after = (under + rest[at : at + room] for at in range(0, len(rest), room))
    return [line[:width], *after]


def _code_spans(text: str) -> list[tuple[int, int, int]]:
    """The spans of code of a text, each as where it starts, where it
    ends and how many backticks are at either end of it: from a run of
    backticks to the next one of as many, as Markdown has it. Found in
    one pass, the runs of each length in a queue of their own: a run
    that is never closed is not looked for to the end of the text, and a
    text of nothing but those is the model's to write."""
    runs = [(run.start(), len(run.group())) for run in _TICKS.finditer(text)]
    later: dict[int, deque[int]] = {}
    for at, (_, length) in enumerate(runs):
        later.setdefault(length, deque()).append(at)
    spans = []
    closed = -1
    for at, (start, length) in enumerate(runs):
        same = later[length]
        # This run, and those of its length that are behind it
        while same and same[0] <= at:
            same.popleft()
        if at <= closed or not same:
            continue
        closed = same[0]
        spans.append((start, runs[closed][0] + length, length))
    return spans


def _code_marked(text: str, bold: bool = False) -> str:
    """A text with the backticks of its spans of code replaced by the
    marks of this module. With bold, its marks of bold too, see
    _bold_spans: what is bold can hold code, what is within a span of
    code is code as it is."""
    spans = _code_spans(text)
    # Where each mark goes, how much of the text it stands for there, and
    # which: none of them overlap, a pair of asterisks within a span of
    # code is no mark
    marks = [
        place
        for start, end, ticks in spans
        for place in ((start, ticks, _CODE_MARK), (end - ticks, ticks, _CODE_MARK))
    ]
    if bold:
        marks += [
            (at, len(_BOLD), _BOLD_MARK)
            for start, end in _bold_spans(text, spans)
            for at in (start, end)
        ]
    parts = []
    rest = 0
    for at, length, mark in sorted(marks):
        parts += [text[rest:at], mark]
        rest = at + length
    return "".join([*parts, text[rest:]])


def _marked(line: str) -> str:
    """A line of prose with its Markdown marks replaced by those of this
    module. What is between backticks is code, whatever else it holds.
    A line past MOST_MARKED is as it was."""
    if len(line) > MOST_MARKED:
        return line
    heading = _HEADING.fullmatch(line)
    if heading:
        title = _code_marked(heading[2].replace(_BOLD, ""))
        return heading[1] + _BOLD_MARK + title + _BOLD_MARK
    return _code_marked(line, bold=True)


def _opens_bold(text: str, at: int) -> bool:
    """Whether two asterisks at a place can start what is bold: not after
    a letter, a digit or an asterisk, which is the power of a number in
    code that was written without backticks, and with no space after."""
    before = text[at - 1] if at else " "
    after = text[at + 2 : at + 3]
    return not (before.isalnum() or before in "_*") and bool(after.strip())


def _closes_bold(text: str, at: int) -> bool:
    """Whether two asterisks at a place can end what is bold: with no
    space before, and not ahead of a letter, a digit or an asterisk."""
    before = text[at - 1 : at] if at else ""
    after = text[at + 2 : at + 3]
    return bool(before.strip()) and not (after.isalnum() or after in ("_", "*"))


def _bold_spans(text: str, code: list[tuple[int, int, int]]) -> list[tuple[int, int]]:
    """Where what is bold starts and ends in a text, as the places of the
    two asterisks at either end of it: from two that can start it to the
    first two after them that can end it, none of them within one of the
    spans of code given (see _code_spans), which what is bold can hold.
    The places that can end one are found once, and the one after a start
    looked up among them: a text of starts without an end is the model's
    to write, and is not looked through to its end for each."""
    code_starts = [start for start, _, _ in code]
    places = []
    at = text.find(_BOLD)
    while at >= 0:
        # The span of code that starts last before it, if it ends past it
        within = bisect_right(code_starts, at) - 1
        if within < 0 or at >= code[within][1]:
            places.append(at)
        at = text.find(_BOLD, at + 1)
    ends = [place for place in places if _closes_bold(text, place)]
    spans = []
    rest = 0
    for start in places:
        if start < rest or not _opens_bold(text, start):
            continue
        # At least a character between the two
        nearest = bisect_left(ends, start + len(_BOLD) + 1)
        if nearest == len(ends):
            break
        end = ends[nearest]
        spans.append((start, end))
        rest = end + len(_BOLD)
    return spans


def _styled(lines: list[str]) -> list[Styled]:
    """The lines one marked line was wrapped to, in the styles of their
    spans. A span that is open at the end of a line goes on in the next."""
    styled = []
    styles: list[Style] = []
    for line in lines:
        parts = []
        for part in _MARKS.split(line):
            style = _STYLE_OF.get(part)
            if style is None:
                parts.append(painted(together(*styles), part))
            elif style in styles:
                styles.remove(style)
            else:
                styles.append(style)
        styled.append(Styled("".join(parts)))
    return styled


def _closes(line: str, fence: str) -> bool:
    """Whether a line ends the block a fence started: the same marks, as
    many or more, and nothing else."""
    marks = line.strip()
    return len(marks) >= len(fence) and not marks.strip(fence[0])


class Line(NamedTuple):
    """A line of a reply as the lines it is shown as (see ReplyWriter),
    with the empty one ahead of it that stands for a run of them, how
    many of its characters were laid out, and whether that was all of
    it."""

    parts: list[Styled]
    length: int
    whole: bool


class ReplyWriter:
    """A reply taken in as it is written, in pieces that end anywhere, and
    given back as the lines that are complete: those of prose wrapped to a
    width when there is one, and in colour styled as the module says. As
    of a reply that is all there, the empty lines at its start and its end
    are left out, and a run of them between two lines is one.

    The lines a piece completes wait to be given one at a time (see
    next_line), as many as whoever writes them has room for: those past
    it are counted and dropped, not looked at (see drop)."""

    def __init__(self, width: int | None, colour: bool):
        self._width = width
        self._colour = colour
        # The marks that started the block of code a line is in
        self._fence = ""
        # The start of a line whose end has not come yet, in the pieces
        # it came in, and how long they are: put together once the line
        # is whole, a line of any length comes in any number of them, or
        # past LONGEST_HELD
        self._partial: list[str] = []
        self._held = 0
        # The lines that are complete and wait to be given, each with its
        # end, from where in them the next starts
        self._waiting = ""
        self._at = 0
        # Whether a line was given back, and whether an empty one came
        # since the last
        self._started = False
        self._empty = False
        # Whether the reply is over, no more of it comes
        self._closed = False
        # The first character of the line whose end has not come that is
        # not a space, empty while none came: whether that line can be a
        # row of a table, see _row_may_come
        self._begun = ""
        # The rows of a table that wait, looked at while more of them may
        # come (see _table), and how many rows that wait are given as
        # written, not looked at for a table again
        self._rows: list[str] = []
        self._as_written = 0

    def feed(self, text: str) -> list[Styled]:
        """The lines that a piece of the reply completes, all of them, see
        take."""
        self.take(text)
        return self._all()

    def end(self) -> list[Styled]:
        """The line that was left without its end, if any, and those that
        wait, see close."""
        self.close()
        return self._all()

    def take(self, text: str) -> None:
        """Take in a piece of the reply, cleaned as it comes: a separator
        of lines is a line break as it is anywhere else. The lines it
        completes wait to be given, see next_line, and so does the start
        of one that is longer than LONGEST_HELD without its end, as a
        line of its own: a reply that never breaks a line would else all
        be held here, as long as the session makes it."""
        text = clean(text)
        self._partial.append(text)
        self._held += len(text)
        if "\n" in text:
            joined = "".join(self._partial)
            end = joined.rindex("\n") + 1
            self._wait(joined[:end])
            self._partial, self._held = [joined[end:]], len(joined) - end
            self._begun = ""
        if not self._begun:
            begun = _FIRST_SHOWN.match(self._partial[-1])
            self._begun = begun[1] if begun else ""
        if self._held > LONGEST_HELD:
            self._wait(self._let_go() + "\n")

    def close(self) -> None:
        """Have the line that was left without its end wait with the
        others: the reply is over."""
        held = self._let_go().rstrip()
        if held:
            self._wait(held + "\n")
        self._closed = True

    def next_line(self, most: int | None = None) -> Line | None:
        """The next line that waits, as the lines it is shown as, None
        when none does. With most, no more of it than so many characters
        is looked at, cut ahead of any style: a line is the session's to
        make 64 MB long. None too while the rows of a table that wait may
        not be all of it, see _table."""
        while self._at < len(self._waiting):
            empty = _EMPTY_LINES.match(self._waiting, self._at)
            if empty:
                # Shown once something follows it
                self._empty = self._started
                self._at = empty.end()
                continue
            if not self._fence and is_row(self._waiting, self._at):
                table = self._table(most)
                if table is Held.ROWS:
                    return None
                if table is not None:
                    return table
            end = self._waiting.index("\n", self._at)
            line = self._waiting[self._at : end]
            self._at = end + 1
            return self._taken(line, most)
        self._waiting, self._at = "", 0
        return None

    def drop(self) -> int:
        """Leave out the lines that wait, not looked at, and how many
        there were, empty ones too. Those of a block of code are not
        told from the others: the next line is taken to be in what the
        last one given was in."""
        count = self._waiting.count("\n", self._at)
        self._waiting, self._at = "", 0
        self._rows, self._as_written = [], 0
        return count

    def _all(self) -> list[Styled]:
        """Every line that waits."""
        lines: list[Styled] = []
        while (line := self.next_line()) is not None:
            lines += line.parts
        return lines

    def _wait(self, lines: str) -> None:
        """Have lines, each with its end, wait to be given after those
        that do."""
        self._waiting = self._waiting[self._at :] + lines
        self._at = 0

    def _let_go(self) -> str:
        """The start of a line held so far, no longer held."""
        held, self._partial, self._held = "".join(self._partial), [], 0
        self._begun = ""
        return held

    def _table(self, most: int | None) -> Line | Held | None:
        """The table that the lines that wait start with, laid out (see
        tables.py) as one line of many rows. Held while its rows reach
        the end of what waits and the next line may be another of them
        (see _row_may_come): each is looked at once, a row is the
        session's to send in as many pieces as it likes. None for a row
        given as written, with those it was looked at with: rows that are
        no table, more of them than MOST_TABLE_ROWS, of more characters
        than MOST_TABLE_CHARACTERS or may be looked at, or too wide laid
        out."""
        if self._as_written:
            self._as_written -= 1
            return None
        rows = self._rows
        length = sum(map(len, rows))
        at = self._at + length + len(rows)
        while at < len(self._waiting) and is_row(self._waiting, at):
            end = self._waiting.index("\n", at)
            length += end - at
            if len(rows) == MOST_TABLE_ROWS or length > MOST_TABLE_CHARACTERS:
                self._give_as_written(len(rows) + 1)
                return None
            rows.append(self._waiting[at:end])
            at = end + 1
            if len(rows) == 2 and table_of(rows) is None:
                # The first is no head, the second may be
                self._give_as_written(1)
                return None
        if at == len(self._waiting) and self._row_may_come():
            return Held.ROWS
        table = table_of(rows)
        laid = None
        if table is not None and (most is None or length <= most):
            if self._colour:
                table = table.shown(_marked_cell)
            laid = table.laid_out(
                self._width or MOST_MARKED, _shown_columns, _widest_columns
            )
        if laid is None:
            self._give_as_written(len(rows))
            return None
        self._at, self._rows = at, []
        shown = _styled(laid) if self._colour else [Styled(row) for row in laid]
        return Line([*self._between(), *shown], length, True)

    def _give_as_written(self, rows: int) -> None:
        """Have so many rows that wait given as written, the first of them
        by what asked for it (see _table): none of them is looked at for
        a table again."""
        self._rows, self._as_written = [], rows - 1

    def _row_may_come(self) -> bool:
        """Whether the next line can still be a row of a table: the reply
        is not over, and what came of the line, if anything but spaces,
        starts as a row does."""
        return not self._closed and self._begun in ("", "|")

    def _taken(self, line: str, most: int | None) -> Line:
        """A line of the reply that has something on it as the lines it is
        given back as, an empty line ahead when a run of them came before
        it. Cleaned as it came, ahead of any style: what comes out has no
        escape but those."""
        if not self._started:
            line = line.lstrip()
        length = len(line)
        if most is not None:
            line = line[:most]
        return Line(
            [*self._between(), *self._shown(line)], len(line), len(line) == length
        )

    def _between(self) -> list[Styled]:
        """What comes ahead of the next line given: the empty line that
        stands for a run of them before it, if one came."""
        between = [Styled("")] if self._empty else []
        self._empty, self._started = False, True
        return between

    def _shown(self, line: str) -> list[Styled]:
        if self._fence:
            closing = _closes(line, self._fence)
            if closing:
                self._fence = ""
            if not self._colour:
                return [Styled(line)]
            return [] if closing else [Styled(painted(CODE, line))]
        opening = _opening_fence(line)
        if opening:
            self._fence = opening
            return [] if self._colour else [Styled(line)]
        if self._colour:
            line = _marked(line)
        parts = wrapped(line, self._width) if self._width else [line]
        return _styled(parts) if self._colour else [Styled(part) for part in parts]


def _marked_cell(cell: str) -> str:
    """A cell of a table with its marks replaced as those of a line of
    prose are (see _marked), as no heading, whatever it starts with."""
    return _code_marked(cell, bold=True)


def _shown_columns(text: str) -> int:
    """How many columns a text marked as this module marks it takes, its
    marks taking none: they are styles once it is written. As most
    terminals show it now, an emoji in two: one that shows it in one has
    its row a column short, which reads no worse than as written."""
    return columns_of(_MARKS.sub("", text), fewest=False)


def _widest_columns(text: str) -> int:
    """How many columns a text marked as this module marks it takes in
    the terminal that shows it widest, as the page counts where it cuts a
    row (see Page.replied): what decides whether a table fits."""
    return sum(map(columns_at_most, _MARKS.sub("", text)))


class Held(enum.Enum):
    """What stands for the rows of a table that wait while they may not
    be all of it, see ReplyWriter._table."""

    ROWS = enum.auto()


def _opening_fence(line: str) -> str:
    """The marks a line opens a block of code with, empty when it opens
    none. Not a run of backticks with another after it on the line, as
    Markdown has it: that is a span of code the line starts with."""
    opening = _FENCE.match(line)
    if not opening or ("`" in opening[1] and "`" in line[opening.end() :]):
        return ""
    return opening[1]


def code_blocks(text: str) -> list[str]:
    """The fenced blocks of code of a reply, each as its lines are
    between its fences: one that is not closed goes to the end of the
    reply, as the reply shows it. Of a text that has been through clean,
    which leaves it no end of a line but its line breaks, where
    ReplyWriter cuts it: what is a block here is what was shown as one."""
    blocks: list[str] = []
    fence = ""
    block: list[str] = []
    for line in text.splitlines():
        if not fence:
            fence = _opening_fence(line)
            block = []
        elif _closes(line, fence):
            blocks.append("\n".join(block))
            fence = ""
        else:
            block.append(line)
    if fence:
        blocks.append("\n".join(block))
    return blocks


def reply_lines(text: str, width: int | None, colour: bool) -> list[Styled]:
    """A reply that is all there as its lines, see ReplyWriter."""
    writer = ReplyWriter(width, colour)
    return writer.feed(text) + writer.end()


def reply_lines_within(
    text: str, width: int | None, colour: bool, lines: int, characters: int
) -> list[Styled] | None:
    """A reply that is all there as its lines (see reply_lines), none
    when it has more of them than lines, or more characters on them than
    said: found as they are laid out, which stops there. For what is
    refused when it is longer (see MOST_ASKED_ROWS of asking.py): a text
    of millions of lines is the session's to give, and is not laid out
    to its end to be counted."""
    writer = ReplyWriter(width, colour)
    writer.take(text)
    writer.close()
    laid: list[Styled] = []
    held = 0
    while (line := writer.next_line(characters + 1)) is not None:
        laid += line.parts
        held += line.length
        if len(laid) > lines or held > characters:
            return None
    return laid


def windowed[Row](
    writer: ReplyWriter, window: Window, laid: Callable[[list[Styled]], list[Row]]
) -> list[Row]:
    """The lines that wait in a writer, laid out by laid, as many as the
    window of what is shown has room for (see Window of plain.py): those
    past it are counted there, not looked at."""
    taken: list[Row] = []
    while room := window.room:
        line = writer.next_line(window.characters(room))
        if line is None:
            return taken
        taken += window.fitted(laid(line.parts), line.length, line.whole)
    window.left_out(writer.drop())
    return taken


def _as_they_are(lines: list[Styled]) -> list[Styled]:
    """Lines of a reply that are not laid out here: in a file, where each
    is a detail of an event, laid out as one."""
    return lines


def styled_replies(page: Page) -> bool:
    """Whether the replies on a page are styled as the module says: in
    colour, where their lines are written as they are made, at a
    terminal (see Page.replied). In a file each line of one is a detail
    of an event, which is cleaned of every escape (see Layout.event):
    a style would show as the text of its escape, and the marks it took
    out would be gone. There they are left as written, as without
    colour."""
    return page.layout.colour and page.layout.compact


def _message_id(said: dict) -> str | None:
    """The id of the message a message_start of claude's or a whole one
    is told with, as an id is kept (see bounded_id): none for one told
    without, which pairs only with another told without."""
    message = said.get("message")
    told = message.get("id") if isinstance(message, dict) else None
    return bounded_id(told) if isinstance(told, str) and told else None


@dataclass(frozen=True)
class Voice:
    """How a block of what claude makes is shown: what the line over it
    says it is, the key its text is under, in the block and in each
    piece of it, and the style its lines are in when in colour, none for
    a reply's, whose Markdown is shown as the module says."""

    what: str
    key: str
    style: Style | None = None

    def writer(self, page: Page) -> ReplyWriter:
        """What lays its lines out on a page."""
        return ReplyWriter(page.said_width, styled_replies(page) and not self.style)

    def rows(self, page: Page, lines: list[Styled]) -> list[Shown]:
        """Its lines as the rows they are written as at a terminal, see
        Page.replied."""
        if self.style and page.layout.colour:
            lines = [Styled(painted(self.style, line)) for line in lines]
        return page.replied(lines)


REPLY = Voice(Kind.REPLY, "text")
THOUGHT = Voice(THINKING, THINKING, THINKING_STYLE)
NOTE = Voice(PROGRESS, THINKING, THINKING_STYLE)
# Claude's thinking shown above the prompt alone, see glimpse.py
GLIMPSE = Voice("glimpse", THINKING, THINKING_STYLE)
# An answer of claude's kept out of the conversation, see aside.py
ASIDE = Voice("aside", "text")
# By the type of a block
_VOICES: dict[str, Voice] = {Block.TEXT: REPLY, Block.THINKING: THOUGHT}


# How claude's thinking is shown, by what the user chose of it
_THOUGHTS = {
    ThinkingShown.NOTES: None,
    ThinkingShown.LIVE: GLIMPSE,
    ThinkingShown.WHOLE: THOUGHT,
}


def _said_by(text: str) -> bytes:
    """What a text is remembered by, to tell whether another says the
    same: a digest of it as it is shown, the space around it left out,
    no more of it than MOST_TOLD. Of a text that has been through
    clean."""
    shown = text[:MOST_TOLD].strip()
    return hashlib.blake2b(shown.encode("utf-8", "replace"), digest_size=16).digest()


@dataclass
class Written:
    """A block of what claude makes as it was written from its pieces:
    how it is shown, and of a reply its text as it came, cleaned, no more
    of it than MOST_TOLD, whether more came, whether any of it was
    written, and whether the window left some of it out. Once it is over,
    what its text is remembered by alone (see _said_by): its whole then
    says the same, or does not."""

    voice: Voice
    pieces: list[str] = field(default_factory=list)
    held: int = 0
    more: bool = False
    shown: bool = False
    cut: bool = False
    # What its text is remembered by once it is over, none while it comes
    said: bytes | None = None

    def take(self, text: str) -> None:
        """Take in a piece of it, cleaned here as what writes it cleans
        it. Not looked at once as much is kept as may be."""
        room = MOST_TOLD - self.held
        if room <= 0:
            self.more = self.more or bool(text)
            return
        shown = clean(text)
        self.pieces.append(shown[:room])
        self.held += min(len(shown), room)
        self.more = self.more or len(shown) > room

    @property
    def text(self) -> str:
        """Its text as far as it came and is kept, none once it is over."""
        return "".join(self.pieces)

    def over(self) -> None:
        """It is over: its text is kept no longer."""
        self.said = _said_by(self.text)
        self.pieces = []

    def same(self, voice: Voice, text: str) -> bool:
        """Whether the whole of a block, shown in a voice, says what
        these pieces said. Of a reply, by its text, as far as it is kept:
        what is past that is not copied either. Of anything else, by its
        being of the same kind, it is never copied."""
        if voice.key != self.voice.key:
            return False
        if self.voice is not REPLY:
            return True
        said = self.said if self.said is not None else _said_by(self.text)
        return _said_by(clean(text)) == said


class Tells(Protocol):
    """What is given each reply of claude's own that was shown, for
    /copy: its text, whether that is all of it, and whether the window
    left some of it out of what was shown. See Replies of copied.py."""

    def __call__(self, text: str, whole: bool = True, cut: bool = False, /) -> None: ...


def _tell_nobody(_text: str, _whole: bool = True, _cut: bool = False, /) -> None:
    """A reply that was shown, told to nobody."""


def _block_type(block: object) -> object:
    """The type of a block of what claude makes, none of what is none."""
    return block.get("type") if isinstance(block, dict) else None


def _voice_of(
    block: object, shown: ThinkingShown, display: object, after_thinking: bool
) -> Voice | None:
    """How a block of what claude makes is shown, none for one that is
    not: text, the notes claude writes between its calls, and its
    thinking as shown says (see ReplyStream). A block of thinking is a
    note when Claude Code says it asked for notes alone (display), and
    when it comes right after another block of thinking of the same
    message: a note is what claude writes once it thought, and comes as
    a block of its own after its thinking, whether that is told with no
    text or as a summary."""
    kind = _block_type(block)
    voice = _VOICES.get(kind) if isinstance(kind, str) else None
    if voice is not THOUGHT:
        return voice
    if display == UPDATES or after_thinking:
        return NOTE
    return _THOUGHTS[shown]


def said_whole(page: Page, said: Event, voice: Voice = REPLY) -> list[Shown]:
    """What was said with all of its lines, where a trace has a few: a
    chat is where it is read. At a terminal a line says when and who, and
    the text is under it (see Page.replied), wrapped to the terminal less
    the gutter and with an empty line after it. In a file every line says
    when and who, as of any event. As many of its lines as the window of
    what is shown has room for, see windowed: what is said whole is the
    session's to make as long as what is said in pieces. And nothing at
    a terminal when the window has room for none, the line that says
    when and who neither: as many come whole as the session likes, and
    each would be two rows the window does not count."""
    writer = voice.writer(page)
    writer.take(said.fields.get("text", ""))
    writer.close()
    if not page.layout.compact:
        lines = windowed(writer, page.reply_window, _as_they_are)
        whole = dataclasses.replace(said, details=[*lines] or said.details)
        return page.events([whole], whole=True)
    rows = windowed(writer, page.reply_window, lambda lines: voice.rows(page, lines))
    if not rows:
        return []
    head = page.layout.event(dataclasses.replace(said, details=[""]))
    return [*head, *rows, BLANK]


class ReplyStream:
    """The replies of claude itself, written from what it says over the
    pipe: a chat has no other screen for them.

    Claude tells a reply twice. In pieces as it makes it, which at a
    terminal are written line by line as they come. And whole once it is
    made, which is what is written of a reply that was not told in
    pieces. In a file a reply is written once it is whole either way,
    every line of it saying when. Either way no more of it than the
    window of what is shown has room for, see windowed.

    The whole of a reply comes while its pieces still do, or after them,
    and before the next message starts: of a message whose replies were
    written from their pieces, as many wholes are passed over, paired by
    the id of the message both are told with (that of its message_start
    for the pieces). Not by counting alone: a process of the session can
    write claude's output, and a reply started and stopped that never
    comes whole would have the next one claude says whole passed over,
    an error of the API Claude Code makes itself. Pieces told without an
    id are paired with a whole told without one. Nor by the id alone: the
    whole of a reply is passed over when it says what its pieces said
    (see Written), and one that says otherwise is written as a reply not
    shown yet, the same process can tell the two apart. What a command of
    Claude Code's said comes whole too, and is left to the transcript,
    which has it for all of them. Told is given each reply that was
    written, as it was: the text of its pieces, or of the whole that was
    written, and whether the window left some of it out, for /copy to
    copy what was shown and nothing else. Not one the window left all of
    out.

    What claude thinks is told the same way, as a summary of it when
    claude is asked for one (see thinking.py), and shown as thinking says:
    written as a reply is, under a line of its own, dimmed (see THOUGHT),
    or its latest sentences above the prompt for a while alone (see
    glimpse.py). The notes claude writes between its calls come as blocks
    of thinking too, the pieces and the whole of each: those are written
    as thinking is, whatever thinking says, under a line of their own
    (see NOTE). When claude is asked for no summary, Claude Code asks for
    those notes alone, and the rest of its thinking is told with no
    text."""

    def __init__(
        self,
        page: Page,
        before: Callable[[], None],
        told: Tells = _tell_nobody,
        glimpse: Glimpse | None = None,
    ):
        self._page = page
        # Called ahead of the first line of a reply, for what the session
        # did before it to be written above it
        self._before = before
        self._told = told
        # What claude's thinking is shown as, see Thinking, and where it
        # is shown live, while a block of it is told there
        self._thinking = ThinkingShown.NOTES
        self.glimpse = glimpse or Glimpse(page, THINKING, THINKING_STYLE)
        self._glimpsing = False
        # The type of the block told last of the message whose pieces come
        # now, and of the message told whole last, by its id: a note comes
        # after a block of thinking, see _voice_of
        self._block_before: object = None
        self._whole_before: tuple[str | None, object] = (None, None)
        # What is being written, and how it is shown
        self._writer: ReplyWriter | None = None
        self._voice = REPLY
        self._started = 0.0
        # Since when it holds back what the session did, and when its
        # last piece came, see holding
        self._holds_since = 0.0
        self._heard = 0.0
        # Its lines, where it is written once it is whole, and how many
        # characters they have
        self._lines: list[Styled] = []
        self._kept = 0
        # Whether its first line is out
        self._headed = False
        # The id of the message whose pieces come now, none outside one
        # or of one told without, and of the messages replies were written
        # from the pieces of, by that id, those whose whole has not come,
        # each as it was written: those of the message before, once
        # another starts, will not. And the one that is being written
        self._message: str | None = None
        self._owed: dict[str | None, deque[Written]] = {}
        self._written: Written | None = None

    @property
    def thinking(self) -> ThinkingShown:
        """What claude's thinking is shown as."""
        return self._thinking

    @thinking.setter
    def thinking(self, shown: ThinkingShown) -> None:
        """Show claude's thinking as said, from now on: not live, nothing
        of it is shown above the prompt any more, of the block of it
        that is told now either."""
        self._thinking = shown
        if shown is not ThinkingShown.LIVE:
            self._glimpsing = False
            self.glimpse.clear()

    @property
    def writing(self) -> bool:
        """Whether a reply is being written."""
        return self._writer is not None

    @property
    def telling(self) -> bool:
        """Whether a reply of claude's own is being written: it is told
        once it is over (see ReplyStream), and until then the latest
        reply there is to copy is the one before it."""
        return self.writing and self._voice is REPLY

    @property
    def holding(self) -> bool:
        """Whether a reply is being written that nothing else is to be
        written into yet, see HOLD_OPEN."""
        now = time.monotonic()
        held = now - self._holds_since < HOLD_OPEN and now - self._heard < HOLD_QUIET
        return self.writing and held

    def make_way(self) -> None:
        """Have what else is written come between two lines of the reply
        that is being written, once that holds it back no longer: what
        was written of the reply ends there, as a reply ends, and what is
        written of it after has a line of its own over it again. In a
        file, what was kept of it is written first."""
        if self._writer is None:
            return
        if self._headed:
            self._page.put([BLANK])
            self._headed = False
        self._let_out()
        self._holds_since = time.monotonic()

    def piece(self, event: dict, display: object = None) -> None:
        """Take in a piece of what claude is making, with the display of
        thinking Claude Code says it was made under, if it says one."""
        kind = event.get("type")
        if kind == Streamed.MESSAGE_START:
            self._message = _message_id(event)
            self._owed.clear()
            self._block_before = None
            self._stop_glimpse()
        elif kind == Streamed.MESSAGE_STOP:
            self._message = None
        elif kind == Streamed.BLOCK_START:
            block = event.get("content_block")
            after_thinking = self._block_before == Block.THINKING
            self._block_before = _block_type(block)
            voice = _voice_of(block, self._thinking, display, after_thinking)
            if voice is GLIMPSE:
                self._glimpsing = True
                self.glimpse.start()
            elif voice is not None:
                self.finish()
                # Its whole is owed, whether it comes while its pieces do
                # or after them
                self._written = Written(voice)
                owed = self._owed.setdefault(self._message, deque(maxlen=MOST_OWED))
                owed.append(self._written)
                self._voice = voice
                self._writer = voice.writer(self._page)
                self._started = time.time()
                self._holds_since = self._heard = time.monotonic()
        elif kind == Streamed.BLOCK_DELTA and self._glimpsing:
            given = event.get("delta")
            text = given.get(THINKING) if isinstance(given, dict) else None
            if isinstance(text, str):
                self.glimpse.take(text)
        elif kind == Streamed.BLOCK_DELTA and self._writer:
            self._piece_of(self._writer, event.get("delta"))
        elif kind == Streamed.BLOCK_STOP:
            self._stop_glimpse()
            self.finish()

    def _piece_of(self, writer: ReplyWriter, given: object) -> None:
        """Take in a piece of the block that is being written, as its
        delta gives it: written, and of a reply kept as it came, see
        Written."""
        text = given.get(self._voice.key) if isinstance(given, dict) else None
        if not isinstance(text, str):
            return
        self._heard = time.monotonic()
        writer.take(text)
        if self._written is not None and self._voice is REPLY:
            self._written.take(text)
        self._take(writer)

    def _stop_glimpse(self) -> None:
        """The block of thinking shown live is over, if one was told: its
        latest stays a while, see Glimpse.stop."""
        if self._glimpsing:
            self._glimpsing = False
            self.glimpse.stop()

    def look(self) -> None:
        """Have what is shown of claude's thinking live go once its time is
        up, see Glimpse.look."""
        self.glimpse.look()

    def whole(self, message: dict) -> None:
        """Take in what claude said once it had made it: written when its
        pieces were not, by the id of its message, or said otherwise, see
        ReplyStream."""
        if "local_command_run" in message:
            return
        of = _message_id(message)
        display = message.get("thinking_display")
        # Claude Code tells the blocks of a message one at a time, each
        # with its id
        last_of, before = self._whole_before
        before = before if of is not None and of == last_of else None
        for block in content_blocks(message):
            voice = _voice_of(block, self._thinking, display, before == Block.THINKING)
            before = _block_type(block)
            self._whole_before = (of, before)
            text = block.get(voice.key) if voice else None
            # What is shown live is never written, its pieces were not
            if voice is None or voice is GLIMPSE or not isinstance(text, str):
                continue
            written = self._owed_as(of, voice)
            if written is not None and written.same(voice, text):
                continue
            if text.strip():
                self._write_whole(voice, text, written)

    def _owed_as(self, of: str | None, voice: Voice) -> Written | None:
        """What was written from the pieces of a message, by its id, that
        the whole of a block shown in a voice is owed for: the first of
        its kind that waits, which waits no longer. None when nothing of
        that message was written so."""
        owed = self._owed.get(of) or ()
        written = next((one for one in owed if one.voice.key == voice.key), None)
        if written is not None:
            self._owed[of].remove(written)
        return written

    def _write_whole(self, voice: Voice, text: str, written: Written | None) -> None:
        """Write a block that came whole, as a reply not shown yet: one
        that was not told in pieces, or one whose pieces, given when
        there were any, said otherwise. Pieces that still come end
        there, the whole is a reply of its own under them. A reply is
        told as it was written, see ReplyStream."""
        if written is not None and written is self._written:
            self.finish()
        self._before()
        said = Event(time.time(), Who.CLAUDE, voice.what, [], {"text": text})
        window = self._page.reply_window
        dropped = window.dropped
        lines = said_whole(self._page, said, voice)
        self._page.put(lines)
        if voice is REPLY and lines:
            self._told(text, True, window.dropped != dropped)

    def finish(self) -> None:
        """End the reply that is being written, if one is, and tell what
        was written of one of claude's own, see ReplyStream."""
        if self._writer is None:
            return
        self._writer.close()
        self._take(self._writer)
        if self._headed:
            self._page.put([BLANK])
        if self._lines:
            self._before()
        self._let_out()
        self._writer = None
        self._headed = False
        written, self._written = self._written, None
        if written is None:
            return
        text = written.text
        if written.voice is REPLY and written.shown and text.strip():
            self._told(text, not written.more, written.cut)
        written.over()

    def turn_over(self) -> None:
        """A turn ended: what was owed of it will not come, and what is
        shown of claude's thinking goes at once, its while or not: left
        above the prompt, it would pass for a turn that still runs."""
        self.finish()
        self._message = None
        self._owed.clear()
        self._glimpsing = False
        self.glimpse.clear()

    def _take(self, writer: ReplyWriter) -> None:
        """Write the lines of the reply that wait in its writer (see
        _write), and keep whether any was written, and whether the window
        left any of them out: one that was not shown is not copied, and
        of one that was shown in part that is said where it is."""
        window = self._page.reply_window
        dropped = window.dropped
        wrote = self._write(writer)
        if self._written is not None:
            self._written.shown = self._written.shown or wrote
            self._written.cut = self._written.cut or window.dropped != dropped

    def _write(self, writer: ReplyWriter) -> bool:
        """Write the lines of the reply that wait in its writer, as many
        as the window has room for (see windowed), at a terminal: under
        the line that says when and who, none of its own does, each row
        of them under the gutter (see Page.replied). In a file they are
        kept for its end, no more of them than KEPT_LINES says. Whether
        there were any."""
        page = self._page
        if not page.layout.compact:
            lines = windowed(writer, page.reply_window, _as_they_are)
            if not lines:
                return False
            self._lines += lines
            self._kept += sum(map(len, lines))
            if len(self._lines) >= KEPT_LINES or self._kept >= KEPT_CHARACTERS:
                self._before()
                self._let_out()
            return True
        voice = self._voice
        shown = windowed(writer, page.reply_window, lambda got: voice.rows(page, got))
        if not shown:
            return False
        if not self._headed:
            self._before()
            self._headed = True
            head = Event(self._started, Who.CLAUDE, voice.what, [""], {})
            shown = self._page.layout.event(head) + shown
        self._page.put(shown)
        return True

    def _let_out(self) -> None:
        """Write the lines kept of a reply in a file, each of them saying
        when and who as the lines of an event do: once the reply is over,
        once as many are kept as may be, or to make way. What the session
        did up to then is written above them by what lets them out, but
        when that is make_way, which is called as it is written."""
        lines, self._lines, self._kept = self._lines, [], 0
        if not lines:
            return
        said = Event(self._started, Who.CLAUDE, self._voice.what, [*lines], {})
        self._page.put(self._page.events([said], whole=True))
