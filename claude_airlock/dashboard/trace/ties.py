"""What ties the events of a trace to one another, for a page to follow
an event to all that goes with it (see views.py), and for each command
the call of a tool it ran under (see commands.py):

  - A call of a tool and its result, where that is an event of its own,
    by the call's id.
  - What ran under a call: a program started while it ran, by a process
    that ran under none, and every program that one started, however
    long after. A program started while several calls ran is tied to
    each, the one started last first, as the trace names the call a
    connection was made during.
  - A connection and all that is told of it, as the trace ties them (see
    Event.link): when it opened, what became of it, what was sent over
    it. And the calls its opening was made during, as the trace says.
  - A subagent and all it did: its events, as the trace ties them (see
    numbers.py), what ran under its calls and the connections made
    during them, and the call that started it or spoke to it, which is
    followed to the subagent first.

Each is told by a short value a filter can be given (link:VALUE): a call
by its number as the trace gives it (7, a3.7), and by c and the start of
a digest of its id where it has none, which the session wrote and may be
of any length and hold anything. A connection and a subagent by their
links (n2, a3). A value that ties one event alone, as a call that ran
nothing and connected nowhere, is not what a page follows it by: the
filter would show that event and no other. The next of its values is,
as the subagent of a subagent's call, where it has one.

A trace holds the records of every session of its project that ran in
its time, each event of them naming the container it ran in, and two
sessions side by side each number their processes from 1: a process is
told by its container and its pid. Where the conversation's own
containers are known (see tied), what ran in another is tied to none of
its calls, nor is a connection made there. Every part of a view tells
what is another session's by of_another."""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from ...events import Event, Kind, Stage, Who, connection_number, flat
from ...report.brief import shortened
from ...report.stream import MOST_DURING, MOST_LOOKED_AT
from ...report.transcripts.numbers import SUBAGENT_FIELD, agent_of

# Of the digest of a call's id, how many hexadecimal digits tell it: two
# calls of a trace told alike by chance are one in some 10**14
CALL_DIGITS = 12
CALL_START = "c"
# What a value a filter follows is made of, and its most length: a call's,
# by its number (7, a3.7) or its digest, a connection's (n and its
# number) or a subagent's (a and its number)
FOLLOWED = re.compile(
    rf"(?:{CALL_START}[0-9a-f]{{{CALL_DIGITS}}}|n[0-9]{{1,12}}"
    r"|a[0-9]{1,12}(?:\.[0-9]{1,12})?|[0-9]{1,12})"
)
# The number of a call as the trace gives it, of one of a subagent too,
# and that of a subagent, see numbers.py
_CALL_NUMBER = re.compile(r"(?:a[0-9]{1,12}\.)?[0-9]{1,12}")
_AGENT = re.compile(r"a[0-9]{1,12}")
# What the result of a call of a shell says first of how it ended, of one
# that failed, as Claude Code writes it: the exit code, where it is said
_EXIT = re.compile(r"\A(?:Error: )?Exit code (-?[0-9]{1,9})\b")

# A process of a trace: the container it ran in and its pid
type Process = tuple[str, int]


def call_value(said: str) -> str:
    """What a call is followed by, see the module."""
    digest = hashlib.sha256(said.encode("utf-8", "surrogatepass")).hexdigest()
    return CALL_START + digest[:CALL_DIGITS]


def link_value(link: str) -> str | None:
    """What a filter follows an event's link by, as a page works it out
    (linkValue of events.js): the link, of a thing sent over a connection
    (n2.8) the connection's, none for a link no filter follows."""
    head, dot, _ = link.partition(".")
    value = head if dot and connection_number(head) is not None else link
    return value if FOLLOWED.fullmatch(value) else None


def _with_agents(calls: tuple[str, ...]) -> tuple[str, ...]:
    """What calls are followed by, with after them the subagents those
    of a subagent are of, each once."""
    agents = (agent for call in calls if (agent := agent_of(call)))
    return tuple(dict.fromkeys((*calls, *agents)))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def why_of(event: Event) -> str:
    """The reason Claude gave for a call, as the trace says it after why:
    (see calls.py), on one line and cut to the width of a preview: each
    command the call ran says it again, the call's event whole. Empty
    where it gave none."""
    asked = event.fields.get("input")
    said = asked.get("description") if isinstance(asked, dict) else None
    return shortened(flat(said)) if isinstance(said, str) else ""


