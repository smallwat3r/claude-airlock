"""What claude asks the user while a turn runs: whether it may use a
tool, and the questions it has for them.

The one who listens to claude puts a question and waits. The line that
answers it is read by the one who reads every line, who may be reading
one already: a line that was being typed when the question came was meant
as a prompt, and is not taken for the answer.

A line that was typed for a question and is not its answer is dropped,
and said to be: entered before the question could be read, or once it
was no longer asked, begun before anyone could see that it went. It was
no prompt for claude, a yes least of all. Nor is a yes that may be the
line that was being typed or the answer typed in its place: it is
neither. Where what is typed is not seen until it is entered, nothing
tells a line typed before a question from one typed for it, and what
opens the sandbox takes no line that could be the first (see ask).

What is allowed is what was read. The call is shown whole before it is
asked about, its input is given back as it was shown, and a rule to allow
such calls from now on is said in full before it can be taken. What the
session writes meanwhile comes between the call and its question: so the
call's first line and what always allows are said again on rows written
with the question, which nothing comes between (see Console.ask). A
question claude asks with its options is shown whole on such rows, as
much of it as the terminal has room for, and kept in the scroll with how
it went, see QuestionRows. One that asks for a quantity says its bounds,
and a number typed outside them is not sent, see Bounds.

Claude may ask again before it has an answer, a subagent of its does while
another waits: what it asked is put one question at a time, by a thread of
its own (see Asked), and whoever listens to claude goes on listening. A
row with each question says how many more wait to be asked after it (see
Asked.behind), the questions of one call say their place among them, and
each answer to one is said back as it is taken."""

from __future__ import annotations

import contextlib
import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from ..events import clean, flat, holds_unseen, labelled
from ..files import HELD_BY_LINE, HELD_BY_VALUE, held_by
from ..report.brief import shortened
from ..report.layout import (
    ALERT,
    BLANK,
    BOLD,
    PLAIN,
    WHAT_WIDTH,
    YELLOW,
    Shown,
    Style,
    diff_style,
    together,
)
from ..report.transcripts.calls import (
    NO_ARGUMENTS,
    UNSEEN_FLAG,
    call_parts,
    call_whole,
    file_path,
)
from ..report.transcripts.outcomes import FILE_TOOLS, outside_flag
from .reply import reply_lines_within, wrapped
from .said import decimal, picked
from .terminal.console import Console
from .terminal.page import Page
from .terminal.screen import as_prompt

# How a question that must not be missed is put in colour, bold yellow:
# something waits until the user has answered it
ASKED_STYLE = together(BOLD, YELLOW)
# What the question whether a tool may be used is answered with
YES = ("y", "yes")


def said_yes(typed: str | None) -> bool | None:
    """Whether what was typed to a question is a yes, none for no answer.
    Anything else is a no: what is not asked for is not allowed."""
    return None if typed is None else typed.strip().lower() in YES


ALWAYS = ("a", "always")
# The answers that allow what a question asks, each of them also what a
# prompt can be: a line that is one of them is not taken for a prompt it
# may not be, see Asker.take
ANSWERS = (*YES, *ALWAYS)
# What lets a host through that the egress filter does not allow: the
# letter a alone. Not a yes, which is what answers a tool, and what claude
# asks in words as a turn ends: the session chooses when a host is asked
# about, and what stands above the question
LET_THROUGH = "a"


def let_through(typed: str | None) -> bool | None:
    """Whether what was typed to the question of a host lets it through,
    none for no answer. Anything but LET_THROUGH refuses it, a yes too."""
    return None if typed is None else typed.strip().lower() == LET_THROUGH


