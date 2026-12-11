"""Letting go of what the sessions left once it is older than the days
kept (CLAUDE_AIRLOCK_KEEP_DAYS), and of the oldest of it past what is kept
at most, as a launch starts, see let_go_of_old_records: the captures, the
records of processes, what their watchers said aloud, and the lines of the
records of Lines that go by their age (see Kept.aged of state.py). The
copies of the transcripts go so many days after they were found gone (see
old_copies.py of transcripts), the requests to the model by when they were
last added to (see let_go_of_old_bodies of api_log.py).

What a sidecar recorded of a session goes whole: its main file, those
beside it and the note it was left with (see Sidecar.leave), by when the
latest of them came, which is once its session was over. A line goes by
when it was added, none that a session that still runs added (see
State.kept_from), the records of a session going together as each gets
past the days kept.

The state directory is the launcher's alone, no session writes there. What
is in it is still looked at with care: nothing is followed through a link,
what is no file is passed over, as is a file that cannot be looked at, and
one that cannot be let go of stays for a later launch."""

from __future__ import annotations

import math
import os
import stat
import time
from contextlib import suppress
from dataclasses import dataclass, field

from ..settings import Host
from ..state import DAY
from .net.capture import CaptureSidecar
from .proc.processes import ALOUD_DIR, Watcher
from .sidecar import COPYING, LEFT, Sidecar

# The kinds of sidecar whose copies are kept in a directory of their own
KINDS: tuple[type[Sidecar], ...] = (CaptureSidecar, Watcher)
# What a watcher said aloud is in a file of this ending, see aloud_path of
# processes.py
ALOUD_ENDING = ".jsonl"


@dataclass
class _Recorded:
    """What a sidecar recorded of one session as the launcher keeps it,
    each file named after its session (see Sidecar.copy_out): the paths of
    those files, when the latest of them came, how many bytes they hold,
    and whether its main file is among them, or the copy that becomes it,
    and those beside it."""

    files: list[str] = field(default_factory=list)
    came: float = -math.inf
    size: int = 0
    main: bool = False
    beside: bool = False


@dataclass(frozen=True)
class _Endings:
    """What the names of the files a kind of sidecar recorded end with,
    after the session they are of: its main file, the copy that becomes
    it, the note of one left behind, and those beside it."""

    main: str
    copying: str
    left: str
    beside: tuple[str, ...]

    @classmethod
    def of(cls, kind: type[Sidecar]) -> _Endings:
        main = f".{kind.EXTENSION}"
        beside = tuple(main + suffix for suffix in kind.BESIDE)
        return cls(main, main + COPYING, LEFT, beside)

    def named(self, name: str) -> tuple[str, str] | None:
        """The session a file of that name is of, and which ending it has,
        none for a name of no such file."""
        for ending in (self.main, self.copying, self.left, *self.beside):
            if name.endswith(ending) and len(name) > len(ending):
                return name.removesuffix(ending), ending
        return None


def let_go_of_old_records(host: Host, days: int) -> None:
    """Let go of what the sessions left that is older than so many days,
    and of the oldest of it past what is kept at most, see the module."""
    now = time.time()
    oldest = now - days * DAY
    for kind in KINDS:
        _let_go_of_old_recorded(kind, host, oldest, now)
    since = host.state.kept_from(days, now)
    _let_go_of_old_aloud(host, since, now)
    for record in host.state.aged_records():
        with suppress(OSError):
            record.let_go_of_older(since, days)


def _came(about: os.stat_result, now: float) -> float:
    """When a file came, or was last written where that is later: by
    when what is known of it last changed, which no one sets (docker cp
    keeps the time a sidecar last wrote, which can be long before its
    session was over). Not by a time it says it was written past now,
    which none was."""
    written = about.st_mtime if about.st_mtime <= now else -math.inf
    return max(about.st_ctime, written)


def _recorded_in(directory: str, endings: _Endings, now: float) -> dict[str, _Recorded]:
    """What sidecars of a kind recorded in a directory, by the session
    each is of, see _Endings. A file of another name is passed over, a
    record being written under gVisor (see host_health.py) and the
    directory of what watchers said aloud among them, as is what is
    neither a file nor a link. Raises OSError when the directory cannot
    be listed."""
    found: dict[str, _Recorded] = {}
    with os.scandir(directory) as listed:
        for entry in listed:
            named = endings.named(entry.name)
            if named is None:
                continue
            try:
                about = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not (stat.S_ISREG(about.st_mode) or stat.S_ISLNK(about.st_mode)):
                continue
            session, ending = named
            recorded = found.setdefault(session, _Recorded())
            recorded.files.append(entry.path)
            recorded.came = max(recorded.came, _came(about, now))
            recorded.size += about.st_size
            recorded.main |= ending in (endings.main, endings.copying)
            recorded.beside |= ending in endings.beside
    return found


def _let_go_of_old_recorded(
    kind: type[Sidecar], host: Host, oldest: float, now: float
) -> None:
    """Let go of what sidecars of a kind recorded of the sessions whose
    latest file came before oldest, and past what is kept at most (see
    Sidecar.KEPT), of the oldest sessions': the latest are kept. And at
    once of the files beside a main file that is gone, which go with it."""
    directory = kind.directory(host)
    endings = _Endings.of(kind)
    try:
        found = _recorded_in(directory, endings, now)
    except OSError:
        return
    sessions, size = 0, 0
    for session, recorded in sorted(
        found.items(), key=lambda item: item[1].came, reverse=True
    ):
        if not recorded.main and recorded.beside:
            if not _main_there(directory, session, endings):
                _let_go_of(recorded.files, endings.main)
            continue
        sessions += 1
        size += recorded.size
        within = sessions <= kind.KEPT.sessions and size <= kind.KEPT.size
        if not within or recorded.came < oldest:
            _let_go_of(recorded.files, endings.main)


def _main_there(directory: str, session: str, endings: _Endings) -> bool:
    """Whether the main file of a session, or the copy that becomes it, is
    there, looked at again: a launcher that collects a sidecar gives its
    copy its name before it copies those beside it, and the directory may
    have been listed as it did."""
    return any(
        os.path.lexists(os.path.join(directory, session + ending))
        for ending in (endings.main, endings.copying)
    )


def _let_go_of(files: list[str], main: str) -> None:
    """Remove the files of a session, its main file first: what is left of
    a launcher killed meanwhile goes as files beside one that is gone.
    One that cannot be removed stays."""
    for file in sorted(files, key=lambda file: not file.endswith(main)):
        with suppress(OSError):
            os.unlink(file)


def _let_go_of_old_aloud(host: Host, since: float, now: float) -> None:
    """Let go of what the watchers of sessions said aloud that came before
    since (see State.kept_from), none of a session that runs. What the
    watcher of a session said goes as it is collected (see
    Watcher.collect): this is what is left of one removed by hand, which
    no launcher collects."""
    directory = os.path.join(host.state.process_records_dir, ALOUD_DIR)
    try:
        with os.scandir(directory) as listed:
            entries = [e for e in listed if e.name.endswith(ALOUD_ENDING)]
    except OSError:
        return
    for entry in entries:
        with suppress(OSError):
            about = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(about.st_mode) or _came(about, now) >= since:
                continue
            os.unlink(entry.path)
