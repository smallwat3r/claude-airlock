"""Recording the memory and CPU use of a session from outside it, for
runtimes where a sidecar cannot see into the session, such as gVisor (see
runtime.py).

The watcher of processes.py cannot see into such a session. No watcher is
run inside the session to replace it either: one running as the session's
user could be stopped or deceived by the session, and one running with more
privileges would put those privileges inside the sandbox.

The launcher reads the cgroup of the session's container on the host
instead, as the user it runs as. This gives the memory the session uses
against its limit, the CPU it uses, the time it was throttled, and the time
it waited for memory, CPU or disk. It does not give the session's processes,
the use of each tmpfs (tmpfs counts as memory), or a meaningful process
count, because the cgroup also counts the runtime's own threads.

The processes that used the most CPU are the one figure read inside the
session, where gVisor tells what runs (see SessionMonitor): by a reader that
the session can end or sway, which is there to inform, see cpu_inside.py.
What the session used in all is still the cgroup's word.

The cgroup also says when the session ran into its process limit, and when
the kernel ended a process of it for want of memory. Under gVisor either
ends the session as a whole. The cgroup is removed with the container,
about a tenth of a second later, so a look every second would miss it:
the launcher waits for the kernel to say that a count changed and reads it
at once (see watch_limits). The look reads the count of the memory too,
and each kill is noted once, by whichever reads it first.

What runs in the session is not in the cgroup. gVisor can tell it, and
what it tells goes to the same record, see gvisor.py.

The readings come from CgroupHealth of procwatch and are written in the
watcher's line format, to a file in the same directory, so --trace reads
both kinds of record the same way. While the session runs, the file name
ends in .part. This is how --trace --follow finds it, and how the next
launcher recognises a record whose launcher was killed.

This only works when the Docker daemon runs on this host and uses cgroup
version 2. Otherwise memory and CPU use are not recorded, and the launcher
says so when the session ends: what gVisor tells of what runs still is."""

from __future__ import annotations

import os
import select
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Protocol

from ...background import ASK_EVERY, in_background, wait_for
from ...docker import docker_output
from ...files import json_object, private_dir
from ...launcher import Launcher, session_alive
from ...notice import warn
from ...paths import is_strictly_under
from ...settings import Host
from ..procwatch import (
    HEARTBEAT_EVERY,
    LIMITS_EVERY,
    CgroupHealth,
    LineFile,
    Made,
    Note,
    Room,
    Unwritten,
    lined,
    stamped,
)
from ..procwatch.cgroup import OutOfMemory, busiest_of
from ..records import TracedSession, record_traced_session
from .cpu_inside import READ_EVERY, Reader, Reading, cpu_read
from .processes import SOON_OVER, Watcher

# Where the host mounts its cgroups (version 2)
CGROUPS = "/sys/fs/cgroup"
# The suffix of a record's file name while its session runs
PART = ".part"
EXTENSION = Watcher.EXTENSION
# The file of a cgroup that counts how often its process limit kept a
# process or thread from starting, on its line max
PIDS_EVENTS = "pids.events"
# The file of a cgroup that counts how often the kernel ended a process of
# it for want of memory, on its line oom_kill
MEMORY_EVENTS = "memory.events"
# The most that is read of one, pids.events holds a line or two,
# memory.events six
EVENTS_BYTES = 4096


def container_process(container: str) -> tuple[int, str] | None:
    """The host pid of a running container's main process and the id of
    the container, or None while the container is not running."""
    said = docker_output(
        "container", "inspect", "--format={{.State.Pid}} {{.Id}}", container
    ).split()
    if len(said) != 2 or not said[0].isdigit() or int(said[0]) <= 0:
        return None
    return int(said[0]), said[1]


def cgroup_of(pid: int, container: str, proc: str = "/proc") -> str:
    """The directory of the cgroup that a container's process is in, or
    an empty string when it cannot be determined. That happens with cgroup
    version 1, and when the daemon is not on this host, where the pid
    belongs to an unrelated process or to none. To rule that case out, a
    cgroup is only accepted when its path contains the container's id."""
    try:
        said = Path(proc, str(pid), "cgroup").read_text(encoding="ascii")
    except (OSError, ValueError):
        return ""
    for line in said.splitlines():
        # Version 2 has a single line: 0::/system.slice/docker-<id>.scope
        if line.startswith("0::/") and container in line:
            directory = os.path.normpath(CGROUPS + line[3:])
            if is_strictly_under(directory, CGROUPS) and os.path.isdir(directory):
                return directory
    return ""


