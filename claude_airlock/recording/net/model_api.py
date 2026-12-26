"""Where Claude Code sends the conversation, again with every step: the
addresses Anthropic publishes for its API, and wherever else the user
sends it, a gateway or another provider's endpoint, by the base URLs
their settings give Claude Code, as the start of the session noted them
(see started.py). Told by address where it can be, a name is the
session's to choose. Asked by what says a lot was sent somewhere
(see report/digest.py), which leaves the model's API out, and by the
capture, which takes what a session sends there to tell its requests
apart (see uploads.py), and by the trace, which places them in it (see
report/records/wire.py)."""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ...files import settings_object
from ...settings import Host
from .lookups import LookedUp

MODEL_API = (
    ipaddress.ip_network("160.79.104.0/23"),
    ipaddress.ip_network("2607:6bc0::/48"),
)
MODEL_DOMAIN = "anthropic.com"
# The variables of the environment of Claude Code that send what it says
# to the model elsewhere than Anthropic's API, each a URL: a gateway,
# Bedrock's or Vertex's endpoint. The host of each is then the model's.
BASE_URLS = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "ANTHROPIC_VERTEX_BASE_URL",
)
# As long as a host name can be, and no longer is one taken
LONGEST_HOST = 253
# A name under the model's domain: labels of letters, digits and hyphens
# ahead of it. What a session wrote for a host with anything else in it
# is not taken for one under it, whatever it ends with: where a proxy
# asked for such a text goes is the proxy's reading, not this one
UNDER_MODEL_DOMAIN = re.compile(rf"(?:[a-z0-9-]+\.)*{re.escape(MODEL_DOMAIN)}")


def is_model_api(address: str) -> bool:
    """Whether an address is one Anthropic publishes for its API."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(found in network for network in MODEL_API)


def is_model_host(host: str, elsewhere: Collection[str] = ()) -> bool:
    """The same by name, as a filtered session asks its proxy for it:
    one under Anthropic's domain, or the host of a base URL the user
    gave Claude Code (elsewhere, see user_base_hosts)."""
    known = host.lower().rstrip(".")
    return UNDER_MODEL_DOMAIN.fullmatch(known) is not None or known in elsewhere


def base_hosts(environment: object) -> frozenset[str]:
    """The hosts of the base URLs an environment of Claude Code's settings
    gives (see BASE_URLS), in small letters, none of one that is not
    one."""
    if not isinstance(environment, Mapping):
        return frozenset()
    found = set()
    for name in BASE_URLS:
        url = environment.get(name)
        if not isinstance(url, str):
            continue
        try:
            host = urlsplit(url.strip()).hostname
        except ValueError:
            continue
        if host and len(host) <= LONGEST_HOST:
            found.add(host.rstrip("."))
    return frozenset(found)


def user_base_hosts(host: Host) -> frozenset[str]:
    """The hosts of the base URLs the user gave Claude Code, in the
    environment of their own settings, ~/.claude/settings.json of the
    host, as they are now. The launcher passes Claude Code none of its
    own. Not those of settings a session writes, the project's or the
    config the sandboxed sessions share: a session would name its own
    server there as the model's, and what it sent there pass for the
    conversation. Nor are these taken where a session can write them, or
    could at an earlier launch, see noted_model_hosts of session.py."""
    settings = settings_object(os.path.join(host.claude_dir, "settings.json"))
    return base_hosts(settings.get("env"))


@dataclass(frozen=True)
class Named:
    """When a lookup first gave an address a name of the model's API, and
    that name."""

    since: float
    name: str


@dataclass(frozen=True)
class ModelPlaces:
    """Where the model's API of a session is besides Anthropic's published
    addresses: the hosts of the base URLs the user gave Claude Code, as
    its start noted them (see Start.model_hosts), and the addresses
    lookups gave those and the names under MODEL_DOMAIN, each from when
    one first did (see looked_up). A lookup is the session's to make, of
    whatever resolver it reaches, and what an address only a lookup names
    gets is said to have gone there, where it would otherwise be told as
    the model's API without a word: a session could have its own server
    named as api.anthropic.com to have what it sends there pass for the
    conversation."""

    hosts: frozenset[str] = field(default_factory=frozenset)

    def host(self, name: str) -> bool:
        """Whether a name is one of the model's API, see is_model_host."""
        return is_model_host(name, self.hosts)

    def looked_up(self, answered: Mapping[str, LookedUp]) -> dict[str, Named]:
        """The addresses outside Anthropic's published ones that lookups
        gave a name of the model's API, each with when that first came and
        the name, from what a capture has each address looked up under."""
        found = {}
        for address, looked in answered.items():
            if is_model_api(address):
                continue
            named = next(
                (
                    Named(when, name)
                    for when, name in zip(looked.times, looked.names, strict=True)
                    if self.host(name)
                ),
                None,
            )
            if named is not None:
                found[address] = named
        return found


# Where the model's API is with nothing else known: Anthropic's own
ANTHROPIC_ONLY = ModelPlaces()
