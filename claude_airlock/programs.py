"""The programs of the host the launcher runs: docker, git, ps, security
and tmux. Each is run from where it was found once, see use, which
OwnFiles of sandbox/mounts/withheld.py decides, not from where PATH leads at
each start: a directory of PATH a session can write (direnv's PATH_add,
node_modules/.bin) could hold one of its own by then, and it would run
on the host as the user."""

from __future__ import annotations

import os
from collections.abc import Mapping

DOCKER = "docker"
GIT = "git"
# Asked when a process started where there is no /proc, see launcher.py
PS = "ps"
# What reads and writes the Keychain of macOS, see sandbox/login.py
SECURITY = "security"
# What a session runs in with CLAUDE_AIRLOCK_TMUX, see tmux.py
TMUX = "tmux"
# Each program of the host the launcher runs
RUN = (DOCKER, GIT, PS, SECURITY, TMUX)

# Where each program that was found is, see use
_found: dict[str, str] = {}


def program(name: str) -> str:
    """Where the program of that name is run from: where it was found,
    see use, or its name, for PATH to find, before the programs are
    looked for (the tests, which run parts of the launcher alone) and
    when it was not found, which is then said as for a program that is
    not there."""
    return _found.get(name, name)


def found(name: str) -> str | None:
    """Where the program of that name was found, see use, none when it
    was not, or before the programs are looked for."""
    return _found.get(name)


def use(found: Mapping[str, str], path: str) -> None:
    """Run each program from where it was found (found, by its name),
    and every program they start by name from path alone: docker's
    credential helpers and plugins, which docker looks for on PATH. From
    the system's own directories (os.defpath) when path is empty, which
    is the current directory, the project, to whatever looks there."""
    _found.clear()
    _found.update(found)
    system = [part for part in os.defpath.split(os.pathsep) if os.path.isabs(part)]
    os.environ["PATH"] = path or os.pathsep.join(system)
