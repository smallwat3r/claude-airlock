"""The session container: its name, its docker run options and the run
itself. What of the host is mounted into it is in the mounts package, how
the launcher ends while it runs in ending.py."""

from __future__ import annotations

import enum
import os
import sys
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Protocol

from ..action import Action
from ..docker import (
    DROP_CAPABILITIES,
    NO_NEW_PRIVILEGES,
    SIDECAR_SEPARATOR,
    Origin,
    RunArg,
    Tmpfs,
    bind,
    cache_volume,
    docker,
    docker_answer,
    docker_ok,
    env_arg,
    standing_in,
)
from ..events import flat
from ..files import (
    expand_home,
    private_dir,
    settings_object,
    try_lock_file,
    write_whole,
)
from ..launcher import Launcher
from ..notice import warn
from ..paths import docker_safe_name, is_strictly_under, is_within, overlap
from ..recording.net.model_api import user_base_hosts
from ..settings import (
    CONTAINER_CLAUDE,
    CONTAINER_HOME,
    SESSION_KERNEL,
    SESSION_SANDBOX,
    AskedAbout,
    Host,
    Settings,
    memory_megabytes,
    variable,
)
from ..words import shell_words
from .check.bounded import Look, check_budget
from .check.fingerprint import MOST_IMPORTED, NamedImports
from .check.git_config import home_git_configs, included_configs
from .claude_args import is_a_command, is_driven, says_option, says_permissions
from .ending import Ending
from .image import Image
from .mounts.home import (
    NO_PLACE,
    base_takes,
    home_args,
    managed,
    place_anew_in_base,
    place_in_base,
    session_state,
    spelling,
    stand_in,
    statusline_of,
)
from .mounts.remembered import remember
from .mounts.withheld import HostMounts, Kind, more_names
from .net.networks import RESERVED_NAMES
from .runtime import DOCKERS_OWN, Runtime

# Of the name of a session, as much as is kept: a file takes no more than
# 255 bytes for a name, and the launcher names files after a session with
# more put after (its sidecars, its records)
SESSION_NAME_WIDTH = 128
# What the launcher labels the container of a session with, see
# session_label
SESSION_LABEL = "claude-airlock.session"


def _claim_name(directory: str, name: str) -> int | None:
    """Claim a name among the launchers, none when another has it: the
    lock held on a file of that name, see lock_file."""
    return try_lock_file(os.path.join(directory, name))


def named_after(host: Host, env: Mapping[str, str]) -> str:
    """What a session is named after: its project, and the instance of
    the Emacs buffer it runs in (*claude:dir:instance*), when it does."""
    name = os.path.basename(host.project_dir)
    buffer_name = env.get(BUFFER_NAME)
    if buffer_name:
        instance = buffer_name.rsplit(":", 1)[-1]
        name += "-" + instance.removesuffix("*")
    return name


@contextmanager
def container_name(host: Host, env: Mapping[str, str]) -> Iterator[str]:
    """claude-{project}[-{instance}], the instance taken from the Emacs
    buffer name (*claude:dir:instance*) so parallel sessions never clash.
    Claimed for as long as the block lasts: a container only takes its
    name when it starts, and two launchers started together would both
    find the same one free."""
    name = "claude-" + named_after(host, env)
    # No longer than files named after it can take, see SESSION_NAME_WIDTH,
    # and without what a sidecar's name has after its session's, see
    # SIDECAR_SEPARATOR
    safe = docker_safe_name(name).replace(SIDECAR_SEPARATOR, "-")
    name = safe[:SESSION_NAME_WIDTH]
    # Buffer names are only unique within one Emacs, so a second Emacs (or a
    # plain shell) on the same project asks for a name that is already
    # taken. Step past it rather than fail, the other session is still live.
    base = name.removesuffix("-")
    directory = private_dir(host.state.names_dir)
    candidate, number = base, 2
    while True:
        # Never the name of a proxy or of the dashboard, see
        # RESERVED_NAMES
        reserved = candidate in RESERVED_NAMES
        claim = None if reserved else _claim_name(directory, candidate)
        if claim is not None:
            if not docker_ok("container", "inspect", candidate):
                break
            os.close(claim)
        candidate = f"{base}-{number}"
        number += 1
    try:
        yield candidate
    finally:
        os.close(claim)


def _telemetry_args(settings: Settings) -> list[str]:
    """Unless CLAUDE_AIRLOCK_TELEMETRY=1, Claude Code is told to keep its
    usage events and crash reports to itself. They go to third parties
    (Datadog for one) outside of any tool call, with what they hold not
    the user's to see. Nothing a session does depends on them. DO_NOT_TRACK
    says the same to the tools a session runs that go by it, on top of
    those the image names (see base.Dockerfile)."""
    if settings.telemetry:
        return []
    return [
        env_arg("DISABLE_TELEMETRY", 1),
        env_arg("DISABLE_ERROR_REPORTING", 1),
        env_arg("DO_NOT_TRACK", 1),
    ]


