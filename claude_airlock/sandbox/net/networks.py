"""The docker networks of the sessions, and which proxy is on which.

Each session has a network of its own, made when it starts and removed
once it is over (see session_network of network.py): on a network every
container reaches every other, by name and by address, and a session
shares its own with the proxies it is given alone. A filtered session's
is internal, with no route out, an open session's a plain bridge network,
both user-defined so that the names of the proxies resolve there. A proxy
joins the network of each session it serves, see join_served.

The networks the sessions of a kind shared before each had its own may
still have sessions of an earlier launcher on them, see SHARED_NETWORKS."""

from __future__ import annotations

import enum
import ipaddress
import json
import re
from contextlib import suppress
from dataclasses import dataclass

from ...docker import (
    SIDECAR_SEPARATOR,
    docker_answer,
    docker_ok,
    docker_output,
    docker_refused,
)
from ...errors import Fatal
from ...files import json_object
from ...launcher import Launcher
from ...settings import SocketAccess

# The container of the egress filter, by its name on the networks of the
# filtered sessions
EGRESS_PROXY = "claude-egress-proxy"
# What the name of a session's network adds to that of its container,
# after the separator no session's name has (see container_name)
NETWORK_SUFFIX = SIDECAR_SEPARATOR + "net"
# What the launcher labels the network of a session with, see
# SessionNetwork
NETWORK_LABEL = "claude-airlock.network"


@dataclass(frozen=True)
class SocketProxy:
    """The socket proxy of a mode: the name of its container, and what
    the names of the networks the sessions of its mode shared end in (see
    SHARED_NETWORKS)."""

    name: str
    shared_suffix: str


SOCKET_PROXIES = {
    SocketAccess.LIMITED: SocketProxy("claude-airlock-ps-proxy", "-ps"),
    SocketAccess.FULL: SocketProxy("claude-airlock-proxy", "-full"),
}
SOCKET_PROXY_NAMES = frozenset(proxy.name for proxy in SOCKET_PROXIES.values())
PROXY_NAMES = frozenset((EGRESS_PROXY, *SOCKET_PROXY_NAMES))
# The container of the dashboard (see dashboard/host/sidecar.py), whose
# network is named as a session's is, by this name and NETWORK_SUFFIX
DASHBOARD = "claude-airlock-dashboard"
# The names no session is given, running or not: a session of one would
# be taken for the container the launcher keeps under it, and removed as
# it is started anew or found idle, and its network taken for that one's
RESERVED_NAMES = PROXY_NAMES | {DASHBOARD}
# The network the egress filter is made on, its own, which no session
# joins. On a network the launcher makes, the proxy has docker's resolver
# look up the hosts it lets through: one made on the default bridge, its
# way out, would be given a copy of the host's resolv.conf instead.
EGRESS_NET = EGRESS_PROXY + NETWORK_SUFFIX
# The networks the sessions of a kind shared before each had its own, an
# open one and a filtered one, and of each one more per mode of the
# socket proxy, with the proxies that served each. A launcher of then can
# still have sessions on them: no session joins them, a proxy that is
# started joins those that are there, and each is removed once nothing
# but proxies is on it (see Networks.left).
SHARED_OPEN_NET = "claude-airlock-open-net"
SHARED_FILTER_NET = "claude-airlock-net"
SHARED_NETWORKS = {
    SHARED_OPEN_NET: frozenset[str](),
    SHARED_FILTER_NET: frozenset((EGRESS_PROXY,)),
    **{
        SHARED_OPEN_NET + proxy.shared_suffix: frozenset((proxy.name,))
        for proxy in SOCKET_PROXIES.values()
    },
    **{
        SHARED_FILTER_NET + proxy.shared_suffix: frozenset((EGRESS_PROXY, proxy.name))
        for proxy in SOCKET_PROXIES.values()
    },
}
# An internal network has no route out, but docker still gives its bridge
# an address on it, the gateway, which is the host: whatever the host
# listens on everywhere is reached through it, around the filter. In this
# mode the bridge is given none. Docker 28 is the first to know it: 27
# refuses the mode, and before that the option is made with and ignored.
GATEWAY_MODES = (
    "com.docker.network.bridge.gateway_mode_ipv4",
    "com.docker.network.bridge.gateway_mode_ipv6",
)
ISOLATED = "isolated"
ISOLATING_DOCKER = 28
# The major version a daemon gives of itself
_MAJOR = re.compile(r"\s*(\d+)\.")


