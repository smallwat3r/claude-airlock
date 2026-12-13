"""What /proc says of a process, as it is kept: when it started, its parent,
its program and its command line, each as long as the record keeps it, and
whether it exits.
The program and the command line are the session's to make as long as it
likes, gVisor tells them as they are, see gvisor.py. What is read of a
process is bounded too, its command line and its descriptors are as long
as it likes: the watcher runs in a sidecar of little memory, which a read
of them whole could take all of. And where its program is: on the image's
read-only root, or where the session could have put it, see Root."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Sequence

# What is kept of a command line: so many arguments, of so many characters
# each and in all. A command line is the session's to make as long as it
# likes, and a few hundred long ones must not be what fills the record.
MOST_ARGUMENTS = 64
MOST_ARGUMENT = 512
MOST_COMMAND = 2048
# What stands for the rest of a command line that was cut
CUT = "..."
# What a process is called for short, see Watch.name_of of watcher.py, is
# cut to so many characters
NAME_LENGTH = 64
# What a process is as it is read, see process: when it started, its
# parent, its program, its command line and whether it exits
ProcessRead = tuple[str, int, str, list[str], bool]
# How the kernel says a process exits, which it cannot say of itself: by
# the flag set as it starts to (PF_EXITING, in the flags of its stat),
# and by its state once it has, a zombie its parent has not waited for
# or one on its way out
EXITING = 0x4
EXITED = (b"Z", b"X")


# The most that is read of a file of /proc: what the kernel writes there of
# a process or a cgroup is a few lines
MOST_READ = 1024 * 1024
# The most that is read of a command line: what is kept of it is far less
# (MOST_COMMAND characters, of four bytes at most each), this leaves room
# for long arguments ahead of those that are kept. A process can say its
# command line is any part of its memory (prctl PR_SET_MM), as large as
# that, more than execve takes and than the sidecar has
MOST_COMMAND_READ = 32 * 1024
# The descriptors of a process that are looked through, no more: as many
# as the session's limit of open files lets a process hold (--ulimit
# nofile, see session.py of sandbox), so this is only reached where that
# limit did not hold. They are walked one at a time, a list of them all
# is as long as the process likes
MOST_DESCRIPTORS = 65_536
# The most that is read of the mounts of a process: a session has a few
# dozen, a line each. Past that, where they are is not known
MOST_MOUNTS_READ = 256 * 1024
# What the kernel puts after the path of a file that was removed, or that
# never had one (memfd_create)
DELETED = " (deleted)"


def read(path: str, most: int = MOST_READ) -> bytes:
    """A file of /proc, no more of it than most bytes."""
    with open(path, "rb") as file:
        return file.read(most)


def process(pid: int) -> ProcessRead | None:
    """When a process started (in ticks, only good to compare), its
    parent, its program, its command line and whether it exits, none for
    one that is gone. No more of the command line is read than
    MOST_COMMAND_READ, what is past that is cut. As it exits, the kernel
    takes its program and command line away, they read empty then: whether
    it exits is read after them, and once the kernel says so it always
    does, so they are of a process that was not exiting unless it says."""
    try:
        raw = read(f"/proc/{pid}/cmdline", MOST_COMMAND_READ + 1)
    except OSError:
        return None
    try:
        program = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        # A kernel thread, or one that is not the user's to look into
        program = ""
    try:
        # After the name of the command, which can hold anything
        stat = read(f"/proc/{pid}/stat").rsplit(b")", 1)[1].split()
        started, parent = stat[19].decode(), int(stat[1])
        exiting = stat[0] in EXITED or bool(int(stat[6]) & EXITING)
    except (OSError, IndexError, ValueError):
        return None
    cut = len(raw) > MOST_COMMAND_READ
    argv = command_line(raw[:MOST_COMMAND_READ], cut)
    return started, parent, kept_path(program), argv, exiting


def working_directory(proc: str, pid: int) -> str:
    """The directory a process runs in, as kept (see kept_path), empty for
    one that is gone or not the user's to look into, as its program is."""
    try:
        return kept_path(os.readlink(f"{proc}/{pid}/cwd"))
    except OSError:
        return ""


def kept_path(path: str) -> str:
    """A path as it is kept, of a program or of a file of secrets: its
    first MOST_ARGUMENT characters, and CUT in the place of the rest.
    Where a file is is the session's to choose, as long as a path."""
    return path[:MOST_ARGUMENT] + CUT if len(path) > MOST_ARGUMENT else path


