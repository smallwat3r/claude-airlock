"""Which sessions use the proxies they share, so that a proxy is removed
with the last of them: the socket proxy holds the host's Docker socket,
which is not left open for no one.

A launcher says that a session of its uses a proxy by a lock it holds, and
what is done to the proxies and their networks is done by one launcher at
a time (see sidecars_locked)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from ...docker import docker_ok, running_containers
from ...files import private_dir, try_lock_file
from ...notice import warn
from ...settings import Host, Settings
from ...state import Lock
from .networks import (
    EGRESS_NET,
    EGRESS_PROXY,
    PROXY_NAMES,
    listed_networks,
    network_containers,
)
from .socket_proxy import has_socket_proxy, socket_proxy_name


@contextmanager
def sidecars_locked(host: Host) -> Iterator[None]:
    """One launcher at a time for what is done to the proxies, which the
    sessions of every project share, and to the networks they are on: two
    that start together would each remove and start the same proxy, and
    one of them fail, and one would remove a network that is the other's,
    made and yet to be joined. It can take a while: docker fetches an
    image it does not have, and a proxy is waited for."""

    def waiting() -> None:
        warn(
            "waiting for another launcher to see to the proxies and the"
            " networks of the sessions"
        )

    with host.state.locked(Lock.SIDECARS, waiting):
        yield


def session_proxies(settings: Settings) -> list[str]:
    """The proxies a session with these settings goes through."""
    proxies = [EGRESS_PROXY] if settings.net_filter else []
    if has_socket_proxy(settings):
        proxies.append(socket_proxy_name(settings))
    return proxies


def proxy_use_file(host: Host, proxy: str) -> str:
    """The file a launcher holds a lock on for as long as a session of its
    uses a proxy, shared with the launchers of the other sessions that
    do."""
    return os.path.join(private_dir(host.state.proxies_dir), proxy)


def _proxy_in_use(host: Host, proxy: str) -> bool:
    """Whether a session uses a proxy: a launcher says so (it is starting
    one, whose container is not there yet, or has one running), or
    something other than a proxy is on the network of a session it
    serves, which a session that outlived its launcher still is. Taken
    to be when docker does not say."""
    alone = try_lock_file(proxy_use_file(host, proxy))
    if alone is None:
        return True
    os.close(alone)
    listed = listed_networks()
    if listed is None:
        return True
    for network in listed.served_by(proxy):
        containers = network_containers(network)
        if containers and containers - PROXY_NAMES:
            return True
    return False


def remove_idle_proxies(host: Host) -> None:
    """Remove each proxy that no session uses any more, whichever session
    started it: one left behind by a launcher that was killed too. The
    network the egress proxy is made on goes with it. To be called by the
    one launcher that may (see sidecars_locked)."""
    for proxy in sorted(running_containers().intersection(PROXY_NAMES)):
        if _proxy_in_use(host, proxy):
            continue
        docker_ok("rm", "--force", proxy)
        if proxy == EGRESS_PROXY:
            docker_ok("network", "rm", EGRESS_NET)
