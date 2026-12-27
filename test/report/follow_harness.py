"""What the checks of --trace --follow share: a trace that follows a session
in a process of its own, a follower of a host that is a mock, and a session
whose sidecar is watched."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import pytest
from harness import LAUNCH, LauncherTest
from transcribed import prompt

from claude_airlock.report import follow

# Marks the last thing a test wrote: what came before it has been shown
# once this is
DONE = "that is all"
# A test that waits for what never comes fails after this many seconds
PATIENCE = 30.0


def add(file: Path, *entries: dict) -> None:
    with open(file, "a") as transcript:
        transcript.write("".join(json.dumps(entry) + "\n" for entry in entries))


class Following:
    """The launcher following, its output read a line at a time."""

    def __init__(self, test: LauncherTest, *args: str, **env: str):
        environment = {
            **test.fake_docker_env(),
            "HOME": str(test.home),
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            **env,
        }
        self.process: subprocess.Popen = subprocess.Popen(
            [*LAUNCH, "--trace", "--follow", *args],
            cwd=test.project,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._timer = threading.Timer(PATIENCE, self.process.kill)
        self._timer.start()
        test.cleanup.callback(self.stop)

    def until(self, text: str) -> str:
        """What is written up to and with the first line that has text."""
        lines = []
        assert self.process.stdout
        for line in self.process.stdout:
            lines.append(line)
            if text in line:
                return "".join(lines)
        raise AssertionError(f"ended without {text!r}:\n{''.join(lines)}")

    def stop(self) -> int:
        """Interrupt it, as Ctrl-C does. Returns its exit status."""
        self._timer.cancel()
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        try:
            return self.process.wait(timeout=PATIENCE)
        finally:
            for pipe in (self.process.stdout, self.process.stderr):
                if pipe:
                    pipe.close()


class MockedHostTest:
    """Followers of a host that is a mock."""

    @pytest.fixture(autouse=True)
    def no_secrets(self) -> Iterator[None]:
        """Such a host has no files of secrets to be found, see
        traced_secrets."""
        with mock.patch.object(follow, "traced_secrets", return_value=None):
            yield


class WatchedTest(LauncherTest):
    """A session that runs with a sidecar beside it."""

    SIDECAR = "claude-proj.capture"

    @pytest.fixture(autouse=True)
    def watched_session(self, sandbox: None) -> None:
        self.now = time.time()
        stamp = datetime.fromtimestamp(self.now + 20, UTC).isoformat()
        self.last = {"type": "user", "timestamp": stamp, "message": {"content": DONE}}
        self.file = self.write_transcript("0a", [prompt("long ago")])
        about = {
            "project": str(self.project),
            "start": self.now,
            "pid": os.getpid(),
            "launched": "",
        }
        self.ps = f"{self.SIDECAR}\t{json.dumps(about)}"
