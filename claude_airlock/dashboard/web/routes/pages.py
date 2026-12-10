"""The page of the dashboard, and the way in."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, RedirectResponse, Response

from ...access import TOKEN_PARAMETER
from ..dependencies import ServedDep

# The first of the pages
INDEX = "index.html"
# The longest token a request may give to get in
MOST_TOKEN = 200

router = APIRouter()


@router.get("/")
def page(
    held: ServedDep,
    token: Annotated[
        str | None, Query(alias=TOKEN_PARAMETER, max_length=MOST_TOKEN)
    ] = None,
) -> Response:
    """The page, or with the token the way in: the token is set as a
    cookie, and the address the browser is sent on to holds it no more."""
    if token is None:
        return FileResponse(held.static / INDEX)
    if not held.access.matches(token):
        return RedirectResponse("/#/locked", status_code=303)
    entered = RedirectResponse("/", status_code=303)
    entered.headers.append("set-cookie", held.access.cookie())
    return entered
