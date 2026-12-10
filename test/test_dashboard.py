"""What the dashboard is made of besides its HTTP server: who may reach it
(access.py), the queues of the pages that follow it (live.py) and what
its API says (api.py), read from a state directory as the launcher
leaves it."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import itertools
import json
import os
import re
import stat
import threading
import unittest.mock
import uuid
from collections import Counter
from http.cookies import SimpleCookie
from pathlib import Path

import pytest
from harness import LauncherTest
from packets import answer, dns_response, pcap_file, tcp

from claude_airlock.dashboard import (
    access,
    api,
    commands,
    conversations,
    live,
    queries,
    traces,
)
from claude_airlock.dashboard.access import Access
from claude_airlock.dashboard.catalogue import Catalogue, Project, Run, Status
from claude_airlock.dashboard.containers import Listing
from claude_airlock.dashboard.conversations import Conversations
from claude_airlock.dashboard.reach import Captures, Reach, summed
from claude_airlock.dashboard.traces import (
    MOST_LISTED,
    Destination,
    Tally,
    figures_said,
)
from claude_airlock.events import Event, Kind, Who
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.recording.net.connection import Went
from claude_airlock.recording.net.egress_log import ProxyRequest
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts import copies
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.records.net_events import (
    name_container,
    proxied_containers,
    proxy_event,
)
from claude_airlock.report.transcripts.summary import Figures, Written, session_figures
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.settings import EGRESS_PORT, Host, Settings

GIVEN = "A" * 43
PORT = 29480


class AccessTest:
    @pytest.mark.parametrize(
        ("header", "name"),
        [
            ("127.0.0.1:29480", "127.0.0.1"),
            ("LocalHost", "localhost"),
            ("[::1]:29480", "[::1]"),
            ("[::1]", "[::1]"),
            ("evil.example:29480", "evil.example"),
            ("[::1]x", None),
            ("[::1", None),
            ("localhost:http", None),
            ("", None),
            (None, None),
        ],
    )
    def test_the_name_of_a_host_header(self, header: str | None, name: str | None):
        assert access.host_name(header) == name

    @pytest.mark.parametrize(
        "header", ["localhost:29480", "127.0.0.1:29480", "[::1]:29480", "LOCALHOST"]
    )
    def test_a_name_of_the_loopback_is_answered(self, header: str):
        assert Access(GIVEN, PORT).allowed_host(header)

    @pytest.mark.parametrize(
        "header",
        [
            # A name an attacker has resolve to the loopback (DNS rebinding)
            "127.0.0.1.nip.io:29480",
            "localhost.evil.example",
            "evil.example",
            # Docker Desktop's name of the host, which a session reaches
            "host.docker.internal:29480",
            "0.0.0.0:29480",
            "[::ffff:127.0.0.1]:29480",
            None,
        ],
    )
    def test_any_other_name_is_not(self, header: str | None):
        assert not Access(GIVEN, PORT).allowed_host(header)

    def test_the_token_as_a_bearer_or_in_the_cookie_of_its_port(self):
        given = Access(GIVEN, PORT)
        assert given.authorised(f"Bearer {GIVEN}", None)
        assert given.authorised(f"bearer  {GIVEN} ", None)
        assert given.authorised(None, f"other=1; airlock_dashboard_{PORT}={GIVEN}")

    @pytest.mark.parametrize(
        ("authorization", "cookie"),
        [
            (None, None),
            ("", ""),
            (f"Basic {GIVEN}", None),
            (f"Bearer {GIVEN[:-1]}", None),
            (f"Bearer {GIVEN}x", None),
            ("Bearer", None),
            # The cookie of a dashboard of another port
            (None, f"airlock_dashboard_{PORT + 1}={GIVEN}"),
            (None, f"airlock_dashboard_{PORT}="),
            (None, 'airlock_dashboard_29480="; broken'),
        ],
    )
    def test_without_the_token_none_gets_in(
        self, authorization: str | None, cookie: str | None
    ):
        assert not Access(GIVEN, PORT).authorised(authorization, cookie)

    def test_the_cookie_is_for_this_site_alone_and_no_script(self):
        set_cookie = Access(GIVEN, PORT).cookie()
        jar: SimpleCookie = SimpleCookie()
        jar.load(set_cookie)
        morsel = jar[f"airlock_dashboard_{PORT}"]
        assert morsel.value == GIVEN
        assert morsel["httponly"]
        assert morsel["samesite"] == "Strict"
        assert morsel["path"] == "/"
        assert morsel["max-age"] == str(access.COOKIE_SECONDS)
        assert "Domain" not in set_cookie

    def test_the_way_in(self):
        assert (
            Access(GIVEN, PORT).entry_url("127.0.0.1")
            == f"http://127.0.0.1:{PORT}/?token={GIVEN}"
        )
        assert Access(GIVEN, PORT).entry_url("::1").startswith(f"http://[::1]:{PORT}/")

    def test_every_answer_keeps_what_it_shows_to_this_page(self):
        policy = access.SECURITY_HEADERS["Content-Security-Policy"]
        directives = dict(
            part.strip().split(" ", 1) for part in policy.split(";") if part.strip()
        )
        assert directives["default-src"] == "'none'"
        assert directives["script-src"] == f"'self' '{access.IMPORT_MAP_HASH}'"
        assert directives["frame-ancestors"] == "'none'"
        assert directives["require-trusted-types-for"] == "'script'"
        assert directives["trusted-types"] == "'none'"
        assert "unsafe" not in policy

    def test_the_one_script_of_the_page_runs_by_its_hash(self):
        page = (Path(access.__file__).parent / "static" / "index.html").read_text()
        scripts = re.findall(r"<script([^>]*)>(.*?)</script>", page, re.DOTALL)
        inline = [(attributes, text) for attributes, text in scripts if text]
        assert [attributes for attributes, _ in inline] == [' type="importmap"']
        digest = hashlib.sha256(inline[0][1].encode()).digest()
        assert access.IMPORT_MAP_HASH == f"sha256-{base64.b64encode(digest).decode()}"


class TokenTest:
    def test_made_once_for_the_user_alone(self, tmp_path: Path):
        path = str(tmp_path / "token")
        made = access.made_token(path)
        assert access.TOKEN.fullmatch(made)
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert access.made_token(path) == made
        assert os.listdir(tmp_path) == ["token"]

    def test_launchers_that_make_it_at_once_keep_one(self, tmp_path: Path):
        path = str(tmp_path / "token")
        made: list[str] = []
        ready = threading.Barrier(8)

        def make() -> None:
            ready.wait()
            made.append(access.made_token(path))

        threads = [threading.Thread(target=make) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(made) == 8
        assert len(set(made)) == 1
        assert os.listdir(tmp_path) == ["token"]

    @pytest.mark.parametrize(
        "kept", ["", "short", GIVEN + "x", GIVEN + " " + GIVEN, "A" * 42 + "!"]
    )
    def test_a_file_that_holds_no_token_is_refused(self, tmp_path: Path, kept: str):
        path = tmp_path / "token"
        path.write_text(kept)
        with pytest.raises(ValueError, match="holds no token"):
            access.read_token(str(path))
        with pytest.raises(ValueError, match="holds no token"):
            access.made_token(str(path))

    def test_read_with_its_line_end(self, tmp_path: Path):
        path = tmp_path / "token"
        path.write_text(GIVEN + "\n")
        assert access.read_token(str(path)) == GIVEN


class HubTest:
    def test_no_page_past_the_most(self):
        hub = live.Hub(most=2)
        first, second = hub.subscribe(), hub.subscribe()
        assert first is not None
        assert second is not None
        assert hub.subscribe() is None
        hub.unsubscribe(first)
        assert hub.subscribe() is not None

    def test_every_page_is_told(self):
        hub = live.Hub()
        pages = [hub.subscribe() for _ in range(3)]
        told = live.Message("runs", "{}")
        hub.publish(told)
        for page in pages:
            assert page is not None
            assert page.take(0) == [told]
            assert page.take(0) == []

    def test_a_page_that_does_not_read_is_let_go_of(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(live, "MOST_QUEUED", 2)
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        for _ in range(3):
            hub.publish(live.Message("event", "{}"))
        assert hub.count == 0
        assert len(page.take(0) or []) == 2
        assert page.take(0) is None

    def test_a_page_waiting_is_let_go_when_the_hub_closes(self):
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        taken: list[object] = []
        waiting = threading.Thread(target=lambda: taken.append(page.take(30)))
        waiting.start()
        hub.close_all()
        waiting.join(5)
        assert taken == [None]
        assert hub.count == 0

    def test_a_message_is_one_event_of_the_stream(self):
        framed = live.Message("runs", '{"a":"b\\nc"}').framed()
        assert framed == b'event: runs\ndata: {"a":"b\\nc"}\n\n'


class JsonTest:
    def test_written_compact_and_with_null_for_what_json_cannot_write(self):
        given = {"a": [1.5, float("nan")], "b": (float("inf"), "x")}
        assert json.loads(api.as_json(given)) == {"a": [1.5, None], "b": [None, "x"]}
        assert api.as_json({"a": [1, 2]}) == b'{"a":[1,2]}'

    def test_names_as_a_query_gives_them(self):
        assert api.names(["a,b", "c", ",", ""]) == {"a", "b", "c"}

    def test_a_choice_of_events(self):
        choice = api.choice_of(
            ["user"], ["bash,read"], "1", "1", ["MAKE" * 100, " ", "Test"]
        )
        assert choice.who == {"user"}
        assert choice.what == {"bash", "read"}
        assert choice.call is True
        assert choice.wrong is True
        assert choice.texts == (("make" * 100)[: queries.MOST_SEARCHED], "test")
        assert (
            len(api.choice_of([], [], "", "", ["a"] * 50).texts) == queries.MOST_TEXTS
        )
        assert api.choice_of([], [], "0", "", []).call is False
        assert api.choice_of([], [], "x", "0", []).call is None
        assert api.choice_of([], [], "", "0", []).wrong is False
        assert api.choice_of([], [], "", "", []).wrong is None


def connection(name: str, port: int, **fields: object) -> Event:
    """A connection as the record of the network gives it."""
    values = {
        "protocol": "tcp/https",
        "name": name,
        "address": "10.0.0.7",
        "port": port,
    }
    return Event(1.0, Who.SANDBOX, Kind.NET, [name], values | fields)


class TallyTest:
    def test_connections_not_made_are_counted_by_destination(self):
        tally = Tally()
        for event in (
            connection("db", 5432, outcome=Went.REFUSED),
            connection("db", 5432, outcome=Went.REFUSED),
            connection("db", 5432, outcome=Went.NO_ANSWER),
            connection("db", 5432, outcome=Went.CLOSED, bytes_out=10, bytes_in=20),
            connection("pypi.org", 443, outcome=Went.CLOSED, bytes_out=900),
        ):
            tally.add(event)
        network = tally.said()["network"]
        assert (network["refused"], network["unanswered"]) == (2, 1)
        # Those that failed first, whatever the others carried
        db, pypi = network["listed"]
        assert (db["name"], db["count"], db["refused"], db["unanswered"]) == (
            "db",
            4,
            2,
            1,
        )
        assert (pypi["refused"], pypi["unanswered"]) == (0, 0)

    def test_requests_to_the_egress_proxy_are_counted_where_they_asked_to_go(self):
        # As --trace counts them: the connections of a proxied container
        # to the proxy are what its requests went over, not counted again,
        # and the proxy's log has no address of where they went
        def asked(url: str, denied: bool = False) -> Event:
            request = ProxyRequest(
                10.0, 0.5, "172.20.0.5", denied, "CONNECT", url, 4000, 300
            )
            event = proxy_event(request)
            name_container([event], "claude-proj", True)
            return event

        def to_the_proxy(container: str) -> Event:
            return connection(
                "egress-proxy",
                EGRESS_PORT,
                transport="tcp",
                container=container,
                outcome=Went.CLOSED,
                bytes_out=700,
                bytes_in=9000,
            )

        events = [
            asked("Vite.dev:443"),
            asked("vite.dev:443"),
            asked("http://denied.test/x", denied=True),
            to_the_proxy("claude-proj"),
            to_the_proxy("claude-other"),
        ]
        tally = Tally(proxied_containers(events))
        for event in events:
            tally.add(event)
        network = tally.said()["network"]
        listed = {(one["name"], one["port"]): one for one in network["listed"]}
        assert set(listed) == {
            ("vite.dev", 443),
            ("denied.test", 80),
            ("egress-proxy", EGRESS_PORT),
        }
        vite = listed["vite.dev", 443]
        assert (vite["protocol"], vite["address"], vite["count"]) == (
            "proxy/https",
            "",
            2,
        )
        assert (vite["bytes_out"], vite["bytes_in"]) == (600, 8000)
        assert (network["connections"], network["denied"]) == (4, 1)
        # Of a container that asked the proxy for nothing, as it is
        assert listed["egress-proxy", EGRESS_PORT]["bytes_in"] == 9000

    def test_a_connection_refused_by_the_session_is_not_its_failure(self):
        tally = Tally()
        tally.add(connection("peer", 8080, outcome=Went.REFUSED, inbound=True))
        (listed,) = tally.said()["network"]["listed"]
        assert (listed["refused"], listed["inbound"]) == (0, 1)


class CountedTest:
    """A list of what a trace comes to gives MOST_LISTED of it, the
    largest first, and says how many there are and what they come to."""

    def test_the_programs_past_the_most_listed(self):
        tally = Tally()
        for at in range(MOST_LISTED + 3):
            ran = Event(1.0, Who.SANDBOX, Kind.EXEC, [f"p{at}"], {"exe": f"/bin/p{at}"})
            tally.add(ran)
            tally.add(ran)
        said = tally.said()
        assert len(said["programs"]) == MOST_LISTED
        assert said["counted"] == {
            "programs": {"all": MOST_LISTED + 3, "count": 2 * (MOST_LISTED + 3)},
            "secrets": {"all": 0, "count": 0},
            "listening": {"all": 0, "count": 0},
        }

    def test_the_files_written_past_the_most_listed(self):
        paths = [f"/elsewhere/f{at}" for at in range(MOST_LISTED + 2)]
        figures = dataclasses.replace(
            session_figures([], "/project"),
            written=Written(Counter(paths), set(paths[1:])),
            pages=Counter({"a.test": 3, "b.test": 1}),
        )
        said = figures_said(figures)
        assert len(said["written"]) == len(said["written_outside"]) == MOST_LISTED
        assert said["counted"] == {
            "written": {"all": MOST_LISTED + 2, "count": MOST_LISTED + 2},
            "written_outside": {"all": MOST_LISTED + 1, "count": MOST_LISTED + 1},
            "pages": {"all": 2, "count": 4},
        }


class FeedTest(LauncherTest):
    def test_the_runs_are_told_once_they_say_something_else(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A look at the runs every step, each listed later than the last
        monkeypatch.setattr(live, "RUNS_EVERY", 0.0)
        times = itertools.count(1.0)
        listed = Catalogue(self.host, lambda: Listing(next(times), {}, {}))
        runs: list[str] = []
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        feed = live.LiveFeed(
            listed, hub, lambda snapshot, _: {"at": snapshot.at, "runs": list(runs)}
        )
        told = []
        for now in ([], [], ["claude-proj"], ["claude-proj"]):
            runs[:] = now
            feed.step()
            told += page.take(0) or []
        assert [json.loads(one.data) for one in told] == [
            {"at": 1.0, "runs": []},
            {"at": 3.0, "runs": ["claude-proj"]},
        ]

    def test_a_project_is_followed_with_the_proxys_log_where_it_is_mounted(
        self, sandbox: None
    ):
        # Where the dashboard's container has it, see sidecar.py: what
        # else a sidecar holds is not read, docker can list containers
        # alone
        mounted = "/var/log/squid/access.log"
        project = Project.at(self.host.project_dir)
        for given, read in ((None, False), (mounted, True)):
            host = dataclasses.replace(self.host, egress_log=given)
            network = api.wired(host).feed._follower(project).network
            assert network._proxy.mounted is read
            assert network._into_sidecars is False


class RunTranscriptsTest(LauncherTest):
    """The transcripts of a run not noted over, running or cut short:
    those its launcher copied while it ran."""

    def copied_at(self, number: int, at: float) -> Path:
        """A transcript and the launcher's copy of it, both written at."""
        path = self.write_transcript(str(uuid.UUID(int=number)), [{"type": "x"}])
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        for written in (path, copy):
            os.utime(written, (at, at))
        return path

    def test_those_copied_while_it_ran(self, sandbox: None):
        _, during, after = (
            self.copied_at(n, at) for n, at in enumerate((1e3, 2e3, 3e3))
        )
        listed = []
        lister = copies.put_aside_by_copy

        def listing(directory: Path) -> dict[str, list[tuple[int, Path]]]:
            listed.append(directory)
            return lister(directory)

        project = Project.at(str(self.project))
        cut_short = Run(project, "claude-proj", 1.5e3, 2.5e3, Status.CUT_SHORT)
        running = Run(project, "claude-proj", 2.5e3, None, Status.RUNNING)
        made = Conversations(self.host)
        with unittest.mock.patch.object(copies, "put_aside_by_copy", listing):
            assert made.of_run(cut_short) == [during]
            assert made.of_run(running) == [after]
        # Their copies listed once for both, not once for each transcript
        assert len(listed) == 1