class Reach(enum.Enum):
    """What a network of the launcher's reaches, as docker makes it."""

    # A plain bridge network, with a route out
    OPEN = enum.auto()
    # No route out, but the host through the gateway, on a daemon before
    # ISOLATING_DOCKER
    INTERNAL = enum.auto()
    # No route out, and the host kept off it, see GATEWAY_MODES
    ISOLATED = enum.auto()

    @property
    def options(self) -> tuple[str, ...]:
        """What docker network create is given for it."""
        if self is Reach.OPEN:
            return ()
        isolated = (f"--opt={mode}={ISOLATED}" for mode in GATEWAY_MODES)
        return ("--internal", *(isolated if self is Reach.ISOLATED else ()))


def network_name(session: str) -> str:
    """The network of the session of a container's name."""
    return session + NETWORK_SUFFIX


@dataclass(frozen=True)
class SessionNetwork:
    """The network of one session, and what its label says of it: the
    session's container, whether the session is filtered, the mode of the
    socket proxy it is given (OFF for none) and the launcher that made
    it. The label is the launcher's, a session cannot make a network."""

    session: str
    filtered: bool
    socket: SocketAccess
    launcher: Launcher

    @property
    def name(self) -> str:
        return network_name(self.session)

    @property
    def proxies(self) -> frozenset[str]:
        """The proxies that serve it, which join it."""
        proxies = {EGRESS_PROXY} if self.filtered else set()
        if self.socket in SOCKET_PROXIES:
            proxies.add(SOCKET_PROXIES[self.socket].name)
        return frozenset(proxies)

    @property
    def label(self) -> str:
        about = {
            "session": self.session,
            "filtered": self.filtered,
            "socket": self.socket.value,
        }
        return json.dumps({**about, **self.launcher.as_fields()})

    @classmethod
    def from_label(cls, name: str, label: str) -> SessionNetwork | None:
        """The network of a name and a label, none for one that is not a
        session's."""
        try:
            about = json_object(label) or {}
            session, filtered = about["session"], about["filtered"]
            socket = SocketAccess(about["socket"])
            launcher = Launcher.from_fields(about)
        except (KeyError, ValueError, TypeError):
            return None
        if not isinstance(session, str) or not isinstance(filtered, bool):
            return None
        if network_name(session) != name:
            return None
        return cls(session, filtered, socket, launcher)


@dataclass(frozen=True)
class Networks:
    """The networks of the sessions as docker lists them: those made for
    a session each, and those of SHARED_NETWORKS that are there."""

    made: tuple[SessionNetwork, ...]
    shared: tuple[str, ...]

    def served_by(self, proxy: str) -> list[str]:
        """Those of the sessions a proxy serves, where a session that
        uses it would be found."""
        made = [network.name for network in self.made if proxy in network.proxies]
        return made + [name for name in self.shared if proxy in SHARED_NETWORKS[name]]

    def left(self) -> list[str]:
        """Those that are no running launcher's: made by one that is gone,
        and the shared ones. Each is removed once nothing but proxies is
        on it, see remove_once_free."""
        gone = [network.name for network in self.made if not network.launcher.alive]
        return gone + list(self.shared)


def listed_networks() -> Networks | None:
    """The networks of the sessions there are now, none when docker did
    not say."""
    said = docker_answer(
        "network", "ls", f'--format={{{{.Name}}}}\t{{{{.Label "{NETWORK_LABEL}"}}}}'
    )
    if said is None:
        return None
    made, shared = [], []
    for line in said.splitlines():
        name, _, label = line.partition("\t")
        if name in SHARED_NETWORKS:
            shared.append(name)
        elif label and (network := SessionNetwork.from_label(name, label)):
            made.append(network)
    return Networks(tuple(made), tuple(shared))


def network_containers(name: str) -> frozenset[str] | None:
    """The containers on a network, by name, none for a network that is
    not there or when docker does not say."""
    said = docker_answer(
        "network", "inspect", "--format={{range .Containers}}{{.Name}} {{end}}", name
    )
    return None if said is None else frozenset(said.split())


def internal_reach() -> Reach:
    """How internal a network the daemon makes: with the host kept off
    it where it can, without where it says it is a Docker before
    ISOLATING_DOCKER. With it too where it does not say: one that cannot
    be made so is refused (see make_session_network), never made with
    the host on it because of an answer that did not come."""
    said = _MAJOR.match(docker_answer("version", "--format={{.Server.Version}}") or "")
    if said is not None and int(said[1]) < ISOLATING_DOCKER:
        return Reach.INTERNAL
    return Reach.ISOLATED


def _create_network(name: str, reach: Reach, *options: str) -> str | None:
    """Create a network that reaches so far. None once made, what docker
    said of why not otherwise."""
    return docker_refused("network", "create", *options, *reach.options, name)


