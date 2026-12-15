"""What a trace looked at of the launcher's records besides its
transcripts, as it was before it read them (see RecordsLooked): what is
made of a trace is made again once that changes, as the dashboard makes
its views again (see stored.py of the dashboard). The launcher lets go of
the oldest of its records, by their age or past what it keeps (see
old_records.py of recording, and Lines of state.py), and a trace made
again then has none of what went.

Not the egress proxy's log, which the proxy rotates by itself, as often
as a session has it do so: what is made of a trace keeps what the log
held then."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ...files import stat_stamp
from ...settings import Host
from ...state import LetGo, Lines
from .api_events import bodies_named
from .noted import KINDS
from .recorded import Recorded, session_files

# What tells a file from the same written since, see stat_stamp
type Stamp = tuple[int, ...]


def lines_read(host: Host) -> list[Lines]:
    """The records of Lines a trace reads: that of the sessions, whose
    lines name what was recorded of each (see recorded_sessions), and
    those of what the launchers noted of them, see KINDS of noted.py."""
    return [host.state.traced_sessions, *(kind.record(host).record for kind in KINDS)]


def lines_let_go(host: Host) -> tuple[LetGo | None, ...]:
    """What each record of Lines a trace reads let go of (see lines_read),
    as its first line says, see Lines.let_go."""
    return tuple(record.let_go() for record in lines_read(host))


def _stamp(path: Path) -> Stamp | None:
    """The stamp of a file, none where it is not there. Not through a
    link."""
    try:
        return stat_stamp(os.stat(path, follow_symlinks=False))
    except OSError:
        return None


@dataclass(frozen=True)
class RecordsLooked:
    """What a trace looked at of the launcher's records, as it was before
    it read them: from when it looked through them (see Recorded.stay),
    what each record of Lines it reads (see lines_read) had let go of
    where that reaches this time, none where it does not (see
    LetGo.reaches), the files it reads, each with its stamp, none for
    one that is not there, and the directories it tells of, each with
    whether it is there: what a trace says of one."""

    since: float
    let_go: tuple[LetGo | None, ...]
    files: tuple[tuple[Path, Stamp | None], ...]
    dirs: tuple[tuple[Path, bool], ...]

    @classmethod
    def taken(
        cls,
        since: float,
        let_go: Sequence[LetGo | None],
        files: Iterable[Path],
        dirs: Iterable[Path],
    ) -> RecordsLooked:
        """Of records looked through from since on, whose records of Lines
        let go of what let_go says: with the files and the directories as
        they are now."""
        return cls(
            since,
            tuple(
                one if one is not None and one.reaches(since) else None
                for one in let_go
            ),
            tuple((path, _stamp(path)) for path in files),
            tuple((path, path.is_dir()) for path in dirs),
        )

    def again(self, host: Host) -> RecordsLooked:
        """The same records as they are now: alike while a trace made
        again would read the same of them."""
        return RecordsLooked.taken(
            self.since,
            lines_let_go(host),
            (path for path, _ in self.files),
            (path for path, _ in self.dirs),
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
    since, end = recorded.stay
    files = [path for one in recorded.sessions for path in session_files(host, one)]
    dirs = bodies_named(host, since, end)
    return RecordsLooked.taken(since, let_go, dict.fromkeys(files), dirs)
