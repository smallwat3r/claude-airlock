"""The ~/.claude of a session: a directory of the launcher's, with the
named parts of the host's ~/.claude mounted into it.

Claude Code keeps more in ~/.claude than a session has a use for: the
sessions that run on the host and how to reach them, its background jobs,
its daemon, its debug logs, and whatever a later version adds. Mounted
whole, all of it is a session's to read and to write, and so is every name
that is not there yet. So a session is given a directory of its own, the
base, which the sandboxed sessions share, and of the host's ~/.claude only
what is named here:

  settings.json, CLAUDE.md, hooks,    read-only, see protect_config_args
    commands, skills, agents, rules
  plugins                             read-write, Claude updates them itself
  projects                            read-write, the transcripts, with
                                      those of other projects covered, see
                                      history.py
  what CLAUDE.md imports              read-only, see mount_imports of
                                      session.py

Each the user's, links too, as long as what it leads to is no session's
doing, see HostMounts.claude_part.

On top of the base go what a project's sessions remember (history.py) and
a tmpfs for what Claude Code keeps for one session (session_state).
The config (.claude.json) is the base's own, see _seed_config. The login
(.credentials.json) is the base's own too, and the launcher keeps it the
same as the host's, see login.py.

Everything else Claude Code writes stays in the base: the host's claude
does not see it, and a session does not see the host's."""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import os
import shlex
import stat
import time
from collections.abc import Callable
from pathlib import Path

from ...docker import Origin, RunArg, Tmpfs, bind, env_arg, standing_in
from ...errors import Fatal
from ...events import flat
from ...files import (
    Unopened,
    given_back,
    json_object,
    opened_in,
    private_dir,
    remove_in,
    write_whole,
)
from ...notice import warn
from ...recording.procwatch.rules import folded
from ...settings import (
    CONFIG_FILES,
    CONFIG_TREES,
    CONTAINER_CLAUDE,
    CONTAINER_STATE,
    Host,
    Settings,
    variable,
)
from ..login import LOGIN
from .folding import folds_case
from .hidden import empty_dir
from .history import PER_PROJECT_DIRS, PROMPT_HISTORY, TRANSCRIPTS
from .withheld import HostMounts, Kind

CONFIG = ".claude.json"
# What the agents remember for every project (their memory of the user's
# scope), in the base, which the sandboxed sessions share as they share
# the config
SHARED_AGENT_MEMORY = "agent-memory"
# What the config seeded from the host's leaves out, see _seed_config: what
# it holds of each project, the paths of each repository of GitHub it was
# run in, and the servers set up for every project
SEED_LEFT_OUT = ("projects", "githubRepoPaths", "mcpServers")
# What Claude Code keeps in ~/.claude for one session and reads back into
# its shell: a snapshot of the shell's setup, and what its hooks export. A
# session is given its own of each, empty, see session_state.
SESSION_STATE = ("shell-snapshots", "session-env")
# Where Claude Code keeps a record of each of its sessions that runs, with
# the token another reaches it by, and the mailboxes of the agents of a
# team, each team by its name ("default" when it has none). Containers
# have the same process numbers, under gVisor the very same: shared, the
# sessions would write over each other's records and read each other's
# tokens, and a session of one project would write to the agents of
# another's. The agents of a team are all in the container of its
# session, nothing in either outlives that, so a session is given its
# own of each, empty, see session_state.
LIVE_SESSIONS = ("sessions", "teams")
# What a session cannot change of ~/.claude: all that the check of
# tamper.py watches there, the two are one list in settings.py
PROTECTED_CONFIG = (*CONFIG_FILES, *CONFIG_TREES)
# The directories of the host's ~/.claude that a session can write: the
# plugins, and the transcripts, which go with the history (history.py)
PLUGINS = "plugins"
WRITABLE_TREES = (PLUGINS, TRANSCRIPTS)
# What a mount or a tmpfs goes over in the base, the directories and the
# files, see _put_right
MOUNTED_TREES = (
    *CONFIG_TREES,
    *WRITABLE_TREES,
    *SESSION_STATE,
    *LIVE_SESSIONS,
    *PER_PROJECT_DIRS,
)
MOUNTED_FILES = (*CONFIG_FILES, PROMPT_HISTORY)
# The names of a session's ~/.claude that the launcher has its own way
# with: those, and the files it keeps in the base
MANAGED = frozenset((*MOUNTED_TREES, *MOUNTED_FILES, CONFIG, LOGIN))


