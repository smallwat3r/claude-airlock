"""The view of the trace of a conversation as the dashboard reads it: what
traces.py and commands.py make of the events of a trace, in a SQLite
database that a page asks a part of at a time.

  about     what is said of the trace whole: its header, title and
            figures, what its events come to (see Tally), a section made
            by a collector of its own of each of its subagents, turns,
            timeline, files changed, what it was told and what went wrong
            (see Section), the tree of its programs (see Commands.tree),
            what each tool took (see timeline.py), what its commands do,
            the sessions of its time those leave out, or cannot tell
            from its own (see _others_said), when it was made, and what
            whoever saves it notes of it (see TraceView.save)
  events    each event, in the order they happened: what a list gives
            of it (see Shown.listed), the lines kept of it, its values as
            --trace --json writes them (none past MOST_KEPT_BYTES), and
            what a choice tells it by (see Choice): what ties it to
            others among it (see ties.py), and what it is flagged for as
            the header counts what was flagged (see SessionTrace.flags)
  commands  each command it ran (see commands.py): what a list gives of
            it, and what a query tells it by and puts it in order by, the
            places of the programs that started it among it (see
            Commands.lines)
  reviewed  each file it changed (see changes.py): the calls that changed
            it, and what each changed, which a page is given as one diff
            (see composed.py)

A view is made in memory (see made_view), where the dashboard keeps the
latest it made, and saved whole to a file, where the launcher keeps one
for the dashboard to read rather than make (see stored.py). A file is
never written to again once it has its name, it is replaced whole: it is
read as one that does not change. What its about says is read from the
database as a page asks for it too, but for the few values every route
asks of it (see HELD_ABOUT).

Every text of a session is the session's to write, a lone surrogate
among it: what a choice or a query looks through is held as UTF-8 that
keeps those (see _held), and compared as bytes, which order and find as
the texts do. What a page is given is JSON, escaped to ASCII."""

from __future__ import annotations

import enum
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import zlib
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import closing, nullcontext, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from ...budget import Budget, Spent
from ...errors import Fatal
from ...events import Event, Wrong
from ...recording.started import NotedStay
from ...report.layout import event_json
from ...report.records.looked import RecordsLooked
from ...report.records.owners import Sessions, sessions_of
from ...report.records.predicates import proxied_containers
from ...report.session_trace import (
    TRACE_STEPS,
    Remembered,
    SessionTrace,
    traced_session,
)
from ...report.transcripts.summary import Flag
from ...report.unicode_known import known_lower
from ...report.worked import Worked
from ...settings import Host
from .composed import How, Step, composed
from .lists import counted_of, cut
from .sections.agents import Agents
from .sections.changes import Changes
from .sections.commands import (
    Command,
    CommandIs,
    CommandQuery,
    Commands,
    CommandSort,
    GitKind,
    made_commands,
)
from .sections.timeline import Timeline
from .sections.told import Told
from .sections.troubles import Troubles
from .sections.turns import Turns
from .ties import Tied, tied
from .traces import Choice, Shown, Tally, figures_said, flagged_said, shown_of

# What the transcripts of one conversation, then its captures, may take
# as they are read for its trace, where --trace has TRACE_BYTES of
# session_trace.py: the dashboard runs in a container of 2048 MB (see
# DASHBOARD_MEMORY of sidecar.py), which this is held to with all else
# it holds (see MEMORY of data/memory.py, with what a reading at this
# takes). Counted as a Reading counts what is read and held, with the
# events made of it (see EVENT_HELD of session_trace.py), and a capture
# CAPTURE_HELD of recorded.py for each of its packets. Past it the header
# of a trace says what was not read, as --trace does. The seconds are for
# what no count foresees, several times what a reading at its count
# takes.
TRACE_BYTES = 768 << 20
TRACE_SECONDS = 60.0
# What SQLite keeps in memory of the file of a view the launcher kept, in
# KiB: such a view is read a page at a time, and up to MOST_TRACES_KEPT
# of them are open at once (see STORED_HELD of conversations.py). Of a
# view of 250,000 events, 64 opened and searched whole held 0.84 MB each
# at this, 2.34 MB at SQLite's 2000, and its pages, searches and events
# were read as fast
STORED_CACHE_KIB = 512
# Where SQLite keeps what it puts aside as it works, a sort past its
# cache among it: in memory, as the dashboard's /tmp is a tmpfs of 16 MB
# for the docker CLI (see SCRATCH of sidecar.py), whose files take from
# the container's memory all the same
PUT_ASIDE_IN_MEMORY = "PRAGMA temp_store = MEMORY"
# The most bytes of the events of one trace kept whole, as JSON: past it,
# those after are kept without their one page, see TraceView.event
MOST_KEPT_BYTES = 96 << 20
# Of how many turns the review of a view is kept, see TraceView.review
MOST_REVIEWS = 64
# How many rows are written at once as a view is made, what is held of
# them meanwhile
ROWS_AT_ONCE = 1000
# How hard the lines kept and the values of an event are deflated: a view
# is made while a page waits, and this takes a quarter of the time of the
# default for a fifth more of what it holds
DEFLATED = 1
# The fewest bytes of a text whose row is kept deflated from one making to
# the next, see _deflated. Measured as LEAST_KEPT of entries.py is: a
# shorter one is deflated again in 3 to 7 microseconds, 8 ms a making for
# the conversation of 72 MB, where keeping those of 200,000 lines of a few
# bytes adds 190 MB to the making. Four times this would deflate again
# 36 ms worth.
LEAST_KEPT = 256
# What tells an event that tells of something wrong from one that does
# not, as a choice asks for it
WRONG_FROM = int(Wrong.NO)
# Of the events around one, near:N, how many on each side of it: what led
# to it and what came of it, a page of them
NEAR_EVENTS = 50
# Of the sessions of its time a view does not know for the conversation's
# own (see _others_said), the most named, those of the most events: a
# conversation carried on for days has every session of its project
# meanwhile in its trace
MOST_OTHERS = 8
# What of the about of a view is held as long as the view is, read once:
# when it was made, how many events and commands it has, and what tells
# whether to give it, a few bytes. The rest is read from its database as
# a page asks for it, its sections of a long conversation are megabytes
# (a thousand turns, a timeline of thousands of calls), and a view the
# launcher kept is counted at what SQLite keeps of its file (see
# STORED_HELD of conversations.py) for as long as it is kept
HELD_ABOUT = ("made", "events", "commands", "settled", "span", "spent", "why")
# What a view being saved is named until it is, see TraceView.save
SAVING_PREFIX = "."
SAVING_SUFFIX = ".making"
# What adds an event, a file changed and a command to a view
EVENT_ADDED = "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
REVIEWED_ADDED = "INSERT INTO reviewed VALUES (?, ?)"
COMMAND_ADDED = "INSERT INTO commands VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"

