"""The page of the dashboard, the way in, and the page of a session's
terminal."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from ...access import CODE_PARAMETER
from ..dependencies import ServedDep
from ..terminals import TERMINAL_PAGE

# The first of the pages, and the one of a terminal
INDEX = "index.html"
TERMINAL = "terminal.html"
# The longest code a request may give to get in
MOST_CODE = 200

router = APIRouter()


@router.get("/")
def page(
    request: Request,
    held: ServedDep,
    code: Annotated[
        str | None, Query(alias=CODE_PARAMETER, max_length=MOST_CODE)
    ] = None,
) -> Response:
    """The page, or with a code of one use the way in (see Codes of
    access.py): the token is set as a cookie, and the key to the
    terminals where it is given one (see Access.terminal_cookie), and the
    address the browser is sent on to holds the code no more. A code
    taken before, past its time or never made leads to the page that says
    how to get in."""
    if code is None:
        return FileResponse(held.static / INDEX)
    if not held.codes.take(code):
        return RedirectResponse("/#/locked", status_code=303)
    entered = RedirectResponse("/", status_code=303)
    named = request.headers.get("host")
    for cookie in (held.access.cookie(named), held.access.terminal_cookie(named)):
        if cookie is not None:
            entered.headers.append("set-cookie", cookie)
    return entered


@router.get(TERMINAL_PAGE)
def terminal(request: Request, held: ServedDep) -> Response:
    """The page of a session's terminal, the session named after the # of
    its address. Opened on the loopback, it is that of the address the
    terminals are shown at, which the browser takes what is after the #
    along to: for a browser that has the token alone, no other is told
    the address."""
    access, headers = held.access, request.headers
    here = access.from_elsewhere(headers.get("host"))
    known = access.authorised(headers.get("authorization"), headers.get("cookie"))
    if access.terminals_at and known and not here:
        return RedirectResponse(access.terminals_at + TERMINAL_PAGE, status_code=303)
    return FileResponse(held.static / TERMINAL)
