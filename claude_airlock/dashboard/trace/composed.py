"""What a conversation changed in a file, all its changes as one diff: a
line added by one call and rewritten by the next is one line added, and
one put back as it was is no change.

Each call that changed a file is a step (see Step), the first knowing
nothing of the file but the lines its diff holds. A diff is composed with
those before it: where its lines are is told by the file as they left it,
so each is placed among the lines known so far, those between them known
only by how many they are. The file itself is never read: a review is of
what the session did, whatever became of the file since.

What Claude Code notes says a file changed, not that nothing else did. A
diff whose lines are not those known where it says they are tells that
something else changed the file since, and one of a call of a subagent
says no line it is at, only what it replaced. So a file has parts (see
Part): in each, every step goes on from the one before it, and the next
one starts where that cannot be told.

Every text here is the session's to write, and is shown as it is."""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from ...budget import Budget
from ...report.transcripts.calls import Sides, TooAlike

# How a line of a diff starts: the same on both sides, only on the new
# one, only on the old one
SAME, ADDED, REMOVED = " ", "+", "-"
# The lines around a change that a hunk shows
CONTEXT = 3
# The most lines of a file that are held as it is composed, and the most
# steps comparing two sides of it takes: past the first the rest is left
# out and said, past the second the two sides are shown whole
MOST_ROWS = 20_000
COMPARED_STEPS = 400_000
COMPARED_SECONDS = 2.0
# The line that says where a hunk is, as _hunk_lines of outcomes.py
# writes it
HUNK_HEAD = re.compile(r"@@ -(\d+),(\d+) \+\d+,\d+ @@")
BLANKS = re.compile(r"\s+")


class How(enum.StrEnum):
    """What a step says of what it changed."""

    # The hunks of a diff of the file
    PATCH = "patch"
    # The file whole, one that was not there
    MADE = "made"
    # The file whole, in the place of what it held
    REWRITTEN = "rewritten"
    # A text and what replaced it, not where
    SWAP = "swap"
    # That it changed, not what
    UNSEEN = "unseen"


class Hunk(NamedTuple):
    """A hunk of a diff: the line it starts at in the file as it was, and
    its lines, each with how it starts."""

    start: int
    lines: Sequence[str]


@dataclass(frozen=True)
class Step:
    """What one call changed in a file, see How."""

    how: How
    hunks: tuple[Hunk, ...] = ()
    # Of a swap, the text it replaced, and by what: every one of them, or
    # the only one there is
    old: str = ""
    new: str = ""
    every: bool = False
    # Whether the file is gone after it
    removes: bool = False
    # Whether it made the file
    makes: bool = False

    def as_json(self) -> list[object]:
        """As a view keeps it, see read."""
        hunks = [[hunk.start, list(hunk.lines)] for hunk in self.hunks]
        switches = [self.every, self.removes, self.makes]
        return [self.how.value, hunks, self.old, self.new, *switches]

    @classmethod
    def read(cls, kept: Sequence) -> Step:
        """What as_json wrote."""
        how, hunks, old, new, every, removes, makes = kept
        read = tuple(Hunk(start, lines) for start, lines in hunks)
        return cls(How(how), read, old, new, every, removes, makes)


def hunks_read(diff: Iterable[str]) -> tuple[Hunk, ...]:
    """The hunks of a diff as the outcome of a call holds it (see
    ChangedFile and Patch of outcomes.py). What is no line of one is
    passed over, as the word that a file ends in no line break is."""
    hunks: list[tuple[int, list[str]]] = []
    for line in diff:
        head = HUNK_HEAD.fullmatch(line)
        if head is not None:
            hunks.append((max(int(head[1]), 1), []))
        elif hunks and line[:1] in (SAME, ADDED, REMOVED):
            # A break within a line is one a terminal would make of it
            hunks[-1][1].append(line.replace("\n", " "))
    return tuple(Hunk(start, tuple(lines)) for start, lines in hunks if lines)


