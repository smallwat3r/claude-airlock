"""Saying what a session changed of what is watched: two fingerprints
compared (see fingerprint.py), and what differs named to the user, each
kind of it apart and with what to do about it."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ...events import flat
from ...files import keep_latest, private_dir
from ...notice import warn
from ...settings import CHECKOUT_DIR, NAME
from ..mounts.history import is_own
from ..mounts.home import SHARED_AGENT_MEMORY
from .bounded import NOT_ALL_LOOKED_AT, UNWATCHED, entry_within, left_out
from .build_files import is_environment_file, is_launcher_file
from .fingerprint import (
    CONFIG_WATCHED_TREES,
    MOST_PROJECTS,
    PROJECTS,
    WATCHED_TREE_DEPTH,
    project_names,
)
from .shared_config import (
    ENVIRONMENT_NAMED,
    ENVIRONMENT_REST,
    SHARED_STEERING,
    shared_part,
)

# No more lines than this name what one list of a report holds, the rest
# is counted: a session can change and make any number of files, and a
# list thousands of lines long hides the change that matters as well as
# a count does. Each part of a list has as many (see _named), so that
# what a session can make any number of does not push out the rest.
MOST_NAMED = 20
# How many times files are gathered under the directory above theirs, at
# the most, for a part of a list to fit in its lines, see _gathered
MOST_FOLDS = 4 * MOST_NAMED
# What a list that is not named path by path is written to whole, as many
# of those files kept: no list of a bounded length holds against a session
# that can make any number of directories, for a file to be lost among
# them. See Whose.listed_in.
LIST_SUFFIX = ".txt"
KEPT_LISTS = 100


@dataclass(frozen=True)
class Whose:
    """The session a report is of: this one, or by its name an earlier
    one that ended without its check (unchecked). With, by their names,
    the other sessions whose start its check goes back to for what both
    watch, see HostCheck.since of tamper.py: those that ran next to it
    (next_to), and those that ended before it without a check that could
    be run (ended_before). What changed since may be of their doing.
    And the file a list of its report is written to whole where it is
    not named path by path (listed_in), none for nowhere, see _whole."""

    unchecked: str = ""
    next_to: tuple[str, ...] = ()
    ended_before: tuple[str, ...] = ()
    listed_in: str = ""

    @property
    def others(self) -> str:
        """What a report says of the other sessions, after the one it is
        of: empty for none."""
        said = [
            f"{'the session' if len(names) == 1 else 'the sessions'}"
            f" {', '.join(names)} {what}"
            for names, what in (
                (self.next_to, "that ran next to it"),
                (self.ended_before, "that ended before it without its check"),
            )
            if names
        ]
        return f", or {' or '.join(said)}," if said else ""

    def __str__(self) -> str:
        own = f"the session {self.unchecked}" if self.unchecked else "this session"
        return own + self.others


# Of a report, this session alone
THIS_SESSION = Whose()


def not_all_looked_at(*fingerprints: dict[str, str]) -> str:
    """Why the look that took one of the fingerprints did not get to all
    it watches, cut by the deadline of the check (see NOT_ALL_LOOKED_AT
    of bounded.py), empty when each of them did."""
    return next(
        (each[NOT_ALL_LOOKED_AT] for each in fingerprints if NOT_ALL_LOOKED_AT in each),
        "",
    )


def differing(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The paths two fingerprints do not agree on, in their order: those
    of a file that changed, came or went. Of two one of which was not all
    looked at, see not_all_looked_at, only the paths both have: what one
    look did not get to and the other did is neither a change nor none,
    and the check is said to be not all made, see report_not_all_made."""
    if not_all_looked_at(before, after):
        paths = before.keys() & after.keys()
    else:
        paths = before.keys() | after.keys()
    return sorted(path for path in paths if before.get(path) != after.get(path))


def _first_named(paths: list[str]) -> list[str]:
    """The lines that name the first MOST_NAMED paths of a list of one
    kind, and say how many more there are."""
    more = len(paths) - MOST_NAMED
    lines = [f"  {path}" for path in paths[:MOST_NAMED]]
    return lines + ([f"  and {more} more"] if more > 0 else [])


