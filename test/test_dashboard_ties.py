"""What ties the events of a trace to one another (see
dashboard/trace/ties.py): a call, what ran under it and what that connected
to, and a subagent with all it did, as a page follows an event (link:VALUE)
and as each command says the call it ran under."""

from __future__ import annotations

from pathlib import Path

from dashboard_harness import sessions_all_along

from claude_airlock.dashboard.api import links_of
from claude_airlock.dashboard.trace.sections.commands import CommandQuery, made_commands
from claude_airlock.dashboard.trace.ties import (
    CALL_DIGITS,
    FOLLOWED,
    call_value,
    link_value,
    tied,
)
from claude_airlock.dashboard.trace.traces import Choice
from claude_airlock.dashboard.trace.views import TraceView, made_view
from claude_airlock.events import Event, Kind, Stage, Who
from claude_airlock.report.brief import PREVIEW_WIDTH
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def a_view(*events: Event) -> TraceView:
    """The view of a trace whose transcripts and records gave those events."""
    trace = SessionTrace(
        [], list(events), session_figures([], "/project"), "", 0, Flagged()
    )
    return made_view(Path("c.jsonl"), trace, 9.0)


def call(
    when: float, said: str, seconds: float | None = 10.0, **ended: object
) -> Event:
    """A call of Bash of a trace read whole, with how it ended where
    seconds says it did."""
    fields: dict = {"tool": "Bash", "id": said, "input": {"command": "make"}}
    if seconds is not None:
        fields |= {"failed": False, "output": "done", "seconds": seconds} | ended
    return Event(when, Who.CLAUDE, "bash", ["$ make"], fields, call=True)


def ran(when: float, pid: int, ppid: int, *argv: str) -> Event:
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values)


def connected(when: float, link: str, *during: str, **more: object) -> Event:
    values = {"transport": "tcp", "name": "x.test", "address": "10.0.0.9", "port": 443}
    if during:
        values["during"] = list(during)
    return Event(when, Who.SANDBOX, Kind.NET, ["tcp x.test"], values | more, link)


def followed(view: TraceView, *values: str) -> list[int]:
    return view.chosen(Choice(links=frozenset(values)))


# A call, the shell it ran and what that started, a connection one of
# them made during it and what became of it, and what ran under none
SESSION = (
    ran(1.0, 7, 1, "claude"),
    call(10.0, "toolu_1"),
    ran(11.0, 20, 7, "bash", "-c", "make"),
    ran(12.0, 21, 20, "cc", "a.c"),
    connected(13.0, "n1", "toolu_1"),
    connected(14.0, "n1.1"),
    Event(15.0, Who.CLAUDE, "reply", ["built"], {}),
    # A hook after the call, by claude: under no call
    ran(30.0, 22, 7, "sh", "hook.sh"),
    # What the build left running, long after: still the call's
    ran(40.0, 23, 21, "cc1"),
)


def test_an_event_is_followed_to_its_call_what_ran_under_it_and_their_connections():
    view = a_view(*SESSION)
    value = call_value("toolu_1")
    assert followed(view, value) == [1, 2, 3, 4, 5, 8]
    _, listed = view.events(Choice(), 0, 20)
    follows = [one["follow"] for one in listed]
    assert follows == ["", value, value, value, value, value, "", "", value]
    # A connection is followed by its call, and alone by its own link
    assert followed(view, "n1") == [4, 5]


