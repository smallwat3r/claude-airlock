"""What the launcher kept of sessions, read once for whatever tells of it:
--trace, which shows every line, and the lines said when a session ends
(see digest.py), which say what is worth a look.

Of the sessions that ran in a span of time, what each asked the egress
proxy for, its capture and the record of its processes (see records.py).
And of a transcript, what it holds next to what the launcher copied of it
(see compared.py)."""

from __future__ import annotations

import dataclasses
import itertools
import json
import math
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from ...budget import Budget
from ...recording.net.capture import capture_files, session_capture
from ...recording.net.egress_log import ProxyLog, ProxyRequest, proxy_log, requests_made
from ...recording.net.model_api import ANTHROPIC_ONLY, ModelPlaces
from ...recording.net.pcap import Capture, TooManyPackets
from ...recording.proc.host_health import being_recorded
from ...recording.proc.processes import (
    ProcessRecord,
    record_path,
    said_aloud,
    session_record,
)
from ...recording.records import TracedSession, recorded_sessions
from ...recording.started import Stay, stay_between, stays_between
from ...recording.transcripts.compared import Compared
from ...settings import Host
from ..transcripts.entries import unreadable_lines
from .links import Links

# What a capture takes from the budget of a trace for each of its packets,
# see Recorded.traced: what reading it holds, with the events made of it
# and the rows of the dashboard's view of those. Of a capture every part of
# which is at its packet limit (see PACKET_LIMIT of pcap.py), each packet
# a place of its own, 930,000 packets, reading it holds 394 MB, 444 bytes
# a packet, and its 480,000 events 450 MB more. Of one whose every packet
# is an event, its trace and its view took 610 MB of 300,000 packets, 2.1
# kB a packet. A session can fill its capture, and as many sessions as
# ran at once in a project are of the trace of a conversation of then
CAPTURE_HELD = 2048


@dataclass(frozen=True)
class Traced:
    """A session of the record with what its line names, as far as that
    is still kept: its capture, or the record of its processes. A session
    can have a line for each, under one name."""

    session: TracedSession
    capture: Capture | None = None
    processes: ProcessRecord | None = None
    # The numbers the connections of its capture are told by, see
    # links.py: none without a capture, and for one told of alone
    links: Links | None = None
    # Why its capture was not read, see Recorded.traced: empty for one
    # that was, and for none
    unread: str = ""


