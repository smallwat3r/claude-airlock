"""What the two proxies the sessions share have in common: how one is
started and confined, and how one started from something else is told."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ...docker import (
    DROP_CAPABILITIES,
    NO_NEW_PRIVILEGES,
    container_label,
    container_running,
    docker_must,
    docker_ok,
    docker_refused,
    mount_arg,
)
from ...files import private_dir
from ...notice import warn
from ...settings import Host

# A hash of what a proxy sidecar was started from, so one started from
# something else (an edited rule, another image) is noticed and replaced
SIDECAR_CONFIG_LABEL = "claude-airlock.config"
# How many processes a shared proxy can have, a bound on one gone wrong
PROXY_PIDS = 512
# What docker keeps of what a shared proxy writes out, by the driver that
# takes these bounds on every daemon (the default one is the daemon's to
# set, and may take none): so many files of so much each, the oldest let
# go of. The socket proxy writes a line for each call, a denied one too,
# which a session makes as fast as the proxy answers. Read as it is
# written (see socket_watch.py), far past what that falls behind by.
PROXY_LOG = (
    "--log-driver=json-file",
    "--log-opt=max-size=10m",
    "--log-opt=max-file=3",
)
# How long a shared proxy just started is given to take connections, and
# how often it is probed for them meanwhile, in seconds
LISTEN_TIMEOUT = 15.0
LISTEN_EVERY = 0.2


@dataclass(frozen=True)
class SharedProxy:
    """A proxy that sessions share, as it is to be started: its name, the
    network it starts on, its image, what it reads of the launcher's
    checkout (by where it reads each file), the megabytes of memory it may
    use, what run in it succeeds once it takes connections (by what its
    image has to try one with), the capabilities it is given back and its
    other options."""

    name: str
    network: str
    image: str
    files: Mapping[str, bytes]
    memory: int
    probe: tuple[str, ...]
    capabilities: tuple[str, ...] = ()
    options: tuple[str, ...] = ()

    @property
    def bounds(self) -> tuple[str, ...]:
        """What confines it: no capability but those it is given back by
        name, nothing it runs gains what it was not started with, a root
        filesystem it cannot write (what it writes goes to a tmpfs or a
        volume of its options), and bounds on its memory, without swap,
        on its processes, and on what docker keeps of what it writes out
        (PROXY_LOG). Every session it serves reaches it, and one that has
        it hold more than it is meant to, or one gone wrong, does not take
        the host's memory, fill it with processes, nor fill the daemon's
        disk with its log. No core file, as a session leaves none: the
        memory of a proxy holds what the sessions sent through it."""
        memory = f"{self.memory}m"
        return (
            DROP_CAPABILITIES,
            *(f"--cap-add={capability}" for capability in self.capabilities),
            NO_NEW_PRIVILEGES,
            "--read-only",
            f"--memory={memory}",
            f"--memory-swap={memory}",
            f"--pids-limit={PROXY_PIDS}",
            "--ulimit=core=0",
            *PROXY_LOG,
        )

    @property
    def config(self) -> str:
        """The hash of what it is started from, but for its network: a
        proxy joins the networks of other sessions after it starts."""
        digest = hashlib.sha256()
        files = (part for item in self.files.items() for part in item)
        for part in (self.image, *files, *self.bounds, *self.options):
            data = part.encode() if isinstance(part, str) else part
            digest.update(len(data).to_bytes(8, "big") + data)
        return digest.hexdigest()[:16]

    def current(self) -> bool:
        """Running, and started from what this one would be."""
        if not container_running(self.name):
            return False
        return container_label(self.name, SIDECAR_CONFIG_LABEL) == self.config

    def start(self, host: Host, say: Callable[[str], None] = warn) -> None:
        """(Re)create it, labelled with its config, and wait until it takes
        connections, or say that it does not. It reads copies of its files
        as they are here, see ProxyFiles."""
        docker_ok("rm", "--force", self.name)
        copies = ProxyFiles(host, self.name)
        kept = copies.keep(self.files)
        docker_must(
            "run",
            "--detach",
            f"--name={self.name}",
            f"--network={self.network}",
            # Should it die under its sessions, at its memory limit for
            # one. Not for longer than those: it is removed with the last
            # of them, see session_network.
            "--restart=on-failure",
            f"--label={SIDECAR_CONFIG_LABEL}={self.config}",
            *self.bounds,
            *(mount_arg(kept.copy(target), target, "ro,z") for target in self.files),
            *self.options,
            self.image,
        )
        copies.drop_all_but(kept)
        self._wait_listening(say)

    def _wait_listening(self, say: Callable[[str], None]) -> None:
        """Wait until it takes connections, LISTEN_TIMEOUT at the most. It
        takes a moment to listen once its container runs, and a session
        started sooner has its first requests refused."""
        deadline = time.monotonic() + LISTEN_TIMEOUT
        while True:
            why = docker_refused("exec", self.name, *self.probe)
            if why is None:
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(LISTEN_EVERY)
        say(
            f"{self.name} is slow to start, the first requests through it"
            f" may fail: {why}"
        )


@dataclass(frozen=True)
class KeptFiles:
    """A directory of the copies a proxy was started from."""

    path: str

    def copy(self, target: str) -> str:
        """The copy of the file the proxy reads at target."""
        return os.path.join(self.path, os.path.basename(target))


class ProxyFiles:
    """The copies of the checkout's files the proxies of a name are
    started from, with the launcher's records. A proxy is not given the
    checkout's own: a session that can write the checkout would change
    its rules while it runs, and the proxy reads them again without being
    replaced (squid starts its helpers anew on each rotation of its log, a
    restart renders the rules of the socket proxy again)."""

    def __init__(self, host: Host, name: str) -> None:
        self._top = os.path.join(host.state.proxy_files_dir, name)

    def keep(self, files: Mapping[str, bytes]) -> KeptFiles:
        """A new directory of copies, each under the name it has where the
        proxy reads it. Never written to once made, and readable by all:
        the proxy reads them as a user of its own, and the launcher's
        state directory above them keeps everyone else on the host out."""
        kept = KeptFiles(tempfile.mkdtemp(dir=private_dir(self._top)))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        for target, content in files.items():
            with os.fdopen(os.open(kept.copy(target), flags, 0o600), "wb") as file:
                file.write(content)
                # Read by the proxy's user, whatever the umask made of it
                os.fchmod(file.fileno(), 0o444)
        return kept

    def drop_all_but(self, kept: KeptFiles) -> None:
        """Remove the copies earlier proxies of the name were started
        from, whose containers are gone. Best effort, what is left is
        removed on the next start."""
        for entry in os.listdir(self._top):
            path = os.path.join(self._top, entry)
            if path != kept.path:
                shutil.rmtree(path, ignore_errors=True)
