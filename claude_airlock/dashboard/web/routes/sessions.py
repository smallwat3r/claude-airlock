"""A session started from a page, in a project of the machine, see
starting.py. What it shows is the terminal of its launcher from then on,
see terminals.py."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ....remote import wire
from ....remote.wire import NotStarted
from ....settings import variable
from ...api import Starts
from ..dependencies import DashboardDep, body_of, types
from ..responses import Json
from ..starting import started

router = APIRouter(prefix="/sessions", dependencies=[Depends(types)])


@router.post("", status_code=201)
async def start(request: Request, dashboard: DashboardDep) -> Json:
    if dashboard.starts is Starts.OFF:
        raise HTTPException(
            403,
            "no session is started from here:"
            f" {variable('dashboard_start')}=1 in the config file has them started",
        )
    try:
        project = wire.start_asked(await body_of(request, wire.MOST_START))
    except ValueError:
        raise HTTPException(400, "no project to start a session in") from None
    try:
        launcher = await started(dashboard.starters_dir, project)
    except NotStarted as problem:
        raise HTTPException(409, str(problem)) from None
    return Json({"launcher": launcher}, status_code=201)