@dataclass(frozen=True)
class Recorded:
    """What the launcher kept of some sessions that ran in a span of
    time, and whether each of them was over as that was looked for:
    what the launcher records of a session that runs is copied out as it
    ends. Each part is read when it is first asked for, and once."""

    host: Host
    sessions: list[TracedSession]
    start: float
    end: float
    settled: bool = field(default=True, kw_only=True)
    # From when to when the readings of the sessions' health are kept,
    # see health_within: all that their records hold without
    health: tuple[float, float] | None = field(default=None, kw_only=True)
    # What reading their captures takes from, see traced: none for no
    # bound
    budget: Budget | None = field(default=None, kw_only=True)
    # The containers known to run now: the stay of the session of each
    # is up to now, see stay
    ongoing: frozenset[str] = field(default=frozenset(), kw_only=True)
    # When the first of the lines of the record of the sessions they were
    # read from began, as it says, see lines_span: the line of an address
    # begins before the session it is held to, see _held_to_stays
    noted_from: float = field(default=math.inf, kw_only=True)

    @classmethod
    def between(
        cls, host: Host, start: float, end: float, ongoing: frozenset[str] = frozenset()
    ) -> Recorded:
        """What is kept of this project's sessions that ran at some point
        between start and end, and of those that run, what was recorded of
        their processes so far: the record of one recorded from outside
        (see being_recorded), what the watcher of another said aloud (see
        said_aloud). One runs that the record of starts does not have
        over, however long after end that was noted, see stays_between.
        The address of a filtered session is held to the time of the
        sessions that ran then, see _held_to_stays."""
        running = [session for session in being_recorded(host) if session.start <= end]
        stays = stays_between(host, start, end)
        running += said_aloud(
            host, [(stay.container, stay.start) for stay in stays if stay.over is None]
        )
        held = _held_to_stays(recorded_sessions(host, start, end), stays, start)
        settled = not running and all(stay.over is not None for stay in stays)
        return cls(
            host,
            [*(kept for _, kept in held), *running],
            start,
            end,
            settled=settled,
            ongoing=ongoing,
            noted_from=min((line.start for line, _ in held), default=math.inf),
        )

    @cached_property
    def stay(self) -> tuple[float, float]:
        """From when to when the sessions were there, the span of time
        itself and all of each session's stay: what a session did is
        looked for over the whole of it. A span is that of a transcript,
        from its first entry to its last, and a session does things
        after the last: a command left running reaches the network, or
        asks the SSH agent, while the user reads the reply. Cut at the
        last entry, that would be in no trace. By when each session is
        noted to have started and to be over (see stay_between), and by
        the end the record of the network has of it: not by an end that
        is only taken from the next session at its address, which may be
        long after, and another project's. Of a session known to run
        (ongoing), up to now: what it does after the last entry is in the
        trace as it comes, not once it writes another."""
        first, last = stay_between(self.host, self.start, self.end, self.ongoing)
        ends = [session.end for session in self.sessions if session.end is not None]
        return (
            min([first, *(session.start for session in self.sessions)]),
            max([last, *ends]),
        )

    @cached_property
    def lines_span(self) -> tuple[float, float]:
        """From when to when what a trace reads of the launcher's records
        of Lines that tell of these sessions was noted: over all of their
        stay (see stay), from when each session of the record of starts
        there began (see starts), which a trace tells of from its start,
        and from when the first of the lines of the record of the
        sessions they were read from began (noted_from). None of it was
        noted after the stay: the end of a session is noted once what was
        recorded of it is copied out."""
        first, last = self.stay
        began = (stay.start for stay in self.starts)
        return min([first, self.noted_from, *began]), last

    @cached_property
    def traced(self) -> list[Traced]:
        """Each session with its capture and the record of its
        processes. The connections of the captures are numbered by one
        count, see links.py. Each capture is read within the budget, see
        _captured."""
        numbers = itertools.count(1)
        found = []
        for session in self.sessions:
            capture, unread = self._captured(session)
            links = Links(numbers) if capture else None
            record = session_record(self.host, session)
            if record is not None and self.health is not None:
                record = health_within(record, *self.health)
            found.append(Traced(session, capture, record, links, unread))
        return found

    def _captured(self, session: TracedSession) -> tuple[Capture | None, str]:
        """The capture of a session, read within the budget, CAPTURE_HELD
        for each of its packets, and why not where it is not read: none
        once the budget is spent, and one that would spend it is given up
        on as soon as it holds more packets than what is left of it
        takes, see read_capture of pcap.py. What that one held, a read of
        a file past it at the most, is all a capture holds past the
        budget, however full: the captures are as many as the sessions
        that ran with the conversation, and each can fill its parts. Of
        a trace, the budget is the whole of it, whose transcripts were
        read within all but a share kept for the captures, see
        CAPTURES_SHARE of session_trace.py."""
        budget = self.budget
        if budget is None or not session.capture:
            return session_capture(self.host, session), ""
        if budget.spent is not None:
            return None, budget.said()
        left = budget.bytes_left()
        most = None if left is None else left // CAPTURE_HELD
        try:
            capture = session_capture(self.host, session, most)
        except TooManyPackets as large:
            # More than is left, which what it held spends
            budget.take(size=CAPTURE_HELD * large.packets)
            return None, budget.said()
        if capture is not None and not budget.take(size=CAPTURE_HELD * capture.packets):
            return None, budget.said()
        return capture, ""

    @cached_property
    def proxy_log(self) -> ProxyLog | None:
        """The egress proxy's log, read once. None without a filtered
        session, whose requests are all it is read for, and when it
        cannot be read."""
        if not self.filtered:
            return None
        return proxy_log(stderr=subprocess.DEVNULL, mounted=self.host.egress_log)

    @cached_property
    def requests(self) -> list[tuple[ProxyRequest, TracedSession]] | None:
        """What the filtered sessions asked the egress proxy for in that
        time, each request with the session that made it. Empty without a
        filtered session, none when the proxy's log cannot be read."""
        if not self.filtered:
            return []
        if self.proxy_log is None:
            return None
        logged = self.proxy_log.requests
        return list(requests_made(logged, self.filtered, *self.stay))

    @property
    def log_begins(self) -> float | None:
        """When what is left of the proxy's log begins, where that is
        after a filtered session of these started: what the session asked
        before then is not in it, see ProxyLog. None when the log holds
        all of their time, as far as is known."""
        begins = self.proxy_log.begins if self.proxy_log else None
        started = min((session.start for session in self.filtered), default=None)
        if begins is None or started is None or begins <= started:
            return None
        return begins

    @property
    def running(self) -> list[TracedSession]:
        """The sessions that run whose processes were recorded so far, see
        between: a line of the record that tells of processes has an end."""
        return [
            session
            for session in self.sessions
            if session.processes and session.end is None
        ]

    @property
    def filtered(self) -> list[TracedSession]:
        """The sessions whose network was filtered."""
        return [session for session in self.sessions if session.ip]

    @property
    def captured(self) -> list[Traced]:
        """The sessions that were captured, one whose capture is no
        longer kept too."""
        return [found for found in self.traced if found.session.capture]

    @property
    def captures_told(self) -> list[Traced]:
        """The sessions a trace tells of the capture of: those that were
        captured, and those whose capture was lost as they ended."""
        return [
            found
            for found in self.traced
            if found.session.capture or found.session.capture_lost
        ]

    @property
    def watched(self) -> list[tuple[TracedSession, ProcessRecord]]:
        """The sessions with a record of their processes that is still
        kept, each with that record."""
        return [
            (found.session, found.processes) for found in self.traced if found.processes
        ]

    @cached_property
    def several(self) -> bool:
        """Whether more than one container is among them, or among the
        sessions the record of starts has over their stay (see starts),
        so that each line has to say which it is of: what was recorded
        of them and what the launchers noted alike. By the starts too: a
        session of which nothing was recorded uses the doors all the
        same, and one not noted to be over is taken to run, here as in
        the rest of what is told of that time."""
        names = {session.name for session in self.sessions}
        return len(names.union(stay.container for stay in self.starts)) > 1

    def behind_filter(self, session: TracedSession) -> bool:
        """Whether a session ran behind the egress filter, by any line
        of the record of it, that of its capture for one: its container
        had an address noted while it ran, see filtered."""
        return any(_of_one_session(noted, session) for noted in self.filtered)

    def processes_of(self, session: TracedSession) -> ProcessRecord | None:
        """The record of the processes of a session, none when there is
        no such record or it is no longer kept: the one of the same
        container that ran at the same time."""
        for noted, record in self.watched:
            if _of_one_session(noted, session):
                return record
        return None

    @cached_property
    def starts(self) -> list[Stay]:
        """The sessions of the record of starts over their stay, see
        stays_between."""
        return stays_between(self.host, *self.stay)

    def places(self, session: TracedSession) -> ModelPlaces:
        """Where the model's API of a session was besides Anthropic's own,
        by the hosts its start noted, see Start.model_hosts. Not by the
        settings as they are when this is read, which a session may have
        written since. Anthropic's alone for a session whose start is not
        noted, no longer kept, or of a launcher from before those were:
        what went elsewhere is said, and not taken for the conversation."""
        stay = next((stay for stay in self.starts if stay.holds(session)), None)
        if stay is None:
            return ANTHROPIC_ONLY
        return ModelPlaces(frozenset(stay.model_hosts))