def _read_config(path: Path, left_out: tuple[str, ...] = ()) -> str | None:
    """A config of Claude Code as text, without some of what it holds.
    None when there is none to carry over, or not one to read."""
    try:
        config = json_object(path.read_bytes())
    except OSError:
        return None
    if config is None:
        return None
    for name in left_out:
        config.pop(name, None)
    return json.dumps(config, indent=2)


def _seed_config(host: Host) -> None:
    """Claude writes its global config atomically (temp file + rename). The
    default location, a single-file bind mount of ~/.claude.json, can't be
    renamed over, and the container home is read-only, so every config write
    is lost and Claude re-prompts (theme, folder trust) on each launch.
    CLAUDE_CONFIG_DIR points at the session's ~/.claude instead: there the
    config is a regular file in a writable mount, so atomic writes persist.

    Seeded on first use, so onboarding, theme and account carry over. From
    the config the sandboxed sessions had when the host's ~/.claude was
    mounted whole (~/.claude/.claude.json), as it is: it is theirs, with
    the trust given to each project. That file is left where it is, nothing
    reads it any more. Otherwise from the host's global config. Not what
    that holds of each project (its path, its settings and the servers set
    up for it alone), nor where each repository of GitHub was checked out
    (githubRepoPaths), which names every project of the host it was run
    in: a session has no use for those of another project, see
    history.py. Nor the servers set up for every project: each comes
    with what it is started with, a token as often as not, which every
    session could then read, and with a command that the image need not
    have. One wanted in here is added in here (claude mcp add). The config
    the sessions then share still gains an entry for each project that is
    run in here."""
    seeded = os.path.join(host.state.sandbox_claude_dir, CONFIG)
    if os.path.lexists(seeded):
        return
    text = _read_config(Path(host.claude_dir, CONFIG))
    if text is None:
        text = _read_config(Path(host.home, CONFIG), SEED_LEFT_OUT)
    if text is None:
        # Claude starts afresh
        return
    # Whole or not at all, and never over another launcher's: a session
    # that starts meanwhile must not read half a config
    write_whole(seeded, text, replace=False, first_in=host.state.unnamed_dir)


