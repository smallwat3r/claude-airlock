"""Asking the user about a host the egress filter does not allow
(CLAUDE_AIRLOCK_NET_ASK): the launcher's side of it.

The filter refuses what is not on its list. With this, a request of the
session for such a host is held by the proxy instead, the user is asked
in line mode (see chat/commands/hosts.py), and a yes lets it through.
Nothing is looked up or sent for the host before that.

The proxy is shared by every filtered session and knows a session by its
address alone, which no other session that runs has: each is on a network
of its own, and docker gives no two of its networks the same addresses.
So the launcher of a session that asks keeps a directory
named after that address, where the proxy's helper finds it (see
docker/squid-ask-helper.sh, which says what is in it). A session without
one is not asked for: its requests are refused as before.

An answer holds for the host and port as they were asked about, not for
another port of the host nor for the names under it, and for as long as
the session lasts: the directory goes with the session. One that a killed
launcher left would be found by the next session given its address, with
what was allowed there, so every filtered session drops those before it
starts, but for one whose container still has the address (see
drop_left_behind).

What is asked about is a Destination, a host and a port, written as the
file name HOST:PORT in the directory. The helper is the proxy's and
writes one thing here, those of the requests that wait. They are read as
names and nothing else, and only those that could be a host's at a port
are taken: a host alone, as a helper of before wrote it, is not."""

from __future__ import annotations

import contextlib
import enum
import ipaddress
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

from ...background import in_background, wait_for
from ...docker import CONTAINER_ID, container_id
from ...files import json_object, write_whole
from ...launcher import Launcher
from ...settings import NAME, Host, Settings
from ...state import Lock
from .networks import session_addresses


class Hosts(enum.StrEnum):
    """What the directory of a session keeps hosts in, each a directory
    of this name with an empty file for every host at a port of it,
    HOST:PORT. The helper knows them by the same names, see
    docker/squid-ask-helper.sh."""

    # Those a request waits for an answer about, written by the proxy's
    # helper
    WAITING = "waiting"
    # Those the user allowed and refused, written here
    ALLOWED = "allowed"
    REFUSED = "refused"

    @property
    def mode(self) -> int:
        """Who may do what in it. The proxy runs as a user of its own:
        it reads all of them, and writes the hosts that wait."""
        return 0o777 if self is Hosts.WAITING else 0o755


# Whose the directory is: the session's container and its launcher, and
# the container that has the address, by its id (HOLDER)
OWNER = "owner"
HOLDER = "holder"
# What says that a directory keeps each host with its port. The helper
# asks for none without it: one made by a launcher of before, which kept
# a host alone, for a session that still runs.
BY_PORT = "by-port"
# A host as the helper takes one for a file name, see there, written the
# same in both: a name of the public DNS, labels with dots between them,
# the last one starting with a letter. So never a path, and never what
# the proxy would reach without asking the DNS for it, which the user
# cannot tell from a name: an address, in whatever notation, or the bare
# name of a container on the proxy's networks, another session's for one.
HOST_PATTERN = (
    r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$"
)
HOST = re.compile(HOST_PATTERN)
# Nor what such a name ends in when the proxy reaches a container by it,
# which reads as a public name all the same: docker's resolver in the
# proxy's container names each container on its networks, by its name and
# by its name with the network after it (CONTAINER.NETWORK). So no name is
# asked about whose last label is what the name of a sidecar has after
# its session's (claude-app.capture, claude-app.procs, the capture on the
# session's network), nor one under a network a launcher names
# (claude-app.claude-app.net, and the networks sessions shared before,
# each a label of its own), nor one of .internal, where Docker Desktop
# names the host and its gateway (host.docker.internal) and no public name
# is.
CONTAINER_PATTERN = r"\.(capture|procs|internal|claude-[a-z0-9-]*(\.net)?)$"
CONTAINER = re.compile(CONTAINER_PATTERN)
# How long such a name is at most
LONGEST_HOST = 253
# A port as squid writes one, and the highest there is
PORT_PATTERN = r"^[1-9][0-9]{0,4}$"
PORT = re.compile(PORT_PATTERN)
HIGHEST_PORT = 65535
# The hosts taken of those that wait, the helper lets no more wait
MOST_WAITING = 8
# What a directory that is being made or dropped is named with first: no
# address, so the helper never looks into one
ASIDE = "."


