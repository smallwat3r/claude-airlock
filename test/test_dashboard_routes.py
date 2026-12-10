"""The routes of the dashboard's API over HTTP, on a state directory with
a session a launcher recorded: what a page is answered, as it asks."""

from __future__ import annotations

import threading
import uuid

import pytest
from dashboard_harness import ServedTest, recorded_session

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
