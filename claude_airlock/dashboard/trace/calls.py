"""The calls of a trace paired with their results, as the views of it go
through its events once (see turns.py, timeline.py and troubles.py), and
the slowest of them kept.

A call whose result is told apart from it starts at its own event and
ends at its result's, or after as long as the result says it took. A
call told whole with its result starts at its event and runs for as long
as the result says, and one told whole with none, interrupted or still
running, runs on as one whose result has not come. A result whose call
is not in the trace ran up to it, for as long as it says. Each is said
by the place of its call's event and the first line of it, which say
what it was: those of a result say how it ended."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from ...events import Event, Stage
from .ties import why_of
from .values import one_line, took_of


def tool_of(event: Event) -> str:
    """The tool of a call, as its event names it, on one line."""
    return one_line(event.fields.get("tool")) or event.what


@dataclass(frozen=True)
class Started:
    """A call as its event tells it: when it started, the place of its
    event, its tool, its first line as the trace has it and why Claude
    made it."""

    began: float
    place: int
    tool: str
    line: str
    why: str

    @classmethod
    def of(cls, place: int, event: Event) -> Started:
        line = event.lines[0] if event.lines else ""
        return cls(event.when, place, tool_of(event), line, why_of(event))


@dataclass(order=True, frozen=True)
class Slow:
    """A call among the slowest of a turn, or of a whole trace: how long
    it took, its number and the place of its event, its tool, its first
    line, why Claude made it, and whether it failed. Put in order by how
    long it took alone."""

    seconds: float
    link: str = field(compare=False)
    place: int = field(compare=False)
    tool: str = field(compare=False)
    line: str = field(compare=False)
    why: str = field(compare=False)
    failed: bool = field(compare=False)

    def said(self) -> dict:
        return {
            "seconds": self.seconds,
            "link": self.link,
            "i": self.place,
            "tool": self.tool,
            "line": self.line,
            "why": self.why,
            "failed": self.failed,
        }


@dataclass(frozen=True)
class Ran:
    """A call that ran, by its number, as it started, for how long, and
    whether it failed. Of one whose result has not come, for how long up
    to a time, and whether it runs on past it."""

    link: str
    started: Started
    seconds: float
    failed: bool
    running: bool = False

    @property
    def ended(self) -> float:
        return self.started.began + self.seconds

    @property
    def line(self) -> str:
        """Its first line, on one line and cut to the width of a preview."""
        return one_line(self.started.line)

    def slow(self) -> Slow:
        started = self.started
        return Slow(
            self.seconds,
            self.link,
            started.place,
            started.tool,
            self.line,
            started.why,
            self.failed,
        )


@dataclass
class Calls:
    """The calls whose result has not come yet, by their number, as the
    events of a trace are gone through in the order they happened, see
    add."""

    running: dict[str, Started] = field(default_factory=dict)

    def __len__(self) -> int:
        """How many calls run, their result not come yet."""
        return len(self.running)

    def add(self, place: int, event: Event) -> Ran | None:
        """The event of a call, or of its result told apart from it, at its
        place in the trace: what ran, see the module, none for a call whose
        result has not come."""
        values = event.fields
        stage = values.get("stage")
        if stage == Stage.CALL or values.get("no_result") is True:
            self.running[event.link] = Started.of(place, event)
            return None
        seconds = took_of(values.get("seconds"))
        started = self.running.pop(event.link, None)
        if started is not None:
            seconds = seconds or max(0.0, event.when - started.began)
        elif stage == Stage.RESULT:
            started = Started(event.when - seconds, place, tool_of(event), "", "")
        else:
            started = Started.of(place, event)
        return Ran(event.link, started, seconds, values.get("failed") is True)

    def left(self, until: float, running: bool = True) -> list[Ran]:
        """The calls whose result has not come, each having run until a
        time, and running on past it or not, in the order they started."""
        return [
            Ran(link, started, max(0.0, until - started.began), False, running)
            for link, started in self.running.items()
        ]


def keep_slowest(heap: list[Slow], slow: Slow, most: int) -> None:
    """Keep a call in a heap of the slowest, no more than most of them,
    while it is among them."""
    if len(heap) < most:
        heapq.heappush(heap, slow)
    else:
        heapq.heappushpop(heap, slow)
