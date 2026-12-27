"""The terminal of a running session: what it shows, as a stream of lines
of JSON for as long as the page reads them, and what is typed into it,
see terminals.py and remote/wire.py."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from ....remote import wire
from ..dependencies import LauncherId, Segment, ServedDep, body_of, types
from ..terminals import NoTerminal, View

router = APIRouter(prefix="/terminals", dependencies=[Depends(types)])


async def _lines(view: View) -> AsyncIterator[bytes]:
    """The id the page asks by, then what the launcher tells."""
    yield json.dumps({"view": view.id}).encode() + b"\n"
    async for line in view.told():
        yield line


@router.get("/{launcher}")
async def shown(launcher: LauncherId, held: ServedDep) -> Response:
    try:
        view = await held.terminals.show(launcher)
    except NoTerminal as problem:
        raise HTTPException(404, str(problem)) from None
    return StreamingResponse(
        _lines(view),
        media_type="application/x-ndjson",
        # Let go of whether the page went, or the session did
        background=BackgroundTask(held.terminals.let_go, view),
    )


@router.post("/{launcher}/{view}", status_code=204)
async def asked(
    launcher: LauncherId, view: Segment, request: Request, held: ServedDep
) -> Response:
    """Do one thing the page asks of the terminal it shows."""
    body = await body_of(request, wire.MOST_ASKED)
    try:
        wanted = wire.asked(body)
    except ValueError:
        raise HTTPException(400, "nothing the terminal can be asked for") from None
    try:
        await held.terminals.shown(launcher, view).ask(wanted)
    except NoTerminal as problem:
        raise HTTPException(410, str(problem)) from None
    return Response(status_code=204)
