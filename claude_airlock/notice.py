"""What the launcher says of itself to the user."""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TextIO

from .events import flat
from .settings import NAME


class UserLeft(Exception):
    """What the launcher says to the user cannot be written: the terminal
    is gone (a write to it fails with EIO), or the pipe it went through
    (EPIPE), a closed window or a killed Emacs that sent no hangup. What is
    left to say is said to nobody: the check of what a session left
    behind is kept for the next launch to say, see _run_kept of tamper.py.
    No OSError, which what goes on around a write is often let to fail
    with, for it to end what says it."""


def unheard(stream: TextIO | None) -> bool:
    """Whether what is written to a stream goes nowhere, though a write
    to it does not fail: there is none, or it is the null device, as for
    a launch with 2>/dev/null or one a program started keeping none of
    what it says. A pipe or a file is taken to be read."""
    if stream is None:
        return True
    try:
        return os.path.samestat(os.fstat(stream.fileno()), os.stat(os.devnull))
    except (OSError, ValueError):
        return False


def said(stream: TextIO, text: str) -> None:
    """Write to the user and flush it, or raise UserLeft."""
    try:
        stream.write(text)
        stream.flush()
    except OSError as problem:
        raise UserLeft(str(problem)) from problem


# What a thread has what it says of its own told to, see warnings_to
_held = threading.local()


@contextmanager
def warnings_to(say: Callable[[str], None]) -> Iterator[None]:
    """Have what this thread warns of meanwhile told to say, where the user
    would be: for a thread that works behind a session, whose terminal is
    Claude's screen (see errors_in of docker.py, which does so with what
    docker says)."""
    before = getattr(_held, "say", None)
    _held.say = say
    try:
        yield
    finally:
        _held.say = before


def warn(message: str, *more: str) -> None:
    """Say something of the launcher's own to the user, on the errors: a
    line under its name, and the lines that go with it. Never on the
    output, which is the session's or a report's. What is said names
    what a session made, a file by the name it gave it: nothing of it
    drives the terminal, and the line under its name stays the one line
    it is, as each of the lines that go with it does, so that a name can
    neither erase what was said nor pass for another line of it, one of
    the launcher's own among them. What ends a launch (Fatal) is said
    here too. To whoever the thread has it told to instead, see
    warnings_to."""
    say: Callable[[str], None] | None = getattr(_held, "say", None)
    if say is not None:
        say("\n".join(map(flat, (message, *more))))
        return
    lines = [f"{NAME}: {flat(message)}", *map(flat, more)]
    said(sys.stderr, "\n".join(lines) + "\n")
