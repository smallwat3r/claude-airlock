"""Where the runs of the machine or of a project reached, a page at a
time."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ..dependencies import DashboardDep
from ..params import PlacesAsked
from ..responses import Json

router = APIRouter()


@router.get("/network")
def network(asked: Annotated[PlacesAsked, Query()], dashboard: DashboardDep) -> Json:
    said = dashboard.network(asked.slug, asked.query(), asked.offset, asked.limit)
    return Json(said)