def _make_missing(
    directory: str,
    trees: tuple[str, ...],
    files: tuple[str, ...],
    *,
    asked: bool = False,
    first_in: str | None = None,
) -> None:
    """Make the directories and the files of a directory that are not
    there, empty. A file that holds JSON says nothing as {}. Fatal for
    something else where a directory is to be: a session or the user put
    it there, and nothing could be mounted over it. Where what is mounted
    of the directory is asked of withheld (asked, the host's ~/.claude),
    not for a link: one whose way cannot be told, one that leads nowhere
    (see not_there of docker.py) and one that leads to what is no
    directory are each kept back as they are mounted, which says why,
    and a stand-in is mounted in its place, see HostMounts.claude_part.
    Dotfiles a session was given can have lost what it leads to, or
    have a loop of links or a file in its place.

    Each right in the directory, by one name: for a place further down
    in the base, where a session can put a link above it, see _placed.
    A directory is not made through a link by its name. A file is
    written under another name first, and has its own given to it where
    nothing has that yet (see write_whole of files.py): for the base in
    a directory no session has (first_in)."""
    for name in trees:
        path = os.path.join(directory, name)
        try:
            os.makedirs(path, exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            if asked and os.path.islink(path):
                continue
            raise Fatal(
                f"{path} is not a directory, where Claude Code keeps its {name}:"
                " move it aside for a session to start"
            ) from None
    for name in files:
        path = os.path.join(directory, name)
        if os.path.lexists(path):
            continue
        # Left as it is when another launcher was first
        content = "{}\n" if name.endswith(".json") else ""
        write_whole(path, content, replace=False, first_in=first_in)


# No more directories of what is in the way of a mount are opened up for
# it to be removed than this, see _removed: a session can make any number
# of them
MOST_OPENED_UP = 10_000
# What the name of something that was in the way of a mount ends with
# once it is put aside, after the time it was, see _removed
ASIDE_SUFFIX = ".left"
# How the base, or a directory of the launcher's own, is opened for what
# is in it to be looked at, made and removed by a name in it
_OPENED = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
# How what belongs at a name of the base is told by its mode
_IS = {Kind.DIRECTORY: stat.S_ISDIR, Kind.FILE: stat.S_ISREG}


def _by_path(problem: OSError, path: str) -> OSError:
    """An error of a name in an open directory, by the path of what could
    not be looked at or made: the error has the name alone, which says
    nothing of where it is."""
    return OSError(problem.errno, problem.strerror, path)


def _removed(directory: int, name: str) -> str:
    """Remove what is by a name in an open directory of the base, whatever
    it is by now: the name itself, never what a link there leads to. The
    name what could not be removed of it is left by, in that directory,
    empty when nothing is.

    It is put aside first, under a name no session has (the time, and
    ASIDE_SUFFIX): one call, which nothing a session left there fails,
    however deep, however many or however closed, and the name is free
    for what belongs there. OSError when that cannot be done. What
    follows goes as far as it goes. A directory goes with what a session
    left in it, opened up first, as a session can take the rights to
    empty it away: no more of its directories than MOST_OPENED_UP, nor
    any deeper than that goes, and nothing a link leads to is opened, see
    remove_in of files.py."""
    aside = f"{name}.{time.time_ns()}{ASIDE_SUFFIX}"
    os.rename(name, aside, src_dir_fd=directory, dst_dir_fd=directory)
    try:
        os.unlink(aside, dir_fd=directory)
    except OSError:
        remove_in(aside, directory, MOST_OPENED_UP)
    try:
        os.stat(aside, dir_fd=directory, follow_symlinks=False)
    except OSError:
        return ""
    return aside


def _closed(directory: int) -> bool:
    """Whether an open directory of the base has the user's rights to it
    taken away, as a session that runs meanwhile can: the launcher gives
    them back to each as it goes into it, see _put_right."""
    return os.fstat(directory).st_mode & stat.S_IRWXU != stat.S_IRWXU


def _put_right(directory: int, name: str, takes: Kind, path: str) -> None:
    """Remove what is by a name in an open directory of the base, where a
    mount goes or a directory above one is, and is not what belongs
    there, a directory or a plain file (takes): for it to be made anew.
    The base is every sandboxed session's to write. A link there would
    have the mount land where it leads, settings.json as a link into
    plugins for one: the host's, read-only, would go under the plugins
    mounted after it, and every later session of every project would
    read what a session wrote in its place. Anything else would leave
    docker nothing to mount over. Said when it is done, by where it is
    (path), by the launcher that does it: what another one removed first
    is left to it. So is what could not be removed of it, by where it
    was put aside: it is the user's to remove, and in no launch's way,
    see _removed.

    A session owns what it makes there as the user does, and can take
    the rights to it away. So a directory that stays is the user's to go
    into and to write again first (see given_back of files.py), for what
    is in it to be looked at and made.

    All of it by the name in the open directory, never by a path: a
    session that runs meanwhile can put a link where a directory above
    was, between a look and what follows it, and what is then done by a
    path is done where the link leads, to a file of the host's. By a
    name, the worst it acts on there is another thing of the base's own
    than was looked at, see _removed. Fatal for what cannot be put
    aside, OSError where that is for the open directory, closed since
    (see _closed), which is not what is there to remove."""
    try:
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return
    if _IS[takes](mode):
        if stat.S_ISDIR(mode) and mode & stat.S_IRWXU != stat.S_IRWXU:
            given_back(name, directory, stat.S_IRWXU)
        return
    try:
        left = _removed(directory, name)
    except FileNotFoundError:
        return
    except OSError as problem:
        if _closed(directory):
            raise
        raise Fatal(
            f"{path} is not {takes.value}, where one is to be, and cannot be"
            f" removed ({problem.strerror}): remove it for a session to start"
        ) from None
    what = "a link" if stat.S_ISLNK(mode) else "of another kind"
    warn(
        f"{path} was {what}, where {takes.value} is to be, a session may have"
        " left it: it is made anew, empty"
    )
    if left:
        aside = os.path.join(os.path.dirname(path), left)
        warn(f"what a session left in {aside} cannot be removed, it is yours to")


def _put_own_right(base: str) -> None:
    """Have what each mount goes over in the base be what belongs there,
    or nothing, see _put_right. OSError by the path for what cannot be
    looked at."""
    kinds = ((Kind.DIRECTORY, MOUNTED_TREES), (Kind.FILE, MOUNTED_FILES))
    directory = os.open(base, _OPENED)
    path = base
    try:
        for takes, names in kinds:
            for name in names:
                path = os.path.join(base, name)
                _put_right(directory, name, takes, path)
    except OSError as problem:
        raise _by_path(problem, path) from None
    finally:
        os.close(directory)


def prepare_home(host: Host) -> None:
    """Make the base, and what the mounts expect to find.

    In the base, what each mount goes over, in the place of anything
    else (see _put_right): docker would make a missing one as root, and a
    directory where a file was meant.

    In the host's ~/.claude, what is mounted from it. All of it, so that
    there is something to mount for each: what had no mount would be the
    session's to create in the base, and the sandboxed sessions after it
    would follow what it put there. Empty, they say nothing. A link there
    is the user's, and left as it is.

    Fatal for either when it cannot be done, see _unprepared. The base is
    every sandboxed session's to change the mode of, as its owner, and
    one it cannot read, write and enter is no ~/.claude for a session
    either."""
    base = host.state.sandbox_claude_dir
    try:
        private_dir(base)
        if not os.access(base, os.R_OK | os.W_OK | os.X_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), base)
        _put_own_right(base)
        unnamed = host.state.unnamed_dir
        _make_missing(base, MOUNTED_TREES, MOUNTED_FILES, first_in=unnamed)
        _seed_config(host)
    except OSError as problem:
        raise _unprepared(problem, base, "a session may have made it so: ") from None
    try:
        os.makedirs(host.claude_dir, exist_ok=True)
        trees = (*CONFIG_TREES, *WRITABLE_TREES)
        _make_missing(host.claude_dir, trees, CONFIG_FILES, asked=True)
    except OSError as problem:
        raise _unprepared(problem, host.claude_dir) from None


