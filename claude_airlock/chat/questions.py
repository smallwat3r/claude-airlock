"""The questions claude has for the user (AskUserQuestion), as the chat
shows them: what each asks and how it is answered (Asks), the bounds of a
quantity it asks for (Bounds), and the rows it is shown in above the
prompt while it waits and kept in the scroll with how it went
(QuestionRows). The asker puts them, see asking.py.

A question and its options are claude's to write, and are written as its
word is, under the gutter. Under each question the chat puts, claude's
or its own, a row says how many more wait to be asked after it, see
waiting_rows."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..events import flat, labelled
from ..report.brief import shortened
from ..report.layout import Shown
from .asked import MOST_ASKED_ROWS, WITHDRAWN
from .reply import wrapped
from .said import decimal, picked
from .terminal.page import Page

if TYPE_CHECKING:
    from .asking import Question

# The least room the text of a question or an option is wrapped to,
# however far in it starts
NARROWEST_TEXT = 20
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
# subagents and what the chat asks itself (see Asked.behind of
# asked.py), after this one, or after the last of the questions of a call
# that asks several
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
MORE_ROWS = "and {count} more {rows}: the question is whole above"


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
    whole is written into the scroll first, as soon as it has none, as
    it is put or while it waits, and the last of its rows above the
    prompt says how many more there are, whole above: they go with the
    answer. From then on they never show it whole, however much room it
    is given again. Anywhere else, where these rows are written once more
    with each prompt and never in their place, it is written into the
    scroll as it is put, see copy, and the rows are what heads it and its
    first row: it is whole right above. Under them, how many more wait to
    be asked when any do."""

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
        if self._copied or len(said) > room:
            # The rows say it is whole above: it is from now on
            self.copy()
            said = self._cut(said, room)
        return [*heading, *said, *under]

    def _cut(self, said: list[str], room: int) -> list[str]:
        """Its rows above the prompt once it is whole above: as many as
        there is room for, the last of them saying how many more there
        are. Never all of them, even where there is room: it would be
        shown twice."""
        kept = max(0, min(room, len(said)) - 1)
        count = len(said) - kept
        rows = "row" if count == 1 else "rows"
        more = MORE_ROWS.format(count=f"{count:,}", rows=rows)
        return [*said[:kept], *self._page.above_prompt([labelled(QUESTION, more)])]

    def fits(self, behind: int) -> bool:
        """Whether it has room above the prompt whole at a terminal, with
        so many more waiting to be asked after it, see now."""
        return len(self._said()) <= self._room(behind)

    def stays(self) -> bool:
        """Whether its rows stay above the line that answers it as they
        are now, see Question of console.py: at a terminal, where it is
        whole there and nowhere else. Asked again with them while it
        waits: once it is written into the scroll as it no longer fits
        (see now), they go with the answer."""
        return self._page.redrawn and not self._copied

    def _room(self, behind: int) -> int:
        """The rows it has room for above the prompt at a terminal, under
        what heads it and over how many more wait."""
        page = self._page
        heading = page.above_prompt([labelled(QUESTION, self._asks.heading)])
        under = waiting_rows(page, behind, self._asks.after)
        return page.question_room(self._asks.prompt) - len(heading) - len(under)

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
