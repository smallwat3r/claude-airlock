"""What the lists of the dashboard take of a query and in what order they
give it: the runs, the conversations of a project, the places the
sessions reached and the commands a conversation ran. Each is filtered
and put in order where all of it is, on the server, and a page given a
part of it at a time: what a page looks for is looked for in all of it,
not in what it was given.

A query is that of the pages (see search.js), its keys taken apart by
the page: what a key takes is a list (status=running,ended), another
key, not_status, what it does not, and words (q), each to be found."""

from __future__ import annotations

import enum
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from ..report.session_list import SessionRow
from ..settings import Host
from .catalogue import Run
from .commands import Command
from .conversations import Conversations
from .git_ops import Flag
from .reach import Reach, Reached
from .traces import Choice, Shown

# The longest text looked for and the most texts looked for at once
MOST_SEARCHED = 200
MOST_TEXTS = 20


def lowered(given: Iterable[str]) -> frozenset[str]:
    """A list of names as a query gives them, name=a,b or name=a&name=b,
    in small letters."""
    return frozenset(
        part.strip().lower()
        for value in given
        for part in value.split(",")
        if part.strip()
    )


def searched(given: Iterable[str]) -> tuple[str, ...]:
    """The texts of a query to be found, in small letters: MOST_TEXTS of
    them at the most and MOST_SEARCHED characters of each."""
    kept = (text[:MOST_SEARCHED].lower() for text in given if text.strip())
    return tuple(kept)[:MOST_TEXTS]


def ordered[Item](
    items: Iterable[Item], value: Callable[[Item], object], descending: bool
) -> list[Item]:
    """Items in the order of a value of each, those without one last
    whichever way, and as they were given where values are the same."""
    keyed: list[tuple[Any, Item]] = [(value(item), item) for item in items]
    present = [pair for pair in keyed if pair[0] is not None and pair[0] != ""]
    absent = [item for found, item in keyed if found is None or found == ""]
    present.sort(key=lambda pair: pair[0], reverse=descending)
    return [item for _, item in present] + absent


@dataclass(frozen=True)
class EventChoice(Choice):
    """The events a page asks for, see Choice, but those of some who and
    of some what: a page that wants all kinds but one names that one,
    not every other, of which a session makes as many as it names
    tools."""

    not_who: frozenset[str] = frozenset()
    not_what: frozenset[str] = frozenset()

    def takes(self, shown: Shown) -> bool:
        return (
            shown.who not in self.not_who
            and shown.what not in self.not_what
            and super().takes(shown)
        )


class Net(enum.StrEnum):
    """How a run reached the network, as a query asks for it."""

    OPEN = "open"
    FILTERED = "filtered"
    UNKNOWN = "unknown"


def net_of(run: Run) -> Net:
    if run.started is None:
        return Net.UNKNOWN
    return Net.FILTERED if run.started.net_filter else Net.OPEN


def row_name(row: SessionRow | None) -> str:
    """What a conversation is called: its title, else its latest prompt."""
    return (row.title or row.latest) if row is not None else ""


class RunFacts:
    """What a list of runs filters and orders a run by, each read when
    first asked for: its own conversation, the row and the figures of
    that one, the words a query looks through, and what it reached."""

    def __init__(
        self,
        run: Run,
        conversations: Conversations,
        base: Host,
        now: float,
        reach: Callable[[Run], Reach | None],
    ):
        self.run = run
        self._conversations = conversations
        self._base = base
        self._now = now
        self._reach = reach

    @cached_property
    def host(self) -> Host:
        return self.run.project.host(self._base)

    @cached_property
    def paths(self) -> list[Path]:
        return self._conversations.of_run(self.run)

    @cached_property
    def row(self) -> SessionRow | None:
        paths = self.paths
        return self._conversations.row(self.host, paths[0]) if paths else None

    @cached_property
    def figures(self) -> dict | None:
        paths = self.paths
        if not paths:
            return None
        return self._conversations.figures(self.host, paths[0], self.run.running)

    @cached_property
    def hay(self) -> str:
        """The words of a run a query looks through, in small letters: of
        its project, its container and its own conversation."""
        run, row = self.run, self.row
        parts = [run.project.name, run.project.path, run.container]
        if row is not None:
            parts += [row.title, row.latest, row.path.stem, row.branch]
        return " ".join(part for part in parts if part).lower()

    @cached_property
    def reached(self) -> Reach | None:
        return self._reach(self.run)

    @property
    def length(self) -> float | None:
        end = self._now if self.run.running else self.run.over
        return end - self.run.start if end is not None else None


