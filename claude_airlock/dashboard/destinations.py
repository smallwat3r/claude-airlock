"""Where a session connected, as the dashboard puts it together: what was
done at each place in all (see Destination), for the network of a trace,
for the commands that made the connections (see commands.py) and for the
page of the network (see reach.py). Which events of a trace are of a
connection, and where each went, is the trace's to say, see told_of of
reached.py."""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from ..events import Event
from ..recording.net.connection import Went
from ..report.records.net_events import proxy_request
from ..report.records.reached import Place, Tells, place_of, told_of


@dataclass(slots=True)
class Destination:
    """Where a session connected, what it did there in all: of what it
    opened, how many were refused and how many never answered, which
    --trace says in red, as it does those the egress proxy denied, and
    how many times something stood out of one."""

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

    def add(self, event: Event) -> None:
        values = event.fields
        self.count += 1
        self.bytes_out += _count(values.get("bytes_out"))
        # What came back of a request to the egress proxy is its size
        back = values.get("bytes") if proxy_request(event) else values.get("bytes_in")
        self.bytes_in += _count(back)
        self.denied += bool(values.get("denied"))
        if not values.get("inbound"):
            outcome = values.get("outcome")
            self.refused += outcome == Went.REFUSED
            self.unanswered += outcome == Went.NO_ANSWER
        self.inbound += bool(values.get("inbound"))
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

    @property
    def failed(self) -> int:
        """How many of its connections were not made."""
        return self.refused + self.unanswered

    def rank(self) -> tuple[int, int, int, int]:
        """What puts the places that most need a look first: those denied,
        then those not answered, then by what was carried and how often."""
        return (self.denied, self.failed, self.bytes_out + self.bytes_in, self.count)

    def said(self) -> dict:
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
        }


def add_told(
    places: dict[Place, Destination],
    event: Event,
    proxied: AbstractSet[object] = frozenset(),
) -> bool:
    """Add what an event tells of the place it names to what was done
    there, see told_of: a connection, or what stands out of one, which
    is no connection more. Whether it told of a place. proxied: the
    containers whose connections to the egress proxy are counted by what
    they asked it for, see proxied_containers."""
    told = told_of(event, proxied)
    if told is None:
        return False
    place = place_of(event)
    found = places.get(place)
    if found is None:
        found = places[place] = Destination(*place)
    if told is Tells.CONNECTION:
        found.add(event)
    else:
        found.notice(event)
    return True


def _count(value: object) -> int:
    """A count of a record, none for what is not one."""
    return value if type(value) is int and value > 0 else 0
