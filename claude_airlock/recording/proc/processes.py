"""Recording what runs in a session and which process made each of its
connections (CLAUDE_AIRLOCK_PROC_LOG, on unless set to 0), and reading that
record for --trace.

The transcript says which tool calls were issued, not what a command went
on to start, and a connection is known by its container: which command
opened it is a guess by the clock. So a sidecar joins the session's process
and network namespaces once it is up and notes, from /proc, each process
it sees and the processes that hold each TCP connection (see procwatch).
A connection of the capture is then tied to its process by its ports.

While the session runs the record stays in the sidecar. What its watcher
says aloud is read meanwhile (said_since): how the session is doing, and
each connection with the process that holds it and those that one comes
from, for what follows a session to say who made a connection as it is
made. It says that to a file of the launcher's, mounted in the sidecar
alone (see aloud_path), not to its output: docker keeps the output of a
container for whoever asks, and a session given the docker socket can
ask, of the watchers of every other session too, whose command lines can
carry a token.

The sidecar looks many times a second, it is not told: what lived shorter
than that can be missed, and a connection without a process falls back on
the clock. It comes up a moment after the session, so the very first
moment of one is not covered either. A command of the transcript in whose
time it saw no process is said to be one in a trace, see unseen.py of
report. How long a look takes is the session's to set, by what it has the
sidecar read: looks that came much later than they are meant to are noted
by the sidecar, see Slowed. Its looks touch the record too, whose time
docker cp keeps, and docker is asked how the sidecar ended before it is
removed: a watcher that ended or stopped looking before its session did
is told from one that had nothing to note, see ProcessRecord.silent_from.

It runs as root, the session can neither stop it nor reach the record,
which stays in the sidecar until the launcher copies it out. The session
never depends on it: a watcher that did not get to watch is said when the
session is over, and that is all.

Under some runtimes, such as gVisor, a sidecar cannot see into the
session. The launcher then records memory and CPU use from outside the
session (see host_health.py), and what runs in it as the runtime tells,
where it can (see gvisor.py), in the same lines."""

from __future__ import annotations

import bisect
import json
import math
import operator
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, ClassVar

from ...background import in_background, wait_for
from ...docker import container_running, docker, mount_arg
from ...errors import Fatal
from ...events import flat
from ...files import json_object, open_plain, private_dir, whole_lines, write_whole
from ...settings import Host, Settings, variable
from .. import procwatch
from ..procwatch import Note, Secrets, is_loopback, stamped, started_last
from ..records import TracedSession, moment
from ..sidecar import KeptAtMost, Sidecar
from .health import Ended, Sample, read_health
from .secrets import CLAUDE_PROGRAM

PROCESSES_SUFFIX = "procs"
PROCESSES_LABEL = "claude-airlock.processes"
RECORD_FILE = "/processes.jsonl"
# The watcher, a package that stands alone (see procwatch), and where in
# the sidecar a copy of it is mounted (see _watcher_copy): in a directory
# of its own, which Python takes it from, see __main__.py of it
WATCHER = os.path.dirname(os.path.realpath(procwatch.__file__))
WATCHER_IN_SIDECAR = "/watcher/procwatch"
# No module of the watcher is near this, what is past it is no module of
# the checkout's: the copy ends there
WATCHER_MODULE_BYTES = 1 << 20
# The records are a few hundred kB each as a rule, 20 MB at most (see
# MOST_BYTES of record.py of procwatch). Within the days kept, those of
# as many sessions as of captures (see KEPT_CAPTURES of capture.py), and
# 4 GB of them: some seven times what as many take as a rule, and of a
# run of sessions that fill their records, the latest 200. The oldest go
# first.
KEPT_RECORDS = KeptAtMost(2000, 4 << 30)
# Of a command line as shown next to a connection
SHOWN_WIDTH = 60
# How many of those a process comes from are named next to it, and of the
# others that held its connection
SHOWN_PARENTS = 3
SHOWN_OTHERS = 3
# The process of a container that started its command: docker run --init
# has it, see session.py of sandbox
INIT_PID = 1
# Where the image keeps its programs, which no session can write. Of a
# record that does not say whether a program is on the image's read-only
# root (one gVisor told of, see gvisor.py, or where the watcher could not
# tell), one under these is taken to be the image's: a session given a
# directory under one of them could put a program there, which would then
# be named as one of the image's
IMAGE_PROGRAMS = (
    "/usr/bin/",
    "/usr/sbin/",
    "/usr/lib/",
    "/usr/libexec/",
    "/usr/local/bin/",
    "/usr/local/lib/",
    "/bin/",
    "/sbin/",
    "/lib/",
    "/lib64/",
)
# What the kernel puts after the path of a program that was removed, or
# never had one (memfd_create)
DELETED = " (deleted)"
# A session shorter than this may be over before its watcher is up, which
# is then not worth a word
SOON_OVER = 5.0
# How long before a connection of the capture its process may have been
# noted to hold it, and how long after: the two are read at their own pace
HELD_WITHIN = 5.0
# Of what was noted of one place, the most that is looked through for a
# connection made there, the nearest in time first: a session can connect
# to one place as often as it likes, where every connection goes to the
# egress filter it does, and a trace looks for each connection of the
# capture. Far more than the processes that connect to one place within
# HELD_WITHIN of each other as a rule, and a few seconds for the 50,000
# connections the part of a record kept for them holds
MOST_NEAREST = 256
# Of the other processes that connected to the place of a connection told
# by where it went alone, about when it was made, how many are named after
# the one shown
SHOWN_ALIKE = 2
# A watcher that said nothing for so many of its beats has ended, or hung
SILENT_BEATS = 2.5
# How much earlier than the time of its record a watcher may have last
# looked, see ProcessRecord.looked: docker cp keeps the time to the second
COPIED_TO_THE_SECOND = 1.0
# How long before the end of its session a watcher may have last looked,
# by the time of its record, and still have looked to the end. It looks
# 25 times a second and touches the record once a second at most (see
# TOUCH_EVERY of procwatch), which the copy keeps to the second: one that
# looked to the end was last heard of within two seconds of it. The rest
# leaves room for a last look that came late, which the session can bring
# about, see Slowed. A look that takes longer, or one that never ends, is
# a watcher that stopped looking.
LOOKED_WITHIN = 5.0
# Where in the sidecar the file its watcher says aloud to is mounted, and
# the directory of those files among the records
ALOUD_FILE = "/aloud.jsonl"
ALOUD_DIR = "aloud"
# The most of what a watcher said aloud that is read at a time: more than
# it says in one look, and what it says in all is bounded, by MOST_ALOUD
# of watcher.py of procwatch and the like of it
ALOUD_READ = 4 * 1024 * 1024


