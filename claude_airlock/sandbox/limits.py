"""Noticing that a session ran into its memory limit (CLAUDE_AIRLOCK_MEMORY).

The kernel then ends a process of the session, or the session itself, and
all that is left of it is an exit status of 137 from a container that is
removed as it ends. Docker says so as it happens, as an event of the
container: the launcher listens for those while a session runs, from
outside it, and says what it heard when the session is over. Of the
session's container by its whole name: docker gives those of every
container whose name starts with it, its sidecars among them.

That a session ran into its limit of processes (CLAUDE_AIRLOCK_PIDS) is no
event of docker's. The sidecar that notes the processes reads it from the
session's own count, see the procwatch package. Under a runtime where no
sidecar can, the launcher reads it from the cgroup of the container, see
host_health.py.

Either limit can be set to none, which is said as a session starts, see
say_unlimited."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from ..docker import FOLLOW_ENDS_IN, Follow
from ..notice import warn
from ..settings import NO_MEMORY_LIMIT, NO_PROCESS_LIMIT, Settings, variable

# The event of a container that ran out of memory, as docker names it
OUT_OF_MEMORY = "oom"
# How docker is to write each event: its time, what happened and the name
# of the container it happened to, see LimitsHit.take
EVENT_FORMAT = "{{.TimeNano}} {{.Action}} {{.Actor.Attributes.name}}"
# How long what listens to docker is given, once the session is over, to
# read what docker said as it ended
LAST_WORD = 0.3


@dataclass
class LimitsHit:
    """What a session was heard to run into, to be said when it is over:
    of its container, by its name."""

    memory: str = ""
    name: str = ""
    # How often docker said a process of it was ended for want of memory
    out_of_memory: int = 0
    # From when what docker said of it could not be heard, and why: its
    # events ended before it did and could not be read again, see Follow
    unheard: tuple[float, str] | None = None

    def take(self, line: str) -> int | None:
        """Take a line of what docker said, its time, what happened and
        to which container (see EVENT_FORMAT), and give its time, in
        nanoseconds since the epoch. Counted of the session's container
        alone, by its whole name: docker's filter of a container takes a
        name for the start of one, and gives what happened to another
        session of the project (claude-proj-2), to the session's sidecars
        (claude-proj.procs) and to any container whose name starts with
        the session's. The name is docker's, it has no space."""
        when, action, name = (line.strip().split(" ", 2) + ["", ""])[:3]
        if action == OUT_OF_MEMORY and name == self.name:
            self.out_of_memory += 1
        return int(when) if when.isascii() and when.isdigit() else None

    def lines(self) -> list[str]:
        said = []
        if self.out_of_memory:
            times = "" if self.out_of_memory == 1 else f" {self.out_of_memory} times"
            said.append(
                f"ran into its memory limit of {self.memory}{times}, what it ran was"
                " ended for it: CLAUDE_AIRLOCK_MEMORY sets the limit"
            )
        if self.unheard:
            since, why = self.unheard
            said.append(
                "whether it ran into its memory limit was NOT HEARD after"
                f" {datetime.fromtimestamp(since):%H:%M:%S}: docker's events of it"
                f" ended and could not be read again ({why})"
            )
        return said


@contextmanager
def limits_watched(settings: Settings, name: str) -> Iterator[LimitsHit]:
    """While a session runs, listen for what docker says of its container
    by that name, followed again from where it left off when it ends
    before (see Follow): of the containers whose names start with it, as
    docker's filter takes a name, the session's alone counted, see
    LimitsHit.take. Gives what was heard, which is whole once the block
    is left. A docker that cannot be listened to at all is passed over:
    the session does not depend on it."""
    hit = LimitsHit(memory=settings.memory, name=name)

    def events(since: str, until: str) -> list[str]:
        return [
            "events",
            f"--filter=container={name}",
            f"--filter=event={OUT_OF_MEMORY}",
            f"--format={EVENT_FORMAT}",
            *([f"--since={since}"] if since else []),
            *([f"--until={until}"] if until else []),
        ]

    follow = Follow(events, hit.take)
    if not follow.begin():
        yield hit
        return
    listener = threading.Thread(target=follow.run, daemon=True)
    listener.start()
    try:
        yield hit
    finally:
        # What docker said as the session ended is read first
        follow.close(LAST_WORD)
        listener.join(FOLLOW_ENDS_IN)
        hit.unheard = follow.lost


def say_unlimited(settings: Settings) -> None:
    """Say before a session starts which of its limits were set to none:
    what it runs can then take all of the machine's memory, or start
    processes until the machine can start no more, the user's own among
    them."""
    unlimited = [
        f"no {what} limit ({variable(name)}={value})"
        for what, name, value, none in (
            ("memory", "memory", settings.memory, NO_MEMORY_LIMIT),
            ("process", "pids", settings.pids, NO_PROCESS_LIMIT),
        )
        if value == none
    ]
    if unlimited:
        warn(
            f"this session has {' and '.join(unlimited)}: what it runs can take"
            " all the machine has of it"
        )
