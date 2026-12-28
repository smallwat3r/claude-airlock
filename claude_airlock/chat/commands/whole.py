"""A call of the session shown whole, as --trace --verbose lays it out:
/show 7 for the call a chat numbered 7, /show a2.3 for one of a
subagent, /show alone for the latest. The chat writes a call as it
comes, its output and the rest of a long diff left out (see brief.py),
and says where it is cut: in a chat that is /show, not another terminal.

What is shown is read again from the transcript the call is in, only
the lines that hold its id, as a trace reads it whole: the record is the
session's, and what the chat keeps of each call is where it is.

Whole, but for what is longer than is read here: of the output, and of
an argument of hundreds of lines, a file written whole or a command with
a long here-document, the start and the end are shown, with how many
lines are between them and where those are (see shortened). A call is
the session's to make as long as a line of its transcript can be, and
/show lays it out and writes it on the thread that reads the user."""

from __future__ import annotations

import dataclasses
import itertools
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from ...events import Event, Stage, flat, labelled
from ...oldest import forget_oldest
from ...projects import project_root
from ...report.brief import SEE_VERBOSE
from ...report.session_trace import trace_budget, traced_secrets
from ...report.transcripts.entries import content_blocks, entries_with
from ...report.transcripts.kinds import Tool
from ...report.transcripts.transcript import WalkOptions, entry_events
from ...settings import Host
from ..said import kept_id
from ..terminal.page import Page

# The calls a chat keeps where to find again, the latest
MOST_SEEN = 1000
# Of the entries whose line holds the id of a call, as many as are read:
# its call, its result, and what else a session wrote that holds it
MOST_NAMING = 20
# How many lines of the start and of the end of a call's output /show
# shows: more than --verbose, never all of it, a command can put out
# thousands of lines. The end comes first in worth, see brief.py
SHOWN_OUTPUT = (100, 300)
# How many lines of the start and of the end of one argument of a call
# /show shows, where it has more: of what a call writes to a file, of
# the lines of its command. And of all the lines of a call together, one
# can have any number of arguments: more than the diff of an edit takes,
# which is bounded where it is made (see DIFFED_LINES of calls.py)
SHOWN_ARGUMENT = (300, 300)
SHOWN_CALL = (6000, 6000)
# Where what /show leaves out of a call is whole
SEE_TRACE = "see --trace --verbose"
# What a line of a command starts with, the lines after its first too,
# and what the lines of the diff of an edit are under (see calls.py)
_COMMAND = "$"
_DIFF = "diff:"
# What a call is named by at /show, its number or that of a subagent's,
# in brackets or not, as a line of the chat shows it
_LINK = re.compile(r"\[?((?:a\d{1,9}\.)?\d{1,9})\]?")
# How a line of a call that a trace cut ends, see brief.py
_LEFT_OUT = f", {SEE_VERBOSE}"


@dataclass(frozen=True)
class Seen:
    """Where a call the chat showed is: in which transcript, by its id."""

    transcript: Path
    call: str


class SeenCalls:
    """The calls the chat showed, each by the link it was shown with (see
    Event.link), the latest MOST_SEEN. Taken in by the thread that writes
    what the session did, asked by the one that reads what the user
    types."""

    def __init__(self, most: int = MOST_SEEN):
        self._most = most
        self._seen: dict[str, Seen] = {}
        self._lock = threading.Lock()

    def saw(self, transcript: Path, event: Event) -> bool:
        """Take in an event the chat shows of a transcript, and whether
        it is of a call that /show can show: one tied by a link with an
        id the chat keeps (see kept_id). Its call is kept, as the latest:
        a link is given again once /clear starts another session."""
        call = kept_id(event.fields.get("id"))
        if not (event.call and event.link and call):
            return False
        if event.fields.get("stage") == Stage.CALL:
            with self._lock:
                self._seen.pop(event.link, None)
                self._seen[event.link] = Seen(transcript, call)
                forget_oldest(self._seen, self._most)
        return True

    def find(self, link: str = "") -> tuple[str, Seen] | None:
        """The call shown with a link, with that link, the latest one
        without. None for one not seen, or no longer kept."""
        with self._lock:
            if not link:
                latest = next(reversed(self._seen), None)
                return None if latest is None else (latest, self._seen[latest])
            seen = self._seen.get(link)
            return None if seen is None else (link, seen)


