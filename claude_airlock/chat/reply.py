"""A reply of claude as the lines a chat shows of it, and the replies
written as claude makes them (see ReplyStream).

Claude writes its replies in Markdown, which a terminal does not show as
such. In colour the marks that read worst as text are taken for what they
mean: the code of a fenced block and of a span between backticks is in a
colour of its own, a heading and what is between two pairs of asterisks
are bold, and the marks themselves are left out. Lists, links and tables
are left as written, they read well enough.

Without colour nothing is taken out: the marks are then all there is to
tell code from prose by, in a file as in a terminal.

Either way the lines of a fenced block are never wrapped at their spaces,
code that is broken where it was not is no longer the code that was
written. At a terminal one longer than a row goes on in the next, as the
terminal would wrap it, under the gutter every row of a reply has (see
Page.said)."""

from __future__ import annotations

import dataclasses
import re
import textwrap
import time
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Callable

from ..events import Event, Kind, Who, clean
from ..report.entries import content_blocks
from ..report.layout import BLANK, BOLD, GREEN, Shown, Styled, painted
from .page import Page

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
    styles: list[str] = []
    for line in lines:
        parts = []
        for part in _MARKS.split(line):
            style = _STYLE_OF.get(part)
            if style is None:
                parts.append(painted(";".join(styles), part))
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


class ReplyWriter:
    """A reply taken in as it is written, in pieces that end anywhere, and
    given back as the lines that are complete: those of prose wrapped to a
    width when there is one, and in colour styled as the module says. As
    of a reply that is all there, the empty lines at its start and its end
    are left out."""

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
        # Whether a line was given back, and the empty ones since the last
        self._started = False
        self._empty = 0

    def feed(self, text: str) -> list[Styled]:
        """The lines that a piece of the reply completes, and the start of
        one that is longer than LONGEST_HELD without its end, as a line of
        its own: a reply that never breaks a line would else all be held
        here, as long as the session makes it."""
        self._partial.append(text)
        self._held += len(text)
        whole: list[str] = []
        if "\n" in text:
            *whole, rest = "".join(self._partial).split("\n")
            self._partial, self._held = [rest], len(rest)
        if self._held > LONGEST_HELD:
            whole.append(self._let_go())
        return [shown for line in whole for shown in self._taken(line)]

    def end(self) -> list[Styled]:
        """The line that was left without its end, if any."""
        return self._taken(self._let_go().rstrip())

    def _let_go(self) -> str:
        """The start of a line held so far, no longer held."""
        held, self._partial, self._held = "".join(self._partial), [], 0
        return held

    def _taken(self, line: str) -> list[Styled]:
        """The lines a line of the reply is given back as. Cleaned here,
        ahead of any style: what comes out has no escape but those."""
        line = clean(line.rstrip("\r"))
        if not line.strip():
            # Shown once something follows it
            self._empty += self._started
            return []
        if not self._started:
            line = line.lstrip()
        between, self._empty, self._started = [Styled("")] * self._empty, 0, True
        return between + self._shown(line)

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


def _opening_fence(line: str) -> str:
    """The marks a line opens a block of code with, empty when it opens
    none. Not a run of backticks with another after it on the line, as
    Markdown has it: that is a span of code the line starts with."""
    opening = _FENCE.match(line)
    if not opening or ("`" in opening[1] and "`" in line[opening.end() :]):
        return ""
    return opening[1]


def reply_lines(text: str, width: int | None, colour: bool) -> list[Styled]:
    """A reply that is all there as its lines, see ReplyWriter."""
    writer = ReplyWriter(width, colour)
    return writer.feed(text) + writer.end()


def styled_replies(page: Page) -> bool:
    """Whether the replies on a page are styled as the module says: in
    colour, where their lines are written as they are made, at a
    terminal (see Page.replied). In a file each line of one is a detail
    of an event, which is cleaned of every escape (see Layout.event):
    a style would show as the text of its escape, and the marks it took
    out would be gone. There they are left as written, as without
    colour."""
    return page.layout.colour and page.layout.compact


def said_whole(page: Page, said: Event) -> list[Shown]:
    """What was said with all of its lines, where a trace has a few: a
    chat is where it is read. At a terminal a line says when and who, and
    the text is under it (see Page.replied), wrapped to the terminal less
    the gutter and with an empty line after it. In a file every line says
    when and who, as of any event."""
    text = said.fields.get("text", "")
    lines = reply_lines(text, page.said_width, styled_replies(page))
    if not page.layout.compact:
        whole = dataclasses.replace(said, details=[*lines] or said.details)
        return page.layout.event(whole)
    head = page.layout.event(dataclasses.replace(said, details=[""]))
    return [*head, *page.replied(lines), BLANK]


