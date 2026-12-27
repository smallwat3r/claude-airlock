"""The page of the dashboard, and the way in."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from ...access import CODE_PARAMETER
from ..dependencies import ServedDep

# The first of the pages
INDEX = "index.html"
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
    access.py): the token is set as a cookie, and the address the
    browser is sent on to holds the code no more. A code taken before,
    past its time or never made leads to the page that says how to get
    in."""
    if code is None:
        return FileResponse(held.static / INDEX)
    if not held.codes.take(code):
        return RedirectResponse("/#/locked", status_code=303)
    entered = RedirectResponse("/", status_code=303)
    cookie = held.access.cookie(request.headers.get("host"))
    entered.headers.append("set-cookie", cookie)
    return entered
