"""The reader of the CPU each process of a session used, and of whether
claude is at work, which the launcher runs inside a session under gVisor,
see cpu_inside.py of proc. Its text is given to the image's Python on its
standard input, so it stands alone: the standard library and nothing of
the launcher's, nor of this package. The watcher tells whether claude is
at work by the same function, see at_work.

Every READ_EVERY seconds it says, as a line of JSON, the ticks of a
second, for each process of /proc (gVisor's kernel's, in the session)
its pid, when it started and the ticks of CPU it used, itself left out,
no more than MOST_READ of them, and whether claude is at work. It ends
when what it writes to is closed, or when its sleeps no longer last, see
SHORT_SLEEPS_MOST."""

from __future__ import annotations

import itertools
import json
import os
import stat
import sys
import time

# Seconds between two readings
READ_EVERY = 5.0
# The reader ends once this many sleeps in a row have ended before half
# of READ_EVERY passed. A sandbox of gVisor can come back from the host's
# suspend with timers that end every sleep at once, and the reader would
# then read /proc without pause, each open and close of it an event the
# monitor tells the launcher. Its end is said on the next line on how the
# session is doing, see host_health.py
SHORT_SLEEPS_MOST = 3
# The most processes a reading says, and the most of a process's stat
# that is read, which ends with the figures after a name of 16 bytes
MOST_READ = 4096
STAT_BYTES = 4096
# Where the CPU a process used is in its stat, after the name of its
# command, which can hold anything: the ticks in user and kernel mode,
# and when it started, which tells it from a later one of its pid
UTIME, STIME, STARTED = 11, 12, 19
# Where Claude Code keeps a record of each claude of a session that runs,
# in the session's own ~/.claude (CONTAINER_CLAUDE of settings.py), a
# file each, and what the record of one says while it is at work
SESSIONS = "/home/sandbox/.claude/sessions"
AT_WORK = "busy"
# The most names of that directory that are gone through, two for each
# claude, and the most of a record that is read, which has a few hundred
# bytes and a path: both are the session's to make as long as it likes,
# and are read between two looks of the watcher
MOST_SESSIONS = 64
SESSION_BYTES = 8 * 1024


def _figures(proc: str, pid: int) -> list[bytes]:
    """What the stat of a process says after the name of its command.
    Raises OSError for one that is gone, IndexError for no stat."""
    with open(f"{proc}/{pid}/stat", "rb") as said:
        return said.read(STAT_BYTES).rsplit(b")", 1)[1].split()


def used(proc: str, own: int) -> list[list[int]]:
    """Each process of a /proc but own, as its pid, when it started and
    the ticks of CPU it used: those that can be read, no more than
    MOST_READ."""
    try:
        names = os.listdir(proc)
    except OSError:
        return []
    found: list[list[int]] = []
    for name in names:
        if len(found) >= MOST_READ:
            break
        if not name.isdigit() or int(name) == own:
            continue
        try:
            said = _figures(proc, int(name))
            ticks = int(said[UTIME]) + int(said[STIME])
            found.append([int(name), int(said[STARTED]), ticks])
        except (OSError, IndexError, ValueError):
            continue
    return found


def _record(path: str) -> dict:
    """What the record of a claude says, nothing for one that is no plain
    file, or no record: whatever is there is the session's to put, a link
    or a pipe, which would keep who opens it waiting, too."""
    try:
        opened = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        # Not through open(), which leaves the descriptor of a directory
        # open: a session could have the watcher run out of them
        if not stat.S_ISREG(os.fstat(opened).st_mode):
            return {}
        said = json.loads(os.read(opened, SESSION_BYTES))
    except (OSError, ValueError, RecursionError):
        return {}
    finally:
        os.close(opened)
    return said if isinstance(said, dict) else {}


def at_work(sessions: str, proc: str) -> bool:
    """Whether a claude of the session is at work, as its record in the
    directory given says: from a prompt until the turn it began is over,
    through what it waits for, the API, a command or a subagent. Not one
    that waits for a prompt, or for the user to answer what it asks. One
    that was killed leaves its record as it was, so only one whose process
    still runs counts, by its pid and when it started. The session can say
    what it likes there: that claude is at work has more written of it,
    that it is not leaves it to the CPU it uses, see Quiet of cgroup.py."""
    try:
        with os.scandir(sessions) as entries:
            names = [each.name for each in itertools.islice(entries, MOST_SESSIONS)]
    except OSError:
        return False
    for name in names:
        # Not the file of the token it is reached by, next to it
        if not name.endswith(".json"):
            continue
        said = _record(f"{sessions}/{name}")
        pid = said.get("pid")
        if said.get("status") != AT_WORK or not isinstance(pid, int):
            continue
        try:
            started = _figures(proc, pid)[STARTED].decode("ascii", "replace")
        except (OSError, IndexError, ValueError):
            continue
        if said.get("procStart") == started:
            return True
    return False


def main() -> None:
    own, ticks = os.getpid(), os.sysconf("SC_CLK_TCK")
    short = 0
    while short < SHORT_SLEEPS_MOST:
        said = [ticks, used("/proc", own), at_work(SESSIONS, "/proc")]
        sys.stdout.write(json.dumps(said) + "\n")
        sys.stdout.flush()
        began = time.monotonic()
        time.sleep(READ_EVERY)
        slept = time.monotonic() - began
        short = short + 1 if slept < READ_EVERY / 2 else 0


if __name__ == "__main__":
    main()