class ReplyStream:
    """The replies of claude itself, written from what it says over the
    pipe: a chat has no other screen for them.

    Claude tells a reply twice. In pieces as it makes it, which at a
    terminal are written line by line as they come. And whole once it is
    made, which is what is written of a reply that was not told in
    pieces. In a file a reply is written once it is whole either way,
    every line of it saying when.

    The whole of a reply comes while its pieces still do, or after them:
    a reply written from its pieces is owed one whole that is passed
    over. What a command of Claude Code's said comes whole too, and is
    left to the transcript, which has it for all of them."""

    def __init__(self, page: Page, before: Callable[[], None]):
        self._page = page
        # Called ahead of the first line of a reply, for what the session
        # did before it to be written above it
        self._before = before
        self._writer: ReplyWriter | None = None
        self._started = 0.0
        # Since when it holds back what the session did, and when its
        # last piece came, see holding
        self._holds_since = 0.0
        self._heard = 0.0
        # Its lines, where it is written once it is whole, and how many
        # characters they have
        self._lines: list[Styled] = []
        self._kept = 0
        # Whether its first line is out, and whether its whole was told
        self._headed = False
        self._met = False
        # The replies written from their pieces whose whole has not come
        self._owed = 0

    @property
    def writing(self) -> bool:
        """Whether a reply is being written."""
        return self._writer is not None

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

    def piece(self, event: dict) -> None:
        """Take in a piece of what claude is making."""
        kind = event.get("type")
        if kind == "content_block_start":
            given = event.get("content_block")
            if isinstance(given, dict) and given.get("type") == "text":
                self.finish()
                # The whole of a reply comes before its last piece: one
                # that has not come by now will not
                self._owed = 0
                self._writer = ReplyWriter(
                    self._page.said_width, styled_replies(self._page)
                )
                self._started = time.time()
                self._holds_since = self._heard = time.monotonic()
        elif kind == "content_block_delta" and self._writer:
            given = event.get("delta")
            text = given.get("text") if isinstance(given, dict) else None
            if isinstance(text, str):
                self._heard = time.monotonic()
                self._take(self._writer.feed(text))
        elif kind == "content_block_stop":
            self.finish()

    def whole(self, message: dict) -> None:
        """Take in what claude said once it had made it: written when its
        pieces were not."""
        if "local_command_run" in message:
            return
        for block in content_blocks(message):
            text = block.get("text")
            if block.get("type") != "text" or not isinstance(text, str):
                continue
            if self._writer is not None and not self._met:
                self._met = True
            elif self._owed:
                self._owed -= 1
            elif text.strip():
                self._before()
                said = Event(time.time(), Who.CLAUDE, Kind.REPLY, [], {"text": text})
                self._page.put(said_whole(self._page, said))

    def finish(self) -> None:
        """End the reply that is being written, if one is."""
        if self._writer is None:
            return
        self._take(self._writer.end())
        if self._headed:
            self._page.put([BLANK])
        if self._lines:
            self._before()
        self._let_out()
        self._owed += not self._met
        self._writer = None
        self._headed = self._met = False

    def turn_over(self) -> None:
        """A turn ended: what was owed of it will not come."""
        self.finish()
        self._owed = 0

    def _take(self, lines: list[Styled]) -> None:
        """Write lines of the reply, at a terminal: under the line that
        says when and who, none of its own does, each row of them under
        the gutter (see Page.replied). In a file they are kept for its
        end, no more of them than KEPT_LINES says."""
        if not lines:
            return
        if not self._page.layout.compact:
            self._lines += lines
            self._kept += sum(map(len, lines))
            if len(self._lines) >= KEPT_LINES or self._kept >= KEPT_CHARACTERS:
                self._before()
                self._let_out()
            return
        shown = self._page.replied(lines)
        if not self._headed:
            self._before()
            self._headed = True
            head = Event(self._started, Who.CLAUDE, Kind.REPLY, [""], {})
            shown = self._page.layout.event(head) + shown
        self._page.put(shown)

    def _let_out(self) -> None:
        """Write the lines kept of a reply in a file, each of them saying
        when and who as the lines of an event do: once the reply is over,
        once as many are kept as may be, or to make way. What the session
        did up to then is written above them by what lets them out, but
        when that is make_way, which is called as it is written."""
        lines, self._lines, self._kept = self._lines, [], 0
        if not lines:
            return
        said = Event(self._started, Who.CLAUDE, Kind.REPLY, [*lines], {})
        self._page.put(self._page.layout.event(said))
