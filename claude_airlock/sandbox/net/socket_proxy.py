"""The Docker socket proxy: the sidecar that holds the host's Docker
socket for the sessions that are given it, and lets through only what
their mode allows. One per mode, on the networks of the sessions of its
mode alone, so that a session only shares its network with the proxy it
was given."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ...docker import Tmpfs, docker_ok, env_arg, mount_arg
from ...notice import warn
from ...settings import DOCKERFILE_DIR, Host, Settings, SocketAccess, variable
from .networks import SOCKET_PROXIES, join_served
from .shared_proxy import SharedProxy

# The image of the sidecar. It holds the host's Docker socket, so it is
# pinned by digest (the tag is informative only), refreshed by
# docker/update-pins.py.
PROXY_IMAGE = "tecnativa/docker-socket-proxy:latest@sha256:be1ac64f33bd82043beb504822a17ba6b71668ea1ad7cf51a9a01d27bb7ab047"
# The rules of each mode, in the directory of the Dockerfile parts: what
# of the Docker API a session of that mode is let through to
PROXY_RULES = {
    SocketAccess.LIMITED: "docker-socket-proxy.cfg",
    SocketAccess.FULL: "docker-socket-proxy-full.cfg",
}
# Where the host has its Docker socket
DOCKER_SOCK = "/var/run/docker.sock"
# Where HAProxy takes connections, as the image's entrypoint binds it
PROXY_PORT = 2375
# What succeeds in it once HAProxy takes connections: busybox's nc of the
# image, which opens one and closes it at once, a connection the rules do
# not log (dontlognull) and so no call of a session
PROXY_PROBE = ("nc", "-z", "127.0.0.1", str(PROXY_PORT))
# Where the image reads the rules of the mode from
RULES_TEMPLATE = "/usr/local/etc/haproxy/haproxy.cfg.template"
# Where its entrypoint writes the config it renders from them, the one
# file it writes, of a few kilobytes
RENDERED = Tmpfs("/tmp", 1)  # noqa: S108, in the container
# What the proxy can hold, which its memory limit is sized from: the rules
# of either mode let HAProxy take PROXY_CONNECTIONS at once (maxconn), and
# of each it keeps two buffers of 16 kB (tune.bufsize, one each way) and
# what it knows of the connection. A base besides, for HAProxy and its
# image's entrypoint.
PROXY_CONNECTIONS = 4000
CONNECTION_KILOBYTES = 34
PROXY_BASE_MEGABYTES = 64
PROXY_MEMORY = PROXY_BASE_MEGABYTES + PROXY_CONNECTIONS * CONNECTION_KILOBYTES // 1024


def socket_proxy_name(settings: Settings) -> str:
    """One sidecar per socket mode, so sessions in different modes never
    share. The limited one has its own name on purpose: a full-access sidecar
    left running must not be picked up as the limited one."""
    full = settings.docker_socket is SocketAccess.FULL
    return SOCKET_PROXIES[SocketAccess.FULL if full else SocketAccess.LIMITED].name


@dataclass
class _Found:
    """Whether the Docker socket was found as the session that starts now
    was, none outside one, see socket_decided."""

    socket: bool | None = None


_FOUND = _Found()


@contextmanager
def socket_decided() -> Iterator[None]:
    """Look for the Docker socket once for the session that starts, and
    have every part of the launch that asks meanwhile told the same (see
    has_socket_proxy): what says the session goes without it, the network
    that gives it the proxy, the proxy, the watch of its uses and the
    note of its start. Asked anew by each, a daemon restarted during the
    launch, which takes its socket away for a moment, would have them
    disagree: the proxy given and its uses not watched, or the start said
    to be without it."""
    before = _FOUND.socket
    _FOUND.socket = is_socket(DOCKER_SOCK)
    try:
        yield
    finally:
        _FOUND.socket = before


def is_socket(path: str) -> bool:
    try:
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


def _asks_for_socket(settings: Settings) -> bool:
    return settings.docker_socket in SOCKET_PROXIES


def has_socket_proxy(settings: Settings) -> bool:
    """Whether the session gets a socket proxy: asked for, and there is
    a Docker socket on the host, as it was found once for the session
    that starts, see socket_decided."""
    if not _asks_for_socket(settings):
        return False
    found = _FOUND.socket
    return is_socket(DOCKER_SOCK) if found is None else found


def say_without_socket(settings: Settings) -> None:
    """Say that a session that asks for the Docker socket goes without
    it, when the host has none where the proxy is given it from. Not
    said, the session would only find that no daemon answers."""
    if not _asks_for_socket(settings) or has_socket_proxy(settings):
        return
    setting = f"{variable('docker_socket')}={settings.docker_socket.value}"
    warn(
        f"{setting} gives this session no Docker: the setting needs the"
        f" daemon's socket at {DOCKER_SOCK}, and there is none there (a"
        " rootless daemon or colima keeps its own elsewhere)"
    )


def _socket_proxy(settings: Settings, network: str) -> SharedProxy:
    """The socket proxy of the session's mode as it is to be started now
    on the session's network, its rules as they are on disk, for a session
    that has one."""
    rules = Path(DOCKERFILE_DIR, PROXY_RULES[settings.docker_socket])
    return SharedProxy(
        socket_proxy_name(settings),
        network,
        PROXY_IMAGE,
        {RULES_TEMPLATE: rules.read_bytes()},
        PROXY_MEMORY,
        PROXY_PROBE,
        options=socket_proxy_options(),
    )


def socket_proxy_options() -> tuple[str, ...]:
    """What the socket proxy of the session's mode is started with, for a
    session that has one, see has_socket_proxy. A write call to the host
    daemon (which runs as root) would let the session spawn a sibling that
    mounts the host filesystem, escaping the sandbox entirely, so writes
    are blocked in both modes, each by HAProxy rules of our own:
      CLAUDE_AIRLOCK_DOCKER_SOCKET=1
          docker ps and docker logs only (docker-socket-proxy.cfg)
      CLAUDE_AIRLOCK_DOCKER_SOCKET=full
          adds the real inspect, stats and top (docker-socket-proxy-full.cfg).
          inspect shows the environment of every container on the host,
          secrets included.
    The image renders the rules, a template to it, into its HAProxy
    config, from a copy of them (see SharedProxy). None of its
    allow switches is passed, in either mode: its CONTAINERS allows every
    GET under /containers, where attach/ws writes to a container and
    archive and export read its files. And should a future image ignore
    the template, its stock rules would deny containers rather than open
    them up.

    It holds the socket of a daemon that runs as root, and every session
    of its mode reaches it, so it is given no more than it needs: no
    capability, and a root filesystem it cannot write (see SharedProxy).
    It runs as root, the image's user, and reaches what it uses by the
    rights of its owner or of everyone, which take no capability: the
    socket is root's, the copy of the rules is for all to read, and the
    tmpfs it writes to is root's. That tmpfs is where its entrypoint
    renders the config (RENDERED): HAProxy writes nothing, the rules name
    no pidfile, no state and no socket of its own, and it listens on a
    port that needs no right of root's."""
    return (
        mount_arg(DOCKER_SOCK, "/var/run/docker.sock", "ro"),
        # Among what the stock rules allow unless told: should they be
        # used after all, they do not
        env_arg("EVENTS", 0),
        RENDERED.arg(),
    )


def start_socket_proxy(settings: Settings, host: Host, network: str) -> None:
    """Start the Docker socket proxy of the session's mode as needed, and
    put it on the session's network. Opt-in, nothing without it. One just
    started is waited for until it takes connections, a session started
    sooner has its first docker calls refused. One
    started from other rules or another image is replaced, which ends the
    calls other sessions have open, and joins the networks of the
    sessions of its mode, which keep their way to it."""
    if not has_socket_proxy(settings):
        return
    proxy = _socket_proxy(settings, network)
    if proxy.current():
        # Started for another session, on that one's network
        docker_ok("network", "connect", network, proxy.name)
        return
    proxy.start(host)
    join_served(proxy.name)


def socket_proxy_args(settings: Settings) -> list[str]:
    """What points the session's docker CLI (the docker feature) at the
    socket proxy of start_socket_proxy, nothing without one."""
    if not has_socket_proxy(settings):
        return []
    return [
        env_arg("DOCKER_HOST", f"tcp://{socket_proxy_name(settings)}:{PROXY_PORT}"),
        # Said in docker/CLAUDE-airlock.md
        env_arg(variable("docker_socket"), settings.docker_socket.value),
    ]