@dataclass
class Ran:
    """A call of a tool as what ran under it is tied to it: what follows
    it, the place of the event that holds its result (its own, of a trace
    read whole, else its result's), when it started and ended (never,
    while its result has not come), its tool, how it ended once it has
    (failed, with its exit code where the result says it, and what that
    code means where it is no failure), how long it took, and why Claude
    made it."""

    value: str
    place: int
    started: float
    ended: float
    tool: str
    failed: bool | None = None
    exit: int | None = None
    meaning: str = ""
    seconds: float | None = None
    interrupted: bool = False
    why: str = ""

    @classmethod
    def of(cls, value: str, place: int, event: Event) -> Ran:
        """A call as its event tells it: of a trace read whole, with how
        it ended, and as having run for as long as its result says, or
        not at all where it says nothing (see Timeline of stream.py)."""
        ran = cls(value, place, event.when, event.when, event.what, why=why_of(event))
        if event.fields.get("stage") == Stage.CALL:
            ran.ended = math.inf
        else:
            ran.ended_by(place, event)
        return ran

    def ended_by(self, place: int, event: Event) -> None:
        """Take how it ended from the event of its result."""
        fields = event.fields
        if "failed" not in fields:
            return
        self.place = place
        self.failed = fields.get("failed") is True
        self.seconds = _number(fields.get("seconds"))
        self.ended = max(self.started, event.when + (self.seconds or 0.0))
        if event.fields.get("stage") == Stage.RESULT:
            self.ended = event.when
        meaning = fields.get("exit_meaning")
        self.meaning = meaning if isinstance(meaning, str) else ""
        self.interrupted = fields.get("interrupted") is True
        output = fields.get("output")
        found = _EXIT.match(output) if self.failed and isinstance(output, str) else None
        self.exit = int(found[1]) if found else None

    def said(self) -> dict:
        return {
            "follow": self.value,
            "i": self.place,
            "tool": self.tool,
            "done": self.failed is not None,
            "failed": self.failed,
            "exit": self.exit,
            "meaning": self.meaning,
            "seconds": self.seconds,
            "interrupted": self.interrupted,
            "why": self.why,
        }


@dataclass
class _Running:
    """The calls running as the events are gone through in the order they
    happened, the latest started last, no more than MOST_LOOKED_AT of
    them: a session can leave thousands with no result."""

    running: dict[str, Ran] = field(default_factory=dict)

    def add(self, ran: Ran) -> None:
        self.running.pop(ran.value, None)
        self.running[ran.value] = ran
        while len(self.running) > MOST_LOOKED_AT:
            del self.running[next(iter(self.running))]

    def at(self, when: float) -> tuple[str, ...]:
        """The calls running at a time, the latest started first, no more
        than MOST_DURING of them, as the trace names those a connection
        was made during."""
        for value, ran in list(self.running.items()):
            if ran.ended < when:
                del self.running[value]
        latest = itertools.islice(reversed(self.running), MOST_DURING)
        return tuple(latest)


@dataclass
class Tied:
    """What ties each event of a trace to others, by its place: the
    values it is followed by (see the module), the first that ties it to
    another event the one a page follows it by. The calls,
    by their value, and of each program started, the calls it ran under,
    the one started last first. And how many events each value ties, as
    many as a filter that follows it shows. own: the containers of the
    conversation's own sessions, none where that is not known (see
    tied)."""

    ties: list[tuple[str, ...]] = field(default_factory=list)
    calls: dict[str, Ran] = field(default_factory=dict)
    under: dict[int, tuple[str, ...]] = field(default_factory=dict)
    counted: Counter[str] = field(default_factory=Counter)
    own: frozenset[str] | None = None

    def followed(self, place: int) -> str:
        """What a page follows an event by, none where nothing ties it to
        another event."""
        return next((one for one in self.ties[place] if self.counted[one] > 1), "")

    def alone(self, link: str) -> bool:
        """Whether an event's link ties it to no other event, as a filter
        follows it (see link_value): none for an event of no link."""
        value = link_value(link)
        return value is not None and self.counted[value] < 2


