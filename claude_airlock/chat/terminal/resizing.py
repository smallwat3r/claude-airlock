"""The signal of a terminal made larger or smaller, taken by the thread
that reads lines alone.

Editline takes the signal over while it reads a line, CPython's request
that the library leave signals alone notwithstanding, which GNU readline
heeds. Its handler lays the line out again then and there, freeing and
taking memory, on whichever thread the signal comes to. When two signals
come close together, each to a thread of its own, the handler runs on
both at once, and the second to put back the handler it found puts back
an address that is no function: the next signal ends the interpreter on
it, as a crash without a word. A chat always has threads at work,
writing what claude says and putting its questions, and a terminal
resized a few times while a question waited ended it so, 11 runs of 12.

So for the time of a chat the signal is blocked on the thread that runs
it, and so on each thread started from it, which starts with the mask of
the thread that starts it. The thread that reads takes the signal while
it reads a line alone, see Console.read: one that came in between comes
then. Editline's handler runs on that thread alone, one signal at a
time. GNU readline's notes the signal for the loop that waits for a key,
on that same thread, which now lays the line out again at once rather
than at the next key.

A thread started before keeps the mask it was started with, and the
signal can still come to it: one that runs alongside a chat, a recorder
of the launcher's, is to be started within kept_from_threads too."""

from __future__ import annotations

import contextlib
import signal
from collections.abc import Iterator

# The signal of a resize, as a set of signals for the mask of a thread
RESIZED = frozenset({signal.SIGWINCH})


@contextlib.contextmanager
def kept_from_threads() -> Iterator[None]:
    """For the time of a chat: the signal of a resize blocked on the
    thread that runs it, and so on each thread started from it meanwhile,
    see the module. As it was after."""
    was = signal.pthread_sigmask(signal.SIG_BLOCK, RESIZED)
    try:
        yield
    finally:
        _put_back(was)


@contextlib.contextmanager
def taken_while_reading() -> Iterator[None]:
    """For the time a line is read: the signal of a resize taken by the
    thread that reads it, see the module. As it was after."""
    was = signal.pthread_sigmask(signal.SIG_UNBLOCK, RESIZED)
    try:
        yield
    finally:
        _put_back(was)


def _put_back(was: set[int | signal.Signals]) -> None:
    """The signal of a resize blocked on this thread again, or not, as
    in the mask it had. What else the mask has is left as it is now."""
    how = signal.SIG_BLOCK if signal.SIGWINCH in was else signal.SIG_UNBLOCK
    signal.pthread_sigmask(how, RESIZED)