def _files(count: int, kind: str = "") -> str:
    """How many files of a kind ("new ") there are, one or more."""
    return f"{count} {kind}file" if count == 1 else f"{count} {kind}files"


def _not_a_file(path: str, before: dict[str, str], after: dict[str, str]) -> bool:
    """Whether what two fingerprints differ on is no file but what a look
    left out or could not look into (see UNWATCHED), or why it was cut
    (see NOT_ALL_LOOKED_AT)."""
    return path == NOT_ALL_LOOKED_AT or UNWATCHED in (before.get(path), after.get(path))


class _Entry(NamedTuple):
    """A line of a list of a report: what it is in the order of, the line,
    and how many files it stands for."""

    key: str
    line: str
    files: int = 1


def _parent(directory: str) -> str:
    """The directory above one, as _gathered names them, with a slash."""
    return os.path.dirname(directory.rstrip(os.sep)) + os.sep


def _tree(directories: Iterable[str]) -> list[tuple[str, str]]:
    """Each directory that holds one of some directories, those and the
    ones above them, with the one above it (the root with itself), those
    under a directory before it: their names are longer. Each looked at
    once however many it holds, a chain of directories as deep as a path
    goes takes no longer than as many side by side."""
    above: dict[str, str] = {}
    for directory in directories:
        while directory not in above:
            parent = _parent(directory)
            above[directory] = parent
            directory = parent
    return sorted(above.items(), key=lambda one: len(one[0]), reverse=True)


def _held(directories: Iterable[str], tree: list[tuple[str, str]]) -> dict[str, int]:
    """How many of some directories each directory of a tree (see _tree)
    holds, itself and those under it."""
    held = dict.fromkeys((directory for directory, _ in tree), 0)
    for directory in directories:
        held[directory] = 1
    for directory, parent in tree:
        if parent != directory:
            held[parent] += held[directory]
    return held


def _gathered(paths: list[str], room: int) -> dict[str, list[str]]:
    """The paths of a part of a list by the directory each is said under,
    see _entries: the one it is in, where those fit in room lines. Where
    they do not, those under one directory are gathered under it, and
    again, no more than MOST_FOLDS times: the fewest that leave few
    enough, else the most there are under one, counted by the
    directories under it that hold them, however those are laid out:
    one to a directory as skills are, in pairs, or a chain of each in the
    next. What a session made any number of is then said by where it
    all is, and the one that matters elsewhere is still named by its
    path. Never all of them under one, which would name none: they are
    cut then, see _first_lines, and the whole list kept, see _whole."""
    where: dict[str, list[str]] = {}
    for path in paths:
        where.setdefault(os.path.dirname(path) + os.sep, []).append(path)
    room = max(room, 1)
    # Worked out once: where only ever holds directories of it, the one
    # gathered under among them
    tree = _tree(where)
    for _ in range(MOST_FOLDS):
        if len(where) <= room:
            break
        # Each directory that would gather more than one and not all, by
        # how many, then how deep: of those that gather as many, the
        # deepest says best where they are
        folds = [
            (count, len(directory), directory)
            for directory, count in _held(where, tree).items()
            if 1 < count < len(where)
        ]
        if not folds:
            break
        enough = [fold for fold in folds if len(where) - fold[0] + 1 <= room]
        if enough:
            _, _, under = min(enough, key=lambda fold: (fold[0], -fold[1]))
        else:
            _, _, under = max(folds)
        gathered = [
            path
            for directory in [d for d in where if d.startswith(under)]
            for path in where.pop(directory)
        ]
        where[under] = gathered
    return where


