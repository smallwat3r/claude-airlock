"""The trace of a session, as --trace shows it and --trace stats sums it
up: the events of its transcript and of those of its subagents, with
those of what was taken out of them and put in them, and what the
launcher recorded of the sandboxes while it ran, in the order they
happened, each of a transcript tied to the others as following the
session ties them (see numbers.py), under a header that says what to
know of it before reading on. With what the header was made of that the
events do not hold, for what is made of traces: the stats of several
sessions, see stats.py.

How it is shown is trace.py's, the reading of a transcript is
transcript.py's and the network's side of a trace net_events.py's."""

from __future__ import annotations

import dataclasses
import functools
import math
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from ..budget import Budget
from ..errors import Fatal
from ..events import Event, Kind, Wrong, flat, labelled
from ..projects import (
    ALL_READ,
    Unread,
    project_root,
    subagent_files,
    subagent_id,
    subagents_unread,
)
from ..recording.proc.secrets import session_secrets
from ..recording.procwatch import HEALTH_EVERY, Secrets
from ..recording.started import Start, start_summary
from ..recording.transcripts.compared import Compared
from ..recording.transcripts.copies import copied_between, removed_subagents
from ..settings import Host, Settings, load_settings
from .records.api_events import place_calls
from .records.looked import RecordsLooked, lines_let_go, records_looked
from .records.net_events import network
from .records.noted import noted_events
from .records.recorded import ReadTranscript, Recorded
from .records.unseen import mark_unseen, unseen_summary
from .records.wire import on_the_wire
from .stream import EVERYTHING, Filter, Placing, Timeline
from .transcripts.entries import (
    Dating,
    EventsMade,
    Reading,
    entry_times,
    short_id,
    step_of,
    title,
    written_order,
)
from .transcripts.numbers import Subagent, numbered
from .transcripts.planted import (
    INJECTION,
    Planted,
    read_said,
    signs_held,
    signs_kept,
)
from .transcripts.summary import (
    PUT_IN_FIELD,
    REMOVED_FIELD,
    Figures,
    Flag,
    Flagged,
    flagging,
    marked,
    session_figures,
    summary,
)
from .transcripts.transcript import (
    READ_BLOCKS,
    WalkOptions,
    entry_events,
    taken_out_events,
)
from .worked import Worked

# What an event of what was taken out of a transcript says of itself, and
# one of what was put in where the launcher copied it
REMOVED = "REMOVED FROM THE TRANSCRIPT"
PUT_IN = "PUT IN THE TRANSCRIPT LATER"
# What the header says of the records of a session whose transcripts
# say nowhere when it ran, and that the launcher has no copy of
NO_TIME = (
    "NOT LOOKED AT, nor what was noted of the session: its transcript"
    " says nowhere when it ran, and the launcher copied none of it"
)
# What follows a directory mounted read-only, as the start of a session
# notes it, see Start.of
READ_ONLY_NOTED = " (ro)"
# What the trace of a session may take, of all its transcripts together
# (see Reading), the diffs of their Edits (see Sides) and its captures,
# before what is left is said to be: what is read and held, of which the
# transcripts have all but the captures' share (see CAPTURES_SHARE),
# 3 GB, nine times what the largest session here takes (51 MB of
# transcripts, 330 MB read and held with its copies), the steps of
# comparing, about two seconds of them and more than a hundred times what
# that session's Edits took, and a time for what neither foresees, a
# hundred times what tracing it takes
TRACE_SECONDS = 300.0
TRACE_BYTES = 4 << 30
TRACE_STEPS = 20_000_000
# The share of a trace's bytes its transcripts stop short of, one in so
# many, kept for its captures, which are read after them: a session can
# write its transcripts to spend all they are given, and is not to leave
# unread with it the record taken from outside the sandbox. Of
# TRACE_BYTES, 1 GB, which reads 520,000 packets at CAPTURE_HELD of
# recorded.py: a capture holds a few thousand as a rule, and 930,000 with
# every part at its packet limit. Of the dashboard's 768 MB, 192 MB, which
# reads 98,000, about one part at its limit (PACKET_LIMIT of pcap.py), and
# leaves its transcripts 576 MB, more than the largest conversation here
# counts (see TRACE_BYTES of views.py). The captures have what the
# transcripts left of theirs too.
CAPTURES_SHARE = 4
# What each event a trace makes of an entry takes from its budget, over
# what the line of the entry holds read (see EventsMade of entries.py): the
# event, and the row of the dashboard's view of it. Of results of a few
# bytes, a line takes 3 KB of resident memory as its trace and its view
# are made, where it counts 1.8 KB read, and without this a transcript
# of them took 1.9 times its count, one of a thousand of them to a line
# 3 times. With it, none of the worst transcripts built takes more than
# 0.86 times its count, and the largest conversation here, whose parts
# are long, counts 5% more. --trace, which makes no view, reads one
# within 0.77 times its count, 3.1 GB at TRACE_BYTES. The entries of the
# launcher's copies that a transcript no longer has, and of what was put
# in it, take from the budget the same way as they are held (see HeldRoom of
# compared.py): of the copies of removed subagents, a thousand results
# to a line, a view is made within 0.83 times its count, and --trace
# reads them within 0.57
EVENT_HELD = 2048
# What the events a trace makes of its entries take, of the blocks a walk
# makes an event of alone: of the rest of what a line holds, none is made
EVENTS_MADE = EventsMade(EVENT_HELD, READ_BLOCKS)
# Seconds each side of a conversation's span that the readings of its
# sessions' health are kept from (see _recorded): one is made every
# HEALTH_EVERY seconds, of what was used then and of the CPU used since
# the one before, and one of those intervals each side keeps the reading
# that tells of its first entry and of its last
HEALTH_MARGIN = HEALTH_EVERY


