"""Running docker commands, and spelling their options."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import IO, Any

from .errors import Fatal
from .events import flat
from .notice import warn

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
# For a command given the time of its kind, see patience
ITS_KIND = -1.0
# What every container the launcher starts is confined by: no capability
# but those it is given back by name, and nothing it runs gains what it
# was not started with
DROP_CAPABILITIES = "--cap-drop=ALL"
NO_NEW_PRIVILEGES = "--security-opt=no-new-privileges"


def unstartable(problem: OSError, args: Sequence[str]) -> Fatal:
    """What is said of a docker command that could not be started, as
    the one line it is: docker missing, there and not to be run, or
    given more than the system takes, which a session can have brought
    about with the files and directories that are each mounted (see
    hidden_files of sandbox/hidden.py and history_args of
    sandbox/history.py)."""
    if isinstance(problem, FileNotFoundError):
        return Fatal(NOT_FOUND)
    if isinstance(problem, PermissionError):
        return Fatal(NOT_RUNNABLE)
    if problem.errno == errno.E2BIG:
        size = sum(len(os.fsencode(arg)) + 1 for arg in args)
        mounts = sum(arg.startswith(("--volume=", "--mount=")) for arg in args)
        return Fatal(
            f"docker {' '.join(args[:1])} cannot be started, it is given more"
            f" than the system takes: {len(args)} arguments of"
            f" {size // 1024} kB, {mounts} of them mounts"
        )
    return Fatal(f"docker {' '.join(args[:1])} cannot be started: {problem.strerror}")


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
    """The seconds a docker command is given, by what it does."""
    return SLOW_SECONDS if args[:1] and args[0] in SLOW_COMMANDS else DOCKER_SECONDS


def docker(
    *args: str,
    stdout: int | IO | None = None,
    stderr: int | IO | None = None,
    text: bool = True,
    timeout: float | None = ITS_KIND,
) -> subprocess.CompletedProcess:
    """Run a docker command, its output going where stdout and stderr say
    (the launcher's own by default), read as text unless told not to. It
    is given the time of its kind to end (see patience), another when
    told, or with None as long as it takes. One that does not end in its
    time is ended and said to have failed, with TIMED_OUT: whoever asked
    goes on as after any docker command that failed. One that cannot be
    started is Fatal, see unstartable."""
    seconds = patience(args) if timeout == ITS_KIND else timeout
    try:
        return subprocess.run(
            ["docker", *args],
            stdout=stdout,
            stderr=stderr,
            text=text,
            errors="replace" if text else None,
            check=False,
            timeout=seconds,
        )
    except OSError as problem:
        raise unstartable(problem, args) from None
    except subprocess.TimeoutExpired:
        warn(
            f"docker {' '.join(args[:2])} did not end within {seconds:.0f} seconds,"
            " it is taken to have failed: is the daemon answering?"
        )
        return subprocess.CompletedProcess(
            ["docker", *args], TIMED_OUT, "" if text else b"", "" if text else b""
        )


def docker_popen(*args: str, **options: Any) -> subprocess.Popen:
    """Start a docker command and leave it running, with the options of
    subprocess.Popen. Raises OSError when it cannot be started,
    FileNotFoundError when docker is not on PATH, see unstartable for
    what to say of it."""
    return subprocess.Popen(["docker", *args], **options)


def exec_args(container: str, command: str, *, stdin: bool = False) -> list[str]:
    """The arguments of docker that run a bash command in a container,
    given the launcher's stdin when told."""
    return ["exec", *(["-i"] if stdin else []), container, "bash", "-c", command]


def docker_ok(*args: str) -> bool:
    """Whether a docker command succeeds, without showing its output."""
    quiet = subprocess.DEVNULL
    return docker(*args, stdout=quiet, stderr=quiet).returncode == 0


def docker_output(*args: str) -> str:
    """Stdout of a docker command, empty when it fails."""
    return docker(*args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def docker_answer(*args: str) -> str | None:
    """Stdout of a docker command, None when it fails: not the same as
    an answer that is empty, of a listing that has nothing in it."""
    ran = docker(*args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return ran.stdout if ran.returncode == 0 else None


def running_containers() -> set[str]:
    """The names of the containers that are running now."""
    return set(docker_output("ps", "--format={{.Names}}").split())


def container_running(name: str) -> bool:
    """Whether a container of that name is there and running."""
    state = docker_output("container", "inspect", "--format={{.State.Running}}", name)
    return state.strip() == "true"


def remove_container(name: str) -> None:
    """Remove a container, running or not, nothing when there is none."""
    docker_ok("rm", "--force", name)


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
    a session is given goes through HostMounts of sandbox/withheld.py,
    which asks."""
    for path in (source, target):
        if not volume_takes(path):
            raise Fatal(f"cannot mount {flat(path)}: {NO_COLON}")
    if source.startswith("/") and not daemons and not os.path.lexists(source):
        raise Fatal(
            f"cannot mount {flat(source)}: it does not exist, docker would make a"
            " directory of it, owned by root"
        )


def _volume_arg(source: str, target: str, options: str) -> str:
    """A --volume of its three parts, but for what is empty of them."""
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
    the session's to have: Placed.checked_args of sandbox/placed.py holds
    each mount to what its origin says, right before docker run."""

    # The project, or a directory mounted next to it, at its own path
    GIVEN = "a directory the session is given"
    # A path in one of those, or in what HostMounts mounted, at its own
    # place there: protected, or held in place
    INSIDE = "a path in what the session is given"
    # A path of the host that HostMounts of sandbox/withheld.py asked of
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
# sandbox/placed.py
type RunArg = str | Mount


def rendered(args: Iterable[RunArg]) -> list[str]:
    """Options of docker run as it is given them. For the session's once
    their mounts are checked, see Placed.checked_args of
    sandbox/placed.py."""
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
    container. A path with a colon is mounted the long way, see
    _long_mount_arg: a session can make a file of such a name, and one
    that could not be hidden would have every later launch refuse to
    start."""
    if volume_takes(path):
        return bind("/dev/null", path, Origin.HIDES, "ro")
    _refuse_line_break(path)
    return Mount("/dev/null", path, Origin.HIDES, read_only=True, long=True)


def covering(empty: str, path: str) -> Mount:
    """An empty directory mounted over one, read-only: it holds nothing
    in the container. A path with a colon the long way, as hiding and
    for the same reason."""
    if volume_takes(path):
        return bind(empty, path, Origin.COVERS, "ro,z")
    _refuse_line_break(path)
    return Mount(empty, path, Origin.COVERS, read_only=True, long=True)


def holding(path: str) -> Mount:
    """A directory mounted on itself, writable as it was: a mount cannot
    be renamed or removed, which is what it is for (see _held_in_place of
    sandbox/mounts.py). One with a colon in its name the long way, as
    hiding and for the same reason: a session can make one above a file
    that is hidden."""
    if volume_takes(path):
        return bind(path, path, Origin.INSIDE, "z")
    _refuse_line_break(path)
    return Mount(path, path, Origin.INSIDE, long=True)


def _refuse_line_break(path: str) -> None:
    """Fatal for a path to mount the long way with a line break in it,
    which the reader of that way changes, see _long_mount_arg."""
    if "\n" in path or "\r" in path:
        raise Fatal(
            f"cannot hide {path!r}: docker takes no path with a colon and a"
            " line break, rename or remove the file"
        )


def _long_mount_arg(source: str, path: str, read_only: bool = True) -> str:
    """A bind mount over a path with a colon in it, read-only unless
    told otherwise, written the long way, where each part is named and
    none is told from the next by a colon. Each part is a field as CSV
    writes them, in quotes when it holds a comma or a quote. Never with
    a line break in it, which that reader changes, see
    _refuse_line_break."""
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


# Of the name of a project, as much as names its records: a file takes no
# more than 255 bytes for a name, and the launcher puts more after it
SLUG_WIDTH = 200
# What the name of a sidecar has between its session's and its kind
# (claude-app.capture, see Sidecar.name_for), and no session's has: a
# session of a project named like a sidecar of another would be taken
# for it, see container_name
SIDECAR_SEPARATOR = "."


def docker_safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", name)


def project_slug(project_dir: str) -> str:
    """A name for a project that docker and the filesystem take, and that
    two projects of the same name do not share: its last part, no more
    of it than SLUG_WIDTH, and a hash of its whole path."""
    suffix = hashlib.sha256(project_dir.encode()).hexdigest()[:8]
    name = docker_safe_name(os.path.basename(project_dir))[:SLUG_WIDTH]
    return f"{name}-{suffix}"


def cache_volume(project_dir: str) -> str:
    """The named volume of a project's ~/.cache, see _scratch_args of
    sandbox/session.py."""
    return f"claude-cache-{project_slug(project_dir)}"
