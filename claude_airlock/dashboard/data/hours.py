"""What a conversation did by the quarter of an hour it did it in, for the
history of every project (see history.py): how long Claude worked, the
prompts it was given, the calls it made and those that failed, and what
its steps used by the model that took them. With what one token read
anew cost, of a conversation whose cost Claude Code says, which prices
what a quarter used and what the cache saved it.

Kept with the figures of the conversation (see FiguresMade of
figures.py), by the quarter of an hour since the epoch, which every time
zone's offset from UTC is a whole number of: a page sums them into the
hours and the days of its own.

Claude works from a prompt to the last thing it did before the next
one: a step of the model or the result of a call. A subagent works from
each message it is sent, its task or one sent to it later, to the last
thing it did before the next. What Claude Code writes in between (what
the session cost, a title) is no work, nor is the time a turn waited
for the next prompt.
Every value is the session's own word, as the rest of its transcript,
and a line it dated out of the order of the lines ahead of it (see
written_order of entries.py) is placed where those put it."""

from __future__ import annotations

import math
import operator
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from ...events import flat
from ...report.brief import PREVIEW_WIDTH
from ...report.transcripts.entries import (
    Dated,
    content_blocks,
    interrupt_of,
    is_prompt,
    is_told,
    model_of,
    step_tokens,
    step_usage,
    written_order,
)
from ...report.transcripts.kinds import Block, Entry
from ..trace.sections.turns import PRICES

# Seconds a slot of the hours is: a quarter of an hour
SLOT = 900
# The most slots kept of a conversation, the latest: 90 days of work
# every quarter of an hour, for a session that dates its lines as it
# likes to cost no more than that to keep
MOST_SLOTS = 90 * 96
# The most models a conversation's steps are kept apart by, the first it
# named: the steps of any other are kept as OTHER_MODEL's
MOST_MODELS = 8
OTHER_MODEL = "other"


class Work(NamedTuple):
    """What a conversation did in a slot: how long Claude worked, in
    seconds, the prompts it was given, the calls it made and the results
    that said a call failed."""

    worked: float = 0.0
    prompts: int = 0
    calls: int = 0
    failed: int = 0


class Used(NamedTuple):
    """What the steps of one model used in a slot, as the API counted it:
    how many steps, the tokens they wrote, and those they read, as read
    anew, put in the cache and read from it."""

    steps: int = 0
    out: int = 0
    new: int = 0
    written: int = 0
    from_cache: int = 0

    @property
    def priced(self) -> float:
        """What these tokens cost, in tokens read anew, see Prices of
        turns.py."""
        return PRICES.of(
            {
                "input_tokens": self.new,
                "cache_creation_input_tokens": self.written,
                "cache_read_input_tokens": self.from_cache,
                "output_tokens": self.out,
            }
        )

    @property
    def saved(self) -> float:
        """What the cache saved these steps, in tokens read anew: what
        those read from it would have cost read anew, less what putting
        them in it cost over that."""
        return (1 - PRICES.from_cache) * self.from_cache - (
            PRICES.cached - 1
        ) * self.written


@dataclass(frozen=True)
class Hours:
    """What a conversation did by the slot it did it in (see the module):
    what one token read anew cost, none where Claude Code does not say
    what the conversation cost, the work of each slot, and what each
    model's steps used in it, by the slot and the model."""

    per_priced: float | None = None
    work: Mapping[int, Work] = field(default_factory=dict)
    used: Mapping[tuple[int, str], Used] = field(default_factory=dict)

    def as_json(self) -> dict:
        """As the launcher notes it, see read: each slot by its number
        since the epoch."""
        return {
            "per_priced": self.per_priced,
            "work": [[slot, *work] for slot, work in self.work.items()],
            "used": [[slot, model, *used] for (slot, model), used in self.used.items()],
        }

    @classmethod
    def read(cls, noted: object) -> Hours | None:
        """What as_json noted, none for anything else."""
        if not isinstance(noted, dict):
            return None
        per_priced = noted.get("per_priced")
        if per_priced is not None and not _amount(per_priced):
            return None
        work = _rows(noted.get("work"), 5)
        used = _rows(noted.get("used"), 7)
        if work is None or used is None:
            return None
        works: dict[int, Work] = {}
        for slot, worked, *counts in work:
            if not _slot(slot) or not _amount(worked) or not all(map(_count, counts)):
                return None
            works[slot] = Work(float(worked), *counts)
        uses: dict[tuple[int, str], Used] = {}
        for slot, model, *counts in used:
            if not _slot(slot) or not isinstance(model, str) or not model:
                return None
            if not all(map(_count, counts)):
                return None
            uses[slot, model] = Used(*counts)
        if len(works) != len(work) or len(uses) != len(used):
            return None
        return cls(per_priced, works, uses)