@dataclass(frozen=True)
class SessionTrace:
    """The trace of a session: its header and its events, with the
    figures of the entries its transcripts are known to hold, those of
    its subagents too (see Figures), its title as its header names it,
    how many of what it read show signs of being planted and of its
    calls were flagged, and whether every session that ran in its time
    was over as its records were read (see Recorded): a trace made again
    once one that ran is over has what the launcher copied out of it.
    With the time its records were looked through for, from when to
    when, none where none was (see _when_ran), the events each of those
    counts of what was flagged counts, by their places (see Flagging),
    and what it looked at of the launcher's records, as it was before it
    read them (see RecordsLooked), none where it looked at none: a trace
    made again once that changed has none of what went."""

    header: list[str]
    events: list[Event]
    figures: Figures
    title: str
    planted: int
    flagged: Flagged
    settled: bool = True
    span: tuple[float, float] | None = None
    counted: Mapping[int, frozenset[Flag]] = field(default_factory=dict)
    looked: RecordsLooked | None = None

    def flags(self, place: int) -> frozenset[Flag]:
        """What the event at a place is flagged for, as the header counts
        what was flagged: what is counted of it (see Flagging), or what
        it is marked as (see marked)."""
        return self.counted.get(place, frozenset()) | marked(self.events[place])

    def flagged_events(self, flag: Flag) -> int:
        """How many of its events are flagged for flag, see flags: of an
        entry taken out of a transcript or put in, how many there were."""
        return sum(flag in self.flags(place) for place in range(len(self.events)))


def trace_budget() -> Budget:
    """What the trace of one session may take, see TRACE_BYTES: one for
    each trace, of each session where several are traced."""
    return Budget(TRACE_SECONDS, most_bytes=TRACE_BYTES, most_steps=TRACE_STEPS)


def transcripts_bytes(left: int) -> int:
    """Of so many bytes left of a trace's budget, those its transcripts
    are read within: all but the share kept for its captures, see
    CAPTURES_SHARE."""
    return left - left // CAPTURES_SHARE


def transcripts_budget(budget: Budget) -> Budget:
    """The part of a trace's budget its transcripts are read within, and
    the sides of their Edits compared, see transcripts_bytes."""
    left = budget.bytes_left()
    return budget.short_of(0 if left is None else left - transcripts_bytes(left))


