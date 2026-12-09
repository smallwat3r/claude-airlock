"""The sessions of a project as a list of them tells of each, a line or
an object a session: when it last did something, how long its transcript
is, whether it was removed, and its title. What --trace list shows, and
the chat's /resume asks which of, which says the git branch each was last
on and its latest prompt too. Of each transcript no more is read
than that takes, its start and its end: a session can make its own as
long as the launcher reads one, and a project has hundreds."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, NamedTuple

from ..events import clean, flat
from ..files import Unopened, bounded_lines, line_read, plain_below, plain_or_why
from ..projects import projects_dir_of
from ..recording.transcripts.copies import copy_path, length
from ..settings import Host
from .layout import BOLD, CYAN, DIM, GREEN, JSON_SCHEMA, PLAIN, RED, Piece, Style
from .shown import size
from .transcripts.entries import (
    SHORT_ID,
    TITLE_WIDTH,
    entry_times,
    first_prompt,
    ids_apart,
    prompts,
    short_id,
    title,
    typed_command,
)

# Of each transcript, as much of its start as the list reads, for its
# first prompt, and of its end, for when it last did something and
# Claude's latest title, and no line longer than either: the first prompt
# of the transcripts here ends within 22 kB of their start, and their
# latest title is within 25 kB of their end. Ten times that each, and a
# list of the 197 sessions of the busiest project here, 273 MB, reads 74
# MB of them in 0.6 s, where it took 1.8 s to read them whole.
LISTED_START = 256 << 10
LISTED_END = 256 << 10
# The kind of entry Claude's title of a session is in
AI_TITLE = "ai-title"
# The kind of entry Claude Code keeps the latest prompt of a session in,
# as it is on one line and cut to 200 characters. Of the transcripts here
# read in part, 144 of 196 have no prompt in what is read of their end,
# and all but one of those have one of these there.
LAST_PROMPT = "last-prompt"
# Of a prompt, as much as is read for the line it is shown in: a run of
# spaces in it is shown as one
PROMPT_READ = 4096
# Of a git branch, as much as is shown
BRANCH_WIDTH = 60
# What the title of a session read in part says where neither Claude's
# title nor a prompt is in what was read
NONE_READ = f"(no prompt in its first {LISTED_START >> 10} kB)"


@dataclass(frozen=True)
class RowStyles:
    """How a session is shown in colour, a style for each thing said of
    it: when it last did something, as much of its id as tells it apart,
    how long its transcript is, that it was removed, the number the
    chat's /resume lists it by, its title, the git branch it was last on
    and its latest prompt. A record and not an enum: two of them can be
    in one style, which would make one enum member the other's alias."""

    when: Style
    shown_id: Style
    bytes: Style
    removed: Style
    number: Style
    title: Style
    branch: Style
    latest: Style


# Each session starts at its time, in a colour of its own, the number to
# type and the title stand out, the branch in the colour git gives one,
# and what is seldom needed is dimmed
ROW_STYLES = RowStyles(
    when=CYAN,
    shown_id=DIM,
    bytes=DIM,
    removed=RED,
    number=BOLD,
    title=BOLD,
    branch=GREEN,
    latest=DIM,
)


class Ends(NamedTuple):
    """What the list reads of a transcript: the entries of its start and
    of its end, the two one list when it is read whole, and whether it
    was."""

    start: list[dict]
    end: list[dict]
    whole: bool


def _entries(lines: Iterator[bytes | None]) -> list[dict]:
    """The entries of whole lines, see line_read: not a last one without
    its end, which a running session is writing."""
    found = []
    for line in lines:
        if line is not None and not line.endswith(b"\n"):
            break
        entry, _ = line_read(line)
        if entry:
            found.append(entry)
    return found


def _start_of(file: BinaryIO) -> Iterator[bytes | None]:
    """The lines that begin in the first LISTED_START bytes of a file."""
    for line in bounded_lines(file, LISTED_START):
        yield line
        if file.tell() >= LISTED_START:
            return


def transcript_ends(path: Path) -> Ends:
    """The entries of the lines that begin in the first LISTED_START bytes
    of a transcript and of those after them in its last LISTED_END, none
    longer than those: all of them where it ends within the first.
    Nothing of the lines between, said by whole. None of one that cannot
    be read, opened as read_transcript opens it."""
    top = projects_dir_of(path)
    opened = plain_or_why(path) if top is None else plain_below(top, path)
    if isinstance(opened, Unopened):
        return Ends([], [], True)
    with opened as file:
        try:
            start = _entries(_start_of(file))
            stopped = file.tell()
            size = os.fstat(file.fileno()).st_size
            if stopped >= size:
                return Ends(start, start, True)
            end_at = max(size - LISTED_END, stopped)
            file.seek(end_at)
            lines = bounded_lines(file, LISTED_END)
            if end_at > stopped:
                # The end of a line whose start is not read
                next(lines, None)
            end = _entries(lines)
        except OSError:
            return Ends([], [], True)
    return Ends(start, end, False)


