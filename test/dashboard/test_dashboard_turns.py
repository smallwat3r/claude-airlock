"""The turns of a conversation (see dashboard/trace/sections/turns.py): each
from a prompt to the next, where its time went, what it called, used,
changed and reached, and its events chosen by turn:N."""

from __future__ import annotations

from pathlib import Path

from claude_airlock.dashboard.api import NO_TURN, TURN_NUMBER, numbers_of
from claude_airlock.dashboard.trace.sections.turns import MOST_TURNS, Turns, covered
from claude_airlock.dashboard.trace.traces import Choice
from claude_airlock.dashboard.trace.values import SAID_WIDTH
from claude_airlock.dashboard.trace.views import Section, TraceView, made_view
from claude_airlock.events import Event, Kind, Stage, Who
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures
from claude_airlock.report.transcripts.told import INTERRUPTED

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def prompt(when: float, text: str, **fields: object) -> Event:
    return Event(when, Who.USER, Kind.PROMPT, [text], dict(fields))


def step(when: float, out: int, new: int, cached: int, who: Who = Who.CLAUDE) -> Event:
    used = {
        "output_tokens": out,
        "input_tokens": new,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": cached,
    }
    return Event(when, who, Kind.STEP, ["step"], used)


def call(
    when: float,
    link: str,
    tool: str,
    seconds: float | None,
    who: Who = Who.CLAUDE,
    **asked: object,
) -> Event:
    """A call of a trace read whole, with how long it took where seconds
    says it ended."""
    fields: dict = {"tool": tool, "id": f"toolu_{link}", "input": dict(asked)}
    if seconds is not None:
        fields |= {"failed": False, "seconds": seconds}
    return Event(when, who, tool.lower(), [f"$ {tool} {link}"], fields, link, call=True)


def connected(when: float, link: str, name: str, *during: str) -> Event:
    values = {"transport": "tcp", "name": name, "address": "10.0.0.9", "port": 443}
    if during:
        values["during"] = list(during)
    return Event(when, Who.SANDBOX, Kind.NET, [f"tcp {name}"], values, link)


def stopped(when: float) -> Event:
    fields = {"kind": INTERRUPTED, "text": "[Request interrupted by user]"}
    return Event(when, Who.USER, Kind.CONTEXT, ["stopped"], fields)


def turns_of(*events: Event) -> list[dict]:
    made = Turns()
    for place, event in enumerate(events):
        made.add(place, event)
    return made.said()["turns"]


def a_view(*events: Event) -> TraceView:
    trace = SessionTrace(
        [], list(events), session_figures([], "/project"), "", 0, Flagged()
    )
    return made_view(Path("c.jsonl"), trace, 9.0)


# Two turns: the first with a step, two bash calls side by side, a
# connection one made, an edit and a reply, then a wait; the second
# stopped by the user. Health before the first prompt is of no turn.
SESSION = (
    Event(-5.0, Who.SANDBOX, Kind.HEALTH, ["mem"], {}),
    prompt(0.0, "Fix the build"),
    step(2.0, 100, 1_000, 9_000),
    call(3.0, "1", "Bash", 10.0, description="Build it"),
    call(5.0, "2", "Bash", 4.0, description="Lint"),
    connected(6.0, "n1", "pypi.org", "toolu_1"),
    connected(7.0, "n2", "api.anthropic.com"),
    call(14.0, "3", "Edit", 1.0, file_path="/p/a.py"),
    step(19.0, 50, 200, 10_000),
    Event(20.0, Who.CLAUDE, Kind.REPLY, ["fixed"], {}),
    Event(60.0, Who.SANDBOX, Kind.HEALTH, ["mem"], {}),
    prompt(100.0, "And the tests"),
    step(104.0, 10, 100, 10_200),
    stopped(105.0),
)


def test_a_turn_runs_from_a_prompt_to_the_next_and_says_where_its_time_went():
    first, second = turns_of(*SESSION)
    assert (first["n"], first["first"], first["end"]) == (1, 1, 11)
    assert (second["n"], second["first"], second["end"]) == (2, 11, 14)
    assert first["prompt"] == "Fix the build"
    # Claude worked until its reply, then waited for the next prompt
    assert first["took"] == 20.0
    assert first["waited"] == 80.0
    # The calls ran from 3 to 13 side by side, then 14 to 15: the rest
    # was the model's
    assert first["tools"] == 11.0
    assert first["model"] == 9.0
    assert first["by_tool"] == {"Bash": 14.0, "Edit": 1.0}
    slowest = first["slowest"]
    assert [one["link"] for one in slowest] == ["1", "2", "3"]
    assert slowest[0]["why"] == "Build it"
    assert slowest[0]["i"] == 3
    # The last turn waits for nothing yet, and the user stopped it
    assert second["waited"] is None
    assert second["interrupted"] is True
    assert first["interrupted"] is False


