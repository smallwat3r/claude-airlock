#!/usr/bin/env python3
"""--line-mode: the files a turn changed, said once it is over."""

from __future__ import annotations

import unittest.mock

import pytest
from transcribed import PROJECT, call, left_events, result

from claude_airlock.chat import edited
from claude_airlock.chat.edited import FilesChanged
from claude_airlock.events import Event
from claude_airlock.report.session_trace import trace_budget
from claude_airlock.report.transcripts.transcript import WalkOptions


def walked(entries: list[dict], live: bool) -> list[Event]:
    """The events of a transcript as a chat follows it, live, or as a
    trace has it once it is all there, each call with its result."""
    options = WalkOptions(live=live, budget=trace_budget())
    return left_events(entries, [], PROJECT, options)


def changed_by(entries: list[dict], live: bool = True) -> str:
    files = FilesChanged(PROJECT)
    for event in walked(entries, live):
        files.take(event)
    return files.said()


def noted(*paths: str) -> dict:
    """What Claude Code notes with the result of a command that changed
    files."""
    return {"toolUseResult": {"bashEditDiff": {"changedFiles": list(paths)}}}


@pytest.mark.parametrize("live", [True, False])
def test_the_files_the_calls_of_a_turn_changed_are_said_once(live: bool):
    entries = [
        call("e1", "Edit", file_path="/p/src/a.py", old_string="a", new_string="b"),
        result("e1", "done"),
        # Refused, or failed: nothing was changed
        call("w1", "Write", second=3, file_path="/p/b.py", content="x"),
        result("w1", "denied", second=4, failed=True),
        call("b1", "Bash", second=5, command="make fmt"),
        result("b1", "", second=6, **noted("/p/notes.md", "/etc/hosts")),
        # Changed again, said once
        call("e2", "Edit", second=7, file_path="/p/src/a.py", old_string="b"),
        result("e2", "done", second=8),
    ]
    assert changed_by(entries, live) == "3 files: src/a.py, notes.md, /etc/hosts"


def test_a_file_is_changed_once_its_call_says_so():
    files = FilesChanged(PROJECT)
    asked, done = walked(
        [
            call("e1", "Edit", file_path="/p/a.py", old_string="a", new_string="b"),
            result("e1", "done"),
        ],
        live=True,
    )
    files.take(asked)
    assert files.said() == ""
    files.take(done)
    assert files.said() == "1 file: a.py"
    # Asked again, none since
    assert files.said() == ""


def test_past_the_files_named_the_others_are_counted():
    entries = [
        entry
        for n in range(12)
        for entry in (
            call(f"e{n}", "Write", file_path=f"/p/f{n}", content=""),
            result(f"e{n}"),
        )
    ]
    named = ", ".join(f"f{n}" for n in range(edited.NAMED))
    assert changed_by(entries) == f"12 files: {named}, and 2 more"
    with unittest.mock.patch.object(edited, "MOST_FILES", 11):
        assert changed_by(entries) == f"11 or more files: {named}, and the others"


def test_a_name_is_said_on_one_line_and_cleaned():
    entries = [call("b1", "Bash"), result("b1", **noted("/p/a\nb\x1b[2J"))]
    assert changed_by(entries) == "1 file: a\\nb[2J"


def test_calls_that_never_end_are_not_kept_for_good():
    files = FilesChanged(PROJECT)
    with unittest.mock.patch.object(edited, "MOST_WAITING", 2):
        for event in walked(
            [
                call(f"e{n}", "Edit", file_path=f"/p/{n}", old_string="a")
                for n in range(3)
            ],
            live=True,
        ):
            files.take(event)
    assert list(files._waiting) == ["e1", "e2"]