def _of_one_session(noted: TracedSession, session: TracedSession) -> bool:
    """Whether two lines of the record are of one session, which has a
    line for each thing recorded of it (see Traced): of the same
    container, and of times that meet."""
    return (
        noted.name == session.name
        and noted.start <= session.until
        and noted.until >= session.start
    )


def session_files(host: Host, session: TracedSession) -> list[Path]:
    """The files of what was recorded of a session that a trace reads
    whole, whether or not they are still kept: those of its capture (see
    session_capture), and the record of its processes (see
    session_record)."""
    files: list[Path] = []
    if session.capture:
        files += capture_files(Path(host.state.captures_dir, session.capture))
    processes = record_path(host, session)
    if processes is not None:
        files.append(processes)
    return files


def health_within(record: ProcessRecord, first: float, last: float) -> ProcessRecord:
    """A record of processes with the readings of its session's health
    from first to last alone, the rest of it as it is. Those that say
    something went wrong too, a limit reached or memory stalled: one is
    made every HEALTH_EVERY seconds of procwatch while that lasts, and a
    session at its limit for hours past a conversation would fill its
    trace again. Not the processes ended for want of memory, all of
    which are kept: each is noted once, as it happens, and tells of what
    was killed, which may be a command the conversation left running."""
    held = [sample for sample in record.samples if first <= sample.when <= last]
    return dataclasses.replace(record, samples=held)