class SessionMonitor(Protocol):
    """What tells what runs in a session, which its cgroup does not, to
    its record: told when the session's container is found, then when
    its record has begun, see gvisor.py, and once the session is over,
    before its record is kept, whether it wrote all it was told. Whether
    it was told anything by the session's sandbox, and what each process
    is called, as the watcher names them."""

    @property
    def told(self) -> bool: ...

    def sandbox_made(self) -> None: ...

    def attach(self, record: HealthRecord, container: str) -> None: ...

    def finish(self) -> bool: ...

    def name_of(self, pid: int) -> str: ...


class ReadHealth(CgroupHealth):
    """The health of a session as its cgroup says, with the processes
    that used the most CPU as the reader inside the session says, see
    cpu_inside.py: between the reading of the line before and the latest,
    each named as the monitor names it. And whether claude is at work, as
    the latest reading says. That the reader ended is said
    once, on a line of a cgroup that is still there well after it did:
    the reader ends with the session, a moment before its cgroup goes."""

    def __init__(
        self,
        note: Callable[..., None],
        reader: Reader,
        name_of: Callable[[int], str],
        ended: OutOfMemory | None = None,
    ) -> None:
        super().__init__(note, ended)
        self._reader = reader
        self._name_of = name_of
        self._before: Reading | None = None
        self._said_ended = False

    def _at_work(self) -> bool:
        latest = self._reader.latest
        # What a reader that ended said last tells of then, not of now
        return latest is not None and latest.at_work and self._reader.ended is None

    def _started_counting(self, now: float) -> None:
        self._before = self._reader.latest

    def _seen_too(self, now: float) -> dict[str, object]:
        said: dict[str, object] = {}
        before, latest = self._before, self._reader.latest
        if latest is not None and (before is None or latest.at > before.at):
            self._before = latest
            if before is not None:
                busy = busiest_of(
                    before.used,
                    latest.used,
                    latest.at - before.at,
                    latest.ticks,
                    self._name_of,
                )
                if busy:
                    said["busy"] = busy
        ended = self._reader.ended
        if ended is not None and now - ended > READ_EVERY and not self._said_ended:
            self._said_ended = True
            said["busy_unread"] = True
        return said


