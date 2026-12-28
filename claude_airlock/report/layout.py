"""How the events of a trace are laid out as lines of text, coloured on a
terminal, or written as JSON Lines. --trace, --trace --follow and a chat
show them alike.

Nothing an event holds is trusted here: its text has been through clean
of events.py, and prefixed keeps a line break within it from passing for
the start of another event.

A line that is ready to be written is of a kind of its own, Shown, which
only what lays lines out makes: a header line, the lines of an event, and
in a chat what the session said (see Page of chat/terminal/page.py). What
writes to a terminal takes no other, so a text of the session's cannot
be written without having been through one of them, the type check says
so. And each of those that makes one cleans the text it is given itself,
a header line kept to the one line it is: that a line is Shown says it
was cleaned, not that whoever built its text remembered to.

At a terminal a row the terminal wraps itself goes on in its first
column, where a line of the launcher's starts, with whatever the session
put there: a detail of an event that is longer than its row is cut into
rows under its column instead (see rows), and a header line into rows as
far in as its text (see Layout.header)."""

from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import shutil
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import IO, Any, NamedTuple, NewType

from ..events import (
    LABEL_WIDTH,
    Event,
    Kind,
    Wrong,
    clean,
    connection_number,
    flat,
    labelled,
)
from .brief import SEE_VERBOSE
from .transcripts.kinds import Tool
from .transcripts.planted import QUOTED

# Of the column that says what an event is, a longer name is cut to it
WHAT_WIDTH = 10
# What a text on a terminal is styled with, the parameters of an SGR
# escape: one of those below or several, see together. Its own type, so
# that a text given where a style is asked for, or the other way round,
# fails the type check, the two being strings alike.
Style = NewType("Style", str)
# The style of a text as it is, with no escape
PLAIN = Style("")
# The one place they are named, whatever writes in colour takes them here
BOLD = Style("1")
DIM = Style("2")
RED = Style("31")
GREEN = Style("32")
YELLOW = Style("33")
BLUE = Style("34")
MAGENTA = Style("35")
CYAN = Style("36")
BRIGHT_GREEN = Style("92")
BRIGHT_MAGENTA = Style("95")
BRIGHT_CYAN = Style("96")
# What a header line starts with, which is no event
HEADER_START = "# "
# What the rows of a header line after its first start with, at a
# terminal: as far in as its text, after the column of its label (see
# labelled), see Layout.header
HEADER_INDENT = " " * (len(HEADER_START) + LABEL_WIDTH)
# The most characters of a line of an event that a trace lays out
# without --verbose (see Layout.cut): a reason, a path, a line the
# session wrote, can be megabytes long, tens of thousands of rows that
# nobody reads. How much more there is is said
MOST_DETAIL = 4096
# The version of what --json writes, on every object of it: one more
# whenever a value is renamed, takes another type or goes, see As JSON
# of docs/trace.md
JSON_SCHEMA = 1
# The values of an event that are times, which it holds as epoch seconds:
# by their names, and those within a value by its name. Written as its
# time is, see json_time
JSON_TIMES = frozenset({"opened", "upload_at", "asked_at", "reset", "sent_after_reset"})
JSON_TIMES_WITHIN = {"wire": frozenset({"at", "opened"})}
# A line laid out to be written, see what the module says of itself
Shown = NewType("Shown", str)
# One with nothing on it
BLANK = Shown("")
# Text that has been through clean and is in styles of the launcher's
# choosing, not laid out yet: what a reply of claude's is once its
# Markdown is taken for what it means (see chat/reply.py)
Styled = NewType("Styled", str)
# What starts each row of the session's own words that has nothing of
# the launcher's ahead of them: a reply of claude's, a line the session
# wrote, the call or the question claude asks about (see Page of
# chat/terminal/page.py). The mark a trace puts ahead of each line of
# what was read: a row that starts with it is the session's, and no row
# of the launcher's does, whatever the session wrote
GUTTER = QUOTED
# A terminal narrower than this is written to as if it were so wide
NARROWEST = 20
# The escapes of colour, the only ones a line laid out holds
SGR = re.compile(r"\x1b\[[0-9;]{0,32}m")
# An escape of colour that ends every style, and the one painted ends
# a text with
SGR_RESET = re.compile(r"\x1b\[0*m")
_RESET = "\x1b[0m"
# What a tab can take, to the next stop
TAB_COLUMNS = 8
# The selector that has the character before it shown as an emoji, wide
EMOJI_SELECTOR = "\ufe0f"
# The categories of what one terminal shows wide and another does not,
# whatever Unicode says of its width: the symbols emoji are among, and
# what this Python does not know yet and a terminal may
MAYBE_WIDE = ("So", "Cn", "Co")
# What a later Unicode than this Python's (15.1) made wide and is no
# symbol, which a terminal of its tables shows in two columns: the
# counting rods
WIDE_SINCE = ((0x1D360, 0x1D378),)


