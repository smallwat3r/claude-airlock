"""Noting the calls a session makes to the Docker socket
(CLAUDE_AIRLOCK_DOCKER_SOCKET).

The socket proxy logs every call it is asked for, with the address it came
from. While a session runs, the launcher reads that log and notes the
calls of the session's addresses, in the record of doors.py."""

from __future__ import annotations

import ipaddress
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from ..background import wait_for
from ..docker import Follow, docker_nanoseconds
from ..notice import warn
from ..sandbox.net.networks import session_addresses
from ..sandbox.net.socket_proxy import has_socket_proxy, socket_proxy_name
from ..settings import Host, Settings
from .doors import Door, SessionUses
from .procwatch import unmapped

# A line of the socket proxy's log (HAProxy's httplog): the address and
# port it came from, then further on the status and, quoted, the request
_PROXY_LINE = re.compile(
    r"^(?P<address>[0-9a-fA-F.:]+):\d+ \[[^\]]*\] \S+ \S+ \S+ (?P<status>\d{3}) .*"
    r'"(?P<method>[A-Z]+) (?P<path>\S+)'
)
# The status of a call the proxy did not let through to the socket
DENIED = 403
# How long the log is given, once the session is over, to read its last
# calls
LAST_CALLS = 1.0


def parse_proxy_call(line: str) -> tuple[str, str, str, int] | None:
    """The address, method, path and status of a line of the socket
    proxy's log, none for a line that is not a request."""
    found = _PROXY_LINE.match(line.strip())
    if not found:
        return None
    try:
        address = ipaddress.ip_address(found["address"])
    except ValueError:
        return None
    # The proxy listens on IPv4 and IPv6 with one socket, so it logs an
    # IPv4 caller as ::ffff:172.20.0.5. session_addresses gives 172.20.0.5.
    return (
        unmapped(address),
        found["method"],
        found["path"],
        int(found["status"]),
    )


class SocketWatch:
    """Reads the socket proxy's log while a session runs and notes the
    calls that came from one of the session's addresses. The log is
    followed again from its last line when it ends before the watch is
    closed (the proxy replaced by another launch, say), see Follow."""

    def __init__(self, host: Host, session: str, owner: str, proxy: str) -> None:
        self._uses = SessionUses(host, session, Door.DOCKER)
        self._owner = owner
        self._proxy = proxy
        self._stop = threading.Event()
        # The session's addresses, once it has them
        self._addresses: tuple[str, ...] = ()
        # From when the calls are read: the log is only followed once the
        # session has an address, a moment after it started
        since = int(time.time()) * 1_000_000_000
        self._follow = Follow(self._logs, self._take, since, stderr=subprocess.STDOUT)
        # Why the log could not be followed at all, empty when it could
        self._stopped = ""
        # Why a call could not be noted, the last of them, empty when
        # they all were
        self._unnoted = ""
        self._thread = threading.Thread(target=self._watched, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        # Given the moment it takes to read the last calls of the session
        self._follow.close(LAST_CALLS)
        self._thread.join()
        self._uses.close()
        if self._stopped:
            warn(
                "the calls to the Docker socket were not all noted, the watch"
                f" on its proxy ended before the session did: {self._stopped}"
            )
        if self._follow.lost:
            since, why = self._follow.lost
            warn(
                "the calls to the Docker socket were NOT ALL NOTED after"
                f" {datetime.fromtimestamp(since):%H:%M:%S}: the log of its proxy"
                f" ended before the session did and could not be read again ({why})"
            )
        if self._unnoted:
            warn(
                "the calls to the Docker socket were not all noted, the record"
                f" of them could not be written: {self._unnoted}"
            )

    def _logs(self, since: str, until: str) -> list[str]:
        """The arguments of docker that read the proxy's log from a time,
        each line with docker's time of it: up to another, or as it is
        written."""
        to = [f"--until={until}"] if until else ["--follow"]
        return ["logs", *to, "--timestamps", f"--since={since}", self._proxy]

    def _watched(self) -> None:
        """Watch, and keep why the log could not be followed at all: said
        when the watch is closed."""
        try:
            # Its addresses are only known once the container is up. Any
            # of them: it has one of IPv6 too where the daemon gives its
            # networks those, and calls from whichever it likes
            addresses = wait_for(lambda: session_addresses(self._owner), self._stop)
            if not addresses:
                return
            self._addresses = addresses
            self._follow.run()
            if self._follow.unstarted:
                why = self._follow.unstarted
                self._stopped = f"the log of the proxy could not be followed: {why}"
        except Exception as error:  # noqa: BLE001
            self._stopped = repr(error)

    def _take(self, line: str) -> int | None:
        """Note a line of the log that is a call of the session's, and
        give its time as docker wrote it, see Follow."""
        stamp, _, said = line.partition(" ")
        when = docker_nanoseconds(stamp)
        call = parse_proxy_call(line if when is None else said)
        if call is None or call[0] not in self._addresses:
            return when
        _, method, path, status = call
        try:
            # A call that was denied costs a session nothing, and is kept
            # apart from those it was let make
            self._uses.note(
                method,
                refused=status == DENIED,
                method=method,
                path=path,
                status=status,
            )
        except OSError as problem:
            # A full disk or the like. The call was already answered, all
            # that is left is to say so, see close
            self._unnoted = str(problem)
        return when


@contextmanager
def socket_proxy_watched(
    settings: Settings, host: Host, session: str, owner: str
) -> Iterator[None]:
    """While a session with a way to the Docker socket runs, note the
    calls it makes. owner is the container whose address the session has
    on its network: itself, or its capture sidecar."""
    if not has_socket_proxy(settings):
        yield
        return
    watch = SocketWatch(host, session, owner, socket_proxy_name(settings))
    try:
        yield
    finally:
        watch.close()
