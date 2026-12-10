"""The answer every route of the dashboard gives, see the package."""

from __future__ import annotations

from fastapi.responses import Response

from ..api import as_json


class Json(Response):
    """An answer of JSON, as as_json writes it."""

    media_type = "application/json"

    def render(self, content: object) -> bytes:
        return as_json(content)


def being_read(problem: Exception, retry: int) -> Json:
    """What a route answers of what is still being read: not there yet,
    with "reading" for a page to tell it from a failure, and after how
    many seconds to ask again."""
    return Json(
        {"error": str(problem), "reading": True},
        status_code=503,
        headers={"Retry-After": str(retry)},
    )
