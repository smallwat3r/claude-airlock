"""What the conversations of a project did, summed, as --trace stats sums
them (see stats.py): the calls of each tool, the files written, those
outside the project marked, the files read outside it and the hosts
pages were fetched from. What one conversation did, before its trace is
read, is said of its Mix too (see Mix.brief).

The figures of each conversation are made in the background (see
FiguresMaker of conversations.py), which keeps of each what it adds here
(see Mix): no more than MOST_MIXED of each list, those a conversation did
most, the files it wrote outside the project first, for a project of
thousands to be held. So a name a conversation did less than its
MOST_MIXED others counts nothing of it here, and the sums say no more
than MOST_SAID of each, the most first, with how many names were summed
and what their counts come to (see counted_of). Each name is chosen and
counted by the whole of it, as --trace stats counts it, and kept cut
where --trace cuts it (see Name)."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import NamedTuple

from ...report.brief import PREVIEW_WIDTH
from ...report.transcripts.summary import Counted, Figures
from ..trace.lists import (
    counted_of,
    cut,
    largest,
    most_of,
    ranked_outside_first,
)

# The most of each list kept of a conversation, and said of all of them
MOST_MIXED = 40
MOST_SAID = 40
# The bytes of the digest a name cut is told from another cut alike by,
# see Cut
CUT_DIGEST = 16


class Cut(NamedTuple):
    """A name longer than --trace says one, as a Mix keeps it: cut where
    --trace cuts it (see cut of lists.py), for a name of any length to
    cost no more than that to keep, and the digest of the whole of it.
    --trace stats counts each whole name apart, two that differ past the
    cut too, and the same name of two conversations as one: so does the
    digest."""

    said: str
    digest: bytes


# A name as a Mix keeps it: whole, or cut once it is longer than --trace
# says one
type Name = str | Cut


def name_kept(name: str) -> Name:
    """A name as a Mix keeps it, see Name."""
    if len(name) <= PREVIEW_WIDTH:
        return name
    whole = name.encode(errors="surrogatepass")
    return Cut(cut(name), hashlib.blake2b(whole, digest_size=CUT_DIGEST).digest())


def name_said(name: Name) -> str:
    """A name kept as a page is given it, see cut of lists.py."""
    return name.said if isinstance(name, Cut) else cut(name)


def _kept(chosen: Iterable[tuple[str, int]]) -> Counter[Name]:
    """The names chosen of a list with their counts, each as kept."""
    return Counter({name_kept(name): count for name, count in chosen})


def _listed(counts: Counter[Name], most: int) -> list[dict]:
    """The names counted most, no more than most of them, the largest
    first, each said with its count."""
    return [
        {"name": name_said(name), "count": count}
        for name, count in counts.most_common(most)
    ]


def _outside_first(
    counts: Counter[Name], outside: AbstractSet[Name], most: int
) -> list[dict]:
    """The names counted, no more than most of them, those outside the
    project first (see ranked_outside_first), each said with its count
    and whether it is outside."""
    return [
        {"name": name_said(name), "count": count, "outside": name in outside}
        for name, count in ranked_outside_first(counts, outside)[:most]
    ]


class Written(NamedTuple):
    """The files a conversation wrote as its Mix keeps them, see Name,
    each with how often, and those outside the project."""

    counts: Counter[Name]
    outside: frozenset[Name]


@dataclass(frozen=True)
class Mix:
    """What a conversation adds to its project's sums, see the module, and
    how many of each it had, past the MOST_MIXED kept: the tools it called,
    the files it wrote, those outside the project, the files it read
    outside it, and the pages it fetched."""

    by_tool: Counter[str]
    written: Written
    read_outside: Counter[Name]
    pages: Counter[Name]
    counted: dict[str, dict] = field(default_factory=dict)

    def brief(self) -> dict:
        """What a page says of the conversation while its trace is read:
        the tools it called most, and how many of each it had."""
        return {"by_tool": largest(self.by_tool, MOST_SAID), "counted": self.counted}


def _written_kept(written: Counted) -> Written:
    """The files a conversation wrote that its Mix keeps: the most of
    them, those outside the project first, chosen by the whole of their
    names, each kept once."""
    ranked = ranked_outside_first(written.counts, written.outside)[:MOST_MIXED]
    kept = [(name_kept(path), count, path in written.outside) for path, count in ranked]
    return Written(
        Counter({name: count for name, count, _ in kept}),
        frozenset(name for name, _, away in kept if away),
    )


def mix_of(figures: Figures) -> Mix:
    """What the figures of a conversation add to its project's sums: of
    each list the names chosen by the whole of them, then kept, see Name.
    The names of its tools are counted cut, as --trace counts them (see
    calls_by_tool of summary.py)."""
    written = figures.written
    read = figures.read
    return Mix(
        most_of(figures.calls, MOST_MIXED),
        _written_kept(written),
        _kept(read.outside_counts().most_common(MOST_MIXED)),
        _kept(figures.pages.most_common(MOST_MIXED)),
        {
            "by_tool": counted_of(figures.calls),
            "written": counted_of(written.counts),
            "written_outside": counted_of(written.outside_counts()),
            "read": counted_of(read.counts),
            "read_outside": counted_of(read.outside_counts()),
            "pages": counted_of(figures.pages),
        },
    )


@dataclass
class Mixed:
    """The sums of the conversations added to it, see add."""

    conversations: int = 0
    by_tool: Counter[str] = field(default_factory=Counter)
    written: Counter[Name] = field(default_factory=Counter)
    written_outside: set[Name] = field(default_factory=set)
    read_outside: Counter[Name] = field(default_factory=Counter)
    pages: Counter[Name] = field(default_factory=Counter)

    def add(self, mix: Mix) -> None:
        self.conversations += 1
        self.by_tool.update(mix.by_tool)
        self.written.update(mix.written.counts)
        self.written_outside |= mix.written.outside
        self.read_outside.update(mix.read_outside)
        self.pages.update(mix.pages)

    def said(self) -> dict:
        outside = self.written_outside
        return {
            "conversations": self.conversations,
            "by_tool": largest(self.by_tool, MOST_SAID),
            "written": _outside_first(self.written, outside, MOST_SAID),
            "read_outside": _listed(self.read_outside, MOST_SAID),
            "pages": _listed(self.pages, MOST_SAID),
            "counted": {
                "by_tool": counted_of(self.by_tool),
                "written": counted_of(self.written),
                "written_outside": counted_of(
                    Counter({name: self.written[name] for name in outside})
                ),
                "read_outside": counted_of(self.read_outside),
                "pages": counted_of(self.pages),
            },
        }