def _unprepared(problem: OSError, directory: str, cause: str = "") -> Fatal:
    """What is said of a directory that cannot be made ready for a
    session to have mounted, by the path that could not be made or
    looked at and why, with the chmod that gives it back: one the user
    owns, whose mode a session that has it mounted changes as the user
    can."""
    path = problem.filename if isinstance(problem.filename, str) else directory
    it = "it" if path == directory else flat(directory)
    return Fatal(
        f"cannot prepare {flat(path)} for a session ({problem.strerror}), {cause}"
        f"make {it} yours to use again (chmod u+rwx {shlex.quote(flat(directory))})"
        " for a session to start"
    )


def spelling(host: Host) -> Callable[[str], str]:
    """How a name in the base is told from another: as it is written, or,
    where the base folds case (see folds_case of folding.py), as every
    spelling of it folds (see folded). There Projects is projects, and
    what is made, removed or mounted over by the one name is by the
    other. Where case tells them apart they are two, each with a place
    of its own. Asked of the prompt history in the base, which every
    launch makes (see prepare_home) and every session has a mount over.
    So no session can remove it, which would leave the answer to the
    names a session made there, two of one file among them, nor give the
    file itself a second name in another case: a session has what is
    mounted over it, never the base's own."""
    place = os.path.join(host.state.sandbox_claude_dir, PROMPT_HISTORY)
    return folded if folds_case(place) else str


@functools.cache
def _managed(spelt: Callable[[str], str]) -> frozenset[str]:
    """MANAGED as a base tells its names apart, see spelling."""
    return frozenset(spelt(name) for name in MANAGED)


