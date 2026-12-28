"""What the running sessions of a project do on the network and how they
are doing, for --trace --follow (see follow.py): the capture of each, what
its watcher of the processes says aloud, the egress proxy's log of those
that are filtered, and what the launchers note of the use of the SSH agent
and the Docker socket (see doors.py). Each is read by a tail, see tails.py.

What is read by docker is read less often while nothing comes of what is
followed (see Pace), and docker that fails is said, and asked again
later, see NetworkFollower."""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from ..docker import docker_answer, patient
from ..errors import Fatal
from ..events import Event, Kind, clean, flat, labelled
from ..recording.net.capture import CaptureSidecar, parts_cut_short
from ..recording.net.model_api import ModelPlaces
from ..recording.net.pcap import FIRST_PART
from ..recording.proc.host_health import running_health
from ..recording.proc.processes import ProcessRecord, Watcher, aloud_path
from ..recording.records import (
    TracedSession,
    read_traced_sessions,
    recorded_sessions,
)
from ..recording.started import Start, running_stay, stays_between
from ..settings import Host
from ..state import stamped
from .digest import known_destinations
from .records.net_events import (
    CAPTURE_LOST,
    RepeatedHolders,
    name_container,
    name_processes,
)
from .records.noted import NewlyNoted, name_on_their_lines
from .rounds import LOOK_EVERY, NOT_ALL_FOLLOWED, Round
from .shown import GAP, sidecar_ended
from .stream import Timeline
from .tails import (
    CaptureTail,
    HealthSource,
    HealthTail,
    NewPlaces,
    ProcessTail,
    ProxyTail,
    RecordTail,
    Traffic,
    WatcherTail,
)

# Seconds between two reads of the network while nothing comes of what
# is followed, at first and at the most. A read is a docker command for
# each capture followed and one more into the egress proxy when a session
# is filtered, and every LOOK_EVERY reads a docker ps or two, each a trip
# into the virtual machine of Docker Desktop, at every look of a follow
# or a chat for as long as either lasts: some a second while a turn runs.
# Twice as long after each read that found nothing, and at every look
# again once something comes, of the network or of a transcript: what a
# session that was quiet for a while does on the network is shown that
# much later at the most, a turn that runs has it read at every look
QUIET_FIRST = 1.0
QUIET_MOST = 5.0
# Seconds each docker command of a read of the network is given, in place
# of the minute of docker.py (see patient): a read of a capture takes in
# READ_MOST of capture.py at the most, 64 MB, a few seconds through docker
# exec on Docker Desktop, and the reads run on the thread a chat listens
# to claude on, Ctrl-C included
FOLLOW_SECONDS = 15.0
# Seconds the network is left unread once a docker command of a read did
# not end in its time, the daemon hanging: each read would wait as long
# again. Five times that time, for the reads to hold that thread a sixth
# of the time at the most while it hangs
UNANSWERED_WAIT = 5 * FOLLOW_SECONDS
# The most of why docker failed that is said, its own words: they hold
# what it was given, names a session chose
SAID_MOST = 200
# Seconds a capture whose session ended is waited for to be copied out of
# its sidecar, for a last look at what the sidecar no longer gives: its
# tcpdump is given 10 seconds to stop, then the copy is made
LAST_LOOK_WAIT = 30.0
# What a running session is followed by on the network: the name of its
# sidecar, of its watcher or of the record of it, and when that started
type Started = tuple[str, float]


class Pace:
    """When the network is read next, by docker: at every look while
    something comes, then at waits twice as long after each read that
    found nothing, from QUIET_FIRST up to QUIET_MOST, and at every look
    again as soon as something comes, see stir. Or after a wait of its
    own, see hold."""

    def __init__(self) -> None:
        self._wait = 0.0
        # When it is read next, by the monotonic clock
        self._next = 0.0

    def due(self) -> bool:
        return time.monotonic() >= self._next

    def read(self, came: bool) -> None:
        """It was read, and something came of it or not."""
        wait = min(max(2 * self._wait, QUIET_FIRST), QUIET_MOST)
        self.hold(0.0 if came else wait)

    def hold(self, seconds: float) -> None:
        """Leave it unread for so many seconds, and from QUIET_MOST on
        after that while nothing comes."""
        self._wait = seconds
        self._next = time.monotonic() + seconds

    def stir(self) -> None:
        """Something came of what else is followed: it is read at the
        next look, and at every one while something comes."""
        self.hold(0.0)


