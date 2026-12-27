"""What the checks of the dashboard share: a session as a launcher leaves
it (see recorded_session), one that runs, as docker lists it and as its
follower tells of it (see docker_listing and Followed), and the dashboard
served on the loopback for a check to ask its API over HTTP (see
ServedTest)."""

from __future__ import annotations

import http.client
import json
import math
import os
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from email.message import Message
from pathlib import Path

import pytest
import uvicorn
from harness import LauncherTest
from starlette.types import ASGIApp

from claude_airlock import state
from claude_airlock.dashboard import __main__ as dashboard_main
from claude_airlock.dashboard.access import IMPORT_MAP_HASH
from claude_airlock.dashboard.api import wired
from claude_airlock.dashboard.host import sidecar
from claude_airlock.docker import Answer as Docker
from claude_airlock.files import private_dir
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.recording.started import NotedStay
from claude_airlock.recording.transcripts.copies import FIRST_SUFFIX, copy_path
from claude_airlock.report.follow import Round
from claude_airlock.report.records.owners import Sessions
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.sandbox.session import SESSION_LABEL
from claude_airlock.settings import Settings

# Where the dashboard reads the bounds of a reading for figures, see
# figures.py
FIGURES_BYTES_OF = "claude_airlock.dashboard.data.figures.FIGURES_BYTES"
FIGURES_SECONDS_OF = "claude_airlock.dashboard.data.figures.FIGURES_SECONDS"


def wait_until(holds: Callable[[], bool], seconds: float = 30.0) -> None:
    """Wait for what another thread does, by a deadline and not a sleep:
    the check fails past it."""
    deadline = time.monotonic() + seconds
    while not holds():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def noted_start(case: LauncherTest, container: str, **given: object) -> None:
    """The note a launcher leaves as it starts a session, with those
    settings."""
    start = started.Start.of(
        Settings(**given),  # type: ignore[arg-type]
        Runtime("runc"),
        "claude-airlock:0",
        [],
        ssh_agent=False,
    )
    started.note_start(case.host, container, start)


def first_copied(case: LauncherTest, path: Path) -> None:
    """The copy a launcher made of a transcript, first added to now by
    the clock the notes are stamped with: where a check has that tick at
    each note, between the notes around it."""
    when = state.stamp_now()
    copy = copy_path(case.host, path)
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(path.read_bytes())
    Path(f"{copy}{FIRST_SUFFIX}").write_text(repr(when))
    os.utime(copy, (when, when))


def sessions_all_along(own: Iterable[str] | None, *others: str) -> Sessions:
    """The sessions of the time of a trace a check makes by hand: one in
    each of those containers all along, those of own the conversation's,
    none known for its own without them."""
    stays = {name: NotedStay(name, 0.0, math.inf) for name in (*(own or ()), *others)}
    known = None if own is None else frozenset(stays[name] for name in own)
    return Sessions(tuple(stays.values()), known)


def docker_listing(
    *sessions: str, state: str = "running", launcher: str = "4242 then"
) -> Callable[..., Docker]:
    """What stands for docker where a check lists the containers (see
    list_containers of containers.py): it lists those sessions in that
    state, each labelled as its launcher labels it, and no proxy."""

    def asked(*args: str) -> Docker:
        if f"--filter=label={SESSION_LABEL}" not in args:
            return Docker("")
        created = "2026-12-09 10:00:00 +0000 UTC"
        lines = [
            "\t".join((name, state, "Up 2 hours", created, f"{name} {launcher}"))
            for name in sessions
        ]
        return Docker("".join(f"{line}\n" for line in lines))

    return asked


class Followed:
    """What stands for the follower of a project in a check: it gives
    the rounds it was given, one at each look, then nothing."""

    def __init__(self, *rounds: Round) -> None:
        self.rounds = list(rounds)

    def poll(self) -> Round:
        return self.rounds.pop(0) if self.rounds else Round()


