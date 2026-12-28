"""Running docker commands, and spelling their options."""

from __future__ import annotations

import csv
import errno
import itertools
import os
import re
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from enum import Enum
from typing import IO, Any

from .errors import Fatal
from .events import flat
from .files import NOWHERE, json_object
from .notice import warn
from .paths import project_slug
from .programs import DOCKER, program

NOT_FOUND = "docker was not found on PATH"
NOT_RUNNABLE = "docker on PATH cannot be run, it is not executable"
# The seconds a docker command is given to end: a daemon that hangs must
# not hold the launcher, least of all once a session is over and what it
# left behind is yet to be checked. Longer for what may have an image
# fetched first, the sidecars and what is run to read a volume. What
# runs for as long as it has to, a session or a build, is given none.
DOCKER_SECONDS = 60.0
SLOW_SECONDS = 900.0
SLOW_COMMANDS = frozenset(("run", "pull", "rmi"))
# What a command that did not end in its time is said to have ended
# with, as timeout(1) has it
TIMED_OUT = 124
# No more of what docker said of why a command failed is passed on than
# this many characters of its last line, see _refusal
MOST_WHY = 300
# What docker ends its word of why a command failed with that says no
# more of it: the command's usage, from its first line on, and where to
# read more of it
USAGE = "Usage:"
USAGE_HINT = re.compile(r"(See|Run) 'docker [^']*--help'")
# For a command given the time of its kind, see patience
ITS_KIND = -1.0
# What a thread holds for the docker commands it runs: the seconds it
# gives them while it holds a patience of its own (see patient), and where
# what they say of an error goes in place of the launcher's own error
# output (see errors_in)
_held = threading.local()
# What every container the launcher starts is confined by: no capability
# but those it is given back by name, and nothing it runs gains what it
# was not started with
DROP_CAPABILITIES = "--cap-drop=ALL"
NO_NEW_PRIVILEGES = "--security-opt=no-new-privileges"
# A container's id as docker gives it whole: never an option, never a name
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")


def unstartable(problem: OSError, args: Sequence[str]) -> Fatal:
    """What is said of a docker command that could not be started, as
    the one line it is: docker missing, there and not to be run, or
    given more than the system takes, which a session can have brought
    about with the files and directories that are each mounted (see
    hidden_files of sandbox/mounts/hidden.py and history_args of
    sandbox/mounts/history.py)."""
    if isinstance(problem, FileNotFoundError):
        return Fatal(NOT_FOUND)
    if isinstance(problem, PermissionError):
        return Fatal(NOT_RUNNABLE)
    if problem.errno == errno.E2BIG:
        size = sum(len(os.fsencode(arg)) + 1 for arg in args)
        targets = [_target_of(arg) for arg in args]
        mounted = [target for target in targets if target is not None]
        return Fatal(
            f"docker {' '.join(args[:1])} cannot be started, it is given more"
            f" than the system takes: {len(args)} arguments of"
            f" {size // 1024} kB, {len(mounted)} of them mounts"
            + _most_mounted(mounted)
        )
    return Fatal(f"docker {' '.join(args[:1])} cannot be started: {problem.strerror}")


def _target_of(arg: str) -> str | None:
    """Where a mount of docker run goes, none for an argument that is no
    mount: the second part of a --volume, the target of a --mount."""
    if arg.startswith("--volume="):
        parts = arg.removeprefix("--volume=").split(":")
        return parts[1] if len(parts) > 1 else parts[0]
    if arg.startswith("--mount="):
        # Its fields as CSV writes them, see _long_mount_arg
        for option in next(csv.reader([arg.removeprefix("--mount=")]), []):
            name, _, value = option.partition("=")
            if name in ("target", "destination", "dst"):
                return value
    return None


def _most_mounted(targets: list[str]) -> str:
    """Where most of the mounts go, and how many: the directory they are
    in, for a launch given more than the system takes to say where it
    is to be looked for. Empty without any."""
    if not targets:
        return ""
    within = Counter(os.path.dirname(target) for target in targets)
    directory, count = within.most_common(1)[0]
    longest = max(targets, key=len)
    return f", {count} of them in {flat(directory)}, the longest {flat(longest)[:200]}"


def refuse_past_most(count: int, most: int, what: str) -> None:
    """Fatal for more of a kind of mount than most: each is an argument
    of docker run, which the system takes only so many of, and what each
    is for is a session's to make any number of. Said with what they are
    for, and where: whoever asks gives the paths in what flat, a session
    names them, and a line break in a name would start a line of its own
    (see flat)."""
    if count > most:
        raise Fatal(
            f"more than {most} {what}: more than can each be mounted, a"
            " session may have made them"
        )


