#!/usr/bin/env python3
"""The readings of a session's health in the trace of a conversation:
those of the conversation's own span alone, from when the launcher first
copied its transcript to when it last did, a reading's interval each
side, and up to now while its session runs. What ran, and the processes
ended for want of memory, are of the session's whole stay. In --trace
and in the dashboard's view alike."""

from __future__ import annotations

import json
import os
from pathlib import Path

from harness import LauncherTest, prompts_at

from claude_airlock.dashboard.trace import views
from claude_airlock.events import Event, Kind
from claude_airlock.recording import records
from claude_airlock.recording.proc.host_health import HealthRecord
from claude_airlock.recording.procwatch import HEALTH_EVERY
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts.copies import FIRST_SUFFIX, copy_path
from claude_airlock.report import session_trace
from claude_airlock.report.session_trace import SessionTrace

GIB = 2**30
# When the sessions kept here started
T = 1_765_000_000.0
# The memory a session used, of its limit: little, more, and nearly all,
# which is said to be wrong
LITTLE = [1 * GIB, 16 * GIB]
MORE = [8 * GIB, 16 * GIB]
NEARLY_ALL = [int(15.5 * GIB), 16 * GIB]
# The name its record is kept under
KEPT = "claude-proj.procs-1765000000.jsonl"


def readings(first: float, last: float, memory: list[int]) -> list[dict]:
    """A reading of a session's health every HEALTH_EVERY seconds, from
    first to last, as its watcher writes them."""
    count = int((last - first) // HEALTH_EVERY) + 1
    return [
        {"t": first + HEALTH_EVERY * at, "health": {"mem": memory}}
        for at in range(count)
    ]


def read_at(*counts: int) -> list[float]:
    """When the readings of those counts of intervals since T were."""
    return [T + HEALTH_EVERY * count for count in counts]


def health_of(traced: SessionTrace) -> tuple[list[float], list[Event]]:
    """When the readings of a trace were made, and the events of its
    processes ended for want of memory."""
    health = [event for event in traced.events if event.kind == Kind.HEALTH]
    ended = [event for event in health if "out_of_memory" in event.fields]
    return [event.when for event in health if event not in ended], ended


class HealthSpanTest(LauncherTest):
    def keep_session(self, until: float, lines: list[dict]) -> None:
        """A session of the project from T to until, over, with the
        record its watcher wrote of its processes kept."""
        kept = Path(self.host.state.process_records_dir)
        kept.mkdir(parents=True, exist_ok=True)
        (kept / KEPT).write_text("".join(json.dumps(line) + "\n" for line in lines))
        session = TracedSession(
            "claude-proj", str(self.project), T, processes=KEPT, end=until
        )
        records.record_traced_session(self.host, session)

    def conversation(self, name: str, first: float, last: float, dated: float) -> Path:
        """A conversation the launcher copied from first to last, by its
        own clock, whose entries say they were written at dated: theirs
        is the session's to write."""
        path = self.write_transcript(name, prompts_at(dated, dated + 1))
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        Path(f"{copy}{FIRST_SUFFIX}").write_text(repr(first))
        os.utime(copy, (last, last))
        return path

    def traced(self, path: Path) -> SessionTrace:
        return session_trace.traced_session(
            path, self.host, True, session_trace.trace_budget()
        )

    def test_the_readings_of_a_session_past_its_conversation_are_left_out(self):
        # The conversation is of its first quarter of an hour, the session
        # went on for four, a process filling its memory after it
        hours = 4 * 3600
        filled = T + 2 * 3600 + 15
        self.keep_session(
            T + hours,
            [
                *readings(T, T + 900, LITTLE),
                *readings(T + 930, T + hours, MORE),
                {
                    "t": filled - 10,
                    "pid": 812,
                    "ppid": 1,
                    "exe": "/usr/bin/node",
                    "argv": ["node", "fill.js"],
                },
                {"t": filled, "health": {"mem": NEARLY_ALL}},
                {"t": filled + 60, "oom": 1, "gone": [[812, 15 * GIB, "node"]]},
            ],
        )
        # Copied from 100 to 700 seconds in, its entries dated when the
        # memory filled, which would have the readings then taken for its
        path = self.conversation("c1", T + 100, T + 700, dated=filled)
        traced = self.traced(path)
        read, ended = health_of(traced)
        # From the one before its first entry to the one after its last
        assert read == read_at(*range(3, 25))
        # The process ended for want of memory is kept, and what ran then
        assert [event.when for event in ended] == [filled + 60]
        assert [event.when for event in traced.events if event.kind == Kind.EXEC] == [
            filled - 10
        ]
        # The header says what the readings kept say: not the reading that
        # was wrong past the span, but the process ended
        header = "\n".join(traced.header)
        assert "memory 1g of 16g (6%) at most" in header
        assert "8g of 16g" not in header
        assert "ALMOST OUT OF memory" not in header
        assert "OUT OF MEMORY, a process was ended for it 1 times" in header
        # As the dashboard's view of it, its figures of the health with it,
        # and as --trace shows it
        view = views.made_trace(self.host, path).view
        assert view.summary()["tally"]["health"]["samples"] == len(read)
        assert view.count == len(traced.events)
        shown = self.launch("--trace", "c1").stdout
        assert shown.count("mem 1g of 16g") == len(read)
        assert "mem 8g of 16g" not in shown
        assert "OUT OF MEMORY, a process was ended for it" in shown

    def test_the_readings_of_a_session_that_runs_are_kept_to_now(self):
        # A session that runs, whose conversation was last written two
        # minutes in: what it does since is still its own
        record = HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        # On a second, as a record writes its times to a hundredth
        start = float(int(record.start) + 1)
        for count in range(41):
            record.note_at(
                start + HEALTH_EVERY * count, True, {"health": {"mem": LITTLE}}
            )
        path = self.conversation("c1", start + 10, start + 120, dated=start + 10)
        traced = self.traced(path)
        assert not traced.settled
        read, _ = health_of(traced)
        assert read == [start + HEALTH_EVERY * count for count in range(41)]
        view = views.made_trace(self.host, path).view
        assert view.summary()["tally"]["health"]["samples"] == 41
        # Once it is over, those of the conversation's span alone
        record.keep(self.host, start + 1200)
        traced = self.traced(path)
        assert traced.settled
        read, _ = health_of(traced)
        assert read == [start + HEALTH_EVERY * count for count in range(6)]

    def test_a_conversation_at_the_start_of_a_stay_has_its_own_readings(self):
        # The first conversation of a session started a while after the
        # session did, and the second later still
        self.keep_session(T + 3600, readings(T, T + 3600, LITTLE))
        first = self.conversation("c1", T + 100, T + 400, dated=T + 100)
        second = self.conversation("c2", T + 1800, T + 2400, dated=T + 1800)
        # Not the readings of the session before its first entry, but the
        # one that tells of it: the memory used 10 seconds before
        read, _ = health_of(self.traced(first))
        assert read == read_at(*range(3, 15))
        read, _ = health_of(self.traced(second))
        assert read == read_at(*range(59, 82))
