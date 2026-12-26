"""Where a session connected, as the dashboard puts it together: what was
done at each place in all (see Destination), for the network of a trace,
for the commands that made the connections (see commands.py) and for the
page of the network (see reach.py). Which events of a trace are of a
connection, and where each went, is the trace's to say, see told_of of
reached.py. And what was carried there over time, drawn as a line of
blocks in a column of a table (see Traffic)."""

from __future__ import annotations

import math
from array import array
from collections.abc import Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field

from ...events import Event
from ...recording.net.connection import Went
from ...report.records.predicates import opens_connection, proxy_request
from ...report.records.reached import Place, Tells, place_of, told_of


@dataclass(frozen=True)
class Drawing:
    """How what was carried to a place over a span is drawn: in buckets
    of the span, each of the same length, one of levels high each, from
    the finer ones it is kept in as it comes, no more of them than kept,
    the finest of 2**finest seconds."""

    buckets: int
    levels: int
    kept: int
    finest: int


# 24 buckets: a column as wide as a host's name, beside the figures of
# the place, and enough to tell a burst at the start of a session from
# use all through it: of an hour, each is two and a half minutes. Eight
# levels, the blocks from a lower one eighth to a full one. Kept in a
# power of two of finer ones, more than four times as many: of a session
# that reaches a place all through it, each holds some two fifths of a
# bucket at most, and a connection is drawn no further than that from
# when it began. The finest of a 64th of a second, which a session of
# seconds is drawn in.
TRAFFIC = Drawing(buckets=24, levels=8, kept=128, finest=-6)
# A time past what any clock says, some 35,000 years from 1970 either
# way: of a record a session wrote, left out of the drawing, which a
# time so far would make one bucket of
FAR = 2.0**40


@dataclass(frozen=True)
class Drawn:
    """What was carried to a place over a span, as drawn: the level of
    each bucket, the most carried in one, by what it is measured (bytes,
    or connections of a place none was carried to), how long a bucket
    is, none of a span of no length, all of it then in the first, and
    when the span starts."""

    levels: tuple[int, ...]
    most: float
    by: str
    seconds: float
    start: float

    def said(self) -> dict:
        return {
            "levels": list(self.levels),
            "most": round(self.most),
            "by": self.by,
            "seconds": self.seconds,
            "start": self.start,
        }


def _zeros(length: int) -> array[float]:
    return array("d", [0.0]) * length


