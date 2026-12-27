"""What the launcher's tests share: the launcher run as a command against a
throwaway home and project, with a fake docker first on PATH that records
every call and can play a session."""

from __future__ import annotations

import atexit
import contextlib
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

import pytest

from claude_airlock import settings
from claude_airlock.dashboard.host import maker_start
from claude_airlock.docker import SIDECAR_SEPARATOR
from claude_airlock.launcher import Launcher
from claude_airlock.recording import records
from claude_airlock.recording.net import capture, egress_log
from claude_airlock.recording.proc import processes
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.sandbox.net import networks
from claude_airlock.sandbox.session import SESSION_LABEL

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "bin" / "claude-airlock"
# What claude starts with unless told otherwise: the model and the effort
# of the defaults, after the launcher's word on permissions
CHOSEN = [
    f"--model={settings.Settings().model}",
    f"--effort={settings.Settings().effort}",
]
# Where the launchers the checks start keep what Python compiles of the
# package, one place for all those of a worker: a launcher keeps it in the
# home it is given (see compile_apart of bin/claude-airlock), and every
# check has a home of its own, where all of it would be compiled again
COMPILED = tempfile.mkdtemp(prefix="claude-airlock-compiled-")
atexit.register(shutil.rmtree, COMPILED, ignore_errors=True)
# The launcher as its first line runs it, isolated, and told on the command
# line where to compile to: it reads no PYTHONPYCACHEPREFIX
LAUNCH = (sys.executable, "-I", "-X", f"pycache_prefix={COMPILED}", str(LAUNCHER))
# Seconds a clock of the launcher is held off for, see held_off
HELD_OFF = 600.0


