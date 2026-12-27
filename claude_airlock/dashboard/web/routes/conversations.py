"""A conversation of a project: its trace, its events and the commands it
ran a page at a time, the sections of its trace a page asks for apart
(see SECTIONS), and one of its events whole. And what is known of it
before its trace is read (see brief) and where it is kept on the host
(see records), which wait for nothing.

Each needs the trace of the conversation, which is made as it is first
asked for, on a thread of the dashboard's own, and can take a minute
(see TraceMaker of conversations.py). A route waits TRACE_WAIT_SECONDS
for it, on one of a few threads of their own (see readers), then says the
trace is being read and when to ask again, which the page does: the
other routes and the files of the page, which share the threads of the
pool, never wait behind a trace."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Path, Query, Request

from ...api import Stale
from ...data.conversations import BeingRead
from ...trace.sections.changes import MOST_FILES
from ...trace.views import Section
from ..dependencies import DashboardDep, Segment
from ..params import (
    CommandsAsked,
    EventAsked,
    EventsAsked,
    ReviewAsked,
    ReviewedAsked,
)
from ..responses import Json, being_read

# Seconds a route waits for a trace in the making, and seconds after
# which the page is told to ask again: sooner than a trace that took
# longer than the wait to make is made anew (see LIVE_MADE_EVERY and
# _KeptTrace.fresh of conversations.py)
TRACE_WAIT_SECONDS = 3.0
RETRY_SECONDS = 2
# The threads the routes of a trace run on, each held for as long as a
# route waits at the most, and what the app holds them under: past them
# a request waits its turn, on no thread
MOST_READERS = 8
READERS = "trace_readers"
# The sections of a trace a page asks for apart, each at .../NAME
SECTIONS = (
    Section.TURNS,
    Section.TIMELINE,
    Section.TROUBLES,
    Section.CHANGES,
    Section.PROCESSES,
)

router = APIRouter(prefix="/projects/{project}/conversations/{conversation}")


async def readers(request: Request) -> anyio.CapacityLimiter:
    """The threads the routes of a trace run on, see MOST_READERS: made
    for the app by the first request that asks, in the loop that runs
    them."""
    state = request.app.state
    if not hasattr(state, READERS):
        setattr(state, READERS, anyio.CapacityLimiter(MOST_READERS))
    limiter: anyio.CapacityLimiter = getattr(state, READERS)
    return limiter


ReadersDep = Annotated[anyio.CapacityLimiter, Depends(readers)]


async def answered(ask: Callable[[], dict], limiter: anyio.CapacityLimiter) -> Json:
    """What a route that reads a trace answers: what it asks of the
    dashboard, asked and written as JSON on a thread of the readers, or
    that the trace is still being read, or that it is another than the
    one the page read (409, with when it was made)."""
    try:
        return await anyio.to_thread.run_sync(lambda: Json(ask()), limiter=limiter)
    except BeingRead as reading:
        return being_read(reading, RETRY_SECONDS)
    except Stale as stale:
        return Json({"error": str(stale), "made": stale.made}, status_code=409)


@router.get("")
async def conversation(
    project: Segment,
    conversation: Segment,
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    def ask() -> dict:
        return dashboard.conversation(project, conversation, TRACE_WAIT_SECONDS)

    return await answered(ask, limiter)


@router.get("/brief")
def brief(project: Segment, conversation: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.conversation_brief(project, conversation))


@router.get("/records")
def records(project: Segment, conversation: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.records_of_conversation(project, conversation))


@router.get("/events")
async def events(
    project: Segment,
    conversation: Segment,
    asked: Annotated[EventsAsked, Query()],
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    # Refused before a reader is taken, see EventsAsked.counted
    choice = asked.choice()

    def ask() -> dict:
        return dashboard.events(
            project,
            conversation,
            choice,
            asked.offset,
            asked.limit,
            asked.latest_first,
            TRACE_WAIT_SECONDS,
        )

    return await answered(ask, limiter)


def _section_route(name: Section) -> None:
    """The route of a section of a trace, at .../NAME, see
    Dashboard.section."""

    async def section(
        project: Segment,
        conversation: Segment,
        dashboard: DashboardDep,
        limiter: ReadersDep,
    ) -> Json:
        def ask() -> dict:
            return dashboard.section(project, conversation, name, TRACE_WAIT_SECONDS)

        return await answered(ask, limiter)

    router.add_api_route(f"/{name}", section, methods=["GET"], name=name.value)


for _name in SECTIONS:
    _section_route(_name)


@router.get("/commands")
async def commands(
    project: Segment,
    conversation: Segment,
    asked: Annotated[CommandsAsked, Query()],
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    # Refused before a reader is taken, see CommandsAsked.counted
    query = asked.query()

    def ask() -> dict:
        return dashboard.commands(
            project,
            conversation,
            query,
            asked.offset,
            asked.limit,
            TRACE_WAIT_SECONDS,
        )

    return await answered(ask, limiter)


@router.get("/review")
async def review(
    project: Segment,
    conversation: Segment,
    asked: Annotated[ReviewAsked, Query()],
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    def ask() -> dict:
        return dashboard.review(project, conversation, asked.turn, TRACE_WAIT_SECONDS)

    return await answered(ask, limiter)


@router.get("/review/{file}")
async def reviewed(
    project: Segment,
    conversation: Segment,
    file: Annotated[int, Path(ge=0, lt=MOST_FILES)],
    asked: Annotated[ReviewedAsked, Query()],
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    def ask() -> dict:
        return dashboard.reviewed(
            project, conversation, file, asked.turn, asked.made, TRACE_WAIT_SECONDS
        )

    return await answered(ask, limiter)


@router.get("/events/{event}")
async def event(
    project: Segment,
    conversation: Segment,
    event: Annotated[int, Path(ge=0)],
    asked: Annotated[EventAsked, Query()],
    dashboard: DashboardDep,
    limiter: ReadersDep,
) -> Json:
    def ask() -> dict:
        return dashboard.event(
            project, conversation, event, asked.made, TRACE_WAIT_SECONDS
        )

    return await answered(ask, limiter)
