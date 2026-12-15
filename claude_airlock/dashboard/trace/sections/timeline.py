"""The timeline of a conversation as its view says it (see views.py),
worked out of the events of its trace as they are gone through once: when
each call ran and for how long, Claude's own and each subagent's, when
the model's steps came and which model took them, a run of steps for each
change of model, when connections were opened, and the moments
marked across it (the prompts, compactions, errors of the API and the
user stopping Claude). And what the calls of each tool took in all: how
many there were, how many failed, their time and the longest, with the
slowest calls of all (see Timeline.timed).

A page asks for the timeline apart from the trace (see Dashboard.section
of api.py), and finds what each tool took in the trace's summary. Of a
long conversation, the timeline says the first MOST_SPANS calls and the
first MOST_TICKS steps, runs of a model, connections and marks, the
others counted: what each tool took counts every call, and a run of a
model every step of it."""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field

from ....events import Event, Kind, Stage, Who, Wrong
from ....report.records.predicates import (
    asked_for,
    opens_connection,
    proxy_request,
)
from ....report.transcripts.numbers import agent_of
from ....report.transcripts.told import INTERRUPTED
from ..calls import Calls, Ran, Slow, keep_slowest, tool_of
from ..lists import Capped
from ..values import one_line
from .turns import starts_turn

# The most calls the timeline says, and the most of its steps, its
# connections and its marks: the first ones, the others counted
MOST_SPANS = 4000
MOST_TICKS = 4000
# The most tools said of what each took, those that took the longest, and
# the most of the slowest calls of all
MOST_TOOLS = 40
SLOWEST = 10


class Mark(enum.StrEnum):
    """What a moment marked across the timeline is: a prompt, a
    compaction, an error of the API, or the user stopping Claude."""

    PROMPT = "prompt"
    COMPACT = "compact"
    API = "api"
    STOPPED = "stopped"


@dataclass
class _Tool:
    """What the calls of a tool took: how many, how many failed, their
    time and the longest. And what their events are, which the events
    are chosen by (what:bash)."""

    what: str
    calls: int = 0
    failed: int = 0
    seconds: float = 0.0
    longest: float = 0.0


