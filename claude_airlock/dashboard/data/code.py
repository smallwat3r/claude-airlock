"""The code of the projects as it is on disk, to be read in the
dashboard, with CLAUDE_AIRLOCK_DASHBOARD_CODE: the files of a project, and
what one of them holds. Each project is in a directory of its own under
one the launcher mounts them in, read-only, by the name of its records
(see host/code.py).

A session writes there as it is read. So nothing is gone into or read
through a link, a file is only read when it is a plain one, and both are
bounded. A file whose name says it holds secrets is neither listed nor
read (see hidden_names), whether it was there when the launcher hid those
it found or came since. Nor is anything of git's own, which can hold the
address of a remote with a token in it."""

from __future__ import annotations

import dataclasses
import enum
import os
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ...errors import Fatal
from ...files import Unopened, opened_below, plain_below
from ...recording.started import tightened_before
from ...sandbox.mounts.hidden import SHADOWED_NAMES, names_secrets
from ...settings import Host, load_settings

# What of git's own is never shown: its directory, or the file that says
# where that of a worktree is
GIT = ".git"
# The directories that are not looked into for the files of a project, by
# name: what was installed, built or cached there, more than the rest of
# it as a rule. A file in one can still be asked for
PASSED_OVER = frozenset(
    (
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".tox",
        ".nox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".terraform",
        ".gradle",
        ".next",
    )
)
# The most files listed of a project and the most directories looked into,
# those nearest its top first
MOST_FILES = 20_000
MOST_DIRS = 5_000
# The most looked at to find them, whatever it is, and how many directories
# one that is looked into is in at the most
MOST_ENTRIES = 200_000
MOST_DEEP = 100
# The most read of a file, and how much of its start is looked at for
# whether it is text
MOST_BYTES = 1 << 20
LOOKED_AT = 8192


class NotShown(enum.StrEnum):
    """Why a file is not shown."""

    GONE = "gone"
    # By its name, see hidden_names
    SECRET = "secret"  # noqa: S105, no password
    GIT = "git"
    # A link, a pipe, or a file the launcher hid, which is a device there
    NOT_PLAIN = "not-plain"
    CLOSED = "closed"
    BINARY = "binary"


_UNOPENED = {
    Unopened.GONE: NotShown.GONE,
    Unopened.CLOSED: NotShown.CLOSED,
}


@dataclass
class Listed:
    """The files of a project: those of each directory that has any, by
    its path below the project, each by its name. passed_over: the names
    of the directories not looked into, for what they are. hidden: how many files
    are not listed as their names are those of secrets. looked: how many
    entries of its directories were looked at. cut: whether there are more
    than were listed."""

    dirs: dict[str, list[str]] = field(default_factory=dict)
    passed_over: set[str] = field(default_factory=set)
    hidden: int = 0
    looked: int = 0
    cut: bool = False


@dataclass(frozen=True)
class FileRead:
    """A file of a project: its size in bytes, when it was last written,
    and its text, none with why. cut: whether that is its start alone."""

    size: int = 0
    written: float = 0.0
    text: str | None = None
    why: NotShown | None = None
    cut: bool = False


def hidden_names(host: Host) -> tuple[str, ...]:
    """The names of the files of a project that are taken to hold secrets
    (see SHADOWED_NAMES), with those the user's config file adds, and those
    the environment of its last session did. Fatal where these cannot be
    told: the project is then not shown."""
    settings = load_settings(tightened_before(host), host.config_file)
    return (*SHADOWED_NAMES, *settings.shadow)


def _looked_at(
    entries: Iterable[os.DirEntry[str]], found: Listed
) -> Iterator[os.DirEntry[str]]:
    """The entries of a directory of a project, until MOST_ENTRIES of all
    of them were looked at."""
    for entry in entries:
        if found.looked >= MOST_ENTRIES:
            found.cut = True
            return
        found.looked += 1
        yield entry


