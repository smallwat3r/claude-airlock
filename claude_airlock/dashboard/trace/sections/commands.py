"""The commands a session ran, as the dashboard lists them: each program
started in it, with the directory it started in, the program that started
it, where it and the programs it started connected, and of git and gh what
the command does (see git_ops.py). Made once from the events of a trace,
with the trace's view (see made_commands).

Every name of a command is the session's to choose: a page is given
each as a line of the trace shows it, cleaned and on one line (see flat
of events.py), and a search looks through them so. What a command does
of git is read from the command line as it was given.

A process told of with the program and the command line of the process
that made it is that process still, made and not yet another program (a
fork, a subshell): it is not listed, and what it does is put with the one
it was made by. A connection is put with the command of the process that
held it, as the record names that, and with the git or gh command that
process comes from where one does: what a git push opens, the ssh it
starts or the helper of HTTPS opens. Which events are of a connection is
the trace's to say (see told_of of reached.py). In a filtered session a
command connects to the egress proxy, and is said to: the proxy's log
does not tell which process asked it for what.

What a list of them takes of a query is a CommandQuery, which a view of
a trace answers (see views.py)."""

from __future__ import annotations

import dataclasses
import enum
import math
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from ....events import Event, Kind, Who, flat
from ....report.records.net_events import exit_said
from ....report.records.reached import Place
from ....report.unicode_known import known_lower
from ..destinations import Destination, add_told
from ..ties import Tied, tied
from .git_ops import Flag, Flagged, GitOp, git_op, program_name

# The most commands of a trace kept, the first ones: a build starts tens
# of thousands of programs, a page lists them a page at a time
MOST_COMMANDS = 20_000
# How far up the programs that started a process a git or gh command is
# looked for, for its connections to be put with it too
MOST_UP = 8
# Of each command, the most places it connected to that it lists, those
# that most need a look first, see Destination.rank
MOST_PLACES = 20


class GitKind(enum.IntEnum):
    """What a command is of git and gh: none of either, one that works
    where it is, one that reaches a remote. In this order, which a view
    asks for those of git or gh by (see views.py)."""

    NONE = 0
    LOCAL = 1
    REMOTE = 2


@dataclass(frozen=True)
class Command:
    """A program started in a session: the place of its event in the
    trace, when, its process and the one that made it, its program and
    command line, the directory it started in, empty where that was not
    recorded, what it does of git or gh, the name of the program that
    started it, empty where not known, where it and what it started
    connected, the call of a tool it ran under, as its result tells how
    it ended, none for one that ran under none (see ties.py), and when its
    process was gone and how it ended, where the record says."""

    place: int
    when: float
    pid: int
    ppid: int
    program: str
    argv: tuple[str, ...]
    cwd: str
    git: GitOp | None
    parent: str = ""
    reached: tuple[Destination, ...] = ()
    under: dict | None = None
    # When its process was gone, none where it ran on to the end of the
    # record, and how it ended, where the runtime told it, see exit_of of
    # processes.py
    ended: float | None = None
    code: int | None = None
    signal: int | None = None

    @property
    def ran(self) -> float | None:
        """How long it ran, none where its end is not known."""
        return None if self.ended is None else max(0.0, self.ended - self.when)

    @property
    def name(self) -> str:
        return program_name(self.program, self.argv)

    @property
    def failed(self) -> bool:
        """Whether it went wrong: its process ended with a code other than
        0 or by a signal, where the runtime told how it ended, and the
        call it ran under failed where it did not."""
        if self.code is not None or self.signal is not None:
            return self.code != 0 or self.signal is not None
        return self.under is not None and self.under.get("failed") is True

    @property
    def remote(self) -> bool:
        """Whether it is of git or gh and reaches a remote."""
        return self.git is not None and self.git.reaches

    @property
    def git_kind(self) -> GitKind:
        if self.git is None:
            return GitKind.NONE
        return GitKind.REMOTE if self.remote else GitKind.LOCAL

    @property
    def flags(self) -> tuple[Flagged, ...]:
        return self.git.flags if self.git is not None else ()

    @property
    def sent(self) -> int:
        """What it and what it started sent, to every place they reached."""
        return sum(place.bytes_out for place in self.reached)

    @property
    def received(self) -> int:
        return sum(place.bytes_in for place in self.reached)

    @cached_property
    def text(self) -> str:
        """What a search looks in: its command line, its directory and why
        the call it ran under was made, as a page is given them, in small
        letters as every Python the views are made by has them (see
        known_lower)."""
        why = self.under.get("why", "") if self.under is not None else ""
        return known_lower(" ".join(map(flat, (*self.argv, self.cwd, why))))

    def said(self) -> dict:
        ranked = sorted(self.reached, key=Destination.rank, reverse=True)
        return {
            "i": self.place,
            "t": self.when,
            "pid": self.pid,
            "ppid": self.ppid,
            "exe": flat(self.program),
            "argv": [flat(arg) for arg in self.argv],
            "cwd": flat(self.cwd),
            "parent": flat(self.parent),
            "git": self.git.said() if self.git is not None else None,
            "bytes_out": self.sent,
            "bytes_in": self.received,
            "reached": [place.said() for place in ranked[:MOST_PLACES]],
            "more_reached": max(0, len(ranked) - MOST_PLACES),
            "call": self.under,
            "ran": self.ran,
            "code": self.code,
            "exit": exit_said(self.code, self.signal),
        }