def asked_hosts_root(host: Host) -> str:
    """The directory the proxy is given to ask through, made as needed.
    The proxy runs as a user of its own and has to get into it, so it is
    not for the user alone as the rest of the launcher's state is: the
    state directory above it is, which keeps everyone else on the host
    out of it."""
    host.state.made()
    root = host.state.asked_hosts_dir
    os.makedirs(root, exist_ok=True)
    # Whatever the umask made of it
    os.chmod(root, 0o755)  # noqa: S103, the proxy's user reads it
    return root


def _drop(root: str, name: str) -> None:
    """Take a directory away, under another name first: the helper finds
    it whole or not at all, never with half of what was allowed."""
    try:
        aside = tempfile.mkdtemp(prefix=ASIDE, dir=root)
    except OSError:
        return
    # Nothing to move when it is not there
    with contextlib.suppress(OSError):
        os.rename(os.path.join(root, name), os.path.join(aside, name))
    shutil.rmtree(aside, ignore_errors=True)


def _owned(root: str, address: str) -> bool:
    """Whether the session the directory of an address was made for is
    still going: its launcher is, or the very container that had the
    address has it still. Not a container that has the session's name,
    which the next session of the project takes, nor one docker says
    nothing of: whichever session is given the address next would find
    what was allowed there. Dropped otherwise, the worst it does is take
    what it was allowed from a session whose launcher, the one place it
    was asked from, is gone."""
    try:
        with open(os.path.join(root, address, OWNER), "rb") as file:
            owner = json_object(file.read(4096)) or {}
        launcher = Launcher.from_fields(owner)
    except (OSError, KeyError, ValueError, TypeError):
        return False
    if launcher.alive:
        return True
    # None in a directory made by a launcher of before
    holder = owner.get(HOLDER)
    if not (isinstance(holder, str) and CONTAINER_ID.fullmatch(holder)):
        return False
    return address in session_addresses(holder)


def drop_left_behind(host: Host) -> None:
    """Drop the directories of sessions that are over: their addresses
    are the next sessions' to take, which must not find what another was
    allowed. To be called before a filtered session starts, whether it
    asks or not."""
    root = host.state.asked_hosts_dir
    with host.state.locked(Lock.ASKED_HOSTS):
        try:
            names = os.listdir(root)
        except OSError:
            return
        for name in names:
            tree = os.path.join(root, name)
            if name.startswith(ASIDE):
                shutil.rmtree(tree, ignore_errors=True)
            elif not _owned(root, name):
                _drop(root, name)


def is_host(name: str) -> bool:
    """Whether a name is one the user is asked about, see HOST_PATTERN
    and CONTAINER_PATTERN."""
    return (
        len(name) <= LONGEST_HOST
        and HOST.fullmatch(name) is not None
        and CONTAINER.search(name) is None
    )


class Destination(NamedTuple):
    """What the user is asked about: a host, at a port."""

    host: str
    port: int

    @property
    def taken(self) -> bool:
        """Whether it is one the helper asks about, see HOST_PATTERN and
        PORT_PATTERN."""
        return is_host(self.host) and 0 < self.port <= HIGHEST_PORT

    @property
    def file_name(self) -> str:
        """Its name in the directory of a session, as the helper writes
        it."""
        return f"{self.host}:{self.port}"

    @classmethod
    def named(cls, name: str) -> Destination | None:
        """The one a file of the directory is named for, none for a name
        that is not one's (see file_name)."""
        host, colon, port = name.rpartition(":")
        if not colon or PORT.fullmatch(port) is None:
            return None
        found = cls(host, int(port))
        return found if found.taken else None