def patience(args: tuple[str, ...]) -> float:
    """The seconds a docker command is given, by what it does, or by the
    patience the thread that runs it holds, see patient."""
    held: float | None = getattr(_held, "seconds", None)
    if held is not None:
        return held
    return SLOW_SECONDS if args[:1] and args[0] in SLOW_COMMANDS else DOCKER_SECONDS


@contextmanager
def patient(seconds: float) -> Iterator[None]:
    """Give each docker command this thread runs meanwhile so many seconds
    in place of the time of its kind, and leave one that does not end in
    them for whoever asked to say: what reads through docker at every
    look, on the thread a chat listens to claude on, says itself what it
    could not read, and a line written from there would go under the
    prompt (see NetworkFollower of follow_network.py)."""
    before = getattr(_held, "seconds", None)
    _held.seconds = seconds
    try:
        yield
    finally:
        _held.seconds = before


@contextmanager
def errors_in(log: IO[str]) -> Iterator[None]:
    """Give each docker command this thread runs meanwhile a log as its
    error output, where it would have the launcher's own, and write there
    of one that does not end in its time, each still given the time of
    its kind: for a thread that works behind a session, whose terminal
    the launcher's error output is. What docker says as it fetches an
    image or refuses a container would be written into Claude's screen
    (see _bring_up of dashboard/host/sidecar.py)."""
    before = getattr(_held, "errors", None)
    _held.errors = log
    try:
        yield
    finally:
        _held.errors = before


def _late(args: tuple[str, ...], seconds: float | None) -> None:
    """Say of a docker command that it did not end in its time: in the
    log of a thread that holds one (see errors_in), to the user unless
    the thread holds a patience (see patient)."""
    late = (
        f"docker {' '.join(args[:2])} did not end within {seconds:.0f} seconds,"
        " it is taken to have failed: is the daemon answering?"
    )
    log: IO[str] | None = getattr(_held, "errors", None)
    if log is not None:
        with suppress(OSError, ValueError):
            log.write(late + "\n")
            log.flush()
    elif getattr(_held, "seconds", None) is None:
        warn(late)


def docker(
    *args: str,
    stdout: int | IO | None = None,
    stderr: int | IO | None = None,
    text: bool = True,
    timeout: float | None = ITS_KIND,
    foreground: bool = False,
) -> subprocess.CompletedProcess:
    """Run a docker command, its output going where stdout and stderr say
    (the launcher's own by default, its errors to the log of a thread
    that holds one, see errors_in), read as text unless told not to. It
    is given the time of its kind to end (see patience), another when
    told, or with None as long as it takes. One that does not end in its
    time is ended and said to have failed, with TIMED_OUT: whoever asked
    goes on as after any docker command that failed. One that cannot be
    started is Fatal, see unstartable.

    In a session of its own, unless told it is in the foreground, as the
    session's docker run and a build are, which Ctrl-C is for. Ctrl-C at
    the terminal is a SIGINT to the launcher's whole process group, which
    the launcher holds while it has a session (see interrupts_held of
    sandbox/ending.py): it must not end what is asked of docker
    meanwhile, a look of a recorder as a chat's turn is interrupted, or
    whether the container is gone as what a session left behind is
    checked. Where Ctrl-C is not held, the launcher ends on it, and
    subprocess.run ends the command with it. A session and not a process
    group alone: one in the background of the terminal is stopped when it
    writes there, under stty tostop."""
    seconds = patience(args) if timeout == ITS_KIND else timeout
    if stderr is None:
        stderr = getattr(_held, "errors", None)
    try:
        return subprocess.run(
            [program(DOCKER), *args],
            stdout=stdout,
            stderr=stderr,
            text=text,
            errors="replace" if text else None,
            check=False,
            timeout=seconds,
            start_new_session=not foreground,
        )
    except OSError as problem:
        raise unstartable(problem, args) from None
    except subprocess.TimeoutExpired:
        _late(args, seconds)
        return subprocess.CompletedProcess(
            [program(DOCKER), *args],
            TIMED_OUT,
            "" if text else b"",
            "" if text else b"",
        )


def docker_popen(*args: str, **options: Any) -> subprocess.Popen:
    """Start a docker command and leave it running, with the options of
    subprocess.Popen. Raises OSError when it cannot be started,
    FileNotFoundError when docker is not on PATH, see unstartable for
    what to say of it."""
    return subprocess.Popen([program(DOCKER), *args], **options)


