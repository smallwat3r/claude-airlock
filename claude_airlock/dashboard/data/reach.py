"""Where the sessions reached, for the page of the network: the places
each run connected to, by the events a trace makes of what the launcher
kept of its network (see network_events of reached.py), its capture and
of a filtered run what it asked the egress proxy for, counted as the
network tab of a conversation counts them (see Tally of traces.py), and
those of many runs summed up, each place with the runs that reached it.

What was kept of a run is named by the lines of the record of it (see
records.py): its capture as the run ends, so a run that runs is not read
yet. Reading a capture takes a while, so each run's is read on a thread
of its own, one at a time (see Maker), and kept while the lines that
name it are as they were. A page is given what was read, with how many
runs are not yet, and asks again. A capture is read within REACH_BYTES,
as a trace reads one within its budget: one past it is not read, and
the run says so.

The places a run reached are the session's doing, any number of them:
no more than MOST_PLACES of a run's are kept, those the network tab lists
first, the others counted as left out."""

from __future__ import annotations

import bisect
import dataclasses
import functools
import math
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from ...budget import Budget
from ...errors import Fatal
from ...recording.net.egress_log import ProxyLog, proxy_log
from ...recording.records import TracedSession, read_traced_sessions, recorded_sessions
from ...report.records.net_events import proxied_containers
from ...report.records.reached import Place, network_events
from ...report.records.recorded import Recorded
from ...settings import Host
from ..trace.destinations import Destination, Traffic, add_told
from ..trace.traces import MOST_LISTED
from .catalogue import Project, Run
from .conversations import stamp
from .kept import Kept, Maker

# Of a run, the most places kept, see the module
MOST_PLACES = MOST_LISTED
# The most runs whose places are kept, those last asked for: the page of
# the network sums up no more than as many
MOST_RUNS_READ = 2000
# What reading the captures of one run may take, CAPTURE_HELD of
# recorded.py for each packet, as the captures of a trace take from its
# budget (see Recorded.traced): a capture of more than some 196,000
# packets is not read. Runs are read on a thread of their own, next to a
# conversation's making, which leaves some 570 MB of the dashboard's 2048
# (see TRACE_BYTES of views.py). Measured, as the process grew, a
# capture of 300,000 packets, its connections, lookups and flows full,
# took 525 MB to rank its places, and one with every part full 919 MB.
# Within this, each is given up on as soon as it holds more packets than
# it takes (see TooManyPackets of pcap.py), at 146 MB and 157 MB, and
# one of 190,000 packets read whole takes 371 MB. No deadline: what is
# read is kept while its lines are as they were, and a run cut short by
# a slow reading would stay so
REACH_BYTES = 384 << 20


def listed_as(place: Destination) -> Place:
    """Where connections went, as the page of the network tells places
    apart: by the protocol, the name of the host in small letters, the
    address of one that has no name alone (a host is at many) and the
    port."""
    name = place.name.lower()
    return Place(place.protocol, name, "" if name else place.address, place.port)


@dataclass(frozen=True)
class Reach:
    """The places a run reached, by what the launcher kept of its
    network: each with what was done there, the first MOST_PLACES as the
    network tab lists them, how many more there were, whether its network
    was recorded, whether what was recorded is still kept, and whether a
    capture of it was not read, past REACH_BYTES."""

    places: tuple[Destination, ...] = ()
    left_out: int = 0
    recorded: bool = False
    kept: bool = False
    unread: bool = False


# What is said of a run whose network nothing kept tells of: it was not
# recorded, or it runs and its capture is named as it ends
NOT_RECORDED = Reach()


class Logged:
    """The egress proxy's log, read once for the filtered runs whose
    reach is read one after the other: each would read all of it, tens of
    megabytes once it is at its limit, and it says the same of every run
    that was over by then. Let go of once they are read: how much it
    holds is the sessions' doing."""

    def __init__(self, host: Host):
        self._host = host
        # When it was read, and what was: none for one that cannot be
        self._read: tuple[float, ProxyLog | None] | None = None

    def read_after(self, over: float) -> ProxyLog | None:
        """The log as last read, where that was after a run was over:
        nothing of the run is added to it since. Read anew for any other
        run, and once it was let go of. None when it cannot be read, see
        proxy_log."""
        if self._read is None or self._read[0] <= over:
            at = time.time()
            log = proxy_log(stderr=subprocess.DEVNULL, mounted=self._host.egress_log)
            self._read = at, log
        return self._read[1]

    def let_go(self) -> None:
        self._read = None


