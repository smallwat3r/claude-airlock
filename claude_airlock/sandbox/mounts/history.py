"""Keeping what Claude Code remembers of other projects out of a session.

Of the host's ~/.claude a session is given the transcripts (projects),
Claude Code needs the project's own past there, see history_args. That
directory also holds the past of every other project: every prompt,
command output and file that was read. So do three things Claude Code
keeps in ~/.claude for all projects at once: the prompts typed anywhere,
what was pasted, and the copies of edited files that rewinding uses. A
session has no use for those of another project, and one that went wrong
could read them all, so unless CLAUDE_AIRLOCK_SHARED_HISTORY=1 they are
left out:

- In projects, the directory of every other project is covered by an empty
  one. The project's own stay, with those of its worktrees. Covered and not
  left out, so that a directory Claude Code makes while the session runs
  (for a new worktree) is a real one on the host. The cost is that a
  project first used after the session started is not covered in it.
  One of the project's own that Claude Code could not write a transcript
  to ends the launch, shared or not, see _refuse_unwritable_own.
- The prompt history, the paste cache and the file history are kept per
  project by the launcher and mounted into the session's ~/.claude, the
  prompt history starting from the project's own lines of the host's.
  Sandboxed sessions of a project share them, the host's claude does not
  see them: it cannot rewind the files of a session run in here.

With CLAUDE_AIRLOCK_SHARED_HISTORY=1 the three are the host's, mounted from
its ~/.claude, and nothing of projects is covered.

Directories mounted next to the project (--add-dir) do not bring their
history along: a directory holds what is in it now, its history also what
was typed, pasted and read there."""

from __future__ import annotations

import os
import re
import shlex
import stat
from collections import deque
from pathlib import Path

from ...docker import Origin, RunArg, bind, env_arg, refuse_past_most
from ...errors import Fatal
from ...events import flat
from ...files import json_object, last_lines, open_plain, private_dir, write_whole
from ...projects import own_transcript_dirs, project_roots, transcript_dirs, worktree_of
from ...settings import CONTAINER_CLAUDE, Host, Settings, variable
from .hidden import empty_dir
from .withheld import HostMounts, Kind, untold

# Where Claude Code keeps the transcripts, a directory for each project
TRANSCRIPTS = "projects"
# Kept per project, as directories
PER_PROJECT_DIRS = ("file-history", "paste-cache")
# The prompts typed in every project, a line each that names its project.
# Claude Code adds to it in place, so one file can be mounted over it.
PROMPT_HISTORY = "history.jsonl"
# Of it, as much of its end as is read for the lines of a project, no
# longer a line than this, and no more of them than this are kept: what
# Claude Code goes back through is the latest
PROMPTS_READ = 64 << 20
PROMPT_LINE = 4 << 20
MOST_PROMPTS = 10_000
# A name that can be spelled in a mount. Claude Code's own are, another is
# something a session put there, which holds nothing of another project.
_MOUNTABLE = re.compile(r"[A-Za-z0-9_.-]+")
# No more directories of other projects are covered than this, see
# refuse_past_most: a session that can write ~/.claude/projects can make
# any number of them
MOST_COVERED = 2000


def own_names(host: Host) -> set[str]:
    """The names of the project's own transcript directories, but for
    those of its worktrees, see is_own."""
    return {directory.name for directory in own_transcript_dirs(host)}


def is_own(name: str, own: set[str]) -> bool:
    """Whether a directory of projects is the project's, or a worktree's
    of it (see WORKTREE_MARK of projects.py): one Claude Code makes while
    a session runs."""
    return any(name == mine or worktree_of(name, mine) for mine in own)


