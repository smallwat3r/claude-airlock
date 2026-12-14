"""How a session starts the maker of the views of its project's
conversations for the dashboard (see maker.py), waits for it to have read
all it runs before the session starts, and tells it the session is over.
Apart from the maker, whose imports the launcher has no need of.

What the launcher and the maker say to each other: the host, on the
first line the maker reads, READY once it has imported all it runs, the
end of what it reads once the session is over. The maker of each session
writes to a log of the project's, next to the views, which it makes under
a lock of the project's, and says each of its passes there (STARTED,
OVER)."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import IO

from ...files import private_dir
from ...notice import warn
from ...paths import project_slug
from ...settings import CHECKOUT_DIR, Host, Settings

# What the maker is started with: the launcher's checkout last on the
# path, as the launcher has it (see bin/claude-airlock)
BOOT = (
    "import sys; sys.path.append(sys.argv[1]);"
    " from claude_airlock.dashboard.host.maker import main; sys.exit(main())"
)
# What the host is told to the maker by
HOST_FIELDS = ("home", "project_dir", "config_home", "state_home")
# What the maker says once it has read all it runs, and how long a
# session waits for it to: what it imports, on a machine busy starting
# the session
READY = b"ready\n"
READY_SECONDS = 10.0
# What the lock and the log of a project are named, after its slug, and
# the most of a log kept: past it, it starts again
LOCK_SUFFIX = ".lock"
LOG_SUFFIX = ".log"
MOST_LOGGED = 1 << 20
# What the log says of each of the maker's passes, the last as it ends
STARTED = "as the session started"
OVER = "once the session was over"


def project_file(host: Host, suffix: str) -> str:
    """The lock or the log of the makers of a host's project."""
    return os.path.join(host.state.views_dir, project_slug(host.project_dir) + suffix)


def _command() -> list[str]:
    """The maker, run by the Python that runs the launcher, isolated, with
    the same -X options and where it keeps what it compiled (see
    compile_apart of bin/claude-airlock)."""
    options = [
        f"-X{name}" if value is True else f"-X{name}={value}"
        for name, value in sys._xoptions.items()
    ]
    if sys.pycache_prefix is not None and "pycache_prefix" not in sys._xoptions:
        options.append(f"-Xpycache_prefix={sys.pycache_prefix}")
    return [sys.executable, "-I", *options, "-c", BOOT, CHECKOUT_DIR]


def _log_opened(host: Host) -> int:
    """The log of the project's makers, to add to, for the user alone,
    started again once past MOST_LOGGED."""
    private_dir(host.state.views_dir)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
    log = os.open(project_file(host, LOG_SUFFIX), flags, 0o600)
    if os.fstat(log).st_size > MOST_LOGGED:
        os.ftruncate(log, 0)
    return log


def _said(stream: IO[bytes], seconds: float) -> bytes:
    """What the maker says, as much as READY holds at the most, within so
    many seconds."""
    deadline = time.monotonic() + seconds
    said = b""
    while len(said) < len(READY):
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([stream], [], [], left)[0]:
            break
        part = os.read(stream.fileno(), len(READY) - len(said))
        if not part:
            break
        said += part
    return said


def _not_made(why: str) -> None:
    warn(
        "the views of the conversations are not made for the dashboard,"
        f" which makes each as it is looked at: {why}"
    )


class Maker:
    """The maker of the views of a session's project, as the launcher
    holds it, none where it was not started."""

    def __init__(self, process: subprocess.Popen[bytes] | None = None) -> None:
        self._process = process

    @classmethod
    def started(cls, host: Host) -> Maker:
        """The maker of a host's project, told the host. One that holds
        none where it could not be started, which is said."""
        told = json.dumps({name: getattr(host, name) for name in HOST_FIELDS})
        try:
            log = _log_opened(host)
            try:
                # Out of the project, which it outlives
                process = subprocess.Popen(
                    _command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log,
                    cwd="/",
                    start_new_session=True,
                )
            finally:
                os.close(log)
        except OSError as problem:
            _not_made(problem.strerror or str(problem))
            return cls()
        maker = cls(process)
        try:
            if process.stdin is not None:
                process.stdin.write(told.encode() + b"\n")
                process.stdin.flush()
        except OSError as problem:
            maker._ended()
            _not_made(problem.strerror or str(problem))
            return cls()
        return maker

    def ready(self) -> None:
        """Wait for the maker to have imported all it runs, before the
        session starts, which could change it (see maker.py). One that
        does not say so within READY_SECONDS is ended, and said to be."""
        process = self._process
        if process is None or process.stdout is None:
            return
        with process.stdout:
            said = _said(process.stdout, READY_SECONDS)
        if said != READY:
            self._ended()
            _not_made(f"their maker did not start within {READY_SECONDS:g} seconds")

    def over(self) -> None:
        """Tell the maker the session is over, and let it go: it is not
        waited for, nor what it says read any more where it was not ready
        (see ready), which it writes whether or not that is read."""
        process, self._process = self._process, None
        if process is None:
            return
        for pipe in (process.stdin, process.stdout):
            if pipe is not None:
                with suppress(OSError):
                    pipe.close()

    def _ended(self) -> None:
        """End the maker, and let it go."""
        process = self._process
        if process is None:
            return
        process.kill()
        with suppress(subprocess.TimeoutExpired):
            process.wait(1)
        self.over()


@contextmanager
def views_made(settings: Settings, host: Host) -> Iterator[Maker]:
    """While a session runs, the maker of the views of its project, when
    it starts the dashboard (see the module): told the session is over as
    the block is left. The session waits for it to be ready (see
    Maker.ready)."""
    maker = Maker.started(host) if settings.dashboard.started else Maker()
    try:
        yield maker
    finally:
        maker.over()
