"""What looks at the line being typed, run by the thread that reads it,
between two keys.

Readline takes a key without the GIL. A thread that asks it for the line
meanwhile reads memory as it is written: glibc ends the interpreter for a
line that grew while it was decoded, in the middle of a chat, with either
library.

So the thread that reads is asked, by a signal. It waits for a key in a
select of Python's own, outside of the library. Any signal ends that, and
Python then runs its handler, as it does for Ctrl-C: the line stands
still for as long as that runs. One that comes while a key is taken ends
no wait, so it is sent until it is answered.

The signal is SIGURG: nothing is done for one that nobody handles, and
neither library takes it over. A read of the terminal it comes in goes on
(see siginterrupt), which editline needs: it waits for the rest of some
keys, and for all of a search of the lines typed (Ctrl-R), within the
first key of them, and takes a read that was interrupted for the end of
what is typed. What is asked then has no answer until that is over, and
whoever asks looks itself: the library waits, with the line as it was
before that key, and only what ends the key right then could still be in
the middle of it.

GNU readline waits for the rest of a key in a select too, after Esc in its
vi mode. A signal ends that one, and has it take the key for done: an
arrow key whose bytes come apart would be Esc and a few letters. None is
sent for as long, see Library.within_key.

Not PyOS_InputHook, which Python calls in the same place: it does so
before it looks at a Ctrl-C, whose handler would run within the hook,
where what it raises is dropped."""

from __future__ import annotations

import contextlib
import queue
import signal
import threading
import time
from collections.abc import Callable, Iterator

# What has the thread that reads look, see the module
LOOK = signal.SIGURG
# How long one signal is given to be answered, in seconds, before the next
ASKED_AGAIN = 0.002
# How long to ask for, in seconds: a key takes no time, a machine that is
# busy some hundredths of one. Past it the thread is within a key that is
# not done, and is given the time of one signal by each that asks until it
# gets to one: what is written waits for as long
ANSWER_WAIT = 0.25


class BetweenKeys:
    """Has the thread that reads lines look at the one being typed. It
    says when it reads, the others ask, one at a time. within_key says
    whether the library waits where no signal is to come, see the module."""

    def __init__(self, within_key: Callable[[], bool] = lambda: False) -> None:
        self._within_key = within_key
        # Held where the thread that reads starts or stops, for what is
        # done by whether it does
        self._turn = threading.Lock()
        self._reader: int | None = None
        # What the signal is to do
        self._asked: Callable[[], None] | None = None
        # Whether the thread that reads was last seen within a key, not to
        # be waited for: until it next gets to look, for whoever asked
        self._held_up = False

    @contextlib.contextmanager
    def reading(self) -> Iterator[None]:
        """For the time the library reads a line: have what is asked for
        done by this thread. Only the main one is given signals by
        Python, a chat reads in no other."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        previous = signal.signal(LOOK, self._look)
        signal.siginterrupt(LOOK, False)
        with self._turn:
            self._reader = threading.get_ident()
            self._held_up = False
        try:
            yield
        except SystemError as problem:
            # Ctrl-C came with the signal: input() has the handlers of
            # signals run once more with KeyboardInterrupt raised, and
            # what this one returns is then taken for a bug in it
            if isinstance(problem.__cause__, KeyboardInterrupt):
                raise KeyboardInterrupt from None
            raise
        finally:
            with self._turn:
                self._reader = None
            signal.signal(LOOK, previous)

    def ask[T](self, look: Callable[[], T]) -> T:
        """What look returns, called where the library is at rest: by the
        thread that reads while it does, by this one while none reads, or
        where that thread does not get to it, see ANSWER_WAIT."""
        # One of its own: an answer that comes too late is nobody's. And
        # one a handler can put into whatever it came in the middle of
        answers: queue.SimpleQueue[T] = queue.SimpleQueue()
        self._asked = lambda: answers.put(look())
        until = time.monotonic() + (0 if self._held_up else ANSWER_WAIT)
        while True:
            with self._turn:
                reader = self._reader
                if reader is None or reader == threading.get_ident():
                    return look()
                if not self._within_key():
                    signal.pthread_kill(reader, LOOK)
            with contextlib.suppress(queue.Empty):
                return answers.get(timeout=ASKED_AGAIN)
            if time.monotonic() >= until:
                self._held_up = True
                return look()

    def _look(self, _number: int, _frame: object) -> None:
        """The handler of the signal: do what is asked, once however many
        of them came for it."""
        self._held_up = False
        asked, self._asked = self._asked, None
        if asked is not None:
            asked()