class Watcher(Sidecar):
    """The sidecar that notes the processes of one session. It ends with
    the session, whose process namespace it is in, and that before it is
    collected: the session's container is removed first."""

    ENDS_WITH_SESSION: ClassVar[bool] = True
    SUFFIX: ClassVar[str] = PROCESSES_SUFFIX
    LABEL: ClassVar[str] = PROCESSES_LABEL
    RECORD: ClassVar[str] = "process record"
    FILE: ClassVar[str] = RECORD_FILE
    EXTENSION: ClassVar[str] = "jsonl"
    KEPT: ClassVar[KeptAtMost] = KEPT_RECORDS
    STOP_SECONDS: ClassVar[int | None] = 1
    MEMORY: ClassVar[str] = "128m"
    # To read as the session's user, see watcher.py of procwatch
    CAPABILITIES: ClassVar[tuple[str, ...]] = ("SETUID", "SETGID")

    @classmethod
    def directory(cls, host: Host) -> str:
        return host.state.process_records_dir

    def noted(self, file: str, end: float) -> TracedSession:
        return TracedSession(
            self.session, self.project, self.start, processes=file, end=end
        )

    def recorded(self, copied: Path) -> bool:
        return watcher_started(copied)

    def collect(self, host: Host, left_behind: bool = False) -> None:
        """As every sidecar is collected, and what its watcher said aloud
        let go of with it: the record has all of it."""
        try:
            super().collect(host, left_behind)
        finally:
            with suppress(OSError):
                os.unlink(aloud_path(host, self.name))

    def nothing_recorded(self, left_behind: bool = False) -> None:
        _say_not_recorded(self, left_behind)


def aloud_path(host: Host, watcher: str) -> str:
    """The file the watcher of that name says aloud to, see procwatch:
    among the records, where no session is given anything, its directory
    made the user's alone where it is not there."""
    private_dir(_aloud_dir(host))
    return _aloud_file(host, watcher)


def _aloud_dir(host: Host) -> str:
    return os.path.join(host.state.process_records_dir, ALOUD_DIR)


def _aloud_file(host: Host, watcher: str) -> str:
    """The file the watcher of that name says aloud to. Its name is
    docker's, which has no slash."""
    return os.path.join(_aloud_dir(host), os.path.basename(watcher) + ".jsonl")


def said_aloud(host: Host, running: Iterable[tuple[str, float]]) -> list[TracedSession]:
    """Of this project's sessions that run, each by its container and its
    start, what their watchers said aloud so far (see procwatch), each as
    a session of the record with no end, whose processes are those said.
    None of a session the file of its container is not of, see _said_of:
    the file is named by the container alone, a name the next session of
    the project takes, and a session of another project whose directory
    is named the same."""
    found = []
    for container, start in running:
        aloud = _aloud_file(host, Watcher.name_for(container))
        if not _said_of(aloud, host.project_dir, container, start):
            continue
        found.append(
            TracedSession(
                container,
                host.project_dir,
                start,
                processes=os.path.basename(aloud),
                aloud=True,
            )
        )
    return found


def _said_of(aloud: str, project: str, container: str, start: float) -> bool:
    """Whether a file said aloud to is that of a project's session in a
    container, started at a time: by its first line, the launcher's own
    (see _start_watcher), which names the session and its project, and
    says when the file was made for its watcher, which is after the
    session started. The file of an earlier session of the name was made
    before that: it is there until the watcher of the next starts, and
    for as long as that one runs without a watcher. Not a file that
    cannot be read, nor one without that line: it is nobody's."""
    try:
        with open(aloud, encoding="utf-8", errors="replace") as file:
            whose = json_object(file.readline()) or {}
    except OSError:
        return False
    made = moment(whose.get("start"))
    return (
        whose.get("note") == Note.WHOSE
        and whose.get("session") == container
        and whose.get("project") == project
        and made is not None
        and made >= start
    )


def _watcher_copy(host: Host, watcher: str) -> str:
    """A copy of the watcher's package (WATCHER) for the sidecar of that
    name to run, made before the session starts. The package is in the
    checkout, which a session can write when its project is the checkout
    or holds it (the launcher's own development): a sidecar that took it
    from there as it starts, once the session is up, would run as root
    what that session put there. The copy is in the launcher's records,
    which no session is given, of the modules alone, each a plain file
    taken by its name, not where a link leads. Readable by all, as the
    checkout's are, the state directory above keeps everyone else on the
    host out. The directory. Fatal for a module that is no plain file of
    a module's size, or cannot be read: the session's processes would go
    unrecorded by whatever put it there."""
    top = os.path.join(private_dir(host.state.watcher_files_dir), watcher)
    shutil.rmtree(top, ignore_errors=True)
    # Named as the package, which its __main__.py imports it by
    copy = os.path.join(private_dir(top), os.path.basename(WATCHER))
    os.mkdir(copy, 0o700)
    try:
        for name in sorted(os.listdir(WATCHER)):
            if name.endswith(".py"):
                _keep_module(os.path.join(WATCHER, name), os.path.join(copy, name))
    except OSError as problem:
        shutil.rmtree(top, ignore_errors=True)
        raise Fatal(
            f"cannot copy the watcher of the processes of a session from"
            f" {flat(WATCHER)}: {flat(str(problem))}. A session that can write the"
            f" checkout may have put it so, {variable('proc_log')}=0 starts one"
            " without it"
        ) from None
    os.chmod(copy, 0o755)  # noqa: S103, the sidecar's root reads it
    return copy


