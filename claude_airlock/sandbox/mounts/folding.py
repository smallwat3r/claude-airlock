"""A launch that would hide or protect a file in a directory of the host
that folds case, refused, see refuse_case_folding.

A mount covers one name. Where a directory folds case, as APFS does on
the volumes macOS makes by default, which Docker Desktop shares as they
are, .ENV is another name of .env: a new one to Linux in the session,
with nothing mounted over it. A session would read a file hidden as one
of secrets (see hidden.py) or write a path protected (see protected_dirs
of extra_dirs.py) through another case of its name. A directory hidden,
covered, held or protected stands whatever its name, Linux keeps one name
for each. A mount for every case of a name is no way out (256 of them
for .env.local), nor is covering the directory instead, which for a .env
at the top of a project is the project."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable

from ...errors import Fatal
from ...events import flat
from ...settings import Settings, variable

# Where what a session is given can be kept for case to tell its names
# apart, as the launch says it
CASE_SENSITIVE = (
    'a case-sensitive volume (an "APFS (Case-sensitive)" volume made with Disk Utility)'
)


def _swapped(name: str) -> str:
    """A name with the case of its ASCII letters swapped: the same name
    where a file system folds case, every one that does folds those."""
    return "".join(c.swapcase() if c.isascii() else c for c in name)


def _tells(name: str) -> bool:
    """Whether a name can tell if its directory folds case: it has an
    ASCII letter, whose case can be swapped."""
    return any(c.isascii() and c.isalpha() for c in name)


def _same_swapped(path: str) -> bool | None:
    """Whether a path and the same with the case of its name swapped (see
    _swapped) are one file. Not where case tells names apart: there the
    other is no file, or another (a and A both). None for a path that is
    gone. OSError for one that cannot be looked at."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return None
    directory, name = os.path.split(path)
    try:
        other = os.lstat(os.path.join(directory, _swapped(name)))
    except FileNotFoundError:
        return False
    return os.path.samestat(found, other)


def _told(directory: str, name: str) -> bool | None:
    """Whether a directory folds case, by a name in it, else by the first
    other name in it that tells (see _tells), one that is gone since it
    was listed passed over. None where that cannot be told there: the
    directory cannot be looked into, or no name in it tells."""
    try:
        if _tells(name):
            same = _same_swapped(os.path.join(directory, name))
            if same is not None:
                return same
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name == name or not _tells(entry.name):
                    continue
                same = _same_swapped(entry.path)
                if same is not None:
                    return same
    except OSError:
        return None
    return None


def _one_file_system(directory: str, parent: str) -> bool:
    """Whether a directory is on the file system of the one above it,
    False where that cannot be told."""
    try:
        return os.lstat(directory).st_dev == os.lstat(parent).st_dev
    except OSError:
        return False


def folds_case(path: str) -> bool:
    """Whether the directory a path is in folds case on the host: whether
    a name in it is the same file with the case of its ASCII letters
    swapped, see _told. Asked of the directory, not of the system: a Mac
    can have a volume where case tells names apart, and Linux one where
    it does not. Where the directory cannot tell, a session can close it
    to the launcher, by its own name in the directory above it, and so
    on up while that is on the same file system: folding is a file
    system's, a volume of APFS folds case or does not as a whole. True
    where nothing on the way up tells, or the way leaves the file
    system."""
    directory, name = os.path.split(path)
    while (told := _told(directory, name)) is None:
        parent, own = os.path.split(directory)
        if parent == directory or not _one_file_system(directory, parent):
            return True
        directory, name = parent, own
    return told


def _another_case(path: str) -> str:
    """Another case of a path's name, to say, empty for one that has
    none of ASCII."""
    name = os.path.basename(path)
    other = _swapped(name)
    return f" ({flat(other)})" if other != name else ""


def _hidden_said(path: str) -> str:
    return (
        f"{flat(path)} is to be hidden from a session, and the directory it is"
        " in folds case: a session would read it under another case of its"
        f" name{_another_case(path)}, which nothing hides. Keep what a session"
        f" is given on {CASE_SENSITIVE}, keep files of secrets out of it, or set"
        f" {variable('case_folding')}=1 to launch anyway"
    )


def _protected_said(path: str) -> str:
    return (
        f"{flat(path)} is protected by {variable('protect')}, and the directory"
        " it is in folds case: a session would write it under another case of"
        f" its name{_another_case(path)}, which nothing protects. Keep what a"
        f" session is given on {CASE_SENSITIVE}, protect a directory instead,"
        f" which holds in any case, or set {variable('case_folding')}=1 to"
        " launch anyway"
    )


def refuse_case_folding(
    settings: Settings,
    hidden: Iterable[str],
    protected: Iterable[str],
    folds: Callable[[str], bool] = folds_case,
) -> list[str]:
    """Fatal for a file to hide from a session (hidden) or to protect
    (protected) that is in a directory that folds case, see folds_case:
    the session would read the one, or write the other, under another
    case of its name. Said of the first found, with what to do. Unless
    CLAUDE_AIRLOCK_CASE_FOLDING=1 says to launch all the same: then the
    directories that fold, each once, for the start of the session to
    say so, see Start.with_case_folding of started.py. None where none
    does. A directory, or a path that leads to
    one, is passed over, it stands in any case. Each directory is asked
    once, by where it leads, which is what docker mounts. folds is how,
    for the checks."""
    told: dict[str, bool] = {}
    folding: dict[str, None] = {}
    for paths, said in ((hidden, _hidden_said), (protected, _protected_said)):
        for path in paths:
            real = os.path.realpath(path)
            if os.path.isdir(real):
                continue
            directory = os.path.dirname(real)
            if directory not in told:
                told[directory] = folds(real)
            if not told[directory]:
                continue
            if not settings.case_folding:
                raise Fatal(said(path))
            folding[directory] = None
    return list(folding)
