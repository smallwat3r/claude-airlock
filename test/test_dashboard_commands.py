"""The commands of a session as the dashboard lists them (see
dashboard/trace/sections/commands.py): what a search looks through, how long
each ran and how it ended, whether it went wrong, and the tree of them a
page draws, each under the program that started it."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from dashboard_harness import sessions_all_along
from fakes import file_size_limit

from claude_airlock.dashboard.trace.sections import commands as commands_section
from claude_airlock.dashboard.trace.sections.commands import (
    CommandQuery,
    CommandSort,
    TreeBounds,
    made_commands,
)
from claude_airlock.dashboard.trace.ties import tied
from claude_airlock.dashboard.trace.views import (
    Section,
    TraceView,
    made_view,
    unmade_view,
)
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

# Commands enough, each saying enough, that a sort of what they say goes
# past what SQLite holds of it in memory, as those of a long session do
SPILLED = 1500


def ran(pid: int, ppid: int, *argv: str, when: float = 1.0, **fields: object) -> Event:
    """A program started, as the record of processes gives it."""
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values | fields)


def test_a_search_looks_through_small_letters_every_python_has_alike():
    # A capital letter Unicode assigned after 15.1, which a Python that
    # knows it lowers and an older one leaves: the views of either are
    # searched alike
    (echo,) = made_commands([ran(10, 1, "echo", "ꟋAΑΣ")]).kept
    assert echo.text.split() == ["echo", "Ɤaας"]


def test_a_command_says_how_long_it_ran_and_how_it_ended_where_known():
    events = [
        ran(10, 1, "make", "test", ended=4.5, code=2),
        ran(11, 1, "sleep", "9", when=2.0, ended=3.0, signal=9),
        ran(12, 1, "node", "server.js", when=3.0),
        # What is no time, code or signal is none
        ran(13, 1, "true", when=4.0, ended="5", code=True, signal=1.5),
        ran(14, 1, "ls", when=5.0, ended=5.5),
        ran(15, 1, "yes", when=6.0, ended=float("nan")),
        ran(16, 1, "yes", when=6.0, ended=float("inf")),
    ]
    made, slept, served, true, listed, *unended = made_commands(events).kept
    assert [one.ran for one in unended] == [None, None]
    assert (made.ran, made.said()["code"], made.said()["exit"]) == (3.5, 2, "exit 2")
    assert (slept.ran, slept.said()["exit"]) == (1.0, "killed by SIGKILL")
    assert (served.ran, served.said()["exit"]) == (None, "")
    assert (true.ran, true.code, true.signal) == (None, None, None)
    assert (listed.said()["ran"], listed.said()["exit"]) == (0.5, "")
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    view = made_view(Path("c.jsonl"), trace, 9.0)

    def chosen(query: CommandQuery) -> list[int]:
        return [one["pid"] for one in view.commands(query, 0, 100)[1]]

    # The longest first, those whose end is not known last either way
    assert chosen(CommandQuery(sort="ran", descending=True)) == [
        10,
        11,
        14,
        12,
        13,
        15,
        16,
    ]
    assert chosen(CommandQuery(sort="ran")) == [14, 11, 10, 12, 13, 15, 16]


def test_a_command_went_wrong_by_how_it_ended_or_else_by_the_call_it_ran_under():
    events = [
        ran(10, 1, "make", "test", ended=4.5, code=2),
        ran(11, 1, "sleep", "9", when=2.0, ended=3.0, signal=9),
        ran(12, 1, "true", when=3.0, ended=3.5, code=0),
        ran(13, 1, "node", "server.js", when=4.0),
    ]
    commands = made_commands(events)
    _made, _slept, true, served = commands.kept
    assert [one.failed for one in commands.kept] == [True, True, False, False]
    assert commands.said()["failed"] == 2
    # Where how it ended is not known, the call it ran under says
    assert dataclasses.replace(served, under={"failed": True}).failed
    assert not dataclasses.replace(served, under={"failed": False}).failed
    # Where it is, that says more than the call: a program that ended
    # well under a call that failed did not fail
    assert not dataclasses.replace(true, under={"failed": True}).failed
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    view = made_view(Path("c.jsonl"), trace, 9.0)
    failed = view.commands(CommandQuery(frozenset({"failed"})), 0, 100)[1]
    assert [one["pid"] for one in failed] == [10, 11]
    others = view.commands(CommandQuery(not_is=frozenset({"failed"})), 0, 100)[1]
    assert [one["pid"] for one in others] == [12, 13]


def test_a_page_far_down_a_long_list_is_given_with_no_room_to_write(tmp_path: Path):
    # The dashboard's /tmp holds 16 MB: a sort SQLite puts aside there runs
    # out of room on the last page of a long list, where the first one
    # needs none
    events = [
        ran(10 + n, 1, "echo", f"{n:05}", "x" * 2000, when=1.0 + n)
        for n in range(SPILLED)
    ]
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    made = made_view(Path("c.jsonl"), trace, 9.0)
    made.save(tmp_path / "view", {})
    stored = TraceView.opened(tmp_path / "view", Path("c.jsonl"))
    assert stored is not None
    last = [10 + n for n in range(SPILLED - 50, SPILLED)]
    first = [10 + n for n in range(50)]
    # By when and by command line as they ran, the others alike in each and
    # so in the order they ran either way
    ordered = (CommandSort.WHEN, CommandSort.COMMAND)
    for view in (made, stored):
        with file_size_limit(1 << 20):
            for sort in CommandSort:
                for descending in (False, True):
                    query = CommandQuery(sort=sort, descending=descending)
                    total, said = view.commands(query, SPILLED - 50, 50)
                    pids = first[::-1] if descending and sort in ordered else last
                    assert total == SPILLED
                    assert [one["pid"] for one in said] == pids, (sort, descending)


def test_commands_are_chosen_by_the_name_of_their_program():
    events = [
        ran(10, 1, "node", "server.js"),
        ran(11, 1, "npm", "run", "node-build", when=2.0),
        ran(12, 1, "Node", "x.js", when=3.0),
        ran(13, 1, "bash", "-c", "true", when=4.0),
    ]
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    view = made_view(Path("c.jsonl"), trace, 9.0)

    def chosen(query: CommandQuery) -> list[int]:
        return [one["pid"] for one in view.commands(query, 0, 100)[1]]

    # By the program, not by a word of its command line, in either case
    assert chosen(CommandQuery(programs=frozenset({"node"}))) == [10, 12]
    assert chosen(CommandQuery(programs=frozenset({"node", "bash"}))) == [10, 12, 13]
    assert chosen(CommandQuery(not_programs=frozenset({"node"}))) == [11, 13]
    assert chosen(CommandQuery(programs=frozenset({"nothing"}))) == []


def connected(
    pid: int, when: float, wrong: Wrong = Wrong.NO, **fields: object
) -> Event:
    """A connection a process opened, as the record of connections gives
    it: refused where it went wrong."""
    values = {"transport": "tcp", "address": "10.0.0.9", "port": 443}
    values |= {"process": {"pid": pid}} | fields
    return Event(when, Who.SANDBOX, Kind.NET, ["opened"], values, wrong=wrong)


def test_the_tree_puts_each_program_under_the_one_that_started_it():
    events = [
        ran(7, 1, "claude", when=1.0),
        ran(8, 7, "bash", "-c", "make test", when=2.0, ended=9.0, code=2),
        ran(9, 8, "make", "test", when=2.5, ended=8.5, code=2),
        # A fork of make, which is make still: what it starts is make's
        ran(10, 9, "make", "test", when=3.0),
        ran(11, 10, "cc", "-c", "a.c", when=3.5, ended=4.0, code=0),
        ran(12, 99, "orphan", when=6.0, ended=6.5, code=0),
        connected(11, 3.6),
        connected(11, 3.7, Wrong.THROUGHOUT),
        # What became of a connection is no new one
        connected(11, 3.9, stage="outcome"),
        Event(12.0, Who.CLAUDE, Kind.STEP, ["done"], {}),
    ]
    tree = made_commands(events).tree()
    programs = tree["programs"]
    assert [(one["name"], one["up"]) for one in programs] == [
        ("claude", None),
        ("bash", 0),
        ("make", 1),
        ("cc", 2),
        ("orphan", None),
    ]
    # Each by the place of its event, which a query of its tree names
    assert [one["i"] for one in programs] == [0, 1, 2, 4, 5]
    claude, bash, _, cc, _ = programs
    assert (claude["ran"], bash["ran"], bash["exit"], bash["failed"]) == (
        None,
        7.0,
        "exit 2",
        True,
    )
    assert bash["line"] == "bash -c make test"
    assert (cc["opened"], cc["opens"]) == ([[3.6, False], [3.7, True]], 2)
    assert claude["opened"] == bash["opened"] == []
    # What a program not known to have ended ran to, as far as the trace
    # tells: its last event, Claude's or the sandbox's
    assert (tree["end"], tree["all"], tree["kept"]) == (12.0, 5, 5)


# Two sessions of one project side by side, each numbering its processes
# from 1, the other running the very same command line as this
# conversation's own under the same pids: only the container tells them
# apart
OWN, OTHER = "claude-proj", "claude-proj-2"
# The first known for the conversation's own
KNOWN = sessions_all_along([OWN], OTHER)
BESIDE = (
    ran(1, 0, "docker-init", when=1.0, container=OWN),
    ran(7, 1, "claude", when=1.1, container=OWN),
    ran(1, 0, "docker-init", when=2.0, container=OTHER),
    ran(7, 1, "claude", when=2.1, container=OTHER),
    # The conversation's call, during which its own session runs make
    Event(
        5.0,
        Who.CLAUDE,
        "bash",
        ["$ make test"],
        {
            "tool": "Bash",
            "id": "toolu_1",
            "input": {"command": "make test", "description": "run the tests"},
            "failed": False,
            "seconds": 10.0,
        },
        call=True,
    ),
    ran(30, 7, "bash", "-c", "make test", when=5.1, container=OWN),
    ran(31, 30, "make", "test", when=5.2, container=OWN),
    ran(30, 7, "bash", "-c", "make test", when=6.0, container=OTHER),
    ran(31, 30, "make", "test", when=6.1, container=OTHER),
    connected(31, 6.5, container=OTHER, name="registry.npmjs.org"),
    connected(7, 7.0, container=OWN, name="api.anthropic.com"),
)


def test_of_two_sessions_side_by_side_the_tab_ties_its_own_and_names_the_other():
    commands = made_commands(list(BESIDE), tied(list(BESIDE), KNOWN))
    said = [one.said() for one in commands.kept]
    # Each under the program that started it in its own container
    assert [one.up for one in commands.kept] == [None, 0, None, 2, 1, 4, 3, 6]
    # The conversation's call ran its own programs alone
    why = [(one["call"] or {}).get("why") for one in said]
    assert why == [None, None, None, None, "run the tests", "run the tests", None, None]
    assert said[4]["call"]["programs"] == 2
    # Each connection with the process of its container
    reached = [[place["name"] for place in one["reached"]] for one in said]
    assert reached[1] == ["api.anthropic.com"]
    assert reached[7] == ["registry.npmjs.org"]
    assert reached[3] == reached[5] == []
    # The other's commands named by their container, in the list and in
    # the tree
    told = ["", "", OTHER, OTHER, "", "", OTHER, OTHER]
    assert [one["container"] for one in said] == told
    assert [one["container"] for one in commands.tree()["programs"]] == told


def test_where_its_own_session_is_not_known_each_command_is_named_by_its_container():
    commands = made_commands(list(BESIDE))
    said = [one.said() for one in commands.kept]
    assert [one.up for one in commands.kept] == [None, 0, None, 2, 1, 4, 3, 6]
    assert [one["container"] for one in said] == [OWN, OWN, OTHER, OTHER] * 2
    # The connection of the conversation's claude is not the other's
    assert commands.kept[3].reached == ()
    # Of one session alone, none is
    (alone,) = made_commands([ran(7, 1, "claude", container=OWN)]).kept
    assert alone.said()["container"] == ""
    known = made_commands(BESIDE[:2], tied(BESIDE[:2], KNOWN))
    assert [one.said()["container"] for one in known.kept] == ["", ""]


def test_a_view_ties_its_own_programs_alone_and_names_the_others():
    trace = SessionTrace(
        [], list(BESIDE), session_figures([], "/project"), "", 0, Flagged()
    )
    view = made_view(Path("c.jsonl"), trace, 9.0, sessions=KNOWN)
    _, listed = view.commands(CommandQuery(), 0, 100)
    assert [one["container"] for one in listed] == ["", "", OTHER, OTHER] * 2
    assert [(one["call"] or {}).get("why") for one in listed][4:] == [
        "run the tests",
        "run the tests",
        None,
        None,
    ]


def test_the_tree_says_each_call_once_and_holds_the_first_programs(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(commands_section, "TREE", TreeBounds(programs=2, why=10))
    under = {
        "follow": "3",
        "i": 4,
        "tool": "bash",
        "done": True,
        "failed": False,
        "exit": 1,
        "meaning": "m" * 20,
        "interrupted": False,
        "seconds": 2.0,
        "why": "w" * 20,
    }
    commands = made_commands([ran(10 + n, 1, "echo", when=n) for n in range(3)])
    kept = tuple(dataclasses.replace(one, under=under) for one in commands.kept)
    tree = dataclasses.replace(commands, kept=kept).tree()
    assert len(tree["programs"]) == 2
    assert (tree["all"], tree["kept"]) == (3, 3)
    assert [one["call"] for one in tree["programs"]] == ["3", "3"]
    # How it ended as the list says it, what its exit code means cut short
    assert tree["calls"] == {
        "3": {
            "i": 4,
            "tool": "bash",
            "why": "w" * 10 + "...",
            "done": True,
            "failed": False,
            "exit": 1,
            "meaning": "m" * 10 + "...",
            "interrupted": False,
        }
    }


def test_a_tree_of_commands_is_a_program_and_all_it_started(tmp_path: Path):
    events = [
        ran(7, 1, "claude", when=1.0),
        ran(8, 7, "bash", "-c", "make", when=2.0),
        ran(9, 8, "make", when=3.0),
        ran(10, 9, "cc", when=4.0),
        ran(11, 7, "rg", "x", when=5.0),
    ]
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    made = made_view(Path("c.jsonl"), trace, 9.0)
    made.save(tmp_path / "view", {})
    stored = TraceView.opened(tmp_path / "view", Path("c.jsonl"))
    assert stored is not None
    for view in (made, stored):

        def chosen(query: CommandQuery, of: TraceView = view) -> list[int]:
            return [one["pid"] for one in of.commands(query, 0, 100)[1]]

        assert chosen(CommandQuery(trees=frozenset({1}))) == [8, 9, 10]
        assert chosen(CommandQuery(trees=frozenset({2, 4}))) == [9, 10, 11]
        assert chosen(CommandQuery(trees=frozenset({0}))) == [7, 8, 9, 10, 11]
        # With the other choices, and what is no place takes nothing
        cc = CommandQuery(trees=frozenset({0}), programs=frozenset({"cc"}))
        assert chosen(cc) == [10]
        assert chosen(CommandQuery(trees=frozenset({-1}))) == []
        # And all but some trees
        assert chosen(CommandQuery(not_trees=frozenset({1}))) == [7, 11]
        assert chosen(CommandQuery(not_trees=frozenset({2, 4}))) == [7, 8]
        tree = view.section(Section.PROCESSES)
        assert [one["up"] for one in tree["programs"]] == [None, 0, 1, 2, 0]


def test_a_program_far_down_a_line_is_found_under_the_nearest_that_started_it(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(commands_section, "TREE", TreeBounds(depth=3))
    events = [ran(10 + n, 9 + n, "sh", f"{n}", when=n) for n in range(6)]
    assert made_commands(events).lines() == [
        ",0,",
        ",1,0,",
        ",2,1,0,",
        ",3,",
        ",4,3,",
        ",5,4,3,",
    ]


def test_a_view_without_a_tree_of_programs_has_the_tree_of_none():
    view = unmade_view(Path("c.jsonl"), 9.0, "could not be read", None)
    assert view.section(Section.PROCESSES) == {
        "programs": [],
        "calls": {},
        "all": 0,
        "kept": 0,
        "end": None,
    }
