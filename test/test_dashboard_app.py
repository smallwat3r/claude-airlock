"""The dashboard's HTTP server (web/) as a browser, a script and a
stranger reach it: served by uvicorn on the loopback as its container
serves it, and asked over HTTP."""

from __future__ import annotations

import http.client
import json
import select
import socket
import threading
import time
from collections.abc import Iterator
from email.message import Message
from http.cookies import SimpleCookie

import pytest
import uvicorn
from harness import LauncherTest

from claude_airlock.dashboard import web
from claude_airlock.dashboard.access import (
    CODE_SECONDS,
    IMPORT_MAP_HASH,
    SECURITY_HEADERS,
    Access,
    Codes,
    made_code,
)
from claude_airlock.dashboard.api import wired
from claude_airlock.dashboard.live import MOST_SUBSCRIBERS
from claude_airlock.dashboard.web import connections
from claude_airlock.dashboard.web.routes import pages, stream

GIVEN = "B" * 43
# What every answer says about itself, written out here: read from where
# the guard takes it, a header dropped there would be held to nothing.
# But for the hash of the page's import map, which is the page's
SECURED = {
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'self' '{IMPORT_MAP_HASH}';"
        " style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self';"
        " manifest-src 'self'; base-uri 'none'; form-action 'none';"
        " frame-ancestors 'none'; require-trusted-types-for 'script';"
        " trusted-types 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), usb=(), payment=(),"
        " clipboard-read=()"
    ),
}