@dataclass
class _Tying:
    """The ties of the events of a trace as they are gone through, see
    tied: the calls running, what each call is followed by by its id,
    the calls each process runs under by its container and its id, and
    the calls each connection was opened during by its link."""

    tied: Tied = field(default_factory=Tied)
    running: _Running = field(default_factory=_Running)
    values: dict[str, str] = field(default_factory=dict)
    of_process: dict[Process, tuple[str, ...]] = field(default_factory=dict)
    of_connection: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def take(self, place: int, event: Event) -> tuple[str, ...]:
        said = event.fields.get("id")
        if event.call and isinstance(said, str):
            return self._call(place, event, self._value(said, event.link))
        if _AGENT.fullmatch(event.link):
            return (event.link,)
        if event.who is not Who.SANDBOX:
            return ()
        if event.kind is Kind.EXEC:
            return self._started(place, event)
        if event.kind in (Kind.NET, Kind.SECRET):
            return self._connected(event)
        return ()

    def _value(self, said: str, link: str) -> str:
        """What a call is followed by, by its id and its link: its number
        where the trace gave it one, that of the call of its id before
        where not (a result told apart from it), else its digest."""
        if _CALL_NUMBER.fullmatch(link):
            value = link
        else:
            value = self.values.get(said) or call_value(said)
        self.values[said] = value
        return value

    def _call(self, place: int, event: Event, value: str) -> tuple[str, ...]:
        """A call or its result, followed to the subagent it started or
        spoke to first, and to the one it is of after it."""
        calls = self.tied.calls
        found = calls.get(value)
        if event.fields.get("stage") == Stage.RESULT and found is not None:
            found.ended_by(place, event)
        else:
            found = calls[value] = Ran.of(value, place, event)
            self.running.add(found)
        agent = event.fields.get(SUBAGENT_FIELD)
        started = (agent,) if isinstance(agent, str) and _AGENT.fullmatch(agent) else ()
        return tuple(dict.fromkeys((*started, *_with_agents((value,)))))

    def _started(self, place: int, event: Event) -> tuple[str, ...]:
        """A program runs under what the process that started it runs
        under, and one started by a process that runs under none under
        the calls running then, unless it is another session's (see
        of_another)."""
        values = event.fields
        container = container_of(event)
        under = self.of_process.get((container, _pid(values.get("ppid"))), ())
        if not under and not of_another(event, self.tied.own):
            under = self.running.at(event.when)
        self.of_process[container, _pid(values.get("pid"))] = under
        self.tied.under[place] = under
        return _with_agents(under)

    def _connected(self, event: Event) -> tuple[str, ...]:
        """A connection, as all that is told of it is tied, and the calls
        it was opened during, as the trace says (see Timeline of
        stream.py), the one started last first: none of them for one
        another session made (see of_another)."""
        number = connection_number(event.link.partition(".")[0])
        own = () if number is None else (event.link.partition(".")[0],)
        theirs = of_another(event, self.tied.own)
        said = None if theirs else event.fields.get("during")
        during = tuple(
            self.values.get(one) or call_value(one)
            for one in (said if isinstance(said, list) else ())
            if isinstance(one, str)
        )[:MOST_DURING]
        calls = self.tied.calls
        during = tuple(
            sorted(
                (value for value in during if value in calls),
                key=lambda value: calls[value].started,
                reverse=True,
            )
        )
        if own and during:
            self.of_connection[own[0]] = during
        elif own:
            during = self.of_connection.get(own[0], ())
        return (*_with_agents(during), *own)


def _pid(value: object) -> int:
    return value if type(value) is int else -1


def container_of(event: Event) -> str:
    """The container an event of the record is of, as the record names
    it, empty where it names none."""
    named = event.fields.get("container")
    return named if isinstance(named, str) else ""


def of_another(event: Event, own: frozenset[str] | None) -> bool:
    """Whether an event is of another session than the conversation's
    own: one the launcher recorded in a container it names, which is none
    of own (see own_containers of report/records/owners.py). Never where
    own is not known, which takes every container's for its own, nor of
    an event that names no container: what a transcript holds is the
    conversation's, the lines of it the launcher could not read too."""
    container = container_of(event)
    return (
        own is not None
        and event.who is Who.SANDBOX
        and container != ""
        and container not in own
    )


def tied(events: Sequence[Event], own: frozenset[str] | None = None) -> Tied:
    """What ties the events of a trace, in the order they happened, see
    the module. own: the containers of the sessions the conversation is
    the own of, none where that is not known, which takes every
    container's for its own."""
    tying = _Tying(Tied(own=own))
    for place, event in enumerate(events):
        tying.tied.ties.append(tying.take(place, event))
    found = tying.tied
    found.counted.update(value for ties in found.ties for value in set(ties))
    return found
