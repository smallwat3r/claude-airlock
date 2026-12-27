"""The routes of the dashboard, by what they are of: the page and the
way in (pages.py), and the JSON API of api.py, each route behind the
token.

  overview.py       the meta, the overview and what a page searches
  runs.py           the runs a query takes, and one run
  projects.py       every project, one, and its conversations a query
                    takes
  conversations.py  a conversation, its events and one of them
  network.py        the places the runs reached
  stream.py         what the running sessions do, as server-sent events
  terminals.py      the terminal of a running session, shown and typed
                    into, behind a key of its own
  sessions.py       a session started, behind that key too"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ...api import API
from ..dependencies import authorised
from ..responses import Json
from . import (
    conversations,
    network,
    overview,
    pages,
    projects,
    runs,
    sessions,
    stream,
    terminals,
)

__all__ = ["api_router", "pages"]


def api_router() -> APIRouter:
    """The routes of the API, each behind the token."""
    api = APIRouter(
        prefix=API, dependencies=[Depends(authorised)], default_response_class=Json
    )
    reads = (overview, runs, projects, conversations, network, stream)
    for each in (*reads, terminals, sessions):
        api.include_router(each.router)
    return api