def columns_at_most(char: str) -> int:
    """How many columns a character takes in the terminal that gives it
    the most: for what must not be longer than a row, see rows. Not how
    many it takes, which columns_of of chat/terminal/screen.py counts for
    what is erased, the fewest: the two err to opposite sides, each to the
    one that is safe for what it is used for."""
    if char == "\t":
        return TAB_COLUMNS
    if char == EMOJI_SELECTOR:
        return 1
    category = unicodedata.category(char)
    if unicodedata.combining(char) or category in ("Mn", "Me"):
        return 0
    if category in MAYBE_WIDE or unicodedata.east_asian_width(char) in "WFA":
        return 2
    if any(first <= ord(char) <= last for first, last in WIDE_SINCE):
        return 2
    return 1


def rows(
    line: str, columns: int, *, at_spaces: bool = True, then: int | None = None
) -> list[str]:
    """A line as the rows of a terminal of that many columns that hold
    it, whatever terminal it is, those after the first of then columns
    when given, for what goes ahead of them: cut where the next character
    would not fit in the one that shows it widest, and never before the
    first character of a row, however wide that is. A row the terminal
    wrapped itself would go on in its first column, where a line of the
    launcher's starts, with what the line has there. At spaces, after
    the last space of a row instead, unless what would go on to the next
    row with it takes more than half of one, or more than the next row
    holds: no character is left out either way, a space at the end of a
    row shows as none. A style of colour that is open where a row is cut
    is ended there, and goes on in the next."""
    room = max(1, columns)
    later = room if then is None else max(1, then)
    if len(line) <= room and line.isascii() and "\t" not in line and "\x1b" not in line:
        return [line]
    cut: list[str] = []
    start, at, left = 0, 0, room
    # The style that is open where the row starts, and the one open now
    opened = style = ""
    # Where the row can be cut after a space, with the room left there
    # and the style open there: none before the row starts
    spaced, left_spaced, style_spaced = 0, 0, ""
    while at < len(line):
        escape = SGR.match(line, at) if line[at] == "\x1b" else None
        if escape:
            style = "" if SGR_RESET.fullmatch(escape.group()) else escape.group()
            at = escape.end()
            continue
        taken = columns_at_most(line[at])
        if taken > left and left < room:
            moved = left_spaced - left
            if at_spaces and spaced > start and moved <= min(room // 2, later):
                end, ended, left = spaced, style_spaced, later - moved
            else:
                end, ended, left = at, style, later
            cut.append(opened + line[start:end] + (_RESET if ended else ""))
            # What went on to the next row with it may leave no room for
            # this character there either: it is looked at again
            start, opened, spaced, room = end, ended, 0, later
            continue
        left -= taken
        at += 1
        if line[at - 1] == " ":
            spaced, left_spaced, style_spaced = at, left, style
    return [*cut, opened + line[start:]]


def _no_width() -> int | None:
    """How many columns a row may take where the output goes when that
    is not known: in a file or a pipe a line is as long as it is."""
    return None


def terminal_size(out: IO[str] | None = None) -> os.terminal_size:
    """The size of the terminal written to, the standard output unless
    out is given, as the terminal says it is now. Not COLUMNS and LINES
    of the environment first, as shutil.get_terminal_size has them: a
    shell or Emacs (term, comint) exports them once, and a window made
    wider since belies them, rows counted for the old width. Those, then
    80 by 24, where the terminal does not say: no terminal, or one that
    has no size."""
    stream = out or sys.__stdout__
    try:
        size = os.get_terminal_size(stream.fileno()) if stream else None
    except (OSError, ValueError):
        # No terminal, a stream with no descriptor, or a closed one
        size = None
    if size is None or size.columns <= 0 or size.lines <= 0:
        return shutil.get_terminal_size()
    return size


def terminal_width() -> int | None:
    """How many columns a row may take at the terminal the output goes
    to: one short of its edge, as a chat wraps its prose (see Page.width
    of chat/terminal/page.py)."""
    return max(NARROWEST, terminal_size().columns - 1)


def together(*styles: Style) -> Style:
    """Several styles as one, those that are none left out."""
    return Style(";".join(filter(None, styles)))


# In colour, the lines of the diff of an edit that it takes out, those it
# puts in and where a part of it starts, by how they start
_DIFF_STYLES = {"diff: -": RED, "diff: +": GREEN, "diff: @": CYAN}
_DIFF_MARK = len("diff: -")


def diff_style(line: str) -> Style:
    """The style of a line of the diff of an edit, plain for any other.
    For the details of an Edit alone: those of another call are the
    session's to word, and one that says diff would pass for a line of
    one."""
    return _DIFF_STYLES.get(line[:_DIFF_MARK], PLAIN)


def _diff_styles(event: Event) -> dict[int, Style]:
    """Of an event that is a call of Edit, the style of each of its
    details that is a line of its diff, by its place, see diff_style."""
    if not (event.call and event.fields.get("tool") == Tool.EDIT):
        return {}
    styles = ((index, diff_style(line)) for index, line in enumerate(event.lines))
    return {index: style for index, style in styles if style}


ALERT = together(BOLD, RED)
# How the lines are coloured. What a session did out of sight is what
# stands out: commands, writes and the network. The conversation, which
# its user saw anyway, and the lines about the trace itself are dimmed,
# the other tools are left as they are.
KINDS = frozenset(kind.value for kind in Kind)
STYLES: Mapping[str, Style] = {
    Kind.PROMPT: DIM,
    Kind.REPLY: DIM,
    Kind.COMMAND: DIM,
    # What the session was told and became, which no one did
    Kind.CONTEXT: DIM,
    Kind.COMPACT: DIM,
    Kind.MODEL: DIM,
    Kind.TASK: DIM,
    # How the session is doing comes every so often, and is no act of it
    Kind.HEALTH: DIM,
    # Nor is how its sandbox was started
    Kind.STARTED: DIM,
    # A request to the model comes with every step, and is how the
    # session thinks, not what it does
    Kind.REQUEST: DIM,
    Kind.NET: CYAN,
    Kind.DNS: CYAN,
    # The tools, each by its name in small letters: the one that runs
    # commands, the network asked for through a tool, and those that
    # write files
    "bash": YELLOW,
    # A hook runs a command as one does, and what Claude Code wrote to
    # its memory is a file written
    Kind.HOOK: YELLOW,
    Kind.MEMORY: MAGENTA,
    "webfetch": BLUE,
    "websearch": BLUE,
    "edit": MAGENTA,
    "write": MAGENTA,
    "notebookedit": MAGENTA,
}


def _styled_as(event: Event) -> str:
    """What an event takes its style from, among STYLES: what it is,
    unless it is the call of a tool named as a kind is. That one is in
    no style of the launcher's own lines, which it is not."""
    return "" if event.call and event.what in KINDS else event.what


def went_wrong(event: Event) -> bool:
    """Whether an event tells of something gone wrong, as what made it
    said: a call that failed or was not allowed to run, a write outside
    the project, something read that shows signs of being written to
    instruct the session (see planted.py), a request the filter refused,
    a connection that was refused or not answered, a lookup that failed
    or that stands out, what was taken out of the transcript."""
    return event.wrong is not Wrong.NO


def alerting(event: Event, index: int) -> bool:
    """Whether a detail of an event, by its place, is one that tells of
    what went wrong, see went_wrong: one that what made the event marked
    (how a call ended that failed or was refused, the file of a write
    outside the project), and every one of what is wrong throughout."""
    return index in event.alerts or event.wrong is Wrong.THROUGHOUT


def shown_what(what: str) -> str:
    """What an event is, as it fits its column: of a tool of an MCP
    server (mcp__server__tool) the name of the tool, and a name that is
    still too long cut. --json has it whole."""
    name = what.rpartition("__")[2] or what
    return name if len(name) <= WHAT_WIDTH else name[: WHAT_WIDTH - 1] + "~"


def folded(events: Iterable[Event]) -> list[Event]:
    """The events with each run of the same thing on the network as one,
    said to have happened so many times. What Claude Code itself keeps
    reaching comes by the dozen, and would bury the one connection that
    a command made. Each of a run is tied to other events by a number of
    its own (see Event.link): the one that stands for them says from
    which to which they go (n3..n6), the others of those numbers are in
    it. So a run goes on only with the number after its last: of what is
    chosen, one between them may have been left out, and is not one of
    the run."""
    runs: list[tuple[Event, int, str]] = []
    for event in events:
        first, count, last = runs[-1] if runs else (None, 0, "")
        if (
            first
            and event.kind in (Kind.NET, Kind.DNS)
            and (event.who, event.what, event.lines)
            == (first.who, first.what, first.lines)
            and went_wrong(event) == went_wrong(first)
            and _goes_on(last, event.link)
        ):
            runs[-1] = (first, count + 1, event.link)
        else:
            runs.append((event, 1, event.link))
    return [
        event
        if count == 1
        else dataclasses.replace(
            event,
            notes=[*event.notes, f"x{count}"],
            link=event.link if last in ("", event.link) else f"{event.link}..{last}",
        )
        for event, count, last in runs
    ]


def _goes_on(last: str, link: str) -> bool:
    """Whether what an event is tied by goes on a run whose last event
    is tied by another: by the same, which is none for a lookup, or as
    the connection with the number after that of the last."""
    if link == last:
        return True
    before, after = connection_number(last), connection_number(link)
    return before is not None and after == before + 1


def _within(line: str) -> str:
    """A line of an event no longer than MOST_DETAIL, how much is left
    out said after it."""
    if len(line) <= MOST_DETAIL:
        return line
    more = len(line) - MOST_DETAIL
    return f"{line[:MOST_DETAIL]}... {more:,} characters more, {SEE_VERBOSE}"


def prefixed(start: str, texts: list[str]) -> list[str]:
    """Whatever a value holds, no line of the output starts without its
    prefix: a line break in one must not pass for the start of an event."""
    return [
        (start + line).rstrip()
        for text in texts
        for line in (text.splitlines() or [""])
    ]


def _header_lines(texts: list[str], style: Style = PLAIN) -> list[Shown]:
    """Texts of the launcher's own as header lines, in a style when
    given one. Each is one line and is cleaned here, whatever was done
    to it before: a text of the launcher's is as a rule said about
    something the session named, a tool, a file, a host, and what
    followed a line break in that name would be a header line of its
    own, in the launcher's voice."""
    lines = [(HEADER_START + flat(text)).rstrip() for text in texts]
    return [Shown(painted(style, line)) for line in lines]


def _header_rows(line: str, width: int) -> list[str]:
    """A header line as the rows of a terminal of that many columns that
    hold it (see rows), those after the first as far in as its text."""
    room = max(NARROWEST, width - len(HEADER_INDENT))
    first, *rest = rows(line, width, then=room)
    if not rest:
        return [line]
    return [row.rstrip() for row in [first, *(HEADER_INDENT + row for row in rest)]]


def _use_colour(env: Mapping[str, str]) -> bool:
    """Whether the lines are coloured: on a terminal, unless NO_COLOR says
    not to (no-color.org), and anywhere when FORCE_COLOR asks for it, as a
    shell buffer of Emacs may want, which is not a terminal but shows
    colours."""
    if env.get("NO_COLOR"):
        return False
    return bool(env.get("FORCE_COLOR")) or sys.stdout.isatty()


def painted(style: Style, text: str) -> str:
    """Text in a style, as it is without one. What is painted has been
    through clean, it holds no escape of its own to end the style early."""
    return f"\x1b[{style}m{text}\x1b[0m" if style and text else text


class Piece(NamedTuple):
    """A piece of a header line, in a style of its own in colour: see
    Layout.header_pieces."""

    style: Style
    text: str


@dataclass
class Layout:
    """How the lines of a trace are laid out.

    For a file or a pipe every line starts with when (the date and the
    time), who and what, so a line found by grep says it all and the
    traces of several days can be put together.

    For a reader at a terminal (compact) that is said once per event, on
    its first line, and the lines under it are indented: where an event
    starts is then seen at a glance. The time is that of the day, and the
    day is on a line of its own whenever it changes.

    In colour the time is dimmed and the rest of a line has the style of
    what the event is, or of an alert. Who and what can have a style of
    their own (heads), for the start of what a reader looks for to stand
    out from what is around it, and so can a detail under a label.

    At a terminal, where how many columns a row may take is known
    (width), a detail longer than its row goes on in the rows under it,
    after the columns of the event: a detail is the session's to write,
    and one padded to the edge would else have the terminal start a row
    of its own with the rest of it."""

    colour: bool = False
    compact: bool = False
    # The style of each kind of event, when in colour
    styles: Mapping[str, Style] = dataclasses.field(default_factory=lambda: STYLES)
    # The style of who and what of each kind of event, when in colour,
    # over that of the event
    heads: Mapping[str, Style] = dataclasses.field(default_factory=dict)
    # The style of the details under each of these labels (why: Build),
    # when in colour, over that of the event, with the label bold
    labels: Mapping[str, Style] = dataclasses.field(default_factory=dict)
    # How many columns a row may take where the output goes, asked each
    # time: a terminal can be made wider or narrower meanwhile
    width: Callable[[], int | None] = _no_width
    # Whether a line of an event is cut at MOST_DETAIL, as a trace is
    # without --verbose, and a chat's events are (see Page.events of
    # chat/terminal/page.py), whole for /show and for a reply in a file
    cut: bool = False
    # The day of the event shown last, when compact
    _day: str = ""

    @classmethod
    def for_output(cls, env: Mapping[str, str], cut: bool = False) -> Layout:
        """The layout for where the output goes, a line of an event cut
        when told."""
        at_terminal = sys.stdout.isatty()
        width = terminal_width if at_terminal else _no_width
        return cls(_use_colour(env), at_terminal, width=width, cut=cut)

    @property
    def columns(self) -> str:
        """The header line that names the columns."""
        when = "time    " if self.compact else "time               "
        return f"{when}  {'who':<7}  {'what':<{WHAT_WIDTH}}  details"

    def header_lines(self, texts: list[str], style: Style = DIM) -> list[Shown]:
        """Lines about what is shown itself, one of each text, dimmed in
        colour unless they are to stand out in a style of their own."""
        return _header_lines(texts, style if self.colour else PLAIN)

    def header(self, texts: list[str], style: Style = DIM) -> list[Shown]:
        """The header lines of texts (see header_lines) as they are
        written. At a terminal a line longer than a row goes on in the
        rows under it, as far in as its text, as a detail of an event
        does: a header line can say what the session gave, a status, a
        reason, a name, and a row the terminal wrapped itself would go
        on in its first column, where a line of the launcher's starts.
        As long as it is in a file."""
        width = self._row_width()
        if width is None:
            return self.header_lines(texts, style)
        style = style if self.colour else PLAIN
        return [
            Shown(painted(style, row))
            for line in _header_lines(texts)
            for row in _header_rows(line, width)
        ]

    def header_pieces(
        self, lines: list[list[Piece]], style: Style = DIM
    ) -> list[Shown]:
        """Header lines each made of pieces, as header has them, in colour
        each piece in its own style and the mark that starts the line in
        style: for the parts of a line to stand apart. Each piece is
        cleaned and on one line here, as the text of a header line is."""
        if not self.colour:
            return self.header(
                ["".join(piece.text for piece in line) for line in lines]
            )
        start = painted(style, HEADER_START)
        texts = [
            start + "".join(painted(piece.style, flat(piece.text)) for piece in line)
            for line in lines
        ]
        width = self._row_width()
        return [
            Shown(row)
            for text in texts
            for row in ([text] if width is None else _header_rows(text, width))
        ]

    def events(self, events: Iterable[Event]) -> list[Shown]:
        """The lines of events that follow each other, see folded."""
        return [line for event in folded(events) for line in self.event(event)]

    def event(self, event: Event) -> list[Shown]:
        """An event as its lines, what it is tied to others by ahead of
        the first, see Event.link."""
        clock = f"{datetime.fromtimestamp(event.when):%Y-%m-%d %H:%M:%S}"
        lines: list[Shown] = []
        if self.compact:
            day, clock = clock.split()
            if day != self._day:
                self._day = day
                lines += self.header([labelled("day", day)])
        about = f"{event.who.value:<7}  {shown_what(event.what):<{WHAT_WIDTH}}  "
        styled = _styled_as(event)
        style = self.styles.get(styled, PLAIN)
        head = self.heads.get(styled, PLAIN)
        diffs = _diff_styles(event) if self.colour else {}
        # Each line with the detail it is of, a detail can hold several,
        # the first after what the event is tied to others by
        texts = [
            (index, line)
            for index, detail in enumerate(event.lines)
            # Cleaned here too, whatever made the event: no line is laid
            # out with what could drive the terminal
            for line in prefixed("", [clean(detail)])
        ]
        if self.cut:
            texts = [(index, _within(line)) for index, line in texts]
        if texts and event.link:
            texts[0] = (texts[0][0], f"[{event.link}] {texts[0][1]}")
        indent = len(clock) + len("  ") + len(about)
        shown = [
            (index, row) for index, text in texts for row in self._rows(text, indent)
        ]
        for at, (index, text) in enumerate(shown):
            first = at == 0
            if self.compact and not first:
                # Under the first line, which said when, who and what
                clock, about = " " * len(clock), " " * len(about)
            rest = (about + text).rstrip()
            if not self.colour:
                lines.append(Shown(f"{clock}  {rest}".rstrip()))
                continue
            if alerting(event, index):
                rest = painted(ALERT, rest)
            elif index in diffs:
                # Who and what as for any other line of the event
                headed = (head or style) if about.strip() else PLAIN
                rest = self._painted(diffs[index], headed, rest, about)
            else:
                headed = head if about.strip() else PLAIN
                rest = self._painted(style, headed, rest, about)
            when = painted(DIM, clock) if clock.strip() else clock
            lines.append(Shown(f"{when}  {rest}"))
        return lines

    def _rows(self, text: str, indent: int) -> list[str]:
        """A line of a detail as the rows it is written in, each after
        the columns of the event, which take so many: those that hold it
        where the width is known, at a terminal (see rows), else the
        line as long as it is."""
        width = self._row_width()
        return [text] if width is None else rows(text, width - indent)

    def _row_width(self) -> int | None:
        """How many columns a row takes where the output goes, at a
        terminal. None in a file, where a line is as long as it is."""
        return self.width() if self.compact else None

    def _painted(self, style: Style, head: Style, rest: str, about: str) -> str:
        """A line that is not an alert in colour: who and what in the
        style of their head if they have one, and a detail under a label
        that has a style of its own with its label bold."""
        start, said = rest[: len(about)], rest[len(about) :]
        label, colon, reason = said.partition(":")
        extra = self.labels.get(label) if colon else None
        if not head and not extra:
            return painted(style, rest)
        start = _headed(head, start) if head else painted(style, start)
        if extra:
            both = together(style, extra)
            bold = together(style, BOLD)
            return start + painted(bold, label + colon) + painted(both, reason)
        return start + painted(style, said)


def _headed(style: Style, about: str) -> str:
    """Who and what in a style, the columns after them left as they are."""
    name = about.rstrip()
    return painted(style, name) + about[len(name) :]


def json_time(when: float) -> str:
    """A time as --json writes every time: ISO 8601 with its offset, to
    the millisecond."""
    return datetime.fromtimestamp(when).astimezone().isoformat(timespec="milliseconds")


def _times_written(values: Mapping[str, Any]) -> dict[str, Any]:
    """The values of an event with those that are times (JSON_TIMES) as
    json_time writes them, the others as they are."""

    def written(name: str, held: Any, times: frozenset[str]) -> Any:
        within = JSON_TIMES_WITHIN.get(name)
        if within and isinstance(held, dict):
            return {key: written(key, value, within) for key, value in held.items()}
        if name not in times or isinstance(held, bool):
            return held
        if not isinstance(held, (int, float)):
            return held
        try:
            return json_time(held)
        except (OverflowError, OSError, ValueError):
            # Not a time any clock gives, NaN among them: none
            return None

    return {name: written(name, held, JSON_TIMES) for name, held in values.items()}


def event_json(session: str, event: Event) -> str:
    """An event as a JSON object on a line: the version of the schema,
    the session, time (see json_time), who, what, then the values of that
    kind of event, those that are times written as time is. Those five
    are what the object is told apart by, and are never taken from the
    values: one named as one of them is not written, what makes an event
    gives it a name of its own. Escaped by the encoder, which leaves no
    control character to reach a terminal."""
    about = {
        "schema": JSON_SCHEMA,
        "session": session,
        "time": json_time(event.when),
        "who": event.who.value,
        "what": event.what,
    }
    values = _times_written(
        {name: held for name, held in event.fields.items() if name not in about}
    )
    try:
        try:
            # NaN and Infinity, which a transcript can hold, are not JSON
            # to most of what reads it
            return json.dumps({**about, **values}, allow_nan=False)
        except ValueError:
            return json.dumps({**about, **_finite(values)})
    except RecursionError:
        # Nested as deep as could just be read, by either of the two
        return json.dumps({**about, "unreadable": True})


def _finite(value: Any) -> Any:
    """A value with null for each number that JSON has no way to write."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_finite(inner) for inner in value]
    return value
