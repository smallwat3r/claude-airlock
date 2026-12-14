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

from ..access import Access, Codes
from ..api import SEGMENT, Dashboard
from ..data.live import Hub, LiveFeed

# What the lifespan of the app names what it holds by, see factory.py
SERVED = "served"


@dataclass(frozen=True, slots=True)
class Served:
    """What the app holds while it runs, made as it starts: the dashboard
    of a state directory, the hub of the pages that follow it and the feed
    that tells them, who may reach it, the codes of one use it takes for
    the way in, where its pages are, and the threads the pages' streams
    wait on."""

    dashboard: Dashboard
    hub: Hub
    feed: LiveFeed
    access: Access
    codes: Codes
    static: Path
    streams: anyio.CapacityLimiter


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


# What a route takes as a part of its path, see SEGMENT
Segment = Annotated[str, InPath(pattern=f"^{SEGMENT.pattern}$")]
