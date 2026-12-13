"""What the conversations of a project did, summed, as --trace stats sums
them (see stats.py): the calls of each tool, the files written, those
outside the project marked, the files read outside it and the hosts
pages were fetched from. What one conversation did, before its trace is
read, is said of its Mix too (see Mix.brief).

The figures of each conversation are made in the background (see
FiguresMaker of conversations.py), which keeps of each what it adds here
(see Mix): no more than MOST_MIXED of each list, those a conversation did
most, for a project of thousands to be held. So a name a conversation
did less than its MOST_MIXED others counts nothing of it here, and the
sums say no more than MOST_SAID of each, the most first, with how many
names were summed."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from ..events import flat
from ..report.transcripts.summary import Figures

# The most of each list kept of a conversation, and said of all of them
MOST_MIXED = 40
MOST_SAID = 40


def _most(counts: Counter[str]) -> Counter[str]:
    return Counter(dict(counts.most_common(MOST_MIXED)))


@dataclass(frozen=True)
class Mix:
    """What a conversation adds to its project's sums, see the module, and
    how many of each it had, past the MOST_MIXED kept: the tools it called,
    the files it wrote, those outside the project, the files it read and
    those outside it, and the pages it fetched."""

    by_tool: Counter[str]
    written: Counter[str]
    written_outside: frozenset[str]
    read_outside: Counter[str]
    pages: Counter[str]
    counted: dict[str, int] = field(default_factory=dict)

    def brief(self) -> dict:
        """What a page says of the conversation while its trace is read:
        the tools it called most, and how many of each it had."""
        return {"by_tool": _said(self.by_tool), "counted": self.counted}


def mix_of(figures: Figures) -> Mix:
    """What the figures of a conversation add to its project's sums."""
    written = _most(figures.written.counts)
    read = figures.read
    return Mix(
        _most(figures.calls),
        written,
        frozenset(path for path in written if path in figures.written.outside),
        _most(Counter({path: read.files[path] for path in read.files_outside})),
        _most(figures.pages),
        {
            "calls": sum(figures.calls.values()),
            "tools": len(figures.calls),
            "written": len(figures.written.counts),
            "written_outside": len(figures.written.outside),
            "read": len(read.files),
            "read_outside": len(read.files_outside),
            "pages": sum(figures.pages.values()),
        },
    )


def _said(counts: Counter[str]) -> list[dict]:
    """The names counted most, each said on one line: a name is the
    session's to choose."""
    return [
        {"name": flat(name), "count": count}
        for name, count in counts.most_common(MOST_SAID)
    ]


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
        self.written.update(mix.written)
        self.written_outside |= mix.written_outside
        self.read_outside.update(mix.read_outside)
        self.pages.update(mix.pages)

    def said(self) -> dict:
        outside = self.written_outside
        written = sorted(
            self.written.items(), key=lambda item: (item[0] not in outside, -item[1])
        )
        return {
            "conversations": self.conversations,
            "by_tool": _said(self.by_tool),
            "written": [
                {"name": flat(name), "count": count, "outside": name in outside}
                for name, count in written[:MOST_SAID]
            ],
            "read_outside": _said(self.read_outside),
            "pages": _said(self.pages),
            "counted": {
                "by_tool": len(self.by_tool),
                "written": len(self.written),
                "written_outside": len(outside),
                "read_outside": len(self.read_outside),
                "pages": len(self.pages),
            },
        }
