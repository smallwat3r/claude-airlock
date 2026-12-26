"""What the dashboard makes of the events of a trace (see traced_session
of session_trace.py), for its view of it (see views.py):

  - Of each event, what a list shows of it and what a choice tells it by
    (see Shown): its lines as --trace shows them, the first of them (see
    LINES_KEPT), with how many more it has, and in small letters for what
    a page looks for in them, those past the ones kept too (see
    MOST_SEARCHED). Who, what, whether it is a call and whether it tells
    of something wrong are kept on their own.
  - What its events come to: where it connected and how much it carried,
    what the rest of the launcher's record of it comes to as --trace
    stats counts it (what it looked up, what it ran, the files of
    secrets its processes opened that were not theirs to, its uses of
    the doors, those only counted too, and those refused, see
    RecordTally of tally.py), and how it used its memory and CPU (see
    Tally). Of the record of its own sessions alone: what another
    session of its time did is among its events, and counted here in
    nothing else (see Sessions.another of report/records/owners.py).
  - The figures of its transcripts and what of them was flagged, as its
    header says them, each count with the events it counts flagged for
    it (see Flagging of summary.py), which a choice tells them by."""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime

from ...events import Event, Kind, Who, Wrong, flat
from ...report.records.owners import Sessions
from ...report.records.predicates import part_of
from ...report.records.reached import Place
from ...report.records.tally import Listened, Opened, RecordTally
from ...report.session_trace import SessionTrace
from ...report.transcripts.summary import Figures, Flag
from ...report.unicode_known import known_lower
from .alerts import listable_host
from .destinations import Destination, add_told
from .lists import counted_of, cut, largest, most_of, outside_first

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
# first (with how many there are in all, see counted_of), and the most
# points of a series of health
MOST_LISTED = 200
MOST_POINTS = 720
# The most hosts said that adding to the allowlist would let through
MOST_ALLOWABLE = 50
# Of an address something listened at, the most of its ports named, those
# listened on the most times first
MOST_PORTS_NAMED = 6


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
    run of a hook, that failed or failed to run (see Ending of
    hooks.py)."""
    return event.fields.get("failed") is True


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
    turns, by their numbers (see turns.py) or by ranges of them, each its
    first and its last, those around any of some events, by their places
    (see NEAR_EVENTS), and those flagged for any of some flags, by their
    names (see Flag of summary.py). Each empty or none for any. And those
    of none of some who, nor of some what, nor flagged for any of some
    flags: a page that wants all kinds but one names that one, not every
    other, of which a session makes as many as it names tools. A view
    takes them so, see _chosen of views.py."""

    who: frozenset[str] = frozenset()
    what: frozenset[str] = frozenset()
    call: bool | None = None
    wrong: bool | None = None
    texts: tuple[str, ...] = ()
    not_who: frozenset[str] = frozenset()
    not_what: frozenset[str] = frozenset()
    links: frozenset[str] = frozenset()
    turns: frozenset[int] = frozenset()
    turn_ranges: frozenset[tuple[int, int]] = frozenset()
    near: frozenset[int] = frozenset()
    flags: frozenset[str] = frozenset()
    not_flags: frozenset[str] = frozenset()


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


def _in_turn(sessions: Iterable[list[dict]]) -> list[dict] | None:
    """The points of several sessions' health as one series, each
    session's after those of the one before it. None where two of them
    ran at the same time: a line through the points of both would be of
    neither."""
    ordered = sorted(sessions, key=lambda points: points[0]["t"])
    for before, after in itertools.pairwise(ordered):
        if after[0]["t"] < before[-1]["t"]:
            return None
    return [point for points in ordered for point in points]


def _kinds(whats: Counter[str], kinds: Counter[Kind]) -> dict[str, int]:
    """How many events there are by what they are, of the MOST_LISTED
    there are most of, a call by the name of its tool: a session names as
    many tools as it likes. Each kind (see Kind) with the events of that
    kind alone, however few: a page counts the choices it offers by them,
    and a session names its tools, one of an MCP server as a kind, which
    is not of that kind (see Event.kind)."""
    said = most_of(whats, MOST_LISTED)
    for kind in Kind:
        if kinds[kind]:
            said[kind.value] = kinds[kind]
        else:
            said.pop(kind.value, None)
    return said


