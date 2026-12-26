"""What the launchers noted of the sessions as they ran, as --trace, what
follows the sessions and the lines said when one ends show it: how the
sandbox of each was started (see started.py), the uses of the doors (see
door_events.py), what a chat found changed in what Claude Code says (see
changes.py) and the requests to the model (see api_events.py). One more
such record is added here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ...events import Event, Kind
from ...recording.api_calls import call_record
from ...recording.changes import change_event, change_events, change_record
from ...recording.doors import door_record
from ...recording.notes import NewNotes, Notes
from ...recording.started import (
    start_event,
    start_events,
    start_record,
    stays_between,
)
from ...settings import Host
from .api_events import call_event, call_events
from .door_events import door_events, use_event
from .net_events import name_container
from .owners import container_of

# Summary rows, each what it is about and what is said of it, and events
type Noted = tuple[list[tuple[str, str]], list[Event]]


@dataclass(frozen=True)
class NoteKind:
    """One kind of thing the launchers note of the sessions."""

    # Where the notes are kept
    record: Callable[[Host], Notes]
    # How a note of it is shown, none for one that is not
    event: Callable[[dict], Event | None]
    # What gives the summary rows and the events between two times, of
    # one session when it is named
    between: Callable[[Host, float, float, str | None], Noted]
    # What a summary row about the record itself is about
    about: str

    def not_whole(self, host: Host, start: float, end: float) -> list[tuple[str, str]]:
        """The summary row that says what of the time from start to end the
        record does not tell: it cannot be read, or it let go of what was
        noted then (see LetGo.within), by its age or past the lines it
        keeps, whichever it last let go by. None when it tells all of it."""
        record = self.record(host).record
        unread = record.unread()
        if unread:
            said = f"its record CANNOT BE READ, {unread}: what it holds is not told"
            return [(self.about, said)]
        let_go = record.let_go()
        within = None if let_go is None else let_go.within(start, end)
        if let_go is None or within is None:
            return []
        keeps = (
            f"the latest {record.kept.lines} of the project's"
            if let_go.days is None
            else f"what was noted in the last {let_go.days} days"
        )
        until = datetime.fromtimestamp(within)
        said = (
            f"INCOMPLETE, what was noted up to {until:%Y-%m-%d %H:%M:%S}"
            f" is no longer kept: the record keeps {keeps}"
        )
        return [(self.about, said)]


KINDS = (
    NoteKind(start_record, start_event, start_events, "sandbox"),
    NoteKind(door_record, use_event, door_events, "doors"),
    NoteKind(change_record, change_event, change_events, "claude code"),
    NoteKind(call_record, call_event, call_events, "requests"),
)


def noted_events(
    host: Host,
    start: float,
    end: float,
    session: str | None = None,
    noted_over: tuple[float, float] | None = None,
) -> Noted:
    """What was noted of this project's sessions between two times, as
    summary rows and as events. Of one session when it is named, by its
    container. With a row for each record that does not tell all of what
    was noted over that time (see NoteKind.not_whole), or over noted_over
    where given: a trace reads what was noted of the sessions that ran
    from start on, from when each began (see Recorded.lines_span). Of
    all of them, each says which it is of, see name_on_their_lines."""
    rows: list[tuple[str, str]] = []
    events: list[Event] = []
    over = (start, end) if noted_over is None else noted_over
    for kind in KINDS:
        some_rows, some_events = kind.between(host, start, end, session)
        rows += some_rows + kind.not_whole(host, *over)
        events += some_events
    if session is None:
        name_on_their_lines(host, start, end, events)
    return rows, events


def name_on_their_lines(
    host: Host, start: float, end: float, events: list[Event]
) -> None:
    """Have what the launchers noted of the sessions say on its line
    which container it is of, a use of a door, a request to the model
    or what a chat found changed, where more than one session of the
    project ran between two times: a trace has those of every session
    of its time, and what follows the sessions those of all that run,
    as each has the rest of what the launcher recorded (see
    name_container). By the record of starts, not by what was recorded
    of the sessions: one of which nothing is recorded uses the doors
    all the same. Not a start, whose line says which container it is
    of."""
    if len({stay.container for stay in stays_between(host, start, end)}) < 2:
        return
    for event in events:
        container = container_of(event)
        if container and event.kind is not Kind.STARTED:
            name_container([event], container, True)


class NewlyNoted:
    """What is noted of this project's sessions from now on, of one
    session when it is named."""

    def __init__(self, host: Host, session: str | None = None):
        self._new = [
            (NewNotes(kind.record(host), host.project_dir, session), kind.event)
            for kind in KINDS
        ]

    def poll(self) -> list[Event]:
        """The events of what was noted since the last time."""
        events = (shown(note) for new, shown in self._new for note in new.poll())
        return [event for event in events if event]
