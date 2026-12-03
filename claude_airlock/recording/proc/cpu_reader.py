"""The reader of the CPU each process of a session used, which the
launcher runs inside a session under gVisor, see cpu_inside.py. Its text
is given to the image's Python on its standard input, so it stands
alone: the standard library and nothing of the launcher's.

Every READ_EVERY seconds it says, as a line of JSON, the ticks of a
second and for each process of /proc (gVisor's kernel's, in the session)
its pid, when it started and the ticks of CPU it used, itself left out,
no more than MOST_READ of them. It ends when what it writes to is
closed, or when its sleeps no longer last, see SHORT_SLEEPS_MOST."""

from __future__ import annotations

import json
import os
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
# and when it started, which tells it from a later one of its pid. The
# same as those of procwatch's cgroup.py
UTIME, STIME, STARTED = 11, 12, 19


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
            with open(f"{proc}/{name}/stat", "rb") as stat:
                said = stat.read(STAT_BYTES).rsplit(b")", 1)[1].split()
            ticks = int(said[UTIME]) + int(said[STIME])
            found.append([int(name), int(said[STARTED]), ticks])
        except (OSError, IndexError, ValueError):
            continue
    return found


def main() -> None:
    own, ticks = os.getpid(), os.sysconf("SC_CLK_TCK")
    short = 0
    while short < SHORT_SLEEPS_MOST:
        sys.stdout.write(json.dumps([ticks, used("/proc", own)]) + "\n")
        sys.stdout.flush()
        began = time.monotonic()
        time.sleep(READ_EVERY)
        slept = time.monotonic() - began
        short = short + 1 if slept < READ_EVERY / 2 else 0


if __name__ == "__main__":
    main()
