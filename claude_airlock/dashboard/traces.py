"""The trace of a conversation as the dashboard holds it: what --trace
says of it, made once (see traced_session of session_trace.py) and kept
in the forms a page asks for.

  - Each event as --trace --json writes it, whole (see event_json), for
    the page that shows one event, and its lines as --trace shows them,
    for the list. What tells events apart for a filter (who, what,
    whether it is a call, whether it tells of something wrong) is kept
    on its own, and the lines in small letters for what a page looks
    for in them.
  - What its events come to: where it connected and how much it carried,
    what it looked up, what it ran, the files of secrets its processes
    opened, how it used its memory and CPU, its uses of the doors.
  - The header and the figures of the trace, as its header says them.

A session can write any amount of anything, so what is kept of a trace
is bounded (see MOST_KEPT_BYTES): past it, events are kept without what
their one page would show, and the page says --trace has it."""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..events import Event, Kind, Who, Wrong
from ..recording.net.connection import Went
from ..report.layout import event_json
from ..report.records.net_events import (
    asked_for,
    made_connection,
    proxied_containers,
    proxy_request,
    to_the_proxy,
)
from ..report.session_trace import SessionTrace
from ..report.transcripts.summary import Figures, Flagged

# The most bytes of the events of one trace kept whole, as JSON: past it,
# those after are kept without their one page, see TraceView.full
MOST_KEPT_BYTES = 96 << 20
# Of each event, the lines kept and how long each is kept, as --trace
# cuts one without --verbose
LINES_KEPT = 200
LINE_KEPT = 4096
# Of each event, the lines a list gives and how long each is there: the
# rest is on the event's own page
LINES_LISTED = 14
LINE_LISTED = 1200
# How many of each list of what a trace comes to are given, the largest
# first (with how many there are in all, see _counted), and the most
# points of a series of health
MOST_LISTED = 200
MOST_POINTS = 720
# What an event of the network that is no connection holds: one of what
# was sent to the model, or of an upload
_UPLOAD_KEYS = ("upload", "answer")


def _cut(text: str, most: int) -> str:
    """A text no longer than most, the rest said to be there."""
    if len(text) <= most:
        return text
    return f"{text[:most]} ... {len(text) - most} characters more"


@dataclass(frozen=True)
class Shown:
    """What a list says of an event and what a filter tells it by."""

    when: float
    who: str
    what: str
    call: bool
    wrong: int
    link: str
    lines: tuple[str, ...]
    alerts: tuple[int, ...]
    # The lines in small letters, for a search
    text: str

    def listed(self, index: int) -> dict:
        """The event as a list of them gives it, its first lines alone."""
        lines = [_cut(line, LINE_LISTED) for line in self.lines[:LINES_LISTED]]
        return {
            "i": index,
            "t": self.when,
            "who": self.who,
            "what": self.what,
            "call": self.call,
            "wrong": self.wrong,
            "link": self.link,
            "lines": lines,
            "more_lines": max(0, len(self.lines) - LINES_LISTED),
            "alerts": [at for at in self.alerts if at < LINES_LISTED],
        }


def shown_of(event: Event) -> Shown:
    lines = tuple(_cut(line, LINE_KEPT) for line in event.lines[:LINES_KEPT])
    return Shown(
        event.when,
        event.who.value,
        event.what,
        event.call,
        int(event.wrong),
        event.link,
        lines,
        tuple(sorted(at for at in event.alerts if at < LINES_KEPT)),
        "\n".join(lines).lower(),
    )


@dataclass(frozen=True)
class Choice:
    """The events a page asks for: of whom, of what, the calls alone or
    the rest alone, those that tell of something wrong alone or the rest
    alone, and those whose lines hold every one of some texts. Each empty
    or none for any."""

    who: frozenset[str] = frozenset()
    what: frozenset[str] = frozenset()
    call: bool | None = None
    wrong: bool | None = None
    texts: tuple[str, ...] = ()

    def takes(self, shown: Shown) -> bool:
        return (
            (not self.who or shown.who in self.who)
            and (not self.what or shown.what in self.what)
            and (self.call is None or shown.call is self.call)
            and (self.wrong is None or (shown.wrong > int(Wrong.NO)) is self.wrong)
            and all(text in shown.text for text in self.texts)
        )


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


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _used(value: object) -> tuple[float | None, float | None]:
    """What a health event says was used of something, and its limit."""
    if not isinstance(value, dict):
        return None, None
    return _number(value.get("used")), _number(value.get("limit"))


def health_point(event: Event) -> dict | None:
    """A point of the series of a session's health, none for an event
    that holds no figure (a process ended for want of memory)."""
    values = event.fields
    memory, memory_limit = _used(values.get("memory"))
    pids, pids_limit = _used(values.get("pids"))
    cpu = _number(values.get("cpu"))
    if memory is None and pids is None and cpu is None:
        return None
    stalled = values.get("stalled")
    return {
        "t": event.when,
        "memory": memory,
        "memory_limit": memory_limit,
        "pids": pids,
        "pids_limit": pids_limit,
        "cpu": cpu,
        "cpus": _number(values.get("cpus")),
        "stalled": _number(stalled.get("memory"))
        if isinstance(stalled, dict)
        else None,
        "flagged": str(values.get("flagged") or ""),
    }