@dataclass(slots=True)
class Traffic:
    """What was carried to and from a place over time, and in how many
    connections, by when each began: in buckets of 2**scale seconds from
    the one at base, a bucket as many of them from the epoch, made twice
    as long as needed to hold them all in TRAFFIC.kept. Its memory is
    bounded whatever a session did, and it is drawn over any span, see
    drawn. Buckets of the epoch, two can be added together, see merge."""

    scale: int = TRAFFIC.finest
    base: int = 0
    connections: array[float] = field(default_factory=lambda: _zeros(0))
    carried: array[float] = field(default_factory=lambda: _zeros(0))

    def add(self, when: float, connections: int, carried: int) -> None:
        """Add what was carried from a time on, by so many connections."""
        if not abs(when) < FAR:
            return
        index = math.floor(when * 2.0**-self.scale)
        at = index - self.base
        if not self.connections or not 0 <= at < len(self.connections):
            self._hold(self.scale, index, index)
            at = math.floor(when * 2.0**-self.scale) - self.base
        self.connections[at] += connections
        self.carried[at] += carried

    def merge(self, other: Traffic) -> None:
        """Add what was carried to the same place another time."""
        if not other.connections:
            return
        scale = max(self.scale, other.scale)
        gap = scale - other.scale
        last = other.base + len(other.connections) - 1
        self._hold(scale, other.base >> gap, last >> gap)
        gap = self.scale - other.scale
        for at, count in enumerate(other.connections):
            to = ((other.base + at) >> gap) - self.base
            self.connections[to] += count
            self.carried[to] += other.carried[at]

    def _hold(self, scale: int, low: int, high: int) -> None:
        """Make the buckets hold those from low to high, of 2**scale
        seconds, and those held: of that length or longer, as long as
        needed to hold them all in TRAFFIC.kept."""
        if self.connections:
            gap = scale - self.scale
            low = min(low, self.base >> gap)
            high = max(high, (self.base + len(self.connections) - 1) >> gap)
        while high - low >= TRAFFIC.kept:
            scale, low, high = scale + 1, low >> 1, high >> 1
        length = high - low + 1
        if self.connections and scale == self.scale and low == self.base:
            # Later than any held, as connections mostly come
            grown = length - len(self.connections)
            self.connections.extend(_zeros(grown))
            self.carried.extend(_zeros(grown))
            return
        connections, carried = _zeros(length), _zeros(length)
        gap = scale - self.scale
        for at, count in enumerate(self.connections):
            to = ((self.base + at) >> gap) - low
            connections[to] += count
            carried[to] += self.carried[at]
        self.scale, self.base = scale, low
        self.connections, self.carried = connections, carried

    def drawn(self, start: float, end: float) -> Drawn | None:
        """What was carried over a span, in TRAFFIC.buckets of it, none
        where nothing was. What each bucket held is shared among those
        drawn by how much of it each covers, so steady use is drawn
        level: of what it held out of the span, the part in it."""
        buckets = TRAFFIC.buckets
        span = end - start
        if not 0 < span < math.inf:
            span = 0.0
        counts, sizes = [0.0] * buckets, [0.0] * buckets
        width = 2.0**self.scale
        for at, count in enumerate(self.connections):
            size = self.carried[at]
            if not count and not size:
                continue
            low = (self.base + at) * width
            for to, part in _shares(low, width, start, span):
                counts[to] += count * part
                sizes[to] += size * part
        by = "bytes" if any(sizes) else "connections"
        amounts = sizes if any(sizes) else counts
        most = max(amounts)
        if not most:
            return None
        levels = tuple(map(_level, amounts, counts, [most] * buckets))
        return Drawn(levels, most, by, span / buckets, start)


def _shares(
    low: float, width: float, start: float, span: float
) -> Iterator[tuple[int, float]]:
    """The buckets drawn over a span that one held from low covers, each
    with the share of it that falls in it: all of it in the first of a
    span of no length, and in the nearest of one wholly out of it."""
    buckets = TRAFFIC.buckets
    if not span:
        yield 0, 1.0
        return
    first = min(max((low - start) / span * buckets, 0.0), float(buckets))
    last = min(max((low + width - start) / span * buckets, 0.0), float(buckets))
    if last <= first:
        yield min(int(first), buckets - 1), 1.0
        return
    for to in range(int(first), min(math.ceil(last), buckets)):
        part = (min(last, to + 1) - max(first, to)) / (last - first)
        if part > 0:
            yield to, part


def _level(amount: float, count: float, most: float) -> int:
    """How high a bucket is drawn: of the most carried in one, never none
    of one where something was carried or a connection made."""
    if amount > 0:
        return max(1, math.ceil(amount / most * TRAFFIC.levels))
    return 1 if count else 0