def _connector_args(settings: Settings) -> list[str]:
    """Unless CLAUDE_AIRLOCK_CONNECTORS=1, Claude Code is told not to load
    the connectors of the claude.ai account (Gmail, Google Drive and the
    like). They are a way out of the sandbox with the user's own access,
    which no other setting closes, and each brings its tools and its
    instructions into every request of a session that has no use for
    them."""
    if settings.connectors:
        return []
    return [env_arg("ENABLE_CLAUDEAI_MCP_SERVERS", "false")]


def permission_args(settings: Settings, claude_args: list[str]) -> list[str]:
    """Unless CLAUDE_AIRLOCK_ASK=1, claude is told not to ask before it
    uses a tool: the container is what keeps a session from the host, and
    a question for every command is no safeguard on top of it that anyone
    reads for long. Not when its arguments say how to go about permissions
    themselves, and not for a command of claude's that is no session. What
    this leaves open is said in the README (Known limits): the project and
    the network, which a session can reach without being asked."""
    if settings.ask is AskedAbout.TOOLS:
        return []
    if is_a_command(claude_args) or says_permissions(claude_args):
        return []
    return ["--dangerously-skip-permissions"]


def model_args(settings: Settings, claude_args: list[str]) -> list[str]:
    """The model and the effort claude starts with, those of
    CLAUDE_AIRLOCK_MODEL and CLAUDE_AIRLOCK_EFFORT. Each is left out when
    its setting is empty, or when claude's arguments give their own. Not
    for a command of claude's that is no session. Given as arguments
    because claude --print, as line mode runs it, takes no effortLevel
    from settings.json. With = so that a value is never read as an
    option of its own."""
    if is_a_command(claude_args):
        return []
    chosen = (("--model", settings.model), ("--effort", settings.effort))
    return [
        f"{option}={value}"
        for option, value in chosen
        if value and not says_option(claude_args, option)
    ]


# The number of the one user the image has besides root, sandbox, which
# its base image gave it
IMAGE_UID = 1000
# What a session whose user has another number is given as /etc/passwd:
# root, the user of the session under the image's name and with its home,
# and nobody
KNOWN_USERS = (
    "root:x:0:0:root:/root:/bin/bash\n"
    "sandbox:x:{uid}:{gid}::{home}:/bin/bash\n"
    "nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n"
)


def _users_file(host: Host, uid: int, gid: int) -> str:
    """The passwd of a session whose user is not the image's, see
    user_args: a file of the launcher's, made when it is not there or
    says something else."""
    host.state.made()
    path = host.state.users_file
    content = KNOWN_USERS.format(uid=uid, gid=gid, home=CONTAINER_HOME)
    try:
        kept = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        kept = ""
    if kept != content:
        write_whole(path, content)
    return path


def user_args(host: Host) -> list[RunArg]:
    """Who a session runs as: the user of the launcher, so that what it
    writes in the project is theirs. The image knows one user, by the
    number IMAGE_UID. A session of a user with another number (501 on
    macOS, a second account on Linux) would run as nobody the image has
    heard of, and what asks who it is fails for it: ssh above all ("No
    user exists for uid 501"), and with it git over SSH and the door of
    the SSH agent. So such a session is given a passwd in which that
    number is the image's user. Not root, which the image knows."""
    uid, gid = os.getuid(), os.getgid()
    args: list[RunArg] = [f"--user={uid}:{gid}"]
    if uid not in (0, IMAGE_UID):
        users = _users_file(host, uid, gid)
        args.append(bind(users, "/etc/passwd", Origin.LAUNCHER, "ro,z"))
    return args


def session_label(name: str) -> str:
    """What the container of the session of a name is labelled with: the
    name and the launcher that started it. Another container that took
    the name does not have it: one of the user's, or of a launcher of
    another state directory on the same daemon, whose claims on names
    are its own."""
    launcher = Launcher.current()
    return f"{name} {launcher.pid} {launcher.started}"


def remove_session_container(name: str) -> None:
    """Remove the container of the session of a name, running or not,
    found by its label (see session_label), never by its name: docker run
    may never have made it (a launch refused at the last moment, a name
    taken meanwhile), and the name is then another container's. Nothing
    when there is none, or docker does not say."""
    said = docker_answer(
        "ps",
        "--all",
        "--quiet",
        f"--filter=label={SESSION_LABEL}={session_label(name)}",
    )
    for container in (said or "").split():
        docker_ok("rm", "--force", container)