def _not_made(name: str, said: str, reach: Reach) -> Fatal:
    """What is said of a network docker did not make: its own word, and
    what are the likely causes, with a network for each session and the
    host kept off a filtered one."""
    isolated = (
        f" It is made with the host kept off it, which takes Docker"
        f" {ISOLATING_DOCKER} or later, and is not made without."
        if reach is Reach.ISOLATED
        else ""
    )
    return Fatal(
        f"the docker network {name} was not made: {said}.{isolated} Each session"
        " has a network of its own, and docker gives each the addresses of one of"
        " its pools (default-address-pools in its daemon.json): once all are"
        " taken, a network is made only when another is removed, or docker is"
        " given more pools there"
    )


def _take_off(name: str, containers: frozenset[str]) -> None:
    """Take containers off a network, whatever they are doing on it."""
    for container in sorted(containers):
        docker_ok("network", "disconnect", "--force", name, container)


def _left_by_one_gone(name: str) -> bool:
    """Whether the network of a name is labelled as one a launcher made
    for a session (see SessionNetwork), by a launcher that is gone."""
    label = docker_answer(
        "network", "inspect", f'--format={{{{index .Labels "{NETWORK_LABEL}"}}}}', name
    )
    made = SessionNetwork.from_label(name, label.strip()) if label else None
    return made is not None and not made.launcher.alive


def make_session_network(network: SessionNetwork) -> Reach:
    """Make the network of a session, labelled, internal when the session
    is filtered, and say what it reaches. One of its name that is there,
    labelled by a launcher that is gone, was left by one that was killed,
    with the name: the name is this session's now (see container_name),
    and what is on it is that other session's capture or its proxies, so
    it is made anew. Any other is not the launcher's to empty: a network
    of the user's, or of a launcher of another state directory on the
    same daemon, whose claims on names are its own. Fatal then, and when
    docker does not make it."""
    label = f"--label={NETWORK_LABEL}={network.label}"
    reach = internal_reach() if network.filtered else Reach.OPEN
    said = _create_network(network.name, reach, label)
    left = network_containers(network.name) if said is not None else None
    if left is not None:
        if not _left_by_one_gone(network.name):
            raise Fatal(
                f"a docker network named {network.name} is there, which no"
                " launcher that is gone left: it is not the launcher's to"
                f" empty. Remove it (docker network rm {network.name}) once"
                " nothing uses it, or start the session under another name"
            )
        _take_off(network.name, left)
        docker_ok("network", "rm", network.name)
        said = _create_network(network.name, reach, label)
    if said is not None:
        raise _not_made(network.name, said, reach)
    return reach


def make_egress_network() -> None:
    """Make the network the egress filter is made on as needed (see
    EGRESS_NET), internal: no session joins it, and the proxy's way out
    is the default bridge. Fatal when docker does not make it."""
    if network_containers(EGRESS_NET) is not None:
        return
    reach = internal_reach()
    said = _create_network(EGRESS_NET, reach)
    if said is not None and network_containers(EGRESS_NET) is None:
        raise _not_made(EGRESS_NET, said, reach)


def join_served(proxy: str) -> None:
    """Have a proxy that was just started join the network of each session
    it serves: those that run keep their way through it, a proxy that is
    replaced leaves all of its networks."""
    listed = listed_networks()
    for name in listed.served_by(proxy) if listed else ():
        docker_ok("network", "connect", name, proxy)


def remove_once_free(name: str) -> None:
    """Remove a network once nothing but proxies is on it, which are taken
    off it first. Left as it is with anything else on it: a session, or
    the capture that owns the network namespace of one (see capture.py),
    and when docker does not say."""
    containers = network_containers(name)
    if containers is None or containers - PROXY_NAMES:
        return
    _take_off(name, containers)
    docker_ok("network", "rm", name)


def remove_left_networks() -> None:
    """Remove the networks no running launcher has, see Networks.left, of
    those that nothing but proxies is on. To be called by the one launcher
    that may (see sidecars_locked)."""
    listed = listed_networks()
    for name in listed.left() if listed else ():
        remove_once_free(name)


def session_addresses(name: str) -> tuple[str, ...]:
    """Every address docker gave the container on its networks, none
    until it has one: the one of IPv4, and the one of IPv6 on a daemon
    that gives its networks both. A session asks a proxy from whichever
    of them it likes, and what it asked is told by the address it came
    from: known by the first alone, what it asked from the other would be
    nobody's."""
    addresses = (
        "{{range .NetworkSettings.Networks}}"
        "{{.IPAddress}} {{.GlobalIPv6Address}} {{end}}"
    )
    said = docker_output("container", "inspect", f"--format={addresses}", name)
    found: dict[str, None] = {}
    for address in said.split():
        with suppress(ValueError):
            found[str(ipaddress.ip_address(address))] = None
    return tuple(found)
