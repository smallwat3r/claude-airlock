"""The trace of a conversation as the dashboard holds it: what --trace
says of it, made once (see traced_session of session_trace.py) and kept
in the forms a page asks for.

  - Each event as --trace --json writes it, whole (see event_json), for
    the page that shows one event, and its lines as --trace shows them,
    for the list: the first of them (see LINES_KEPT), with how many more
    it has. What tells events apart for a filter (who, what, whether it
    is a call, whether it tells of something wrong) is kept on its own,
    and the lines in small letters for what a page looks for in them,
    those past the ones kept too (see MOST_SEARCHED).
  - What its events come to: where it connected and how much it carried,
    what it looked up, what it ran, the files of secrets its processes
    opened, how it used its memory and CPU, its uses of the doors.
  - The commands it ran, with where each connected (see commands.py).
  - The header and the figures of the trace, as its header says them.

A session can write any amount of anything, so what is kept of a trace
is bounded (see MOST_KEPT_BYTES): past it, events are kept without what
their one page would show, and the page says --trace has it."""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..events import Event, Kind, Who, Wrong, flat
from ..report.layout import event_json
from ..report.records.net_events import proxied_containers, stands_out
from ..report.records.reached import Place
from ..report.session_trace import SessionTrace
from ..report.transcripts.summary import Figures, Flagged
from .commands import Commands, made_commands
from .destinations import Destination, add_told

# The most bytes of the events of one trace kept whole, as JSON: past it,
# those after are kept without their one page, see TraceView.full
MOST_KEPT_BYTES = 96 << 20
# Of each event, the lines kept and how long each is kept, as --trace
# cuts one without --verbose
LINES_KEPT = 200
LINE_KEPT = 4096
# Of each event, the most characters of its lines a search looks through,
# from its first: the lines that are not kept and what is cut of a line
# too, as much as the lines kept hold at the most
MOST_SEARCHED = LINES_KEPT * LINE_KEPT
# Of each event, the lines a list gives and how long each is there: the
# rest is on the event's own page
LINES_LISTED = 14
LINE_LISTED = 1200
# What an event of a view takes besides its strings: what holds them,
# its tuples and its numbers
EVENT_BYTES = 512
# How many of each list of what a trace comes to are given, the largest
# first (with how many there are in all, see _counted), and the most
# points of a series of health
MOST_LISTED = 200
MOST_POINTS = 720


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
    # Its first lines, see LINES_KEPT
    lines: tuple[str, ...]
    alerts: tuple[int, ...]
    # Its lines in small letters, for a search, see MOST_SEARCHED
    text: str
    # How many lines it has past those kept: --trace has them
    more: int = 0

    def listed(self, index: int) -> dict:
        """The event as a list of them gives it, its first lines alone,
        with how many more it has."""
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
            "more_lines": max(0, len(self.lines) - LINES_LISTED) + self.more,
            "alerts": [at for at in self.alerts if at < LINES_LISTED],
        }


def _searched(lines: Sequence[str]) -> str:
    """The lines of an event in small letters, for a search: all of them
    whole, as far as MOST_SEARCHED characters."""
    taken = []
    left = MOST_SEARCHED
    for line in lines:
        if left <= 0:
            break
        taken.append(line[:left])
        left -= len(line) + 1
    return "\n".join(taken).lower()


def shown_of(event: Event) -> Shown:
    lines = event.lines
    kept = tuple(_cut(line, LINE_KEPT) for line in lines[:LINES_KEPT])
    return Shown(
        event.when,
        event.who.value,
        event.what,
        event.call,
        int(event.wrong),
        event.link,
        kept,
        tuple(sorted(at for at in event.alerts if at < LINES_KEPT)),
        _searched(lines),
        max(0, len(lines) - LINES_KEPT),
    )


@dataclass(frozen=True)
class Choice:
    """The events a page asks for: of whom, of what, the calls alone or
    the rest alone, those that tell of something wrong alone or the rest
    alone, and those whose lines hold every one of some texts. Each empty
    or none for any. And those of none of some who, nor of some what: a
    page that wants all kinds but one names that one, not every other,
    of which a session makes as many as it names tools."""

    who: frozenset[str] = frozenset()
    what: frozenset[str] = frozenset()
    call: bool | None = None
    wrong: bool | None = None
    texts: tuple[str, ...] = ()
    not_who: frozenset[str] = frozenset()
    not_what: frozenset[str] = frozenset()

    def takes(self, shown: Shown) -> bool:
        return (
            (not self.who or shown.who in self.who)
            and (not self.what or shown.what in self.what)
            and shown.who not in self.not_who
            and shown.what not in self.not_what
            and (self.call is None or shown.call is self.call)
            and (self.wrong is None or (shown.wrong > int(Wrong.NO)) is self.wrong)
            and all(text in shown.text for text in self.texts)
        )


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
    """The names counted most, each as a line of the trace shows it,
    cleaned and on one line: a name is the session's to choose."""
    return [
        {"name": flat(name), "count": count} for name, count in counts.most_common(most)
    ]