def base_args(
    settings: Settings,
    host: Host,
    name: str,
    from_host: HostMounts,
    runtime: Runtime = DOCKERS_OWN,
) -> list[RunArg]:
    """What every session gets: identity, the core mounts, the hardening and
    the resource limits, adjusted for its runtime. What is mounted of the
    host's ~/.claude goes through from_host, see home_args."""
    return [
        "--rm",
        "--interactive",
        # Docker keeps nothing of what the session writes: kept, it would
        # be read by docker logs, which the Docker socket allows a session
        # of another project (CLAUDE_AIRLOCK_DOCKER_SOCKET), a chat whole
        "--log-driver=none",
        # Claude runs as PID 1 and does not reap orphaned children, without
        # an init, zombies accumulate and count toward --pids-limit
        "--init",
        f"--name={name}",
        f"--label={SESSION_LABEL}={session_label(name)}",
        *user_args(host),
        f"--workdir={host.project_dir}",
        # Run under the host home path (symlinked to /home/sandbox in the image)
        # so absolute paths in the config of ~/.claude resolve consistently
        env_arg("HOME", host.home),
        env_arg("TERM", "xterm-256color"),
        env_arg("INSIDE_EMACS", ""),
        # Claude's TUI defaults to the alternate screen, which has no
        # scrollback of its own (e.g. inside Emacs eat): everything above the
        # current viewport is gone. Render inline instead so old output stays
        # in the terminal's scrollback.
        env_arg("CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN", 1),
        env_arg("CLAUDE_CONFIG_DIR", CONTAINER_CLAUDE),
        *_telemetry_args(settings),
        *_connector_args(settings),
        # For a statusline of the user's own to show the sandbox and the
        # network mode in the Claude UI
        env_arg(SESSION_SANDBOX, name),
        env_arg(variable("net_filter"), int(settings.net_filter)),
        # The session is told its settings, so that Claude can name the one
        # behind something it could not do (see docker/CLAUDE-airlock.md).
        # The other switches are only set when they are on, by the code
        # that acts on them.
        env_arg(variable("net_log"), int(settings.net_log)),
        env_arg(variable("proc_log"), int(settings.proc_log)),
        env_arg(variable("cache"), int(settings.cache)),
        env_arg(variable("memory"), settings.memory),
        env_arg(variable("pids"), settings.pids),
        *([env_arg(variable("cpus"), settings.cpus)] if settings.cpus else []),
        # And of a kernel of its own, under which it is ended as a whole
        # at a limit and has to keep well below it, see runtime.py
        *([env_arg(SESSION_KERNEL, runtime.KIND)] if runtime.KIND else []),
        # No gpg binary (or key) in the image, so a host gitconfig with
        # commit.gpgsign=true would make every commit fail. Sign the
        # sandbox's commits at review time, before pushing.
        env_arg("GIT_CONFIG_COUNT", 2),
        env_arg("GIT_CONFIG_KEY_0", "commit.gpgsign"),
        env_arg("GIT_CONFIG_VALUE_0", "false"),
        env_arg("GIT_CONFIG_KEY_1", "tag.gpgsign"),
        env_arg("GIT_CONFIG_VALUE_1", "false"),
        bind(host.project_dir, host.project_dir, Origin.GIVEN, "z"),
        *home_args(host, from_host),
        # ~/.local/share/claude is NOT mounted. It holds the versioned claude
        # binary the launcher symlinks to, mounting the host's copy shadows
        # the image's baked-in version, dangling the symlink (exit 127). The
        # image owns the version (auto-updater is off, update = rebuild), so
        # keep it self-contained. Nor is ~/.local/state/claude, which
        # is every project's on the host: a session has one of its own,
        # see session_state of home.py.
        DROP_CAPABILITIES,
        NO_NEW_PRIVILEGES,
        "--read-only",
        # No core of a process that crashed: it holds what the process had
        # in memory, and goes to a file in the project or to the host's own
        # collector, whichever the host's kernel is set for
        "--ulimit=core=0",
        # No more files open in one process than the watcher of the
        # session's processes looks through to find which holds a socket
        # (MOST_DESCRIPTORS of procwatch): far more than Claude Code and the
        # tools of a session hold, a build or a server under load that
        # keeps thousands open included. Soft as well as hard: a tool that
        # keeps many open does not always raise its soft limit itself
        "--ulimit=nofile=65536:65536",
        *_scratch_args(settings, host),
        # Some runtimes use part of this limit themselves, see runtime.py
        f"--pids-limit={runtime.process_limit(settings.pids)}",
        # Same value for swap, otherwise docker allows as much swap again on top
        f"--memory={settings.memory}",
        f"--memory-swap={settings.memory}",
        # Not ended at this limit as at that of memory, held back: what a
        # session runs gets no more of the machine's CPUs than so many
        *([f"--cpus={settings.cpus}"] if settings.cpus else []),
        # A stronger runtime when asked for, such as gVisor, which keeps
        # the container off the host kernel. It must be registered in the
        # daemon. See runtime.py for what differs under it.
        *([f"--runtime={settings.runtime}"] if settings.runtime else []),
    ]


def _remember_more_names(host: Host, paths: Iterable[str]) -> None:
    """Keep as written by a session, from this launch on, each of some
    files that has more than one name now (see more_names of
    withheld.py and remember): those whose words say what a session is
    given, the settings, which name a statusline, and the git configs,
    which name the files they include. Where the other names are cannot
    be told, in what the session that starts is given for all the
    launcher knows: it writes the file in place there, then removes that
    name, and the file has one name again at the next launch, with
    ~/.aws/credentials named in it. Whatever the file names now, nothing
    for one: the session is the one to name it."""
    found = [leads for path in paths if (leads := more_names(path))]
    if found:
        remember(host, written=found)