def _figure(name: str) -> Callable[[RunFacts], object]:
    return lambda facts: (facts.figures or {}).get(name)


# What a list of runs can be put in order by, as the page names it
RUN_SORTS: dict[str, Callable[[RunFacts], object]] = {
    "status": lambda facts: facts.run.status.value,
    "project": lambda facts: facts.run.project.name.lower(),
    "title": lambda facts: row_name(facts.row).lower(),
    "start": lambda facts: facts.run.start,
    "length": lambda facts: facts.length,
    "network": lambda facts: net_of(facts.run).value,
    "prompts": _figure("prompts"),
    "calls": _figure("calls"),
    "failed": _figure("failed"),
    "cost": _figure("cost"),
}


def _holds_any(hay: str, words: Iterable[str]) -> bool:
    return any(word in hay for word in words)


def _within(value: str, asked: frozenset[str], against: frozenset[str]) -> bool:
    """Whether a value is among those asked for, when some are, and none of
    those asked against."""
    return (not asked or value in asked) and value not in against


def _of_words(text: str, asked: frozenset[str], against: frozenset[str]) -> bool:
    """Whether a text holds one of the words asked for, when some are, and
    none of those asked against."""
    return (not asked or _holds_any(text, asked)) and not _holds_any(text, against)


def _of_projects(
    run: Run, projects: frozenset[str], not_projects: frozenset[str]
) -> bool:
    """Whether a run is of a project a word of projects is the name or the
    slug of, and of none a word of not_projects is."""
    project = f"{run.project.name} {run.project.slug}".lower()
    return _of_words(project, projects, not_projects)


@dataclass(frozen=True)
class RunQuery:
    """What a list of runs takes: of those statuses, of those networks,
    of a project a word of which is the name or the slug of, that reached
    a place a word of which is the host of, those not of each, and with
    every text among the words of the run (see RunFacts.hay). In the
    order of sort, see RUN_SORTS."""

    statuses: frozenset[str] = frozenset()
    not_statuses: frozenset[str] = frozenset()
    nets: frozenset[str] = frozenset()
    not_nets: frozenset[str] = frozenset()
    projects: frozenset[str] = frozenset()
    not_projects: frozenset[str] = frozenset()
    reached: frozenset[str] = frozenset()
    not_reached: frozenset[str] = frozenset()
    texts: tuple[str, ...] = ()
    sort: str = "start"
    descending: bool = True

    @property
    def asks_reach(self) -> bool:
        return bool(self.reached or self.not_reached)

    def takes(self, facts: RunFacts) -> bool | None:
        """Whether the query takes a run, none when what it reached is
        asked for and not read yet."""
        run = facts.run
        taken = (
            _within(run.status.value, self.statuses, self.not_statuses)
            and _within(net_of(run).value, self.nets, self.not_nets)
            and _of_projects(run, self.projects, self.not_projects)
            and all(text in facts.hay for text in self.texts)
        )
        if not taken or not self.asks_reach:
            return taken
        reach = facts.reached
        if reach is None:
            return None
        hosts = [one.name or one.address for one in reach.places]
        if self.reached and not any(_holds_any(host, self.reached) for host in hosts):
            return False
        return not any(_holds_any(host, self.not_reached) for host in hosts)

    def chosen(self, all_facts: Sequence[RunFacts]) -> tuple[list[RunFacts], int]:
        """The runs the query takes, in its order, and how many of those
        it asks what they reached of are not read yet."""
        taken, pending = [], 0
        for facts in all_facts:
            took = self.takes(facts)
            pending += took is None
            if took:
                taken.append(facts)
        sort = RUN_SORTS.get(self.sort, RUN_SORTS["start"])
        return ordered(taken, sort, self.descending), pending


