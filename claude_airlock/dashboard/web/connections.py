"""A connection to the dashboard's server, as uvicorn holds one (its h11
protocol), given only so long to make a request whole.

uvicorn answers 503 once it holds MOST_CONNECTIONS (see factory.py), and
it counts every connection, one that has asked nothing yet too. Its one
timer closes a connection that sends nothing more for a while after an
answer: one that never asks, or sends half a request, is held for as
long as whoever made it likes, and so many of them shut everyone else
out. Without the token, and the name a request is made to never comes
into it: a session on Docker Desktop reaches the port
(host.docker.internal), and so does another user of the machine."""

from __future__ import annotations

import asyncio

from uvicorn.protocols.http.h11_impl import H11Protocol

# The seconds a connection has to make a request whole, from when it is
# made and from the answer to the request before: a browser sends one at
# once, and opens a connection only to ask
REQUEST_SECONDS = 5.0


class Connection(H11Protocol):
    """uvicorn's connection, closed once it has not made a request whole
    within REQUEST_SECONDS, whatever it sent of one meanwhile. Never
    while a whole request is being answered, however long the answer
    takes: a page's stream stays open for as long as the page does."""

    # What closes it once the time is up, none while none is set
    _late: asyncio.TimerHandle | None = None

    def connection_made(  # type: ignore[override]
        self, transport: asyncio.Transport
    ) -> None:
        super().connection_made(transport)
        self._expect()

    def connection_lost(self, exc: Exception | None) -> None:
        self._expect_no_more()
        super().connection_lost(exc)

    def on_response_complete(self) -> None:
        """An answer is whole: the time of the next request starts."""
        super().on_response_complete()
        self._expect()

    def _expect(self) -> None:
        """Start the time the next request is to be whole in."""
        self._expect_no_more()
        if not self.transport.is_closing():
            self._late = self.loop.call_later(REQUEST_SECONDS, self._close_late)

    def _expect_no_more(self) -> None:
        if self._late is not None:
            self._late.cancel()
            self._late = None

    def _answering(self) -> bool:
        """Whether a request that came whole is being answered."""
        cycle = self.cycle
        if cycle is None:
            return False
        return not cycle.more_body and not cycle.response_complete

    def _close_late(self) -> None:
        """The time is up: close it, unless a whole request is being
        answered, whose answer starts the time anew once it is whole."""
        self._late = None
        if not self._answering() and not self.transport.is_closing():
            self.transport.close()