class NetworkFollower:
    """Follows what the running sessions of a project do on the network
    and how they are doing: the capture of each, until a last look at the
    copy its launcher makes once it ended, what its watcher of the
    processes says or the record its launcher keeps of them from outside,
    each looked at a last time once the session is over, the egress
    proxy's log for those that are filtered, and what the
    launchers note of them. With container, only what the session in the
    container of that name does. Where a session starts in timeline, no
    call from before it runs in it. Without into_sidecars, not what is
    read out of a sidecar by docker exec (the captures and the proxy's
    log): docker is asked to list containers alone, see paced. The proxy's
    log is read as a file where the host says its volume is mounted, as
    in the dashboard, see Host.egress_log.

    What is read by docker is read as often as the pace says, see paced.
    Docker that fails is said once while it does, with its own words,
    and asked again at later reads: one source it fails for does not end
    the read of the others, nor the follow or the chat, see _asked."""

    def __init__(
        self,
        host: Host,
        verbose: bool,
        timeline: Timeline,
        container: str | None = None,
        into_sidecars: bool = True,
    ):
        self._host = host
        self._verbose = verbose
        self._timeline = timeline
        self._into_sidecars = into_sidecars
        # The one session whose network and doors are followed, by the
        # name of its container, when not all of the project's are
        self._container = container
        # What was said of the process behind each connection, not said
        # again of its later lines unless verbose
        self._holders = RepeatedHolders()
        self._captures: dict[Started, CaptureTail] = {}
        # Those whose session ended, until when the copy of each is waited
        # for, see _last_looks
        self._ending: dict[Started, float] = {}
        self._health: dict[Started, HealthTail] = {}
        # What the watcher of each session says aloud
        self._watchers: dict[Started, WatcherTail] = {}
        # The records the launchers write of the sessions they record from
        # outside, by their path and start time, see host_health.py
        self._records: dict[Started, RecordTail] = {}
        # Of either, those whose session ended, until the last look at
        # each, see _last_process_looks
        self._over: list[ProcessTail] = []
        # The requests the egress filter refused since it was last
        # asked, see traffic
        self._denied = 0
        # What says the destinations new to the project of each filtered
        # session followed without a capture, by its container: see
        # _say_new
        self._uncaptured: dict[str, NewPlaces] = {}
        self._proxy = ProxyTail(host.egress_log)
        # Of the project's filtered sessions that are running, with the
        # name of the container each is of
        self._addresses: dict[str, str] = {}
        # When the network is read next, and how many reads there were,
        # see paced
        self._pace = Pace()
        self._reads = 0
        # Why docker failed at this read, empty when it did not, whether
        # a command of it did not end in its time, and whether that it
        # fails was said, see _say_failed
        self._failing = ""
        self._unanswered = False
        self._said_failed = False
        # The containers of the project's sessions that run by the
        # record of starts, of those followed: as of the last look, and
        # those whose start was noted since, see _several
        self._started: set[str] = set()
        # What the launchers note of the sessions, shown from now: how
        # the sandbox of one was started, the uses of the SSH agent and
        # the Docker socket, and what a chat found changed in what Claude
        # Code says
        self._noted = NewlyNoted(host, container)
        # What of it was taken ahead of a read of the network, until
        # poll_notes gives it, see _take_notes
        self._taken: list[Event] = []
        # What the connections of the captures are numbered by, all of
        # them by one count: a number is used once in what is shown, see
        # links.py
        self._numbers = itertools.count(1)

    def ours(self, session: str) -> bool:
        """Whether what a session does on the network and with the
        doors is followed, by the name of its container."""
        return self._container in (None, session)

    def paced(self, found: Round, first: bool, stirred: bool) -> None:
        """Read what is followed of the network when its pace says (see
        Pace), with a look for the sessions that started or ended every
        LOOK_EVERY reads, and at each while docker fails, for it to be
        known when it no longer does. With stirred, something came of
        what else is followed, which has it read now, unless a docker
        command of the read before did not end in its time: each would
        wait as long again. What is read without docker, of the watchers
        and of the records of sessions, is read at every look, and has
        the network read at the next once something comes of it."""
        self._take_notes()
        if not self._into_sidecars:
            self._paced_listing(found)
            return
        if stirred and not self._unanswered:
            self._pace.stir()
        before = len(found.events)
        if not self._pace.due():
            self.poll(found, read=False)
            if len(found.events) > before and not self._unanswered:
                self._pace.stir()
            return
        looked = self._reads % LOOK_EVERY == 0 or self._said_failed
        self._reads += 1
        self._failing, self._unanswered = "", False
        with patient(FOLLOW_SECONDS):
            if looked:
                self.look(found, first)
            took = self.poll(found)
        self._say_failed(found, looked)
        if self._unanswered:
            self._pace.hold(UNANSWERED_WAIT)
        else:
            self._pace.read(took or len(found.events) > before)

    def _paced_listing(self, found: Round) -> None:
        """paced without into_sidecars: what is read without docker at
        every look, the proxy's log where it is mounted among it, and
        every LOOK_EVERY of them (at each while docker fails) which
        sessions are watched, and which are filtered, by what docker
        lists."""
        looked = self._reads % LOOK_EVERY == 0 or self._said_failed
        self._reads += 1
        if looked:
            self._failing, self._unanswered = "", False
            self._started = self._running_by_starts()
            with patient(FOLLOW_SECONDS):
                if self._proxy.mounted:
                    self._addresses = self._filtered_addresses()
                self._follow_health(self._health_sources(), found)
            self._say_failed(found, looked)
        self.poll(found, read=False)

    def _asked[Given](self, ask: Callable[[], Given], otherwise: Given) -> Given:
        """What a docker command of a read of the network gives, otherwise
        when docker could not be started (see unstartable of docker.py):
        not found, not to be run, or a process it could not be given. And
        otherwise without asking, once a command of the read did not end
        in its time, the daemon hanging: each would wait as long again.
        Either is noted to be said, see _say_failed, and one source of
        what is followed that fails does not end the read of the others."""
        if self._unanswered:
            return otherwise
        began = time.monotonic()
        try:
            return ask()
        except Fatal as problem:
            self._failed(flat(str(problem))[:SAID_MOST])
            return otherwise
        finally:
            if time.monotonic() - began >= FOLLOW_SECONDS:
                self._unanswered = True
                self._failed(
                    f"docker did not answer within {FOLLOW_SECONDS:.0f} seconds"
                )

    def _failed(self, why: str) -> None:
        """Note why docker failed at this read, the first reason of it."""
        self._failing = self._failing or why

    def _listed[Listed](self, ask: Callable[[], Listed | None]) -> Listed | None:
        """What a docker ps of a look lists, none when docker did not say,
        which is no list of nothing running: noted as failed."""
        listed = self._asked(ask, None)
        if listed is None:
            self._failed("docker ps failed")
        return listed

    def _running(self) -> set[str] | None:
        """The names of the containers running now, none when docker did
        not say, see _listed."""
        said = self._listed(lambda: docker_answer("ps", "--format={{.Names}}"))
        return None if said is None else set(said.split())

    def _say_failed(self, found: Round, looked: bool) -> None:
        """Say that docker failed at this read, and why, once while it
        does: it is asked again at later reads. And once a look had all it
        asked answered again: what the captures and the proxy's log hold
        is read on from where it was read to, of a session that ended
        meanwhile from the copy its launcher made."""
        if self._failing:
            if not self._said_failed:
                self._said_failed = True
                said = (
                    f"{NOT_ALL_FOLLOWED} while docker fails ({self._failing}),"
                    " it is asked again later"
                )
                found.notes.append(labelled("network", said))
        elif looked and self._said_failed:
            self._said_failed = False
            again = "all followed again, from where it was: docker answers"
            found.notes.append(labelled("network", again))

    def look(self, found: Round, first: bool) -> None:
        """Start to follow the captures and the watchers of the project's
        sessions that started, let go of those that ended, and note the
        addresses of its filtered sessions that run. At the first look,
        say so when none is recorded. What docker did not say of is kept
        as it was, see _asked."""
        project_dir = self._host.project_dir
        listed = self._listed(lambda: CaptureSidecar.running(project_dir))
        self._started = self._running_by_starts()
        self._addresses = self._filtered_addresses()
        watched = self._health_sources()
        running = self._follow_captures(listed, found)
        self._follow_health(watched, found)
        if first and not self._failing and not running and not self._addresses:
            found.notes.append(
                labelled(
                    "network",
                    "no session of this project is recorded now"
                    " (none runs, CLAUDE_AIRLOCK_NET_LOG=0, or not sandboxed)",
                )
            )

    def _follow_captures(
        self, listed: list[Started] | None, found: Round
    ) -> list[Started]:
        """Start to follow the captures of the project's sessions that
        are listed to run, and let go of those that ended (see
        _last_looks). Which are running. With listed none, Docker did
        not say: what is followed is kept as it is, it is not taken to
        have ended, to be read again from its start."""
        running = (
            [key for key in self._captures if key not in self._ending]
            if listed is None
            else [key for key in listed if self.ours(CaptureSidecar.session_of(key[0]))]
        )
        for sidecar, started in running:
            if (sidecar, started) not in self._captures:
                # What the project was noted to reach before, for what is
                # new to be said: as it is now, a session notes its own
                # when it ends
                known = known_destinations(self._host)
                tail = CaptureTail(sidecar, self._verbose, known, numbers=self._numbers)
                # Its own start alone, one noted since its capture was
                # started, which a launch starts first. After a launcher
                # was killed the session before is the one of the name
                # that runs, by the record, until this one's start is
                # noted: this capture is none of that one's
                stay = running_stay(self._host, tail.session)
                if stay is not None and stay.start >= stamped(started):
                    _as_started(tail, stay.filtered, stay.model_hosts)
                self._captures[(sidecar, started)] = tail
                # No call from before it was started runs in it
                self._timeline.began(tail.session, started)
                name = clean(tail.session)
                found.notes.append(
                    labelled("network", f"following the capture of {name}")
                )
        now = time.monotonic()
        for key in running:
            self._ending.pop(key, None)
        for key in set(self._captures) - set(running) - set(self._ending):
            # Its launcher copies it out as the session ends, and notes
            # the copy once it is made
            self._ending[key] = now + LAST_LOOK_WAIT
        self._last_looks(found, now)
        return running

    def _follow_health(
        self, watched: dict[Started, tuple[str, HealthSource]], found: Round
    ) -> None:
        """Start to follow how each of the sessions watched is doing, and
        let go of those no longer watched, with what was said of each up
        to its end (see _last_process_looks): without a word on the
        following of it, unless what said so is gone and the session is
        not, as far as docker says."""
        several = self._several()
        self._last_process_looks(several, found)
        gone = [self._health.pop(key) for key in set(self._health) - set(watched)]
        left = (self._running() if gone else None) or set()
        for health in gone:
            events = health.last_look()
            name_container(events, health.session, several)
            found.events += [(None, event) for event in events]
            if health.session in left:
                found.notes.append(
                    labelled(
                        "processes",
                        f"the record of {clean(health.session)} is INCOMPLETE,"
                        " its watcher ended before the session did",
                    )
                )
        for key, (session, source) in watched.items():
            if key not in self._health:
                self._health[key] = HealthTail(session, source)

    def _last_process_looks(self, several: bool, found: Round) -> None:
        """Let go of what is read of the processes of the sessions that
        ended (see _health_sources), each with a last look for what was
        said after it was last read: the record a launcher wrote from
        outside as it is kept, all of it, and what a watcher said aloud
        where its launcher has not let go of the file yet (see
        ProcessTail.last_look)."""
        for tail in self._over:
            events = tail.last_look()
            name_container(events, tail.session, several)
            found.events += [(None, event) for event in events]
        self._over.clear()

    def _last_looks(self, found: Round, now: float) -> None:
        """Let go of the captures whose session ended, each once the copy
        its launcher made of it is noted, with a last look at that copy
        for what the sidecar no longer gave (see CaptureTail.last_look).
        Or once it is noted LOST, the copy could not be made and none is
        to come, or once the copy was waited for LAST_LOOK_WAIT. A lost
        one is known by its session and the second it started, which its
        copy would be named by."""
        if not self._ending:
            return
        noted = read_traced_sessions(self._host)
        copies = {session.capture: session for session in noted if session.capture}
        lost = {
            (session.name, int(session.start))
            for session in noted
            if session.capture_lost
        }
        for key, until in list(self._ending.items()):
            sidecar, started = key
            copy = f"{sidecar}-{int(started)}.{CaptureSidecar.EXTENSION}"
            gone = (CaptureSidecar.session_of(sidecar), int(started)) in lost
            if copy not in copies and not gone and now < until:
                continue
            del self._ending[key]
            tail = self._captures.pop(key)
            if copy in copies:
                events = tail.last_look(Path(self._host.state.captures_dir, copy))
                name_container(events, tail.session, self._several())
                found.events += [(None, event) for event in events]
            name = clean(tail.session)
            said = CAPTURE_LOST if gone else "ended"
            found.notes.append(labelled("network", f"the capture of {name} {said}"))
            if copy in copies:
                self._note_incomplete(tail, copies[copy], found)

    @staticmethod
    def _note_incomplete(tail: CaptureTail, noted: TracedSession, found: Round) -> None:
        """Say what the copy of a capture whose session ended has found
        missing, at the last look at it: the span its parts of what
        starts and ends a connection did not keep (see Capture.gap), and
        that its sidecar ended before the session did, as its line of
        the record says."""
        name = f"the capture of {clean(tail.session)}"
        said = sidecar_ended(name, noted)
        if tail.capture.gap:
            since, until = map(datetime.fromtimestamp, tail.capture.gap)
            said.append(GAP.format(name, since, until))
        found.notes += [labelled("network", line) for line in said]

    def _health_sources(self) -> dict[Started, tuple[str, HealthSource]]:
        """The source of health readings for each running session of the
        project: its watcher sidecar, or the record its launcher writes
        when there is no watcher (see host_health.py). Each key is the
        watcher's name or the record's path, with the start time. Each
        value is the session's name and what reads it.
        Those that are gone are kept aside for a last look, see
        _last_process_looks."""
        sources: dict[Started, tuple[str, HealthSource]] = {}
        project_dir = self._host.project_dir
        listed = self._listed(lambda: Watcher.running(project_dir))
        # As for the captures, see _follow_captures
        running = (
            set(self._watchers)
            if listed is None
            else {
                (watcher, started)
                for watcher, started in listed
                if self.ours(Watcher.session_of(watcher))
            }
        )
        for gone in set(self._watchers) - running:
            self._over.append(self._watchers.pop(gone))
        for key in running:
            if key not in self._watchers:
                aloud = aloud_path(self._host, key[0])
                self._watchers[key] = WatcherTail(key[0], aloud)
            tail = self._watchers[key]
            sources[key] = (tail.session, tail)
        written = running_health(self._host)
        kept = {(record, started) for record, _, started in written}
        for gone in set(self._records) - kept:
            self._over.append(self._records.pop(gone))
        for record, session, started in written:
            read = self._records.setdefault(
                (record, started), RecordTail(record, session)
            )
            sources[(record, started)] = (session, read)
        return {key: asked for key, asked in sources.items() if self.ours(asked[0])}

    def _filtered_addresses(self) -> dict[str, str]:
        """The addresses of the project's filtered sessions that are
        running, the proxy's log tells its requests apart by them, each
        with the name of its session's container. As they were when
        docker did not say which run."""
        now = time.time()
        recorded = [
            session for session in recorded_sessions(self._host, now, now) if session.ip
        ]
        if not recorded:
            return {}
        # A filtered session has the address of its sidecar when it is
        # captured, either way it runs while a container of its name does
        running = self._running()
        if running is None:
            return self._addresses
        filtered = [
            session
            for session in recorded
            if session.name in running and self.ours(session.name)
        ]
        for session in filtered:
            # As of a captured one: no call from before it runs in it
            self._timeline.began(session.name, session.start)
        return {session.ip: session.name for session in filtered}

    def _running_by_starts(self) -> set[str]:
        """The containers of the project's sessions the record of starts
        has running now, of those followed."""
        running = stays_between(self._host, time.time(), math.inf)
        return {
            stay.container
            for stay in running
            if stay.over is None and self.ours(stay.container)
        }

    def _several(self) -> bool:
        """Whether more than one of the project's sessions is followed,
        so that each line has to say which it is of, what is read of the
        network and what the launchers noted alike: those followed on
        the network, and those the record of starts has running (see
        _started). By the starts too, as a trace goes (see
        Recorded.several): a session of which nothing is recorded uses
        the doors all the same."""
        names = {capture.session for capture in self._captures.values()}
        names.update(health.session for health in self._health.values())
        names.update(self._addresses.values())
        return len(names | self._started) > 1

    def poll(self, found: Round, read: bool = True) -> bool:
        """What the sessions followed did on the network since the last
        look, and how they are doing. Without read, only what is read
        without docker: what the watchers said, the launchers wrote of
        the sessions they record from outside, and the proxy logged where
        its log is mounted. Whether a capture took in anything, which may
        be shown at a later look only (see SETTLE of tails.py)."""
        several = self._several()
        # What the watchers said first: which process made a connection
        # is said with the connection
        records = self._poll_processes(several, found)
        took = read and self._poll_captures(records, several, found)
        if (read or self._proxy.mounted) and self._addresses:
            addresses = self._addresses
            requests: list[Event] = self._asked(
                lambda: self._proxy.poll(addresses, several), []
            )
            self._denied += sum(bool(event.fields["denied"]) for event in requests)
            self._say_new(requests)
            found.events += [(None, event) for event in requests]
        self._poll_health(several, found)
        return took

    def _say_new(self, requests: list[Event]) -> None:
        """Say which of the hosts the egress proxy let the sessions
        through to are new to the project, see NewPlaces: by that of a
        session's capture where one is followed, for what its capture
        and the proxy's log both tell of to be said once. Of a session
        followed without one, by one of its own, made as the proxy first
        logs a request of it and kept while its address is."""
        running = set(self._addresses.values())
        self._uncaptured = {
            session: new
            for session, new in self._uncaptured.items()
            if session in running
        }
        captured = {tail.session: tail.new for tail in self._captures.values()}
        for event in requests:
            session = str(event.fields["container"])
            new = captured.get(session) or self._uncaptured.get(session)
            if new is None:
                new = self._uncaptured[session] = NewPlaces(
                    known_destinations(self._host)
                )
            new.say([event], filtered=True)

    def _poll_processes(self, several: bool, found: Round) -> dict[str, ProcessRecord]:
        """What was said of the processes of the sessions since the last
        look, by their watchers and in the records of those recorded from
        outside, and what each was said to run so far, by its session.
        With what a watcher says no more of from now on, once it said as
        much of it as it says aloud, see NoMore of net_events.py."""
        records: dict[str, ProcessRecord] = {}
        tails: list[ProcessTail] = [*self._watchers.values(), *self._records.values()]
        for tail in tails:
            events = tail.poll()
            records[tail.session] = tail.record
            name_container(events, tail.session, several)
            found.events += [(None, event) for event in events]
            found.notes += [
                labelled("processes", no_more.told(tail.session))
                for no_more in tail.newly_hushed()
            ]
        return records

    def _poll_captures(
        self, records: dict[str, ProcessRecord], several: bool, found: Round
    ) -> bool:
        """What the captures of the running sessions took since the last
        look, each connection with the process its record says made it,
        and that one is INCOMPLETE or STOPPED, once it is found so.
        Whether any took in anything."""
        took = False
        for key, capture in self._captures.items():
            if key in self._ending:
                # Stopped, its copy is waited for
                continue
            events: list[Event] = self._asked(capture.poll, [])
            took = took or capture.taken > 0
            brief = not self._verbose
            if capture.session in records:
                name_processes(events, records[capture.session], brief=brief)
            if brief:
                self._holders.drop(capture.session, events)
            name_container(events, capture.session, several)
            found.events += [(None, event) for event in events]
            dead = self._asked(capture.newly_died, "")
            if dead:
                found.notes.append(
                    labelled(
                        "network",
                        f"the capture of {clean(capture.session)} is INCOMPLETE,"
                        f" a recorder ended before the session did: {flat(dead)}",
                    )
                )
            if capture.newly_cut_short():
                found.notes.append(labelled("network", _cut_short(capture)))
        return took

    def _poll_health(self, several: bool, found: Round) -> None:
        """How the sessions are doing, as far as was said since the last
        look, and that the record of one is INCOMPLETE, once nothing was
        said of it for too long (see HealthTail.newly_silent)."""
        for health in self._health.values():
            events = health.poll()
            name_container(events, health.session, several)
            found.events += [(None, event) for event in events]
            silent = health.newly_silent()
            if silent is not None:
                found.notes.append(
                    labelled(
                        "processes",
                        f"the record of {clean(health.session)} is INCOMPLETE,"
                        f" its watcher said nothing for {silent:.0f}s",
                    )
                )

    def _take_notes(self) -> None:
        """Take what the launchers of the project's sessions noted since
        the last time, kept for poll_notes to give, and tell each capture
        how its session was started, see _as_started. Ahead of each read
        of the network: a start is noted before anything of its session
        is in the capture, so is told before that is shown."""
        noted = self._noted.poll()
        captures = {tail.session: tail for tail in self._captures.values()}
        for event in noted:
            if event.kind is not Kind.STARTED:
                continue
            container = str(event.fields.get("container"))
            self._started.add(container)
            tail = captures.get(container)
            if tail:
                start = Start.from_note(event.fields)
                _as_started(tail, start.net_filter, start.model_hosts)
        self._taken += noted

    def poll_notes(self, found: Round) -> None:
        """What the launchers of the project's sessions noted since the
        last time: the starts, the uses of the doors, the changes chats
        found and the requests to the model, each of those with where
        the capture of its session saw it go. Each says on its line
        which session it is of where several are followed, as what is
        read of the network does, see _several."""
        self._take_notes()
        noted, self._taken = self._taken, []
        captures = {tail.session: tail for tail in self._captures.values()}
        for event in noted:
            tail = captures.get(str(event.fields.get("container")))
            if event.kind is Kind.REQUEST and tail:
                tail.wire.place(event, tail.seen)
        name_on_their_lines(noted, self._several())
        found.events += [(None, event) for event in noted]

    def traffic(self) -> Traffic:
        """What the followed sessions did on the network since this was
        last asked, as far as their captures and the egress proxy's log
        were read by now."""
        summed = Traffic(denied=self._denied)
        self._denied = 0
        for capture in self._captures.values():
            summed += capture.traffic()
        return summed


def _as_started(tail: CaptureTail, filtered: bool, model_hosts: Iterable[str]) -> None:
    """Tell the capture of a session how the session was started, as its
    start noted (see CaptureTail.started): whether behind the egress
    filter, and where its model's API is besides Anthropic's own, by the
    hosts of its base URLs (see Recorded.places). The start is noted
    after the capture is started and before anything of the session's is
    in it: told as the capture begins to be followed where it is noted by
    then, else from the note as it comes, ahead of the next read of the
    capture."""
    tail.started(filtered, ModelPlaces(frozenset(model_hosts)))


def _cut_short(tail: CaptureTail) -> str:
    """What is said of the capture of a running session once a part of it
    stopped at its packet limit. What comes later of that part is missing,
    but of what starts and ends a connection: its latest is kept in the
    sidecar, and read once the session ended."""
    cut = parts_cut_short(tail.capture)
    said = (
        f"the capture of {clean(tail.session)} STOPPED at its packet limit"
        f" ({', '.join(cut)}), what comes later of that is missing"
    )
    if FIRST_PART in cut:
        said += (
            ": of what starts and ends a connection the latest is kept, and"
            " shown once the session ended"
        )
    return said
