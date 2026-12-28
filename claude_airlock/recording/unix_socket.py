"""A Unix socket the launcher waits on, for what it puts next to a session
to connect to: the door in front of the SSH agent (see ssh_agent.py) and
the socket gVisor tells what runs to (see gvisor.py), each of one
session. And for the dashboard's container: the one it has a launcher's
terminal from (see remote/door.py) and the one it asks for a session to
be started at (see dashboard/host/starter.py), each of one launcher. The
user's alone: no session is given the directory it is in, and nothing but
the user and root is to connect to it."""

from __future__ import annotations

import glob
import hashlib
import os
import socket
import threading
from contextlib import suppress

from ..files import private_dir

# The path of a Unix socket has room for so many bytes on Linux, fewer on
# macOS, where binding to a longer one fails all the same
SOCKET_PATH = 107
SUFFIX = ".sock"
# Seconds between two tries at a connection that could not be taken
AGAIN_SECONDS = 0.5


def _short_name(session: str) -> str:
    """What a session is called in the path of its socket."""
    return hashlib.sha256(session.encode()).hexdigest()[:12]


def launcher_socket(directory: str, pid: int) -> str:
    """Where the launcher of a process id listens in a directory of
    sockets that are a launcher's, not a session's."""
    return os.path.join(directory, f"{pid}{SUFFIX}")


def launcher_sockets(directory: str) -> list[str]:
    """The sockets of the launchers in such a directory, the latest made
    first: one that was killed leaves its own behind."""

    def made(path: str) -> float:
        try:
            return os.stat(path).st_mtime
        except OSError:
            return 0.0

    found = glob.glob(os.path.join(glob.escape(directory), f"*{SUFFIX}"))
    return sorted(found, key=made, reverse=True)


class PrivateSocket:
    """A socket of a kind that waits for connections, in a directory of
    the user's alone and of mode 0600 itself, by a short name of the
    session's: the path of a socket cannot be long. Without a session,
    where launcher_socket says. Made anew, one a launcher of the same
    name and process id left is taken away first. Raises OSError when it
    cannot be made."""

    def __init__(
        self,
        directory: str,
        session: str | None,
        kind: socket.SocketKind,
        backlog: int,
    ) -> None:
        directory = private_dir(directory)
        if session is None:
            self.path = launcher_socket(directory, os.getpid())
        else:
            name = f"{_short_name(session)}-{os.getpid()}{SUFFIX}"
            self.path = os.path.join(directory, name)
        if len(self.path.encode()) > SOCKET_PATH:
            raise OSError(f"the path of its socket is too long: {self.path}")
        with suppress(FileNotFoundError):
            os.unlink(self.path)
        self._closed = threading.Event()
        self._socket = socket.socket(socket.AF_UNIX, kind)
        try:
            self._socket.bind(self.path)
            os.chmod(self.path, 0o600)
            self._socket.listen(backlog)
        except OSError:
            self._socket.close()
            raise

    def accept(self) -> socket.socket | None:
        """The next connection, waited for: none once it is closed, and
        not before. One that cannot be taken, for the files the launcher
        has open say, can be once some of them are closed."""
        while not self._closed.is_set():
            try:
                connection, _ = self._socket.accept()
            except OSError:
                self._closed.wait(AGAIN_SECONDS)
            else:
                return connection
        return None

    def close(self) -> None:
        """Stop waiting, and take the socket away."""
        self._closed.set()
        # Shut first: closing alone leaves accept waiting
        with suppress(OSError):
            self._socket.shutdown(socket.SHUT_RDWR)
        self._socket.close()
        with suppress(OSError):
            os.unlink(self.path)