def _most(counts: Counter[str], most: int = MOST_LISTED) -> dict[str, int]:
    """The names counted most with the count of each, the largest first,
    for what a page looks up by its name: a session names as many tools
    as it likes."""
    return dict(counts.most_common(most))


def _kinds(counts: Counter[str]) -> dict[str, int]:
    """How many events there are of each kind, of those there are most of
    (see _most), a call being of the kind its tool names. With every kind
    that is no tool's name among them, however few events it has: they
    are few (see Kind), and a page counts the choices it offers by them."""
    said = _most(counts)
    for kind in Kind:
        if counts[kind]:
            said[kind.value] = counts[kind]
    return said


def _counted(counts: Counter[str]) -> dict:
    """How many names a list has in all and what their counts come to,
    for a page to say what its MOST_LISTED leave out."""
    return {"all": len(counts), "count": sum(counts.values())}


@dataclass
class Tally:
    """What the events of a trace come to, made as they are gone through
    once, see add. Its connections are those the trace takes for one,
    each where it went, see add_told. proxied: the containers that went
    out through the egress proxy, see proxied_containers, whose
    connections to it are counted by what they asked it for."""

    proxied: AbstractSet[object] = frozenset()
    kinds: Counter[str] = field(default_factory=Counter)
    who: Counter[str] = field(default_factory=Counter)
    wrong: int = 0
    destinations: dict[Place, Destination] = field(default_factory=dict)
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
        if add_told(self.destinations, event, self.proxied):
            return
        if kind is Kind.DNS:
            self._add_lookup(event)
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

    def _add_lookup(self, event: Event) -> None:
        """A lookup, by its answer. What stands out of one is an event of
        its own, one for each thing that does, as of a connection (see
        told_of): it is of a lookup that is kept, and no lookup more."""
        if stands_out(event):
            return
        values = event.fields
        self.lookups += 1
        self.lookups_failed += bool(values.get("error"))
        if isinstance(values.get("name"), str):
            self.names.add(values["name"])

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
            "kinds": _kinds(self.kinds),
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
                "kinds": _counted(self.kinds),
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
        "by_tool": _most(figures.calls),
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
        "written_outside": [
            flat(path) for path in sorted(written.outside)[:MOST_LISTED]
        ],
        "pages": _largest(figures.pages),
        "counted": {
            "by_tool": _counted(figures.calls),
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
    MOST_KEPT_BYTES), what its events come to, and the commands it ran.
    Of a trace that could not be made, why, with nothing else."""

    path: Path
    made: float
    header: tuple[str, ...] = ()
    title: str = ""
    figures: dict = field(default_factory=dict)
    flagged: dict = field(default_factory=dict)
    shown: tuple[Shown, ...] = ()
    full: tuple[str | None, ...] = ()
    tally: dict = field(default_factory=dict)
    commands: Commands = field(default_factory=Commands)
    why: str = ""
    # The stamps of the files it was made of, see stamps of
    # conversations.py, for whoever keeps it to tell when it is stale
    made_of: object = None

    @property
    def bytes(self) -> int:
        """About how much it holds, for those kept to be bounded by: each
        of its strings as it is held, a text with one character past
        Latin-1 at two or four bytes a character, which is a session's to
        write, EVENT_BYTES an event, and its commands."""
        whole = sum(sys.getsizeof(one) for one in self.full if one is not None)
        listed = sum(
            sys.getsizeof(shown.text) + sum(map(sys.getsizeof, shown.lines))
            for shown in self.shown
        )
        return whole + listed + EVENT_BYTES * len(self.shown) + self.commands.bytes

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
            "commands": self.commands.said(),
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
        made_commands(traced.events),
        made_of=made_of,
    )


def whole_event(view: TraceView, index: int) -> dict | None:
    """One event of a trace with all that is kept of it: its lines, with
    how many more it has, and its values as --trace --json writes them,
    none where they were past what is kept. None for a place that holds
    none."""
    if not 0 <= index < len(view.shown):
        return None
    shown = view.shown[index]
    whole = view.full[index]
    return {
        **shown.listed(index),
        "lines": list(shown.lines),
        "more_lines": shown.more,
        "alerts": list(shown.alerts),
        "values": json.loads(whole) if whole is not None else None,
    }


def listed_events(view: TraceView, places: Iterable[int]) -> list[dict]:
    return [view.shown[at].listed(at) for at in places]