@dataclass(slots=True)
class Destination:
    """Where a session connected, what it did there in all: of what it
    opened, how many were refused and how many never answered, which
    --trace says in red, as it does those the egress proxy denied, and
    how many times something stood out of one. And what it carried there
    over time, of a place it is kept of (see add_told)."""

    protocol: str
    name: str
    address: str
    port: object
    count: int = 0
    bytes_out: int = 0
    bytes_in: int = 0
    denied: int = 0
    refused: int = 0
    unanswered: int = 0
    flagged: int = 0
    inbound: int = 0
    new: bool = False
    first: float = 0.0
    last: float = 0.0
    traffic: Traffic | None = None

    def add(self, event: Event) -> None:
        """Add a connection or a request: counted by the line that says it
        opened, what it carried and how it went by the line of what
        became of it, one line of one that never opened being both (see
        opens_connection)."""
        values = event.fields
        opens = opens_connection(event)
        self.count += opens
        sent = _count(values.get("bytes_out"))
        self.bytes_out += sent
        # What came back of a request to the egress proxy is its size
        back = values.get("bytes") if proxy_request(event) else values.get("bytes_in")
        self.bytes_in += _count(back)
        if self.traffic is not None:
            self.traffic.add(event.when, int(opens), sent + _count(back))
        self.denied += bool(values.get("denied"))
        if not values.get("inbound"):
            outcome = values.get("outcome")
            self.refused += outcome == Went.REFUSED
            self.unanswered += outcome == Went.NO_ANSWER
        self.inbound += opens and bool(values.get("inbound"))
        self.new = self.new or bool(values.get("new"))
        self._seen(event.when)

    def notice(self, event: Event) -> None:
        """Add what stands out of a connection made here: its connection
        is counted by the event of its own."""
        self.flagged += 1
        self._seen(event.when)

    def _seen(self, when: float) -> None:
        self.first = min(self.first or when, when)
        self.last = max(self.last, when)

    def merge(self, other: Destination) -> None:
        """Add what was done at the same place another time."""
        self.count += other.count
        self.bytes_out += other.bytes_out
        self.bytes_in += other.bytes_in
        self.denied += other.denied
        self.refused += other.refused
        self.unanswered += other.unanswered
        self.flagged += other.flagged
        self.inbound += other.inbound
        self.new = self.new or other.new
        self.first = min(self.first or other.first, other.first or self.first)
        self.last = max(self.last, other.last)
        if self.traffic is not None and other.traffic is not None:
            self.traffic.merge(other.traffic)

    @property
    def failed(self) -> int:
        """How many of its connections were not made."""
        return self.refused + self.unanswered

    def rank(self) -> tuple[int, int, int, int]:
        """What puts the places that most need a look first: those denied,
        then those not answered, then by what was carried and how often."""
        return (self.denied, self.failed, self.bytes_out + self.bytes_in, self.count)

    def drawn(self, span: tuple[float | None, float | None] | None) -> dict | None:
        """What it carried over a span, as drawn, see Traffic.drawn: none
        without a span, or of a place it is not kept of."""
        if span is None or self.traffic is None:
            return None
        start, end = span
        if start is None or end is None:
            return None
        drawn = self.traffic.drawn(start, end)
        return drawn.said() if drawn is not None else None

    def said(self, span: tuple[float | None, float | None] | None = None) -> dict:
        """What it is, and what it carried over a span, of a trace from
        the first of the conversation's own events to the last (see
        Tally.own of traces.py), as drawn."""
        return {
            "protocol": self.protocol,
            "name": self.name,
            "address": self.address,
            "port": self.port,
            "count": self.count,
            "bytes_out": self.bytes_out,
            "bytes_in": self.bytes_in,
            "denied": self.denied,
            "refused": self.refused,
            "unanswered": self.unanswered,
            "flagged": self.flagged,
            "inbound": self.inbound,
            "new": self.new,
            "first": self.first,
            "last": self.last,
            "traffic": self.drawn(span),
        }


def add_told(
    places: dict[Place, Destination],
    event: Event,
    proxied: AbstractSet[object] = frozenset(),
    timed: bool = True,
) -> bool:
    """Add what an event tells of the place it names to what was done
    there, see told_of: a connection, or what stands out of one, which
    is no connection more. Whether it told of a place. proxied: the
    containers whose connections to the egress proxy are counted by what
    they asked it for, see proxied_containers. timed: whether what was
    carried there over time is kept, see Traffic, which a place kept long
    after the trace is read leaves out."""
    told = told_of(event, proxied)
    if told is None:
        return False
    place = place_of(event)
    found = places.get(place)
    if found is None:
        traffic = Traffic() if timed else None
        found = places[place] = Destination(*place, traffic=traffic)
    if told is Tells.CONNECTION:
        found.add(event)
    else:
        found.notice(event)
    return True


def _count(value: object) -> int:
    """A count of a record, none for what is not one."""
    return value if type(value) is int and value > 0 else 0
