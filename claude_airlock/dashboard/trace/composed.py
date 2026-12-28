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
import itertools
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
# The most lines of a file that are held as it is composed, the most a
# text is long once every one of what it holds is replaced, and the most
# steps comparing two sides of it takes: past the first two the rest is
# left out and said, past the third the two sides are shown whole
MOST_ROWS = 20_000
MOST_LENGTH = 4 << 20
COMPARED_STEPS = 400_000
# Seconds the changes of a file are composed for at most, or of all the
# files that are reviewed at once
COMPOSED_SECONDS = 10.0
# The line that says where a hunk is, as _hunk_lines of outcomes.py
# writes it
HUNK_HEAD = re.compile(r"@@ -(\d+),(\d+) \+\d+,\d+ @@")
BLANKS = re.compile(r"\s+")


class How(enum.StrEnum):
    """What a step says of what it changed."""

    # The hunks of a diff of the file
    PATCH = "patch"
    # The file whole, in the place of what it held if it was there
    WHOLE = "whole"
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
    # Its lines that are not on the other side, counted once: where it
    # ends is asked for at each hunk that is composed with its file
    added: int
    removed: int

    @classmethod
    def of(cls, old: int, new: int, rows: Iterable[Row]) -> Block:
        """The block of rows."""
        held = tuple(rows)
        added = sum(row.kind == ADDED for row in held)
        return cls(old, new, held, added, sum(row.kind == REMOVED for row in held))

    @property
    def old_end(self) -> int:
        return self.old + len(self.rows) - self.added

    @property
    def new_end(self) -> int:
        return self.new + len(self.rows) - self.removed

    @property
    def text(self) -> str:
        """What it holds now."""
        return "\n".join(row.text or "" for row in self.rows if row.kind != REMOVED)


class Unlike(Exception):
    """A diff whose lines are not those the steps before it left there."""


class TooLong(Exception):
    """A step that would make more of a file than is composed of it."""


class Laid(NamedTuple):
    """A hunk to compose with what is known of a file: the line of its new
    side it starts at, the one after the last it says is there, how many
    lines more the file has with it, and its lines."""

    start: int
    end: int
    grown: int
    lines: Sequence[Row]

    @classmethod
    def at(cls, start: int, lines: Sequence[Row]) -> Laid:
        added = sum(line.kind == ADDED for line in lines)
        removed = sum(line.kind == REMOVED for line in lines)
        return cls(start, start + len(lines) - added, added - removed, lines)


def _alike(one: str, other: str) -> bool:
    """Whether two lines are the same, but for their blanks: Claude Code
    notes the tabs a line starts with as spaces in some diffs, and as
    they are in others."""
    return one == other or BLANKS.sub("", one) == BLANKS.sub("", other)


def _around(met: Iterable[Block], start: int, end: int) -> list[Row]:
    """The rows of blocks next to each other, from a line of the new side
    up to another, those between them not known."""
    rows: list[Row] = []
    at = start
    for block in met:
        rows += [Row(SAME, None)] * (block.new - at)
        rows += block.rows
        at = block.new_end
    return rows + [Row(SAME, None)] * (end - at)


class Laying:
    """Rows, the first at a line of the new side, that hunks are composed
    over, as both are gone through once."""

    def __init__(self, rows: Sequence[Row], start: int) -> None:
        self._laid: list[Row] = []
        self._left = iter(rows)
        self._waiting = next(self._left, None)
        self._at = start

    def _pass(self) -> None:
        """Leave the row that waits as it is."""
        if self._waiting is None:
            raise Unlike
        self._laid.append(self._waiting)
        self._waiting = next(self._left, None)

    def lay(self, hunk: Laid) -> None:
        """Compose a hunk over the rows it is at. Unlike where it does not
        go on from them."""
        while self._at < hunk.start:
            self._at += self._waiting is not None and self._waiting.kind != REMOVED
            self._pass()
        for line in hunk.lines:
            while self._waiting is not None and self._waiting.kind == REMOVED:
                self._pass()
            if line.kind == ADDED:
                self._laid.append(line)
            else:
                self._meet(line)
        self._at = hunk.end

    def _meet(self, line: Row) -> None:
        """A line the hunk says is there, as the row that waits has it."""
        there, text = self._waiting, line.text or ""
        if there is None or not (there.text is None or _alike(there.text, text)):
            raise Unlike
        known = text if there.text is None else there.text
        if line.kind == SAME:
            self._laid.append(there._replace(text=known))
        elif there.kind == SAME:
            self._laid.append(Row(REMOVED, known, line.by))
        self._waiting = next(self._left, None)

    def done(self) -> list[Row]:
        """All the rows, once the last hunk is laid."""
        while self._waiting is not None:
            self._pass()
        return self._laid


