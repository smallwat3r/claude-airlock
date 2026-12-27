"""The routes of the dashboard's API over HTTP, on a state directory with
a session a launcher recorded: what a page is answered, as it asks."""

from __future__ import annotations

import json
import threading
import time
import uuid

import pytest
from dashboard_harness import (
    SESSION,
    Followed,
    ServedTest,
    a_call,
    a_prompt,
    docker_listing,
    noted_start,
    recorded_session,
)
from harness import wait_until
from transcribed import call, prompt, result

from claude_airlock import __version__
from claude_airlock.dashboard.data import conversations
from claude_airlock.dashboard.data.containers import list_containers
from claude_airlock.dashboard.trace.views import MadeTrace
from claude_airlock.dashboard.web.params import MOST_NAMES
from claude_airlock.dashboard.web.routes import conversations as conversation_routes
from claude_airlock.events import Event, Kind, Who
from claude_airlock.report.follow import Round


class RecordedTest(ServedTest):
    """A check of the routes with one session recorded, of one
    conversation."""

    CONVERSATION = str(uuid.UUID(int=7))

    @pytest.fixture(autouse=True)
    def recorded(self, served: None) -> None:
        self.dashboard = self.wired.dashboard
        recorded_session(self, "claude-proj", self.CONVERSATION)
        (project,) = self.said("/projects")["projects"]
        self.slug = project["slug"]
        self.of_conversation = (
            f"/projects/{self.slug}/conversations/{self.CONVERSATION}"
        )


