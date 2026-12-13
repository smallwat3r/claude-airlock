"""The subagents of a conversation as its view says them (see views.py),
worked out of the events of its trace as they are gone through once: each
by the number the trace gives it (a3, see numbers.py), with the call that
started it, the kind of agent that call asked for and what it said the
agent was for, when the subagent started something first and ended
something last, what it did: its events, its calls and how many of
them failed, what went wrong, and what its steps used, and the start of
what it answered last, as the result of a call that started it says."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..events import Event, Kind, Stage, Wrong, flat
from ..report.transcripts.entries import INPUT_TOKENS
from ..report.transcripts.numbers import SUBAGENT_FIELD, agent_of
from ..report.transcripts.outcomes import AGENT_TOOLS, subagent_answer
from .turns import excerpt

# Of what the call that started a subagent says of it, the most shown: a
# kind of agent is a name, what it is for a line
KIND_WIDTH = 80
DESCRIPTION_WIDTH = 200
# The number of a subagent, which its agents are said in the order of
_NUMBER = re.compile(r"a([0-9]{1,12})")


def _count(value: object) -> int:
    """A count a step says, none of what is no count."""
    return value if type(value) is int and value >= 0 else 0


def _took(value: object) -> float:
    """How long a call took, as its result says, nothing of what is no
    time."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) and value > 0 else 0.0


def _said(value: object, most: int) -> str:
    """Text the session gave, on one line and cut to so much."""
    return flat(value)[:most] if isinstance(value, str) else ""


@dataclass
class Agent:
    """A subagent, as its events tell it."""

    link: str
    # The number of the call that started it, or spoke to it first, and
    # the place of that call's event
    call: str = ""
    place: int | None = None
    kind: str = ""
    description: str = ""
    first: float | None = None
    last: float | None = None
    events: int = 0
    calls: int = 0
    failed: int = 0
    wrong: int = 0
    steps: int = 0
    tokens_out: int = 0
    tokens_in: int = 0
    # What it answered last, as the result of a call that started it says,
    # and the place of that result's event
    answer: str = ""
    answered: int | None = None

    def started_by(self, place: int, event: Event) -> None:
        """Take what the call that names it says of it: the first that
        does, and of the others what that one did not say. And what it
        answered, of the last that started it: a message sent to it is
        answered by its being sent."""
        values = event.fields
        if not self.call:
            self.call, self.place = event.link, place
        given = values.get("input")
        given = given if isinstance(given, dict) else {}
        self.kind = self.kind or _said(given.get("subagent_type"), KIND_WIDTH)
        self.description = self.description or _said(
            given.get("description"), DESCRIPTION_WIDTH
        )
        output = values.get("output")
        if values.get("tool") in AGENT_TOOLS and isinstance(output, str):
            self.answer, self.answered = subagent_answer(output), place

    def did(self, event: Event) -> None:
        """Count one of its own events, a call of a trace read whole as
        lasting until its result."""
        values = event.fields
        ended = event.when + _took(values.get("seconds"))
        self.events += 1
        self.first = event.when if self.first is None else min(self.first, event.when)
        self.last = ended if self.last is None else max(self.last, ended)
        self.wrong += event.wrong > Wrong.NO
        if event.call and "." in event.link:
            # A result told apart from its call is no call of its own, but
            # says how it ended, which the call then does not
            self.calls += values.get("stage") != Stage.RESULT
            self.failed += values.get("failed") is True
        elif event.kind is Kind.STEP:
            self.steps += 1
            self.tokens_out += _count(values.get("output_tokens"))
            self.tokens_in += sum(_count(values.get(key)) for key in INPUT_TOKENS)

    def said(self) -> dict:
        return {
            "link": self.link,
            "call": self.call,
            "i": self.place,
            "kind": self.kind,
            "description": self.description,
            "first": self.first,
            "last": self.last,
            "events": self.events,
            "calls": self.calls,
            "failed": self.failed,
            "wrong": self.wrong,
            "tokens": {
                "out": self.tokens_out,
                "in": self.tokens_in,
                "steps": self.steps,
            },
            "answer": (
                None if self.answered is None else excerpt(self.answer, self.answered)
            ),
        }


@dataclass
class Agents:
    """The subagents of a trace, by their numbers, as its events are gone
    through in the order they happened, see add."""

    agents: dict[str, Agent] = field(default_factory=dict)

    def _of(self, link: str) -> Agent:
        found = self.agents.get(link)
        if found is None:
            found = self.agents[link] = Agent(link)
        return found

    def add(self, place: int, event: Event) -> None:
        """An event at its place in the trace: one of a subagent, or a
        call that started one or spoke to it."""
        started = event.fields.get(SUBAGENT_FIELD) if event.call else None
        if isinstance(started, str) and agent_of(started) == started:
            self._of(started).started_by(place, event)
        agent = agent_of(event.link)
        if agent:
            self._of(agent).did(event)

    def said(self) -> list[dict]:
        """Each subagent in the order of its number, of those it has
        events of."""
        done = [one for one in self.agents.values() if one.events]
        return [one.said() for one in sorted(done, key=_number_of)]


def _number_of(agent: Agent) -> int:
    found = _NUMBER.fullmatch(agent.link)
    return int(found[1]) if found else 0
