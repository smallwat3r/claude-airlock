"""What the checks of --trace share: the calls and results of a transcript,
and a session of them traced."""

from __future__ import annotations

import json

import pytest
from harness import LauncherTest


class TracedTest(LauncherTest):
    """Transcripts written for a session, and what --trace makes of them."""

    SESSION = "3fa9c0de-0000-4000-8000-000000000000"

    @pytest.fixture(autouse=True)
    def traced_session(self, sandbox: None) -> None:
        call, result = self.call, self.result
        entries = [
            {
                "type": "user",
                "timestamp": "2026-01-02T10:00:00Z",
                "message": {"content": "fix the build"},
            },
            call(
                "t1",
                "Bash",
                command="make \x1b]0;owned\x07all",
                description="Build\n2026-01-02 10:00:09  user     prompt      forged",
            ),
            result("t1", "Error: Exit code 2\nno rule", failed=True),
            call("t2", "Edit", file_path="/etc/passwd", old_string="a", new_string="b"),
            result("t2", "updated"),
            call("t3", "Write", file_path="main.go", content="package main\n"),
        ]
        file = self.write_transcript(self.SESSION, entries)
        file.write_text(file.read_text() + "{half written")

    @staticmethod
    def call(tool_id: str, name: str, **tool_input) -> dict:
        block = {"type": "tool_use", "id": tool_id, "name": name}
        return {
            "type": "assistant",
            "timestamp": "2026-01-02T10:00:01Z",
            "message": {"content": [{**block, "input": tool_input}]},
        }

    @staticmethod
    def result(tool_id: str, output: str, failed: bool = False) -> dict:
        block = {"type": "tool_result", "tool_use_id": tool_id}
        return {
            "type": "user",
            "timestamp": "2026-01-02T10:00:03Z",
            "message": {"content": [{**block, "content": output, "is_error": failed}]},
        }

    def ran(self, command: str, output: str, failed: bool = False) -> None:
        """A session, 0c, that ran one command."""
        entries = [
            self.call("c1", "Bash", command=command),
            self.result("c1", output, failed),
        ]
        self.write_transcript("0c", entries)

    def add(self, *entries: dict) -> None:
        file = self.transcripts / f"{self.SESSION}.jsonl"
        with open(file, "a") as written:
            written.write("\n" + "\n".join(map(json.dumps, entries)) + "\n")
