"""The CPU each process of a session used, and whether claude is at work,
read inside the session, for a session under gVisor, whose processes no
sidecar sees (see host_health.py). The one thing the launcher runs in a
session itself, for the busiest of a line on how the session is doing,
and for those lines not to stop in the middle of a turn.

A reader the launcher starts in the session's container with docker exec,
once the container runs: the image's own Python, on its read-only root,
isolated (-I) and without site (-S), runs cpu_reader.py of procwatch,
which reads /proc as gVisor's kernel keeps it, and the records claude
keeps of itself. Its text comes on its standard input, read as the
launcher starts, before any session runs: its command line is then the
same short one each time (ARGV), by which the record of what ran passes
it over (see gvisor.py). The launcher names the busiest by what gVisor
told it of each process, as the watcher names them (see Monitor.name_of
of gvisor.py), not by what the reader says.

It is the session's to sway: it runs as the session's user, who can end
it, or change what it says through ptrace. Nothing it says is taken
unchecked, and it tells the busiest of the session alone, which is there
to inform, and that claude is at work, which can only keep the lines
coming: what the session used in all is read from its cgroup, outside it,
and one that uses much is never taken to be quiet (see Quiet of
procwatch). A reader that ends before it is told to is said once, on the
next line on how the session is doing."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from ...docker import docker_popen, end_process
from ..procwatch import cpu_reader
from ..procwatch.cpu_reader import MOST_READ, READ_EVERY

# The longest line of the reader that is read: MOST_READ processes, each
# with three numbers. One longer is passed over whole
LONGEST_LINE = 256 * 1024
# The most ticks of a second a reading may say: Linux has 100, gVisor too
MOST_TICKS = 10_000
# A number of a reading is no larger than the kernel's
LARGEST = 2**63
# The command line of the reader, the same each time: Python, isolated
# and without site, running what comes on its standard input
ARGV = ("/usr/bin/python3", "-I", "-S", "-c", "import sys; exec(sys.stdin.read())")
# The reader's text, given on its standard input
SOURCE = Path(cpu_reader.__file__).read_bytes()


@dataclass(frozen=True)
class Reading:
    """What the reader said once: when it came, by the launcher's clock
    (time.monotonic), the ticks of a second, what each process had used,
    as when it started and its ticks, by pid, and whether claude was at
    work."""

    at: float
    ticks: int
    used: dict[int, tuple[int, int]]
    at_work: bool = False


def _number(said: object) -> bool:
    return isinstance(said, int) and not isinstance(said, bool) and 0 <= said < LARGEST


def reading_of(line: bytes, at: float) -> Reading | None:
    """A line of the reader as what it says, none for one that is not
    what the reader writes: the session can make it say anything."""
    try:
        said = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(said, list) or len(said) != 3:
        return None
    ticks, used, at_work = said
    if not _number(ticks) or not 0 < ticks <= MOST_TICKS:
        return None
    if not isinstance(used, list) or len(used) > MOST_READ:
        return None
    if not isinstance(at_work, bool):
        return None
    found: dict[int, tuple[int, int]] = {}
    for each in used:
        if not isinstance(each, list) or len(each) != 3:
            return None
        if not all(map(_number, each)):
            return None
        pid, started, ticks_used = each
        found[pid] = (started, ticks_used)
    return Reading(at, ticks, found, at_work)


class Reader:
    """What the reader in one session says, as it comes: the latest
    reading, and when it ended before it was told to."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: Reading | None = None
        self._ended: float | None = None

    @property
    def latest(self) -> Reading | None:
        with self._lock:
            return self._latest

    @property
    def ended(self) -> float | None:
        """When the reader ended, or found it could not begin, by the
        launcher's clock (time.monotonic), none while it reads: the
        session can end it, it ends with the session too, and by itself
        when its sleeps no longer last, see cpu_reader.py."""
        with self._lock:
            return self._ended

    def never_began(self) -> None:
        with self._lock:
            self._ended = time.monotonic()

    def take(self, said: IO[bytes], stop: threading.Event) -> None:
        """Keep each reading as it comes, until what the reader writes
        ends, which is noted unless stop is set by then."""
        while line := said.readline(LONGEST_LINE + 1):
            if len(line) > LONGEST_LINE and not line.endswith(b"\n"):
                # Passed over whole, to its end
                while (rest := said.readline(LONGEST_LINE)) and not rest.endswith(
                    b"\n"
                ):
                    pass
                continue
            reading = reading_of(line, time.monotonic())
            if reading is not None:
                with self._lock:
                    self._latest = reading
        if not stop.is_set():
            self.never_began()


@contextmanager
def cpu_read(container: str, stop: threading.Event) -> Iterator[Reader]:
    """Start the reader in a running container, by its id, and read what
    it says in the background for as long as this lasts, see Reader. In a
    session of its own, as a follow of docker is: Ctrl-C at the terminal
    interrupts a chat's turn, and must not end the reader."""
    reader = Reader()
    try:
        process = docker_popen(
            "exec",
            "-i",
            "--workdir=/",
            container,
            *ARGV,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        reader.never_began()
        yield reader
        return
    taking = threading.Thread(
        target=_given_and_read, args=(process, reader, stop), daemon=True
    )
    taking.start()
    try:
        yield reader
    finally:
        end_process(process)
        taking.join(READ_EVERY)


def _given_and_read(
    process: subprocess.Popen, reader: Reader, stop: threading.Event
) -> None:
    """Give the reader its source, then take what it says, see take."""
    if process.stdin is None or process.stdout is None:
        reader.never_began()
        return
    with suppress(OSError):
        process.stdin.write(SOURCE)
    with suppress(OSError):
        process.stdin.close()
    reader.take(process.stdout, stop)
