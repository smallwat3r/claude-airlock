"""The numbers that tie the events of the transcripts of a session to
one another in a trace that reads them whole, the ones following the
session gives them (see Walk), so that a trace reads as the chat showed
the session:

  - Each call of a tool and its result have the number of the call, in
    the order the calls of its transcript were issued (7). Those of a
    subagent have the number of the subagent ahead of it (a3.7), and its
    other events that number alone (a3).
  - The subagents are numbered in the order each did something first,
    as following the session numbers each when it first reads of it.
  - A call that started a subagent, or spoke to one, says which by its
    number, see SUBAGENT_FIELD.

They tie events together and are no more than that, as the numbers of
the connections are, see links.py."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ...events import Event, Stage
from .kinds import Block
from .outcomes import SUBAGENT_ID_FIELD

# The value of a call that says which subagent it started or spoke to,
# by its number (a3), and what its first line says it with
SUBAGENT_FIELD = "subagent"
SUBAGENT_NOTE = "subagent: "
# A link of a subagent's, its own (a3) or one of its calls' (a3.7), with
# that of the subagent first
_OF_AGENT = re.compile(r"(a[0-9]{1,12})(?:\.[0-9]{1,12})?")


def agent_of(link: str) -> str:
    """The subagent a link is of (a3 of a3 and of a3.7), empty for a
    link of none."""
    found = _OF_AGENT.fullmatch(link)
    return found[1] if found else ""


@dataclass(frozen=True)
class Subagent:
    """The events of the transcript of one subagent of a session, with
    the id Claude Code gives the subagent, see subagent_id."""

    id: str
    events: Sequence[Event]


def numbered(own: Sequence[Event], subagents: Sequence[Subagent]) -> None:
    """Tie the events of a session's transcript and of those of its
    subagents to one another, see the module. Of two subagents under the
    same id, a call that names it is tied to the first numbered."""
    agents = _agents_numbered(subagents)
    _calls_numbered(own, "")
    by_id: dict[str, str] = {}
    for subagent, agent in zip(subagents, agents, strict=True):
        _calls_numbered(subagent.events, agent)
        if agent:
            by_id.setdefault(subagent.id, agent)
    for events in (own, *(subagent.events for subagent in subagents)):
        for event in events:
            _tie_subagent(event, by_id)


def _agents_numbered(subagents: Sequence[Subagent]) -> list[str]:
    """What the events of each subagent are tied by (a3), in the order
    each did something first, those listed first first of those that did
    so at once. Empty for one that did nothing."""
    firsts = [
        (min(event.when for event in subagent.events), at)
        for at, subagent in enumerate(subagents)
        if subagent.events
    ]
    agents = [""] * len(subagents)
    for number, (_, at) in enumerate(sorted(firsts), 1):
        agents[at] = f"a{number}"
    return agents


def _calls_numbered(events: Sequence[Event], agent: str) -> None:
    """Number the calls of a transcript in the order they were issued,
    of a subagent after its number, and tie to each the result told
    apart from it, by its id: its other events are tied by the number of
    its subagent alone, those of the session's own by nothing. Of two
    calls under one id, a result is tied to the later."""
    calls: dict[str, str] = {}
    count = 0
    # Stable, so the events of the same time keep the order of the walk
    for event in sorted(events, key=lambda event: event.when):
        if _is_numbered(event):
            count += 1
            event.link = f"{agent}.{count}" if agent else str(count)
            calls[event.fields["id"]] = event.link
    for event in events:
        if event.link:
            continue
        said = event.fields.get("id") if event.call else None
        event.link = calls.get(said, agent) if isinstance(said, str) else agent


def _is_numbered(event: Event) -> bool:
    """Whether an event is a call that is numbered, as following numbers
    them: not the result of one told apart from it, nor a file handed to
    a container of Anthropic's, which is told as a call that has none."""
    fields = event.fields
    return (
        event.call
        and isinstance(fields.get("id"), str)
        and fields.get("stage") != Stage.RESULT
        and fields.get("tool") != Block.CONTAINER_UPLOAD
    )


def _tie_subagent(event: Event, by_id: dict[str, str]) -> None:
    """Say of a call which subagent it started or spoke to, by its
    number, where its result names one that is numbered."""
    said = event.fields.get(SUBAGENT_ID_FIELD) if event.call else None
    agent = by_id.get(said) if isinstance(said, str) else None
    if agent is None:
        return
    event.fields[SUBAGENT_FIELD] = agent
    event.notes.append(SUBAGENT_NOTE + agent)
