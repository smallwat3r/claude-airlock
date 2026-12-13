"""The turns of a conversation as its view says them (see views.py), worked
out of the events of its trace as they are gone through once. A turn runs
from a prompt to the next one, and is said by:

  - its prompt, and when Claude last did something in it, so how long it
    worked, then how long it waited for the next prompt
  - where that time went: the calls of Claude's own running, the rest
    the model's (its thinking and writing between them, and Claude Code's
    own work), the time of each tool's calls, and its slowest calls
  - what it called and how many of those failed, the subagents it
    started, what its steps used and the context at its largest, its
    share of what the session cost, its compactions, what went wrong,
    and whether the user stopped it
  - the files it changed and the hosts its calls reached
  - what Claude answered last, the start of it (see excerpt)

A page asks for them apart from the trace (see Dashboard.turns of api.py),
with the context over them all (see context.py), and for the events of
one by turn:N, which its places say (see first and end)."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

from ..events import Event, Kind, Stage, Who, Wrong, clean, flat
from ..report.brief import PREVIEW_WIDTH, TALK_LINES
from ..report.records.net_events import opens_connection
from ..report.transcripts.calls import file_path
from ..report.transcripts.entries import INPUT_TOKENS
from ..report.transcripts.numbers import SUBAGENT_FIELD, agent_of
from ..report.transcripts.outcomes import FILE_TOOLS
from ..report.transcripts.told import INTERRUPTED
from .context import Context
from .ties import why_of

# The most turns said, the first ones: a conversation can have any number
# of prompts, and each is said whole
MOST_TURNS = 1000
# Of each turn, the most of its slowest calls, of the tools its calls took
# the longest in, of the files it changed and of the hosts it reached
# that are named: the others are counted
SLOWEST = 3
MOST_TOOLS = 6
MOST_FILES = 10
MOST_HOSTS = 6
# Of what Claude or a subagent said, the most of a line shown: a
# subagent's answer is often one paragraph, which the width of a preview
# cuts to a sentence
SAID_WIDTH = 600


@dataclass(frozen=True)
class Prices:
    """What a token of each kind a step used costs against one it read
    anew, as the API prices them for every Claude model: one it wrote,
    one it put in the cache, one it read from the cache. A turn's share
    of what the session cost is by what its steps used, so priced."""

    out: float = 5.0
    cached: float = 1.25
    from_cache: float = 0.1

    def of(self, used: dict) -> float:
        """What the tokens a step used cost, in tokens read anew."""
        return (
            _count(used.get("input_tokens"))
            + self.cached * _count(used.get("cache_creation_input_tokens"))
            + self.from_cache * _count(used.get("cache_read_input_tokens"))
            + self.out * _count(used.get("output_tokens"))
        )


PRICES = Prices()


def _count(value: object) -> int:
    """A count a step says, none of what is no count."""
    return value if type(value) is int and value >= 0 else 0


def took_of(value: object) -> float:
    """How long a call took, as its result says, nothing of what is no
    time."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) and value > 0 else 0.0


def line_of(value: object) -> str:
    """Text the session gave, on one line and cut to the width of a
    preview."""
    return flat(value)[:PREVIEW_WIDTH] if isinstance(value, str) else ""


def _said_line(line: str) -> str:
    return line if len(line) <= SAID_WIDTH else line[:SAID_WIDTH] + "..."


def excerpt(text: object, place: int) -> dict | None:
    """What Claude or a subagent said, in short: its first lines that say
    something, and its last where there are more, where an answer most
    often ends on what was left undone, each cut to SAID_WIDTH, how many
    between them are left out, and the place of its event, where all of
    it is. None of what says nothing."""
    if not isinstance(text, str):
        return None
    lines = [line.strip() for line in clean(text).splitlines() if line.strip()]
    if not lines:
        return None
    first, rest = lines[:TALK_LINES], lines[TALK_LINES:]
    return {
        "lines": [_said_line(line) for line in first],
        "more": max(0, len(rest) - 1),
        "last": _said_line(rest[-1]) if rest else None,
        "i": place,
    }


def covered(spans: list[tuple[float, float]]) -> float:
    """How long some spans of time cover in all, each moment once: calls
    that ran side by side took the time once."""
    total = 0.0
    end = -math.inf
    for start, stop in sorted(spans):
        if stop <= end:
            continue
        total += stop - max(start, end)
        end = stop
    return total


@dataclass(order=True, frozen=True)
class Slow:
    """A call among the slowest of a turn: how long it took, its number
    and the place of its event, its tool, its first line, why Claude made
    it, and whether it failed."""

    seconds: float
    link: str = field(compare=False)
    place: int = field(compare=False)
    tool: str = field(compare=False)
    line: str = field(compare=False)
    why: str = field(compare=False)
    failed: bool = field(compare=False)

    def said(self) -> dict:
        return {
            "seconds": self.seconds,
            "link": self.link,
            "i": self.place,
            "tool": self.tool,
            "line": self.line,
            "why": self.why,
            "failed": self.failed,
        }