def _keep_module(module: str, kept: str) -> None:
    """Copy a module of the watcher, see _watcher_copy. OSError for one
    that is no plain file, or past WATCHER_MODULE_BYTES."""
    opened = open_plain(module)
    if opened is None:
        raise OSError(f"{os.path.basename(module)} is no plain file")
    with opened:
        content = opened.read(WATCHER_MODULE_BYTES + 1)
    if len(content) > WATCHER_MODULE_BYTES:
        raise OSError(
            f"{os.path.basename(module)} is past {WATCHER_MODULE_BYTES} bytes"
        )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(kept, flags, 0o600), "wb") as copy:
        copy.write(content)
        os.fchmod(copy.fileno(), 0o444)


def _start_watcher(
    host: Host,
    session: str,
    owner: str,
    image_tag: str,
    secrets: Secrets,
    package: str,
) -> Watcher:
    """Start the sidecar in the namespaces of a session that is up: its
    processes', and its network's, which is owner's (the session, or its
    capture sidecar). It runs the sandbox image, which has Python, as root
    with the two capabilities it takes to read as the session's user, and
    lets go of those itself. It is told which files hold secrets, see
    secrets.py, and given the file it says aloud to, see aloud_path,
    with whose it is as its first line and nothing else, see Note.WHOSE
    of procwatch: the watcher adds to it. It runs the copy of the
    watcher's package made for it (package, see _watcher_copy)."""
    watcher = Watcher.for_session(session, host.project_dir)
    aloud = aloud_path(host, watcher.name)
    whose = stamped(
        note=Note.WHOSE, session=session, project=watcher.project, start=watcher.start
    )
    # Made anew, the user's alone: a watcher of an earlier session of the
    # name may have left one, with what it said and the mode it had
    write_whole(aloud, whose)
    docker(
        "run",
        "--detach",
        *watcher.run_args(),
        f"--pid=container:{session}",
        f"--network=container:{owner}",
        mount_arg(package, WATCHER_IN_SIDECAR, "ro,z"),
        mount_arg(aloud, ALOUD_FILE, "z"),
        "--entrypoint=python3",
        image_tag,
        *("-I", WATCHER_IN_SIDECAR, RECORD_FILE, str(os.getuid()), str(os.getgid())),
        secrets.as_json(),
        ALOUD_FILE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return watcher


def said_since(
    path: str, offset: int, first: str | None = None
) -> tuple[list[str], int]:
    """What the watcher of a running session said aloud past a place in
    the file it says it to (see aloud_path), or what the launcher wrote
    past it in the record it keeps of a session from outside (see
    host_health.py), its lines whole, and where that leaves off: a line
    still being written is read once it is whole. The watcher's own
    record stays in the sidecar until the session is over, and a command
    run there to read it would be noted as one of the session's. Nothing
    when the file cannot be read. How much a watcher says aloud is
    bounded, see MOST_ALOUD of watcher.py of procwatch, and so is a
    record, see MOST_BYTES of record.py there: no more than ALOUD_READ
    of either is read at a time, see whole_lines.

    With first, the first line read of the file before, nothing of a file
    that does not begin with it, and the place as it was. The file a
    watcher says aloud to is let go of once its session is over, and the
    next session of the name is given one of that name, with a first line
    of its own (see _start_watcher): that one is not read on from where
    the other was read to. Asked of the file as it is opened, it is not
    another by the time it is read."""
    try:
        with open(path, "rb") as file:
            if first is not None and _first_line(file) != first:
                return [], offset
            file.seek(offset)
            read = file.read(ALOUD_READ)
    except OSError:
        return [], offset
    lines, taken = whole_lines(read, ALOUD_READ)
    return [line.decode("utf-8", "replace") for line in lines], offset + taken


def _first_line(file: BinaryIO) -> str | None:
    """The first line of an open file of lines, as said_since gives a
    line, none of one that has no whole line within ALOUD_READ."""
    line = file.readline(ALOUD_READ)
    return line[:-1].decode("utf-8", "replace") if line.endswith(b"\n") else None


def watcher_started(record: Path) -> bool:
    """Whether a watcher got as far as to watch: it says so first."""
    try:
        with open(record, encoding="utf-8", errors="replace") as file:
            return f'"{Note.STARTED.value}"' in file.readline()
    except OSError:
        return False


def _say_not_recorded(watcher: Watcher, left_behind: bool) -> None:
    """Say that a session's processes were not recorded, with what its
    watcher had to say for itself. Said when the session is over: while it
    runs the terminal is the session's. Of this launcher's session, unless
    it ended within SOON_OVER of when its watcher started. Of one whose
    launcher left its watcher behind (left_behind), collected at a later
    launch, by its name and when it started, whenever it ended: that is
    not known, and this launcher's session is another."""
    if left_behind:
        started = datetime.fromtimestamp(watcher.start)
        watcher.say(
            f"the processes of {watcher.session}, a session started"
            f" {started:%Y-%m-%d %H:%M:%S} whose launcher left it behind, were"
            " not recorded"
        )
        return
    if time.time() - watcher.start < SOON_OVER:
        return
    watcher.say(
        "the processes of this session were not recorded,"
        " CLAUDE_AIRLOCK_PROC_LOG=0 runs a session without the attempt"
    )


def _watch_when_up(
    host: Host,
    session: str,
    owner: str,
    image_tag: str,
    secrets: Secrets,
    package: str,
    started: list[Watcher],
    stop: threading.Event,
) -> None:
    """Wait for the session's container, then start its watcher from the
    copy of its package (package, see _watcher_copy): a namespace can
    only be joined once it is there, by when the launcher is waiting on
    the session, hence the thread."""
    if wait_for(lambda: container_running(session), stop):
        started.append(
            _start_watcher(host, session, owner, image_tag, secrets, package)
        )


@contextmanager
def processes_recorded(
    settings: Settings,
    host: Host,
    session: str,
    owner: str,
    image_tag: str,
    secrets: Secrets,
) -> Iterator[None]:
    """While a session runs, record its processes, and the files of
    secrets they open (see secrets.py). owner is the container whose
    network namespace the session is in."""
    if not settings.proc_log:
        yield
        return
    # Before the session starts, which could change the checkout's
    package = _watcher_copy(host, Watcher.for_session(session, host.project_dir).name)
    started: list[Watcher] = []
    try:
        with in_background(
            _watch_when_up, host, session, owner, image_tag, secrets, package, started
        ):
            yield
    finally:
        for watcher in started:
            watcher.collect(host)
        shutil.rmtree(os.path.dirname(package), ignore_errors=True)


# What is said of a process whose program could not be read: it ended
# before the watcher looked, or made itself one that is not looked into
# (prctl PR_SET_DUMPABLE), which leaves the command line it wrote for
# itself readable. The name is then its own word
UNREADABLE_PROGRAM = "NOT READABLE, it is named as it says itself"
# What is said of a process whose program the runtime did not tell (see
# gvisor.py): made by one it had not told of, whose points it dropped, or
# past those the launcher keeps track of. It has no word of its own
UNTOLD_PROGRAM = "NOT TOLD, the runtime did not say what it runs"


@dataclass(frozen=True)
class Process:
    """A process as it was noted: when, what it ran and whose child it
    is, and whether its program is the image's, on the session's
    read-only root, as the watcher could tell (see Root of procwatch),
    none where the record does not say. And whether the runtime told of
    it (told, see gvisor.py), not a watcher that looked, and the directory
    it ran in, empty where the record does not say."""

    when: float
    pid: int
    parent: int
    program: str
    argv: tuple[str, ...]
    image: bool | None = None
    told: bool = False
    cwd: str = ""

    @property
    def of_image(self) -> bool:
        """Whether its program is the image's: as the record says, else
        by where it is, see IMAGE_PROGRAMS."""
        if self.image is not None:
            return self.image
        return self.program.startswith(IMAGE_PROGRAMS) and not self.program.endswith(
            DELETED
        )

    @property
    def name(self) -> str:
        """What it is called for short: its program, by its name where
        that is the image's, else by its whole path, a program the
        session could have put there under any name (/tmp/.x/git). Where
        it could not be read, what it says it is, marked as that (git?):
        a process can keep its program from being read and call itself
        anything, see UNREADABLE_PROGRAM. A ? alone where the runtime did
        not tell that either, see UNTOLD_PROGRAM."""
        if self.program:
            return os.path.basename(self.program) if self.of_image else self.program
        return os.path.basename(self.argv[0] if self.argv else "") + "?"

    @property
    def command(self) -> str:
        """Its command line, the program named as it really is: the first
        word of a command line is the process's own to choose."""
        return " ".join([self.name, *self.argv[1:]])

    @property
    def unknown_program(self) -> str:
        """What is said of its program where that is not known: that the
        runtime did not tell it, or that it could not be read."""
        return UNTOLD_PROGRAM if self.told else UNREADABLE_PROGRAM


# What a process, a gap of the record and what held a connection are put
# in order by
_noted_when = operator.attrgetter("when")
_until = operator.attrgetter("until")
_held_when = operator.itemgetter(0)


@dataclass(frozen=True)
class Exit:
    """A process gone, as the record says: when it was seen to be, and
    how it ended where the runtime told it (see gvisor.py), the code it
    exited with or the signal that ended it. A watcher sees a process
    gone, not how it ended, which is its parent's to know: neither."""

    when: float
    pid: int
    code: int | None = None
    signal: int | None = None


@dataclass(frozen=True)
class Listener:
    """A socket that was noted to wait for connections: when, on which
    port and address, the processes that held it, and how many more did
    than the watcher named, see MOST_HOLDERS of procwatch."""

    when: float
    port: int
    address: str
    pids: tuple[int, ...]
    unnamed: int = 0

    @property
    def open(self) -> bool:
        """Whether it can be reached from outside the session: not one
        that waits on the session's own loopback alone. A session's
        network is its own, with the proxies it goes through on it, and
        the host where it is open."""
        return not is_loopback(self.address)

    @property
    def at(self) -> str:
        """Where it waits, as written: 0.0.0.0:8080, [::]:8080."""
        address = f"[{self.address}]" if ":" in self.address else self.address
        return f"tcp {address}:{self.port}"


@dataclass(frozen=True)
class Opened:
    """A file of secrets a process was noted to hold open, see Secrets
    of procwatch: when, its path as the process held it, the kind of
    secrets it holds (see secrets.py) and the process."""

    when: float
    path: str
    kind: str
    pid: int


@dataclass(frozen=True)
class Slowed:
    """What a watcher noted of its looks that came much later than they
    are meant to: by when, how many did since it last said so, how many
    seconds after the look before them in all, and the longest of those.
    What lived shorter than that in that time may not be in the record,
    which a session can bring about."""

    when: float
    looks: int
    seconds: float
    longest: float


@dataclass(frozen=True)
class Unwritten:
    """What a watcher noted of lines it could not write to its record (a
    full disk, which a session can bring about): from when and until
    when, and how many. What it saw then is not in the record."""

    since: float
    until: float
    lines: int


# When the processes that held a socket were noted, and which they were
_Holding = tuple[float, tuple[int, ...]]


@dataclass(frozen=True)
class _Near:
    """What was noted of the processes that held a connection made at a
    time, see ProcessRecord._held: the nearest to it first, whether by
    where it went alone, not by its ports, and whether there was more of
    it than was looked through, see MOST_NEAREST."""

    noted: list[_Holding]
    by_place: bool = False
    cut: bool = False


def _more(said: dict) -> int:
    """How many more processes held a socket than a line of the watcher
    names, none of a line that says nothing of it, or nothing that is a
    count."""
    more = said.get("more", 0)
    return (
        more if isinstance(more, int) and not isinstance(more, bool) and more > 0 else 0
    )


def _nearest(held: list[_Holding], when: float) -> tuple[list[_Holding], bool]:
    """Of what was noted of one place, in the order of its times, what is
    within HELD_WITHIN of a time, the nearest to it first, the earlier of
    two as near: no more than MOST_NEAREST of it, from the time outwards,
    and whether there was more. Nothing of a time that is no number."""
    found: list[_Holding] = []
    if not math.isfinite(when):
        return found, False
    after = bisect.bisect_left(held, when, key=_held_when)
    before = after - 1
    while True:
        early = when - held[before][0] if before >= 0 else math.inf
        late = held[after][0] - when if after < len(held) else math.inf
        if min(early, late) > HELD_WITHIN:
            return found, False
        if len(found) == MOST_NEAREST:
            return found, True
        if early <= late:
            found.append(held[before])
            before -= 1
        else:
            found.append(held[after])
            after += 1


@dataclass
class ProcessRecord:
    """What a watcher noted of one session."""

    # In the order they were noted
    processes: list[Process] = field(default_factory=list)
    # The processes that held each connection, by its port, the address
    # and the port at the other end, with when that was noted, the
    # earliest first: what the runtime tells of a connection under gVisor
    # has no port of the session, and one address can have thousands
    holders: dict[tuple[int, str, int], list[_Holding]] = field(default_factory=dict)
    # How many more processes held a connection than the watcher named, by
    # what it is known by and when that was noted, of those it named fewer
    # of, see MOST_HOLDERS of procwatch
    unnamed: dict[tuple[tuple[int, str, int], float], int] = field(default_factory=dict)
    # The sockets that waited for connections, in the order they were noted
    listeners: list[Listener] = field(default_factory=list)
    # The files of secrets that were held open, in the order they were
    # noted, and the kinds of secrets there were more files of than the
    # watcher notes (see MOST_OPENED of procwatch), each as the record
    # says it, an empty one where the record does not say which
    opened: list[Opened] = field(default_factory=list)
    too_many_opened: set[str] = field(default_factory=set)
    # How often the session could not start a process for its limit of
    # them, as last noted
    process_limit: int = 0
    # How the session was doing every so often, and each time a process
    # of it was ended for want of memory, see health.py
    samples: list[Sample] = field(default_factory=list)
    ended: list[Ended] = field(default_factory=list)
    # Whether it could not see which process holds a socket, and whether
    # there were more sockets than it keeps, of which it looked for none
    unreadable: bool = False
    too_many_sockets: bool = False
    # The first process that had more descriptors than the watcher looks
    # through, none when none did: what it held past them was not seen
    too_many_descriptors: int | None = None
    # Whether more files of secrets were found than the watcher knows by
    # their inode, or looks at in a directory of them: one past them held
    # under another name was not seen
    too_many_found: bool = False
    # The session's own Claude Code, by its id: the first process noted
    # to run the image's program as a child of the container's init, none
    # before one was. Any other run of that program is a command's, which
    # can start one and tell it to do anything
    claude: int | None = None
    # Each time it said that its looks came late, in the order it did
    slowed: list[Slowed] = field(default_factory=list)
    # When the watcher got to watch, none for one that did not, and when
    # it stopped noting processes at its size limit, none for one that
    # never did
    watched_from: float | None = None
    full_at: float | None = None
    # Each time lines could not be written to it, in the order it said so
    unwritten: list[Unwritten] = field(default_factory=list)
    # When it said it would say no more aloud of connections and their
    # processes, of the programs started, of the files of secrets opened
    # and of the sockets that wait for connections, each none for one
    # that did not: of what is read while a session runs, see procwatch
    hushed_at: float | None = None
    starts_hushed_at: float | None = None
    opened_hushed_at: float | None = None
    listeners_hushed_at: float | None = None
    # Every how many seconds the watcher said it was there, none for one
    # that did not say it would, and the time of the last line it wrote
    beat: float | None = None
    last_line: float = 0.0
    # Whether the watcher said it touches the record as it looks (see
    # TOUCH_EVERY of procwatch), and the time of the file the record was
    # read from: when it last looked, then, to the second. None for a
    # record not read from a file
    touches: bool = False
    looked: float | None = None
    # Of its sidecar, as its line in the record says (see TracedSession):
    # when it ended by itself before its session did, and how, or that
    # docker could not say, and when the end of its session ended it
    ended_early: float | None = None
    how_ended: str = ""
    ended_with_session: float | None = None
    # The runtime's name when the launcher wrote the record from outside
    # the session, with memory and CPU use (see host_health.py). Empty
    # for a watcher's record.
    outside: str = ""
    # Of such a record, from when the runtime told the launcher what ran
    # (see gvisor.py), none when it did not: the record has only memory
    # and CPU use then. And how many of what it would have told it said
    # it could not, as last noted
    monitored_from: float | None = None
    dropped: int = 0
    _by_pid: dict[int, list[Process]] = field(default_factory=dict, repr=False)
    # Each time a process was gone, by its id, the earliest first
    _exits: dict[int, list[Exit]] = field(default_factory=dict, repr=False)
    # When each process was noted, the earliest first: the lines of a
    # record come in that order but for a clock that was set back
    _noted_at: list[float] = field(default_factory=list, repr=False)

    def take(self, line: str) -> None:
        """Take in a line of the record. It is the watcher's own, but it
        tells of what a session chose to run: a line that does not hold
        up is passed over."""
        try:
            said = json.loads(line)
            when = float(said["t"])
            self.last_line = max(self.last_line, when)
            for key, taken in self._KINDS:
                if key in said:
                    taken(self, when, said)
                    return
            self._process(when, said)
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RecursionError,
        ):
            return

    @property
    def full(self) -> bool:
        """Whether it stopped at its size limit."""
        return self.full_at is not None

    @property
    def processes_known(self) -> bool:
        """Whether the record tells what ran: a watcher's, or one the
        runtime told the launcher of."""
        return not self.outside or self.monitored_from is not None

    @property
    def limit_ends_session(self) -> bool:
        """Whether running into the process limit ends the session as a
        whole. That is so under the runtimes the launcher records from
        outside, where the host's kernel sees a single program. Under
        Docker's own, what the session tried to start did not."""
        return bool(self.outside)

    # The notes that say something is so from then on, each with what of
    # the record keeps when
    _SINCE: ClassVar[dict[str, str]] = {
        Note.FULL: "full_at",
        Note.HUSHED: "hushed_at",
        Note.STARTS_HUSHED: "starts_hushed_at",
        Note.OPENED_HUSHED: "opened_hushed_at",
        Note.LISTENERS_HUSHED: "listeners_hushed_at",
        Note.MONITORED: "monitored_from",
    }

    def _note(self, when: float, said: dict) -> None:
        note = said["note"]
        self.unreadable |= note == Note.UNREADABLE
        self.too_many_sockets |= note == Note.TOO_MANY_SOCKETS
        self.too_many_found |= note == Note.TOO_MANY_FOUND
        # Each as first said, should a line say it again
        since = self._SINCE.get(note)
        if since is not None and getattr(self, since) is None:
            setattr(self, since, when)
        if note == Note.TOO_MANY_OPENED:
            self.too_many_opened.add(str(said.get("secret", "")))
        if note == Note.TOO_MANY_DESCRIPTORS and self.too_many_descriptors is None:
            self.too_many_descriptors = int(said.get("pid", 0))
        if note == Note.UNWRITTEN:
            gap = Unwritten(
                float(said["since"]), float(said["until"]), int(said["lines"])
            )
            # Not one that says nothing, or what is no length of time
            if gap.lines > 0 and gap.since <= gap.until < math.inf:
                self.unwritten.append(gap)
        if note == Note.STARTED:
            self._started(when, said)

    def _started(self, when: float, said: dict) -> None:
        """Take the note that the watcher started, or the launcher of a
        record of its own: how often it says it is there, whether its
        looks touch the record, and who it is told by of a session it
        records from outside."""
        beat = said.get("beat")
        if isinstance(beat, (int, float)) and not isinstance(beat, bool):
            self.beat = float(beat) if beat > 0 else None
        touched = said.get("touched")
        self.touches = (
            isinstance(touched, (int, float))
            and not isinstance(touched, bool)
            and touched > 0
        )
        self.outside = str(said.get("outside", ""))
        if self.watched_from is None:
            self.watched_from = when

    def _limit(self, _when: float, said: dict) -> None:
        if said["limit"] == "pids":
            self.process_limit = max(self.process_limit, int(said["hits"]))

    def _health(self, when: float, said: dict) -> None:
        health = read_health(when, said)
        if isinstance(health, Sample):
            self.samples.append(health)
        elif health:
            self.ended.append(health)

    def _slowed(self, when: float, said: dict) -> None:
        slow = said["slow"]
        found = Slowed(
            when, int(slow["looks"]), float(slow["seconds"]), float(slow["longest"])
        )
        # Not one that says nothing, or what is no length of time
        if found.looks > 0 and 0 < found.longest <= found.seconds < math.inf:
            self.slowed.append(found)

    def _listener(self, when: float, said: dict) -> None:
        pids = tuple(int(pid) for pid in said["pids"])
        more = _more(said)
        self.listeners.append(
            Listener(when, int(said["listen"]), str(said["on"]), pids, more)
        )

    def _opened(self, when: float, said: dict) -> None:
        pids = [int(pid) for pid in said["pids"]]
        self.opened.append(
            Opened(when, str(said["opened"]), str(said["secret"]), pids[0])
        )

    def _dropped(self, _when: float, said: dict) -> None:
        self.dropped = max(self.dropped, int(said["dropped"]))

    def _connection(self, when: float, said: dict) -> None:
        key = (int(said["port"]), str(said["to"]), int(said["to_port"]))
        pids = tuple(int(pid) for pid in said["pids"])
        # By when, which a time that is no number would not keep in order
        if math.isfinite(when):
            bisect.insort(
                self.holders.setdefault(key, []), (when, pids), key=_held_when
            )
            more = _more(said)
            if more:
                self.unnamed[(key, when)] = more

    def _process(self, when: float, said: dict) -> None:
        argv = tuple(str(argument) for argument in said["argv"])
        image = said.get("image")
        cwd = said.get("cwd")
        found = Process(
            when,
            int(said["pid"]),
            int(said["ppid"]),
            str(said["exe"]),
            argv,
            image if isinstance(image, bool) else None,
            told=bool(self.outside),
            cwd=cwd if isinstance(cwd, str) else "",
        )
        self.processes.append(found)
        if (
            self.claude is None
            and found.parent == INIT_PID
            and found.program == CLAUDE_PROGRAM
        ):
            self.claude = found.pid
        # By when each was noted, so that what a pid was at a time is
        # found without going through all it was: a process that writes
        # its own command line anew is noted as often as it likes
        bisect.insort(self._by_pid.setdefault(found.pid, []), found, key=_noted_when)
        bisect.insort(self._noted_at, when)

    def _exited(self, when: float, said: dict) -> None:
        code, signal = said.get("code"), said.get("signal")
        gone = Exit(
            when,
            int(said["exit"]),
            code if type(code) is int else None,
            signal if type(signal) is int else None,
        )
        bisect.insort(self._exits.setdefault(gone.pid, []), gone, key=_noted_when)

    # What a line of the record tells of, by the key only such a line
    # has, in the order they are looked for. A line with none of them is
    # a process. See procwatch for the lines.
    _KINDS: ClassVar[
        tuple[tuple[str, Callable[[ProcessRecord, float, dict], None]], ...]
    ] = (
        ("note", _note),
        ("limit", _limit),
        ("health", _health),
        ("oom", _health),
        ("slow", _slowed),
        ("listen", _listener),
        ("opened", _opened),
        ("dropped", _dropped),
        ("port", _connection),
        ("exit", _exited),
    )

    def process(self, pid: int, when: float) -> Process | None:
        """What a process id was at a time: the last it was noted as up
        to then, the first when it was only noted later."""
        known = self._by_pid.get(pid)
        if not known:
            return None
        at = bisect.bisect_right(known, when, key=_noted_when)
        return known[at - 1] if at else known[0]

    def exit_of(self, process: Process) -> Exit | None:
        """When a process was gone and how it ended, as far as the record
        says: none where it ran on to the end of the record, or became
        another program, which ends no process. The first time its id was
        gone after it was noted."""
        gone = self._exits.get(process.pid)
        if not gone:
            return None
        at = bisect.bisect_left(gone, process.when, key=_noted_when)
        if at == len(gone):
            return None
        found = gone[at]
        noted = self._by_pid.get(process.pid, [])
        after = bisect.bisect_right(noted, process.when, key=_noted_when)
        if after < len(noted) and noted[after].when <= found.when:
            return None
        return found

    def lineage(self, pid: int, when: float) -> list[Process]:
        """A process and those it comes from, itself first."""
        found: list[Process] = []
        seen: set[int] = set()
        while pid not in seen:
            seen.add(pid)
            process = self.process(pid, when)
            if process is None:
                break
            found.append(process)
            pid = process.parent
        return found

    def is_claude(self, process: Process) -> bool:
        """Whether a process is the session's own Claude Code, see
        claude: that one, while it runs the image's program."""
        return process.pid == self.claude and process.program == CLAUDE_PROGRAM

    def holder(
        self, source_port: int, address: str, port: int, when: float
    ) -> list[Process]:
        """The process that held a connection made at a time and those it
        comes from, none when no process was noted to hold it. Of several
        that hold it the one started last, the last of them as the watcher
        lists them (see started_last of procwatch): a socket is handed
        down, the one that made it is as a rule the last of the line. Of
        a connection told by where it went alone, the one noted nearest
        in time, which others may have made as well, see also_connected."""
        return self.holders_of(source_port, address, port, when)[0]

    def holders_of(
        self, source_port: int, address: str, port: int, when: float
    ) -> tuple[list[Process], list[Process]]:
        """The process that held a connection made at a time and those it
        comes from (see holder), and the other processes that held it, but
        those it comes from: one that made it and handed it to a process
        it did not start, which the line of the first does not name. In
        the order the watcher lists them, an id the record has no process
        of as a process of that id alone."""
        noted = self._held(source_port, address, port, when).noted
        if not noted:
            return [], []
        at, pids = noted[0]
        return self._held_by(pids, at)

    def also_connected(
        self, source_port: int, address: str, port: int, when: float
    ) -> tuple[list[Process], bool]:
        """Of a connection told by where it went alone (see _held), the
        other processes that connected to the same place within
        HELD_WITHIN of when it was made, but the one holders_of names, the
        nearest in time first, each as the record has it then, and whether
        there may be more than those, past MOST_NEAREST of what was noted
        there. Any of them may have made it: what the runtime tells of a
        connect says neither which connection of the place it made, nor
        whether its socket was one of TCP, and where every connection goes
        to the egress filter, the processes that run side by side connect
        to one place. None where its ports tell which process held it."""
        near = self._held(source_port, address, port, when)
        if not near.by_place:
            return [], False
        found: dict[int, Process] = {}
        for at, pids in near.noted:
            if pids:
                pid = started_last(pids)
                if pid not in found:
                    found[pid] = self.process(pid, at) or Process(at, pid, 0, "", ())
        return list(found.values())[1:], near.cut

    def unnamed_holders(
        self, source_port: int, address: str, port: int, when: float
    ) -> int:
        """How many more processes held a connection made at a time than
        the watcher named, see MOST_HOLDERS of procwatch: the one that
        made it can be among them."""
        near = self._held(source_port, address, port, when)
        if not near.noted or near.by_place:
            return 0
        return self.unnamed.get(((source_port, address, port), near.noted[0][0]), 0)

    def told_by_place(
        self, source_port: int, address: str, port: int, when: float
    ) -> bool:
        """Whether the process holders_of names of a connection made at a
        time is the one that connected to where it went nearest in time,
        as gVisor tells it (see _held), not the one that held its socket:
        a guess by the clock, which a connection made with no connect told
        (TCP Fast Open) has of whoever connected there about then."""
        return self._held(source_port, address, port, when).by_place

    def _held_by(
        self, pids: tuple[int, ...], at: float
    ) -> tuple[list[Process], list[Process]]:
        """Of the processes that held a socket at a time, the one started
        last and those it comes from, and the others, see holders_of."""
        if not pids:
            return [], []
        lineage = self.lineage(started_last(pids), at)
        line = {process.pid for process in lineage}
        others = [
            self.process(pid, at) or Process(at, pid, 0, "", ())
            for pid in dict.fromkeys(pids)
            if pid not in line
        ]
        return lineage, others

    def listener_holders(
        self, listener: Listener
    ) -> tuple[list[Process], list[Process]]:
        """The processes that held a socket that waited for connections, as
        holders_of has them of a connection."""
        return self._held_by(listener.pids, listener.when)

    def hidden_holder(
        self, source_port: int, address: str, port: int, when: float
    ) -> bool:
        """Whether a connection made at a time was only ever noted
        without a process that holds it: the watcher saw it and could
        look into none that did, see procwatch."""
        noted = [pids for _, pids in self._held(source_port, address, port, when).noted]
        return bool(noted) and not any(noted)

    def _held(self, source_port: int, address: str, port: int, when: float) -> _Near:
        """What was noted of the processes that held a connection made at
        a time: by its ports, else by where it went alone, as the runtime
        tells of a connection (see gvisor.py), without the port it was
        made from. Those within HELD_WITHIN of the time, the nearest to it
        first, see _nearest."""
        for key in ((source_port, address, port), (0, address, port)):
            noted, cut = _nearest(self.holders.get(key, []), when)
            if noted:
                return _Near(noted, by_place=key[0] == 0, cut=cut)
        return _Near([])

    def sidecar_ended(self, session: TracedSession) -> None:
        """Take what the line of the record says of how the sidecar that
        wrote the record ended, see TracedSession."""
        self.ended_early = session.ended_early
        self.how_ended = session.how_ended
        self.ended_with_session = session.ended_with_session

    @property
    def heard(self) -> float:
        """When its watcher was last heard of: its last line, or the last
        look the time of its record tells of, of one that touches it."""
        if self.touches and self.looked is not None:
            return max(self.last_line, self.looked - COPIED_TO_THE_SECOND)
        return self.last_line

    @property
    def covered_until(self) -> float:
        """Until when the record can tell what ran, as far as is known:
        when its watcher was last heard of, of one whose looks touch it,
        and of one whose sidecar docker could not say had run to the end
        (see how_ended), and not past when that ended before its session
        did. Of a record that tells none of these, see silent_from."""
        not_known = bool(self.how_ended) and self.ended_early is None
        touched = self.touches and self.looked is not None
        until = self.heard if touched or not_known else math.inf
        return min(until, math.inf if self.ended_early is None else self.ended_early)

    def silent_from(self, until: float) -> float | None:
        """When its watcher was last heard of, if what ran from then to a
        time is missing from the record: its sidecar ended before its
        session did, as docker said, or its watcher stopped looking before
        the end of its session ended it, by the time of the record each
        look touches (see LOOKED_WITHIN). Of a record that can tell
        neither, when it said nothing for longer than it ever goes without
        a word. None for one heard of to the last, or that never said how
        often it would be. Asked of the time its session ended, a record
        with nothing in it past a point reads as a session that ran
        nothing."""
        if self.watched_from is None:
            return None
        if self.ended_early is not None:
            return min(self.heard, self.ended_early)
        ended = self.ended_with_session
        if self.touches and self.looked is not None and ended is not None:
            return self.heard if ended - self.heard > LOOKED_WITHIN else None
        return self.heard if self._beats_missed(until) else None

    def _beats_missed(self, until: float) -> bool:
        """Whether its watcher was not heard of for longer before a time
        than it ever goes without a word, see SILENT_BEATS."""
        if not self.beat or not math.isfinite(until):
            return False
        return until > self.heard + self.beat * SILENT_BEATS

    def noted_processes(
        self, start: float, end: float, within: float = 0.0
    ) -> bool | None:
        """Whether a process was noted between two times, or within so
        many seconds of them. None when the record cannot tell: the
        launcher wrote it from outside the session, or its watcher was
        not up yet at the first of them, had stopped noting processes by
        the second, or could not write some of them in between. And past
        what the record covers (see covered_until), or after its watcher
        went silent."""
        if not self.processes_known or self.watched_from is None:
            return None
        if start < max(self.watched_from, self.monitored_from or 0.0):
            return None
        if self.full_at is not None and end > self.full_at:
            return None
        if end + within > self.covered_until or self._beats_missed(end):
            return None
        # The gaps come in the order of their times: the first that ends
        # from the start on is the one that may be in between
        at = bisect.bisect_left(self.unwritten, start - within, key=_until)
        if at < len(self.unwritten) and self.unwritten[at].since <= end + within:
            return None
        first = bisect.bisect_left(self._noted_at, start - within)
        return first < len(self._noted_at) and self._noted_at[first] <= end + within


