"""Which of the sessions whose records a conversation's trace holds are its
own, by the containers they ran in. A trace holds the records of every
session of its project that ran in its time (see Recorded.between), and
two sessions side by side each number their processes from 1: what ran in
the other is not what the conversation's calls ran (see ties.py of the
dashboard). Whose an event of the record is, is said here once (see
of_another), by the container the launcher noted or recorded it in (see
container_of). A request to the model is its session's as the rest of
what was noted of it, whichever conversation it says it is of: that is
the session's to write, and its line says it (see place_calls of
api_events.py).

As the launchers noted when each session was over (see note_end of
started.py): of the transcripts a session's launcher saw written, the
first that no session begun before it and running then saw written first
is its own (see own_copy), which a plain --trace picks too. Not known
while a session that ran then is not noted over, or was noted without
them: it runs still, its launcher was killed, or it ran before a launcher
noted them."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ...events import Event
from ...projects import projects_dir
from ...recording.started import NotedStay, noted_stays
from ...recording.transcripts.copies import copy_path
from ...settings import Host
from .predicates import of_the_record


def container_of(event: Event) -> str:
    """The container of the session an event of the launcher's record is
    of (see of_the_record of predicates.py), as the record names it.
    Empty of one that names none, and of what a transcript holds,
    whatever a session has it name."""
    named = event.fields.get("container")
    return named if of_the_record(event) and isinstance(named, str) else ""


def of_another(event: Event, own: frozenset[str] | None) -> bool:
    """Whether an event is of another session than the conversation's
    own: one of the record whose container (see container_of) is none of
    own (see own_containers). Never where own is not known, which takes
    every container's for its own, nor of an event of no container: what
    a transcript holds is the conversation's, the lines of it the
    launcher could not read too."""
    container = container_of(event)
    return own is not None and container != "" and container not in own


def own_containers(
    host: Host, transcript: Path, span: tuple[float, float] | None
) -> frozenset[str] | None:
    """The containers of the sessions of a project whose own a transcript
    of it is, of those that ran from when to when span says, see the
    module: none where that is not known, or no session noted over is
    noted to have written it first."""
    if span is None:
        return None
    first, last = span
    stays = noted_stays(host)
    copy = copy_path(host, transcript)
    found: set[str] = set()
    for at, stay in enumerate(stays):
        if stay.start > last or (stay.over is not None and stay.over < first):
            continue
        if stay.over is None or stay.written is None:
            return None
        if own_copy(host, stays[:at], stay) == copy:
            found.add(stay.container)
    return frozenset(found) or None


def own_copy(host: Host, earlier: Sequence[NotedStay], stay: NotedStay) -> Path | None:
    """The copy of the transcript a session noted over is the own of: the
    first its launcher saw written that is not the first the launcher of
    a session begun before it and running then saw written, that one's
    own, which the later launcher sees written too. One over in the
    moment the other began ran with it, as far as the record tells, its
    times are of a thousandth of a second. None where each of them is
    another's."""
    top = projects_dir(host)
    theirs = {
        copy_path(host, top / other.written[0])
        for other in earlier
        if other.written and (other.over is None or other.over >= stay.start)
    }
    copies = (copy_path(host, top / named) for named in stay.written or ())
    return next((copy for copy in copies if copy not in theirs), None)
