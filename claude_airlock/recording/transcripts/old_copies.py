"""Letting go of the copies of the transcripts that are no longer there,
so many days after a launch first found them gone, see
let_go_of_old_copies."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import time
from pathlib import Path

from ...events import flat
from ...files import (
    write_whole,
)
from ...notice import warn
from ...projects import (
    MOST_SUBAGENT_DEPTH,
    MOST_WORKTREES,
    SUBAGENTS_DIR,
    TRANSCRIPT_SUFFIX,
    projects_dir,
    worktree_of,
)
from ...settings import Host
from .copies import (
    GONE_SUFFIX,
    OF_A_COPY,
    SUBAGENTS_SUFFIX,
    directory_entry,
    plain_entry,
    transcript_gone,
)


def let_go_of_old_copies(host: Host, days: int) -> None:
    """Let go of the copies of the transcripts that are no longer there,
    so many days after a launch first found them gone (see
    Settings.keep_days). The copies of one transcript go together, and
    none while it is there: one put aside is never written again, and it
    is what says the transcript was rewritten as long as that can be
    traced. Nor those of the subagents
    of a session while its transcript is there, its trace shows what
    they did from them (see removed_subagents of copies.py). Those of a
    transcript that was removed are what says it was, see
    removed_transcripts there, and what it did: not counted from when
    they were last added to, a session can remove the transcript of one
    that ran long ago. A transcript is there in the directory of a
    worktree of its project too (see copy_path there), and one that
    cannot be opened is not gone: a session can close it to the
    launcher. None of a session that runs either, however long it has
    (see State.kept_from): a session can remove its own transcript. Of a
    project with more directories named as its worktrees' than
    MOST_WORKTREES, which a session can make, nothing is let go of, and
    that is said: each copy is looked for in each place, at every launch
    of any project."""
    oldest = host.state.aging(days).since
    projects = projects_dir(host)
    try:
        with os.scandir(projects) as listed:
            names = sorted(entry.name for entry in listed)
    except FileNotFoundError:
        names = []
    except OSError:
        # Nothing is known gone of a directory of projects that cannot be
        # listed
        return
    # By the directory Claude Code keeps a project's transcripts in
    for kept in Path(host.state.transcript_copies_dir).glob("*"):
        there = [
            projects / name
            for name in names
            if name == kept.name or worktree_of(name, kept.name)
        ]
        if len(there) > MOST_WORKTREES + 1:
            warn(
                f"the project of {flat(kept.name)} has more than {MOST_WORKTREES}"
                " directories of transcripts named as its worktrees', which a"
                " session can make: none of the launcher's copies of its"
                " transcripts is let go of while they are there"
            )
            continue
        found = Places.listed(projects, there)
        _let_go_of_old(projects, kept, found, oldest)
        for theirs in kept.glob(f"*{SUBAGENTS_SUFFIX}"):
            session = theirs.name.removesuffix(SUBAGENTS_SUFFIX)
            if found.gone(f"{session}{TRANSCRIPT_SUFFIX}"):
                places = found.below(session, SUBAGENTS_DIR)
                _let_go_of_old_subagents(projects, theirs, places, oldest)
            with contextlib.suppress(OSError):
                # Once it is empty
                theirs.rmdir()


class Places:
    """The places a transcript could be, under a directory of projects
    (top), each listed once, for a name to be looked for in all of them
    at the cost of one look at each, not of one open: a session can make
    many, and a launch looks for each copy kept. Each place with the
    names in it, none known of one that cannot be listed (see
    _names_in)."""

    def __init__(self, top: Path, listed: list[tuple[Path, set[str] | None]]) -> None:
        self._top = top
        self._listed = listed

    @classmethod
    def listed(cls, top: Path, places: list[Path]) -> Places:
        """The places, each listed."""
        return cls(top, [(place, _names_in(place)) for place in places])

    def below(self, name: str, *more: str) -> Places:
        """The places a name, and what more is below it, leads to from
        each of these, for the subagents of a session: listed where the
        name is in a place, known to hold nothing without a look where it
        is not, and nothing known of where the place could not be listed,
        as of the place itself. A look at each of these for each session
        gone would cost sessions times places, a session can make many of
        both."""
        found: list[tuple[Path, set[str] | None]] = []
        for place, names in self._listed:
            path = place.joinpath(name, *more)
            if names is None:
                found.append((path, None))
            elif name in names:
                found.append((path, _names_in(path)))
            else:
                found.append((path, set()))
        return Places(self._top, found)

    def gone(self, name: str) -> bool:
        """Whether a transcript of that name is gone from each place, see
        transcript_gone: not from one that cannot be listed, nor through
        a link, which it is not opened through either, and one that is
        listed is looked at, as one that cannot be opened is not gone."""
        return all(
            listed is not None
            and (name not in listed or transcript_gone(self._top, place / name))
            for place, listed in self._listed
        )


def _names_in(place: Path) -> set[str] | None:
    """The names in a directory, none of one that is not there, none
    known of one that is no plain directory or cannot be listed: nothing
    in it is then known to be gone."""
    try:
        if not stat.S_ISDIR(place.lstat().st_mode):
            return None
        with os.scandir(place) as listed:
            return {entry.name for entry in listed}
    except FileNotFoundError:
        return set()
    except OSError:
        return None


def _let_go_of_old_subagents(
    top: Path, kept: Path, there: Places, oldest: float, depth: int = 0
) -> None:
    """Let go of the old copies of the subagents of a session that are in
    a directory of them (kept), and in those below it, see copy_path of
    copies.py, down to MOST_SUBAGENT_DEPTH: those whose transcripts are in
    none of the places they could be (there), see _let_go_of_old."""
    _let_go_of_old(top, kept, there, oldest)
    if depth >= MOST_SUBAGENT_DEPTH:
        return
    try:
        with os.scandir(kept) as listed:
            below = [entry.name for entry in listed if directory_entry(entry)]
    except OSError:
        return
    for name in below:
        if not name.endswith(SUBAGENTS_SUFFIX):
            continue
        theirs = name.removesuffix(SUBAGENTS_SUFFIX)
        places = there.below(theirs)
        _let_go_of_old_subagents(top, kept / name, places, oldest, depth + 1)
        with contextlib.suppress(OSError):
            (kept / name).rmdir()


def _let_go_of_old(top: Path, kept: Path, there: Places, oldest: float) -> None:
    """Let go of the copies in a directory of them whose transcripts are
    gone from each of the places they could be (there), each with those
    put aside and the notes next to it, where the latest of those was
    last written before oldest. The first time a transcript is found
    gone, a note of it is made next to its copy (see GONE_SUFFIX), and
    it is one of those: its copies are counted from then. Found there
    again, the note goes, a transcript removed later is counted from
    then. A file that is of no copy goes by its own time, and so do the
    copies of one too long to have the note, see _noted_gone."""
    for copy, files in _copies_in(kept).items():
        gone = Path(f"{copy}{GONE_SUFFIX}")
        try:
            if not there.gone(copy.name):
                gone.unlink(missing_ok=True)
                continue
            needs_note = copy.name.endswith(TRANSCRIPT_SUFFIX) and gone not in files
            if needs_note and _noted_gone(gone):
                continue
            if max(file.stat().st_mtime for file in files) >= oldest:
                continue
            for file in files:
                file.unlink(missing_ok=True)
        except OSError:
            continue


def _noted_gone(gone: Path) -> bool:
    """Note that a transcript was first found gone now, next to its copy
    (gone is where), never in the place of a note another launcher made:
    whether there is one now. Not of a copy whose name is too long for
    the note's, which no launcher copies now (see MOST_NAME of copies.py)
    and an earlier one may have: its copies go by their own latest time,
    nothing would let go of them otherwise. Raises OSError when it cannot
    be written for another reason, a session can fill the disk for a
    moment, and a later launch notes it."""
    try:
        write_whole(str(gone), repr(time.time()), replace=False)
    except OSError as problem:
        if problem.errno == errno.ENAMETOOLONG:
            return False
        raise
    return True


def _copies_in(kept: Path) -> dict[Path, list[Path]]:
    """The files of a directory of copies, by the copy each goes with,
    see OF_A_COPY: a file that is of none by itself."""
    found: dict[Path, list[Path]] = {}
    try:
        with os.scandir(kept) as listed:
            names = [entry.name for entry in listed if plain_entry(entry)]
    except OSError:
        return {}
    for name in names:
        of = OF_A_COPY.fullmatch(name)
        found.setdefault(kept / (of["copy"] if of else name), []).append(kept / name)
    return found
