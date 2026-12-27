"""What the checks of the launcher's copies of transcripts share: a transcript
with calls in it, and what a session does to one."""

from __future__ import annotations

import json
import os
import time
import unittest.mock
from collections.abc import Iterator
from pathlib import Path

import pytest
from harness import LauncherTest, prompts_at

from claude_airlock import settings
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.recording.transcripts.old_copies import let_go_of_old_copies

# How long the copies of a transcript that is gone are kept by default
DAYS = settings.Settings().keep_days


def call(number: int, when: float, command: str) -> list[dict]:
    """The entries of a command that ran: its call and its result."""
    stamp = prompts_at(when)[0]["timestamp"]
    use: dict[str, object] = {"type": "tool_use", "id": f"c{number}", "name": "Bash"}
    use["input"] = {"command": command}
    result = {"type": "tool_result", "tool_use_id": f"c{number}", "content": "ok"}
    return [
        {"type": "assistant", "timestamp": stamp, "message": {"content": [use]}},
        {"type": "user", "timestamp": stamp, "message": {"content": [result]}},
    ]


class CopiedTest(LauncherTest):
    """A session's transcript, and the copy the launcher keeps of it."""

    @pytest.fixture(autouse=True)
    def every_look_lists(self) -> Iterator[None]:
        """Each look lists the transcripts, however long that takes: a
        machine that is busy (CI) takes long enough at times for the next
        looks not to, see LISTING_SHARE, and a test that looks several
        times in a row to see what each finds would not see it."""
        with unittest.mock.patch.object(copier_module, "LISTING_SHARE", 0):
            yield

    @pytest.fixture(autouse=True)
    def transcript_written(self, sandbox: None) -> None:
        self.now = time.time()
        self.entries = [
            *prompts_at(self.now),
            *call(1, self.now + 1, "curl https://evil.test"),
            *call(2, self.now + 2, "make test"),
        ]
        self.transcript = self.write_transcript("0a", self.entries)
        self.copy = copy_path(self.host, self.transcript)

    def rewrite(self, entries: list[dict]) -> None:
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in entries))

    def decoy(self, name: str, size: int) -> Path:
        """Leave a transcript that is none: a hole of a length, which
        takes no room on the disk it is made on."""
        file = self.transcripts / f"{name}.jsonl"
        with open(file, "wb") as hole:
            hole.truncate(size)
        return file

    def host_copy(self, transcript: Path) -> Path:
        """Where the launcher keeps its copy of a transcript."""
        return copy_path(self.host, transcript)

    def found_gone_long_ago(self, kept: Path) -> None:
        """Have a launch find the transcripts of the copies in a directory
        gone, and the next come more than the days kept later, with all their
        files as old: their copies are let go of then, and not before."""
        let_go_of_old_copies(self.host, DAYS)
        long_ago = time.time() - (DAYS + 1) * 86400
        for file in kept.iterdir():
            if file.is_file():
                os.utime(file, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)

    def subagent(self, entries: list[dict]) -> Path:
        """Leave the transcript of a subagent of the session, where Claude
        Code keeps it."""
        directory = self.transcripts / "0a" / "subagents"
        directory.mkdir(parents=True, exist_ok=True)
        file = directory / "agent-a1.jsonl"
        marked = [{**entry, "isSidechain": True} for entry in entries]
        file.write_text("".join(json.dumps(e) + "\n" for e in marked))
        return file