class CatalogueTest(LauncherTest):
    def test_a_run_its_launcher_noted_over_ended_whatever_the_note_names(
        self, sandbox: None
    ):
        start = started.Start.of(
            Settings(), Runtime("runc"), "claude-airlock:0", [], ssh_agent=False
        )
        record = started.start_record(self.host)
        # Noted over by a launcher of before an end named the transcripts
        started.note_start(self.host, "claude-old", start)
        record.add(str(self.host.project_dir), "claude-old", did=started.ENDED)
        # Over by the next session of its name alone: its launcher was
        # killed
        started.note_start(self.host, "claude-proj", start)
        started.note_start(self.host, "claude-proj", start)
        started.note_end(self.host, "claude-proj", ["a/x.jsonl"], 1)
        listed = Catalogue(self.host, lambda: Listing(1.0, {}, {}))
        runs = sorted(listed.snapshot().runs, key=lambda run: run.start)
        assert [(run.container, run.status) for run in runs] == [
            ("claude-old", Status.ENDED),
            ("claude-proj", Status.CUT_SHORT),
            ("claude-proj", Status.ENDED),
        ]


class ApiTest(LauncherTest):
    """What the API says of a session the launcher recorded."""

    CONVERSATION = str(uuid.UUID(int=7))

    @pytest.fixture(autouse=True)
    def recorded(self, sandbox: None) -> None:
        self.write_session(self.host, "claude-proj")
        self.dashboard = api.wired(self.host).dashboard
        (self.slug,) = [one["slug"] for one in self.dashboard.projects()["projects"]]

    def write_session(self, host: Host, container: str) -> None:
        """A session as a launcher leaves it: its transcript and the copy
        it keeps, and the notes of its start and its end."""
        entries: list[dict] = [
            {
                "type": "user",
                "uuid": "u1",
                "timestamp": "2026-12-09T10:00:00Z",
                "message": {"role": "user", "content": "fix the build"},
            },
            {
                "type": "assistant",
                "uuid": "a1",
                "timestamp": "2026-12-09T10:00:05Z",
                "message": {
                    "id": "m1",
                    "role": "assistant",
                    "model": "claude-opus-5-5",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "Bash",
                            "input": {"command": "make test"},
                        }
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            },
            {
                "type": "user",
                "uuid": "u2",
                "timestamp": "2026-12-09T10:00:07Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "t1",
                            "content": "error: exit status 2",
                            "is_error": True,
                        }
                    ],
                },
            },
            {"type": "ai-title", "aiTitle": "Fix the build"},
        ]
        # Started before its transcript is copied, as a session is: the
        # trace looks for starts within the times of the copy
        start = started.Start.of(
            Settings(), Runtime("runc"), "claude-airlock:0", [], ssh_agent=False
        )
        started.note_start(host, container, start)
        path = self.write_transcript(self.CONVERSATION, entries)
        copy = copy_path(host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        name = transcript_dir_name(str(self.project))
        started.note_end(host, container, [f"{name}/{self.CONVERSATION}.jsonl"], 0)

    def test_the_runs_of_every_project(self):
        (run,) = self.dashboard.runs()["runs"]
        assert run["container"] == "claude-proj"
        assert run["status"] == "ended"
        assert run["project"]["path"] == str(self.project)
        assert run["conversation"]["title"] == "Fix the build"
        assert self.dashboard.run(run["id"])["run"]["id"] == run["id"]

    def test_a_project_and_its_conversations(self, monkeypatch: pytest.MonkeyPatch):
        # The figures are made on a thread of their own, the first answers
        # say they are to come: held back until both were read, a busy
        # machine could make them in between
        let = threading.Event()
        light_figures = conversations.light_figures

        def held(host: Host, path: Path) -> Figures:
            let.wait(30)
            return light_figures(host, path)

        monkeypatch.setattr(conversations, "light_figures", held)
        made = threading.Event()
        self.dashboard.conversations.figures_maker.done = made.set
        said = self.dashboard.project(self.slug)
        assert (said["conversations"], said["pending"]) == (1, 1)
        listed = self.dashboard.project_conversations(self.slug)
        assert listed["conversations"][0]["figures"] is None
        let.set()
        assert made.wait(30)
        said = self.dashboard.project(self.slug)
        assert said["pending"] == 0
        assert said["totals"] == {"prompts": 1, "calls": 1, "failed": 1, "cost": 0}
        listed = self.dashboard.project_conversations(self.slug)
        assert (listed["total"], listed["all"], listed["pending"]) == (1, 1, 0)
        (conversation,) = listed["conversations"]
        assert conversation["id"] == self.CONVERSATION
        assert conversation["figures"]["calls"] == 1
        assert conversation["figures"]["failed"] == 1

    def test_the_conversations_a_query_takes_a_page_at_a_time(self):
        other = str(uuid.UUID(int=9))
        self.write_transcript(other, [{"type": "ai-title", "aiTitle": "Tidy the docs"}])
        every = self.dashboard.project_conversations(self.slug)
        assert (every["total"], every["all"]) == (2, 2)
        found = self.dashboard.project_conversations(
            self.slug, queries.ConversationQuery(texts=("docs",))
        )
        assert [one["id"] for one in found["conversations"]] == [other]
        assert (found["total"], found["all"]) == (1, 2)
        by_title = queries.ConversationQuery(sort="title", descending=False)
        titles = self.dashboard.project_conversations(self.slug, by_title)
        assert [one["title"] for one in titles["conversations"]] == [
            "Fix the build",
            "Tidy the docs",
        ]
        second = self.dashboard.project_conversations(self.slug, by_title, 1, 1)
        assert [one["title"] for one in second["conversations"]] == ["Tidy the docs"]
        assert second["offset"] == 1

    def test_the_events_of_a_conversation_as_a_page_chooses(self):
        everything = api.choice_of([], [], "", "", [])
        said = self.dashboard.events(self.slug, self.CONVERSATION, everything)
        shown = [event["what"] for event in said["events"]]
        # The start is noted as the test runs, after the transcript's times
        assert shown == ["prompt", "step", "bash", "started"]
        wrong = api.choice_of([], [], "", "1", [])
        (failed,) = self.dashboard.events(self.slug, self.CONVERSATION, wrong)["events"]
        assert failed["lines"][0] == "$ make test"
        # And those that went right, the opposite
        right = api.choice_of([], [], "", "0", [])
        others = self.dashboard.events(self.slug, self.CONVERSATION, right)["events"]
        assert [event["what"] for event in others] == ["prompt", "step", "started"]
        whole = self.dashboard.event(self.slug, self.CONVERSATION, failed["i"])
        assert whole["event"]["i"] == failed["i"]
        # Every text is to be found, wherever each is
        both = api.choice_of([], [], "", "", ["test", "make"])
        texts = self.dashboard.events(self.slug, self.CONVERSATION, both)["events"]
        assert [event["what"] for event in texts] == ["bash"]
        none = api.choice_of([], [], "", "", ["make", "nowhere"])
        assert self.dashboard.events(self.slug, self.CONVERSATION, none)["events"] == []
        # Past the last, none
        later = self.dashboard.events(self.slug, self.CONVERSATION, everything, 99)
        assert (later["offset"], later["events"]) == (4, [])

    def test_the_commands_of_a_conversation_as_a_page_chooses(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        def ran(pid: int, *argv: str) -> Event:
            values = {"pid": pid, "ppid": 1, "exe": f"/bin/{argv[0]}", "argv": [*argv]}
            return Event(1.0, Who.SANDBOX, Kind.EXEC, [argv[0]], values)

        made = commands.made_commands(
            [ran(10, "git", "status"), ran(11, "git", "push", "-f"), ran(12, "make")]
        )
        monkeypatch.setattr(traces, "made_commands", lambda _events: made)
        said = self.dashboard.commands(self.slug, self.CONVERSATION)
        assert [one["argv"][0] for one in said["commands"]] == ["git", "git", "make"]
        assert (said["total"], said["all"], said["offset"]) == (3, 3, 0)
        flagged = queries.CommandQuery(frozenset({"flagged"}))
        said = self.dashboard.commands(self.slug, self.CONVERSATION, flagged)
        assert [one["git"]["op"] for one in said["commands"]] == ["push"]
        assert (said["total"], said["all"]) == (1, 3)
        latest = queries.CommandQuery(descending=True)
        said = self.dashboard.commands(self.slug, self.CONVERSATION, latest, 1, 1)
        assert [one["pid"] for one in said["commands"]] == [11]
        later = self.dashboard.commands(self.slug, self.CONVERSATION, offset=9)
        assert (later["offset"], later["commands"]) == (3, [])
        trace = self.dashboard.conversation(self.slug, self.CONVERSATION)["trace"]
        assert trace["commands"] == {"all": 3, "kept": 3, "git": 2, "flagged": 1}

    def test_the_runs_a_query_takes_a_page_at_a_time(self):
        self.write_session(self.host, "claude-other")
        # Not the dashboard of the fixture, whose catalogue is of before
        self.dashboard = api.wired(self.host).dashboard
        every = self.dashboard.runs()
        assert (every["total"], every["all"], every["offset"]) == (2, 2, 0)
        # The latest first
        assert [one["container"] for one in every["runs"]] == [
            "claude-other",
            "claude-proj",
        ]
        earliest = self.dashboard.runs(query=queries.RunQuery(descending=False))
        assert [one["container"] for one in earliest["runs"]] == [
            "claude-proj",
            "claude-other",
        ]
        page = self.dashboard.runs(offset=1, limit=1)
        assert [one["container"] for one in page["runs"]] == ["claude-proj"]
        assert self.dashboard.runs(offset=9)["runs"] == []
        # The words are those of the container, the project and its
        # conversation, the keys those of the run
        other = queries.RunQuery(texts=("other",))
        assert [
            one["container"] for one in self.dashboard.runs(query=other)["runs"]
        ] == ["claude-other"]
        ended = queries.RunQuery(
            statuses=frozenset({"ended"}), nets=frozenset({"open"})
        )
        assert self.dashboard.runs(query=ended)["total"] == 2
        none = queries.RunQuery(not_statuses=frozenset({"ended"}))
        assert self.dashboard.runs(query=none)["total"] == 0
        with pytest.raises(api.NotFound, match="no such project"):
            self.dashboard.runs("nope")

    def test_the_events_the_latest_first(self):
        everything = api.choice_of([], [], "", "", [])
        latest = self.dashboard.events(
            self.slug, self.CONVERSATION, everything, latest_first=True
        )
        assert [event["what"] for event in latest["events"]] == [
            "started",
            "bash",
            "step",
            "prompt",
        ]
        page = self.dashboard.events(
            self.slug, self.CONVERSATION, everything, 1, 2, latest_first=True
        )
        assert [event["what"] for event in page["events"]] == ["bash", "step"]

    def test_where_the_runs_reached_once_their_captures_are_read(self):
        (run,) = self.dashboard.runs()["runs"]
        start, over = run["start"], run["over"]
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        ok, shut = "198.51.100.7", "198.51.100.8"
        (captures / "claude-proj.pcap").write_bytes(
            pcap_file(
                [
                    (start + 0.1, dns_response("good.test", ok), False),
                    (start + 0.2, tcp(ok, 443), True),
                    (start + 0.3, answer(ok, 443), False),
                    (start + 0.4, tcp(shut, 5432), True),
                    (start + 0.5, answer(shut, 5432, flags=0x14), False),
                ]
            )
        )
        # Its capture starts before the run's start is noted
        line = TracedSession(
            "claude-proj",
            str(self.project),
            start - 1,
            capture="claude-proj.pcap",
            end=over + 1,
        )
        self.host.state.traced_sessions.add(line.as_line())
        # A capture is read on a thread of its own, the first answer says
        # it is to come
        made = threading.Event()
        self.dashboard.reaches.maker.done = made.set
        said = self.dashboard.network()
        assert said["sessions"]["pending"] == 1
        assert said["places"] == []
        assert made.wait(30)
        said = self.dashboard.network()
        assert (
            said["sessions"] | {"all": 1, "read": 1, "pending": 0} == said["sessions"]
        )
        places = {(one["host"], one["port"]): one for one in said["places"]}
        assert set(places) == {("good.test", 443), (shut, 5432)}
        assert places[shut, 5432]["refused"] == 1
        assert not places[shut, 5432]["named"]
        assert places["good.test", 443]["sessions"] == 1
        assert places["good.test", 443]["latest_session"] == run["id"]
        assert said["totals"]["refused"] == 1
        failed = self.dashboard.network(
            query=queries.PlaceQuery(is_=frozenset({"failed"}))
        )
        assert [one["host"] for one in failed["places"]] == [shut]
        assert (failed["total"], failed["all"]) == (1, 2)
        # The runs that reached a place, by a word of its host
        good = queries.RunQuery(reached=frozenset({"good"}))
        assert [one["id"] for one in self.dashboard.runs(query=good)["runs"]] == [
            run["id"]
        ]
        elsewhere = queries.RunQuery(reached=frozenset({"elsewhere"}))
        assert self.dashboard.runs(query=elsewhere)["total"] == 0
        another = queries.PlaceQuery(projects=frozenset({"another"}))
        assert self.dashboard.network(query=another)["all"] == 0

    def test_the_index_a_page_searches(self):
        said = self.dashboard.index()
        assert [one["slug"] for one in said["projects"]] == [self.slug]
        (run,) = said["runs"]
        assert run["container"] == "claude-proj"
        assert run["project"] == self.slug
        assert run["title"] == "Fix the build"
        (conversation,) = said["conversations"]
        assert conversation["id"] == self.CONVERSATION
        assert conversation["project"] == self.slug
        assert conversation["title"] == "Fix the build"
        assert said["left_out"] == {"runs": 0, "conversations": 0}

    def test_the_index_holds_the_latest_written(self, monkeypatch: pytest.MonkeyPatch):
        older = str(uuid.UUID(int=9))
        path = self.write_transcript(older, [{"type": "ai-title", "aiTitle": "Old"}])
        os.utime(path, (1_000_000_000, 1_000_000_000))
        monkeypatch.setattr(api, "MOST_INDEXED_CONVERSATIONS", 1)
        said = api.wired(self.host).dashboard.index()
        assert [one["id"] for one in said["conversations"]] == [self.CONVERSATION]
        assert said["left_out"]["conversations"] == 1

    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            (lambda d, slug, conv: d.run("nothing~here~1"), "no such run"),
            (lambda d, slug, conv: d.project("nope"), "no such project"),
            (
                lambda d, slug, conv: d.conversation(slug, "nope"),
                "no such conversation",
            ),
            (
                lambda d, slug, conv: d.conversation(slug, str(uuid.UUID(int=8))),
                "no such conversation",
            ),
            (lambda d, slug, conv: d.event(slug, conv, 99), "no such event"),
            # Neither is looked for as a path
            (lambda d, slug, conv: d.project(".."), "no such project"),
            (lambda d, slug, conv: d.conversation(slug, ".."), "no such conversation"),
        ],
    )
    def test_what_is_not_there_is_not_found(self, asked, said: str):
        with pytest.raises(api.NotFound, match=said):
            asked(self.dashboard, self.slug, self.CONVERSATION)