def _held_to_stays(
    lines: list[TracedSession], stays: list[Stay], start: float
) -> list[tuple[TracedSession, TracedSession]]:
    """The lines of the record of the sessions that ran at some point
    from start on (see recorded_sessions), as a trace of that time reads
    them, each after the line it was read from: each as it is, but those
    that tell of the address of a filtered session, which have no end.

    An address is noted as its session starts and is over only once it
    is given again, which may be never: its line is then among those of
    every later time. Left as it is, a trace would go back to when the
    address was noted (see Recorded.stay) and have what that session
    asked the egress proxy for as the doing of a later one. So it is held
    to the time of each session the record of starts has then in its
    container, as the dashboard holds it to a run (see
    Stay.asked_from), and left out where none of them is its own.

    Where the record of starts has no session then, of a transcript no
    sandboxed session wrote in that time, there is none to hold it to.
    It is read from start on, no further back."""
    held = []
    for line in lines:
        if line.end is not None:
            held.append((line, line))
        elif not stays:
            held.append((line, dataclasses.replace(line, start=max(line.start, start))))
        else:
            asked = (stay.asked_from(line) for stay in stays)
            held += [(line, of_stay) for of_stay in asked if of_stay is not None]
    return held


@dataclass(frozen=True)
class ReadTranscript:
    """A transcript as it is now, next to what the launcher copied of
    it, and whether it was read whole: as a trace reads it, within its
    budget (see Reading of entries.py)."""

    path: Path
    entries: list[dict]
    compared: Compared
    whole: bool

    @property
    def known(self) -> list[dict]:
        """Its entries, those the launcher copied when it holds none: a
        transcript that is no longer there is still what it was."""
        return self.entries or self.compared.gone

    @cached_property
    def apart(self) -> tuple[list[dict], list[dict]]:
        """Its entries in two, each in its order: those of the lines the
        launcher copied, and those of the lines put in where it copied,
        which no copy has (see Compared.put_in)."""
        return entries_apart(self.entries, self.compared.put_in)

    @property
    def unreadable(self) -> int:
        """How many of its lines cannot be read, of what it is known to
        hold: of one that is no longer there, as the launcher copied it."""
        return unreadable_lines(self.known)


def entries_apart(
    entries: list[dict], put_in: list[dict]
) -> tuple[list[dict], list[dict]]:
    """The entries of a transcript in two, each in its order: those that
    are not among put_in, and those that are. The two are read apart, by
    the same rule (see line_read of files.py), and told by what each
    holds: of two that hold the same, the first is taken to be the one
    put in, the trace tells the same of either. One that cannot be told
    so (see _held_as) is taken to be copied, the header counts it all
    the same."""
    left = Counter(held for held in map(_held_as, put_in) if held is not None)
    if not left:
        return entries, []
    copied: list[dict] = []
    found: list[dict] = []
    for entry in entries:
        # Each is written out only while some put in are still to be found
        held = _held_as(entry) if left else None
        if held is not None and left.get(held):
            left[held] -= 1
            if not left[held]:
                del left[held]
            found.append(entry)
        else:
            copied.append(entry)
    return copied, found


def _held_as(entry: dict) -> tuple[type, str] | None:
    """What an entry is told from another by: its class, which says
    whether it is the launcher's word (see Unreadable of files.py), and
    what it holds, as JSON. None for one that cannot be written so, too
    deep or holding what JSON does not."""
    try:
        return type(entry), json.dumps(entry)
    except (TypeError, ValueError, RecursionError):
        return None
