"""Who may reach the dashboard, and what every answer of it says about
itself.

A request is answered only with the dashboard's token, in a cookie or as
a bearer token, and only under a name of the loopback: the address alone
keeps the network out, not a session on Docker Desktop, whose
host.docker.internal is the host's loopback, nor a page of another site,
which the browser lets send requests to it. The token is made once, kept
in a file of the user's alone in the launcher's state directory, which
the dashboard's container reads (see sidecar.py). The user is given it
in the address claude-airlock --dashboard prints, and it is set as a
cookie the browser sends to this host alone, never to another site's
page (SameSite=Strict) and never to a script (HttpOnly).

The name a request is made to is checked too: a site whose name the
attacker has resolve to 127.0.0.1 (DNS rebinding) is then the
dashboard's origin to the browser, and its scripts read what it
answers."""

from __future__ import annotations

import contextlib
import hmac
import ipaddress
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass

from ..files import locked, write_whole
from ..state import LOCKED

# How many random bytes the token is made of: 256 bits, past guessing.
# What a token is written as, token_urlsafe's letters, and as many of them
TOKEN_BYTES = 32
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
# The cookie the token is kept in, with the port the dashboard listens on
# after it: a cookie is the host's, whatever its port, and two dashboards
# would share one name
COOKIE_PREFIX = "airlock_dashboard_"
# What a request may give the token as, in the address of the first page
TOKEN_PARAMETER = "token"  # noqa: S105, the name of a parameter, not a token
# The names of the loopback a request may be made to, with any port: one
# forwarded over SSH (ssh -L) reaches the dashboard from a port of the
# user's choice
LOOPBACK_NAMES = frozenset(("localhost", "127.0.0.1", "[::1]"))
# The cookie lasts thirty days: the token outlives the dashboard's
# container, which comes and goes with the sessions
COOKIE_SECONDS = 30 * 24 * 3600
# The one script of the page that is not a file: the import map of
# index.html, which says where Preact's modules are, by the hash of its
# text, a script of the same text alone runs
IMPORT_MAP_HASH = "sha256-49z4pYFsmIwZiK671w57NA2G0a9eMYrAFTYW3tr+W0Y="

# What every answer says about itself. Nothing but the dashboard's own
# files may run or be loaded, nothing may frame it, nothing is sent
# elsewhere as where it came from, and nothing is cached: what it shows
# of the sessions stays out of the browser's disk. Where the browser has
# Trusted Types, no text can be made markup or script at all: the pages
# build their elements and put a session's values in as text alone, a
# slip that would not is refused by the browser.
SECURITY_HEADERS: Mapping[str, str] = {
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'self' '{IMPORT_MAP_HASH}';"
        " style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self';"
        " manifest-src 'self'; base-uri 'none'; form-action 'none';"
        " frame-ancestors 'none'; require-trusted-types-for 'script';"
        " trusted-types 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), usb=(), payment=(),"
        " clipboard-read=()"
    ),
    "Cache-Control": "no-store",
}


def is_loopback(address: str) -> bool:
    """Whether an address to listen on is one of the loopback."""
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def host_name(header: str | None) -> str | None:
    """The name of a Host header without its port, in small letters, none
    for a header that is not there or holds no name. An address of IPv6
    keeps its brackets."""
    if not header:
        return None
    header = header.strip().lower()
    if header.startswith("["):
        name, found, rest = header.partition("]")
        if not found or (rest and not _is_port(rest)):
            return None
        return name + "]"
    name, _, port = header.partition(":")
    if port and not port.isdigit():
        return None
    return name or None


def _is_port(rest: str) -> bool:
    return rest.startswith(":") and rest[1:].isdigit()


def read_token(path: str) -> str:
    """The token kept in a file. ValueError for one that holds none, or
    something else besides."""
    with open(path, encoding="ascii", errors="replace") as file:
        token = file.read(256).strip()
    if not TOKEN.fullmatch(token):
        raise ValueError(f"{path} holds no token of the dashboard")
    return token


def made_token(path: str) -> str:
    """The token kept in a file, made there first when it is not, and
    anew when what is there does not read as one: a file the power left
    empty, or one emptied by hand, would otherwise keep every dashboard
    from starting until the user removed it. In a file of the user's
    alone, written whole and on the disk before it has its name, by one
    launcher at a time: two that make it at once keep the one that came
    first. Raises OSError when it cannot be written."""
    with contextlib.suppress(OSError, ValueError):
        return read_token(path)
    with locked(path + LOCKED):
        with contextlib.suppress(OSError, ValueError):
            return read_token(path)
        token = secrets.token_urlsafe(TOKEN_BYTES)
        write_whole(path, token + "\n", durable=True)
        return token


@dataclass(frozen=True)
class Access:
    """The token of the dashboard and the port of the host it is reached
    at."""

    token: str
    port: int

    @property
    def cookie_name(self) -> str:
        return f"{COOKIE_PREFIX}{self.port}"

    def entry_url(self, address: str) -> str:
        """The address the user opens first, which gives the browser the
        token."""
        shown = f"[{address}]" if ":" in address else address
        return f"http://{shown}:{self.port}/?{TOKEN_PARAMETER}={self.token}"

    def matches(self, given: str | None) -> bool:
        """Whether a token is the dashboard's, compared in a time that does
        not tell how much of it was right."""
        if not given:
            return False
        return hmac.compare_digest(given.encode(), self.token.encode())

    def allowed_host(self, header: str | None) -> bool:
        """Whether a request was made to a name of the loopback, see
        LOOPBACK_NAMES."""
        return host_name(header) in LOOPBACK_NAMES

    def authorised(self, authorization: str | None, cookie: str | None) -> bool:
        """Whether a request has the token, by its Authorization and its
        Cookie headers: in the cookie, or as a bearer token for what is
        not a browser (curl, a script of the user's)."""
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() == "bearer" and self.matches(given.strip()):
            return True
        return any(self.matches(given) for given in self._cookie_tokens(cookie))

    def _cookie_tokens(self, header: str | None) -> list[str]:
        """What a Cookie header gives under the name of the dashboard's
        cookie, each pair of that name. The header is split by hand: the
        browser sends the dashboard every cookie anything on the loopback
        ever set, whatever its port, and a reader that gives up at the
        first one it does not take (http.cookies does, at a value with a
        space or a name with a bracket) would lock the user out for as
        long as that one lasts. Each, not the first: another application
        of the host can set one of the same name on a longer path, which
        the browser then sends first."""
        pairs = (pair.partition("=") for pair in (header or "").split(";"))
        return [
            value.strip()
            for name, _, value in pairs
            if name.strip() == self.cookie_name
        ]

    def cookie(self) -> str:
        """The Set-Cookie value that gives the browser the token."""
        return (
            f"{self.cookie_name}={self.token}; Path=/; HttpOnly; SameSite=Strict;"
            f" Max-Age={COOKIE_SECONDS}"
        )