def _entries(
    paths: list[str], always: dict[str, list[str]], kind: str = ""
) -> list[_Entry]:
    """The lines of a part of a list (see _named), in the order of the
    paths: each file by its path, where they all fit in MOST_NAMED lines.
    Where they do not, the directories with the most files are said by
    their path and how many of the kind they hold (see _files), as few of
    them as leaves the rest named file by file within those lines: a
    session can put any number of files in one directory, or one file in
    each of any number, see _gathered, and the one that matters
    elsewhere is still named by its path, where a directory gathers
    some of them and not all. Where none does they are cut, see
    _first_lines, and the one that matters can be past the cut: the
    whole list says it then, see _whole. Those of always by the
    directory each is gathered under."""
    where = _gathered(paths, MOST_NAMED - len(always))
    lines = len(where) + len(always)
    opened: set[str] = set()
    for directory, files in sorted(where.items(), key=lambda one: len(one[1])):
        if len(files) > 1 and lines + len(files) - 1 > MOST_NAMED:
            break
        lines += len(files) - 1
        opened.add(directory)
    entries = [_Entry(path, f"  {path}") for d in opened for path in where[d]]
    entries += [
        _Entry(directory, f"  {directory} ({_files(len(files), kind)})", len(files))
        for directory, files in where.items()
        if directory not in opened
    ]
    # Of any kind, Claude Code installs and updates a plugin whole
    entries += [
        _Entry(directory, f"  {directory} ({len(files)} files)", len(files))
        for directory, files in always.items()
    ]
    return sorted(entries)


def _first_lines(entries: list[_Entry], more: Callable[[int], str]) -> list[str]:
    """The first MOST_NAMED lines of a part of a list, and the files the
    rest stand for, by how many, as more says them."""
    rest = sum(entry.files for entry in entries[MOST_NAMED:])
    lines = [entry.line for entry in entries[:MOST_NAMED]]
    return lines + ([f"  and {more(rest)}"] if rest else [])


def _whole(lines: list[str], paths: list[str], heading: str, of: Whose) -> list[str]:
    """The lines of a list of a report, see _named, and where they do not
    name each of its paths, one that says where the whole list is: it is
    written to the file of the Whose (listed_in), under its heading, as
    are the others of the report so. Said when it could not be."""
    named = set(lines)
    if not of.listed_in or all(f"  {path}" in named for path in paths):
        return lines
    try:
        _write_list(of.listed_in, heading, paths)
    except OSError as problem:
        return [*lines, f"  the whole list could not be kept: {problem.strerror}"]
    return [*lines, f"  all of them are in {of.listed_in}"]


def _write_list(file: str, heading: str, paths: list[str]) -> None:
    """Add a list to the file of the lists of a check, see _whole, made
    for the user alone, the oldest of those let go of past KEPT_LISTS.
    Each path cleaned as a line of a report is: the file is for a
    terminal too. Raises OSError."""
    directory = private_dir(os.path.dirname(file))
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(file, flags, 0o600), "w", encoding="utf-8") as listed:
        listed.write(flat(heading) + "\n")
        listed.writelines(f"  {flat(path)}\n" for path in paths)
        listed.write("\n")
    keep_latest(Path(directory), f"*{LIST_SUFFIX}", KEPT_LISTS)


def _named(
    before: dict[str, str],
    after: dict[str, str],
    paths: list[str],
    gathered: Callable[[str], str] | None = None,
) -> list[str]:
    """The lines that name the paths two fingerprints differ on, so that
    what a session can make any number of does not hide what it changed:
    first the files that were there as it started, changed or removed,
    then what a look left out or could not look into, then the new files.
    Each part in no more than MOST_NAMED lines, the rest counted (see
    _first_lines): new files are the session's to make as many of as it
    likes, and so is what is left out (a tree past its count, a directory
    closed), and neither pushes the files that were there out of sight. A
    file is named by its path, or by its directory with how many where
    there are too many, see _entries. Those that gathered gives a
    directory for always by that directory, among those that were there
    when one of them was."""
    marks = {path for path in paths if _not_a_file(path, before, after)}
    always: dict[str, list[str]] = {}
    loose: list[str] = []
    for path in paths:
        if path in marks:
            continue
        directory = gathered(path) if gathered else ""
        if directory:
            always.setdefault(directory, []).append(path)
        else:
            loose.append(path)
    were = {
        directory: files
        for directory, files in always.items()
        if any(path in before for path in files)
    }
    came = {d: files for d, files in always.items() if d not in were}
    return [
        *_first_lines(
            _entries([path for path in loose if path in before], were),
            lambda rest: f"{rest} more changed or removed",
        ),
        *_first_lines(
            [_Entry(path, f"  {path}") for path in paths if path in marks],
            lambda rest: f"{rest} more",
        ),
        *_first_lines(
            _entries([path for path in loose if path not in before], came, "new "),
            lambda rest: _files(rest, "more new "),
        ),
    ]


