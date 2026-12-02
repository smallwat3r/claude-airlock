"""Where Claude Code keeps the transcripts of a project: by what a session
may have known the project as, and which files those are.

Asked by what gives a session its history (history.py), what copies its
transcripts (recording/transcripts) and what reads them for --trace
(transcript.py). A session has a transcript of its own and one of each
subagent it started, see subagent_files. A session in a git worktree of
the project has them in a directory of the worktree's, see
transcript_dirs.

The directories are the session's to write. Each is opened by its name
in the one above it, never through a link (see opened_below of
files.py), and one that is there and cannot be listed is said to be
(see Listed): what a session wrote there is not known, it is not that
nothing is there."""

from __future__ import annotations

import os
import re
import stat
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .files import Unopened, opened_below, unopened
from .paths import is_within
from .settings import CONTAINER_HOME, Host

# The directory of ~/.claude that Claude Code keeps the transcripts in, a
# directory for each project
PROJECTS_DIR = "projects"
# The subagents of one session whose transcripts are read
MOST_SUBAGENTS = 1000
# Where Claude Code keeps the transcripts of a session's subagents, in SESSION/
SUBAGENTS_DIR = "subagents"
# How many directories below SESSION/subagents a subagent's transcript is
# looked for in, and how many of them are looked into for one session.
# Claude Code 2.1.326 keeps those of the subagents of a workflow in
# subagents/workflows/RUN, and none deeper than four, a bound of its own.
# What is past either is counted, see subagents_unread: the directories
# are the session's to make, as deep and as many as it likes.
MOST_SUBAGENT_DEPTH = 4
MOST_SUBAGENT_DIRS = 1000
# Claude Code 2.1.326 cuts the name of a directory of transcripts longer
# than this to it, and adds a hash of the path, see transcript_dir_name
MOST_NAME = 200
# The digits of that hash, base 36, and how many it has at most (2**31)
HASH_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
MOST_HASH_DIGITS = 6
# What Claude Code names the transcripts of a worktree after: the project's
# own name, then its path below the project (.claude/worktrees/NAME) dashed.
# EnterWorktree moves a session's transcript and those of its subagents
# there, ExitWorktree back, and a session started in a worktree writes
# there from the start. A name that comes to more than MOST_NAME is cut
# as any other, which leaves the mark whole for a project whose own name
# leaves room for it, and cuts it or the project's own name for a longer
# one, see untold_start.
WORKTREE_MARK = "--claude-worktrees-"
# The directories of the project's worktrees that are listed, in the order
# of their names, a session can make any number
MOST_WORKTREES = 1000
# The directory of what Claude Code remembers of a project, by its transcripts
MEMORY_DIR = "memory"
# What a transcript's name ends with, and that of a subagent starts with
TRANSCRIPT_SUFFIX = ".jsonl"
SUBAGENT_PREFIX = "agent-"


def project_roots(host: Host) -> list[str]:
    """The project directory as a session may have known it: its host
    path, and for a project under the user's home the same place under the
    container's. The image links the host home to the container's and
    Claude Code resolves the link, so a sandboxed session records the
    second, one run on the host the first."""
    roots = [host.project_dir]
    home = host.home.rstrip(os.sep)
    if is_within(host.project_dir, home):
        sandboxed = CONTAINER_HOME + host.project_dir[len(home) :]
        if sandboxed != host.project_dir:
            roots.append(sandboxed)
    return roots


def sandboxed_root(host: Host) -> str:
    """The project directory as a sandboxed session knows it, what the
    paths such a session names are to be compared with."""
    return project_roots(host)[-1]


def projects_dir(host: Host) -> Path:
    """Where Claude Code keeps the transcripts of every project, each in
    a directory of its own, see _transcript_dir."""
    return Path(host.claude_dir, PROJECTS_DIR)


def _transcript_dir(host: Host, root: str) -> Path:
    """Where Claude Code keeps the transcripts of the sessions that knew
    the project as root, see transcript_dir_name."""
    return projects_dir(host) / transcript_dir_name(root)


def transcript_dir_name(path: str) -> str:
    """The name Claude Code gives the directory of the transcripts of the
    sessions that knew the project as path: the path dashed (see _dashed),
    and one longer than MOST_NAME cut to that, with a dash and the hash of
    the whole path after it (see _path_hash). Read out of its binary, as
    it is held in tests: a name it does not write to would have the
    launcher copy nothing of the project, and history.py cover the one it
    writes to as another project's."""
    dashed = _dashed(path)
    if len(dashed) <= MOST_NAME:
        return dashed
    return f"{dashed[:MOST_NAME]}-{_path_hash(path)}"