# How long a follow that ended before it was closed is waited after before
# it is started again, see Follow: what came meanwhile is read then, from
# the time of its last line. Twice as long after each one that did not come
# up, no longer than FOLLOW_AGAIN_MOST
FOLLOW_AGAIN_AFTER = 5.0
FOLLOW_AGAIN_MOST = 60.0
# A follow that ran for so long came up, as did one that gave a line or
# ended well: what it read is not to be read again
FOLLOW_UP_FOR = 5.0
# How long a follow is given to end once it is told to, and once killed
FOLLOW_ENDS_IN = 2.0


def end_process(process: subprocess.Popen) -> None:
    """End a process, killed when it does not end when it is told to."""
    with suppress(OSError):
        process.terminate()
    try:
        process.wait(FOLLOW_ENDS_IN)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            process.kill()
        with suppress(subprocess.TimeoutExpired):
            process.wait(FOLLOW_ENDS_IN)


class Follow:
    """A docker command that follows what docker says for as long as a
    session runs (docker events, docker logs --follow), each line given to
    take as it comes, in the thread that runs it, see run.

    In a session of its own: Ctrl-C at the terminal is a SIGINT to the
    launcher's whole process group, which is how a chat interrupts a turn
    (see chat/pipe.py), and must not end what listens to the session as
    well. One that ends before it is closed all the same (killed, its
    daemon restarted, the container it follows replaced by another of the
    name) is started again a while later, from just after the time of the
    last line it gave: docker gives what it still holds from then on.
    Once it is closed, what the last follow may not have read is read
    once more, up to then: lost says from when nothing was read when that
    fails, and why."""

    def __init__(
        self,
        command: Callable[[str, str], list[str]],
        take: Callable[[str], int | None],
        since: int | None = None,
        stderr: int = subprocess.DEVNULL,
    ) -> None:
        """command gives the arguments of docker for the time to read
        from and the time to read up to, as --since and --until take them:
        none to read from now, none to follow. take is given each line,
        and gives its time, in nanoseconds since the epoch, none when it
        has none. since is when to read from first, now when none."""
        self._command = command
        self._take = take
        self._stderr = stderr
        # From just after the time of the last line, else from when the
        # first follow began, as docker's clock has it
        self._since = since
        self._process: subprocess.Popen | None = None
        # How many follows were started, and of the last: when it began,
        # and whether it gave a line
        self._follows = 0
        self._began = 0.0
        self._came = False
        # Held to start a follow and to close: none is started once it is
        # closed, nobody would end it
        self._starting = threading.Lock()
        self._closed = threading.Event()
        # Set while no follow's lines are being read
        self._idle = threading.Event()
        self._idle.set()
        # Until when what docker said was read, by the launcher's clock:
        # the end of the last follow that came up
        self._read_until = time.time()
        # Why the first follow could not be started, empty when it was
        self.unstarted = ""
        # From when what docker said could not be read, and why, once it
        # is closed. None when all of it was
        self.lost: tuple[float, str] | None = None

    @property
    def _up(self) -> bool:
        """Whether the follow that runs or ran last came up: it gave a
        line, or ran for FOLLOW_UP_FOR."""
        return self._came or time.monotonic() - self._began >= FOLLOW_UP_FOR

    def begin(self) -> bool:
        """Start the first follow, for run to read: before a session
        starts, so as to miss nothing of it. Whether it could be."""
        return self._start() is not None

    def run(self) -> None:
        """Follow until closed, from the follow begin started or a first
        of its own, starting again one that ends before: after
        FOLLOW_AGAIN_AFTER, twice that after each one that did not come
        up. Returns once it is closed, or docker cannot be started."""
        wait = FOLLOW_AGAIN_AFTER
        process = self._process or self._start()
        while process is not None:
            try:
                self._read(process)
            finally:
                self._idle.set()
            if self._closed.is_set():
                return
            if self._up or process.returncode == 0:
                self._read_until = time.time()
                wait = FOLLOW_AGAIN_AFTER
            else:
                wait = min(wait * 2, FOLLOW_AGAIN_MOST)
            if self._closed.wait(wait):
                return
            process = self._start()

    def close(self, grace: float = 0.0) -> None:
        """Stop following. A follow that is running is given grace seconds
        to read what docker said last, then ended: the first, or one that
        came up, read all there was. Otherwise what docker said from just
        after the last line up to now is read once more: of a follow that
        ended before, whatever came since, of one started again that may
        not have read it yet, what came before. lost says what could not
        be."""
        process = self._process
        if grace and process is not None and process.poll() is None:
            time.sleep(grace)
        with self._starting:
            self._closed.set()
            process = self._process
        if process is None:
            return
        # Judged before it is ended, which can take a while
        read_all = process.poll() is None and (self._up or self._follows == 1)
        if process.poll() is None:
            end_process(process)
        # What the follow left to read is read first
        self._idle.wait(FOLLOW_AGAIN_MOST)
        if not read_all:
            self._read_up_to_now()

    def _start(self) -> subprocess.Popen | None:
        """Start a follow, none once closed or when docker cannot be."""
        with self._starting:
            if self._closed.is_set():
                return None
            began = time.time_ns()
            since = "" if self._since is None else nanoseconds_arg(self._since)
            try:
                process = self._popen(self._command(since, ""))
            except OSError as problem:
                if self._since is None:
                    self.unstarted = problem.strerror or str(problem)
                return None
            if self._since is None:
                self._since = began
            self._process = process
            self._follows += 1
            self._began, self._came = time.monotonic(), False
            self._idle.clear()
            return process

    def _popen(self, args: list[str]) -> subprocess.Popen:
        """Start docker as a follow is, see Follow."""
        return docker_popen(
            *args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            errors="replace",
            start_new_session=True,
        )

    def _read(self, process: subprocess.Popen) -> None:
        """Take the lines of a follow until it ends."""
        with process:
            for line in process.stdout or ():
                self._came = True
                when = self._take(line)
                if when is not None:
                    self._since = when + 1

    def _read_up_to_now(self) -> None:
        """Read what docker said from just after the last line up to now,
        once, see close. lost says from when nothing was read when that
        cannot be done, and why."""
        if self._since is None:
            return
        until = nanoseconds_arg(time.time_ns())
        try:
            process = self._popen(self._command(nanoseconds_arg(self._since), until))
        except OSError as problem:
            self.lost = (self._read_until, problem.strerror or str(problem))
            return
        try:
            said, _ = process.communicate(timeout=DOCKER_SECONDS)
        except subprocess.TimeoutExpired:
            end_process(process)
            why = f"docker did not answer within {DOCKER_SECONDS:.0f} seconds"
            self.lost = (self._read_until, why)
            return
        if process.returncode != 0:
            why = f"docker ended with status {process.returncode}"
            self.lost = (self._read_until, why)
            return
        for line in (said or "").splitlines(keepends=True):
            self._take(line)