class OrderedTest:
    def test_those_without_a_value_stay_last_whichever_way(self):
        items = [("a", 2), ("b", None), ("c", 1), ("d", ""), ("e", 2)]
        down = queries.ordered(items, lambda item: item[1], True)
        up = queries.ordered(items, lambda item: item[1], False)
        # As they were given where their values are the same
        assert [name for name, _ in down] == ["a", "e", "c", "b", "d"]
        assert [name for name, _ in up] == ["c", "a", "e", "b", "d"]


class _Facts:
    """What a run query looks at of a run, as RunFacts gives it."""

    def __init__(self, run: Run, hay: str = "", reached: Reach | None = None):
        self.run = run
        self.hay = hay
        self.reached = reached


def a_run(
    path: str = "/home/me/code/api",
    container: str = "claude-api",
    start: float = 100.0,
    over: float | None = 200.0,
    status: Status = Status.ENDED,
    net_filter: bool = False,
) -> Run:
    began = started.Start.of(
        Settings(net_filter=net_filter),
        Runtime("runc"),
        "claude-airlock:0",
        [],
        ssh_agent=False,
    )
    return Run(Project.at(path), container, start, over, status, began)


def reached(*hosts: str, **counts: int) -> Reach:
    places = []
    for host in hosts:
        place = Destination("tcp/https", host, "", 443)
        for name, count in counts.items():
            setattr(place, name, count)
        places.append(place)
    return Reach(tuple(places), recorded=True, kept=True)


