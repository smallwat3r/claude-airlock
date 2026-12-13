"""The timeline of a conversation as its view says it (see views.py),
worked out of the events of its trace as they are gone through once: when
each call ran and for how long, Claude's own and each subagent's, when
the model's steps came, when connections were opened, and the moments
marked across it (the prompts, compactions, errors of the API and the
user stopping Claude). And what the calls of each tool took in all: how
many there were, how many failed, their time and the longest, with the
slowest calls of all (see Timeline.timed).

A page asks for the timeline apart from the trace (see Dashboard.timeline
of api.py), and finds what each tool took in the trace's summary. Of a
long conversation, the timeline says the first MOST_SPANS calls and the
first MOST_TICKS steps, connections and marks, the others counted: what
each tool took counts every call."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from ..events import Event, Kind, Stage, Who, Wrong
from ..report.records.net_events import asked_for, opens_connection, proxy_request
from ..report.transcripts.numbers import agent_of
from ..report.transcripts.told import INTERRUPTED
from .ties import why_of
from .turns import Slow, line_of, starts_turn, took_of

# The most calls the timeline says, and the most of its steps, its
# connections and its marks: the first ones, the others counted
MOST_SPANS = 4000
MOST_TICKS = 4000
# The most tools said of what each took, those that took the longest, and
# the most of the slowest calls of all
MOST_TOOLS = 40
SLOWEST = 10
# What a mark of the timeline is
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


@dataclass(frozen=True)
class _Started:
    """A call whose result has not come yet: when it started, the place
    of its event, its tool, its first line and why Claude made it."""

    began: float
    place: int
    tool: str
    line: str
    why: str


@dataclass
class Timeline:
    """The timeline of a trace and what each tool took, see the module,
    made as its events are gone through once (see add)."""

    first: float | None = None
    last: float | None = None
    calls: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    net: list[dict] = field(default_factory=list)
    marks: list[dict] = field(default_factory=list)
    counted: dict[str, int] = field(
        default_factory=lambda: {"calls": 0, "steps": 0, "net": 0, "marks": 0}
    )
    tools: dict[str, _Tool] = field(default_factory=dict)
    slowest: list[Slow] = field(default_factory=list)
    # The calls whose result has not come, by their number
    running: dict[str, _Started] = field(default_factory=dict)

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
            self._tick("steps", {"t": when, "lane": agent_of(event.link)})
        elif starts_turn(event):
            self._mark(place, event, PROMPT)
        elif event.kind is Kind.COMPACT:
            self._mark(place, event, COMPACT)
        elif event.kind is Kind.API:
            self._mark(place, event, API)
        elif (
            event.kind is Kind.CONTEXT
            and event.who is Who.USER
            and event.fields.get("kind") == INTERRUPTED
        ):
            self._mark(place, event, STOPPED)

    def _tick(self, kind: str, said: dict) -> None:
        self.counted[kind] += 1
        listed = getattr(self, kind)
        if len(listed) < MOST_TICKS:
            listed.append(said)

    def _mark(self, place: int, event: Event, kind: str) -> None:
        self._tick("marks", {"t": event.when, "kind": kind, "i": place})

    def _connection(self, place: int, event: Event) -> None:
        values = event.fields
        name = (
            asked_for(values)
            if proxy_request(event)
            else values.get("name") or values.get("address")
        )
        self._tick(
            "net",
            {
                "t": event.when,
                "host": line_of(name),
                "failed": event.wrong > Wrong.NO,
                "i": place,
                "link": event.link,
            },
        )

    def _call(self, place: int, event: Event) -> None:
        """A call, or its result told apart from it: drawn once its
        result comes, from when it started."""
        values = event.fields
        stage = values.get("stage")
        tool = line_of(values.get("tool")) or event.what
        if stage != Stage.RESULT:
            self._tool(tool, event.what).calls += 1
        if stage == Stage.CALL:
            self.running[event.link] = _Started(
                event.when,
                place,
                tool,
                line_of(event.lines[0] if event.lines else ""),
                why_of(event),
            )
            return
        seconds = took_of(values.get("seconds"))
        started = self.running.pop(event.link, None)
        if started is not None:
            seconds = seconds or max(0.0, event.when - started.began)
        elif stage == Stage.RESULT:
            # Of a result whose call is not in the trace, it ran up to it
            started = _Started(event.when - seconds, place, tool, "", "")
            self._tool(tool, event.what)
        else:
            started = _Started(
                event.when,
                place,
                tool,
                line_of(event.lines[0] if event.lines else ""),
                why_of(event),
            )
        self._ran(event.link, started, seconds, values.get("failed") is True)

    def _tool(self, name: str, what: str) -> _Tool:
        found = self.tools.get(name)
        if found is None:
            found = self.tools[name] = _Tool(what)
        return found

    def _ran(
        self,
        link: str,
        started: _Started,
        seconds: float,
        failed: bool,
        running: bool = False,
    ) -> None:
        """A call that ran so long from when it started, and how it ended."""
        tool = self.tools[started.tool]
        tool.failed += failed
        tool.seconds += seconds
        tool.longest = max(tool.longest, seconds)
        if seconds > 0:
            self._slow(
                Slow(
                    seconds,
                    link,
                    started.place,
                    started.tool,
                    started.line,
                    started.why,
                    failed,
                )
            )
        self.counted["calls"] += 1
        if len(self.calls) < MOST_SPANS:
            self.calls.append(
                {
                    "t": started.began,
                    "seconds": seconds,
                    "tool": started.tool,
                    "lane": agent_of(link),
                    "failed": failed,
                    "running": running,
                    "i": started.place,
                    "link": link,
                    "line": started.line,
                }
            )

    def ended(self) -> None:
        """The trace's events have all been added: a call whose result
        has not come ran until the last of them, and is said to run on."""
        last = self.last if self.last is not None else 0.0
        for link, started in self.running.items():
            self._ran(link, started, max(0.0, last - started.began), False, True)
        self.running.clear()
        self.calls.sort(key=lambda call: call["t"])

    def _slow(self, slow: Slow) -> None:
        """A call that took some time, kept while among the slowest."""
        if len(self.slowest) < SLOWEST:
            heapq.heappush(self.slowest, slow)
        else:
            heapq.heappushpop(self.slowest, slow)

    def said(self) -> dict:
        """The timeline, see the module, once ended."""
        return {
            "start": self.first,
            "end": self.last,
            "calls": self.calls,
            "steps": self.steps,
            "net": self.net,
            "marks": self.marks,
            "counted": dict(self.counted),
        }

    def timed(self) -> dict:
        """What the calls of each tool took, those that took the longest
        first, and the slowest calls of all, the slowest first, once
        ended."""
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
