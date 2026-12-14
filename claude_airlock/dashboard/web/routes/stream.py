"""What the running sessions do, as server-sent events, see live.py."""

from __future__ import annotations

from collections.abc import AsyncIterator

import anyio
from fastapi import APIRouter
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from ...api import as_json
from ...data.live import Message, Subscription
from ..dependencies import ServedDep
from ..responses import Json

# Seconds between two lines of the stream that say it is still there
HEARTBEAT_SECONDS = 15.0
# What a page waits before it opens its stream anew, in milliseconds
RETRY_MS = 3000

router = APIRouter()


async def told(
    subscription: Subscription, first: bytes, limiter: anyio.CapacityLimiter
) -> AsyncIterator[bytes]:
    """A page's stream: the runs as they were as it opened, then what the
    hub tells it, a line that says it is still there when nothing comes
    for HEARTBEAT_SECONDS, until the hub closes it. Each wait is on a
    thread of the limiter's, let go of as the page goes: closing the
    subscription ends it at once."""
    yield f"retry: {RETRY_MS}\n\n".encode() + Message("runs", first.decode()).framed()
    while True:
        taken = await anyio.to_thread.run_sync(
            subscription.take,
            HEARTBEAT_SECONDS,
            abandon_on_cancel=True,
            limiter=limiter,
        )
        if taken is None:
            return
        yield b"".join(message.framed() for message in taken) or b": still here\n\n"


@router.get("/stream")
async def stream(held: ServedDep) -> Response:
    """A page's stream, see told: none past MOST_SUBSCRIBERS pages, and
    the feed started for the first."""
    dashboard, hub, feed = held.dashboard, held.hub, held.feed
    subscription = hub.subscribe()
    if subscription is None:
        return Json({"error": "too many pages are open"}, status_code=503)
    try:
        feed.start()
        first = await anyio.to_thread.run_sync(
            lambda: as_json(
                dashboard.payload(dashboard.catalogue.snapshot(), feed.live())
            )
        )
    except BaseException:
        hub.unsubscribe(subscription)
        raise
    return StreamingResponse(
        told(subscription, first, held.streams),
        media_type="text/event-stream; charset=utf-8",
        # Let go of whether the page went, or the hub closed it
        background=BackgroundTask(hub.unsubscribe, subscription),
    )
