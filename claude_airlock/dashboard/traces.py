"""What the dashboard makes of the events of a trace (see traced_session
of session_trace.py), for its view of it (see views.py):

  - Of each event, what a list shows of it and what a choice tells it by
    (see Shown): its lines as --trace shows them, the first of them (see
    LINES_KEPT), with how many more it has, and in small letters for what
    a page looks for in them, those past the ones kept too (see
    MOST_SEARCHED). Who, what, whether it is a call and whether it tells
    of something wrong are kept on their own.
  - What its events come to: where it connected and how much it carried,
    what it looked up, what it ran, the files of secrets its processes
    opened, how it used its memory and CPU, its uses of the doors (see
    Tally).
  - The figures of its transcripts and what of them was flagged, as its
    header says them."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime

from ..events import Event, Kind, Who, Wrong, flat
from ..report.records.net_events import part_of, stands_out
from ..report.records.reached import Place
from ..report.transcripts.summary import Figures, Flagged
from ..report.unicode_known import known_lower
from .alerts import listable_host
from .destinations import Destination, add_told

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
# How many of each list of what a trace comes to are given, the largest
# first (with how many there are in all, see _counted), and the most
# points of a series of health
MOST_LISTED = 200
MOST_POINTS = 720
# The most hosts said that adding to the allowlist would let through
MOST_ALLOWABLE = 50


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
    # Which part of a connection it is, see part_of: empty for none
    part: str = ""
    # Whether what it is of failed, see failed
    failed: bool = False

    def listed(self, index: int) -> dict:
        """The event as a list of them gives it, its first lines alone,
        with how many more it has, and that it failed, said of those that
        did."""
        lines = [_cut(line, LINE_LISTED) for line in self.lines[:LINES_LISTED]]
        failed = {"failed": True} if self.failed else {}
        return {
            "i": index,
            "t": self.when,
            "who": self.who,
            "what": self.what,
            "call": self.call,
            "wrong": self.wrong,
            "link": self.link,
            "part": self.part,
            "lines": lines,
            "more_lines": max(0, len(self.lines) - LINES_LISTED) + self.more,
            "alerts": [at for at in self.alerts if at < LINES_LISTED],
            **failed,
        }


def _searched(lines: Sequence[str]) -> str:
    """The lines of an event in small letters, for a search: all of them
    whole, as far as MOST_SEARCHED characters. The small letters of the
    dashboard's Python, which a search is put in, whichever Python made
    the view (see known_lower)."""
    taken = []
    left = MOST_SEARCHED
    for line in lines:
        if left <= 0:
            break
        taken.append(line[:left])
        left -= len(line) + 1
    return known_lower("\n".join(taken))


def failed(event: Event) -> bool:
    """Whether an event is of something that failed, which a list says
    apart from what is flagged alone: a call, as its result says, or the
    run of a hook, that failed or failed to run."""
    values = event.fields
    if event.call:
        return values.get("failed") is True
    ended = values.get("ended") if event.kind is Kind.HOOK else None
    return isinstance(ended, str) and ended.startswith("failed")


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
        part_of(event) or "",
        failed(event),
    )


@dataclass(frozen=True)
class Choice:
    """The events a page asks for: of whom, of what, the calls alone or
    the rest alone, those that tell of something wrong alone or the rest
    alone, those whose lines hold every one of some texts (see Shown),
    those tied to any of some values (see ties.py), those of any of some
    turns, by their numbers (see turns.py), and those around any of some
    events, by their places (see NEAR_EVENTS). Each empty or none for
    any. And those of none of some who, nor of some what: a page that
    wants all kinds but one names that one, not every other, of which a
    session makes as many as it names tools. A view takes them so, see
    _chosen of views.py."""

    who: frozenset[str] = frozenset()
    what: frozenset[str] = frozenset()
    call: bool | None = None
    wrong: bool | None = None
    texts: tuple[str, ...] = ()
    not_who: frozenset[str] = frozenset()
    not_what: frozenset[str] = frozenset()
    links: frozenset[str] = frozenset()
    turns: frozenset[int] = frozenset()
    near: frozenset[int] = frozenset()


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


def _outside_first(counts: Counter[str], outside: set[str]) -> list[dict]:
    """The names counted, those outside the project first, then the most
    counted, each marked whether it is outside and said as _largest says
    it: no more than MOST_LISTED, those outside not lost past them."""
    ranked = sorted(counts.items(), key=lambda item: (item[0] not in outside, -item[1]))
    return [
        {"name": flat(name), "count": count, "outside": name in outside}
        for name, count in ranked[:MOST_LISTED]
    ]


def _most(counts: Counter[str], most: int = MOST_LISTED) -> dict[str, int]:
    """The names counted most with the count of each, the largest first,
    for what a page looks up by its name: a session names as many tools
    as it likes."""
    return dict(counts.most_common(most))


def _kinds(whats: Counter[str], kinds: Counter[Kind]) -> dict[str, int]:
    """How many events there are by what they are, of those there are most
    of (see _most), a call by the name of its tool. Each kind (see Kind)
    with the events of that kind alone, however few: a page counts the
    choices it offers by them, and a session names its tools, one of an
    MCP server as a kind, which is not of that kind (see Event.kind)."""
    said = _most(whats)
    for kind in Kind:
        if kinds[kind]:
            said[kind.value] = kinds[kind]
        else:
            said.pop(kind.value, None)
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
    # The events by what they are, a call by the name of its tool, and by
    # their kind, never a call
    whats: Counter[str] = field(default_factory=Counter)
    kinds: Counter[Kind] = field(default_factory=Counter)
    who: Counter[str] = field(default_factory=Counter)
    wrong: int = 0
    destinations: dict[Place, Destination] = field(default_factory=dict)
    # Of the requests the egress proxy denied, the hosts adding to its
    # allowlist would let through, a few of them, and how many it would
    # not (see listable_host)
    allowable: dict[str, None] = field(default_factory=dict)
    unlistable: int = 0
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
        self.whats[event.what] += 1
        kind = event.kind
        if kind is not None:
            self.kinds[kind] += 1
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
        if kind is Kind.NET and values.get("denied") is True:
            self._add_denied(values)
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

    def _add_denied(self, values: dict) -> None:
        host = listable_host(values)
        if host is None:
            self.unlistable += 1
        elif len(self.allowable) < MOST_ALLOWABLE:
            self.allowable[host] = None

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
            "kinds": _kinds(self.whats, self.kinds),
            "who": dict(self.who),
            "wrong": self.wrong,
            "first": self.first,
            "last": self.last,
            "network": {
                "connections": sum(one.count for one in destinations),
                "destinations": len(destinations),
                "denied": sum(one.denied for one in destinations),
                "allowable": sorted(self.allowable),
                "unlistable": self.unlistable,
                "refused": sum(one.refused for one in destinations),
                "unanswered": sum(one.unanswered for one in destinations),
                "new": sum(one.new for one in destinations),
                "bytes_out": sum(one.bytes_out for one in destinations),
                "bytes_in": sum(one.bytes_in for one in destinations),
                "listed": [
                    one.said((self.first, self.last))
                    for one in destinations[:MOST_LISTED]
                ],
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
                "kinds": _counted(self.whats),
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
    written, read = figures.written, figures.read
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
        "agents": figures.subagents,
        "written": _largest(written.counts),
        "written_outside": [
            flat(path) for path in sorted(written.outside)[:MOST_LISTED]
        ],
        "pages": _largest(figures.pages),
        "read": _outside_first(read.files, read.files_outside),
        "searched": _outside_first(read.searches, read.searches_outside),
        "counted": {
            "by_tool": _counted(figures.calls),
            "written": _counted(written.counts),
            "written_outside": _counted(Counter(written.outside)),
            "pages": _counted(figures.pages),
            "read": _counted(read.files),
            "read_outside": _counted(Counter(read.files_outside)),
            "searched": _counted(read.searches),
            "searched_outside": _counted(Counter(read.searches_outside)),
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