def thinned[Point](points: Sequence[Point], most: int = MOST_POINTS) -> list[Point]:
    """No more than most points of a series, spread evenly over it, the
    last always among them."""
    if len(points) <= most:
        return list(points)
    step = len(points) / most
    kept = [points[int(at * step)] for at in range(most - 1)]
    return [*kept, points[-1]]


def _largest(counts: Counter[str], most: int = MOST_LISTED) -> list[dict]:
    return [{"name": name, "count": count} for name, count in counts.most_common(most)]


def _counted(counts: Counter[str]) -> dict:
    """How many names a list has in all and what their counts come to,
    for a page to say what its MOST_LISTED leave out."""
    return {"all": len(counts), "count": sum(counts.values())}


@dataclass
class Tally:
    """What the events of a trace come to, made as they are gone through
    once, see add. proxied: the containers that went out through the
    egress proxy, see proxied_containers, whose connections to it are
    counted by what they asked it for, as --trace counts them."""

    proxied: AbstractSet[object] = frozenset()
    kinds: Counter[str] = field(default_factory=Counter)
    who: Counter[str] = field(default_factory=Counter)
    wrong: int = 0
    destinations: dict[tuple, Destination] = field(default_factory=dict)
    lookups: int = 0
    lookups_failed: int = 0
    names: set[str] = field(default_factory=set)
    programs: Counter[str] = field(default_factory=Counter)
    secrets: Counter[str] = field(default_factory=Counter)
    listening: Counter[str] = field(default_factory=Counter)
    doors: Counter[str] = field(default_factory=Counter)
    doors_denied: int = 0
    health: list[dict] = field(default_factory=list)
    out_of_memory: int = 0
    first: float | None = None
    last: float | None = None

    def add(self, event: Event) -> None:
        self.kinds[event.what] += 1
        self.who[event.who.value] += 1
        self.wrong += event.wrong > Wrong.NO
        self.first = min(self.first or event.when, event.when)
        self.last = max(self.last or event.when, event.when)
        if event.who is Who.SANDBOX:
            self._add_recorded(event)

    def _add_recorded(self, event: Event) -> None:
        """What the launcher recorded of the sandbox: the session cannot
        name a tool after its kinds and pass for one here."""
        values = event.fields
        kind = event.kind
        if is_connection(event):
            self._add_connection(event)
        elif kind is Kind.DNS:
            self.lookups += 1
            self.lookups_failed += bool(values.get("error"))
            if isinstance(values.get("name"), str):
                self.names.add(values["name"])
        elif kind is Kind.EXEC:
            exe = values.get("exe") or ""
            self.programs[os.path.basename(str(exe)) or "?"] += 1
        elif kind is Kind.SECRET:
            self.secrets[
                f"{values.get('path', '?')} ({values.get('secret', '?')})"
            ] += 1
        elif kind is Kind.LISTEN:
            self.listening[
                f"{values.get('address', '?')}:{values.get('port', '?')}"
            ] += 1
        elif kind is Kind.HEALTH:
            self._add_health(event)
        elif event.what in ("ssh-agent", "docker"):
            self.doors[event.what] += 1
            self.doors_denied += bool(values.get("denied"))

    def _add_connection(self, event: Event) -> None:
        if made_connection(event) and to_the_proxy(event, self.proxied):
            return
        key = destination_key(event)
        found = self.destinations.get(key)
        if found is None:
            found = self.destinations[key] = Destination(*key)
        found.add(event)

    def _add_health(self, event: Event) -> None:
        point = health_point(event)
        if point is not None:
            self.health.append(point)
        if event.fields.get("out_of_memory") or event.fields.get("gone"):
            self.out_of_memory += 1

    def said(self) -> dict:
        destinations = sorted(
            self.destinations.values(), key=Destination.rank, reverse=True
        )
        return {
            "kinds": dict(self.kinds.most_common()),
            "who": dict(self.who),
            "wrong": self.wrong,
            "first": self.first,
            "last": self.last,
            "network": {
                "connections": sum(one.count for one in destinations),
                "destinations": len(destinations),
                "denied": sum(one.denied for one in destinations),
                "refused": sum(one.refused for one in destinations),
                "unanswered": sum(one.unanswered for one in destinations),
                "new": sum(one.new for one in destinations),
                "bytes_out": sum(one.bytes_out for one in destinations),
                "bytes_in": sum(one.bytes_in for one in destinations),
                "listed": [one.said() for one in destinations[:MOST_LISTED]],
            },
            "dns": {
                "lookups": self.lookups,
                "failed": self.lookups_failed,
                "names": len(self.names),
            },
            "programs": _largest(self.programs),
            "secrets": _largest(self.secrets),
            "listening": _largest(self.listening),
            "counted": {
                "programs": _counted(self.programs),
                "secrets": _counted(self.secrets),
                "listening": _counted(self.listening),
            },
            "doors": {"uses": dict(self.doors), "denied": self.doors_denied},
            "health": {
                "points": thinned(self.health),
                "samples": len(self.health),
                "out_of_memory": self.out_of_memory,
            },
        }