SCHEMA = """
CREATE TABLE about (name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE events (
    place INTEGER PRIMARY KEY,
    who BLOB NOT NULL,
    what BLOB NOT NULL,
    call INTEGER NOT NULL,
    wrong INTEGER NOT NULL,
    ties TEXT NOT NULL,
    flags TEXT NOT NULL,
    listed TEXT NOT NULL,
    kept BLOB NOT NULL,
    text BLOB NOT NULL,
    whole BLOB
);
CREATE TABLE commands (
    place INTEGER PRIMARY KEY,
    t REAL,
    name BLOB NOT NULL,
    argv BLOB NOT NULL,
    cwd BLOB,
    sent INTEGER,
    ran REAL,
    git INTEGER NOT NULL,
    flags TEXT NOT NULL,
    reached INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    text BLOB NOT NULL,
    tree TEXT NOT NULL,
    said TEXT NOT NULL
);
CREATE TABLE reviewed (place INTEGER PRIMARY KEY, kept BLOB NOT NULL);
"""

# What each kind of command a query can ask for is told by, of those that
# are no kind of flag (see _command_is)
_COMMAND_IS: dict[str, str] = {
    CommandIs.GIT: f"git >= {GitKind.LOCAL.value}",
    CommandIs.REMOTE: f"git = {GitKind.REMOTE.value}",
    CommandIs.FLAGGED: "flags != ''",
    CommandIs.REACHED: "reached = 1",
    CommandIs.FAILED: "failed = 1",
}
# What each order of a list of commands puts them in order by, the first
# of which may be none, put last whichever way: as ordered of queries.py
# does it, those the same in the order they ran
_COMMAND_ORDERS: dict[str, tuple[str, ...]] = {
    CommandSort.WHEN: ("t",),
    CommandSort.COMMAND: ("name", "argv"),
    CommandSort.CWD: ("cwd",),
    CommandSort.SENT: ("sent",),
    CommandSort.RAN: ("ran",),
}


class Section(enum.StrEnum):
    """A section of the about of a view made of the events of its trace by
    a collector of its own (see collectors): its subagents, its turns, its
    timeline, the files it changed, what it was told and what went wrong
    in it. And the tree of its programs, made of its commands (see
    Commands.tree). A page asks for some of them apart from the trace,
    each by its name (see Dashboard.section of api.py)."""

    AGENTS = "agents"
    TURNS = "turns"
    TIMELINE = "timeline"
    CHANGES = "changes"
    TOLD = "told"
    TROUBLES = "troubles"
    PROCESSES = "processes"


class Collector(Protocol):
    """What makes a section of a view: each event of its trace added at its
    place, in the order they happened, then what they come to said."""

    def add(self, place: int, event: Event) -> None: ...

    def said(self) -> Any: ...


def collectors(
    cost: float | None = None,
    timeline: Timeline | None = None,
    changes: Changes | None = None,
) -> dict[Section, Collector]:
    """A collector of each section with nothing added yet: the turns with
    what the session cost, see Turns, and the timeline and the changes
    those given, for what each tool took and what each file is reviewed by
    to be read of them too (see Timeline.timed and Changes.reviewed)."""
    return {
        Section.AGENTS: Agents(),
        Section.TURNS: Turns(cost=cost),
        Section.TIMELINE: Timeline() if timeline is None else timeline,
        Section.CHANGES: Changes() if changes is None else changes,
        Section.TOLD: Told(),
        Section.TROUBLES: Troubles(),
    }