def held_off(*clocks: str) -> tuple[str, ...]:
    """The launch of LAUNCH, with each clock named, a module of the package
    and a name in it, held off for HELD_OFF seconds: a check that launches
    asks what the launcher does with what it waits for, not how fast the
    machine is. Under a busy runner, a launch has taken longer than one
    of them to get there. Only the modules of those named are imported
    ahead of the launcher's own start."""
    holding = "".join(
        f" import claude_airlock.{module} as held; held.{name} = {HELD_OFF};"
        for module, _, name in (clock.rpartition(".") for clock in clocks)
    )
    code = (
        f"import runpy, sys; sys.path.append(sys.argv[1]);{holding}"
        " sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    return (*LAUNCH[:-1], "-c", code, str(ROOT), str(LAUNCHER))


# The clocks of the dashboard a session starts: past them, it started the
# dashboard in the background (START_AFTER of sidecar.py), or ended the
# maker of the views as not ready (READY_SECONDS of maker_start.py)
UNHURRIED = held_off(
    "dashboard.host.sidecar.START_AFTER", "dashboard.host.maker_start.READY_SECONDS"
)
# Where the temporary directories fold case, as on macOS, every check's
# project has files to hide in one, which refuses its launch: the launches
# go ahead there, as the user can have them (see folding.py)
FOLDS_CASE = {"CLAUDE_AIRLOCK_CASE_FOLDING": "1"} if sys.platform == "darwin" else {}
# What the Agent SDK starts claude with to drive it, with no --print
AGENT_SDK_ARGS: tuple[str, ...] = (
    "--output-format",
    "stream-json",
    "--verbose",
    "--input-format",
    "stream-json",
)
# Under make coverage, what has the Python of a launcher measure it too:
# a check gives it an environment of its own, without the variable
# coverage set for the processes it starts. Empty in any other run.
MEASURED = {
    name: os.environ[name]
    for name in ("COVERAGE_PROCESS_CONFIG", "COVERAGE_PROCESS_START")
    if name in os.environ
}
# The fake docker is then started without site, which would start
# coverage in it too: it measures none of the source, and a launch calls
# it many times, each start of coverage costing several of Python's own.
# It imports the standard library alone.
FAKE_PYTHON = f"{sys.executable} -S" if MEASURED else sys.executable

# The fake docker, see fake_docker.py, run on FAKE_PYTHON
FAKE_DOCKER = f"#!{FAKE_PYTHON}\n" + (ROOT / "test" / "fake_docker.py").read_text()
# What it knows of the launcher, taken from the package: the scripts the
# launcher runs in its containers, by what each does, the label of each
# kind of sidecar with the end of the names it gives them, and the label
# of a session's container
FAKE_KNOWN = json.dumps(
    {
        "scripts": {
            "read": capture.READ_SCRIPT,
            "status": capture.STATUS_SCRIPT,
            "since": egress_log.SINCE_SCRIPT,
            "end": egress_log.END_SCRIPT,
        },
        "sidecars": {
            kind.LABEL: SIDECAR_SEPARATOR + kind.SUFFIX
            for kind in (capture.CaptureSidecar, processes.Watcher)
        },
        "session_label": SESSION_LABEL,
    }
)


def group_telling(told: Path, followed: str, answer: str = "") -> str:
    """A docker that writes down in told the process group and the session
    it is in when it follows something (its command, as "logs"), then
    waits to be ended. Asked anything else, it prints answer. Written
    aside, then moved in place: in_a_session_of_its_own reads it as soon
    as it is there."""
    return f"""#!{sys.executable}
import os, sys, time
told = {str(told)!r}
if sys.argv[1] == {followed!r}:
    aside = f"{{told}}.{{os.getpid()}}"
    with open(aside, "w") as written:
        written.write(f"{{os.getpgrp()}} {{os.getsid(0)}}\\n")
    os.replace(aside, told)
    time.sleep(30)
sys.stdout.write({answer!r})
"""


def wait_until(holds: Callable[[], object], seconds: float = 30.0) -> None:
    """Wait for what another thread or process does, by a deadline and not
    a sleep: the check fails past it. By a clock of its own, that of
    time.monotonic stands still in some checks."""
    deadline = time.perf_counter() + seconds
    while not holds():
        assert time.perf_counter() < deadline
        time.sleep(0.01)


def in_a_session_of_its_own(told: Path) -> bool:
    """Whether what group_telling wrote down in told is a session and a
    process group other than this one's, once it has."""
    wait_until(told.exists)
    group, session = map(int, told.read_text().split())
    return group != os.getpgrp() and session != os.getsid(0)


def prompts_at(*times: float) -> list[dict]:
    """Transcript entries for a prompt at each of the given times, enough
    for a transcript to span them."""
    return [
        {
            "type": "user",
            "timestamp": datetime.fromtimestamp(when, UTC).isoformat(),
            "message": {"content": "hello"},
        }
        for when in times
    ]


class Result:
    def __init__(self, process: subprocess.CompletedProcess, calls: list[list[str]]):
        self.status = process.returncode
        self.stdout = process.stdout
        self.stderr = process.stderr
        self.calls = calls

    def _session(self) -> list[str]:
        sessions = [c for c in self.calls if c[0] == "run" and "--detach" not in c]
        assert len(sessions) == 1, f"expected one session, got {self.calls}"
        return sessions[0][1:]

    @property
    def flags(self) -> list[str]:
        """The docker run options of the session, up to the image."""
        session = self._session()
        return session[: self._image_index(session)]

    @property
    def image(self) -> str:
        session = self._session()
        return session[self._image_index(session)]

    @property
    def command(self) -> list[str]:
        """What follows the image: the arguments for claude."""
        session = self._session()
        return session[self._image_index(session) + 1 :]

    @staticmethod
    def _image_index(session: list[str]) -> int:
        return next(i for i, arg in enumerate(session) if not arg.startswith("-"))

    def sidecar(self, name: str) -> list[str] | None:
        """The docker run call that started a sidecar, if any."""
        for call in self.calls:
            if call[0] == "run" and f"--name={name}" in call:
                return call
        return None


def mounted_copy(sidecar: list[str], target: str) -> Path:
    """The file of the host a proxy was given to read at target: a copy
    kept with the launcher's records, see shared_proxy.py."""
    suffix = f":{target}:ro,z"
    [mount] = [arg for arg in sidecar if arg.endswith(suffix)]
    return Path(mount.removeprefix("--volume=").removesuffix(suffix))


# A launcher that is gone, by a process id past those the system gives
GONE = Launcher(2**22 + 1, "1")


def made_for(
    session: str,
    filtered: bool = False,
    socket: settings.SocketAccess = settings.SocketAccess.OFF,
    launcher: Launcher = GONE,
) -> tuple[str, str]:
    """The name and the label of the network a launcher made for a
    session, one that is gone unless told."""
    made = networks.SessionNetwork(session, filtered, socket, launcher)
    return made.name, made.label


def networks_env(
    *listed: tuple[str, str, str], made: Sequence[str] = ()
) -> dict[str, str]:
    """What has the fake docker list networks, each by its name, its label
    (empty for none) and the containers on it, until it is removed. Those
    made are there once the launcher has made them, the others from the
    start: docker refuses to make one of those again."""
    fake = {
        name: {"label": label, "on": on, "made": name in made}
        for name, label, on in listed
    }
    return {"FAKE_NETWORKS": json.dumps(fake)}


# What only Linux has, and what Docker Desktop on macOS does not do
reads_proc = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
mounts_host_sockets = pytest.mark.skipif(
    sys.platform == "darwin", reason="no socket of the host mounts there"
)
# Root lists and enters a directory whatever its mode says
closed_to_its_owner = pytest.mark.skipif(
    os.getuid() == 0, reason="no directory is closed to root"
)
# gVisor runs on Linux only, and its sink connects to a Unix socket of
# SOCK_SEQPACKET, which macOS does not have
gvisor_socket = pytest.mark.skipif(
    sys.platform != "linux", reason="no SOCK_SEQPACKET Unix socket"
)


def _run_in_place(
    command: list[str], environment: dict[str, str], cwd: Path | None
) -> NoReturn:
    """Become the command, in the child of a fork. What fails is said and
    the child ends: it is a copy of the worker that forked it, which would
    otherwise go on running the checks there, at the terminal of one."""
    try:
        if cwd:
            os.chdir(cwd)
        os.execve(command[0], command, environment)
    except OSError as problem:
        with contextlib.suppress(OSError):
            os.write(2, f"cannot run {command[0]}: {problem}\n".encode())
    finally:
        os._exit(127)


class Terminal:
    """A command run at a terminal of its own, typed to and read from
    until it is closed, as contextlib.closing does. All it reads has to
    come within the patience."""

    def __init__(
        self,
        command: list[str],
        environment: dict[str, str],
        patience: float,
        cwd: Path | None = None,
    ):
        self.seen = b""
        self._deadline = time.monotonic() + patience
        self._child, self._terminal = pty.fork()
        if self._child == 0:
            _run_in_place(command, environment, cwd)

    def close(self) -> None:
        """End the command and give up its terminal."""
        with contextlib.suppress(OSError):
            os.kill(self._child, signal.SIGKILL)
        # Closed before the wait: on macOS a process does not end while
        # what it wrote to its terminal is yet to be read
        os.close(self._terminal)
        os.waitpid(self._child, 0)

    @property
    def text(self) -> str:
        """What was written in all, its line breaks as in a file."""
        return self.seen.decode(errors="replace").replace("\r\n", "\n")

    def type(self, text: str) -> None:
        """Type text at the terminal. A command that has left it takes
        none, which fails the write on macOS: what it wrote by then is
        said instead, as read_until says it, for why it left."""
        try:
            os.write(self._terminal, text.encode())
        except OSError as problem:
            self.read_to_the_end()
            raise AssertionError(
                f"left before {text!r} was typed: {self.seen!r}"
            ) from problem

    def read_until(self, wanted: str | tuple[str, ...], start: int = 0) -> int:
        """Read until something is written after a place, the first of
        several when it can be one or the other. The place after it, or
        what AssertionError says was written instead."""
        either = (wanted,) if isinstance(wanted, str) else wanted
        while True:
            found = [
                (at, at + len(one))
                for one in either
                if (at := self.seen.find(one.encode(), start)) >= 0
            ]
            if found:
                return min(found)[1]
            if not self._read():
                raise AssertionError(f"never wrote {wanted!r}: {self.seen!r}")

    def read_to_the_end(self) -> None:
        """Read until the command leaves its terminal."""
        while self._read():
            pass

    def read_for(self, seconds: float) -> None:
        """Read what comes for so long, as a terminal does while its user
        waits to type: a command that writes is never held in a write
        for want of a reader when a key comes. A terminal of Linux holds
        some 12 kB unread, and a Ctrl-C typed then has the kernel drop
        what is on its way and wake no writer, which then waits for
        good. Not past the patience, nor once the command has left."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0:
            if not self._read(left):
                return

    def _read(self, within: float = 0.2) -> bool:
        """Read what is there within a moment. Not when the command has
        left or the patience is over."""
        if time.monotonic() > self._deadline:
            return False
        if select.select([self._terminal], [], [], within)[0]:
            # A terminal its command has left fails the read on Linux
            # and reads as empty on macOS
            try:
                chunk = os.read(self._terminal, 65536)
            except OSError:
                return False
            if not chunk:
                return False
            self.seen += chunk
        return True


class LauncherTest:
    """A check that runs the launcher, in a home and a project of its own."""

    @pytest.fixture(autouse=True)
    def sandbox(
        self, monkeypatch: pytest.MonkeyPatch, cleanup: contextlib.ExitStack
    ) -> None:
        # For what a check undoes when it is over, see conftest.py
        self.cleanup = cleanup
        # Not pytest's tmp_path: that is named after the check, and the
        # words of a name are found in what the launcher says of a path,
        # and it is too long for the path of a socket. In /tmp, not the
        # temporary directory of macOS, whose path is too long for one
        # too. Resolved, on macOS /tmp sits behind a symlink.
        temp = cleanup.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
        self.work = Path(temp).resolve()
        self.home = self.work / "home"
        self.project = self.home / "proj"
        # Where the launcher keeps its own records
        self.state = self.home / ".local" / "state" / "claude-airlock"
        # The same as the launcher finds it, for the checks that call the
        # package directly
        self.host = settings.Host(
            str(self.home),
            str(self.project),
            str(self.home / ".config"),
            str(self.home / ".local" / "state"),
        )
        # The ~/.claude of the sandboxed sessions
        self.base = self.state / "home"
        # Where Claude Code keeps the transcripts of the project
        name = re.sub(r"[^A-Za-z0-9]", "-", str(self.project))
        self.transcripts = self.home / ".claude" / "projects" / name
        for directory in (
            self.home / ".claude" / "hooks",
            self.home / ".claude" / "skills",
            self.home / ".claude" / "agents",
            self.project / ".git" / "hooks",
            self.home / "ref",
            self.work / "bin",
            self.work / "out",
        ):
            directory.mkdir(parents=True)
        (self.home / ".claude" / "settings.json").write_text("{}\n")
        (self.home / ".claude" / "CLAUDE.md").write_text("# Rules\n")
        (self.project / ".git" / "config").write_text("[core]\n\tbare = false\n")
        for name in (".env", ".env.example", ".netrc", "key.pem"):
            (self.project / name).touch()
        fake = self.work / "bin" / "docker"
        fake.write_text(FAKE_DOCKER)
        fake.chmod(0o755)
        # The checks that call the package directly reach the fake too, never
        # the docker of the machine the tests run on
        self._path = os.environ["PATH"]
        for name, value in self.fake_docker_env().items():
            monkeypatch.setenv(name, value)

    def fake_docker_env(self) -> dict[str, str]:
        """What a launch here runs with for its docker to be the fake.
        Without the dashboard, which every session would start in the
        background, with calls of its own among those a check reads: see
        test_dashboard_sidecar.py for it."""
        return {
            **MEASURED,
            "PATH": f"{self.work / 'bin'}{os.pathsep}{self._path}",
            "FAKE_LOG": str(self.work / "log"),
            "FAKE_OUT": str(self.work / "out"),
            "FAKE_KNOWN": FAKE_KNOWN,
            "CLAUDE_AIRLOCK_DASHBOARD": "0",
        }

    def calls(self) -> list[list[str]]:
        log = self.work / "log"
        if not log.exists():
            return []
        # Under the lock the fake writes it with, see write_down of fake_docker.py
        with open(log) as calls:
            fcntl.flock(calls, fcntl.LOCK_SH)
            return [json.loads(line) for line in calls.read().splitlines()]

    def launch(
        self, *args: str, cwd: str | Path | None = None, session: str = "", **env: str
    ):
        """Run the launcher. Keyword arguments are its environment. Without
        the network capture and the record of processes unless asked for,
        which are on by default and would give every session here its
        sidecars, and without line mode, which would run claude with the
        arguments of a chat in place of those it was given."""
        environment = {
            **self.fake_docker_env(),
            "HOME": str(self.home),
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_PROC_LOG": "0",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            **FOLDS_CASE,
            **env,
        }
        if session:
            environment["FAKE_SESSION"] = session
        made = self.views_made()
        started = environment["CLAUDE_AIRLOCK_DASHBOARD"] != "0"
        process = subprocess.run(
            [*(UNHURRIED if started else LAUNCH), *args],
            cwd=cwd or self.project,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        if environment["CLAUDE_AIRLOCK_DASHBOARD"] == "1" and process.returncode == 0:
            # The maker of the views the session started outlives it, see
            # dashboard/host/maker.py: what it writes in this home is waited
            # for
            deadline = time.monotonic() + 60
            while self.views_made() == made:
                assert time.monotonic() < deadline, (
                    f"the views were never made, the launcher said: {process.stderr}"
                )
                time.sleep(0.01)
        return Result(process, self.calls())

    def launch_anew(self, *args: str, **options: Any) -> Result:
        """Launch with nothing noted of the launches before it, for a check
        that looks at the session of more than one."""
        self.forget_calls()
        return self.launch(*args, **options)

    def forget_calls(self) -> None:
        """Let go of what the fake docker was called with so far, see calls."""
        (self.work / "log").unlink(missing_ok=True)

    def views_made(self) -> int:
        """How many makers of the views of the conversations were over in
        this home so far, by what their logs say."""
        logs = Path(self.host.state.views_dir).glob(f"*{maker_start.LOG_SUFFIX}")
        return sum(log.read_text().count(maker_start.OVER) for log in logs)

    def write_transcript(self, session: str, entries: list[dict]) -> Path:
        """Leave a transcript the way Claude Code does, a line per entry."""
        self.transcripts.mkdir(parents=True, exist_ok=True)
        file = self.transcripts / f"{session}.jsonl"
        file.write_text("\n".join(map(json.dumps, entries)) + "\n")
        return file

    def keep_copy(self, transcript: Path) -> Path:
        """Leave the launcher's copy of a transcript as it is now, all of
        it copied. The copy."""
        copy = copy_path(self.host, transcript)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(transcript.read_bytes())
        return copy

    def write_prompts(self, start: float, end: float) -> Path:
        """Leave a transcript, 0a, whose trace takes the latest session
        recorded: a prompt at its start, and one at its end, see
        until_recorded."""
        return self.write_transcript("0a", prompts_at(start, self.until_recorded(end)))

    def until_recorded(self, at: float) -> float:
        """The time a transcript that starts as a check does runs to for
        its trace to take the latest session recorded: at, or that
        session's end as its record has it where that is later. A trace
        takes the sessions its transcript's span meets, and on a slow
        machine a launch starts some seconds past the start of the check."""
        ends = [
            session.end
            for session in records.read_traced_sessions(self.host)
            if session.end is not None
        ]
        return max(at, *ends[-1:])

    def write_config(self, *lines: str) -> None:
        directory = self.home / ".config" / "claude-airlock"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "config").write_text("\n".join(lines) + "\n")

    def assert_refused(self, result: Result, message: str) -> None:
        assert result.status != 0
        assert message in result.stderr
        assert [c for c in result.calls if c[0] == "run"] == []