def _settings_path(host: Host) -> str:
    """The host's ~/.claude/settings.json, which names the statusline."""
    return os.path.join(host.claude_dir, "settings.json")


def _configured_statusline(host: Host) -> list[str]:
    """The files ~/.claude/settings.json may run as its statusline: the
    program of the command, and the first thing that program is given,
    its script when it is an interpreter ("bash ~/.claude/statusline.sh").
    Those that are named by their whole path.

    Of the host's settings alone, never of a project's, where a session
    could name any file of the home directory to have it mounted next
    time. Whether a session could write these is _settings_kept's to
    say."""
    try:
        settings = settings_object(Path(_settings_path(host)))
        words = shell_words(statusline_of(settings))
    except ValueError:
        return []
    given = [word for word in words[1:] if not word.startswith("-")]
    named = [expand_home(word, host.home) for word in words[:1] + given[:1]]
    return [os.path.normpath(path) for path in named if os.path.isabs(path)]


def _settings_kept(host: Host, from_host: HostMounts, said: str) -> str:
    """Why what ~/.claude/settings.json says is not to be taken for the
    user's word, the settings named by what they say (said), empty when
    it may be: a statusline to mount, the model's hosts to note. Not
    where a session can write them, or could at an earlier launch (see
    Written.reaches of withheld.py, from_host.written): settings kept as
    a link into a repository of dotfiles it is given, or as another name
    of a file there, or the settings themselves with
    CLAUDE_AIRLOCK_RW_CONFIG. What they say is then the session's to
    choose: a statusline of ~/.aws/credentials as well as a script, for
    the next launch of any project to mount. Nor where the settings are
    not mounted, see withheld: a session has an empty stand-in in their
    place then, which says nothing, and they can go through a link a
    session could point at settings of its own."""
    path = _settings_path(host)
    written = from_host.written.reaches(path)
    if written:
        return f"{path}, which {said}, may have been written by a session: {written}"
    refused = from_host.refused(path, (host.claude_dir,))
    if refused is not None:
        return f"{path}, which {said}, is not mounted either: {refused.said}"
    return ""


def noted_model_hosts(host: Host, from_host: HostMounts) -> tuple[str, ...]:
    """The hosts of the base URLs the user gave Claude Code in
    ~/.claude/settings.json, for the start of the session to note as
    where the model's API is besides Anthropic's, see ModelPlaces of
    model_api.py. As they are before docker run, and none where a
    session can write the settings, or could, see _settings_kept: what
    it sends to a host it named there would pass for the conversation,
    and is said as sent elsewhere instead, which the user is told."""
    hosts = user_base_hosts(host)
    kept = _settings_kept(host, from_host, "names them") if hosts else ""
    if kept:
        warn(
            "the hosts of the base URLs of Claude Code are not taken for the"
            " model's API, what the session sends them is said as sent"
            f" elsewhere: {kept}"
        )
        return ()
    return tuple(sorted(hosts))


def mount_own_statusline(
    host: Host, mounted: Sequence[str], from_host: HostMounts
) -> None:
    """A statusline of the user's own, for Claude Code's native UI: the
    file ~/.claude/settings.json runs as one is mounted alone, read-only,
    where the settings name it, through from_host. Claude Code runs it in
    the container, which has the settings and without this not the file.

    Only a plain file of the home directory, where a session has nothing
    but what the launcher mounts: a path anywhere else could be a
    program of the image, which the host's must not stand in for. Not
    what is in the project or a directory mounted next to it (mounted),
    which is there already, nor what withheld of withheld.py keeps back:
    one that is, or goes through, a link out of a directory a session
    can write or could, which the session could have pointed anywhere,
    a file whose name says it holds secrets, and one in a directory that
    is never a session's to have, the user's keys, the launcher's
    settings and records. Nor any where a session can write the
    settings, or could, see _settings_kept: it names the file, and would
    be given any of the home it named. Said when one is not mounted.
    What the script needs besides itself has to be in the image, or in a
    directory mounted next to the project
    (CLAUDE_AIRLOCK_EXTRA_DIRS_RO). Settings of more than one name are
    kept as written from here on, see _remember_more_names."""
    _remember_more_names(host, [_settings_path(host)])
    # Claude's own directory is the one where a statusline is kept as a
    # rule, and what of it a session has is the launcher's to say
    but = (host.claude_dir,)
    named = [
        path
        for path in _configured_statusline(host)
        if is_strictly_under(path, host.home)
        and os.path.isfile(path)
        and not any(is_strictly_under(path, root) for root in mounted)
    ]
    kept = _settings_kept(host, from_host, "names it") if named else ""
    if kept:
        warn(f"the statusline {named[0]} is not mounted: {kept}")
        return
    for path in named:
        refused = from_host.refused(path, but)
        if refused:
            warn(f"the statusline {path} is not mounted: {refused.said}")
            continue
        inner = os.path.relpath(path, host.home)
        from_claude = os.path.relpath(path, host.claude_dir)
        in_claude = is_strictly_under(path, host.claude_dir)
        if in_claude and not place_in_base(host, from_claude):
            # There already with what the launcher mounts of ~/.claude,
            # or no place for it could be made
            continue
        refused = from_host.mount(path, f"{CONTAINER_HOME}/{inner}", "ro,z", but)
        if refused:
            warn(f"the statusline {path} is not mounted: {refused.said}")
        return