def exec_args(container: str, command: str, *, stdin: bool = False) -> list[str]:
    """The arguments of docker that run a bash command in a container,
    given the launcher's stdin when told."""
    return ["exec", *(["-i"] if stdin else []), container, "bash", "-c", command]


def docker_ok(*args: str) -> bool:
    """Whether a docker command succeeds, without showing its output: for
    a command whose failure is an answer, or is said by what it leaves
    undone. Where the launcher says it failed, see docker_refused."""
    quiet = subprocess.DEVNULL
    return docker(*args, stdout=quiet, stderr=quiet).returncode == 0


def _refusal(ran: subprocess.CompletedProcess) -> str:
    """Why a docker command that failed did, in docker's words, of one run
    with its error output piped: the last line of that output with
    something on it, but for the usage it adds (see USAGE), on one line
    and no longer than MOST_WHY. Where it said nothing, that it did not
    end in its time, or the status it ended with."""
    lines = itertools.takewhile(
        lambda line: not line.startswith(USAGE), (ran.stderr or "").splitlines()
    )
    said = [
        line for line in map(str.strip, lines) if line and not USAGE_HINT.match(line)
    ]
    if said:
        return flat(said[-1])[:MOST_WHY]
    if ran.returncode == TIMED_OUT:
        return "docker did not end in its time"
    return f"docker said nothing, it ended with status {ran.returncode}"


