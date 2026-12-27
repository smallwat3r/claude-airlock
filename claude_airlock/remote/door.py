"""The launcher's end of a session's terminal in the dashboard: a socket
that shows the pane the launcher runs in, and types into it, for whoever
connects.

Each connection is a View: a client of the session's tmux in its control
mode, which this process runs and speaks to alone (see control.py). What
comes over the connection is one of the requests of wire.py, and each is
made into the tmux command for it here: no command of tmux's is ever
taken from the other end, and nothing that is typed reaches tmux itself.
So the most the other end can do is what the user can at the session's
own terminal: prompt Claude, run a command in the sandbox, answer what is
asked, end the session.

The door is the launcher's, and takes connections from before its session
is made, for what the launcher says as it starts one to be read, to the
end of the launcher, for what it says last to be, and its window
closed."""

from __future__ import annotations

import contextlib
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import IO, NamedTuple, cast

from ..notice import warn
from ..programs import TMUX, found
from ..recording.unix_socket import PrivateSocket
from ..settings import Host, Settings, variable
from ..tmux import NO_CONFIG, TMUX_SECONDS, Pane, outside_tmux, own_pane
from . import control, wire
from .control import Answered, Left, Notices, Paused, Resized, Shown, Written

# The terminals a session shows at once: a tablet, a phone, and a page or
# two that went without a word. Each takes two threads and a process.
MOST_VIEWS = 4
# What is read of tmux at a time
READ_BYTES = 64 * 1024
# Seconds a client of tmux is given to end once its input is closed
LEAVE_SECONDS = 2.0
# Seconds between a paste of several lines and the Enter after it. Not
# every program is told where a paste ends: line mode where it reads with
# editline (see PASTE_GAP of chat/terminal/console.py) goes by how close
# together it comes, and would take the Enter for one of its line breaks
ENTER_AFTER = 0.4
# What a page is told when there is no more to show
OVER = "the session's window is closed"
TOO_MANY = f"{MOST_VIEWS} pages show this terminal already, close one"
NOT_ATTACHED = "tmux did not attach to the session: it has to be tmux 3.2 or later"


