"""The programs of the host the launcher runs: docker, git, ps, security
and tmux. Each is run from where it was found once, see use, which
OwnFiles of sandbox/mounts/withheld.py decides, not from where PATH leads at
each start: a directory of PATH a session can write (direnv's PATH_add,
node_modules/.bin) could hold one of its own by then, and it would run
on the host as the user. And what docker reads by itself each time it is
run, see docker_reads, which OwnFiles decides too: git is run without
the user's config and tmux with the launcher's alone, docker has no
option for that which would leave it the user's login and daemon."""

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

# What names the directory docker keeps its own config in, and the
# directory of the home that is when it names none
DOCKER_CONFIG = "DOCKER_CONFIG"
DOCKER_HOME = ".docker"
# What docker reads of that directory by itself: its config, which names
# the directories its plugins are looked for in first, the daemon it
# talks to and the proxies of every container, the directory its plugins
# are looked for in next, and the daemons it knows by name
DOCKER_READS = ("config.json", "cli-plugins", "contexts")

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


def docker_reads(home: str) -> list[str]:
    """What docker reads by itself each time it is run, see DOCKER_READS,
    where it is: in the directory its variable names, as docker takes it,
    from the working directory when it is relative, or in the home.
    docker build runs the docker-buildx it finds through them, on the
    host as the user, and docker looks for no plugin on PATH."""
    directory = os.environ.get(DOCKER_CONFIG) or os.path.join(home, DOCKER_HOME)
    return [os.path.join(directory, name) for name in DOCKER_READS]


def use(found: Mapping[str, str], path: str) -> None:
    """Run each program from where it was found (found, by its name),
    and every program they start by name from path alone: docker's
    credential helpers, which docker looks for on PATH. From the
    system's own directories (os.defpath) when path is empty, which is
    the current directory, the project, to whatever looks there."""
    _found.clear()
    _found.update(found)
    system = [part for part in os.defpath.split(os.pathsep) if os.path.isabs(part)]
    os.environ["PATH"] = path or os.pathsep.join(system)
