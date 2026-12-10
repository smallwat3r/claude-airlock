"""Where a session connected, as the dashboard puts it together: what is
a connection among the events of a trace, where each went, and what was
done at each place in all (see Destination), for the network of a trace
and for the commands that made the connections (see commands.py)."""

from __future__ import annotations

from dataclasses import dataclass

from ..events import Event, Kind, Who
from ..recording.net.connection import Went
from ..report.records.net_events import asked_for, proxy_request

# What an event of the network that is no connection holds: one of what
# was sent to the model, or of an upload
_UPLOAD_KEYS = ("upload", "answer")


def is_connection(event: Event) -> bool:
    """Whether an event the launcher recorded is of a connection, made by
    the session or to it, or of a request through the egress proxy: not
    of an upload, nor of what was sent to the model."""
    return (
        event.who is Who.SANDBOX
        and event.kind is Kind.NET
        and not any(key in event.fields for key in _UPLOAD_KEYS)
    )


def destination_key(event: Event) -> tuple[str, str, str, object]:
    """Where a connection went: by what, the name of the host, its
    address and the port. Of a request to the egress proxy, the host it
    asked for, the proxy's log has no address of it."""
    values = event.fields
    protocol = str(values.get("protocol") or values.get("transport") or "?")
    if proxy_request(event):
        return protocol, asked_for(values), "", values.get("port")
    return (
        protocol,
        str(values.get("name") or ""),
        str(values.get("address") or ""),
        values.get("port"),
    )


@dataclass(slots=True)
class Destination:
    """Where a session connected, what it did there in all: of what it
    opened, how many were refused and how many never answered, which
    --trace says in red, as it does those the egress proxy denied."""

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
        self.flagged += bool(values.get("flagged"))
        self.inbound += bool(values.get("inbound"))
        self.new = self.new or bool(values.get("new"))
        self.first = min(self.first or event.when, event.when)
        self.last = max(self.last, event.when)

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


def _count(value: object) -> int:
    """A count of a record, none for what is not one."""
    return value if type(value) is int and value > 0 else 0
