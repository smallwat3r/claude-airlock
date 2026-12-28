"""What tmux tells a client in its control mode (tmux -C), and the
commands such a client gives it for the terminal of one pane.

In control mode a client draws nothing. It writes tmux commands on its
input, a line each, and reads on its output what each command answered,
between %begin and %end, and what happens meanwhile, a line each that
starts with %: what a program wrote to its pane, a window that has
another size, the end of the session.

The commands here name the pane, never the session's current one, and
leave whatever mode the pane is in first, in the same line, which tmux
runs as one. In a mode (its copy mode, say, where the user reads back at
another terminal) a key sent to the pane is not the program's but one of
tmux's, and what tmux does for it is up to its config: it can run a
command on the host."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from .wire import Key, Size

# How many lines of its history the terminal is drawn with
HISTORY = 1000
# The most bytes of that history, the latest kept: a program can give
# each character a colour of its own
MOST_HISTORY = 2 << 20
# How many bytes a command types at the most, each written as two digits
TYPED_AT_ONCE = 512
# Seconds a client that does not read what it is told is kept up with: it
# is then told no more (Paused) until it asks for it, and tmux holds no
# more than that for it
PAUSE_AFTER = 3
# What a client is attached with: a size of its own that counts for
# nothing, and the pauses
FLAGS = f"ignore-size,pause-after={PAUSE_AFTER}"

# What tmux writes in place of a control character or a backslash
_ESCAPED = re.compile(rb"\\([0-7]{3})")
# What a pane is asked before it is captured, in the order Shown reads it,
# all of them numbers
_ASKED = (
    "pane_width",
    "pane_height",
    "history_size",
    "cursor_x",
    "cursor_y",
    "cursor_flag",
    "alternate_on",
    "keypad_cursor_flag",
    "keypad_flag",
    "mouse_standard_flag",
    "mouse_button_flag",
    "mouse_all_flag",
    "mouse_sgr_flag",
)
# The escape that has a terminal do as each of those flags says
_MODES = {
    "keypad_cursor_flag": b"\x1b[?1h",
    "keypad_flag": b"\x1b=",
    "mouse_standard_flag": b"\x1b[?1000h",
    "mouse_button_flag": b"\x1b[?1002h",
    "mouse_all_flag": b"\x1b[?1003h",
    "mouse_sgr_flag": b"\x1b[?1006h",
}
_CURSOR_HIDDEN = b"\x1b[?25l"
_ALTERNATE = b"\x1b[?1049h"
_PLAIN = b"\x1b[0m"


@dataclass(frozen=True)
class Written:
    """What a program wrote to a pane."""

    pane: str
    data: bytes


@dataclass(frozen=True)
class Drawn:
    """All a pane shows with some of its history, as showing asks for it:
    how it is, and its lines."""

    shown: Shown
    lines: tuple[bytes, ...]

    @property
    def data(self) -> bytes:
        """What draws it on a terminal, see Shown.drawn."""
        return self.shown.drawn(self.lines)


@dataclass(frozen=True)
class Resized:
    """A window has another size, or its panes have."""


@dataclass(frozen=True)
class Paused:
    """What a pane is written is told no more, the client was too far
    behind, see PAUSE_AFTER."""

    pane: str


@dataclass(frozen=True)
class Left:
    """The client is no longer attached: the session ended, or the client
    was told to detach."""


type Notice = Written | Drawn | Resized | Paused | Left


class Notices:
    """What tmux tells a client, read as it comes, what showing asked for
    by the mark it was asked with among it. A line that says nothing of
    this is passed over: tmux tells a client of all its windows and
    buffers, and answers what is typed with nothing.

    An answer ends at the line that names the same command as its first,
    by its number and the second it was given in. What a session shows on
    its terminal is in the answer to showing, and those two can be
    guessed: a line of it could pass for the end, and what it shows next
    for what tmux tells, the end of the session or a window to be drawn
    again. So that answer ends no sooner than it has all the lines of the
    terminal, which tmux said how many are before it."""

    def __init__(self, mark: str) -> None:
        self._mark = mark
        self._rest = b""
        # The line an answer begun ends with, without its first word, and
        # the lines of it so far. None between two answers
        self._command: bytes | None = None
        self._lines: list[bytes] = []
        # How the pane is, once the first answer to showing said it: the
        # next answer is of its lines
        self._shown: Shown | None = None

    def feed(self, data: bytes) -> Iterator[Notice]:
        """What the lines that data ends say, and those before in it."""
        *lines, self._rest = (self._rest + data).split(b"\n")
        for line in lines:
            notice = self._notice(line)
            if notice is not None:
                yield notice

    def _notice(self, line: bytes) -> Notice | None:
        word, _, rest = line.partition(b" ")
        if self._command is not None:
            least = 0 if self._shown is None else self._shown.lines
            ends = word in (b"%end", b"%error") and rest == self._command
            if ends and len(self._lines) >= least:
                return self._answered()
            self._lines.append(line)
            return None
        match word:
            case b"%begin":
                self._command = rest
            case b"%output":
                pane, _, written = rest.partition(b" ")
                return Written(pane.decode("ascii", "replace"), _as_written(written))
            case b"%extended-output":
                # The pane, how long it waited, and what else a later tmux
                # may say, up to a colon
                about, _, written = rest.partition(b" : ")
                pane = about.split(b" ", 1)[0]
                return Written(pane.decode("ascii", "replace"), _as_written(written))
            case b"%layout-change":
                return Resized()
            case b"%pause":
                return Paused(rest.decode("ascii", "replace"))
            case b"%exit":
                return Left()
        return None

    def _answered(self) -> Drawn | None:
        """What an answer says, once it is whole."""
        lines, shown = tuple(self._lines), self._shown
        self._command, self._lines = None, []
        if shown is None:
            self._shown = Shown.asked(lines, self._mark)
            return None
        self._shown = None
        return Drawn(shown, lines)


def _as_written(escaped: bytes) -> bytes:
    """What a program wrote, of what tmux makes of it for a line."""
    return _ESCAPED.sub(lambda found: bytes([int(found[1], 8) & 0xFF]), escaped)


def _command(pane: str, *command: str) -> bytes:
    """A command for what runs in the pane, once the pane is out of any
    mode, see the module."""
    return f"copy-mode -q -t '{pane}' ; {' '.join(command)}\n".encode()


def typing(pane: str, text: str) -> Iterator[bytes]:
    """The commands that type text into a pane, each byte as it is."""
    data = text.encode()
    for start in range(0, len(data), TYPED_AT_ONCE):
        part = data[start : start + TYPED_AT_ONCE].hex(" ")
        yield _command(pane, "send-keys", "-t", f"'{pane}'", "-H", part)


def pressing(pane: str, key: Key) -> bytes:
    """The command that presses a key."""
    return _command(pane, "send-keys", "-t", f"'{pane}'", key.value)


def pasting(pane: str, buffer: str) -> bytes:
    """The command that pastes a buffer of tmux's into a pane, marked as a
    paste where the program asked for that, and drops the buffer."""
    return _command(pane, "paste-buffer", "-p", "-d", "-b", buffer, "-t", f"'{pane}'")


def going_on(pane: str) -> bytes:
    """The command that has the client told again what a pane is written,
    from now on, see Paused."""
    return f"refresh-client -A '{pane}:continue'\n".encode()


def showing(pane: str, mark: str) -> bytes:
    """The command that asks for all a pane shows, with some of its
    history: two answers, how it is after the mark (see Shown.asked), and
    its lines. Both of the one moment, tmux runs a line as one. The mark
    is one a session cannot know."""
    wanted = " ".join(f"#{{{name}}}" for name in _ASKED)
    return (
        f"display-message -p -t '{pane}' '{mark} {wanted}' ;"
        f" capture-pane -p -e -S -{HISTORY} -t '{pane}'\n"
    ).encode()


@dataclass(frozen=True)
class Shown:
    """How a pane is at a moment, by what tmux says of it."""

    said: dict[str, int]

    @classmethod
    def asked(cls, answer: Sequence[bytes], mark: str) -> Shown | None:
        """What the first answer to showing says, none for another
        answer. What an earlier tmux does not know is empty in it, and
        taken as 0."""
        head = mark.encode() + b" "
        if len(answer) != 1 or not answer[0].startswith(head):
            return None
        values = answer[0].removeprefix(head).split(b" ")
        if len(values) != len(_ASKED):
            return None
        numbers = (int(value) if value.isdigit() else 0 for value in values)
        return cls(dict(zip(_ASKED, numbers, strict=True)))

    @property
    def size(self) -> Size:
        return Size(self.said["pane_width"], self.said["pane_height"])

    @property
    def lines(self) -> int:
        """How many lines the second answer to showing has."""
        return min(self.said["history_size"], HISTORY) + self.said["pane_height"]

    def drawn(self, lines: tuple[bytes, ...]) -> bytes:
        """What draws the pane on a terminal of its size that shows
        nothing yet, of its lines as they were captured: its history,
        what it shows, and the cursor and the modes as they are. A
        program that took the whole screen (an editor) is drawn over the
        history, as it is in tmux."""
        said, rows = self.said, self.said["pane_height"]
        history, screen = lines[:-rows], lines[-rows:]
        kept: list[bytes] = []
        left = MOST_HISTORY
        for line in reversed(history):
            left -= len(line) + 2
            if left < 0:
                break
            kept.append(line)
        parts = [b"".join(line + b"\r\n" for line in reversed(kept))]
        if said["alternate_on"]:
            parts.append(_ALTERNATE + b"\x1b[H")
        parts.append(b"\r\n".join(screen) + _PLAIN)
        parts += [escape for name, escape in _MODES.items() if said[name]]
        if not said["cursor_flag"]:
            parts.append(_CURSOR_HIDDEN)
        parts.append(b"\x1b[%d;%dH" % (said["cursor_y"] + 1, said["cursor_x"] + 1))
        return b"".join(parts)