@dataclass
class Turn:
    """A turn, as its events tell it, see the module."""

    number: int
    # The places of its prompt's event and of the first event past it,
    # its end once the next turn starts
    first: int
    start: float
    prompt: str
    outside: bool
    end: int = 0
    # When Claude last did something in it, a call lasting until its result
    worked: float = 0.0
    calls: int = 0
    failed: int = 0
    agents: set[str] = field(default_factory=set)
    steps: int = 0
    tokens_out: int = 0
    tokens_in: int = 0
    tokens_new: int = 0
    thinking: int = 0
    # What its steps used cost, see Prices
    priced: float = 0.0
    context: int = 0
    compactions: int = 0
    wrong: int = 0
    interrupted: bool = False
    # The spans of time Claude's own calls ran, each tool's time, and the
    # calls whose result has not come, by their number, from when
    spans: list[tuple[float, float]] = field(default_factory=list)
    tools: dict[str, float] = field(default_factory=dict)
    running: dict[str, float] = field(default_factory=dict)
    slowest: list[Slow] = field(default_factory=list)
    files: dict[str, None] = field(default_factory=dict)
    connections: int = 0
    hosts: dict[str, None] = field(default_factory=dict)
    # What Claude answered last, and the place of its event
    answer: object = None
    answered: int | None = None

    def __post_init__(self) -> None:
        self.worked = self.start

    def add(self, place: int, event: Event) -> None:
        """One of its events, at its place in the trace."""
        self.wrong += event.wrong > Wrong.NO
        if event.who is Who.SANDBOX:
            self._recorded(event)
            return
        values = event.fields
        if event.kind is Kind.CONTEXT and values.get("kind") == INTERRUPTED:
            self.interrupted |= event.who is Who.USER
        if event.who is Who.USER:
            return
        self.worked = max(self.worked, event.when)
        if event.call:
            self._call(place, event)
        elif event.kind is Kind.STEP:
            self._step(event)
        elif event.kind is Kind.COMPACT:
            self.compactions += 1
        elif event.kind is Kind.REPLY and event.who is Who.CLAUDE:
            self.answer, self.answered = values.get("text"), place

    def _recorded(self, event: Event) -> None:
        """What the launcher recorded: of the connections, those a call of
        the turn made."""
        values = event.fields
        if event.kind is not Kind.NET or not values.get("during"):
            return
        if not opens_connection(event):
            return
        self.connections += 1
        name = values.get("name") or values.get("address")
        if isinstance(name, str) and len(self.hosts) < MOST_HOSTS:
            self.hosts[line_of(name)] = None

    def _step(self, event: Event) -> None:
        values = event.fields
        read = sum(_count(values.get(key)) for key in INPUT_TOKENS)
        self.steps += 1
        self.tokens_out += _count(values.get("output_tokens"))
        self.tokens_in += read
        self.tokens_new += max(0, read - _count(values.get("cache_read_input_tokens")))
        self.thinking += _count(values.get("thinking_tokens"))
        self.priced += PRICES.of(values)
        if event.who is Who.CLAUDE:
            self.context = max(self.context, read)

    def _call(self, place: int, event: Event) -> None:
        """A call, or the result of one told apart from it: counted once,
        its time Claude's own where it is not a subagent's."""
        values = event.fields
        stage = values.get("stage")
        if stage != Stage.RESULT:
            self.calls += 1
            started = values.get(SUBAGENT_FIELD)
            if isinstance(started, str) and agent_of(started) == started:
                self.agents.add(started)
            self._changed(values)
        self.failed += values.get("failed") is True
        if stage == Stage.CALL:
            self.running[event.link] = event.when
            return
        seconds = took_of(values.get("seconds"))
        began = self.running.pop(event.link, event.when)
        if stage == Stage.RESULT:
            seconds = seconds or max(0.0, event.when - began)
        ended = began + seconds
        self.worked = max(self.worked, ended)
        tool = line_of(values.get("tool")) or event.what
        if event.who is Who.CLAUDE:
            self.spans.append((began, ended))
            self.tools[tool] = self.tools.get(tool, 0.0) + seconds
        slow = Slow(
            seconds,
            event.link,
            place,
            tool,
            line_of(event.lines[0] if event.lines else ""),
            why_of(event),
            values.get("failed") is True,
        )
        if len(self.slowest) < SLOWEST:
            heapq.heappush(self.slowest, slow)
        else:
            heapq.heappushpop(self.slowest, slow)

    def _changed(self, values: dict) -> None:
        asked = values.get("input")
        if values.get("tool") not in FILE_TOOLS or not isinstance(asked, dict):
            return
        path = file_path(asked)
        if path is not None:
            self.files[line_of(path)] = None

    def ended(self, end: int, until: float | None) -> None:
        """Its events end before the place given. A call whose result has
        not come ran until the last of the trace, until."""
        self.end = end
        last = max(self.worked, until if until is not None else self.worked)
        for link, began in self.running.items():
            if not agent_of(link):
                self.spans.append((began, last))
            self.worked = last

    def said(self, next_start: float | None, per_priced: float | None) -> dict:
        """What it is, see the module: its cost by what a token read anew
        cost, per_priced, none where the session's cost is not known."""
        took = max(0.0, self.worked - self.start)
        tools = min(took, covered(self.spans))
        files = list(self.files)
        waited = None if next_start is None else max(0.0, next_start - self.worked)
        return {
            "n": self.number,
            "first": self.first,
            "end": self.end,
            "start": self.start,
            "prompt": self.prompt,
            "outside": self.outside,
            "took": took,
            "tools": tools,
            "model": took - tools,
            "waited": waited,
            "running": bool(self.running),
            "interrupted": self.interrupted,
            "calls": self.calls,
            "failed": self.failed,
            "agents": len(self.agents),
            "by_tool": dict(
                sorted(self.tools.items(), key=lambda item: -item[1])[:MOST_TOOLS]
            ),
            "slowest": [one.said() for one in sorted(self.slowest, reverse=True)],
            "tokens": {
                "out": self.tokens_out,
                "in": self.tokens_in,
                "new": self.tokens_new,
                "thinking": self.thinking,
                "steps": self.steps,
                "context": self.context,
            },
            "cost": None if per_priced is None else self.priced * per_priced,
            "compactions": self.compactions,
            "wrong": self.wrong,
            "files": files[:MOST_FILES],
            "more_files": max(0, len(files) - MOST_FILES),
            "connections": self.connections,
            "hosts": list(self.hosts),
            "answer": (
                None if self.answered is None else excerpt(self.answer, self.answered)
            ),
        }