def managed(name: str, spelt: Callable[[str], str]) -> bool:
    """Whether a name at the top of a session's ~/.claude is one the
    launcher has its own way with (see MANAGED), as the base tells its
    names apart (spelt, see spelling)."""
    return spelt(name) in _managed(spelt)


# How a file is made by its name in an open directory: not through a
# link, nor over anything that is there
_MADE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
# How often what is in the way of a place is removed and the place made
# before the launch ends on it, see _placed: a session that runs meanwhile
# can put something there again between the two, as often as it likes
PLACE_TRIES = 2


def _keeps_changing(path: str) -> Fatal:
    """What is said of a name in the base that had something else in its
    way again each time it was made anew, PLACE_TRIES times, or whose
    directory was closed once the launcher had gone into it. A session
    that runs meanwhile does that: there is nothing for the user to put
    right, and no mount that is refused."""
    return Fatal(
        f"cannot prepare {flat(path)} for a session: what is there keeps"
        " changing, a session that runs meanwhile may have made it so. Launch"
        " again"
    )


def _directory_in(directory: int, name: str, path: str, anew: bool) -> int | None:
    """A directory by a name in an open one of the base, made where
    nothing is, and opened to be gone into, never through a link (see
    opened_in of files.py): a descriptor for the caller to close. None
    where something else has the name. With anew, that is removed first,
    and said, see _put_right: PLACE_TRIES times, then the launch ends,
    see _keeps_changing."""
    for _ in range(PLACE_TRIES if anew else 1):
        if anew:
            _put_right(directory, name, Kind.DIRECTORY, path)
        # Gone is the open directory itself, removed meanwhile
        with contextlib.suppress(FileExistsError, FileNotFoundError):
            os.mkdir(name, 0o700, dir_fd=directory)
        opened = opened_in(name, directory)
        if not isinstance(opened, Unopened):
            return opened
    if anew:
        raise _keeps_changing(path)
    return None


def _file_in(directory: int, name: str, path: str, anew: bool) -> bool:
    """Whether a plain file is by a name in an open directory of the base,
    made empty where nothing is, for the user alone. Not where something
    else has the name. With anew, that is removed first, and said, see
    _put_right: PLACE_TRIES times, then the launch ends, see
    _keeps_changing."""
    for _ in range(PLACE_TRIES if anew else 1):
        if anew:
            _put_right(directory, name, Kind.FILE, path)
        with contextlib.suppress(FileExistsError, FileNotFoundError):
            os.close(os.open(name, _MADE, 0o600, dir_fd=directory))
        with contextlib.suppress(FileNotFoundError):
            found = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if stat.S_ISREG(found.st_mode):
                return True
    if anew:
        raise _keeps_changing(path)
    return False


def _placed(host: Host, inner: str, *, anew: bool) -> bool:
    """Make the place in the base for one file that is mounted alone over
    it, named from ~/.claude (inner). Whether it is there, a plain file
    to mount over. The one way a place is made: by descriptor from the
    base down. Each directory above it is opened by its name in the one
    before, no link followed, and what is looked at, made or removed is
    by a single name in the directory that was opened, see _directory_in
    and _file_in. The base is every sandboxed session's to write, one
    that runs meanwhile too: a link it puts where a directory was, at
    any moment, has nothing of the host looked at, made, removed or given
    another mode, as a path of several names would.

    What is in the way, anything a session put there that is no plain
    directory or file, is removed and said with anew, and has the place
    given up without. OSError with the path for what could not be
    done, but for a directory below the base that was closed meanwhile,
    which with anew ends the launch as a place that keeps changing does:
    the next one opens it up again. ValueError for what is no path of
    names in the base, an empty name, . or .. among them: what is made
    and removed by such a one is the base itself, or out of it."""
    base = host.state.sandbox_claude_dir
    names = inner.split(os.sep)
    if not all(names) or not {os.curdir, os.pardir}.isdisjoint(names):
        raise ValueError(f"no path of names in the base: {inner!r}")
    *above, name = names
    path = base
    current = os.open(base, _OPENED)
    try:
        for each in above:
            path = os.path.join(path, each)
            below = _directory_in(current, each, path, anew)
            if below is None:
                return False
            os.close(current)
            current = below
        path = os.path.join(path, name)
        return _file_in(current, name, path, anew)
    except OSError as problem:
        if anew and os.path.dirname(path) != base and _closed(current):
            raise _keeps_changing(path) from None
        raise _by_path(problem, path) from None
    finally:
        os.close(current)


