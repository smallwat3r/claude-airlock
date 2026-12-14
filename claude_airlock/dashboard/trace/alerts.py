"""What of a running session calls for a look at once, which a page that
follows the stream says for a moment as it comes (see live.py): a request
the egress proxy denied, a file of secrets a process opened, and the
health of the session when it runs low or out of something. Of each, its
kind and a few words, and of a denial, the host the allowlist would let
through where adding it there would (see listable_host), which the
network of a trace lists too (see Tally of traces.py)."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping

from ...events import Event, Kind, Who, Wrong, flat
from ...report.brief import PREVIEW_WIDTH
from ...report.records.predicates import asked_for

# What the egress proxy lets through to a host of its allowlist (see
# docker/squid.conf): a request at these ports, and a tunnel at these
LISTED_PORTS = frozenset({80, 443, 22})
TUNNEL_PORTS = frozenset({443, 22})
# The file a host is allowed in, of the checkout the launcher runs from
ALLOWLIST = "docker/allowed-domains.txt"
# A name the allowlist can hold as it is: labels of letters, digits,
# hyphens and underscores, as long as a name can be. A page copies it
# for the reader to add there, so nothing else of the session's making.
DOMAIN_NAME = re.compile(r"(?=.{1,253}\Z)[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})*\Z")


def _said(text: str) -> str:
    return flat(text)[:PREVIEW_WIDTH]


def _address(host: str) -> bool:
    """Whether a host is an address, which the allowlist names no domain
    of."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def listable_host(values: Mapping[str, object]) -> str | None:
    """Of a request the egress proxy denied, by the values of its event,
    the host that adding to the allowlist would let through: none where
    it asked for another port, for an address, or for what is no name
    the list can hold (see DOMAIN_NAME). Nor does the list let through a
    name that leads to a loopback or link-local address, which a request
    does not say."""
    host = asked_for(values).removesuffix(".")
    port = values.get("port")
    ports = TUNNEL_PORTS if values.get("method") == "CONNECT" else LISTED_PORTS
    if port not in ports or _address(host) or not DOMAIN_NAME.match(host):
        return None
    return host


def alert_of(event: Event) -> dict | None:
    """What of an event of a running session calls for a look at once, its
    kind and a few words, none for one that does not, see the module."""
    if event.who is not Who.SANDBOX or event.wrong is Wrong.NO:
        return None
    values = event.fields
    if event.kind is Kind.NET and values.get("denied") is True:
        said: dict = {"kind": "denied", "text": _said(f"denied: {asked_for(values)}")}
        host = listable_host(values)
        if host is not None:
            said["host"] = host
        return said
    if event.kind is Kind.SECRET:
        path = values.get("path")
        return {"kind": "secret", "text": _said(f"secrets file opened: {path}")}
    if event.kind is Kind.HEALTH:
        flagged = values.get("flagged")
        if isinstance(flagged, str) and flagged:
            return {"kind": "health", "text": _said(flagged)}
    return None