@dataclass(frozen=True)
class RunRecorded(Recorded):
    """What the launcher kept of one run, as a trace reads it (see
    Recorded), but for the egress proxy's log, which is read once for
    several runs, see Logged."""

    logged: Logged

    @cached_property
    def proxy_log(self) -> ProxyLog | None:
        return self.logged.read_after(self.end) if self.filtered else None


def read_reach(
    host: Host,
    lines: Sequence[TracedSession],
    start: float,
    end: float,
    logged: Logged,
) -> Reach:
    """What those lines of the record say a run reached from start to
    end, see Reach: its events of the network as a trace makes them, so
    the requests of a filtered run through the egress proxy by where each
    asked to go, with those the proxy denied, and not its connections to
    the proxy, which they went over. Its captures are read within
    REACH_BYTES."""
    budget = Budget(math.inf, most_bytes=REACH_BYTES)
    recorded = RunRecorded(host, list(lines), start, end, logged, budget=budget)
    try:
        events = network_events(recorded)
    except Fatal:
        # Of the egress proxy's log where its volume is not mounted: it
        # is then asked of docker, which the dashboard is not given
        return Reach(recorded=bool(lines))
    proxied = proxied_containers(events)
    told: dict[Place, Destination] = {}
    for event in events:
        # Kept for as long as the run is: of each place, what the run
        # carried there over time is said at when it first reached it
        add_told(told, event, proxied, timed=False)
    places: dict[Place, Destination] = {}
    for one in told.values():
        key = listed_as(one)
        places.setdefault(key, Destination(*key)).merge(one)
    ranked = sorted(places.values(), key=Destination.rank, reverse=True)
    left_out = max(0, len(ranked) - MOST_PLACES)
    unread = any(found.unread for found in recorded.traced)
    kept = _kept(recorded)
    return Reach(tuple(ranked[:MOST_PLACES]), left_out, bool(lines), kept, unread)


def _kept(recorded: Recorded) -> bool:
    """Whether something of what was recorded of some sessions' network
    is still kept: a capture, read or not, or the egress proxy's log for
    a filtered one."""
    if any(found.capture is not None or found.unread for found in recorded.traced):
        return True
    return bool(recorded.filtered) and recorded.requests is not None


def _over(line: TracedSession) -> float:
    """When what a line of the record tells of was over: a capture when
    it ended, the address of a filtered session when it was given again,
    as far as the record tells (see recorded_sessions)."""
    return line.end if line.end is not None else line.until


def _may_be_filtered(run: Run) -> bool:
    """Whether a run may have been filtered, which it was unless its
    start says not: an address of the record is then an earlier run's of
    its name."""
    return run.started is None or run.started.net_filter


class Captures:
    """The lines of the record of what was kept of the network (see
    records.py): the captures, and the addresses the filtered sessions
    asked the egress proxy from, of each project's container by its name,
    in the order they began."""

    def __init__(self, sessions: Iterable[TracedSession]):
        named: dict[tuple[str, str], list[TracedSession]] = {}
        for session in sessions:
            if session.capture or session.capture_lost or session.ip:
                named.setdefault((session.project, session.name), []).append(session)
        self._named: dict[tuple[str, str], tuple[list[float], list[TracedSession]]] = {}
        for key, lines in named.items():
            lines.sort(key=lambda line: line.start)
            self._named[key] = ([line.start for line in lines], lines)

    def of(self, run: Run) -> tuple[TracedSession, ...]:
        """The lines of the record that are a run's: of its container,
        begun by the time it was over and over after it started. A
        capture is started before its run's start is noted (see
        Stay.holds), and the captures of one name follow each other.

        An address is noted before the start too, and is over only once
        it is given again, which may be never: one of an earlier run of
        the name can be among them. So each is given as of the run's time
        alone, the session asks the proxy for nothing before its start is
        noted nor once it is over, and none is given of a run that was
        not filtered."""
        found = self._named.get((run.project.path, run.container))
        if found is None:
            return ()
        starts, lines = found
        until = run.over if run.over is not None else math.inf
        at = bisect.bisect_right(starts, until)
        held = []
        while at > 0:
            at -= 1
            line = lines[at]
            if _over(line) <= run.start:
                break
            if not line.ip:
                held.append(line)
            elif _may_be_filtered(run):
                began, ended = max(line.start, run.start), min(line.until, until)
                held.append(dataclasses.replace(line, start=began, until=ended))
        return tuple(reversed(held))


def _recorded(base: Host) -> list[TracedSession]:
    """Every session of the record, of each project in turn, with until
    when it ran as far as the record tells, see recorded_sessions: an
    address is over once it is given again, to a session of any
    project."""
    projects = sorted({session.project for session in read_traced_sessions(base)})
    return [
        session
        for project in projects
        for session in recorded_sessions(
            dataclasses.replace(base, project_dir=project), 0.0, math.inf
        )
    ]


