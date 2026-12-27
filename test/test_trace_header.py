#!/usr/bin/env python3
"""The header of a trace: when, by which models, and at what cost."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import transcribed
from harness import LauncherTest
from trace_harness import TracedTest
from transcribed import events, overview, prompt

from claude_airlock.events import Event, Kind, Stage, Who
from claude_airlock.report import session_trace
from claude_airlock.report.session_trace import trace_budget
from claude_airlock.report.transcripts import numbers, summary
from claude_airlock.report.transcripts.kinds import Block


class HeaderTest(TracedTest):
    def test_the_header_says_when_by_the_lines_in_their_order_and_the_cost(self):
        def dated(stamp: str) -> dict:
            return {"type": "user", "timestamp": stamp}

        early, late = dated("2026-01-02T10:00:00Z"), dated("2026-01-02T11:30:00Z")
        spent = {
            "type": "cost-state",
            "totalCostUSD": 1.25,
            "totalLinesAdded": 3,
            "totalLinesRemoved": 1,
        }
        # Lines a session added last, dated back and ahead, do not make
        # it run for longer: one dated back as Claude Code dates its lines
        # out of order is in order all the same
        added = [
            dated("1970-01-03T00:00:00Z"),
            dated("2026-01-02T09:00:00Z"),
            dated("2026-01-02T11:29:58Z"),
            dated("2200-01-01T00:00:00Z"),
        ]
        rows = overview([early, late, spent, *added])
        first, last = (
            datetime(2026, 1, 2, hour, minute, tzinfo=UTC).astimezone()
            for hour, minute in ((10, 0), (11, 30))
        )
        span = f"{first:%Y-%m-%d %H:%M} to {last:%H:%M} (90 min)"
        assert rows["when"] == f"{span}, times are {first:%Z}"
        assert (rows["cost"], rows["lines"]) == ("$1.25", "+3 -1")
        assert "when" not in overview([spent])

    def test_the_header_names_so_many_values_and_each_at_so_much_length(self):
        # Each entry can give a branch of its own, of any length
        entries = [
            {"type": "user", "gitBranch": f"b{n}" + "x" * 5000} for n in range(9)
        ]
        branch = overview(entries)["branch"]
        assert branch.endswith(", and 4 more")
        assert len(branch) < summary.MOST_LISTED * 210
        assert overview([])["branch"] == "?"

    def test_the_header_says_which_model_ran_when_and_for_how_many_steps(self):
        def said(model: str, step: str, stamp: str | None) -> dict:
            entry: dict = {
                "type": "assistant",
                "message": {"id": step, "model": model, "content": []},
            }
            return {**entry, "timestamp": stamp} if stamp else entry

        def local(stamp: str, shape: str = "%H:%M") -> str:
            return datetime.fromisoformat(stamp).astimezone().strftime(shape)

        first, second, third = (
            "2026-01-02T10:00:00Z",
            "2026-01-02T10:05:00Z",
            "2026-01-02T10:10:00Z",
        )
        later = "2026-01-03T09:00:00Z"
        entries = [
            said("claude-opus-5-5", "m1", first),
            said("claude-opus-5-5", "m1", first),
            said("claude-opus-5-5", "m2", second),
            said("<synthetic>", "e1", second),
            said("claude-sonnet-5-5", "m3", third),
            said("claude-opus-5-5", "m4", later),
        ]
        assert overview(entries)["model"] == (
            f"claude-opus-5-5 {local(first)} to {local(second)} (2 steps), "
            f"then claude-sonnet-5-5 {local(third)} to {local(third)}, "
            f"then claude-opus-5-5 {local(later, '%Y-%m-%d %H:%M')}"
            f" to {local(later, '%Y-%m-%d %H:%M')}"
        )
        # One model is named alone, and one without a time is named all the
        # same
        assert overview(entries[:3])["model"] == "claude-opus-5-5"
        untimed = [
            said("claude-opus-5-5", "m1", None),
            said("claude-haiku-5-5", "m2", None),
        ]
        assert overview(untimed)["model"] == "claude-opus-5-5, then claude-haiku-5-5"
        assert overview([said("<synthetic>", "e1", first)])["model"] == "?"

    def test_each_step_says_its_model_and_its_line_names_one_that_changed(self):
        def said(model: str, step: str, second: int) -> dict:
            entry = transcribed.step(step, second, output_tokens=10, input_tokens=5)
            entry["message"]["model"] = model
            return entry

        steps = [
            event
            for event in events(
                [
                    said("claude-opus-5-5", "m1", 1),
                    said("claude-opus-5-5", "m2", 2),
                    said("claude-sonnet-5-5", "m3", 3),
                ],
                verbose=True,
            )
            if event.kind is Kind.STEP
        ]
        assert [step.fields["model"] for step in steps] == [
            "claude-opus-5-5",
            "claude-opus-5-5",
            "claude-sonnet-5-5",
        ]
        named = [
            step.lines[0].startswith(f"{step.fields['model']}: ") for step in steps
        ]
        assert named == [True, False, True]


class NumbersTest(LauncherTest):
    """What ties the events of the transcripts of a session in a trace,
    as following the session numbers them (see numbers.py)."""

    SESSION = "3fa9c0de-0000-4000-8000-000000000000"

    def subagent(self, agent_id: str, *entries: dict) -> None:
        """The transcript of a subagent of the session, as Claude Code
        names it by the id it gives the subagent."""
        theirs = self.transcripts / self.SESSION / "subagents"
        theirs.mkdir(parents=True, exist_ok=True)
        lines = [
            {**entry, "isSidechain": True, "agentId": agent_id} for entry in entries
        ]
        (theirs / f"agent-{agent_id}.jsonl").write_text(
            "\n".join(map(json.dumps, lines)) + "\n"
        )

    @staticmethod
    def started(tool_id: str, agent_id: str, second: int) -> dict:
        """The result of a call that started a subagent, which names it."""
        noted = {"agentId": agent_id, "status": "async_launched", "isAsync": True}
        return transcribed.result(
            tool_id, f"agentId: {agent_id}", second, toolUseResult=noted
        )

    def test_calls_and_subagents_are_numbered_as_following_numbers_them(self):
        own = self.write_transcript(
            self.SESSION,
            [
                prompt("look around", 0),
                transcribed.call("t1", "Agent", 1, description="first", prompt="x"),
                transcribed.call("t2", "Agent", 1, description="second", prompt="y"),
                self.started("t1", "bbb", 2),
                self.started("t2", "aaa", 2),
                transcribed.call("t3", "Bash", 9, command="make"),
                transcribed.result("t3", "ok", 10),
            ],
        )
        # Read first, as its path sorts first, and the second to do
        # something: the second subagent
        self.subagent(
            "aaa",
            prompt("y", 5),
            transcribed.call("s1", "Bash", 6, command="ls"),
        )
        self.subagent(
            "bbb",
            prompt("x", 3),
            transcribed.call("s1", "Bash", 4, command="pwd"),
            transcribed.result("s1", "/p", 5),
            transcribed.replied({"type": "text", "text": "found it"}, second=7),
        )
        traced = session_trace.traced_session(own, self.host, False, trace_budget())
        told = [
            (event.who.value, event.what, event.link)
            for event in traced.events
            if event.who is not Who.SANDBOX
        ]
        assert told == [
            ("user", "prompt", ""),
            ("claude", "agent", "1"),
            ("claude", "agent", "2"),
            ("agent", "bash", "a1.1"),
            ("agent", "bash", "a2.1"),
            ("agent", "reply", "a1"),
            ("claude", "bash", "3"),
        ]
        # Each call that started a subagent says which
        first, second = (event for event in traced.events if event.what == "agent")
        assert (first.fields["subagent"], first.fields["subagent_id"]) == ("a1", "bbb")
        assert (second.fields["subagent"], second.fields["subagent_id"]) == (
            "a2",
            "aaa",
        )
        shown = self.launch("--trace").stdout
        assert (
            "claude   agent       [1] arg description: first  subagent: a1\n" in shown
        )
        assert "agent    bash        [a2.1] $ ls\n" in shown

    def test_a_result_told_apart_is_tied_to_its_call_and_an_upload_is_no_call(self):
        def issued(when: float, said: str, **more: object) -> Event:
            fields = {"tool": "Bash", "id": said, **more}
            return Event(when, Who.AGENT, "bash", ["$ make"], fields, call=True)

        upload = issued(1.0, "file_1", tool=Block.CONTAINER_UPLOAD)
        ran = issued(2.0, "t1")
        ended = issued(3.0, "t1", stage=Stage.RESULT)
        # Of a call that is nowhere, of before what was copied
        alone = issued(4.0, "t0", stage=Stage.RESULT)
        said = Event(5.0, Who.AGENT, "reply", ["done"], {})
        # Of none that did anything, and two that did something at once:
        # the one listed first first
        theirs = [upload, ran, ended, alone, said]
        idle = numbers.Subagent("x", [])
        late = numbers.Subagent("z", [issued(1.0, "t9")])
        numbers.numbered([], [idle, late, numbers.Subagent("y", theirs)])
        assert [event.link for event in theirs] == ["a2", "a2.1", "a2.1", "a2", "a2"]
        assert late.events[0].link == "a1.1"
        # A call that names a subagent that did nothing names none
        started = Event(
            0.5, Who.CLAUDE, "agent", [], {"id": "t", "subagent_id": "x"}, call=True
        )
        numbers.numbered([started], [idle])
        assert (started.link, started.notes) == ("1", [])
        assert "subagent" not in started.fields