def starts_turn(event: Event) -> bool:
    """A prompt of the user's, or one that came from outside the session
    in their place: a subagent's, or the summary of a compaction, is no
    turn of the conversation's."""
    return event.kind is Kind.PROMPT and event.who is Who.USER


@dataclass
class Turns:
    """The turns of a trace, as its events are gone through in the order
    they happened, see add."""

    turns: list[Turn] = field(default_factory=list)
    more: int = 0
    last: float | None = None
    # When the first turn not said started, which the last said waited for
    cut: float | None = None
    context: Context = field(default_factory=Context)
    # What the steps of no turn said used cost, see Prices: those before
    # the first prompt and of the turns past MOST_TURNS
    priced_else: float = 0.0

    def add(self, place: int, event: Event) -> None:
        """An event at its place in the trace: one that starts a turn, or
        one of the turn it is in. Those before the first prompt are of
        none."""
        self.last = event.when if self.last is None else max(self.last, event.when)
        self.context.add(event)
        said = bool(self.turns) and not self.more
        if event.kind is Kind.STEP and not said and not starts_turn(event):
            self.priced_else += PRICES.of(event.fields)
        if starts_turn(event):
            if self.turns and not self.more:
                self.turns[-1].ended(place, None)
            if len(self.turns) >= MOST_TURNS:
                self.cut = event.when if self.cut is None else self.cut
                self.more += 1
                return
            first_line = event.lines[0] if event.lines else ""
            outside = event.fields.get("not_from_you") is True
            self.turns.append(
                Turn(
                    len(self.turns) + 1, place, event.when, line_of(first_line), outside
                )
            )
            return
        if self.turns and not self.more:
            self.turns[-1].add(place, event)

    def said(self, events: int, cost: float | None = None) -> dict:
        """The turns, the last ending with the trace's events, how many
        more there were, and what they all come to. Each with its share
        of what the session cost, where that is known, by what its steps
        used, see Prices."""
        if self.turns and not self.more:
            self.turns[-1].ended(events, self.last)
        following = [turn.start for turn in self.turns[1:]]
        nexts: list[float | None] = [*following, self.cut] if self.turns else []
        priced = self.priced_else + sum(turn.priced for turn in self.turns)
        per_priced = cost / priced if cost is not None and priced > 0 else None
        said = [
            turn.said(after, per_priced)
            for turn, after in zip(self.turns, nexts, strict=True)
        ]
        return {
            "turns": said,
            "more": self.more,
            "took": sum(one["took"] for one in said),
            "tools": sum(one["tools"] for one in said),
            "model": sum(one["model"] for one in said),
            "waited": sum(one["waited"] or 0.0 for one in said),
            "context": self.context.said(),
        }
