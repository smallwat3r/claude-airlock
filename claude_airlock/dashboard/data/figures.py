"""What the dashboard keeps of the figures of a conversation for its
lists (see FiguresMade): what a list says of them, and what they add to
their project's sums (see Mix). Made of the figures as the dashboard
reads them (see FiguresMaker of conversations.py), or as the launcher
made them with the view it kept (see stored.py), which notes them as
JSON: a dashboard started again then has those of every view kept, and
reads the transcripts of none of them for their entries, only digests
them to tell the view is the one to give."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import NamedTuple

from ...report.transcripts.summary import Figures
from .mix import CUT_DIGEST, Cut, Mix, Name, Written, mix_of


def figures_brief(figures: Figures, cut: bool = False) -> dict:
    """What a list says of the figures of a conversation, and whether
    they are of a part of its transcripts alone, the rest past what is
    read of them (see FIGURES_BYTES of conversations.py)."""
    tokens = figures.tokens
    return {
        "prompts": figures.prompts,
        "calls": sum(figures.calls.values()),
        "failed": figures.outcomes.failed,
        "refused": figures.outcomes.refused,
        "tokens": {
            "out": tokens.out,
            "in": tokens.read,
            "cached": tokens.cached,
            "steps": tokens.steps,
        },
        "cost": figures.cost,
        "agents": figures.subagents,
        "last": figures.last.timestamp() if figures.last else None,
        "cut": cut,
    }


class FiguresMade(NamedTuple):
    """What is kept of the figures of a conversation as they were made:
    what a list says of them (see figures_brief), and what they add to
    their project's sums (see Mix)."""

    brief: dict
    mix: Mix

    def as_json(self) -> dict:
        """As the view the launcher keeps notes it, see read. Each list in
        its order, which the sums keep among names counted alike."""
        mix = self.mix
        outside = mix.written.outside
        return {
            "brief": self.brief,
            "by_tool": _counts_json(mix.by_tool),
            "written": [
                [_name_json(name), count, name in outside]
                for name, count in mix.written.counts.items()
            ],
            "read_outside": _counts_json(mix.read_outside),
            "pages": _counts_json(mix.pages),
            "counted": mix.counted,
        }

    @classmethod
    def read(cls, noted: object) -> FiguresMade | None:
        """What as_json noted, none for anything else."""
        if not isinstance(noted, dict):
            return None
        brief, counted = noted.get("brief"), noted.get("counted")
        by_tool = _counts_read(noted.get("by_tool"), _text)
        written = _written_read(noted.get("written"))
        read_outside = _counts_read(noted.get("read_outside"), _name_read)
        pages = _counts_read(noted.get("pages"), _name_read)
        if (
            not isinstance(brief, dict)
            or not isinstance(counted, dict)
            or not all(isinstance(value, dict) for value in counted.values())
            or by_tool is None
            or written is None
            or read_outside is None
            or pages is None
        ):
            return None
        return cls(brief, Mix(by_tool, written, read_outside, pages, counted))


def figures_made(figures: Figures, cut: bool = False) -> FiguresMade:
    """What is kept of the figures of a conversation, see FiguresMade."""
    return FiguresMade(figures_brief(figures, cut), mix_of(figures))


def _name_json(name: Name) -> str | list[str]:
    """A name as JSON holds it: whole, or of one cut, what is said of it
    and its digest in hexadecimal."""
    return [name.said, name.digest.hex()] if isinstance(name, Cut) else name


def _name_read(value: object) -> Name | None:
    """A name as _name_json wrote it, none for anything else."""
    if isinstance(value, str):
        return value
    if not isinstance(value, list) or len(value) != 2:
        return None
    said, digest = value
    if not isinstance(said, str) or not isinstance(digest, str):
        return None
    try:
        whole = bytes.fromhex(digest)
    except ValueError:
        return None
    return Cut(said, whole) if len(whole) == CUT_DIGEST else None


def _text(value: object) -> str | None:
    """A text as JSON holds it, none for anything else."""
    return value if isinstance(value, str) else None


def _counts_json[Named: Name](counts: Counter[Named]) -> list[list[object]]:
    """Names with their counts as JSON holds them, in their order."""
    return [[_name_json(name), count] for name, count in counts.items()]


def _count(value: object) -> int | None:
    """A count as JSON holds it, none for what is not one."""
    return value if type(value) is int and value >= 0 else None


def _counts_read[Named: Name](
    value: object, name_of: Callable[[object], Named | None]
) -> Counter[Named] | None:
    """Names with their counts as _counts_json wrote them, in its order,
    each name read by name_of, none for anything else."""
    if not isinstance(value, list):
        return None
    counts: Counter[Named] = Counter()
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            return None
        name, count = name_of(pair[0]), _count(pair[1])
        if name is None or count is None or name in counts:
            return None
        counts[name] = count
    return counts


def _written_read(value: object) -> Written | None:
    """The files written as FiguresMade.as_json wrote them, none for
    anything else."""
    if not isinstance(value, list):
        return None
    counts: Counter[Name] = Counter()
    outside: set[Name] = set()
    for each in value:
        if not isinstance(each, list) or len(each) != 3:
            return None
        name, count, away = _name_read(each[0]), _count(each[1]), each[2]
        if name is None or count is None or name in counts or type(away) is not bool:
            return None
        counts[name] = count
        if away:
            outside.add(name)
    return Written(counts, frozenset(outside))
