"""What the dashboard keeps of what it made, each value with what it was
made of (see Kept), and what it makes in the background, one at a time on
a thread of its own (see Maker): a page is given what is there, and told
or asks again for the rest."""

from __future__ import annotations

import queue
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

# The most values kept, the least lately asked for let go first
MOST_KEPT = 4000

# What makes a value: what it was made of, as it was read, and the value,
# none for one that could not be made
type Make[Value] = Callable[[], tuple[object, Value | None]]


class Kept[Key, Value]:
    """Values, each with what it was made of and when, the least lately
    asked for let go first past most."""

    def __init__(self, most: int = MOST_KEPT):
        self._most = most
        self._kept: OrderedDict[Key, tuple[object, float, Value]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Key) -> tuple[object, float, Value] | None:
        with self._lock:
            found = self._kept.get(key)
            if found is not None:
                self._kept.move_to_end(key)
            return found

    def keep(self, key: Key, made_of: object, value: Value) -> None:
        with self._lock:
            self._kept[key] = (made_of, time.time(), value)
            self._kept.move_to_end(key)
            while len(self._kept) > self._most:
                self._kept.popitem(last=False)


class Maker[Value]:
    """Makes values one at a time, on a thread of its own, and keeps them
    by their keys: get gives a value as last made, and asks for it anew
    once what it is made of changed. done is called once values were made
    and no more are asked for."""

    def __init__(
        self, name: str, most: int = MOST_KEPT, done: Callable[[], None] = lambda: None
    ):
        self.done = done
        self._name = name
        self._kept: Kept[str, Value] = Kept(most)
        self._asked: queue.SimpleQueue[tuple[str, Make[Value]]] = queue.SimpleQueue()
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def get(
        self, key: str, made_of: object, make: Make[Value], kept_for: float = 0.0
    ) -> Value | None:
        """The value of a key as last made, none before it first is. Made
        anew once what it was made of is not made_of, and then no sooner
        than kept_for seconds after it last was."""
        found = self._kept.get(key)
        if found is not None:
            was, at, value = found
            if was == made_of or time.time() - at < kept_for:
                return value
        self._ask(key, make)
        return found[2] if found is not None else None

    def _ask(self, key: str, make: Make[Value]) -> None:
        with self._lock:
            if key in self._pending:
                return
            self._pending.add(key)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._make, name=self._name, daemon=True
                )
                self._thread.start()
        self._asked.put((key, make))

    def _make(self) -> None:
        while True:
            key, make = self._asked.get()
            try:
                made_of, value = make()
            except Exception:  # noqa: BLE001, what it is made of is a session's to write
                made_of, value = None, None
            with self._lock:
                self._pending.discard(key)
            if value is not None:
                self._kept.keep(key, made_of, value)
                if self._asked.empty():
                    self.done()
