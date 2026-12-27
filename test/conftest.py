"""What every check can ask for by name."""

from __future__ import annotations

import contextlib
import itertools
import math
import os
import socket
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from ci_annotations import annotate

# The package is not installed: the checks import it from the checkout
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from claude_airlock import state

# The processes one worker is given of the limit of a sandbox the checks
# run in, which makes 16 workers of the default limit of 512: more than a
# worker has at a time, with room left for what else the session runs.
PROCESSES_A_WORKER = 32


def pytest_configure(config: pytest.Config) -> None:
    """Under GitHub Actions, the checks that went wrong are said where
    its public API shows them, see ci_annotations.py."""
    annotate(config)


def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """How many workers --numprocesses=auto stands for. Inside a sandbox
    as many as its limit of processes (CLAUDE_AIRLOCK_PIDS) has room for,
    never more than there are cores, nor than the CPUs it may use: under
    gVisor a session that runs into that limit is ended as a whole, and
    a CPU limit leaves the count of cores as it is. Anywhere else
    pytest-xdist counts the cores itself."""
    limit = os.environ.get("CLAUDE_AIRLOCK_PIDS", "")
    if not limit.isdigit():
        return None
    cores = min(os.process_cpu_count() or 1, _cpus() or math.inf)
    return max(1, min(int(cores), int(limit) // PROCESSES_A_WORKER))


def _cpus() -> int | None:
    """The CPUs a sandbox may use (CLAUDE_AIRLOCK_CPUS, which can be a
    fraction), rounded up, none where there is no such limit."""
    try:
        cpus = float(os.environ.get("CLAUDE_AIRLOCK_CPUS", ""))
    except ValueError:
        return None
    return math.ceil(cpus) if math.isfinite(cpus) and cpus > 0 else None


@pytest.fixture
def cleanup() -> Iterator[contextlib.ExitStack]:
    """What a check leaves behind is undone through this when it is over,
    the last of it first: callback() for a call, enter_context() for what
    is entered, a patch for one."""
    with contextlib.ExitStack() as undone:
        yield undone


@pytest.fixture
def unix_socket(cleanup: contextlib.ExitStack) -> str:
    """The path of a Unix socket that is there, for what only needs one to
    exist. A short path, those of sockets are limited to about 100 bytes."""
    directory = cleanup.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
    path = os.path.join(directory, "docker.sock")
    cleanup.enter_context(socket.socket(socket.AF_UNIX)).bind(path)
    return path


@pytest.fixture
def ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each note of the launcher a second after the one before: two noted
    in one moment are of sessions that ran together, as far as the record
    tells, and a check notes them faster than its clock ticks."""
    ticks = itertools.count(state.stamp_now())
    monkeypatch.setattr(state, "stamp_now", lambda: next(ticks))
