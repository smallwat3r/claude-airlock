"""The watcher, as the sidecar runs it (see __main__.py): it notes what
runs in a session and which process holds each of its TCP connections,
in the lines of the record the package tells of.

It looks, it is not told: nothing short of privileges a sidecar should not
have reports every start of a process. So it reads /proc many times a
second, and what lived shorter than the time between two looks can be
missed. What it does note is what was there.

It runs as root, so that the session, which shares its process namespace,
can neither stop it nor reach its file. To read what a process of the
session holds takes that user's rights though, or capabilities: it takes
the user's identity for file access alone (setfsuid), and lets go of every
capability."""

from __future__ import annotations

import contextlib
import ctypes
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TextIO, TypedDict

from .addresses import RESOLVER, is_loopback
from .cgroup import LIMITS_EVERY, Health, limit_hits
from .linked import Linked, identity
from .proc import (
    NAME_LENGTH,
    Descriptors,
    ProcessRead,
    Root,
    kept_path,
    process,
    working_directory,
)
from .record import HEARTBEAT_EVERY, LineFile, Made, Note, Room, Unwritten, stamped
from .rules import OpenedOnce, Secrets, Telling
from .tables import Holders, Socket, Sockets, sockets, started_last, watched

# Seconds between two looks
INTERVAL = 0.04
# A look that comes later than this after the one before it is late. What
# a look takes is the session's to set: its sockets are read at each, and
# the descriptors of all its processes when a socket is new, so a session
# with enough of either has the looks come as far apart as it likes, and
# what it runs between two of them goes unseen. That cannot be kept from
# it, so it is noted: at once when a look first comes late, then no more
# often than every SLOW_EVERY seconds.
SLOW = 3 * INTERVAL
SLOW_EVERY = 10.0
# A process is looked at each time while it is this young, it is as a rule
# right after it was made that it becomes another program, then this often.
# And each time it holds a socket that is new, before that is said: a
# process can wait for longer, then become another program and connect
YOUNG = 2.0
SETTLED_EVERY = 0.5
# How often the holder of a socket is looked for before it is given up on
MOST_TRIES = 3
# A look touches the record, once in so many seconds at most: the time of
# its file then says when the watcher last looked, which a line every
# HEARTBEAT_EVERY cannot. Docker cp keeps that time, to the second, for the
# launcher to tell a watcher that hung or ended before its session did from
# one that had nothing to note, see processes.py
TOUCH_EVERY = 1.0
# The mode of the record once it is given the session's group: its owner's,
# root's, to read and write, the group's to write alone, which a change of
# its time to now takes of whoever is not its owner, see _take_identity
TOUCHED_MODE = 0o620
# The processes that hold a socket that are named: the one started first,
# and the ones started last. How many more there were is said with them
# ("more"): a program can have any number of processes it starts inherit
# its socket before it connects, and the one that made it was the first
# left out of those started last.
MOST_HOLDERS = 8
# Of the process that holds a socket, how many of those it comes from are
# said aloud with it: as many as are shown next to a connection
SAID_PARENTS = 3
# What is said aloud of the connections and of their processes stops at
# this size, with a last word that it did. The record goes on, it is what
# is said aloud that is kept on the host.
MOST_ALOUD = 2 * 1024 * 1024
# And of the programs started, apart: a session that starts many does not
# hush what is said of its connections
MOST_ALOUD_STARTED = 4 * 1024 * 1024
# And of the files of secrets opened, and of the sockets that wait for
# connections, each apart and with the processes that hold them: a
# session makes as many connections and has as many sockets wait as it
# likes, and is not to hush what is said of the secrets its processes
# open that way. A file opened is a few hundred bytes with its process,
# and no more than MOST_OPENED of rules.py of each kind are noted
MOST_ALOUD_OPENED = 2 * 1024 * 1024
MOST_ALOUD_WAITING = 1024 * 1024
# The version of the header capset is given, see _take_identity
_CAPABILITY_VERSION_3 = 0x20080522


