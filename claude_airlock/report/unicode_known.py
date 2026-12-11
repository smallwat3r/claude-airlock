"""What a text holds as the Unicode of Python 3.13 knows it, whichever
Python reads it. The view of a conversation is made on the host, by the
launcher's Python, 3.13 or later, and given by the dashboard, whose image
runs 3.13 (see stored.py of the dashboard): what is found in a text, a
sign of planted.py, a word a search finds, is of the Unicode tables of
the Python that looks, and a view made with one is given by the other
only when the two find alike.

From Unicode 15.1, of Python 3.13, to 17.0, of Python 3.15, nothing a
view looks at changed of the characters 15.1 knew: whether one is a part
of a word, a blank or a digit, its plain form (NFKC), its place among the
marks of a letter, its small letter and what a final sigma next to it is
(but for two, next to which a capital sigma is of no word), where a line
breaks (test_unicode_known.py holds a digest of those, as 3.13 has them,
that each Python of that range comes to). What changed is
the characters assigned since, ASSIGNED_SINCE, which the newer tables
know as letters, digits and marks and the older as none. Each is read as
U+FFFD (see known), which all those tables read as the older reads one
it does not know: no letter, digit, blank nor mark, and its own plain
form. A text is found to hold the same with any of them, and what it is
found in is shown the same. But for the few written as a letter or a
digit of ASCII, which the newer tables put in their plain form as that
(see FOLDED): those are read as that with any of them, as a model reads
them, and a text written with them is found to hold what it would in
ASCII.

A view made with the Unicode of a later Python than 3.15 is not given by
a dashboard of another (see made_by of stored.py), until what that
assigned since is here too."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from types import MappingProxyType

# The Unicode of the oldest Python the launcher runs on, 3.13, and of the
# newest whose characters assigned since are known here, 3.15
OLDEST = (15, 1, 0)
NEWEST = (17, 0, 0)
# The characters assigned from OLDEST to NEWEST, each range of them from
# its first to its last, as the tables of the two have them (see
# test_unicode_known.py), written as the files of Unicode write them
_ASSIGNED_SINCE_WRITTEN = (
    "088F 0897 0C5C 0CDC 1ACF..1ADD 1AE0..1AEB 1B4E..1B4F 1B7F 1C89..1C8A 20C1 "
    "2427..2429 2B96 31E4..31E5 A7CB..A7CF A7D2 A7D4 A7DA..A7DC A7F1 "
    "FBC3..FBD2 FD90..FD91 FDC8..FDCE 105C0..105F3 10940..10959 10D40..10D65 "
    "10D69..10D85 10D8E..10D8F 10EC2..10EC7 10ED0..10ED8 10EFA..10EFC "
    "11380..11389 1138B 1138E 11390..113B5 113B7..113C0 113C2 113C5 "
    "113C7..113CA 113CC..113D5 113D7..113D8 113E1..113E2 116D0..116E3 "
    "11B60..11B67 11BC0..11BE1 11BF0..11BF9 11DB0..11DDB 11DE0..11DE9 11F5A "
    "13460..143FA 16100..16139 16D40..16D79 16EA0..16EB8 16EBB..16ED3 "
    "16FF2..16FF6 187F8..187FF 18CFF 18D09..18D1E 18D80..18DF2 1CC00..1CCFC "
    "1CD00..1CEB3 1CEBA..1CED0 1CEE0..1CEF0 1E5D0..1E5FA 1E5FF 1E6C0..1E6DE "
    "1E6E0..1E6F5 1E6FE..1E6FF 1F6D8 1F777..1F77A 1F8B2..1F8BB 1F8C0..1F8C1 "
    "1F8D0..1F8D8 1FA54..1FA57 1FA89..1FA8A 1FA8E..1FA8F 1FABE 1FAC6 1FAC8 "
    "1FACD 1FADC 1FADF 1FAE9..1FAEA 1FAEF 1FBCB..1FBEF 1FBFA 2B73A..2B73F "
    "2CEA2..2CEAD 323B0..33479"
)
ASSIGNED_SINCE: tuple[tuple[int, int], ...] = tuple(
    (int(first, 16), int(last or first, 16))
    for first, _, last in (
        one.partition("..") for one in _ASSIGNED_SINCE_WRITTEN.split()
    )
)
# Of those, the ones whose plain form is a character of ASCII in the
# tables of NEWEST: a modifier written as a capital S, and the outlined
# capital letters and digits
FOLDED: Mapping[str, str] = MappingProxyType(
    {
        "\ua7f1": "S",
        **{chr(0x1CCD6 + at): chr(ord("A") + at) for at in range(26)},
        **{chr(0x1CCF0 + at): chr(ord("0") + at) for at in range(10)},
    }
)
# What each of the rest is read as: a character no Unicode knows as a
# letter, a digit, a blank or a mark, shown as one that is not known
UNKNOWN = "\ufffd"
# The first character past the plane most texts are written in, the
# Basic Multilingual Plane, and the last there is
ASTRAL = 0x10000
LAST = 0x10FFFF


def _between_brackets(ranges: Iterable[tuple[int, int]]) -> str:
    """Ranges of characters, as written between the brackets of a
    pattern."""
    return "".join(
        chr(first) if first == last else f"{chr(first)}-{chr(last)}"
        for first, last in ranges
    )


# The characters assigned since, as written between the brackets of a
# pattern
SINCE = _between_brackets(ASSIGNED_SINCE)
# What finds them, a run at a time, and splits a text at each run kept
_SINCE = re.compile(f"[{SINCE}]+")
_SINCE_KEPT = re.compile(f"([{SINCE}]+)")
# What finds where one of them may be, many times quicker: each of those
# of the Basic Multilingual Plane, and any character past it. A class
# tells a character past it from its ranges there one at a time, a pass
# that costs tens of times one through a class of the plane alone, and
# most texts hold no character past it
_MAYBE_SINCE = re.compile(
    "["
    + _between_brackets(one for one in ASSIGNED_SINCE if one[1] < ASTRAL)
    + _between_brackets([(ASTRAL, LAST)])
    + "]"
)


def alike(version: str) -> bool:
    """Whether a Unicode, of its version as unicodedata.unidata_version
    gives it, its three numbers, reads what is known and lowered (see
    known and known_lower) as OLDEST does: from OLDEST to NEWEST."""
    parts = version.split(".")
    if len(parts) != len(OLDEST) or not all(
        part.isascii() and part.isdigit() for part in parts
    ):
        return False
    return OLDEST <= tuple(map(int, parts)) <= NEWEST


def known(text: str) -> str:
    """A text as the Unicode of OLDEST reads it, whatever the Python that
    reads it: each character assigned since read as UNKNOWN, but those
    written as ASCII, read as that (see FOLDED). A character for a
    character, and the text itself when it holds none of them."""
    start = _since_start(text)
    if start is None:
        return text
    return text[:start] + _SINCE.sub(_read_known, text[start:])


def known_lower(text: str) -> str:
    """A text in small letters as the Unicode of OLDEST has them: each
    character assigned since as it is, as that leaves one it does not
    know, and the rest as any Python of the range lowers them. Lowered
    apart, a stretch between two of them is what the whole would make of
    it: a character OLDEST does not know is no letter, nor what a letter
    is read past, and the word a final sigma ends is looked for no
    further."""
    start = _since_start(text)
    if start is None:
        return text.lower()
    pieces = _SINCE_KEPT.split(text[start:])
    # Split with what splits it kept, which is every second piece
    lowered = (piece if at % 2 else piece.lower() for at, piece in enumerate(pieces))
    return text[:start].lower() + "".join(lowered)


def _since_start(text: str) -> int | None:
    """Where the first character assigned since is in a text, none when
    it holds none: looked for from where one may be (see _MAYBE_SINCE)."""
    if text.isascii():
        return None
    maybe = _MAYBE_SINCE.search(text)
    if maybe is None:
        return None
    found = _SINCE.search(text, maybe.start())
    return None if found is None else found.start()


def _read_known(run: re.Match[str]) -> str:
    """A run of characters assigned since, as the Unicode of OLDEST reads
    them, see known."""
    return "".join(FOLDED.get(character, UNKNOWN) for character in run.group())
