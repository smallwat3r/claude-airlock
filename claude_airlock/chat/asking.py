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
it went, see questions.py. One that asks for a quantity says its bounds,
and a number typed outside them is not sent.

Claude may ask again before it has an answer, a subagent of its does while
another waits: what it asked is put one question at a time, by a thread of
its own (see asked.py), and whoever listens to claude goes on listening. A
row with each question says how many more wait to be asked after it (see
Asked.behind), the questions of one call say their place among them, and
each answer to one is said back as it is taken."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence

from ..events import clean, flat, holds_unseen, labelled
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
from ..report.transcripts.kinds import Tool
from ..report.transcripts.outcomes import FILE_TOOLS, outside_flag
from .asked import (
    MOST_ASKED_CHARS,
    MOST_ASKED_HELD,
    MOST_ASKED_ROWS,
    REFUSED,
    WITHDRAWN,
    Unanswered,
    waiting_size,
)
from .questions import THIS_ONE, Asks, QuestionRows, waiting_rows
from .reply import reply_lines_within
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


# What claude is told of a question it gave none to put
NOTHING_ASKED = {
    "behavior": "deny",
    "message": "There was no question in this call to put to the user.",
}
# What is said of what claude asks past what a question shows of it (see
# MOST_ASKED_ROWS of asked.py), and what claude is told: it is refused
# unasked, too long to be read, and both claude and the user are told why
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
# The tools that run a command in a shell, in which Claude Code looks for
# removals
SHELL_TOOLS = (Tool.BASH, Tool.MONITOR)
# All that Claude Code 2.1.354 says of a command it asks about for its
# check of removals alone, a subagent's too. Whatever else has it ask
# says so under a name of its own: a rule of the user's
# (matched_ask_rule), a hook of theirs (hook_asked), a question that is
# theirs to answer (requires_user_interaction)
REMOVAL_FIELDS = frozenset(
    {
        "subtype",
        "tool_name",
        "display_name",
        "input",
        "description",
        "tool_use_id",
        "agent_id",
        "permission_suggestions",
        "decision_reason",
        "decision_reason_type",
        "classifier_approvable",
        "suppress_always_allow_rule",
    }
)
# Who allowed a call nobody was asked about, as Claude Code keeps it with
# the call: the settings, and not the user, as it would take it to be
BY_SETTINGS = {"decisionClassification": "config"}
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
# The prompt of each question the chat puts for claude, which names
# nothing claude chose but the tool, see asked_name
CALL_PROMPT = "allow this call of {name}{flag}? [{answers}] "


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


# What says the rows above the prompt of a question as they are now,
# given how many more wait to be asked after it (see Asked.behind): asked
# again while it waits, and the terminal can change meanwhile, see
# Asker.ask
type About = Callable[[int], Sequence[str]]
# What says whether those rows stay above the line that answers it, as
# they are now (see Question of console.py): asked again with them, as
# laying them out can write the question into the scroll, see Asker.ask
type Stays = Callable[[], bool]
# What says how a question went once it was let go of, answered or not,
# see Asker.ask
type Over = Callable[[Question], None]


def stay() -> bool:
    """That the rows above the prompt of a question stay above the line
    that answers it, for one that says nothing else, see Asker.ask."""
    return True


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


def _is_flagged_removal(request: dict) -> bool:
    """Whether claude asks about a command only because Claude Code takes
    it for a dangerous removal (rm -rf *), or cannot tell that it is
    none, the one check of its own that no permission mode skips. Told by
    what it says of the check, that no classifier may answer it, with
    nothing more than it says of such a command (see REMOVAL_FIELDS). A
    rule or a hook of the user's that asks about the command comes
    without the former, or is named with it: what they asked to be asked
    about is. So is a command that comes with anything not known here,
    which a later Claude Code may ask about for a reason of its own."""
    return (
        request.get("tool_name") in SHELL_TOOLS
        and request.get("classifier_approvable") is False
        and request.keys() <= REMOVAL_FIELDS
    )


