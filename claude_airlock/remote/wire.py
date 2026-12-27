"""What the launchers and the dashboard's container say to each other, a
line of JSON each: of the terminal of a session, over the socket of its
launcher (see door.py), and of a session to be started, over that of
--dashboard (see dashboard/host/starter.py).

Of a terminal the container asks (see Asked):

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

Of a session to be started the container asks once, for a project by the
name of its records (see project_slug), and for nothing else of it:

  {"start": PROJECT}

and is told the process id of its launcher, which its terminal is found
by, or why there is none:

  {"launcher": PID}
  {"refused": WHY}

What a session writes to its terminal is bytes, of which a character can
be cut in two: hence the base64. What the container asks is checked by
the launcher, whatever the container checked before."""

from __future__ import annotations

import base64
import contextlib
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


def _object(line: bytes, most: int) -> dict[str, object]:
    """What a line says, no longer than so many bytes. ValueError for one
    that is no object of JSON."""
    if len(line) > most:
        raise ValueError("a line too long")
    try:
        said = json.loads(line)
    except RecursionError:
        raise ValueError("a line nested too deep") from None
    if isinstance(said, dict):
        return said
    raise ValueError("a line that is no object")


def asked(line: bytes) -> Asked:
    """What a line asks for. ValueError for one that asks for nothing
    there is."""
    said = _object(line, MOST_ASKED)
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


# The longest line that asks for a session, and that answers it
MOST_START = 1024
MOST_ANSWER = 16 * 1024
# The most of why a session was not started that is told, in characters:
# one takes six bytes at the most as JSON writes it, twelve past the Basic
# Multilingual Plane
MOST_WHY = 1000


class NotStarted(Exception):
    """No session was started: why, said to the page."""


def start(project: str) -> bytes:
    """The line that asks for a session in a project."""
    return _line({"start": project})


def start_asked(line: bytes) -> str:
    """The project a line asks for a session in. ValueError for one that
    asks for none."""
    match _object(line, MOST_START):
        case {"start": str(project)} if project:
            return project
    raise ValueError("no session asked for")


def started(launcher: int) -> bytes:
    """The line that tells a session was started."""
    return _line({"launcher": launcher})


def refused(why: str) -> bytes:
    """The line that tells why no session was started."""
    return _line({"refused": why[:MOST_WHY]})


def start_answered(line: bytes) -> int:
    """The process id of the launcher of the session a line tells of.
    NotStarted when it tells why there is none, or tells nothing."""
    with contextlib.suppress(ValueError):
        match _object(line, MOST_ANSWER):
            case {"launcher": int(launcher)} if launcher > 0 and launcher is not True:
                return launcher
            case {"refused": str(why)}:
                raise NotStarted(why)
    raise NotStarted("the launcher did not say whether it started the session")