REFUSED = {"behavior": "deny", "message": "The user refused this call."}
# What claude is told of a question it gave none to put
NOTHING_ASKED = {
    "behavior": "deny",
    "message": "There was no question in this call to put to the user.",
}
# What a question shows of what claude asks about, at the most: so many
# rows as they are written, and so many characters of them in all. A
# question is answered once what it asks about was read, and a call of
# thousands of lines is not read, nor one line of megabytes: past either
# what claude asks is refused unasked, too long to be read, and both
# claude and the user are told why. A file of a few thousand lines that
# claude writes whole is still asked about. Nor is what claude asks laid
# out at all once it holds more than MOST_ASKED_HELD (see waiting_size),
# which one too long to be read does long before. Nor in rows once its
# lines are more than MOST_ASKED_ROWS, or hold more than
# MOST_ASKED_CHARS (see Asker._too_much): its rows are no fewer
MOST_ASKED_ROWS = 5000
MOST_ASKED_CHARS = 1 << 20
MOST_ASKED_HELD = 8 << 20
TOO_LONG = "too long to be read before it is answered"
TOO_LONG_REFUSED = {
    "behavior": "deny",
    "message": (
        "The user was not asked: this is too long to be read in a chat of"
        " line mode, and was refused."
    ),
}
# Of the name of a tool in a question, in its prompt and in the line that
# says what always allows
NAME_WIDTH = 80
# A rule longer than this is not offered: it could not be read whole.
# Nor one that takes more rows than this to say at a terminal, as wide
# as it is: what always allows is on the rows written with the question
# (see Console.ask), erased and written again with each line that comes
# while it waits, and a rule of hundreds of wide characters would take
# the call it is about off the screen
RULE_WIDTH = 500
MOST_RULE_ROWS = 3
# Seconds between two looks at whether there is still someone to ask
LOOK_EVERY = 0.2
# Where what is being typed cannot be seen (see sees_typing of Console), a
# line entered sooner than this after a question came before the user was
# typed before it could be read: it is not the answer, a yes among them
# would allow a tool unseen
TOO_SOON = 1.0
# Where it can be seen, what was typed before the question came is known
# (see meant_before): a line entered right after it is one whose keys
# were on their way, Enter pressed twice or a yes meant for the question
# before this one. Shorter there, for who answers one question after the
# other not to be held up: nobody reads one and types two keys in less,
# and a key pressed twice comes sooner
SEEN_TOO_SOON = 0.5
# What is said of a line that is dropped: entered before the question
# could be read, and typed for a question that is no longer asked, as
# far as can be told, so the user is told how it is a prompt after all
EARLY = (
    "that line came before the question could be read, it is dropped:"
    " neither the answer nor a prompt"
)
LATE = (
    "that line was typed for a question that is no longer asked, it is"
    " dropped: enter it again if it is a prompt"
)
# What is said of a line that starts as the one that was being typed when
# the question came and is an answer (see ANSWERS): it is that line, or the
# answer typed where it was dropped (Ctrl-U), and nothing tells which
EITHER = (
    "that line is what you were typing as the question came, or the answer"
    " typed in its place: it is dropped, enter the answer again"
)
# What is said of what was being typed as a question came, as the line
# that it stands after looks like its answer: a prompt, or begun for the
# question before this one, that went before it was seen to (see
# Question.watched)
NOT_IT = "what you were typing is not taken for the answer"
FOR_EARLIER = "what you were typing was for the question before, not this one"
# Where what is typed is not seen until it is entered (see sees_typing of
# Console), what is said before a question that takes no line typed before
# it (see Asker.ask), what is asked first, and what is said of a line
# entered for that with something on it
UNSEEN = (
    "what you type here is not seen until you enter it: a line typed before"
    " the question is not its answer, so press Enter first, then answer"
)
ENTER_FIRST = "press Enter for the question: "
NOT_SINCE = (
    "that line may have been typed before the question came, it is not the"
    " answer: answer now"
)
# What is said of a question claude withdrew while it was before the user
WITHDRAWN = "claude no longer asks that, it is not answered"
# What is said of an answer to what claude asked that could not be said
# to it, a session that has long read nothing it is told: it waits for
# that answer, and its turn with it, until it is stopped
NOT_ANSWERED = (
    "the answer to claude was not sent, the session does not read what it"
    " is told: Ctrl-C stops it"
)
# The least room the text of a question or an option is wrapped to,
# however far in it starts
NARROWEST_TEXT = 20
# The prompt of each question the chat puts for claude, which names
# nothing claude chose but the tool, see asked_name
CALL_PROMPT = "allow this call of {name}{flag}? [y/a/N] "
# The prompt of a question claude asks, which says how it is answered:
# by the number of an option, or of several where claude lets more than
# one be picked, or in words, the only way where it gives no options
ONE_PICKED = "answer (a number, or in words): "
SEVERAL_PICKED = "answer (numbers separated by commas, or in words): "
IN_WORDS = "answer (in words): "
# The prompt of a question claude asks for a quantity, whose rows say the
# number it takes, see Bounds
NUMBER_TYPED = "answer (the number, or in words): "
# The kind claude gives a question that asks for a quantity, between the
# bounds it gives, see Bounds
NUMBER_KIND = "number"
# How many characters of the unit of a quantity are shown: a short one,
# Claude Code asks, "px" or "slides". One that is longer is cut there,
# with CUT
UNIT_WIDTH = 20
# The label of the rows of the chat's own that say what a question claude
# asks is, and what heads it, in the scroll and above the prompt: with
# which of how many it is where its call asks several
QUESTION = "question"
CLAUDE_ASKS = "claude asks:"
IN_TURN = "{place} of {count}, claude asks:"
# The label of the line that says an answer back as it is taken, with the
# question it answers, by its place where its call asks several, and what
# that line says when a question of several is left without one: those of
# the call that were answered before it are not sent
ANSWER = "answer"
PLACE = "question {place} of {count}"
NONE_SENT = "none to question {place} of {count}: the answers above are not sent"
# What is said back of the first question left without one: claude is
# refused what it asked
NO_ANSWER = "none, the call is refused"
# What an answer of nothing is said back as
NOTHING_TYPED = "(empty)"
# What the row says that says how many more wait to be asked after a
# question, which the user answers in turn: claude's calls, those of its
# subagents and what the chat asks itself (see Asked.behind), after this
# one, or after the last of the questions of a call that asks several
WAITING = "{count} more {wait} to be asked after {after}"
THIS_ONE = "this one"
LAST_OF = "question {count}"
# How many characters of the header claude gives a question are shown,
# ahead of its text: a word or two, which Claude Code asks to be no more
# than 12 characters. One that is longer is cut there, with CUT
HEADER_WIDTH = 40
CUT = "..."
# What the row says that stands for the rows of a question there is no
# room for above the prompt, see QuestionRows
MORE_ROWS = "and {count} more rows: the question is whole above"
# No more of what claude asked than this waits for its turn to be put,
# the one being put too, nor more bytes of it than MOST_WAITING_BYTES as
# it is held (see waiting_size): what comes past either is refused at
# once. A session can ask any number of times while the first question
# waits for the user, each time with an input as large as a line may
# be. One alone is always kept, however large: it is bounded as a line
MOST_WAITING = 100
MOST_WAITING_BYTES = 256 << 20


@dataclass(frozen=True)
class BoundsSaid:
    """What the chat says of the bounds of a quantity claude asks for,
    see Bounds: the number it takes, the step from one to the next, the
    number taken when none is typed, each said where claude gave it, and
    what is said of a number typed outside them."""

    within: str = "a number from {least} to {most}{unit}"
    step: str = "in steps of {step}"
    start: str = "{start} if none is typed"
    broken: str = "{typed} is not {within}, it is not sent: the question is asked again"


BOUNDS_SAID = BoundsSaid()


class Question:
    """What the user is asked while a turn runs, and what they say to it."""

    def __init__(self, stale: str = ""):
        # What was typed of a line when the question was put, empty for
        # nothing: that line was meant as a prompt, and is not taken for
        # the answer, see meant_before
        self.stale = stale
        self.answered = threading.Event()
        # None for no answer: the input ended, or Ctrl-C
        self.said: str | None = None
        # When it was no longer asked, none while it is, and what was
        # typed for it of a line by then, see gone
        self.went: float | None = None
        self.left = ""
        # Seconds after it went within which a line that is begun was
        # typed for it all the same: none where the user ended it, they
        # know it went. Where it went without them, claude withdrew it, a
        # moment, and where the chat puts a question of its own in its
        # place (see Asker.give_up) until that one is put, inf. Every line
        # entered meanwhile is for it, and what is typed at the end of it
        # too, see typed_for
        self.watched = 0.0
        # Whether it went because claude withdrew it, see Asker._waited
        self.withdrawn = False

    def meant_before(self, line: str) -> bool:
        """Whether a line that was entered is the one that was being
        typed when the question was put, as it was or typed on: asked
        once, of the first line entered since. Not one that starts
        otherwise: what was being typed was dropped for it, and it was
        typed with the question to read. Nor when all that was typed
        was space, which any line can start with."""
        was, self.stale = self.stale, ""
        return bool(was.strip()) and line.startswith(was)

    def answer(self, said: str | None) -> bool:
        """Take what was said first, a question is answered once.
        Whether this was taken."""
        if self.answered.is_set():
            return False
        self.said = said
        self.answered.set()
        return True

    def gone(self, typed: str) -> None:
        """It is no longer asked: note when, and what was typed of a
        line by then, which was typed with the question to read. Unless
        it is the line that was being typed when the question was put,
        and still is."""
        self.went = time.monotonic()
        self.left = "" if self._prompt(typed) else typed

    def _prompt(self, typed: str) -> bool:
        """Whether what is typed is the line that was being typed when
        the question was put, as it was or typed on."""
        return bool(self.stale.strip()) and typed.startswith(self.stale)

    def typed_for(self, typed: str) -> bool:
        """It is no longer watched (see watched): what is typed of a line
        by now was begun while it was, and is for it, unless it is the
        line that was being typed when it was put. Whether it is. Nothing
        typed leaves what was before: a line that was just entered reads
        as nothing until it is taken, see Console.typed."""
        self.watched = 0.0
        if not typed.strip() or self._prompt(typed):
            return False
        self.left = typed
        return True

    def meant_after(self, line: str, moment: float) -> bool:
        """Whether a line that was entered once the question was no
        longer asked was typed for it all the same: one entered while it
        is watched, the one that was being typed when it went or by the
        end of that, as it was or typed on, or one entered within a
        moment of it going, sooner than anyone sees that it went. Not the
        line that was being typed when the question was put."""
        if self.went is None or self.meant_before(line):
            return False
        typed_for_it = bool(self.left.strip()) and line.startswith(self.left)
        if typed_for_it:
            # Entered: the line typed after it is another
            self.left = ""
        watched = bool(self.watched)
        return typed_for_it or watched or time.monotonic() - self.went < moment