def _held(text: str) -> bytes:
    """A text as a choice or a query compares it: UTF-8, a lone surrogate
    kept as it is."""
    return text.encode("utf-8", "surrogatepass")


def _deflated(text: str, worked: Worked[bytes, bytes] | None = None) -> bytes:
    """A text as a row holds it, deflated: as it was before when it is
    kept in worked, by the digest of what is deflated, unless it is
    shorter than LEAST_KEPT."""
    held = _held(text)
    if worked is None or len(held) < LEAST_KEPT:
        return zlib.compress(held, DEFLATED)
    digest = hashlib.sha256(held).digest()
    return worked.of(digest, lambda: zlib.compress(held, DEFLATED))


def _inflated(blob: bytes) -> str:
    return zlib.decompress(blob).decode("utf-8", "surrogatepass")


def _between_commas(values: Iterable[str]) -> str:
    """Values each between commas, for a query to find one by its name
    with its commas, none of them as nothing."""
    joined = "".join(f",{value}" for value in values)
    return f"{joined}," if joined else ""


def _event_row(
    place: int,
    shown: Shown,
    tied: Tied,
    flags: Iterable[Flag],
    whole: str | None,
    worked: Worked[bytes, bytes] | None,
) -> tuple[object, ...]:
    """An event as its row holds it: what ties it to others and what it
    is flagged for, each between commas, for a choice to find it by one
    (see ties.py and SessionTrace.flags), and as a list gives it, with
    the value a page follows it by, and whether its link ties it to no
    other event, said of those alone."""
    kept = json.dumps([shown.lines, shown.alerts, shown.more])
    listed = {**shown.listed(place), "follow": tied.followed(place)}
    if tied.alone(shown.link):
        listed["alone"] = True
    return (
        place,
        _held(shown.who),
        _held(shown.what),
        int(shown.call),
        shown.wrong,
        _between_commas(tied.ties[place]),
        _between_commas(sorted(flags)),
        json.dumps(listed),
        _deflated(kept, worked),
        _held(shown.text),
        None if whole is None else _deflated(whole, worked),
    )


def _command_row(place: int, command: Command, line: str) -> tuple[object, ...]:
    """A command as its row holds it: its kinds of flag each between
    commas, for a query to find one by its name, its name in the small
    letters of the dashboard's Python (see known_lower), what is none (a
    directory that was not recorded, nothing sent) as none, and the
    places of it and of the programs that started it, see
    Commands.lines."""
    flags = "".join(f",{flagged.flag}" for flagged in command.flags)
    return (
        place,
        command.when,
        _held(known_lower(command.name)),
        # In the order of the arguments, one by one: no argument holds a
        # NUL, which comes before any character
        _held("\0".join(command.argv)),
        _held(command.cwd) if command.cwd else None,
        command.sent or None,
        command.ran,
        command.git_kind.value,
        f"{flags}," if flags else "",
        int(bool(command.reached)),
        int(command.failed),
        _held(command.text),
        line,
        json.dumps(command.said()),
    )


def _marks(count: int) -> str:
    return ", ".join("?" * count)


def _select(what: str, table: str, where: str, tail: str = "") -> str:
    """A query of a view's database, made of fixed fragments alone: every
    value a page asks for is given apart, see _chosen and _queried."""
    return f"SELECT {what} FROM {table} {where} {tail}"  # noqa: S608, see above


def _chosen(
    choice: Choice, turns: Sequence[tuple[int, int]] = ()
) -> tuple[str, list[object]]:
    """What a choice takes of the events, as the clause of a query and
    what it is given: of whom and of what it asks for, of none of whom
    and of what it leaves out, the calls or the rest, those that tell of
    something wrong or the rest, those whose text holds each of its
    texts, those tied to any of its values, those of any of its turns,
    by the places the turns given span (see _turns_spanned), and those
    around any of its places, NEAR_EVENTS on each side: a number of none
    takes nothing."""
    clauses: list[str] = []
    given: list[object] = []
    if choice.turns or choice.turn_ranges:
        spans = _merged(_turns_spanned(choice, turns))
        clauses.append(_within(len(spans)))
        given += [place for span in spans for place in span]
    if choice.near:
        around = _merged(
            (place - NEAR_EVENTS, place + NEAR_EVENTS + 1)
            for place in choice.near
            if place >= 0
        )
        clauses.append(_within(len(around)))
        given += [place for span in around for place in span]
    for column, names, among in (
        ("who", choice.who, "IN"),
        ("what", choice.what, "IN"),
        ("who", choice.not_who, "NOT IN"),
        ("what", choice.not_what, "NOT IN"),
    ):
        if names:
            clauses.append(f"{column} {among} ({_marks(len(names))})")
            given += [_held(name) for name in sorted(names)]
    if choice.call is not None:
        clauses.append("call = ?")
        given.append(int(choice.call))
    if choice.wrong is not None:
        clauses.append(f"(wrong > {WRONG_FROM}) = ?")
        given.append(int(choice.wrong))
    for text in choice.texts:
        clauses.append("instr(text, ?) > 0")
        given.append(_held(text))
    for column, values, among in (
        ("ties", choice.links, ""),
        ("flags", choice.flags, ""),
        ("flags", choice.not_flags, "NOT "),
    ):
        if values:
            clauses.append(f"{among}({_any_of(column, len(values))})")
            given += [f",{value}," for value in sorted(values)]
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), given


