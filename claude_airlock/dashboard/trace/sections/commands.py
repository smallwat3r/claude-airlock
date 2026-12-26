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
a trace answers (see views.py). The tree of the programs, each under the
one that started it, is what a page draws of all of them at once (see
Commands.tree), with when each opened its connections.

A trace holds what every session of its project did in its time, and
each numbers its processes from 1: a process is told by the session it
ran in and its pid (see ties.py). A command of a session that is not
the conversation's own is said with its container, as the lines of a
trace are, and of every container where which is its own is not known
and the trace holds several."""

from __future__ import annotations

import dataclasses
import enum
import math
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from ....events import Event, Kind, Who, Wrong, flat
from ....report.brief import shortened
from ....report.records.net_events import exit_said
from ....report.records.owners import container_of
from ....report.records.predicates import opens_connection
from ....report.records.reached import Place, Tells, told_of
from ....report.unicode_known import known_lower
from ..destinations import Destination, add_told
from ..ties import Process, Tied, tied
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


@dataclass(frozen=True)
class TreeBounds:
    """What the tree of the programs holds at the most (see
    Commands.tree): the first programs, the letters of a command line and
    of why a call was made, and the connections marked on a program, the
    first ones, the others counted. And how many programs up the line of
    those that started a command is noted (see Commands.lines): one
    deeper is found under the nearest of them alone."""

    programs: int = 4000
    line: int = 160
    why: int = 160
    opened: int = 16
    depth: int = 32


TREE = TreeBounds()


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
    process was gone and how it ended, where the record says. And the
    place among the commands kept of the one that started it, none for
    one started by none of them, and when it opened each connection of
    its own, the first ones, and whether that went wrong, with how many
    it opened in all. And the container it ran in where it is said with
    it (see the module), empty where it is not."""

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
    up: int | None = None
    opened: tuple[tuple[float, bool], ...] = ()
    opens: int = 0
    container: str = ""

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
            "container": flat(self.container),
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
    how many there were in all, and when the trace's last event was, none
    of one without events: what a process not known to have ended ran to,
    as far as the trace tells."""

    kept: tuple[Command, ...] = ()
    total: int = 0
    end: float | None = None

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

    def tree(self) -> dict:
        """The programs as a page draws them all at once, each under the
        one that started it, the first TREE.programs of those kept: each
        by the place of its event, the place in the list of the one that
        started it (none of one that none of them started, which comes
        before it), when it started, how long it ran (none where its end
        is not known: of a session that runs, it runs still), its name and
        command line, how it ended, whether it went wrong, the call it ran
        under by what follows it, when it opened its connections, and the
        container it ran in where it is said with it (see the module).
        Each call once, by what follows it, with its tool, why it was made
        and how it ended, as the list says it (see Command.said)."""
        calls: dict[str, dict] = {}
        programs = []
        for command in self.kept[: TREE.programs]:
            under = command.under or {}
            follow = str(under.get("follow") or "")
            if follow and follow not in calls:
                calls[follow] = {
                    "i": under.get("i"),
                    "tool": under.get("tool", ""),
                    "why": shortened(str(under.get("why") or ""), TREE.why),
                    "done": under.get("done", False),
                    "failed": under.get("failed"),
                    "exit": under.get("exit"),
                    "meaning": shortened(str(under.get("meaning") or ""), TREE.why),
                    "interrupted": under.get("interrupted", False),
                }
            line = " ".join(map(flat, command.argv or (command.program,)))
            programs.append(
                {
                    "i": command.place,
                    "up": command.up,
                    "t": command.when,
                    "ran": command.ran,
                    "name": flat(command.name),
                    "line": shortened(line, TREE.line),
                    "exit": exit_said(command.code, command.signal),
                    "failed": command.failed,
                    "call": follow,
                    "opened": [[when, bad] for when, bad in command.opened],
                    "opens": command.opens,
                    "container": flat(command.container),
                }
            )
        return {
            "programs": programs,
            "calls": calls,
            "all": self.total,
            "kept": len(self.kept),
            "end": self.end,
        }

    def lines(self) -> list[str]:
        """Of each command kept, the places of the events of it and of the
        programs that started it, nearest first, each between commas, no
        more than TREE.depth of them: what a query for a program and what
        it started looks for its place in (see CommandQuery.trees)."""
        lines: list[str] = []
        depths: list[int] = []
        for command in self.kept:
            up = command.up
            own = f",{command.place}"
            if up is None or depths[up] >= TREE.depth:
                lines.append(f"{own},")
                depths.append(1)
            else:
                lines.append(own + lines[up])
                depths.append(depths[up] + 1)
        return lines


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
    directory or their why (see Command.text), and of trees, those of any
    of the programs at those places of the events of the trace and of
    what each of them started (see Commands.lines), and of none of the
    trees of not_trees.
    In the order of sort, see CommandSort, the order they ran in by
    default. Those the order does not tell apart in the order they ran,
    and those without what it is by last, whichever way, as ordered of
    queries.py puts them."""

    is_: frozenset[str] = frozenset()
    not_is: frozenset[str] = frozenset()
    programs: frozenset[str] = frozenset()
    not_programs: frozenset[str] = frozenset()
    trees: frozenset[int] = frozenset()
    not_trees: frozenset[int] = frozenset()
    texts: tuple[str, ...] = ()
    sort: str = CommandSort.WHEN
    descending: bool = False


