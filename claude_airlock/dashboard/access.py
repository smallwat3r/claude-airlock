"""Who may reach the dashboard, and what every answer of it says about
itself.

A request is answered only with the dashboard's token, in a cookie or as
a bearer token, and only under a name of the loopback, or that of the
address the user reaches it at from elsewhere
(CLAUDE_AIRLOCK_DASHBOARD_URL): the address alone keeps the network out,
not a session on Docker Desktop, whose host.docker.internal is the host's
loopback, nor a page of another site, which the browser lets send
requests to it. The token is made once, or anew when asked
(--dashboard --new-key), and kept in a file of the
user's alone in the launcher's state directory, which the dashboard's
container reads (see sidecar.py). It is set as a cookie the browser
sends to this host alone, never to another site's page (SameSite=Strict)
and never to a script (HttpOnly).

The token is never in an address: the arguments of a browser are read
by every user of the machine, and an address stays in its history. The
address claude-airlock --dashboard prints holds a code of one use
instead, good for CODE_SECONDS. The launcher writes it down in a
directory of the user's alone (see made_code), and the dashboard, which
reads that directory and cannot write it, takes it once for the cookie
and remembers that it did (see Codes).

The name a request is made to is checked too: a site whose name the
attacker has resolve to 127.0.0.1 (DNS rebinding) is then the
dashboard's origin to the browser, and its scripts read what it
answers."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import math
import os
import re
import secrets
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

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
# What a request gives a code of one use as, in the address of the first
# page, what one is written as, as a token is, and the seconds one lasts
CODE_PARAMETER = "code"
CODE = TOKEN
CODE_SECONDS = 60.0
# No more of the file of a code is read than this, the time it lasts
# until, see made_code
MOST_CODE_FILE = 64
# The names of the loopback a request may be made to, with any port: one
# forwarded over SSH (ssh -L) reaches the dashboard from a port of the
# user's choice
LOOPBACK_NAMES = frozenset(("localhost", "127.0.0.1", "[::1]"))
# A name under localhost, such as airlock.localhost, is one of the
# loopback's too: browsers take such names there themselves, and no DNS
# server answers for them (RFC 6761), so no site can make its own lead
# there. Labels of letters, digits and hyphens alone, as DNS has them
UNDER_LOCALHOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+localhost")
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


def made_token(path: str, *, anew: bool = False) -> str:
    """The token kept in a file, made there first when it is not, and
    anew when what is there does not read as one, or when told: a file
    the power left empty, or one emptied by hand, would otherwise keep
    every dashboard from starting until the user removed it. In a file
    of the user's alone, written whole and on the disk before it has its
    name, by one launcher at a time: two that make it at once keep the
    one that came first. Raises OSError when it cannot be written."""
    if not anew:
        with contextlib.suppress(OSError, ValueError):
            return read_token(path)
    with locked(path + LOCKED):
        if not anew:
            with contextlib.suppress(OSError, ValueError):
                return read_token(path)
        token = secrets.token_urlsafe(TOKEN_BYTES)
        write_whole(path, token + "\n", durable=True)
        return token


def token_mark(token: str) -> str:
    """What tells one token from another and gives neither back: a hash
    of it, for what the dashboard's container is started from to say
    which token it read as it started (see Started of sidecar.py). The
    token itself is in no label, argument or variable of the container,
    where docker inspect would show it."""
    return hashlib.sha256(
        b"claude-airlock dashboard token\0" + token.encode()
    ).hexdigest()


def _code_file(directory: str, code: str) -> str:
    """Where a code is written down: under a hash of it, so that the one
    a request gives is looked for by name, and compared with no other."""
    return os.path.join(directory, hashlib.sha256(code.encode()).hexdigest())


def _code_until(path: str) -> float | None:
    """Until when the code of a file lasts, none for a file that is not
    there or does not say."""
    try:
        with open(path, encoding="ascii", errors="replace") as file:
            until = float(file.read(MOST_CODE_FILE))
    except (OSError, ValueError):
        return None
    return until if math.isfinite(until) else None


def made_code(directory: str) -> str:
    """A new code of one use, written down in a directory of the user's
    alone for the dashboard to take (see Codes): a file named by its
    hash, which says until when it lasts, CODE_SECONDS from now. Those
    whose time is over are removed, the dashboard cannot. Raises OSError
    when it cannot be written."""
    now = time.time()
    for entry in os.scandir(directory):
        until = _code_until(entry.path)
        if until is None or until <= now:
            with contextlib.suppress(OSError):
                os.unlink(entry.path)
    code = secrets.token_urlsafe(TOKEN_BYTES)
    write_whole(_code_file(directory, code), f"{now + CODE_SECONDS}\n")
    return code


def entry_url(site: str, code: str) -> str:
    """The address the user opens first, at a site the dashboard answers
    at (http://airlock.localhost:29480), which has it give the browser
    the token for a code of one use."""
    return f"{site}/?{CODE_PARAMETER}={code}"


class Codes:
    """The codes of one use as the dashboard takes them: those the
    launcher wrote down in a directory (see made_code), each once and
    within its time. The dashboard reads the directory and cannot write
    it, so it remembers those it took, for as long as each lasts. Not
    past its own end: a dashboard started again takes a code once more,
    within the same minute. None is taken without a directory."""

    def __init__(self, directory: str | None = None) -> None:
        self._directory = directory
        # Until when each code taken lasts, by its file
        self._taken: dict[str, float] = {}
        # The requests are answered on several threads
        self._lock = threading.Lock()

    def take(self, given: str) -> bool:
        """Whether a code is one of the launcher's, in its time and not
        taken before. It is taken from then on."""
        if self._directory is None or not CODE.fullmatch(given):
            return False
        path = _code_file(self._directory, given)
        now = time.time()
        with self._lock:
            self._taken = {
                name: until for name, until in self._taken.items() if until > now
            }
            until = _code_until(path)
            if until is None or until <= now or path in self._taken:
                return False
            self._taken[path] = until
            return True


@dataclass(frozen=True)
class Access:
    """The token of the dashboard, the port of the host it is reached at,
    and the address it is reached at from elsewhere, empty for none."""

    token: str
    port: int
    url: str = ""

    @property
    def cookie_name(self) -> str:
        return f"{COOKIE_PREFIX}{self.port}"

    def matches(self, given: str | None) -> bool:
        """Whether a token is the dashboard's, compared in a time that does
        not tell how much of it was right."""
        if not given:
            return False
        return hmac.compare_digest(given.encode(), self.token.encode())

    def allowed_host(self, header: str | None) -> bool:
        """Whether a request was made to a name of the loopback, see
        LOOPBACK_NAMES and UNDER_LOCALHOST, or to that of the address it is
        reached at from elsewhere: a proxy in front of it passes on the
        name the browser asked for."""
        name = host_name(header)
        if name is None:
            return False
        return (
            name in LOOPBACK_NAMES
            or UNDER_LOCALHOST.fullmatch(name) is not None
            or name == urlsplit(self.url).hostname
        )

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

    def cookie(self, host: str | None) -> str:
        """The Set-Cookie value that gives the browser the token, by the
        Host header of its request: over HTTPS alone (Secure) at the
        address from elsewhere, where that is one of HTTPS. On the
        loopback it is asked for over HTTP."""
        url = urlsplit(self.url)
        secure = url.scheme == "https" and host_name(host) == url.hostname
        return (
            f"{self.cookie_name}={self.token}; Path=/; HttpOnly; SameSite=Strict;"
            f" Max-Age={COOKIE_SECONDS}{'; Secure' if secure else ''}"
        )