def lines_of(text: str) -> list[str]:
    """The lines of a file that holds a text."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


class Row(NamedTuple):
    """A line of a diff as it is composed: how it starts, what it says,
    none while that is not known, and the step that changed it, none of
    one that is the same on both sides."""

    kind: str
    text: str | None
    by: int | None = None


class Block(NamedTuple):
    """Lines of a file that are next to each other, known from one step or
    more: the first of them on the old side and on the new one, and each
    as the diff of all the steps has it."""

    old: int
    new: int
    rows: tuple[Row, ...]

    @property
    def old_end(self) -> int:
        return self.old + sum(row.kind != ADDED for row in self.rows)

    @property
    def new_end(self) -> int:
        return self.new + sum(row.kind != REMOVED for row in self.rows)

    @property
    def text(self) -> str:
        """What it holds now."""
        return "\n".join(row.text or "" for row in self.rows if row.kind != REMOVED)


class Unlike(Exception):
    """A diff whose lines are not those the steps before it left there."""


def _alike(one: str, other: str) -> bool:
    """Whether two lines are the same, but for their blanks: Claude Code
    notes the tabs a line starts with as spaces in some diffs, and as
    they are in others."""
    return one == other or BLANKS.sub("", one) == BLANKS.sub("", other)


def _around(blocks: Sequence[Block], start: int, end: int) -> list[Row]:
    """The rows of blocks next to each other from a line of the new side
    up to another, those between them not known."""
    rows: list[Row] = []
    at = start
    for block in blocks:
        rows += [Row(SAME, None)] * (block.new - at)
        rows += block.rows
        at = block.new_end
    return rows + [Row(SAME, None)] * (end - at)


def _laid_over(rows: Sequence[Row], skipped: int, lines: Sequence[Row]) -> list[Row]:
    """Rows with a hunk composed over them, from so many lines of their
    new side on. Unlike where it does not go on from them."""
    laid: list[Row] = []
    left = iter(rows)
    waiting: Row | None = next(left, None)
    while skipped:
        if waiting is None:
            raise Unlike
        laid.append(waiting)
        skipped -= waiting.kind != REMOVED
        waiting = next(left, None)
    for line in lines:
        while waiting is not None and waiting.kind == REMOVED:
            laid.append(waiting)
            waiting = next(left, None)
        if line.kind == ADDED:
            laid.append(line)
            continue
        if waiting is None:
            raise Unlike
        text = line.text or ""
        if waiting.text is not None and not _alike(waiting.text, text):
            raise Unlike
        known = text if waiting.text is None else waiting.text
        if line.kind == SAME:
            laid.append(waiting._replace(text=known))
        elif waiting.kind == SAME:
            laid.append(Row(REMOVED, known, line.by))
        waiting = next(left, None)
    if waiting is not None:
        laid.append(waiting)
    laid += left
    return laid


def _composed(blocks: Sequence[Block], start: int, lines: Sequence[Row]) -> list[Block]:
    """Blocks in the order of their lines, with a hunk that starts at a
    line of their new side composed with those it meets."""
    taken = sum(line.kind != ADDED for line in lines)
    end = start + taken
    before = [block for block in blocks if block.new_end < start]
    met = [block for block in blocks if block.new_end >= start and block.new <= end]
    after = [block for block in blocks if block.new_end >= start and block.new > end]
    first = min([start, *(block.new for block in met)])
    last = max([end, *(block.new_end for block in met)])
    laid = _laid_over(_around(met, first, last), start - first, lines)
    moved = before[-1].old_end - before[-1].new_end if before else 0
    shift = sum(line.kind == ADDED for line in lines) - sum(
        line.kind == REMOVED for line in lines
    )
    return [
        *before,
        Block(first + moved, first, tuple(laid)),
        *(block._replace(new=block.new + shift) for block in after),
    ]


def _swapped(old: Sequence[str], new: Sequence[str], by: int) -> list[Row]:
    """Lines replaced by others."""
    return [
        *(Row(REMOVED, line, by) for line in old),
        *(Row(ADDED, line, by) for line in new),
    ]


def _swap_in(block: Block, step: Step, by: int) -> Block | None:
    """A block with a text it holds once replaced by another, or each
    where every one is: none where it does not hold it so."""
    text, old, new = block.text, step.old, step.new
    if old not in text and old.endswith("\n") and new.endswith("\n"):
        # The last line of the block, whose break it does not hold
        old, new = old[:-1], new[:-1]
    count = text.count(old) if old else 0
    if not count or (count > 1 and not step.every):
        return None
    if step.every:
        now = text.replace(old, new)
        lines = _swapped(text.split("\n"), now.split("\n"), by)
        (swapped,) = _composed([block], block.new, lines)
        return swapped
    at = text.index(old)
    # The lines it is in, whole
    start = text.rfind("\n", 0, at) + 1
    end = text.find("\n", at + len(old))
    end = len(text) if end < 0 else end
    now = text[start:at] + new + text[at + len(old) : end]
    lines = _swapped(text[start:end].split("\n"), now.split("\n"), by)
    (swapped,) = _composed([block], block.new + text.count("\n", 0, start), lines)
    return swapped


@dataclass
class Part:
    """Steps that go on from each other: the blocks of the file they
    changed, by their lines, and those of which it is not known where
    they are (loose), in the order they came. whole: whether its one
    block is all the file holds. rewritten: whether what the file held
    before was replaced whole, unseen."""

    blocks: list[Block] = field(default_factory=list)
    loose: list[Block] = field(default_factory=list)
    whole: bool = False
    rewritten: bool = False

    @property
    def rows(self) -> int:
        return sum(len(block.rows) for block in (*self.blocks, *self.loose))

    def goes_on(self, step: Step, by: int) -> bool:
        """Compose a step with those before it, whether it goes on from
        them: as it was where it does not."""
        if step.how is How.SWAP:
            return self._swap(step, by)
        if step.how is How.PATCH:
            return self._patch(step, by)
        if step.how is How.MADE:
            return self._put(step.new, by, empty=True)
        return step.how is How.REWRITTEN and self._put(step.new, by, empty=False)

    def _patch(self, step: Step, by: int) -> bool:
        if self.loose:
            return False
        blocks = self.blocks
        try:
            # The last first: each says where it is before any is applied
            for hunk in reversed(step.hunks):
                rows = [
                    Row(line[0], line[1:], None if line[0] == SAME else by)
                    for line in hunk.lines
                ]
                blocks = _composed(blocks, hunk.start, rows)
        except Unlike:
            return False
        if self.whole and len(blocks) > 1:
            return False
        self.blocks = blocks
        # Of a file a command made or removed, all it held
        self.whole = self.whole or ((step.makes or step.removes) and len(blocks) == 1)
        return True

    def _put(self, text: str, by: int, *, empty: bool) -> bool:
        """The file whole, after steps that left it known whole: empty, of
        one that was made again."""
        if not self.whole or (empty and self.blocks and self.blocks[0].text):
            return False
        (block,) = self.blocks
        held = [row.text or "" for row in block.rows if row.kind != REMOVED]
        self.blocks = _composed([block], 1, _swapped(held, lines_of(text), by))
        return True

    def _swap(self, step: Step, by: int) -> bool:
        for places in (self.blocks, self.loose):
            for at, block in enumerate(places):
                # Every one of a file is told by all it holds alone
                told = self.whole or not step.every
                swapped = _swap_in(block, step, by) if told else None
                if swapped is None:
                    continue
                places[at] = swapped
                moved = swapped.new_end - block.new_end
                if places is self.blocks:
                    places[at + 1 :] = [
                        one._replace(new=one.new + moved) for one in places[at + 1 :]
                    ]
                return True
        if self.whole:
            return False
        rows = _swapped(step.old.split("\n"), step.new.split("\n"), by)
        self.loose.append(Block(1, 1, tuple(rows)))
        return True


def _begun(step: Step, by: int) -> Part:
    """A part that starts with a step."""
    if step.how in (How.MADE, How.REWRITTEN):
        rows = tuple(Row(ADDED, line, by) for line in lines_of(step.new))
        rewritten = step.how is How.REWRITTEN
        return Part([Block(1, 1, rows)], whole=True, rewritten=rewritten)
    part = Part()
    if not part.goes_on(step, by):
        # Hunks of one diff that say they are at the same lines, which
        # Claude Code writes none of: each as it is
        part.loose = [
            Block(1, 1, tuple(Row(line[0], line[1:], by) for line in hunk.lines))
            for hunk in step.hunks
        ]
    return part


def parts_of(steps: Iterable[tuple[int, Step]]) -> tuple[list[Part], int]:
    """The parts of what steps changed in a file, each step with its
    number, and how many of them were left out, past MOST_ROWS."""
    parts: list[Part] = []
    left_out = 0
    # Whether the next step goes on from the last
    known = False
    for by, step in steps:
        if step.how is How.UNSEEN:
            known = False
            continue
        if left_out or sum(part.rows for part in parts) > MOST_ROWS:
            left_out += 1
            continue
        if not known or not parts[-1].goes_on(step, by):
            parts.append(_begun(step, by))
        known = True
    return parts, left_out


def _compared(removed: list[Row], added: list[Row], budget: Budget) -> Iterator[Row]:
    """Lines replaced by others, those on both sides told as the same:
    what a step took away and a later one put back."""
    old, new = [row.text or "" for row in removed], [row.text or "" for row in added]
    try:
        changes = Sides(old, new, budget).get_opcodes() if old and new else []
    except TooAlike:
        changes = []
    if not changes:
        yield from removed
        yield from added
        return
    for change, low, high, low_new, high_new in changes:
        if change == "equal":
            yield from (Row(SAME, row.text) for row in added[low_new:high_new])
            continue
        yield from removed[low:high]
        yield from added[low_new:high_new]


def _settled(rows: Iterable[Row], budget: Budget) -> list[Row]:
    """Rows with the lines removed ahead of those added wherever both
    are next to each other, and those that are on both sides as such."""
    settled: list[Row] = []
    removed: list[Row] = []
    added: list[Row] = []
    for row in (*rows, Row(SAME, None)):
        if row.kind == REMOVED:
            removed.append(row)
        elif row.kind == ADDED:
            added.append(row)
        else:
            settled += _compared(removed, added, budget)
            settled.append(row)
            removed, added = [], []
    return settled[:-1]


def _hunks(block: Block, budget: Budget) -> Iterator[tuple[int, int, list[Row]]]:
    """The changes of a block with CONTEXT lines around each, as many
    hunks as that leaves apart: the first line of each on both sides."""
    rows = _settled(block.rows, budget)
    changed = [at for at, row in enumerate(rows) if row.kind != SAME]
    spans: list[list[int]] = []
    for at in changed:
        low, high = max(at - CONTEXT, 0), min(at + CONTEXT + 1, len(rows))
        if spans and low <= spans[-1][1]:
            spans[-1][1] = high
        else:
            spans.append([low, high])
    old, new, done = block.old, block.new, 0
    for low, high in spans:
        old += sum(row.kind != ADDED for row in rows[done:low])
        new += sum(row.kind != REMOVED for row in rows[done:low])
        done = low
        yield old, new, rows[low:high]


class Composed(NamedTuple):
    """What a conversation changed in a file as a page is given it: its
    parts, each with its hunks, and the lines all of them add and
    remove."""

    parts: list[dict]
    added: int
    removed: int
    left_out: int


def composed(steps: Iterable[tuple[int, Step]]) -> Composed:
    """What steps changed in a file, each step with its number: the hunks
    of each part, those that no line is known of without one, each with
    the numbers of the steps it is of."""
    budget = Budget(COMPARED_SECONDS, most_steps=COMPARED_STEPS)
    parts, left_out = parts_of(steps)
    said = []
    added = removed = 0
    for part in parts:
        hunks = []
        placed = len(part.blocks)
        for at, block in enumerate((*part.blocks, *part.loose)):
            for old, new, rows in _hunks(block, budget):
                added += sum(row.kind == ADDED for row in rows)
                removed += sum(row.kind == REMOVED for row in rows)
                hunks.append(
                    {
                        "old": old if at < placed else None,
                        "new": new if at < placed else None,
                        "lines": [row.kind + (row.text or "") for row in rows],
                        "by": sorted({row.by for row in rows if row.by is not None}),
                    }
                )
        if hunks:
            said.append({"rewritten": part.rewritten, "hunks": hunks})
    return Composed(said, added, removed, left_out)