def _any_of(column: str, count: int) -> str:
    """The clause of the rows whose column holds any of so many values,
    each given between commas, see _between_commas."""
    return " OR ".join([f"instr({column}, ?) > 0"] * count)


def _turns_spanned(
    choice: Choice, turns: Sequence[tuple[int, int]]
) -> Iterator[tuple[int, int]]:
    """The places the turns a choice gives span, each from the first of
    its first turn up to the end of its last, of the turns there are: a
    turn ends where the next starts, so the turns of a range span one
    run of places, however many of them it holds. A number of none, or a
    range of none of them, spans nothing."""
    ranges = [*((n, n) for n in choice.turns), *choice.turn_ranges]
    for first, last in ranges:
        if 0 < first <= len(turns):
            yield turns[first - 1][0], turns[min(last, len(turns)) - 1][1]


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Spans of places, each its first and the place past its last, as
    few as cover them: those that meet or overlap made one. A query of a
    view's database has an OR of each, and SQLite holds an expression to
    a depth of 1000: no more of them than the values a query gives."""
    merged: list[tuple[int, int]] = []
    for first, end in sorted(spans):
        if merged and first <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((first, end))
    return merged


def _within(spans: int) -> str:
    """The clause of the events within any of so many spans of places,
    each given as its first and the place past its last: of none, no
    event."""
    return f"({' OR '.join(['(place >= ? AND place < ?)'] * spans) or '0'})"


def _command_is(what: str) -> tuple[str, list[object]]:
    """What a command a query asks to be of a kind is told by, see
    CommandIs: of a kind of flag, by its name among its flags."""
    found = _COMMAND_IS.get(what)
    if found is not None:
        return found, []
    return "instr(flags, ?) > 0", [f",{what},"]


def _queried(query: CommandQuery) -> tuple[str, list[object], str]:
    """What a query takes of the commands, as the clause of a query and
    what it is given, and the order it puts them in."""
    clauses: list[str] = []
    given: list[object] = []
    for what in sorted(query.is_):
        clause, values = _command_is(what)
        clauses.append(clause)
        given += values
    for what in sorted(query.not_is):
        clause, values = _command_is(what)
        clauses.append(f"NOT ({clause})")
        given += values
    for programs, among in ((query.programs, "IN"), (query.not_programs, "NOT IN")):
        if programs:
            clauses.append(f"name {among} ({', '.join('?' * len(programs))})")
            given += [_held(known_lower(name)) for name in sorted(programs)]
    for trees, among in ((query.trees, ""), (query.not_trees, "NOT ")):
        if trees:
            places = sorted(trees)
            either = " OR ".join(["instr(tree, ?) > 0"] * len(places))
            clauses.append(f"{among}({either})")
            given += [f",{place}," for place in places]
    for text in query.texts:
        clauses.append("instr(text, ?) > 0")
        given.append(_held(text))
    keys = _COMMAND_ORDERS.get(query.sort, _COMMAND_ORDERS[CommandSort.WHEN])
    way = "DESC" if query.descending else "ASC"
    order = ", ".join(
        [f"{keys[0]} IS NULL", *(f"{key} {way}" for key in keys), "place"]
    )
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, given, order


def _held_about(db: sqlite3.Connection) -> dict[str, Any]:
    """What a view holds of its about, see HELD_ABOUT."""
    rows = db.execute(
        _select("name, value", "about", f"WHERE name IN ({_marks(len(HELD_ABOUT))})"),
        HELD_ABOUT,
    )
    return {name: json.loads(value) for name, value in rows}


def _new_database() -> sqlite3.Connection:
    """A view's database in memory, with nothing in it yet."""
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute(PUT_ASIDE_IN_MEMORY)
    db.executescript(SCHEMA)
    return db


