"""What the dashboard keeps of the figures of a conversation for its lists
(see dashboard/data/figures.py), as the view the launcher keeps notes it:
read back as it was made, each list in its order, and nothing read of a
note that is not one."""

from __future__ import annotations

import dataclasses
import json
from collections import Counter

import pytest

from claude_airlock.dashboard.data.figures import FiguresMade, Light, figures_made
from claude_airlock.dashboard.data.hours import Hours, Used, Work
from claude_airlock.dashboard.data.mix import Cut, Mixed
from claude_airlock.report.brief import PREVIEW_WIDTH
from claude_airlock.report.transcripts.summary import (
    Counted,
    session_figures,
)

LONG = "/etc/" + "a" * (2 * PREVIEW_WIDTH)


def figures() -> Light:
    """The figures of a conversation with something in each list, names
    past the width of a preview among them, and counts alike, and its
    hours."""
    none = session_figures([], "/p")
    written = Counter({"/p/a.py": 2, "/p/b.py": 2, LONG: 1, "/tmp/x": 1})
    read = Counter({"/p/a.py": 3, "/etc/hosts": 1, LONG + "r": 1})
    made = dataclasses.replace(
        none,
        prompts=3,
        calls=Counter({"Bash": 4, "Edit": 4, "Read": 1}),
        written=Counted(written, {LONG, "/tmp/x"}),
        read=Counted(read, {"/etc/hosts", LONG + "r"}),
        pages=Counter({"pypi.org": 2, "docs.test": 2, LONG: 1}),
        cost=0.25,
    )
    hours = Hours(
        1e-6,
        {2_000_000: Work(600.5, 2, 6, 1), 2_000_001: Work(30.0, 1, 3, 0)},
        {(2_000_000, "opus"): Used(4, 900, 10, 2000, 50_000)},
    )
    return Light(made, hours)


def round_trip(made: FiguresMade) -> FiguresMade | None:
    """What is read back of what a view notes of figures, through JSON."""
    return FiguresMade.read(json.loads(json.dumps(made.as_json())))


def test_the_figures_noted_read_back_as_they_were_made():
    made = figures_made(figures(), cut=True)
    assert any(isinstance(name, Cut) for name in made.mix.written.counts)
    back = round_trip(made)
    assert back is not None
    assert back == made
    assert back.brief["cut"] is True
    # Each list in its order: the sums say names counted alike in the
    # order they were added
    assert back.as_json() == made.as_json()
    sums, read = Mixed(), Mixed()
    sums.add(made.mix)
    read.add(back.mix)
    assert read.said() == sums.said()


def noted() -> dict:
    """What a view notes of figures, as it reads it."""
    return json.loads(json.dumps(figures_made(figures()).as_json()))


@pytest.mark.parametrize(
    "spoilt",
    [
        lambda _: [],
        lambda note: {**note, "brief": []},
        lambda note: {**note, "counted": {"by_tool": 3}},
        lambda note: {**note, "by_tool": [["Bash", -1]]},
        lambda note: {**note, "by_tool": [["Bash", True]]},
        lambda note: {**note, "by_tool": [[["Bash", "00"], 1]]},
        lambda note: {**note, "by_tool": [["Bash", 1], ["Bash", 2]]},
        lambda note: {**note, "pages": [["a", 1, 2]]},
        lambda note: {**note, "pages": [[{"a": 1}, 1]]},
        lambda note: {**note, "pages": [[["a", "zz"], 1]]},
        lambda note: {**note, "pages": [[["a", "00"], 1]]},
        lambda note: {**note, "read_outside": "/etc/hosts"},
        lambda note: {**note, "written": [["/p/a.py", 1]]},
        lambda note: {**note, "written": [["/p/a.py", 1, "yes"]]},
        lambda note: {key: value for key, value in note.items() if key != "pages"},
        lambda note: {key: value for key, value in note.items() if key != "hours"},
        lambda note: {**note, "hours": {**note["hours"], "per_priced": -1}},
        lambda note: {**note, "hours": {**note["hours"], "work": [[1, 2.0, 3, 4]]}},
        lambda note: {**note, "hours": {**note["hours"], "work": [[-1, 2.0, 3, 4, 5]]}},
        lambda note: {**note, "hours": {**note["hours"], "work": [[1, "2", 3, 4, 5]]}},
        lambda note: {
            **note,
            "hours": {**note["hours"], "work": [[1, 2.0, 3, 4, 5], [1, 0, 0, 0, 0]]},
        },
        lambda note: {
            **note,
            "hours": {**note["hours"], "used": [[1, "", 1, 1, 1, 1, 1]]},
        },
        lambda note: {
            **note,
            "hours": {**note["hours"], "used": [[1, "opus", 1, 1, 1, True, 1]]},
        },
    ],
)
def test_what_is_not_a_note_of_figures_is_none(spoilt):
    assert FiguresMade.read(noted()) is not None
    assert FiguresMade.read(spoilt(noted())) is None
