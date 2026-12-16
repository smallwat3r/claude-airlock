"""What a conversation did by the quarter of an hour (see
dashboard/data/hours.py), and the history of the projects summed of
those and of their sessions by the hours of a page's time zone (see
dashboard/data/history.py)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from claude_airlock.dashboard.data.catalogue import Project, Run, Status
from claude_airlock.dashboard.data.history import HOUR, LONGEST, History, history_of
from claude_airlock.dashboard.data.hours import (
    MOST_MODELS,
    OTHER_MODEL,
    SLOT,
    Hours,
    Used,
    Work,
    hours_of,
    merged,
    spread,
)
from claude_airlock.dashboard.trace.sections.turns import PRICES

# A moment on a whole hour, and the first slot of that hour
START = datetime(2026, 12, 1, 10, tzinfo=UTC).timestamp()
FIRST = int(START // SLOT)


def at(seconds: float) -> str:
    """A time as a transcript gives it, so many seconds after START."""
    return datetime.fromtimestamp(START + seconds, UTC).isoformat()


def prompt(seconds: float, text: str = "do it", **more: object) -> dict:
    return {
        "type": "user",
        "timestamp": at(seconds),
        "message": {"role": "user", "content": text},
        **more,
    }


def step(
    seconds: float,
    name: str,
    calls: int = 0,
    model: str = "claude-opus-5-5",
    usage: dict[str, int] | None = None,
) -> dict:
    """An entry of a step of the model, which calls a tool so many times."""
    content = [
        {"type": "tool_use", "id": f"{name}-{n}", "name": "Bash", "input": {}}
        for n in range(calls)
    ] or [{"type": "text", "text": "done"}]
    return {
        "type": "assistant",
        "timestamp": at(seconds),
        "message": {
            "id": name,
            "role": "assistant",
            "model": model,
            "content": content,
            "usage": {"input_tokens": 0, "output_tokens": 0, **(usage or {})},
        },
    }


def result(seconds: float, failed: bool = False) -> dict:
    return {
        "type": "user",
        "timestamp": at(seconds),
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "x", "is_error": failed}
            ],
        },
    }


def cost_state(seconds: float) -> dict:
    return {"type": "cost-state", "timestamp": at(seconds), "totalCostUSD": 1.0}


def worked(hours: Hours) -> float:
    return sum(work.worked for work in hours.work.values())


def test_claude_works_from_a_prompt_to_the_last_thing_it_did():
    own = [
        prompt(0),
        step(10, "s1", calls=1),
        result(70, failed=True),
        step(80, "s2"),
        # What Claude Code writes as the session is left is no work
        cost_state(3000),
        prompt(3600, "again"),
        step(3610, "s3"),
    ]
    hours = hours_of(own, [], None)
    assert worked(hours) == pytest.approx(90)
    assert hours.work[FIRST] == Work(80, 1, 1, 1)
    assert hours.work[FIRST + 4] == Work(10, 1, 0, 0)
    assert hours.per_priced is None


def test_a_turn_from_outside_starts_a_turn_and_a_stop_ends_none():
    outside = prompt(1000, "a task ended", origin={"kind": "task"})
    stopped = prompt(30, "[Request interrupted by user]")
    own = [prompt(0), step(20, "s1"), stopped, outside, step(1030, "s2")]
    hours = hours_of(own, [], None)
    # From the prompt to its step, and from what came from outside to its
    # step, not the hour between: the stop counts no prompt either
    assert worked(hours) == pytest.approx(50)
    assert sum(work.prompts for work in hours.work.values()) == 1


def test_a_subagent_works_while_its_turn_does_and_past_it():
    own = [prompt(0), step(100, "s1", calls=1)]
    theirs = [
        {**step(50, "a1"), "isSidechain": True},
        {**step(400, "a2"), "isSidechain": True},
    ]
    hours = hours_of(own, [theirs], None)
    # 0 to 100 and 50 to 400, each moment once
    assert worked(hours) == pytest.approx(400)
    assert sum(work.calls for work in hours.work.values()) == 1


def test_a_subagent_sent_a_message_later_works_from_it_again():
    own = [prompt(0), step(100, "s1", calls=1), prompt(86400), step(86460, "s2")]
    theirs = [
        {**prompt(20, "map the code"), "isSidechain": True},
        {**step(80, "a1"), "isSidechain": True},
        # Sent a message the next day: not a day of work since its task
        {**prompt(86410, "and the tests?"), "isSidechain": True},
        {**step(86500, "a2"), "isSidechain": True},
    ]
    hours = hours_of(own, [theirs], None)
    # 0 to 100, and 86400 to 86500 as theirs runs past its turn
    assert worked(hours) == pytest.approx(200)
    # What a subagent is sent is no prompt of the user's
    assert sum(work.prompts for work in hours.work.values()) == 2


def test_what_claude_did_before_any_prompt_read_counts_from_itself():
    own = [step(0, "s1", calls=1), result(30), step(60, "s2")]
    assert worked(hours_of(own, [], None)) == pytest.approx(60)


def test_each_step_counts_once_in_the_slot_it_started_in_and_prices_its_tokens():
    used = {
        "input_tokens": 100,
        "output_tokens": 10,
        "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": 9000,
    }
    own = [
        prompt(0),
        # A step written as three entries, the usage of the whole step on
        # each, the last across the slot's end
        step(800, "s1", usage=used),
        step(850, "s1", usage=used),
        step(950, "s1", usage=used),
        step(960, "s2", model="claude-haiku-5-5", usage={"output_tokens": 40}),
    ]
    hours = hours_of(own, [], 2.0)
    assert hours.used == {
        (FIRST, "claude-opus-5-5"): Used(1, 10, 100, 1000, 9000),
        (FIRST + 1, "claude-haiku-5-5"): Used(1, 40, 0, 0, 0),
    }
    priced = sum(one.priced for one in hours.used.values())
    assert hours.per_priced == pytest.approx(2.0 / priced)
    opus = hours.used[FIRST, "claude-opus-5-5"]
    assert opus.priced == pytest.approx(
        100 + PRICES.cached * 1000 + PRICES.from_cache * 9000 + PRICES.out * 10
    )
    assert opus.saved == pytest.approx(
        (1 - PRICES.from_cache) * 9000 - (PRICES.cached - 1) * 1000
    )


def test_past_its_most_models_a_conversations_steps_are_others():
    own = [prompt(0)] + [
        step(10 + n, f"s{n}", model=f"model-{n}", usage={"output_tokens": 1})
        for n in range(MOST_MODELS + 2)
    ]
    hours = hours_of(own, [], None)
    models = {model for _, model in hours.used}
    assert len(models) == MOST_MODELS + 1
    assert hours.used[FIRST, OTHER_MODEL].steps == 2


def test_a_line_dated_back_is_placed_with_those_ahead_of_it():
    own = [prompt(0), step(600, "s1"), {**step(-86400 * 30, "s2"), "uuid": "old"}]
    hours = hours_of(own, [], None)
    assert {slot for slot, _ in hours.used} == {FIRST}


def test_time_is_spread_over_the_slots_it_covers():
    assert list(spread(START + 600, START + 2000)) == [
        (FIRST, 300.0),
        (FIRST + 1, 900.0),
        (FIRST + 2, 200.0),
    ]
    assert merged([(5, 9), (0, 2), (1, 3), (9, 10)]) == [(0, 3), (5, 10)]


def project(name: str = "api") -> Project:
    return Project(f"/home/me/{name}", f"{name}-1")


def run(start: float, over: float | None, status: Status = Status.ENDED) -> Run:
    return Run(project(), "claude-api", start, over, status)


def test_a_sandbox_counts_the_hours_it_ran_in_running_ones_until_now():
    now = START + 5 * HOUR
    history = history_of(
        now,
        0,
        [
            run(START + 1800, START + 2 * HOUR),
            run(START + 4.5 * HOUR, None, Status.RUNNING),
            # When one not noted over ended is not known
            run(START, None),
        ],
        [],
    )
    said = history.said()
    first = int(START // HOUR)
    assert [row[:3] for row in said["work"]] == [
        [first, 0, 1800.0],
        [first + 1, 0, 3600.0],
        [first + 4, 0, 1800.0],
    ]
    assert said["projects"] == [
        {"slug": "api-1", "name": "api", "path": "/home/me/api"}
    ]


def test_the_hours_follow_the_shift_of_the_time_zone():
    hours = Hours(
        None,
        {FIRST + 1: Work(60, 1, 0, 0), FIRST + 2: Work(30, 0, 2, 0)},
        {},
    )
    # Half an hour into those of UTC, as in India: the second slot (10:15)
    # is in the hour of 10:30 there, the third (10:30) in the next
    history = History(START + HOUR, 1800)
    history.add_hours(project(), hours)
    work = history.said()["work"]
    hour = int((START + 1800) // HOUR)
    assert [row[0] for row in work] == [hour, hour + 1]
    assert work[0][3:] == [60, 1, 0, 0]


def test_what_was_used_is_priced_by_its_conversation_and_others_are_counted():
    priced = Hours(
        0.001,
        {},
        {(FIRST, "opus"): Used(2, 10, 100, 0, 1000)},
    )
    unpriced = Hours(None, {}, {(FIRST, "opus"): Used(1, 5, 50, 0, 0)})
    history = history_of(
        START + HOUR, 0, [], [(project(), priced), (project(), unpriced)]
    )
    said = history.said()
    assert said["models"] == ["opus"]
    assert said["conversations"] == 2
    assert said["unpriced"] == 1
    [row] = said["used"]
    used = Used(2, 10, 100, 0, 1000)
    assert row[:8] == [int(START // HOUR), 0, 0, 3, 15, 150, 0, 1000]
    assert row[8] == pytest.approx(used.priced * 0.001)
    assert row[9] == pytest.approx(used.saved * 0.001)
    assert row[10] == 1


def test_nothing_older_than_the_longest_is_summed():
    now = START + HOUR
    old = int((now - LONGEST) // SLOT) - 1
    hours = Hours(None, {old: Work(60, 1, 0, 0), FIRST: Work(30, 1, 0, 0)}, {})
    said = history_of(now, 0, [], [(project(), hours)]).said()
    assert [row[3] for row in said["work"]] == [30]