@dataclass
class HealthRecord:
    """The file in which a launcher records the memory and CPU use of one
    session while it runs. Its first line identifies the session and the
    launcher, so that another launcher can finish the record if this one
    is killed."""

    path: Path
    session: str
    project: str
    start: float
    launcher: Launcher
    # The room it has, of the part kept for what is reserved and of the
    # other, see note_at
    _room: Room = field(default_factory=Room, repr=False, compare=False)
    # The file, held open for writing from the first line on until it is
    # kept, see keep: no line is written after that
    _file: LineFile | None = field(default=None, repr=False, compare=False)
    # Lines come from the thread that reads the health, from the one
    # that waits on the process limit and from those that read what
    # gVisor tells
    _writing: threading.Lock = field(
        default_factory=threading.Lock, repr=False, compare=False
    )
    # The lines that could not be written, see note_at
    _unwritten: Unwritten = field(default_factory=Unwritten, repr=False, compare=False)

    @classmethod
    def begin(cls, host: Host, session: str, runtime: str) -> HealthRecord:
        """Start the record of a session started by this launcher.
        runtime is the runtime's name as shown to the user. Raises OSError
        when the file cannot be created."""
        start = time.time()
        name = f"{Watcher.name_for(session)}-{int(start)}.{EXTENSION}{PART}"
        path = Path(private_dir(host.state.process_records_dir), name)
        made = LineFile(str(path), 0o600, Made.NEW)
        record = cls(path, session, host.project_dir, start, Launcher.current())
        record._file = made
        about = {"session": session, "project": record.project, "start": start}
        fields = {**about, **record.launcher.as_fields()}
        # Said as often as the watcher says it, see beat
        fields["beat"] = HEARTBEAT_EVERY
        record.note(note=Note.STARTED, outside=runtime, **fields)
        return record

    @classmethod
    def found(cls, path: Path) -> HealthRecord | None:
        """The record in a file that is still being written, or None
        when the file does not start with a valid first line."""
        try:
            with open(path, encoding="utf-8", errors="replace") as file:
                said = json_object(file.readline()) or {}
            if said.get("note") != Note.STARTED:
                return None
            session, project = str(said["session"]), str(said["project"])
            return cls(
                path, session, project, float(said["start"]), Launcher.from_fields(said)
            )
        except (OSError, KeyError, ValueError, TypeError, OverflowError):
            return None

    def note(self, **said: object) -> None:
        """Add a line to the record, in the format the watcher of
        procwatch uses, of the part of it kept for what the launcher
        notes itself. Lines past the size limit are dropped."""
        self.note_at(None, reserved=True, said=said)

    def note_at(self, when: float | None, reserved: bool, said: dict) -> None:
        """Add a line to the record that tells of a time, none for now,
        while there is room for it, as the watcher of procwatch does (see
        Room): what is not reserved, the processes gVisor told of (see
        gvisor.py), leaves room for what is, a session that starts
        processes without end must not be rid of its connections and of
        how it was doing that way. A line that cannot be written is
        counted and said once one can be, as the watcher does (see
        Unwritten), one written in part is ended by the next, see
        LineFile. Not through the path: a line that comes once the record
        is kept would make the file again, see keep."""
        line = stamped(**said) if when is None else lined(when, said)
        with self._writing:
            if self._file is None:
                return
            fitted = self._room.fitted(line, reserved)
            if fitted is None:
                return
            self._unwritten.write(self._file, self._room, fitted)

    def beat(self, stop: threading.Event) -> None:
        """Note that the launcher is still there every HEARTBEAT_EVERY
        seconds, as the watcher does, until stop is set: a record that is
        written to no more, for a disk full to the end or a launcher that
        hung, is told from one of a session that did nothing then."""
        while not stop.wait(HEARTBEAT_EVERY):
            self.note(note=Note.ALIVE)

    def keep(self, host: Host, end: float) -> None:
        """Finish the record: remove the .part suffix, and add the session
        to the list --trace reads, old records go as a launch starts (see
        old_records.py). Does nothing when another launcher
        has already finished this record. What comes later is not
        written: a thread still reading what gVisor told, which may be
        behind, would add it to a record that is over. How many lines
        could not be written is written first, see _said_unwritten."""
        self._said_unwritten()
        self._close()
        kept = self.path.with_name(self.path.name.removesuffix(PART))
        try:
            os.rename(self.path, kept)
        except OSError:
            return
        with suppress(OSError):
            record_traced_session(
                host,
                TracedSession(
                    self.session, self.project, self.start, processes=kept.name, end=end
                ),
            )

    def drop(self) -> None:
        """Let go of a record that holds nothing of the session: one begun
        without its cgroup, whose monitor was told nothing. Kept, it would
        read as a session whose memory and CPU use alone were recorded."""
        self._close()
        with suppress(OSError):
            os.unlink(self.path)

    def _said_unwritten(self) -> None:
        """Write how many lines could not be written, which no line comes
        after the last to bring (see Unwritten.end), and say when that
        cannot be written either: a disk still full as the session is
        over, a session can keep it so. The record of a launcher that was
        killed knows of none."""
        with self._writing:
            if self._file is None:
                return
            left = self._unwritten.end(self._file, self._room)
        if left:
            lines, since, until = left
            warn(
                "the record of this session could NOT BE WRITTEN from"
                f" {datetime.fromtimestamp(since):%H:%M:%S} to"
                f" {datetime.fromtimestamp(until):%H:%M:%S} ({lines} of its"
                " lines), nor can it say so: what ran then is missing, a full"
                " disk or the like"
            )

    def _close(self) -> None:
        """Close the file, no line is written after that."""
        with self._writing:
            if self._file is not None:
                with suppress(OSError):
                    self._file.close()
                self._file = None


def being_written(host: Host) -> list[HealthRecord]:
    """The records that are not finished yet, for every project: those
    of running sessions and those left behind by a killed launcher."""
    files = Path(host.state.process_records_dir).glob(f"*.{EXTENSION}{PART}")
    return [record for file in files if (record := HealthRecord.found(file))]


def running_health(host: Host) -> list[tuple[str, str, float]]:
    """The unfinished records of this project's sessions, each as its
    file path, its session name and its start time."""
    return [
        (str(record.path), record.session, record.start)
        for record in being_written(host)
        if record.project == host.project_dir
    ]