def test_what_ties_an_event_to_no_other_is_not_offered_to_follow():
    lone = numbered(call(1.0, "toolu_9"), "4")
    events = [
        lone,
        # Refused, told in one line, during no call
        connected(2.0, "n5", outcome="refused"),
        # Opened and closed during no call: two lines
        connected(3.0, "n6"),
        connected(4.0, "n6.1"),
        # A result told apart, which its call shares
        numbered(call(5.0, "t", seconds=None), "5", stage=Stage.CALL),
        numbered(call(6.0, "t"), "5", stage=Stage.RESULT),
    ]
    view = a_view(*events)
    _, listed = view.events(Choice(), 0, 20)
    assert [one["follow"] for one in listed] == ["", "", "n6", "n6", "5", "5"]
    assert [one.get("alone", False) for one in listed] == [
        True,
        True,
        False,
        False,
        False,
        False,
    ]
    # What the filter would show of the lone ones: themselves alone
    assert followed(view, "4") == [0]
    assert followed(view, "n5") == [1]
    # An event of no link says nothing of it
    reply = Event(7.0, Who.CLAUDE, "reply", ["done"], {})
    _, (said,) = a_view(reply).events(Choice(), 0, 1)
    assert (said["follow"], "alone" in said) == ("", False)


def test_a_lone_call_of_a_subagent_is_followed_to_the_subagent():
    events = [
        numbered(call(1.0, "toolu_1", seconds=60.0), "1", subagent="a1"),
        numbered(call(2.0, "toolu_2"), "a1.1", Who.AGENT),
        Event(3.0, Who.AGENT, "reply", ["read it"], {}, "a1"),
    ]
    view = a_view(*events)
    _, listed = view.events(Choice(), 0, 10)
    # Its own number ties it alone, its subagent all it did
    assert [one["follow"] for one in listed] == ["a1", "a1", "a1"]
    assert [one.get("alone", False) for one in listed] == [True, True, False]
    assert followed(view, "a1") == [0, 1, 2]


def test_a_link_is_followed_by_what_the_page_follows_it_by():
    # As linkValue of events.js works it out, see events.test.mjs
    for link in ["7", "a3", "a3.7", "n2", "c3f9a1b2c4d5e"]:
        assert link_value(link) == link
    assert link_value("n2.8") == "n2"
    for link in ["", "a3.", "c3f9", "make it so", "7.2", "n1234567890123.4"]:
        assert link_value(link) is None


def test_a_command_says_the_call_it_ran_under_and_how_that_ended():
    commands = made_commands(list(SESSION)).kept
    claude, shell, cc, hook, cc1 = (one.said()["call"] for one in commands)
    assert claude is None
    assert hook is None
    assert shell == cc == cc1
    assert shell == {
        "follow": call_value("toolu_1"),
        "i": 1,
        "tool": "bash",
        "done": True,
        "failed": False,
        "exit": None,
        "meaning": "",
        "seconds": 10.0,
        "interrupted": False,
        "why": "",
        "programs": 3,
    }


def test_a_command_says_why_the_call_it_ran_under_was_made_and_is_found_by_it():
    asked = call(1.0, "t")
    asked.fields["input"]["description"] = f"Build\nthe  app {ESCAPES}"
    events = [
        asked,
        ran(2.0, 9, 1, "bash", "-c", "make"),
        ran(30.0, 10, 1, "sh", "hook.sh"),
    ]
    shell, hook = made_commands(events).kept
    # As the trace's why: says it, on one line, what is not shown dropped
    why = shell.said()["call"]["why"]
    assert why.startswith("Build\\nthe  app ")
    assert "\x1b" not in why
    assert "\n" not in why
    assert hook.said()["call"] is None
    # A search looks through it, of the commands under the call alone
    view = a_view(*events)
    found = view.commands(CommandQuery(texts=("app",)), 0, 10)[1]
    assert [one["pid"] for one in found] == [9]
    # Each command says it again: one a session made long is cut
    asked.fields["input"]["description"] = "x" * 100_000
    (shell,) = made_commands(events[:2]).kept
    assert shell.said()["call"]["why"] == "x" * PREVIEW_WIDTH + "..."
    # A call whose input says no reason, or none that is text, has none
    for described in ({}, {"description": 3}, None):
        odd = call(1.0, "t")
        odd.fields["input"] = (
            described if described is None else {"command": "make", **described}
        )
        (make,) = made_commands([odd, events[1]]).kept
        assert make.said()["call"]["why"] == ""


