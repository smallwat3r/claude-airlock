"""What the dashboard's Tally (dashboard/trace/traces.py) counts of the
launcher's record against what --trace stats counts of it (Network of
report/stats.py): the files of secrets opened, and the uses of the doors
with those refused."""

from __future__ import annotations

import json

from claude_airlock.dashboard.trace.traces import Tally
from claude_airlock.events import Event
from claude_airlock.recording.doors import (
    BY_ENDING,
    BY_LAUNCHER,
    MOST,
    PAST,
    UNRECORDED,
    Past,
)
from claude_airlock.recording.proc import processes, secrets
from claude_airlock.report.records.door_events import use_event
from claude_airlock.report.records.net_events import opened_events
from claude_airlock.report.records.predicates import refused
from claude_airlock.report.stats import Network

HOME = "/home/sandbox"
LOGIN = f"{HOME}/.claude/.credentials.json"
# The session's own Claude Code, as the watcher notes it
OWN_CLAUDE = {
    "t": 1.0,
    "pid": 2,
    "ppid": 1,
    "exe": secrets.CLAUDE_PROGRAM,
    "argv": ["claude"],
}


def recorded(*lines: dict) -> list[Event]:
    """The events of a record of processes of these lines, all of them,
    as the dashboard's verbose trace has them."""
    record = processes.ProcessRecord()
    for line in ({"t": 1.0, "note": "started"}, OWN_CLAUDE, *lines):
        record.take(json.dumps(line))
    return opened_events(record)


def tallied(events: list[Event]) -> tuple[dict, Network]:
    """What the dashboard and --trace stats make of the same events."""
    tally, network = Tally(), Network()
    for event in events:
        tally.add(event)
        network.add(event)
    return tally.said(), network


class SecretsTest:
    def test_claude_code_reading_its_own_login_is_no_secret_opened(self):
        events = recorded({"t": 3.0, "opened": LOGIN, "secret": "claude", "pids": [2]})
        # The trace has it, as --verbose shows it
        assert len(events) == 1
        said, network = tallied(events)
        assert said["secrets"] == []
        assert said["counted"]["secrets"] == {"all": 0, "count": 0}
        assert len(network.secrets) == 0

    def test_what_else_opens_a_file_of_secrets_is_counted(self):
        # A command of the session reads a key, and runs Claude Code's
        # program anew to read its login: neither is the session's own
        lines = [
            {"t": 2.0, "pid": 7, "ppid": 2, "exe": "/bin/cat", "argv": ["cat"]},
            {
                "t": 2.0,
                "pid": 8,
                "ppid": 2,
                "exe": secrets.CLAUDE_PROGRAM,
                "argv": ["claude"],
            },
            {"t": 3.0, "opened": LOGIN, "secret": "claude", "pids": [2]},
            {"t": 3.0, "opened": f"{HOME}/.ssh/id_rsa", "secret": "ssh", "pids": [7]},
            {"t": 4.0, "opened": LOGIN, "secret": "claude", "pids": [8]},
        ]
        said, network = tallied(recorded(*lines))
        assert {one["name"] for one in said["secrets"]} == {
            f"{HOME}/.ssh/id_rsa (ssh)",
            f"{LOGIN} (claude)",
        }
        assert said["counted"]["secrets"] == {"all": 2, "count": 2}
        assert len(network.secrets) == 2


def signature(when: float, **said: object) -> dict:
    return {
        "t": when,
        "door": "ssh-agent",
        "did": "sign",
        "what": "a commit",
        "key": "SHA256:x",
        **said,
    }


def door_lines() -> list[dict]:
    """A session that signed a thousand times, one by one, then nine
    thousand times more, which were only counted, and was refused three
    requests by the launcher: to add a key."""
    lines = [signature(1000.0 + at) for at in range(1000)]
    lines.append(
        {
            "t": 2001.0,
            "door": "ssh-agent",
            UNRECORDED: True,
            PAST: Past.ALL.value,
            MOST: 1000,
        }
    )
    lines += [
        {
            "t": 2002.0 + at,
            "door": "ssh-agent",
            "did": "other",
            "what": "asked to add a key",
            "refused": True,
            "by": BY_LAUNCHER,
        }
        for at in range(3)
    ]
    lines.append(
        {"t": 3000.0, "door": "ssh-agent", UNRECORDED: {"sign SHA256:x": 9000}}
    )
    return lines


def door_events(lines: list[dict]) -> list[Event]:
    return [event for event in map(use_event, lines) if event]


class DoorsTest:
    def test_the_uses_are_those_stats_counts_those_only_counted_too(self):
        said, network = tallied(door_events(door_lines()))
        assert said["doors"]["uses"] == dict(network.doors) == {"ssh-agent": 10003}
        assert said["doors"]["denied"] == 3

    def test_each_refusal_is_counted_however_it_was_refused(self):
        # By the agent, by the session's end, only counted once refusals
        # were past their bound, and a call to the socket the proxy denied
        lines = [
            *door_lines(),
            signature(3001.0, refused=True),
            signature(3002.0, refused=True, by=BY_ENDING),
            {"t": 3003.0, "door": "ssh-agent", UNRECORDED: {"refused sign": 50}},
            {
                "t": 3004.0,
                "door": "docker",
                "method": "GET",
                "path": "/info",
                "status": 200,
            },
            {
                "t": 3005.0,
                "door": "docker",
                "method": "POST",
                "path": "/containers/create",
                "status": 403,
            },
        ]
        said, network = tallied(door_events(lines))
        assert said["doors"]["uses"] == dict(network.doors)
        assert said["doors"]["uses"] == {"ssh-agent": 10055, "docker": 2}
        assert said["doors"]["denied"] == 3 + 1 + 1 + 50 + 1

    def test_a_use_let_through_is_none_refused(self):
        lines = door_lines()
        for event in door_events([lines[0], lines[1000], lines[-1]]):
            assert refused(event) == 0
