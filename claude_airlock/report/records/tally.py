"""What the launcher recorded of a sandbox comes to, counted once for
whatever sums it up: --trace stats (see Network of stats.py) and the
dashboard's view of a trace (see Tally of dashboard/trace/traces.py),
each of which says, cuts and ranks it as it shows it. The programs seen
to run, the files of secrets opened that were not their openers' to
read, the uses of the doors and those refused, the lookups and the
sockets that waited for connections (see RecordTally).

Which event is which is predicates.py's to say. Where the session
connected is counted by what each event tells of a place, see told_of of
reached.py and Network of stats.py."""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from typing import NamedTuple

from ...events import Event, Kind, Who
from .predicates import opened_secret, refused, stands_out, uses_of

# What a value of an event is said as where the event has none of it
UNNAMED = "?"


class Opened(NamedTuple):
    """A file of secrets a process opened that was not its own to read, as
    its event names it: its path, the kind of secrets it holds, and what
    the trace says that is (see said of secrets.py)."""

    path: str
    kind: str
    said: str


@dataclass
class Listened:
    """The sockets that waited for connections at one address: how many
    times on each of its ports, and whether the address is past the
    sandbox's loopback, which its network reaches (see Listener.open of
    processes.py)."""

    open: bool = False
    ports: Counter[str] = field(default_factory=Counter)

    def add(self, values: dict) -> None:
        self.open |= values.get("open") is True
        self.ports[str(values.get("port", UNNAMED))] += 1


def _named(values: dict, name: str) -> str:
    return str(values.get(name, UNNAMED))


@dataclass
class RecordTally:
    """What the events the launcher recorded of a sandbox come to, each
    added once (see add): the programs seen to run, by the name of their
    file, the files of secrets opened that were not their openers' to
    read (see opened_secret), the uses of each door and those of them the
    session was refused, those only counted too (see uses_of and
    refused), the lookups the resolver answered, those that failed and
    the names looked up, but those that stand out, which are events of
    their own (see stands_out), and the sockets that waited for
    connections, by their address."""

    programs: Counter[str] = field(default_factory=Counter)
    secrets: Counter[Opened] = field(default_factory=Counter)
    doors: Counter[str] = field(default_factory=Counter)
    refused: Counter[str] = field(default_factory=Counter)
    lookups: int = 0
    lookups_failed: int = 0
    names: set[str] = field(default_factory=set)
    listening: dict[str, Listened] = field(default_factory=dict)

    def add(self, event: Event) -> None:
        """An event, of what the launcher recorded of the sandbox alone:
        a session cannot name a tool after a kind of those and pass for
        one, nor be the sandbox."""
        if event.who is not Who.SANDBOX:
            return
        kind = event.kind
        values = event.fields
        if kind is Kind.DNS:
            self._add_lookup(event)
        elif kind is Kind.EXEC:
            exe = values.get("exe") or ""
            self.programs[os.path.basename(str(exe)) or UNNAMED] += 1
        elif opened_secret(event):
            opened = Opened(
                *(_named(values, key) for key in ("path", "secret", "said"))
            )
            self.secrets[opened] += 1
        elif kind is Kind.LISTEN:
            address = _named(values, "address")
            self.listening.setdefault(address, Listened()).add(values)
        elif kind in (Kind.SSH_AGENT, Kind.DOCKER):
            # A line can stand for uses that were only counted, some of
            # them refused, see uses_of
            self.doors[event.what] += uses_of(event)
            self.refused[event.what] += refused(event)

    def _add_lookup(self, event: Event) -> None:
        """A lookup, by its answer. What stands out of one is an event of
        its own, one for each thing that does, as of a connection (see
        told_of of reached.py): it is of a lookup that is kept, and no
        lookup more."""
        if stands_out(event):
            return
        values = event.fields
        self.lookups += 1
        self.lookups_failed += bool(values.get("error"))
        if isinstance(values.get("name"), str):
            self.names.add(values["name"])

    @property
    def processes(self) -> int:
        """How many processes were seen to run."""
        return self.programs.total()