def _dashed(path: str) -> str:
    """A path with each of its UTF-16 units that is no ASCII letter or
    digit dashed, as the regular expression of Claude Code counts them:
    two dashes for a character past the Basic Multilingual Plane, which
    takes two."""
    return "".join(
        char if char.isascii() and char.isalnum() else "-" * _units(char)
        for char in path
    )


def _units(char: str) -> int:
    """How many UTF-16 units a character takes."""
    return 2 if ord(char) > 0xFFFF else 1


def _path_hash(path: str) -> str:
    """What Claude Code tells the names it cuts apart by: the string hash
    of Java over the UTF-16 units of the whole path (31 times the hash so
    far plus the unit, in 32 bits), as a signed number without its sign,
    in base 36. Four billion values, which a path of a session's choosing
    can be made to reach: it tells no name apart from one a session
    chose."""
    value = 0
    units = path.encode("utf-16-le", "surrogatepass")
    for (unit,) in struct.iter_unpack("<H", units):
        value = (value * 31 + unit) & 0xFFFFFFFF
    value = abs(value - (1 << 32) if value >> 31 else value)
    digits = HASH_DIGITS[value % 36]
    while value >= 36:
        value //= 36
        digits = HASH_DIGITS[value % 36] + digits
    return digits


def untold_start(root: str) -> str | None:
    """Of a project known as root, the start of the name Claude Code gives
    the directory of each of its worktrees when its own name leaves no
    room for WORKTREE_MARK under MOST_NAME: the project's dashed path and
    the mark, cut, then the dash the hash follows. None when it leaves
    room, its worktrees' names then start with the whole mark. The rest
    is a hash of the worktree's path, the start that of any other path
    that begins as the project's: another project in it, or next to it
    under the same long path, has a name of that start too, and a session
    can name a worktree to have the hash of one of them. So a directory
    of that start cannot be told to be the project's, see Listed.untold."""
    dashed = _dashed(root) + WORKTREE_MARK
    if len(dashed) <= MOST_NAME:
        return None
    return dashed[:MOST_NAME] + "-"


def subagent_session(path: Path) -> Path | None:
    """The directory of the session a subagent's transcript is kept in
    (PROJECT/SESSION/subagents/NAME, or deeper, see MOST_SUBAGENT_DEPTH),
    none for the transcript of a session. The nearest subagents above
    it, of a session in a directory of projects: no directory of that
    name below SESSION/subagents is looked into (see _subagents_walked),
    and what is above PROJECT is the user's."""
    parents = path.parents
    for depth in range(min(MOST_SUBAGENT_DEPTH + 1, len(parents) - 3)):
        if (
            parents[depth].name == SUBAGENTS_DIR
            and parents[depth + 3].name == PROJECTS_DIR
        ):
            return parents[depth + 1]
    return None


def projects_dir_of(path: Path) -> Path | None:
    """The directory of projects a transcript listed_transcripts gives is
    in, by where it is below it (PROJECT/SESSION.jsonl, or a subagent's,
    see subagent_session): what it is opened from to be read, never
    through a link from there on, see opened_below of files.py. A session
    can leave a link in the place of a directory of it once it is listed,
    which would have another transcript of that name read for it, of
    another project or none at all (~/.claude/history.jsonl). None for a
    file elsewhere."""
    above = (subagent_session(path) or path).parent.parent
    return above if above.name == PROJECTS_DIR else None


def worktree_of(name: str, own: str) -> bool:
    """Whether a directory of projects is that of a worktree of a project
    whose own directory has the name own, see WORKTREE_MARK."""
    return name.startswith(own + WORKTREE_MARK)


def own_dir_name(host: Host, name: str) -> str:
    """The name of the project's own directory of transcripts that a
    directory of that name is, or is that of a worktree of: what a
    transcript is kept by as it moves between the two (see copy_path of
    copies.py). The name itself for that of another project, and for
    one that is no worktree's, by its name alone: it is asked of every
    transcript listed."""
    if WORKTREE_MARK not in name:
        return name
    owned = [directory.name for directory in own_transcript_dirs(host)]
    # The longest first, of one that is the start of the other
    for own in sorted(owned, key=len, reverse=True):
        if name == own or worktree_of(name, own):
            return own
    return name


def project_root(path: Path, host: Host) -> str:
    """The project directory as the session of this transcript knew it,
    what the paths it recorded are to be compared with. A worktree's is
    below the project, Claude Code makes them in .claude/worktrees."""
    place = (subagent_session(path) or path).parent
    for root in project_roots(host):
        own = _transcript_dir(host, root)
        if place == own or (
            place.parent == own.parent and worktree_of(place.name, own.name)
        ):
            return root
    return host.project_dir