class AskedHosts:
    """What the egress filter asks the user about for one session, and
    what they said. There is nothing to ask about until the session's
    address is known (see open), and nothing more once it is over (see
    close)."""

    def __init__(self, host: Host, session: str):
        self._host = host
        # The session's container
        self._session = session
        self._address = ""
        self._opening = threading.Lock()
        self._closed = False

    def open(self, address: str, holder: str) -> bool:
        """Have the proxy ask for the session at that address from now
        on, which holder has: the id of the session's container, or of
        its capture sidecar's, empty when it could not be told. Whether
        it does: not for an address the helper takes none of, and not
        once the session is over."""
        try:
            ipaddress.IPv4Address(address)
        except ValueError:
            return False
        root = asked_hosts_root(self._host)
        launcher = Launcher.current().as_fields()
        owner = {"session": self._session, HOLDER: holder, **launcher}
        with self._opening, self._host.state.locked(Lock.ASKED_HOSTS):
            if self._closed:
                return False
            # Whatever a session that had the address before left there
            _drop(root, address)
            made = tempfile.mkdtemp(prefix=ASIDE, dir=root)
            write_whole(os.path.join(made, OWNER), json.dumps(owner))
            write_whole(os.path.join(made, BY_PORT), "")
            # Whatever the umask is
            for kept in Hosts:
                os.mkdir(os.path.join(made, kept))
                os.chmod(os.path.join(made, kept), kept.mode)
            os.chmod(made, 0o755)  # noqa: S103
            os.rename(made, os.path.join(root, address))
            self._address = address
        return True

    def close(self) -> None:
        """The session is over: nothing it was allowed is left."""
        with self._opening, self._host.state.locked(Lock.ASKED_HOSTS):
            self._closed = True
            if self._address:
                _drop(self._host.state.asked_hosts_dir, self._address)
                self._address = ""

    def _path(self, kept: Hosts, asked: Destination | None = None) -> str:
        name = asked.file_name if asked else ""
        return os.path.join(self._host.state.asked_hosts_dir, self._address, kept, name)

    def waiting(self) -> list[Destination]:
        """The hosts at a port a request of the session waits for an
        answer about."""
        if not self._address:
            return []
        try:
            names = os.listdir(self._path(Hosts.WAITING))
        except OSError:
            return []
        found = (Destination.named(name) for name in sorted(names))
        return [asked for asked in found if asked][:MOST_WAITING]

    def answered(self) -> list[tuple[Destination, bool]]:
        """The hosts at a port the user answered about for the session,
        each with whether it was allowed, in the order of their names."""
        found: list[tuple[Destination, bool]] = []
        if not self._address:
            return found
        for kept, allowed in ((Hosts.ALLOWED, True), (Hosts.REFUSED, False)):
            try:
                names = os.listdir(self._path(kept))
            except OSError:
                continue
            found += [
                (asked, allowed) for asked in map(Destination.named, names) if asked
            ]
        return sorted(found, key=lambda one: one[0].file_name)

    def forget(self, name: str) -> bool:
        """Take back the answer about a host at a port, named as
        Destination.file_name has it: the next request for it is asked
        about again. Whether there was one. What a request it let through
        opened stays open."""
        asked = Destination.named(name)
        if asked is None or not self._address:
            return False
        forgot = False
        for kept in (Hosts.ALLOWED, Hosts.REFUSED):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self._path(kept, asked))
                forgot = True
        return forgot

    def answer(self, asked: Destination, allowed: bool | None) -> None:
        """Say whether the session may reach a host at a port, for as
        long as it lasts. None says neither: the requests that wait are
        refused, and the next one for it is asked about again."""
        if not self._address or not asked.taken:
            return
        with contextlib.suppress(OSError):
            if allowed is not None:
                answer = Hosts.ALLOWED if allowed else Hosts.REFUSED
                kept = self._path(answer, asked)
                flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
                os.close(os.open(kept, flags, 0o644))
            # After the answer: the helper takes a host that no longer
            # waits and has none for refused
            os.unlink(self._path(Hosts.WAITING, asked))


def _ipv4_address(owner: str) -> str:
    """The first address of IPv4 docker gave a container, empty until it
    has one: the helper takes no other, see AskedHosts.open."""
    for address in session_addresses(owner):
        if ipaddress.ip_address(address).version == 4:
            return address
    return ""


def _open_once_addressed(asked: AskedHosts, owner: str, stop: threading.Event) -> None:
    """Have the proxy ask for a session once its address is known, which
    is when its container is up. owner is the container the address
    belongs to: the session, or its capture sidecar."""
    address = wait_for(lambda: _ipv4_address(owner), stop)
    if address and not asked.open(address, container_id(owner)):
        print(
            f"{NAME}: the egress filter cannot ask for a session at {address},"
            " it refuses what is not on its list",
            file=sys.stderr,
        )


@contextmanager
def hosts_asked(
    settings: Settings, host: Host, name: str, owner: str, chat: bool
) -> Iterator[AskedHosts | None]:
    """While a session runs, what its filter asks the user about, none
    for a session that is not asked for: without the filter, and where
    there is no place to ask, which line mode alone has. The requests it
    makes before its address is known are refused as without this."""
    if settings.net_filter:
        drop_left_behind(host)
    wanted = settings.net_filter and settings.net_ask
    if not (wanted and chat):
        if wanted:
            print(
                f"{NAME}: CLAUDE_AIRLOCK_NET_ASK asks in line mode only, this"
                " session's filter refuses what is not on its list",
                file=sys.stderr,
            )
        yield None
        return
    asked = AskedHosts(host, name)
    try:
        with in_background(_open_once_addressed, asked, owner):
            yield asked
    finally:
        asked.close()