class ConversationFacts:
    """A conversation of a project as its list has it, each read when
    first asked for: its row, its figures once made, the words a query
    looks through, and whether a running session may still write to it."""

    def __init__(
        self, path: Path, live: bool, conversations: Conversations, host: Host
    ):
        self.path = path
        self.live = live
        self._conversations = conversations
        self._host = host

    @cached_property
    def row(self) -> SessionRow:
        return self._conversations.row(self._host, self.path)

    @cached_property
    def figures(self) -> dict | None:
        return self._conversations.figures(self._host, self.path, self.live)

    @cached_property
    def hay(self) -> str:
        row = self.row
        parts = (row.title, row.latest, self.path.stem, row.branch)
        return " ".join(part for part in parts if part).lower()


def _conversation_figure(name: str) -> Callable[[ConversationFacts], object]:
    return lambda facts: (facts.figures or {}).get(name)


# The order the conversations of a project are listed in, as a page names
# it: the latest first by the launcher's clock (see copy_rank), as
# --trace list has them. Not by when each says it last did something,
# which its entries give: a session writes those, and one dated ahead
# would head the list for good.
LISTED = "last"
# What a list of conversations can be put in order by besides, those of
# FIGURE_SORTS by figures that are made in the background
CONVERSATION_SORTS: dict[str, Callable[[ConversationFacts], object]] = {
    "title": lambda facts: (row_name(facts.row) or facts.path.stem).lower(),
    "branch": lambda facts: facts.row.branch.lower(),
    "prompts": _conversation_figure("prompts"),
    "calls": _conversation_figure("calls"),
    "failed": _conversation_figure("failed"),
    "cost": _conversation_figure("cost"),
    "bytes": lambda facts: facts.row.bytes,
}
FIGURE_SORTS = frozenset({"prompts", "calls", "failed", "cost"})
CONVERSATION_ORDERS = frozenset({LISTED, *CONVERSATION_SORTS})


@dataclass(frozen=True)
class ConversationQuery:
    """What a list of conversations takes: those with every text among
    their words (title, latest prompt, id, branch), in the order they are
    listed in (see LISTED) or in that of sort, see CONVERSATION_SORTS."""

    texts: tuple[str, ...] = ()
    sort: str = LISTED
    descending: bool = True

    @property
    def by_figures(self) -> bool:
        """Whether the order is of figures, so not settled before those
        of every conversation were made."""
        return self.sort in FIGURE_SORTS

    def chosen(self, all_facts: Iterable[ConversationFacts]) -> list[ConversationFacts]:
        """The conversations the query takes of those listed, in its
        order. With no text and as they are listed, nothing of any is
        read: a page of them is taken first, and what it says read
        then."""
        taken = [
            facts
            for facts in all_facts
            if all(text in facts.hay for text in self.texts)
        ]
        sort = CONVERSATION_SORTS.get(self.sort)
        if sort is None:
            return taken if self.descending else taken[::-1]
        return ordered(taken, sort, self.descending)


# What a list of places can be put in order by
PLACE_SORTS: dict[str, Callable[[Reached], object]] = {
    "host": lambda one: one.host.lower(),
    "port": lambda one: one.place.port if isinstance(one.place.port, int) else None,
    "protocol": lambda one: one.place.protocol.lower(),
    "sessions": lambda one: one.runs,
    "projects": lambda one: len(one.projects),
    "connections": lambda one: one.place.count,
    "failed": lambda one: one.place.failed,
    "denied": lambda one: one.place.denied,
    "bytes_out": lambda one: one.place.bytes_out,
    "bytes_in": lambda one: one.place.bytes_in,
    "last": lambda one: one.place.last or None,
}


class PlaceIs(enum.StrEnum):
    """What a place can be asked to be, by is: of a connection that was
    refused or not answered, denied by the egress filter, made to the
    session, flagged."""

    FAILED = "failed"
    DENIED = "denied"
    INBOUND = "inbound"
    FLAGGED = "flagged"