def _listened_rank(listened: Listened) -> tuple[bool, int]:
    """What puts the addresses something listened at in order: those past
    the loopback first, then those of the most ports."""
    return listened.open, len(listened.ports)


def _listened_said(address: str, listened: Listened) -> dict:
    return {
        "address": flat(address),
        "open": listened.open,
        "ports": len(listened.ports),
        "count": sum(listened.ports.values()),
        "most": largest(listened.ports, MOST_PORTS_NAMED),
    }


def _secrets_named(secrets: Counter[Opened]) -> Counter[str]:
    """The files of secrets opened, each named by its path and the kind
    of secrets it holds, with how many times it was opened."""
    named: Counter[str] = Counter()
    for opened, count in secrets.items():
        named[f"{opened.path} ({opened.kind})"] += count
    return named


@dataclass
class Tally:
    """What the events of a trace come to, made as they are gone through
    once, see add. Its connections are those the trace takes for one,
    each where it went, see add_told. proxied: the containers that went
    out through the egress proxy, see proxied_containers, whose
    connections to it are counted by what they asked it for. What the
    rest of the launcher's record comes to is counted as --trace stats
    counts it, see RecordTally, and said here. Its health is one series,
    of a session at a time (see _health_said): two that ran at once are
    both counted here only where which is the conversation's own is not
    known."""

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
    record: RecordTally = field(default_factory=RecordTally)
    # The sessions of the trace's time, and the points of the health of
    # each (see Sessions.of of owners.py): not by its container, a name
    # the next session takes again
    sessions: Sessions = field(default_factory=Sessions)
    health: dict[object, list[dict]] = field(default_factory=dict)
    out_of_memory: int = 0
    first: float | None = None
    last: float | None = None
    # From when to when the conversation's own events happened, another
    # session's left out: what the traffic of its places is drawn over
    own: tuple[float, float] | None = None

    def add(self, event: Event, another: bool = False) -> None:
        """One of the trace's events. another: of another session than
        the conversation's own (see Sessions.another of owners.py), which is
        counted among the events, where it is listed, and in nothing the
        record comes to."""
        self.whats[event.what] += 1
        kind = event.kind
        if kind is not None:
            self.kinds[kind] += 1
        self.who[event.who.value] += 1
        self.wrong += event.wrong > Wrong.NO
        self.first = min(self.first or event.when, event.when)
        self.last = max(self.last or event.when, event.when)
        if another:
            return
        first, last = self.own or (event.when, event.when)
        self.own = (min(first, event.when), max(last, event.when))
        if event.who is Who.SANDBOX:
            self._add_recorded(event)

    def _add_recorded(self, event: Event) -> None:
        """What the launcher recorded of the sandbox: the session cannot
        name a tool after its kinds and pass for one here. What the record
        comes to is counted as --trace stats counts it (see RecordTally):
        not Claude Code reading its own login, which a verbose trace has
        as an event all the same, among it."""
        values = event.fields
        kind = event.kind
        self.record.add(event)
        if kind is Kind.NET and values.get("denied") is True:
            self._add_denied(values)
        add_told(self.destinations, event, self.proxied)
        if kind is Kind.HEALTH:
            self._add_health(event)

    def _add_denied(self, values: dict) -> None:
        host = listable_host(values)
        if host is None:
            self.unlistable += 1
        elif len(self.allowable) < MOST_ALLOWABLE:
            self.allowable[host] = None

    def _add_health(self, event: Event) -> None:
        point = health_point(event)
        if point is not None:
            self.health.setdefault(self.sessions.of(event), []).append(point)
        if event.fields.get("out_of_memory") or event.fields.get("gone"):
            self.out_of_memory += 1

    def _listening_said(self) -> list[dict]:
        """The addresses something listened at, in their order (see
        _listened_rank), no more than MOST_LISTED of them."""
        ranked = sorted(
            self.record.listening.items(),
            key=lambda item: _listened_rank(item[1]),
            reverse=True,
        )
        return [_listened_said(address, at) for address, at in ranked[:MOST_LISTED]]

    def _listening_counted(self) -> dict:
        """How many sockets waited for connections, how many times one
        did, at how many addresses, and how many of those sockets were
        past the loopback."""
        listening = self.record.listening
        listened = listening.values()
        return {
            "all": sum(len(at.ports) for at in listened),
            "count": sum(sum(at.ports.values()) for at in listened),
            "addresses": len(listening),
            "open": sum(len(at.ports) for at in listened if at.open),
        }

    def said(self) -> dict:
        destinations = sorted(
            self.destinations.values(), key=Destination.rank, reverse=True
        )
        record = self.record
        secrets = _secrets_named(record.secrets)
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
                "listed": [one.said(self.own) for one in destinations[:MOST_LISTED]],
            },
            "dns": {
                "lookups": record.lookups,
                "failed": record.lookups_failed,
                "names": len(record.names),
            },
            "programs": largest(record.programs, MOST_LISTED),
            "secrets": largest(secrets, MOST_LISTED),
            "listening": self._listening_said(),
            "counted": {
                "kinds": counted_of(self.whats),
                "programs": counted_of(record.programs),
                "secrets": counted_of(secrets),
                "listening": self._listening_counted(),
            },
            "doors": {"uses": dict(record.doors), "denied": record.refused.total()},
            "health": self._health_said(),
        }

    def _health_said(self) -> dict:
        """Its health: the points of its sessions one after another (see
        _in_turn), no more than MOST_POINTS of them, how many there were,
        and how many processes ended for want of memory. Of sessions two
        of which ran at once, no point, and that it is so."""
        series = _in_turn(self.health.values())
        points = [] if series is None else series
        return {
            "points": thinned(points),
            "samples": len(points),
            "out_of_memory": self.out_of_memory,
            "at_once": series is None,
        }