def own_transcript_dirs(host: Host) -> list[Path]:
    """Where the transcripts of the project's sessions are, see
    project_roots, but for those of its worktrees."""
    return list(
        dict.fromkeys(_transcript_dir(host, root) for root in project_roots(host))
    )


def transcript_dirs(host: Host) -> list[Path]:
    """Where the project's transcripts are: its own directories, and
    those of its worktrees there are now, see listed_transcripts."""
    listed = Listed()
    return [*own_transcript_dirs(host), *_worktree_dirs(host, listed, False)]


def memory_dirs(host: Host) -> list[str]:
    """Where Claude Code keeps what it remembers of the project from one
    session to the next, next to the transcripts. Not in those of its
    worktrees: Claude Code keeps it by the repository's main checkout,
    its sessions in a worktree remember with the project's."""
    return [str(directory / MEMORY_DIR) for directory in own_transcript_dirs(host)]


@dataclass
class Listed:
    """What a look at the project's transcripts found: the transcripts,
    each where it is, and the directories that are there and could not
    be listed, each with why. A session can close a directory to the
    launcher or put a link in its place and go on writing there: what is
    in it is not known, it is not that nothing is there."""

    transcripts: list[Path] = field(default_factory=list)
    unlisted: dict[Path, Unopened] = field(default_factory=dict)
    # How many directories of the project's worktrees are past
    # MOST_WORKTREES, not listed
    passed_over: int = 0
    # The directories that may be those of the project's worktrees or
    # another project's, which their names do not tell (see untold_start),
    # in the order of their names: not listed, a session can write in one
    # it made, and have another project's taken for one of them
    untold: list[Path] = field(default_factory=list)


@dataclass
class _Entries:
    """The names in a directory: of its plain files, its directories and
    what else is there (a link, a pipe), none through a link."""

    files: list[str] = field(default_factory=list)
    directories: set[str] = field(default_factory=set)
    others: list[str] = field(default_factory=list)


def _entries(top: Path, directory: Path, give_back: bool) -> _Entries | Unopened:
    """What a directory below top holds, as the listing says without a
    look at each: it is listed often while a session runs, see
    copier.py. Or why it could not be listed, see opened_below, gone
    for one that is not there."""
    opened = opened_below(top, directory, give_back=give_back)
    if isinstance(opened, Unopened):
        return opened
    found = _Entries()
    try:
        with os.scandir(opened) as entries:
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        found.files.append(entry.name)
                    elif entry.is_dir(follow_symlinks=False):
                        found.directories.add(entry.name)
                    else:
                        found.others.append(entry.name)
                except OSError:
                    continue
    except OSError as problem:
        return unopened(problem, directory)
    finally:
        os.close(opened)
    return found


def _worktree_dirs(host: Host, listed: Listed, give_back: bool) -> list[Path]:
    """The directories of the project's worktrees, listed now, not through
    a link: no more than MOST_WORKTREES, those past it are counted in
    listed, so are a link in the place of one and a directory of projects
    that cannot be listed. Those that may be the project's worktrees' or
    another project's are named in listed, see untold_start."""
    top = projects_dir(host)
    owned = [directory.name for directory in own_transcript_dirs(host)]
    untold = _untold_names(host, owned)
    entries = _entries(top, top, give_back)
    if isinstance(entries, Unopened):
        if entries is not Unopened.GONE:
            listed.unlisted[top] = entries
        return []
    found = []
    for name in [*entries.directories, *entries.others]:
        if untold is not None and untold.fullmatch(name):
            listed.untold.append(top / name)
        if not any(worktree_of(name, own) for own in owned):
            continue
        if name in entries.directories:
            found.append(top / name)
        else:
            listed.unlisted[top / name] = _not_a_directory(top / name)
    found.sort()
    listed.untold.sort()
    listed.passed_over += max(0, len(found) - MOST_WORKTREES)
    return found[:MOST_WORKTREES]


def _untold_names(host: Host, owned: list[str]) -> re.Pattern[str] | None:
    """What the name of a directory that may be that of a worktree of the
    project or another project's is, see untold_start: of that start and a
    hash, and none of the project's own. None for a project whose own
    names leave room for the mark."""
    starts = [
        start for start in map(untold_start, project_roots(host)) if start is not None
    ]
    if not starts:
        return None
    hashed = f"[{HASH_DIGITS}]{{1,{MOST_HASH_DIGITS}}}"
    either = "|".join(re.escape(start) for start in starts)
    own = "|".join(re.escape(name) for name in owned)
    return re.compile(f"(?!(?:{own})$)(?:{either}){hashed}")