def read_record(path: Path) -> ProcessRecord:
    """What a record file says ran, with the time of the file: docker cp
    keeps it, see ProcessRecord.looked. Raises OSError when it cannot be
    read."""
    record = ProcessRecord()
    with open(path, encoding="utf-8", errors="replace") as file:
        for line in file:
            record.take(line)
        record.looked = os.fstat(file.fileno()).st_mtime
    return record


def shown_lineage(lineage: list[Process]) -> str:
    """A process next to its connection: its id and command line, then
    the names of those it comes from."""
    first = lineage[0]
    command = first.command
    if len(command) > SHOWN_WIDTH:
        command = command[: SHOWN_WIDTH - 3] + "..."
    parents = "".join(f" < {parent.name}" for parent in lineage[1 : SHOWN_PARENTS + 1])
    return f"[{first.pid}] {command}{parents}"


def shown_others(
    others: list[Process], named: Callable[[Process], str] | None = None
) -> str:
    """The other processes that held a connection (see holders_of), as
    said after the one shown and those it comes from: each by its id and
    name, or what named calls it, no more than SHOWN_OTHERS of them, and
    how many more there were. Empty for none."""
    shown = "".join(
        f" + [{other.pid}] {named(other) if named else other.name}"
        for other in others[:SHOWN_OTHERS]
    )
    more = len(others) - SHOWN_OTHERS
    return shown + (f" + {more} more" if more > 0 else "")


