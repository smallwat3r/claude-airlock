"""What the checks of the record of processes share: its lines, as the watcher
writes them."""

from __future__ import annotations

import json

from claude_airlock.recording.proc import processes

SIDECAR = "claude-proj.procs"


def noted(*lines: dict) -> processes.ProcessRecord:
    record = processes.ProcessRecord()
    for line in lines:
        record.take(json.dumps(line))
    return record


def ran(when: float, pid: int, parent: int, *argv: str) -> dict:
    return {
        "t": when,
        "pid": pid,
        "ppid": parent,
        "exe": f"/usr/bin/{argv[0]}",
        "argv": list(argv),
    }
