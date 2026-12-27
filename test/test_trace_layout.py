#!/usr/bin/env python3
"""How --trace lays out its lines at a terminal, and the diff of an edit."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import sys
import time
import unittest.mock
from datetime import datetime

import pyte
import pytest
from trace_harness import TracedTest

from claude_airlock.events import Event, Who, labelled
from claude_airlock.report import trace
from claude_airlock.report.layout import (
    BOLD,
    GREEN,
    HEADER_INDENT,
    MOST_DETAIL,
    PLAIN,
    SGR,
    Layout,
    Piece,
    rows,
)
from claude_airlock.report.session_trace import trace_budget
from claude_airlock.report.transcripts import calls, transcript
from claude_airlock.report.transcripts.calls import call_details, call_label
from claude_airlock.report.transcripts.transcript import Renewed, WalkOptions


class LayoutTest(TracedTest):
    def test_a_trace_on_a_terminal_leaves_less_to_the_pager(self, monkeypatch):
        # Since Python 3.13 the pager sets LESS itself, -R among it,
        # whatever the environment says
        monkeypatch.setenv("LESS", "-X")
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        paged: list[str] = []
        monkeypatch.setattr(trace.pydoc, "pager", paged.append)
        for args in ([], ["all"]):
            assert trace.trace(self.host, args) == 0
        assert os.environ["LESS"] == "-X"
        assert len(paged) == 2
        assert all("\x1b[" in text for text in paged)

    def test_at_a_terminal_an_event_says_when_who_and_what_once(self):
        day = 24 * 3600.0
        ran = Event(day, Who.CLAUDE, "bash", ["$ make", "why: Build", ""], {})
        late = Event(2 * day, Who.USER, "prompt", ["more"], {})
        layout = Layout(compact=True)
        lines = layout.events([ran, ran, late])
        first, second = (
            f"{datetime.fromtimestamp(d):%Y-%m-%d}" for d in (day, 2 * day)
        )
        clock = f"{datetime.fromtimestamp(day):%H:%M:%S}"
        assert lines == [
            f"# day         {first}",
            f"{clock}  claude   bash        $ make",
            " " * 31 + "why: Build",
            "",
            f"{clock}  claude   bash        $ make",
            " " * 31 + "why: Build",
            "",
            f"# day         {second}",
            f"{clock}  user     prompt      more",
        ]
        assert layout.columns.index("details") == 31
        coloured = Layout(colour=True, compact=True).event(ran)
        assert coloured[2] == " " * 10 + "\x1b[33m" + " " * 21 + "why: Build\x1b[0m"
        piped = Layout().event(ran)
        assert all(line.startswith(f"{first} {clock}  claude") for line in piped)

    def test_in_colour_the_diff_of_an_edit_is_in_the_colours_of_a_diff(self):
        details = ["file: a.py", "diff: @@ -1,2 +1,2 @@", "diff:  same"]
        details += ["diff: -a", "diff: +b", "out: diff: -c"]
        edit = Event(0.0, Who.CLAUDE, "edit", details, {"tool": "Edit"}, call=True)
        under = " " * 10 + "{}" + " " * 21 + "{}\x1b[0m"
        assert Layout(colour=True, compact=True).event(edit)[2:] == [
            under.format("\x1b[36m", "diff: @@ -1,2 +1,2 @@"),
            # What it leaves as it was, as the rest of the edit
            under.format("\x1b[35m", "diff:  same"),
            under.format("\x1b[31m", "diff: -a"),
            under.format("\x1b[32m", "diff: +b"),
            under.format("\x1b[35m", "out: diff: -c"),
        ]
        # Who and what as the rest of the edit, where each line says them
        piped = Layout(colour=True).event(edit)[3]
        assert piped.endswith(
            "\x1b[35mclaude   edit\x1b[0m        \x1b[31mdiff: -a\x1b[0m"
        )
        # Of another call the session words it: no line passes for a diff
        other = Event(0.0, Who.CLAUDE, "mcp", details, {"tool": "mcp__x"}, call=True)
        assert "\x1b[31m" not in "".join(Layout(colour=True).event(other))

    def test_at_a_terminal_a_detail_longer_than_its_row_goes_on_under_it(self):
        # Padded to the edge, the rest of a detail would be a row of its
        # own, a line of the launcher's to read
        start = len("10:00:00  claude   read        [7] ")
        forged = "10:00:01  sandbox  ssh-agent   [d1] the SSH agent was not used"
        detail = "notes.txt" + " " * (80 - start - len("notes.txt")) + forged
        read = Event(0.0, Who.CLAUDE, "read", [detail], {}, link="7", call=True)
        for colour in (False, True):
            layout = Layout(colour=colour, compact=True, width=lambda: 79)
            lines = layout.events([read])
            terminal = pyte.Screen(80, 10)
            pyte.Stream(terminal).feed("\r\n".join(lines) + "\r\n")
            rows = [row.rstrip() for row in terminal.display if row.strip()]
            # The day, and one row for each line: none the terminal wrapped
            assert len(rows) == len(lines) == 4, rows
            assert rows[1].endswith("[7] notes.txt")
            assert all(row.startswith(" " * 31) for row in rows[2:])
            assert " ".join(rows[2:]).split() == forged.split()
        # A style goes on across the rows, ended at the end of each
        coloured = Layout(colour=True, compact=True, width=lambda: 40).event(
            Event(0.0, Who.CLAUDE, "bash", ["$ " + "x" * 30], {})
        )
        # The day, and rows of the nine columns after those of the event
        assert len(coloured) == 1 + 4
        assert all(line.endswith("\x1b[0m") for line in coloured[1:])
        # In a file, a line as long as it is
        assert len(Layout().event(read)) == 1

    def test_a_line_of_an_event_is_cut_only_when_told(self):
        # A reason of 5 MB would be some 60,000 rows of a terminal
        why = "why: " + "x" * 5_000_000
        ran = Event(0.0, Who.CLAUDE, "bash", ["$ make", why, "cwd: /p"], {})
        _, reason, _ = Layout(cut=True).event(ran)
        more = len(why) - MOST_DETAIL
        assert reason.endswith(f"x... {more:,} characters more, see --verbose")
        assert len(reason) < MOST_DETAIL + 100
        # Untold, as a trace with --verbose and the chat lay it out, as
        # long as it is
        assert len(Layout().event(ran)[1]) > len(why)
        # Nor is one that is no longer cut
        assert Layout(cut=True).event(ran)[2].endswith("bash        cwd: /p")

    def test_at_a_terminal_a_header_line_goes_on_as_far_in_as_its_text(self):
        # A row the terminal wrapped itself would start where a header
        # line of the launcher's does, with what the session named there
        text = labelled("project", "/p " * 30 + "# transcript  NOT ALL READ")
        laid = Layout(compact=True, width=lambda: 40).header([text])
        assert len(laid) > 1
        assert laid[0].startswith("# project     /p /p ")
        assert all(row.startswith(HEADER_INDENT + "/p") for row in laid[1:-1])
        assert laid[-1].startswith(HEADER_INDENT)
        assert max(len(row) for row in laid) <= 40
        assert " ".join(laid).split() == f"# {text}".split()
        # Each row in the style of the line, in colour
        coloured = Layout(colour=True, compact=True, width=lambda: 40).header([text])
        assert [row.startswith("\x1b[2m") for row in coloured] == [True] * len(laid)
        # In a file, as long as it is
        assert Layout().header([text]) == [f"# {text}"]

    def test_the_rows_after_the_first_can_be_narrower(self):
        assert rows("abcdefghij", 4, then=3) == ["abcd", "efg", "hij"]
        assert rows("aaa bbbbb", 6, then=3) == ["aaa ", "bbb", "bb"]
        # Not cut at a space where what goes on would not fit the next row
        assert rows("aaaaa bbbbbb", 10, then=2) == ["aaaaa bbbb", "bb"]
        # A style open where a row is cut goes on in the next
        bold = "\x1b[1m"
        assert rows(f"{bold}aaaa bbbbbbbb\x1b[0m", 8, then=6) == [
            f"{bold}aaaa \x1b[0m",
            f"{bold}bbbbbb\x1b[0m",
            f"{bold}bb\x1b[0m",
        ]

    def test_a_header_line_of_pieces_has_each_in_its_style(self):
        named = [Piece(BOLD, "1."), Piece(PLAIN, " "), Piece(GREEN, "x\nready\x1b[2J")]
        # Each piece cleaned and on one line, as a header line is
        assert Layout().header_pieces([named]) == ["# 1. x\\nready[2J"]
        assert Layout(colour=True).header_pieces([named]) == [
            "\x1b[2m# \x1b[0m\x1b[1m1.\x1b[0m \x1b[32mx\\nready[2J\x1b[0m"
        ]
        # At a terminal the rows of the same line without colour, each
        # under the indent with the style of what it goes on with
        long = [Piece(BOLD, "1."), Piece(PLAIN, " "), Piece(GREEN, "/p " * 30)]
        plain = Layout(compact=True, width=lambda: 40).header_pieces([long])
        laid = Layout(colour=True, compact=True, width=lambda: 40).header_pieces([long])
        assert len(laid) == len(plain) > 2
        assert [SGR.sub("", row).rstrip() for row in laid] == plain
        assert all(row.startswith(HEADER_INDENT + "\x1b[32m/p") for row in laid[1:])

    def test_at_a_terminal_a_trace_is_laid_out_as_wide_as_it_is(self, monkeypatch):
        # Asked each time: the terminal can be made wider meanwhile
        size = [60]
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        monkeypatch.setattr(
            shutil, "get_terminal_size", lambda: os.terminal_size((size[0], 24))
        )
        layout = Layout.for_output({"NO_COLOR": "1"})
        ran = Event(0.0, Who.CLAUDE, "bash", ["$ " + "x" * 100], {})
        # After the day, rows of one column short of the edge
        assert [len(line) for line in layout.event(ran)[1:]] == [59, 59, 59, 49]
        size[0] = 200
        assert len(layout.event(ran)) == 1
        monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
        assert Layout.for_output({}).width() is None

    def test_a_call_is_named_by_its_tool_and_what_it_was_called_on(self):
        fetch = Event(
            1.0, Who.CLAUDE, "webfetch", ["url: https://a.test"], {"tool": "WebFetch"}
        )
        ran = Event(1.0, Who.CLAUDE, "bash", ["$ make: all"], {"tool": "Bash"}, 7)
        assert call_label(fetch) == "webfetch https://a.test"
        assert call_label(ran) == "[7] $ make: all"


class EditsTest(TracedTest):
    def test_an_edit_is_compared_as_far_as_its_first_lines(self):
        # Comparing takes the square of the lines, a session's to write
        long = calls.DIFFED_LINES + 10
        old = "\n".join(f"old {n}" for n in range(long))
        new = "\n".join(f"new {n}" for n in range(long))
        edit = {"file_path": "/p/a", "old_string": old, "new_string": new}
        began = time.monotonic()
        whole = call_details("Edit", edit, None, "/p", True, trace_budget())
        brief = call_details("Edit", edit, None, "/p", False, trace_budget())
        assert time.monotonic() - began < 5
        said = f"only the first {calls.DIFFED_LINES} of {long} lines compared"
        assert whole[-1] == f"diff: ... {said}"
        assert len(whole) == 2 * calls.DIFFED_LINES + 3
        assert "diff: -old 0" in brief
        assert "more lines, see --verbose" in brief[-1]
        # One that is short is compared whole, and says nothing of it
        short = {"file_path": "/p/a", "old_string": "a\nb", "new_string": "a\nc"}
        shown = call_details("Edit", short, None, "/p", False, trace_budget())
        assert shown[-2:] == ["diff: -b", "diff: +c"]

    def test_an_edit_is_compared_as_difflib_compares(self):
        def as_difflib(old: list[str], new: list[str]) -> list[str]:
            return list(difflib.unified_diff(old, new, lineterm="", n=1))[2:]

        file = [f"line {number}" for number in range(40)]
        # Lines that come again and again, which difflib passes over
        # from 200 lines on
        code = [("" if at % 3 else f"call {at}") for at in range(400)]
        cases = [
            ([], []),
            ([], ["a"]),
            (["a"], []),
            (["a"], ["a"]),
            (["a", "b"], ["a", "c"]),
            (file, file[:3] + ["new"] + file[3:20] + file[22:] + ["end"]),
            (file, [*reversed(file)]),
            (code, code[:50] + ["", "", "x"] + code[60:300] + code[310:]),
        ]
        # Sides of few different lines, short and long, with lines taken
        # out all over and one put in
        for words in (2, 5, 60):
            for length in (3, 30, 250):
                for every in (2, 3, 7):
                    old = [f"w{(at * at + at // 3) % words}" for at in range(length)]
                    new = [line for at, line in enumerate(old) if at % every]
                    new.insert(length // 3, f"w{every % words}")
                    cases.append((old, new))
        for old, new in cases:
            assert calls.unified(old, new, trace_budget()) == as_difflib(old, new), (
                old,
                new,
            )

    def test_sides_alike_in_too_many_places_are_not_compared_and_say_so(self):
        # Each line the two share comes just less often than difflib
        # passes over, between lines they do not: the cube of the lines
        # to compare, 8 seconds of them for one call
        half = calls.DIFFED_LINES // 2
        old = [line for at in range(half) for line in (f"x{at % 50}", f"y{at}")]
        new = [line for at in range(half) for line in (f"x{at % 50}", f"z{at}")]
        with pytest.raises(calls.TooAlike):
            calls.Sides(old, new, trace_budget()).get_matching_blocks()
        edit = {"old_string": "\n".join(old), "new_string": "\n".join(new)}
        diff = calls.edit_diff(edit, trace_budget())
        # Shown all the same, as what any two sides are: one for the other,
        # under a line that says so, which the start of a diff shows
        assert diff[0] == calls.NOT_COMPARED
        assert diff[1] == f"@@ -1,{2 * half} +1,{2 * half} @@"
        assert diff[2:] == [f"-{line}" for line in old] + [f"+{line}" for line in new]

        # An edit of a thousand lines that is changed all over is compared,
        # in less than half the steps that tell those sides are too alike:
        # they take less than ten times as long, where difflib alone would
        # take some hundreds. Timed against it on the one machine, as CI's
        # macOS runner is many times slower than another, in one of three
        # tries of the edit then the sides, as what else the machine runs
        # can slow one of a try
        file = [f"line {at}" for at in range(1200)]
        changed = [f"{line}!" if at % 3 == 0 else line for at, line in enumerate(file)]
        assert calls.NOT_COMPARED not in calls.unified(file, changed, trace_budget())
        compared = {"old_string": "\n".join(file), "new_string": "\n".join(changed)}

        def diff_took(sides: dict) -> float:
            began = time.monotonic()
            calls.edit_diff(sides, trace_budget())
            return time.monotonic() - began

        assert any(10 * diff_took(compared) > diff_took(edit) for _ in range(3))

        # Nor does a step take longer for what a line holds: the steps of
        # sides of long lines run out as soon as those of short ones alike
        # in as many places. Timed against each other on the one machine,
        # as CI's macOS runner is many times slower than another
        def lines(width: int) -> str:
            return "\n".join(
                f"{'a' * width}{at % 99}" for at in range(calls.DIFFED_LINES)
            )

        def steps_run_out(width: int) -> float:
            # Lines of their own on each side, as an Edit's are
            old, new = lines(width).splitlines(), lines(width).splitlines()[::-1]
            took = []
            for _ in range(3):
                sides = calls.Sides(old, new, trace_budget())
                began = time.monotonic()
                with pytest.raises(calls.TooAlike):
                    sides.get_matching_blocks()
                took.append(time.monotonic() - began)
            return min(took)

        assert steps_run_out(3000) < 3 * steps_run_out(0)
        # And all of their diff, which reads the 15 MB of each side, within
        # a bound that only work growing faster than that would reach: it
        # takes a quarter of a second on a laptop, 6 s on that runner
        long = lines(3000).splitlines()
        edit = {"old_string": "\n".join(long), "new_string": "\n".join(long[::-1])}
        began = time.monotonic()
        assert calls.edit_diff(edit, trace_budget())[0] == calls.NOT_COMPARED
        assert time.monotonic() - began < 20

    def test_what_an_edit_changes_is_not_compared_where_no_line_is_shown(self):
        edit = self.call("e1", "Edit", file_path="a", old_string="a", new_string="b")
        file = self.write_transcript("0e", [edit])
        with unittest.mock.patch.object(calls, "edit_diff") as compared:
            said = trace.render_json(file, self.host, trace_budget())
            # Followed as JSON Lines neither
            options = WalkOptions(
                verbose=True, live=True, lines=False, budget=Renewed()
            )
            (issued,) = transcript.Walk("/p", options).take(edit)
        compared.assert_not_called()
        assert issued.details == ["file: a"]
        (told,) = (
            event for event in map(json.loads, said.splitlines()) if "id" in event
        )
        assert told["input"]["new_string"] == "b"
        shown = trace.render(file, self.host, True, Layout(), trace_budget())
        assert "edit        diff: +b\n" in shown
