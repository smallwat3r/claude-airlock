"""The answer every route of the dashboard gives, see the package."""

from __future__ import annotations

from fastapi.responses import Response

from ..api import as_json


class Json(Response):
    """An answer of JSON, as as_json writes it."""

    media_type = "application/json"

    def render(self, content: object) -> bytes:
        return as_json(content)