@dataclass(frozen=True)
class SessionRow:
    """A session as the list of them tells of it: its transcript, when it
    last did something, none when it says nowhere, how long its
    transcript is, whether that was read whole (see transcript_ends),
    whether it was removed, its title, the git branch it was last on and
    its latest prompt as shown (see shown_prompt), each empty for none
    known, the prompt also where it is the first, and as much of its id as
    tells it apart from the others listed (see ids_apart), padded as wide
    as the widest of those."""

    path: Path
    last: datetime | None
    bytes: int
    whole: bool
    removed: bool
    title: str
    branch: str = ""
    latest: str = ""
    shown_id: str = ""

    @property
    def head(self) -> str:
        """The time, the start of the id (enough to name it to --trace),
        the length, and whether it was removed."""
        return "".join(piece.text for piece in self.head_pieces)

    @property
    def head_pieces(self) -> list[Piece]:
        """The head as pieces, each in its style in colour, see
        ROW_STYLES."""
        styles = ROW_STYLES
        when = f"{self.last:%Y-%m-%d %H:%M}" if self.last else ""
        shown_id = self.shown_id or short_id(self.path)
        pieces = [
            Piece(styles.when, f"{when:16}"),
            Piece(PLAIN, "  "),
            Piece(styles.shown_id, shown_id),
            Piece(PLAIN, "  "),
            Piece(styles.bytes, f"{size(self.bytes):>7}"),
        ]
        removed = [Piece(PLAIN, "  "), Piece(styles.removed, "REMOVED")]
        return pieces + (removed if self.removed else [])

    @property
    def line(self) -> str:
        """The line of --trace list: its head, then the title."""
        return f"{self.head}  {self.title}"

    def as_json(self) -> str:
        """The same as a JSON object on a line, with the whole id and the
        time as an event's, see event_json."""
        last = self.last.astimezone() if self.last else None
        return json.dumps(
            {
                "schema": JSON_SCHEMA,
                "session": self.path.stem,
                "last": last.isoformat(timespec="milliseconds") if last else None,
                "bytes": self.bytes,
                "whole": self.whole,
                "removed": self.removed,
                "title": self.title,
            }
        )


def shown_prompt(text: str) -> str:
    """A prompt as the list shows it: on one line, a run of spaces and
    line breaks as one space, and no wider than a title."""
    return " ".join(clean(text[:PROMPT_READ]).split())[:TITLE_WIDTH].rstrip()


def _latest_prompt(entries: list[dict]) -> str | None:
    """Of the entries read of the end of a transcript, the latest prompt
    the user gave that is no command of Claude Code's (see first_prompt):
    the last one there, or what Claude Code kept of a later one (see
    LAST_PROMPT). None for neither."""
    latest = None
    for entry in entries:
        if entry.get("type") == LAST_PROMPT:
            kept = entry.get("lastPrompt")
            told = [kept] if isinstance(kept, str) else []
        else:
            told = prompts([entry])
        said = [text for text in told if text.strip() and typed_command(text) is None]
        latest = said[-1] if said else latest
    return latest


def _branch(entries: list[dict]) -> str:
    """The git branch the last of the entries that names one was written
    on, empty for none."""
    for entry in reversed(entries):
        branch = entry.get("gitBranch")
        if isinstance(branch, str) and branch:
            return flat(branch[:BRANCH_WIDTH])
    return ""


def _row(path: Path, host: Host | None, shown_id: str) -> SessionRow:
    """A session as the list tells of it, see SessionRow: of one whose
    transcript holds nothing, as the launcher copied it, and said to be
    removed when that holds something."""
    read, removed = path, False
    ends = transcript_ends(path)
    if not ends.start and host is not None:
        copy = copy_path(host, path)
        copied = transcript_ends(copy)
        if copied.start:
            read, ends, removed = copy, copied, True
    times = entry_times(ends.end) or entry_times(ends.start)
    # Claude's latest title of either, else the first prompt of the start
    titles = [entry for entry in ends.end if entry.get("type") == AI_TITLE]
    named = title(ends.start if ends.whole else [*ends.start, *titles])
    if not ends.whole and named == title([]):
        named = NONE_READ
    # Not said again where it is the first, as far as either is shown
    first, latest = first_prompt(ends.start), _latest_prompt(ends.end)
    shown = "" if latest is None else shown_prompt(latest)
    if first is not None and shown == shown_prompt(first):
        shown = ""
    return SessionRow(
        path,
        max(times) if times else None,
        length(read) or 0,
        ends.whole,
        removed,
        named,
        _branch(ends.end) or _branch(ends.start),
        shown,
        shown_id,
    )


def session_rows(files: list[Path], host: Host | None = None) -> list[SessionRow]:
    """Each session as the list of them tells of it, see SessionRow, in
    the order the files come in: the latest first by the launcher's
    clock, see copy_rank. Not by when each says it last did something,
    which its entries give: a session writes those, and one dated far
    ahead would head the list for good."""
    apart = ids_apart(files)
    width = max([SHORT_ID, *map(len, apart.values())])
    return [_row(path, host, f"{apart[path]:{width}}") for path in files]