def report_build_changes(
    before: dict[str, str], after: dict[str, str], of: Whose = THIS_SESSION
) -> bool:
    """Name the files of build_fingerprint that differ, see _named for
    how, of the session of a Whose: the launcher's own, then those of
    dotenv and direnv (see is_environment_file), then the rest. Whether
    any of the launcher's own did."""
    differ = differing(before, after)
    whose = f"{of} started"
    own = [path for path in differ if is_launcher_file(path)]
    if own:
        heading = (
            f"since {whose}, files of {NAME} itself have changed,"
            " which the next session is started and sandboxed by:"
        )
        warn(
            heading,
            *_whole(_named(before, after, own), own, heading, of),
            f"Review them (git diff in {CHECKOUT_DIR}) before you start"
            " another session.",
        )
    rest = [path for path in differ if path not in own]
    environment = [path for path in rest if is_environment_file(path)]
    if environment:
        heading = (
            f"since {whose}, these files that direnv, docker compose or a"
            " dotenv library load on the host into the environment of what"
            " they run have changed or are new, and git often leaves such"
            " files out of git status:"
        )
        warn(
            heading,
            *_whole(_named(before, after, environment), environment, heading, of),
            "Read them, or remove those you did not make, before you enter"
            " the directory with direnv on, or run the project outside the"
            " sandbox.",
        )
    changed = [path for path in rest if path not in environment]
    if not changed:
        return bool(own)
    heading = (
        f"since {whose}, these files that your tools run on the"
        " host (make, a package manager, a test runner, a hook manager, an"
        " editor, a debugger, another agent), or that git and Claude follow"
        " below the top of the project, have changed:"
    )
    warn(
        heading,
        *_whole(_named(before, after, changed), changed, heading, of),
        "Read them before you build, test or commit there outside the sandbox.",
    )
    return bool(own)


def report_left_out(*fingerprints: dict[str, str]) -> None:
    """Say, as a session starts, what is larger already than the check
    of what it changes watches (see left_out): what a session changes
    past that goes unseen. Said at the end too when a session made it
    so, this is for what was so before. And, loudly, a look cut by the
    deadline of the check: what it did not get to now is not compared
    when the session ends, see report_not_all_made."""
    said = not_all_looked_at(*fingerprints)
    if said:
        warn(
            f"the check of what this session changes is NOT ALL MADE, its look"
            f" as the session starts went {said}: what it did not get to is not"
            " compared when the session ends, a change there is not said.",
            "Review what changed yourself (git status) before you build or"
            " commit outside the sandbox.",
        )
    cut = sorted({path for each in fingerprints for path in left_out(each)})
    if not cut:
        return
    warn(
        "the check of what this session changes watches no more than a part"
        " of these, a change to the rest is not said when it ends:",
        *_first_named(cut),
        "Review what changed there yourself (git status) before you build or"
        " commit outside the sandbox.",
    )


def report_not_all_made(started: str, ended: str, of: Whose = THIS_SESSION) -> None:
    """Say that the check of a session did not get to all it watches,
    when the deadline of the check cut its look as the session started
    (started) or once it was over (ended), each why, empty for one that
    was not cut. Never as a change or as none: what a look did not get to
    is not compared (see differing), and the user is told to look
    themselves. Of the session of a Whose."""
    if not (started or ended):
        return
    whose = str(of)
    if not ended:
        at = f"as {whose} started"
    elif started:
        at = f"as {whose} started and once it was over"
    else:
        at = f"once {whose} was over"
    warn(
        f"the check of what {whose} left behind is NOT ALL MADE, its look {at}"
        f" went {started or ended}: what it did not get to is not compared, a"
        " change there is not said, nor is a file removed.",
        "Review what changed yourself (git status) before you use git or claude,"
        " build, test or commit there outside the sandbox.",
    )