def pointed_to_show(event: Event) -> Event:
    """An event of a call as a chat shows it: what it leaves out says
    that /show shows it, not --verbose, which a chat has not. The same
    event where it leaves nothing out, a copy otherwise: what the
    following keeps is not changed. Where a trace says it, at the end of
    a line after what was left out: a line of the session's that ends
    the same is said so too, and /show shows that one whole as well."""
    see = f", see /show {event.link}"
    details = [
        line[: -len(_LEFT_OUT)] + see if line.endswith(_LEFT_OUT) else line
        for line in event.details
    ]
    if details == event.details:
        return event
    return dataclasses.replace(event, details=details)


def _of(detail: str) -> str:
    """What a line of a call is a line of, by how it starts: the mark of
    a command, or the label it is under with its colon (content:, arg
    text:). Told by the lines themselves: what is taken for one argument
    here is only shortened as one."""
    if detail.startswith(_COMMAND):
        return _COMMAND
    label, colon, _ = detail.partition(":")
    return label + colon


def _ends(
    lines: list[tuple[int | None, str]], ends: tuple[int, int], start: str
) -> list[tuple[int | None, str]]:
    """Lines, each with its place in the event it is of, as their first
    and last few when there are more than ends says: with a line
    between them, of no place, that starts as given and says how many
    were left out and where they are."""
    head, tail = ends
    left_out = len(lines) - head - tail
    if left_out <= 0:
        return lines
    between = f"{start}... {left_out:,} more lines, {SEE_TRACE}"
    return [*lines[:head], (None, between), *lines[-tail:]]


def shortened(event: Event) -> Event:
    """The event of a call as /show shows it: of each run of lines that
    are of one argument (see _of) the first and the last few (see
    SHOWN_ARGUMENT), and of all its lines no more than SHOWN_CALL. Not
    of the diff of an edit, which is whole. The same event when it is no
    longer than that, a copy otherwise, with its alerts at the places
    their lines now have."""
    diffed = event.fields.get("tool") == Tool.EDIT
    kept: list[tuple[int | None, str]] = []
    runs = itertools.groupby(enumerate(event.details), lambda line: _of(line[1]))
    for of, run in runs:
        lines: list[tuple[int | None, str]] = list(run)
        whole = diffed and of == _DIFF
        kept += lines if whole else _ends(lines, SHOWN_ARGUMENT, f"{of} ")
    kept = _ends(kept, SHOWN_CALL, "")
    if len(kept) == len(event.details):
        return event
    alerts = {at for at, (was, _) in enumerate(kept) if was in event.alerts}
    details = [line for _, line in kept]
    return dataclasses.replace(event, details=details, alerts=alerts)


def whole_call(host: Host, seen: Seen, link: str) -> Event | None:
    """The event of a call as --trace --verbose has it, its call and its
    result as one, with more of its output (see SHOWN_OUTPUT) and no more
    of a long argument than its ends (see shortened), tied by the link it
    was shown with. None for one not found where it was, which a session
    can take out of its transcript."""
    naming = entries_with(seen.transcript, seen.call, MOST_NAMING)
    entries = [entry for entry in naming if _names(entry, seen.call)]
    if not entries:
        return None
    options = WalkOptions(
        verbose=True,
        output_ends=SHOWN_OUTPUT,
        secrets=traced_secrets(host),
        budget=trace_budget(),
    )
    walked = entry_events(entries, [], project_root(seen.transcript, host), options)
    for event in (event for events in walked for event in events):
        if event.call and event.fields.get("id") == seen.call:
            event.link = link
            return shortened(event)
    return None


def _names(entry: dict, call: str) -> bool:
    """Whether an entry is the call of that id or its result."""
    return any(
        block.get("id") == call or block.get("tool_use_id") == call
        for block in content_blocks(entry)
    )


class WholeCalls:
    """/show: writes a call the chat showed, whole, see the module."""

    def __init__(self, host: Host, page: Page, seen: SeenCalls):
        self._host = host
        self._page = page
        self._seen = seen

    def show(self, words: list[str]) -> None:
        """Write the call a word names, the latest without one."""
        if len(words) > 1:
            self._page.note("chat", "/show N shows one call, by its number")
            return
        named = _LINK.fullmatch(words[0]) if words else None
        if words and named is None:
            said = flat(words[0])[:20]
            self._page.note(
                "chat", f"{said} is no call's number, /show 7 or /show a2.3"
            )
            return
        found = self._seen.find(named[1] if named else "")
        if found is None:
            which = f"call {named[1]}" if named else "any call"
            self._page.note("chat", f"no {which} shown in this chat to show again")
            return
        link, seen = found
        event = whole_call(self._host, seen, link)
        if event is None:
            self._page.note("chat", f"call {link} is no longer in its transcript")
            return
        self._page.say([labelled("chat", f"call {link} whole:")])
        self._page.put(self._page.events([event], whole=True))