def shown_alike(
    alike: list[Process],
    cut: bool,
    named: Callable[[Process], str] | None = None,
) -> str:
    """The other processes that connected to the place of a connection
    told by where it went alone, about when it was made (see
    ProcessRecord.also_connected), as said after the one shown, for that
    to read as one of them: each by its id and name, or what named calls
    it, no more than SHOWN_ALIKE of them, and how many more there were,
    or that there were more where not all was looked through (cut).
    Empty for none."""
    shown = "".join(
        f", [{other.pid}] {named(other) if named else other.name}"
        for other in alike[:SHOWN_ALIKE]
    )
    more = len(alike) - SHOWN_ALIKE
    if cut:
        return shown + " and more"
    return shown + (f" and {more} more" if more > 0 else "")


def record_path(host: Host, session: TracedSession) -> Path | None:
    """Where the record of a session's processes is, or what its watcher
    said aloud so far of one that runs (see said_aloud), whether or not
    it is still there. None for a session without one."""
    if not session.processes:
        return None
    directory = _aloud_dir(host) if session.aloud else host.state.process_records_dir
    return Path(directory, session.processes)


def session_record(host: Host, session: TracedSession) -> ProcessRecord | None:
    """The record of a session's processes, with how the sidecar that
    wrote it ended, none when it has none or it is no longer kept."""
    path = record_path(host, session)
    if path is None:
        return None
    try:
        record = read_record(path)
    except OSError:
        return None
    record.sidecar_ended(session)
    return record