def _composed(blocks: Sequence[Block], hunks: Sequence[Laid]) -> list[Block]:
    """Blocks in the order of their lines, with the hunks of a step, in
    that order too, each composed with the blocks it meets: gone through
    once, however many there are of both. Unlike where two hunks are at
    the same lines."""
    if any(one.end > other.start for one, other in itertools.pairwise(hunks)):
        raise Unlike
    made: list[Block] = []
    # How far the hunks so far move what comes after them, and how far
    # the old side is from the new one there
    shift = apart = 0
    block_at = hunk_at = 0
    while hunk_at < len(hunks):
        hunk = hunks[hunk_at]
        while block_at < len(blocks) and blocks[block_at].new_end < hunk.start:
            block = blocks[block_at]
            made.append(block._replace(new=block.new + shift))
            apart = block.old_end - block.new_end
            block_at += 1
        # The hunks and the blocks that meet, one by the other
        first_block, first_hunk, end = block_at, hunk_at, hunk.start
        while True:
            if hunk_at < len(hunks) and hunks[hunk_at].start <= end:
                end = max(end, hunks[hunk_at].end)
                hunk_at += 1
            elif block_at < len(blocks) and blocks[block_at].new <= end:
                end = max(end, blocks[block_at].new_end)
                block_at += 1
            else:
                break
        met, over = blocks[first_block:block_at], hunks[first_hunk:hunk_at]
        start = min(hunk.start, met[0].new) if met else hunk.start
        laying = Laying(_around(met, start, end), start)
        for one in over:
            laying.lay(one)
        made.append(Block.of(start + apart, start + shift, laying.done()))
        shift += sum(one.grown for one in over)
        if met:
            apart = met[-1].old_end - met[-1].new_end
    after = blocks[block_at:]
    return [*made, *(block._replace(new=block.new + shift) for block in after)]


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
    breaks = text.count("\n") + count * (new.count("\n") - old.count("\n"))
    length = len(text) + count * (len(new) - len(old))
    if breaks >= MOST_ROWS or length > MOST_LENGTH:
        # A few calls that each double what the one before put there come
        # to more than any memory holds
        raise TooLong
    start, end = 0, len(text)
    if not step.every:
        # The lines it is in, whole
        at = text.index(old)
        start = text.rfind("\n", 0, at) + 1
        broken = text.find("\n", at + len(old))
        end = end if broken < 0 else broken
    was = text[start:end]
    lines = _swapped(was.split("\n"), was.replace(old, new).split("\n"), by)
    at_line = block.new + text.count("\n", 0, start)
    (swapped,) = _composed([block], [Laid.at(at_line, lines)])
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
        return step.how is How.WHOLE and self._put(step, by)

    def _patch(self, step: Step, by: int) -> bool:
        if self.loose:
            return False
        hunks = [
            Laid.at(
                hunk.start,
                [
                    Row(line[0], line[1:], None if line[0] == SAME else by)
                    for line in hunk.lines
                ],
            )
            for hunk in step.hunks
        ]
        try:
            blocks = _composed(self.blocks, hunks)
        except Unlike:
            return False
        if self.whole and len(blocks) > 1:
            return False
        self.blocks = blocks
        # Of a file a command made or removed, all it held
        self.whole = self.whole or (
            (step.makes or step.removes) and [block.new for block in blocks] == [1]
        )
        return True

    def _put(self, step: Step, by: int) -> bool:
        """The file whole, after steps that left it known whole: with
        nothing in it, of one that was made again."""
        if not self.whole:
            return False
        (block,) = self.blocks
        if step.makes and block.text:
            return False
        held = [row.text or "" for row in block.rows if row.kind != REMOVED]
        lines = _swapped(held, lines_of(step.new), by)
        self.blocks = _composed([block], [Laid.at(1, lines)])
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
        old, new = step.old.split("\n"), step.new.split("\n")
        if not (step.old and step.new):
            # Nothing is no line, not an empty one
            old, new = lines_of(step.old), lines_of(step.new)
        self.loose.append(Block.of(1, 1, _swapped(old, new, by)))
        return True


def _begun(step: Step, by: int) -> Part:
    """A part that starts with a step."""
    if step.how is How.WHOLE:
        rows = (Row(ADDED, line, by) for line in lines_of(step.new))
        return Part([Block.of(1, 1, rows)], whole=True, rewritten=not step.makes)
    part = Part()
    if not part.goes_on(step, by):
        # Hunks of one diff that say they are at the same lines, which
        # Claude Code writes none of: each as it is
        part.loose = [
            Block.of(1, 1, (Row(line[0], line[1:], by) for line in hunk.lines))
            for hunk in step.hunks
        ]
    return part


def parts_of(
    steps: Iterable[tuple[int, Step]], budget: Budget
) -> tuple[list[Part], int]:
    """The parts of what steps changed in a file, each step with its
    number, and how many of them were left out, past MOST_ROWS and what
    else is not composed (see TooLong), or past the time there is."""
    parts: list[Part] = []
    left_out = 0
    # Whether the next step goes on from the last
    known = False
    for by, step in steps:
        if step.how is How.UNSEEN:
            known = False
            continue
        full = sum(part.rows for part in parts) > MOST_ROWS
        if left_out or full or budget.spent is not None:
            left_out += 1
            continue
        try:
            if not known or not parts[-1].goes_on(step, by):
                parts.append(_begun(step, by))
        except TooLong:
            left_out += 1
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


def composed(
    steps: Iterable[tuple[int, Step]], within: Budget | None = None
) -> Composed:
    """What steps changed in a file, each step with its number: the hunks
    of each part, those that no line is known of without one, each with
    the numbers of the steps it is of. within: the time there is for it
    and what else it is given for, its own where there is none."""
    whole = within or Budget(COMPOSED_SECONDS)
    parts, left_out = parts_of(steps, whole)
    budget = whole.apart(None, COMPARED_STEPS)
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
