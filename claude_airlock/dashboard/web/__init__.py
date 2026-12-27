"""The dashboard's HTTP server, as its container runs it (see __main__.py):
FastAPI on uvicorn, in the dashboard's image alone. The launcher, which
starts the container (see sidecar.py), imports none of it.

  GET /                 the page, and with ?code= the way in: for a code
                        of one use the launcher made, the token is set
                        as a cookie, and the address the browser is sent
                        on to holds the code no more
  GET /assets/...       the scripts, styles and icons of the page
  GET /api/v1/...       the JSON API of api.py, with the token alone
  GET /api/v1/stream    what the running sessions do, as server-sent
                        events (see live.py), with the token alone
  GET /terminal         the page of a running session's terminal
  GET, POST /api/v1/terminals/...
                        that terminal, shown and typed into, with a key
                        of its own besides the token, see terminals.py
  POST /api/v1/sessions
                        a session started in a project, with that key
                        too, see starting.py

Of a request, before anything else (see Guard): the name it was made to
(see Access.allowed_host), then its method, GET alone but for what types
into a terminal or starts a session, every other route reads.
Every answer has the headers of SECURITY_HEADERS, one that says what
failed among them, and none to a request with a query is kept by the
browser. The static files hold nothing of a session and are
given to any request made to the loopback, for a page to say how to get
in.

  factory.py        create_app: the app of a wired state directory, what
                    it is given as it starts and lets go of as it stops
  guard.py          what every request passes first, and the headers of
                    every answer
  connections.py    a connection as uvicorn holds it, closed when it makes
                    no request whole in time, or reads none of an answer
  dependencies.py   what the routes are given: the dashboard, the token
                    checked, the parts of a path
  params.py         what each list takes of a query, checked and made
                    into the query of queries.py it stands for
  problems.py       what each failure is answered with
  responses.py      the JSON answer every route gives
  terminals.py      the terminals the pages show, as the launchers of
                    their sessions give them
  starting.py       a session asked for of --dashboard, which starts it
  routes/           the routes, by what they are of

What a route answers is written by as_json, never by FastAPI's encoder,
which would walk all of it first: the events of a trace are many. The
routes read the disk, on the threads of the pool, but for those of a
conversation, which wait for its trace on a few threads of their own
(see routes/conversations.py). A page's stream waits for what it is told
on a thread of its own, see routes/stream.py."""

from __future__ import annotations

from .connections import Connection
from .factory import MOST_CONNECTIONS, create_app
from .terminals import Terminals

__all__ = ["MOST_CONNECTIONS", "Connection", "Terminals", "create_app"]