def picked_numbers(typed: str, count: int) -> list[int] | None:
    """The numbers of the options typed as the answer to a question of so
    many, separated by commas, none when what was typed is not all of
    them: it is the answer in words then."""
    numbers = [picked(part.strip(), count) for part in typed.split(",")]
    return None if None in numbers else [n for n in numbers if n]


def chosen(typed: str, options: list[dict]) -> str:
    """The answer to a question: the labels of the options named by their
    numbers, or what was typed as it is."""
    numbers = picked_numbers(typed, len(options))
    if numbers is None:
        return typed.strip()
    return ", ".join(str(options[n - 1].get("label", "")) for n in numbers)


def _laid_out(start: str, text: str, width: int | None) -> list[str]:
    """A text after what it starts with, as the lines that fit a width,
    those that follow as far in as the first. A line as long as it is
    without a width. The lines are the session's word, said under the
    gutter, and the width is what that leaves, see Page.said_width."""
    if width is None or not text:
        return [(start + text).rstrip()]
    room = max(len(start) + NARROWEST_TEXT, width)
    return wrapped(start + text, room, " " * len(start))


def _question_lines(
    asks: str, helped: list[str], options: list[dict], width: int | None
) -> list[str]:
    """A question claude has for the user as the lines it is shown in,
    what helps to answer it under it, then each option with its number,
    see _laid_out. No more of the options than make it too long to be
    read (see MOST_ASKED_ROWS): it is refused then, and they are as many
    as claude gives."""
    lines = _laid_out("", asks, width)
    for helping in helped:
        lines += _laid_out("  ", helping, width)
    for number, option in enumerate(options, 1):
        if len(lines) > MOST_ASKED_ROWS:
            break
        start = f"  {number}. "
        lines += _laid_out(start, flat(option.get("label", "")), width)
        more = flat(option.get("description", ""))
        if more:
            lines += _laid_out(" " * len(start), more, width)
    return lines


def waiting_said(count: int, after: str) -> str:
    """What the row says of so many that wait to be asked after a
    question, see WAITING."""
    wait = "wait" if count > 1 else "waits"
    return WAITING.format(count=f"{count:,}", wait=wait, after=after)


def waiting_rows(page: Page, behind: int, after: str) -> list[str]:
    """The row under a question that says how many more wait to be asked
    after it, a header line of the chat's own (see Page.above_prompt),
    none when none do."""
    if not behind:
        return []
    return page.above_prompt([labelled("chat", waiting_said(behind, after))])


# What says the rows above the prompt of a question as they are now,
# given how many more wait to be asked after it (see Asked.behind): asked
# again while it waits, and the terminal can change meanwhile, see
# Asker.ask
type About = Callable[[int], Sequence[str]]
# What says how a question went once it was let go of, answered or not,
# see Asker.ask
type Over = Callable[[Question], None]


