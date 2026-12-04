"""How the launcher ends while it has a session: Ctrl-C is the session's,
and a kill or a terminal that is gone ends the session first, then the
launcher as after any session. Once the session is over, Ctrl-C skips
what can be skipped of what is left to do, never the check of what the
session left behind."""

from __future__ import annotations

import contextlib
import os
import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from ..budget import Budget
from ..docker import docker_ok
from ..errors import Fatal
from ..settings import NAME
from .check.bounded import CHECK_SECONDS

# What tells the launcher to end: a kill, and a terminal that is gone (a
# closed window, a killed Emacs buffer)
END_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
# Seconds between two tries to stop a session the launcher was told to end
STOP_EVERY = 0.5
# What a Ctrl-C once the session is over is told, see Ending.interrupted:
# before the check of what it left behind, and while that is made
SKIPPED = (
    f"Ctrl-C: what is said of this session stops short, {NAME} --trace has it"
    " all. The check of what it left behind is always made."
)
CHECKED = (
    "Ctrl-C: the check of what this session left behind is always made, in"
    f" no more than {CHECK_SECONDS // 60} minutes."
)


@contextmanager
def interrupts_held(ending: Ending) -> Iterator[None]:
    """Keep Ctrl-C from ending the launcher for as long as the block
    lasts: it has to outlive the session to collect what its sidecars
    recorded and to check what it left behind, and Ctrl-C twice is how
    Claude Code is left. Ctrl-C still reaches the session's docker run
    (same foreground process group) and ends the session there, not the
    other commands the launcher runs meanwhile, each in a session of its
    own (see docker of docker.py). Once the session is over it skips what
    can be skipped, see Ending.interrupted. Held with a handler, one that
    is ignored would be ignored by docker too."""
    previous = signal.signal(signal.SIGINT, ending.interrupted)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


class Ending:
    """The launcher being told to end while it has a session, see
    ending_passed_on."""

    def __init__(self, name: str) -> None:
        self._name = name
        # The signal that told it, none while none did
        self.signal: int | None = None
        self._over = threading.Event()
        # Whether docker was started to run the session
        self._ran = False
        # What a Ctrl-C once the session is over stops, see interrupted:
        # the budget of what is said of the session, none until it is
        # made, whether one came before it was, whether the check has
        # begun, and what was said of it, once each
        self._skippable: Budget | None = None
        self._skipped = False
        self._checking = False
        self._said: set[str] = set()

    def told(self, number: int, _frame: object) -> None:
        """The handler of the signals: the first one counts."""
        if self.signal is None:
            self.signal = number
            threading.Thread(target=self._stop_session, daemon=True).start()

    def _stop_session(self) -> None:
        # Until the session is over, not once: its container may not be
        # there yet, and is then started a moment later
        while not self._over.is_set():
            try:
                docker_ok("stop", self._name)
            except Fatal:
                return
            self._over.wait(STOP_EVERY)

    def started(self) -> None:
        """Docker was started to run the session, by whatever started it."""
        self._ran = True

    def session_over(self) -> None:
        self._over.set()

    def interrupted(self, _number: int, _frame: object) -> None:
        """The handler of Ctrl-C while it is held, see interrupts_held.
        While the session runs Ctrl-C is docker's, which has it too. Once
        it is over it stops what can be skipped, what is said of the
        session (see skippable), at the next take of its budget: the
        launcher is left as soon as it can be, the trace has the rest.
        Never the check of what the session left behind, which runs on
        to its end: it matters more than anything else left to do, and
        has a deadline of its own (see check_budget). Said when it is
        pressed, once of each: nothing else answers it, and it can be
        held down."""
        if not self._over.is_set():
            return
        if self._checking:
            said = CHECKED
        else:
            self._skipped = True
            if self._skippable is not None:
                self._skippable.stop()
            said = SKIPPED
        if said not in self._said:
            self._said.add(said)
            _say(said)

    def skippable(self, budget: Budget) -> Budget:
        """The budget of what is said of the session once it is over,
        which a Ctrl-C stops (see interrupted), at once when one came
        already."""
        self._skippable = budget
        if self._skipped:
            budget.stop()
        return budget

    def checking(self) -> None:
        """The check of what the session left behind has begun, which a
        Ctrl-C does not stop, see interrupted."""
        self._checking = True

    @property
    def session_was_run(self) -> bool:
        """Whether docker was started to run the session: until then
        nothing of it can have changed a file. Not when the launcher was
        told to end first, nor when docker could not be started."""
        return self._ran

    def status(self, status: int) -> int:
        """What the launcher ends with: the session's status, or the way
        a shell reports the signal that ended it."""
        return status if self.signal is None else 128 + self.signal


def _say(message: str) -> None:
    """Say from the handler of a signal what warn says: past the buffer
    of sys.stderr, which the code it came in the middle of may be
    writing, a line written whole. Not at all to a terminal that is
    gone."""
    with contextlib.suppress(OSError):
        os.write(2, f"{NAME}: {message}\n".encode())


@contextmanager
def ending_passed_on(name: str) -> Iterator[Ending]:
    """For as long as the block lasts, a signal that would end the
    launcher (see END_SIGNALS) ends the session of that name instead, and
    the launcher then ends as it does after any session: it collects what
    the sidecars recorded, checks what the session left behind and removes
    the proxies no session uses any more. Ended on the spot it would leave
    all of that for the next launch, the socket proxy and the host's
    Docker socket it holds included. A kill that cannot be handled still
    does, see report_unchecked_sessions and Sidecar.left_behind."""
    ending = Ending(name)
    previous = {number: signal.signal(number, ending.told) for number in END_SIGNALS}
    try:
        yield ending
    finally:
        ending.session_over()
        for number, handler in previous.items():
            signal.signal(number, handler)