def test_a_failed_call_says_its_exit_code_where_its_result_does():
    output = f"Exit code 2\n{ESCAPES}" + "x" * 100_000
    events = [call(1.0, "t", failed=True, output=output), ran(2.0, 9, 1, "make")]
    (make,) = made_commands(events).kept
    under = make.said()["call"]
    assert (under["failed"], under["exit"]) == (True, 2)
    # Its output is the call's event's, given by the event's route alone
    assert "x" * 100 not in str(make.said())
    for said in ("Error: Exit code 127\nnot found", "Exit code 99999999999\n"):
        (make,) = made_commands(
            [call(1.0, "t", failed=True, output=said), events[1]]
        ).kept
        assert make.said()["call"]["exit"] == (127 if "127" in said else None)


def test_a_call_with_no_result_yet_is_running_and_its_result_holds_its_output():
    waiting = call(1.0, "t", seconds=None)
    waiting.fields["stage"] = Stage.CALL
    shell = ran(2.0, 9, 1, "bash")
    (running,) = made_commands([waiting, shell]).kept
    assert running.said()["call"]["done"] is False
    assert running.said()["call"]["i"] == 0
    result = Event(
        5.0,
        Who.CLAUDE,
        "bash",
        ["of: $ make"],
        {
            "stage": Stage.RESULT,
            "tool": "Bash",
            "id": "t",
            "failed": True,
            "output": "Exit code 1",
        },
        call=True,
    )
    later = ran(6.0, 10, 1, "after")
    commands = made_commands([waiting, shell, result, later]).kept
    first, after = (one.said()["call"] for one in commands)
    assert (first["done"], first["i"], first["exit"]) == (True, 2, 1)
    # Once its result came it no longer runs
    assert after is None
    view = a_view(waiting, shell, result, later)
    assert followed(view, call_value("t")) == [0, 1, 2]


def test_calls_that_ran_at_once_each_have_what_ran_then():
    events = [
        call(1.0, "a", seconds=20.0),
        call(2.0, "b", seconds=5.0),
        ran(3.0, 9, 1, "make"),
        ran(10.0, 10, 1, "make"),
    ]
    view = a_view(*events)
    a, b = call_value("a"), call_value("b")
    assert followed(view, a) == [0, 2, 3]
    assert followed(view, b) == [1, 2]
    # Followed by the one started last
    _, listed = view.events(Choice(), 0, 10)
    assert [one["follow"] for one in listed[2:]] == [b, a]
    assert followed(view, a, b) == [0, 1, 2, 3]


def beside(event: Event, container: str) -> Event:
    """An event of the record of a session in that container, as it names
    it."""
    event.fields["container"] = container
    return event


OWN, OTHER = "claude-proj", "claude-proj-2"
# Two sessions of one project side by side, each numbering its processes
# from 1: the conversation's call, its own session's make and the other's,
# the same command under the same pids, both opening a connection the
# trace says was made during the call
BESIDE = (
    beside(ran(1.0, 7, 1, "claude"), OWN),
    beside(ran(2.0, 7, 1, "claude"), OTHER),
    call(10.0, "toolu_1"),
    beside(ran(11.0, 20, 7, "bash", "-c", "make"), OWN),
    beside(ran(11.5, 20, 7, "bash", "-c", "make"), OTHER),
    beside(ran(12.0, 21, 20, "make"), OTHER),
    beside(connected(13.0, "n1", "toolu_1"), OWN),
    beside(connected(13.5, "n2", "toolu_1"), OTHER),
    beside(connected(14.0, "n2.1"), OTHER),
)


def tied_to(ties: list[tuple[str, ...]], value: str) -> list[int]:
    """The places of the events a value ties."""
    return [place for place, values in enumerate(ties) if value in values]