def _take_identity(uid: int, gid: int, record: int) -> None:
    """Read files as the session's user from here on, and hold no
    capability. The process stays root's, so not the session's to signal
    or to look into.

    The record, root's descriptor, is first given the session's group to
    write, while the watcher is still its owner and in that group: it is
    then the watcher's to touch as that user (see Watch.start), a change
    of a file's time being its owner's or for whoever can write it. That
    opens it to no session: it is in the sidecar's own file system, which
    only a process that can look into the watcher reaches. Where it cannot
    be done the record is not touched, and says so."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.setfsgid(gid)
    with contextlib.suppress(OSError):
        os.fchown(record, -1, gid)
        os.fchmod(record, TOUCHED_MODE)
    libc.setfsuid(uid)
    # setfsuid does not say whether it worked, asking again does
    if libc.setfsuid(uid) != uid:
        raise OSError("could not take the identity of the session's user")

    class Header(ctypes.Structure):
        _fields_ = (("version", ctypes.c_uint32), ("pid", ctypes.c_int))

    none = (ctypes.c_uint32 * 6)()
    header = Header(_CAPABILITY_VERSION_3, 0)
    if libc.capset(ctypes.byref(header), ctypes.byref(none)) != 0:
        raise OSError(ctypes.get_errno(), "could not drop the capabilities")


def _new(current: Sockets, noted: set[Socket]) -> Sockets:
    """The sockets of a look that were not noted yet. Of those noted, the
    ones that are not there any more are let go of. Told apart by their
    inode as well as their ports: a session that closes a connection and
    makes another on the same ports between two looks, or while the
    first is still listed, has made a new one all the same, which a
    process of its own may hold."""
    noted.intersection_update(current.items())
    return {key: inode for key, inode in current.items() if (key, inode) not in noted}


@dataclass
class Voice:
    """What is said aloud of one kind of line, which the session chooses
    how many of there are and which is kept until it is over: no more of
    them than most, then a last word that no more come (see Note). Counted
    as it is written, see took: while the file it is said to cannot be
    written, a full disk of the launcher's, which a session that shares
    it can bring about, nothing of it is spent, and the last word is not
    lost with the lines before it."""

    most: float
    last_word: str
    spoken: int = 0
    hushed: bool = False

    def allows(self, line: str) -> str | None:
        """What to say for a line: itself while there is room for it, the
        last word once there is not, nothing once that was said."""
        if self.hushed:
            return None
        if self.spoken + len(line) > self.most:
            return stamped(note=self.last_word)
        return line

    def took(self, said: str, line: str) -> None:
        """Count what was written for a line, as allows gave it: the line
        itself, or the last word in its place, after which nothing more
        is said."""
        self.spoken += len(said)
        self.hushed = said is not line


class InDirectory(TypedDict, total=False):
    """What a line of a process says of the directory it runs in, see
    Watch._in_directory."""

    cwd: str


class Watch:
    def __init__(
        self,
        out,
        read_process: Callable[[int], ProcessRead | None] = process,
        secrets: Secrets | None = None,
        proc: str = "/proc",
        *,
        aloud: LineFile | TextIO,
    ) -> None:
        self._out = out
        # Where it says aloud what follows a session reads, see _speak
        self._aloud = aloud
        self._proc = proc
        self._room = Room()
        # The lines that could not be written, see _write
        self._unwritten = Unwritten()
        # Not itself, nor what started it
        self._own = {os.getpid(), os.getppid()}
        # What reads a process, see process of proc.py
        self._process_of = read_process
        # Each process seen: what it was, when it was first seen and when
        # it was last looked at
        self._processes: dict[int, tuple[tuple, float, float]] = {}
        # The parent of each, and what each was when it was last said
        # aloud, as it started or next to a socket it holds, see _say_who
        self._parents: dict[int, int] = {}
        self._said: dict[int, tuple] = {}
        # What is said aloud: how the session is doing and that the
        # watcher is still there, always, and of its connections, of the
        # programs it starts, of the files of secrets it opens and of its
        # sockets that wait, each with the processes it is said with and
        # no more than so much, see Voice
        self._always = Voice(math.inf, "")
        self._of_connections = Voice(MOST_ALOUD, Note.HUSHED)
        self._of_starts = Voice(MOST_ALOUD_STARTED, Note.STARTS_HUSHED)
        self._of_opened = Voice(MOST_ALOUD_OPENED, Note.OPENED_HUSHED)
        self._of_waiting = Voice(MOST_ALOUD_WAITING, Note.LISTENERS_HUSHED)
        # Of the lines the record has no room for, none, and in their
        # place, once, the word that it is full: what reads what is said
        # aloud as the session runs is told why the programs it starts
        # stop there, see note
        self._of_room = Voice(0, Note.FULL)
        # The connections and the sockets that wait for them that were
        # noted and are still there, see _new, and how often the holder
        # of each connection not noted yet was looked for
        self._connections: set[Socket] = set()
        self._listening: set[Socket] = set()
        self._tries: dict[Socket, int] = {}
        self._holders = Holders(proc)
        self._said_unreadable = False
        # Whether it was said that the sockets were more than are kept,
        # that a process had more descriptors than are looked through, and
        # that more files of secrets were found than are known, see Linked
        self._said_too_many = False
        self._said_too_many_descriptors = False
        self._said_too_many_found = False
        # The root of the session's processes, once its mounts were read,
        # and of each process, whether its program is the image's, of
        # those where that could be told, see Root of proc.py
        self._root: Root | None = None
        self._images: dict[int, bool] = {}
        # How often the limit of processes was run into as last noted,
        # and when that was last looked at
        self._limit_hits = 0
        self._limits_seen = 0.0
        self._beat = time.monotonic()
        # When a look last touched the record, none while it does not,
        # see start
        self._touched: float | None = None
        self._health = Health(self.say, self.name_of)
        # When the look before began, and of the looks that came late
        # since that was last said, and when: how many, the seconds each
        # came after the one before it in all, and the most of those
        self._looked = 0.0
        self._late = 0
        self._late_seconds = 0.0
        self._latest = 0.0
        self._late_said = 0.0
        # Which files hold secrets, and the files of them each process was
        # seen to hold, by the process (its id and when it started), see
        # _look_at_files
        self._secrets = secrets
        self._opened = OpenedOnce()
        self._linked = Linked(secrets) if secrets is not None else None

    def name_of(self, pid: int) -> str:
        """What a process is called for short: its program, else what it
        says it is."""
        known = self._processes.get(pid)
        if not known:
            return "?"
        _, program, argv = known[0]
        return os.path.basename(program or (argv[0] if argv else "?"))[:NAME_LENGTH]

    def note(
        self, reserved: bool = False, aloud: Voice | None = None, **said: object
    ) -> bool:
        """Add a line to the record, of the part that is reserved or of
        the other, while there is room for it, see Room of record.py. A
        line said aloud goes to the file to say aloud to too, as its voice
        allows, no more of them than to the record. The word that the
        record is full is said aloud too, once, as the first line it has
        no room for is noted: a session that fills it is not to have the
        programs it starts stop there without a word. Whether the line
        was said aloud."""
        line = stamped(**said)
        fitted = self._room.fitted(line, reserved)
        if fitted is not None:
            self._write(fitted)
        if fitted is not line:
            self._speak(line, self._of_room)
            return False
        return aloud is not None and self._speak(line, aloud)

    def _write(self, line: str) -> None:
        """Write a line to the record, one that cannot be written counted
        and said once one can be, see Unwritten."""
        self._unwritten.write(self._out, self._room, line)

    def _speak(self, line: str, voice: Voice) -> bool:
        """Say a line aloud, for what follows the session as it runs: to
        the file it was given, as its voice allows. Whether it was said:
        a line not written is one nobody listens to, the record has it."""
        allowed = voice.allows(line)
        if allowed is None:
            return False
        try:
            self._aloud.write(allowed)
            self._aloud.flush()
        except (OSError, ValueError):
            # Not written, or the file is closed: not counted as said,
            # the last word least of all. A line cut short is ended by the
            # next
            return False
        voice.took(allowed, line)
        return allowed is line

    def _say_who(self, held_by: list[int], voice: Voice) -> None:
        """Say aloud which processes hold a socket or a file of secrets,
        ahead of its line: the one started last of those that hold it and
        those it comes from, then the others that hold it, each as the
        record has it, unless it was said as that before, as it started or
        next to something else it holds. By the voice of what they hold,
        as what is said of the programs started may be hushed by then, and
        of the rest that is held. Given the holders in the order they
        started, see _by_start, no more of them than MOST_HOLDERS."""
        pid = started_last(held_by) if held_by else 0
        line: list[int] = []
        for _ in range(SAID_PARENTS + 1):
            if pid in line or not self._say_process(pid, voice):
                break
            line.append(pid)
            pid = self._parents.get(pid, 0)
        for other in held_by:
            if other not in line:
                self._say_process(other, voice)

    def _say_process(self, pid: int, voice: Voice) -> bool:
        """Say aloud a process as the record has it, by the voice of what
        it holds, unless it was said as that before, see _say_who. False
        for one that is not known, or once that voice says nothing more,
        see _speak. One that was not said, as the last word came in its
        place, is said next to what else it holds, by the voice of that."""
        known = self._processes.get(pid)
        if not known or voice.hushed:
            return False
        what = known[0]
        if self._said.get(pid) != what:
            _, program, argv = what
            said = stamped(
                pid=pid,
                ppid=self._parents.get(pid, 0),
                exe=program,
                argv=argv,
                **self._of_image(pid),
            )
            if self._speak(said, voice):
                self._said[pid] = what
        return True

    def _in_directory(self, pid: int) -> InDirectory:
        """What a line of a process says of the directory it runs in, as it
        is when the process is looked at: nothing where that could not be
        read."""
        cwd = working_directory(self._proc, pid)
        return {"cwd": cwd} if cwd else {}

    def _of_image(self, pid: int) -> dict[str, bool]:
        """What a line of a process says of whether its program is the
        image's: nothing where that could not be told."""
        image = self._images.get(pid)
        return {} if image is None else {"image": image}

    def _by_start(self, pids: list[int]) -> tuple[list[int], int]:
        """Processes in the order they started, by when the kernel says
        each did, no more than MOST_HOLDERS of them, and how many more
        there were: the one started first, the socket is as a rule its
        own, and the last of the others, the one started last the last.
        Not by their ids, which start over once they reach the most there
        can be, and a long session gets there. One that was not read
        comes first."""

        def started(pid: int) -> tuple[int, int]:
            known = self._processes.get(pid)
            try:
                return (int(known[0][0]) if known else -1), pid
            except ValueError:
                return -1, pid

        ordered = sorted(pids, key=started)
        if len(ordered) <= MOST_HOLDERS:
            return ordered, 0
        kept = [ordered[0], *ordered[1 - MOST_HOLDERS :]]
        return kept, len(ordered) - len(kept)

    def say(self, **said: object) -> None:
        """Write a line on how the session is doing to the record and say
        it aloud, see note. Of the reserved part of the record, as the
        launcher writes it of a session from outside (see host_health.py):
        a session that fills the rest with processes is not to be rid of
        how it was doing, nor of the processes ended for want of memory,
        that way."""
        self.note(reserved=True, aloud=self._always, **said)

    def start(self) -> None:
        """Note that the watcher got as far as to watch, and how it tells
        that it is still there: by a line every HEARTBEAT_EVERY seconds, and
        by the time of the record, which its looks touch from now on where
        that can be done, see TOUCH_EVERY. Where it cannot, the record does
        not say they do, and its time is when it was last written."""
        if self._touch():
            self._touched = time.monotonic()
            self.note(
                reserved=True,
                note=Note.STARTED,
                beat=HEARTBEAT_EVERY,
                touched=TOUCH_EVERY,
            )
        else:
            self.note(reserved=True, note=Note.STARTED, beat=HEARTBEAT_EVERY)

    def _keep_touching(self, now: float) -> None:
        """Touch the record as a look begins, of one that is touched, no
        more often than every TOUCH_EVERY seconds."""
        if self._touched is not None and now - self._touched >= TOUCH_EVERY:
            self._touched = now
            self._touch()

    def _touch(self) -> bool:
        """Give the record the time of now without writing to it, whether
        that could be done: the record has to be a file, and the watcher's
        to touch, see _take_identity."""
        try:
            os.utime(self._out.fileno())
        except (OSError, ValueError):
            return False
        return True

    def look(self) -> None:
        now = time.monotonic()
        self._keep_touching(now)
        self._keep_pace(now)
        pids = [
            int(name)
            for name in os.listdir("/proc")
            if name.isdigit() and int(name) not in self._own
        ]
        if self._root is None and pids:
            # Of the session's init, whose mounts are every process's: a
            # session can mount nothing of its own
            self._root = Root.of(self._proc, min(pids))
        self._look_for_links(pids, now)
        self._look_at_processes(pids, now)
        connected, waiting, passed_over = sockets()
        if passed_over:
            self._passed_over()
        self._look_at_connections(connected, pids)
        self._look_at_listeners(waiting, pids)
        if now - self._beat >= HEARTBEAT_EVERY:
            # Aloud too: what follows the session knows the watcher by it
            # while the lines on how the session is doing stop, see
            # QUIET_FOR of cgroup.py
            self._beat = now
            self.note(reserved=True, aloud=self._always, note=Note.ALIVE)
        if now - self._limits_seen >= LIMITS_EVERY:
            self._limits_seen = now
            self._look_at_limits(pids)
            self._health.look(pids, now)

    def _passed_over(self) -> None:
        """Note once that there were more sockets than are kept, see
        MOST_SOCKETS."""
        if not self._said_too_many:
            self._said_too_many = True
            self.note(reserved=True, note=Note.TOO_MANY_SOCKETS)

    def _keep_pace(self, now: float) -> None:
        """Note that looks came late, see SLOW, by when this one begins:
        how many did since it was last said, how long after the look
        before them in all, and the longest of those. A word of the
        watcher's own, on what the record does not hold for it."""
        apart = now - self._looked if self._looked else 0.0
        self._looked = now
        if apart > SLOW:
            self._late += 1
            self._late_seconds += apart
            self._latest = max(self._latest, apart)
        if self._late and now - self._late_said >= SLOW_EVERY:
            said = {
                "looks": self._late,
                "seconds": round(self._late_seconds, 2),
                "longest": round(self._latest, 2),
            }
            self.note(reserved=True, slow=said)
            self._late, self._late_seconds, self._latest = 0, 0.0, 0.0
            self._late_said = now

    def _look_at_processes(self, pids: list[int], now: float) -> None:
        # Those gone since the look before, in the order they were first
        # seen: each noted as gone, for how long it ran to be known to
        # within a look
        gone = sorted(set(self._processes).difference(pids), key=self._first_seen)
        for pid in gone:
            del self._processes[pid]
            self._parents.pop(pid, None)
            self._said.pop(pid, None)
            self._images.pop(pid, None)
            self.note(exit=pid)
        for pid in pids:
            known = self._processes.get(pid)
            if known:
                _, first, last = known
                if now - first > YOUNG and now - last < SETTLED_EVERY:
                    continue
            self._look_at_process(pid, now)
            self._look_at_files(pid)

    def _look_for_links(self, pids: list[int], now: float) -> None:
        """Find the files of secrets by what the kernel knows them by, see
        Linked, under the root of the first process of the session: that
        of its container, whose init docker runs. Note once that there
        were more of them than are known."""
        linked = self._linked
        if linked is None or not pids:
            return
        linked.look(f"{self._proc}/{min(pids)}/root", now)
        if linked.too_many and not self._said_too_many_found:
            self._said_too_many_found = True
            self.note(reserved=True, note=Note.TOO_MANY_FOUND)

    def _look_at_files(self, pid: int) -> None:
        """Note each file of secrets a process holds open that it was not
        seen to hold before, said aloud with the process as a connection
        is. As often as the process is looked at: a file opened and
        closed between two looks is not seen. Once for each program, of
        a file of a name hidden from the session (see OpenedOnce). No
        more than MOST_OPENED of each kind, then a word that there were
        more of it. Of its descriptors, no more than MOST_DESCRIPTORS of
        proc.py, then a word that there were more."""
        known = self._processes.get(pid)
        if self._secrets is None or known is None:
            return
        descriptors = Descriptors(self._proc, pid)
        started, program, _ = known[0]
        for descriptor in descriptors:
            held = self._held(descriptor)
            if held is None:
                continue
            path, kind, named = held
            telling = self._opened.take(
                (pid, started), path, kind, program if named else ""
            )
            if telling is Telling.TOO_MANY:
                self.note(reserved=True, note=Note.TOO_MANY_OPENED, secret=kind)
                continue
            if telling is Telling.KNOWN:
                continue
            self._say_who([pid], self._of_opened)
            self.note(
                reserved=True,
                aloud=self._of_opened,
                opened=kept_path(path),
                secret=kind,
                pids=[pid],
            )
        if descriptors.passed_over:
            self._too_many_descriptors(pid)

    def _too_many_descriptors(self, pid: int) -> None:
        """Note once that a process had more descriptors than are looked
        through, see MOST_DESCRIPTORS of proc.py: the first that did."""
        if pid and not self._said_too_many_descriptors:
            self._said_too_many_descriptors = True
            self.note(reserved=True, note=Note.TOO_MANY_DESCRIPTORS, pid=pid)

    def _held(self, descriptor: str) -> tuple[str, str, bool] | None:
        """The file of secrets a descriptor holds, by the link of /proc it
        is, with its kind and whether it is one by its name alone (see
        Secrets.found): by the path the kernel names it by, else of a file
        held under another name, by what the kernel knows it by (see
        Linked), as the path it has among the files of secrets, none of
        which is one by its name. None for what is none."""
        try:
            path = os.readlink(descriptor)
        except OSError:
            return None
        found = self._secrets.found(path) if self._secrets else None
        if found:
            return path, *found
        linked = self._linked
        if linked is None or not linked.known or not path.startswith("/"):
            return None
        try:
            held = linked.of(identity(os.stat(descriptor)))
        except OSError:
            return None
        return None if held is None else (*held, False)

    def _look_at_process(self, pid: int, now: float) -> None:
        """Note a process when it is new, or has become another program
        since it was last looked at. One that exits becomes no other:
        what it ran is what it was last seen to run, its program and
        command line going as it exits do not make it a program of its
        own, whose exit would then be all the record tells."""
        known = self._processes.get(pid)
        found = self._process_of(pid)
        if found is None:
            return
        started, parent, program, argv, exiting = found
        if known and exiting and known[0][0] == started:
            self._processes[pid] = (known[0], known[1], now)
            return
        # A process is another one when it started at another time,
        # and another program when it runs something else
        what = (started, program, argv)
        if not known or known[0] != what:
            image = self._root.holds(self._proc, pid, program) if self._root else None
            if image is None:
                self._images.pop(pid, None)
            else:
                self._images[pid] = image
            # Said aloud as it is noted, for what follows the session to
            # list what it runs: not again as it holds a socket, see
            # _say_who
            if self.note(
                aloud=self._of_starts,
                pid=pid,
                ppid=parent,
                exe=program,
                argv=argv,
                **self._in_directory(pid),
                **self._of_image(pid),
            ):
                self._said[pid] = what
            known = (what, now, now)
            # The files of secrets it holds are noted again, as held by
            # what it is now: a shell that opens a key and becomes the
            # program that reads it is otherwise all the record names
            self._opened.forget((pid, started))
        self._processes[pid] = (what, known[1], now)
        self._parents[pid] = parent

    def _first_seen(self, pid: int) -> float:
        """When a process was first seen, by the watcher's clock."""
        return self._processes[pid][1]

    def _looked_at_again(self, held_by: list[int]) -> None:
        """Look again at the processes that hold a socket, before it is
        said who holds it: one that is not young any more is looked at
        no more than every SETTLED_EVERY seconds, and can have become the
        program that made the connection since, by an exec of a helper
        that waited for that."""
        now = time.monotonic()
        for pid in held_by:
            self._look_at_process(pid, now)

    def _look_at_connections(self, current: Sockets, pids: list[int]) -> None:
        """Note each new connection with the processes that hold it. One
        whose holder is not found is looked at again, it may be the next
        time. After MOST_TRIES it is noted without one: it is there all
        the same, held by a process that cannot be looked into, which a
        process can make itself, and a connection must not go without a
        word for that. Only those that are watched, see watched of tables.py."""
        current = {key: inode for key, inode in current.items() if watched(key)}
        new = _new(current, self._connections)
        self._tries = {
            found: n for found, n in self._tries.items() if found in new.items()
        }
        if not new:
            return
        holders = self._holders.of(set(new.values()), pids)
        self._too_many_descriptors(self._holders.passed_over)
        for found in new.items():
            key, inode = found
            held_by = holders.get(inode, [])
            if not held_by:
                self._tries[found] = self._tries.get(found, 0) + 1
                if self._tries[found] < MOST_TRIES:
                    continue
            self._connections.add(found)
            port, to, to_port = key
            self._looked_at_again(held_by)
            held_by, more = self._by_start(held_by)
            self._say_who(held_by, self._of_connections)
            self.note(
                reserved=True,
                aloud=self._of_connections,
                port=port,
                to=to,
                to_port=to_port,
                pids=held_by,
                **({"more": more} if more else {}),
            )
        if not self._holders.readable and not self._said_unreadable:
            self._said_unreadable = True
            self.note(reserved=True, note=Note.UNREADABLE)

    def _look_at_limits(self, pids: list[int]) -> None:
        """Note that the session ran into its limit of processes since
        the last look, with how often it has by now."""
        hits = limit_hits(min(pids)) if pids else None
        if hits is not None and hits > self._limit_hits:
            self._limit_hits = hits
            self.note(reserved=True, limit="pids", hits=hits)

    def _look_at_listeners(self, current: Sockets, pids: list[int]) -> None:
        """Note each socket that started to wait for connections, with
        the processes that hold it, none when those were not found: it is
        there all the same, for whatever else is on the session's network
        to connect to. One on the session's own loopback is nothing else's
        to connect to, and has no part of what is kept for those that
        are: a session opens and closes them as fast as it likes."""
        current = {key: inode for key, inode in current.items() if key[1] != RESOLVER}
        new = _new(current, self._listening)
        if not new:
            return
        holders = self._holders.of(set(new.values()), pids)
        self._too_many_descriptors(self._holders.passed_over)
        for key, inode in new.items():
            self._listening.add((key, inode))
            port, on, _ = key
            held_by = holders.get(inode, [])
            reachable = not is_loopback(on)
            self._looked_at_again(held_by)
            held_by, more = self._by_start(held_by)
            if reachable:
                self._say_who(held_by, self._of_waiting)
            self.note(
                reserved=reachable,
                aloud=self._of_waiting if reachable else None,
                listen=port,
                on=on,
                pids=held_by,
                **({"more": more} if more else {}),
            )


def _aloud_to(path: str) -> LineFile:
    """The file to say aloud to, which the launcher made and mounted:
    opened as the session's user, see _take_identity, and never made
    here, a file that is not there is not to be written (see Made). A
    line of it cut short is ended by the next, as one of the record is,
    see LineFile."""
    return LineFile(path, made=Made.NEVER)


# What the watcher is given, see _start_watcher of processes.py
USAGE = "usage: procwatch RECORD UID GID SECRETS ALOUD"


def main(args: list[str]) -> int:
    if len(args) != 5:
        print(USAGE, file=sys.stderr)
        return 2
    path, uid, gid, rules, aloud_path = args
    out = LineFile(path)
    try:
        _take_identity(int(uid), int(gid), out.fileno())
        secrets = Secrets.read(rules)
        aloud = _aloud_to(aloud_path)
        watch = Watch(out, secrets=secrets, aloud=aloud)
        watch.start()
        while True:
            watch.look()
            time.sleep(INTERVAL)
    finally:
        out.close()