class Answer:
    """What the dashboard answered: its status, headers and body."""

    def __init__(self, status: int, headers: Message, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def json(self) -> dict:
        assert self.headers["Content-Type"] == "application/json"
        return json.loads(self.body)


class AppTest(LauncherTest):
    """A check of the dashboard served for the state directory of the
    check's home, the fake docker answering what the feed asks."""

    @pytest.fixture(autouse=True)
    def served(self, sandbox: None) -> Iterator[None]:
        listening = socket.socket()
        listening.bind(("127.0.0.1", 0))
        self.port = listening.getsockname()[1]
        self.wired = wired(self.host)
        # Where a launcher writes the codes of one use down
        self.codes = self.work / "codes"
        self.codes.mkdir()
        made = web.create_app(
            self.wired, Access(GIVEN, self.port), codes=Codes(str(self.codes))
        )
        config = uvicorn.Config(
            made,
            http=web.Connection,
            loop="asyncio",
            ws="none",
            lifespan="on",
            proxy_headers=False,
            server_header=False,
            access_log=False,
            log_level="critical",
            limit_concurrency=web.MOST_CONNECTIONS,
            timeout_graceful_shutdown=1,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listening]}, daemon=True
        )
        thread.start()
        deadline = time.monotonic() + 30
        while not server.started:
            assert thread.is_alive()
            assert time.monotonic() < deadline
            time.sleep(0.02)
        try:
            yield
        finally:
            server.should_exit = True
            thread.join(10)
            listening.close()

    def ask(
        self,
        path: str,
        *,
        method: str = "GET",
        host: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Answer:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.putrequest(method, path, skip_host=True)
            connection.putheader("Host", host or f"127.0.0.1:{self.port}")
            for name, value in (headers or {}).items():
                connection.putheader(name, value)
            connection.endheaders()
            response = connection.getresponse()
            return Answer(response.status, response.headers, response.read())
        finally:
            connection.close()

    def with_token(self, path: str, **asked) -> Answer:
        return self.ask(path, headers={"Authorization": f"Bearer {GIVEN}"}, **asked)

    def open_stream(
        self,
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        connection.request(
            "GET",
            "/api/v1/stream",
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Authorization": f"Bearer {GIVEN}",
            },
        )
        return connection, connection.getresponse()

    def assert_secured(self, answer: Answer, cache: str) -> None:
        for name, value in {**SECURED, "Cache-Control": cache}.items():
            assert answer.headers.get_all(name) == [value], name


class PageTest(AppTest):
    def test_the_page_is_given_to_any_request_of_the_loopback(self):
        page = self.ask("/")
        assert page.status == 200
        assert page.headers["Content-Type"].startswith("text/html")
        assert b'<script type="module"' in page.body
        # Asked about each time, by its tag
        self.assert_secured(page, "no-cache")
        assert page.headers["ETag"]

    def test_its_scripts_are_scripts(self):
        page = self.ask("/").body.decode()
        script = page.split('src="', 1)[1].split('"', 1)[0]
        answer = self.ask(script)
        assert answer.status == 200
        assert answer.headers["Content-Type"].startswith("text/javascript")
        self.assert_secured(answer, "no-cache")

    def test_the_modules_its_import_map_names_are_scripts(self):
        page = self.ask("/").body.decode()
        text = page.split('<script type="importmap">', 1)[1].split("</script>", 1)[0]
        imports = json.loads(text)["imports"]
        assert set(imports) == {
            "preact",
            "preact/hooks",
            "@preact/signals",
            "@preact/signals-core",
        }
        for path in imports.values():
            answer = self.ask(path)
            assert answer.status == 200, path
            assert answer.headers["Content-Type"].startswith("text/javascript"), path

    @pytest.mark.parametrize(
        "path",
        [
            "/nothing.js",
            "/../claude_airlock/dashboard/api.py",
            "/assets/..%2F..%2Fapi.py",
            "/assets/%2e%2e/%2e%2e/web/factory.py",
            "/.%2e/access.py",
        ],
    )
    def test_nothing_else_is_given(self, path: str):
        answer = self.ask(path)
        assert answer.status == 404
        assert answer.json() == {"error": "Not Found"}
        self.assert_secured(answer, "no-cache")
        assert b"import" not in answer.body

    def test_no_server_says_what_it_is(self):
        answer = self.ask("/")
        assert "Server" not in answer.headers


class GuardTest(AppTest):
    @pytest.mark.parametrize(
        "host",
        [
            "evil.example",
            "127.0.0.1.nip.io:{port}",
            "host.docker.internal:{port}",
            "localhost.evil.example:{port}",
        ],
    )
    @pytest.mark.parametrize("path", ["/", "/api/v1/meta", "/?code="])
    def test_a_name_that_is_not_the_loopbacks_is_refused(self, host: str, path: str):
        # As DNS rebinding makes them, with the token too, and with a
        # code that would let in
        if path.endswith("="):
            path += made_code(str(self.codes))
        answer = self.with_token(path, host=host.format(port=self.port))
        assert answer.status == 421
        assert answer.body == b"this dashboard answers on localhost alone\n"
        assert "Set-Cookie" not in answer.headers
        self.assert_secured(answer, "no-cache" if path == "/" else "no-store")

    @pytest.mark.parametrize("host", ["localhost:{port}", "[::1]:{port}"])
    def test_every_name_of_the_loopback_is_answered(self, host: str):
        answer = self.with_token("/api/v1/meta", host=host.format(port=self.port))
        assert answer.status == 200

    @pytest.mark.parametrize(
        "method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD", "TRACE", "get"]
    )
    def test_nothing_but_get_is_answered(self, method: str):
        answer = self.with_token("/api/v1/meta", method=method)
        assert answer.status == 405
        assert answer.headers["Allow"] == "GET"
        self.assert_secured(answer, "no-store")

    def test_every_header_the_guard_sets_is_one_the_checks_hold_it_to(self):
        assert {**SECURED, "Cache-Control": "no-store"} == dict(SECURITY_HEADERS)