def _sayable(name: str) -> bool:
    """Whether a name of a file can be written in JSON and in a link, which
    one that is no UTF-8 cannot."""
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def below(asked: str) -> PurePosixPath | None:
    """A path below a project as it is asked for, none for what is none: an
    absolute one, one with a way up or an empty part, or with a character
    no path has."""
    parts = asked.split("/")
    if "\0" in asked or any(part in ("", ".", "..") for part in parts):
        return None
    return PurePosixPath(*parts)


@dataclass(frozen=True)
class ProjectCode:
    """The code of a project: where it is mounted, and the names of its
    files that are neither listed nor read, see hidden_names."""

    root: Path
    secrets: tuple[str, ...]

    def listed(self) -> Listed:
        """Its files, the nearest to its top first until there are too
        many."""
        found = Listed()
        waiting = deque([""])
        looked = count = 0
        while waiting:
            if looked >= MOST_DIRS or count >= MOST_FILES:
                found.cut = True
                break
            looked += 1
            directory = waiting.popleft()
            files, inside = self._in(directory, found)
            files.sort()
            room = MOST_FILES - count
            found.cut |= len(files) > room
            if files:
                found.dirs[directory] = files[:room]
            count += len(files[:room])
            if inside and directory.count("/") >= MOST_DEEP:
                found.cut = True
            else:
                waiting += sorted(inside)
        return found

    def _in(self, directory: str, found: Listed) -> tuple[list[str], list[str]]:
        """The files of a directory of it, by name, and the directories in
        that to look into, by their paths. What is not listed goes to
        found."""
        opened = opened_below(self.root, self.root / directory)
        if isinstance(opened, Unopened):
            return [], []
        files: list[str] = []
        inside: list[str] = []
        try:
            with os.scandir(opened) as entries:
                for entry in _looked_at(entries, found):
                    name = entry.name
                    path = f"{directory}/{name}" if directory else name
                    if name.casefold() == GIT or not _sayable(name):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if name in PASSED_OVER:
                            found.passed_over.add(name)
                        else:
                            inside.append(path)
                    elif names_secrets(name, self.secrets):
                        found.hidden += 1
                    elif entry.is_file(follow_symlinks=False):
                        files.append(name)
        except OSError:
            # Removed or closed as it was looked into
            pass
        finally:
            os.close(opened)
        return files, inside

    def read(self, path: PurePosixPath) -> FileRead:
        """What a file of it holds, by its path below it, see the
        module."""
        if GIT in (part.casefold() for part in path.parts):
            return FileRead(why=NotShown.GIT)
        if names_secrets(path.name, self.secrets):
            return FileRead(why=NotShown.SECRET)
        opened = plain_below(self.root, self.root / path)
        if isinstance(opened, Unopened):
            return FileRead(why=_UNOPENED.get(opened, NotShown.NOT_PLAIN))
        try:
            with opened as file:
                about = os.fstat(file.fileno())
                data = file.read(MOST_BYTES + 1)
        except OSError:
            return FileRead(why=NotShown.CLOSED)
        read = FileRead(about.st_size, about.st_mtime)
        if b"\0" in data[:LOOKED_AT]:
            return dataclasses.replace(read, why=NotShown.BINARY)
        cut = len(data) > MOST_BYTES
        if cut:
            # Whole lines of it, unless it is one line
            data = data[:MOST_BYTES]
            data = data[: data.rfind(b"\n") + 1] or data
        return dataclasses.replace(
            read, text=data.decode("utf-8", errors="replace"), cut=cut
        )


@dataclass(frozen=True)
class Code:
    """The code of the projects under the directory they are mounted in,
    see the module, empty where the user does not have it shown."""

    top: str = ""

    @property
    def shown(self) -> bool:
        return bool(self.top)

    def of(self, slug: str, host: Host) -> ProjectCode | None:
        """The code of a project, by the name of its records and its host.
        None where the launcher did not mount it, or where the names of
        its files of secrets cannot be told."""
        root = Path(self.top, slug)
        if not self.shown or not root.is_dir():
            return None
        try:
            return ProjectCode(root, hidden_names(host))
        except Fatal:
            return None