def _quantity(value: object) -> float | None:
    """A number claude gave, none for what is not one, or is not finite:
    JSON as Python reads it has NaN and Infinity, and an integer can be
    too large for a float."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _figure(number: float) -> str:
    """A number as it is said and typed: no point for a whole one, and
    none of the noise of a float in its last digits."""
    return f"{number:.15g}"


def _short(text: str, width: int) -> str:
    """Text no longer than a width, cut there with CUT."""
    return text[:width] + CUT if len(text) > width else text


def _text_of(question: dict, key: str) -> str:
    """A text claude gave a question under a key, on one line, empty for
    none or for what is not text."""
    value = question.get(key)
    return flat(value).strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class Bounds:
    """What a question claude asks for a quantity takes, as it gave it:
    a number from least to most, both taken, in unit, empty for none.
    Where it gave them, the step from one to the next and the number
    taken when none is typed, start. Claude Code's own form for it is a
    slider between least and most, which gives no other number, and it
    takes any text as the answer: a number typed outside them is said
    and not sent, words are."""

    least: float
    most: float
    step: float | None = None
    start: float | None = None
    unit: str = ""

    @classmethod
    def given(cls, question: dict) -> Bounds | None:
        """Those of a question as claude gave it, none for one that asks
        for no quantity, or whose least is not a number below its most:
        Claude Code refuses to ask that. A step that is not above nought
        is none, as a start outside them is."""
        least = _quantity(question.get("min"))
        most = _quantity(question.get("max"))
        kind = question.get("kind")
        if kind != NUMBER_KIND or least is None or most is None or least >= most:
            return None
        step = _quantity(question.get("step"))
        start = _quantity(question.get("defaultValue"))
        return cls(
            least,
            most,
            step if step is not None and step > 0 else None,
            start if start is not None and least <= start <= most else None,
            _short(_text_of(question, "unit"), UNIT_WIDTH),
        )

    @property
    def within(self) -> str:
        """The numbers it takes, see BoundsSaid."""
        unit = f" {self.unit}" if self.unit else ""
        least, most = _figure(self.least), _figure(self.most)
        return BOUNDS_SAID.within.format(least=least, most=most, unit=unit)

    @property
    def said(self) -> str:
        """All of it as the row under the question says it."""
        said = [self.within]
        if self.step is not None:
            said.append(BOUNDS_SAID.step.format(step=_figure(self.step)))
        if self.start is not None:
            said.append(BOUNDS_SAID.start.format(start=_figure(self.start)))
        return ", ".join(said)

    def breaks(self, typed: str) -> bool:
        """Whether what was typed is a number outside them, with its unit
        after it or not."""
        text = typed.strip()
        if self.unit and text.endswith(self.unit):
            text = text[: -len(self.unit)].rstrip()
        number = decimal(text)
        return number is not None and not self.least <= number <= self.most

    def answer(self, typed: str) -> str:
        """What claude is given of what was typed: as it is, or the start
        for nothing typed where there is one."""
        text = typed.strip()
        if not text and self.start is not None:
            return _figure(self.start)
        return text


@dataclass(frozen=True)
class Asks:
    """A question claude asks with AskUserQuestion, as it gave it: its
    text, which its answer is given back under, the header it gave it,
    on one line and cut at HEADER_WIDTH, its options, whether more than
    one of them can be picked, and which of how many questions of its
    call it is, the first being 1. The line it gave to help answer it,
    on one line, empty for none, and the bounds of the quantity it asks
    for, none where it asks for none."""

    text: str
    header: str
    options: tuple[dict, ...]
    several: bool
    place: int = 1
    count: int = 1
    description: str = ""
    bounds: Bounds | None = None

    @classmethod
    def given(cls, question: dict, place: int = 1, count: int = 1) -> Asks:
        """A question as claude gave it, at its place among those of its
        call."""
        given = question.get("options")
        listed = given if isinstance(given, list) else []
        header = _short(flat(question.get("header", "")).strip(), HEADER_WIDTH)
        return cls(
            str(question.get("question", "")),
            header,
            tuple(option for option in listed if isinstance(option, dict)),
            question.get("multiSelect") is True,
            place,
            count,
            _text_of(question, "description"),
            Bounds.given(question),
        )

    @property
    def heading(self) -> str:
        """What heads it, in the scroll and above the prompt: which of
        how many it is where its call asks several."""
        if self.count == 1:
            return CLAUDE_ASKS
        return IN_TURN.format(place=self.place, count=self.count)

    @property
    def said(self) -> str:
        """Its text as it is shown, on one line, after its header."""
        text = flat(self.text)
        return f"{self.header}: {text}" if self.header else text

    def lines(self, width: int | None) -> list[str]:
        """It as the lines it is shown in, see _question_lines: under it
        the line claude gave to help answer it, then what its bounds
        take."""
        helped = [self.description] if self.description else []
        if self.bounds is not None:
            helped.append(self.bounds.said)
        return _question_lines(self.said, helped, list(self.options), width)

    @property
    def prompt(self) -> str:
        """The prompt it is answered at, which says how."""
        if self.bounds is not None:
            return NUMBER_TYPED
        if not self.options:
            return IN_WORDS
        return SEVERAL_PICKED if self.several else ONE_PICKED

    def answer(self, typed: str) -> str:
        """What claude is given of what was typed to it, see chosen and
        Bounds.answer."""
        if self.bounds is not None:
            return self.bounds.answer(typed)
        return chosen(typed, list(self.options))

    def breaks(self, typed: str) -> bool:
        """Whether what was typed to it is a number outside its bounds,
        which is not sent: it is asked again, see Bounds."""
        return self.bounds is not None and self.bounds.breaks(typed)

    def broken(self, typed: str) -> str:
        """What is said of what was typed to it outside its bounds, see
        breaks, after the question it is of."""
        within = self.bounds.within if self.bounds is not None else ""
        typed = shortened(flat(typed).strip())
        return self._of_it(BOUNDS_SAID.broken.format(typed=typed, within=within))

    def said_back(self, typed: str) -> str:
        """What is said of what was typed to it once that is taken: the
        question it answers by its place and its header, then each
        option picked by its number and label, or what claude is given
        (see answer), no more of it than a preview. The place first, in
        words of the chat's own: a header can read as anything."""
        numbers = picked_numbers(typed, len(self.options))
        if numbers is None:
            answered = flat(self.answer(typed)).strip() or NOTHING_TYPED
        else:
            options = self.options
            answered = ", ".join(
                f"{n}. {flat(options[n - 1].get('label', ''))}" for n in numbers
            )
        return self._of_it(shortened(answered))

    @property
    def none_said(self) -> tuple[str, str]:
        """What is said when it is left without an answer, and the label
        it is said under: what was said back of those before it was not
        sent, and of the first that the call is refused."""
        if self.place == 1:
            return ANSWER, self._of_it(NO_ANSWER)
        return "chat", NONE_SENT.format(place=self.place, count=self.count)

    def _of_it(self, said: str) -> str:
        """What is said of it after the question it is of, by its place
        and its header. The place first, in words of the chat's own: a
        header can read as anything."""
        about = []
        if self.count > 1:
            about.append(PLACE.format(place=self.place, count=self.count))
        if self.header:
            about.append(self.header)
        return f"{', '.join(about)}: {said}" if about else said

    @property
    def after(self) -> str:
        """After what the row says more wait to be asked, see WAITING:
        the last of the questions of its call."""
        return THIS_ONE if self.count == 1 else LAST_OF.format(count=self.count)


class QuestionRows:
    """The rows above the prompt of a question claude asks while it
    waits, as they are now (see now), and laid out again for a terminal
    that was made wider or narrower since, and its copy in the scroll.

    At a terminal, what heads it, then it whole: no more of it than the
    rows a question has room for (see Page.question_room). It is shown
    there alone while it waits: shown twice, it would read as a glitch.
    Those rows stay above the line that answers it, its record in the
    scroll, and its answer is said back under them. Where it goes without
    one, they go, and it is written into the scroll then with what is
    said of how it went under it, see over. One that has no room for it
    whole is written into the scroll first, as soon as it has none, and
    the last of its rows above the prompt says how many more there are,
    whole above: they go with the answer. Anywhere else, where these rows
    are written once more with each prompt and never in their place, it
    is written into the scroll as it is put, see copy, and the rows are
    what heads it and its first row: it is whole right above. Under them,
    how many more wait to be asked when any do."""

    def __init__(self, page: Page, asks: Asks, laid: tuple[int | None, list[Shown]]):
        self._page = page
        self._asks = asks
        # Its rows, with the width the terminal had before they were laid
        # out: one made wider or narrower as they were is laid out for
        # again, see _said
        self._laid = laid
        # Whether it was written into the scroll
        self._copied = False

    def now(self, behind: int) -> list[str]:
        """The rows above the prompt, for the terminal as it is now, with
        so many more waiting to be asked after it."""
        page = self._page
        heading = page.above_prompt([labelled(QUESTION, self._asks.heading)])
        under = waiting_rows(page, behind, self._asks.after)
        if not page.redrawn:
            first = page.said([shortened(self._asks.said)])[:1]
            return [*heading, *first, *under]
        said: list[str] = list(self._said())
        room = self._room(behind)
        if len(said) > room:
            # The rows say it is whole above: it is from now on
            self.copy()
            kept = max(0, room - 1)
            more = MORE_ROWS.format(count=f"{len(said) - kept:,}")
            said = [*said[:kept], *page.above_prompt([labelled(QUESTION, more)])]
        return [*heading, *said, *under]

    def fits(self, behind: int) -> bool:
        """Whether it has room above the prompt whole at a terminal, with
        so many more waiting to be asked after it, see now."""
        return len(self._said()) <= self._room(behind)

    @property
    def stays(self) -> bool:
        """Whether its rows stay above the line that answers it, see
        Question of console.py: at a terminal, where it is whole there
        and nowhere else."""
        return self._page.redrawn and not self._copied

    def _room(self, behind: int) -> int:
        """The rows it has room for above the prompt at a terminal, under
        what heads it and over how many more wait."""
        page = self._page
        heading = page.above_prompt([labelled(QUESTION, self._asks.heading)])
        under = waiting_rows(page, behind, self._asks.after)
        return page.question_room() - len(heading) - len(under)

    def copy(self) -> None:
        """Write it into the scroll whole, under what heads it, unless it
        was: those rows stay where they are, see Page.put_about."""
        if not self._copied:
            self._copied = True
            self._page.put_about(QUESTION, self._asks.heading, self._said())

    def over(self, question: Question) -> None:
        """It was let go of: say how it went, see _went. Under it,
        together, where it is not in the scroll yet, its rows above the
        prompt going without the line that would have kept them, see
        stays: what stays of it."""
        told = self._page.header([labelled(*self._went(question))])
        # Its rows stayed above the line that answers it, at a terminal
        kept = question.said is not None and self._page.redrawn
        if self._copied or kept:
            self._page.put(told)
            return
        self._copied = True
        heading = self._page.header([labelled(QUESTION, self._asks.heading)])
        self._page.put([*heading, *self._said(), *told])

    def _went(self, question: Question) -> tuple[str, str]:
        """How it went, and the label that is said under: its answer said
        back, or one typed outside its bounds, which is not sent, or that
        it has none, or that claude withdrew it."""
        asks = self._asks
        if question.withdrawn:
            return "chat", WITHDRAWN
        if question.said is None:
            return asks.none_said
        if asks.breaks(question.said):
            return "chat", asks.broken(question.said)
        return ANSWER, asks.said_back(question.said)

    def _said(self) -> list[Shown]:
        """Its rows at the width the terminal has now."""
        width, said = self._laid
        now = self._page.width
        if width != now:
            said = self._page.said(self._asks.lines(self._page.said_width))
            self._laid = (now, said)
        return said