def removed_events(
    gone: list[dict], left: list[dict], project_dir: str, options: WalkOptions
) -> list[Event]:
    """The events of the entries the launcher copied and the transcript
    no longer has, each said to have been removed. Read next to what the
    transcript still has, see taken_out_events: a result that was taken
    out or altered while its call was left is one of them."""
    events = taken_out_events(gone, left, project_dir, options)
    return _marked(events, REMOVED, REMOVED_FIELD)


def put_in_events(
    put_in: list[dict], copied: list[dict], project_dir: str, options: WalkOptions
) -> list[Event]:
    """The events of the entries of a transcript that were put in where
    the launcher copied it, which no copy has, each said to have been.
    Walked apart from the rest, as what was taken out is (see
    removed_events): a result put in the place of another is named after
    its call, and a call put in is told with its result."""
    events = taken_out_events(put_in, copied, project_dir, options)
    return _marked(events, PUT_IN, PUT_IN_FIELD)


def _marked(events: list[Event], said: str, field: str) -> list[Event]:
    """Events that are not what the launcher copied, each saying so, by
    a field of that name too, and as something gone wrong in all of it."""
    for event in events:
        event.notes.append(said)
        event.fields[field] = True
        event.went_wrong(Wrong.THROUGHOUT)
    return events


def _subagents_header(compared: list[Compared]) -> list[str]:
    """The line that says how far the transcripts of a session's
    subagents are to be believed, none for a session without any."""
    if not compared:
        return []
    return functools.reduce(Compared.with_, compared).header(len(compared))


def _unread_header(unread: Unread) -> list[str]:
    """The line that says a session has transcripts of subagents that are
    not read, and what of them (see subagents_unread), none when it has
    not: what those subagents ran is in no line below."""
    if not unread:
        return []
    said = f"NOT ALL READ: {unread.said()}, what those subagents did is not told"
    return [labelled("subagents", said)]


def _taken_out_header(taken: Sequence[Event]) -> list[str]:
    """The line that says what went wrong in what was taken out of
    transcripts that are still there, none when nothing did: the counts
    of the header are of the transcripts as they are now, and a call
    whose failure was taken out of one would read as none there."""
    failed = sum(event.call and event.fields.get("failed") is True for event in taken)
    planted = sum(bool(event.fields.get(INJECTION)) for event in taken)
    said = [f"{failed} calls FAILED"] if failed else []
    said += [read_said(planted)] if planted else []
    if not said:
        return []
    among = f"among what is shown as REMOVED, {' and '.join(said)}: see --failed"
    return [labelled("transcript", among)]


def _session_header(
    own: ReadTranscript,
    subagents: list[ReadTranscript],
    named: str,
    unread: Unread = ALL_READ,
    taken: Sequence[Event] = (),
) -> list[str]:
    """The lines of the header that say which session it is, by its id
    and as it is named, and how far the transcripts of it and of its
    subagents are to be believed: unread is what of the transcripts of
    its subagents is not read, and taken the events of what
    was taken out of those that are still there. What to know of it
    before reading on comes next, see summary."""
    unreadable = sum(one.unreadable for one in (own, *subagents))
    cannot_be_read = labelled(
        "transcript",
        f"{unreadable} lines CANNOT BE READ, shown as UNREADABLE:"
        " what was done there is not told",
    )
    return [
        labelled("session", f"{flat(own.path.stem)}  {named}"),
        *own.compared.header(),
        *_subagents_header([of_one.compared for of_one in subagents]),
        *_unread_header(unread),
        *_taken_out_header(taken),
        *([cannot_be_read] if unreadable else []),
    ]


def _read_within(host: Host, path: Path, reading: Reading) -> ReadTranscript | None:
    """A transcript next to the launcher's copies of it, as part of the
    reading of all of a trace's, within its budget (see Reading). None
    once that is spent, nothing of it is then read."""
    compared = reading.compared(host, path)
    if compared is None:
        return None
    taken = reading.transcript(path)
    return ReadTranscript(path, taken.entries, compared, taken.whole)


