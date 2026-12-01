"""The network of a session, and what it goes through for as long as it
lasts: the egress filter in filtered mode, the Docker socket proxy when it
is given one.

The network is the session's own, see networks.py, the two proxies those
of egress_proxy.py and socket_proxy.py. The proxies are shared by every
session, of every project, each on the networks of those it serves: who
still uses one is kept by proxy_use.py, and what is done to them and to
the networks is done by one launcher at a time (see sidecars_locked
there)."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from contextlib import contextmanager

from ..docker import (
    docker_ok,
    env_arg,
)
from ..errors import Fatal
from ..files import lock_file
from ..launcher import Launcher
from ..notice import warn
from ..settings import EGRESS_PORT, Host, Settings, SocketAccess, variable
from .egress_proxy import egress_proxy_current, rotate_access_log, start_egress_proxy
from .networks import (
    EGRESS_PROXY,
    ISOLATING_DOCKER,
    Reach,
    SessionNetwork,
    make_session_network,
    network_name,
    remove_left_networks,
    remove_once_free,
)
from .proxy_use import (
    proxy_use_file,
    remove_idle_proxies,
    session_proxies,
    sidecars_locked,
)
from .socket_proxy import (
    has_socket_proxy,
    socket_proxy_name,
    start_socket_proxy,
)


def namespace_args(settings: Settings, name: str) -> list[str]:
    """What sets up the network namespace of the session of a name, given
    to the container that owns it: the session, or its capture sidecar
    (see capture.py)."""
    network = f"--network={network_name(name)}"
    if not settings.net_filter:
        return [network]
    # Blackhole external DNS: the proxy resolves hostnames (CONNECT
    # carries the name as a string), and squid only looks up domains
    # that pass the allowlist, so the container needs no external DNS.
    # Docker's embedded DNS still answers container names itself and
    # only forwards unknown names upstream, 127.0.0.1 dies on the host,
    # so exfiltration via DNS lookups never leaves the machine.
    return [network, "--dns=127.0.0.1"]


def _session_network(settings: Settings, name: str) -> SessionNetwork:
    """The network of the session of a name, as this launcher makes it."""
    given = has_socket_proxy(settings)
    socket = settings.docker_socket if given else SocketAccess.OFF
    return SessionNetwork(name, settings.net_filter, socket, Launcher.current())


def _prepare_proxies(settings: Settings, host: Host, network: str) -> None:
    """Start the proxies of a session as needed, and put them on its
    network: in filtered mode the egress proxy, which replaces one started
    from another config, and the socket proxy when it is given one."""
    if settings.net_filter:
        if not egress_proxy_current(host):
            start_egress_proxy(host)
        # Refused when it has joined already, as one just started has
        docker_ok("network", "connect", network, EGRESS_PROXY)
        rotate_access_log(host)
    start_socket_proxy(settings, host, network)


def _session_over(host: Host, network: str) -> None:
    """Once a session is over and its containers are gone: the proxies
    leave its network and it is removed, then what killed launchers left
    and the proxies no session uses any more. Best effort, what is left
    is for the next session to remove."""
    try:
        with sidecars_locked(host):
            remove_once_free(network)
            remove_left_networks()
            remove_idle_proxies(host)
    except (OSError, Fatal):
        pass


@contextmanager
def session_network(settings: Settings, host: Host, name: str) -> Iterator[Reach]:
    """For as long as the session of a name lasts: its network, made for
    it, and the proxies it goes through, started as needed, on it and said
    to be in use. Yields what the network reaches, said at once where a
    filtered session reaches the host. The networks that launchers which
    were killed left are removed first, once nothing but proxies is on
    them, and so is the session's once it is over, see _session_over.
    Meant to be left once the session's containers are gone: its capture,
    whose network namespace the session is in, is on its network in its
    place."""
    network = _session_network(settings, name)
    with contextlib.ExitStack() as held:
        with sidecars_locked(host):
            remove_left_networks()
            reach = make_session_network(network)
            held.callback(_session_over, host, network.name)
            _prepare_proxies(settings, host, network.name)
            for proxy in session_proxies(settings):
                use = lock_file(proxy_use_file(host, proxy), shared=True)
                held.callback(os.close, use)
        if reach is Reach.INTERNAL:
            warn(
                "the session reaches what the host listens on, around the"
                " filter: the network docker made it has the host on it as its"
                f" gateway, docker keeps the host off one from Docker"
                f" {ISOLATING_DOCKER} on"
            )
        yield reach


def network_args(
    settings: Settings, name: str, capture: str = "", asked: bool = False
) -> list[str]:
    """Network: the session of a name on a network of its own, with open
    egress by default, in the network namespace of the capture sidecar
    when one is named (see capture.py). In filtered mode the network is
    internal, with no route out, and egress goes through a squid sidecar
    (on it, on the networks of the other filtered sessions, and on the
    default bridge) that only allows domains listed in
    docker/allowed-domains.txt. Filtering is by the host named in the
    CONNECT request, so it survives CDN IP churn. The network and the
    sidecar are those of session_network. asked says whether the user is
    asked about a host that is not listed, which the session is then
    told: only where there is a place to ask, see hosts_asked. Told all
    the same, a session would wait for an answer nobody is asked for."""
    namespace = (
        [f"--network=container:{capture}"]
        if capture
        else namespace_args(settings, name)
    )
    if not settings.net_filter:
        return namespace

    proxy = f"{EGRESS_PROXY}:{EGRESS_PORT}"
    no_proxy = f"localhost,127.0.0.1,{socket_proxy_name(settings)}"
    return [
        *namespace,
        env_arg("HTTP_PROXY", f"http://{proxy}"),
        env_arg("http_proxy", f"http://{proxy}"),
        env_arg("HTTPS_PROXY", f"http://{proxy}"),
        env_arg("https_proxy", f"http://{proxy}"),
        env_arg("NO_PROXY", no_proxy),
        env_arg("no_proxy", no_proxy),
        # Told to the session, see docker/CLAUDE-airlock.md
        *([env_arg(variable("net_ask"), 1)] if settings.net_ask and asked else []),
        # Direct port 22 is blocked on the internal net, so tunnel
        # git-over-SSH through the proxy as a CONNECT to :22
        env_arg(
            "GIT_SSH_COMMAND",
            f'ssh -o ProxyCommand="nc -X connect -x {proxy} %h %p"',
        ),
    ]
