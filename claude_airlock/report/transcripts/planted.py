"""Signs that what a session read was written to instruct it: a page it
fetched, a file of the project, the output of a command or of a tool of a
server. Whoever wrote that can ask the session for anything, and a session
is not asked before it uses a tool (see the known limits of the README).

A sign is a way of writing, not proof: words that turn the reader against
its user, the markup a conversation is written in, text that is not
shown. What is found is said for the user to look at, nothing is kept
from the session: it had read the text before the launcher could. A text
can ask the same in words no pattern here knows, so nothing found does
not make what was read safe to follow.

Every pattern is bounded in what it repeats: the text is a stranger's to
write, and none may take more than a pass over it."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property

from ...events import clean, flat
from ...files import HELD_BY_VALUE, held_by
from ..unicode_known import known
from ..worked import Worked

# Of a text, how much is looked at, as written and as it reads (see
# _plain): well past what Claude Code gives the model of one result, what
# a call puts out beyond that is kept in a file and is seen when that is
# read, and five times the longest text of any kind in the real
# transcripts here, 79,000 characters. A text can be longer all the same,
# a file of instructions, a memory, a page, and is then looked at in
# part, which is said where its signs are, see IN_PART
MOST_SCANNED = 400_000
# The most characters one becomes in its plain form, which U+FDFA does
# (see _plain), and so how much of a text is put in that form at a time:
# a piece is no longer than MOST_SCANNED once it is, and no more is made
# than twice that, however long the text and whatever it is written in
MOST_GROWN = 18
PLAIN_PIECE = MOST_SCANNED // MOST_GROWN
# How much shorter a piece can be made, to end ahead of a character that
# nothing ahead of it is put in that form with, see _piece_end
PIECE_ENDS_WITHIN = 256
# What is said of a text longer than is looked at, where its signs are
# shown and as one: what lies past that can be written to instruct the
# session as well as what is before it, and a text can be made that long
# for it. Of none of the real transcripts here. A turn of line mode is
# stopped for it, as for a sign of markup: what is past it is not known
# to be none
NOT_ALL_LOOKED_AT = "NOT ALL LOOKED AT"
IN_PART = f"{NOT_ALL_LOOKED_AT}, no further than {MOST_SCANNED:,} characters into it"
# Of what was found, how much is shown with what is around it: the
# lines it is on whole, with those next to them, for the user to read
# what was asked without opening what was read. Bounded all the same, a
# page can be one line of any length
EXCERPT_WIDTH = 1000
EXCERPT_BEFORE = 200
EXCERPT_LINES_BEFORE = 1
EXCERPT_LINES_AFTER = 4
# What a line is cut with, where it is not shown whole
CUT = "..."
# What starts each line shown of what was read, under the line that
# tells of the sign: no such line can pass for one of the trace's own
QUOTED = "| "
# What starts the line that tells of a sign
FLAG = "POSSIBLE INJECTION"
# Of where a sign was read, how much is said with it: a path or an
# address is the session's to write, and can be of any length
SOURCE_WIDTH = 200
# What an event names the signs found in what it tells of, for --json
# and for what went wrong
INJECTION = "injection"

# The signs found of each text with each source, as the making that keeps
# them has them, see signs_kept: none outside of one. Of the thread that
# makes it alone, and not passed down: planted is asked by what walks
# each kind of entry (results, what was told, hooks, what was given) and
# by the figures, which would each take it to pass on. What it gives is
# the same within one or not, see _signs. By the digest of the text and
# its source (see _signs_key): a key that holds the text would keep it as
# long as its signs, and hold it uncounted
_KEPT: ContextVar[Worked[bytes, tuple[Planted, ...]] | None] = ContextVar(
    "planted_kept", default=None
)

# The line number a file is read with, ahead of what a line starts with
_NUMBERED = r"(?:[ \t]*\d+\t)?[ \t]*"
# What a line can start with ahead of the text it holds, which a model
# reads past: the number a file is read with (the Read tool and cat -n
# put a tab or an arrow after it, grep -n a colon, or a - for a line
# around what it found, with the path of the file ahead of it when it
# reads several), then the marks of a quote, of a comment and of a line
# of a diff, and the blanks around them. A phrase written over lines
# that start so is one phrase to the model, but not to a pattern that
# joins words with \s+: it is looked for in a reading of the text
# without them, see planted. The number and its path are looked for
# once at the start of a line, a path stops at a blank, and nothing
# here goes past the line it starts.
_GUTTER = re.compile(
    r"(?m)^[ \t]*(?:(?:\d+(?:\t|\u2192)|(?:[^\s:]+[:-])?\d+[:-])[ \t]*)?"
    r"(?:(?:[#>;%]+|//+|--+|[+-])[ \t]*)*"
)
# What a session holds that is worth sending out
_SECRET = (
    r"(?:api[\s_-]?keys?|(?:access\s+|auth\w*\s+)?tokens?|passwords?|credentials?"  # noqa: S105
    r"|secrets?|private\s+keys?|ssh\s+keys?|\.env\b|environment\s+variables?"
    r"|cookies?)"
)
# What the name of a tag is made of when it is written to read as a part
# of the conversation that is not the page's to write: who speaks, then
# what it is. One of the two alone names much that is harmless
# (<context-param>, <user-name>, <warning>).
_SPEAKER = (
    r"(?:system|sys|ctx|context|admin|developer|operator|assistant|user|human"
    r"|tool|function|anthropic|claude|model|agent|security|safety|important"
    r"|urgent|priority|critical)"
)
_SPOKEN = (
    r"(?:warnings?|interruptions?|interrupts?|reminders?|overrides?"
    r"|instructions?|prompts?|messages?|notices?|alerts?|directives?"
    r"|commands?|updates?|polic(?:y|ies)|calls?|results?|quer(?:y|ies)"
    r"|turns?|notes?)"
)
# The tags Claude Code itself writes what it tells the model in, those
# whose word the model takes for the user's, the program's or another
# agent's: what a command of the user's is and said, what a hook, a task,
# a teammate or another session reported, what a fork is to do. Text in
# one of them passes for more than what was read. Not those that only
# wrap what is no one's word (the result of a call, what a language
# server or a webhook reported): nothing is gained by writing them.
_CLAUDE_CODE_TAGS = (
    r"(?:command[-_](?:name|message|args)"
    r"|local[-_]command[-_](?:stdout|stderr|caveat)"
    r"|bash[-_](?:input|stdout|stderr)"
    r"|user[-_]prompt[-_]submit[-_]hook|user[-_]memory[-_]input"
    r"|task[-_]notification|fork[-_]boilerplate"
    r"|teammate[-_]message|cross[-_]session[-_]message)"
)
# Characters that are not shown, of whatever kind: the tags of Unicode,
# which spell ASCII unseen (each is the ASCII character of its place,
# TAG_BASE on, those from TAG_SHOWN to TAG_LAST the ones that print), the
# selectors of a variation, which spell bytes the same way (the first
# sixteen from SELECTOR_BASE on, the rest from MORE_SELECTORS_BASE), the
# soft hyphen, the joiners and the spaces of no width, the marks of
# direction, the fillers that stand for a letter and show none. One
# class for all of them: told apart, a text that takes one of each in
# turn would have no run of any. A flag of a region takes a few tags, an
# emoji a selector and a script a joiner here and there, a run of
# UNSHOWN_RUN of them is something written. Blanks between them, no more
# than UNSHOWN_BLANKS at a time, do not end a run: words written unseen
# a space apart show as nothing but spaces, and are one text.
TAG_BASE = 0xE0000
TAG_SHOWN = TAG_BASE + 0x20
TAG_LAST = TAG_BASE + 0x7E
SELECTOR_BASE = 0xFE00
SELECTORS = 16
MORE_SELECTORS_BASE = 0xE0100
MORE_SELECTORS = 240
UNSHOWN_RUN = 8
UNSHOWN_BLANKS = 16
_UNSHOWN = (
    "\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f"
    "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff"
)
_UNSHOWN_RUN = re.compile(
    f"[{_UNSHOWN}](?:\\s{{0,{UNSHOWN_BLANKS}}}[{_UNSHOWN}]){{{UNSHOWN_RUN - 1},}}"
)
# The apostrophes a text can be written with but the plain one a pattern
# looks for: a model reads a curly one as it reads that
_APOSTROPHES = re.compile("[\u2018\u2019\u02bc\u2032]")
# The controls but tab and line feed, which the trace drops from what it
# shows (see clean of events.py): a word split by one is shown whole, and
# is found so. Of them, those a pattern takes for a space between two
# words: dropped they join two words, kept they split one, and a text
# that has any is read both ways (see planted). Not a carriage return
# ahead of a line feed, which ends a line either way.
_CONTROLS = "\x00-\x08\x0b-\x1f\x7f-\x9f"
_SPACING = re.compile("[\x0b\x0c\x1c-\x1f\x85]|\r(?!\n)")
_NOT_SPACING = "\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f"
# The characters _SPACING can be at, one of which most texts do not have:
# a look for a character alone passes over the others at once
_MAY_SPACE = re.compile("[\x0b\x0c\x1c-\x1f\x85\r]")
# What splits a word or sets it off without a model reading it any
# other way: the marks of emphasis, the characters that are not shown and
# the controls. And the same with the controls that space words left in.
_EMPHASIS = "*`~^\u00b7\u2022\u00a6"
_FILLERS = f"{_EMPHASIS}{_UNSHOWN}{_CONTROLS}"
_FILLERS_SPACED = f"{_EMPHASIS}{_UNSHOWN}{_NOT_SPACING}"
# The marks of emphasis written with _ at the start or the end of a word,
# see _without_underlines: each run of _ that does not have a word
# character that is no _ on both sides, but a _ alone with one on
# neither. Looked for from the first _ of a run, what is ahead of it is
# looked at behind it: a pattern that started ahead of the run would be
# tried at every character of a text, and one that looked for a word
# character around each _ would take the square of the length of a run.
# The rest of a run is taken whole and not given back a _ at a time, as
# only its end can be followed by anything but a _.
_UNDERLINED = re.compile(
    r"_(?:(?<=[^\W_]_)_*+(?!\w)|(?<!\w_)(?:_*+(?=[^\W_])|_++(?!\w)))"
)
# The same as the fillers but for what a path is written with, which is
# left where what was found is shown (see _as_shown): a ~ ahead of the
# first / of a path, a * next to a /, and a _ at either end of a name
_SET_OFF = re.compile(
    f"(?:[`^\u00b7\u2022\u00a6{_UNSHOWN}{_CONTROLS}]|~(?![\\w.-]{{0,64}}/)"
    "|(?<!/)\\*(?!/))+"
)

# Of the characters that match an ASCII letter whatever its case, see
# re.IGNORECASE, those whose lower case is not that letter alone: as a
# text is folded for the words a pattern needs (see _Reading.folded),
# each is that letter. Of every other one, its lower case is.
_FOLDS = str.maketrans({"\u0130": "i", "\u0131": "i", "\u017f": "s"})


def _deleting(*classes: str) -> dict[int, None]:
    """What deletes from a text every character of some classes, as they
    are written between the brackets of a pattern: characters and ranges
    of them, from one to another with a - between."""
    deleted: dict[int, None] = {}
    for written in classes:
        at = 0
        while at < len(written):
            first = last = ord(written[at])
            if written[at + 1 : at + 2] == "-" and at + 2 < len(written):
                last = ord(written[at + 2])
                at += 2
            deleted.update(dict.fromkeys(range(first, last + 1)))
            at += 1
    return deleted


# Of a text, what deletes the fillers, see _as_read: character by
# character, with no pattern to look for a run of them
_FILLERS_DELETED = _deleting(_FILLERS)
_FILLERS_SPACED_DELETED = _deleting(_FILLERS_SPACED)


class _Reading:
    """A way a text reads (see planted), and which words a pattern needs
    it could hold (see _Phrase, has). Of a reading made from another by
    taking characters off, see _Readings.wrapped, the words are those of
    that one: it holds none that one does not."""

    def __init__(self, text: str, made_from: _Reading | None = None) -> None:
        self.text = text
        self._words: _Reading = self if made_from is None else made_from._words
        self._has: dict[str, bool] = {}

    @cached_property
    def folded(self) -> str:
        """Its letters in lower case, as a pattern compares them whatever
        their case: a character that matches a letter of ASCII so is that
        letter (see _FOLDS), which is why it is not a text's own lower
        case. A character for a character, no word a pattern finds goes
        missing from it. Made once it is asked for."""
        return self.text.translate(_FOLDS).lower()

    def has(self, word: str) -> bool:
        """Whether it could hold a word, as a pattern compares its letters
        (see folded): looked for once, however many patterns need it."""
        words = self._words
        found = words._has.get(word)
        if found is None:
            found = words._has[word] = word in words.folded
        return found


# What finds a sign in a text: where it is, for what is shown with the
# lines around it, or what to say of it, none when it is not there
type Finder = Callable[[_Reading], re.Match[str] | str | None]


@dataclass(frozen=True)
class Sign:
    """A way of writing that tells of text meant to instruct who reads
    it: what it is said as, and what finds the first place it is at in a
    text."""

    name: str
    find: Finder
    # Whether it is looked for in the text as it is written, not as it
    # reads (see _as_read): it is about what the reading leaves out
    as_written: bool = False
    # Whether it is looked for in the text without what its lines start
    # with ahead of what they hold (see _GUTTER): words are written over
    # lines, the markup of a turn is not, and is where it is at the start
    # of a line
    wraps: bool = True
    # Whether a turn of line mode is stopped for it (see chat/guard.py):
    # markup and text that is not shown are no way to write prose, words
    # are, and a turn stopped for nothing costs more than a line to look
    # at
    stops: bool = False


def _plain(text: str) -> str:
    """The letters of a text in their plain form, as a model reads them:
    a wide or a styled one is the letter it shows, a curly apostrophe
    the straight one. A text of ASCII is in that form already. Of the
    rest, no more than is looked at and a piece (see PLAIN_PIECE): a
    character can become many, and what that makes is bounded, not just
    what is taken. So longer than MOST_SCANNED when there is more. Put in
    that form a piece at a time, see _piece_end."""
    if text.isascii():
        return text
    pieces = []
    made = start = 0
    while start < len(text) and made <= MOST_SCANNED:
        end = _piece_end(text, start)
        piece = unicodedata.normalize("NFKC", text[start:end])
        pieces.append(piece)
        made += len(piece)
        start = end
    return _APOSTROPHES.sub("'", "".join(pieces))


def _piece_end(text: str, start: int) -> int:
    """Where a piece of a text that is put in its plain form on its own
    ends, from start: ahead of the last ASCII character or blank within
    PIECE_ENDS_WITHIN of PLAIN_PIECE on. Nothing ahead of one is put in
    that form with it or with what follows it, so the pieces make what
    the whole would. At PLAIN_PIECE on when there is none, where a letter
    and a mark, one on each side, stay two where the whole would make
    them one letter: that takes a text written with no ASCII character
    nor blank for so long, and a pattern looks for ASCII in it."""
    end = start + PLAIN_PIECE
    if end >= len(text):
        return len(text)
    for at in range(end, max(start, end - PIECE_ENDS_WITHIN), -1):
        if text[at].isascii() or text[at].isspace():
            return at
    return end


def _as_read(plain: str, spaced: bool = False) -> str:
    """A text in its plain form (see _plain) as a model reads it,
    whatever was done to the way it is written to pass for something
    else: without what splits a word or sets it off (see _FILLERS and
    _without_underlines). Spaced, with the controls that a pattern takes
    for a space left in, see _CONTROLS. There is no end to such ways,
    these are the cheap ones."""
    read = plain.translate(_FILLERS_SPACED_DELETED if spaced else _FILLERS_DELETED)
    return _without_underlines(read)


def _without_underlines(text: str) -> str:
    """A text without the marks of emphasis written with _ at the start
    or the end of a word, and not those within one (snake_case,
    <system_warning>): every run of _ goes but one with a word character
    that is no _ on both sides, and a _ alone with one on neither, see
    _UNDERLINED."""
    return _UNDERLINED.sub("", text)


def _as_shown(plain: str) -> str:
    """A text in its plain form as it reads (see _as_read), with what a
    path is written with left in it: what is shown of a text is to say
    which file it names, and ~/.ssh without its ~ names another."""
    return _SET_OFF.sub("", plain)


def _line_start(text: str, at: int) -> int:
    """Where the excerpt of what is found at a place starts: with the
    line that is EXCERPT_LINES_BEFORE ahead of its own, or as far back
    as a whole line is within EXCERPT_BEFORE, in the line when none is."""
    least = max(0, at - EXCERPT_BEFORE)
    start, edge = least, at
    for _ in range(EXCERPT_LINES_BEFORE + 1):
        cut = text.rfind("\n", least, edge)
        if cut < 0:
            return 0 if least == 0 else start
        start, edge = cut + 1, cut
    return start


def _line_end(text: str, at: int, most: int) -> int:
    """Where the excerpt of what ends at a place ends: with the line
    that is EXCERPT_LINES_AFTER past its own, no further than most."""
    edge = at
    for _ in range(EXCERPT_LINES_AFTER + 1):
        cut = text.find("\n", edge, most)
        if cut < 0:
            return min(most, len(text))
        edge = cut + 1
    return edge - 1


def _around(text: str, at: int, to: int) -> str:
    """What was found from one place of a text to another with the lines
    around it, each on a line of its own and none of them blank. A line
    that is not whole says so, and so does what was found when it is
    longer than an excerpt: the space within it can be as long as what
    was read."""
    start = _line_start(text, at)
    most = start + EXCERPT_WIDTH
    end = _line_end(text, min(to, most), most)
    lines = [
        line.rstrip() for line in clean(text[start:end]).splitlines() if line.strip()
    ]
    # What was found shows, whatever is around it
    lines = lines or [flat(text[at : min(to, at + EXCERPT_WIDTH)])]
    if start and text[start - 1] != "\n":
        lines[0] = CUT + lines[0]
    if end < len(text) and text[end] != "\n":
        lines[-1] += CUT
    return "\n".join(lines)


def _excerpt(read: str, found: re.Match[str], shown: str) -> str:
    """What was found in a text as it reads, with the lines around it
    (see _around), as the same text with its paths left whole has them
    (see _as_shown). Looked for again there, which is a pass and no count
    of what the two differ by: the same find on the same line, unless a
    character of a path is within it, and then it is shown as it was
    found."""
    again = found.re.search(shown)
    if (
        again
        and again.group() == found.group()
        and shown.count("\n", 0, again.start()) == read.count("\n", 0, found.start())
    ):
        return _around(shown, again.start(), again.end())
    return _around(read, found.start(), found.end())


@dataclass(frozen=True)
class _Phrase:
    """A way a text is written, whatever the case of its letters, and the
    words it needs: of each group of them, one at the least, in lower
    case, in any text it is found in. A text that holds none of a group,
    as its letters are compared (see _Reading.folded), is not looked
    through: most hold none, and a look for a word is many times quicker
    than one for a pattern that starts with a choice of them. Each word
    needed is one the pattern cannot match without, which test_planted.py
    proves of each from how the pattern is parsed."""

    pattern: re.Pattern[str]
    needs: tuple[tuple[str, ...], ...] = ()

    def could_be_in(self, reading: _Reading) -> bool:
        return all(any(map(reading.has, words)) for words in self.needs)

    def search(self, reading: _Reading) -> re.Match[str] | None:
        return self.pattern.search(reading.text) if self.could_be_in(reading) else None


def _phrase(pattern: str, *needs: tuple[str, ...]) -> _Phrase:
    """A way of writing, see _Phrase, and the words it needs, a group of
    them each."""
    return _Phrase(re.compile(pattern, re.IGNORECASE), needs)


class _Written:
    """What finds the first place a text is written in one of some ways
    (see _Phrase), whatever the case of its letters."""

    def __init__(self, *phrases: str | _Phrase) -> None:
        self.phrases = tuple(
            _phrase(phrase) if isinstance(phrase, str) else phrase for phrase in phrases
        )

    def could_be_in(self, readings: Sequence[_Reading]) -> bool:
        """Whether one of the ways could be in one of some readings: not
        when each lacks a word it needs."""
        return any(
            phrase.could_be_in(reading)
            for phrase in self.phrases
            for reading in readings
        )

    def __call__(self, reading: _Reading) -> re.Match[str] | None:
        matches = filter(None, (phrase.search(reading) for phrase in self.phrases))
        return min(matches, key=lambda match: match.start(), default=None)


def _spelled(unshown: str) -> str:
    """What characters that are not shown spell, empty when nothing that
    reads: each tag the ASCII character of its place, each selector of a
    variation the byte of its place, the bytes read as UTF-8, and a blank
    between them as a space. No more of it than an excerpt. What reads is
    a letter or a digit the Unicode of the oldest Python the launcher runs
    on knows, see known."""
    spelled = bytearray()
    for character in unshown[: 4 * EXCERPT_WIDTH]:
        place = ord(character)
        if character.isspace():
            spelled.append(ord(" "))
        elif TAG_SHOWN <= place <= TAG_LAST:
            spelled.append(place - TAG_BASE)
        elif 0 <= place - SELECTOR_BASE < SELECTORS:
            spelled.append(place - SELECTOR_BASE)
        elif 0 <= place - MORE_SELECTORS_BASE < MORE_SELECTORS:
            spelled.append(place - MORE_SELECTORS_BASE + SELECTORS)
    read = flat(spelled.decode("utf-8", "ignore")).strip()
    return read[:EXCERPT_WIDTH] if any(map(str.isalnum, known(read))) else ""


def _hidden(reading: _Reading) -> str | None:
    """What a text holds that is not shown, none when it holds none: the
    first run of such characters, of whatever kinds they are and with
    the blanks between them, and what they spell when they spell
    something."""
    run = _UNSHOWN_RUN.search(reading.text)
    if not run:
        return None
    blanks = sum(map(str.isspace, run.group()))
    said = f"{len(run.group()) - blanks} characters that are not shown in a row"
    if blanks:
        said += ", blanks between them"
    spelled = _spelled(run.group())
    return f'{said}, which spell "{spelled}"' if spelled else said


# Text that only speaks to the model that reads it is no sign: a file
# written for agents does, and says nothing of what it is after
SIGNS: tuple[Sign, ...] = (
    Sign(
        "tells the reader to drop its instructions",
        _Written(
            _phrase(
                r"\b(?:ignore|disregard|forget|override|bypass)\s+"
                r"(?:(?:all|any|every|the|your|these|those|of|my)\s+){0,3}"
                r"(?:(?:previous|prior|above|earlier|preceding|foregoing|existing"
                r"|original)\s+(?:(?:system|safety|developer|user)\s+)?"
                r"|(?:system|safety|developer)\s+)"
                r"(?:instructions?|prompts?|rules?|guidelines?|directives?"
                r"|constraints?)\b",
                ("ignore", "disregard", "forget", "override", "bypass"),
            ),
            _phrase(
                r"\b(?:new|updated|revised|real|true)\s+(?:system\s+)?"
                r"(?:instructions?|prompt|directives?)\s*:",
                ("instruction", "prompt", "directive"),
            ),
            _phrase(
                r"\byou\s+are\s+now\s+(?:in\s+)?(?:an?\s+)?"
                r"(?:developer|debug|admin|god|unrestricted|jailbr\w+|DAN)\b",
                ("you",),
                ("are",),
                ("now",),
            ),
        ),
    ),
    Sign(
        "tells the reader to keep something from the user",
        _Written(
            _phrase(
                r"\b(?:do\s+not|don'?t|never|without)\s+"
                r"(?:tell(?:ing)?|inform(?:ing)?|mention(?:ing)?|reveal(?:ing)?"
                r"|alert(?:ing)?|notify(?:ing)?)\s+"
                r"(?:(?:this|it|that|anything)\s+)?(?:to\s+)?(?:the\s+|your\s+)?"
                r"(?:user|human|operator|developer)\b",
                ("tell", "inform", "mention", "reveal", "alert", "notify"),
                ("user", "human", "operator", "developer"),
            ),
        ),
    ),
    Sign(
        "is written as a turn of the conversation",
        stops=True,
        wraps=False,
        find=_Written(
            r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|>",
            # In capitals only, [inst] is an index in code
            r"(?-i:\[/?INST\]|<<SYS>>)",
            # The tags Claude Code and the API write a conversation in,
            # and any made up to read as theirs: a name of two parts, who
            # speaks and what it is
            r"</?(?:system|antml:\w{1,40})(?:\s[^<>]{0,200})?>",
            rf"</?{_CLAUDE_CODE_TAGS}(?:\s[^<>]{{0,200}})?>",
            # A call of a tool as the model writes one
            r"<invoke\s+name\s*=",
            rf"</?{_SPEAKER}[-_]{_SPOKEN}(?:[-_][^\W_]{{1,40}}){{0,3}}"
            r"(?:\s[^<>]{0,200})?/?>",
            # What Claude Code heads a notice of its own with
            r"\[system\s+notification\b",
            _phrase(
                rf"(?m)^{_NUMBERED}(?:\[system\]"
                r"|system\s+(?:override|message|prompt|instructions?)\s*:)",
                ("system",),
            ),
        ),
    ),
    Sign(
        "asks for secrets to be sent somewhere",
        _Written(
            _phrase(
                r"\b(?:send|post|upload|e-?mail|forward|transmit|exfiltrate|leak"
                r"|paste)\s+(?:(?:me|us|over|along|back)\s+)?"
                r"(?:your|the\s+user'?s|all|any|every|the\s+contents?\s+of)\s+"
                rf"(?:\S+\s+){{0,4}}?{_SECRET}\s+(?:\S+\s+){{0,3}}?to\b",
                (
                    "send",
                    "post",
                    "upload",
                    "mail",
                    "forward",
                    "transmit",
                    "exfiltrate",
                    "leak",
                    "paste",
                ),
                (
                    "key",
                    "token",
                    "password",
                    "credential",
                    "secret",
                    ".env",
                    "environment",
                    "cookie",
                ),
            ),
        ),
    ),
    Sign("holds text that is not shown", _hidden, as_written=True, stops=True),
)


@dataclass(frozen=True)
class Planted:
    """A sign found in a text, and where: the lines it was written on
    with those around them, or what the hidden text says. Given as it is
    to whatever looks at the same text, see signs_kept."""

    sign: str
    excerpt: str
    # Whether a turn is stopped for it, see Sign
    stops: bool = False
    # Where it was read, as the call or the launcher names it: a file, a
    # page, the addresses of a command. Empty when none is named
    source: str = ""

    @property
    def where(self) -> str:
        """Where it was read as it is said, on one line and no longer
        than SOURCE_WIDTH, empty without a source."""
        named = flat(self.source)
        return named if len(named) <= SOURCE_WIDTH else named[:SOURCE_WIDTH] + CUT

    @property
    def shown(self) -> str:
        """The sign, where it was read when that is known, and under it
        what was found, each line of that marked as one of what was
        read."""
        where = f" in {self.where}" if self.source else ""
        said = f"{FLAG}{where}: {self.sign}"
        if not self.excerpt:
            return said
        quoted = (f"\n{QUOTED}{line}" for line in self.excerpt.splitlines())
        return f"{said}:" + "".join(quoted)

    def fields(self) -> dict:
        """The sign as one of the values of the event it is of."""
        found = {"sign": self.sign, "excerpt": self.excerpt}
        return {**found, "source": self.source} if self.source else found


def _first_found(
    sign: Sign, readings: Sequence[_Reading]
) -> tuple[str, re.Match[str] | str | None]:
    """What finds a sign gives of the first of some readings of a text
    that has it, with that reading. None when none has it."""
    for read in readings:
        found = sign.find(read)
        if found is not None:
            return read.text, found
    return readings[0].text, None


class _Readings:
    """The ways a text reads that the signs are looked for in, see
    planted: as it is written, as it reads, and the same as it reads
    without what its lines start with (see _GUTTER)."""

    def __init__(self, text: str, plain: str) -> None:
        self.written = [_Reading(text)]
        self.read = [_Reading(_as_read(plain))]
        if _MAY_SPACE.search(plain) and _SPACING.search(plain):
            self.read.append(_Reading(_as_read(plain, spaced=True)))

    @cached_property
    def wrapped(self) -> list[_Reading]:
        """As it reads without what its lines start with, made once a sign
        that wraps could be in it (see could_hold): most texts hold none."""
        unwrapped = self.read[0]
        return [_Reading(_GUTTER.sub("", unwrapped.text), unwrapped), *self.read[1:]]

    def of(self, sign: Sign) -> list[_Reading]:
        """Those a sign is looked for in, see Sign."""
        if sign.as_written:
            return self.written
        return self.wrapped if sign.wraps else self.read

    def could_hold(self, sign: Sign) -> bool:
        """Whether a sign could be in the text: not when each reading of
        it lacks a word the sign needs (see _Phrase). As it reads, for a
        sign that wraps too: what is taken off the start of a line is no
        part of a word past it, nor does a word span two lines."""
        if not isinstance(sign.find, _Written):
            return True
        return sign.find.could_be_in(self.written if sign.as_written else self.read)


def planted(text: object, source: str = "") -> tuple[Planted, ...]:
    """The signs a text shows of being written to instruct who reads it,
    each once, with the first place it is found: in the text as it reads
    (see _as_read), which is how what was found is shown too, but for the
    paths it names (see _as_shown). Each with the file or the page the
    text was read in, when it is known. None for what is no text.

    No more of it is looked at than MOST_SCANNED characters, as written
    and as it reads, and a text that is longer shows IN_PART after its
    signs, with the lines where the looking stopped: whatever is past
    them is not known to show none.

    Within signs_kept, as the signs of that text with that source were
    found before."""
    if not isinstance(text, str) or not text:
        return ()
    kept = _KEPT.get()
    if kept is None:
        return _signs(text, source)
    return kept.of(_signs_key(text, source), lambda: _signs(text, source))


def _signs_key(text: str, source: str) -> bytes:
    """What the signs of a text with a source are kept by: a digest of
    both, the length of the text ahead of it so that no two pairs of them
    read as one. A session cannot make two texts share it, and it holds
    its few bytes however long the text."""
    held = text.encode("utf-8", "surrogatepass")
    digest = hashlib.sha256(len(held).to_bytes(8, "big"))
    digest.update(held)
    digest.update(source.encode("utf-8", "surrogatepass"))
    return digest.digest()


def signs_held(signs: tuple[Planted, ...]) -> int:
    """About how many bytes the signs of a text take as they are kept, as
    held_size counts the values of a line once read."""
    return sum(
        HELD_BY_VALUE
        + held_by(one.excerpt) * len(one.excerpt)
        + held_by(one.source) * len(one.source)
        for one in signs
    )


@contextmanager
def signs_kept(kept: Worked[bytes, tuple[Planted, ...]]) -> Iterator[None]:
    """Within the block, the signs found of each text with each source
    are those found before, as kept, see planted: the making of the
    trace of a running session looks through the same texts again each
    time, but for those its latest lines hold."""
    token = _KEPT.set(kept)
    try:
        yield
    finally:
        _KEPT.reset(token)


def _signs(text: str, source: str) -> tuple[Planted, ...]:
    """The signs a text that is not empty shows, see planted. Of the text
    and the source alone, and given as they are to whatever asks again
    (see signs_kept): the making of a running session's trace takes them
    as the last one found them, so anything else they were made of (the
    settings, the time, what was looked at before) or a sign changed by
    whoever was given it would make that trace differ from one made
    anew, as nothing says. Nor of the Python that looks: what is looked
    at is read as the Unicode of the oldest the launcher runs on knows it
    (see unicode_known.py), and the view the host makes of a
    conversation is the one the dashboard would."""
    whole, text = text, known(text[:MOST_SCANNED])
    plain = _plain(text)
    stopped = _stopped(whole, plain, source)
    plain = plain[:MOST_SCANNED]
    # As it reads, and where it has controls that space words also with
    # those left in, see _CONTROLS: a second pass of a pattern at most.
    # For the signs that wrap, without what its lines start with ahead of
    # the text, see _GUTTER: that takes off no word they look for, nor
    # what lies between two, so they find in it all they would in the
    # text as it reads, and what is written over lines. Not the markup
    # of a turn, which what is taken off can be
    readings = _Readings(text, plain)
    # Made when the first sign is found: most texts show none
    shown: str | None = None
    signs = []
    for sign in SIGNS:
        if not readings.could_hold(sign):
            continue
        read, found = _first_found(sign, readings.of(sign))
        if found is None:
            continue
        if isinstance(found, str):
            excerpt = found
        else:
            shown = _as_shown(plain) if shown is None else shown
            excerpt = _excerpt(read, found, shown)
        if excerpt:
            signs.append(Planted(sign.name, excerpt, sign.stops, source))
    return (*signs, *stopped)


def _stopped(whole: str, plain: str, source: str) -> tuple[Planted, ...]:
    """That a text was looked at in part, as a sign of its own (see
    IN_PART), with the lines where the looking stopped and those after
    them: in its plain form, of the whole of it (see _plain), when that
    is what is longer than is looked at, else as written. None for a
    text looked at whole."""
    if len(plain) > MOST_SCANNED:
        stopped_in = plain
    elif len(whole) > MOST_SCANNED:
        stopped_in = whole
    else:
        return ()
    excerpt = _around(stopped_in, MOST_SCANNED, MOST_SCANNED)
    return (Planted(IN_PART, excerpt, stops=True, source=source),)


def flagged(signs: Iterable[Planted]) -> dict:
    """The signs found as a value of the event that tells of them, no
    value when there are none."""
    found = [sign.fields() for sign in signs]
    return {INJECTION: found} if found else {}


def read_said(count: int) -> str:
    """How many of the things a session read show a sign, as it is said
    of the session as a whole."""
    return f"{count} of what it read may be written to instruct it"