def test_each_turn_has_its_share_of_the_cost_by_what_its_steps_used_priced():
    events = [
        # Before the first prompt: of no turn, its share of the cost is
        # no other turn's
        step(0.5, 0, 100, 0),
        prompt(1.0, "one"),
        step(2.0, 100, 0, 0),
        prompt(3.0, "two"),
        step(4.0, 0, 0, 1000),
        step(5.0, 0, 200, 0, who=Who.AGENT),
    ]
    made = Turns(cost=1.0)
    for place, event in enumerate(events):
        made.add(place, event)
    first, second = made.said()["turns"]
    # Priced against a token read anew: 100 at 1, 100 out at 5, 1,000
    # from the cache at 0.1 and a subagent's 200 at 1, 900 in all
    assert first["cost"] == 500 / 900
    assert second["cost"] == 300 / 900
    assert [one["cost"] for one in turns_of(*events)] == [None, None]


def test_the_thinking_a_step_says_is_counted():
    thought = Event(
        2.0,
        Who.CLAUDE,
        Kind.STEP,
        ["step"],
        {"output_tokens": 90, "thinking_tokens": 60},
    )
    (turn,) = turns_of(prompt(1.0, "go"), thought, thought)
    assert turn["tokens"]["thinking"] == 120


def test_a_turn_counts_its_calls_tokens_files_and_the_hosts_its_calls_reached():
    first, second = turns_of(*SESSION)
    assert (first["calls"], first["failed"]) == (3, 0)
    assert first["tokens"] == {
        "out": 150,
        "in": 20_200,
        "new": 1_200,
        "thinking": 0,
        "steps": 2,
        "context": 10_200,
    }
    assert first["files"] == ["/p/a.py"]
    # The connection no call made is the model's, not the turn's calls'
    assert (first["connections"], first["hosts"]) == (1, ["pypi.org"])
    assert second["tokens"]["context"] == 10_300


def test_what_the_turns_come_to():
    made = Turns()
    for place, event in enumerate(SESSION):
        made.add(place, event)
    said = made.said()
    assert (said["took"], said["tools"], said["model"]) == (24.0, 11.0, 13.0)
    assert said["waited"] == 80.0
    assert said["more"] == 0


def test_a_call_still_running_takes_until_the_last_event():
    running = call(3.0, "1", "Bash", None)
    running.fields["stage"] = Stage.CALL
    (turn,) = turns_of(prompt(0.0, "go"), running, step(8.0, 1, 1, 0))
    assert turn["running"] is True
    assert (turn["took"], turn["tools"]) == (8.0, 5.0)
    # Its result, told apart, ends it then
    result = call(9.0, "1", "Bash", 6.0)
    result.fields["stage"] = Stage.RESULT
    (turn,) = turns_of(prompt(0.0, "go"), running, result)
    assert turn["running"] is False
    assert (turn["calls"], turn["took"], turn["tools"]) == (1, 9.0, 6.0)


def test_a_call_told_whole_with_no_result_runs_on_in_the_last_turn_alone():
    stuck = call(3.0, "1", "Bash", None)
    stuck.fields["no_result"] = True
    (turn,) = turns_of(prompt(0.0, "go"), stuck, step(8.0, 1, 1, 0))
    assert turn["running"] is True
    assert (turn["calls"], turn["took"], turn["tools"]) == (1, 8.0, 5.0)
    # A prompt after it: it ran no further than its turn's work
    first, second = turns_of(
        prompt(0.0, "go"),
        call(1.0, "2", "Read", 1.0),
        stuck,
        step(8.0, 1, 1, 0),
        prompt(20.0, "again"),
    )
    assert first["running"] is False
    assert (first["took"], first["tools"]) == (8.0, 6.0)
    assert second["running"] is False


def test_a_call_told_apart_from_its_result_is_said_by_the_call():
    called = call(1.0, "1", "Bash", None)
    called.fields["stage"] = Stage.CALL
    result = call(4.0, "1", "Bash", 3.0)
    result.fields["stage"] = Stage.RESULT
    result.details = ["result: ok"]
    (turn,) = turns_of(prompt(0.0, "go"), called, result)
    (slow,) = turn["slowest"]
    assert (slow["i"], slow["line"], slow["seconds"]) == (1, "$ Bash 1", 3.0)


def test_a_result_whose_call_is_not_in_the_turn_ran_up_to_it():
    result = call(10.0, "1", "Bash", 4.0)
    result.fields["stage"] = Stage.RESULT
    (turn,) = turns_of(prompt(0.0, "go"), result)
    assert (turn["took"], turn["tools"], turn["calls"]) == (10.0, 4.0, 0)


def test_a_subagent_s_calls_and_steps_are_counted_but_its_time_is_its_call_s():
    started = call(1.0, "1", "Agent", 20.0, description="Look")
    started.fields["subagent"] = "a1"
    inside = call(2.0, "a1.1", "Bash", 15.0, who=Who.AGENT)
    agent_step = step(3.0, 10, 50_000, 0, who=Who.AGENT)
    (turn,) = turns_of(prompt(0.0, "go"), started, inside, agent_step)
    assert (turn["calls"], turn["agents"]) == (2, 1)
    assert turn["tools"] == 20.0
    assert turn["by_tool"] == {"Agent": 20.0}
    # The context is Claude's own, a subagent has one of its own
    assert turn["tokens"]["context"] == 0
    assert turn["tokens"]["in"] == 50_000


