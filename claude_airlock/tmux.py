"""A session in a tmux of its own on the host, with CLAUDE_AIRLOCK_TMUX,
which --attach reaches from another terminal: one of another device over
SSH, through Tailscale or any VPN. The launcher listens on no port of its
own.

The launcher asked for the session becomes the tmux that starts it, and
tmux runs the launcher again in its one window, which runs the session
as any launcher does. Given --detach it starts that tmux and ends, no
terminal attached to it. Each session has a tmux server of its own: the
server's environment is the one of the launcher that started it, whole,
which a server shared by several sessions would give each new one in
place of its own, its settings among it.

Whoever reaches the socket of a server drives its session, and runs what
they like on the host through tmux. So it is in the launcher's records
(tmux_dir of state.py), a directory for the user alone that no session
is given, see _kept_out of sandbox/mounts/withheld.py. What tmux reads can run
commands on the host too: it reads no config file as it starts, never
the user's own tmux.conf. The launcher tells it what it is to be on its
command line (QUIET), then has it read tmux.conf of the launcher's
config directory, held to be nothing a session can write as the
launcher's config file is (see OwnFiles of sandbox/mounts/withheld.py)."""

from __future__ import annotations

import os
import re
import socket
import stat
import subprocess
import sys
import termios
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import NoReturn

from .action import Action
from .errors import Fatal
from .events import flat
from .files import private_dir
from .notice import UserLeft, said, warn
from .programs import TMUX, found
from .sandbox.claude_args import has_a_conversation
from .sandbox.mounts.withheld import OwnFiles
from .sandbox.session import named_after
from .settings import NAME, Host, Settings, variable

# What tmux tells what runs in one of its windows: the socket, the pid of
# the server and the number of the session, then the pane
TMUX_VARIABLES = ("TMUX", "TMUX_PANE")
# What tmux calls a pane, by which a command names it wherever the user
# moves it to
PANE = re.compile(r"%[0-9]+")
# The actions that run a session, which is what runs in tmux
SESSIONS = frozenset((Action.RUN, Action.SHELL, Action.LINE_MODE))
# What tmux reads after QUIET, in the launcher's config directory, and
# what it reads as it starts: nothing, see _started
CONFIG = "tmux.conf"
NO_CONFIG = os.devnull
# What a new tmux server is told first, for as little of tmux to show as
# can be: no status line, the Esc of the session passed on at once (tmux
# before 3.5 waits half a second for what could follow it, and Esc is
# what interrupts Claude), and history for a long conversation, which
# Claude writes inline (see base_args of sandbox/session.py) and tmux
# keeps in place of the terminal's scrollback. Its prefix is Ctrl-a, as
# screen's is, and Ctrl-a twice sends one on, where Ctrl-b is left to
# what runs in it
PREFIX = "C-a"
ESCAPE_MS = 10
HISTORY_LINES = 50_000
QUIET = (
    ("set-option", "-g", "status", "off"),
    ("set-option", "-s", "escape-time", str(ESCAPE_MS)),
    ("set-option", "-g", "history-limit", str(HISTORY_LINES)),
    ("set-option", "-g", "prefix", PREFIX),
    ("unbind-key", "C-b"),
    ("bind-key", PREFIX, "send-prefix"),
)
# And for line mode: what is written in its window may put a text on the
# clipboard of the terminal (OSC 52), which /copy asks for, see
# chat/commands/copied.py. Not where a session writes to the terminal as
# it likes, with Claude Code's own UI: only line mode cleans every escape
# out of what the session writes, the launcher alone can then ask
LINE_MODE_TOLD = (("set-option", "-s", "set-clipboard", "on"),)
# What glob(3) takes in a path for other than itself, which source-file
# reads its path as, see _as_pattern
_GLOB_SPECIAL = re.compile(r"[\\*?\[]")
# What ends a command of tmux at the end of any of its arguments, and what
# is the character itself there, see _as_written
COMMAND_END = ";"
ESCAPED_END = "\\;"
# What the name of a session is not to have, a dash in place of each run
# of it with the dashes around it: tmux reads a format in a name (#{...}),
# and . and : as the parts of a target
_UNNAMED = re.compile(r"[^A-Za-z0-9_]+")
# The longest name taken from the project, and the name of a session that
# would have none of it
LONGEST_NAME = 32
UNNAMED = "session"
# The most sessions of one name that run at once
MOST_OF_A_NAME = 1000
# The longest path of a socket the systems take, macOS's less its NUL
LONGEST_SOCKET = 103
# How old a socket nothing answers at is once it is taken for one a tmux
# server left as it ended, see _let_go_of_left
LEFT_SECONDS = 60.0
# Seconds a tmux server is given to answer, by tmux and by a connection
TMUX_SECONDS = 10.0
ANSWER_SECONDS = 1.0
# What --attach takes for the sessions to be listed, not attached to
LIST = "--list"
# What has the launcher start a session and leave it, see start_detached
DETACH = "--detach"
# What --attach says when no session runs in tmux
NONE_HELD = f"no session runs in tmux, {variable('tmux')}=1 starts one there"
# What tmux is asked of a session, its path last: that is the one value
# that can hold a tab
SAID_OF_A_SESSION = (
    "#{session_name}\t#{session_attached}\t#{session_created}\t#{session_path}"
)


