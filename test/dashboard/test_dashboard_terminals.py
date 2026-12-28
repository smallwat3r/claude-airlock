"""The terminals of the running sessions as the dashboard serves them
(web/terminals.py and its routes): who is shown one and types into it,
and what the launcher of the session is asked. And the sessions started
from there (web/starting.py), by the same key."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import queue
import socket
import threading
import time

import pytest
from dashboard_harness import (
    GIVEN,
    TERMINAL_KEY,
    AppTest,
    docker_listing,
    noted_start,
)
from harness import LauncherTest

from claude_airlock.dashboard.access import TERMINAL_PAGE_HEADERS, made_code
from claude_airlock.dashboard.api import wired
from claude_airlock.dashboard.data.containers import list_containers
from claude_airlock.dashboard.web import starting, terminals
from claude_airlock.recording.unix_socket import (
    PrivateSocket,
    launcher_socket,
    launcher_sockets,
)
from claude_airlock.remote import wire

SESSION = "claude-proj"
# The process id of its launcher, as docker_listing labels it
LAUNCHER = 4242
SHOWN = f"/api/v1/terminals/{LAUNCHER}"
NAME = "machine.tailnet.ts.net"
PATIENCE = 20.0


class ALauncher:
    """What stands for the launcher of a session: it tells each page the
    terminal it is given to show, and keeps what it is asked."""

    def __init__(self, directory: str, launcher: int = LAUNCHER) -> None:
        self.socket = PrivateSocket(directory, None, socket.SOCK_STREAM, 8)
        # Under the process id of the launcher it stands for
        path = launcher_socket(directory, launcher)
        os.rename(self.socket.path, path)
        self.socket.path = path
        self.pages: queue.Queue[socket.socket] = queue.Queue()
        self.asked: queue.Queue[wire.Asked | None] = queue.Queue()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while (page := self.socket.accept()) is not None:
            page.sendall(b"".join(wire.drawn(wire.Size(80, 24), b"$ ")))
            self.pages.put(page)
            threading.Thread(target=self._read, args=(page,), daemon=True).start()

    def _read(self, page: socket.socket) -> None:
        with page.makefile("rb") as lines:
            for line in lines:
                self.asked.put(wire.asked(line))
        # The page is gone
        self.asked.put(None)

    def close(self) -> None:
        self.socket.close()


class Shown:
    """A terminal as a page reads it: the stream, by its connection."""

    def __init__(self, port: int, headers: dict[str, str], path: str = SHOWN) -> None:
        self.connection = http.client.HTTPConnection(
            "127.0.0.1", port, timeout=PATIENCE
        )
        self.connection.request("GET", path, headers={"Host": NAME, **headers})
        self.answer = self.connection.getresponse()

    def line(self) -> bytes:
        return self.answer.readline()

    def view(self) -> str:
        assert self.answer.status == 200, self.answer.read()
        return json.loads(self.line())["view"]

    def close(self) -> None:
        self.answer.close()
        self.connection.close()


class TerminalsTest(AppTest):
    """The dashboard as the user reaches it from a tablet, the terminals
    of the sessions shown there."""

    TOLD: tuple[str, ...] = (f"--url=https://{NAME}", "--terminal")

    @pytest.fixture(autouse=True)
    def launched(self, served: None) -> None:
        self.launcher = self.launches()

    def launches(self, process: int = LAUNCHER) -> ALauncher:
        launcher = ALauncher(self.host.state.terminals_dir, process)
        self.cleanup.callback(launcher.close)
        return launcher

    def cookies(self) -> dict[str, str]:
        """What a browser that came in at the address sends."""
        ours = f"airlock_dashboard_{self.port}={GIVEN}"
        return {"Cookie": f"{ours}; __Host-airlock_terminal={TERMINAL_KEY}"}

    def shown(self, path: str = SHOWN) -> Shown:
        shown = Shown(self.port, self.cookies(), path)
        self.cleanup.callback(shown.close)
        return shown

    def post(
        self, path: str, body: bytes = b"", headers: dict[str, str] | None = None
    ) -> tuple[int, bytes]:
        """What a page of the address asks, with a header more or another
        in place of one: empty for none."""
        given = {
            "Host": NAME,
            "Origin": f"https://{NAME}",
            "Content-Type": "application/json",
            **self.cookies(),
            **(headers or {}),
        }
        given = {name: value for name, value in given.items() if value}
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request("POST", path, body, given)
            answer = connection.getresponse()
            return answer.status, answer.read()
        finally:
            connection.close()

    def said(self) -> wire.Asked | None:
        return self.launcher.asked.get(timeout=PATIENCE)


ENTER = wire.asking(wire.Pressed(wire.Key.ENTER))


class ShownTest(TerminalsTest):
    def test_a_page_is_told_what_the_launcher_tells_as_it_does(self):
        shown = self.shown()
        assert shown.answer.headers["Content-Type"] == "application/x-ndjson"
        shown.view()
        assert json.loads(shown.line())["size"] == [80, 24]
        page = self.launcher.pages.get(timeout=PATIENCE)
        (written,) = wire.written(b"hi")
        page.sendall(written)
        assert shown.line() == written
        page.sendall(wire.over("it is over"))
        assert json.loads(shown.line()) == {"over": "it is over"}

    def test_what_it_asks_reaches_the_launcher_in_order(self):
        path = f"{SHOWN}/{self.shown().view()}"
        wanted = [
            wire.Typed("é"),
            wire.Pasted("one\ntwo"),
            wire.Fitted(wire.Size(100, 40)),
            wire.Pressed(wire.Key.INTERRUPT),
        ]
        for one in wanted:
            assert self.post(path, wire.asking(one)) == (204, b"")
        assert [self.said() for _ in wanted] == wanted

    def test_the_launcher_is_let_go_of_with_the_page(self):
        shown = self.shown()
        path = f"{SHOWN}/{shown.view()}"
        shown.line()
        shown.close()
        assert self.said() is None
        deadline = time.monotonic() + PATIENCE
        while self.post(path, ENTER)[0] != 410:
            assert time.monotonic() < deadline
            time.sleep(0.05)

    def test_a_quiet_terminal_is_said_to_be_there_still(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(terminals, "STILL_THERE_SECONDS", 0.05)
        shown = self.shown()
        shown.view()
        shown.line()
        assert [shown.line() for _ in range(3)] == [b"\n"] * 3

    def test_the_socket_a_launcher_left_shows_nothing(self):
        # One that was killed
        with socket.socket(socket.AF_UNIX) as dead:
            dead.bind(launcher_socket(self.host.state.terminals_dir, LAUNCHER + 1))
        shown = self.shown(f"/api/v1/terminals/{LAUNCHER + 1}")
        assert shown.answer.status == 404

    def test_no_more_are_shown_at_once_than_the_most(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(terminals, "MOST_SHOWN", 1)
        first = self.shown()
        first.view()
        second = self.shown()
        assert second.answer.status == 404
        assert b"too many" in second.answer.read()
        first.close()
        deadline = time.monotonic() + PATIENCE
        while self.shown().answer.status != 200:
            assert time.monotonic() < deadline
            time.sleep(0.05)

    def test_those_asked_for_at_once_are_counted_too(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(terminals, "MOST_SHOWN", 2)
        directory = self.host.state.terminals_dir

        async def shown() -> int:
            held = terminals.Terminals(directory)
            asking = [held.show(LAUNCHER) for _ in range(5)]
            all_of_them = await asyncio.gather(*asking, return_exceptions=True)
            held.close_all()
            return sum(isinstance(one, terminals.View) for one in all_of_them)

        assert asyncio.run(shown()) == 2


class RefusedTest(TerminalsTest):
    @pytest.mark.parametrize(
        ("headers", "status", "why"),
        [
            ({"Cookie": ""}, 401, b"locked"),
            # The key alone is not the way in
            ({"Cookie": f"__Host-airlock_terminal={TERMINAL_KEY}"}, 401, b"locked"),
            ({"Cookie": "", "Authorization": f"Bearer {GIVEN}"}, 403, b"no key"),
            ({"Host": "127.0.0.1"}, 403, b"alone"),
            ({"Host": "airlock.localhost"}, 403, b"alone"),
            ({"Host": "evil.example"}, 421, b""),
        ],
    )
    def test_no_terminal_is_shown_or_typed_into_without_the_key_at_the_address(
        self, headers: dict[str, str], status: int, why: bytes
    ):
        path = f"{SHOWN}/{self.shown().view()}"
        shown = Shown(self.port, {**self.cookies(), **headers})
        assert shown.answer.status == status
        assert why in shown.answer.read()
        shown.close()
        said = self.post(path, ENTER, headers)
        assert said[0] == status
        assert why in said[1]
        assert self.launcher.asked.empty()

    @pytest.mark.parametrize(
        ("site", "status"),
        [("same-origin", 200), ("same-site", 403), ("cross-site", 403), ("none", 403)],
    )
    def test_no_page_but_its_own_has_a_terminal_shown(self, site: str, status: int):
        shown = Shown(self.port, {**self.cookies(), "Sec-Fetch-Site": site})
        self.cleanup.callback(shown.close)
        assert shown.answer.status == status

    @pytest.mark.parametrize(
        "origin", ["", "null", f"https://{NAME}:8443", f"http://{NAME}", "https://e.io"]
    )
    def test_a_page_of_another_site_types_nothing(self, origin: str):
        path = f"{SHOWN}/{self.shown().view()}"
        assert self.post(path, ENTER, {"Origin": origin})[0] == 403
        assert self.launcher.asked.empty()

    @pytest.mark.parametrize(
        ("body", "headers", "status"),
        [
            # What a form of another site can send unasked
            (ENTER, {"Content-Type": "text/plain"}, 415),
            (ENTER, {"Content-Type": ""}, 415),
            (b"", {}, 400),
            (b'{"type": "run", "command": "id"}', {}, 400),
            (b" " * (wire.MOST_ASKED + 1), {}, 413),
        ],
    )
    def test_what_asks_for_nothing_there_is_is_refused(
        self, body: bytes, headers: dict[str, str], status: int
    ):
        path = f"{SHOWN}/{self.shown().view()}"
        assert self.post(path, body, headers)[0] == status
        assert self.launcher.asked.empty()

    def test_a_page_types_into_the_terminal_it_is_shown_alone(self):
        other = LAUNCHER + 1
        self.launches(other)
        view = self.shown().view()
        for path in (f"{SHOWN}/nothing", f"/api/v1/terminals/{other}/{view}"):
            status, said = self.post(path, ENTER)
            assert status == 410
            assert b"no longer shown" in said
        assert self.launcher.asked.empty()

    def test_a_session_without_a_terminal_has_none_to_show(self):
        shown = self.shown("/api/v1/terminals/77")
        assert shown.answer.status == 404
        assert b"outside tmux" in shown.answer.read()

    @pytest.mark.parametrize("name", ["0", "-1", "claude-proj", "9" * 30, "1.5"])
    def test_what_is_no_process_id_has_none(self, name: str):
        shown = self.shown(f"/api/v1/terminals/{name}")
        assert 400 <= shown.answer.status < 500

    @pytest.mark.parametrize("path", ["/api/v1/runs", "/api/v1/stream", "/", "/x"])
    def test_nothing_else_is_asked_with_more_than_get(self, path: str):
        assert self.post(path, ENTER)[0] == 405

    @pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
    def test_a_terminal_is_asked_with_post_alone(self, method: str):
        answer = self.ask(SHOWN, method=method, host=NAME, headers=self.cookies())
        assert answer.status == 405
        assert answer.headers["Allow"] == "GET, POST"


class AStarter:
    """What stands for --dashboard on the host: it gives whoever asks it
    for a session the one answer, none to be let go of, and keeps what it
    is asked."""

    def __init__(self, directory: str, answer: bytes) -> None:
        self.socket = PrivateSocket(directory, None, socket.SOCK_STREAM, 4)
        self.answer = answer
        self.asked: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while (asker := self.socket.accept()) is not None:
            with asker, asker.makefile("rb") as lines:
                self.asked.put(wire.start_asked(lines.readline()))
                asker.sendall(self.answer)

    def close(self) -> None:
        self.socket.close()


class StartTest(TerminalsTest):
    TOLD = (*TerminalsTest.TOLD, "--start")

    WANTED = wire.start("proj-1a2b3c4d")

    def starts(self, answer: bytes) -> AStarter:
        made = AStarter(self.host.state.starters_dir, answer)
        self.cleanup.callback(made.close)
        return made

    def test_a_session_is_asked_for_and_its_launcher_told(self):
        starter = self.starts(wire.started(LAUNCHER))
        status, said = self.post(starting.SESSIONS, self.WANTED)
        assert (status, json.loads(said)) == (201, {"launcher": LAUNCHER})
        assert starter.asked.get(timeout=PATIENCE) == "proj-1a2b3c4d"
        # By which its terminal is shown
        assert self.shown().view()

    @pytest.mark.parametrize(
        ("answer", "why"),
        [
            (wire.refused("refusing to run in /x"), "refusing to run in /x"),
            (b"", "did not say whether"),
            (b'{"launcher": "4242"}\n', "did not say whether"),
        ],
    )
    def test_why_none_is_started_is_told(self, answer: bytes, why: str):
        self.starts(answer)
        status, said = self.post(starting.SESSIONS, self.WANTED)
        assert status == 409
        assert why in json.loads(said)["error"]

    def test_one_that_does_not_answer_is_not_waited_for_long(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(starting, "ANSWER_SECONDS", 0.2)
        directory = self.host.state.starters_dir
        silent = PrivateSocket(directory, None, socket.SOCK_STREAM, 4)
        self.cleanup.callback(silent.close)
        status, said = self.post(starting.SESSIONS, self.WANTED)
        assert status == 409
        assert "does not answer" in json.loads(said)["error"]

    def test_it_needs_the_command_on_the_host_and_the_pages_are_told(self):
        def told() -> str:
            overview = self.with_token("/api/v1/overview").json()
            return overview["host"]["starts"]

        assert told() == "down"
        status, said = self.post(starting.SESSIONS, self.WANTED)
        assert status == 409
        assert "--dashboard does not run on the host" in json.loads(said)["error"]
        starter = self.starts(wire.started(LAUNCHER))
        assert told() == "up"
        # One that was killed, latest of the two, is passed over
        directory = self.host.state.starters_dir
        left = launcher_socket(directory, 1)
        with socket.socket(socket.AF_UNIX) as dead:
            dead.bind(left)
        os.utime(left, (time.time() + 60, time.time() + 60))
        assert launcher_sockets(directory)[0] == left
        assert self.post(starting.SESSIONS, self.WANTED)[0] == 201
        assert starter.asked.get(timeout=PATIENCE)

    @pytest.mark.parametrize(
        ("body", "headers", "status"),
        [
            (WANTED, {"Cookie": ""}, 401),
            (WANTED, {"Cookie": f"__Host-airlock_terminal={TERMINAL_KEY}"}, 401),
            (WANTED, {"Cookie": "", "Authorization": f"Bearer {GIVEN}"}, 403),
            (WANTED, {"Host": "127.0.0.1"}, 403),
            (WANTED, {"Origin": ""}, 403),
            (WANTED, {"Origin": "https://evil.example"}, 403),
            (WANTED, {"Content-Type": "text/plain"}, 415),
            (b"", {}, 400),
            (b'{"start": ""}', {}, 400),
            (b'{"start": {"path": "/"}}', {}, 400),
            (b" " * (wire.MOST_START + 1), {}, 413),
        ],
    )
    def test_none_is_asked_for_but_by_a_page_of_the_address_with_the_key(
        self, body: bytes, headers: dict[str, str], status: int
    ):
        starter = self.starts(wire.started(LAUNCHER))
        assert self.post(starting.SESSIONS, body, headers)[0] == status
        assert starter.asked.empty()

    @pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
    def test_it_is_asked_with_post_alone(self, method: str):
        path, cookies = starting.SESSIONS, self.cookies()
        answer = self.ask(path, method=method, host=NAME, headers=cookies)
        assert answer.status == 405
        assert answer.headers["Allow"] == "POST"


class NoStartTest(TerminalsTest):
    """The terminals shown, and no session started from there: that is
    turned on by itself."""

    def test_none_is_started_whoever_would(self):
        starter = AStarter(self.host.state.starters_dir, wire.started(LAUNCHER))
        self.cleanup.callback(starter.close)
        status, said = self.post(starting.SESSIONS, StartTest.WANTED)
        assert status == 403
        assert "CLAUDE_AIRLOCK_DASHBOARD_START=1" in json.loads(said)["error"]
        assert starter.asked.empty()
        overview = self.with_token("/api/v1/overview").json()
        assert overview["host"]["starts"] == "off"


class PageTest(TerminalsTest):
    def test_the_page_lets_the_styles_of_the_terminal_in(self):
        answer = self.ask("/terminal", host=NAME)
        assert answer.status == 200
        assert b'id="terminal"' in answer.body
        for name, value in {
            **TERMINAL_PAGE_HEADERS,
            "Cache-Control": "no-cache",
        }.items():
            assert answer.headers.get_all(name) == [value], name

    def test_on_the_loopback_it_is_that_of_the_address(self):
        # The browser takes what is after the # along by itself
        cookie = {"Cookie": f"airlock_dashboard_{self.port}={GIVEN}"}
        for host in ("127.0.0.1", f"airlock.localhost:{self.port}"):
            answer = self.ask("/terminal", host=host, headers=cookie)
            assert answer.status == 303
            assert answer.headers["Location"] == f"https://{NAME}/terminal"
        assert self.ask("/terminal", host=NAME, headers=cookie).status == 200

    def test_the_address_is_told_to_a_browser_with_the_token_alone(self):
        for headers in ({}, {"Cookie": f"airlock_dashboard_{self.port}=wrong"}):
            answer = self.ask("/terminal", host="127.0.0.1", headers=headers)
            assert answer.status == 200
            assert NAME.encode() not in answer.body
            assert NAME not in str(answer.headers)

    def test_the_pages_are_told_the_address(self):
        overview = self.with_token("/api/v1/overview").json()
        assert overview["host"]["terminals_at"] == f"https://{NAME}"

    def test_no_other_page_does(self):
        for path in ("/", "/terminal.html", "/terminal/", "/assets/terminal.css"):
            policy = self.ask(path, host=NAME).headers["Content-Security-Policy"]
            assert "unsafe" not in policy, path

    def test_the_way_in_gives_the_key_at_the_address_alone(self):
        def given(host: str | None) -> list[str]:
            code = made_code(str(self.codes))
            entered = self.ask(f"/?code={code}", host=host)
            assert entered.status == 303
            return entered.headers.get_all("Set-Cookie") or []

        names = [cookie.partition("=")[0] for cookie in given(NAME)]
        assert names == [f"airlock_dashboard_{self.port}", "__Host-airlock_terminal"]
        assert len(given(None)) == 1


class OffTest(AppTest):
    """The terminals not shown, as they are unless the user turned them
    on."""

    TOLD = (f"--url=https://{NAME}",)

    def test_none_is_shown_whatever_key_is_given(self):
        launcher = ALauncher(self.host.state.terminals_dir)
        self.cleanup.callback(launcher.close)
        cookie = f"airlock_dashboard_{self.port}={GIVEN}; __Host-airlock_terminal={TERMINAL_KEY}"
        answer = self.ask(SHOWN, host=NAME, headers={"Cookie": cookie})
        assert answer.status == 403
        assert "CLAUDE_AIRLOCK_DASHBOARD_TERMINAL=1" in answer.json()["error"]
        assert launcher.pages.empty()

    def test_no_page_leads_to_the_address(self):
        cookie = {"Cookie": f"airlock_dashboard_{self.port}={GIVEN}"}
        assert self.ask("/terminal", headers=cookie).status == 200
        overview = self.with_token("/api/v1/overview").json()
        assert overview["host"]["terminals_at"] == ""


class RunTest(LauncherTest):
    def test_a_run_says_whether_its_terminal_is_shown(self):
        noted_start(self, SESSION)

        def said(state: str = "running") -> object:
            lister = docker_listing(SESSION, state=state)
            made = wired(self.host, lambda: list_containers(lister))
            (run,) = made.dashboard.runs()["runs"]
            return run["terminal"]

        assert said() is None
        launcher = ALauncher(self.host.state.terminals_dir)
        # By the process id of its launcher, which its terminal is asked by
        assert said() == LAUNCHER
        # One its launcher ended and is not gone yet
        assert said("exited") is None
        launcher.close()
        assert said() is None
