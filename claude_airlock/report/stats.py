"""What the sessions of a project did, summed up for --trace stats: what
was asked and called and at what cost, the programs run, the files
written, where the sandboxes reached and what they sent there, what was
flagged, and each session on its own. How it is shown is stats_shown.py's.

What its transcripts give is counted from the figures the header of a
session's trace says them by (see Figures of summary.py), each session
once. What the launcher recorded of the sandbox is in the trace of every
session that ran at the time, a transcript does not say which container
wrote it (see name_container), so each event of it is counted once,
however many traces it is in.

Names, paths and commands are the sessions' to write, any number of them:
no more names of each kind are kept than MOST_KEPT, past which they are
counted in the totals and as left out."""

from __future__ import annotations

import operator
import re
from collections import Counter
from collections.abc import Callable, Hashable
from collections.abc import Set as AbstractSet
from dataclasses import astuple, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from ..events import Event, Kind, Who, Wrong
from .records.predicates import (
    asked_for,
    made_connection,
    opens_connection,
    proxied_containers,
    proxy_request,
    stands_out,
    taken_connection,
    to_the_proxy,
)
from .records.tally import RecordTally
from .records.wire import is_upload, seen_on_the_wire, to_the_model
from .session_trace import SessionTrace
from .transcripts.programs import programs
from .transcripts.summary import Tokens

# Of each kind of thing counted by its name (a destination, a program, a
# path), how many names are kept
MOST_KEPT = 10_000
# What the header of a trace says, in capitals, of a record of the
# launcher's that does not hold all of a session's time (see shown.py,
# net_events.py and noted.py): a capture no longer kept or lost, a part
# of one damaged or stopped at its limit, a sidecar that ended early, a
# record of processes with gaps, a proxy's log or a record of notes that
# lost its start or could not be read. Not a body of a request not kept,
# nor a request not seen on the wire: they take nothing from the sums.
NOT_WHOLE = re.compile(
    r"\b(?:INCOMPLETE|NO LONGER KEPT|NOT IN THE TRACE|CANNOT BE READ"
    r"|NOT BE READ|LOST|DAMAGED|STOPPED|GAPS)\b"
)
# The label the part of the header of a trace about the network starts
# with, see network of net_events.py
NETWORK_LABEL = "network"
# The tool whose calls are commands, counted by the programs they run
COMMAND_TOOL = "Bash"
# Who what the transcripts give is of. The rest is what the launcher
# recorded, in the trace of every session that ran at the time, and so
# are the events of these kinds, which the launchers noted of claude or
# a subagent: the requests to the model, what a chat found changed.
FROM_TRANSCRIPTS = frozenset({Who.USER, Who.CLAUDE, Who.AGENT})
NOTED_OF_CLAUDE = frozenset({Kind.REQUEST, Kind.CHANGED})


# What names are put in order by, the highest first: what their counts
# come to, of one key, then of the next
type Rank = Callable[[Counter[str]], tuple[int, ...]]


def by(*keys: str) -> Rank:
    """Names ranked by the counts of those keys, in that order."""
    return lambda counts: tuple(counts[key] for key in keys)


class Tally[Name: Hashable]:
    """Counts by name, each name with counts of its own under keys (how
    often, how often it failed, how many bytes), and their totals. No
    more than MOST_KEPT names: what is added of another is in the totals,
    and counted as left out."""

    def __init__(self) -> None:
        self.counts: dict[Name, Counter[str]] = {}
        self.totals: Counter[str] = Counter()
        self.most_kept = MOST_KEPT
        self.left_out = 0

    def add(self, name: Name, **counts: int) -> None:
        """Add those counts to a name's, a flag as 1."""
        # An empty Counter would keep a flag as it is given
        added = {key: int(count) for key, count in counts.items()}
        self.totals.update(added)
        if name not in self.counts:
            if len(self.counts) >= self.most_kept:
                self.left_out += 1
                return
            self.counts[name] = Counter()
        self.counts[name].update(added)

    def most(self, rank: Rank) -> list[tuple[Name, Counter[str]]]:
        """Every name with its counts, those ranked highest first, then by
        name."""
        by_name = sorted(self.counts.items(), key=lambda item: str(item[0]))
        return sorted(by_name, key=lambda item: rank(item[1]), reverse=True)

    def __len__(self) -> int:
        return len(self.counts)