def test_of_two_sessions_side_by_side_a_call_has_what_ran_in_its_own_alone():
    value = call_value("toolu_1")
    ties = tied(BESIDE, sessions_all_along([OWN], OTHER))
    assert tied_to(ties.ties, value) == [2, 3, 6]
    assert ties.under == {0: (), 1: (), 3: (value,), 4: (), 5: ()}
    assert ties.ties[7:] == [("n2",), ("n2",)]
    # Where which is its own is not known, what ran then in either
    assert tied_to(tied(BESIDE).ties, value) == [2, 3, 4, 5, 6, 7, 8]


def test_an_id_a_session_wrote_is_followed_by_a_short_value():
    for said in (ESCAPES, "x" * 1_000_000, "", "c" + "0" * CALL_DIGITS):
        value = call_value(said)
        assert FOLLOWED.fullmatch(value)
        assert len(value) == CALL_DIGITS + 1
    assert tied([call(1.0, ESCAPES)]).ties == [(call_value(ESCAPES),)]


def test_a_value_that_ties_nothing_takes_nothing():
    view = a_view(*SESSION)
    for asked in (["nothing"], [",c,"], ["n1,n2"], [""], ["c" + "0" * 200]):
        choice = Choice(links=links_of(asked))
        assert view.chosen(choice) == [], asked
    choice = Choice(links=links_of(["n1", "nothing"]))
    assert view.chosen(choice) == [4, 5]


def numbered(event: Event, link: str, who: Who = Who.CLAUDE, **more: object) -> Event:
    """An event as the trace numbered it, see numbers.py."""
    event.link, event.who = link, who
    event.fields |= more
    return event


# A session whose trace numbered its calls: claude's first started the
# subagent a1, whose first call ran a build that connected somewhere,
# while the call that started it still ran
SUBAGENT = (
    ran(1.0, 7, 1, "claude"),
    numbered(call(10.0, "toolu_1", seconds=60.0), "1", subagent="a1"),
    numbered(call(12.0, "toolu_2"), "a1.1", Who.AGENT),
    ran(13.0, 20, 7, "bash", "-c", "make"),
    connected(14.0, "n1", "toolu_2"),
    connected(15.0, "n1.1"),
    Event(20.0, Who.AGENT, "reply", ["built"], {}, "a1"),
    Event(80.0, Who.CLAUDE, "reply", ["the subagent built it"], {}),
)


def test_a_subagent_is_followed_to_all_it_did_and_the_call_that_started_it():
    view = a_view(*SUBAGENT)
    assert followed(view, "a1") == [1, 2, 3, 4, 5, 6]
    assert followed(view, "a1.1") == [2, 3, 4, 5]
    # What ran under both calls is of each
    assert followed(view, "1") == [1, 3]
    _, listed = view.events(Choice(), 0, 20)
    follows = [one["follow"] for one in listed]
    assert follows == ["", "a1", "a1.1", "a1.1", "a1.1", "a1.1", "a1", ""]
    # A command says the call it ran under by its number
    _, build = made_commands(list(SUBAGENT)).kept
    assert build.said()["call"]["follow"] == "a1.1"


def test_a_result_told_apart_is_followed_by_the_number_of_its_call():
    issued = numbered(call(1.0, "t", seconds=None), "2", stage=Stage.CALL)
    result = Event(
        5.0,
        Who.CLAUDE,
        "bash",
        ["of: $ make"],
        {"stage": Stage.RESULT, "tool": "Bash", "id": "t", "failed": False},
        call=True,
    )
    assert tied([issued, result]).ties == [("2",), ("2",)]


def test_the_numbers_of_calls_and_subagents_are_followed_and_nothing_like_them():
    for value in ("7", "a1", "a1.12", "n2", "c" + "0" * CALL_DIGITS):
        assert FOLLOWED.fullmatch(value), value
    for value in ("a", "a1.", "7.3", ".7", "a1.2.3", "n2.8", "1" * 13, "A1"):
        assert not FOLLOWED.fullmatch(value), value
