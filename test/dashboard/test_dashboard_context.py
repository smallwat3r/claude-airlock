"""The context of a conversation over its time (see
dashboard/trace/sections/context.py): what Claude's own steps read and how
much of it was cached, its compactions and the steps the cache missed for,
thinned to keep peaks."""

from __future__ import annotations

from claude_airlock.dashboard.trace.sections.context import MOST_MARKS, Context, thinned
from claude_airlock.dashboard.trace.sections.turns import Turns
from claude_airlock.events import Event, Kind, Who

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def step(
    when: float, new: int, cached: int, who: Who = Who.CLAUDE, **more: object
) -> Event:
    used = {
        "output_tokens": 10,
        "input_tokens": new,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": cached,
        **more,
    }
    return Event(when, who, Kind.STEP, ["step"], used)


def compacted(when: float, **fields: object) -> Event:
    return Event(when, Who.CLAUDE, Kind.COMPACT, ["compacted"], dict(fields))


def context_of(*events: Event) -> dict:
    made = Context()
    for event in events:
        made.add(event)
    return made.said()


def test_each_step_of_claude_s_says_what_it_read_and_how_much_was_cached():
    said = context_of(
        step(1.0, 1_000, 9_000),
        step(2.0, 500, 0, who=Who.AGENT),
        step(3.0, 200, 10_000),
    )
    assert said["points"] == [[1.0, 10_000, 9_000], [3.0, 10_200, 10_000]]
    assert (said["steps"], said["peak"]) == (2, 10_200)


def test_compactions_and_cache_misses_are_marked_with_what_they_say():
    said = context_of(
        step(1.0, 50_000, 0, cache_missed=50_000, cache_missed_why=f"pause {ESCAPES}"),
        compacted(2.0, trigger="auto", pre_tokens=180_000, post_tokens=12_000),
        compacted(3.0, trigger=None, pre_tokens="x", post_tokens=None),
        Event(4.0, Who.AGENT, Kind.COMPACT, ["compacted"], {"pre_tokens": 1}),
    )
    (missed,) = said["misses"]
    assert (missed["t"], missed["read"]) == (1.0, 50_000)
    assert "\x1b" not in missed["why"]
    assert missed["why"].startswith("pause")
    assert said["compactions"] == [
        {"t": 2.0, "before": 180_000, "after": 12_000, "trigger": "auto"},
        {"t": 3.0, "before": None, "after": None, "trigger": ""},
    ]


def test_marks_past_the_most_are_counted():
    said = context_of(*(compacted(float(at)) for at in range(MOST_MARKS + 5)))
    assert len(said["compactions"]) == MOST_MARKS
    assert said["marks_more"] == 5


def test_steps_past_the_most_keep_the_peak_of_each_run():
    points = [(float(at), at % 7, 0) for at in range(10)]
    assert thinned(points, 10) == points
    kept = thinned(points, 4)
    # Runs of three: 0-2, 3-5, 6-8 and 9
    assert kept == [(2.0, 2, 0), (5.0, 5, 0), (6.0, 6, 0), (9.0, 2, 0)]
    assert thinned([], 4) == []


def test_the_turns_say_the_context_of_the_whole_conversation():
    made = Turns()
    # A step before any prompt is of no turn, but of the context
    for place, event in enumerate([step(0.0, 10, 0), step(1.0, 20, 0)]):
        made.add(place, event)
    assert made.said()["context"]["steps"] == 2
    assert Turns().said()["context"]["points"] == []
