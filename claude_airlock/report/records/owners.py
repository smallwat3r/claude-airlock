"""Which of the sessions whose records a conversation's trace holds are its
own, by the containers they ran in. A trace holds the records of every
session of its project that ran in its time (see Recorded.between), and
two sessions side by side each number their processes from 1: what ran in
the other is not what the conversation's calls ran (see ties.py of the
dashboard).

As the launchers noted when each session was over (see note_end of
started.py): of the transcripts a session's launcher saw written, the
first that no session begun before it and running then saw written first
is its own, as a plain --trace picks it. Not known while a session that
ran then is not noted over, or was noted without them: it runs still, its
launcher was killed, or it ran before a launcher noted them."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ...projects import projects_dir
from ...recording.started import NotedStay, noted_stays
from ...recording.transcripts.copies import copy_path
from ...settings import Host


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
        if _own_copy(host, stays[:at], stay) == copy:
            found.add(stay.container)
    return frozenset(found) or None


def _own_copy(host: Host, earlier: Sequence[NotedStay], stay: NotedStay) -> Path | None:
    """The copy of the transcript a session noted over is the own of: the
    first its launcher saw written that no session begun before it and
    running then saw written first, which its launcher saw written too.
    None where each of them is."""
    top = projects_dir(host)
    theirs = {
        copy_path(host, top / other.written[0])
        for other in earlier
        if other.written and (other.over is None or other.over >= stay.start)
    }
    for named in stay.written or ():
        copy = copy_path(host, top / named)
        if copy not in theirs:
            return copy
    return None