def a_prompt(number: int, text: str, at: str = "2026-12-09T10:00:00Z") -> dict:
    """What the user typed, as a transcript has it, dated as said."""
    return {
        "type": "user",
        "uuid": f"p{number}",
        "timestamp": at,
        "message": {"role": "user", "content": text},
    }


def a_call(number: int, command: str = "make", tool: str = "Bash") -> dict:
    """A step of the model that calls a tool, as a transcript has it."""
    return {
        "type": "assistant",
        "uuid": f"a{number}",
        "timestamp": "2026-12-09T10:00:05Z",
        "message": {
            "id": f"m{number}",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [
                {
                    "type": "tool_use",
                    "id": f"t{number}",
                    "name": tool,
                    "input": {"command": command},
                }
            ],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    }


def a_failure(number: int) -> dict:
    """The result of the call of that number, which failed."""
    return {
        "type": "user",
        "uuid": f"u{number}",
        "timestamp": "2026-12-09T10:00:07Z",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": f"t{number}",
                    "content": "error: exit status 2",
                    "is_error": True,
                }
            ],
        },
    }


# A prompt, a call of Bash that failed, and a title
SESSION: tuple[dict, ...] = (
    a_prompt(0, "fix the build"),
    a_call(1, "make test"),
    a_failure(1),
    {"type": "ai-title", "aiTitle": "Fix the build"},
)


def recorded_session(
    case: LauncherTest,
    container: str,
    conversation: str,
    entries: tuple[dict, ...] = SESSION,
    **given: object,
) -> Path:
    """A session as a launcher leaves it: the note of its start, with
    those settings, its transcript and the copy the launcher keeps of it,
    and the note of its end. Started before its transcript is copied, as
    a session is: the trace looks for starts within the times of the
    copy."""
    host = case.host
    noted_start(case, container, **given)
    path = case.write_transcript(conversation, list(entries))
    copy = copy_path(host, path)
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(path.read_bytes())
    name = transcript_dir_name(str(case.project))
    started.note_end(host, container, [f"{name}/{path.name}"], 0)
    return path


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
    check's home, the fake docker answering what the feed asks: the app
    its container runs and what it serves it with (main of __main__.py),
    on a port the system gives, in a thread of the check."""

    @pytest.fixture(autouse=True)
    def served(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        listening = socket.socket()
        listening.bind(("127.0.0.1", 0))
        self.port = listening.getsockname()[1]
        self.wired = wired(self.host)
        kept = Path(private_dir(self.host.state.dashboard_dir))
        (kept / sidecar.TOKEN_FILE).write_text(GIVEN + "\n")
        # Where a launcher writes the codes of one use down
        self.codes = Path(private_dir(str(kept / sidecar.CODES)))
        # As docker run sets them, see _options of sidecar.py
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("XDG_STATE_HOME", self.host.state_home)
        monkeypatch.setenv("XDG_CONFIG_HOME", self.host.config_home)
        # The dashboard of the check's own project, for the check to ask
        monkeypatch.setattr(dashboard_main, "wired", lambda host: self.wired)
        ran: list[tuple[ASGIApp, dict]] = []
        monkeypatch.setattr(uvicorn, "run", lambda app, **told: ran.append((app, told)))
        assert dashboard_main.main(["--port", str(self.port)]) == 0
        ((made, options),) = ran
        # On the socket of the check, quiet, and not waited for as long
        # once it is over
        options = {**options, "log_level": "critical", "timeout_graceful_shutdown": 1}
        del options["host"], options["port"]
        server = uvicorn.Server(uvicorn.Config(made, **options))
        self.server = server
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


class ServedTest(AppTest):
    """A check of the dashboard as AppTest serves it, asked with its token."""

    def said(self, path: str) -> dict:
        """What a request of the API is answered, which it is."""
        answer = self.with_token(f"/api/v1{path}")
        assert answer.status == 200, answer.body
        return answer.json()
