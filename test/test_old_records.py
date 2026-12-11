#!/usr/bin/env python3
"""Letting go of what the sessions left once it is older than the days
kept, and of the oldest of it past what is kept at most: the captures and
the records of processes, each whole, what their watchers said aloud, and
the lines of the records, never of a session that still runs."""

from __future__ import annotations

import os
import time
import unittest.mock
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock import state
from claude_airlock.recording import old_records, sidecar
from claude_airlock.recording.net.capture import PARTS, CaptureSidecar
from claude_airlock.recording.proc.processes import ALOUD_DIR, Watcher

DAYS = 30
# Where the clock is put as what was made now is let go of: past the
# days kept, so that what is not made to be later is old
LATER = 40 * state.DAY


class OldRecordsTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def directories(self, sandbox: None) -> None:
        self.captures = Path(self.host.state.captures_dir)
        self.processes = Path(self.host.state.process_records_dir)
        self.aloud = self.processes / ALOUD_DIR
        for directory in (self.captures, self.aloud):
            directory.mkdir(parents=True)
        self.now = time.time() + LATER

    def capture(self, session: str, *, size: int = 1, later: float = 0.0) -> list[Path]:
        """The files of a session's capture, each part beside its main
        one, written later than now by so many seconds when asked."""
        main = self.captures / f"{session}.pcap"
        made = [main, *(Path(f"{main}{part.suffix}") for part in PARTS[1:])]
        for file in made:
            file.write_bytes(b"x" * size)
        self.written_later(made, later)
        return made

    def written_later(self, files: list[Path], later: float) -> None:
        """Have files written so many seconds before the clock the trim
        goes by, none when that is not asked for."""
        if later:
            for file in files:
                os.utime(
                    file, (self.now - later, self.now - later), follow_symlinks=False
                )

    def let_go(self, days: int = DAYS) -> None:
        with unittest.mock.patch.object(
            old_records.time, "time", return_value=self.now
        ):
            old_records.let_go_of_old_records(self.host, days)

    def test_a_capture_goes_whole_once_older_than_the_days_kept(self):
        old = self.capture("claude-old.capture-1")
        left = self.captures / f"claude-old.capture-1{sidecar.LEFT}"
        left.write_text("{}")
        recent = self.capture("claude-new.capture-2", later=60)
        self.let_go()
        assert not any(file.exists() for file in [*old, left])
        assert all(file.exists() for file in recent)

    def test_a_capture_is_as_old_as_the_latest_of_its_files(self):
        # Its main part stopped at its limit long before its session was
        # over, the others were written to the end
        files = self.capture("claude-long.capture-1")
        self.written_later(files[1:], 60)
        self.let_go()
        assert all(file.exists() for file in files)

    def test_a_time_written_past_now_counts_for_nothing(self):
        files = self.capture("claude-ahead.capture-1")
        self.written_later(files, -100 * 365 * state.DAY)
        self.let_go()
        assert not any(file.exists() for file in files)

    def test_past_what_is_kept_at_most_the_oldest_go_first(self):
        oldest = self.capture("claude-a.capture-1", later=300)
        middle = self.capture("claude-b.capture-2", later=200)
        latest = self.capture("claude-c.capture-3", later=100)
        bound = sidecar.KeptAtMost(2, 1 << 30)
        with unittest.mock.patch.object(CaptureSidecar, "KEPT", bound):
            self.let_go()
        assert not any(file.exists() for file in oldest)
        assert all(file.exists() for file in [*middle, *latest])
        # And past so many bytes, whatever their count
        bound = sidecar.KeptAtMost(10, len(PARTS) + 1)
        with unittest.mock.patch.object(CaptureSidecar, "KEPT", bound):
            self.let_go()
        assert not any(file.exists() for file in middle)
        assert all(file.exists() for file in latest)

    def test_what_is_kept_at_most_holds_when_all_of_it_is_recent(self):
        made = [self.capture(f"claude-s.capture-{n}", later=100 - n) for n in range(5)]
        bound = sidecar.KeptAtMost(3, 1 << 30)
        with unittest.mock.patch.object(CaptureSidecar, "KEPT", bound):
            self.let_go(days=36500)
        assert [all(file.exists() for file in files) for files in made] == [
            False,
            False,
            True,
            True,
            True,
        ]

    def test_parts_whose_main_capture_is_gone_go_at_once(self):
        gone = self.capture("claude-gone.capture-1", later=60)
        gone[0].unlink()
        copying = self.capture("claude-copying.capture-2", later=60)
        copying[0].rename(f"{copying[0]}{sidecar.COPYING}")
        self.let_go()
        assert not any(file.exists() for file in gone)
        # A copy being made becomes the main one before the parts come
        assert all(file.exists() for file in copying[1:])

    def test_what_is_no_capture_is_left_as_it_is(self):
        aside = self.captures / "tmp1234"
        aside.mkdir()
        named = self.captures / "claude-dir.capture-1.pcap"
        named.mkdir()
        other = self.captures / "notes.txt"
        other.write_text("x")
        self.let_go()
        assert aside.is_dir()
        assert named.is_dir()
        assert other.exists()

    def test_a_link_where_a_capture_should_be_goes_and_what_it_leads_to_stays(self):
        elsewhere = self.work / "elsewhere"
        elsewhere.write_bytes(b"x" * 4096)
        link = self.captures / "claude-link.capture-1.pcap"
        link.symlink_to(elsewhere)
        recent = self.capture("claude-new.capture-2", later=60)
        # Counted as a link, not as what it leads to
        bound = sidecar.KeptAtMost(10, 2 * len(PARTS) + len(str(elsewhere)))
        with unittest.mock.patch.object(CaptureSidecar, "KEPT", bound):
            self.let_go(days=36500)
        assert link.is_symlink()
        self.let_go()
        assert not link.is_symlink()
        assert elsewhere.read_bytes() == b"x" * 4096
        assert all(file.exists() for file in recent)

    def test_a_record_of_processes_goes_once_older_than_the_days_kept(self):
        old = self.processes / "claude-old.procs-1.jsonl"
        recent = self.processes / "claude-new.procs-2.jsonl"
        left = self.processes / f"claude-gone.procs-3{sidecar.LEFT}"
        for file in (old, recent, left):
            file.write_text("{}\n")
        self.written_later([recent], 60)
        # One that is still being written, its session runs under gVisor
        running = self.processes / "claude-run.procs-4.jsonl.part"
        running.write_text("{}\n")
        self.let_go()
        assert not old.exists()
        assert not left.exists()
        assert recent.exists()
        assert running.exists()

    def test_records_of_processes_past_what_is_kept_at_most_go_oldest_first(self):
        made = [self.processes / f"claude-s.procs-{n}.jsonl" for n in range(3)]
        for n, file in enumerate(made):
            file.write_text("{}\n")
            self.written_later([file], 100 - n)
        bound = sidecar.KeptAtMost(1, 1 << 30)
        with unittest.mock.patch.object(Watcher, "KEPT", bound):
            self.let_go()
        assert [file.exists() for file in made] == [False, False, True]

    def test_what_a_watcher_said_aloud_goes_when_old_but_not_while_its_session_runs(
        self,
    ):
        said = self.aloud / "claude-old.procs.jsonl"
        said.write_text("{}\n")
        self.let_go()
        assert not said.exists()
        # Of a session whose check was taken before then, which still runs
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True)
        check = checks / "claude-long.json"
        check.write_text("{}")
        said.write_text("{}\n")
        self.written_later([check], 2 * LATER)
        self.let_go()
        assert said.exists()

    def test_the_lines_of_a_session_that_runs_stay_however_old(self):
        record = self.host.state.door_uses
        Path(record.path).parent.mkdir(parents=True)
        started = self.now - 3 * DAYS * state.DAY
        Path(record.path).write_text(
            f'{{"t": {started - 2 * state.LINES_WAIT}, "n": 0}}\n'
            f'{{"t": {started + 60}, "n": 1}}\n'
        )
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True)
        (checks / "claude-long.json").write_text("{}")
        self.written_later([checks / "claude-long.json"], self.now - started)
        self.let_go()
        assert [said["n"] for said in record.read()] == [1]
        # Once it is over and checked, they go by their age
        (checks / "claude-long.json").unlink()
        self.let_go()
        assert record.read() == []

    def test_a_launch_lets_go_of_what_is_older_than_the_days_set(self):
        # Of what a launch can be made to find old, which goes by when it
        # came: lines noted days ago
        record = self.host.state.traced_sessions
        Path(record.path).parent.mkdir(parents=True, exist_ok=True)
        eight_days_ago = time.time() - 8 * state.DAY
        line = (
            '{"t": %s, "name": "claude-proj", "project": "/p", "start": 1, "ip": "x"}'
        )
        Path(record.path).write_text(line % eight_days_ago + "\n")
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="9").status == 0
        assert len(record.read()) == 1
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="7").status == 0
        assert record.read() == []