def _not_a_directory(path: Path) -> Unopened:
    """Why what is in the place of a directory is none: a link, or
    something else."""
    try:
        link = path.is_symlink()
    except OSError:
        return Unopened.FAILED
    return Unopened.LINK if link else Unopened.OTHER


def listed_transcripts(
    host: Host, *, subagents: bool = False, give_back: bool = False
) -> Listed:
    """The project's transcripts, those of its sessions in its own
    directories first, then in those of its worktrees, with those of
    their subagents after all of them when asked, and the directories
    that could not be listed, see Listed. With give_back, a directory a
    session closed to the launcher is given back the rights to read it
    first, see opened_below. A session's own directory (that of its
    subagents) is looked into wherever its transcript is: Claude Code
    moves the one after the other."""
    top = projects_dir(host)
    listed = Listed()
    held: list[tuple[Path, set[str]]] = []
    sessions: set[str] = set()
    worktrees = _worktree_dirs(host, listed, give_back)
    for directory in [*own_transcript_dirs(host), *worktrees]:
        entries = _entries(top, directory, give_back)
        if isinstance(entries, Unopened):
            # A project without a session yet has none
            if entries is not Unopened.GONE:
                listed.unlisted[directory] = entries
            continue
        for name in entries.files:
            if name.endswith(TRANSCRIPT_SUFFIX):
                listed.transcripts.append(directory / name)
                sessions.add(name[: -len(TRANSCRIPT_SUFFIX)])
        held.append((directory, entries.directories))
    if subagents:
        # Most sessions started no subagent and have no directory
        for directory, names in held:
            for name in sorted(names & sessions):
                walked = _subagents_walked(
                    directory / f"{name}{TRANSCRIPT_SUFFIX}", give_back
                )
                listed.transcripts += walked.files
                listed.unlisted.update(walked.unlisted)
    return listed


def transcript_files(host: Host) -> list[Path]:
    """The project's transcripts, in no order, none for a project without
    a session, see listed_transcripts."""
    return listed_transcripts(host).transcripts


def session_transcripts(host: Host) -> list[Path]:
    """Every transcript the project's sessions write: their own and
    those of their subagents, see listed_transcripts."""
    return listed_transcripts(host, subagents=True).transcripts


@dataclass(frozen=True)
class Unread:
    """Of the transcripts of the subagents of a session, what is not read,
    see _subagents_walked: how many are past the first MOST_SUBAGENTS,
    how many names of one are something else than a plain file (a link),
    and how many directories of them were not looked into, each of which
    may hold any number. None of them is copied or read."""

    past: int = 0
    not_plain: int = 0
    directories: int = 0

    def __bool__(self) -> bool:
        return bool(self.past or self.not_plain or self.directories)

    def said(self) -> str:
        """What is not read, as a trace, the digest and what follows the
        sessions say it."""
        parts = [
            f"{self.past} transcripts past the first {MOST_SUBAGENTS}"
            if self.past
            else "",
            f"{self.not_plain} named as one that are no plain file"
            if self.not_plain
            else "",
            f"{self.directories} directories of them not looked into"
            if self.directories
            else "",
        ]
        return ", ".join(part for part in parts if part)


# Of a session whose subagents' transcripts are all read
ALL_READ = Unread()


@dataclass
class _Walked:
    """The transcripts of the subagents of a session that are read, what
    is not (see Unread), and the directories that could not be listed."""

    files: list[Path] = field(default_factory=list)
    unread: Unread = ALL_READ
    unlisted: dict[Path, Unopened] = field(default_factory=dict)


