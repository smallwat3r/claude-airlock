"""What the dashboard's container runs (docker/dashboard/Dockerfile):
python -m claude_airlock.dashboard --port PORT, PORT the port of the host
the container is published at, which the cookie is named by (see
access.py). It serves the app of web/ with uvicorn on PORT of
sidecar.py in the container, for every session of the state directory
HOME and XDG_STATE_HOME name, with the token kept there and the codes
of one use the launcher writes there (see sidecar.py and access.py).

--listen says where it listens, everywhere in its container by default:
docker publishes it on the host's loopback alone. Run anywhere else, as
a check of the dashboard on the host, it is to be given the loopback:
nothing refuses another address.

--url says what address it is reached at from elsewhere, that of a proxy
the user runs in front of it: it answers to its name too (see access.py).

--terminal has it show the terminals of the sessions in tmux and type
into them, at that address alone, with the key the launcher keeps for it
next to the token (see access.py and web/terminals.py).

--start has it ask --dashboard on the host to start a session in a
project, with the same key (see web/starting.py).

--code says where the code of the projects is mounted, for it to show it
(see host/code.py and data/code.py).

--proxy-log says where the egress proxy's log is, the volume it is kept
in mounted read-only (see sidecar.py): what the filtered sessions ask of
it is read there, as they run and in their traces (see Host.egress_log)."""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys

import uvicorn

from ..settings import detect_host
from .access import Access, Codes, read_token
from .api import wired
from .data.code import Code
from .host.sidecar import CODES, PORT, TERMINAL_KEY_FILE, TOKEN_FILE
from .web import MOST_CONNECTIONS, Connection, Terminals, create_app

# Where it listens in its container, where docker publishes it from
EVERYWHERE = "0.0.0.0"  # noqa: S104, in its own network namespace


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m claude_airlock.dashboard")
    parser.add_argument(
        "--port",
        type=int,
        required=True,
        help="the port of the host it is reached at",
    )
    parser.add_argument("--listen", default=EVERYWHERE, help="the address to listen on")
    parser.add_argument("--listen-port", type=int, default=PORT)
    parser.add_argument(
        "--url", default="", help="the address it is reached at from elsewhere"
    )
    parser.add_argument(
        "--terminal",
        action="store_true",
        help="show the sessions' terminals there, to type into",
    )
    parser.add_argument(
        "--start", action="store_true", help="start sessions from there too"
    )
    parser.add_argument("--code", default="", help="where the projects are mounted")
    parser.add_argument("--proxy-log", help="where the egress proxy's log is mounted")
    args = parser.parse_args(argv)
    found = detect_host(os.environ)
    host = dataclasses.replace(found, egress_log=args.proxy_log)
    kept = host.state.dashboard_dir
    try:
        token = read_token(os.path.join(kept, TOKEN_FILE))
        terminal = os.path.join(kept, TERMINAL_KEY_FILE)
        terminal_key = read_token(terminal) if args.terminal else ""
    except (OSError, ValueError) as problem:
        print(f"the dashboard has no token: {problem}", file=sys.stderr)
        return 1
    codes = Codes(os.path.join(kept, CODES))
    access = Access(token, args.port, args.url, terminal_key)
    terminals = Terminals(host.state.terminals_dir)
    dashboard = wired(
        host,
        starting=args.start,
        code=Code(args.code),
        terminals_at=access.terminals_at,
    )
    app = create_app(dashboard, access, codes=codes, terminals=terminals)
    uvicorn.run(
        app,
        host=args.listen,
        port=args.listen_port,
        # uvicorn's own, closed when it asks nothing whole in time
        http=Connection,
        loop="asyncio",
        ws="none",
        lifespan="on",
        # It is reached through docker's port alone: no header of a
        # proxy in front of it is taken for where a request came from
        proxy_headers=False,
        server_header=False,
        access_log=False,
        log_level="warning",
        limit_concurrency=MOST_CONNECTIONS,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=2,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