@dataclass
class _Made:
    """A command as it is being made, see _Making: the command of the
    process that started it, by its place among those made, none where it
    is not known, the container it ran in, as the record names it,
    whether it is another session's (see Sessions.another of owners.py),
    where it connected so far, when its own process opened a connection and
    whether that went wrong, the first TREE.opened, with how many it
    opened in all."""

    command: Command
    parent: int | None
    container: str
    another: bool
    reached: dict[Place, Destination] = field(default_factory=dict)
    opened: list[tuple[float, bool]] = field(default_factory=list)
    opens: int = 0


@dataclass
class _Making:
    """The commands of a trace as its events are gone through, in the
    order they happened: the commands made, the command each process is
    at that moment, by its place among them, and the containers they ran
    in."""

    tied: Tied = field(default_factory=Tied)
    made: list[_Made] = field(default_factory=list)
    of_process: dict[Process, int] = field(default_factory=dict)
    containers: set[str] = field(default_factory=set)
    total: int = 0
    end: float | None = None

    def started(self, place: int, event: Event) -> None:
        command = _started(place, event)
        container = container_of(event)
        session = self.tied.sessions.of(event)
        process = (session, command.pid)
        parent = self.of_process.get((session, command.ppid))
        if parent is not None:
            was = self.made[parent].command
            if (was.program, was.argv) == (command.program, command.argv):
                # Made, not yet another program
                self.of_process[process] = parent
                return
        self.total += 1
        self.containers.add(container)
        if len(self.made) >= MOST_COMMANDS:
            self.of_process.pop(process, None)
            return
        self.of_process[process] = len(self.made)
        another = self.tied.sessions.another(event)
        self.made.append(_Made(command, parent, container, another))

    def connected(self, event: Event) -> None:
        """Put a connection with the command of the process that held it,
        and with the git or gh command that one comes from."""
        process = event.fields.get("process")
        if not isinstance(process, dict):
            return
        session = self.tied.sessions.of(event)
        at = self.of_process.get((session, _int(process.get("pid"))))
        if at is None:
            return
        if told_of(event) is Tells.CONNECTION and opens_connection(event):
            own = self.made[at]
            own.opens += 1
            if len(own.opened) < TREE.opened:
                own.opened.append((event.when, event.wrong > Wrong.NO))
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

    def _told(self, made: _Made) -> str:
        """The container a command is said with, see the module: empty
        for one of the conversation's own, and for every one where the
        trace holds one container alone."""
        several = self.tied.sessions.own is None and len(self.containers) > 1
        return made.container if made.another or several else ""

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
                up=made.parent,
                opened=tuple(made.opened),
                opens=made.opens,
                container=self._told(made),
            )
            for made in self.made
        )
        return Commands(kept, self.total, self.end)


def made_commands(events: Sequence[Event], ties: Tied | None = None) -> Commands:
    """The commands of the events of a trace, in the order they happened,
    each with where it connected and the call it ran under, by what ties
    the events (see ties.py), worked out here where it is not given."""
    making = _Making(tied(events) if ties is None else ties)
    for place, event in enumerate(events):
        if making.end is None or event.when > making.end:
            making.end = event.when
        if event.who is not Who.SANDBOX:
            continue
        if event.kind is Kind.EXEC:
            making.started(place, event)
        elif event.kind is Kind.NET:
            making.connected(event)
    return making.commands()


def _int(value: object) -> int:
    return value if type(value) is int else -1
