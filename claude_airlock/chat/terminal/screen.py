"""What a terminal makes of a text, and the escapes that erase a line
being typed and put its cursor back: counted from the text and how many
columns the terminal has, nothing here reads or writes one."""

from __future__ import annotations

import re
import unicodedata
from typing import NewType

from ...events import clean, flat
from ...report.layout import MAYBE_WIDE, PLAIN, SGR, TAB_COLUMNS, Style, painted, rows

# The control characters readline shows as a caret and a letter, ^[ for
# an escape, and that a terminal would act on as they are
_CARETED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def uncounted(prompt: str) -> str:
    """A prompt as readline is given it: each escape of colour between
    the marks that tell it they take no column."""
    return SGR.sub(lambda escape: f"\x01{escape.group()}\x02", prompt)


# The categories of the characters that take no column: the marks put on
# the character before them, and those that only say how to format
NO_COLUMN = ("Mn", "Me", "Cf")


# The vowels and the final consonants of Hangul, which wcwidth gives no
# column: written after a first consonant, they are part of its syllable
JOINED = ((0x1160, 0x11FF), (0xD7B0, 0xD7FF))


# What one terminal gives no column and another one or two, by category:
# the marks that take room of their own (U+093E), which wcwidth and kitty
# put on the character before them as they do the others, what this
# Python does not know yet, which a newer table may know as such a mark,
# and the separators of lines and of paragraphs. And by character: the
# fillers of Hangul, which show nothing, and the modifiers of the colour
# of a skin, which a terminal that joins them shows within the emoji
# before them
DISPUTED = ("Mc", "Cn", "Zl", "Zp")
FILLERS = frozenset("\u115f\u3164\uffa0")
SKIN_TONES = (0x1F3FB, 0x1F3FF)


def columns_of(text: str, *, fewest: bool = True) -> int:
    """How many columns of a terminal a text takes, as wcwidth counts
    them for readline and a terminal for itself: two for the wide
    characters of East Asia, none for what is put on the one before or
    shows nothing. Counted too wide, a text would have more rows erased
    than it takes, those above it: what the user types or pastes is
    theirs to choose, and what they paste may be the session's. Where
    terminals differ, the fewer are counted: one for an emoji, which a
    terminal with the widths of before Unicode 9 shows in one, none for
    what one of them gives none (see DISPUTED). Counted too few, rows
    of the line are left on the screen above it when it is written
    again, which erases nothing that is not its own. Not fewest, two for
    an emoji too, as wcwidth has it now: where readline has the cursor
    in a row, which says nothing of what is erased (see cursor_back)."""
    return sum(_char_columns(c, fewest=fewest) for c in text)


def _char_columns(char: str, *, fewest: bool) -> int:
    """How many columns of a terminal a character takes, see columns_of."""
    category = unicodedata.category(char)
    if (
        unicodedata.combining(char)
        or category in NO_COLUMN
        or any(first <= ord(char) <= last for first, last in JOINED)
    ):
        return 0
    if fewest and _disputed(char, category):
        return 0
    wide = unicodedata.east_asian_width(char) in "WF"
    if wide and not (fewest and category in MAYBE_WIDE):
        return 2
    return 1


def _disputed(char: str, category: str) -> bool:
    """Whether a terminal gives a character no column where another
    gives it one or two, see DISPUTED."""
    first, last = SKIN_TONES
    return category in DISPUTED or char in FILLERS or first <= ord(char) <= last


def first_row(line: str, columns: int) -> str:
    """No more of a line than a row of a terminal of that many columns
    holds, whatever terminal it is (see rows of layout.py), as much of
    it as does: for a line of the head, which is erased with the prompt
    by the rows it takes. One the terminal wrapped would take more rows
    than are counted for it, see erased. A style of colour that is open
    where the line is cut is ended there."""
    return rows(line, columns, at_spaces=False)[0]


# A prompt as the console takes it, made by as_prompt alone
Prompt = NewType("Prompt", str)


def as_prompt(text: str, style: Style = PLAIN) -> Prompt:
    """A text as the prompt of a line: cleaned, on one line, each tab
    written as a space, in a style when given one. The rows it takes are
    counted from it (see erased), and what the count does not know of,
    a line break, a tab or a character whose width terminals disagree
    on, would have rows above it erased each time it is written again.
    So a prompt holds nothing the session chose but the name of a tool,
    in the letters a question gives it (see asked_name of asking.py):
    what a question asks about is written on the rows above it, which
    are never erased (see Page.put_about). What is made safe here is
    made safe all the same: a tab is one space, the column it is counted
    for, which readline counts too, and not the spaces to the stop,
    which a terminal moves it to and at its edge by none."""
    flattened = flat(text).replace("\t", " ")
    return Prompt(painted(style, flattened) if style else flattened)


