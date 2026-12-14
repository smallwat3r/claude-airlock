"""The lists the dashboard's views keep and say, each no longer than so
many with how many there were in all: the first ones added (see Capped),
or the latest (see Latest). And names counted, as a page is given them:
the most counted first (see largest), those outside the project first
(see outside_first), and how many there are and what their counts come
to (see counted_of). A name is the session's to choose: each is said
cleaned and on one line (see flat of events.py)."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field

from ...events import flat
from ...report.transcripts.summary import Counted


@dataclass
class Capped[Item]:
    """The first most of what is added, and how many were in all."""

    most: int
    items: list[Item] = field(default_factory=list)
    count: int = 0

    def add(self, item: Item) -> None:
        self.count += 1
        if len(self.items) < self.most:
            self.items.append(item)


@dataclass
class Latest[Item]:
    """The latest most of what is added, the latest last, and how many
    were in all."""

    most: int
    items: deque[Item] = field(init=False)
    count: int = 0

    def __post_init__(self) -> None:
        self.items = deque(maxlen=self.most)

    def add(self, item: Item) -> None:
        self.count += 1
        self.items.append(item)

    def said(self) -> list[Item]:
        return list(self.items)


def most_of(counts: Counter[str], most: int) -> Counter[str]:
    """The names counted most, no more than most of them, with the count
    of each, the largest first."""
    return Counter(dict(counts.most_common(most)))


def largest(counts: Counter[str], most: int) -> list[dict]:
    """The names counted most, no more than most of them, the largest
    first, each with its count."""
    return [
        {"name": flat(name), "count": count} for name, count in counts.most_common(most)
    ]


def ranked_outside_first(counted: Counted) -> list[tuple[str, int]]:
    """The names counted, those outside the project first, then the most
    counted: those outside are not lost past the most of a list."""
    outside = counted.outside
    return sorted(
        counted.counts.items(), key=lambda item: (item[0] not in outside, -item[1])
    )


def outside_first(counted: Counted, most: int) -> list[dict]:
    """The names counted, no more than most of them, as ranked_outside_first
    ranks them, each with its count and whether it is outside."""
    return [
        {"name": flat(name), "count": count, "outside": name in counted.outside}
        for name, count in ranked_outside_first(counted)[:most]
    ]


def counted_of(counts: Counter[str]) -> dict:
    """How many names there are in all and what their counts come to,
    for a page to say what a list of the most of them leaves out."""
    return {"all": len(counts), "count": sum(counts.values())}
