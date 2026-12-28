"""Sessions started from the dashboard (CLAUDE_AIRLOCK_DASHBOARD_START):
what --dashboard does for it for as long as it holds the dashboard up.

The dashboard's container starts nothing: whoever has Docker, or the
launcher's command line, has the host. It asks at a socket of
--dashboard's, for one thing, a session in a project, and says no more of
it than which. The project is one the launcher's own records name, never
a path that is asked for, and the session is started as the user would
start it there: by claude-airlock --detach=DIR, a process of its own that
checks and refuses all it does at a terminal, and that the page then finds
the terminal of by the process id of its launcher (see remote/door.py).

Nobody reads what a session changed on the host before the next is
started so. So none is, once a session could write the launcher itself,
see _held_back: at a terminal that is said, as the session ends, for the
user to read what changed.

Nor does the user see here what the next session is held to. It has the
settings of the config file, not those of the environment --dashboard
runs in, which are of the project it was started from, and what the
environment of the project's own last session held that to besides (see
tightened of settings.py). The rest of the environment is passed on, the
user's PATH and the tokens a session is given (CLAUDE_AIRLOCK_PASS_ENV)
among it, which --dashboard names. Not one that direnv made for a
project: its tokens are that project's."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from ...errors import Fatal
from ...events import flat
from ...notice import warn
from ...programs import TMUX, found
from ...recording.started import tightened_before
from ...recording.unix_socket import PrivateSocket, launcher_socket
from ...remote import wire
from ...remote.wire import NotStarted
from ...sandbox.check.build_files import reaches_launcher
from ...sandbox.mounts.remembered import Remembered
from ...sandbox.mounts.withheld import Written
from ...sandbox.session import BUFFER_NAME, passed_secrets
from ...settings import (
    CHECKOUT_DIR,
    NAME,
    SETTING_PREFIX,
    Host,
    Settings,
    load_settings,
    tightened,
    variable,
)
from ...tmux import DETACH, held_count, launcher_command, launcher_in, outside_tmux
from ..data.catalogue import known_projects

# The most sessions that run in tmux for another to be started from the
# dashboard: a page that asks again and again does not fill the machine
MOST_HELD = 16
# How many wait to be answered, one after the other
WAITING = 4
# Seconds the dashboard has to say what it asks once it is connected, and
# a launcher to start its tmux: it looks through what it mounts first
ASKING_SECONDS = 5.0
STARTING_SECONDS = 60.0
# Seconds the launcher in that tmux has to show its terminal, and between
# two looks at whether it does
SHOWING_SECONDS = 15.0
LOOK_SECONDS = 0.1
# What the environment says of the terminal --dashboard runs at, which is
# not the session's: the Emacs buffer it is in, which would name it
OF_THE_TERMINAL = frozenset((BUFFER_NAME, "INSIDE_EMACS"))
# What direnv says of the environment it made, the directory of its .envrc
# after a dash
DIRENV = "DIRENV_DIR"


def _environment(env: Mapping[str, str]) -> dict[str, str]:
    """What the launcher of a session is started with of the environment
    --dashboard runs in, see the module."""
    return {
        name: value
        for name, value in outside_tmux(env).items()
        if not name.startswith(SETTING_PREFIX) and name not in OF_THE_TERMINAL
    }


def _held_back(host: Host, env: Mapping[str, str], project: str = "") -> str:
    """Why no session is started from the dashboard whichever it asks
    for, as a launcher that runs in an environment has it, empty where
    one is. What would be run is what is on disk: the launcher's checkout
    and the Python it runs on, which a session given a directory they are
    in can have written, one that runs now too, as each is remembered
    before it starts. The project's own session is one."""
    if DIRENV in env:
        place = flat(env[DIRENV].removeprefix("-"))
        return (
            f"{NAME} --dashboard runs in the environment direnv made for {place},"
            " which is not another project's to have: run it from elsewhere"
        )
    written = Written.of((), Remembered.load(host).written)
    given = [*written.roots, *([project] if project else [])]
    script = os.path.abspath(sys.argv[0])
    # Of a venv, the Python it was made of too, which has the library
    runs = (script, sys.executable, sys.prefix, sys.base_prefix)
    if reaches_launcher(given):
        said = f"a session could have changed {NAME} itself, in {CHECKOUT_DIR}"
    else:
        found = ((flat(path), written.reaches(path, names=False)) for path in runs)
        said = next((f"{path}: {why}" for path, why in found if why), "")
    if not said:
        return ""
    return (
        f"{said}, and that would run on the host unread. Run {NAME} --dashboard"
        " from a clone that no session is given"
    )


def _gone(asker: socket.socket) -> bool:
    """Whether who asked has closed the connection, having said all there
    is to say on it."""
    asker.setblocking(False)
    try:
        return not asker.recv(1, socket.MSG_PEEK)
    except BlockingIOError:
        return False
    except OSError:
        return True
    finally:
        asker.settimeout(ASKING_SECONDS)


def _why(said: str) -> str:
    """Why a launcher refused to start a session, by the last it said,
    whole and on one line: what it said before warns of what did not keep
    it from starting."""
    last = f"\n{said}".rpartition(f"\n{NAME}: ")[2]
    return flat(" ".join(last.split())) or "the launcher did not start it, nor say why"