def docker_refused(*args: str) -> str | None:
    """Run a docker command, its output dropped: none once it succeeds,
    why it failed when it does, see _refusal."""
    ran = docker(*args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return None if ran.returncode == 0 else _refusal(ran)


def docker_output(*args: str) -> str:
    """Stdout of a docker command, empty when it fails."""
    return docker(*args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


@dataclass(frozen=True)
class Answer:
    """What a docker command answered, None when it failed, and then why,
    see _refusal."""

    said: str | None
    why: str = ""


def docker_asked(*args: str) -> Answer:
    """Stdout of a docker command, or why it failed, see Answer."""
    ran = docker(*args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return Answer(ran.stdout) if ran.returncode == 0 else Answer(None, _refusal(ran))


def docker_answer(*args: str) -> str | None:
    """Stdout of a docker command, None when it fails: not the same as
    an answer that is empty, of a listing that has nothing in it. Where
    the launcher says it failed, see docker_asked."""
    return docker_asked(*args).said


def running_containers() -> set[str]:
    """The names of the containers that are running now."""
    return set(docker_output("ps", "--format={{.Names}}").split())


def container_running(name: str) -> bool:
    """Whether a container of that name is there and running."""
    state = docker_output("container", "inspect", "--format={{.State.Running}}", name)
    return state.strip() == "true"


# A time as docker writes it (RFC 3339, to the nanosecond, in UTC as a rule)
_DOCKER_TIME = re.compile(
    r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)"
)
_NANOSECONDS = 10**9


def docker_nanoseconds(said: object) -> int | None:
    """A time as docker writes it, as nanoseconds since the epoch, all of
    them: a float has not the room. None for anything else, and for one at
    or before the epoch, which is how docker says that something has not
    happened (0001-01-01T00:00:00Z, of a container that never ended)."""
    found = _DOCKER_TIME.fullmatch(said.strip()) if isinstance(said, str) else None
    if found is None:
        return None
    year, month, day, hour, minute, second = (int(part) for part in found.groups()[:6])
    zone = found[8]
    if zone == "Z":
        offset = UTC
    else:
        sign = -1 if zone[0] == "-" else 1
        hours, minutes = int(zone[1:3]), int(zone[4:6])
        offset = timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        when = datetime(year, month, day, hour, minute, second, tzinfo=offset)
        seconds = int(when.timestamp())
    except (ValueError, OverflowError):
        return None
    nanoseconds = seconds * _NANOSECONDS + int((found[7] or "").ljust(9, "0"))
    return nanoseconds if nanoseconds > 0 else None


def docker_time(said: object) -> float | None:
    """A time as docker writes it, as seconds since the epoch, see
    docker_nanoseconds."""
    nanoseconds = docker_nanoseconds(said)
    return None if nanoseconds is None else nanoseconds / _NANOSECONDS


# The signals a status past 128 tells of, by their numbers on Linux, where
# containers run: those of the launcher's own system can differ (macOS)
_LINUX_SIGNALS = {
    1: "SIGHUP",
    2: "SIGINT",
    6: "SIGABRT",
    7: "SIGBUS",
    9: "SIGKILL",
    11: "SIGSEGV",
    13: "SIGPIPE",
    15: "SIGTERM",
}


def nanoseconds_arg(nanoseconds: int) -> str:
    """A time as --since and --until take it, to the nanosecond."""
    return f"{nanoseconds // _NANOSECONDS}.{nanoseconds % _NANOSECONDS:09d}"


@dataclass(frozen=True)
class ContainerState:
    """How a container is, as docker says: whether it runs, and of one that
    ended, its status, whether it was ended for want of memory, what
    docker says went wrong, and when it ended. That is None where docker
    gave no time that holds up, as of one that never ran."""

    running: bool
    status: int
    out_of_memory: bool
    error: str
    finished: float | None

    @property
    def how(self) -> str:
        """How it ended, in a few words: its status, with the signal that
        ended it, or that it ran out of memory, and what docker said."""
        if self.out_of_memory:
            how = "out of memory"
        else:
            how = f"status {self.status}"
            ended_by = _LINUX_SIGNALS.get(self.status - 128)
            how += f" ({ended_by})" if ended_by else ""
        return f"{how}: {flat(self.error)[:100]}" if self.error else how


def container_state(name: str) -> ContainerState | None:
    """How a container is, see ContainerState. None when docker did not
    answer (a daemon that is down, a container that is not there) or said
    what does not hold up: not the same as one that runs."""
    said = docker_answer("container", "inspect", "--format={{json .State}}", name)
    state = json_object(said or "")
    if state is None:
        return None
    running, status = state.get("Running"), state.get("ExitCode")
    out_of_memory, error = state.get("OOMKilled"), state.get("Error", "")
    if not (
        isinstance(running, bool)
        and isinstance(status, int)
        and not isinstance(status, bool)
        and isinstance(out_of_memory, bool)
        and isinstance(error, str)
    ):
        return None
    finished = docker_time(state.get("FinishedAt"))
    return ContainerState(running, status, out_of_memory, error, finished)


def container_gone(name: str) -> bool:
    """Whether no container of that name is there any more, running or
    not: only when docker answers and does not list it. Not when it does
    not answer, or fails, a daemon that is down or being restarted says
    nothing of the containers it will have again. Asked as a list and
    not with inspect, which fails alike for a container that is gone and
    for a daemon that cannot be reached."""
    asked = docker(
        *("ps", "--all", f"--filter=name={name}", "--format={{.Names}}"),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    # The filter takes every name that has this one in it
    return asked.returncode == 0 and name not in asked.stdout.split()


def docker_bytes(*args: str) -> bytes | None:
    """Stdout of a docker command as the bytes they are, None when it
    fails."""
    ran = docker(*args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=False)
    return ran.stdout if ran.returncode == 0 else None


def container_label(container: str, label: str) -> str:
    """A label of a container, empty without the one or the other."""
    said = docker_output(
        "container",
        "inspect",
        f'--format={{{{index .Config.Labels "{label}"}}}}',
        container,
    )
    return said.strip()


def container_id(container: str) -> str:
    """The id of a container, empty when docker does not say. Unlike its
    name, which is the next container's to take once it is gone, docker
    gives an id to no other container, ever."""
    said = docker_output("container", "inspect", "--format={{.Id}}", container).strip()
    return said if CONTAINER_ID.fullmatch(said) else ""


def docker_must(*args: str) -> None:
    """Run a docker command the session cannot do without. Its stdout (an
    id) is dropped, its own error message says what went wrong."""
    if docker(*args, stdout=subprocess.DEVNULL).returncode != 0:
        raise Fatal(f"docker {' '.join(args[:2])} failed")


def env_arg(name: str, value: object = None) -> str:
    """Set a variable in the container, or with no value pass the launcher's
    own through."""
    return f"--env={name}" if value is None else f"--env={name}={value}"


# What is said of a path that has a colon, see volume_takes
NO_COLON = "docker takes no path with a colon"


def volume_takes(path: str) -> bool:
    """Whether a path can be spelt in a --volume, which tells its parts
    apart by colons: not one that has a colon, docker would take a part
    of it for something else."""
    return ":" not in path


def _refuse_unmountable(source: str, target: str, *, daemons: bool = False) -> None:
    """Fatal for a mount docker would take for something else, or make
    in a way that was not meant. The three parts of a --volume are told
    apart by colons, so a path that has one cannot be mounted, see
    volume_takes. A source that is a path and is not there is refused
    too: docker would make a directory of it, owned by root, in the
    place of the file that was meant. Not a path said to be the
    daemon's: one of the machine docker runs in, which is not this one
    under Docker Desktop, and cannot be looked for here. Nothing is
    asked of where a path leads: one of the user's that is no directory
    a session is given goes through HostMounts of sandbox/mounts/withheld.py,
    which asks."""
    for path in (source, target):
        if not volume_takes(path):
            raise Fatal(f"cannot mount {flat(path)}: {NO_COLON}")
    if source.startswith("/") and not daemons and not_there(source):
        raise Fatal(f"cannot mount {flat(source)}: {not_there_said(source)}")


def not_there_said(path: str) -> str:
    """What is said of a path that is not there to be mounted, see
    not_there."""
    if _nowhere(path) == errno.ELOOP:
        return "it leads round in a loop of links, there is nothing to mount"
    if os.path.islink(path):
        return (
            "it is a link to what does not exist, docker would make a directory"
            " where it leads, owned by root"
        )
    return "it does not exist, docker would make a directory of it, owned by root"


def not_there(path: str) -> bool:
    """Whether a path is not there to be mounted: none of that name, nor
    one under a file taken for a directory, or a link that leads to
    either, which docker would make where it leads, nor one that leads
    round in a loop of links (NOWHERE of files.py). Not one that cannot
    be looked into to tell: docker, which can, says what it makes of
    it."""
    return bool(_nowhere(path))


def _nowhere(path: str) -> int:
    """The error of a path that leads nowhere, see not_there, none (0)
    for one that leads somewhere or cannot be told to."""
    try:
        os.stat(path)
    except OSError as problem:
        error = problem.errno or 0
        return error if error in NOWHERE else 0
    return 0


def _refuse_not_utf8(source: str, target: str) -> None:
    """Fatal for a mount whose source or target is not UTF-8, by what is
    not, as the mounts of every container are written, see _volume_arg
    and _long_mount_arg. The docker CLI sends a mount to the daemon as
    JSON, where each byte that is not UTF-8 becomes another character:
    the mount would go from or to a path that is not there, which docker
    makes, and what it was to hide or hold in place at the path that is
    would stay the session's. A session can make such a name above a
    file of secrets in what it is given."""
    for path, where in ((source, ""), (target, "at ")):
        try:
            path.encode()
        except UnicodeEncodeError:
            raise Fatal(
                f"cannot mount {where}{_bytes_shown(path)}: the path is not UTF-8,"
                " which docker changes on its way to the daemon, for the mount to"
                " go elsewhere. A session may have made it so: rename or remove"
                " it for a session to start"
            ) from None


def _bytes_shown(path: str) -> str:
    """A path that is not UTF-8 by its bytes, those that are not UTF-8
    by their number, as it is named on the host. One that holds what no
    name on the host does (half a surrogate pair read from JSON) by the
    numbers of that."""
    try:
        raw = os.fsencode(path)
    except UnicodeEncodeError:
        raw = path.encode(errors="backslashreplace")
    return flat(raw.decode(errors="backslashreplace"))


def _volume_arg(source: str, target: str, options: str) -> str:
    """A --volume of its three parts, but for what is empty of them.
    Fatal for a source or a target that is not UTF-8, see
    _refuse_not_utf8."""
    _refuse_not_utf8(source, target)
    return "--volume=" + ":".join(part for part in (source, target, options) if part)


def mount_arg(
    source: str, target: str, options: str = "", *, daemons: bool = False
) -> str:
    """A bind mount or named volume of a container that is not the
    session, see _refuse_unmountable: the session's are each a Mount,
    see bind. The z option relabels a bind mount so containers can read
    it on SELinux hosts."""
    _refuse_unmountable(source, target, daemons=daemons)
    return _volume_arg(source, target, options)


class Origin(Enum):
    """What a mount of the session goes from, and with it what makes it
    the session's to have: Placed.checked_args of sandbox/mounts/placed.py holds
    each mount to what its origin says, right before docker run."""

    # The project, or a directory mounted next to it, at its own path
    GIVEN = "a directory the session is given"
    # A path in one of those, or in what HostMounts mounted, at its own
    # place there: protected, or held in place
    INSIDE = "a path in what the session is given"
    # A path of the host that HostMounts of sandbox/mounts/withheld.py asked of
    # withheld
    HOST = "a path of the host mounted through HostMounts"
    # Nothing, read-only, over a file
    HIDES = "nothing over a file"
    # The launcher's empty directory, read-only, over a directory
    COVERS = "the empty directory over a directory"
    # A file or a directory of the launcher's that a session is given
    LAUNCHER = "the launcher's own"
    # The socket Docker Desktop gives containers for the SSH agent of its
    # host, see DESKTOP_AGENT
    DAEMON = "the SSH agent of Docker Desktop"
    # The named volume of the project's cache, see cache_volume
    VOLUME = "the volume of the cache"


# Where Docker Desktop on macOS has the host's SSH agent, inside its
# machine: the one path of the daemon's a session is given
DESKTOP_AGENT = "/run/host-services/ssh-auth.sock"
# What a mount of the session can be told, see bind
_OPTIONS = frozenset(("ro", "z"))


@dataclass(frozen=True)
class Mount:
    """A mount of the session, with what it goes from (see Origin), for
    the mounts to be checked as one before docker run is given them (see
    arg)."""

    source: str
    target: str
    origin: Origin
    read_only: bool = False
    # Relabelled so containers can read it on SELinux hosts
    relabel: bool = True
    # Written the long way, see _long_mount_arg
    long: bool = False

    @property
    def arg(self) -> str:
        """The mount as docker run is given it."""
        if self.long:
            return _long_mount_arg(self.source, self.target, self.read_only)
        options = [
            *(["ro"] if self.read_only else []),
            *(["z"] if self.relabel else []),
        ]
        return _volume_arg(self.source, self.target, ",".join(options))


# An option of docker run of the session: a mount, or anything else as it
# is spelt, which is never a mount, see Placed.checked_args of
# sandbox/mounts/placed.py
type RunArg = str | Mount


def rendered(args: Iterable[RunArg]) -> list[str]:
    """Options of docker run as it is given them. For the session's once
    their mounts are checked, see Placed.checked_args of
    sandbox/mounts/placed.py."""
    return [arg.arg if isinstance(arg, Mount) else arg for arg in args]


def bind(source: str, target: str, origin: Origin, options: str = "") -> Mount:
    """A mount of the session, a bind mount or a named volume, read-only
    when the options say ro, relabelled when they say z. Fatal for what
    cannot be mounted, see _refuse_unmountable, of a source that is no
    path of the daemon's."""
    said = [option for option in options.split(",") if option]
    unknown = set(said) - _OPTIONS
    if unknown:
        raise ValueError(f"options a mount does not take: {sorted(unknown)}")
    _refuse_unmountable(source, target, daemons=origin is Origin.DAEMON)
    return Mount(source, target, origin, read_only="ro" in said, relabel="z" in said)


def hiding(path: str) -> Mount:
    """Nothing mounted over a file, read-only: it reads as empty in the
    container. A path with a colon the long way, see _over."""
    return _over("/dev/null", path, Origin.HIDES, "ro")


def covering(empty: str, path: str) -> Mount:
    """An empty directory mounted over one, read-only: it holds nothing
    in the container. A path with a colon the long way, see _over."""
    return _over(empty, path, Origin.COVERS, "ro,z")


def standing_in(empty: str, path: str) -> Mount:
    """An empty file or directory of the launcher's own mounted over a
    path, read-only, in the place of what a session is not given there
    (see stand_in of sandbox/mounts/home.py). A path with a colon the
    long way, see _over."""
    return _over(empty, path, Origin.LAUNCHER, "ro,z")


def _over(source: str, path: str, origin: Origin, options: str) -> Mount:
    """Something that says nothing mounted over a path, read-only, as
    the options have it. A path with a colon is mounted the long way,
    see _long_mount_arg: a session can make a file of such a name, or
    write the name of what stands in for one, and a path that could not
    be mounted over would have every later launch refuse to start."""
    if volume_takes(path):
        return bind(source, path, origin, options)
    _refuse_misread(path)
    return Mount(source, path, origin, read_only=True, long=True)


def holding(path: str, source: str = "") -> Mount:
    """A directory mounted on itself, writable as it was: a mount cannot
    be renamed or removed, which is what it is for (see _held_in_place of
    sandbox/mounts/extra_dirs.py). Or mounted at path from where it is on
    the host (source), for one below a path of the host that is mounted
    elsewhere in the session, a part of ~/.claude (see HostMounts._hide of
    sandbox/mounts/withheld.py). One with a colon in its name the long way, as
    hiding and for the same reason: a session can make one above a file
    that is hidden."""
    source = source or path
    if volume_takes(source) and volume_takes(path):
        return bind(source, path, Origin.INSIDE, "z")
    for each in (source, path):
        _refuse_misread(each)
    return Mount(source, path, Origin.INSIDE, long=True)


# The white space docker's reader of the long way takes no path with at its
# end: that of Go. For Python four control characters are white space too
_GOS_SPACE = (
    " \t\v\f\r\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


def _refuse_misread(path: str) -> None:
    """Fatal for a path to mount the long way that the reader of that way
    does not take as it is, see _long_mount_arg: one with a line break in
    it, which it changes, and one that ends in white space, for which
    docker would end the launch in words of its own."""
    if "\n" in path or "\r" in path:
        why = "and a line break"
    elif path != path.rstrip(_GOS_SPACE):
        why = "that ends in white space"
    else:
        return
    raise Fatal(
        f"cannot mount {path!r}: docker takes no path with a colon {why},"
        " rename or remove it"
    )


def _long_mount_arg(source: str, path: str, read_only: bool = True) -> str:
    """A bind mount over a path with a colon in it, read-only unless
    told otherwise, written the long way, where each part is named and
    none is told from the next by a colon. Each part is a field as CSV
    writes them, in quotes when it holds a comma or a quote. Never one
    that reader does not take as it is, see _refuse_misread, nor one that
    is not UTF-8, see _refuse_not_utf8."""
    _refuse_not_utf8(source, path)
    fields = [f"source={source}", f"target={path}"]
    quoted = [
        '"' + field.replace('"', '""') + '"' if "," in field or '"' in field else field
        for field in fields
    ]
    options = ["readonly"] if read_only else []
    return "--mount=" + ",".join(["type=bind", *quoted, *options])


@dataclass(frozen=True)
class Tmpfs:
    """A directory of a container that is kept in memory and gone with it,
    of at most so many megabytes."""

    target: str
    megabytes: int
    # Whether what is in it can be run
    runs: bool = False
    # Whose it is, as a user and a group, and who else may use it: root's
    # and open to all unless told otherwise
    owner: tuple[int, int] | None = None
    mode: str = ""

    def arg(self, share: float = 1.0) -> str:
        """The mount, with that share of its size. Never of none, which
        would say no limit at all."""
        megabytes = max(1, int(self.megabytes * share))
        size = f"{megabytes}m" if megabytes % 1024 else f"{megabytes // 1024}g"
        options = ["exec"] if self.runs else []
        options.append(f"size={size}")
        if self.owner:
            options += [f"uid={self.owner[0]}", f"gid={self.owner[1]}"]
        if self.mode:
            options.append(f"mode={self.mode}")
        return f"--tmpfs={self.target}:{','.join(options)}"


# What the name of a sidecar has between its session's and its kind
# (claude-app.capture, see Sidecar.name_for), and no session's has: a
# session of a project named like a sidecar of another would be taken
# for it, see container_name
SIDECAR_SEPARATOR = "."


def cache_volume(project_dir: str) -> str:
    """The named volume of a project's ~/.cache, see _scratch_args of
    sandbox/session.py."""
    return f"claude-cache-{project_slug(project_dir)}"