def _other_projects(host: Host) -> list[str]:
    """The directories of projects that are another project's, by name,
    none when there is no directory of projects yet. Fatal for more of
    them than MOST_COVERED (see refuse_past_most): none could be covered,
    and a session started with them all in reach would see them all. And
    for a directory of projects that cannot be listed: it is a session's
    to write, and to take the right to list away, for the next session to
    start with nothing covered and give it back."""
    projects = Path(host.claude_dir, TRANSCRIPTS)
    own = own_names(host)
    others = []
    try:
        with os.scandir(projects) as entries:
            for entry in entries:
                if _is_other(entry, own):
                    others.append(entry.name)
                    what = f"directories of other projects in {projects}"
                    refuse_past_most(len(others), MOST_COVERED, what)
    except FileNotFoundError:
        return []
    except OSError as problem:
        raise Fatal(
            f"{projects} cannot be listed ({problem.strerror}), a session may"
            " have made it so: what Claude Code keeps there of other projects"
            " could not be kept from this one. Make it yours to list again"
            f" (chmod u+rwx {projects}) for a session to start"
        ) from None
    return sorted(others)


def _refuse_unwritable_own(host: Host) -> None:
    """Fatal for the directory of projects, or one of the project's own
    transcripts or of its worktrees', that is there and is not a
    directory the launcher's user can list, write and go into: a session
    runs as that user and can take those rights away, or put a link or a
    file in its place. Claude Code would keep no transcript of the next
    session, nor the launcher a copy of one, and a trace would have
    nothing to read, without a word: such a directory that cannot be
    looked into would be covered as one that may hold secrets, and one
    that can (the launcher gives that back to one a session closed, see
    Copier of copier.py) would be mounted as it is. One that is not
    there is made by Claude Code, in the directory of projects. That
    directory by where it leads: it is a part of ~/.claude, which can be
    a link of the user's, see HostMounts.claude_part."""
    projects = Path(host.claude_dir, TRANSCRIPTS)
    for directory in (projects, *transcript_dirs(host)):
        try:
            about = os.stat(directory, follow_symlinks=directory == projects)
        except FileNotFoundError:
            continue
        except OSError as problem:
            raise _unwritable(directory, problem.strerror or str(problem)) from None
        if not stat.S_ISDIR(about.st_mode):
            raise Fatal(
                f"{flat(str(directory))} is no directory, where Claude Code keeps"
                " the transcripts of this project, a session may have made it so:"
                " none would be kept of this one. Move it aside for a session to"
                " start"
            )
        if not os.access(directory, os.R_OK | os.W_OK | os.X_OK):
            raise _unwritable(directory, f"mode {stat.filemode(about.st_mode)}")


def _unwritable(directory: Path, why: str) -> Fatal:
    """What is said of a directory Claude Code keeps the project's
    transcripts in that the launcher's user cannot use, see
    _refuse_unwritable_own, with why and the chmod that gives it back."""
    shown = flat(str(directory))
    return Fatal(
        f"{shown} cannot be listed, written and gone into ({why}), a session may"
        " have made it so: Claude Code would keep no transcript of this session"
        " there, and the launcher no copy of one. Make it yours to use again"
        f" (chmod u+rwx {shlex.quote(shown)}) for a session to start"
    )


def _is_other(entry: os.DirEntry[str], own: set[str]) -> bool:
    """Whether an entry of projects is the directory of another project,
    one whose name can be spelled in a mount. Not one that is gone since
    it was listed."""
    try:
        directory = entry.is_dir(follow_symlinks=False)
    except OSError:
        return False
    return (
        directory
        and _MOUNTABLE.fullmatch(entry.name) is not None
        and not is_own(entry.name, own)
    )


def _project_store(host: Host) -> Path:
    """Where the launcher keeps what a project's sessions remember, named
    like the project's cache volume."""
    return Path(private_dir(host.state.history_store))


def _own_prompts(host: Host) -> list[str]:
    """The lines of the shared prompt history that are this project's,
    the latest of them. Shared, the host's history is a session's to
    write, as long as the disk takes: no more of its end is read than
    PROMPTS_READ, no line longer than PROMPT_LINE, and no more of them
    kept than MOST_PROMPTS. Nor read at all when it is no plain file,
    a pipe that would hold the launch."""
    roots = set(project_roots(host))
    kept: deque[str] = deque(maxlen=MOST_PROMPTS)
    file = open_plain(Path(host.claude_dir, PROMPT_HISTORY), links=True)
    if file is None:
        return []
    with file:
        try:
            for line in last_lines(file, PROMPTS_READ, PROMPT_LINE):
                if line is not None and _prompt_project(line) in roots:
                    kept.append(line.decode("utf-8", "replace").rstrip("\r\n") + "\n")
        except OSError:
            pass
    return list(kept)


