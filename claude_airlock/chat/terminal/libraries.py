"""The two libraries Python reads a line with at a terminal, GNU readline
and editline, and what each does that the console has to go by: the keys
it is told, the prompt it is given and what is written for it, the line
it gives back, what it shows of the line being typed, where it has the
cursor, and where Enter leaves it. The console asks the one this Python
is made with (see this_library) and does the reading and the writing
itself, see console.py.

The Python of macOS is often made with editline in the place of GNU
readline, and so are those uv fetches, on Linux too. It ends a line at
any line break put at its end, and cannot be given the start of one. So
the lines before a key of a new line, and a paste, are kept by the
console and written after the prompt for what is typed to go on from:
they can be typed on and dropped (Ctrl-C), not changed. A key of a new
line pressed within a line shows as ^M until it is entered."""

from __future__ import annotations

import abc
import ctypes
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import ClassVar

from .screen import as_written, erased_entered, shown_typed, uncounted

try:
    import readline
except ImportError:  # pragma: no cover, a Python built without it
    readline = None  # type: ignore[assignment]

# Whether readline is editline, which does less: see what this module
# says of itself
EDITLINE = bool(readline) and "libedit" in (readline.__doc__ or "")
# What a terminal sends for Shift+Enter when set to tell it from Enter, as
# a key of the kitty keyboard protocol (iTerm2's CSI u mode, or mapped in
# kitty, WezTerm, Ghostty, foot) or of xterm's modifyOtherKeys, and Alt+Enter,
# what Claude Code's /terminal-setup maps it to. Each starts a new line of
# the prompt. Most terminals send Enter itself unless set, a line ending
# with a backslash does the same there.
NEW_LINE_KEYS = (r"\e[13;2u", r"\e[27;2;13~", r"\e\C-m")
# The same keys as editline is told them. It reads Enter as the terminal
# passes it on, a line feed for one that is set so
EDITLINE_NEW_LINE_KEYS = ("^[[13;2u", "^[[27;2;13~", "^[^M", "^[^J")
# What editline puts into the line for them, a carriage return as it is
# (Ctrl-V, Enter), and how it shows it. It ends a line at any line break
# put at its end, and keeps which one that was until the next line is
# typed: this one says the line goes on, see Editline.read. Of a key
# macro it does the first key at once and the rest with the next key
# pressed, so this is all one can do
EDITLINE_NEW_LINE = "\r"
CONTROL_SHOWN = "^M"


def _readline_int(name: str) -> ctypes.c_int | None:
    """A variable of the library readline is made with, which the module
    of Python does not give. None where it cannot be had."""
    try:
        library = ctypes.CDLL(getattr(readline, "__file__", None))
        return ctypes.c_int.in_dll(library, name)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _readline_point() -> Callable[[], int] | None:
    """What reads where the cursor is in the line being typed, in bytes
    from its start (rl_point). None where that cannot be had."""
    point = _readline_int("rl_point")
    return (lambda: point.value) if point is not None else None


# How long GNU readline waits for what may come after a key, in
# microseconds, when nothing says otherwise: a tenth of a second, as it has
# it itself, and one more to tell it from keyseq-timeout, which a user sets
# in thousands of them
KEY_WAIT = 100_001


def _readline_within_key() -> Callable[[], bool] | None:
    """What tells whether GNU readline waits for the rest of a key as long
    as keyseq-timeout says: it has that in the place of KEY_WAIT for as
    long. None where that cannot be had."""
    try:
        # Of the kind that keeps the GIL: it only gives back a number
        library = ctypes.PyDLL(getattr(readline, "__file__", None))
        wait = library.rl_set_keyboard_input_timeout
    except (OSError, TypeError, AttributeError):
        return None
    wait.argtypes, wait.restype = [ctypes.c_int], ctypes.c_int
    wait(KEY_WAIT)
    # One below zero is not set, what there is comes back all the same
    return lambda: wait(-1) != KEY_WAIT


# Of GNU readline, where it has the cursor in the line being typed, and
# what has it end the line once the key it is at is done, as Enter does
# (rl_done): none where they cannot be had. Editline has the first too,
# left where it was when the line was started, and reads a line
# otherwise than the second would end it
POINT = _readline_point() if readline and not EDITLINE else None
DONE = _readline_int("rl_done") if readline and not EDITLINE else None
# And whether it waits for the rest of a key, see Library.within_key
WITHIN_KEY = _readline_within_key() if readline and not EDITLINE else None