class Became(enum.StrEnum):
    """What became of a file by the changes of a conversation."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    # Made and removed again
    GONE = "gone"


@dataclass(frozen=True)
class ReviewedFile:
    """A file a conversation changed, for its review: its path, whether it
    is outside the project, the calls that changed it, all of them or
    those of one turn, and what those that did not fail changed (see
    Step), each by the place of its call among all of them."""

    place: int
    path: str
    outside: bool
    changes: dict[int, dict]
    more: int
    steps: list[tuple[int, Step]]

    @classmethod
    def read(cls, place: int, kept: bytes, turn: int | None) -> ReviewedFile:
        """What a view keeps of a file, see Changes.reviewed."""
        said = json.loads(_inflated(kept))
        file = said["file"]
        changes = {
            at: change
            for at, change in enumerate(file["changes"])
            if turn is None or change["turn"] == turn
        }
        steps = [(at, Step.read(step)) for at, step in said["steps"] if at in changes]
        return cls(place, file["path"], file["outside"], changes, file["more"], steps)

    @property
    def became(self) -> Became:
        """What became of it, as its first and last changes say."""
        if not self.steps:
            return Became.MODIFIED
        made, gone = self.steps[0][1].makes, self.steps[-1][1].removes
        if made:
            return Became.GONE if gone else Became.ADDED
        return Became.DELETED if gone else Became.MODIFIED

    def _head(self, added: int, removed: int) -> dict:
        return {
            "place": self.place,
            "path": self.path,
            "outside": self.outside,
            "became": self.became.value,
            "added": added,
            "removed": removed,
            "changes": len(self.changes),
            "failed": sum(one["failed"] is True for one in self.changes.values()),
            "last": max(one["t"] for one in self.changes.values()),
            "turns": sorted({one["turn"] for one in self.changes.values()}),
        }

    def listed(self) -> dict:
        """As the list of the files says it."""
        made = composed(self.steps)
        return self._head(made.added, made.removed)

    def said(self) -> dict | None:
        """Whole, with its diff: the calls each hunk is of by their place
        among those said with it. None where no call of the turn asked for
        changed it."""
        if not self.changes:
            return None
        made = composed(self.steps)
        return {
            **self._head(made.added, made.removed),
            "parts": made.parts,
            "calls": {str(at): change for at, change in self.changes.items()},
            # What changed it unseen, and what is not in the diff for its size
            "unseen": sum(step.how is How.UNSEEN for _, step in self.steps),
            "left_out": made.left_out + self.more,
        }


class TraceView:
    """The view of a trace, see the module: the conversation it is of,
    what its about says, its events and its commands, asked of its
    database a part at a time. Asked by one thread at a time, the
    dashboard's routes run on several. Of a trace that could not be made,
    why, and nothing else. Of what its about says, it holds HELD_ABOUT
    alone, given or read as it is made or opened."""

    def __init__(
        self, path: Path, db: sqlite3.Connection, about: Mapping[str, Any], held: int
    ) -> None:
        self.path = path
        self._db = db
        self._about = {name: about[name] for name in HELD_ABOUT if name in about}
        self._lock = threading.Lock()
        # What review said, of the whole and of each turn asked for
        self._reviews: dict[int | None, list[dict]] = {}
        self._reviewing = threading.Lock()
        # What its database holds in memory, none for one read from a file
        self.bytes = held

    def _part(self, name: str) -> Any:
        """What its about says under a name, read from its database, none
        where it says nothing."""
        with self._lock:
            row = self._db.execute(
                "SELECT value FROM about WHERE name = ?", (name,)
            ).fetchone()
        return None if row is None else json.loads(row[0])

    @property
    def made(self) -> float:
        return float(self._about.get("made", 0.0))

    @property
    def why(self) -> str:
        return str(self._about.get("why", ""))

    @property
    def header(self) -> tuple[str, ...]:
        return tuple(self._part("header") or ())

    @property
    def title(self) -> str:
        return str(self._part("title") or "")

    @property
    def figures(self) -> dict[str, Any]:
        return dict(self._part("figures") or {})

    @property
    def count(self) -> int:
        """How many events it has."""
        return int(self._about.get("events", 0))

    @property
    def commands_count(self) -> int:
        """How many commands it ran, those not kept too (see MOST_COMMANDS
        of commands.py)."""
        return int(self._about.get("commands", {}).get("all", 0))

    @property
    def settled(self) -> bool:
        """Whether every session that ran in its time was over as it was
        made, see SessionTrace.settled."""
        return bool(self._about.get("settled", True))

    @property
    def span(self) -> tuple[float, float] | None:
        """The time the records of the sessions were looked through for,
        from when to when, see SessionTrace.span."""
        span = self._about.get("span")
        if not isinstance(span, list) or len(span) != 2:
            return None
        start, end = span
        if not all(type(when) in (int, float) for when in (start, end)):
            return None
        return float(start), float(end)

    @property
    def cut_by_time(self) -> bool:
        """Whether the time of its budget was up as it was made, whatever
        else of it was spent (see made_trace): what a busy machine has to
        do with as much as the conversation."""
        return self._about.get("spent") == Spent.TIME.name

    def noted(self, name: str) -> Any:
        """What whoever saved it noted of it under a name, see save, none
        where nothing was."""
        return self._part(name)

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.path.stem,
            "made": self.made,
            "title": self.title,
            "header": list(self.header),
            "figures": self.figures,
            "flagged": self._part("flagged") or {},
            "events": self.count,
            "tally": self._part("tally") or {},
            "agents": self.section(Section.AGENTS),
            "turns": _turns_counted(self.section(Section.TURNS)),
            "changes": _changes_counted(self.section(Section.CHANGES)),
            "troubles": _troubles_counted(self.section(Section.TROUBLES)),
            "commands": self._about.get("commands", {}),
            "told": self.section(Section.TOLD),
            "timed": self._part("timed") or Timeline().timed(),
            "others": self._part("others") or {},
            "why": self.why,
        }

    def section(self, name: Section) -> Any:
        """A section of it, see Section: of a view that has none, one that
        could not be made, what its collector says of no event, or of the
        tree of the programs, the tree of none."""
        found = self._part(name)
        if found:
            return found
        if name is Section.PROCESSES:
            return Commands().tree()
        return collectors()[name].said()

    def _spans(self, choice: Choice) -> list[tuple[int, int]]:
        """The places each of its turns spans, from its first up to its
        end, the first turn's first: of a choice of some of them alone,
        any other has no use for its turns."""
        if not choice.turns and not choice.turn_ranges:
            return []
        turns = self.section(Section.TURNS)["turns"]
        return [(turn["first"], turn["end"]) for turn in turns]

    def chosen(self, choice: Choice) -> list[int]:
        """The places of the events a choice takes, in the order they
        happened."""
        where, given = _chosen(choice, self._spans(choice))
        with self._lock:
            rows = self._db.execute(
                _select("place", "events", where, "ORDER BY place"), given
            ).fetchall()
        return [place for (place,) in rows]

    def events(
        self, choice: Choice, offset: int, limit: int, latest_first: bool = False
    ) -> tuple[int, list[dict]]:
        """How many events a choice takes, and as a list gives them, limit
        of them from the one at offset, in the order they happened or the
        latest first: past the last, none."""
        where, given = _chosen(choice, self._spans(choice))
        way = "DESC" if latest_first else "ASC"
        with self._lock:
            (total,) = self._db.execute(
                _select("count(*)", "events", where), given
            ).fetchone()
            rows = self._db.execute(
                _select(
                    "listed", "events", where, f"ORDER BY place {way} LIMIT ? OFFSET ?"
                ),
                [*given, limit, min(offset, total)],
            ).fetchall()
        return total, [json.loads(listed) for (listed,) in rows]

    def event(self, place: int) -> dict | None:
        """One event with all that is kept of it: its lines, with how many
        more it has, and its values as --trace --json writes them, none
        where they were past what is kept. None for a place that holds
        none."""
        if not 0 <= place < self.count:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT listed, kept, whole FROM events WHERE place = ?", (place,)
            ).fetchone()
        if row is None:
            return None
        listed, kept, whole = row
        lines, alerts, more = json.loads(_inflated(kept))
        return {
            **json.loads(listed),
            "lines": lines,
            "more_lines": more,
            "alerts": alerts,
            "values": None if whole is None else json.loads(_inflated(whole)),
        }

    def review(self, turn: int | None = None) -> list[dict]:
        """The files it changed, or that a turn of it did, in the order
        they were first changed: what became of each, and the lines all of
        its changes come to, see ReviewedFile. Kept once made: a page asks
        for it again as it comes back to it."""
        with self._reviewing:
            found = self._reviews.get(turn)
            if found is None:
                with self._lock:
                    rows = self._db.execute(
                        "SELECT place, kept FROM reviewed ORDER BY place"
                    ).fetchall()
                files = (ReviewedFile.read(place, kept, turn) for place, kept in rows)
                found = [file.listed() for file in files if file.changes]
                if len(self._reviews) >= MOST_REVIEWS:
                    self._reviews.clear()
                self._reviews[turn] = found
        return found

    def turns_reviewed(self) -> list[dict]:
        """The turns that changed a file, each by its number and prompt."""
        changed = {turn for file in self.review() for turn in file["turns"]}
        turns = self.section(Section.TURNS)["turns"]
        return [
            {"n": turn["n"], "prompt": turn["prompt"]}
            for turn in turns
            if turn["n"] in changed
        ]

    def reviewed(self, place: int, turn: int | None = None) -> dict | None:
        """The diff of a file it changed, by its place among them, see
        ReviewedFile, of all its changes or of those of a turn. None for a
        place that holds none."""
        with self._lock:
            row = self._db.execute(
                "SELECT kept FROM reviewed WHERE place = ?", (place,)
            ).fetchone()
        return None if row is None else ReviewedFile.read(place, row[0], turn).said()

    def commands(
        self, query: CommandQuery, offset: int, limit: int
    ) -> tuple[int, list[dict]]:
        """How many of the commands it kept a query takes, and as a list
        gives them, limit of them from the one at offset, in the order of
        the query: past the last, none. Their places are put in order
        first, then what a list gives of those of the page read: a sort
        holds every row up to the page with what it selects, and a page
        far down a long list would hold what all of them say."""
        where, given, order = _queried(query)
        with self._lock:
            (total,) = self._db.execute(
                _select("count(*)", "commands", where), given
            ).fetchone()
            places = [
                place
                for (place,) in self._db.execute(
                    _select(
                        "place", "commands", where, f"ORDER BY {order} LIMIT ? OFFSET ?"
                    ),
                    [*given, limit, min(offset, total)],
                )
            ]
            among = f"WHERE place IN ({', '.join('?' * len(places))})"
            said = dict(
                self._db.execute(_select("place, said", "commands", among), places)
            )
        return total, [json.loads(said[place]) for place in places]

    def save(self, file: Path, notes: Mapping[str, object]) -> None:
        """Write the view to a file in the place of the one there, with
        notes of whoever saves it in its about (see noted): whole under
        another name in the same directory first, then given its own, so
        that whoever reads one reads all of it."""
        handle, making = tempfile.mkstemp(
            prefix=SAVING_PREFIX, suffix=SAVING_SUFFIX, dir=file.parent
        )
        os.close(handle)
        try:
            with closing(sqlite3.connect(making)) as saved:
                with self._lock:
                    self._db.backup(saved)
                saved.executemany(
                    "INSERT OR REPLACE INTO about VALUES (?, ?)",
                    [(name, json.dumps(value)) for name, value in notes.items()],
                )
                saved.commit()
            os.replace(making, file)
        except BaseException:
            with suppress(OSError):
                os.unlink(making)
            raise

    def close(self) -> None:
        """Let go of its database: of one opened from a file, the file."""
        with self._lock:
            self._db.close()

    @classmethod
    def opened(cls, file: Path, path: Path) -> TraceView | None:
        """The view of the conversation of a transcript saved to a file,
        none where there is none, or what is there cannot be read as one.
        Read as a file that does not change, see the module, and of its
        about what it holds, see HELD_ABOUT."""
        address = f"file:{urllib.parse.quote(os.fspath(file))}?mode=ro&immutable=1"
        try:
            db = sqlite3.connect(address, uri=True, check_same_thread=False)
        except sqlite3.Error:
            return None
        try:
            db.execute(f"PRAGMA cache_size = -{STORED_CACHE_KIB}")
            db.execute(PUT_ASIDE_IN_MEMORY)
            about = _held_about(db)
            float(about["made"])
            int(about["events"])
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            db.close()
            return None
        return cls(path, db, about, held=0)


def _held_bytes(db: sqlite3.Connection) -> int:
    """What a database in memory holds."""
    (pages,) = db.execute("PRAGMA page_count").fetchone()
    (size,) = db.execute("PRAGMA page_size").fetchone()
    return int(pages) * int(size)


def _finished(
    path: Path, db: sqlite3.Connection, about: Mapping[str, Any]
) -> TraceView:
    db.executemany(
        "INSERT INTO about VALUES (?, ?)",
        [(name, json.dumps(value)) for name, value in about.items()],
    )
    db.commit()
    return TraceView(path, db, about, _held_bytes(db))


def made_view(
    path: Path,
    traced: SessionTrace,
    made: float,
    spent: Spent | None = None,
    deflated: Worked[bytes, bytes] | None = None,
    sessions: Sessions | None = None,
) -> TraceView:
    """The view of a trace, its events gone through once (see Tally and
    Section), and why its budget was spent, none where it was not. With
    deflated, the texts of its rows as they were deflated for the last
    view made with it, kept in it for the next. sessions: those that ran
    in its time, and which of them are the conversation's own (see
    sessions_of of owners.py), none for a trace of no session's record.

    A trace holds the record of every session of its project that ran in
    its time. What another session than the conversation's own did (see
    Sessions.another) is listed among its events and its commands, and
    goes to no collector of a section nor into what its record comes to:
    the view says which sessions those were. Where its own are not known
    every session's is counted, and the view says that of them (see
    _others_said)."""
    db = _new_database()
    session = path.stem
    sessions = sessions or Sessions()
    tally = Tally(proxied_containers(traced.events), sessions=sessions)
    timeline = Timeline()
    changes = Changes()
    sections = collectors(traced.figures.cost, timeline, changes)
    ties = tied(traced.events, sessions)
    # How many events of the record each session has
    recorded: Counter[NotedStay] = Counter()
    rows: list[tuple[object, ...]] = []
    kept = 0
    with nullcontext() if deflated is None else deflated.making():
        for place, event in enumerate(traced.events):
            another = sessions.another(event)
            tally.add(event, another)
            if (ran := sessions.of(event)) is not None:
                recorded[ran] += 1
            if not another:
                for collector in sections.values():
                    collector.add(place, event)
            whole = event_json(session, event) if kept < MOST_KEPT_BYTES else None
            kept += len(whole or "")
            flags = traced.flags(place)
            row = _event_row(place, shown_of(event), ties, flags, whole, deflated)
            rows.append(row)
            if len(rows) >= ROWS_AT_ONCE:
                db.executemany(EVENT_ADDED, rows)
                rows.clear()
        db.executemany(
            REVIEWED_ADDED,
            (
                (place, _deflated(json.dumps(kept), deflated))
                for place, kept in changes.reviewed()
            ),
        )
    db.executemany(EVENT_ADDED, rows)
    commands = made_commands(traced.events, ties)
    db.executemany(
        COMMAND_ADDED,
        (
            _command_row(place, one, line)
            for place, (one, line) in enumerate(
                zip(commands.kept, commands.lines(), strict=True)
            )
        ),
    )
    about = {
        "made": made,
        "header": list(traced.header),
        "title": traced.title,
        "figures": figures_said(traced.figures),
        "flagged": flagged_said(traced),
        "events": len(traced.events),
        "tally": tally.said(),
        **{name.value: collector.said() for name, collector in sections.items()},
        "timed": timeline.timed(),
        "commands": commands.said(),
        Section.PROCESSES.value: commands.tree(),
        "others": _others_said(recorded, sessions.own),
        "settled": traced.settled,
        "span": None if traced.span is None else list(traced.span),
        "spent": None if spent is None else spent.name,
        "why": "",
    }
    return _finished(path, db, about)


def _others_said(
    recorded: Counter[NotedStay], own: frozenset[NotedStay] | None
) -> dict:
    """The sessions of a trace's time that are not known for the
    conversation's own, of how many events of the record each has: their
    containers, those of the MOST_OTHERS of the most events, with how
    many sessions there are and how many events of them all. With its
    own known, the others, whose record a view leaves out of what it
    says of its own, and of them those that ran in a container one of
    its own ran in too, the sessions of a project one after another:
    the name of a container does not tell those from its own, when they
    ran does. Where its own are not known and the record is of several
    sessions, all of those: any may be its own, and a view counts what
    every one did."""
    if own is None:
        others = recorded if len(recorded) > 1 else Counter()
    else:
        others = Counter(
            {one: count for one, count in recorded.items() if one not in own}
        )
    most = [one for one, _ in others.most_common(MOST_OTHERS)]
    taken = {stay.container for stay in own or ()}
    return {
        "own_known": own is not None,
        "sessions": list(dict.fromkeys(cut(one.container) for one in most)),
        "alike": [
            {"name": cut(one.container), "from": one.start, "to": one.over}
            for one in most
            if one.container in taken and one.over is not None
        ],
        "counted": counted_of(others),
    }


def _changes_counted(changes: Mapping[str, Any]) -> dict[str, Any]:
    """What a trace's summary says of the files it changed, which a page
    asks for apart: how many, and the calls and lines of all of them."""
    return {
        "files": len(changes.get("files", [])),
        **{
            key: changes.get(key, 0)
            for key in ("unlisted", "changes", "added", "removed")
        },
    }


def _troubles_counted(troubles: Mapping[str, Any]) -> dict[str, Any]:
    """What a trace's summary says of what went wrong in it, which a page
    asks for apart: how many events, those of the troubles not said among
    them."""
    said = sum(one["count"] for one in troubles.get("troubles", []))
    return {"events": said + int(troubles.get("more", 0))}


def _turns_counted(turns: Mapping[str, Any]) -> dict[str, Any]:
    """What a trace's summary says of its turns, which a page asks for
    apart: how many, the longest, and where all their time went."""
    listed = turns.get("turns", [])
    return {
        "all": len(listed) + int(turns.get("more", 0)),
        "longest": max((turn["took"] for turn in listed), default=0.0),
        "interrupted": sum(bool(turn["interrupted"]) for turn in listed),
        **{key: turns.get(key, 0.0) for key in ("took", "tools", "model", "waited")},
    }


def unmade_view(path: Path, made: float, why: str, spent: Spent | None) -> TraceView:
    """The view of a trace that could not be made: why, and nothing else."""
    about = {
        "made": made,
        "events": 0,
        "spent": None if spent is None else spent.name,
        "why": why,
    }
    return _finished(path, _new_database(), about)


def trace_budget(seconds: float | None = None) -> Budget:
    """What the trace of one conversation may take here, see TRACE_BYTES,
    within so many seconds, TRACE_SECONDS unless told."""
    within = TRACE_SECONDS if seconds is None else seconds
    return Budget(within, most_bytes=TRACE_BYTES, most_steps=TRACE_STEPS)


@dataclass
class Remade:
    """What the makings of the view of one conversation work out, kept
    from one to the next: what its trace works out (see Remembered), and
    the texts its rows hold, deflated. A view made with it is the view
    made without, see Worked."""

    trace: Remembered = field(default_factory=Remembered)
    deflated: Worked[bytes, bytes] = field(default_factory=lambda: Worked(size=len))

    @property
    def bytes(self) -> int:
        """What it holds, see Remembered.bytes."""
        return self.trace.bytes + self.deflated.bytes


class MadeTrace(NamedTuple):
    """A view with what the trace it was made of looked at of the
    launcher's records (see SessionTrace.looked): none of one that could
    not be traced."""

    view: TraceView
    looked: RecordsLooked | None = None


def made_trace(
    host: Host,
    path: Path,
    seconds: float | None = None,
    remade: Remade | None = None,
    ongoing: frozenset[str] = frozenset(),
) -> MadeTrace:
    """The view of the trace of a conversation, read within trace_budget,
    with what it looked at of the launcher's records (see MadeTrace): of
    one that could not be traced, the view that says why. What its making
    read is let go of once it is made, the view keeps nothing of it, but
    what remade keeps of it for the next making. ongoing: the containers
    known to run, see traced_session."""
    now = time.time()
    budget = trace_budget(seconds)
    remembered = None if remade is None else remade.trace
    try:
        traced = traced_session(
            path, host, True, budget, remembered=remembered, ongoing=ongoing
        )
    except Fatal as problem:
        return MadeTrace(unmade_view(path, now, str(problem), _spent(budget)))
    deflated = None if remade is None else remade.deflated
    sessions = sessions_of(host, path, traced.span)
    view = made_view(path, traced, now, _spent(budget), deflated, sessions)
    return MadeTrace(view, traced.looked)


def _spent(budget: Budget) -> Spent | None:
    """Why the budget of a trace is spent once the trace is made, as its
    view notes it: what its time alone says first (see Budget.by_time),
    then what else spent it. The events of a trace are put in order
    within its time alone (see placed_in_order of session_trace.py), so
    the clock cuts one whose captures spent its bytes too, and the view
    is to say so: none the clock cut is kept, see TraceView.cut_by_time.
    Its time says a stop before the clock, and a view stopped would be
    kept: nothing stops this budget, the dashboard has no Ctrl-C."""
    return budget.by_time().spent or budget.spent
