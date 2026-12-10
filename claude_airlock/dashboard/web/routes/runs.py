"""The runs of the machine or of a project, a page at a time, and one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ..dependencies import DashboardDep, Segment
from ..params import RunsAsked
from ..responses import Json

router = APIRouter(prefix="/runs")


@router.get("")
def runs(asked: Annotated[RunsAsked, Query()], dashboard: DashboardDep) -> Json:
    said = dashboard.runs(asked.slug, asked.query(), asked.offset, asked.limit)
    return Json(said)


@router.get("/{run}")
def run(run: Segment, dashboard: DashboardDep) -> Json:
    return Json(dashboard.run(run))
