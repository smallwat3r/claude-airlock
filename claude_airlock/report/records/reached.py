"""Where sessions reached on the network, as a trace tells it, for what
sums a session up besides --trace stats (see stats.py): the pages of the
dashboard.

The events of the network of some sessions are made here as their trace
makes them (see network_events), for what tells of a session's stay
without a conversation of it to trace."""

from __future__ import annotations

from ...events import Event
from .net_events import network
from .recorded import Recorded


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