# The user's instructions in ~/.claude, whose imports are mounted, and how
# the name of a file it can have mounted ends, see mount_imports
INSTRUCTIONS = "CLAUDE.md"
IMPORTED_ENDING = ".md"
# Of the paths a launch names on one line, as many as it names, see
# _first_named
FIRST_NAMED = 3


def _first_named(paths: Sequence[str]) -> str:
    """Some paths as a launch names them on one line: the first few
    (FIRST_NAMED) and how many more there are, as a session can have
    written what names them."""
    named = ", ".join(flat(path) for path in paths[:FIRST_NAMED])
    more = len(paths) - FIRST_NAMED
    return f"{named} and {more} more" if more > 0 else named


def _say_not_imported(host: Host, files: Sequence[str]) -> None:
    """Say which files the user's CLAUDE.md imports that a session does
    not have, for what they are or where, see mount_imports: on one line,
    see _first_named. Nothing when there is none."""
    if not files:
        return
    warn(
        f"not mounted, though {os.path.join(host.claude_dir, INSTRUCTIONS)} imports"
        f" {'it' if len(files) == 1 else 'them'}: {_first_named(files)}. Of what it"
        f" imports, a session has the Markdown files right in {host.claude_dir}"
    )


def _say_passed_over(naming: Sequence[str]) -> None:
    """Say which files name an import that is passed over, one the base
    has no place for (see base_takes of home.py), with what follows from
    it and what to do: on one line, see _first_named. By the file that
    names it alone, its own name can be megabytes of what a session
    wrote. Nothing when there is none."""
    if not naming:
        return
    warn(
        f"{_first_named(naming)} {'imports' if len(naming) == 1 else 'import'}"
        f" {NO_PLACE}: a session reads what another left by that name. Take the"
        " line out, a session may have written it"
    )


def _say_cut(instructions: str, cut: str) -> None:
    """Say that not all the user's CLAUDE.md imports was followed, and what
    it imports that this is for (cut), with what follows from it. Nothing
    when there is none."""
    if not cut:
        return
    warn(
        f"{instructions} imports, itself or through the files it names, {cut}:"
        " what is past that is not mounted, and a session reads what another left"
        " by its name. See which file names so much, a session may have written it"
    )


class _Import(enum.Enum):
    """What a path the user's CLAUDE.md names to be read with it is to a
    session, see _import."""

    # Nothing to give it, and nothing to say
    NOTHING = enum.auto()
    # A file of the home a session is not given, said where there is one
    NOT_GIVEN = enum.auto()
    # A name longer than the base has a place for: passed over, and said
    PASSED_OVER = enum.auto()
    # A Markdown file right in ~/.claude: the host's own is mounted, or
    # an empty stand-in where that is not there or is kept back
    MOUNTED = enum.auto()
    # A Markdown file in a directory of ~/.claude: not given either, with
    # an empty stand-in in its place
    STAND_IN = enum.auto()


def _import(
    host: Host, mounted: Sequence[str], spelt: Callable[[str], str], path: str
) -> tuple[_Import, str]:
    """What a path the user's CLAUDE.md names to be read with it is to a
    session (see _Import), with its path from ~/.claude for one that is
    given a place there. Told by its name alone, a session can have
    written it: nothing is looked at by it, nor made. Nothing for one in
    the project or a directory mounted next to it (mounted), which is
    there already, for one under a name the launcher has its own way
    with (see managed of home.py, spelt as the base tells names apart),
    for one out of the home directory, where a session has the image's,
    and for a name with a NUL in it, which no file has: none is mounted,
    and none can have been left in its place."""
    if any(is_within(path, root) for root in mounted):
        return _Import.NOTHING, ""
    in_claude = is_strictly_under(path, host.claude_dir)
    inner = os.path.relpath(path, host.claude_dir)
    if in_claude and managed(inner.partition(os.sep)[0], spelt):
        return _Import.NOTHING, ""
    if not (in_claude and inner.endswith(IMPORTED_ENDING)):
        of_home = is_strictly_under(path, host.home)
        return (_Import.NOT_GIVEN if of_home else _Import.NOTHING), ""
    if "\0" in inner:
        return _Import.NOTHING, ""
    if not base_takes(inner):
        return _Import.PASSED_OVER, ""
    return (_Import.STAND_IN if os.sep in inner else _Import.MOUNTED), inner