def figures_said(figures: Figures) -> dict:
    """The figures of a session's transcripts, see Figures, as values:
    each list chosen and counted by the whole of its names, as --trace
    counts them, and each name said as --trace says it, see cut."""
    tokens = figures.tokens
    written, read, searched = figures.written, figures.read, figures.searched
    return {
        "first": _epoch(figures.first),
        "last": _epoch(figures.last),
        "prompts": figures.prompts,
        "from_outside": dict(figures.from_outside),
        "calls": sum(figures.calls.values()),
        "by_tool": most_of(figures.calls, MOST_LISTED),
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
        "written": largest(written.counts, MOST_LISTED),
        "written_outside": [
            cut(path) for path in sorted(written.outside)[:MOST_LISTED]
        ],
        "pages": largest(figures.pages, MOST_LISTED),
        "read": outside_first(read, MOST_LISTED),
        "searched": outside_first(searched, MOST_LISTED),
        "counted": {
            "by_tool": counted_of(figures.calls),
            "written": counted_of(written.counts),
            "written_outside": counted_of(written.outside_counts()),
            "pages": counted_of(figures.pages),
            "read": counted_of(read.counts),
            "read_outside": counted_of(read.outside_counts()),
            "searched": counted_of(searched.counts),
            "searched_outside": counted_of(searched.outside_counts()),
        },
    }


def flagged_said(traced: SessionTrace) -> dict:
    """What a trace's header says was flagged: what read as written to
    instruct the session, the calls flagged (see Flagged), and the
    entries of its transcripts taken out and put in (see marked of
    summary.py). Each count is of the events flagged for it (see
    SessionTrace.flags), but an event that read several things that show
    signs at once is one event for each."""
    flagged = traced.flagged
    return {
        "injection": traced.planted,
        "outside_sandbox": flagged.outside,
        "secrets": flagged.secrets,
        "removed": traced.flagged_events(Flag.REMOVED),
        "put_in": traced.flagged_events(Flag.PUT_IN),
    }


def _epoch(when: datetime | None) -> float | None:
    return when.timestamp() if when else None
