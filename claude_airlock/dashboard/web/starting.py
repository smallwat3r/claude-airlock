"""Where the dashboard asks for a session to be started: --dashboard on
the host, which starts it (see host/starter.py). The dashboard says which
project, by the name of its records, and nothing else of it."""

from __future__ import annotations

import asyncio

from ...recording.unix_socket import launcher_sockets
from ...remote import wire
from ...remote.wire import NotStarted
from ..api import API

# The route that asks for one
SESSIONS = f"{API}/sessions"
# Seconds --dashboard is given to take what it is asked, and to answer it:
# longer than it gives the launcher it starts, for its reason to be told
# (STARTING_SECONDS and SHOWING_SECONDS of host/starter.py)
CONNECT_SECONDS = 5.0
ANSWER_SECONDS = 90.0


async def started(directory: str, project: str) -> int:
    """Have a session started in a project by whichever --dashboard takes
    it, of those that listen in a directory: one that was killed leaves
    its socket behind. The process id of its launcher, by which its
    terminal is found. Raises NotStarted, with why, when it is not."""
    for path in launcher_sockets(directory):
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                reader, writer = await asyncio.open_unix_connection(
                    path, limit=wire.MOST_ANSWER
                )
        except OSError:
            continue
        try:
            async with asyncio.timeout(ANSWER_SECONDS):
                writer.write(wire.start(project))
                await writer.drain()
                return wire.start_answered(await reader.readline())
        except (OSError, ValueError):
            # Not asked of another: this one may start it still
            raise NotStarted("claude-airlock --dashboard does not answer") from None
        finally:
            writer.close()
    raise NotStarted(
        "claude-airlock --dashboard does not run on the host, which starts the sessions"
    )
