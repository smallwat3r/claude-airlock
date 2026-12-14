"""The egress filter: the squid sidecar the filtered sessions reach the
outside through, which only lets the listed domains pass.

What it logged is read by egress_log.py, what it asks the user about is
kept by asked_hosts.py."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from ...background import in_background
from ...docker import Tmpfs, docker_must, docker_ok, docker_refused, mount_arg
from ...files import write_whole
from ...notice import warn
from ...settings import DOCKERFILE_DIR, EGRESS_PORT, Host
from ...state import Lock
from .asked_hosts import asked_hosts_root
from .networks import EGRESS_NET, EGRESS_PROXY, join_served, make_egress_network
from .shared_proxy import SharedProxy

# The image of the sidecar. It is the way out of the filtered sessions, so
# it is pinned by digest (the tag is informative only), refreshed by
# docker/update-pins.py.
SQUID_IMAGE = "ubuntu/squid:latest@sha256:6a097f68bae708cedbabd6188d68c7e2e7a38cedd05a176e1cc0ba29e3bbe029"
# The image's entrypoint runs as root, its user: it tries to make a
# certificate squid is not given (make-ssl-cert), starts a tail of each
# log for docker logs, has squid make its cache directories (squid -Nz)
# and starts squid. Squid reads its config as root, writes its pid file
# as root and gives up root for the user it was built with, which it runs
# as from then on. That user owns the logs, which no other can read (the
# umask of squid is 027), so what reads them runs as that user too.
SQUID_USER = "proxy"
# The group of that user in the image, 13 as Ubuntu's base-passwd has it,
# which the logs are of and readable to: the dashboard, which reads the
# log where its volume is mounted, is given it (see dashboard/host/sidecar.py)
SQUID_GROUP = 13
# The capabilities squid is given back. It gives up root with setgroups,
# setgid and setuid (leave_suid of squid's tools.cc), which take SETGID
# and SETUID, in the entrypoint's squid -Nz, in squid itself and in the
# squid -k rotate of rotate_access_log. Nothing else: what it reads as
# root is for all to read, what it writes as root (its pid file) goes to
# a tmpfs of root's, and it changes the owner or the mode of nothing.
# Docker's other defaults go: CHOWN would be for make-ssl-cert, which
# fails on the read-only root filesystem and is not waited for, and
# DAC_OVERRIDE would let the tails of the entrypoint read the logs, which
# nothing reads them through.
SQUID_CAPABILITIES = ("SETGID", "SETUID")
# Where squid and the entrypoint write, but for the log's volume and the
# directory to ask through: a tmpfs of each, each written to by little
SQUID_TMPFS = (
    # Squid's pid file, which squid -k reads
    Tmpfs("/run", 1),
    # Squid's state (netdb_filename) and the image's other volume, which
    # docker would make anew, and leave behind, for each proxy otherwise
    Tmpfs("/var/spool/squid", 1),
    # The temporary files of make-ssl-cert
    Tmpfs("/tmp", 1),  # noqa: S108, in the container
)
# What squid can hold, which its memory limit is sized from. It keeps
# nothing (cache deny all), so what it holds is what its connections
# carry: squid.conf lets it have SQUID_DESCRIPTORS open at once
# (max_filedescriptors), a connection each, and of none does it hold more
# than DESCRIPTOR_KILOBYTES: of a request 128 kB at most
# (client_request_buffer_max_size), of an answer a read of 64 kB, its
# headers of 64 kB at most and the 16 kB it reads ahead of the session
# (read_ahead_gap), of each end of a tunnel a read of 64 kB. A base besides
# for squid itself, its helpers and what the entrypoint runs next to it.
SQUID_DESCRIPTORS = 2048
DESCRIPTOR_KILOBYTES = 160
SQUID_BASE_MEGABYTES = 128
SQUID_MEMORY = SQUID_BASE_MEGABYTES + SQUID_DESCRIPTORS * DESCRIPTOR_KILOBYTES // 1024
# The proxy's log is kept in a volume, so it outlives the proxy's container,
# as the current file and the one before it (logfile_rotate in squid.conf).
# The current one is rotated out once it is over the limit, which bounds the
# volume at about twice that. Squid only rotates when told to, the launchers
# do so when a filtered session starts and every ROTATE_EVERY seconds for
# as long as one runs, no more often than that of them all: a session that
# floods the proxy with requests has the log overshoot by what is logged in
# that time, and no further.
EGRESS_LOG_VOLUME = "claude-egress-log"
EGRESS_LOG_DIR = "/var/log/squid"
# Where the proxy logs each request, in it
EGRESS_ACCESS_LOG = f"{EGRESS_LOG_DIR}/access.log"
EGRESS_LOG_LIMIT = 10 * 1024 * 1024
ROTATE_EVERY = 10.0
# How the proxy asks about a host that is not on its list, and where it
# finds what the launchers of the sessions that ask keep for it (see
# asked_hosts.py and docker/squid-ask-helper.sh)
ASK_HELPER = "squid-ask-helper.sh"
ASKED_HOSTS_MOUNT = "/var/lib/claude-airlock/asked"
# What the proxy reads of the checkout's docker directory, by where it
# reads it
SQUID_DIR = "/etc/squid"
SQUID_FILES = {
    ASK_HELPER: f"{SQUID_DIR}/ask-helper",
    "squid.conf": f"{SQUID_DIR}/squid.conf",
    "allowed-domains.txt": f"{SQUID_DIR}/allowed-domains.txt",
}


def _egress_proxy(host: Host) -> SharedProxy:
    """The squid sidecar as it is to be started now, its files as they
    are on disk."""
    files = {
        target: Path(DOCKERFILE_DIR, name).read_bytes()
        for name, target in SQUID_FILES.items()
    }
    options = (
        # Written to by the proxy too: the hosts that wait for an answer.
        # Made before the proxy is started, see start_egress_proxy.
        mount_arg(host.state.asked_hosts_dir, ASKED_HOSTS_MOUNT, "z"),
        f"--volume={EGRESS_LOG_VOLUME}:{EGRESS_LOG_DIR}",
        *(tmpfs.arg() for tmpfs in SQUID_TMPFS),
    )
    return SharedProxy(
        EGRESS_PROXY,
        EGRESS_NET,
        SQUID_IMAGE,
        files,
        SQUID_MEMORY,
        SQUID_CAPABILITIES,
        options,
    )


def start_egress_proxy(host: Host) -> None:
    """(Re)create the squid sidecar on its own network (see EGRESS_NET),
    give it its leg out on the default bridge, and put it on the network
    of each filtered session there is: those that run keep their way out.
    Labelled with a hash of its config and image, so an edited allowlist
    is noticed (see egress_proxy_current). It reads copies of its files,
    what is edited while it runs is for the proxy that replaces it."""
    make_egress_network()
    # What it is given to ask through
    asked_hosts_root(host)
    _egress_proxy(host).start(host)
    docker_must("network", "connect", "bridge", EGRESS_PROXY)
    join_served(EGRESS_PROXY)
    _wait_for_egress_proxy()


def _wait_for_egress_proxy(timeout: float = 15.0) -> None:
    """Wait until squid accepts connections. It takes a moment to listen
    after its container starts, and a session started sooner has its first
    requests refused."""
    probe = f"exec 3<>/dev/tcp/127.0.0.1/{EGRESS_PORT}"
    deadline = time.monotonic() + timeout
    while True:
        why = docker_refused("exec", EGRESS_PROXY, "bash", "-c", probe)
        if why is None:
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    warn(
        "the egress proxy is slow to start, the session's first requests may"
        f" fail: {why}"
    )


def egress_proxy_current(host: Host) -> bool:
    """Running, and started from the config as it is on disk now. A stale
    proxy is replaced on the next filtered start, which briefly drops the
    connections of other filtered sessions. Nothing is made for it: none
    is started from a directory to ask through that is not there, see
    start_egress_proxy."""
    if not os.path.isdir(host.state.asked_hosts_dir):
        return False
    return _egress_proxy(host).current()


def rotate_access_log(host: Host) -> None:
    """Rotate the proxy's log out once it is over the limit. Best effort,
    a session is not held up over its proxy's housekeeping. As root, the
    image's user: squid -k reads squid's pid file, which is root's, and
    gives up root as squid does (see SQUID_CAPABILITIES).

    No more than once every ROTATE_EVERY seconds of all the launchers
    that keep it so, by when one last did (see State.access_log_rotated),
    under Lock.ACCESS_LOG: squid rotates once told, not as it is, and a
    second launcher that looked in between would find the log still over
    the limit and have it rotated again. With one file kept before the
    current one (logfile_rotate 1), that drops the full one."""
    over_limit = f'[ "$(stat -c %s {EGRESS_ACCESS_LOG})" -gt {EGRESS_LOG_LIMIT} ]'
    rotated = host.state.access_log_rotated
    with suppress(OSError), host.state.locked(Lock.ACCESS_LOG):
        with suppress(OSError):
            since = time.time() - os.stat(rotated).st_mtime
            if 0 <= since < ROTATE_EVERY:
                return
        rotating = f"{over_limit} && squid -k rotate"
        if docker_ok("exec", EGRESS_PROXY, "sh", "-c", rotating):
            write_whole(rotated, "")


def _keep_access_log_rotated(host: Host, stop: threading.Event) -> None:
    """Rotate the proxy's log out whenever it is found over the limit,
    every ROTATE_EVERY seconds until told to stop."""
    while not stop.wait(ROTATE_EVERY):
        rotate_access_log(host)


@contextmanager
def access_log_rotated(host: Host) -> Iterator[None]:
    """While a filtered session runs, keep the proxy's log within its
    limit. The session is what the log grows by: one that has request
    after request refused, each with a URL as long as the proxy takes,
    would have it grow for as long as it runs, and every reader of the
    log after it read all of that."""
    with in_background(_keep_access_log_rotated, host):
        yield
