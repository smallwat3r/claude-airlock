"""What the checks of the network capture share: a connection as its
packets have it, and a session launched with a capture."""

from __future__ import annotations

import time

import pytest
from harness import LauncherTest, Result
from packets import answer, sample_capture, tcp


class ConnectedTest:
    """Connections of a capture, told of as a trace tells them."""

    THERE = "198.51.100.7"

    def connected(self, *sent: bytes, port: int = 443, to: str = "") -> list:
        """A connection to a port and what the session then sent on it,
        each thing after the last."""
        there = to or self.THERE
        packets = [
            (2.0, tcp(there, port, sequence=100), True),
            (2.0, answer(there, port, sequence=500, acknowledged=101), False),
        ]
        at = 101
        for number, payload in enumerate(sent):
            packet = tcp(there, port, 0x18, payload, sequence=at)
            packets.append((2.1 + number / 10, packet, True))
            at += len(payload)
        return packets


class CapturedTest(LauncherTest):
    """Sessions launched with a capture, which the fake docker plays."""

    SIDECAR = "claude-proj.capture"

    @pytest.fixture(autouse=True)
    def capture_file_made(self, sandbox: None) -> None:
        self.now = time.time()
        self.capture_file = self.work / "capture.pcap"
        self.capture_file.write_bytes(sample_capture(self.now))

    def captured(self, *args: str, **env: str) -> Result:
        return self.launch(
            *args,
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            **env,
        )