def figures_said(figures: Figures) -> dict:
    """The figures of a session's transcripts, see Figures, as values."""
    tokens = figures.tokens
    written = figures.written
    return {
        "first": _epoch(figures.first),
        "last": _epoch(figures.last),
        "prompts": figures.prompts,
        "from_outside": dict(figures.from_outside),
        "calls": sum(figures.calls.values()),
        "by_tool": dict(figures.calls.most_common()),
        "failed": figures.outcomes.failed,
        "refused": figures.outcomes.refused,
        "tokens": {
            "out": tokens.out,
            "in": tokens.read,
            "cached": tokens.cached,
            "steps": tokens.steps,
        },
        "cost": figures.cost,
        "written": _largest(written.counts),
        "written_outside": sorted(written.outside)[:MOST_LISTED],
        "pages": _largest(figures.pages),
        "counted": {
            "written": _counted(written.counts),
            "written_outside": _counted(Counter(written.outside)),
            "pages": _counted(figures.pages),
        },
    }


def flagged_said(planted: int, flagged: Flagged) -> dict:
    return {
        "injection": planted,
        "outside_sandbox": flagged.outside,
        "secrets": flagged.secrets,
    }


def _epoch(when: datetime | None) -> float | None:
    return when.timestamp() if when else None


@dataclass(frozen=True)
class TraceView:
    """A trace as the dashboard keeps it, see the module: the
    conversation it is of, when it was made, its header and title, the
    figures of its transcripts and how many of what it read or called were
    flagged, each event as a list shows it and whole (none for one past
    MOST_KEPT_BYTES), and what its events come to. Of a trace that could
    not be made, why, with nothing else."""

    path: Path
    made: float
    header: tuple[str, ...] = ()
    title: str = ""
    figures: dict = field(default_factory=dict)
    flagged: dict = field(default_factory=dict)
    shown: tuple[Shown, ...] = ()
    full: tuple[str | None, ...] = ()
    tally: dict = field(default_factory=dict)
    why: str = ""
    # The stamps of the files it was made of, see stamps of
    # conversations.py, for whoever keeps it to tell when it is stale
    made_of: object = None

    @property
    def bytes(self) -> int:
        """About how much it holds, for what keeps several to bound."""
        whole = sum(len(one) for one in self.full if one is not None)
        listed = sum(len(shown.text) * 2 for shown in self.shown)
        return whole + listed + 512 * len(self.shown)

    def chosen(self, choice: Choice) -> list[int]:
        """The places of the events a choice takes, in the order they
        happened."""
        return [at for at, shown in enumerate(self.shown) if choice.takes(shown)]

    def summary(self) -> dict:
        return {
            "id": self.path.stem,
            "made": self.made,
            "title": self.title,
            "header": list(self.header),
            "figures": self.figures,
            "flagged": self.flagged,
            "events": len(self.shown),
            "tally": self.tally,
            "why": self.why,
        }


def made_view(
    path: Path, traced: SessionTrace, made: float, made_of: object = None
) -> TraceView:
    """The view of a trace, its events gone through once, see Tally."""
    session = path.stem
    tally = Tally(proxied_containers(traced.events))
    shown: list[Shown] = []
    full: list[str | None] = []
    kept = 0
    for event in traced.events:
        tally.add(event)
        shown.append(shown_of(event))
        whole = event_json(session, event) if kept < MOST_KEPT_BYTES else None
        kept += len(whole or "")
        full.append(whole)
    return TraceView(
        path,
        made,
        tuple(traced.header),
        traced.title,
        figures_said(traced.figures),
        flagged_said(traced.planted, traced.flagged),
        tuple(shown),
        tuple(full),
        tally.said(),
        made_of=made_of,
    )


def whole_event(view: TraceView, index: int) -> dict | None:
    """One event of a trace with all that is kept of it: its lines, and
    its values as --trace --json writes them, none where they were past
    what is kept. None for a place that holds none."""
    if not 0 <= index < len(view.shown):
        return None
    shown = view.shown[index]
    whole = view.full[index]
    return {
        **shown.listed(index),
        "lines": list(shown.lines),
        "more_lines": 0,
        "alerts": list(shown.alerts),
        "values": json.loads(whole) if whole is not None else None,
    }


def listed_events(view: TraceView, places: Iterable[int]) -> list[dict]:
    return [view.shown[at].listed(at) for at in places]