def _row_columns(row: str, columns: int, *, fewest: bool = True) -> int:
    """How many columns a row of a prompt and what is typed after it
    takes, as columns_of counts them, a tab to the next stop: no further
    than the last column of the row of the terminal it is on, where a
    terminal stops it and readline may go on with spaces on the next.
    The fewer unless not fewest, as columns_of has it."""
    taken = 0
    for at, part in enumerate(row.split("\t")):
        if at:
            on_row = taken % columns
            taken += max(
                0, min(TAB_COLUMNS - on_row % TAB_COLUMNS, columns - 1 - on_row)
            )
        taken += columns_of(part, fewest=fewest)
    return taken


def _rows_above(text: str, columns: int, *, fewest: bool = True) -> int:
    """How many rows a prompt and what is typed after it take above
    the row their end is on. What ends at the edge has its end on the
    row after, as readline writes it."""
    rows = text.split("\n")
    wrapped = sum(_row_columns(row, columns, fewest=fewest) // columns for row in rows)
    return len(rows) - 1 + wrapped


def erased(prompt: str, typed: str, columns: int) -> str:
    """The escapes that erase the line being typed with its prompt and
    the head of that, from the cursor at the end of typed: all the
    rows they take above it and all that is under it. A line longer
    than the terminal is wide takes more than one row, and so does
    what was pasted with its line breaks. Escapes of colour take no
    column."""
    columns = max(1, columns)
    *heads, prompt = SGR.sub("", prompt).split("\n")
    # A line of the head that ends at the edge takes no row more: its
    # break goes to the next row
    above = len(heads) + _rows_above(prompt + typed, columns)
    above += sum(max(0, columns_of(row) - 1) // columns for row in heads)
    up = f"\x1b[{above}A" if above else ""
    return f"{up}\r\x1b[J"


def _ends_at_edge(prompt: str, typed: str, columns: int) -> bool:
    """Whether the last row of a prompt and what is typed after it ends
    at the edge of the terminal, its columns counted the fewest."""
    whole = SGR.sub("", prompt).rpartition("\n")[2] + typed
    last = _row_columns(whole.rpartition("\n")[2], columns)
    return last > 0 and last % columns == 0


def erased_entered(prompt: str, typed: str, columns: int, *, editline: bool) -> str:
    """The escapes that erase a line that was entered, with its prompt
    and the head of that, from where Enter left the cursor: at the
    start of the row under it. Of a last row that ends at the edge,
    editline goes on from the row it had the cursor on, the next (see
    cursor_back). GNU readline writes the last character again for the
    cursor to stay on that row, and goes on from there: one row less,
    which is also the fewer where it had the cursor elsewhere in the
    line and went on from the row after (see columns_of for why the
    fewer)."""
    columns = max(1, columns)
    kept_on_row = not editline and _ends_at_edge(prompt, typed, columns)
    return ("" if kept_on_row else "\x1b[1A") + erased(prompt, typed, columns)


def cursor_back(prompt: str, typed: str, before: str, columns: int) -> str:
    """The escapes that follow a prompt and what was typed, written
    again: they leave the cursor where readline has it, after what is
    before it. A terminal keeps the cursor on the row of what ends at
    its edge until more is written, readline has it on the next: a
    space takes it there. It is never put on a row above the one it is
    on for the terminal: the next erase starts from there (see erased),
    and would take a row of what is above with it. So the rows it goes
    up are those of all that was typed, counted the fewest, less those
    of what is before it, counted not: where terminals differ, no more
    than there are. In its row it is where readline has it."""
    columns = max(1, columns)
    prompt = SGR.sub("", prompt).rpartition("\n")[2]
    whole, part = prompt + typed, prompt + before
    out = " \r" if _ends_at_edge(prompt, typed, columns) else ""
    if before == typed:
        return out
    up = max(0, _rows_above(whole, columns) - _rows_above(part, columns, fewest=False))
    across = _row_columns(part.rpartition("\n")[2], columns, fewest=False) % columns
    out += f"\x1b[{up}A" if up else ""
    return out + "\r" + (f"\x1b[{across}C" if across else "")


def as_written(prompt: str, typed: str, columns: int) -> str:
    """What is typed after a prompt as it is written for it to take the
    rows counted for it, see erased: as readline and editline write it.
    A row of it that ends at the edge, with a line break after it, has
    a row of its own between: a terminal keeps the cursor on the row of
    what ends at its edge, and the line break would go to the next one,
    the row counted for it erased with the line above the prompt. A
    space takes the cursor there first, as for the last row (see
    cursor_back)."""
    columns = max(1, columns)
    *rows, last = typed.split("\n")
    first = SGR.sub("", prompt).rpartition("\n")[2]
    written = []
    for at, row in enumerate(rows):
        taken = _row_columns(first + row if at == 0 else row, columns)
        written.append(f"{row} \r" if taken and taken % columns == 0 else row)
    return "\n".join([*written, last])


def shown_typed(text: str) -> str:
    """What was typed or pasted as it is to be written to the terminal,
    as readline shows it: a control character as a caret and a letter,
    and nothing that clean takes out. The line itself keeps them, this
    is what is on the screen: a line piped in or pasted can hold the
    escapes that move the cursor, clear the screen or set its title."""
    careted = _CARETED.sub(lambda found: "^" + chr(ord(found[0]) ^ 0x40), text)
    return clean(careted)
