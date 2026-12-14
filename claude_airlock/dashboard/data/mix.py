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
and what their counts come to (see counted_of)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from ...report.transcripts.summary import Counted, Figures
from ..trace.lists import (
    counted_of,
    largest,
    most_of,
    outside_first,
    ranked_outside_first,
)

# The most of each list kept of a conversation, and said of all of them
MOST_MIXED = 40
MOST_SAID = 40


@dataclass(frozen=True)
class Mix:
    """What a conversation adds to its project's sums, see the module, and
    how many of each it had, past the MOST_MIXED kept: the tools it called,
    the files it wrote, those outside the project, the files it read
    outside it, and the pages it fetched."""

    by_tool: Counter[str]
    written: Counted
    read_outside: Counter[str]
    pages: Counter[str]
    counted: dict[str, dict] = field(default_factory=dict)

    def brief(self) -> dict:
        """What a page says of the conversation while its trace is read:
        the tools it called most, and how many of each it had."""
        return {"by_tool": largest(self.by_tool, MOST_SAID), "counted": self.counted}


def mix_of(figures: Figures) -> Mix:
    """What the figures of a conversation add to its project's sums."""
    written = Counter(dict(ranked_outside_first(figures.written)[:MOST_MIXED]))
    read = figures.read
    return Mix(
        most_of(figures.calls, MOST_MIXED),
        Counted(written, {path for path in written if path in figures.written.outside}),
        most_of(read.outside_counts(), MOST_MIXED),
        most_of(figures.pages, MOST_MIXED),
        {
            "by_tool": counted_of(figures.calls),
            "written": counted_of(figures.written.counts),
            "written_outside": counted_of(figures.written.outside_counts()),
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
    written: Counter[str] = field(default_factory=Counter)
    written_outside: set[str] = field(default_factory=set)
    read_outside: Counter[str] = field(default_factory=Counter)
    pages: Counter[str] = field(default_factory=Counter)

    def add(self, mix: Mix) -> None:
        self.conversations += 1
        self.by_tool.update(mix.by_tool)
        self.written.update(mix.written.counts)
        self.written_outside |= mix.written.outside
        self.read_outside.update(mix.read_outside)
        self.pages.update(mix.pages)

    def said(self) -> dict:
        written = Counted(self.written, self.written_outside)
        return {
            "conversations": self.conversations,
            "by_tool": largest(self.by_tool, MOST_SAID),
            "written": outside_first(written, MOST_SAID),
            "read_outside": largest(self.read_outside, MOST_SAID),
            "pages": largest(self.pages, MOST_SAID),
            "counted": {
                "by_tool": counted_of(self.by_tool),
                "written": counted_of(self.written),
                "written_outside": counted_of(written.outside_counts()),
                "read_outside": counted_of(self.read_outside),
                "pages": counted_of(self.pages),
            },
        }
