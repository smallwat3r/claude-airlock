"""Which of the sessions whose records a conversation's trace holds are its
own. A trace holds the records of every session of its project that ran in
its time (see Recorded.between), and two sessions side by side each number
their processes from 1: what ran in the other is not what the
conversation's calls ran (see ties.py of the dashboard). Whose an event of
the record is, is said here once (see Sessions.another): of the session
that ran in the container the launcher noted or recorded it in (see
container_of) when it happened. A container's name is not a session, the
sessions of a project one after another all take the same one. A request
to the model is its session's as the rest of what was noted of it,
whichever conversation it says it is of: that is the session's to write,
and its line says it (see place_calls of api_events.py).

A session wrote a transcript, as far as the launchers noted when each was
over (see note_end of started.py), where its launcher saw it written and
no other session of the project ran with it, or where it was first copied
in its time while it alone ran (see sessions_of). Of sessions side by
side each launcher sees what both write, and the order it saw them
written in is that of the prompts, not of the sessions: a transcript
begun while two ran is not known to be either's. Nor is any next to a
session that is not noted over, or was noted without what it saw written:
it runs still, or its launcher was killed.

A plain --trace has to pick the transcript of the latest session all the
same, and goes by that order (see own_copy), saying how it picked."""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from ...events import Event
from ...projects import projects_dir
from ...recording.started import NotedStay, noted_stays
from ...recording.transcripts.copies import copied_between, copy_path
from ...settings import Host
from .predicates import of_the_record


def container_of(event: Event) -> str:
    """The container of the session an event of the launcher's record is
    of (see of_the_record of predicates.py), as the record names it.
    Empty of one that names none, and of what a transcript holds,
    whatever a session has it name."""
    named = event.fields.get("container")
    return named if of_the_record(event) and isinstance(named, str) else ""


def _over(stay: NotedStay) -> float:
    """When a session was over, never for one not noted to be."""
    return math.inf if stay.over is None else stay.over


def _ran_at(stay: NotedStay, when: float) -> bool:
    """Whether a session ran at a time. One over in the moment another
    began ran with it, as far as the record tells: its times are of a
    thousandth of a second."""
    return stay.start <= when <= _over(stay)


def _ran_with(stay: NotedStay, other: NotedStay) -> bool:
    """Whether two sessions ran at the same time, see _ran_at."""
    return stay.start <= _over(other) and other.start <= _over(stay)


@dataclass(frozen=True)
class Sessions:
    """The sessions of a project that ran in a conversation's time, as
    the record of starts has them, in the order they began, and those of
    them that wrote the conversation, its own: none where that is not
    known (see sessions_of)."""

    ran: tuple[NotedStay, ...] = ()
    own: frozenset[NotedStay] | None = None

    @cached_property
    def _in_turn(self) -> dict[str, tuple[list[float], list[NotedStay]]]:
        """The sessions of each container, in the order they began, and
        when each was over: those of one container never run at once, so
        that is their order too."""
        found: dict[str, tuple[list[float], list[NotedStay]]] = {}
        for stay in self.ran:
            overs, stays = found.setdefault(stay.container, ([], []))
            overs.append(_over(stay))
            stays.append(stay)
        return found

    def of(self, event: Event) -> NotedStay | None:
        """The session an event of the record is of: the one that ran in
        its container (see container_of) when it happened. What is of
        the time of none of that container's is of the next of them to
        begin, else of the last: a capture is started before its start
        is noted, the recorders of a session can have another clock than
        its launcher, and the note of a long session's start is let go
        of before the rest of what was recorded of it, which is then the
        next one's as far as the record tells. Of a container no session
        is noted of, one that is not over. None of an event of no
        container."""
        container = container_of(event)
        if not container:
            return None
        found = self._in_turn.get(container)
        if found is None:
            return NotedStay(container, 0.0, None)
        overs, stays = found
        return stays[min(bisect.bisect_left(overs, event.when), len(stays) - 1)]

    def another(self, event: Event) -> bool:
        """Whether an event is of another session than the conversation's
        own: one of the record, in a container, that is of none of its
        own (see of). Never where its own are not known, which takes
        every session's for its own, nor of an event of no container:
        what a transcript holds is the conversation's, the lines of it
        the launcher could not read too."""
        session = self.of(event)
        return self.own is not None and session is not None and session not in self.own


def sessions_of(
    host: Host, transcript: Path, span: tuple[float, float] | None
) -> Sessions:
    """The sessions of a project that ran from when to when span says,
    the time of a transcript of it, and those that wrote the transcript,
    see the module. Not known where one that may have written it is not
    known to, its launcher having seen it written while another session
    ran, or more written than it named, unless one known to have written
    it ran with that one: what the one wrote, the launcher of the other
    saw. A session with no word of what its launcher saw written, one
    that runs still or whose launcher was killed, wrote it where it ran
    alone and the copy was added to in its time, as a conversation
    carried on in it is: next to another session, nothing is known."""
    if span is None:
        return Sessions()
    first, last = span
    stays = noted_stays(host)
    ran = tuple(stay for stay in stays if stay.start <= last and _over(stay) >= first)
    copied = copied_between(host, transcript)
    began = None if copied is None else copied[0]
    copy = copy_path(host, transcript)
    wrote, may_have = [], []
    for stay in ran:
        if stay.over is None or stay.written is None:
            if not _alone(stays, stay, None):
                return Sessions(ran)
            if any(_ran_at(stay, when) for when in copied or ()):
                wrote.append(stay)
            continue
        named = copy in _seen_written(host, stay)
        if named and _alone(stays, stay, began):
            wrote.append(stay)
        elif named or stay.many > len(stay.written or ()):
            may_have.append(stay)
    known = all(any(_ran_with(stay, one) for one in wrote) for stay in may_have)
    return Sessions(ran, frozenset(wrote) if wrote and known else None)


def _seen_written(host: Host, stay: NotedStay) -> list[Path]:
    """The copies of the transcripts the launcher of a session named as
    seen written, in the order it saw them."""
    top = projects_dir(host)
    return [copy_path(host, top / named) for named in stay.written or ()]


def _alone(stays: Sequence[NotedStay], stay: NotedStay, began: float | None) -> bool:
    """Whether what the launcher of a session saw written is the
    session's for sure, of a transcript first copied at a time: no other
    session of the project ran with it, or none ran at that time, in its
    own."""
    others = [other for other in stays if other is not stay]
    if not any(_ran_with(stay, other) for other in others):
        return True
    return (
        began is not None
        and _ran_at(stay, began)
        and not any(_ran_at(other, began) for other in others)
    )


def own_copy(host: Host, earlier: Sequence[NotedStay], stay: NotedStay) -> Path | None:
    """The copy of the transcript a plain --trace takes for the own of a
    session noted over, by the order its launcher saw them written: the
    first that is not the first the launcher of a session begun before
    it and running then saw written, that one's own, which the later
    launcher sees written too. Not for sure where sessions ran side by
    side, see the module. One over in the moment the other began ran
    with it, as far as the record tells, its times are of a thousandth
    of a second. None where each of them is another's."""
    top = projects_dir(host)
    theirs = {
        copy_path(host, top / other.written[0])
        for other in earlier
        if other.written and (other.over is None or other.over >= stay.start)
    }
    copies = _seen_written(host, stay)
    return next((copy for copy in copies if copy not in theirs), None)
