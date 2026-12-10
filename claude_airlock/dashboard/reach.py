"""Where the sessions reached, for the page of the network: the places
each run connected to, from its capture (see capture.py), counted as the
network tab of a conversation counts them (see Tally of traces.py), and
those of many runs summed up, each place with the runs that reached it.

A run's capture is named by a line of the record of captures as the run
ends (see records.py): a run that runs has none yet. Reading a capture
takes a while, so each run's is read on a thread of its own, one at a
time (see Maker), and kept while the lines that name it are as they
were. A page is given what was read, with how many runs are not yet, and
asks again.

The places a capture holds are the session's doing, any number of them:
no more than MOST_PLACES of a run's are kept, those the network tab lists
first, the others counted as left out."""

from __future__ import annotations

import bisect
import functools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..recording.net.capture import session_capture
from ..recording.records import TracedSession, read_traced_sessions
from ..report.records.net_events import capture_events
from ..settings import Host
from .catalogue import Project, Run
from .conversations import stamp
from .destinations import Destination, destination_key, is_connection
from .kept import Kept, Maker
from .traces import MOST_LISTED

# Of a run, the most places kept, see the module
MOST_PLACES = MOST_LISTED
# The most runs whose places are kept, those last asked for: the page of
# the network sums up no more than as many
MOST_RUNS_READ = 2000

type Place = tuple[str, str, str, object]


def place_of(key: Place) -> Place:
    """Where a connection went, as the page of the network tells places
    apart: by the protocol, the name of the host in small letters, the
    address of one that has no name alone (a host is at many) and the
    port."""
    protocol, name, address, port = key
    return (protocol, name.lower(), "" if name else address, port)


@dataclass(frozen=True)
class Reach:
    """The places a run reached, by its captures: each with what was done
    there, the first MOST_PLACES as the network tab lists them, how many
    more there were, whether its network was recorded, and whether what
    was recorded is still kept."""

    places: tuple[Destination, ...] = ()
    left_out: int = 0
    recorded: bool = False
    kept: bool = False


# What is said of a run whose network no capture tells of: it was not
# recorded, or it runs and its capture is named as it ends
NOT_RECORDED = Reach()


def read_reach(host: Host, lines: Sequence[TracedSession]) -> Reach:
    """What the captures named by those lines of the record say a run
    reached, see Reach."""
    places: dict[Place, Destination] = {}
    kept = False
    for line in lines:
        capture = session_capture(host, line)
        if capture is None:
            continue
        kept = True
        for event in capture_events(capture, False):
            if not is_connection(event):
                continue
            key = place_of(destination_key(event))
            found = places.get(key)
            if found is None:
                found = places[key] = Destination(*key)
            found.add(event)
    ranked = sorted(places.values(), key=Destination.rank, reverse=True)
    left_out = max(0, len(ranked) - MOST_PLACES)
    return Reach(tuple(ranked[:MOST_PLACES]), left_out, bool(lines), kept)


class Captures:
    """The lines of the record of captures (see records.py), of each
    project's container by its name, in the order they began."""

    def __init__(self, sessions: Iterable[TracedSession]):
        named: dict[tuple[str, str], list[TracedSession]] = {}
        for session in sessions:
            if session.capture or session.capture_lost:
                named.setdefault((session.project, session.name), []).append(session)
        self._named: dict[tuple[str, str], tuple[list[float], list[TracedSession]]] = {}
        for key, lines in named.items():
            lines.sort(key=lambda line: line.start)
            self._named[key] = ([line.start for line in lines], lines)

    def of(self, run: Run) -> tuple[TracedSession, ...]:
        """The lines of the captures of a run: of its container, begun by
        the time it was over and ended after it started. A capture is
        started before its run's start is noted (see Stay.holds), and the
        captures of one name follow each other."""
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
            if (line.end if line.end is not None else math.inf) <= run.start:
                break
            held.append(line)
        return tuple(reversed(held))


def _made(host: Host, lines: tuple[TracedSession, ...]) -> tuple[object, Reach]:
    return lines, read_reach(host, lines)


class Reaches:
    """The reach of each run of a state directory, see Reach, read in the
    background and kept while the lines of the record that name its
    captures are as they were."""

    def __init__(self, base: Host):
        self._base = base
        self.maker: Maker[Reach] = Maker("dashboard-reach", MOST_RUNS_READ)
        self._captures: Kept[str, Captures] = Kept(1)

    def captures(self) -> Captures:
        """The record of captures, read again once its file changed."""
        path = self._base.state.traced_sessions.path
        made_of = stamp(Path(path))
        found = self._captures.get(path)
        if found is not None and found[0] == made_of:
            return found[2]
        captures = Captures(read_traced_sessions(self._base))
        self._captures.keep(path, made_of, captures)
        return captures

    def of(self, run: Run, captures: Captures) -> Reach | None:
        """The reach of a run as last read, none before it first is."""
        lines = captures.of(run)
        if not lines:
            return NOT_RECORDED
        host = run.project.host(self._base)
        return self.maker.get(run.id, lines, functools.partial(_made, host, lines))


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

    def said(self) -> dict:
        place = self.place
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
        }


def summed(reached: Iterable[tuple[Run, Reach]]) -> list[Reached]:
    """The places of many runs, each with what was done there in all."""
    places: dict[Place, Reached] = {}
    for run, reach in reached:
        for one in reach.places:
            key = (one.protocol, one.name, one.address, one.port)
            found = places.get(key)
            if found is None:
                found = places[key] = Reached(Destination(*key))
            if not found.latest or one.last >= found.place.last:
                found.latest = run.id
            found.place.merge(one)
            found.runs += 1
            found.projects[run.project.slug] = run.project
    return list(places.values())
