"""Doing something next to a session while the launcher waits on it."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from .notice import warn

# How often wait_for asks again
ASK_EVERY = 0.2
# How many seconds the work of in_background is waited for once it is
# told to stop, at the most: what it does last is a recorder's last look,
# the copies of what a session wrote last among them, seconds of a disk's
# at the most. Past it a launcher holding Ctrl-C would leave the user no
# way out but to kill it.
ENDING_WAIT = 120.0


@contextmanager
def in_background(
    work: Callable[..., None], *args: object
) -> Iterator[threading.Thread]:
    """Run work in a thread for as long as the block lasts. It is given
    its arguments and then an event, which is set when the block is left:
    work has to return soon after, it is waited for no longer than
    ENDING_WAIT. The block is left at a session's end, with Ctrl-C held,
    and work that does not end then (a lock another launcher holds, a
    disk that does not answer) would hold the launcher for ever: it is
    left to go on as the launcher does without it, until it ends, and
    that is said, by the name of the work. Gives the thread, which is
    still alive once the block is left where the work did not end: what
    is done after it must not take it to be over.

    Work that fails ends alone, the session goes on without it: said
    when the block is left, by the name of the work. A thread has
    nowhere to raise what it ended on, and one that ended on something
    unforeseen would leave its work undone without a word, for the rest
    of the session."""
    stop = threading.Event()
    failed: Exception | None = None

    def run() -> None:
        nonlocal failed
        try:
            work(*args, stop)
        except Exception as error:  # noqa: BLE001
            # Whatever it is: kept to be said
            failed = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        stop.set()
        thread.join(ENDING_WAIT)
        name = getattr(work, "__name__", "work").strip("_").replace("_", " ")
        if thread.is_alive():
            warn(
                f"what the launcher does next to a session did NOT END ({name})"
                f" within {ENDING_WAIT:g} seconds of being told to, it was left"
                " to go on: what it had still to do may not be done"
            )
        elif failed is not None:
            warn(
                f"what the launcher does next to a session FAILED ({name}) and"
                " was not done for the rest of it:",
                repr(failed),
            )


def wait_for[Found](ask: Callable[[], Found], stop: threading.Event) -> Found | None:
    """Ask until the answer is something, every ASK_EVERY seconds, and
    return it. None when stop is set first."""
    while not (answer := ask()):
        if stop.wait(ASK_EVERY):
            return None
    return answer
