"""Letting go of the copies of the transcripts that are no longer there,
so many days after a launch first found them gone, see
let_go_of_old_copies."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

from ...files import (
    write_whole,
)
from ...projects import (
    MOST_SUBAGENT_DEPTH,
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
    Settings.transcript_days). The copies of one
    transcript go together, and none while it is there: one put aside is
    never written again, and it is what says the transcript was
    rewritten as long as that can be traced. Nor those of the subagents
    of a session while its transcript is there, its trace shows what
    they did from them (see removed_subagents of copies.py). Those of a
    transcript that was removed are what says it was, see
    removed_transcripts there, and what it did: not counted from when
    they were last added to, a session can remove the transcript of one
    that ran long ago. A transcript is there in the directory of a
    worktree of its project too (see copy_path there), and one that
    cannot be opened is not gone: a session can close it to the
    launcher."""
    oldest = time.time() - days * 86400
    projects = projects_dir(host)
    try:
        with os.scandir(projects) as listed:
            names = [entry.name for entry in listed]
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
        _let_go_of_old(projects, kept, there, oldest)
        for theirs in kept.glob(f"*{SUBAGENTS_SUFFIX}"):
            session = theirs.name.removesuffix(SUBAGENTS_SUFFIX)
            if all(
                transcript_gone(projects, place / f"{session}{TRANSCRIPT_SUFFIX}")
                for place in there
            ):
                places = [place / session / SUBAGENTS_DIR for place in there]
                _let_go_of_old_subagents(projects, theirs, places, oldest)
            with contextlib.suppress(OSError):
                # Once it is empty
                theirs.rmdir()


def _let_go_of_old_subagents(
    top: Path, kept: Path, there: list[Path], oldest: float, depth: int = 0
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
        places = [place / theirs for place in there]
        _let_go_of_old_subagents(top, kept / name, places, oldest, depth + 1)
        with contextlib.suppress(OSError):
            (kept / name).rmdir()


def _let_go_of_old(top: Path, kept: Path, there: list[Path], oldest: float) -> None:
    """Let go of the copies in a directory of them whose transcripts are
    gone from each of the places they could be (there), each with those
    put aside and the notes next to it, where the latest of those was
    last written before oldest. The first time a transcript is found
    gone, a note of it is made next to its copy (see GONE_SUFFIX), and
    it is one of those: its copies are counted from then. Found there
    again, the note goes, a transcript removed later is counted from
    then. A file that is of no copy goes by its own time."""
    for copy, files in _copies_in(kept).items():
        gone = Path(f"{copy}{GONE_SUFFIX}")
        try:
            if not all(transcript_gone(top, place / copy.name) for place in there):
                gone.unlink(missing_ok=True)
                continue
            if copy.name.endswith(TRANSCRIPT_SUFFIX) and gone not in files:
                # Never in place of one that is there, it says when it
                # was first found gone
                write_whole(str(gone), repr(time.time()), replace=False)
                continue
            if max(file.stat().st_mtime for file in files) >= oldest:
                continue
            for file in files:
                file.unlink(missing_ok=True)
        except OSError:
            continue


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