def place_in_base(host: Host, inner: str) -> bool:
    """Make the place in the base for one file of the host's ~/.claude
    that is mounted alone over it, named from ~/.claude. Whether it is
    there to mount over.

    docker would make it as root otherwise. Not when the launcher has
    its own way with the name it is under (settings.json, hooks, plugins,
    the history of a project, see managed): what is mounted there is
    there already, and nothing else goes over the rest. Nor through
    anything a session put in the base that is no plain directory or
    file: a mount over a link would land where the link says. Nor where
    it cannot be made, or for what is no path of names in the base, see
    _placed."""
    if managed(inner.partition(os.sep)[0], spelling(host)):
        return False
    try:
        return _placed(host, inner, anew=False)
    except (OSError, ValueError):
        return False


# No path from ~/.claude that is longer than this is given a place in the
# base, see base_takes. Within it, each name on the way is one a file
# system takes, and the directories above it are few. What names it can
# be a session's to write, megabytes of it.
LONGEST_PLACED = 200
# What is said of a path the base has no place for, see base_takes
NO_PLACE = (
    f"a name longer than {LONGEST_PLACED} bytes, which is given no place in a"
    " session's ~/.claude"
)


def base_takes(inner: str) -> bool:
    """Whether a path from ~/.claude can be given a place in the base to
    be mounted over, see place_anew_in_base: one no longer than
    LONGEST_PLACED. Asked before anything is made of it or looked for by
    it: a longer one would end the launch at the first name of it that
    is longer than a file system takes, and one of short parts have it
    make a directory in the base for each of them."""
    return len(os.fsencode(inner)) <= LONGEST_PLACED


def place_anew_in_base(host: Host, inner: str) -> None:
    """Make the place in the base for one file that has to be mounted
    over it, named from ~/.claude, whatever a session put there: what is
    in its way is made anew and said, see _placed. place_in_base leaves
    such a place alone, and the file unmounted, where sessions would go
    on reading what is there. Not for a name the launcher has its own
    way with (see managed), nor for a path the base has no place for
    (see base_takes) or that has a NUL in it, which no file has. Fatal
    when it cannot be done, see _unprepared. ValueError for what is no
    path of names in the base, see _placed."""
    base = host.state.sandbox_claude_dir
    try:
        _placed(host, inner, anew=True)
    except OSError as problem:
        raise _unprepared(problem, base, "a session may have made it so: ") from None


def home_args(host: Host, from_host: HostMounts) -> list[RunArg]:
    """The base as a session's ~/.claude, and the host's plugins, through
    from_host (see HostMounts.claude_part). They stay the host's and
    writable (claude updates them itself): what a session changes of them
    is not prevented, it is said when the session ends, see tamper.py.
    The transcripts, which a session writes too, go with the history,
    see history_args."""
    from_host.claude_part(PLUGINS, "z", needed=True, takes=Kind.DIRECTORY)
    return [bind(host.state.sandbox_claude_dir, CONTAINER_CLAUDE, Origin.LAUNCHER, "z")]