def _in_watched_trees(claude_dir: str) -> Callable[[str], str]:
    """Where a changed file of a watched tree of ~/.claude is named, see
    _named: by its directory WATCHED_TREE_DEPTH down, with how many of
    them changed there, a plugin as Claude Code installs and updates it
    whole. Empty for any other file, named by its path."""
    roots = [
        os.path.join(claude_dir, name) + os.sep
        for name in (CONFIG_WATCHED_TREES if claude_dir else ())
    ]

    def gathered(path: str) -> str:
        root = next((root for root in roots if path.startswith(root)), "")
        parts = path[len(root) :].split(os.sep) if root else []
        if len(parts) > WATCHED_TREE_DEPTH:
            return root + os.sep.join(parts[:WATCHED_TREE_DEPTH]) + os.sep
        return ""

    return gathered


def _report_memory(
    before: dict[str, str],
    after: dict[str, str],
    paths: list[str],
    heading: str,
    of: Whose,
) -> None:
    """Name the changed files of a memory, see _named, under the heading
    given, see _report_remembered."""
    if not paths:
        return
    warn(
        heading,
        *_whole(_named(before, after, paths), paths, heading, of),
        "Read them, a later session follows what they say.",
    )


def _report_remembered(
    before: dict[str, str],
    after: dict[str, str],
    remembered: list[str],
    shared_memory: str,
    of: Whose = THIS_SESSION,
) -> None:
    """Name the changed files of what Claude remembers of the project,
    and apart, those of what the agents remember for every project in
    the ~/.claude of the sandboxed sessions (shared_memory). Said apart
    from the rest: a session writes there in the ordinary way of things,
    when it is told something to keep. But what is there is given to
    every later session as the user's own notes, so what a session read
    can have it leave instructions for the next ones. What the sandboxed
    sessions share is written by every one of them, of another project
    too, that ran meanwhile."""
    whose = str(of)
    shared = [
        path
        for path in remembered
        if shared_memory and entry_within(path, shared_memory)
    ]
    _report_memory(
        before,
        after,
        [path for path in remembered if path not in shared],
        f"{whose} changed what Claude remembers of this project,"
        " which every later session here is told:",
        of,
    )
    _report_memory(
        before,
        after,
        shared,
        f"since {whose} started, by its doing or that of another sandboxed"
        " session, what the agents remember for every project has changed,"
        " which every later sandboxed session is told:",
        of,
    )


def _shared_changes(differ: list[str], config: str) -> list[str]:
    """What steers the sandboxed sessions that changed in the config they
    share, by the entries of a fingerprint that differ (see
    shared_config_hashes): the servers, by the config's own, then the
    environment by the names of its variables, the first MOST_NAMED of
    them, then the rest of SHARED_STEERING."""
    parts = {part for path in differ if (part := shared_part(config, path)) is not None}
    said = ["the MCP servers"] if "" in parts else []
    names = sorted(
        part.removeprefix(ENVIRONMENT_NAMED)
        for part in parts
        if part.startswith(ENVIRONMENT_NAMED)
    )
    variables = names[:MOST_NAMED]
    if len(names) > MOST_NAMED:
        variables.append(f"{len(names) - MOST_NAMED} more")
    if ENVIRONMENT_REST in parts:
        variables.append("the rest of it")
    if variables:
        said.append(f"the environment ({', '.join(variables)})")
    return said + [part for part, _ in SHARED_STEERING if part in parts]


def _report_shared_config(
    config: str, changed: list[str], of: Whose = THIS_SESSION
) -> None:
    """Say what changed of what the config the sandboxed sessions share
    has them do, see _shared_changes. Said apart from the rest: nothing
    of it runs on the host, but every later sandboxed session of every
    project starts with it, in its sandbox and with its files. A server
    is a command. The environment can name another, for every shell to
    run first (BASH_ENV), or send all that Claude Code says to another
    address (ANTHROPIC_BASE_URL, a proxy). Remote Control has the
    account the session is logged in with drive it from elsewhere, and
    an API key approved there is taken without a question."""
    warn(
        f"{of} changed what sandboxed sessions start with, of other"
        " projects too, in the config they share:",
        f"  {config}: {', '.join(changed)}",
        "Look at it before the next session: the servers with claude mcp list"
        " in a session, the rest in the file.",
    )


