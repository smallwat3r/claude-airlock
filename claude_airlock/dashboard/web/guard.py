"""What every request passes first, before FastAPI sees it.

It wraps the whole app rather than being one of its middlewares: an
error FastAPI does not handle is answered by Starlette's outermost
middleware, which would answer it without the headers a middleware of
the app adds."""

from __future__ import annotations

from collections.abc import Mapping

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ...settings import variable
from ..access import SECURITY_HEADERS, TERMINAL_PAGE_HEADERS, Access
from ..api import API
from .starting import SESSIONS
from .terminals import TERMINAL_PAGE, TERMINALS

type Headers = list[tuple[bytes, bytes]]


def _header_pairs(cache: str, headers: Mapping[str, str] = SECURITY_HEADERS) -> Headers:
    """The headers every answer has, with how it may be cached."""
    named = {**headers, "Cache-Control": cache}
    return [(name.lower().encode(), value.encode()) for name, value in named.items()]


# Those headers of an answer the guard sets, whatever the app said: the
# API's is never kept, nor is the answer to any request that has a query
# (the way in has a code of one use in it, and the answer that drops it
# is not to be kept with it), the pages' is asked about each time, by
# its tag
OURS = frozenset(name for name, _ in _header_pairs(""))
OF_API = _header_pairs("no-store")
OF_PAGES = _header_pairs("no-cache")
OF_TERMINAL_PAGE = _header_pairs("no-cache", TERMINAL_PAGE_HEADERS)
# What a request to a name the dashboard does not answer to is told: the
# user who put a proxy in front of it reads there what is missing
OTHER_NAME = (
    "this dashboard answers on localhost, and at the address"
    f" {variable('dashboard_url')} gives"
)
# The header tailscale puts on a request that came from the internet, over
# tailscale funnel. No request can leave it out or make it up: tailscale
# drops those of its own names that a request arrives with
FROM_INTERNET = b"tailscale-funnel-request"
NOT_FOR_INTERNET = (
    "this dashboard is not for the internet: serve it to your tailnet alone,"
    " with tailscale serve and not tailscale funnel"
)


def _methods(path: str) -> tuple[str, ...]:
    """The methods a path is asked with: every route reads, but those of a
    terminal, which is typed into as well, and the one that starts a
    session, which reads nothing."""
    if path == SESSIONS:
        return ("POST",)
    return ("GET", "POST") if path.startswith(f"{TERMINALS}/") else ("GET",)


class Guard:
    """One request made to a name the dashboard does not answer to is
    refused (421), as DNS rebinding makes them, one that came from the
    internet too (403), and one of a method that is not GET (405), but for
    what types into a terminal or starts a session (POST), and the headers
    of every answer are set."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        of_api = path == API or path.startswith(API + "/")
        of_page = OF_TERMINAL_PAGE if path == TERMINAL_PAGE else OF_PAGES
        headers = OF_API if of_api or scope.get("query_string") else of_page
        hosts = [value for name, value in scope["headers"] if name == b"host"]
        named = hosts[0].decode("latin-1") if len(hosts) == 1 else None
        if not self.access.allowed_host(named):
            await _plain(send, headers, 421, OTHER_NAME)
            return
        if any(name == FROM_INTERNET for name, _ in scope["headers"]):
            await _plain(send, headers, 403, NOT_FOR_INTERNET)
            return
        methods = _methods(path)
        if scope["method"] not in methods:
            why = f"only {' and '.join(methods)} is answered"
            allowed = (b"allow", ", ".join(methods).encode())
            await _plain(send, headers, 405, why, allowed)
            return

        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                given = message.get("headers", [])
                kept = [(name, value) for name, value in given if name not in OURS]
                message = {**message, "headers": [*kept, *headers]}
            await send(message)

        await self.app(scope, receive, secured)


async def _plain(
    send: Send, headers: Headers, status: int, text: str, *extra: tuple[bytes, bytes]
) -> None:
    """Answer with a line of text, before the app sees the request."""
    body = (text + "\n").encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                *headers,
                *extra,
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
