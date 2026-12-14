"""What each failure is answered with: JSON that says why, as a page reads
it (see api.js), never what FastAPI says of the request."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException

from ..api import NotFound, OutOfBounds
from .responses import Json

# Who said what failed: uvicorn's log, which docker keeps
LOG = logging.getLogger("claude_airlock.dashboard")


async def not_found(request: Request, problem: Exception) -> Response:
    """What the dashboard has not: no such project, run or event."""
    return Json({"error": str(problem)}, status_code=404)


async def refused(request: Request, problem: Exception) -> Response:
    """What the app refused, a route it has not or the token missing."""
    if not isinstance(problem, HTTPException):
        return await failed(request, problem)
    return Json(
        {"error": problem.detail},
        status_code=problem.status_code,
        headers=problem.headers,
    )


async def out_of_bounds(request: Request, problem: Exception) -> Response:
    """A request past a bound of the API's that no model of a query holds
    it to, said with why, see OutOfBounds."""
    return Json({"error": str(problem)}, status_code=400)


async def unread(request: Request, problem: Exception) -> Response:
    """A request whose query or path the API does not take, see params.py."""
    return Json({"error": "the request is not one the API takes"}, status_code=400)


async def failed(request: Request, problem: Exception) -> Response:
    """What the dashboard failed at, said in its log alone."""
    # The traceback is logged as the server raises it again
    LOG.error("the dashboard failed to answer %s", request.url.path)
    return Json(
        {
            "error": "the dashboard failed, docker logs claude-airlock-dashboard says why"
        },
        status_code=500,
    )


def install(app: FastAPI) -> None:
    """Have the app answer each failure as this module does."""
    app.add_exception_handler(NotFound, not_found)
    app.add_exception_handler(OutOfBounds, out_of_bounds)
    app.add_exception_handler(HTTPException, refused)
    app.add_exception_handler(RequestValidationError, unread)
    app.add_exception_handler(Exception, failed)