def transcripts_read(
    host: Host, path: Path, reading: Reading
) -> tuple[ReadTranscript | None, list[ReadTranscript]]:
    """A session's transcript and those of its subagents, those still
    there and those the launcher has a copy of that a session removed,
    each next to the launcher's copies of it, as its trace reads them
    within the budget of a reading (see _read_within): its own, none and
    no others once the budget was spent before it, then those of its
    subagents that were read. The dashboard makes a conversation's
    figures of them too, so that what its trace reads whole they read
    whole, and what it says NOT ALL READ they say was cut short."""
    own = _read_within(host, path, reading)
    if own is None:
        return None, []
    # What its subagents did is in a transcript of each, see subagent_files
    of_subagents = [*subagent_files(path), *removed_subagents(host, path)]
    subagents = [
        read
        for file in of_subagents
        if (read := _read_within(host, file, reading)) is not None
    ]
    return own, subagents


def _dated_header(placing: Placing) -> list[str]:
    """The line that says how many lines of the transcripts are dated
    back or ahead, see Placing, none when none is: a session can add
    lines dated as it likes."""
    said = [f"{placing.back} DATED BACK"] if placing.back else []
    said += [f"{placing.ahead} DATED AHEAD"] if placing.ahead else []
    if not said:
        return []
    line = (
        f"{' and '.join(said)}, each shown where it was written with the time"
        " it gives: that is not taken for when the session ran, nor is"
        " anything said to be made during what it called, see --failed"
    )
    return [labelled("transcript", line)]


def _budget_header(reading: Reading, walked: bool) -> list[str]:
    """The lines that say what the budget of a trace left out, none when
    it left nothing: the transcripts it read in part or not at all, or,
    of a trace that read them whole and spent it comparing the sides of
    Edits as it walked them (walked), the Edits that were not compared.
    And the names of a file read already, which were not read again."""
    budget = reading.budget
    lines = []
    if reading.cut or reading.left:
        parts = [f"{reading.cut} in part"] if reading.cut else []
        parts += [f"{reading.left} not at all"] if reading.left else []
        said = (
            f"NOT ALL READ, {reading.said()}: {', '.join(parts)}, what is past"
            " that is not told"
        )
        lines.append(labelled("transcripts", said))
    elif walked:
        said = (
            f"NOT ALL COMPARED, {budget.said()}: the Edits after that are shown"
            " as all taken out and all put in"
        )
        lines.append(labelled("transcripts", said))
    if reading.again:
        said = (
            f"{reading.again} are other names of a file read already (a hard"
            " link), shown once: Claude Code gives a transcript one name"
        )
        lines.append(labelled("transcripts", said))
    return lines


def placed_in_order(
    placing: Placing, budget: Budget, chosen: Filter
) -> tuple[list[Event], list[str]]:
    """The events of a trace in the order they happened, those chosen,
    each thing on the network held against the calls running then (see
    Placing.ordered), within the time of the trace's budget. And the
    line of the header that says how much of the network was not held
    against them once that time was up, none when all of it was: those
    lines say nothing of a call, which is not to read as none running."""
    # Not what is left of its bytes, which its captures may have spent
    within = budget.by_time()
    timeline = Timeline(within)
    events = placing.ordered(timeline, chosen)
    if not timeline.unmarked:
        return events, []
    said = (
        f"NOT ALL WORKED OUT, {within.said()}: the last {timeline.unmarked}"
        " connections and files of secrets opened say neither the call they"
        " were made during nor that none ran"
    )
    return events, [labelled("during", said)]


class Side(NamedTuple):
    """The events of a transcript: those of each line of what it holds as
    the launcher copied it, with how the line is dated (see
    written_order), of what was put in it and of what was taken out of
    it, and of them those of what it is known to hold (see
    ReadTranscript.known), the ones its header is about."""

    lines: list[tuple[Dating, list[Event]]]
    put_in: list[Event]
    removed: list[Event]
    known: list[Event]
    # Those of what was taken out of it, while it is still there
    taken: list[Event]

    @property
    def events(self) -> list[Event]:
        left = [event for _, events in self.lines for event in events]
        return [*left, *self.put_in, *self.removed]


