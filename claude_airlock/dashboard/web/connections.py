"""A connection to the dashboard's server, as uvicorn holds one (its h11
protocol), given only so long to make a request whole, and to read what
it is answered.

uvicorn answers 503 once it holds MOST_CONNECTIONS (see factory.py), and
it counts every connection, one that has asked nothing yet too. Its one
timer closes a connection that sends nothing more for a while after an
answer: one that never asks, or sends half a request, is held for as
long as whoever made it likes, and so many of them shut everyone else
out. So is one that asks and reads none of the answer: uvicorn waits for
room to send the rest with no end, and the request stays one being
answered. Without the token, the page's own files ask for none, and the
name a request is made to never comes into it: a session on Docker
Desktop reaches the port (host.docker.internal), and so does another
user of the machine."""

from __future__ import annotations

import asyncio

from uvicorn.protocols.http.h11_impl import H11Protocol

# The seconds a connection has to make a request whole, from when it is
# made and from the answer to the request before: a browser sends one at
# once, and opens a connection only to ask
REQUEST_SECONDS = 5.0
# The seconds an answer may wait for room on a connection that reads
# none of it, past which the connection is dropped with what was left to
# send. A browser reads what it is sent as it comes, but room comes back
# only once much of what the system holds for the connection was read,
# which over a slow link, a forward of ssh say, takes seconds
UNREAD_SECONDS = 30.0


class Connection(H11Protocol):
    """uvicorn's connection, closed once it has not made a request whole
    within REQUEST_SECONDS, whatever it sent of one meanwhile. Never
    while a whole request is being answered, however long the answer
    takes, so long as it is read: a page's stream stays open for as long
    as the page does. One that leaves the answer unread for
    UNREAD_SECONDS is dropped."""

    # What closes it once the time is up, none while none is set
    _late: asyncio.TimerHandle | None = None
    # What drops it once an answer has waited too long to be read, none
    # while there is room to send
    _unread: asyncio.TimerHandle | None = None

    def connection_made(  # type: ignore[override]
        self, transport: asyncio.Transport
    ) -> None:
        super().connection_made(transport)
        self._expect()

    def connection_lost(self, exc: Exception | None) -> None:
        self._expect_no_more()
        self._read_again()
        super().connection_lost(exc)

    def pause_writing(self) -> None:
        """What is left to send no longer fits: whoever asked is not
        reading it. Dropped unless they read again within
        UNREAD_SECONDS."""
        super().pause_writing()
        if self._unread is None and not self.transport.is_closing():
            self._unread = self.loop.call_later(UNREAD_SECONDS, self._drop_unread)

    def resume_writing(self) -> None:
        """There is room to send again: what was sent is being read."""
        super().resume_writing()
        self._read_again()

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

    def _read_again(self) -> None:
        if self._unread is not None:
            self._unread.cancel()
            self._unread = None

    def _drop_unread(self) -> None:
        """The answer has waited too long to be read: dropped, as closing
        would wait for it to be read first."""
        self._unread = None
        self.transport.abort()
