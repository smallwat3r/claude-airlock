"""What the dashboard is, what it holds in all, and what a page searches."""

from __future__ import annotations

from fastapi import APIRouter

from ..dependencies import DashboardDep
from ..responses import Json

router = APIRouter()


@router.get("/meta")
def meta(dashboard: DashboardDep) -> Json:
    return Json(dashboard.meta())


@router.get("/overview")
def overview(dashboard: DashboardDep) -> Json:
    return Json(dashboard.overview())


@router.get("/index")
def index(dashboard: DashboardDep) -> Json:
    return Json(dashboard.index())