@dataclass(frozen=True)
class Held:
    """A session that runs in a tmux of the launcher's: its name, its
    socket, the directory of its project, how many terminals are
    attached to it, and when it started, none when tmux did not say."""

    name: str
    socket: str
    project: str
    attached: int
    started: float | None

    def shown(self, home: str) -> str:
        """The session on a line of its own, as --attach lists it."""
        project = flat(self.project)
        if home and (project == home or project.startswith(home + os.sep)):
            project = "~" + project[len(home) :]
        said = [f"{flat(self.name):<20} {project}"]
        if self.started is not None:
            said.append(
                datetime.fromtimestamp(self.started).strftime("since %Y-%m-%d %H:%M")
            )
        if self.attached:
            said.append(f"{self.attached} attached")
        return "  ".join(said)


def _server_of(env: Mapping[str, str]) -> tuple[str, int] | None:
    """The socket and the pid of the tmux server the launcher runs under,
    as TMUX says them, none outside tmux."""
    parts = env.get("TMUX", "").rsplit(",", 2)
    if len(parts) != 3 or not parts[1].isascii() or not parts[1].isdigit():
        return None
    return parts[0], int(parts[1])


def window_command(env: Mapping[str, str]) -> bool:
    """Whether the launcher is the command of a tmux window, which tmux
    closes once the launcher ends, see held_until_read. The window of a
    session of CLAUDE_AIRLOCK_TMUX, or of the user's own tmux."""
    server = _server_of(env)
    return server is not None and server[1] == os.getppid()


def _in_own_tmux(host: Host, env: Mapping[str, str]) -> bool:
    """Whether the launcher runs in a tmux of the launcher's, whose
    session --attach already reaches."""
    server = _server_of(env)
    if server is None:
        return False
    directory = os.path.dirname(server[0])
    return os.path.realpath(directory) == os.path.realpath(host.state.tmux_dir)


def held_name(host: Host, env: Mapping[str, str]) -> str:
    """The name of the session the launcher runs in, in a tmux of the
    launcher's, which --attach takes: that of its socket. Empty outside
    one, in the user's own tmux too, which --attach does not reach."""
    server = _server_of(env)
    if server is None or not _in_own_tmux(host, env):
        return ""
    return os.path.basename(server[0])


@dataclass(frozen=True)
class Pane:
    """The pane of a tmux of the launcher's that the launcher runs in: the
    socket of its server, the name of its session, and what tmux calls
    it. Named so, and not as the session's pane: a pane the user opens
    next to it runs a shell of the host."""

    socket: str
    session: str
    id: str


def own_pane(host: Host, env: Mapping[str, str]) -> Pane | None:
    """The pane the launcher runs in, in a tmux of the launcher's. None
    outside one, as in held_name."""
    name, server = held_name(host, env), _server_of(env)
    pane = env.get("TMUX_PANE", "")
    if not name or server is None or not PANE.fullmatch(pane):
        return None
    return Pane(server[0], name, pane)


