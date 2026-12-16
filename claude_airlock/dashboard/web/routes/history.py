"""What the sessions and the conversations of the projects did, by the
hour."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from ..dependencies import DashboardDep
from ..params import HistoryAsked
from ..responses import Json

router = APIRouter()


@router.get("/history")
def history(asked: Annotated[HistoryAsked, Query()], dashboard: DashboardDep) -> Json:
    said = dashboard.history(
        asked.slug, asked.projects(), asked.not_projects(), asked.seconds()
    )
    return Json(said)
