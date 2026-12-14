"""The values of an event as the dashboard's views read them (see views.py):
a count, how long a call took, a text on one line cut to a width, and
what Claude or a subagent said, in short. Every value of an event is the
session's to give, of any type: what is not of the type asked for reads
as nothing."""

from __future__ import annotations

import math

from ...events import clean, flat
from ...report.brief import PREVIEW_WIDTH, TALK_LINES, shortened

# Of what Claude or a subagent said, the most of a line shown: a
# subagent's answer is often one paragraph, which the width of a preview
# cuts to a sentence
SAID_WIDTH = 600


def count_of(value: object) -> int:
    """A count an event says, 0 of what is no whole number of none or
    more."""
    return value if type(value) is int and value >= 0 else 0


def took_of(value: object) -> float:
    """How long something took, as its event says, in seconds: nothing of
    what is no finite time past none."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) and value > 0 else 0.0


def one_line(value: object, width: int = PREVIEW_WIDTH) -> str:
    """A text an event gives, on one line and cut to a width, that of a
    preview unless told: empty of what is no text."""
    return flat(value)[:width] if isinstance(value, str) else ""


def excerpt(text: object, place: int) -> dict | None:
    """What Claude or a subagent said, in short: its first lines that say
    something, and its last where there are more, where an answer most
    often ends on what was left undone, each cut to SAID_WIDTH, how many
    between them are left out, and the place of its event, where all of
    it is. None of what says nothing."""
    if not isinstance(text, str):
        return None
    lines = [line.strip() for line in clean(text).splitlines() if line.strip()]
    if not lines:
        return None
    first, rest = lines[:TALK_LINES], lines[TALK_LINES:]
    return {
        "lines": [shortened(line, SAID_WIDTH) for line in first],
        "more": max(0, len(rest) - 1),
        "last": shortened(rest[-1], SAID_WIDTH) if rest else None,
        "i": place,
    }