@dataclass(frozen=True)
class Read:
    """A line as the library gave it back, with what the console had it
    start with: entered, or ended by a key of a new line (see
    Editline.read), and then what it shows of the line where the cursor
    is, which goes on as the start of the next line read."""

    line: str
    going_on: str | None = None


class Library(abc.ABC):
    """What a library that reads a line does, of what the console goes
    by, see the module."""

    # Whether it calls the hook it is given for when it has written the
    # prompt of a line, see Console._prompted
    calls_pre_input_hook: ClassVar[bool]
    # Whether the start of a line it cannot be given is kept by the
    # console and written after the prompt, see written_before
    keeps_start: ClassVar[bool]
    # Whether a Ctrl-C while it reads a line puts the terminal back in
    # its line mode, and leaves it so while the line is still read, see
    # Console.signalled
    cooks_on_signal: ClassVar[bool] = False
    # Whether its handler of a resize lays the line out again then and
    # there, which no handler of a signal can do safely: the signal is
    # kept from it then, see resizing.py
    lays_out_on_resize: ClassVar[bool] = False

    @abc.abstractmethod
    def bindings(self) -> list[str]:
        """What it is told of the keys, one binding each: Tab completes,
        Ctrl-R searches the lines typed where it does not by itself, and
        each key of a new line starts a new line of the prompt."""

    @abc.abstractmethod
    def given(self, above: str, shown: str, begun: str) -> str:
        """The prompt it is given to write, with the head above it and
        what the line starts with that it does not have: it counts the
        columns of one, and takes an escape of colour for none only when
        told so, a question can be in colour."""

    @abc.abstractmethod
    def written_before(self, above: str, shown: str, begun: str, columns: int) -> str:
        """What the console writes itself before the line is read, of the
        head, the prompt and what the line starts with: what is not the
        library's to write, see given."""

    @abc.abstractmethod
    def read(self, begun: str, typed: str, buffer: str) -> Read:
        """The line read, given what it started with that the library
        did not have, what the library gave back, and what it has of the
        line once it did."""

    @abc.abstractmethod
    def shown_buffer(self, buffer: str) -> str:
        """What it has of the line being typed, as it is on the screen."""

    @abc.abstractmethod
    def before_cursor(self, typed: str) -> str:
        """What is typed up to the cursor, all of it where the library
        does not say where the cursor is."""

    @abc.abstractmethod
    def within_key(self) -> bool:
        """Whether it waits for the rest of a key where a signal has it
        take the key for done, see between_keys.py."""

    @abc.abstractmethod
    def end_line(self) -> bool:
        """Have it end the line being read once the key it is at is done,
        as Enter does. Whether it can be had to."""

    @abc.abstractmethod
    def erased_entered(self, prompt: str, typed: str, columns: int) -> str:
        """The escapes that erase a line that was entered, from where
        Enter left the cursor, see erased_entered of screen.py."""


@dataclass
class GnuReadline(Library):
    """GNU readline: it calls the hook for when it has written the prompt,
    the start of a line is put into it then (see Console._prompted), and
    it says where the cursor is (point), whether it waits for the rest of
    a key (waits), and can be had to end a line (done), where those can
    be had."""

    calls_pre_input_hook: ClassVar[bool] = True
    keeps_start: ClassVar[bool] = False

    point: Callable[[], int] | None = field(default=POINT)
    done: ctypes.c_int | None = field(default=DONE)
    waits: Callable[[], bool] | None = field(default=WITHIN_KEY)

    def bindings(self) -> list[str]:
        # Python turns bracketed paste off when readline is imported, each
        # line break of a paste would then enter a line of its own: on,
        # what is pasted is one prompt, line breaks and all. A key of a
        # new line is inserted as it is, where Ctrl-J alone would enter
        # the line
        return [
            "tab: complete",
            "set enable-bracketed-paste on",
            *(f'"{keys}": "\\C-v\\C-j"' for keys in NEW_LINE_KEYS),
        ]

    def given(self, above: str, shown: str, begun: str) -> str:
        """All of it: GNU readline writes the head once and leaves it
        alone."""
        return uncounted(above + shown) + shown_typed(begun)

    def written_before(self, above: str, shown: str, begun: str, columns: int) -> str:
        """Nothing, GNU readline writes all of it, see given."""
        return ""

    def read(self, begun: str, typed: str, buffer: str) -> Read:
        """Entered as it was given back, a key of a new line is in it."""
        return Read(begun + typed)

    def shown_buffer(self, buffer: str) -> str:
        return buffer

    def before_cursor(self, typed: str) -> str:
        """By where GNU readline says the cursor is, which it counts in
        bytes."""
        if self.point is None:
            return typed
        encoding = sys.stdin.encoding or "utf-8"
        raw = typed.encode(encoding, "replace")
        return raw[: max(0, self.point())].decode(encoding, "ignore")

    def within_key(self) -> bool:
        """After Esc in its vi mode, for as long as keyseq-timeout."""
        return self.waits is not None and self.waits()

    def end_line(self) -> bool:
        if self.done is None:
            return False
        self.done.value = 1
        return True

    def erased_entered(self, prompt: str, typed: str, columns: int) -> str:
        """Of a last row that ends at the edge, GNU readline writes the
        last character again and goes on from that row."""
        return erased_entered(prompt, typed, columns, editline=False)


