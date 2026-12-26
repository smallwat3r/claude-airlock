"""The terminal of a chat: a line is read from the user while lines are
written for them to read.

One thread reads, the others write. What is written while a line is being
typed goes above it, in one of two ways:

At a terminal that takes escapes, the line being typed is erased, the new
lines are written in its place, and the prompt and what was typed are
written again under them. That one line is the only thing a chat ever
writes twice. What was typed is put back as a whole, with the cursor
where it was in it, as far as readline says where that is (see
Library.before_cursor): else at its end. What that is, the thread that
reads says, see between_keys.py.

Anywhere else, a shell buffer of Emacs or a pipe, nothing can be erased
and nothing has to be: what is being typed is not on the screen as far as
this process knows. The new lines start on a line of their own and the
prompt is written again after them. Not while a turn runs (see hold): a
prompt after each of its lines would stand among them, and a line can be
typed there without one. It is written once the turn is over.

The prompt of a line can have a head, lines above it as a shell's prompt
has (the status, see status.py), and above that the lines that say what
runs now, a turn and the subagents of claude, see set_working. At a
terminal it goes with the prompt, under what is written, is written
again in its place when it changes, and goes once a line is entered,
see _entered: the prompt of the next line has it. Anywhere else it is
written with the prompt of each line read, and once it changed under
what is written next, with the prompt: never for the change alone, see
_head_changed.
A question has rows of its own above it instead, which say what it asks
about, see ask: they go with its prompt everywhere, for nothing written
meanwhile to come between them.

A line the user typed is written again in a style of its own once it is
entered, for what they said to be found among what is written around it.
At a terminal that is in its place, in a file or a pipe it is written so
the first time. Not in a shell buffer of Emacs, which shows what was typed
itself.

At a terminal a line entered at the prompt while nothing runs is marked
as a shell marks a command, for the terminal to go from one to the next,
and its end once what came of it is over: the turn it started or the
command of the user's it ran says when, with how it went (see claim),
else the next prompt does. See marks.py.

Lines pasted together are one prompt. A terminal that marks a paste has
readline take it whole, what comes unmarked (a shell buffer of Emacs, a
terminal that does not mark one) is read with the line it came after, see
_with_paste. At a terminal a paste waits for Enter, to be typed on.

At a terminal the Tab key completes the names of commands and of files
(@src/main.py), and the lines typed are kept from one chat of a project to
the next, where readline is there to do both.

A line is read with GNU readline or with editline, whichever this Python
is made with, and the two differ in what the console has to go by: what
each does is libraries.py's, the console asks the one it reads with."""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import enum
import functools
import io
import os
import select
import sys
import termios
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import CodeType, FrameType
from typing import Concatenate, TextIO

from ...events import clean
from ...notice import said
from ...report.layout import PLAIN, Shown, Style, painted, terminal_size
from .between_keys import BetweenKeys
from .libraries import Library, this_library
from .marks import NO_MARKS, marks_for
from .resizing import taken_while_reading
from .screen import SGR, Prompt, as_written, cursor_back, erased, shown_typed

try:
    import readline
except ImportError:  # pragma: no cover, a Python built without it
    readline = None  # type: ignore[assignment]


# Lines of history kept from one chat to the next
HISTORY_LINES = 1000
# How many names are offered to complete a word with
NAMES_OFFERED = 200
# How long to wait for more of what was pasted after a line break, in
# seconds: a paste arrives at once, or in chunks close together, a line
# typed after the one entered never comes this soon
PASTE_WAIT = 0.05
# How long to wait for the rest once some of it came: Emacs sends a long
# input in bunches, and reads what processes write in between
PASTE_GAP = 0.3
# How much of a paste is read past the line entered, in bytes
PASTE_LIMIT = 1 << 20
# What is written at a time with the console held, in lines and in
# characters, whole lines each time (see Console.write): whoever else
# writes waits no longer than that, the listener with its note that a
# turn is interrupted, the thread that reads at the end of a line, and a
# second Ctrl-C with either. A terminal, a shell buffer of Emacs most of
# all, takes its time with a great many lines
WRITTEN_LINES = 100
WRITTEN_CHARS = 1 << 16
# How long what is written waits for readline to say it has written the
# prompt, in seconds, see Console.write: a moment as a rule, the thread
# that reads waits for the GIL in between. Past it, it is written where
# the prompt may already be, as it would be without the wait
PROMPT_WAIT = 1.0
# How often the terminal is looked at meanwhile, in seconds, for a library
# that does not say so, see Console._await_prompt
PROMPT_POLL = 0.002


def _read_whatever_comes(stream: TextIO) -> None:
    """Have what is read from the input and is no text in its encoding
    read all the same, each such byte as the character that stands for
    one that could not be (U+FFFD), which shows in the line. It would
    else be raised, in every locale but C: a file of prompts kept in
    another encoding, or a terminal set to one, would end the chat
    where it stands, and the session with it. A stream that was read
    from cannot be set so: only a chat before this one has by then, the
    one of a session that was resumed, which has set it."""
    if isinstance(stream, io.TextIOWrapper) and stream.errors != "replace":
        with contextlib.suppress(io.UnsupportedOperation):
            stream.reconfigure(errors="replace")


def takes_escapes(out: TextIO, environ: Mapping[str, str]) -> bool:
    """Whether what is written to out goes to a terminal that acts on the
    escapes and control characters written to it, by what the
    environment says of it. Not a file, nor a shell buffer of Emacs,
    which says it is dumb, and shows them as text."""
    return out.isatty() and environ.get("TERM", "dumb") != "dumb"


