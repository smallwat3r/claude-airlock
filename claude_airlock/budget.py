"""What a piece of work whose size a session decides may still take: time
until a deadline, and, as the work counts them, bytes and steps.

A session writes the transcripts a trace reads, the files the check of
what it left behind looks at, what a follower holds and what a question
shows, and can make any of them as large as it likes. A bound on each
item (a file, a call, a line) does not bound the whole: a few megabytes
written the right way can have the launcher work for hours, or hold
gigabytes. So whatever does such work is given a Budget, which it takes
from as it goes, and stops once that is spent, saying what it left out
and why (see said): never a quiet session in the place of one that was
not all looked at.

Once spent a budget stays spent, so that what is left out is all that
comes after one point. A deadline is a backstop for what no count of
bytes or steps foresaw: where two looks are compared, as the check
compares the start of a session with its end, counts cut both at the same
place, a clock does not, and what the clock cut is to be said as such.
The user can stop the work too (see stop), as a second Ctrl-C does with
what can be skipped as a session ends.

Where the work that comes first is the session's to make as large as it
likes and what comes after is not, a part of the budget can be kept for
the second (see short_of): a trace reads the transcripts, which the
session writes, before the capture, which is the record taken from
outside it, and a transcript written to spend the budget must not leave
the capture unread."""

from __future__ import annotations

import enum
import time
from collections.abc import Callable


class Spent(enum.Enum):
    """Why a budget is spent, see Budget.spent."""

    TIME = enum.auto()
    BYTES = enum.auto()
    STEPS = enum.auto()
    # The user stopped the work, see Budget.stop
    STOPPED = enum.auto()


class Budget:
    """What a piece of work may still take: until a deadline, so many
    seconds from when the budget is made, and no more bytes or steps
    than given, none for no bound of that kind. What a byte and a step
    are is the work's to count: bytes read or held, lines compared, files
    looked at. One budget is taken from by all the work it bounds, one
    trace of every transcript it reads, one check of every file."""

    def __init__(
        self,
        seconds: float,
        *,
        most_bytes: int | None = None,
        most_steps: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.seconds = seconds
        self.most_bytes = most_bytes
        self.most_steps = most_steps
        self._clock = clock
        self._deadline = clock() + seconds
        self._bytes = 0
        self._steps = 0
        self._spent: Spent | None = None
        # Set from a handler of a signal, which may come between any two
        # lines of the work: an assignment, read at the next take
        self._stopped = False
        # Of a part, see _part: the budget it is stopped with, and the
        # one that takes what it takes too, which a part by time has not
        self._whole: Budget | None = None
        self._taken_of: Budget | None = None

    @property
    def spent(self) -> Spent | None:
        """Why the budget is spent, none while it is not: once it is, it
        stays so. A part (see short_of, by_time) is stopped with its
        whole."""
        if self._spent is None:
            if self._stopped or (self._whole is not None and self._whole._stopped):
                self._spent = Spent.STOPPED
            elif self._clock() >= self._deadline:
                self._spent = Spent.TIME
        return self._spent

    def take(self, *, size: int = 0, steps: int = 0) -> bool:
        """Take what the next piece of the work costs, so many bytes and
        steps, before it is done. Whether it is within the budget, and is
        to be done: not once the budget is spent, nor when this piece
        would spend it, which is then left out with all that comes after
        it. What a part that stops short of its whole takes (see
        short_of), the whole takes too."""
        if self.spent is not None:
            return False
        if self.most_bytes is not None and self._bytes + size > self.most_bytes:
            self._spent = Spent.BYTES
            return False
        if self.most_steps is not None and self._steps + steps > self.most_steps:
            self._spent = Spent.STEPS
            return False
        whole = self._taken_of
        if whole is not None and not whole.take(size=size, steps=steps):
            self._spent = whole.spent
            return False
        self._bytes += size
        self._steps += steps
        return True

    def short_of(self, kept: int) -> Budget:
        """A part of this budget for the work that comes first, which
        stops so many bytes short of what is left of it: those are kept
        for the work after, which takes from this one and has them
        however much the first wanted. What the part takes this one takes
        too. It has all the steps left, and is spent apart by its bytes
        and its steps: past them the work after goes on. It is past the
        same deadline as this one, and stopped with it."""
        left = self.bytes_left()
        steps = None if self.most_steps is None else self.most_steps - self._steps
        part = self._part(None if left is None else max(0, left - kept), steps)
        part._taken_of = self
        return part

    def by_time(self) -> Budget:
        """A part of this budget for work that takes none of its bytes
        or steps, and is to stop all the same once its time is up: past
        the same deadline as this one and stopped with it, whatever of
        this one the work before has spent."""
        return self.apart(None, None)

    def apart(self, most_bytes: int | None, most_steps: int | None) -> Budget:
        """A part of this budget for work that has counts of its own, of
        so many bytes and steps, and takes none of this one's: what it is
        given to do can neither spend this one nor be left undone for
        what did. Past the same deadline as this one and stopped with
        it."""
        return self._part(most_bytes, most_steps)

    def _part(self, most_bytes: int | None, most_steps: int | None) -> Budget:
        """A budget of so many bytes and steps, past the same deadline as
        this one and stopped with it."""
        part = Budget(
            self.seconds,
            most_bytes=most_bytes,
            most_steps=most_steps,
            clock=self._clock,
        )
        part._deadline = self._deadline
        part._whole = self
        return part

    def fits(self, size: int) -> bool:
        """Whether so many bytes could be taken now, without taking them:
        what would spend the budget whole can be left out, and the rest
        of the work done with what is left."""
        left = self.bytes_left()
        return self.spent is None and (left is None or size <= left)

    def bytes_said(self) -> str:
        """The bound of bytes as a line says it ("4,096 MB"), empty for
        none."""
        return "" if self.most_bytes is None else _amount(self.most_bytes)

    def bytes_left(self) -> int | None:
        """How many bytes may still be taken, none for no bound: what to
        read at most, so that a read is not refused whole for being
        larger than what is left. 0 once the budget is spent."""
        if self.spent is not None:
            return 0
        if self.most_bytes is None:
            return None
        return max(0, self.most_bytes - self._bytes)

    def stop(self) -> None:
        """Have the work stop at its next take, as the user asked: safe
        from the handler of a signal and from another thread."""
        self._stopped = True

    def said(self) -> str:
        """Why the work stopped short, to end the line that says what it
        left out: "past its limit of 30 seconds", "stopped by Ctrl-C".
        Empty while the budget is not spent."""
        spent = self.spent
        if spent is None:
            return ""
        if spent is Spent.STOPPED:
            return "stopped by Ctrl-C"
        if spent is Spent.TIME:
            limit = f"{self.seconds:g} seconds"
        elif spent is Spent.BYTES:
            limit = _amount(self.most_bytes or 0)
        else:
            limit = f"{self.most_steps:,} steps"
        return f"past its limit of {limit}"


def _amount(count: int) -> str:
    """A number of bytes as a limit is said: in MB from one up."""
    return f"{count >> 20:,} MB" if count >= 1 << 20 else f"{count:,} bytes"