class TraceRoutesTest(RecordedTest):
    def test_a_trace_in_the_making_is_said_to_be_read_and_holds_no_route_up(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        monkeypatch.setattr(conversation_routes, "TRACE_WAIT_SECONDS", 0.05)
        for route in (
            "",
            "/events",
            "/commands",
            "/turns",
            "/timeline",
            "/changes",
            "/troubles",
            "/processes",
            "/events/0",
        ):
            answer = self.with_token(f"/api/v1{self.of_conversation}{route}")
            assert answer.status == 503, route
            assert answer.json() == {
                "error": "the conversation is being read",
                "reading": True,
            }
            assert answer.headers["Retry-After"] == str(
                conversation_routes.RETRY_SECONDS
            )
        # The other routes answer meanwhile
        assert self.said("/meta")["version"] == __version__
        assert self.said("/runs")["total"] == 1
        let.set()
        monkeypatch.setattr(conversation_routes, "TRACE_WAIT_SECONDS", 30.0)
        assert self.said(self.of_conversation)["trace"]["events"] == 4

    def test_what_is_known_before_the_trace_is_read_waits_for_it_not(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Its figures, made in the background as a list of the project
        # asks for them, before its trace is asked for
        wait_until(
            lambda: self.said(f"{self.of_conversation}/brief")["figures"] is not None
        )
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        monkeypatch.setattr(conversation_routes, "TRACE_WAIT_SECONDS", 0.05)
        try:
            assert self.with_token(f"/api/v1{self.of_conversation}").status == 503
            brief = self.said(f"{self.of_conversation}/brief")
            assert brief["conversation"]["title"] == "Fix the build"
            assert brief["project"]["slug"] == self.slug
            assert brief["live"] is False
            assert (brief["figures"]["prompts"], brief["figures"]["calls"]) == (1, 1)
            assert brief["mix"]["by_tool"] == [{"name": "Bash", "count": 1}]
            assert brief["mix"]["counted"]["by_tool"] == {"all": 1, "count": 1}
        finally:
            let.set()
        missing = self.with_token(
            f"/api/v1/projects/{self.slug}/conversations/nope/brief"
        )
        assert (missing.status, missing.json()) == (
            404,
            {"error": "no such conversation"},
        )

    def test_an_event_of_a_trace_read_again_since_is_refused_with_when(self):
        listed = self.said(f"{self.of_conversation}/events")
        made = listed["made"]
        (bash,) = [one for one in listed["events"] if one["what"] == "bash"]
        of_event = f"{self.of_conversation}/events/{bash['i']}"
        whole = self.said(f"{of_event}?made={made!r}")
        assert (whole["made"], whole["event"]["what"]) == (made, "bash")
        # The session puts in a line dated ahead of all its transcript
        # held: every place after it is of another event
        earlier = a_prompt(9, "first of all", "2026-12-09T09:00:00Z")
        self.write_transcript(self.CONVERSATION, [earlier, *SESSION])
        wait_until(lambda: self.said(f"{self.of_conversation}/events")["made"] != made)
        answer = self.with_token(f"/api/v1{of_event}?made={made!r}")
        assert answer.status == 409
        now = self.said(f"{self.of_conversation}/events")["made"]
        assert answer.json() == {
            "error": "the trace was read again since, its events are other ones",
            "made": now,
        }
        # Without it, whatever is at the place now
        assert self.said(of_event)["event"]["what"] == "step"
        # And what is no time is not taken
        assert self.with_token(f"/api/v1{of_event}?made=then").status == 400

    def test_the_events_a_query_chooses_and_those_it_chooses_against(self):
        self.write_transcript(
            self.CONVERSATION,
            [*SESSION, a_call(2, "cat ~/.ssh/id_ed25519", "exfil,data")],
        )

        def chosen(query: str) -> list[str]:
            said = self.said(f"{self.of_conversation}/events?{query}")
            return [event["what"] for event in said["events"]]

        everything = chosen("")
        assert sorted(everything) == sorted(
            ["prompt", "step", "bash", "step", "exfil,data", "started"]
        )
        # A kind a session named with a comma is chosen by its name
        assert chosen("what=exfil%2Cdata") == ["exfil,data"]
        assert chosen("what=bash&what=prompt") == ["prompt", "bash"]
        assert chosen("not_what=step&not_who=sandbox") == [
            "prompt",
            "bash",
            "exfil,data",
        ]
        assert chosen("not_what=exfil%2Cdata&who=claude") == ["step", "bash", "step"]
        # The latest first, a page at a time, and what a text is in
        assert chosen("order=desc&not_who=sandbox&limit=2") == ["exfil,data", "step"]
        assert chosen("order=desc&not_who=sandbox&offset=4&limit=2") == ["prompt"]
        assert chosen("q=id_ed25519") == ["exfil,data"]
        assert chosen("wrong=1") == ["bash"]
        assert chosen("call=1&not_what=bash") == ["exfil,data"]
        # Those around an event, with the other choices, and what is no
        # place takes nothing
        assert chosen("near=0&who=claude") == ["step", "bash", "step", "exfil,data"]
        assert chosen("near=x") == []
        # A parameter the list does not have is refused
        answer = self.with_token(f"/api/v1{self.of_conversation}/events?not_kind=step")
        assert answer.status == 400


class TurnRangesTest(ServedTest):
    """The events of turns asked for by ranges of them, and the most values
    of what picks events by their places: a session writes as many
    prompts as it likes, a turn of each, and a page that zooms over them
    all asks for every one."""

    CONVERSATION = str(uuid.UUID(int=8))

    @pytest.fixture(autouse=True)
    def prompts(self, served: None) -> None:
        prompts = tuple(
            a_prompt(
                number,
                f"prompt {number}",
                f"2026-12-09T10:{at // 60:02d}:{at % 60:02d}Z",
            )
            for number, at in zip(range(1, 1201), range(1200), strict=True)
        )
        recorded_session(self, "claude-proj", self.CONVERSATION, prompts)
        (project,) = self.said("/projects")["projects"]
        self.of_conversation = (
            f"/projects/{project['slug']}/conversations/{self.CONVERSATION}"
        )

    def prompted(self, query: str) -> list[str]:
        said = self.said(f"{self.of_conversation}/events?{query}&limit=1000")
        return [event["lines"][0] for event in said["events"]]

    def test_a_range_of_turns_is_their_events(self):
        every = [f"prompt {number}" for number in range(1, 1001)]
        assert self.prompted("turn=1-1000") == every
        assert self.prompted("turn=1-999999999") == every
        assert self.prompted("turn=1-4,7&turn=3-5") == [
            f"prompt {number}" for number in (1, 2, 3, 4, 5, 7)
        ]
        # One not of the form, or backwards, takes nothing
        for typed in ("5-3", "3-x", "0-2", "1-2-3", "-4"):
            assert self.prompted(f"turn={typed}") == [], typed

    def test_past_the_most_values_once_split_it_is_refused(self):
        many = ",".join(str(number) for number in range(1, MOST_NAMES + 2))
        apart = "&".join(f"{{name}}={number}" for number in range(MOST_NAMES + 1))
        for name in ("turn", "near", "link"):
            for query in (f"{name}={many}", apart.format(name=name)):
                answer = self.with_token(
                    f"/api/v1{self.of_conversation}/events?{query}"
                )
                assert answer.status == 400, query
                said = answer.json()["error"]
                assert said.startswith(f"{name} takes {MOST_NAMES} values at the most")
        # As many is taken, places side by side one span of the query
        near = ",".join(str(place) for place in range(MOST_NAMES))
        assert len(self.prompted(f"near={near}")) >= MOST_NAMES
        # So of the trees of the commands, each an OR term too
        for name in ("tree", "not_tree"):
            for query in (f"{name}={many}", apart.format(name=name)):
                answer = self.with_token(
                    f"/api/v1{self.of_conversation}/commands?{query}"
                )
                assert answer.status == 400, query
                said = answer.json()["error"]
                assert said.startswith(f"{name} takes {MOST_NAMES} values at the most")
        trees = ",".join(str(place) for place in range(MOST_NAMES))
        assert self.said(f"{self.of_conversation}/commands?tree={trees}")["total"] == 0


class ListRoutesTest(RecordedTest):
    def test_the_lists_answer_with_the_session_recorded(self):
        overview = self.said("/overview")
        (run,) = overview["runs"]
        assert (run["container"], run["status"]) == ("claude-proj", "ended")
        assert [one["slug"] for one in overview["projects"]] == [self.slug]
        assert overview["totals"]["runs_day"] == 1
        # What a query takes, by every key the list has
        asked = (
            f"/runs?slug={self.slug}&status=ended,running&not_status=unknown"
            "&net=open&not_net=filtered&project=proj&not_project=other"
            "&q=fix&q=build&sort=title&order=asc&offset=0&limit=5"
        )
        runs = self.said(asked)
        assert [one["id"] for one in runs["runs"]] == [run["id"]]
        assert (runs["total"], runs["all"], runs["left_out"]) == (1, 1, 0)
        assert self.said("/runs?status=running")["runs"] == []
        assert self.said("/runs?since=0")["total"] == 1
        assert self.said("/runs?not_since=0")["total"] == 0
        assert self.said("/runs?q=nowhere")["total"] == 0
        whole = self.said(f"/runs/{run['id']}")["run"]
        (conversation,) = whole["all_conversations"]
        assert (conversation["id"], conversation["opens"]) == (self.CONVERSATION, True)
        assert whole["left_out"] == 0
        assert [one["slug"] for one in self.said("/projects")["projects"]] == [
            self.slug
        ]
        project = self.said(f"/projects/{self.slug}")
        assert (project["conversations"], project["left_out"]) == (1, 0)
        stats = self.said(f"/projects/{self.slug}/stats")
        assert stats["left_out"] == 0
        assert stats["counted"]["pages"] == {"all": 0, "count": 0}
        listed = self.said(
            f"/projects/{self.slug}/conversations?q=build&sort=title&order=asc&limit=5"
        )
        assert [one["title"] for one in listed["conversations"]] == ["Fix the build"]
        assert (listed["total"], listed["all"], listed["left_out"]) == (1, 1, 0)
        index = self.said("/index")
        assert [one["id"] for one in index["conversations"]] == [self.CONVERSATION]
        assert [one["title"] for one in index["runs"]] == ["Fix the build"]
        network = self.said(
            f"/network?slug={self.slug}&project=proj&port=443&not_port=22"
            "&protocol=https&is=failed&not_is=inbound&q=evil&sort=host&order=asc"
        )
        assert network["sessions"]["all"] == 1
        assert network["places"] == []

    @pytest.mark.parametrize(
        "asked",
        [
            "/runs?sort=nothing",
            "/runs?limit=0",
            "/runs?kind=other",
            "/projects/{slug}/conversations?sort=nothing",
            "/projects/{slug}/conversations?offset=-1",
            "/network?order=sideways",
            "/projects/{slug}/conversations/{conversation}/events?limit=100000",
            "/projects/{slug}/conversations/{conversation}/commands?sort=nothing",
        ],
    )
    def test_a_query_a_list_does_not_take_is_refused(self, asked: str):
        path = asked.format(slug=self.slug, conversation=self.CONVERSATION)
        answer = self.with_token(f"/api/v1{path}")
        assert answer.status == 400
        assert answer.json() == {"error": "the request is not one the API takes"}

    def test_a_conversation_its_commands_and_one_event(self):
        said = self.said(self.of_conversation)
        trace = said["trace"]
        assert (trace["id"], trace["title"]) == (self.CONVERSATION, "Fix the build")
        assert said["project"] == {
            "slug": self.slug,
            "name": self.project.name,
            "path": str(self.project),
        }
        assert (trace["events"], trace["figures"]["calls"]) == (4, 1)
        assert (said["live"], said["behind"], said["newer_in"]) == (False, False, None)
        commands = self.said(
            f"{self.of_conversation}/commands?is=git&not_is=flagged&q=push"
            "&sort=command&order=desc&offset=0&limit=5"
        )
        assert (commands["total"], commands["all"], commands["commands"]) == (0, 0, [])
        assert commands["made"] == trace["made"]
        turns = self.said(f"{self.of_conversation}/turns")
        assert [turn["prompt"] for turn in turns["turns"]] == ["fix the build"]
        assert (turns["made"], turns["more"]) == (trace["made"], 0)
        assert trace["turns"]["all"] == 1
        timeline = self.said(f"{self.of_conversation}/timeline")
        assert timeline["made"] == trace["made"]
        assert [
            (turn["n"], turn["prompt"], turn["running"]) for turn in timeline["turns"]
        ] == [(1, "fix the build", False)]
        assert timeline["counted"]["calls"] == len(timeline["calls"]) == 1
        assert trace["timed"]["counted"]["tools"] == 1
        changes = self.said(f"{self.of_conversation}/changes")
        assert (changes["made"], changes["files"]) == (trace["made"], [])
        assert trace["changes"]["files"] == 0
        troubles = self.said(f"{self.of_conversation}/troubles")
        assert troubles["made"] == trace["made"]
        assert [
            (one["kind"], one["what"], one["head"], one["count"])
            for one in troubles["troubles"]
        ] == [("call", "bash", "$ make test", 1)]
        processes = self.said(f"{self.of_conversation}/processes")
        assert (processes["made"], processes["programs"]) == (trace["made"], [])
        assert (processes["all"], processes["kept"]) == (0, 0)
        trees = self.said(f"{self.of_conversation}/commands?tree=0,x&tree=3")
        assert (trees["total"], trees["commands"]) == (0, [])
        events = self.said(f"{self.of_conversation}/events?turn=1&turn=x")
        assert events["total"] == 4
        first = self.said(f"{self.of_conversation}/events/0")
        assert (first["event"]["i"], first["event"]["what"]) == (0, "prompt")
        assert first["event"]["lines"] == ["fix the build"]
        for missing, why in (
            (f"{self.of_conversation}/events/99", "no such event"),
            (f"/projects/{self.slug}/conversations/nope", "no such conversation"),
            (
                f"/projects/{self.slug}/conversations/nope/events",
                "no such conversation",
            ),
            ("/projects/nope/conversations/nope/commands", "no such project"),
            ("/projects/nope/conversations/nope/turns", "no such project"),
            ("/projects/nope/conversations/nope/timeline", "no such project"),
            ("/projects/nope/conversations/nope/changes", "no such project"),
            ("/projects/nope/conversations/nope/troubles", "no such project"),
            ("/projects/nope/conversations/nope/processes", "no such project"),
            ("/runs/nothing~here~1", "no such run"),
        ):
            answer = self.with_token(f"/api/v1{missing}")
            assert (answer.status, answer.json()) == (404, {"error": why}), missing


class LiveRoutesTest(ServedTest):
    def test_a_page_is_told_what_a_running_session_does(self):
        noted_start(self, "claude-proj")
        ran = Event(
            time.time(),
            Who.SANDBOX,
            Kind.EXEC,
            ["curl https://evil.test"],
            {"container": "claude-proj"},
        )
        followed = Followed(Round(events=[(None, ran)]))
        # Docker and the follower stood in for, before anything is asked
        catalogue, feed = self.wired.dashboard.catalogue, self.wired.feed
        catalogue._lister = lambda: list_containers(docker_listing("claude-proj"))
        feed._make_follower = lambda _project: followed
        connection, response = self.open_stream()
        try:
            assert response.status == 200
            told: dict[str, dict] = {}
            # Until the stream ends or says nothing for its timeout
            while "activity" not in told:
                line = response.readline()
                assert line
                if line.startswith(b"event: "):
                    data = response.readline()
                    assert data.startswith(b"data: ")
                    told.setdefault(line[7:].strip().decode(), json.loads(data[6:]))
        finally:
            connection.close()
        (run,) = told["runs"]["runs"]
        assert (run["container"], run["status"]) == ("claude-proj", "running")
        activity = told["activity"]
        assert (activity["run"], activity["conversation"]) == (run["id"], None)
        assert activity["event"]["lines"] == ["curl https://evil.test"]


class ReviewRoutesTest(ServedTest):
    """The files a conversation changed, each as one diff, from what Claude
    Code writes of its calls to what a page is given."""

    CONVERSATION = str(uuid.UUID(int=9))

    @pytest.fixture(autouse=True)
    def edited(self, served: None) -> None:
        def patch(start: int, *lines: str) -> dict:
            old, new = (
                sum(line[0] in kinds for line in lines) for kinds in (" -", " +")
            )
            spans = {"oldStart": start, "oldLines": old}
            spans |= {"newStart": start, "newLines": new}
            return {"structuredPatch": [{**spans, "lines": list(lines)}]}

        asked: dict = {"file_path": "/p/a.py", "old_string": "b", "new_string": "c"}
        entries = (
            prompt("rename it"),
            call("c1", "Edit", **asked),
            result("c1", "ok", toolUseResult=patch(7, " a", "-b", "+c")),
            call("c2", "Edit", **asked),
            result("c2", "ok", toolUseResult=patch(8, "-c", "+d")),
        )
        recorded_session(self, "claude-proj", self.CONVERSATION, entries)
        (project,) = self.said("/projects")["projects"]
        self.review = (
            f"/projects/{project['slug']}/conversations/{self.CONVERSATION}/review"
        )

    def test_a_file_edited_twice_is_one_diff(self):
        said = self.said(self.review)
        (file,) = said["files"]
        assert (file["path"], file["became"], file["changes"]) == (
            "/p/a.py",
            "modified",
            2,
        )
        assert (said["added"], said["removed"], said["unlisted"]) == (1, 1, 0)
        assert said["turns"] == [{"n": 1, "prompt": "rename it"}]
        whole = self.said(f"{self.review}/0?made={said['made']!r}")["file"]
        ((hunk,),) = [part["hunks"] for part in whole["parts"]]
        assert (hunk["old"], hunk["new"]) == (7, 7)
        assert hunk["lines"] == [" a", "-b", "+d"]

    def test_a_turn_or_a_file_that_is_not_there_is_none(self):
        other = self.said(f"{self.review}?turn=2")
        assert other["files"] == []
        # The turns there are to choose are those of all of it
        assert [turn["n"] for turn in other["turns"]] == [1]
        for asked, status in (("/0?turn=2", 404), ("/1", 404), ("?turn=0", 400)):
            answer = self.with_token(f"/api/v1{self.review}{asked}")
            assert answer.status == status, asked
        assert self.with_token(f"/api/v1{self.review}/0?made=1").status == 409