@dataclass
class Remembered:
    """What the makings of the trace of one session work out of each line
    of its transcripts (see Reading) and of each text they look through
    for signs of being planted (see signs_kept), kept from one making to
    the next, see Worked: of a running session's, which writes a few
    lines between two, most of what the next reads is what the last did.
    A trace made with it is the trace made without, each value is kept by
    what it is worked out of alone, and left as it is by what it is given
    to, see _worked_entry_of and _signs. The entry of a line is given
    once a making: the walk tells entries apart by what they are, a
    session can write many lines alike, see transcript.py. Not that of a
    short line, which is read anew (see LEAST_KEPT of entries.py). What it
    holds is counted as a Reading counts the entries it holds, see bytes."""

    lines: Worked[bytes, tuple[dict | None, int]] = field(
        default_factory=lambda: Worked(once=True, size=lambda found: found[1])
    )
    signs: Worked[bytes, tuple[Planted, ...]] = field(
        default_factory=lambda: Worked(size=signs_held)
    )

    @property
    def bytes(self) -> int:
        """What it holds, counted as a Reading counts the entries it holds
        (see held_size and signs_held), which is more than Claude Code's
        lines take in memory."""
        return self.lines.bytes + self.signs.bytes

    @contextmanager
    def making(self) -> Iterator[None]:
        """While a trace is made with it, see Worked.making."""
        with self.lines.making(), self.signs.making(), signs_kept(self.signs):
            yield


def walked_lines(
    entries: list[dict], others: list[dict], project_dir: str, options: WalkOptions
) -> list[tuple[Dating, list[Event]]]:
    """The events of each entry of a transcript, with how its line is
    dated, see entry_events."""
    events = entry_events(entries, others, project_dir, options)
    return list(zip(written_order(entries), events, strict=True))


def _transcript_side(
    read: ReadTranscript, project_dir: str, options: WalkOptions
) -> Side:
    """The events of a transcript, see Side. What was put in is walked
    apart from what was copied, as what was taken out is: a result whose
    call is in another part is named after it, after the one taken out
    where a call was put in in its place, as the launcher copied it."""
    gone = read.compared.gone
    copied, put_in = read.apart
    lines = walked_lines(copied, [*put_in, *gone], project_dir, options)
    left = [event for _, events in lines for event in events]
    added = put_in_events(put_in, copied, project_dir, options)
    removed = removed_events(gone, read.entries, project_dir, options)
    if not read.entries:
        return Side(lines, added, removed, removed, [])
    return Side(lines, added, removed, left + added, removed)


def _steps_told(
    read: Sequence[ReadTranscript], unread: Unread, left: int
) -> set[str] | None:
    """The ids of the steps of the model that the transcripts of a
    session and of its subagents tell of, with what was taken out of
    them: what a request to the model is looked for among, see
    place_calls. None when they were not all read, those past the first
    so many (unread) or left for the budget of the trace among them: a
    step that is not among them may then be in what was not, as the
    reading says, not as an entry does, which is the session's to
    write."""
    if unread or left or not all(of_one.whole for of_one in read):
        return None
    steps: set[str] = set()
    for of_one in read:
        for entry in (*of_one.entries, *of_one.compared.gone):
            step = step_of(entry)
            if step:
                steps.add(step)
    return steps


def traced_secrets(host: Host, mounted: Sequence[str] = ()) -> Secrets:
    """The files of secrets a call of a session that is traced or
    followed is flagged on (see secrets_of): the logins and keys under
    its home, the container's and the host's, and the files of a name
    hidden from it in the project and in the directories mounted next to
    it, each as the host and the session name it (see session_secrets),
    by the names the settings hide now. Made once for a trace, and for what is
    followed, of the settings as they are: settings that cannot be read
    hide no more than the defaults, and the trace is not stopped for
    them."""
    try:
        settings = load_settings(os.environ, os.path.join(host.user_conf, "config"))
    except Fatal:
        settings = Settings()
    return session_secrets(settings, host, [host.project_dir, *mounted])


def _mounted(noted: Sequence[Event]) -> list[str]:
    """The directories mounted next to the project of the sessions whose
    start the launcher noted, each by its path, see Start."""
    return [
        mounted.removesuffix(READ_ONLY_NOTED)
        for event in noted
        if event.kind is Kind.STARTED
        for mounted in Start.from_note(event.fields).dirs
    ]


