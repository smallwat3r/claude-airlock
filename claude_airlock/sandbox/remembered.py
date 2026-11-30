"""What the launcher keeps of earlier launches that a session could have
turned to its use since, for later launches to go by:

- The files of secrets that were hidden through a link named as one (see
  hidden_files of hidden.py). A session can remove the link, and with it
  all that said the file holds secrets: they go on being hidden while
  they are there.
- The directories that were a session's to write, each with where it led
  then (see WrittenDir). A link a session left in one is still its doing
  once the directory is mounted read-only, or not at all (see
  refuse_withheld_dirs of mounts.py).

Of every project at once: a file or a directory is the same whichever
project's session had it. The latest MOST_REMEMBERED of each are kept, and
none that is gone."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TypeIs

from ..files import (
    GONE,
    NotRead,
    json_object,
    locked,
    private_dir,
    read_plain,
    write_whole,
)
from ..notice import warn
from ..settings import Host

# Of each kind, as many as are kept, and the bytes of the file that are
# read: a path of 4096 bytes, each written as JSON escapes it, six for one
MOST_REMEMBERED = 1000
REMEMBERED_BYTES = 2 * MOST_REMEMBERED * 6 * 4096


@dataclass(frozen=True)
class WrittenDir:
    """A directory that was a session's to write, by its path (path), and
    where it led when the session was given it (led): what the session
    wrote is there, whatever has become of the path since. A session that
    could write the directory above it can have made it a link, for the
    path to lead where the session chose, ~/.aws: so where it led is
    never asked again. None for one an earlier version of the launcher
    kept, by its path alone: see Written of withheld.py for how such a
    one is taken."""

    path: str
    led: str | None = None

    @classmethod
    def given(cls, path: str) -> WrittenDir:
        """A directory a session is given to write now, with where it
        leads now."""
        return cls(path, os.path.realpath(path))


def _absolute(value: object) -> TypeIs[str]:
    """Whether a value of the record is an absolute path."""
    return isinstance(value, str) and os.path.isabs(value)


def _paths(value: object) -> tuple[str, ...]:
    """The absolute paths of a field of the record, none of what is no
    such path."""
    if not isinstance(value, list):
        return ()
    return tuple(path for path in value if _absolute(path))


def _written_dirs(value: object) -> tuple[WrittenDir, ...]:
    """The directories of the record that were a session's to write, none
    of what is no such entry: each by its absolute path, with where it led
    when that is an absolute path, and without it when it is not, as an
    earlier version kept it. A path alone is one of those."""
    if not isinstance(value, list):
        return ()
    found = []
    for entry in value:
        if _absolute(entry):
            found.append(WrittenDir(entry))
        elif isinstance(entry, dict) and _absolute(path := entry.get("path")):
            led = entry.get("led")
            found.append(WrittenDir(path, led if _absolute(led) else None))
    return tuple(found)


def _not_gone(path: str) -> bool:
    """Whether a file can be there: not when nothing is, but when what
    it is in is closed to the launcher, which a session can make it, for
    the file to be forgotten and readable once it is opened again."""
    try:
        os.lstat(path)
    except OSError as problem:
        return problem.errno not in GONE
    return True


def _led_there(written: WrittenDir) -> bool:
    """Whether what a session wrote in a directory can be there still:
    where it led when it was given, or, of one kept by its path alone, the
    path, see _not_gone. Not where either leads now: a link a session made
    in the place of the directory keeps it, as what it led to has to be
    gone for it to be forgotten."""
    return _not_gone(written.led or written.path)


def _latest[T](
    kept: Sequence[T], added: Iterable[T], there: Callable[[T], bool]
) -> tuple[T, ...]:
    """What was kept and what is added, the added last, each once, none
    that is not there any more, no more than MOST_REMEMBERED of the
    latest."""
    new = list(dict.fromkeys(added))
    again = set(new)
    latest = [each for each in kept if each not in again] + new
    return tuple(each for each in latest if there(each))[-MOST_REMEMBERED:]


@dataclass(frozen=True)
class Remembered:
    """What earlier launches left to go by, see the module."""

    hidden_through_links: tuple[str, ...] = ()
    written: tuple[WrittenDir, ...] = ()

    @classmethod
    def load(cls, host: Host) -> Remembered:
        """What is kept, nothing when nothing is. Said when it cannot be
        read: what it would have kept hidden or refused is not, then."""
        content = read_plain(host.remembered_file, REMEMBERED_BYTES)
        said = None if isinstance(content, NotRead) else json_object(content)
        if said is None:
            if content is not NotRead.ABSENT:
                warn(
                    f"{host.remembered_file} cannot be read, what earlier"
                    " launches left in it is not gone by, and it is written anew"
                )
            return cls()
        return cls(
            _paths(said.get("hidden_through_links")),
            _written_dirs(said.get("written")),
        )

    def save(self, host: Host) -> None:
        """Write it whole, in the place of what was kept."""
        private_dir(host.state_dir)
        write_whole(host.remembered_file, json.dumps(dataclasses.asdict(self)))

    def adding(
        self, hidden_through_links: Iterable[str], written: Iterable[WrittenDir]
    ) -> Remembered:
        """What is kept with this added, see _latest: of what was hidden
        through a link what can still be there (see _not_gone), of the
        directories those where what a session wrote can still be (see
        _led_there). A directory that led elsewhere when it was given
        again is another, and both are kept."""
        return Remembered(
            _latest(self.hidden_through_links, hidden_through_links, _not_gone),
            _latest(self.written, written, _led_there),
        )


def remember(
    host: Host,
    *,
    hidden_through_links: Iterable[str] = (),
    written: Iterable[str] = (),
) -> None:
    """Add to what is kept: files hidden through a link, directories a
    session is given to write now, each with where it leads now (see
    WrittenDir). Under a lock, other launchers add to it too."""
    given = [WrittenDir.given(path) for path in written]
    private_dir(host.state_dir)
    with locked(host.remembered_file + ".lock"):
        kept = Remembered.load(host)
        kept.adding(hidden_through_links, given).save(host)
