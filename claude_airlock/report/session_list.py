"""The sessions of a project as a list of them tells of each, a line or
an object a session: when it last did something, how long its transcript
is, whether it was removed, and its title. What --trace list shows, and
the chat's /resume asks which of. Of each transcript no more is read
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

from ..files import Unopened, bounded_lines, line_read, plain_below, plain_or_why
from ..projects import projects_dir_of
from ..recording.transcripts.copies import copy_path, length
from ..settings import Host
from .layout import JSON_SCHEMA
from .shown import size
from .transcripts.entries import SHORT_ID, entry_times, ids_apart, short_id, title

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
# What the title of a session read in part says where neither Claude's
# title nor a prompt is in what was read
NONE_READ = f"(no prompt in its first {LISTED_START >> 10} kB)"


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
    whether it was removed, its title, and as much of its id as tells it
    apart from the others listed (see ids_apart), padded as wide as the
    widest of those."""

    path: Path
    last: datetime | None
    bytes: int
    whole: bool
    removed: bool
    title: str
    shown_id: str = ""

    @property
    def line(self) -> str:
        """The line of --trace list: the time, the start of the id
        (enough to name it to --trace), the length and the title."""
        when = f"{self.last:%Y-%m-%d %H:%M}" if self.last else ""
        removed = "REMOVED  " if self.removed else ""
        return (
            f"{when:16}  {self.shown_id or short_id(self.path)}  {size(self.bytes):>7}"
            f"  {removed}{self.title}"
        )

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
    return SessionRow(
        path,
        max(times) if times else None,
        length(read) or 0,
        ends.whole,
        removed,
        named,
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