class Client(NamedTuple):
    """A client of tmux in its control mode: its process, what it is told
    to do on its input, and what tmux tells it."""

    process: subprocess.Popen[bytes]
    asks: IO[bytes]
    tells: IO[bytes]

    def end(self) -> None:
        """End it: by itself once its input is closed, killed when it does
        not."""
        for stream in (self.asks, self.tells):
            with contextlib.suppress(OSError, ValueError):
                stream.close()
        try:
            self.process.wait(LEAVE_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class Tmux:
    """The tmux a pane is in, as the views of it run it."""

    def __init__(self, program: str, pane: Pane) -> None:
        self.pane = pane
        # In UTF-8 whatever the locale says, see _session_at of tmux.py
        self._start = [program, "-u", "-S", pane.socket, "-f", NO_CONFIG]
        self._env = outside_tmux(os.environ)
        # The view that made the window a size of its own, if any
        self._fitting: object | None = None
        self._fits = threading.Lock()

    def attached(self) -> Client:
        """A client in control mode, attached to the session. In a
        process group of its own: Ctrl-C at the session's terminal is for
        what runs there. Raises OSError when it cannot be started."""
        attach = ["attach-session", "-f", control.FLAGS, "-t", f"={self.pane.session}"]
        process = subprocess.Popen(
            [*self._start, "-C", *attach],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self._env,
            start_new_session=True,
        )
        # Both there, as they were asked for
        asks = cast("IO[bytes]", process.stdin)
        return Client(process, asks, cast("IO[bytes]", process.stdout))

    def run(self, *command: str, given: bytes = b"") -> bool:
        """Run one command, whether tmux did it."""
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            done = subprocess.run(
                [*self._start, *command],
                input=given,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self._env,
                start_new_session=True,
                timeout=TMUX_SECONDS,
                check=False,
            )
            return done.returncode == 0
        return False

    def fit(self, view: object, size: wire.Size | None) -> None:
        """Make the window a size for a view, or let it have its own size
        again, that of the terminal attached to it last: not where
        another view has made it its size since."""
        pane = self.pane.id
        with self._fits:
            if size is not None:
                self._fitting = view
                columns, rows = (str(one) for one in size)
                self.run("resize-window", "-t", pane, "-x", columns, "-y", rows)
            elif self._fitting is view:
                self._fitting = None
                self.run("set-option", "-w", "-u", "-t", pane, "window-size")


class View:
    """One page's view of the terminal, for as long as its connection and
    the session's tmux last. A thread follows what the terminal shows, and
    another does what the page asks."""

    def __init__(self, tmux: Tmux, page: socket.socket) -> None:
        self._tmux = tmux
        self._pane = tmux.pane.id
        self._page = page
        # What the first of the answers to a drawing starts with, which
        # nothing a session shows can: it cannot know it
        self._mark = secrets.token_hex(16)
        # How many times the terminal was asked for whole and has not been
        # answered: what is written meanwhile is in the last of them
        self._drawing = 0
        # How the pane is, once the first of two answers said it
        self._shown: Shown | None = None
        # What the page is told once tmux says no more
        self._why_over = NOT_ATTACHED
        # Both threads give tmux commands, one at a time
        self._giving = threading.Lock()

    def serve(self) -> None:
        """Show the terminal until the page or the session is gone."""
        try:
            client = self._tmux.attached()
        except OSError as problem:
            self._last(f"tmux cannot be started: {problem.strerror}")
            return
        asked = threading.Thread(target=self._listen, args=(client.asks,), daemon=True)
        asked.start()
        try:
            # Until the page is gone, or tmux is
            with contextlib.suppress(OSError):
                self._draw(client.asks)
                self._follow(client)
            self._last(self._why_over)
        finally:
            # Ends the thread that listens, which waits on it
            with contextlib.suppress(OSError):
                self._page.shutdown(socket.SHUT_RDWR)
            self._tmux.fit(self, None)
            client.end()
            asked.join(TMUX_SECONDS)

    def _last(self, why: str) -> None:
        with contextlib.suppress(OSError):
            self._page.sendall(wire.over(why))

    def _give(self, tmux: IO[bytes], *commands: bytes) -> None:
        """Give tmux commands, those of one call together."""
        with self._giving:
            tmux.write(b"".join(commands))
            tmux.flush()

    # What the terminal shows

    def _draw(self, tmux: IO[bytes]) -> None:
        """Ask for all the terminal shows."""
        self._drawing += 1
        self._give(tmux, control.showing(self._pane, self._mark))

    def _follow(self, client: Client) -> None:
        """Tell the page what the terminal shows, until tmux says no
        more."""
        notices = Notices()
        while data := os.read(client.tells.fileno(), READ_BYTES):
            written = bytearray()
            for notice in notices.feed(data):
                match notice:
                    case Written(self._pane, more) if not self._drawing:
                        written += more
                    case Resized():
                        self._draw(client.asks)
                    case Paused(self._pane):
                        self._give(client.asks, control.going_on(self._pane))
                        self._draw(client.asks)
                    case Answered():
                        drawn = self._drawn(notice)
                        if drawn is not None:
                            self._why_over = OVER
                            # In the drawing already
                            written.clear()
                            self._tell(drawn)
                    case Left():
                        return
            if written:
                self._tell(wire.written(bytes(written)))

    def _drawn(self, answer: Answered) -> Iterator[bytes] | None:
        """The lines that draw the terminal, once an answer is the last of
        the two to the last drawing asked for. None for any other: the
        answers to what was typed say nothing."""
        if self._shown is None:
            self._shown = Shown.asked(answer, self._mark)
            return None
        shown, self._shown = self._shown, None
        self._drawing -= 1
        if self._drawing or not answer.ok:
            return None
        return wire.drawn(shown.size, shown.drawn(answer.lines))

    def _tell(self, lines: Iterator[bytes]) -> None:
        for line in lines:
            self._page.sendall(line)

    # What the page asks

    def _listen(self, tmux: IO[bytes]) -> None:
        """Do what the page asks, until it is gone. Tmux is then let go
        of, which ends what follows it too."""
        gone = contextlib.suppress(OSError, ValueError)
        with gone, self._page.makefile("rb") as lines:
            while line := lines.readline(wire.MOST_ASKED):
                self._do(tmux, wire.asked(line))
        with contextlib.suppress(OSError, ValueError), self._giving:
            tmux.close()

    def _do(self, tmux: IO[bytes], asked: wire.Asked) -> None:
        """Do one thing a page asked, see wire.py."""
        match asked:
            case wire.Typed(text):
                self._give(tmux, *control.typing(self._pane, text))
            case wire.Pressed(key):
                self._give(tmux, control.pressing(self._pane, key))
            case wire.Pasted(text, entered):
                self._paste(tmux, text)
                if entered:
                    if "\n" in text:
                        time.sleep(ENTER_AFTER)
                    self._give(tmux, control.pressing(self._pane, wire.Key.ENTER))
            case wire.Fitted(size):
                self._tmux.fit(self, size)

    def _paste(self, tmux: IO[bytes], text: str) -> None:
        """Paste a text through a buffer of tmux's: it knows whether the
        program in the pane is to be told where a paste starts and ends.
        Loaded through a command of its own, whose input the text is."""
        if not text:
            return
        buffer = f"airlock-{secrets.token_hex(8)}"
        if self._tmux.run("load-buffer", "-b", buffer, "-", given=text.encode()):
            self._give(tmux, control.pasting(self._pane, buffer))


class TerminalDoor:
    """The socket the dashboard connects to for the terminal of a
    launcher, see the module. Raises OSError when it cannot be listened
    on."""

    def __init__(self, host: Host, tmux: Tmux) -> None:
        self._tmux = tmux
        self._free = threading.BoundedSemaphore(MOST_VIEWS)
        self._listener = PrivateSocket(
            host.state.terminals_dir, None, socket.SOCK_STREAM, MOST_VIEWS
        )
        self.path = self._listener.path
        # The connection of each page that is shown it, by its thread
        self._shown: dict[threading.Thread, socket.socket] = {}
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        """Take no more connections, and have the pages told that it is
        over: with the launcher gone they could not tell that from a
        connection that broke."""
        self._listener.close()
        shown = list(self._shown.items())
        for _, page in shown:
            # As if the page had gone, but for the end that it still reads
            with contextlib.suppress(OSError):
                page.shutdown(socket.SHUT_RD)
        until = time.monotonic() + LEAVE_SECONDS
        for view, _ in shown:
            view.join(max(0.0, until - time.monotonic()))

    def _serve(self) -> None:
        while (page := self._listener.accept()) is not None:
            if self._free.acquire(blocking=False):
                view = threading.Thread(target=self._show, args=(page,), daemon=True)
                self._shown[view] = page
                view.start()
                continue
            with page, contextlib.suppress(OSError):
                page.sendall(wire.over(TOO_MANY))

    def _show(self, page: socket.socket) -> None:
        try:
            with page:
                View(self._tmux, page).serve()
        finally:
            self._shown.pop(threading.current_thread(), None)
            self._free.release()


@contextmanager
def terminal_door(
    settings: Settings,
    host: Host,
    env: Mapping[str, str],
    platform: str = sys.platform,
) -> Iterator[None]:
    """For as long as the block lasts, the launcher's terminal to be had
    from the dashboard, with CLAUDE_AIRLOCK_DASHBOARD_TERMINAL and in a
    tmux of the launcher's (see own_pane). Not on macOS, where Docker
    Desktop runs the dashboard in a machine that no socket of the host is
    mounted in. The session runs without where it cannot be, which is
    said."""
    pane = own_pane(host, env) if settings.dashboard_terminal else None
    if pane is None:
        yield
        return
    door = None
    without = "the dashboard does not show this session's terminal"
    program = found(TMUX)
    if platform != "linux":
        warn(f"{without}: {variable('dashboard_terminal')}=1 works on Linux alone")
    elif program is None:
        warn(f"{without}: tmux is not on PATH")
    else:
        try:
            door = TerminalDoor(host, Tmux(program, pane))
        except OSError as problem:
            warn(f"{without}, the launcher cannot listen for it: {problem}")
    try:
        yield
    finally:
        if door is not None:
            door.close()
