"""The launcher's record of the sessions that left something to trace
besides their transcript: a line per session in its state directory, with
the address a filtered one had on the internal network (see networks.py),
the file of its capture (see capture.py) or that it was lost, or the file
of its processes (see processes.py). Written as a session runs and ends,
read by --trace. The line of a capture, and that of the address of a
filtered session, is noted again once the destinations reached from it
that are new to the project are known, with those, see
TracedSession.new.

A record of Lines of the state directory, of every project (see
state.py): the launcher's own, never mounted into a session. It is still
read with care, a line that does not hold up is passed over: it is written
by several launchers at once, and may be cut off by one that was killed."""

from __future__ import annotations

import bisect
import dataclasses
import hashlib
import math
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime

from ..settings import Host

# How many bytes of a digest of what a destination is known by (see
# destination_key of net_events.py) a line notes it new by, see
# TracedSession.new. Not its name, which is the session's to make as long
# as it likes: a line is no longer for the names it chose.
NEW_DIGEST = 8


def moment(value: object) -> float | None:
    """A time as a record or a session gives it, as seconds since the
    epoch: none for anything else, for one at or before the epoch, and
    for one that could not be shown as a date."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value) or value <= 0:
            return None
        datetime.fromtimestamp(value)
    except (ValueError, OverflowError, OSError):
        return None
    return float(value)


@dataclass(frozen=True)
class TracedSession:
    """A session and one thing recorded of it: its container's name, its
    project and when it started, with its address for a filtered one, for
    a captured one the file of its capture and when it ended, or that its
    capture was lost, or, on a line of its own, the file of its
    processes."""

    name: str
    project: str
    start: float
    # On the filtered network, empty for a session that was not filtered
    ip: str = ""
    # A file of the captures directory, empty without a capture
    capture: str = ""
    # A file of the process records directory, empty without one
    processes: str = ""
    # Not known of a filtered session, whose line is written as it starts
    end: float | None = None
    # Until when it ran as far as the record tells, see recorded_sessions
    until: float = math.inf
    # Of a capture that a tcpdump of it ended before it was told to, which
    # of them and how, empty when none did
    stopped: str = ""
    # Of a capture, how many packets were dropped before a tcpdump of it
    # took them, as far as each said when it ended: what they told of is
    # missing from it
    dropped: int = 0
    # Of a session that was captured and has no capture file: it could not
    # be copied out of its sidecar as the session ended, see CaptureSidecar
    capture_lost: bool = False
    # Of the sidecar that recorded what the line has, when it ended by
    # itself before its session did, as docker said of it before it was
    # stopped: what it records is missing from then on. None when it ran
    # until it was stopped, or docker could not say, see how_ended
    ended_early: float | None = None
    # And how it ended, as docker said: its status, that it ran out of
    # memory. Or, with ended_early None, that docker could not be asked:
    # whether it ran to the end is not known then. Empty when it did.
    how_ended: str = ""
    # Of a sidecar that ends with its session, the process watcher in its
    # process namespace: when the end of the session ended it, as docker
    # said. By the clock of what it recorded, which tells by that when it
    # stopped looking before its session ended, see ProcessRecord. None
    # when docker did not say, or it ended otherwise
    ended_with_session: float | None = None
    # Of a session that runs, that its processes are those its watcher
    # said aloud so far (see said_aloud of processes.py), not its record,
    # which stays in the sidecar until it is over. Never on a line
    aloud: bool = False
    # Of a capture, the destinations it reached that no session of the
    # project was noted to reach before, as the session ended (see
    # newly_reached of digest.py), and of the address of a filtered
    # session, those the egress proxy let it through to from there: the
    # digest of each, NEW_DIGEST bytes one after another, see new_digest.
    # A fact once the session is over, which no later session changes.
    # Empty when it reached none, of the first session of its project,
    # and of one whose launcher ended before it could say.
    new: bytes = b""
    # Whether it reached more that were new than are noted of a session,
    # which new says nothing of (MOST_NEW_NOTED of digest.py)
    new_cut: bool = False

    def reached_new(self) -> frozenset[bytes]:
        """The digests of the destinations its line notes new, see new."""
        return frozenset(
            self.new[at : at + NEW_DIGEST] for at in range(0, len(self.new), NEW_DIGEST)
        )

    def noting_new(self, keys: Iterable[str], cut: bool = False) -> TracedSession:
        """The session with the destinations it reached new, each by what
        it is known by, see new, and whether it reached more, see
        new_cut."""
        new = b"".join(map(new_digest, keys))
        return dataclasses.replace(self, new=new, new_cut=cut)

    def as_line(self) -> dict[str, object]:
        """The session as its line of the record: what there is to say of
        it, and no more."""
        said = {
            "name": self.name,
            "project": self.project,
            "start": self.start,
            "ip": self.ip or None,
            "capture": self.capture or None,
            "processes": self.processes or None,
            "end": self.end,
            "stopped": self.stopped or None,
            "dropped": self.dropped or None,
            "capture_lost": self.capture_lost or None,
            "ended_early": self.ended_early,
            "how_ended": self.how_ended or None,
            "ended_with_session": self.ended_with_session,
            "new": self.new.hex() or None,
            "new_cut": self.new_cut or None,
        }
        return {key: value for key, value in said.items() if value is not None}

    @classmethod
    def from_line(cls, said: dict) -> TracedSession | None:
        """The session of a line of the record, none for a line that is
        not one: it has to say what ran, when, and where what was
        recorded of it is to be found."""
        name, project = said.get("name"), said.get("project")
        ip, capture = said.get("ip", ""), said.get("capture", "")
        processes = said.get("processes", "")
        lost = said.get("capture_lost") is True
        start, end = moment(said.get("start")), moment(said.get("end"))
        if start is None or not (
            isinstance(name, str)
            and isinstance(project, str)
            and isinstance(ip, str)
            and isinstance(capture, str)
            and isinstance(processes, str)
        ):
            return None
        # Only ever a file of its directory, whatever the line says
        capture, processes = os.path.basename(capture), os.path.basename(processes)
        if (capture or processes or lost) and end is None:
            return None
        if not ip and not capture and not processes and not lost:
            return None
        stopped = said.get("stopped", "")
        stopped = stopped[:200] if isinstance(stopped, str) else ""
        dropped = said.get("dropped", 0)
        dropped = dropped if type(dropped) is int and dropped > 0 else 0
        how_ended = said.get("how_ended", "")
        how_ended = how_ended[:200] if isinstance(how_ended, str) else ""
        return cls(
            name,
            project,
            start,
            ip,
            capture,
            processes,
            end,
            stopped=stopped,
            dropped=dropped,
            capture_lost=lost,
            ended_early=moment(said.get("ended_early")),
            how_ended=how_ended,
            ended_with_session=moment(said.get("ended_with_session")),
            new=_digests(said.get("new")) if capture or ip else b"",
            new_cut=said.get("new_cut") is True and bool(capture or ip),
        )


def new_digest(key: str) -> bytes:
    """The digest a destination new to its project is noted by, of what it
    is known by, see TracedSession.new."""
    said = key.encode("utf-8", "surrogatepass")
    return hashlib.blake2b(said, digest_size=NEW_DIGEST).digest()


def _digests(said: object) -> bytes:
    """The digests a line notes, see TracedSession.new: none for what is
    not a whole number of them in hex."""
    if not isinstance(said, str):
        return b""
    try:
        digests = bytes.fromhex(said)
    except ValueError:
        return b""
    return digests if len(digests) % NEW_DIGEST == 0 else b""


def record_traced_session(host: Host, session: TracedSession) -> None:
    """Add a session to the record, the oldest go past TRACED_SESSIONS of
    state.py."""
    host.state.traced_sessions.add(session.as_line())


def read_traced_sessions(host: Host) -> list[TracedSession]:
    """Every session of the record, none when nothing was recorded yet,
    nor when it cannot be read, see Lines.unread. The line of a capture
    or of an address noted again, with what was reached new from it (see
    TracedSession.new), stands for the one before it, in its place: each
    is told of once."""
    sessions = [
        session
        for session in map(TracedSession.from_line, host.state.traced_sessions.read())
        if session
    ]
    latest = {_noted_as(session): session for session in sessions}
    found = []
    for session in sessions:
        told = latest.pop(_noted_as(session), None)
        if told is not None:
            found.append(told)
    return found


def _noted_as(session: TracedSession) -> tuple[str, str, float, str, str, str]:
    """What a line of the record is the same line noted again by: its
    session's container, project and start, and the one thing it tells
    of, its address, the file of its capture or that of its processes."""
    return (
        session.name,
        session.project,
        session.start,
        session.ip,
        session.capture,
        session.processes,
    )


def _each_until(host: Host) -> Iterator[tuple[TracedSession, float]]:
    """Every session of the record, of every project, each with until
    when it ran as far as the record tells. A filtered one, known by its
    address, ran until a later session was given the same address, a
    session of any project."""
    sessions = read_traced_sessions(host)
    starts: dict[str, list[float]] = {}
    for session in sessions:
        if session.ip:
            starts.setdefault(session.ip, []).append(session.start)
    for same_address in starts.values():
        same_address.sort()
    for session in sessions:
        until = session.end
        if until is None:
            later = starts.get(session.ip, [])
            at = bisect.bisect_right(later, session.start)
            until = later[at] if at < len(later) else math.inf
        yield session, until


def every_recorded_session(host: Host) -> list[TracedSession]:
    """Every session of the record, of every project, each with until
    when it ran, see _each_until."""
    return [
        dataclasses.replace(session, until=until)
        for session, until in _each_until(host)
    ]


def recorded_sessions(host: Host, start: float, end: float) -> list[TracedSession]:
    """The sessions of this project in the record that ran at some point
    between start and end, see _each_until."""
    return [
        dataclasses.replace(session, until=until)
        for session, until in _each_until(host)
        if session.project == host.project_dir
        and session.start <= end
        and until >= start
    ]
