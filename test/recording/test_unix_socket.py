"""The Unix sockets the launcher waits on (recording/unix_socket.py)."""

from __future__ import annotations

import contextlib
import errno
import os
import socket
import tempfile

import pytest

from claude_airlock.recording import unix_socket
from claude_airlock.recording.unix_socket import PrivateSocket


@pytest.fixture
def listener(cleanup: contextlib.ExitStack) -> PrivateSocket:
    # In /tmp, not the temporary directory of macOS, whose path is too long
    # for a socket
    directory = cleanup.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
    made = PrivateSocket(os.path.join(directory, "s"), None, socket.SOCK_STREAM, 4)
    cleanup.callback(made.close)
    return made


class Full:
    """A socket that takes a connection at the third try, as with too many
    files open until then."""

    def __init__(self, of: socket.socket) -> None:
        self._of = of
        self.tries = 0

    def accept(self) -> tuple[socket.socket, object]:
        self.tries += 1
        if self.tries < 3:
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
        return self._of.accept()

    def __getattr__(self, name: str) -> object:
        return getattr(self._of, name)


def test_a_connection_that_cannot_be_taken_is_taken_once_it_can(
    listener: PrivateSocket, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(unix_socket, "AGAIN_SECONDS", 0.0)
    full = Full(listener._socket)
    monkeypatch.setattr(listener, "_socket", full)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(listener.path)
        connection = listener.accept()
        assert connection is not None
        connection.close()
    assert full.tries == 3


def test_none_is_waited_for_once_it_is_closed(listener: PrivateSocket):
    listener.close()
    assert listener.accept() is None
    assert not os.path.exists(listener.path)