class RunQueryTest:
    def test_by_status_network_project_and_words(self):
        api_run = _Facts(a_run(), "api claude-api fix the build")
        web_run = _Facts(
            a_run(
                "/home/me/code/web",
                "claude-web",
                status=Status.RUNNING,
                net_filter=True,
            ),
            "web claude-web",
        )
        both = [api_run, web_run]

        def taken(**asked: object) -> list[str]:
            chosen, _ = queries.RunQuery(**asked).chosen(both)  # type: ignore[arg-type]
            return [facts.run.container for facts in chosen]

        assert taken() == ["claude-api", "claude-web"]
        assert taken(statuses=frozenset({"running"})) == ["claude-web"]
        assert taken(not_statuses=frozenset({"running"})) == ["claude-api"]
        assert taken(nets=frozenset({"filtered"})) == ["claude-web"]
        assert taken(not_nets=frozenset({"filtered"})) == ["claude-api"]
        # A word of the project's name or slug
        assert taken(projects=frozenset({"we"})) == ["claude-web"]
        assert taken(not_projects=frozenset({"we"})) == ["claude-api"]
        assert taken(texts=("fix", "build")) == ["claude-api"]
        assert taken(texts=("fix", "nowhere")) == []
        assert taken(sort="start", descending=False) == ["claude-api", "claude-web"]

    def test_where_a_run_reached_once_it_is_read(self):
        read = _Facts(a_run(), reached=reached("pypi.org"))
        pending = _Facts(a_run(container="claude-other"))
        query = queries.RunQuery(reached=frozenset({"pypi"}))
        chosen, waiting = query.chosen([read, pending])
        assert [facts.run.container for facts in chosen] == ["claude-api"]
        assert waiting == 1
        against = queries.RunQuery(not_reached=frozenset({"pypi"}))
        assert against.takes(read) is False
        assert against.takes(_Facts(a_run(), reached=reached("github.com"))) is True
        # Unless it is asked, what it reached is never looked at
        assert queries.RunQuery().takes(pending) is True