def _when_ran(host: Host, read: Sequence[ReadTranscript]) -> tuple[float, float] | None:
    """When a session ran, as what the launcher recorded is looked
    through for: from the earliest to the latest of when the launcher
    copied the transcripts read (see copied_between), by its own clock,
    which the session cannot move. The times their entries give are the
    session's to write, a line dated decades back would have the trace
    look through every session of the project: they are taken only
    where the launcher copied none, of a session run outside the
    sandbox, those in the order of the lines of each, see entry_times.
    None when neither says."""
    copied = [
        when for of_one in read for when in copied_between(host, of_one.path) or ()
    ]
    if copied:
        return min(copied), max(copied)
    times = [when.timestamp() for of_one in read for when in entry_times(of_one.known)]
    return (min(times), max(times)) if times else None


def _recorded(
    host: Host,
    first: float,
    last: float,
    budget: Budget,
    ongoing: frozenset[str] = frozenset(),
) -> Recorded:
    """What the launcher kept of the sessions that ran in a
    conversation's span, see Recorded.between, with the readings of their
    health held to the span, HEALTH_MARGIN each side, see health_within
    of recorded.py. The network, the processes and the doors are of all
    of each session's stay (see Recorded.stay), and the readings of a
    session that went on for hours past a conversation of minutes made
    most of its trace. Up to now while a session that ran in the span
    still runs (see Recorded.settled), as the dashboard says the
    conversation is live (see _trace_of of api.py): it may be the one the
    session writes, which can go a while without an entry. So is one the
    session left for another, until the session is over. Their captures
    are read within the trace's budget, after its transcripts, of which
    they have the share kept for them and what the transcripts left, see
    CAPTURES_SHARE and Recorded.traced. ongoing: the containers known to
    run, see Recorded.stay."""
    recorded = Recorded.between(host, first, last, ongoing)
    until = last + HEALTH_MARGIN if recorded.settled else math.inf
    health = (first - HEALTH_MARGIN, until)
    return dataclasses.replace(recorded, health=health, budget=budget)


def session_events(
    path: Path,
    host: Host,
    verbose: bool,
    budget: Budget,
    chosen: Filter = EVERYTHING,
    lines: bool = True,
) -> tuple[list[str], list[Event]]:
    """The header lines of a session and its events, see traced_session."""
    traced = traced_session(path, host, verbose, budget, chosen, lines)
    return traced.header, traced.events


def traced_session(
    path: Path,
    host: Host,
    verbose: bool,
    budget: Budget,
    chosen: Filter = EVERYTHING,
    lines: bool = True,
    remembered: Remembered | None = None,
    ongoing: frozenset[str] = frozenset(),
) -> SessionTrace:
    """The trace of a session: the header lines and the events, those of
    the transcript and of the network record together, in the order they
    happened. The header is of the whole session, the events are the
    chosen ones. Without lines, the events are for their values alone,
    see WalkOptions. Its transcripts are read, and the sides of their
    Edits compared, within the budget (see trace_budget) but the share
    kept for its captures (see transcripts_budget), and the header says
    what that left out: the session's own first, then those of its
    subagents. Its events are put in order within its time (see
    placed_in_order), and the header says what of the network was not
    held against the calls once that was up. Fatal for a budget spent
    before the session's own is read. With remembered, what the last
    trace made with it worked out is not worked out again, and what this
    one works out is kept in it for the next. ongoing: the containers
    known to run, whose sessions' records are taken up to now, see
    Recorded.stay."""
    transcripts = transcripts_budget(budget)
    if remembered is None:
        reading = Reading(transcripts, made=EVENTS_MADE)
        return _traced(path, host, verbose, budget, chosen, lines, reading, ongoing)
    with remembered.making():
        reading = Reading(transcripts, remembered.lines, EVENTS_MADE)
        return _traced(path, host, verbose, budget, chosen, lines, reading, ongoing)


