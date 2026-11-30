"""What every check can ask for by name."""

from __future__ import annotations

import contextlib
import os
import socket
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# The package is not installed: the checks import it from the checkout
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The processes one worker is given of the limit of a sandbox the checks
# run in, which makes 16 workers of the default limit of 512: more than a
# worker has at a time, with room left for what else the session runs.
PROCESSES_A_WORKER = 32


def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """How many workers --numprocesses=auto stands for. Inside a sandbox
    as many as its limit of processes (CLAUDE_AIRLOCK_PIDS) has room for,
    never more than there are cores: under gVisor a session that runs into
    that limit is ended as a whole. Anywhere else pytest-xdist counts the
    cores itself."""
    limit = os.environ.get("CLAUDE_AIRLOCK_PIDS", "")
    if not limit.isdigit():
        return None
    cores = os.process_cpu_count() or 1
    return max(1, min(cores, int(limit) // PROCESSES_A_WORKER))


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
