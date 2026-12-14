"""The subagents of a conversation as the dashboard says them (see
dashboard/trace/sections/agents.py): each by its number, with the call that
started it and what that call asked of it, and what it did, and how many
there were as the lists of runs and conversations count them."""

from __future__ import annotations

import json

import transcribed
from harness import LauncherTest
from transcribed import prompt

from claude_airlock.dashboard.data.conversations import figures_brief
from claude_airlock.dashboard.trace.sections.agents import Agents
from claude_airlock.dashboard.trace.views import made_view
from claude_airlock.events import Event, Who
from claude_airlock.report import session_trace
from claude_airlock.report.session_trace import trace_budget
from claude_airlock.report.transcripts.summary import subagents_counted

SESSION = "5e1b7a20-0000-4000-8000-000000000000"


def started(tool_id: str, agent_id: str, second: int) -> dict:
    """The result of a call that started a subagent, which names it."""
    noted = {"agentId": agent_id, "status": "async_launched", "isAsync": True}
    return transcribed.result(
        tool_id, f"agentId: {agent_id}", second, toolUseResult=noted
    )


def of_agent(agent_id: str, *entries: dict) -> list[dict]:
    """Entries of a subagent's transcript, as Claude Code marks them."""
    return [{**entry, "isSidechain": True, "agentId": agent_id} for entry in entries]


class SubagentsTest(LauncherTest):
    def subagent(self, agent_id: str, *entries: dict) -> None:
        theirs = self.transcripts / SESSION / "subagents"
        theirs.mkdir(parents=True, exist_ok=True)
        lines = of_agent(agent_id, *entries)
        (theirs / f"agent-{agent_id}.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines)
        )

    def test_each_is_said_with_the_call_that_started_it_and_all_it_did(self):
        own = self.write_transcript(
            SESSION,
            [
                prompt("look around", 0),
                transcribed.call(
                    "t1",
                    "Agent",
                    1,
                    subagent_type="Explore",
                    description="find the bug",
                    prompt="x",
                ),
                transcribed.call(
                    "t2", "Agent", 1, description="write tests", prompt="y"
                ),
                started("t1", "bbb", 2),
                started("t2", "aaa", 2),
            ],
        )
        self.subagent(
            "bbb",
            prompt("x", 3),
            transcribed.call("s1", "Bash", 4, command="make"),
            transcribed.result("s1", "Exit code 2", 5, failed=True),
            transcribed.call("s2", "Read", 6, file_path="/p/a.py"),
            transcribed.result("s2", "text", 8),
        )
        self.subagent(
            "aaa",
            prompt("y", 9),
            transcribed.call("s1", "Bash", 10, command="ls"),
            transcribed.result("s1", "a.py", 11),
        )
        traced = session_trace.traced_session(own, self.host, False, trace_budget())
        said = made_view(own, traced, 9.0).summary()["agents"]
        assert [
            (one["link"], one["call"], one["kind"], one["description"]) for one in said
        ] == [
            ("a1", "1", "Explore", "find the bug"),
            ("a2", "2", "", "write tests"),
        ]
        first, second = said
        assert (first["calls"], first["failed"]) == (2, 1)
        assert (second["calls"], second["failed"]) == (1, 0)
        # From its first call to the result of its last
        assert first["last"] - first["first"] == 4
        # The event of the call that started each, which the page shows
        place = {event.link: at for at, event in enumerate(traced.events)}
        assert (first["i"], second["i"]) == (place["1"], place["2"])
        # Started to run on its own, its result names it and says nothing
        assert (first["answer"], second["answer"]) == (None, None)
        # How many there were, as the lists count them
        assert traced.figures.subagents == 2
        assert figures_brief(traced.figures)["agents"] == 2

    def test_a_conversation_without_any_says_none(self):
        own = self.write_transcript(
            SESSION,
            [
                prompt("make it", 0),
                transcribed.call("t1", "Bash", 1, command="make"),
                transcribed.result("t1", "ok", 2),
            ],
        )
        traced = session_trace.traced_session(own, self.host, False, trace_budget())
        assert made_view(own, traced, 9.0).summary()["agents"] == []
        assert figures_brief(traced.figures)["agents"] == 0

    def test_one_a_subagent_started_is_tied_to_its_call_by_what_the_result_says(
        self,
    ):
        own = self.write_transcript(
            SESSION,
            [
                prompt("review it", 0),
                transcribed.call("t1", "Agent", 1, description="review", prompt="x"),
                started("t1", "bbb", 2),
            ],
        )
        # In a subagent's transcript, Claude Code notes nothing with the
        # result: it says the id after what the subagent answered
        said = (
            "Async agent launched successfully.\n"
            "agentId: ccc (internal ID - do not mention to user.)"
        )
        self.subagent(
            "bbb",
            prompt("x", 3),
            transcribed.call("s1", "Agent", 4, description="nested", prompt="y"),
            transcribed.result("s1", said, 5),
            # A line that says it in the output of another tool ties nothing
            transcribed.call("s2", "Bash", 6, command="cat notes"),
            transcribed.result("s2", "agentId: bbb", 7),
        )
        self.subagent(
            "ccc",
            prompt("y", 8),
            transcribed.call("s1", "Read", 9, file_path="/p/a.py"),
            transcribed.result("s1", "text", 10),
        )
        traced = session_trace.traced_session(own, self.host, False, trace_budget())
        said_of = made_view(own, traced, 9.0).summary()["agents"]
        assert [(one["link"], one["call"], one["description"]) for one in said_of] == [
            ("a1", "1", "review"),
            ("a2", "a1.1", "nested"),
        ]
        (shell,) = (event for event in traced.events if event.what == "bash")
        assert "subagent" not in shell.fields