def being_recorded(host: Host) -> list[TracedSession]:
    """This project's sessions whose record is still being written, each
    as the line its launcher writes once the record is kept (see keep),
    with no end yet: what a trace of a session that runs reads of it so
    far. Under a runtime a sidecar sees into, the record stays in the
    sidecar until the session is over, see said_aloud of processes.py."""
    return [
        TracedSession(
            record.session, record.project, record.start, processes=record.path.name
        )
        for record in being_written(host)
        if record.project == host.project_dir
    ]


def collect_left_behind(host: Host) -> None:
    """Finish the records of sessions whose launcher was killed. The end
    time of each is the time its file was last written."""
    for record in being_written(host):
        if session_alive(record.launcher, record.session):
            continue
        try:
            end = record.path.stat().st_mtime
        except OSError:
            continue
        record.keep(host, end)


def _counted(events: int, key: bytes) -> int | None:
    """The count on the line of key of an open events file of a cgroup.
    None when it cannot be read, which is the case once the cgroup is
    removed."""
    try:
        said = os.pread(events, EVENTS_BYTES, 0).split()
        return int(said[said.index(key) + 1])
    except (OSError, ValueError, IndexError):
        return None


def _process_limit_hits(events: int) -> int | None:
    """How often the process limit of a cgroup was run into, read from
    its open pids.events file, see _counted."""
    return _counted(events, b"max")


def _oom_kills(events: int) -> int | None:
    """How often the kernel ended a process of a cgroup for want of
    memory, read from its open memory.events file, see _counted."""
    return _counted(events, b"oom_kill")


class _Waited(NamedTuple):
    """An events file of a cgroup that is waited on, open, with what reads
    its count and what notes it."""

    events: int
    read: Callable[[int], int | None]
    noted: Callable[[int], None]


def watch_limits(
    cgroup: str,
    note: Callable[..., None],
    ended: OutOfMemory,
    stop: threading.Event,
) -> None:
    """Note each time the cgroup in the given directory runs into its
    process limit, and each process the kernel ends there for want of
    memory (through ended, which the look at the health reads too), as
    soon as it happens, in the watcher's format. The kernel reports a
    change of pids.events and of memory.events to whoever waits on the
    file, so each count is read before the cgroup of a session ended by
    either is removed. Returns when no file is left to count, as once
    the cgroup is gone, or soon after stop is set."""
    noted = 0

    def hit(hits: int) -> None:
        nonlocal noted
        if hits > noted:
            noted = hits
            note(limit="pids", hits=hits)

    opened: list[_Waited] = []
    try:
        for name, read, noted_by in (
            (PIDS_EVENTS, _process_limit_hits, hit),
            (MEMORY_EVENTS, _oom_kills, ended.counted),
        ):
            with suppress(OSError):
                events = os.open(f"{cgroup}/{name}", os.O_RDONLY | os.O_CLOEXEC)
                opened.append(_Waited(events, read, noted_by))
        _wait_on(list(opened), stop)
    finally:
        for waited in opened:
            os.close(waited.events)


def _wait_on(waited: list[_Waited], stop: threading.Event) -> None:
    """Read and note the count of each file as it changes, until none is
    left that can be counted or stop is set, see watch_limits."""
    changed = select.poll()
    for each in waited:
        changed.register(each.events, select.POLLPRI)
    while waited:
        # Asked before the reads, and acted on after them: what was
        # counted last, before it was set, is then noted too. Asked
        # after, a count that came between a read and the stop would go
        # with it
        over = stop.is_set()
        for each in tuple(waited):
            count = each.read(each.events)
            if count is None:
                # Gone with its cgroup, or a file of no count to wait on
                changed.unregister(each.events)
                waited.remove(each)
            else:
                each.noted(count)
        if over:
            return
        if waited:
            changed.poll(ASK_EVERY * 1000)


@dataclass
class Watched:
    """What watch began of a session: its record, none until that is
    begun, and whether the memory and CPU use of the session go to it,
    which takes the cgroup of its container. Why the record could not be
    begun, empty unless it could not."""

    record: HealthRecord | None = None
    measured: bool = False
    unmade: str = ""

    def finish(self, host: Host, told: bool) -> None:
        """Keep the record once the session is over, see keep, unless it
        holds nothing of the session: neither its memory and CPU use nor
        anything a monitor was told (told), see drop."""
        if self.record is None:
            return
        if self.measured or told:
            self.record.keep(host, time.time())
        else:
            self.record.drop()