class Destination(NamedTuple):
    """Where a session reached: by what, which name (the address of one
    that has none) and which port."""

    protocol: str
    name: str
    port: int


class Opened(NamedTuple):
    """A file of secrets a process opened, and what the trace says it is."""

    path: str
    said: str


@dataclass(frozen=True)
class SessionLine:
    """A session on its own: its id, when it last did something, its
    prompts and calls, how many of them failed, what it cost when Claude
    Code says, how much of it was flagged, its title, and whether the
    records of the launcher's it is counted from are whole, see
    not_whole: what is not in them is in none of the sums."""

    session: str
    last: datetime | None
    prompts: int
    calls: int
    failed: int
    cost: float | None
    flagged: int
    title: str
    whole: bool = True


@dataclass(frozen=True)
class Flags:
    """What was flagged, as the headers of the traces count it: what read
    as written to instruct a session, calls that acted outside the
    sandbox, calls of Claude Code's own tools on files of secrets, files
    written outside the project, and entries taken out of transcripts or
    put in where the launcher copied them."""

    injections: int = 0
    outside_sandbox: int = 0
    secrets_calls: int = 0
    outside_project: int = 0
    removed: int = 0
    put_in: int = 0

    def __add__(self, other: Flags) -> Flags:
        return Flags(*map(operator.add, astuple(self), astuple(other)))

    def total(self) -> int:
        return sum(astuple(self))


@dataclass
class Network:
    """What the launcher recorded of the sandboxes: each destination with
    the connections to it, the requests through the egress proxy for it
    (a filtered session's way out), how many of those failed or were
    denied and the bytes either way, the connections made to a session,
    the requests to the model and the uploads elsewhere the capture saw,
    the connections and lookups that stand out, and what the rest of the
    record comes to (see RecordTally): the processes seen to run, the
    files of secrets they opened, and the uses of the doors, those that
    were only counted too.

    A request to the model the capture saw is one placed in an upload it
    saw, of a session whose requests are noted (see on_the_wire), or an
    upload to the model's API that no request was placed in: of any
    other session, each. The upload a request was placed in is no event
    of its own, so neither is counted twice, but where it holds well past
    the requests placed in it, and that one is no request."""

    destinations: Tally[Destination] = field(default_factory=Tally)
    inbound: int = 0
    model_requests: int = 0
    uploads: int = 0
    uploaded: int = 0
    stand_out: int = 0
    record: RecordTally = field(default_factory=RecordTally)
    # What tells apart each event counted, see _event_key. As many as the
    # records the launcher keeps hold, which are bounded: one left out
    # would be counted again from the next trace it is in.
    _counted: set[int] = field(default_factory=set)

    def add(self, event: Event, proxied: AbstractSet[object] = frozenset()) -> None:
        """An event the launcher recorded, the first time it is seen. A
        request to the model the first time it is seen on the wire: the
        trace of another session can have it without the capture of its
        own session, which it is placed in, see on_the_wire. Not the
        connections to the egress proxy of the containers that are
        proxied (by their names, those whose requests through it the
        trace has): those requests are what went through them, counted
        once, by where they asked to go."""
        if event.kind is Kind.REQUEST and not seen_on_the_wire(event):
            # Nor is one that says requests were not noted one by one:
            # they went in uploads no request was placed in, counted so
            return
        key = _event_key(event)
        if key in self._counted:
            return
        self._counted.add(key)
        values = event.fields
        self.stand_out += stands_out(event)
        self.record.add(event)
        if made_connection(event):
            self._add_connection(event, proxied)
        elif proxy_request(event):
            # Over a connection to the proxy, which is counted as one
            self.destinations.add(
                _proxied_to(values),
                requests=1,
                denied=values.get("denied") is True,
                bytes_out=_count(values.get("bytes_out")),
                bytes_in=_count(values.get("bytes")),
            )
        elif taken_connection(event):
            self.inbound += opens_connection(event)
        elif seen_on_the_wire(event):
            self.model_requests += 1
        elif is_upload(event):
            self._add_upload(event)

    @property
    def processes(self) -> int:
        """How many processes were seen to run."""
        return self.record.processes

    @property
    def doors(self) -> Counter[str]:
        """How many times each door was used, the uses only counted too."""
        return self.record.doors

    @property
    def secrets(self) -> Tally[Opened]:
        """Each file of secrets opened, with how many times it was, as a
        Tally of names: no more names than it keeps, those past them
        left out once for each opening, as if added one at a time."""
        secrets: Tally[Opened] = Tally()
        for opened, count in self.record.secrets.items():
            name = Opened(opened.path, opened.said)
            secrets.add(name, opened=count)
            if name not in secrets.counts:
                secrets.left_out += count - 1
        return secrets

    def _add_connection(self, event: Event, proxied: AbstractSet[object]) -> None:
        """A connection, or what was sent another way than over TCP, to
        where it went, see add: counted by the line that says it opened,
        what it carried and whether it failed by the line of what became
        of it (see opens_connection), one line of a connection that never
        opened being both. One left open by what was known of it by the
        end, as its line says, which is the least it carried."""
        if to_the_proxy(event, proxied):
            return
        values = event.fields
        out, back = _count(values.get("bytes_out")), _count(values.get("bytes_in"))
        # Only of one that carried something, the least it did: of one
        # that carried nothing there is nothing to say
        open_ = values.get("at_least") is True and bool(out or back)
        self.destinations.add(
            _destination(values),
            connections=opens_connection(event),
            failed=event.wrong is not Wrong.NO,
            bytes_out=out,
            bytes_in=back,
            **({"left_open": 1} if open_ else {}),
        )

    def _add_upload(self, event: Event) -> None:
        if to_the_model(event):
            # Not one that holds past the requests placed in it, those
            # are counted, see on_the_wire
            self.model_requests += not event.fields.get("placed")
        else:
            self.uploads += 1
            self.uploaded += _count(event.fields.get("bytes_out"))


