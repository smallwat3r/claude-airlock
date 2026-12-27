"""What the checks of the dashboard's views of conversations share: sessions
recorded with a long transcript, and what is read back of their views."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from dashboard_harness import SESSION, a_failure, recorded_session
from harness import LauncherTest
from packets import sample_capture

from claude_airlock.dashboard.data import conversations, stored
from claude_airlock.dashboard.data.figures import FiguresMade, figures_made
from claude_airlock.dashboard.trace.sections.commands import CommandQuery
from claude_airlock.dashboard.trace.traces import Choice
from claude_airlock.dashboard.trace.views import TraceView
from claude_airlock.recording import records
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.settings import Host

CONVERSATION = str(uuid.UUID(int=7))
# The name the capture of a session is kept by
CAPTURED = "claude-proj.pcap"
# An entry no trace has an event of, for a transcript to hold as much as
# the view of a long conversation's does to be kept
PADDING = {"type": "padding", "text": "x" * stored.KEPT_FROM_BYTES}


def long_session(case: LauncherTest, container: str) -> Path:
    """A session as a launcher leaves it, see recorded_session, whose
    conversation is long enough for its view to be kept."""
    return recorded_session(case, container, CONVERSATION, (*SESSION, PADDING))


def written_over(path: Path, was: bytes, now: bytes) -> None:
    """A file written over in place, as long as it was, its times put
    back after: what a session can do to a transcript."""
    about = path.stat()
    assert len(was) == len(now)
    whole = path.read_bytes()
    assert was in whole
    with open(path, "r+b") as file:
        file.write(whole.replace(was, now))
    os.utime(path, ns=(about.st_atime_ns, about.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (
        about.st_size,
        about.st_mtime_ns,
    )


def files_of(case: LauncherTest, path: Path) -> stored.MadeOf:
    """The files of a conversation as they are now, see made_of_files."""
    return stored.made_of_files(case.host, path)


def figures_read(host: Host, path: Path) -> FiguresMade:
    """The figures of a conversation as the dashboard reads them, see
    FiguresMaker of conversations.py."""
    reading = conversations.figures_reading()
    read = conversations.light_figures(host, path, reading)
    return figures_made(read, bool(reading.cut or reading.left))


def a_session_recorded(
    case: LauncherTest,
    path: Path,
    since: float,
    capture: str = "",
    processes: str = "",
) -> None:
    """A session of the record that started so many seconds before the
    launcher copied the transcript of a conversation and was over a
    minute later, with that capture or record of its processes."""
    copied = copy_path(case.host, path).stat().st_mtime
    start = copied - since
    session = TracedSession(
        "claude-proj",
        str(case.project),
        start,
        capture=capture,
        processes=processes,
        end=start + 60,
    )
    records.record_traced_session(case.host, session)


def a_capture(case: LauncherTest, path: Path) -> Path:
    """The capture of a session that ran in the time of a conversation
    (see sample_capture), with its line of the record: its main file,
    as the launcher keeps it."""
    captures = Path(case.host.state.captures_dir)
    captures.mkdir(parents=True, exist_ok=True)
    copied = copy_path(case.host, path).stat().st_mtime
    (captures / CAPTURED).write_bytes(sample_capture(copied - 30))
    a_session_recorded(case, path, 30, capture=CAPTURED)
    return captures / CAPTURED


def reached(view: TraceView) -> bool:
    """Whether a view tells of what the session of a_capture reached."""
    return any("good.test" in line for line in view.header)


def given_back(number: int, text: str) -> dict:
    """The result of the call of that number, which gave a text to read."""
    result = a_failure(number)
    (block,) = result["message"]["content"]
    block.update(content=text, is_error=False)
    return result


def everything(view: TraceView) -> tuple[object, ...]:
    """All a view gives a page, but when it was made."""
    summary = view.summary()
    del summary["made"]
    total, listed = view.events(Choice(), 0, view.count + 1)
    wholes = [view.event(place) for place in range(total)]
    commands = view.commands(CommandQuery(), 0, view.commands_count + 1)
    return summary, listed, wholes, commands