def session_state() -> list[Tmpfs]:
    """Claude Code runs every command of a session through what it keeps
    for that session in ~/.claude: it sources the snapshot of the shell,
    and what the session's hooks exported. Those of the other sandboxed
    sessions would be there too, and one written to from in here would run
    its additions with that session's next command, in another project's
    sandbox. So a session is given a tmpfs in place of each: its own are
    made there and gone with it, and it neither sees nor reaches those of
    another session. Whatever CLAUDE_AIRLOCK_RW_CONFIG says, that is about
    the config and this is not config. The session's user's alone: a tmpfs
    is root's unless told otherwise.

    The same for the record of the sessions that run and the mailboxes of
    a team's agents, see LIVE_SESSIONS. What Claude Code finds in the one
    is how to reach another session, by a socket in its container that no
    other container has: none it could reach is lost, nor anything
    --resume or a trace goes by, which is in the transcripts.

    The same for what Claude Code keeps outside ~/.claude, in
    ~/.local/state/claude (its locks). The host's is one directory for
    all that runs there, of every project and of whatever else the user
    has write to it: mounted, each session would read and write what
    the others and the host left. Nothing in it is needed from one
    session to the next, the image has the one version of Claude Code
    it was built with."""
    user = (os.getuid(), os.getgid())
    return [
        *(
            Tmpfs(f"{CONTAINER_CLAUDE}/{name}", 64, runs=True, owner=user, mode="700")
            for name in SESSION_STATE
        ),
        *(
            Tmpfs(f"{CONTAINER_CLAUDE}/{name}", 64, owner=user, mode="700")
            for name in LIVE_SESSIONS
        ),
        Tmpfs(CONTAINER_STATE, 64, owner=user, mode="700"),
    ]


# Where the launcher keeps the empty files it mounts in the place of those
# of ~/.claude that are kept back, see stand_in
STAND_INS = "stand-ins"


def stand_in(host: Host, name: str) -> str:
    """What is mounted in the place of a part of the host's ~/.claude
    that withheld keeps back, by its name there: nothing, as prepare_home
    makes of one that is not there. An empty directory of the launcher's
    for a directory, an empty file of its own for a file, {} for one
    that holds JSON, made anew when it is not that."""
    if name not in CONFIG_FILES:
        return empty_dir(host)
    content = "{}\n" if name.endswith(".json") else ""
    path = os.path.join(
        private_dir(os.path.join(host.state.history_dir, STAND_INS)), name
    )
    try:
        kept = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        kept = None
    if kept != content:
        write_whole(path, content)
    return path


def protect_config_args(
    settings: Settings, host: Host, from_host: HostMounts
) -> list[RunArg]:
    """The host's settings.json and hooks hold commands the host's own
    claude runs. Writable, a compromised session could plant a hook there
    and get code execution outside the sandbox, so they are mounted
    read-only. CLAUDE.md, skills, agents, commands and rules get the same
    treatment: they are instructions every later session follows, on the
    host too. The ones that are missing were made empty by prepare_home,
    so that none can be created either, in the base, where the sandboxed
    sessions would follow it. The cost: none of these can be changed from
    inside the sandbox. CLAUDE_AIRLOCK_RW_CONFIG=1 opts out, they are then
    the host's and writable.

    Each through from_host, see HostMounts.claude_part. One that withheld
    keeps back, or that is not of the kind its place takes, a directory
    where CLAUDE.md is to be, has a stand-in in its place, empty and
    read-only, and the launch says why: without one, the session would
    have the base's,
    which every sandboxed session writes and follows. Writable, it ends
    the launch instead, as what a session wrote to a stand-in would be
    lost. What is returned is the stand-ins, and what the session is
    told."""
    args: list[RunArg] = []
    for item in PROTECTED_CONFIG:
        takes = Kind.FILE if item in CONFIG_FILES else Kind.DIRECTORY
        if settings.rw_config:
            from_host.claude_part(item, "z", needed=True, takes=takes)
            continue
        refused = from_host.claude_part(item, "ro,z", takes=takes)
        if refused is None:
            continue
        path = os.path.join(host.claude_dir, item)
        warn(f"{path} is not mounted, the session has an empty one: {refused.said}")
        args.append(standing_in(stand_in(host, item), f"{CONTAINER_CLAUDE}/{item}"))
    if settings.rw_config:
        # Said in docker/CLAUDE-airlock.md
        args.append(env_arg(variable("rw_config"), 1))
    return args


def statusline_of(settings: dict) -> str:
    """The command a settings.json of Claude Code runs as its statusline,
    empty for none."""
    line = settings.get("statusLine")
    if not isinstance(line, dict) or line.get("type") != "command":
        return ""
    command = line.get("command")
    return command if isinstance(command, str) and command.strip() else ""
