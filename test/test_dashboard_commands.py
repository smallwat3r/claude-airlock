"""The commands of a session as the dashboard lists them (see
dashboard/trace/sections/commands.py): what a search looks through, how long
each ran and how it ended, and whether it went wrong."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from fakes import file_size_limit

from claude_airlock.dashboard.trace.sections.commands import (
    CommandQuery,
    CommandSort,
    made_commands,
)
from claude_airlock.dashboard.trace.views import TraceView, made_view
from claude_airlock.events import Event, Kind, Who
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