class TokenTest(AppTest):
    def test_the_api_is_locked_without_it(self):
        answer = self.ask("/api/v1/overview")
        assert answer.status == 401
        assert answer.json() == {
            "error": "locked: open the address claude-airlock --dashboard prints"
        }
        self.assert_secured(answer, "no-store")

    def test_the_stream_is_locked_without_it(self):
        answer = self.ask("/api/v1/stream")
        assert answer.status == 401
        assert self.wired.hub.count == 0

    def test_the_way_in_takes_a_code_once_for_the_cookie(self):
        code = made_code(str(self.codes))
        entered = self.ask(f"/?code={code}")
        assert entered.status == 303
        assert entered.headers["Location"] == "/"
        (set_cookie,) = entered.headers.get_all("Set-Cookie")
        jar: SimpleCookie = SimpleCookie()
        jar.load(set_cookie)
        morsel = jar[f"airlock_dashboard_{self.port}"]
        assert morsel.value == GIVEN
        assert morsel["httponly"]
        assert morsel["samesite"] == "Strict"
        cookie = f"airlock_dashboard_{self.port}={GIVEN}"
        answer = self.ask("/api/v1/meta", headers={"Cookie": cookie})
        assert answer.status == 200
        assert answer.json()["schema"] == 1
        # Whoever reads the address later, in the browser's history or
        # in the arguments it was started with, gets nothing for it
        again = self.ask(f"/?code={code}")
        assert again.status == 303
        assert again.headers["Location"] == "/#/locked"
        assert "Set-Cookie" not in again.headers

    def test_the_token_in_an_address_opens_nothing(self):
        answer = self.ask(f"/?token={GIVEN}")
        assert "Set-Cookie" not in answer.headers
        locked = self.ask(f"/?code={GIVEN}")
        assert locked.headers["Location"] == "/#/locked"
        assert "Set-Cookie" not in locked.headers

    @pytest.mark.parametrize(
        "given",
        [
            "C" * 43,
            "",
            "token",
            "..%2Ftoken",
            "%2E%2E%2F%2E%2E%2Fcodes%2F" + "C" * 43,
            "%00",
            "C" * 44,
        ],
    )
    def test_a_code_nobody_made_is_sent_to_the_locked_page(self, given: str):
        made_code(str(self.codes))
        (self.work / "token").write_text(f"{time.time() + CODE_SECONDS}\n")
        entered = self.ask(f"/?code={given}")
        assert entered.status == 303
        assert entered.headers["Location"] == "/#/locked"
        assert "Set-Cookie" not in entered.headers
        self.assert_secured(entered, "no-store")

    def test_a_code_past_its_time_lets_nobody_in(self):
        code = made_code(str(self.codes))
        (written,) = self.codes.iterdir()
        written.write_text(f"{time.time() - 1}\n")
        entered = self.ask(f"/?code={code}")
        assert entered.headers["Location"] == "/#/locked"
        assert "Set-Cookie" not in entered.headers

    def test_a_code_too_long_to_be_one_is_not_read(self):
        answer = self.ask(f"/?code={'C' * (pages.MOST_CODE + 1)}")
        assert answer.status == 400
        assert "Set-Cookie" not in answer.headers

    @pytest.mark.parametrize(
        "path", ["/?code=", "/?x=1", "/?", "/index.html?v=2", "/assets/app.css?v=2"]
    )
    def test_no_answer_to_a_request_with_a_query_is_kept(self, path: str):
        # The address with the code would stay in the browser's cache
        # with the answer that drops it
        if path.endswith("code="):
            path += made_code(str(self.codes))
        kept = "no-cache" if path == "/?" else "no-store"
        self.assert_secured(self.ask(path), kept)
        self.assert_secured(self.ask(path.partition("?")[0]), "no-cache")

    def test_the_cookie_of_another_dashboard_does_not_open_this_one(self):
        cookie = f"airlock_dashboard_{self.port + 1}={GIVEN}"
        assert self.ask("/api/v1/meta", headers={"Cookie": cookie}).status == 401