def _marked(events: list[Event], field: str) -> int:
    """How many events are marked by a field, see session_trace.py: what
    was taken out of a transcript, or put in it."""
    return sum(bool(event.fields.get(field)) for event in events)


@dataclass
class Stats:
    """The sums of the sessions added to it (see add): of a project, of
    the sessions last written since a time when one is given."""

    project: str
    since: float | None = None
    sessions: list[SessionLine] = field(default_factory=list)
    first: datetime | None = None
    last: datetime | None = None
    prompts: int = 0
    not_from_you: int = 0
    calls: Tally[str] = field(default_factory=Tally)
    # The calls of COMMAND_TOOL, which the commands are counted of: as
    # many as there were, whether its name was kept among the calls or not
    command_calls: int = 0
    failed: int = 0
    refused: int = 0
    tokens: Tokens = field(default_factory=Tokens)
    cost: float = 0.0
    costed: int = 0
    flags: Flags = field(default_factory=Flags)
    commands: Tally[str] = field(default_factory=Tally)
    files: Tally[str] = field(default_factory=Tally)
    pages: Tally[str] = field(default_factory=Tally)
    network: Network = field(default_factory=Network)

    def add(self, session: str, traced: SessionTrace) -> None:
        """Add the trace of a session: what its transcripts give as its
        header counts it (see Figures), and what the launcher recorded
        that was not counted yet."""
        figures = traced.figures
        self.first = min(filter(None, [figures.first, self.first]), default=None)
        self.last = max(filter(None, [figures.last, self.last]), default=None)
        self.prompts += figures.prompts
        self.not_from_you += figures.from_outside.total()
        for tool, count in figures.calls.items():
            self.calls.add(tool, calls=count)
        self.command_calls += figures.calls[COMMAND_TOOL]
        self.failed += figures.outcomes.failed
        self.refused += figures.outcomes.refused
        self.tokens += figures.tokens
        if figures.cost is not None:
            self.cost += figures.cost
            self.costed += 1
        written = figures.written
        for path, count in written.counts.items():
            self.files.add(path, writes=count, outside=path in written.outside)
        for host, count in figures.pages.items():
            self.pages.add(host, fetches=count)
        flags = Flags(
            injections=traced.planted,
            outside_sandbox=traced.flagged.outside,
            secrets_calls=traced.flagged.secrets,
            outside_project=len(written.outside),
            removed=_marked(traced.events, "removed"),
            put_in=_marked(traced.events, "put_in"),
        )
        self.flags += flags
        # The containers that went out through the egress proxy, by its
        # requests the trace has of them
        proxied = proxied_containers(traced.events)
        for event in traced.events:
            if event.who in FROM_TRANSCRIPTS and event.kind not in NOTED_OF_CLAUDE:
                self._add_command(event)
            else:
                self.network.add(event, proxied)
        self.sessions.append(
            SessionLine(
                session,
                figures.last,
                figures.prompts,
                figures.calls.total(),
                figures.outcomes.failed,
                figures.cost,
                flags.total(),
                traced.title,
                whole=not not_whole(traced.header),
            )
        )

    def _add_command(self, event: Event) -> None:
        """A command, by the programs it runs (see programs.py), of the
        transcript as the launcher copied it: what was taken out of it or
        put in is flagged."""
        values = event.fields
        given = values.get("input")
        command = given.get("command") if isinstance(given, dict) else None
        if (
            not event.call
            or values.get("tool") != COMMAND_TOOL
            or values.get("removed")
            or values.get("put_in")
            or not isinstance(command, str)
        ):
            return
        failed = values.get("failed") is True
        for program in dict.fromkeys(programs(command)):
            self.commands.add(program, calls=1, failed=failed)

    def latest_first(self) -> list[SessionLine]:
        """The sessions, the one that last did something first."""
        return sorted(
            self.sessions,
            key=lambda one: one.last.timestamp() if one.last else 0.0,
            reverse=True,
        )