@dataclass
class Timeline:
    """The timeline of a trace and what each tool took, see the module,
    made as its events are gone through once (see add)."""

    first: float | None = None
    last: float | None = None
    calls: Capped[dict] = field(default_factory=lambda: Capped(MOST_SPANS))
    steps: Capped[dict] = field(default_factory=lambda: Capped(MOST_TICKS))
    models: Capped[dict] = field(default_factory=lambda: Capped(MOST_TICKS))
    net: Capped[dict] = field(default_factory=lambda: Capped(MOST_TICKS))
    marks: Capped[dict] = field(default_factory=lambda: Capped(MOST_TICKS))
    tools: dict[str, _Tool] = field(default_factory=dict)
    slowest: list[Slow] = field(default_factory=list)
    running: Calls = field(default_factory=Calls)
    # When the model last took a step, Claude's own or a subagent's
    worked: float = -math.inf
    # The run of a model each lane is in, Claude's own and each
    # subagent's, which a step of that model goes on
    in_run: dict[str | None, dict] = field(default_factory=dict)

    def add(self, place: int, event: Event) -> None:
        """One of the trace's events, at its place in it."""
        when = event.when
        self.first = when if self.first is None else min(self.first, when)
        self.last = when if self.last is None else max(self.last, when)
        if event.who is Who.SANDBOX:
            if event.kind is Kind.NET and opens_connection(event):
                self._connection(place, event)
            return
        if event.call:
            self._call(place, event)
        elif event.kind is Kind.STEP:
            lane = agent_of(event.link)
            model = one_line(event.fields.get("model")) or None
            self.steps.add({"t": when, "lane": lane, "model": model})
            self.worked = max(self.worked, when)
            if model is not None:
                self._model(lane, when, model)
        elif (mark := _mark_of(event)) is not None:
            if mark is Mark.PROMPT:
                # The turn before is over: a call of it whose result has
                # not come ran no further than its last step, and no more
                self._left(self.worked, running=False)
            self.marks.add({"t": when, "kind": mark.value, "i": place})

    def _model(self, lane: str | None, when: float, model: str) -> None:
        """A step of a model on a lane: of the run of that model it is
        in, or of a new one, where the step before was of another."""
        run = self.in_run.get(lane)
        if run is not None and run["model"] == model:
            run["end"] = max(run["end"], when)
            run["steps"] += 1
            return
        run = {"lane": lane, "model": model, "start": when, "end": when, "steps": 1}
        self.in_run[lane] = run
        self.models.add(run)

    def _connection(self, place: int, event: Event) -> None:
        values = event.fields
        name = (
            asked_for(values)
            if proxy_request(event)
            else values.get("name") or values.get("address")
        )
        self.net.add(
            {
                "t": event.when,
                "host": one_line(name),
                "failed": event.wrong > Wrong.NO,
                "i": place,
                "link": event.link,
            }
        )

    def _call(self, place: int, event: Event) -> None:
        """A call, or its result told apart from it: drawn once its
        result comes, from when it started, see calls.py."""
        if event.fields.get("stage") != Stage.RESULT:
            self._tool(tool_of(event), event.what).calls += 1
        ran = self.running.add(place, event)
        if ran is not None:
            self._ran(ran, event.what)

    def _tool(self, name: str, what: str) -> _Tool:
        found = self.tools.get(name)
        if found is None:
            found = self.tools[name] = _Tool(what)
        return found

    def _ran(self, ran: Ran, what: str = "") -> None:
        """A call that ran so long from when it started, and how it ended:
        of a result whose call is not in the trace, its tool is first
        named here, with what its event is."""
        started = ran.started
        tool = self._tool(started.tool, what)
        tool.failed += ran.failed
        tool.seconds += ran.seconds
        tool.longest = max(tool.longest, ran.seconds)
        if ran.seconds > 0:
            keep_slowest(self.slowest, ran.slow(), SLOWEST)
        self.calls.add(
            {
                "t": started.began,
                "seconds": ran.seconds,
                "tool": started.tool,
                "lane": agent_of(ran.link),
                "failed": ran.failed,
                "running": ran.running,
                "i": started.place,
                "link": ran.link,
                "line": ran.line,
            }
        )

    def ended(self) -> None:
        """The trace's events have all been added: a call whose result
        has not come ran until the last of them, and is said to run on.
        Once: past it, nothing more is ended."""
        self._left(self.last if self.last is not None else 0.0)
        self.calls.items.sort(key=lambda call: call["t"])

    def _left(self, until: float, running: bool = True) -> None:
        """The calls whose result has not come, as having run until a
        time, running on past it or not, and no more of them left."""
        for ran in self.running.left(until, running):
            self._ran(ran)
        self.running = Calls()

    def said(self) -> dict:
        """The timeline, see the module, ended first (see ended)."""
        self.ended()
        return {
            "start": self.first,
            "end": self.last,
            "calls": self.calls.items,
            "steps": self.steps.items,
            "models": self.models.items,
            "net": self.net.items,
            "marks": self.marks.items,
            "counted": {
                "calls": self.calls.count,
                "steps": self.steps.count,
                "models": self.models.count,
                "net": self.net.count,
                "marks": self.marks.count,
            },
        }

    def timed(self) -> dict:
        """What the calls of each tool took, those that took the longest
        first, and the slowest calls of all, the slowest first, ended
        first (see ended)."""
        self.ended()
        tools = sorted(self.tools.items(), key=lambda item: (-item[1].seconds, item[0]))
        return {
            "tools": [
                {
                    "tool": name,
                    "what": one.what,
                    "calls": one.calls,
                    "failed": one.failed,
                    "seconds": one.seconds,
                    "longest": one.longest,
                }
                for name, one in tools[:MOST_TOOLS]
            ],
            "slowest": [one.said() for one in sorted(self.slowest, reverse=True)],
            "counted": {"tools": len(self.tools)},
        }


def _mark_of(event: Event) -> Mark | None:
    """What moment an event of the transcripts marks, none for another."""
    if starts_turn(event):
        return Mark.PROMPT
    if event.kind is Kind.COMPACT:
        return Mark.COMPACT
    if event.kind is Kind.API:
        return Mark.API
    if (
        event.kind is Kind.CONTEXT
        and event.who is Who.USER
        and event.fields.get("kind") == INTERRUPTED
    ):
        return Mark.STOPPED
    return None
