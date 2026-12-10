"""A conversation of a project: its trace, its events and the commands it
ran a page at a time, and one of its events whole."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from ..dependencies import DashboardDep, Segment
from ..params import CommandsAsked, EventsAsked
from ..responses import Json

router = APIRouter(prefix="/projects/{project}/conversations/{conversation}")


@router.get("")
def conversation(
    project: Segment, conversation: Segment, dashboard: DashboardDep
) -> Json:
    return Json(dashboard.conversation(project, conversation))


@router.get("/events")
def events(
    project: Segment,
    conversation: Segment,
    asked: Annotated[EventsAsked, Query()],
    dashboard: DashboardDep,
) -> Json:
    said = dashboard.events(
        project,
        conversation,
        asked.choice(),
        asked.offset,
        asked.limit,
        asked.latest_first,
    )
    return Json(said)


@router.get("/commands")
def commands(
    project: Segment,
    conversation: Segment,
    asked: Annotated[CommandsAsked, Query()],
    dashboard: DashboardDep,
) -> Json:
    said = dashboard.commands(
        project, conversation, asked.query(), asked.offset, asked.limit
    )
    return Json(said)


@router.get("/events/{event}")
def event(
    project: Segment,
    conversation: Segment,
    event: Annotated[int, Path(ge=0)],
    dashboard: DashboardDep,
) -> Json:
    return Json(dashboard.event(project, conversation, event))
