"""The tables of claude's replies, laid out in columns.

Claude writes a table in Markdown, its cells between bars as wide as they
came: a row under a head of other widths reads badly. Laid out, each cell
is as wide as the widest of its column, aligned as the line under the
head says. A table is that line under a head of as many cells, as
Markdown has it. Left as written when it is not one, when a row of it has
more cells than its head (laid out, what is past them would be lost), or
when it would be wider than there is room for: its rows would wrap, which
reads worse than as written."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

# The line under the head of a table: a cell of dashes for each column,
# with a colon at the end it is aligned to, at both for the middle
_UNDER_HEAD = re.compile(r"\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?")
# A bar between two cells, not one that is escaped, which is in a cell
_BAR = re.compile(r"(?<!\\)\|")
# The start of a row: a bar, after spaces on its line
_ROW = re.compile(r"[^\S\n]*\|")
# How a cell is aligned, by whether its column has a colon at its start
# and at its end
_ALIGNED: dict[tuple[bool, bool], Callable[[str, int], str]] = {
    (False, False): str.ljust,
    (True, False): str.ljust,
    (False, True): str.rjust,
    (True, True): str.center,
}


def is_row(text: str, at: int = 0) -> bool:
    """Whether the line of a text that starts at a place can be a row of
    a table: it starts with a bar. Not copied to be looked at, a line is
    the session's to make long."""
    return _ROW.match(text, at) is not None


def cells(row: str) -> list[str]:
    """The cells of a row, without the bars at either end of it and
    the spaces around each. A bar that is escaped is in its cell, as it
    was written: a bar alone there would read as the end of the cell."""
    text = row.strip().removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip() for cell in _BAR.split(text)]


# The cells of a row of a table
type Row = tuple[str, ...]


@dataclass(frozen=True)
class Table:
    """A table as its cells: its head, how each of its columns is
    aligned, and the rows of its body, each with as many cells as the
    head, those it lacked empty."""

    head: Row
    aligned: tuple[Callable[[str, int], str], ...]
    body: tuple[Row, ...]

    def shown(self, show: Callable[[str], str]) -> Table:
        """The same table with each cell as it is shown."""
        return Table(
            tuple(map(show, self.head)),
            self.aligned,
            tuple(tuple(map(show, row)) for row in self.body),
        )

    def laid_out(
        self,
        width: int,
        columns: Callable[[str], int],
        widest: Callable[[str], int] | None = None,
    ) -> list[str] | None:
        """Its rows, each cell as wide as its column, counted by columns,
        and a row of dashes under its head. None when that would be wider
        than width: as columns counts it, and with widest, as that counts
        each row, the columns it takes where it is shown widest. What
        writes a row cuts it there (see rows of layout.py), and a table
        that fits as most terminals show it had a row cut in two, for an
        arrow or a check mark that some show wide."""
        rows = (self.head, *self.body)
        counted = [tuple(map(columns, row)) for row in rows]
        widths = tuple(map(max, zip(*counted, strict=True)))
        if sum(widths) + 3 * len(widths) + 1 > width:
            return None
        under = "|" + "|".join("-" * (wide + 2) for wide in widths) + "|"
        head, *body = (
            self._row(row, taken, widths)
            for row, taken in zip(rows, counted, strict=True)
        )
        laid = [head, under, *body]
        if widest and any(widest(row) > width for row in laid):
            return None
        return laid

    def _row(self, row: Row, taken: tuple[int, ...], widths: tuple[int, ...]) -> str:
        """A row with each cell padded to the width of its column, as its
        column is aligned, given the columns each cell takes: they are not
        its characters where it holds what takes none or two."""
        each = zip(row, taken, widths, self.aligned, strict=True)
        padded = (
            aligned(cell, wide - used + len(cell)) for cell, used, wide, aligned in each
        )
        return "| " + " | ".join(padded) + " |"


def table_of(rows: list[str]) -> Table | None:
    """The table that rows are, none when they are not one: as Markdown
    has it, the line under the head says how many columns there are."""
    if len(rows) < 2 or not _UNDER_HEAD.fullmatch(rows[1].strip()):
        return None
    head, under = cells(rows[0]), cells(rows[1])
    if len(head) != len(under):
        return None
    body = [cells(row) for row in rows[2:]]
    if any(len(row) > len(head) for row in body):
        return None
    aligned = tuple(
        _ALIGNED[(column.startswith(":"), column.endswith(":"))] for column in under
    )
    filled = tuple((*row, *[""] * (len(head) - len(row))) for row in body)
    return Table(tuple(head), aligned, filled)