def _import_mounted(from_host: HostMounts, path: str, inner: str) -> bool:
    """Whether the host's own is mounted over the place of an import, a
    Markdown file right in ~/.claude (inner, its name there), through
    from_host. Not one that is not there, nor one withheld keeps back,
    which is said: the session has an empty stand-in in the place of
    either, see mount_imports."""
    if not os.path.lexists(path):
        return False
    refused = from_host.claude_part(inner, "ro,z", takes=Kind.FILE)
    if refused is not None:
        warn(
            f"{flat(path)} is not mounted, the session has an empty one: {refused.said}"
        )
    return refused is None


def mount_imports(
    host: Host, mounted: Sequence[str], from_host: HostMounts
) -> list[RunArg]:
    """What the user's ~/.claude/CLAUDE.md imports of ~/.claude, by a line
    such as @~/.claude/private.md, and what those files import: each
    mounted alone, read-only, through from_host. With
    CLAUDE_AIRLOCK_RW_CONFIG too, that is about the parts of ~/.claude
    Claude Code has a name for.

    Only Markdown files right in ~/.claude, whoever wrote what names them.
    A session can have: CLAUDE.md is kept as a link into a repository of
    dotfiles as often as not, which one was given. Refused for that, as a
    statusline is (see _settings_kept), the user would be without their
    instructions for good once a session had their dotfiles. What Claude
    Code keeps for itself is no such file, the transcripts, the prompts
    and the plans of every project, and its config with the tokens of its
    servers: all a session gains by naming one is another file of the
    user's instructions. The others it imports are said, see
    _say_not_imported, but for those a session has already (mounted) or
    has the image's of, see _import.

    One that is not there, or is not mounted, has an empty stand-in in its
    place, as a part of ~/.claude has, see protect_config_args: the base
    is every sandboxed session's to write, and what one left there by that
    name the later ones would follow as the user's word. So has any other
    Markdown file it names in ~/.claude, in a directory there too. What is
    returned is the stand-ins. None of it where CLAUDE.md itself is kept
    back: the session has an empty one, which names nothing.

    A session can have written the names too, so what becomes of each is
    told by the name alone, see _import, before anything is made by it or
    docker is given it. One with a colon in it has its stand-in all the
    same (see standing_in of docker.py). One longer than the base has a
    place for is passed over, without a stand-in, and the file that names
    it said, see _say_passed_over. Nor has one a place at, in or above
    where something of the host is mounted in the session already, the
    statusline or another import, by any spelling of its name where the
    base folds case (see spelling of home.py): made anew there, it would
    take the place of what is mounted. The files right in ~/.claude are
    given their places first, whatever the order they are named in, for
    no name under one of them to take its place. No more than MOST_IMPORTED
    are given one, those named by what no session can write ahead of the
    others (see NamedImports), and that there are more is said, see
    _say_cut."""
    instructions = os.path.join(host.claude_dir, INSTRUCTIONS)
    if from_host.refused(instructions, (host.claude_dir,)) is not None:
        return []
    spelt = spelling(host)
    given: list[tuple[_Import, str, str]] = []
    not_imported: list[str] = []
    passed_over: dict[str, None] = {}
    cut = ""
    look = Look(check_budget())
    # Without what only an example of an import can be, `@~/.claude/x.md`: a
    # session would be given the file, or said to have an empty one
    imports = NamedImports(
        [instructions], host.home, look, from_host.written.reaches, after_code=False
    )
    for path, is_file, by in imports:
        what, inner = _import(host, mounted, spelt, path)
        if what is _Import.PASSED_OVER:
            passed_over[by] = None
        elif inner and len(given) == MOST_IMPORTED:
            cut = f"more than {MOST_IMPORTED} files of {host.claude_dir}"
            break
        elif inner:
            given.append((what, path, inner))
        if is_file and what in (_Import.NOT_GIVEN, _Import.STAND_IN):
            not_imported.append(path)
    args: list[RunArg] = []
    # Where something of the host is mounted in the session already, the
    # statusline for one, then each import as it is given its place, as
    # the base tells one name from another
    taken = [spelt(at) for _, at in from_host.mounted]
    # The files right in ~/.claude first, each kind in the order named
    given.sort(key=lambda each: each[0] is _Import.STAND_IN)
    for what, path, inner in given:
        target = f"{CONTAINER_CLAUDE}/{inner}"
        place = spelt(target)
        if any(overlap(place, each) for each in taken):
            continue
        taken.append(place)
        place_anew_in_base(host, inner)
        if what is _Import.STAND_IN or not _import_mounted(from_host, path, inner):
            args.append(standing_in(stand_in(host, INSTRUCTIONS), target))
    _say_not_imported(host, not_imported)
    _say_passed_over(list(passed_over))
    spent = "" if look.going() else "more than is looked through"
    _say_cut(instructions, cut or imports.cut or spent)
    return args


# What a session can write to outside its mounts. /tmp is where builds and
# test binaries run. Each is sized, a tmpfs is as large as half of the
# machine's memory otherwise.
SCRATCH = (
    Tmpfs("/tmp", 4096, runs=True),  # noqa: S108
    Tmpfs(f"{CONTAINER_HOME}/.config", 64),
)
CACHE = Tmpfs(f"{CONTAINER_HOME}/.cache", 2048, runs=True)
# What is written there counts towards the session's memory limit, and is
# not given back when a process is ended for want of memory. So together
# they get no more than this much of the limit, each less by as much as it
# takes: a full one then says that it is full, with memory left to run in.
SCRATCH_SHARE = 0.5