def clipboard_escape(text: str) -> str:
    """What asks a terminal to put a text on the clipboard: OSC 52, the
    text in base64, which no character of it can end early, ended as a
    string is."""
    encoded = base64.b64encode(text.encode()).decode("ascii")
    return f"\x1b]52;c;{encoded}\x1b\\"


def completions(word: str, first: bool, commands: list[str], root: str) -> list[str]:
    """What a word being typed may become: a command when it starts the
    line with a slash, a file of the project after an @. Directories end
    with a slash, to be gone into. The names are a session's to choose,
    and readline writes them to the terminal as they are: one with
    anything in it that is not shown as it is (see clean) is passed over.
    So is what a link leads to outside the project, a session has nothing
    else mounted there and could have made the link. No more than
    NAMES_OFFERED are looked for, a directory is the session's to fill:
    in the order it lists them, then sorted."""
    if first and word.startswith("/"):
        return sorted(name for name in commands if name.startswith(word))
    if not word.startswith("@"):
        return []
    typed = word[1:]
    directory, _, start = typed.rpartition("/")
    place = os.path.realpath(os.path.join(root, directory))
    real_root = os.path.realpath(root)
    if os.path.commonpath([real_root, place]) != real_root:
        return []
    names: list[str] = []
    try:
        with os.scandir(place) as entries:
            for entry in entries:
                name = entry.name
                if not name.startswith(start) or (name.startswith(".") and not start):
                    continue
                if clean(name) != name or "\n" in name or "\t" in name:
                    continue
                names.append(name)
                if len(names) >= NAMES_OFFERED:
                    break
    except OSError:
        return []
    found = []
    for name in sorted(names):
        ending = "/" if os.path.isdir(os.path.join(place, name)) else ""
        found.append("@" + (f"{directory}/" if directory else "") + name + ending)
    return found


# The code readline runs of a console within the wait for a line, where
# what is raised is dropped: that of each _readline_hook
_HOOKS: set[CodeType] = set()


def _readline_hook[**P, R](
    hook: Callable[Concatenate[Console, P], R],
) -> Callable[Concatenate[Console, P], R]:
    """What readline calls of a console within the wait for a line (Tab
    completion, the prompt written), which is not interrupted while it
    runs: readline drops what is raised there, and the line could then no
    longer be interrupted, see Console.interrupt. Once it is done, the
    line is ended for a Ctrl-C that came meanwhile, see
    _end_for_interrupt. What runs it is known by its code, see
    _in_readline_hook."""

    def hooked(console: Console, *args: P.args, **kwargs: P.kwargs) -> R:
        console._waiting = False
        try:
            return hook(console, *args, **kwargs)
        finally:
            console._waiting = True
            console._end_for_interrupt()

    _HOOKS.add(hooked.__code__)
    return functools.wraps(hook)(hooked)


def _in_readline_hook(frame: FrameType | None) -> bool:
    """Whether a signal came within a readline hook, see _readline_hook:
    in it or in what it calls, _end_for_interrupt among them once the
    line is waited for again. What is raised there is dropped."""
    while frame is not None:
        if frame.f_code in _HOOKS:
            return True
        frame = frame.f_back
    return False


class Wait(enum.Enum):
    """How far the line being read is: none is, its prompt was given to
    readline and is not on the screen yet, or it is and what is written
    goes above it."""

    IDLE = enum.auto()
    ENTERING = enum.auto()
    READING = enum.auto()


class Marked(enum.Enum):
    """Where what came of the line marked last as a command is, see
    marks.py: over, or not, and then whether the next prompt says it is
    over, or what the line started, which claimed it, see Console.claim."""

    OVER = enum.auto()
    OPEN = enum.auto()
    CLAIMED = enum.auto()


@dataclass(frozen=True)
class Prompting:
    """The line being read as far as it is, with its prompt: one value,
    a line is not about to be read and being read at once, and a prompt
    is of one or the other."""

    wait: Wait = Wait.IDLE
    prompt: str = ""

    def of(self, wait: Wait) -> str | None:
        """Its prompt when it is that far, none when it is not."""
        return self.prompt if self.wait is wait else None


@dataclass(frozen=True)
class Question:
    """A question that takes the place of the usual prompt: what it
    asks, the rows above it that say what about, and since when it is
    before the user, as the prompt of a line being read. None while it is
    not: no answer can be read then, and another question starts without
    one. The same question whenever it came.

    Whether its rows stay above the line that answers it once that is
    entered, at a terminal: those of a call, which say what the answer
    allowed, and those of a question claude asks that are all of it, its
    one copy. Not those that say again what was written into the scroll
    above whole: they go, as the head of a prompt does."""

    prompt: str
    about: tuple[str, ...] = ()
    stays: bool = True
    since: float | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Typed:
    """What is typed of the line being read, as it is on the screen, and
    how much of it is before the cursor."""

    line: str = ""
    before: str = ""