def agent_event(when: float, link: str, **fields: object) -> Event:
    """An event of a subagent's, a call where its link says one."""
    call = "." in link
    return Event(when, Who.AGENT, "bash", ["$ ls"], dict(fields), link, call=call)


class AgentsTest:
    def test_they_are_said_in_the_order_of_their_numbers_not_as_text(self):
        agents = Agents()
        for at, link in enumerate(("a10", "a9", "a2.1")):
            agents.add(at, agent_event(float(at), link))
        assert [one["link"] for one in agents.said()] == ["a2", "a9", "a10"]

    def test_one_a_call_names_that_did_nothing_is_not_said(self):
        agents = Agents()
        fields = {"tool": "Agent", "id": "t1", "subagent": "a1", "input": {}}
        agents.add(0, Event(1.0, Who.CLAUDE, "agent", ["x"], fields, "1", call=True))
        assert agents.said() == []

    def test_what_a_call_asked_of_it_is_on_one_line_and_cut(self):
        agents = Agents()
        given = {"subagent_type": "Ex\nplore", "description": "y" * 500}
        fields = {"tool": "Agent", "id": "t1", "subagent": "a1", "input": given}
        agents.add(0, Event(1.0, Who.CLAUDE, "agent", ["x"], fields, "1", call=True))
        agents.add(1, agent_event(2.0, "a1"))
        (said,) = agents.said()
        assert "\n" not in said["kind"]
        assert len(said["description"]) == 200

    def test_what_it_answered_last_is_said_without_the_lines_that_name_it(self):
        agents = Agents()

        def started(place: int, output: str, tool: str = "Agent") -> None:
            fields = {
                "tool": tool,
                "id": f"t{place}",
                "subagent": "a1",
                "input": {},
                "failed": False,
                "output": output,
            }
            event = Event(float(place), Who.CLAUDE, tool, ["x"], fields, "1", call=True)
            agents.add(place, event)

        named = "agentId: abc (for resuming)\n<usage>total_tokens: 5</usage>"
        started(0, f"Found it in a.py\n\n  two\n{named}")
        agents.add(1, agent_event(2.0, "a1"))
        (said,) = agents.said()
        assert said["answer"] == {
            "lines": ["Found it in a.py", "two"],
            "more": 0,
            "last": None,
            "i": 0,
        }
        # A message sent to it is answered by its being sent, a call that
        # starts it again by what it answered then
        started(2, "Message sent", "SendMessage")
        assert agents.said()[0]["answer"]["i"] == 0
        started(3, f"Done\n{named}")
        assert agents.said()[0]["answer"] == {
            "lines": ["Done"],
            "more": 0,
            "last": None,
            "i": 3,
        }
        # Of two lines that name it, the last ends what it answered
        started(4, "agentId: abc\nthen this\nagentId: abc")
        assert agents.said()[0]["answer"]["lines"] == ["agentId: abc", "then this"]

    def test_a_result_told_apart_is_no_call_of_its_own_but_says_it_failed(self):
        agents = Agents()
        agents.add(0, agent_event(1.0, "a1.1", stage="call"))
        agents.add(1, agent_event(2.0, "a1.1", stage="result", failed=True))
        (said,) = agents.said()
        assert (said["events"], said["calls"], said["failed"]) == (2, 1, 1)


class CountedTest:
    def test_each_subagent_is_counted_once_by_its_id(self):
        entries = [
            prompt("x", 0),
            *of_agent("aaa", prompt("y", 1), prompt("z", 2)),
            *of_agent("bbb", prompt("w", 3)),
            # Not of a subagent, or of one without its id
            {**prompt("v", 4), "agentId": "ccc"},
            *of_agent("", prompt("u", 5)),
        ]
        assert subagents_counted(entries) == 2
