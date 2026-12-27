"""What the launcher of a session and the dashboard's container say to
each other of the session's terminal: a line of JSON each, over the
socket of door.py.

The container asks (see Asked):

  {"type": "keys", "text": TEXT}                  text typed, as a
                                                  terminal sends it
  {"type": "key", "key": KEY}                     a key pressed, see Key
  {"type": "paste", "text": TEXT, "enter": BOOL}  text pasted, and
                                                  entered
  {"type": "fit", "size": [COLUMNS, ROWS]}        the window made that
                                                  size, or with null as
                                                  it was

The launcher tells, for the page to read (see terminal/screen.js):

  {"screen": BASE64, "size": [COLUMNS, ROWS]}     the terminal drawn
                                                  anew, of that size
  {"out": BASE64}                                 what was written to it
                                                  since
  {"over": WHY}                                   there is no more to
                                                  show

What a session writes to its terminal is bytes, of which a character can
be cut in two: hence the base64. What the container asks is checked by
the launcher, whatever the container checked before."""

from __future__ import annotations

import base64
import enum
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple

# The most characters typed or pasted at once, and the longest line that
# asks for something: a character takes twelve bytes at the most as JSON
# writes it
MOST_TYPED = 64 * 1024
MOST_ASKED = 12 * MOST_TYPED + 1024
# The most bytes of the terminal a line tells, and how long that line is
# at the most, as base64 with the rest of it
MOST_TOLD = 192 * 1024
MOST_LINE = 4 * MOST_TOLD // 3 + 1024
# What a paste may hold besides text: line breaks and tabs. An escape in
# it could end the paste as the terminal marks it, and type what follows
_NOT_PASTED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# A line break as another system writes it, one all the same
_LINE_BREAK = re.compile(r"\r\n?")


class Key(enum.StrEnum):
    """A key a page has a button for, by tmux's name of it: tmux knows
    what the program in the pane takes for it, arrows have two ways to
    be written."""

    ESCAPE = "Escape"
    INTERRUPT = "C-c"
    TAB = "Tab"
    BACK_TAB = "BTab"
    ENTER = "Enter"
    UP = "Up"
    DOWN = "Down"
    LEFT = "Left"
    RIGHT = "Right"


class Size(NamedTuple):
    """The size of a terminal, in characters."""

    columns: int
    rows: int


# The sizes a window is made: under the first nothing can be read, and
# past the last tmux and the page would hold more than a screen shows
LEAST_SIZE = Size(20, 5)
MOST_SIZE = Size(500, 200)


@dataclass(frozen=True)
class Typed:
    """Text typed, control characters and escapes among it."""

    text: str


@dataclass(frozen=True)
class Pressed:
    """A key pressed."""

    key: Key


@dataclass(frozen=True)
class Pasted:
    """Text pasted, and entered when it says so."""

    text: str
    entered: bool


@dataclass(frozen=True)
class Fitted:
    """The window made a size, or none for the one it has by itself."""

    size: Size | None


type Asked = Typed | Pressed | Pasted | Fitted


def _text(value: object) -> str:
    """Text that can be typed. ValueError for anything else: half of a
    character of two (a lone surrogate) among it, which has no bytes."""
    if not isinstance(value, str) or not 0 < len(value) <= MOST_TYPED:
        raise ValueError("no text of a length that can be typed")
    value.encode()
    return value


def _size(value: object) -> Size | None:
    """The size a window is asked to be made, held to LEAST_SIZE and
    MOST_SIZE. ValueError for what is none."""
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("no size")
    if not all(type(one) is int for one in value):
        raise ValueError("a size is two whole numbers")
    held = zip(LEAST_SIZE, value, MOST_SIZE, strict=True)
    return Size(*(min(max(least, one), most) for least, one, most in held))


def asked(line: bytes) -> Asked:
    """What a line asks for. ValueError for one that asks for nothing
    there is."""
    if len(line) > MOST_ASKED:
        raise ValueError("a line too long")
    try:
        said = json.loads(line)
    except RecursionError:
        raise ValueError("no line of the terminal's") from None
    match said:
        case {"type": "keys", "text": text}:
            return Typed(_text(text))
        case {"type": "key", "key": str(key)}:
            return Pressed(Key(key))
        case {"type": "paste", "text": text}:
            pasted = _NOT_PASTED.sub("", _LINE_BREAK.sub("\n", _text(text)))
            return Pasted(pasted, said.get("enter") is True)
        case {"type": "fit", "size": size}:
            return Fitted(_size(size))
    raise ValueError("nothing the terminal can be asked for")


def _line(said: dict[str, object]) -> bytes:
    return json.dumps(said, separators=(",", ":")).encode() + b"\n"


def asking(wanted: Asked) -> bytes:
    """The line that asks for something, see asked."""
    match wanted:
        case Typed(text):
            return _line({"type": "keys", "text": text})
        case Pressed(key):
            return _line({"type": "key", "key": key.value})
        case Pasted(text, entered):
            return _line({"type": "paste", "text": text, "enter": entered})
        case Fitted(size):
            return _line({"type": "fit", "size": size})


def _parts(data: bytes) -> Iterator[str]:
    for start in range(0, len(data), MOST_TOLD):
        yield base64.b64encode(data[start : start + MOST_TOLD]).decode()


def written(data: bytes) -> Iterator[bytes]:
    """The lines that tell what was written to the terminal."""
    return (_line({"out": part}) for part in _parts(data))


def drawn(size: Size, data: bytes) -> Iterator[bytes]:
    """The lines that tell the terminal drawn anew, the first with its
    size and the rest as what was written to it after."""
    parts = _parts(data)
    yield _line({"screen": next(parts, ""), "size": size})
    for part in parts:
        yield _line({"out": part})


def over(why: str) -> bytes:
    """The line that tells there is no more to show."""
    return _line({"over": why})
