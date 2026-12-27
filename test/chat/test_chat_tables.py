#!/usr/bin/env python3
"""--line-mode: the tables of claude's replies, laid out in columns."""

from __future__ import annotations

import unittest.mock

from chat_harness import reply_lines

from claude_airlock.chat import reply as replying
from claude_airlock.chat import tables
from claude_airlock.report.layout import rows

TABLE = """Compared:

| Option | Cost | Notes |
|---|---:|:-:|
| `apple/container` | 0 | **native** |
| Colima plus runsc | 12 |
| a \\| b | 3 | x |

Done."""


def test_each_column_is_as_wide_as_its_widest_cell_and_aligned_as_said():
    assert reply_lines(TABLE) == [
        "Compared:",
        "",
        "| Option            | Cost |   Notes    |",
        "|-------------------|------|------------|",
        "| `apple/container` |    0 | **native** |",
        # A row with fewer cells has the others empty
        "| Colima plus runsc |   12 |            |",
        # A bar that is escaped is in its cell as written
        "| a \\| b            |    3 |     x      |",
        "",
        "Done.",
    ]


def test_in_colour_a_cell_is_as_wide_as_it_shows():
    code, bold = replying.CODE, replying.BOLD
    shown = reply_lines(TABLE, colour=True)
    # Its backticks and asterisks are styles, they take no column
    assert shown[4] == (
        f"| \x1b[{code}mapple/container\x1b[0m   |    0 | \x1b[{bold}mnative\x1b[0m |"
    )
    assert shown[3] == "|-------------------|------|--------|"
    # A cell is no heading, whatever it starts with
    assert (
        reply_lines("| # of files |\n|---|\n| 3 |", colour=True)[0] == "| # of files |"
    )


def test_a_cell_is_padded_by_the_columns_it_takes():
    # Two for each of these characters, and for an emoji, as most
    # terminals show them
    assert reply_lines("| 名前 | \U0001f600 |\n|---|---|\n| ab | y |") == [
        "| 名前 | \U0001f600 |",
        "|------|----|",
        "| ab   | y  |",
    ]


def test_a_table_fits_as_the_page_counts_the_columns_of_its_rows():
    # The page cuts a row where the terminal that shows it widest would,
    # and to some an em dash, an arrow or a check mark is two columns: a
    # table that fits as most show it had a row cut in two
    table = "| a | b |\n|---|---|\n| " + "\u2014" * 10 + " \u2192 | \u2713 |"
    shown = 3 * 2 + 1 + 12 + 1
    widest = shown + 12
    for width in (shown, widest - 1):
        assert reply_lines(table, width) == table.splitlines()
    laid = reply_lines(table, widest)
    assert laid[1] == "|" + "-" * 14 + "|---|"
    # Not one of its rows is cut where it is written
    assert all(len(rows(row, widest, at_spaces=False)) == 1 for row in laid)


def test_what_is_no_table_or_does_not_fit_is_left_as_written():
    # No line under its head, which makes it one
    assert reply_lines("| a | b |\n| c | d |") == ["| a | b |", "| c | d |"]
    # A line under its head of other cells
    assert reply_lines("| a | b |\n|---|") == ["| a | b |", "|---|"]
    # A row with more cells than the head: laid out, some would be lost
    assert reply_lines("| a |\n|---|\n| b | c |") == ["| a |", "|---|", "| b | c |"]
    # Wider than there is room for: its rows would wrap
    wide = "| long heading | b |\n|---|---|\n| c | d |"
    assert reply_lines(wide, 18) == [
        "| long heading | b",
        "|",
        "|---|---|",
        "| c | d |",
    ]
    # In a file, wider than a line of prose is: each row would be
    wide = f"| a |\n|---|\n| {'x' * replying.MOST_MARKED} |\n| b |"
    assert reply_lines(wide, None) == wide.splitlines()
    # Code is code
    fenced = "```\n| a | b |\n|---|---|\n```"
    assert reply_lines(fenced) == fenced.splitlines()


def test_a_table_is_held_until_all_of_it_came():
    writer = replying.ReplyWriter(80, False)
    assert writer.feed("Here:\n| a | b |\n|---|---|\n") == ["Here:"]
    assert writer.feed("| long | c |\n") == []
    assert writer.feed(" ") == []
    assert writer.feed(" |") == []
    assert writer.feed(" d |\n") == []
    # The line after it has begun, and is no row
    assert writer.feed("aft") == [
        "| a    | b |",
        "|------|---|",
        "| long | c |",
        "| d    |   |",
    ]
    assert writer.feed("er\n") + writer.end() == ["after"]
    # Or until the reply is over
    writer = replying.ReplyWriter(80, False)
    assert writer.feed("| a |\n|---|\n") == []
    assert writer.end() == ["| a |", "|---|"]


def test_rows_past_the_most_held_are_given_as_written():
    rows = "| a |\n|---|\n| bb |\n| c |\n"
    with unittest.mock.patch.object(replying, "MOST_TABLE_ROWS", 3):
        writer = replying.ReplyWriter(80, False)
        # All of them, none of those looked at is looked at again
        assert writer.feed(rows + "| d |\n") == [*rows.splitlines()]
        # What comes after them is
        assert writer.feed("|---|\n") + writer.end() == ["| d |", "|---|"]
    with unittest.mock.patch.object(replying, "MOST_TABLE_CHARACTERS", 15):
        writer = replying.ReplyWriter(80, False)
        assert writer.feed(rows) + writer.end() == rows.splitlines()


def test_a_table_holds_no_more_characters_than_may_be_looked_at():
    writer = replying.ReplyWriter(80, False)
    writer.feed("| a |\n|---|\n| " + "x" * 100 + " |\n")
    writer.close()
    # The first row alone, as a line is when it is too long
    first = writer.next_line(50)
    assert first is not None
    assert first.parts == ["| a |"]


def test_the_cells_of_a_row():
    assert tables.cells(" | a | `b \\| c` |  ") == ["a", "`b \\| c`"]
    assert tables.cells("| a | b") == ["a", "b"]
    assert tables.table_of(["| a |"]) is None