def watch(
    host: Host,
    session: str,
    runtime: str,
    watched: Watched,
    monitor: SessionMonitor | None,
    stop: threading.Event,
) -> None:
    """Wait for the session's container, then begin its record, given to
    watched. What a monitor is told of what runs in the container goes
    there (see gvisor.py), and the container's memory and CPU use, from
    its cgroup, see _measure. Without the cgroup (cgroup version 1, a
    daemon on another host), the record has what the monitor is told
    alone, and none is begun without a monitor either."""
    found = wait_for(lambda: container_process(session), stop)
    if not found:
        return
    if monitor:
        monitor.sandbox_made()
    cgroup = cgroup_of(*found)
    if not cgroup and not monitor:
        return
    try:
        record = HealthRecord.begin(host, session, runtime)
    except OSError as problem:
        watched.unmade = str(problem)
        return
    watched.record, watched.measured = record, bool(cgroup)
    if monitor:
        monitor.attach(record, found[1])
    with in_background(record.beat):
        if cgroup:
            _measured(cgroup, record, monitor, found[1], stop)
        else:
            # What the monitor is told alone, until the session is over
            stop.wait()


def _measured(
    cgroup: str,
    record: HealthRecord,
    monitor: SessionMonitor | None,
    container: str,
    stop: threading.Event,
) -> None:
    """Record the memory and CPU use of the session in a container from
    its cgroup, with the processes that used the most CPU as the reader
    inside it says where a monitor names them, see _measure."""
    # From none on: the cgroup is the container's own, made with it, and
    # a kill before the first look or wait is of this session too
    ended = OutOfMemory(record.note, since=0)
    if not monitor:
        _measure(cgroup, CgroupHealth(record.note, ended), record, stop)
        return
    # The busiest, named by what the monitor is told: without one there
    # is nothing to name them by, and no reader
    with cpu_read(container, stop) as reader:
        health = ReadHealth(record.note, reader, monitor.name_of, ended)
        _measure(cgroup, health, record, stop)


def _measure(
    cgroup: str, health: CgroupHealth, record: HealthRecord, stop: threading.Event
) -> None:
    """Record the memory and CPU use of a cgroup for as long as it
    exists, and each time it runs into its process limit or the kernel
    ends a process of it for want of memory, until stop is set."""
    with in_background(watch_limits, cgroup, record.note, health.ended):
        while os.path.isdir(cgroup):
            health.look_at(cgroup, time.monotonic())
            if stop.wait(LIMITS_EVERY):
                return


@contextmanager
def health_recorded(
    host: Host, session: str, runtime: str, monitor: SessionMonitor | None = None
) -> Iterator[None]:
    """Record the memory and CPU use of a session while it runs, and
    whether it ran into its process limit, from the cgroup of its
    container, with what a monitor is told of what runs in it. runtime
    is the runtime's name as shown to the user. Once the session is
    over, the monitor writes what it was told last before the record is
    kept. What was not recorded is said then, see _say_unrecorded."""
    watched = Watched()
    started = time.time()
    try:
        with in_background(watch, host, session, runtime, watched, monitor):
            yield
    finally:
        behind = monitor is not None and not monitor.finish()
        watched.finish(host, told=bool(monitor and monitor.told))
        _say_unrecorded(watched, monitor, time.time() - started)
        if behind and watched.record is not None:
            warn(
                f"what {runtime} told last of this session may be MISSING from"
                " its record, it was still being read once the session ended"
            )


def _say_unrecorded(
    watched: Watched, monitor: SessionMonitor | None, lasted: float
) -> None:
    """Say what was not recorded of a session that is over: all of it,
    with why, when its record could not be begun, else its memory and
    CPU use when the cgroup of its container was not found, unless the
    session ended within a few seconds."""
    if watched.unmade:
        what = (
            "neither the memory and CPU use of this session nor what ran in it was"
            if monitor
            else "the memory and CPU use of this session was not"
        )
        warn(f"{what} recorded, its record could not be made: {watched.unmade}")
    elif not watched.measured and lasted >= SOON_OVER:
        warn(
            "the memory and CPU use of this session was"
            " not recorded, because the cgroup of its container was not"
            " found on this host",
        )