def _is(one: Reached, what: str) -> bool:
    place = one.place
    if what == PlaceIs.FAILED:
        return place.failed > 0
    if what == PlaceIs.DENIED:
        return place.denied > 0
    if what == PlaceIs.INBOUND:
        return place.inbound > 0
    if what == PlaceIs.FLAGGED:
        return place.flagged > 0
    return False


@dataclass(frozen=True)
class PlaceQuery:
    """What a list of places takes: those the runs of a project a word of
    which is the name or the slug of reached (see takes_run), of those
    ports, of a protocol a word of protocols is part of (https of
    tcp/https), that are each of is (see PlaceIs), those not of each, and
    with every text in its host. In the order of sort, see PLACE_SORTS."""

    projects: frozenset[str] = frozenset()
    not_projects: frozenset[str] = frozenset()
    ports: frozenset[str] = frozenset()
    not_ports: frozenset[str] = frozenset()
    protocols: frozenset[str] = frozenset()
    not_protocols: frozenset[str] = frozenset()
    is_: frozenset[str] = frozenset()
    not_is: frozenset[str] = frozenset()
    texts: tuple[str, ...] = ()
    sort: str = "last"
    descending: bool = True

    def takes_run(self, run: Run) -> bool:
        """Whether the places a run reached are counted: those of the
        runs of the projects asked for, so that what is said of each place
        is what those did there."""
        return _of_projects(run, self.projects, self.not_projects)

    def takes(self, one: Reached) -> bool:
        place = one.place
        host = one.host.lower()
        return (
            _within(str(place.port), self.ports, self.not_ports)
            and _of_words(place.protocol.lower(), self.protocols, self.not_protocols)
            and all(_is(one, what) for what in self.is_)
            and not any(_is(one, what) for what in self.not_is)
            and all(text in host for text in self.texts)
        )

    def chosen(self, places: Iterable[Reached]) -> list[Reached]:
        taken = [one for one in places if self.takes(one)]
        sort = PLACE_SORTS.get(self.sort, PLACE_SORTS["last"])
        return ordered(taken, sort, self.descending)


class CommandIs(enum.StrEnum):
    """What a command can be asked to be, by is: of git or gh, flagged at
    all or for one kind of reason (see Flag), connected somewhere, it or
    what it started."""

    GIT = "git"
    FLAGGED = "flagged"
    OUT = Flag.OUT
    REWRITE = Flag.REWRITE
    TRUST = Flag.TRUST
    REACHED = "reached"


def _command_is(one: Command, what: str) -> bool:
    if what == CommandIs.GIT:
        return one.git is not None
    if what == CommandIs.FLAGGED:
        return bool(one.flags)
    if what == CommandIs.REACHED:
        return bool(one.reached)
    return any(flagged.flag == what for flagged in one.flags)


# What a list of commands can be put in order by
COMMAND_SORTS: dict[str, Callable[[Command], object]] = {
    "when": lambda one: one.when,
    "command": lambda one: (one.name.lower(), one.argv),
    "cwd": lambda one: one.cwd or None,
    "sent": lambda one: one.sent or None,
}


@dataclass(frozen=True)
class CommandQuery:
    """What a list of the commands of a conversation takes: those that
    are each of is (see CommandIs), those not of each, and with every text
    in their command line or their directory. In the order of sort, see
    COMMAND_SORTS, the order they ran in by default."""

    is_: frozenset[str] = frozenset()
    not_is: frozenset[str] = frozenset()
    texts: tuple[str, ...] = ()
    sort: str = "when"
    descending: bool = False

    def takes(self, one: Command) -> bool:
        return (
            all(_command_is(one, what) for what in self.is_)
            and not any(_command_is(one, what) for what in self.not_is)
            and all(text in one.text for text in self.texts)
        )

    def chosen(self, commands: Iterable[Command]) -> list[Command]:
        taken = [one for one in commands if self.takes(one)]
        sort = COMMAND_SORTS.get(self.sort, COMMAND_SORTS["when"])
        return ordered(taken, sort, self.descending)