def _prompt_project(line: bytes) -> str | None:
    """The project a line of the prompt history names, none for a line
    that names none."""
    said = json_object(line)
    project = said.get("project") if said else None
    return project if isinstance(project, str) else None


def prompt_history(host: Host) -> Path:
    """The project's own prompt history, which Claude Code adds a line to
    for each prompt typed in its own UI, mounted over the session's (see
    _prepare_store). Its path alone, nothing made: with the history shared
    there is none, the host's has the prompts of every project."""
    return Path(host.state.history_store, PROMPT_HISTORY)


def _prepare_store(host: Host) -> Path:
    """The project's store with what is mounted from it in place. What
    each is mounted over is made with the session's ~/.claude, see
    home.py."""
    store = _project_store(host)
    for name in PER_PROJECT_DIRS:
        (store / name).mkdir(mode=0o700, exist_ok=True)
    prompts = store / PROMPT_HISTORY
    if not prompts.exists():
        # Whole or not at all: a launcher that starts meanwhile mounts it
        write_whole(str(prompts), "".join(_own_prompts(host)), replace=False)
    return store


def _prepare_shared(host: Host) -> None:
    """The host's ~/.claude with what is mounted from it in place when the
    history is shared: there has to be something to mount. Made where
    nothing is, never through a link that leads nowhere: what such a
    link leads to is withheld's to say, see history_args, and making it
    would make a file wherever it points. So is what a link leads to that
    cannot be told, see untold. Fatal for what is no directory where one
    is to be, nothing could be mounted over it."""
    for name in PER_PROJECT_DIRS:
        path = os.path.join(host.claude_dir, name)
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            if not os.path.isdir(path) and not untold(path):
                raise Fatal(
                    f"{path} is not a directory, where Claude Code keeps its"
                    f" {name}: move it aside for a session to start"
                ) from None
    prompts = os.path.join(host.claude_dir, PROMPT_HISTORY)
    if not os.path.lexists(prompts):
        # Left as it is when another launcher was first
        write_whole(prompts, "", replace=False)


def history_args(settings: Settings, host: Host, from_host: HostMounts) -> list[RunArg]:
    """What a session is given of the history, on top of its ~/.claude:
    the transcripts of the host, with those of other projects covered,
    and the project's own of the rest, or the host's of all when it is
    shared. Those of the host through from_host, where each is asked
    where it leads and what is hidden in it, see HostMounts.claude_part:
    the session writes to them, so one that is kept back ends the launch.
    What is covered of the transcripts is passed over there, nothing can
    be mounted in it, and held to what it is now, see HostMounts.mount:
    a session writes the transcripts. Fatal first for a directory the
    project's transcripts are kept in that Claude Code could not write
    them to, see _refuse_unwritable_own."""
    claude = CONTAINER_CLAUDE
    kept = (*PER_PROJECT_DIRS, PROMPT_HISTORY)
    others = [] if settings.shared_history else _other_projects(host)
    _refuse_unwritable_own(host)
    if settings.shared_history:
        _prepare_shared(host)
        for name in (TRANSCRIPTS, *kept):
            takes = Kind.FILE if name == PROMPT_HISTORY else Kind.DIRECTORY
            from_host.claude_part(name, "z", needed=True, takes=takes)
        # Said in docker/CLAUDE-airlock.md
        return [env_arg(variable("shared_history"), 1)]
    from_host.claude_part(
        TRANSCRIPTS, "z", needed=True, passed_over=others, takes=Kind.DIRECTORY
    )
    args: list[RunArg] = []
    if others:
        empty = empty_dir(host)
        args += [
            bind(empty, f"{claude}/{TRANSCRIPTS}/{name}", Origin.COVERS, "ro,z")
            for name in others
        ]
    store = _prepare_store(host)
    args += [
        bind(str(store / name), f"{claude}/{name}", Origin.LAUNCHER, "z")
        for name in kept
    ]
    return args