def _traced(
    path: Path,
    host: Host,
    verbose: bool,
    budget: Budget,
    chosen: Filter,
    lines: bool,
    reading: Reading,
    ongoing: frozenset[str] = frozenset(),
) -> SessionTrace:
    """The trace of a session as traced_session makes it, its
    transcripts read by reading, within the part of the budget it was
    given (see transcripts_budget), its captures within the whole."""
    transcripts = reading.budget
    own, subagents = transcripts_read(host, path, reading)
    if own is None:
        said = transcripts.said()
        raise Fatal(f"the transcript of {short_id(path)} was not read: {said}")
    project_dir = project_root(path, host)
    theirs = [entry for of_one in subagents for entry in of_one.known]
    net_lines: list[str] = []
    net_events: list[Event] = []
    # What the launchers noted of the sessions: how the sandbox of each
    # was started, the uses of the doors, and what a chat found changed
    # in what Claude Code says
    noted_rows: list[tuple[str, str]] = []
    noted: list[Event] = []
    span = _when_ran(host, [own, *subagents])
    # What the records of Lines let go of, before any of them is read
    let_go = lines_let_go(host) if span else ()
    recorded = _recorded(host, *span, budget, ongoing) if span else None
    looked: RecordsLooked | None = None
    if recorded is not None:
        looked = records_looked(host, recorded, let_go)
        # Over all of the sessions' stay, as the network is, see stay.
        # Ahead of the walk, which flags calls on files of secrets in
        # the directories they were started with.
        noted_rows, noted = noted_events(
            host,
            *recorded.stay,
            noted_over=recorded.lines_span,
            several=recorded.several,
        )
    secrets = traced_secrets(host, _mounted(noted))
    walked = WalkOptions(verbose, lines=lines, secrets=secrets, budget=transcripts)
    # Spent from here to the end of the walk, the budget was spent by
    # comparing the sides of Edits, or while they were compared
    spent = transcripts.spent
    sides = [_transcript_side(read, project_dir, walked) for read in (own, *subagents)]
    # Before they are placed: a connection names the call it was made
    # during by its number
    numbered(
        sides[0].events,
        [
            Subagent(subagent_id(read.path), side.events)
            for read, side in zip(subagents, sides[1:], strict=True)
        ],
    )
    compared_short = lines and spent is None and transcripts.spent is not None
    told = [event for side in sides for event in side.events]
    # Counted from the events: what was read and called is looked
    # through once
    about = [event for side in sides for event in side.known]
    flagged = flagging(about)
    taken = [event for side in sides for event in side.taken]
    # Each transcript in the order of its lines, which says what of them
    # is dated back or ahead, for the header
    placing = Placing()
    for side in sides:
        placing.written(side.lines)
        placing.happened([*side.put_in, *side.removed])
    unread = subagents_unread(path)
    # Worked out once, for the header and for what is made of the trace
    entries = own.known + theirs
    figures = session_figures(entries, project_dir)
    named = title(own.known)
    if recorded is not None:
        net_lines, net_events = network(recorded, verbose)
        # The commands the record of the processes has nothing of
        net_lines += unseen_summary(mark_unseen(told, recorded.watched))
        # Each request to the model next to the steps the transcripts have,
        # and where the capture of its session saw it go
        told_steps = _steps_told([own, *subagents], unread, reading.left)
        place_calls(noted, path.stem, told_steps)
        wire_rows, wire_events = on_the_wire(noted, recorded)
        noted_rows += wire_rows
        net_events += wire_events
    else:
        # The records are looked through for when the session ran: none
        # was, and a header without a word of them would read as if the
        # session had done nothing there
        net_lines = [labelled("network", NO_TIME)]
    placing.happened([*net_events, *noted])
    events, not_during = placed_in_order(placing, budget, chosen)
    header = [
        *_session_header(own, subagents, named, unread, taken),
        *_dated_header(placing),
        *_budget_header(reading, compared_short),
        *not_during,
        *summary(entries, project_dir, flagged.planted, flagged.calls, figures),
        *(
            labelled("sandbox", start_summary(event))
            for event in noted
            if event.kind is Kind.STARTED
        ),
        *net_lines,
        *(labelled(about, said) for about, said in noted_rows),
        *chosen.header(),
    ]
    settled = recorded is None or recorded.settled
    return SessionTrace(
        header,
        events,
        figures,
        named,
        flagged.planted,
        flagged.calls,
        settled,
        span,
        flagged.flags(events),
        looked,
    )
