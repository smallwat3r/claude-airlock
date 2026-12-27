"""What stands for the machine a session runs on, for the checks of
more than one module: the cgroup and the processes a watcher reads of a
session, what docker info says of the runtimes there are, a disk that
fills, and a clock."""

from __future__ import annotations

import contextlib
import json
import resource
import signal
from collections.abc import Iterator
from pathlib import Path

from claude_airlock.recording import procwatch
from claude_airlock.sandbox import runtime

GIB = 2**30


class Clock:
    """What stands for time.monotonic, moved on by the check."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeSession:
    """What a watcher reads of a session, made up in a directory: the
    cgroup of its container and its processes."""

    def __init__(self, root: Path, cgroup: Path | None = None):
        self.proc = root
        self.first = root / "1"
        # Under the root of the first process, unless another place is given
        self.cgroup = cgroup or self.first / "root" / "sys" / "fs" / "cgroup"
        self.cgroup.mkdir(parents=True)
        (self.first / "root" / "tmp").mkdir(parents=True)
        (self.first / "mounts").write_text(
            "proc /proc proc rw 0 0\n"
            "tmpfs /dev tmpfs rw 0 0\n"
            "tmpfs /sys/fs/cgroup tmpfs ro 0 0\n"
            "tmpfs /tmp tmpfs rw,size=4194304k 0 0\n"
            "overlay / overlay ro 0 0\n"
        )
        self.set("memory.max", str(16 * GIB))
        self.set("pids.max", "512")
        self.set("cpu.max", "150000 100000")
        self.set("memory.events", "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0")
        self.use()

    def set(self, name: str, said: str) -> None:
        (self.cgroup / name).write_text(said + "\n")

    def use(
        self,
        memory: float = 1.0,
        cpu_seconds: float = 0.0,
        throttled_seconds: float = 0.0,
        processes: int = 20,
        waited_for_memory: float = 0.0,
    ) -> None:
        """What the session has used by now: memory in GiB, the rest as
        it has added up since it started."""
        cached = GIB // 4
        self.set("memory.current", str(int(memory * GIB) + cached))
        self.set("memory.stat", f"anon 5\ninactive_file {cached}\nactive_file 7")
        self.set("pids.current", str(processes))
        self.set(
            "cpu.stat",
            f"usage_usec {int(cpu_seconds * 1e6)}\nuser_usec 1\nnr_throttled 3\n"
            f"throttled_usec {int(throttled_seconds * 1e6)}",
        )
        waited = int(waited_for_memory * 1e6)
        self.set("memory.pressure", f"some avg10=0.00 total={waited}\nfull total=0")
        self.set("cpu.pressure", "some avg10=0.00 avg60=0.00 avg300=0.00 total=0")

    def run(self, pid: int, megabytes: int) -> None:
        directory = self.proc / str(pid)
        directory.mkdir(exist_ok=True)
        pages = megabytes * 2**20 // procwatch.cgroup.PAGE
        (directory / "statm").write_text(f"{pages * 2} {pages} 10 1 0 5 0\n")

    def spend(self, pid: int, cpu_seconds: float, started: int = 100) -> None:
        """What a process has used of the CPU by now, half in user mode
        and half in the kernel's, and when it started: its stat, with a
        name that has what ends one in it."""
        directory = self.proc / str(pid)
        directory.mkdir(exist_ok=True)
        half = int(cpu_seconds * procwatch.cgroup.TICKS / 2)
        fields = ["S", "1", "1", "1", "0", "-1", "0", "5", "0", "0", "0"]
        fields += [str(half), str(half), "7", "7", "20", "0", "1", "0", str(started)]
        (directory / "stat").write_text(f"{pid} (a) b) " + " ".join(fields) + " 0\n")


HOSTNET = ["--network=host", "--host-uds=open"]


def docker_info(default: str = "runc", **runtimes: list[str] | None) -> str:
    """The answer of docker info to what session_runtime asks: the
    default runtime, then every runtime by name. Each keyword is a runsc
    runtime with the given arguments."""
    listed: dict[str, dict] = {"runc": {"path": "runc"}}
    for name, args in runtimes.items():
        about: dict = {"path": "/usr/local/bin/runsc"}
        if args:
            about["runtimeArgs"] = args
        listed[name.replace("_", "-")] = about
    return f"{json.dumps(default)}\n{json.dumps(listed)}"


INFO = docker_info(runsc=None, runsc_hostnet=HOSTNET)


def gvisor(*args: str, path: str = "/usr/local/bin/runsc") -> runtime.Runtime:
    """The runtime of a runsc registered under the name gv with these
    arguments."""
    return runtime.known_runtime(runtime.Registered("gv", path, args=args))


@contextlib.contextmanager
def file_size_limit(most: int) -> Iterator[None]:
    """No file is written past so many bytes for as long as the block
    lasts, as on a disk that fills: a write that goes past it is cut
    short there, and the next one fails."""
    held = resource.getrlimit(resource.RLIMIT_FSIZE)
    signalled = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (most, held[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, held)
        signal.signal(signal.SIGXFSZ, signalled)