def report_tampering(
    before: dict[str, str],
    after: dict[str, str],
    of: Whose = THIS_SESSION,
    claude_dir: str = "",
    memory: Sequence[str] = (),
    shared_config: str = "",
) -> None:
    """Name the files that differ, see _named for how, those of the
    memory directories apart (see _report_remembered), what the
    agents remember in the ~/.claude of the sandboxed sessions too, next
    to the config they share, and what steers them of that config, the
    sandbox's own (see _report_shared_config). Of the session of a Whose:
    of an earlier one that ended without this check (Whose.unchecked),
    when the report is the late one for it."""
    differ = differing(before, after)
    # By the entries of the fingerprints: a memory directory a session
    # closed is one, named by the directory, see closed_entry
    remembered = [path for path in differ if any(entry_within(path, d) for d in memory)]
    base = os.path.dirname(shared_config)
    shared_memory = os.path.join(base, SHARED_AGENT_MEMORY) if shared_config else ""
    _report_remembered(before, after, remembered, shared_memory, of)
    of_config = [
        path
        for path in differ
        if shared_config and shared_part(shared_config, path) is not None
    ]
    # Not where the fingerprint had no room left for it, see within_bytes
    if of_config and shared_config in before:
        _report_shared_config(
            shared_config, _shared_changes(of_config, shared_config), of
        )
    others = set(differ).difference(remembered, of_config)
    changed = [path for path in differ if path in others]
    if not changed:
        return
    if of.unchecked:
        heading = (
            f"the session {of.unchecked} ended without its check. Since"
            f" it{of.others} started, by its doing or yours, these files that"
            " can run commands on the host, or that Claude follows there, have"
            " changed:"
        )
    else:
        heading = (
            f"{of} changed files that can run commands"
            " on the host, or that Claude follows there:"
        )
    named = _named(before, after, changed, _in_watched_trees(claude_dir))
    warn(
        heading,
        *_whole(named, changed, heading, of),
        "Review them before using git or claude there outside the sandbox.",
    )


def planted_projects(
    before: list[str] | None, own: Sequence[str], claude_dir: str
) -> list[str] | None:
    """The directories of other projects that came to be since a session
    started, by their paths: not those of the project itself, which its
    own sessions make. None when that cannot be told, see project_names.
    A session is kept out of the directories of the other projects that
    are there (see history.py), but can make one for a project that has
    none yet, under the name Claude Code would give it: what it puts
    there as that project's memory is told to its next session as the
    user's own notes, to claude on the host as well."""
    after = project_names(claude_dir)
    if before is None or after is None:
        return None
    mine, known = set(own), set(before)
    return [
        os.path.join(claude_dir, PROJECTS, name)
        for name in after
        if name not in known and not is_own(name, mine)
    ]


def report_projects(planted: list[str] | None, of: Whose = THIS_SESSION) -> None:
    """Name the directories of other projects that came to be while a
    session ran, see planted_projects. Said apart from the rest: nothing
    of it is the project's own, and it is not always the session's
    doing, a project first used meanwhile has one made for it."""
    whose = str(of)
    if planted is None:
        warn(
            f"where Claude Code keeps what it remembers of each project, more"
            f" than {MOST_PROJECTS} directories are, or what is there cannot be"
            f" listed: whether {whose} made one for another project cannot be"
            " told"
        )
    elif planted:
        heading = (
            f"since {whose} started, Claude Code has a directory for"
            " other projects that had none, by its doing or that of a project"
            " first used meanwhile:"
        )
        warn(
            heading,
            *_whole(_first_named(planted), planted, heading, of),
            "A session can make one for a project that has none yet. What is"
            " there is told to the next session of that project, on the host too:"
            " look into them, and remove what is not yours.",
        )