def _subagents_walked(transcript: Path, give_back: bool = False) -> _Walked:
    """The transcripts of the subagents of a session, by that of the
    session, from SESSION/subagents down to MOST_SUBAGENT_DEPTH, not
    through a link from the directory of projects on, in the order of
    their paths below it, and no more than MOST_SUBAGENTS. What is not
    read is counted (see Unread): those past that, something else than a
    plain file named as one, and each directory not looked into, one too
    deep, past MOST_SUBAGENT_DIRS, named subagents (see
    subagent_session), or that could not be listed."""
    top = transcript.parent.parent
    start = transcript.with_suffix("") / SUBAGENTS_DIR
    walked = _Walked()
    found: list[Path] = []
    not_plain = directories = 0
    # Gone into by the order of their names, each as it is taken
    pending: list[tuple[Path, int]] = [(start, 0)]
    looked = 0
    while pending:
        directory, depth = pending.pop()
        entries = _entries(top, directory, give_back)
        if isinstance(entries, Unopened):
            # One that is gone was moved or removed since it was listed,
            # as most sessions have no directory of subagents at all
            if entries is not Unopened.GONE:
                walked.unlisted[directory] = entries
                directories += 1
            continue
        looked += 1
        found += [directory / name for name in entries.files if _of_subagent(name)]
        not_plain += sum(_of_subagent(name) for name in entries.others)
        for name in sorted(entries.directories, reverse=True):
            deeper = depth < MOST_SUBAGENT_DEPTH and name != SUBAGENTS_DIR
            if deeper and looked + len(pending) < MOST_SUBAGENT_DIRS:
                pending.append((directory / name, depth + 1))
            else:
                directories += 1
    found.sort(key=lambda path: path.relative_to(start).parts)
    walked.files = found[:MOST_SUBAGENTS]
    past = max(0, len(found) - MOST_SUBAGENTS)
    walked.unread = Unread(past, not_plain, directories)
    return walked


def moved_session(host: Host, transcript: Path, give_back: bool = False) -> Listed:
    """The transcript of a session in a directory of projects that is not
    the project's, where a copier found it moved to (see Copier of
    copier.py), with those of its subagents, as listed_transcripts
    lists them: of that one session, the rest of the directory is
    another's. None of it where it is no plain file."""
    top = projects_dir(host)
    listed = Listed()
    opened = opened_below(top, transcript.parent, give_back=give_back)
    if isinstance(opened, Unopened):
        if opened is not Unopened.GONE:
            listed.unlisted[transcript.parent] = opened
        return listed
    try:
        about = os.stat(transcript.name, dir_fd=opened, follow_symlinks=False)
    except OSError:
        return listed
    finally:
        os.close(opened)
    if not stat.S_ISREG(about.st_mode):
        return listed
    walked = _subagents_walked(transcript, give_back)
    listed.transcripts += [transcript, *walked.files]
    listed.unlisted.update(walked.unlisted)
    return listed


def directory_names(host: Host) -> set[str] | Unopened:
    """The names of the directories in the directory of projects, of
    every project, not through a link: or why it could not be listed,
    nothing for one that is not there."""
    top = projects_dir(host)
    entries = _entries(top, top, False)
    if isinstance(entries, Unopened):
        return set() if entries is Unopened.GONE else entries
    return entries.directories


def same_file(top: Path, path: Path, identity: tuple[int, int]) -> bool:
    """Whether a file below a directory of projects (top) is a plain file
    that is the file of identity (its device and inode, see file_id of
    files.py), each directory on the way opened through no link, see
    opened_below: what a session put in its place is another file."""
    parent = opened_below(top, path.parent)
    if isinstance(parent, Unopened):
        return False
    try:
        about = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    except OSError:
        return False
    finally:
        os.close(parent)
    return stat.S_ISREG(about.st_mode) and (about.st_dev, about.st_ino) == identity


def _of_subagent(name: str) -> bool:
    """Whether a name is that of the transcript of a subagent."""
    return name.startswith(SUBAGENT_PREFIX) and name.endswith(TRANSCRIPT_SUFFIX)


def subagent_id(transcript: Path) -> str:
    """The id Claude Code gives a subagent, by the name of its transcript
    (agent-ID.jsonl): what it names the task of the subagent by when it
    says over the pipe that one started, how far it is and how it
    ended."""
    name = transcript.name.removeprefix(SUBAGENT_PREFIX)
    return name.removesuffix(TRANSCRIPT_SUFFIX)


def subagent_files(transcript: Path) -> list[Path]:
    """The transcripts of the subagents of a session, by that of the
    session: Claude Code keeps one of each next to it, in
    SESSION/subagents, those of a workflow's in directories below it.
    What a subagent ran and wrote is in its own and nowhere in the
    session's. In the order of their paths, no more than MOST_SUBAGENTS
    and from no more directories than MOST_SUBAGENT_DIRS, the directory
    is the session's to fill, see _subagents_walked. The files are
    opened as a transcript is, never through a link."""
    return _subagents_walked(transcript).files


def subagents_unread(transcript: Path) -> Unread:
    """What of the transcripts of the subagents of a session
    subagent_files does not give, by that of the session, see Unread.
    Those are neither copied nor read, and what tells of the session
    says so: which ones they are goes by their paths, the session's to
    choose, and any number of them can be made to sort ahead of the one
    a subagent wrote what it ran in."""
    return _subagents_walked(transcript).unread