def test_what_a_session_wrote_is_said_on_one_line_cut_short():
    long = "x" * 10_000
    (turn,) = turns_of(
        prompt(0.0, f"go {ESCAPES}"),
        call(1.0, "1", "Edit", 1.0, file_path=f"/p/{long}", description=long),
    )
    assert "\x1b" not in turn["prompt"]
    assert len(turn["files"][0]) == 200
    assert turn["slowest"][0]["why"] == "x" * 200 + "..."


def reply(when: float, text: object, who: Who = Who.CLAUDE) -> Event:
    return Event(when, who, Kind.REPLY, ["..."], {"text": text})


def test_a_turn_says_the_start_of_what_claude_answered_last():
    lines = "\n".join(f"line {at}\n" for at in range(7))
    first, second, third = turns_of(
        prompt(0.0, "go"),
        reply(1.0, "Looking at it first"),
        call(2.0, "1", "Bash", 1.0),
        reply(4.0, lines),
        # A subagent's answer is not Claude's
        reply(5.0, "the agent's", Who.AGENT),
        prompt(10.0, "and?"),
        reply(11.0, f"  {ESCAPES}done {'x' * 300}"),
        prompt(20.0, "stop"),
        reply(21.0, " \n\n "),
    )
    # Its first lines that say something and its last, how many between
    # them are left out, and where all of it is
    assert first["answer"] == {
        "lines": ["line 0", "line 1", "line 2"],
        "more": 3,
        "last": "line 6",
        "i": 3,
    }
    (said,) = second["answer"]["lines"]
    assert second["answer"]["last"] is None
    assert "\x1b" not in said
    assert said.endswith("x" * 300)
    # Of what says nothing, none
    assert third["answer"] is None
    assert turns_of(prompt(0.0, "go"))[0]["answer"] is None


def test_what_was_said_is_cut_to_its_width_and_its_last_line_said_apart():
    long = "y" * (SAID_WIDTH + 50)
    (turn,) = turns_of(prompt(0.0, "go"), reply(1.0, f"a\nb\nc\n{long}"))
    assert turn["answer"]["last"] == "y" * SAID_WIDTH + "..."
    assert turn["answer"]["more"] == 0


def test_a_prompt_of_a_subagent_or_a_summary_starts_no_turn():
    agent_prompt = Event(5.0, Who.AGENT, Kind.PROMPT, ["look"], {})
    summary = Event(6.0, Who.CLAUDE, Kind.PROMPT, ["summary of..."], {})
    told = prompt(7.0, "not from you: hi", not_from_you=True)
    turns = turns_of(prompt(0.0, "go"), agent_prompt, summary, told)
    assert [turn["n"] for turn in turns] == [1, 2]
    assert turns[1]["outside"] is True


def test_the_first_turns_are_said_the_others_counted():
    events = [prompt(float(at), f"p{at}") for at in range(MOST_TURNS + 3)]
    made = Turns()
    for place, event in enumerate(events):
        made.add(place, event)
    said = made.said()
    assert len(said["turns"]) == MOST_TURNS
    assert said["more"] == 3
    assert said["turns"][-1]["end"] == MOST_TURNS
    assert said["turns"][-1]["waited"] == 1.0
    # None at all
    assert Turns().said()["turns"] == []


def test_spans_side_by_side_take_their_time_once():
    assert covered([]) == 0.0
    assert covered([(0.0, 10.0), (2.0, 4.0), (8.0, 12.0), (20.0, 21.0)]) == 13.0


def test_the_events_of_a_turn_are_chosen_by_its_number():
    view = a_view(*SESSION)
    assert view.chosen(Choice(turns=frozenset({1}))) == list(range(1, 11))
    assert view.chosen(Choice(turns=frozenset({2}))) == [11, 12, 13]
    assert view.chosen(Choice(turns=frozenset({1, 2}))) == list(range(1, 14))
    # A turn there is not, or what is no number, takes nothing
    assert view.chosen(Choice(turns=frozenset({3}))) == []
    nothing = Choice(turns=numbers_of(["x", "0"], TURN_NUMBER, NO_TURN))
    assert nothing.turns == frozenset({0})
    assert view.chosen(nothing) == []
    # turn:2,1 is both, its whole a value that takes nothing as a name
    # of a tool with a comma would be
    two = Choice(turns=numbers_of(["2,1"], TURN_NUMBER, NO_TURN))
    assert two.turns >= frozenset({1, 2})
    assert view.chosen(two) == list(range(1, 14))
    # With the other choices
    total, listed = view.events(Choice(turns=frozenset({1}), call=True), 0, 10)
    assert (total, [one["link"] for one in listed]) == (3, ["1", "2", "3"])


def test_a_trace_s_summary_counts_its_turns_which_a_page_asks_for_apart():
    view = a_view(*SESSION)
    counted = view.summary()["turns"]
    assert counted["all"] == 2
    assert counted["longest"] == 20.0
    assert counted["interrupted"] == 1
    assert counted["waited"] == 80.0
    assert [turn["n"] for turn in view.section(Section.TURNS)["turns"]] == [1, 2]
