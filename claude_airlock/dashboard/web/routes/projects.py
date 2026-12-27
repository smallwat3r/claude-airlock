"""Every project, one, what its conversations did, its conversations a page
at a time, and its code."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ..dependencies import DashboardDep, Segment
from ..params import CodeAsked, ConversationsAsked
from ..responses import Json

router = APIRouter(prefix="/projects")


@router.get("")
def projects(dashboard: DashboardDep) -> Json:
    return Json(dashboard.projects())


@router.get("/{project}")
def project(project: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.project(project))


@router.get("/{project}/stats")
def stats(project: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.project_stats(project))


@router.get("/{project}/conversations")
def conversations(
    project: Segment,
    asked: Annotated[ConversationsAsked, Query()],
    dashboard: DashboardDep,
) -> Json:
    query = asked.query()
    said = dashboard.project_conversations(project, query, asked.offset, asked.limit)
    return Json(said)


@router.get("/{project}/code")
def code_files(project: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.code_files(project))


@router.get("/{project}/code/file")
def code_file(
    project: Segment, asked: Annotated[CodeAsked, Query()], dashboard: DashboardDep
) -> Json:
    return Json(dashboard.code_file(project, asked.path))