def command_line(raw: bytes, cut: bool = False) -> list[str]:
    """A command line as it is kept, see MOST_COMMAND: its arguments from
    the first on, and CUT in the place of what there was no room for, or
    of what was not given, where raw is cut short itself (cut). Those
    past MOST_ARGUMENTS are not taken apart, a command line can hold
    hundreds of thousands."""
    given = raw.split(b"\0", MOST_ARGUMENTS)
    if given and not given[-1]:
        given.pop()
    argv: list[str] = []
    room = MOST_COMMAND
    cut |= len(given) > MOST_ARGUMENTS
    for argument in given[:MOST_ARGUMENTS]:
        if not room:
            cut = True
            break
        whole = argument.decode("utf-8", "replace")
        kept = whole[: min(MOST_ARGUMENT, room)]
        cut |= len(kept) < len(whole)
        argv.append(kept)
        room -= len(kept)
    return [*argv, CUT] if cut else argv


class Descriptors:
    """The descriptors of a process, each by the path of its link under
    /proc, walked one at a time and no more than MOST_DESCRIPTORS of them.
    Once walked, whether they could be listed at all, and whether there
    were more than that (passed_over): whatever was past them, a socket
    or a file of secrets, was not looked at."""

    def __init__(self, proc: str, pid: int) -> None:
        self._directory = f"{proc}/{pid}/fd"
        self.listed = False
        self.passed_over = False

    def __iter__(self) -> Iterator[str]:
        try:
            with os.scandir(self._directory) as entries:
                self.listed = True
                for walked, entry in enumerate(entries):
                    if walked == MOST_DESCRIPTORS:
                        self.passed_over = True
                        return
                    yield entry.path
        except OSError:
            # Gone, or not the watcher's to look into
            return


def _unescaped(field: bytes) -> str:
    """A path as the list of mounts writes it: a space, a tab, an end of
    line and a backslash as their numbers, in octal."""
    return os.fsdecode(
        re.sub(rb"\\([0-7]{3})", lambda found: bytes([int(found[1], 8)]), field)
    )


class Root:
    """The root of the session's processes, as the list of the mounts of
    one of them has it (/proc/PID/mountinfo): its device, whether it is
    read-only, as docker --read-only makes it, and where the other mounts
    are. A program on it and under none of those is the image's, nothing
    of the session could have put it there. One elsewhere could have been,
    under any name: in a tmpfs, the project, a file of no directory at all
    (memfd_create). A session cannot mount anything of its own, it has no
    capability to."""

    def __init__(self, device: int, read_only: bool, others: Sequence[str]) -> None:
        self._device = device
        self._read_only = read_only
        self._others = tuple(others)

    @classmethod
    def of(cls, proc: str, pid: int) -> Root | None:
        """The root of a process, none when its mounts cannot be read, or
        not whole, or say none."""
        try:
            listed = read(f"{proc}/{pid}/mountinfo", MOST_MOUNTS_READ + 1)
        except OSError:
            return None
        if len(listed) > MOST_MOUNTS_READ:
            return None
        root: tuple[int, bool] | None = None
        others = []
        for line in listed.splitlines():
            # Its id, its parent's, its device, where in its file system,
            # where it is mounted, how
            fields = line.split(b" ")
            if len(fields) < 6:
                continue
            place = _unescaped(fields[4])
            if place != "/":
                others.append(place)
                continue
            try:
                major, minor = (int(number) for number in fields[2].split(b":"))
            except ValueError:
                return None
            # The last mounted there is the one seen
            root = (os.makedev(major, minor), b"ro" in fields[5].split(b","))
        if root is None:
            return None
        return cls(*root, others)

    def holds(self, proc: str, pid: int, program: str) -> bool | None:
        """Whether the program a process runs, as the record keeps it
        (see kept_path), is the image's: on a root that is read-only, by
        its path under no other mount, and by the file the kernel runs
        on the root's device. Not one whose path was cut, nor a file that
        was removed, which is no longer where its path says. None when
        that cannot be told: the process is gone."""
        if not self._read_only or not program.startswith("/"):
            return False
        if len(program) > MOST_ARGUMENT or program.endswith(DELETED):
            return False
        for other in self._others:
            if program == other or program.startswith(other.rstrip("/") + "/"):
                return False
        try:
            return os.stat(f"{proc}/{pid}/exe").st_dev == self._device
        except OSError:
            return None