def _scratch_args(settings: Settings, host: Host) -> list[RunArg]:
    """What a session writes to that is not mounted from the host: the
    tmpfs of SCRATCH and those of what Claude Code keeps for one session
    (see session_state of home.py), sized for its memory limit (see
    SCRATCH_SHARE), and ~/.cache, which holds the Go module, uv and npm caches. By default
    that is a named volume per project, so sessions do not download
    everything again. Per project on purpose: a shared cache would let a
    compromised session poison the dependencies of every other project.
    Unlike the tmpfs it has no size cap, remove the claude-cache-* volumes
    to reclaim the space."""
    mounts = [*session_state(), *SCRATCH, *([] if settings.cache else [CACHE])]
    limit = memory_megabytes(settings.memory)
    share = 1.0
    # None is set with 0, as docker has it
    if limit:
        wanted = sum(mount.megabytes for mount in mounts)
        share = min(1.0, limit * SCRATCH_SHARE / wanted)
    args: list[RunArg] = [mount.arg(share) for mount in mounts]
    if settings.cache:
        volume = cache_volume(host.project_dir)
        args.append(bind(volume, CACHE.target, Origin.VOLUME))
    return args


# What of the host's environment a session is passed when it is set,
# besides what CLAUDE_AIRLOCK_PASS_ENV names: the name of the Emacs
# buffer it runs in
BUFFER_NAME = "CLAUDE_BUFFER_NAME"
# What has Claude Code keep the files as they were before each prompt in
# its print mode, as it does in its own UI, see session_args
FILE_CHECKPOINTS = "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING"
# What a program that drives claude (see is_driven) tells it of itself
# in its environment, as the Agent SDK does: which program it is, and
# what it reads of what claude writes back. Passed on to such a run
# alone, as the launcher's own environment can hold them for another
# reason: Claude Code gives its commands its CLAUDE_CODE_ENTRYPOINT. Not
# the rest of what the SDK sets, the login, the configuration directory
# and tracing, which stay the session's own, nor what a user sets to
# change how claude works, which no session is passed from the host.
DRIVER_PASSED = (
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_AGENT_SDK_CLIENT_APP",
    FILE_CHECKPOINTS,
    "CLAUDE_CODE_SDK_READS_SESSION_STATE",
    "CLAUDE_CODE_SDK_READS_STARTUP_MARKS",
    "CLAUDE_CODE_QUESTION_PREVIEW_FORMAT",
    "CLAUDE_CODE_QUESTION_EXTENDED",
    "CLAUDE_CODE_QUESTION_OPTIONAL_DESCRIPTIONS",
    "CLAUDE_CODE_AGENT_PROGRESS_SUMMARIES",
)


def passed_secrets(settings: Settings, env: Mapping[str, str]) -> list[str]:
    """The names of the variables of the host's environment a session is
    passed, which a start names among what is open (see Start): those
    CLAUDE_AIRLOCK_PASS_ENV names that are set. By name alone, docker
    takes each value from the launcher's own environment, and no command
    line has it."""
    return [name for name in settings.pass_env if name in env]


def session_args(
    settings: Settings, action: Action, claude_args: list[str], env: Mapping[str, str]
) -> list[str]:
    """What depends on how this one session was started."""
    args = []
    if action is Action.SHELL:
        args.append("--entrypoint=bash")
    # A TTY only when there is one, so piped and scripted runs (claude -p)
    # work instead of failing with "the input device is not a TTY". Never
    # for a chat, which speaks to claude over pipes (see chat/).
    if action is not Action.LINE_MODE and sys.stdin.isatty() and sys.stdout.isatty():
        args.append("--tty")
    if action is Action.LINE_MODE:
        # What the files were before each prompt, which Claude Code keeps
        # in print mode only when told to: /rewind puts them back
        args.append(env_arg(FILE_CHECKPOINTS, 1))
    args += [env_arg(name) for name in passed_secrets(settings, env)]
    if BUFFER_NAME in env:
        args.append(env_arg(BUFFER_NAME))
    # Which are to be passed, set or not, told to the session, see
    # docker/CLAUDE-airlock.md
    if settings.pass_env:
        args.append(env_arg(variable("pass_env"), ":".join(settings.pass_env)))
    if action is Action.RUN and is_driven(claude_args):
        args += [env_arg(name) for name in DRIVER_PASSED if name in env]
    return args


# What git reads of its directory in XDG_CONFIG_HOME that is forwarded. Not
# the directory whole: git's store helper keeps passwords in clear there
# (credentials, or the file its --file names), and whatever else is put
# there is not known to be free of them.
XDG_GIT_FORWARDED = ("config", "ignore", "attributes", "templates")