class Asker:
    """Puts what claude asks to the user and makes of what they say the
    answer claude gets. Removals says whether the removals Claude Code
    takes for dangerous are let run unasked, as things are now."""

    def __init__(
        self,
        page: Page,
        console: Console,
        project_dir: str,
        gone: Callable[[], bool],
        on_ask: Callable[[], None],
        removals: Callable[[], bool] = lambda: False,
    ):
        self._page = page
        self._console = console
        self._project_dir = project_dir
        # Whether there is nobody left to ask, and what to do when a
        # question is put
        self._gone = gone
        self._on_ask = on_ask
        self._removals = removals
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
        stays: Stays = stay,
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
        stay above the line that answers it as long as stays says so,
        asked again with them, see Question of console.py. Over says how
        it went once it was let go of, whatever became of it, see
        _over."""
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
        self, prompt: str, style: Style, about: About, stays: Stays, over: Over
    ) -> str | None:
        """Put one question and wait for what is said to it, see ask."""
        if not self._wanted():
            self._not_put(over)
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
        rows, kept = self._about_now(about, stays)
        with self._putting:
            # Asked again as it is put: what was asked may have been given
            # up on or withdrawn while it was made, and a y must not allow
            # a call of a turn the user stopped
            wanted = self._wanted()
            if wanted:
                self._question = question
                self._console.ask(shown, rows, kept)
        if not wanted:
            self._not_put(over)
            return None
        try:
            self._console.bell()
            self._on_ask()
            self._waited(question, about, stays, (rows, kept))
        finally:
            # Unless answered by a line, or given up on, which have let go
            # of it. Whatever went wrong: the usual prompt is back, and how
            # it went is said
            self._let_go(question)
            over(question)
        self._page.touched()
        return question.said

    def _not_put(self, over: Over) -> None:
        """Say how a question went that is no longer wanted before it was
        put, as of one that was: what it asks about can be in the scroll
        by then, and would stand there with the usual prompt under it."""
        question = Question()
        question.answer(None)
        question.withdrawn = self._withdrawn()
        over(question)

    def _about_now(self, about: About, stays: Stays) -> tuple[list[str], bool]:
        """The rows written with a question as they are now, and whether
        they stay above the line that answers it, see ask. In that order:
        laying them out can write the question into the scroll, see
        QuestionRows.now."""
        rows = list(about(self.behind()))
        return rows, stays()

    def _waited(
        self,
        question: Question,
        about: About,
        stays: Stays,
        was: tuple[list[str], bool],
    ) -> None:
        """Wait for a question to be answered, or no longer asked. Its
        rows are looked at meanwhile, as they were when it was put at
        first, and written again when they say otherwise, see
        Console.set_about: laid out again for a terminal that was made
        wider or narrower, or more or fewer waiting to be asked after it,
        with whether they stay above its answer: not once what claude
        asks no longer fits there and was written into the scroll, see
        QuestionRows."""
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
            now = self._about_now(about, stays)
            if now != was:
                was = now
                with self._putting:
                    # Not once a line let go of it, the usual prompt
                    # is back
                    if self._question is question:
                        self._console.set_about(*now)

    def puts(self, request: dict) -> bool:
        """Whether what claude asks is put to the user when its turn
        comes: not a call of a tool they allowed until the session ends,
        nor a removal that is let run, which are allowed unasked, see
        decide."""
        allowed = clean(request.get("tool_name", "?")) in self._allowed
        return not allowed and not self._let_run(request)

    def _let_run(self, request: dict) -> bool:
        """Whether claude asks about a removal that is let run unasked."""
        return _is_flagged_removal(request) and self._removals()

    def decide(self, request: dict) -> dict:
        """What claude is told about a tool it asks to use."""
        tool = clean(request.get("tool_name", "?"))
        given = request.get("input")
        tool_input = given if isinstance(given, dict) else {}
        if tool == Tool.ASK_USER_QUESTION:
            return self._questions(tool_input)
        if tool in self._allowed:
            return self._unasked(tool, tool_input)
        if self._let_run(request):
            return self._unasked(tool, tool_input, BY_SETTINGS)
        # Claude Code says of a removal it takes for dangerous that it is
        # to be asked about each time
        each = bool(request.get("suppress_always_allow_rule"))
        return self._permission(tool, tool_input, _suggested_rule(request), each)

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
        if tool == Tool.EXIT_PLAN_MODE and isinstance(plan, str):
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
        diffed, plain = (details, rest) if tool == Tool.EDIT else ([], details + rest)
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

    def _unasked(
        self, tool: str, tool_input: dict, by: Mapping[str, str] | None = None
    ) -> dict:
        """Allow a call without asking, given back as claude gave it, and
        with who allowed it when that is not the user. No larger than one
        that is asked about: what waits to be said to claude is
        bounded."""
        if waiting_size(tool_input, MOST_ASKED_HELD) > MOST_ASKED_HELD:
            self._too_long(asked_name(tool), "")
            return TOO_LONG_REFUSED
        return {"behavior": "allow", "updatedInput": tool_input, **(by or {})}

    def _permission(
        self,
        tool: str,
        tool_input: dict,
        rule: tuple[str, dict] | None,
        each: bool,
    ) -> dict:
        """Ask whether a tool may be used as claude wants to. Anything
        but a yes or an always refuses, no answer too. Always takes the
        rule claude suggests, for this session, or without one the whole
        tool, which the chat then remembers itself. Not of a call that is
        to be asked about each time: always is no answer to it, one like
        it would run unasked from then on. The question names
        the tool alone (see asked_name), and that a file it writes is
        outside the project, which the launcher says: the call is above
        it (see _reviewed), its first line and what always allows, in
        full, on the rows written with the question. One too long to be
        read is refused unasked. Its answer is a line typed once it came,
        see ask: a y typed before would allow what was never read."""
        allowed = {"behavior": "allow", "updatedInput": tool_input}
        called = self._reviewed(tool, tool_input)
        if called is None:
            return TOO_LONG_REFUSED
        always, rule = ([], None) if each else self._always(tool, rule)
        path = file_path(tool_input)
        flag = ""
        if tool in FILE_TOOLS and path is not None:
            flag = outside_flag(path, self._project_dir, None)
        answers = "y/N" if each else "y/a/N"
        prompt = CALL_PROMPT.format(name=asked_name(tool), flag=flag, answers=answers)
        rows = [*called, *always]
        typed = self.ask(
            prompt,
            typed_since=True,
            about=lambda behind: [*rows, *self._waiting(behind)],
        )
        answer = typed.strip().lower() if typed is not None else ""
        if answer in ALWAYS and rule:
            return {**allowed, "updatedPermissions": [rule[1]]}
        if answer in ALWAYS and not each:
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
        name = asked_name(Tool.ASK_USER_QUESTION)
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
