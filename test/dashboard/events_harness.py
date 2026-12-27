"""What the checks of the parts of a dashboard's view share: the events of a
trace they are made of, and the view of a trace that gave those."""

from __future__ import annotations

from pathlib import Path

from claude_airlock.dashboard.trace.views import TraceView, made_view
from claude_airlock.events import Event, Kind, Who
from claude_airlock.report.records.owners import Sessions
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

# What a session can have a terminal do, or a reader take for something
# else, in any text of its own
ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def a_view(
    *events: Event, made: float = 9.0, sessions: Sessions | None = None
) -> TraceView:
    """The view of a trace whose transcripts and records gave those events,
    see made_view."""
    trace = SessionTrace(
        [], list(events), session_figures([], "/project"), "", 0, Flagged()
    )
    return made_view(Path("c.jsonl"), trace, made, sessions=sessions)


def prompt(when: float, text: str = "go", **fields: object) -> Event:
    """What the user asks, which starts a turn."""
    return Event(when, Who.USER, Kind.PROMPT, [text], dict(fields))


def ran(pid: int, ppid: int, *argv: str, when: float = 1.0, **fields: object) -> Event:
    """A program started, as the record of processes gives it."""
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values | fields)