def outside_tmux(env: Mapping[str, str]) -> dict[str, str]:
    """An environment without what tmux tells what runs in it: tmux
    refuses to start or attach in a tmux of its own (nested), and a
    server it starts would pass it on."""
    return {name: value for name, value in env.items() if name not in TMUX_VARIABLES}


def _tmux(why: str) -> str:
    """Where tmux is, Fatal when it is not on PATH. why says what it is
    run for."""
    where = found(TMUX)
    if where is None:
        raise Fatal(f"tmux is not on PATH, {why}")
    return where


def _config(host: Host, own: OwnFiles) -> str | None:
    """What tmux reads after QUIET: tmux.conf of the launcher's config
    directory, once it is found to be no file a session can write, none
    when there is none, see the top of this module."""
    path = own.reading(os.path.join(host.user_conf, CONFIG))
    return path if os.path.exists(path) else None


def _tmux_dir(host: Host) -> str:
    """The directory of the sockets, made for the user alone as needed."""
    try:
        return private_dir(host.state.tmux_dir)
    except OSError as problem:
        raise Fatal(
            f"{flat(host.state.tmux_dir)} cannot be made: {problem.strerror}"
        ) from None


def _answers(path: str) -> bool:
    """Whether a tmux server answers at a socket. Taken for one that does
    when something is there that cannot be told: never started over."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(ANSWER_SECONDS)
        try:
            probe.connect(path)
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        except OSError:
            return True
    return True


def _refuse_too_long(path: str) -> None:
    """Fatal for the path of a socket the system does not take."""
    if len(os.fsencode(path)) > LONGEST_SOCKET:
        raise Fatal(
            f"the socket of tmux would be {flat(path)}, longer than a socket's"
            f" path can be ({LONGEST_SOCKET} bytes): a shorter XDG_STATE_HOME"
            " leaves it room"
        )


def _free_name(directory: str, base: str) -> str:
    """The name of a new session: base, or base-2 and on when a server
    of that name answers. Two launchers started together can take the
    same one, the second is then refused by tmux, which never starts a
    session of a name it has, and says so."""
    for number in range(1, MOST_OF_A_NAME + 1):
        name = base if number == 1 else f"{base}-{number}"
        path = os.path.join(directory, name)
        _refuse_too_long(path)
        if not _answers(path):
            return name
    raise Fatal(f"{MOST_OF_A_NAME} sessions named {base} run in tmux already")


def _session_name(host: Host, env: Mapping[str, str]) -> str:
    """What a session in tmux is named after, see named_after, in what
    tmux takes as it is written."""
    name = _UNNAMED.sub("-", named_after(host, env)).strip("-")
    return name[:LONGEST_NAME].rstrip("-") or UNNAMED


def _become(tmux: str, args: Sequence[str]) -> NoReturn:
    """Become tmux, given args, in the launcher's environment as
    outside_tmux has it."""
    environment = outside_tmux(os.environ)
    for stream in (sys.stdout, sys.stderr):
        with suppress(OSError):
            stream.flush()
    try:
        # tmux where it was found, no shell between
        os.execve(tmux, [tmux, *args], environment)  # noqa: S606
    except OSError as problem:
        raise Fatal(f"tmux cannot be started: {problem.strerror}") from None


def _as_written(arg: str) -> str:
    """An argument as tmux is to be given it for what it runs to have it
    as it is. tmux takes an argument that ends with a semicolon for the
    end of a command, after -- too, and would run what follows as one of
    its own, on the host. One that ends with a backslash and a semicolon
    it takes for one that ends with the semicolon alone."""
    if arg.endswith(COMMAND_END):
        return arg.removesuffix(COMMAND_END) + ESCAPED_END
    return arg


def launcher_command(argv: Sequence[str]) -> list[str]:
    """The launcher as it was started, to run again, given arguments: the
    same Python, isolated, with the same -X options."""
    options = [
        f"-X{name}" if value is True else f"-X{name}={value}"
        for name, value in sys._xoptions.items()
    ]
    script = os.path.abspath(sys.argv[0])
    return [sys.executable, "-I", *options, script, *argv]


def _as_pattern(path: str) -> str:
    """A path as source-file is to be given it to read that file: it
    takes its path for a glob(7) pattern, in which a backslash has what
    follows it stand for itself."""
    return _GLOB_SPECIAL.sub(lambda special: "\\" + special.group(), path)


def _started(config: str | None, action: Action) -> list[str]:
    """What a new tmux server is told before its session is made, for the
    action it runs: what QUIET says, and LINE_MODE_TOLD for line mode,
    then what config says (see _config), which can change any of it.
    Before the session is made, with its one window: what is read as a
    window is made (history-limit) is read then."""
    told = ["start-server", COMMAND_END]
    extra = LINE_MODE_TOLD if action is Action.LINE_MODE else ()
    for command in (*QUIET, *extra):
        told += [*command, COMMAND_END]
    if config is not None:
        told += ["source-file", _as_pattern(config), COMMAND_END]
    return told


@dataclass(frozen=True)
class _New:
    """A session to be started in a tmux of its own: its name, and the
    tmux that starts it with its arguments."""

    name: str
    tmux: str
    args: list[str]


def _new(
    host: Host,
    action: Action,
    argv: Sequence[str],
    own: OwnFiles,
    why: str,
    *options: str,
) -> _New:
    """A new session in a tmux of its own, whose window runs the launcher
    again, given the same arguments (argv), with options of new-session.
    The command of the window is written for tmux to pass it on as it is
    (see _as_written). It is always more than one argument, which tmux
    runs without a shell, and in which it reads no format. Fatal without
    tmux, which says why it is run."""
    tmux = _tmux(why)
    config = _config(host, own)
    directory = _tmux_dir(host)
    name = _free_name(directory, _session_name(host, os.environ))
    window = [_as_written(arg) for arg in launcher_command(argv)]
    made = ["new-session", *options, "-s", name, "--", *window]
    args = ["-S", os.path.join(directory, name), "-f", NO_CONFIG]
    return _New(name, tmux, [*args, *_started(config, action), *made])


def run_in_tmux(
    settings: Settings,
    host: Host,
    action: Action,
    argv: Sequence[str],
    claude_args: list[str],
    own: OwnFiles,
) -> None:
    """Start the session of this launch in a tmux of its own, with
    CLAUDE_AIRLOCK_TMUX: the launcher becomes the tmux that runs it again
    in its window, given the same arguments (argv). Returns where it does
    not: for an action that runs no session, for what is done at once
    (see _done_at_once), in a tmux of the launcher's already, and where
    tmux cannot run, without a terminal (a piped run) or at one that
    cannot move its cursor (TERM=dumb, Emacs's M-x shell), where it is
    said. Fatal without tmux."""
    env = os.environ
    if not settings.tmux or action not in SESSIONS or _in_own_tmux(host, env):
        return
    if _done_at_once(action, claude_args):
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    term = env.get("TERM", "")
    if term in ("", "dumb"):
        warn(
            f"{variable('tmux')}=1, but tmux cannot run at this terminal"
            f" (TERM={term}): the session runs without it, --attach does not"
            " reach it"
        )
        return
    why = f"{variable('tmux')}=1 runs a session in it: install it, or set 0"
    new = _new(host, action, argv, own, why)
    _become(new.tmux, new.args)


def detached_already(host: Host, env: Mapping[str, str]) -> bool:
    """Whether the launcher is the one a launcher given --detach had tmux
    run, with the same arguments: the command of a window of the
    launcher's tmux. One typed at a shell in such a tmux is not."""
    return _in_own_tmux(host, env) and window_command(env)


def refuse_detached(action: Action, claude_args: list[str]) -> None:
    """Fatal for --detach with what is no session to come back to."""
    if action not in SESSIONS or _done_at_once(action, claude_args):
        raise Fatal(
            f"{DETACH} starts a session to come back to: not with claude -p or"
            " another command that is done at once, nor with an option that runs"
            " no session"
        )


def start_detached(
    host: Host, action: Action, argv: Sequence[str], own: OwnFiles
) -> int:
    """Start the session of this launch in a tmux of its own and leave it
    there (--detach), as run_in_tmux does but for the terminal it does
    without: whatever CLAUDE_AIRLOCK_TMUX says, it was asked for. Its
    name goes to the output, alone, for a script to attach to. Fatal when
    tmux does not start it."""
    new = _new(host, action, argv, own, f"{DETACH} runs a session in it", "-d")
    try:
        done = subprocess.run(
            [new.tmux, *new.args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            env=outside_tmux(os.environ),
            timeout=TMUX_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise Fatal(f"tmux did not start the session: {problem}") from None
    if done.returncode != 0:
        raise Fatal(f"tmux did not start the session: {flat(done.stderr.strip())}")
    said(sys.stdout, f"{new.name}\n")
    said(
        sys.stderr,
        f"{NAME}: the session runs in tmux, {NAME} --attach {new.name} shows it\n",
    )
    return 0


def _done_at_once(action: Action, args: list[str]) -> bool:
    """Whether a session is done at once rather than worked in, given its
    arguments: claude without a conversation (claude -p, --version or mcp
    list), or bash given any (--shell -c COMMAND, a script). What it
    writes is read where it was asked for, not in a window held until
    Enter is pressed, and the launcher ends with its exit status, where
    tmux ends with 0 whatever ran in it: claude-airlock --shell -c 'make
    test' && git push pushes only when the tests passed. Any argument of
    bash counts, one of a shell to be worked in too (--shell -l): run
    outside tmux it is out of --attach's reach, a command run in tmux
    would hide how it ended."""
    if action is Action.SHELL:
        return bool(args)
    return action is Action.RUN and not has_a_conversation(args)


def _answered(tmux: str, socket_path: str, *asked: str) -> str | None:
    """What the server of a socket answers a command, none when it does
    not. As UTF-8 whatever the locale says: tmux writes what is not
    printable ASCII as _ to a client it does not take for UTF-8, a tab
    between two fields among it."""
    try:
        done = subprocess.run(
            [tmux, "-u", "-S", socket_path, "-f", NO_CONFIG, *asked],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TMUX_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _session_at(tmux: str, socket_path: str) -> Held | None:
    """The session of a socket, as its server says it, none for one that
    does not answer or has no session of the socket's name."""
    name = os.path.basename(socket_path)
    listed = _answered(tmux, socket_path, "list-sessions", "-F", SAID_OF_A_SESSION)
    for line in (listed or "").splitlines():
        fields = line.split("\t", 3)
        if len(fields) != 4 or fields[0] != name:
            continue
        _, attached, started, project = fields
        return Held(
            name,
            socket_path,
            project,
            int(attached) if attached.isascii() and attached.isdigit() else 0,
            float(started) if started.isascii() and started.isdigit() else None,
        )
    return None


def held_sessions(host: Host, tmux: str) -> list[Held]:
    """The sessions that run in a tmux of the launcher's, by name. A
    socket nothing answers at is let go of, see _let_go_of_left."""
    directory = host.state.tmux_dir
    try:
        with os.scandir(directory) as found_there:
            entries = sorted(found_there, key=lambda entry: entry.name)
    except FileNotFoundError:
        return []
    except OSError as problem:
        raise Fatal(f"{flat(directory)} cannot be read: {problem.strerror}") from None
    held = []
    for entry in entries:
        try:
            status = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISSOCK(status.st_mode):
            continue
        if not _answers(entry.path):
            _let_go_of_left(entry.path, status)
            continue
        session = _session_at(tmux, entry.path)
        if session is not None:
            held.append(session)
    return held


def launcher_in(host: Host, name: str) -> int | None:
    """The process id of the launcher that runs in the session of a name,
    in a tmux of the launcher's: that of what its first pane runs. None
    when tmux does not say."""
    tmux = found(TMUX)
    if tmux is None:
        return None
    path = os.path.join(host.state.tmux_dir, name)
    panes = ("list-panes", "-s", "-t", f"={name}", "-F", "#{pane_pid}")
    first = (_answered(tmux, path, *panes) or "").partition("\n")[0]
    return int(first) if first.isascii() and first.isdigit() else None


def held_count(host: Host) -> int:
    """How many sessions run in a tmux of the launcher's, by the servers
    that answer."""
    try:
        with os.scandir(host.state.tmux_dir) as entries:
            sockets = [entry.path for entry in entries if not entry.is_file()]
    except OSError:
        return 0
    return sum(_answers(path) for path in sockets)


def _let_go_of_left(path: str, status: os.stat_result) -> None:
    """Remove a socket nothing answers at, which tmux leaves as its server
    ends. Not one just made (see LEFT_SECONDS): its server can be about to
    listen, and would be out of reach without it."""
    if time.time() - status.st_mtime > LEFT_SECONDS:
        with suppress(OSError):
            os.unlink(path)


def _same_dir(one: str, other: str) -> bool:
    return os.path.realpath(one) == os.path.realpath(other)


def _list(sessions: Sequence[Held], host: Host) -> None:
    """The sessions on the output, a line each, see Held.shown."""
    for session in sessions:
        said(sys.stdout, session.shown(host.home) + "\n")


def _chosen(held: list[Held], wanted: str | None, host: Host) -> Held | None:
    """The session to attach to: the one named wanted, or one whose name
    starts so. Without a name, the one of this project, or the only one.
    None when there are several, which are listed. Fatal when there is
    none."""
    here: list[Held] = []
    if wanted is not None:
        exact = [session for session in held if session.name == wanted]
        matching = exact or [s for s in held if s.name.startswith(wanted)]
    else:
        here = [s for s in held if _same_dir(s.project, host.project_dir)]
        matching = here or held
    if len(matching) == 1:
        return matching[0]
    if not held:
        raise Fatal(NONE_HELD)
    listed = matching or held
    _list(listed, host)
    if not matching:
        raise Fatal(
            f"no session in tmux is named {flat(wanted)}, those that run there"
            " are listed above"
        )
    which = " of this project" if here else ""
    warn(
        f"{len(listed)} sessions{which} run in tmux,"
        f" {NAME} --attach NAME attaches to one of them"
    )
    return None


def attach(host: Host, args: Sequence[str]) -> int:
    """Attach this terminal to a session that runs in a tmux of the
    launcher's (--attach [NAME]), by becoming the tmux that does, see
    _chosen. Returns only where there are several to choose from, or
    with --list, which lists them all and attaches to none. tmux.conf is
    not read: what it says was told to the server of the session as it
    started, and one tmux starts for a session gone reads nothing."""
    listing = list(args) == [LIST]
    if not listing and (len(args) > 1 or (args and args[0].startswith("-"))):
        raise Fatal(f"--attach takes the name of a session, {LIST}, or nothing")
    tmux = _tmux("--attach runs it")
    held = held_sessions(host, tmux)
    if listing:
        if not held:
            warn(NONE_HELD)
        _list(held, host)
        return 0
    wanted = args[0] if args else None
    session = _chosen(held, wanted, host)
    if session is None:
        return 1
    _become(
        tmux,
        [
            "-S",
            session.socket,
            "-f",
            NO_CONFIG,
            "attach-session",
            "-t",
            "=" + session.name,
        ],
    )


def held_until_read(status: int) -> None:
    """Keep the window open once the launcher that tmux runs in it is
    done, until Enter is pressed there: tmux closes a window whose
    command ended, and what the launcher said last, of the session and of
    what it left behind, would go unread. What was typed before is not
    taken for it. Not without a terminal to read from."""
    try:
        descriptor = sys.stdin.fileno()
        was = termios.tcgetattr(descriptor)
    except (OSError, ValueError, termios.error):
        return
    ended = f" with status {status}" if status else ""
    try:
        said(sys.stderr, f"{NAME}: done{ended}, Enter closes this window\n")
    except UserLeft:
        return
    # Whatever the session left the terminal in, a line is read as one
    cooked = list(was)
    cooked[0] |= termios.ICRNL
    cooked[3] |= termios.ICANON | termios.ECHO | termios.ISIG
    try:
        termios.tcsetattr(descriptor, termios.TCSANOW, cooked)
        termios.tcflush(descriptor, termios.TCIFLUSH)
        os.read(descriptor, 4096)
    except (OSError, termios.error, KeyboardInterrupt):
        pass
    finally:
        with suppress(OSError, termios.error):
            termios.tcsetattr(descriptor, termios.TCSANOW, was)