def _made(
    host: Host,
    lines: tuple[TracedSession, ...],
    start: float,
    end: float,
    logged: Logged,
) -> tuple[object, Reach]:
    return lines, read_reach(host, lines, start, end, logged)


class Reaches:
    """The reach of each run of a state directory, see Reach, read in the
    background and kept while the lines of the record that tell of its
    network are as they were."""

    def __init__(self, base: Host):
        self._base = base
        # The proxy's log is read once for the runs that are asked for
        # together, and let go of once they are read
        self._logged = Logged(base)
        self.maker: Maker[Reach] = Maker(
            "dashboard-reach", MOST_RUNS_READ, self._logged.let_go
        )
        self._captures: Kept[str, Captures] = Kept(1)

    def captures(self) -> Captures:
        """The record of what was kept of the network, read again once
        its file changed."""
        path = self._base.state.traced_sessions.path
        made_of = stamp(Path(path))
        found = self._captures.get(path)
        if found is not None and found[0] == made_of:
            return found[2]
        captures = Captures(_recorded(self._base))
        self._captures.keep(path, made_of, captures)
        return captures

    def of(self, run: Run, captures: Captures) -> Reach | None:
        """The reach of a run as last read, none before it first is. Of
        one that runs, that nothing tells of it yet: its capture is named
        as it ends, and what it asks the egress proxy for is counted
        once, with it."""
        lines = captures.of(run)
        if not lines or run.running:
            return NOT_RECORDED
        host = run.project.host(self._base)
        over = run.over if run.over is not None else math.inf
        make = functools.partial(_made, host, lines, run.start, over, self._logged)
        return self.maker.get(run.id, lines, make)


@dataclass(slots=True)
class Reached:
    """A place runs reached: what was done there in all, how many runs
    did, of which projects, and the run that last did."""

    place: Destination
    runs: int = 0
    projects: dict[str, Project] = field(default_factory=dict)
    latest: str = ""

    @property
    def host(self) -> str:
        """The place's host: its name, or its address without one."""
        return self.place.name or self.place.address

    def said(
        self,
        traffic: Traffic | None = None,
        span: tuple[float, float] | None = None,
    ) -> dict:
        """What it is, and what was carried there over a span, as drawn,
        see Traffic.drawn."""
        place = self.place
        drawn = traffic.drawn(*span) if traffic is not None and span else None
        return {
            "protocol": place.protocol,
            "host": self.host,
            "named": bool(place.name),
            "port": place.port,
            "connections": place.count,
            "bytes_out": place.bytes_out,
            "bytes_in": place.bytes_in,
            "denied": place.denied,
            "refused": place.refused,
            "unanswered": place.unanswered,
            "flagged": place.flagged,
            "inbound": place.inbound,
            "first": place.first,
            "last": place.last,
            "sessions": self.runs,
            "projects": [
                {"slug": one.slug, "name": one.name}
                for one in sorted(self.projects.values(), key=lambda one: one.name)
            ],
            "latest_session": self.latest,
            "traffic": drawn.said() if drawn is not None else None,
        }


def _key(place: Destination) -> Place:
    return Place(place.protocol, place.name, place.address, place.port)


def said_over_time(
    reached: Iterable[tuple[Run, Reach]],
    chosen: Sequence[Reached],
    shown: Sequence[Reached],
) -> list[dict]:
    """The places shown, each with what was carried there over the span
    of all those chosen, see Traffic: of each run that reached it, what
    it carried there at when it first did. Kept of those shown alone, no
    more than a page of them: a run keeps no more than its sum."""
    seen = [one.place for one in chosen if one.place.first]
    span = (
        (min(one.first for one in seen), max(one.last for one in seen))
        if seen
        else None
    )
    traffic = {_key(one.place): Traffic() for one in shown}
    for _, reach in reached:
        for one in reach.places:
            found = traffic.get(_key(one))
            if found is not None:
                found.add(one.first, one.count, one.bytes_out + one.bytes_in)
    return [one.said(traffic[_key(one.place)], span) for one in shown]


def summed(reached: Iterable[tuple[Run, Reach]]) -> list[Reached]:
    """The places of many runs, each with what was done there in all."""
    places: dict[Place, Reached] = {}
    for run, reach in reached:
        for one in reach.places:
            key = _key(one)
            found = places.get(key)
            if found is None:
                found = places[key] = Reached(Destination(*key))
            if not found.latest or one.last >= found.place.last:
                found.latest = run.id
            found.place.merge(one)
            found.runs += 1
            found.projects[run.project.slug] = run.project
    return list(places.values())