def plus[Row: (Work, Used)](one: Row, other: Row) -> Row:
    """Two rows of a slot as one."""
    return type(one)(*map(operator.add, one, other))


def _rows(value: object, width: int) -> list[list] | None:
    """Rows as as_json wrote them, each a list of width values, none for
    anything else."""
    if not isinstance(value, list):
        return None
    if not all(isinstance(row, list) and len(row) == width for row in value):
        return None
    return value


def _slot(value: object) -> bool:
    return type(value) is int and value >= 0


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def _amount(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


class _Placed(NamedTuple):
    """An entry of a transcript, when it is placed (see placed), and what
    of it the hours count: the prompts of the user it gives, as the
    figures count them (see prompts of entries.py), the calls it makes
    and the results that say one failed, whether it is something Claude
    did (a step of the model, or the result of one of its calls) and
    whether it starts a turn (a prompt of the user's, one from outside
    the conversation, or a message a subagent is sent)."""

    entry: dict
    at: float
    prompts: int = 0
    calls: int = 0
    failed: int = 0
    did: bool = False
    starts: bool = False


def _read(entry: dict, at: float) -> _Placed:
    """What the hours count of an entry placed at a time, see _Placed."""
    kind = entry.get("type")
    if kind == Entry.ASSISTANT:
        blocks = content_blocks(entry)
        calls = sum(block.get("type") == Block.TOOL_USE for block in blocks)
        return _Placed(entry, at, calls=calls, did=True)
    if kind != Entry.USER:
        return _Placed(entry, at)
    blocks = content_blocks(entry)
    results = [block for block in blocks if block.get("type") == Block.TOOL_RESULT]
    failed = sum(bool(block.get("is_error")) for block in results)
    prompts = 0
    if is_prompt(entry):
        prompts = sum(
            block.get("type") == Block.TEXT
            and isinstance(block.get("text"), str)
            and interrupt_of(block) is None
            for block in blocks
        )
    sidechain = bool(entry.get("isSidechain"))
    told = is_told(entry) and not sidechain
    asked = (
        sidechain
        and not results
        and not entry.get("isMeta")
        and any(block.get("type") == Block.TEXT for block in blocks)
    )
    return _Placed(
        entry,
        at,
        prompts=prompts,
        failed=failed,
        did=bool(results),
        starts=prompts > 0 or told or asked,
    )


def placed(entries: Iterable[dict]) -> Iterator[_Placed]:
    """Each entry of a transcript that can be placed in time, at the time
    it gives where that is in order with the lines ahead of it, else at
    the latest of those (see written_order of entries.py). One without a
    time of its own is at that of the line before it."""
    for entry, dating in zip(entries, written_order(entries), strict=True):
        at = dating.when if dating.dated is Dated.IN_ORDER else dating.ahead
        if at:
            yield _read(entry, at)


def turn_spans(entries: Iterable[_Placed]) -> list[tuple[float, float]]:
    """The spans Claude worked in a transcript, its own or a subagent's:
    from each entry that starts a turn to the last thing Claude did
    before the next one, and from the first thing it did where nothing
    read before it starts one."""
    spans: list[tuple[float, float]] = []
    start: float | None = None
    end = 0.0
    for one in entries:
        if one.starts:
            if start is not None:
                spans.append((start, end))
            start = end = one.at
        elif one.did:
            if start is None:
                start = end = one.at
            end = max(end, one.at)
    if start is not None:
        spans.append((start, end))
    return spans


def merged(spans: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """Spans of time as they cover it, each moment once: subagents work
    while their turn does."""
    covered: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if covered and start <= covered[-1][1]:
            covered[-1] = (covered[-1][0], max(covered[-1][1], end))
        else:
            covered.append((start, end))
    return covered


def slot_of(at: float) -> int:
    """The slot a moment is in."""
    return int(at // SLOT)


def spread(start: float, end: float) -> Iterator[tuple[int, float]]:
    """The slots a span of time is in, each with how much of it."""
    at = start
    while at < end:
        slot = slot_of(at)
        upto = min(end, (slot + 1) * SLOT)
        yield slot, upto - at
        at = upto


class _Summing:
    """The hours of a conversation as its entries are gone through, see
    hours_of."""

    def __init__(self) -> None:
        self.work: dict[int, Work] = {}
        self.models: list[str] = []
        # Each model as a step names it, and as it is kept
        self.named: dict[str, str] = {}
        # Of each step by its id, the slot of its first entry, its model
        # and the usage its last entry says
        self.steps: dict[str, tuple[int, str, dict]] = {}

    def add(self, slot: int, work: Work) -> None:
        self.work[slot] = plus(self.work.get(slot, Work()), work)

    def model(self, entry: dict) -> str:
        """The model of a step as its slots are kept by, see MOST_MODELS."""
        named = model_of(entry)
        if named is None:
            return OTHER_MODEL
        kept = self.named.get(named)
        if kept is None:
            model = flat(named[:PREVIEW_WIDTH])
            if model not in self.models and len(self.models) < MOST_MODELS:
                self.models.append(model)
            kept = self.named[named] = model if model in self.models else OTHER_MODEL
        return kept

    def took(self, one: _Placed) -> None:
        """What an entry adds: its prompts, calls and failures, and the
        step of the model it is of, each step in the slot of its first
        entry with the usage of its last, as figures count it (see
        tokens_used of summary.py)."""
        slot = slot_of(one.at)
        if one.prompts or one.calls or one.failed:
            self.add(slot, Work(0.0, one.prompts, one.calls, one.failed))
        step = step_usage(one.entry) if one.did else None
        if step is None:
            return
        name, usage = step
        first = self.steps.get(name)
        if first is None:
            self.steps[name] = (slot, self.model(one.entry), usage)
        else:
            self.steps[name] = (first[0], first[1], usage)

    def used(self) -> dict[tuple[int, str], Used]:
        used: dict[tuple[int, str], Used] = {}
        for slot, model, usage in self.steps.values():
            tokens = step_tokens(usage)
            step = Used(
                1,
                tokens["output_tokens"],
                tokens["input_tokens"],
                tokens["cache_creation_input_tokens"],
                tokens["cache_read_input_tokens"],
            )
            used[slot, model] = plus(used.get((slot, model), Used()), step)
        return used


def hours_of(
    own: Sequence[dict] | None, subagents: Sequence[Sequence[dict]], cost: float | None
) -> Hours:
    """The hours of a conversation (see Hours), of the entries of its own
    transcript and of each of its subagents', none of its own for one
    not read, and what Claude Code says it cost."""
    summing = _Summing()
    own_placed = list(placed(own or []))
    spans = turn_spans(own_placed)
    for one in own_placed:
        summing.took(one)
    for entries in subagents:
        theirs = list(placed(entries))
        for one in theirs:
            summing.took(one)
        spans.extend(turn_spans(theirs))
    for start, end in merged(spans):
        for slot, seconds in spread(start, end):
            summing.add(slot, Work(seconds))
    used = summing.used()
    priced = sum(one.priced for one in used.values())
    per_priced = cost / priced if cost is not None and priced > 0 else None
    least = _least_kept([*summing.work, *(slot for slot, _ in used)])
    work = {slot: summing.work[slot] for slot in sorted(summing.work) if slot >= least}
    kept = {key: used[key] for key in sorted(used) if key[0] >= least}
    return Hours(per_priced, work, kept)


def _least_kept(slots: Iterable[int]) -> int:
    """The earliest of the latest MOST_SLOTS slots, see MOST_SLOTS."""
    kept = sorted(set(slots))[-MOST_SLOTS:]
    return kept[0] if kept else 0