class PlaceQueryTest:
    def test_by_port_protocol_what_it_is_and_words(self):
        run = a_run()
        places = summed(
            [
                (run, reached("pypi.org", count=2)),
                (run, reached("files.example", count=1, refused=1)),
            ]
        )

        def taken(**asked: object) -> list[str]:
            query = queries.PlaceQuery(**asked)  # type: ignore[arg-type]
            return sorted(one.host for one in query.chosen(places))

        assert taken() == ["files.example", "pypi.org"]
        assert taken(is_=frozenset({"failed"})) == ["files.example"]
        assert taken(not_is=frozenset({"failed"})) == ["pypi.org"]
        assert taken(ports=frozenset({"443"})) == ["files.example", "pypi.org"]
        assert taken(not_ports=frozenset({"443"})) == []
        # A word of the protocol
        assert taken(protocols=frozenset({"https"})) == ["files.example", "pypi.org"]
        assert taken(texts=("pypi",)) == ["pypi.org"]
        assert queries.PlaceQuery(projects=frozenset({"api"})).takes_run(run)
        assert not queries.PlaceQuery(not_projects=frozenset({"api"})).takes_run(run)

    def test_the_places_of_many_runs_summed_up(self):
        first, later = a_run(), a_run("/home/me/code/web", "claude-web", 300.0, 400.0)
        early = reached("pypi.org", count=2, bytes_out=10, last=150)
        late = reached("pypi.org", count=1, bytes_out=5, last=350)
        (place,) = summed([(first, early), (later, late)])
        said = place.said()
        assert (said["connections"], said["bytes_out"], said["sessions"]) == (3, 15, 2)
        assert [one["name"] for one in said["projects"]] == ["api", "web"]
        assert said["latest_session"] == later.id


class CapturesTest:
    def test_a_runs_captures_are_those_of_its_container_in_its_time(self):
        path = "/home/me/code/api"

        def line(
            name: str, start: float, end: float | None, file: str = "c"
        ) -> TracedSession:
            return TracedSession(name, path, start, capture=file, end=end)

        before = line("claude-api", 10.0, 90.0, "before")
        own = line("claude-api", 99.0, 200.0, "own")
        other = line("claude-web", 120.0, 150.0, "other")
        after = line("claude-api", 300.0, 400.0, "after")
        unrecorded = TracedSession("claude-api", path, 100.0, ip="172.20.0.5")
        captures = Captures([after, other, own, before, unrecorded])
        # A capture starts before its run is noted to
        assert captures.of(a_run(start=100.0, over=200.0)) == (own,)
        assert captures.of(a_run(start=300.0, over=None)) == (after,)
        assert captures.of(a_run(container="claude-none")) == ()
        assert captures.of(a_run("/home/me/code/elsewhere")) == ()
