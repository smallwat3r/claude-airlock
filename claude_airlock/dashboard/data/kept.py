"""What the dashboard keeps of what it made, each value with what it was
made of (see Kept), and what it makes in the background, one at a time on
a thread of its own (see Maker): a page is given what is there, and told
or asks again for the rest.

What is kept of the projects is kept apart for each (see Grouped): a
session fills the directory of its project's transcripts as it likes,
and what is kept of those must not be what another project's is let go
of for."""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import NamedTuple

# The most values kept, of one group where they are kept apart, the least
# lately asked for let go first
MOST_KEPT = 4000
# Seconds until what could not be made is tried again of what it failed
# of: what failed for want of memory at that moment is then made, and
# what fails for good is said no more often
TRIED_AGAIN_AFTER = 600.0
# Where a value that could not be made is said: the dashboard's standard
# error, which docker keeps
LOG = logging.getLogger(__name__)

# What makes a value: what it was made of, as it was read, and the value,
# none for one that could not be made
type Make[Value] = Callable[[], tuple[object, Value | None]]


class Held[Value](NamedTuple):
    """A value kept: what it was made of, when it was kept, and the
    value."""

    made_of: object
    at: float
    value: Value


class Kept[Key, Value]:
    """Values, each with what it was made of and when, the least lately
    asked for let go first past most."""

    def __init__(self, most: int = MOST_KEPT):
        self._most = most
        self._kept: OrderedDict[Key, Held[Value]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Key) -> Held[Value] | None:
        with self._lock:
            found = self._kept.get(key)
            if found is not None:
                self._kept.move_to_end(key)
            return found

    def keep(self, key: Key, made_of: object, value: Value) -> None:
        with self._lock:
            self._kept[key] = Held(made_of, time.time(), value)
            self._kept.move_to_end(key)
            while len(self._kept) > self._most:
                self._kept.popitem(last=False)


class Grouped[Key, Value]:
    """Values kept apart for each group, most of each, see Kept: a group
    lets go of its own alone. The groups are the projects, which the
    launchers make, not a session."""

    def __init__(self, most: int = MOST_KEPT):
        self._most = most
        self._groups: dict[str, Kept[Key, Value]] = {}
        self._lock = threading.Lock()

    def of(self, group: str) -> Kept[Key, Value]:
        """What is kept of a group."""
        with self._lock:
            found = self._groups.get(group)
            if found is None:
                found = self._groups[group] = Kept(self._most)
            return found


class _Asked[Value](NamedTuple):
    """A value asked for: of which group, by which key, what it would be
    made of as things were then, and what makes it."""

    group: str
    key: str
    made_of: object
    make: Make[Value]


class Maker[Value]:
    """Makes values one at a time, on a thread of its own that runs while
    some are asked for, and keeps them by their keys, those of each group
    apart: get gives a value as last made, and asks for it anew once what
    it is made of changed. One that could not be made is said in the log,
    and not made again until then either, or TRIED_AGAIN_AFTER seconds
    later. done is called once values were made and no more are asked
    for."""

    def __init__(
        self, name: str, most: int = MOST_KEPT, done: Callable[[], None] = lambda: None
    ):
        self.done = done
        self._name = name
        self._kept: Grouped[str, Value] = Grouped(most)
        # What could not be made, each with what it was to be made of
        self._failed: Grouped[str, None] = Grouped(most)
        self._asked: deque[_Asked[Value]] = deque()
        self._pending: set[tuple[str, str]] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def get(
        self,
        key: str,
        made_of: object,
        make: Make[Value],
        kept_for: float = 0.0,
        group: str = "",
    ) -> Value | None:
        """The value of a key of a group as last made, none before it
        first is. Made anew once what it was made of is not made_of, and
        then no sooner than kept_for seconds after it last was."""
        found = self._kept.of(group).get(key)
        if found is not None and (
            found.made_of == made_of or time.time() - found.at < kept_for
        ):
            return found.value
        failed = self._failed.of(group).get(key)
        if (
            failed is None
            or failed.made_of != made_of
            or time.time() - failed.at >= TRIED_AGAIN_AFTER
        ):
            self._ask(_Asked(group, key, made_of, make))
        return found.value if found is not None else None

    def _ask(self, asked: _Asked[Value]) -> None:
        with self._lock:
            if (asked.group, asked.key) in self._pending:
                return
            self._pending.add((asked.group, asked.key))
            self._asked.append(asked)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._make, name=self._name, daemon=True
                )
                self._thread.start()

    def _make(self) -> None:
        """Make what is asked for until nothing is: the thread ends then,
        and the next value asked for starts another."""
        while True:
            with self._lock:
                if not self._asked:
                    self._thread = None
                    return
                asked = self._asked.popleft()
            try:
                made_of, value = asked.make()
            except Exception:
                # What it is made of is a session's to write. A page is
                # given none of it and asks again, every few seconds
                # while it is open: why is said once, for whoever reads
                # the log
                of = f" of {asked.group!r}" if asked.group else ""
                LOG.exception("%s: %r%s could not be made", self._name, asked.key, of)
                self._failed.of(asked.group).keep(asked.key, asked.made_of, None)
                made_of, value = None, None
            with self._lock:
                self._pending.discard((asked.group, asked.key))
                last = not self._asked
            if value is not None:
                self._kept.of(asked.group).keep(asked.key, made_of, value)
                if last:
                    self.done()
