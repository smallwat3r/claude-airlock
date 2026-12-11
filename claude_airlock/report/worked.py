"""What a making works out, kept for the next making of the same thing
(see Worked): of a running session's trace, which grows by a few lines
between two, most of what the next works out is what the last did."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

# What an entry holds besides its value, of a key that is a digest of 32
# bytes: the key and its place in the dict, measured at 117 bytes
ENTRY_HELD = 128


class Worked[Key, Value]:
    """The values a making worked out, each by what it was worked out of
    alone, kept for the next making (see making): a value the last one
    worked out is given again, not worked out anew, so each is what
    working it out again would give. What is held between two is what
    the last asked for: bytes counts it, by what size says each value
    holds and ENTRY_HELD for each.

    With once, a value is given once a making: what holds the same is
    worked out anew the next time, each value is one of its own, as it
    would be worked out anew, for what tells them apart by what they are
    and not by what they hold."""

    def __init__(
        self, once: bool = False, size: Callable[[Value], int] | None = None
    ) -> None:
        self._once = once
        self._size = size
        self._last: dict[Key, Value] = {}
        self._now: dict[Key, Value] = {}
        self.bytes = 0
        # Whether a making runs: a value is worked out within one alone,
        # or nothing would let it go, and one at a time, or the one within
        # would let go of what the other worked out
        self._making = False

    def __len__(self) -> int:
        return len(self._now)

    @contextmanager
    def making(self) -> Iterator[None]:
        """While a making runs: what the last one worked out is given, and
        what this one does not ask for is let go of as it ends. Refused
        within another."""
        if self._making:
            raise RuntimeError("a making within a making")
        self._last, self._now, self.bytes = self._now, {}, 0
        self._making = True
        try:
            yield
        finally:
            self._last = {}
            self._making = False

    def of(self, key: Key, work: Callable[[], Value]) -> Value:
        """The value worked out of what key stands for: as this making or
        the last worked it out, else as work does now, kept. Refused
        outside a making."""
        if not self._making:
            raise RuntimeError("worked out outside a making")
        if not self._once and key in self._now:
            return self._now[key]
        found = self._last.pop(key) if key in self._last else work()
        if self._size is not None:
            if key in self._now:
                self.bytes -= ENTRY_HELD + self._size(self._now[key])
            self.bytes += ENTRY_HELD + self._size(found)
        self._now[key] = found
        return found
