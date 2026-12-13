"""The context of a conversation over its time, as the turns of its view
say it (see turns.py): what each step of Claude's own read, which is the
whole conversation so far, and how much of that came from the cache, with
the compactions that summed it up and the steps the cache missed for. A
subagent's steps read a context of their own, and are not of it.

A long conversation has thousands of steps, more than a chart draws: past
MOST_POINTS, the steps are taken in runs of the same length, and of each
run the one that read the most is said, for a chart to keep its peaks."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..events import Event, Kind, Who, flat
from ..report.brief import PREVIEW_WIDTH
from ..report.transcripts.entries import INPUT_TOKENS

MOST_POINTS = 2000
# The most compactions and cache misses said, the first ones: either is
# rare, and a chart marks each
MOST_MARKS = 200


def _count(value: object) -> int:
    """A count an event says, none of what is no count."""
    return value if type(value) is int and value >= 0 else 0


def _known(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _line(value: object) -> str:
    """Text the session gave, on one line and cut to the width of a
    preview."""
    return flat(value)[:PREVIEW_WIDTH] if isinstance(value, str) else ""


def thinned(
    points: list[tuple[float, int, int]], most: int
) -> list[tuple[float, int, int]]:
    """As many points as most at the most: in runs of the same length, of
    each the one that read the most, the first of those that did."""
    if len(points) <= most:
        return points
    run = math.ceil(len(points) / most)
    return [
        max(points[start : start + run], key=lambda point: point[1])
        for start in range(0, len(points), run)
    ]


@dataclass
class Context:
    """The context of a conversation, as its events tell it, see the
    module."""

    # Of each step, when, what it read and how much of that was cached
    points: list[tuple[float, int, int]] = field(default_factory=list)
    compactions: list[dict] = field(default_factory=list)
    misses: list[dict] = field(default_factory=list)
    marks_more: int = 0

    def add(self, event: Event) -> None:
        """One of the events of the trace, those of Claude's steps and
        compactions taken."""
        if event.who is Who.AGENT:
            return
        values = event.fields
        if event.kind is Kind.STEP and event.who is Who.CLAUDE:
            read = sum(_count(values.get(key)) for key in INPUT_TOKENS)
            cached = min(read, _count(values.get("cache_read_input_tokens")))
            self.points.append((event.when, read, cached))
            missed = _count(values.get("cache_missed"))
            if missed:
                self._mark(
                    self.misses,
                    {
                        "t": event.when,
                        "read": missed,
                        "why": _line(values.get("cache_missed_why")),
                    },
                )
        elif event.kind is Kind.COMPACT:
            self._mark(
                self.compactions,
                {
                    "t": event.when,
                    "before": _known(values.get("pre_tokens")),
                    "after": _known(values.get("post_tokens")),
                    "trigger": _line(values.get("trigger")),
                },
            )

    def _mark(self, marks: list[dict], mark: dict) -> None:
        if len(self.compactions) + len(self.misses) >= MOST_MARKS:
            self.marks_more += 1
            return
        marks.append(mark)

    def said(self) -> dict:
        points = thinned(self.points, MOST_POINTS)
        return {
            "steps": len(self.points),
            "points": [list(point) for point in points],
            "peak": max((point[1] for point in self.points), default=0),
            "compactions": self.compactions,
            "misses": self.misses,
            "marks_more": self.marks_more,
        }
