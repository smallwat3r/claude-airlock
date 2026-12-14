"""Where sessions reached on the network, as a trace tells it, for what
sums a session up besides --trace stats (see stats.py): the pages of the
dashboard.

A trace tells of one connection in several events: the connection, and
in events of their own what stands out of it, a request of plain HTTP it
carried, what was sent over it and what came back. And the connections of
a filtered session go to the egress proxy, where each asked to go is in
the proxy's log. So what an event tells of a place is said here once (see
told_of), by what the events are taken for (see predicates.py): whatever
counts places asks, and takes no event for a connection another way.

The events of the network of some sessions are made here as their trace
makes them (see network_events), for what tells of a session's stay
without a conversation of it to trace."""

from __future__ import annotations

import enum
from collections.abc import Set as AbstractSet
from typing import NamedTuple

from ...events import Event, Kind, Who, flat
from .net_events import network
from .predicates import (
    asked_for,
    made_connection,
    proxy_request,
    stands_out,
    taken_connection,
    to_the_proxy,
)
from .recorded import Recorded


class Place(NamedTuple):
    """Where a connection went: by what, the name of the host, its
    address and the port. Of a request through the egress proxy, the host
    it asked for: the proxy's log has no address of it. The name as a
    line of the trace shows it, cleaned and on one line (see flat): it is
    the session's to choose."""

    protocol: str
    name: str
    address: str
    port: object


class Tells(enum.Enum):
    """What an event of the network tells of the place it names."""

    # A connection there: one the session made, a request it made through
    # the egress proxy, or a connection made to it
    CONNECTION = enum.auto()
    # What stands out of a connection there, in an event of its own: the
    # connection is told by another
    NOTICE = enum.auto()


def place_of(event: Event) -> Place:
    """The place an event of the network names, see Place."""
    values = event.fields
    protocol = str(values.get("protocol") or values.get("transport") or "?")
    if proxy_request(event):
        return Place(protocol, flat(asked_for(values)), "", values.get("port"))
    return Place(
        protocol,
        flat(values.get("name") or ""),
        str(values.get("address") or ""),
        values.get("port"),
    )


def told_of(event: Event, proxied: AbstractSet[object] = frozenset()) -> Tells | None:
    """What an event tells of the place it names, none for one that tells
    of no place. Only what the launcher recorded of the sandbox does: a
    session cannot name a tool after a kind of those and pass for one.

    A connection is one as --trace stats counts them (see Network.add of
    stats.py). Not one a proxied container made to the egress proxy
    (proxied, see proxied_containers): its requests went over it, and are
    counted by where they asked to go. Nor a request of plain HTTP, an
    upload or an answer, each of which went over a connection that is
    counted. What stands out of a connection names where that went, and
    is no connection more. The one that says more stood out than are kept
    names no place."""
    if event.who is not Who.SANDBOX:
        return None
    if made_connection(event):
        return None if to_the_proxy(event, proxied) else Tells.CONNECTION
    if proxy_request(event) or taken_connection(event):
        return Tells.CONNECTION
    if event.kind is Kind.NET and stands_out(event) and "address" in event.fields:
        return Tells.NOTICE
    return None


def network_events(recorded: Recorded) -> list[Event]:
    """What some sessions did on the network, as the events their trace
    has of it, see network: the requests of the filtered ones through the
    egress proxy, by its log, what the capture of each holds, and what
    was recorded of the processes of those given with a record of them.
    Each event says which container it is of, see name_container. Without
    each answer of the resolver, which a trace has with --verbose alone:
    no place is counted by them."""
    _, events = network(recorded, False)
    return events