def asked_name(tool: str) -> str:
    """The name of a tool as the prompt of a question names it: in small
    letters, no longer than NAME_WIDTH, and of nothing but the letters,
    digits and marks of ASCII, which every terminal shows in a column
    each. Any other character is a question mark. A prompt is erased and
    written again by the rows it is counted to take (see as_prompt), and
    the name is claude's to give: the call above the question is under
    it as claude gave it."""
    name = flat(tool).lower()[:NAME_WIDTH]
    return "".join(char if " " < char < "\x7f" else "?" for char in name)


def _on_a_row(value: object) -> str:
    """What claude gives, a rule or the name of a tool, as it is said on
    the rows written with a question: on one line, each tab a space, as
    in the prompt itself (see as_prompt). A tab takes as many columns as
    are left to its stop, up to eight for the one character it is, and
    so many rows of them push what the question is about off the
    screen."""
    return flat(value).replace("\t", " ")


def _apart(lines: list[str], tool_input: dict) -> tuple[list[str], list[str]]:
    """The lines of a call, those call_parts ends with, as the session's
    word and what the launcher says of it: that some of what it is made
    with does not show, its last line when that is so, which is not to
    be read as a line the session wrote. Known by where it is and not
    by how it starts: an argument can be named as it starts."""
    flagged = any(holds_unseen(value) for value in tool_input.values())
    if flagged and lines and lines[-1].startswith(UNSEEN_FLAG):
        return lines[:-1], lines[-1:]
    return lines, []


def _suggested_rule(request: dict) -> tuple[str, dict] | None:
    """The rule claude suggests to allow calls like the one it asks about
    from now on, as it is said and as it is given back: for this session,
    whatever claude suggested to write it to. None when it suggests none,
    or one too long to be read."""
    given = request.get("permission_suggestions")
    for suggestion in given if isinstance(given, list) else []:
        if not isinstance(suggestion, dict):
            continue
        rules = suggestion.get("rules")
        if (
            suggestion.get("type") != "addRules"
            or suggestion.get("behavior") != "allow"
        ):
            continue
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            continue
        said = ", ".join(
            _on_a_row(rule.get("toolName", "?"))
            + (f"({_on_a_row(rule['ruleContent'])})" if rule.get("ruleContent") else "")
            for rule in rules
        )
        if not rules or len(said) > RULE_WIDTH:
            return None
        return said, {**suggestion, "destination": "session"}
    return None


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


