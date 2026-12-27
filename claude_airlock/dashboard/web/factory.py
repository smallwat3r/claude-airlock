"""The app of the dashboard, made for a wired state directory: what it
holds is made as it starts (see Served), in the lifespan given to each
request, and let go of as it stops, the pages' streams closed and the
feed stopped."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import anyio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp

from ..access import Access, Codes
from ..api import Wired
from ..data.live import MOST_SUBSCRIBERS
from . import problems
from .dependencies import SERVED, Served
from .guard import Guard
from .responses import Json
from .routes import api_router, pages
from .terminals import Terminals

# Where the pages are
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
# The most connections uvicorn holds at once, streams among them
MOST_CONNECTIONS = 64

type Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[dict[str, Served]]]


def _lifespan(
    wired: Wired, access: Access, codes: Codes, terminals: Terminals, static: Path
) -> Lifespan:
    """What the app holds from as it starts to as it stops, see Served."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[dict[str, Served]]:
        held = Served(
            dashboard=wired.dashboard,
            hub=wired.hub,
            feed=wired.feed,
            access=access,
            codes=codes,
            static=static,
            # The threads the streams wait on, one for each page there
            # can be: made in the loop that runs them
            streams=anyio.CapacityLimiter(MOST_SUBSCRIBERS),
            terminals=terminals,
        )
        try:
            yield {SERVED: held}
        finally:
            wired.hub.close_all()
            terminals.close_all()
            await anyio.to_thread.run_sync(wired.feed.stop)

    return lifespan


def create_app(
    wired: Wired,
    access: Access,
    static: Path = STATIC_DIR,
    codes: Codes | None = None,
    terminals: Terminals | None = None,
) -> ASGIApp:
    """The dashboard of a wired state directory behind its guard, see the
    package: the routes of the page and of the API, then the static
    files. The guard wraps the app, see guard.py. Without codes it has
    no way in but the token itself, as a bearer token or in a cookie, and
    without terminals none to show."""
    app = FastAPI(
        title="claude-airlock dashboard",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan(
            wired, access, codes or Codes(), terminals or Terminals(), static
        ),
        default_response_class=Json,
    )
    problems.install(app)
    app.include_router(pages.router)
    app.include_router(api_router())
    app.mount("/", StaticFiles(directory=static), name="static")
    return Guard(app, access)
