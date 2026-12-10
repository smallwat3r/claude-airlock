"""The routes of the dashboard's API over HTTP, on a state directory with
a session a launcher recorded: what a page is answered, as it asks."""

from __future__ import annotations

import threading
import uuid

import pytest
from dashboard_harness import (
    SESSION,
    ServedTest,
    a_call,
    a_prompt,
    recorded_session,
    wait_until,
)

from claude_airlock.dashboard import conversations
from claude_airlock.dashboard.traces import TraceView
from claude_airlock.dashboard.web.routes import conversations as conversation_routes


class RecordedTest(ServedTest):
    """A check of the routes with one session recorded, of one
    conversation."""

    CONVERSATION = str(uuid.UUID(int=7))

    @pytest.fixture(autouse=True)
    def recorded(self, served: None) -> None:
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

        def slow(*given: object) -> TraceView:
            let.wait(30)
            return made_trace(*given)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        monkeypatch.setattr(conversation_routes, "TRACE_WAIT_SECONDS", 0.05)
        for route in ("", "/events", "/commands", "/events/0"):
            answer = self.ask(f"/api/v1{self.of_conversation}{route}")
            assert answer.status == 503, route
            assert answer.json() == {
                "error": "the conversation is being read",
                "reading": True,
            }
            assert answer.headers["Retry-After"] == str(
                conversation_routes.RETRY_SECONDS
            )
        # The other routes answer meanwhile
        assert self.said("/meta")["schema"] == 1
        assert self.said("/runs")["total"] == 1
        let.set()
        monkeypatch.setattr(conversation_routes, "TRACE_WAIT_SECONDS", 30.0)
        assert self.said(self.of_conversation)["trace"]["events"] == 4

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
        answer = self.ask(f"/api/v1{of_event}?made={made!r}")
        assert answer.status == 409
        now = self.said(f"{self.of_conversation}/events")["made"]
        assert answer.json() == {
            "error": "the trace was read again since, its events are other ones",
            "made": now,
        }
        # Without it, whatever is at the place now
        assert self.said(of_event)["event"]["what"] == "step"
        # And what is no time is not taken
        assert self.ask(f"/api/v1{of_event}?made=then").status == 400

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
        # A parameter the list does not have is refused
        answer = self.ask(f"/api/v1{self.of_conversation}/events?not_kind=step")
        assert answer.status == 400