class Asker:
    """Puts what claude asks to the user and makes of what they say the
    answer claude gets."""

    def __init__(
        self,
        page: Page,
        console: Console,
        project_dir: str,
        gone: Callable[[], bool],
        on_ask: Callable[[], None],
    ):
        self._page = page
        self._console = console
        self._project_dir = project_dir
        # Whether there is nobody left to ask, and what to do when a
        # question is put
        self._gone = gone
        self._on_ask = on_ask
        self._question: Question | None = None
        # Held to put a question and to let go of one: the thread that
        # reads what is typed lets go of the one it answers, and must not
        # take the next for it, which another thread has put meanwhile
        self._putting = threading.Lock()
        # The question that was last let go of, until a line is entered:
        # that line may have been typed for it, see _for_one_gone
        self._went: Question | None = None
        # How often what was asked was given up on, and how often it had
        # been when what is now put was asked, none for what the chat
        # asks itself: what claude asked before the last time is not put
        self._given_up = 0
        self._attended: int | None = None
        # What claude asked that is attended to, none for what the chat
        # asks itself, see Unanswered
        self._unanswered: Unanswered | None = None
        # The tools the user allowed until the session ends, where claude
        # had no rule to suggest
        self._allowed: set[str] = set()
        # How many more wait to be asked after the question being put, as
        # whoever puts them counts them (see Asked.behind): said with it
        self.behind: Callable[[], int] = lambda: 0

    @property
    def asking(self) -> bool:
        return self._question is not None

    def take(self, line: str) -> bool:
        """Give a line the user entered to the question that waits for
        one. Whether the line is done with: the answer, or one that was
        typed for a question and is no answer, which is said and dropped
        (see the module). Not a line that was being typed when the
        question was put, nor one without a question to be for: those
        are for claude. Unless it is an answer that allows (see ANSWERS):
        what was being typed may have been dropped (Ctrl-U) and the
        answer typed in its place, the line is then neither."""
        with self._putting:
            question = self._question
            went = self._went
            if went is None or not went.watched:
                # Every line entered while it is watched is for it, the
                # one after this one is not otherwise
                self._went = None
        if question is None:
            return self._for_one_gone(went, line)
        if question.meant_before(line):
            if self._for_one_gone(went, line):
                return True
            if line.strip().lower() not in ANSWERS:
                return False
            self._page.note("chat", EITHER)
            return True
        # Counted from when the question came before the user, not from
        # when it was put: a command of theirs can run in between, and
        # nothing is read then. A line entered before it came is none
        # for it wherever it was typed.
        shown = self._console.asked_for()
        if shown is None and not self._console.interactive:
            # Not typed: a line of a file was read before the question
            # was put, and is the prompt it was written as
            early = "that line came before the question could be read"
            self._page.note("chat", f"{early}, it is not taken for the answer")
            return False
        if shown is None or shown < self._too_soon():
            self._page.note("chat", EARLY)
            return True
        # Over before the next line is read, and before its answer wakes
        # the thread that puts the next question: that one must stay
        if not (self._let_go(question) and question.answer(line)):
            # Given up on meanwhile: the line was typed for it, and is
            # no answer to what is asked now
            question.left = ""
            self._page.note("chat", LATE)
        return True

    def _too_soon(self) -> float:
        """The seconds within which a line that is entered was not typed
        for what is before the user, see TOO_SOON: none where the lines
        are not typed, each is there for what comes next."""
        if not self._console.interactive:
            return 0.0
        return SEEN_TOO_SOON if self._console.sees_typing else TOO_SOON

    def _for_one_gone(self, went: Question | None, line: str) -> bool:
        """Whether a line that answers no question was typed for the
        one that was let go of before it, see meant_after: it is then
        said and dropped. A y typed for a question that was given up on
        in that moment is no prompt, nor is the second of two that were
        typed for one. Nothing is said of a line with nothing on it,
        which is no prompt anyway."""
        if went is None or not line.strip():
            return False
        if not went.meant_after(line, self._too_soon()):
            return False
        self._page.note("chat", LATE)
        return True

    def _let_go(self, question: Question) -> bool:
        """No longer ask a question, whether it was the one being asked:
        not when another has been put since, which stays."""
        with self._putting:
            if self._question is not question:
                return False
            self._question = None
            question.gone(self._console.typed())
            self._went = question
            self._console.ask(None)
            return True

    def line_dropped(self) -> None:
        """Ctrl-C dropped the line being typed, where no turn runs for
        it to interrupt. What was typed of that line for a question that
        went is gone with it, and the question that waits is left
        without an answer, which refuses what it asks: that one alone,
        what waits to be put after it is still put. Not for the handler
        of a signal, see give_up."""
        with self._putting:
            question, went = self._question, self._went
        if went:
            went.left = ""
        if question:
            question.answer(None)

    def give_up(self, replaced: bool = False) -> None:
        """Leave the question that waits without an answer, and what
        claude asked that waits to be put (see attend): the user left or
        interrupted the turn. Let go of here, for what is written next to
        come under the usual prompt. Replaced, the chat puts a question of
        its own in its place, which the user has not seen yet: what they
        type until it is put was typed for this one, see
        Question.watched. Not for the handler of a signal: a question is
        answered under a lock the thread it interrupts may hold."""
        # Counted and looked at as one, as a question is put (see _put):
        # one being put meanwhile is either not put or let go of here
        with self._putting:
            self._given_up += 1
            question = self._question
        if question:
            if replaced:
                question.watched = math.inf
            question.answer(None)
            self._let_go(question)

    def look_back(self) -> float | None:
        """Look at what is typed for the question that went, once it is
        watched no longer (see Question.watched): a line begun by then
        was typed for it. The seconds until then, none when there is
        nothing to look at, or nothing until the next question is put,
        which looks at it then (see ask). For the thread that puts the
        questions, between two of them."""
        with self._putting:
            went = self._went
            if went is None or went.went is None or self._question is not None:
                return None
            left = went.went + went.watched - time.monotonic()
            if not went.watched or math.isinf(left):
                return None
            if left > 0:
                return left
            went.typed_for(self._console.typed())
            return None

    @property
    def given_up(self) -> int:
        """How often what was asked was given up on, to tell what was
        asked before the last time, see attend."""
        return self._given_up

    def attend(
        self, asked_at: int | None, unanswered: Unanswered | None = None
    ) -> bool:
        """Turn to what was asked when given_up was as said, none for
        what the chat asks itself, and with what claude asked, see
        Unanswered. Whether it is still to be put: not what claude asked
        of a turn that was interrupted since, nor what it withdrew, nor
        anything once nobody is left to ask."""
        self._attended = asked_at
        self._unanswered = unanswered
        return self._wanted()

    def _withdrawn(self) -> bool:
        """Whether claude withdrew what is attended to."""
        unanswered = self._unanswered
        return unanswered is not None and unanswered.withdrawn.is_set()

    def _wanted(self) -> bool:
        attended = self._attended in (None, self._given_up)
        return not self._gone() and not self._withdrawn() and attended

    def ask(
        self,
        prompt: str,
        style: Style = PLAIN,
        typed_since: bool = False,
        about: About | None = None,
        stays: bool = True,
        over: Over | None = None,
    ) -> str | None:
        """Put a question to the user and wait for what they say, none
        for no answer. In a style where there is colour, for a question
        that must not be missed. None without a word when it is no longer
        wanted, see attend. Typed since, its answer is a line typed once
        the question came: where what is typed is not seen until it is
        entered (see sees_typing of Console), the first line entered then
        may have been typed before, so a line is asked for first, any,
        and the answer is the one after it. About says the rows written
        with it, of what it asks about and how many more wait to be asked
        after it, see Console.ask: header lines no wider than a row each,
        as Page.above_prompt and Page.header lay them out. Without it, the
        row that says how many more wait, when any do. Asked again while
        it waits, and written again when they changed, see _waited. They
        stay above the line that answers it unless told, see Question of
        console.py. Over says how it went once it was let go of, whatever
        became of it, see _over."""
        console = self._console
        rows = about or self._waiting
        if typed_since and console.interactive and not console.sees_typing:
            self._page.note("chat", UNSEEN)
            first = self._put(ENTER_FIRST, style, rows, stays, self._over)
            if first is None:
                return None
            if first.strip():
                self._page.note("chat", NOT_SINCE)
        return self._put(prompt, style, rows, stays, over or self._over)

    def _waiting(self, behind: int) -> list[str]:
        """The rows of a question that has none of its own: how many more
        wait to be asked after it, see waiting_rows."""
        return waiting_rows(self._page, behind, THIS_ONE)

    def _over(self, question: Question) -> None:
        """Say how a question went that says nothing of it itself, see
        ask: that claude withdrew it."""
        if question.withdrawn:
            self._page.note("chat", WITHDRAWN)

    def _put(
        self, prompt: str, style: Style, about: About, stays: bool, over: Over
    ) -> str | None:
        """Put one question and wait for what is said to it, see ask."""
        if not self._wanted():
            return None
        shown = as_prompt(prompt, style if self._page.layout.colour else PLAIN)
        question = Question(stale=self._console.typed())
        earlier = False
        with self._putting:
            went = self._went
            if went is not None and went.watched:
                # What is typed as this one is put was begun while the one
                # that went was watched, unless it was being typed before
                earlier = went.typed_for(question.stale)
        if question.stale.strip():
            # It is written again after the question, where it looks like
            # the answer
            dropped = "drop it (Ctrl-U) first"
            said = f"{NOT_IT}, enter it or {dropped}"
            if earlier:
                said = f"{FOR_EARLIER}, {dropped}"
            self._page.say([labelled("chat", said)])
        rows = list(about(self.behind()))
        with self._putting:
            # Asked again as it is put: what was asked may have been given
            # up on or withdrawn while it was made, and a y must not allow
            # a call of a turn the user stopped
            if not self._wanted():
                return None
            self._question = question
            self._console.ask(shown, rows, stays)
        try:
            self._console.bell()
            self._on_ask()
            self._waited(question, about, rows)
        finally:
            # Unless answered by a line, or given up on, which have let go
            # of it. Whatever went wrong: the usual prompt is back, and how
            # it went is said
            self._let_go(question)
            over(question)
        self._page.touched()
        return question.said

    def _waited(self, question: Question, about: About, rows: list[str]) -> None:
        """Wait for a question to be answered, or no longer asked. Its
        rows are looked at meanwhile, and written again when they say
        otherwise, see Console.set_about: laid out again for a terminal
        that was made wider or narrower, or more or fewer waiting to be
        asked after it."""
        while not question.answered.wait(LOOK_EVERY):
            if self._gone():
                return
            if self._withdrawn() and question.answer(None):
                # Gone without the user: what they begin in the moment
                # after it may be for it, see look_back. Said once it is
                # let go of, see _over
                question.watched = self._too_soon()
                question.withdrawn = True
                return
            now = list(about(self.behind()))
            if now != rows:
                rows = now
                with self._putting:
                    # Not once a line let go of it, the usual prompt
                    # is back
                    if self._question is question:
                        self._console.set_about(rows)

    def puts(self, request: dict) -> bool:
        """Whether what claude asks is put to the user when its turn
        comes: not a call of a tool they allowed until the session ends,
        which is allowed unasked, see _permission."""
        return clean(request.get("tool_name", "?")) not in self._allowed

    def decide(self, request: dict) -> dict:
        """What claude is told about a tool it asks to use."""
        tool = clean(request.get("tool_name", "?"))
        given = request.get("input")
        tool_input = given if isinstance(given, dict) else {}
        if tool == "AskUserQuestion":
            return self._questions(tool_input)
        return self._permission(tool, tool_input, _suggested_rule(request))

    def _reviewed(self, tool: str, tool_input: dict) -> list[str] | None:
        """Show the call that is asked about, whole, on the rows above the
        question (see Page.put_about), which names none of it: all it
        would be made with, the diff of an edit, the arguments of a tool,
        the plan claude wants to act on. What claude asks for is its to
        write, and is written as its word is, under the gutter (see
        Page.said): the lines of a call under the line that says they
        are, a plan as a reply. What the transcript told of the call is
        not relied on for it, a line of a subagent's can come after the
        question. What the question says of it again on the rows written
        with it, see _shown. None when it was not shown, too long to be
        read (see MOST_ASKED_ROWS), which is said instead."""
        name = asked_name(tool)
        if waiting_size(tool_input, MOST_ASKED_HELD) > MOST_ASKED_HELD:
            self._too_long(name, "")
            return None
        plan = tool_input.get("plan")
        if tool == "ExitPlanMode" and isinstance(plan, str):
            return self._planned(tool, tool_input, plan)
        details, rest = call_parts(tool, tool_input, self._project_dir)
        rest, unseen = _apart(rest, tool_input)
        if self._too_much(name, details, rest):
            return None
        # On one line: a name is claude's to give, and what followed a
        # line break in it would read as a line of the chat's own
        label = _on_a_row(tool).lower()[:WHAT_WIDTH]
        # Of an Edit, what call_details tells of it has its diff, in
        # colour. Not the arguments it has besides, nor those of any other
        # tool, whatever they are named: one named diff would pass for the
        # diff, a line that is taken out for one that is put in
        diffed, plain = (details, rest) if tool == "Edit" else ([], details + rest)
        diff = self._page.said(diffed, diff_style)
        said = [*diff, *self._page.said(plain), *self._flagged(label, unseen)]
        first = (details or rest or [NO_ARGUMENTS])[0]
        return self._shown(name, label, "the call whole:", said, first)

    def _shown(
        self, name: str, label: str, heading: str, said: list[Shown], first: str
    ) -> list[str] | None:
        """Show what a question asks about under a heading, see
        Page.put_about, unless it is too long to be read (see
        MOST_ASKED_ROWS), which is said instead. What the question says
        of it again on the rows written with it (see ask): its first line,
        under the label, no more of it than a preview, nor than a row.
        None when it was not shown."""
        if not self._put_about(name, label, heading, said):
            return None
        return self._page.above_prompt([labelled(label, shortened(first))])

    def _put_about(
        self, name: str, label: str, heading: str, said: list[Shown]
    ) -> bool:
        """Show what a question asks about under a heading, see
        Page.put_about, unless it is too long to be read (see
        MOST_ASKED_ROWS), which is said instead. Whether it was shown."""
        if not self._readable(name, said):
            return False
        self._page.put_about(label, heading, said)
        return True

    def _readable(self, name: str, said: list[Shown]) -> bool:
        """Whether what a question asks about can be read before it is
        answered, see MOST_ASKED_ROWS. Said when it cannot."""
        chars = sum(map(len, said))
        if len(said) > MOST_ASKED_ROWS or chars > MOST_ASKED_CHARS:
            self._too_long(name, f" ({len(said):,} rows, {chars:,} characters)")
            return False
        return True

    def _too_much(self, name: str, *lines: Sequence[str]) -> bool:
        """Whether what a question asks about is too long to be read by
        its lines alone, before any is laid out in the rows it takes:
        the rows are no fewer than the lines, and hold no fewer
        characters. Said then, see _too_long. A call of two million
        lines took seconds and hundreds of megabytes to lay out, on the
        thread that puts every question, only to be refused."""
        count = sum(map(len, lines))
        chars = sum(len(line) for some in lines for line in some)
        if count <= MOST_ASKED_ROWS and chars <= MOST_ASKED_CHARS:
            return False
        counted = f"{count:,} line{'' if count == 1 else 's'}"
        self._too_long(name, f" ({counted}, {chars:,} characters)")
        return True

    def _too_long(self, name: str, size: str) -> None:
        """Say that what claude asks of the tool of a name is refused
        unasked, as too long to be read: no question is put for it, and
        the user answers none, so as many of these come as claude asks
        (see Page.put_told)."""
        said = f"REFUSED {name} unasked: what it asks is {TOO_LONG}{size}"
        self._page.note_told("chat", said)

    def _planned(self, tool: str, tool_input: dict, plan: str) -> list[str] | None:
        """Show the plan claude asks to go ahead with as a reply, and the
        other arguments of its call, which a yes allows as well: those
        that grant what the plan needs (allowedPrompts) among them, and
        what does not show in any, the plan too, which its reply leaves
        out. Its first line is what the question says of it. See
        _reviewed."""
        width, colour = self._page.said_width, self._page.layout.colour
        name = asked_name(tool)
        laid = reply_lines_within(
            plan, width, colour, MOST_ASKED_ROWS, MOST_ASKED_CHARS
        )
        if laid is None:
            # Not laid out to its end to say how long it is
            self._too_long(name, "")
            return None
        shown = [*self._page.replied(laid), BLANK]
        whole = call_whole(tool, tool_input, self._project_dir, ("plan",))
        besides, unseen = _apart(whole, tool_input)
        if self._too_much(name, besides):
            return None
        if besides:
            heading = labelled("plan", "what else a yes allows with it:")
            shown += [*self._page.header([heading]), *self._page.said(besides)]
        shown += self._flagged("plan", unseen)
        heading = "what claude asks to go ahead with:"
        first = next((line for line in clean(plan).splitlines() if line.strip()), "")
        return self._shown(name, "plan", heading, shown, first)

    def _flagged(self, label: str, said: list[str]) -> list[Shown]:
        """What the launcher says of a call as header lines under a
        label, in the style of what is wrong: that some of it does not
        show, see _apart."""
        return self._page.header([labelled(label, line) for line in said], ALERT)

    def _permission(
        self, tool: str, tool_input: dict, rule: tuple[str, dict] | None
    ) -> dict:
        """Ask whether a tool may be used as claude wants to. Anything
        but a yes or an always refuses, no answer too. Always takes the
        rule claude suggests, for this session, or without one the whole
        tool, which the chat then remembers itself. The question names
        the tool alone (see asked_name), and that a file it writes is
        outside the project, which the launcher says: the call is above
        it (see _reviewed), its first line and what always allows, in
        full, on the rows written with the question. One too long to be
        read is refused unasked. Its answer is a line typed once it came,
        see ask: a y typed before would allow what was never read."""
        allowed = {"behavior": "allow", "updatedInput": tool_input}
        if tool in self._allowed:
            # Given back unasked as claude gave it, no larger than one that
            # is asked about: what waits to be said to claude is bounded
            if waiting_size(tool_input, MOST_ASKED_HELD) > MOST_ASKED_HELD:
                self._too_long(asked_name(tool), "")
                return TOO_LONG_REFUSED
            return allowed
        called = self._reviewed(tool, tool_input)
        if called is None:
            return TOO_LONG_REFUSED
        always, rule = self._always(tool, rule)
        path = file_path(tool_input)
        flag = ""
        if tool in FILE_TOOLS and path is not None:
            flag = outside_flag(path, self._project_dir, None)
        prompt = CALL_PROMPT.format(name=asked_name(tool), flag=flag)
        rows = [*called, *always]
        typed = self.ask(
            prompt,
            typed_since=True,
            about=lambda behind: [*rows, *self._waiting(behind)],
        )
        answer = typed.strip().lower() if typed is not None else ""
        if answer in ALWAYS and rule:
            return {**allowed, "updatedPermissions": [rule[1]]}
        if answer in ALWAYS:
            self._allowed.add(tool)
            return allowed
        return allowed if said_yes(typed) else REFUSED

    def _always(
        self, tool: str, rule: tuple[str, dict] | None
    ) -> tuple[list[Shown], tuple[str, dict] | None]:
        """What always allows, as the rows that say it with the question,
        and the rule it then takes: the one claude suggests, none for
        the whole tool. The whole tool too where the rule takes more
        rows to say than MOST_RULE_ROWS at this width, it is not offered
        then. The name is on one line and no longer than a name: it is
        claude's to give."""
        if rule is not None:
            rows = self._always_said(rule[0])
            if len(rows) <= MOST_RULE_ROWS:
                return rows, rule
        name = _on_a_row(tool).lower()[:NAME_WIDTH]
        return self._always_said(f"every call of {name}"), None

    def _always_said(self, scope: str) -> list[Shown]:
        """The rows that say what always allows, see _always."""
        return self._page.header(
            [labelled("chat", f"a: not asked again in this session for {scope}")]
        )

    def _questions(self, tool_input: dict) -> dict:
        """Put the questions claude has for the user, each with its
        options, or the bounds of the quantity it asks for (see Bounds),
        and give it the answers. A question and its options are claude's
        to write, and are written as its word is (see _reviewed) on the
        rows written with its prompt, and kept in the scroll with how it
        went, see QuestionRows. Each says its place among them, and each
        answer is said back as it is taken. All are refused once one is
        too long to be read, see MOST_ASKED_ROWS, or one is not answered.
        Refused where it asks none: allowed, all it was given would be
        given back unasked."""
        asked = tool_input.get("questions")
        questions = (
            [q for q in asked if isinstance(q, dict)] if isinstance(asked, list) else []
        )
        answers = {}
        name = asked_name("AskUserQuestion")
        if waiting_size(tool_input, MOST_ASKED_HELD) > MOST_ASKED_HELD:
            self._too_long(name, "")
            return TOO_LONG_REFUSED
        for place, question in enumerate(questions, 1):
            asks = Asks.given(question, place, len(questions))
            rows = self._asked_shown(name, asks)
            if rows is None:
                return TOO_LONG_REFUSED
            typed = self._answer_to(asks, rows)
            if typed is None:
                return REFUSED
            answers[asks.text] = asks.answer(typed)
        if not answers:
            return NOTHING_ASKED
        return {"behavior": "allow", "updatedInput": {**tool_input, "answers": answers}}

    def _answer_to(self, asks: Asks, rows: QuestionRows) -> str | None:
        """The line that answers a question claude asks, none for no
        answer. A number typed outside its bounds is not sent: it is said
        (see QuestionRows.over) and the question is asked again."""
        while True:
            typed = self.ask(
                asks.prompt, about=rows.now, stays=rows.stays, over=rows.over
            )
            if typed is None or not asks.breaks(typed):
                return typed

    def _asked_shown(self, name: str, asks: Asks) -> QuestionRows | None:
        """What shows a question claude asks whole, see QuestionRows.
        None when it is too long to be read, which is said instead (see
        _readable)."""
        width = self._page.width
        lines = asks.lines(self._page.said_width)
        if self._too_much(name, lines):
            return None
        said = self._page.said(lines)
        if not self._readable(name, said):
            return None
        rows = QuestionRows(self._page, asks, (width, said))
        if not self._page.redrawn or not rows.fits(self.behind()):
            # Whole right above the prompt where nothing is written again
            # in its place, and above the rows that say how much more of
            # it there is, see QuestionRows
            rows.copy()
        return rows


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
