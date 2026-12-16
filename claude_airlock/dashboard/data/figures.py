"""The figures of a conversation as the dashboard reads them (see
light_figures), and what it keeps of them for its lists (see
FiguresMade): what a list says of them, and what they add to their
project's sums (see Mix). Made by the dashboard (see FiguresMaker of
conversations.py), or by the launcher (see store_figures of stored.py),
which notes them as JSON: a dashboard started again
then has those of every conversation the launcher made them of, and
reads the transcripts of none of them for their entries, only digests
them to tell they are the ones to give. With them, what the
conversation did by the time it did it (see hours.py), which the history
of the projects sums. Here, the code that reads them
is among what tells the launcher's from another's (see made_by of
stored.py)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from ...budget import Budget
from ...projects import project_root
from ...report.session_trace import EVENTS_MADE, transcripts_read
from ...report.transcripts.entries import Reading
from ...report.transcripts.summary import Figures, session_figures
from ...report.worked import Worked
from ...settings import Host
from .hours import Hours, hours_of
from .memory import MEMORY
from .mix import CUT_DIGEST, Cut, Mix, Name, Written, mix_of

# What the transcripts of one conversation may take as they are read for
# its figures, as for its trace, whose transcripts are read within all
# but the captures' share of TRACE_BYTES of views.py (see
# transcripts_bytes of session_trace.py): a long session counts as much
# for one as for the other, so that its figures are cut where its trace
# says NOT ALL READ, and one reading runs at a time (see MEMORY of
# memory.py). Past it the figures say they were cut.
FIGURES_BYTES = MEMORY.figures.counted
FIGURES_SECONDS = 30.0


def figures_budget() -> Budget:
    """What the figures of one conversation may take, see FIGURES_BYTES."""
    return Budget(FIGURES_SECONDS, most_bytes=FIGURES_BYTES)


def figures_reading(
    worked: Worked[bytes, tuple[dict | None, int]] | None = None,
) -> Reading:
    """The reading of a conversation's transcripts for its figures, within
    figures_budget: each line taking what the events of its trace would,
    as the reading of its trace's transcripts takes it (see EVENTS_MADE of
    session_trace.py), so that the one is cut where the other is. With
    worked, see Remembering of conversations.py."""
    return Reading(figures_budget(), worked, EVENTS_MADE)


class Light(NamedTuple):
    """What the dashboard reads of a conversation without its trace: its
    figures, and what it did by the time it did it (see Hours)."""

    figures: Figures
    hours: Hours


def light_figures(host: Host, path: Path, reading: Reading | None = None) -> Light:
    """The figures of a conversation's transcripts as the header of its
    trace says them, without the rest of a trace, and its hours: of its
    own and of its subagents', those still there and those the launcher
    has a copy of that a session removed, read as its trace reads them
    (see transcripts_read of session_trace.py). Read within the budget of
    a reading, which then says what it left out, the dashboard's own
    without one (see figures_reading)."""
    reading = reading or figures_reading()
    own, subagents = transcripts_read(host, path, reading)
    read = [] if own is None else [own, *subagents]
    entries = [entry for transcript in read for entry in transcript.known]
    figures = session_figures(entries, project_root(path, host))
    known = [transcript.known for transcript in read]
    hours = hours_of(known[0] if known else None, known[1:], figures.cost)
    return Light(figures, hours)


def figures_brief(figures: Figures, cut: bool = False) -> dict:
    """What a list says of the figures of a conversation, and whether
    they are of a part of its transcripts alone, the rest past what is
    read of them (see FIGURES_BYTES)."""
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
    what a list says of them (see figures_brief), what they add to
    their project's sums (see Mix), and what it did by the time it did it
    (see Hours)."""

    brief: dict
    mix: Mix
    hours: Hours

    def as_json(self) -> dict:
        """As the launcher notes it, see read. Each list in its order,
        which the sums keep among names counted alike."""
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
            "hours": self.hours.as_json(),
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
        hours = Hours.read(noted.get("hours"))
        if (
            not isinstance(brief, dict)
            or not isinstance(counted, dict)
            or not all(isinstance(value, dict) for value in counted.values())
            or by_tool is None
            or written is None
            or read_outside is None
            or pages is None
            or hours is None
        ):
            return None
        mix = Mix(by_tool, written, read_outside, pages, counted)
        return cls(brief, mix, hours)


def figures_made(light: Light, cut: bool = False) -> FiguresMade:
    """What is kept of the figures of a conversation, see FiguresMade."""
    figures = light.figures
    return FiguresMade(figures_brief(figures, cut), mix_of(figures), light.hours)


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