def _started(place: int, event: Event) -> Command:
    """A command as the event of its start tells it, with no parent nor
    place reached yet."""
    values = event.fields
    given = values.get("argv")
    program = str(values.get("exe") or "")
    argv = tuple(str(arg) for arg in given) if isinstance(given, list) else ()
    cwd = str(values.get("cwd") or "")
    return Command(
        place,
        event.when,
        _int(values.get("pid")),
        _int(values.get("ppid")),
        program,
        argv,
        cwd,
        git_op(program, argv, cwd),
        ended=_time(values.get("ended")),
        code=_known(values.get("code")),
        signal=_known(values.get("signal")),
    )


def _time(value: object) -> float | None:
    """A time, none of what is no finite number, or is a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _known(value: object) -> int | None:
    """A code or a signal, none of what is no whole number."""
    return value if type(value) is int else None


@dataclass(frozen=True)
class Commands:
    """The commands of a trace, as many as were kept (see MOST_COMMANDS),
    and how many there were in all."""

    kept: tuple[Command, ...] = ()
    total: int = 0

    def said(self) -> dict:
        """What the trace says of its commands, for the card of their tab."""
        return {
            "all": self.total,
            "kept": len(self.kept),
            "git": sum(command.git is not None for command in self.kept),
            "remote": sum(command.remote for command in self.kept),
            "flagged": sum(bool(command.flags) for command in self.kept),
            "failed": sum(command.failed for command in self.kept),
        }


class CommandIs(enum.StrEnum):
    """What a command can be asked to be, by is: of git or gh, of those
    one that reaches a remote, flagged at all or for one kind of reason
    (see Flag), connected somewhere, it or what it started, gone wrong
    (see Command.failed)."""

    GIT = "git"
    REMOTE = "remote"
    FLAGGED = "flagged"
    OUT = Flag.OUT
    REWRITE = Flag.REWRITE
    TRUST = Flag.TRUST
    REACHED = "reached"
    FAILED = "failed"


class CommandSort(enum.StrEnum):
    """What a list of commands can be put in order by: when each ran, its
    name and then its arguments, the directory it started in, what it and
    what it started sent, and how long it ran."""

    WHEN = "when"
    COMMAND = "command"
    CWD = "cwd"
    SENT = "sent"
    RAN = "ran"


@dataclass(frozen=True)
class CommandQuery:
    """What a list of the commands of a conversation takes: those that
    are each of is (see CommandIs), those not of each, those of any of
    the programs and of none of not_programs, by their name for short (see
    program_name), and with every text in their command line, their
    directory or their why (see Command.text).
    In the order of sort, see CommandSort, the order they ran in by
    default. Those the order does not tell apart in the order they ran,
    and those without what it is by last, whichever way, as ordered of
    queries.py puts them."""

    is_: frozenset[str] = frozenset()
    not_is: frozenset[str] = frozenset()
    programs: frozenset[str] = frozenset()
    not_programs: frozenset[str] = frozenset()
    texts: tuple[str, ...] = ()
    sort: str = CommandSort.WHEN
    descending: bool = False


@dataclass
class _Made:
    """A command as it is being made, see _Making: the command of the
    process that started it, by its place among those made, none where it
    is not known, and where it connected so far."""

    command: Command
    parent: int | None
    reached: dict[Place, Destination] = field(default_factory=dict)


@dataclass
class _Making:
    """The commands of a trace as its events are gone through, in the
    order they happened: the commands made, and the command each process
    is at that moment, by its place among them."""

    tied: Tied = field(default_factory=Tied)
    made: list[_Made] = field(default_factory=list)
    of_pid: dict[int, int] = field(default_factory=dict)
    total: int = 0

    def started(self, place: int, event: Event) -> None:
        command = _started(place, event)
        parent = self.of_pid.get(command.ppid)
        if parent is not None:
            was = self.made[parent].command
            if (was.program, was.argv) == (command.program, command.argv):
                # Made, not yet another program
                self.of_pid[command.pid] = parent
                return
        self.total += 1
        if len(self.made) >= MOST_COMMANDS:
            self.of_pid.pop(command.pid, None)
            return
        self.of_pid[command.pid] = len(self.made)
        self.made.append(_Made(command, parent))

    def connected(self, event: Event) -> None:
        """Put a connection with the command of the process that held it,
        and with the git or gh command that one comes from."""
        process = event.fields.get("process")
        if not isinstance(process, dict):
            return
        at = self.of_pid.get(_int(process.get("pid")))
        if at is None:
            return
        for one in self._with(at):
            add_told(one.reached, event, timed=False)

    def _with(self, at: int) -> Iterator[_Made]:
        """The command at a place, and the nearest git or gh command among
        the ones that started it, where there is one."""
        made = self.made[at]
        yield made
        if made.command.git is not None:
            return
        up = made.parent
        for _ in range(MOST_UP):
            if up is None:
                return
            if self.made[up].command.git is not None:
                yield self.made[up]
                return
            up = self.made[up].parent

    def _under(self, made: _Made, programs: Counter[str]) -> dict | None:
        """The call a command ran under, the one started last of those it
        ran under, with how many of the commands kept ran under it too."""
        under = self.tied.under.get(made.command.place, ())
        if not under:
            return None
        return {**self.tied.calls[under[0]].said(), "programs": programs[under[0]]}

    def commands(self) -> Commands:
        programs = Counter(
            under[0]
            for made in self.made
            if (under := self.tied.under.get(made.command.place))
        )
        kept = tuple(
            dataclasses.replace(
                made.command,
                parent=(
                    "" if made.parent is None else self.made[made.parent].command.name
                ),
                reached=tuple(made.reached.values()),
                under=self._under(made, programs),
            )
            for made in self.made
        )
        return Commands(kept, self.total)


def made_commands(events: Sequence[Event], ties: Tied | None = None) -> Commands:
    """The commands of the events of a trace, in the order they happened,
    each with where it connected and the call it ran under, by what ties
    the events (see ties.py), worked out here where it is not given."""
    making = _Making(tied(events) if ties is None else ties)
    for place, event in enumerate(events):
        if event.who is not Who.SANDBOX:
            continue
        if event.kind is Kind.EXEC:
            making.started(place, event)
        elif event.kind is Kind.NET:
            making.connected(event)
    return making.commands()


def _int(value: object) -> int:
    return value if type(value) is int else -1
