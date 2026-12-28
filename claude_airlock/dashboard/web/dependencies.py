"""What the routes are given, through FastAPI's dependencies: what the app
holds while it runs (see Served), the dashboard of it, the token checked,
and the parts of a path."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import Depends, HTTPException, Request
from fastapi import Path as InPath

from ...settings import variable
from ..access import Access, Codes
from ..api import SEGMENT, Dashboard
from ..data.live import Hub, LiveFeed
from .terminals import Terminals

# What the lifespan of the app names what it holds by, see factory.py
SERVED = "served"
# The highest process id Linux gives, as pid_max bounds it
MOST_PID = 1 << 22


@dataclass(frozen=True, slots=True)
class Served:
    """What the app holds while it runs, made as it starts: the dashboard
    of a state directory, the hub of the pages that follow it and the feed
    that tells them, who may reach it, the codes of one use it takes for
    the way in, where its pages are, the threads the pages' streams
    wait on, and the terminals the pages show."""

    dashboard: Dashboard
    hub: Hub
    feed: LiveFeed
    access: Access
    codes: Codes
    static: Path
    streams: anyio.CapacityLimiter
    terminals: Terminals


async def served(request: Request) -> Served:
    """What the app holds, as its lifespan gave it."""
    held: Served = getattr(request.state, SERVED)
    return held


ServedDep = Annotated[Served, Depends(served)]


async def dashboard(held: ServedDep) -> Dashboard:
    """The dashboard the routes of the API read."""
    return held.dashboard


DashboardDep = Annotated[Dashboard, Depends(dashboard)]


async def authorised(request: Request, held: ServedDep) -> None:
    """What every route of the API depends on: the token, see access.py."""
    headers = request.headers
    if not held.access.authorised(headers.get("authorization"), headers.get("cookie")):
        raise HTTPException(
            401, "locked: open the address claude-airlock --dashboard prints"
        )


# What a browser says of a request (Sec-Fetch-Site) a page made of its own
# address, port and all
OWN_PAGE = "same-origin"


async def types(request: Request, held: ServedDep) -> None:
    """What every route of a terminal depends on besides the token, and
    the one that starts a session: the key to the terminals, at the
    address from elsewhere, and a page of that address, see access.py.
    Each refusal says what to do, the page shows it."""
    access, headers = held.access, request.headers
    if not access.terminal_key:
        raise HTTPException(
            403,
            "the terminals are off:"
            f" {variable('dashboard_terminal')}=1 in the config file shows them",
        )
    if not access.from_elsewhere(headers.get("host")):
        raise HTTPException(403, f"the terminals are shown at {access.url} alone")
    if not access.types(headers.get("cookie")):
        raise HTTPException(
            403,
            "this browser has no key to the terminals yet: open the address"
            " claude-airlock --dashboard --url prints",
        )
    if request.method == "GET":
        # Its answer is not for another page to read, but one could ask for
        # terminals until none is left. A browser that says nothing of who
        # asks is taken at its cookies
        own = headers.get("sec-fetch-site", OWN_PAGE) == OWN_PAGE
    else:
        own = access.from_own_page(headers.get("origin"))
    if not own:
        raise HTTPException(403, "asked by a page of another site")


async def body_of(request: Request, most: int) -> bytes:
    """What a request asks with, no longer than so many bytes. Of JSON
    alone: a page of another site cannot send that without being asked
    about first, which is refused."""
    if request.headers.get("content-type") != "application/json":
        raise HTTPException(415, "only JSON is taken")
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > most:
            raise HTTPException(413, "too much was asked at once")
    return bytes(body)


# What a route takes as a part of its path, see SEGMENT, and the launcher
# of a session, by its process id
Segment = Annotated[str, InPath(pattern=f"^{SEGMENT.pattern}$")]
LauncherId = Annotated[int, InPath(ge=1, le=MOST_PID)]