class Console:
    """Where a chat reads its lines and writes its own: to out, the
    standard output unless given, as wide as columns says, the terminal
    unless given."""

    def __init__(
        self,
        root: str,
        history: str | None = None,
        sent: Style = PLAIN,
        out: TextIO | None = None,
        columns: Callable[[], int] | None = None,
    ):
        self._lock = threading.Lock()
        # Told when readline has written the prompt of the line it was
        # about to read, or the line ended before it did, see write
        self._prompt_written = threading.Condition(self._lock)
        self._given_out = out
        # How many columns what is written to has, and how many rows, as
        # the terminal says now, see terminal_size
        self.columns = columns or (lambda: terminal_size(self._out).columns)
        self.height: Callable[[], int] = lambda: terminal_size(self._out).lines
        # The style of a line once it is entered, none for as it was typed
        self._sent = sent
        # The line being read, as far as it is, see Prompting: had and
        # set through _reading and _entering, its prompt at each stage
        self._prompting = Prompting()
        # The question that is read with instead of the prompt asked
        # for, see ask and Question, when it came set through _asked_at.
        # And the prompt asked for, to go back to
        self._question: Question | None = None
        self._usual = ""
        # Whether readline says when it has written the prompt of a line
        # it is about to read
        self._hooked = False
        # Whether the prompt of the line being read may not be on the
        # screen yet, of a library that does not say, see _await_prompt
        self._unconfirmed = False
        # What the next line read starts with, the start of a paste
        self._filled = ""
        # What the line being read starts with that readline does not
        # have, see _prompt_set: editline cannot be given the start of one
        self._begun = ""
        # What looks at what is typed of it, and what was typed when that
        # was last seen, see _seen
        self._between_keys = BetweenKeys()
        self._typed_last = Typed()
        # The lines above the prompt, and above those the ones that say
        # what runs now, see set_working. Whether the line being read
        # has them, and what is on the screen of it, head and prompt: at
        # a terminal what is erased, anywhere else the head last written
        self._head: list[str] = []
        self._working: list[str] = []
        self._headed = False
        self._shown = ""
        # Where nothing is erased: whether the prompt is held back, see
        # hold, and whether it is what was written last, the cursor after it
        self._held = False
        self._on_screen = False
        # Whether the thread that reads waits for a line with nothing of
        # the console held, whether Ctrl-C came for the line while it did
        # not, see interrupt, and whether readline was had to end the
        # line for it, see _end_for_interrupt
        self._waiting = False
        self._interrupted = False
        self._ended_for_interrupt = False
        # The line mode of the terminal, where a signal had it set back to
        # that while a line is read, to be set again once it ends, see
        # signalled
        self._cooked: list | None = None
        self.interactive = sys.stdin.isatty()
        # Whatever is typed or sent in, reading it is not what fails
        _read_whatever_comes(sys.stdin)
        # Whether what is written goes to a terminal that acts on the
        # escapes and control characters written to it
        self._escapes = self.interactive and takes_escapes(self._out, os.environ)
        # Whether the line being typed can be erased and written again
        self._redrawn = bool(readline and self._escapes)
        # What reads the lines at a terminal, see libraries.py
        self._library: Library = this_library()
        self._root = root
        self._history = history if self._redrawn else None
        # What the terminal is given of the lines entered at the prompt,
        # and where what came of the one marked last is
        self._marks = marks_for(os.environ) if self._redrawn else NO_MARKS
        self._marked = Marked.OVER
        # The commands a line can start with, see completions
        self.commands: list[str] = []
        self._offered: list[str] = []
        if self._redrawn:
            self._set_up()

    @property
    def _reading(self) -> str | None:
        """The prompt of the line being read, none while none is."""
        return self._prompting.of(Wait.READING)

    @_reading.setter
    def _reading(self, prompt: str | None) -> None:
        if prompt is not None:
            self._prompting = Prompting(Wait.READING, prompt)
        elif self._prompting.wait is Wait.READING:
            self._prompting = Prompting()

    @property
    def _entering(self) -> str | None:
        """The prompt of a line readline is about to read, none once it
        has written it."""
        return self._prompting.of(Wait.ENTERING)

    @_entering.setter
    def _entering(self, prompt: str | None) -> None:
        if prompt is not None:
            self._prompting = Prompting(Wait.ENTERING, prompt)
        elif self._prompting.wait is Wait.ENTERING:
            self._prompting = Prompting()

    @property
    def _asked(self) -> str | None:
        """The prompt of the question asked, none without one."""
        return self._question.prompt if self._question else None

    @property
    def _asked_at(self) -> float | None:
        """When the question asked came before the user, none while it
        has not, or there is none."""
        return self._question.since if self._question else None

    @_asked_at.setter
    def _asked_at(self, since: float | None) -> None:
        if self._question is not None:
            self._question = dataclasses.replace(self._question, since=since)

    @property
    def _typed_on(self) -> bool:
        """Whether what was pasted can be the start of the next line
        read, for the user to type on: put into readline once it says it
        has written the prompt, or kept here for one that cannot be given
        it, see _prompt_set."""
        return self._hooked or (self._redrawn and self._library.keeps_start)

    @property
    def _out(self) -> TextIO:
        """Where lines are written: the standard output as it is when
        written to, unless another was given."""
        return self._given_out or sys.stdout

    def _say(self, text: str) -> None:
        """Write to the terminal, or raise UserLeft when it is gone."""
        said(self._out, text)

    def _set_up(self) -> None:
        readline.set_completer(self._complete)
        readline.set_completer_delims(" \t\n")
        for binding in self._library.bindings():
            readline.parse_and_bind(binding)
        # Not of a library that never calls it: a prompt waited for there
        # would never be the line that what is written goes above
        if self._library.calls_pre_input_hook and hasattr(
            readline, "set_pre_input_hook"
        ):
            readline.set_pre_input_hook(self._prompted)
            self._hooked = True
        if self._history:
            readline.set_history_length(HISTORY_LINES)
            # Not on top of those of the chat before this one, which a
            # resumed one follows in the same launcher
            readline.clear_history()
            with contextlib.suppress(OSError):
                readline.read_history_file(self._history)

    @_readline_hook
    def _complete(self, word: str, state: int) -> str | None:
        """Asked by readline for each of what a word may become in turn."""
        if state == 0:
            first = readline.get_begidx() == 0
            self._offered = completions(word, first, self.commands, self._root)
        return self._offered[state] if state < len(self._offered) else None

    def _end_for_interrupt(self) -> None:
        """Have readline end the line once the key it is at is done, or
        the next one where it is at none (the prompt just written), when
        Ctrl-C came while the chat's own code ran within the wait for it
        (Tab completion, see interrupt): the key would else be lost,
        readline does not see it. Raised once readline gives the line,
        see _typed. Where it cannot be had to (see Library.end_line), it
        comes with the next line."""
        if self._interrupted and self._library.end_line():
            self._ended_for_interrupt = True

    def signalled(self) -> None:
        """For the handler of a signal, Ctrl-C, ahead of what it does: of
        a library that sets the terminal back to its line mode as one
        comes (see Library.cooks_on_signal), have the terminal give each
        key as it comes and show none, as it reads them, for as long as
        the line is still read. Else what is typed is held by the
        terminal until Enter: it is shown as typed, written over by the
        lines above it, and the console has none of it, a y typed for a
        question that comes then taken for its answer. The line mode is
        set again once the line ends, see _typed."""
        if not (self._waiting and self._library.cooks_on_signal):
            return
        with contextlib.suppress(termios.error, OSError, ValueError):
            fd = sys.stdin.fileno()
            cooked = termios.tcgetattr(fd)
            if not cooked[3] & termios.ICANON:
                return
            keyed = list(cooked)
            keyed[3] &= ~(termios.ICANON | termios.ECHO | termios.ECHONL)
            keyed[6] = list(cooked[6])
            keyed[6][termios.VMIN] = 1
            keyed[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, keyed)
            self._cooked = cooked

    def _cooked_again(self) -> None:
        """Set the line mode of the terminal again where signalled had it
        give each key: the library believes it is so, and leaves it. At
        once, not once what was written has gone out, which waits for
        good at a terminal that is full."""
        cooked, self._cooked = self._cooked, None
        if cooked is not None:
            with contextlib.suppress(termios.error, OSError, ValueError):
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, cooked)

    def interrupt(self, frame: FrameType | None = None) -> None:
        """End the wait for the line being read as KeyboardInterrupt. For
        the handler of a signal, which runs in the thread that reads,
        between any two steps of it. Raised while that thread holds a
        lock, the lock can stay held: a with does not let go of one that
        was taken in the step before. Whatever needs it next, that thread
        first, would then wait forever. So it is raised only where the
        thread waits for the line and holds nothing, once: one that comes
        a moment before is raised when it gets there, one that comes
        after is dropped with the line.

        Nor is it raised in what readline calls within the wait (see
        _readline_hook), given the frame the signal came in: readline
        drops what is raised there, and in the step before one of them
        says that it does not wait, or after it says again that it does,
        Ctrl-C would be gone, and the line could no longer be
        interrupted. The line is ended for it instead, as within them."""
        hooked = _in_readline_hook(frame)
        if self._waiting and not hooked:
            self._waiting = False
            raise KeyboardInterrupt
        self._interrupted = True
        if hooked:
            self._end_for_interrupt()

    def close(self) -> None:
        """Keep the lines typed for the next chat, for the user alone."""
        if not self._history:
            return
        with contextlib.suppress(OSError):
            # Made for the user alone before anything is written to it
            os.close(os.open(self._history, os.O_WRONLY | os.O_CREAT, 0o600))
            os.chmod(self._history, 0o600)
            readline.write_history_file(self._history)

    def read(
        self,
        prompt: Prompt,
        keep: Callable[[], bool] = lambda: True,
        headed: bool = False,
    ) -> str | None:
        """A line from the user, none when there are no more, with the
        head above its prompt when headed. Not kept among the lines typed
        when keep says so once it is read, as the answer to a question is
        not. Ctrl-C ends it as KeyboardInterrupt when the handler of the
        signal asks for it, see interrupt."""
        line: str | None = None
        try:
            typed = self._line(prompt, headed)
            if self.interactive:
                typed = self._with_paste(typed, prompt, headed)
            # Entered once what came with it is too, not before: Ctrl-C
            # or the end of the input while a paste is typed on drops
            # all of it, and nothing of it is written again as sent
            line = typed
        except EOFError:
            return None
        finally:
            with self._lock:
                # Before anything else is written under it
                if line is not None and self._redrawn:
                    self._entered(line)
                if line is not None:
                    # Enter went to the next line
                    self._on_screen = False
                self._prompting = Prompting()
                self._prompt_written.notify_all()
                # What was pasted goes with a line that was dropped
                self._begun = self._filled = ""
            # One that came once the line was entered is not for the next
            self._interrupted = False
        if not self.interactive:
            # Nobody typed it: said here, for what is written to read as
            # a conversation and to start on a line of its own
            with self._lock:
                self._say(self._styled(shown_typed(line)) + "\n")
        if self._redrawn and not keep():
            self._forget(line)
        return line

    def _line(self, prompt: str, headed: bool) -> str:
        """Read a line, from when its prompt is on the screen being the
        line that what is written goes above. Not before: what is written
        in the moment between would put the prompt there twice, and once
        readline has written it, what is written waits for readline to
        say so, see write. Read
        again while a key of a new line ended it (see Read of
        libraries.py), as many times as it is pressed."""
        while True:
            above, shown, begun = self._prompt_set(prompt, headed)
            if not self._redrawn:
                return self._typed("")
            typed = self._typed(self._library.given(above, shown, begun))
            read = self._library.read(begun, typed, readline.get_line_buffer())
            if read.line != typed:
                self._forget(typed)
                readline.add_history(read.line)
            if read.going_on is None:
                return read.line
            with self._lock:
                self._say(self._erased(self._shown, read.going_on))
                self._forget(read.line)
                self._filled = read.line + "\n"

    def _prompt_set(self, prompt: str, headed: bool) -> tuple[str, str, str]:
        """Make ready for a line to be read with a prompt, and write that
        where it is not readline's to write: what is above it, the prompt
        it is read with, a question asked instead, and what the line
        starts with that readline does not have."""
        with self._lock:
            self._headed = headed
            self._usual = prompt
            self._comes_before_the_user()
            if headed and self._marked is Marked.OPEN:
                # What the chat did of the line before is done by now
                self._end_command(ok=True)
            shown = prompt if self._asked is None else self._asked
            above = self._above()
            if self._redrawn and self._hooked:
                # Its prompt is written by readline, which says when it
                # has, see _prompted
                self._entering = shown
                self._shown = above + shown
            else:
                self._reading = shown
                if self._redrawn:
                    self._unconfirmed = True
                    self._shown = above + shown
                    # The start of the line, a paste or the lines
                    # before a key of a new line, which readline cannot
                    # be given to go on from: written after the prompt
                    # as typed, and typed on, but not changed. With
                    # what else is not its to write, see Library.given
                    self._begun, self._filled = self._filled, ""
                    begun, columns = self._begun, self.columns()
                    self._say(
                        self._library.written_before(above, shown, begun, columns)
                    )
                elif not self._held or self._asked is not None:
                    self._shown = above
                    self._say(above + shown)
                    self._on_screen = True
            return above, shown, self._begun

    def _typed(self, prompt: str) -> str:
        """Wait for a line, the one place Ctrl-C ends as
        KeyboardInterrupt, see interrupt. A line readline ended for one
        (see _end_for_interrupt) is no line: dropped, as one that Ctrl-C
        ends while it waits. A resize of the terminal is taken here
        alone, by a readline that can, see resizing.py, and what is typed
        is looked at for the threads that write, see between_keys.py."""
        self._typed_last = Typed(self._begun, self._begun)
        with self._between_keys.reading():
            try:
                self._waiting = True
                if self._interrupted:
                    raise KeyboardInterrupt
                with taken_while_reading(self._library):
                    line = input(prompt)
                if self._ended_for_interrupt:
                    self._forget(line)
                    raise KeyboardInterrupt
                return line
            finally:
                self._waiting = False
                self._ended_for_interrupt = False
                self._cooked_again()

    def _with_paste(self, line: str, prompt: str, headed: bool) -> str:
        """A line with what came with it: what was pasted without the
        escapes that mark a paste, as a shell buffer of Emacs sends it and
        a terminal that does not mark one, would be a prompt for each of
        its lines. At a terminal it is the start of the line typed on,
        written again, a line break at its end or not: the same as with
        those escapes, Enter enters it."""
        while True:
            with self._lock:
                # Nothing is written meanwhile, the screen is as readline
                # left it
                pasted = self._pasted()
                if not pasted:
                    return line
                text = line + "\n" + pasted.replace("\r\n", "\n").replace("\r", "\n")
                unfinished = self._typed_on
                if self._redrawn:
                    # The line entered alone, written again with the rest
                    out = self._erased_entered(self._shown, shown_typed(line))
                    self._forget(line)
                    if not unfinished:
                        typed = shown_typed(text)
                        out += self._shown + as_written(
                            self._shown, typed, self.columns()
                        )
                        readline.add_history(text.removesuffix("\n"))
                    self._say(out)
                if not unfinished:
                    return text.removesuffix("\n")
                self._filled = text.rstrip("\n")
            line = self._line(prompt, headed)

    @staticmethod
    def _pasted() -> str:
        """What came after the line just read, read now: a paste arrives
        at once, or in chunks close together, further apart once it has
        started. Not echoed, what is read is written where it belongs.
        Empty when nothing came."""
        fd = sys.stdin.fileno()
        try:
            saved = termios.tcgetattr(fd)
        except (termios.error, OSError):
            return ""
        quiet = list(saved)
        quiet[3] &= ~(termios.ECHO | termios.ICANON)
        quiet[6] = list(saved[6])
        quiet[6][termios.VMIN] = 0
        quiet[6][termios.VTIME] = 0
        data = b""
        wait = PASTE_WAIT
        termios.tcsetattr(fd, termios.TCSANOW, quiet)
        try:
            while len(data) < PASTE_LIMIT and select.select([fd], [], [], wait)[0]:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                data += chunk
                wait = PASTE_GAP
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, saved)
        return data.decode(errors="replace")

    @staticmethod
    def _forget(line: str) -> None:
        """Take the line just entered out of the lines typed, where
        readline put it."""
        last = readline.get_current_history_length()
        if line.strip() and last and readline.get_history_item(last) == line:
            readline.remove_history_item(last - 1)

    def _entered(self, line: str) -> None:
        """Write a line that was entered again in its style, in its place,
        without the head it was typed under: what that said would stay on
        the screen once it is no longer true, the lines that said what ran
        then most of all, and a copy of the status for each line entered
        would pile up. The next prompt has the head as it is then. The
        rows above a question stay as they are, unless it is one whose
        rows go with its answer, see Question. Called with the lock
        held."""
        prompt = self._reading
        line = shown_typed(line)
        styled = bool(self._sent and line.strip())
        question = self._question
        gone = self._headed if question is None else not question.stays
        headed = gone and bool(self._above())
        marked = self._opens_command()
        if prompt is None or not (styled or headed or marked):
            return
        marks = self._marks if marked else NO_MARKS
        # From where Enter left the cursor, under it
        shown = self._shown if headed else SGR.sub("", prompt)
        out = self._erased_entered(shown, line)
        # A prompt in a colour of its own keeps it, a question is: the
        # style is of what was typed after it, and of a prompt without one
        own = bool(SGR.search(prompt))
        typed = marks.typed + line
        rows = (typed if own else prompt + typed).split("\n")
        out += marks.prompt + (prompt if own else "")
        out += "\n".join(self._styled(row) if styled else row for row in rows)
        self._say(out + "\n" + marks.ran)
        if marked:
            self._marked = Marked.OPEN

    def _opens_command(self) -> bool:
        """Whether the line being entered is marked as a command, see
        marks.py: one entered at the prompt while nothing runs, neither a
        turn (see hold) nor what came of the line before. Not the answer
        to a question, nor a line that goes on the one before it, which
        is read with no head. Called with the lock held."""
        return (
            self._marks is not NO_MARKS
            and self._headed
            and self._question is None
            and not self._held
            and self._marked is Marked.OVER
        )

    def claim(self) -> bool:
        """Take over the end of what comes of the line just entered, when
        it was marked as a command: the next prompt no longer says it is
        over, what claimed it does, see over. Whether it was, once."""
        with self._lock:
            if self._marked is not Marked.OPEN:
                return False
            self._marked = Marked.CLAIMED
            return True

    def over(self, ok: bool) -> None:
        """Mark what came of the line marked last as over, with whether
        it went well, if it is not yet: for what claimed it."""
        with self._lock:
            self._end_command(ok)

    def _end_command(self, ok: bool) -> None:
        """Mark the end of what came of the line marked last, once. Called
        with the lock held."""
        if self._marked is not Marked.OVER:
            self._marked = Marked.OVER
            self._say(self._marks.over(ok))

    def _styled(self, text: str) -> str:
        """Text the user typed in the style of a line that was entered."""
        return painted(self._sent, text) if self._sent else text

    @_readline_hook
    def _prompted(self) -> None:
        """Told by readline once it has written the prompt of a line. A
        question that was put in the moment before, or a head that changed,
        has the prompt written again as it now is. Not interrupted while
        it holds the lock, see _readline_hook."""
        with self._lock:
            if self._entering is None:
                return
            self._reading = self._entering
            self._prompt_written.notify_all()
            prompt = self._reading if self._asked is None else self._asked
            if self._asked is not None and self._asked_at is None:
                # Put in the moment before, and written just below: from
                # now, unless keys typed before it are still to be read
                self._asked_at = self._came()
            if self._filled:
                readline.insert_text(self._filled)
                self._filled = ""
                readline.redisplay()
            if self._above() + prompt != self._shown:
                self._put("", prompt)

    def _await_prompt(self) -> None:
        """Wait until the prompt of the line being read is on the screen,
        where the library does not say when it is (editline, which calls
        no hook): what is written before it has the prompt under it, and
        the library would then write its own after that one. The library
        has the terminal give each key as it comes right before it writes
        the prompt, which is what is looked for, once for each line. Not
        past PROMPT_WAIT, nor once the line has ended. Called with the
        lock held, which is let go of meanwhile: before anything that goes
        by the line being read is looked at."""
        until = time.monotonic() + PROMPT_WAIT
        while (
            self._unconfirmed
            and self._reading is not None
            and not self._gives_each_key()
            and time.monotonic() < until
        ):
            self._prompt_written.wait(PROMPT_POLL)
        self._unconfirmed = False

    @staticmethod
    def _gives_each_key() -> bool:
        """Whether the terminal gives each key as it comes, as a library
        that reads a line has it, not a line once it is entered. So too
        where it cannot be asked: there is nothing to wait for then."""
        try:
            return not termios.tcgetattr(sys.stdin.fileno())[3] & termios.ICANON
        except (termios.error, OSError, ValueError):
            return True

    @property
    def redrawn(self) -> bool:
        """Whether what is above the line being typed is written again in
        its place when it changes, at a terminal."""
        return self._redrawn

    def _above(self) -> str:
        """What is written above the prompt of the line being read: of a
        question the rows that say what it asks about (see ask), else the
        head, for a line read with one."""
        if self._question is not None:
            above: Sequence[str] = self._question.about
        else:
            above = [*self._working, *self._head] if self._headed else []
        return "".join(f"{row}\n" for row in above)

    def set_head(self, lines: list[str]) -> None:
        """Have these lines above the prompt of the lines read with a
        head, the one being read too."""
        with self._lock:
            if lines != self._head:
                self._await_prompt()
                self._head = list(lines)
                self._head_changed()

    def set_working(self, lines: list[str]) -> None:
        """Have these lines above the head, none when empty: what runs
        now, a turn and the subagents of claude, said in its place
        rather than in lines that pile up. It holds only while it is
        said, and is not left above a line that was entered, see
        _entered."""
        with self._lock:
            if lines != self._working:
                self._await_prompt()
                self._working = list(lines)
                self._head_changed()

    def _head_changed(self) -> None:
        """Write the head of the line being read again, at a terminal,
        where that is done in its place. Anywhere else nothing is
        written for a head that changed: what is written next has it
        under it, with the prompt, and so has the next line read. A
        prompt for each change would stand among the lines, one for
        each figure that moved. Called with the lock held."""
        if not self._redrawn:
            return
        if self._reading is not None and self._headed and self._asked is None:
            self._put("", self._reading)

    def ask(
        self, prompt: Prompt | None, about: Sequence[str] = (), stays: bool = True
    ) -> None:
        """Have the next line read with a prompt of its own, the one being
        read too, or with none for the usual one again. For a question
        that comes while the user is at the prompt, and for one that is
        over without a line: the line being read is not its answer. What
        it asks about are rows above it in place of the head, no wider
        than a row of the terminal each, as the head's: written again
        with it each time it is, whatever is written meanwhile. They stay
        above the line that answers it unless told, see Question."""
        with self._lock:
            self._await_prompt()
            asked = None if prompt is None else Question(prompt, tuple(about), stays)
            if asked == self._question:
                return
            # One that differs starts as not yet before the user
            self._question = asked
            if self._reading is None:
                return
            # Looked at before it is written: what waits then was typed
            # before it could be read
            came = self._came()
            shown = self._usual if prompt is None else prompt
            self._put("", shown)
            # Also where the prompt is held back and nothing was written
            self._reading = shown
            if prompt is not None:
                self._asked_at = came

    def set_about(self, about: Sequence[str], stays: bool) -> None:
        """Have the rows above the question asked say this from now on,
        and stay above the line that answers it or not (see Question),
        the question the same, and before the user since it came: laid
        out again for a terminal that is wider or narrower, or saying
        how many more wait after it, or what of a question of claude's
        was written into the scroll since, as it no longer fits. At a
        terminal they are written again in their place, as the head is
        when it changes: the rows that were are erased by those they take
        at the width it has now (see erased). Anywhere else with the
        prompt, the next time it is."""
        with self._lock:
            self._await_prompt()
            question = self._question
            if question is None:
                return
            self._question = dataclasses.replace(
                question, about=tuple(about), stays=stays
            )
            if tuple(about) == question.about:
                return
            if self._redrawn and self._reading is not None:
                self._put("", self._reading)

    def _keys_waiting(self) -> bool:
        """Whether keys were typed that nothing has read yet, at a
        terminal."""
        if not self.interactive:
            return False
        with contextlib.suppress(OSError, ValueError):
            return bool(select.select([sys.stdin.fileno()], [], [], 0)[0])
        return False

    def _came(self) -> float | None:
        """When a question that is put as a line is read comes before
        the user: now, or none while keys typed before it wait to be
        read. Readline had not got to them, the thread that reads was
        held up (a machine that is slow, or busy), and the line they
        make would be read with the question, as long after it as
        that thread was held: a yes typed before it would answer it.
        That line is entered before the question came (see asked_for),
        and the next is read with it from when its prompt is set, see
        _comes_before_the_user."""
        return None if self._keys_waiting() else time.monotonic()

    def asked_for(self) -> float | None:
        """The seconds the question asked has been before the user, see
        ask. None while it is not: no line was read since it was put, and
        one entered before that is no answer to it."""
        with self._lock:
            if self._asked is None or self._asked_at is None:
                return None
            return time.monotonic() - self._asked_at

    def _comes_before_the_user(self) -> None:
        """The question asked is about to be the prompt of a line, if one
        is and it was not yet. What was typed while nothing read is
        dropped first: a command of the user's ran, or a list they chose
        from was up, and a line entered then was typed before the
        question could be read. Left where it is, it would answer the
        question in the moment it is put, a yes would allow a call
        unseen. Called with the lock held."""
        if self._asked is None or self._asked_at is not None:
            return
        if self.interactive:
            # No terminal after all, or one that is gone
            with contextlib.suppress(termios.error, OSError, ValueError):
                termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
        self._asked_at = time.monotonic()

    def hold(self, held: bool) -> None:
        """Hold the prompt back where nothing is erased, while a turn
        runs, or no longer: the prompt of the line being read is then
        written, with its head. A question is put either way."""
        with self._lock:
            self._held = held
            if held or self._redrawn or self._reading is None or self._on_screen:
                return
            self._shown = self._above()
            self._say(self._shown + self._reading)
            self._on_screen = True

    @property
    def sees_typing(self) -> bool:
        """Whether what is being typed is known, see typed: not in a
        shell buffer of Emacs, which keeps the line to itself until it is
        entered."""
        return self._redrawn

    def typed(self) -> str:
        """What the user has typed of the line being read, as far as that
        is known: at a terminal that is redrawn."""
        with self._lock:
            if self._reading is None or not self._redrawn:
                return ""
            return self._seen().line

    def write(self, lines: list[Shown]) -> None:
        """Write lines, above the line being typed when one is. Lines
        that were laid out, see Shown: a text is not written as it is. A
        piece at a time (see WRITTEN_LINES), the console let go of in
        between, for whoever else writes to have its turn: what they
        write goes between two pieces, whole lines all of it. The prompt
        comes after the last, where nothing is erased.

        Not while readline is about to read a line: from when it has
        written the prompt to when it says so (see _prompted), the
        console would take the screen to have none, and what is written
        would follow the prompt on its row, to be erased with it by what
        is written next, the head above left behind. So it waits until
        readline says so, or the line ended without it, see PROMPT_WAIT,
        and for a library that does not say, see _await_prompt."""
        pieces = _pieces(lines)
        for at, piece in enumerate(pieces, 1):
            with self._lock:
                self._prompt_written.wait_for(
                    lambda: self._entering is None, PROMPT_WAIT
                )
                self._await_prompt()
                self._put(piece, self._reading, prompted=at == len(pieces))
            if at < len(pieces):
                # Whoever waits for the console is woken as it is let go
                # of, and takes it if this thread gives way
                time.sleep(0)

    def copy(self, text: str) -> bool:
        """Ask the terminal to put a text on its clipboard (see
        clipboard_escape), and whether it was asked: where escapes are
        written, see takes_escapes, and not at the console of Linux,
        which takes no such escape. Whether the terminal did is not
        known, it says nothing back. The text is the caller's to clean,
        and to bound."""
        if not self._escapes or os.environ.get("TERM") == "linux":
            return False
        with self._lock:
            self._say(clipboard_escape(text))
        return True

    def bell(self) -> None:
        """Ring, for a user who looks elsewhere while a turn runs: where
        someone sits at a terminal that rings, not into a file, nor into
        a shell buffer of Emacs, which would show it as ^G."""
        if self._escapes:
            with self._lock:
                self._say("\a")

    def end_line(self) -> None:
        """Go to a new line, after a line that was left unfinished.
        Where nothing is erased, not after a prompt that was held back:
        there is no line to leave."""
        with self._lock:
            if self._redrawn or self._on_screen or not self.interactive:
                self._say("\n")
            self._on_screen = False

    def _put(self, text: str, prompt: str | None, prompted: bool = True) -> None:
        """Write text and under it the prompt of the line being read, if
        one is. Not prompted, where nothing is erased the prompt is left
        for what is written next to bring: more is to come, and it would
        stand among the lines. Called with the lock held."""
        was = self._reading
        above = self._above() if prompt is not None else ""
        if was is None:
            out = text
        elif self._redrawn:
            seen = self._seen()
            typed, before = shown_typed(seen.line), shown_typed(seen.before)
            shown = above + (prompt or "")
            columns = self.columns()
            # Erased from where the cursor is, and the cursor put back
            # there: readline goes on from where it left it
            out = erased(self._shown, before, columns) + text + shown
            out += as_written(shown, typed, columns)
            out += cursor_back(shown, typed, before, columns)
            self._shown = shown
        else:
            # Nothing is erased: what is written starts on a line of its
            # own, and the prompt comes after it unless it is held back
            out = ("\n" if self._on_screen else "") + text
            asked = not self._held or self._asked is not None
            shows = prompted and prompt is not None and asked
            if not text and not shows:
                return
            if shows:
                # The head only when it is not what was written last, the
                # rows above a question each time: what was written since
                # would stand between them and their prompt
                if above != self._shown or self._question is not None:
                    self._shown = above
                    out += above
                out += prompt or ""
            self._on_screen = shows
        if was is not None:
            self._reading = prompt
        self._say(out)

    def _seen(self) -> Typed:
        """What is typed of the line being read, looked at by the thread
        that reads it, see between_keys.py: as it was last where that is
        within a key that is not done. Called with the lock held, which
        that thread does not wait for while a line is typed."""
        seen = self._between_keys.ask(self._look)
        if seen is not None:
            self._typed_last = seen
        return self._typed_last

    def _look(self) -> Typed:
        """What is typed of the line being read: what it was begun with,
        see _prompt_set, and what readline has of it, see
        Library.shown_buffer."""
        line = self._begun + self._library.shown_buffer(readline.get_line_buffer())
        return Typed(line, self._library.before_cursor(line))

    def _erased(self, prompt: str, typed: str) -> str:
        """The escapes that erase a prompt and what is typed after it, at
        a terminal as wide as it is now, see erased of screen.py."""
        return erased(prompt, typed, self.columns())

    def _erased_entered(self, prompt: str, typed: str) -> str:
        """The same of a line that was entered, from where readline left
        the cursor, see Library.erased_entered."""
        return self._library.erased_entered(prompt, typed, self.columns())


def _pieces(lines: list[Shown]) -> list[str]:
    """Lines as the pieces they are written in, each of whole lines and
    no more than WRITTEN_LINES of them, nor than WRITTEN_CHARS unless it
    is one line, each with its end."""
    pieces: list[str] = []
    piece: list[str] = []
    size = 0
    for line in lines:
        if piece and (len(piece) >= WRITTEN_LINES or size + len(line) > WRITTEN_CHARS):
            pieces.append("\n".join(piece) + "\n")
            piece, size = [], 0
        piece.append(line)
        size += len(line) + 1
    if piece:
        pieces.append("\n".join(piece) + "\n")
    return pieces