class ApiTest(AppTest):
    def test_what_is_answered_is_never_kept(self):
        answer = self.with_token("/api/v1/overview")
        assert answer.status == 200
        assert answer.json()["totals"]["running"] == 0
        self.assert_secured(answer, "no-store")

    def test_the_index_of_the_search_is_behind_the_token(self):
        assert self.ask("/api/v1/index").status == 401
        said = self.with_token("/api/v1/index").json()
        assert said["projects"] == []
        assert said["conversations"] == []

    @pytest.mark.parametrize(
        ("path", "error"),
        [
            ("/api/v1/nothing", "Not Found"),
            ("/api/v1/runs/nothing", "no such run"),
            ("/api/v1/projects/nothing", "no such project"),
            ("/api/v1/runs?slug=nothing", "no such project"),
            ("/api/v1/network?slug=nothing", "no such project"),
            ("/api/v1/projects/nothing/conversations", "no such project"),
            (
                "/api/v1/projects/nothing/conversations/c/commands?"
                + "is=git&not_is=flagged&q=push&sort=sent&order=desc&offset=1&limit=500",
                "no such project",
            ),
        ],
    )
    def test_what_is_not_there_is_said_as_json(self, path: str, error: str):
        answer = self.with_token(path)
        assert answer.status == 404
        assert answer.json() == {"error": error}
        self.assert_secured(answer, "no-store")

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/runs?limit=-1",
            "/api/v1/runs?limit=0",
            "/api/v1/runs?limit=many",
            f"/api/v1/runs?limit={10**6}",
            "/api/v1/runs?offset=-1",
            "/api/v1/runs?sort=../start",
            "/api/v1/runs?order=up",
            "/api/v1/runs?sort=nothing",
            # A sort of another list
            "/api/v1/runs?sort=host",
            "/api/v1/runs?nothing=1",
            "/api/v1/runs?slug=a%20b",
            "/api/v1/runs?" + "status=a&" * 51,
            "/api/v1/runs?" + "q=a&" * 21,
            "/api/v1/runs/a%20b",
            "/api/v1/network?" + "is=failed&" * 51,
            "/api/v1/network?limit=501",
            # The name of the parameter is, not the field's
            "/api/v1/network?is_=failed",
            "/api/v1/projects/p/conversations?order=sideways",
            "/api/v1/projects/p/conversations?sort=start",
            "/api/v1/projects/p/conversations/c/events?order=up",
            "/api/v1/projects/p/conversations/c/events?offset=-1",
            "/api/v1/projects/p/conversations/c/events?limit=0",
            "/api/v1/projects/p/conversations/c/events?call=yes",
            "/api/v1/projects/p/conversations/c/events?sort=last",
            "/api/v1/projects/p/conversations/c/events/-1",
            "/api/v1/projects/p/conversations/c/events?" + "who=a&" * 51,
            "/api/v1/projects/p/conversations/c/events?" + "q=a&" * 21,
            "/api/v1/projects/p/conversations/c/commands?only=git",
            "/api/v1/projects/p/conversations/c/commands?sort=program",
            "/api/v1/projects/p/conversations/c/commands?limit=501",
            "/api/v1/projects/p/conversations/c/commands?order=up",
            "/api/v1/projects/p/conversations/c/commands?" + "q=a&" * 21,
        ],
    )
    def test_a_request_out_of_bounds_is_refused_as_json(self, path: str):
        answer = self.with_token(path)
        assert answer.status == 400
        assert answer.json() == {"error": "the request is not one the API takes"}
        self.assert_secured(answer, "no-store")
        # Nothing is said of a request without the token but that it is
        # locked
        assert self.ask(path).status == 401

    def test_the_lists_say_what_a_query_took_of_how_many(self):
        for path, rows in (
            (
                "/api/v1/runs?status=running&not_net=open&q=x&sort=cost&order=asc",
                "runs",
            ),
            (
                "/api/v1/network?is=failed&port=443&protocol=https&sort=connections",
                "places",
            ),
            # A name the list does not know takes nothing, as one is typed
            ("/api/v1/network?is=fail&not_is=denied&slug=", "places"),
            ("/api/v1/runs?status=runn&order=desc&offset=0&limit=500", "runs"),
        ):
            said = self.with_token(path).json()
            assert (said["total"], said["all"], said["offset"], said[rows]) == (
                0,
                0,
                0,
                [],
            )

    def test_a_failure_says_where_to_look_and_nothing_of_itself(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        def failing() -> dict:
            raise RuntimeError("/home/someone/secret went wrong")

        monkeypatch.setattr(self.wired.dashboard, "meta", failing)
        answer = self.with_token("/api/v1/meta")
        assert answer.status == 500
        assert answer.json() == {
            "error": "the dashboard failed, docker logs claude-airlock-dashboard says why"
        }
        self.assert_secured(answer, "no-store")
        # And it goes on answering
        assert self.with_token("/api/v1/overview").status == 200


class StreamTest(AppTest):
    def wait_for(self, count: int) -> None:
        deadline = time.monotonic() + 30
        while self.wired.hub.count != count:
            assert time.monotonic() < deadline, self.wired.hub.count
            time.sleep(0.02)

    def test_a_page_is_told_the_runs_first(self):
        connection, response = self.open_stream()
        try:
            assert response.status == 200
            assert response.headers["Content-Type"].startswith("text/event-stream")
            assert response.headers["Cache-Control"] == "no-store"
            assert response.readline() == f"retry: {stream.RETRY_MS}\n".encode()
            assert response.readline() == b"\n"
            assert response.readline() == b"event: runs\n"
            data = response.readline()
            assert data.startswith(b"data: ")
            assert json.loads(data[6:])["runs"] == []
            assert self.wired.hub.count == 1
        finally:
            connection.close()
        # Let go of as the page goes
        self.wait_for(0)

    def test_no_stream_past_the_most_and_the_api_still_answers(self):
        opened = [self.open_stream() for _ in range(MOST_SUBSCRIBERS)]
        try:
            assert all(response.status == 200 for _, response in opened)
            self.wait_for(MOST_SUBSCRIBERS)
            refused = self.with_token("/api/v1/stream")
            assert refused.status == 503
            assert refused.json() == {"error": "too many pages are open"}
            # The streams wait on threads of their own
            assert self.with_token("/api/v1/overview").status == 200
        finally:
            for connection, _ in opened:
                connection.close()
        self.wait_for(0)
        connection, response = self.open_stream()
        try:
            assert response.status == 200
        finally:
            connection.close()


class ConnectionTest(AppTest):
    """Connections that make no request whole, on sockets of their own:
    the server holds only so many, and whoever reaches its port makes
    them, with no token."""

    # The seconds the server's end of a connection is waited for
    WAITED = 20.0

    @pytest.fixture(autouse=True)
    def hurried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Not the seconds a connection is given: the checks would wait
        # them out, each of them
        monkeypatch.setattr(connections, "REQUEST_SECONDS", 0.3)

    def request(self, path: str = "/") -> bytes:
        return f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()

    def connected(self, sent: bytes = b"") -> socket.socket:
        made = socket.create_connection(("127.0.0.1", self.port), timeout=self.WAITED)
        self.cleanup.callback(made.close)
        made.sendall(sent)
        return made

    @staticmethod
    def ended(connection: socket.socket) -> bytes:
        """What the server sent on a connection until it closed it: a
        failure when it does not within WAITED."""
        said = b""
        while chunk := connection.recv(65536):
            said += chunk
        return said

    def test_one_that_asks_nothing_is_closed(self):
        assert self.ended(self.connected()) == b""

    @pytest.mark.parametrize(
        "half",
        [
            b"G",
            b"GET / HTTP/1.1\r\n",
            b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Slow: ",
            b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r",
        ],
    )
    def test_one_that_sends_half_a_request_is_closed(self, half: bytes):
        assert self.ended(self.connected(half)) == b""

    def test_one_that_goes_on_sending_is_closed_all_the_same(self):
        # A byte now and then would keep a timer that counts from the
        # last one from ever closing it
        slow = self.connected(b"GET / HTTP/1.1\r\nX-Slow: ")
        slow.settimeout(0.05)
        deadline = time.monotonic() + self.WAITED
        closed = False
        while not closed:
            assert time.monotonic() < deadline
            try:
                slow.sendall(b"a")
                closed = slow.recv(1) == b""
            except TimeoutError:
                continue
            except OSError:
                closed = True

    def test_as_many_as_the_server_holds_shut_nobody_out_for_long(self):
        idle = [self.connected() for _ in range(web.MOST_CONNECTIONS)]
        for each in idle:
            assert self.ended(each) == b""
        assert self.ask("/").status == 200

    def test_an_answer_starts_the_time_of_the_next_request(self):
        # Two requests at once are both answered, half a third is not
        # waited for
        said = self.ended(self.connected(self.request() * 2 + b"GET / HT"))
        assert said.count(b"HTTP/1.1 200 OK\r\n") == 2

    def test_a_request_whose_body_does_not_come_is_answered_and_closed(self):
        asked = self.request().replace(
            b"\r\n\r\n", b"\r\nContent-Length: 9\r\n\r\nhalf"
        )
        said = self.ended(self.connected(asked))
        assert said.count(b"HTTP/1.1 200 OK\r\n") == 1

    def test_a_stream_that_is_answered_is_never_cut(self):
        connection, response = self.open_stream()
        try:
            assert response.status == 200
            assert response.readline() == f"retry: {stream.RETRY_MS}\n".encode()
            # Its time is over once that of a connection made after it is
            for _ in range(2):
                assert self.ended(self.connected()) == b""
            listening, _, _ = select.select([connection.sock], [], [], 0)
            assert not listening or connection.sock.recv(1, socket.MSG_PEEK) != b""
            assert self.wired.hub.count == 1
        finally:
            connection.close()
