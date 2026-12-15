"""What a trace looked at of the launcher's records besides its
transcripts, as it was before it read them (see RecordsLooked): what is
made of a trace is made again once that changes, as the dashboard makes
its views again (see stored.py of the dashboard). The launcher lets go of
the oldest of its records, by their age or past what it keeps (see
old_records.py of recording, and Lines of state.py), and a trace made
again then has none of what went.

Not what each record of Lines keeps, which a trace says as the record
last let go of its lines: of the record, not of the time of the trace.
Nor the egress proxy's log, which the proxy rotates by itself, as often
as a session has it do so: what is made of a trace keeps what the log
held then."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ...files import stamp_of
from ...settings import Host
from ...state import LetGo, Lines
from .api_events import bodies_named
from .noted import KINDS
from .recorded import Recorded, session_files


def lines_read(host: Host) -> list[Lines]:
    """The records of Lines a trace reads: that of the sessions, whose
    lines name what was recorded of each (see recorded_sessions), and
    those of what the launchers noted of them, see KINDS of noted.py."""
    return [host.state.traced_sessions, *(kind.record(host).record for kind in KINDS)]


def lines_let_go(host: Host) -> tuple[LetGo | None, ...]:
    """What each record of Lines a trace reads let go of (see lines_read),
    as its first line says, see Lines.let_go."""
    return tuple(record.let_go() for record in lines_read(host))


@dataclass(frozen=True)
class RecordsLooked:
    """What a trace looked at of the launcher's records, as it was before
    it read them: from when to when what it reads of them was noted (see
    Recorded.lines_span), how far each record of Lines it reads (see
    lines_read) let go of what was noted then, none where it did not
    (see LetGo.within), the files it reads, each with its stamp, none
    for one that is not there, and the directories it tells of, each
    with whether it is there: what a trace says of one."""

    span: tuple[float, float]
    let_go: tuple[float | None, ...]
    files: tuple[tuple[Path, tuple[int, ...] | None], ...]
    dirs: tuple[tuple[Path, bool], ...]

    @classmethod
    def taken(
        cls,
        span: tuple[float, float],
        let_go: Sequence[LetGo | None],
        files: Iterable[Path],
        dirs: Iterable[Path],
    ) -> RecordsLooked:
        """Of what was noted over a span of time, whose records of Lines
        let go of what let_go says: with the files and the directories as
        they are now."""
        return cls(
            span,
            tuple(None if one is None else one.within(*span) for one in let_go),
            tuple((path, stamp_of(path)) for path in files),
            tuple((path, path.is_dir()) for path in dirs),
        )


def records_looked(
    host: Host, recorded: Recorded, let_go: Sequence[LetGo | None]
) -> RecordsLooked:
    """What a trace looks at of the records of the sessions it has
    (recorded), the records of Lines it read them of having let go of
    what let_go says as it began, before it reads them: the files of
    what was recorded of each session (see session_files), and the
    directories the bodies of their requests to the model are kept in
    (see bodies_named), over all of their stay."""
    files = [path for one in recorded.sessions for path in session_files(host, one)]
    dirs = bodies_named(host, *recorded.stay)
    return RecordsLooked.taken(recorded.lines_span, let_go, dict.fromkeys(files), dirs)