def _git_files(host: Host) -> list[tuple[str, str]]:
    """The user's git config and what of git's own directory of
    XDG_CONFIG_HOME is forwarded (XDG_GIT_FORWARDED), those that are
    there, each with where a session has it: ~/.gitconfig as a file, the
    others as whatever they are, templates a directory."""
    found = []
    gitconfig = os.path.join(host.home, ".gitconfig")
    if os.path.isfile(gitconfig):
        found.append((gitconfig, f"{CONTAINER_HOME}/.gitconfig"))
    xdg_git = os.path.join(host.config_home, "git")
    for name in XDG_GIT_FORWARDED:
        path = os.path.join(xdg_git, name)
        if os.path.exists(path):
            found.append((path, f"{CONTAINER_HOME}/.config/git/{name}"))
    return found


def _git_file_mounted(path: str, target: str, what: str, from_host: HostMounts) -> bool:
    """Whether a file of the git config, one git reads or one a config
    includes (what says which), is mounted at target, through from_host,
    see withheld of withheld.py. Said when it is not."""
    refused = from_host.mount(path, target, "ro,z")
    if refused:
        warn(f"{path}, which {what}, is not mounted: {refused.said}")
    return refused is None


def _include_mounted(
    path: str,
    by: str,
    *,
    mounted: Sequence[str],
    forwarded: Container[str],
    from_host: HostMounts,
) -> bool:
    """Whether a file a git config (by) includes is mounted, at its own
    path, unless it already is as a file git reads (forwarded). Not when
    it is in the project or a directory mounted next to it, which is
    there already, and says nothing. Nor when a session can write the
    config that names it, or could at an earlier launch, see
    Written.reaches of withheld.py: dotfiles kept in a repository, for
    one. What it includes is then the session's to name, for the next
    launch of any project to mount, ~/.aws/credentials as well as a
    config. Nor what withheld keeps back, see _git_file_mounted."""
    if any(is_strictly_under(path, root) for root in mounted):
        return False
    written = from_host.written.reaches(by)
    if written:
        said = f"{by}, which includes it, may have been written by a session"
        warn(
            f"{path}, which the git config includes, is not mounted: {said}: {written}"
        )
        return False
    if path in forwarded:
        return True
    return _git_file_mounted(path, path, "the git config includes", from_host)


def mount_git_config(host: Host, mounted: Sequence[str], from_host: HostMounts) -> None:
    """Forward the git config, read-only, through from_host, and no
    credentials with it (see XDG_GIT_FORWARDED). Not what withheld of
    withheld.py keeps back: a file that is, or goes through, a link out of
    a directory a session can write or could, as ~/.gitconfig kept as a
    link into a repository of dotfiles can, which the session could have
    pointed at a key, nor one in a directory that is never a session's
    to have, nor one whose name says it holds secrets. Of what it
    includes, the same, and not what a config a session can write names,
    see _include_mounted. A config of more than one name, the user's own
    or one it includes, is kept as written from here on, see
    _remember_more_names."""
    forwarded: dict[str, None] = {}
    for path, target in _git_files(host):
        if _git_file_mounted(path, target, "git reads", from_host):
            forwarded[path] = None

    # Files pulled in with include/includeIf (e.g. a work identity under
    # "gitdir:~/work/") live outside the mounts, so without this they
    # silently never apply. Mounted at their host path, the one the config
    # refers to, and those they pull in too. A relative path is taken
    # from the config that names it, as git takes it. Not what
    # _include_mounted keeps back, nor what that includes, which git in
    # the session cannot read then.
    included = partial(
        _include_mounted, mounted=mounted, forwarded=forwarded, from_host=from_host
    )
    configs = [path for path in home_git_configs(host) if path in forwarded]
    followed = included_configs(configs, host.home, included)
    _remember_more_names(host, [*configs, *followed])


class Through(Protocol):
    """What runs a session's docker command in the launcher's place, as a
    chat does: given its arguments, and what it tells once docker was
    started. Returns how docker ended."""

    def __call__(
        self, docker_args: list[str], *, on_started: Callable[[], None]
    ) -> int: ...


def run_session(
    run_args: list[str],
    image: Image,
    command_args: list[str],
    ending: Ending,
    through: Through | None = None,
) -> int:
    """Run the container and wait for it. Not an exec: the launcher has to
    outlive the session to check what it left behind, see interrupts_held
    and ending_passed_on. Not at all when the launcher was told to end
    before it got here. With through, that is given the arguments of docker
    to run and returns how it ended, as a chat does (see chat/). The
    session is said to have been run (see Ending.started) by what starts
    docker for it, once it has: not when docker could not be started."""
    try:
        if ending.signal is not None:
            return 0
        command = ["run", *run_args, image.tag, *command_args]
        if through:
            status = through(command, on_started=ending.started)
        else:
            # For as long as the session runs, and it did run once docker
            # ends, see unstartable of docker.py for when it cannot start.
            # In the foreground: the terminal is the session's, its Ctrl-C
            # and the changes of its size too
            status = docker(*command, timeout=None, foreground=True).returncode
            ending.started()
    finally:
        ending.session_over()
    # Killed by a signal: report it the way a shell would
    return status if status >= 0 else 128 - status