class Starter:
    """The socket the dashboard asks for a session at, see the module: one
    is started at a time. Raises OSError when it cannot be listened on."""

    def __init__(self, host: Host) -> None:
        self._host = host
        self._listener = PrivateSocket(
            host.state.starters_dir, None, socket.SOCK_STREAM, WAITING
        )
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        """Start no more."""
        self._listener.close()

    def _serve(self) -> None:
        while (asker := self._listener.accept()) is not None:
            # One that went, or says nothing in time, is let go of
            with asker, contextlib.suppress(OSError):
                asker.settimeout(ASKING_SECONDS)
                asker.sendall(self._answer(asker))

    def _answer(self, asker: socket.socket) -> bytes:
        """What the dashboard is told of what it asks."""
        with asker.makefile("rb") as lines:
            line = lines.readline(wire.MOST_START + 1)
        try:
            slug = wire.start_asked(line)
            if _gone(asker):
                # It waited behind others for longer than the page did,
                # which said so: no session nobody knows of
                raise NotStarted("who asked for it is gone")
            return wire.started(self._started(slug))
        except (NotStarted, Fatal, ValueError) as problem:
            return wire.refused(str(problem))
        except Exception as problem:  # noqa: BLE001
            # Whatever it is, the next is answered: --dashboard runs for
            # days, and nobody would see that it starts no more
            why = f"{type(problem).__name__}: {problem}"
            warn(f"a session the dashboard asked for was not started, {why}")
            return wire.refused(f"the launcher failed, {why}")

    def _started(self, slug: str) -> int:
        """Start a session in the project of a name of records, see
        project_slug. The process id of its launcher. All that decides
        whether it is and with what is read anew, the config file too:
        --dashboard runs for days."""
        known = known_projects(self._host.state.top)
        project = next((one.path for one in known if one.slug == slug), None)
        if project is None:
            raise NotStarted("no session ran in this project before")
        if not load_settings({}, self._host.config_file).dashboard_start:
            raise NotStarted(f"{variable('dashboard_start')} is off now")
        if why := _held_back(self._host, os.environ, project):
            raise NotStarted(why)
        if held_count(self._host) >= MOST_HELD:
            raise NotStarted(f"{MOST_HELD} sessions run in tmux already, end one")
        before = tightened_before(dataclasses.replace(self._host, project_dir=project))
        held_to = tightened(before, self._host.config_file)
        try:
            done = subprocess.run(
                # The project by its path, never as the directory it is
                # run from: a session that can write the one above could
                # have put a link there, for as long as it takes to enter
                launcher_command([f"{DETACH}={project}"]),
                cwd=os.sep,
                env={**_environment(os.environ), **held_to},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=STARTING_SECONDS,
                # Out of reach of the Ctrl-C that ends --dashboard
                start_new_session=True,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise NotStarted("the launcher took too long to start it") from None
        except OSError as problem:
            raise NotStarted(f"the launcher: {problem.strerror}") from None
        if done.returncode != 0:
            raise NotStarted(_why(done.stderr))
        return self._showing(done.stdout.strip())

    def _showing(self, name: str) -> int:
        """The process id of the launcher in the tmux session of a name,
        once it shows its terminal: a page that asked for that sooner
        would be told there is none."""
        launcher = launcher_in(self._host, name)
        until = time.monotonic() + SHOWING_SECONDS
        while launcher is not None:
            if os.path.exists(
                launcher_socket(self._host.state.terminals_dir, launcher)
            ):
                return launcher
            if time.monotonic() > until:
                raise NotStarted(
                    "the session runs in tmux, but its terminal is not shown here:"
                    f" {NAME} --attach {name} shows it"
                )
            time.sleep(LOOK_SECONDS)
            launcher = launcher_in(self._host, name)
        raise NotStarted("the session was over as soon as it was started")


def _say_started_with(host: Host, without: str) -> None:
    """Say, as --dashboard starts, why the dashboard starts no session
    (after without), or else what each it starts is passed of the
    environment --dashboard runs in, see passed_secrets."""
    if why := _held_back(host, os.environ):
        warn(f"{without}: {why}")
        return
    passed = passed_secrets(load_settings({}, host.config_file), os.environ)
    if passed:
        warn(
            "each session started from the dashboard, in any project, is passed"
            f" {', '.join(passed)} of this terminal"
        )


@contextmanager
def sessions_started(
    settings: Settings, host: Host, platform: str = sys.platform
) -> Iterator[None]:
    """For as long as the block lasts, a session started when the
    dashboard asks for one, with CLAUDE_AIRLOCK_DASHBOARD_START. On Linux
    alone, as the terminals it is shown in are, see terminal_door. The
    dashboard is held up without where it cannot be, which is said, and
    so is what every session started so is passed of the environment. One
    that is held back (see _held_back) is told to who asks too."""
    starter = None
    if settings.dashboard_start:
        without = "the dashboard starts no session"
        if platform != "linux":
            warn(f"{without}: {variable('dashboard_start')}=1 works on Linux alone")
        elif found(TMUX) is None:
            warn(f"{without}: tmux is not on PATH")
        else:
            _say_started_with(host, without)
            try:
                starter = Starter(host)
            except OSError as problem:
                warn(f"{without}, the launcher cannot listen for it: {problem}")
    try:
        yield
    finally:
        if starter is not None:
            starter.close()
