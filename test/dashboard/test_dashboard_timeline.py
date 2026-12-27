"""The timeline of a conversation (see dashboard/trace/sections/timeline.py):
when each call ran and for how long, Claude's own and its subagents', the
model's steps, the connections opened and the moments marked, the first of
each said and all counted, and what each tool's calls took in all."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import transcribed

from claude_airlock.dashboard.trace.sections import timeline as timeline_module
from claude_airlock.dashboard.trace.sections.timeline import SLOWEST, Timeline
from claude_airlock.dashboard.trace.views import Section, made_view
from claude_airlock.events import Event, Kind, Stage, Who, Wrong
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures
from claude_airlock.report.transcripts.told import INTERRUPTED

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def call(
    when: float,
    link: str,
    tool: str,
    stage: Stage | None = None,
    seconds: float | None = None,
    failed: bool = False,
    who: Who = Who.CLAUDE,
) -> Event:
    fields: dict = {"tool": tool, "input": {"description": f"why {link}"}}
    if stage is not None:
        fields["stage"] = stage
    if seconds is not None:
        fields |= {"seconds": seconds, "failed": failed}
    return Event(when, who, tool.lower(), [f"$ {tool} {link}"], fields, link, call=True)


def made(*events: Event) -> Timeline:
    timeline = Timeline()
    for place, event in enumerate(events):
        timeline.add(place, event)
    timeline.ended()
    return timeline


def test_a_call_is_drawn_from_when_it_started_for_as_long_as_it_ran():
    said = made(
        call(10.0, "1", "Bash", Stage.CALL),
        call(16.0, "1", "Bash", Stage.RESULT, seconds=5.5, failed=True),
        # Of a call and its result read whole, from when it was made
        call(20.0, "2", "Read", seconds=0.25),
        # Of a result whose time the trace does not say, up to it
        call(30.0, "3", "Grep", Stage.CALL),
        call(32.0, "3", "Grep", Stage.RESULT),
    ).said()
    assert [
        (one["t"], one["seconds"], one["tool"], one["failed"], one["i"], one["line"])
        for one in said["calls"]
    ] == [
        (10.0, 5.5, "Bash", True, 0, "$ Bash 1"),
        (20.0, 0.25, "Read", False, 2, "$ Read 2"),
        (30.0, 2.0, "Grep", False, 3, "$ Grep 3"),
    ]
    assert (said["start"], said["end"]) == (10.0, 32.0)


def test_a_result_whose_call_is_not_in_the_trace_ran_up_to_it():
    said = made(call(50.0, "9", "Bash", Stage.RESULT, seconds=4.0)).said()
    assert [(one["t"], one["seconds"]) for one in said["calls"]] == [(46.0, 4.0)]


def test_a_call_whose_result_has_not_come_runs_until_the_last_event():
    timeline = made(
        call(10.0, "1", "Bash", Stage.CALL),
        Event(25.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
    )
    [running] = timeline.said()["calls"]
    assert (running["t"], running["seconds"], running["running"]) == (10.0, 15.0, True)
    assert timeline.timed()["tools"][0]["seconds"] == 15.0


def test_a_call_told_whole_with_no_result_runs_no_further_than_its_turn():
    def prompt(when: float) -> Event:
        return Event(when, Who.USER, Kind.PROMPT, ["go"], {})

    def stuck(when: float, link: str) -> Event:
        event = call(when, link, "Bash")
        event.fields["no_result"] = True
        return event

    timeline = made(
        prompt(0.0),
        stuck(10.0, "1"),
        Event(25.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
        # The sandbox goes on while the user is away, the turn does not
        Event(80.0, Who.SANDBOX, Kind.HEALTH, ["health"], {}),
        prompt(90.0),
        stuck(100.0, "2"),
        Event(130.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
    )
    said = [
        (one["t"], one["seconds"], one["running"]) for one in timeline.said()["calls"]
    ]
    # Up to the last step of its turn, the last runs on
    assert said == [(10.0, 15.0, False), (100.0, 30.0, True)]


def test_a_subagent_s_calls_and_steps_are_on_its_lane():
    said = made(
        call(1.0, "a3.1", "Read", Stage.CALL, who=Who.AGENT),
        call(2.0, "a3.1", "Read", Stage.RESULT, seconds=1.0, who=Who.AGENT),
        Event(3.0, Who.AGENT, Kind.STEP, ["step"], {}, "a3"),
        Event(4.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
    ).said()
    assert [one["lane"] for one in said["calls"]] == ["a3"]
    assert said["steps"] == [
        {"t": 3.0, "lane": "a3", "model": None},
        {"t": 4.0, "lane": "", "model": None},
    ]


def test_the_runs_of_each_model_are_said_by_lane_with_their_steps():
    def step(when: float, model: str, who: Who = Who.CLAUDE, link: str = "") -> Event:
        return Event(when, who, Kind.STEP, ["step"], {"model": model}, link)

    said = made(
        step(1.0, "claude-opus-5-5"),
        step(2.0, "claude-opus-5-5"),
        step(2.5, "claude-haiku-5-5", Who.AGENT, "a3"),
        step(3.0, "claude-sonnet-5-5"),
        step(4.0, "claude-opus-5-5"),
        Event(5.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
    ).said()
    assert said["models"] == [
        {"lane": "", "model": "claude-opus-5-5", "start": 1.0, "end": 2.0, "steps": 2},
        {
            "lane": "a3",
            "model": "claude-haiku-5-5",
            "start": 2.5,
            "end": 2.5,
            "steps": 1,
        },
        {
            "lane": "",
            "model": "claude-sonnet-5-5",
            "start": 3.0,
            "end": 3.0,
            "steps": 1,
        },
        {"lane": "", "model": "claude-opus-5-5", "start": 4.0, "end": 4.0, "steps": 1},
    ]
    assert [one["model"] for one in said["steps"]][-2:] == ["claude-opus-5-5", None]
    assert said["counted"]["models"] == 4


def test_the_connections_opened_or_refused_and_not_what_became_of_them():
    opened = Event(1.0, Who.SANDBOX, Kind.NET, ["tcp a"], {"name": "pypi.org"}, "n1")
    outcome = Event(
        2.0, Who.SANDBOX, Kind.NET, ["tcp a"], {"stage": Stage.OUTCOME}, "n1"
    )
    refused = Event(
        3.0,
        Who.SANDBOX,
        Kind.NET,
        ["refused"],
        {"address": "10.0.0.7"},
        "n2",
        wrong=Wrong.THROUGHOUT,
    )
    said = made(opened, outcome, refused).said()
    assert said["net"] == [
        {"t": 1.0, "host": "pypi.org", "failed": False, "i": 0, "link": "n1"},
        {"t": 3.0, "host": "10.0.0.7", "failed": True, "i": 2, "link": "n2"},
    ]


def test_the_prompts_compactions_errors_of_the_api_and_stops_are_marked():
    said = made(
        Event(1.0, Who.USER, Kind.PROMPT, ["go"], {}),
        # A subagent's prompt is no turn of the conversation's
        Event(2.0, Who.AGENT, Kind.PROMPT, ["find"], {}, "a1"),
        Event(3.0, Who.CLAUDE, Kind.COMPACT, ["compacted"], {}),
        Event(4.0, Who.CLAUDE, Kind.API, ["overloaded"], {"error": "overloaded"}),
        Event(5.0, Who.USER, Kind.CONTEXT, ["stopped"], {"kind": INTERRUPTED}),
    ).said()
    assert [(one["t"], one["kind"], one["i"]) for one in said["marks"]] == [
        (1.0, "prompt", 0),
        (3.0, "compact", 2),
        (4.0, "api", 3),
        (5.0, "stopped", 4),
    ]


def test_what_each_tool_took_the_longest_first_with_the_slowest_calls():
    events = [call(float(at), str(at), "Read", seconds=0.1) for at in range(SLOWEST)]
    events += [
        call(100.0, "100", "Bash", seconds=9.0, failed=True),
        call(110.0, "110", "Bash", seconds=3.0),
        call(120.0, "120", "TodoWrite", seconds=0.0),
    ]
    timed = made(*events).timed()
    assert [
        (one["tool"], one["what"], one["calls"], one["failed"], one["longest"])
        for one in timed["tools"]
    ] == [
        ("Bash", "bash", 2, 1, 9.0),
        ("Read", "read", SLOWEST, 0, 0.1),
        ("TodoWrite", "todowrite", 1, 0, 0.0),
    ]
    assert timed["tools"][0]["seconds"] == 12.0
    slowest = timed["slowest"]
    assert len(slowest) == SLOWEST
    assert [(one["tool"], one["seconds"]) for one in slowest[:3]] == [
        ("Bash", 9.0),
        ("Bash", 3.0),
        ("Read", 0.1),
    ]
    assert (slowest[0]["why"], slowest[0]["failed"], slowest[0]["i"]) == (
        "why 100",
        True,
        SLOWEST,
    )
    # A call that took no time is none of the slowest
    assert all(one["tool"] != "TodoWrite" for one in slowest)
    assert timed["counted"] == {"tools": 3}


def test_the_first_of_each_are_said_and_all_counted(monkeypatch):
    monkeypatch.setattr(timeline_module, "MOST_SPANS", 2)
    monkeypatch.setattr(timeline_module, "MOST_TICKS", 1)
    said = made(
        *(call(float(at), str(at), "Read", seconds=1.0) for at in range(4)),
        Event(10.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
        Event(11.0, Who.CLAUDE, Kind.STEP, ["step"], {}),
    ).said()
    assert [one["t"] for one in said["calls"]] == [0.0, 1.0]
    assert len(said["steps"]) == 1
    assert said["counted"] == {
        "calls": 4,
        "steps": 2,
        "models": 0,
        "net": 0,
        "marks": 0,
    }


def test_what_the_session_wrote_is_said_on_one_line():
    said = made(call(1.0, "1", f"Bash{ESCAPES}", seconds=1.0)).said()
    for text in (said["calls"][0]["tool"], said["calls"][0]["line"]):
        assert not any(character in text for character in "\x1b\x07\n\u202e"), text


def test_a_view_holds_its_timeline_and_its_summary_what_each_tool_took():
    events = [
        Event(1.0, Who.USER, Kind.PROMPT, ["go"], {}),
        call(2.0, "1", "Bash", seconds=2.0),
    ]
    trace = SessionTrace([], events, session_figures([], "/p"), "", 0, Flagged())
    view = made_view(Path("c.jsonl"), trace, 5.0)
    assert [one["tool"] for one in view.section(Section.TIMELINE)["calls"]] == ["Bash"]
    assert view.summary()["timed"]["tools"][0]["seconds"] == 2.0


def test_a_result_dated_ahead_or_before_its_call_took_no_time():
    entries = [
        transcribed.prompt("go"),
        transcribed.call("t1", "SlowTool", 1, why="dated ahead"),
        {**transcribed.result("t1", "done", 2), "timestamp": "8000-01-01T00:00:00Z"},
        transcribed.call("t2", "BackTool", 3, why="dated back"),
        {**transcribed.result("t2", "done", 4), "timestamp": "2001-01-01T00:00:00Z"},
        transcribed.call("t3", "Bash", 5, command="make"),
        transcribed.result("t3", "ok", 7),
    ]
    timeline = made(*transcribed.events(entries))
    said = timeline.said()
    start = datetime.fromisoformat(transcribed.at(0)).timestamp()
    assert [
        (one["t"] - start, one["tool"], one["seconds"]) for one in said["calls"]
    ] == [
        (1.0, "SlowTool", 0.0),
        (3.0, "BackTool", 0.0),
        (5.0, "Bash", 2.0),
    ]
    assert (said["start"] - start, said["end"] - start) == (0.0, 5.0)
    slowest = timeline.timed()["slowest"]
    assert [(one["tool"], one["seconds"]) for one in slowest] == [("Bash", 2.0)]