def not_whole(header: list[str]) -> bool:
    """Whether the header of a trace says a record of the launcher's that
    the sums are taken from is not whole: no longer kept, lost, damaged,
    stopped at a limit, cut short or not to be read. Of the part from the
    network on, by the words the launcher says that in (see NOT_WHOLE):
    what comes before is the transcript's, written by the session."""
    start = next(
        (at for at, line in enumerate(header) if line.startswith(NETWORK_LABEL)),
        len(header),
    )
    return any(NOT_WHOLE.search(line) for line in header[start:])


def session_stats(
    project_dir: str,
    files: list[Path],
    since: float | None,
    traced: Callable[[Path], SessionTrace],
) -> Stats:
    """The stats of the sessions of a project's transcripts, each traced
    by traced, the earliest first: in the order the launcher copied them,
    see copy_rank."""
    stats = Stats(project_dir, since)
    for path in reversed(files):
        stats.add(path.stem, traced(path))
    return stats


def _event_key(event: Event) -> int:
    """What tells an event the launcher recorded from any other, in every
    trace it is in: what it is, when, of which container, from which port
    of it, and its first line, whose number (see links.py) is not. As a
    hash, of which a set holds the most."""
    values = event.fields
    first = event.details[0] if event.details else ""
    return hash(
        (
            event.what,
            event.when,
            str(values.get("container")),
            str(values.get("source_port")),
            first,
        )
    )


def _destination(values: dict) -> Destination:
    """Where a connection went."""
    return Destination(
        str(values.get("protocol")),
        str(values.get("name") or values.get("address")).lower(),
        _count(values.get("port")),
    )


def _proxied_to(values: dict) -> Destination:
    """Where a request to the egress proxy asked to go, see asked_for."""
    return Destination(
        str(values.get("protocol")), asked_for(values), _count(values.get("port"))
    )


def _count(value: object) -> int:
    """A number the records give (bytes, a port), 0 for none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
