"""The terminals the pages show: for each, a connection to the launcher
of its session (see remote/door.py), which shows it and types into it. A
launcher is known by its process id, which docker's label of its session
says, and whoever started it before it has one (see starting.py).

What a page asks for names its view, which its own stream told it: it
types only where it is shown what comes of it, and into the terminal it
is shown."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator

from ...recording.unix_socket import launcher_socket
from ...remote import wire
from ..api import API

# Where the page of a terminal is, and its routes
TERMINAL_PAGE = "/terminal"
TERMINALS = f"{API}/terminals"
# The most terminals shown at once, of every session
MOST_SHOWN = 8
# Seconds a launcher is given to take a connection or a request, and
# between two lines that say a view is still there when nothing is told
ANSWER_SECONDS = 5.0
STILL_THERE_SECONDS = 15.0


class NoTerminal(Exception):
    """There is no terminal to show: why, said to the page."""


class View:
    """A terminal shown on one page."""

    def __init__(
        self,
        launcher: int,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self.launcher = launcher
        self.id = secrets.token_urlsafe(16)
        self._reader = reader
        self._writer = writer
        # One request is written whole before the next
        self._asking = asyncio.Lock()

    async def told(self) -> AsyncIterator[bytes]:
        """What the launcher tells of the terminal, a line at a time, and
        an empty one when it tells nothing for a while. Until it is
        gone."""
        while True:
            line = asyncio.wait_for(self._reader.readline(), STILL_THERE_SECONDS)
            try:
                told = await line
            except TimeoutError:
                yield b"\n"
                continue
            except (OSError, ValueError):
                return
            if not told:
                return
            yield told

    async def ask(self, wanted: wire.Asked) -> None:
        """Ask the launcher for something. Raises NoTerminal when it is
        gone, or does not take it in time."""
        try:
            async with self._asking, asyncio.timeout(ANSWER_SECONDS):
                self._writer.write(wire.asking(wanted))
                await self._writer.drain()
        except OSError:
            self.close()
            raise NoTerminal("the session does not answer") from None

    def close(self) -> None:
        self._writer.close()


class Terminals:
    """The views the pages have open, by the directory the launchers
    listen in: none to be had without one."""

    def __init__(self, directory: str = "") -> None:
        self._directory = directory
        self._shown: dict[str, View] = {}
        # Those a launcher is being asked for
        self._opening = 0

    async def show(self, launcher: int) -> View:
        """A new view of the terminal of a launcher. Raises NoTerminal
        when it has none."""
        if len(self._shown) + self._opening >= MOST_SHOWN:
            raise NoTerminal("too many terminals are open, close one")
        if self._directory:
            path = launcher_socket(self._directory, launcher)
            self._opening += 1
            try:
                async with asyncio.timeout(ANSWER_SECONDS):
                    reader, writer = await asyncio.open_unix_connection(
                        path, limit=wire.MOST_LINE
                    )
                view = View(launcher, reader, writer)
                self._shown[view.id] = view
                return view
            except OSError:
                pass
            finally:
                self._opening -= 1
        raise NoTerminal(
            "this session has no terminal to show: it is over, or runs outside tmux"
        )

    def shown(self, launcher: int, view: str) -> View:
        """An open view of a launcher's terminal by its id. Raises
        NoTerminal when there is none."""
        found = self._shown.get(view)
        if found is None or found.launcher != launcher:
            raise NoTerminal("the terminal is no longer shown on this page")
        return found

    def let_go(self, view: View) -> None:
        """Close a view, its page is gone."""
        self._shown.pop(view.id, None)
        view.close()

    def close_all(self) -> None:
        for view in list(self._shown.values()):
            self.let_go(view)