@dataclass
class Editline(Library):
    """Editline, see the module: it never calls the hook it has, the start
    of a line is written by the console before it, and a key of a new
    line ends the line it is in."""

    calls_pre_input_hook: ClassVar[bool] = False
    keeps_start: ClassVar[bool] = True
    # It catches the signal itself for as long as it reads, sets the
    # terminal as it found it, and sends the signal again to Python's
    # handler, which leaves the line be: it reads on, in a terminal that
    # holds each key until Enter and shows it as typed
    cooks_on_signal: ClassVar[bool] = True
    # It takes and frees memory in its handler of a resize, and draws
    lays_out_on_resize: ClassVar[bool] = True

    def bindings(self) -> list[str]:
        # Told its keys in a way of its own. That of macOS draws the line
        # again for Ctrl-R unless told, the one of uv's Pythons searches
        return [
            "bind ^I rl_complete",
            "bind ^R em-inc-search-prev",
            *(f'bind -s "{keys}" "^V^M"' for keys in EDITLINE_NEW_LINE_KEYS),
        ]

    def given(self, above: str, shown: str, begun: str) -> str:
        """The prompt alone, the head is written for it (see
        written_before): it writes an escape with the character after it,
        and before a line break it writes neither, so a head in colour
        would share a row with the prompt. And it counts the rows of a
        prompt as one, and breaks the last where all of them together are
        as wide as the terminal: of a start of several rows it is given
        the last, the others are written for it with the prompt."""
        typed = shown_typed(begun)
        if "\n" in typed:
            return typed.rpartition("\n")[2]
        return uncounted(shown) + typed

    def written_before(self, above: str, shown: str, begun: str, columns: int) -> str:
        """The head, and of a start of several rows the prompt and the
        rows before its last, see given."""
        typed = shown_typed(begun)
        if "\n" not in typed:
            return above
        rows = typed.rpartition("\n")[0] + "\n"
        return above + shown + as_written(shown, rows, columns)

    def read(self, begun: str, typed: str, buffer: str) -> Read:
        """After what it was begun with, a key of a new line within it as a
        line break. Going on when such a key ended it, not Enter: the line
        it keeps then ends with what it puts in for the key, and the cursor
        is still after it as it shows it, where the erase starts from."""
        line = begun + typed.replace(EDITLINE_NEW_LINE, "\n")
        if not buffer.endswith(EDITLINE_NEW_LINE):
            return Read(line)
        return Read(line, shown_typed(line) + CONTROL_SHOWN)

    def shown_buffer(self, buffer: str) -> str:
        """Editline keeps the line last entered, its line break at the end,
        until a key of the next is typed: that one is not being typed. A
        new line put within the line is shown as editline shows it."""
        if buffer.endswith(("\n", EDITLINE_NEW_LINE)):
            return ""
        return buffer.replace(EDITLINE_NEW_LINE, CONTROL_SHOWN)

    def before_cursor(self, typed: str) -> str:
        """All of it: editline has the place and does not keep it while a
        line is typed."""
        return typed

    def within_key(self) -> bool:
        """Never, it waits in a read, which goes on after a signal."""
        return False

    def end_line(self) -> bool:
        """Never, editline reads a line otherwise: Ctrl-C comes with the
        next line."""
        return False

    def erased_entered(self, prompt: str, typed: str, columns: int) -> str:
        """Of a last row that ends at the edge, editline goes on from the
        row it had the cursor on, the next."""
        return erased_entered(prompt, typed, columns, editline=True)


def this_library() -> Library:
    """The library this Python reads a line with, GNU readline where it
    has none: nothing is read with one then, see Console."""
    return Editline() if EDITLINE else GnuReadline()
