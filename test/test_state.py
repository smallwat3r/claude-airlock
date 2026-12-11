#!/usr/bin/env python3
"""The launcher's state directory: its records of Lines and Documents,
and its locks, with several launchers at work on them at once."""

from __future__ import annotations

import contextlib
import errno
import json
import math
import os
import resource
import signal
import threading
import time
import unittest.mock
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock import files, paths, settings, state
from claude_airlock.recording import api_calls, doors, notes
from claude_airlock.recording.old_records import let_go_of_old_records
from claude_airlock.report.records.noted import noted_events
from claude_airlock.sandbox.mounts import remembered


@contextlib.contextmanager
def file_size_limit(most: int) -> Iterator[None]:
    """No file is written past so many bytes for as long as the block
    lasts, as on a disk that fills: a write that goes past it is cut
    short there, and the next one fails."""
    held = resource.getrlimit(resource.RLIMIT_FSIZE)
    signalled = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (most, held[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, held)
        signal.signal(signal.SIGXFSZ, signalled)


def said_in(record: Path) -> list[dict]:
    return [json.loads(line) for line in record.read_text().splitlines()]


class LinesTest(LauncherTest):
    def lines(self, kept: int = 4, name: str = "record.jsonl") -> state.Lines:
        return state.Lines(str(self.work / "state" / name), state.Kept(kept))

    def test_a_line_is_never_stamped_past_the_time_it_was_added(self):
        # Rounded, one added at .4178 would be dated .418, and missed by
        # what asks for the lines up to a time read right after it
        record = self.lines(4)
        now = 1_800_000_000.4178
        with unittest.mock.patch.object(state.time, "time", return_value=now):
            record.add({"n": 1})
        (said,) = record.read()
        assert said["t"] == 1_800_000_000.417
        assert said["t"] <= now

    def test_a_note_stamped_in_the_millisecond_read_from_is_read(self):
        # Added after the time it is read from, in the same millisecond,
        # and stamped down to it: before that time
        project = str(self.project)
        record = notes.Notes(self.lines(4))
        with unittest.mock.patch.object(
            state.time, "time", return_value=1_800_000_000.4178
        ):
            record.add(project, "claude-proj")
        (said,) = record.read(project, 1_800_000_000.4171, 1_800_000_001.0)
        assert said["t"] == 1_800_000_000.417

    def test_a_record_keeps_its_latest_lines_past_a_quarter_more(self):
        record = self.lines(4)
        for number in range(5):
            record.add({"n": number})
        # A quarter more than are kept before the oldest go
        assert [said["n"] for said in record.read()] == [0, 1, 2, 3, 4]
        assert record.let_go() is None
        record.add({"n": 5})
        written = said_in(Path(record.path))
        assert [said.get("n") for said in written] == [None, 2, 3, 4, 5]
        # What was let go of is said first, with when the latest of it was
        assert written[0] == {"t": written[0]["t"], "let_go": 2}
        assert record.let_go() == state.LetGo(written[0]["t"], 2)
        assert [said["n"] for said in record.read()] == [2, 3, 4, 5]
        # And counted on from there
        for number in range(6, 8):
            record.add({"n": number})
        assert said_in(Path(record.path))[0]["let_go"] == 4
        assert Path(record.path).stat().st_mode & 511 == 384
        assert sorted(path.name for path in Path(record.path).parent.iterdir()) == [
            "record.jsonl",
            "record.jsonl.lock",
        ]

    def test_each_line_is_stamped_in_the_order_it_was_added(self):
        record = self.lines(100_000)

        def add() -> None:
            for number in range(50):
                record.add({"n": number, "by": threading.get_ident()})

        # As several launchers add to it at once
        adding = [threading.Thread(target=add) for _ in range(4)]
        for each in adding:
            each.start()
        for each in adding:
            each.join(60)
        stamps = [said["t"] for said in record.read()]
        assert len(stamps) == 200
        assert stamps == sorted(stamps)

    def test_a_note_held_up_by_the_lock_is_not_dropped_by_a_follower(self):
        # One launcher stamped its note, then waited for the lock while
        # another added a later one that a follower then gave
        project = str(self.project)
        record = notes.Notes(self.lines(100))
        following = notes.NewNotes(record, project)
        Path(record.record.path).parent.mkdir(parents=True)
        held = files.lock_file(record.record.path + state.LOCKED)
        waiting = threading.Thread(
            target=record.add, args=(project, "first-launcher"), kwargs={"x": 1}
        )
        waiting.start()
        time.sleep(0.1)
        line = {"project": project, "session": "second-launcher", "t": time.time()}
        Path(record.record.path).write_text(json.dumps(line) + "\n")
        time.sleep(0.05)
        assert [note["session"] for note in following.poll()] == ["second-launcher"]
        os.close(held)
        waiting.join(10)
        time.sleep(files.STAMP_SETTLES_NS / 1e9 + 0.1)
        assert [note["session"] for note in following.poll()] == ["first-launcher"]

    def test_a_record_that_cannot_be_written_anew_keeps_the_line(self):
        record = self.lines(3)
        for number in range(3):
            record.add({"n": number})
        # A full disk as the lines that stay are written: the line added
        # is in, the oldest go with the next one
        full = OSError(errno.ENOSPC, "No space left on device")
        with unittest.mock.patch.object(files.os, "replace", side_effect=full):
            record.add({"n": 3})
        assert [said["n"] for said in record.read()] == [0, 1, 2, 3]
        assert sorted(path.name for path in Path(record.path).parent.iterdir()) == [
            "record.jsonl",
            "record.jsonl.lock",
        ]
        record.add({"n": 4})
        assert [said["n"] for said in record.read()] == [2, 3, 4]

    def test_a_line_that_could_not_all_be_written_leaves_nothing_of_it(self):
        record = self.lines(9)
        for number in range(2):
            record.add({"n": number})
        # Room for the start of the line alone, as on a disk that fills
        with (
            file_size_limit(Path(record.path).stat().st_size + 4),
            pytest.raises(OSError, match="too large"),
        ):
            record.add({"name": "cut"})
        assert [said["n"] for said in record.read()] == [0, 1]
        assert Path(record.path).read_text().count("\n") == 2

    def test_a_line_is_not_glued_to_half_of_one(self):
        record = self.lines(9)
        record.add({"n": 0})
        # As a launcher killed while it wrote leaves it
        with open(record.path, "a", encoding="utf-8") as cut:
            cut.write('{"name": "c')
        record.add({"n": 1})
        assert [said["n"] for said in record.read()] == [0, 1]
        assert Path(record.path).read_text().splitlines()[1] == '{"name": "c'

    def test_a_line_longer_than_the_record_keeps_is_neither_written_nor_read(self):
        record = state.Lines(str(self.work / "record.jsonl"), state.Kept(9, 100))
        with pytest.raises(ValueError, match="past the 100"):
            record.add({"said": "x" * 100})
        assert not Path(record.path).exists()
        Path(record.path).write_text(
            json.dumps({"said": "x" * 100}) + "\n" + "[" * 50 + "\n" + '{"n": 1}\n'
        )
        assert record.read() == [{"n": 1}]

    def test_a_record_that_cannot_be_read_says_why(self):
        record = self.lines()
        assert record.unread() == ""
        record.add({"n": 0})
        Path(record.path).chmod(0)
        self.cleanup.callback(Path(record.path).chmod, 0o600)
        assert record.read() == []
        assert record.unread() == "Permission denied"

    def test_a_record_as_it_was_is_read_once_and_anew_once_it_changed(self):
        record = self.lines()
        record.add({"n": 0, "list": [1]})
        parsed = unittest.mock.patch.object(
            state, "json_object", wraps=state.json_object
        )
        # Its stamp tells it from what is written next at once
        with unittest.mock.patch.object(files, "STAMP_SETTLES_NS", -1), parsed as read:
            first = record.read()
            first[0]["n"] = 9
            assert record.read() == [{"n": 0, "list": [1], "t": first[0]["t"]}]
            assert read.call_count == 1
            record.add({"n": 1})
            assert [said["n"] for said in record.read()] == [0, 1]
            assert read.call_count == 3

    def test_a_record_that_changed_lately_is_read_again_at_each_look(self):
        record = self.lines()
        record.add({"n": 0})
        with unittest.mock.patch.object(
            state, "json_object", wraps=state.json_object
        ) as read:
            record.read()
            record.read()
        assert read.call_count == 2

    def test_what_is_kept_of_records_read_is_bounded_the_least_lately_read_going(
        self,
    ):
        kept = state._Read(most=10)
        one, two, three = (((name,), 100) for name in "123")
        stamps = ((1,),)
        kept.keep(one, stamps, 4, [{"n": 1}])
        kept.keep(two, stamps, 4, [{"n": 2}])
        assert kept.get(one, stamps) == [{"n": 1}]
        kept.keep(three, stamps, 4, [{"n": 3}])
        assert kept.get(two, stamps) is None
        assert kept.get(one, stamps) == [{"n": 1}]
        assert kept.get(one, ((2,),)) is None
        # Past the bound alone, it is not kept, nor what was of it before
        kept.keep(one, stamps, 11, [{"n": 1}])
        assert kept.get(one, stamps) is None
        assert kept.get(three, stamps) == [{"n": 3}]


def written(record: state.Lines, *lines: dict | str) -> None:
    """Have a record hold lines as they are, each a JSON object or text."""
    Path(record.path).parent.mkdir(parents=True, exist_ok=True)
    said = (line if isinstance(line, str) else json.dumps(line) for line in lines)
    Path(record.path).write_text("".join(f"{line}\n" for line in said))


class AgedLinesTest(LauncherTest):
    DAYS = 30
    # How long the first old line of a record waits for those after it,
    # with that many days kept
    WAIT = state.LINES_WAIT

    def lines(self, kept: state.Kept | None = None) -> state.Lines:
        path = self.work / "state" / "record.jsonl"
        return state.Lines(str(path), kept or state.Kept(100))

    def test_the_lines_older_than_the_days_kept_go_and_it_says_so(self):
        record = self.lines()
        now = time.time()
        oldest = now - self.DAYS * state.DAY
        written(
            record,
            {"t": oldest - self.WAIT - 60, "n": 0},
            {"t": oldest - 1, "n": 1},
            {"t": oldest + 1, "n": 2},
            {"t": now - 1, "n": 3},
        )
        record.let_go_of_older(oldest, self.DAYS)
        assert [said["n"] for said in record.read()] == [2, 3]
        assert record.let_go() == state.LetGo(oldest - 1, 2, self.DAYS)
        # The first of those left waits for those after it to get old
        before = files.stat_stamp(os.stat(record.path))
        record.let_go_of_older(oldest + 2, self.DAYS)
        assert files.stat_stamp(os.stat(record.path)) == before
        assert [said["n"] for said in record.read()] == [2, 3]
        # Counted on from there, with what goes past the count, which
        # says it went by that
        record.let_go_of_older(oldest + self.WAIT + 2, self.DAYS)
        assert [said["n"] for said in record.read()] == [3]
        assert record.let_go() == state.LetGo(oldest + 1, 3, self.DAYS)
        small = state.Lines(record.path, state.Kept(1))
        small.add({"n": 4})
        let_go = small.let_go()
        assert let_go is not None
        assert (let_go.count, let_go.days) == (4, None)
        assert [said["n"] for said in small.read()] == [4]

    def test_of_few_days_kept_the_first_old_line_waits_a_part_of_them(self):
        record = self.lines()
        now = time.time()
        oldest = now - state.DAY
        part = state.DAY / state.LINES_WAIT_PART
        written(record, {"t": oldest - part + 60, "n": 0}, {"t": now, "n": 1})
        record.let_go_of_older(oldest, 1)
        assert [said["n"] for said in record.read()] == [0, 1]
        written(record, {"t": oldest - part - 60, "n": 0}, {"t": now, "n": 1})
        record.let_go_of_older(oldest, 1)
        assert [said["n"] for said in record.read()] == [1]

    def test_a_record_of_the_days_kept_is_read_no_further_than_its_first_line(self):
        record = self.lines()
        now = time.time()
        written(record, {"t": now - 60, "n": 0}, {"t": now - 1, "n": 1})
        before = os.stat(record.path)
        with unittest.mock.patch.object(
            state, "json_object", wraps=state.json_object
        ) as read:
            record.let_go_of_older(now - self.DAYS * state.DAY, self.DAYS)
        assert read.call_count == 1
        assert files.stat_stamp(os.stat(record.path)) == files.stat_stamp(before)
        # Nor locked
        assert not Path(record.path + state.LOCKED).exists()

    def test_a_line_whose_time_is_not_known_goes_only_with_older_ones(self):
        record = self.lines()
        now = time.time()
        oldest = now - self.DAYS * state.DAY
        written(
            record,
            # Ahead of now, as a clock set wrong for a while has it: not
            # known to be old, nor to be within the days kept
            {"t": now + 365 * state.DAY, "n": 0},
            "not a line of JSON",
            {"n": 2},
            {"t": oldest - self.WAIT - 60, "n": 3},
            {"t": "then", "n": 4},
            {"t": oldest + 60, "n": 5},
            # Far in the past after one within the days: never reached
            {"t": 1.0, "n": 6},
            {"t": now, "n": 7},
        )
        record.let_go_of_older(oldest, self.DAYS)
        assert [said["n"] for said in record.read()] == [4, 5, 6, 7]
        assert record.let_go() == state.LetGo(oldest - self.WAIT - 60, 4, self.DAYS)
        # Those that tell of no time they could have been added at alone
        # are kept
        written(record, {"n": 0}, {"t": now + state.DAY, "n": 1})
        record.let_go_of_older(oldest, self.DAYS)
        assert [said["n"] for said in record.read()] == [0, 1]
        assert record.let_go() is None
        # One added after them that is older takes them with it
        written(record, {"n": 0}, {"t": now + state.DAY, "n": 1}, {"t": 1.0, "n": 2})
        record.let_go_of_older(oldest, self.DAYS)
        assert record.read() == []
        assert record.let_go() == state.LetGo(1.0, 3, self.DAYS)

    def test_nothing_is_written_through_a_link_where_a_record_should_be(self):
        record = self.lines()
        elsewhere = self.work / "elsewhere.jsonl"
        elsewhere.write_text(json.dumps({"t": 1.0, "n": 0}) + "\n")
        Path(record.path).parent.mkdir(parents=True)
        Path(record.path).symlink_to(elsewhere)
        with pytest.raises(OSError, match="Too many levels of symbolic links"):
            record.let_go_of_older(time.time(), self.DAYS)
        assert Path(record.path).is_symlink()
        assert json.loads(elsewhere.read_text()) == {"t": 1.0, "n": 0}

    def test_a_record_that_is_not_there_is_left_so(self):
        record = self.lines()
        record.let_go_of_older(time.time(), self.DAYS)
        assert not Path(record.path).parent.exists()

    def test_what_keeps_a_session_off_resume_goes_by_its_count_alone(self):
        record = self.lines(state.UNLISTED_SESSIONS)
        written(record, {"t": 1.0, "session": "a"})
        record.let_go_of_older(time.time(), self.DAYS)
        assert [said["session"] for said in record.read()] == ["a"]


class KeptFromTest(LauncherTest):
    DAYS = 30

    def checked(self, name: str, taken: float) -> Path:
        """A check of a session that has yet to run, taken at a time."""
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True, exist_ok=True)
        check = checks / name
        check.write_text("{}")
        os.utime(check, (taken, taken))
        return check

    def test_what_is_kept_by_its_age_is_of_the_days_kept(self):
        now = time.time()
        assert self.host.state.kept_from(self.DAYS, now) == now - self.DAYS * state.DAY

    def test_none_of_what_a_session_that_runs_noted_goes_by_its_age(self):
        now = time.time()
        long_ago = now - 3 * self.DAYS * state.DAY
        self.checked("claude-long.json", long_ago)
        self.checked("claude-later.json", now - 60)
        # One set aside as it could not be run is one too
        self.checked("claude-aside.1767344531.json", long_ago - 60)
        self.checked("not-a-check", 1.0)
        assert self.host.state.kept_from(self.DAYS, now) == long_ago - 60
        # And all that was noted since it was taken stays
        record = self.host.state.door_uses
        written(
            record,
            {"t": long_ago - 2 * state.LINES_WAIT, "n": 0},
            {"t": long_ago, "n": 1},
        )
        since = self.host.state.kept_from(self.DAYS, now)
        record.let_go_of_older(since, self.DAYS)
        assert [said["n"] for said in record.read()] == [1]

    def test_a_link_among_the_checks_is_one_by_its_own_time(self):
        now = time.time()
        target = self.work / "target.json"
        target.write_text("{}")
        os.utime(target, (1.0, 1.0))
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True)
        (checks / "claude-link.json").symlink_to(target)
        assert self.host.state.kept_from(self.DAYS, now) > 1.0

    def test_nothing_goes_by_its_age_when_what_runs_cannot_be_told(self):
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True)
        checks.chmod(0)
        self.cleanup.callback(checks.chmod, 0o700)
        if os.access(checks, os.R_OK):
            pytest.skip("root reads what is closed")
        assert self.host.state.kept_from(self.DAYS, time.time()) == -math.inf


class ProjectRecordsTest(LauncherTest):
    def test_one_projects_sessions_push_out_none_of_anothers(self):
        # A project's requests are a record of its own
        other = settings_of(self, "other")
        calls = api_calls.SessionCalls(self.host, "claude-proj")
        call = api_calls.Call(model="m", answered=True, sent=1)
        calls.note(call)
        with unittest.mock.patch.object(state, "CALLS", state.Kept(8)):
            theirs = api_calls.SessionCalls(other, "claude-other")
            for _ in range(30):
                theirs.note(call)
        mine = api_calls.call_record(self.host).read(str(self.project), 0, 2e9)
        assert [said["session"] for said in mine] == ["claude-proj"]
        record = Path(self.host.state.calls.path)
        assert record.parent.name == paths.project_slug(str(self.project))
        assert record.parent.parent == self.state / state.RECORDS
        assert Path(other.state.calls.path).parent != record.parent

    def test_what_an_earlier_version_kept_for_every_project_is_read_first(self):
        earlier = self.state / "door-use.jsonl"
        earlier.parent.mkdir(parents=True)
        lines = [
            {"t": 1.0, "project": str(self.project), "session": "a", "door": "docker"},
            {"t": 2.0, "project": "/other", "session": "b", "door": "docker"},
        ]
        earlier.write_text("".join(json.dumps(line) + "\n" for line in lines))
        doors.note_use(self.host, "c", doors.Door.DOCKER)
        read = doors.read_uses(self.host, 0, time.time() + 1)
        assert [said["session"] for said in read] == ["a", "c"]
        # Never written
        assert earlier.read_text().count("\n") == 2

    def test_a_trace_says_what_a_record_no_longer_keeps(self):
        with unittest.mock.patch.object(state, "DOOR_USES", state.Kept(2)):
            for number in range(4):
                doors.note_use(self.host, "s", doors.Door.DOCKER, path=str(number))
            let_go = self.host.state.door_uses.let_go()
            assert let_go is not None
            assert let_go.until is not None
            until = let_go.until
            rows, _ = noted_events(self.host, until - 60, time.time())
        (said,) = [
            said for about, said in rows if about == "doors" and "INCOMPLETE" in said
        ]
        assert said.startswith("INCOMPLETE, what was noted up to ")
        assert said.endswith(
            " is no longer kept: the record keeps the latest 2 of the project's"
        )
        # Nothing of a span from after what went
        rows, _ = noted_events(self.host, until + 0.001, time.time())
        assert not [said for _, said in rows if "INCOMPLETE" in said]
        # A record that cannot be read is said so
        Path(self.host.state.door_uses.path).chmod(0)
        self.cleanup.callback(Path(self.host.state.door_uses.path).chmod, 0o600)
        rows, _ = noted_events(self.host, 0, time.time())
        assert (
            "doors",
            "its record CANNOT BE READ, Permission denied: what it holds is not told",
        ) in rows

    def test_a_trace_says_what_a_record_no_longer_keeps_by_its_age(self):
        now = time.time()
        long_ago = now - 40 * state.DAY
        about = {"project": str(self.project), "session": "s", "door": "docker"}
        written(
            self.host.state.door_uses,
            {**about, "t": long_ago, "path": "0"},
            {**about, "t": now - 60, "path": "1"},
        )
        let_go_of_old_records(self.host, 30)
        rows, events = noted_events(self.host, long_ago - 60, now)
        (said,) = [said for about, said in rows if "INCOMPLETE" in said]
        assert said == (
            "INCOMPLETE, what was noted up to"
            f" {datetime.fromtimestamp(long_ago):%Y-%m-%d %H:%M:%S} is no longer"
            " kept: the record keeps what was noted in the last 30 days"
        )
        assert len(events) == 1
        # Of a span past what went, the record is whole
        rows, _ = noted_events(self.host, long_ago + 1, now)
        assert not [said for _, said in rows if "INCOMPLETE" in said]

    def test_a_launch_lets_go_of_the_lines_of_every_project_past_the_days_set(self):
        eight_days_ago = time.time() - 8 * state.DAY
        other = settings_of(self, "other")
        records = [
            other.state.calls,
            other.state.starts,
            self.host.state.changes,
            self.host.state.traced_sessions,
        ]
        for record in records:
            written(record, {"t": eight_days_ago, "n": 0}, {"t": time.time(), "n": 1})
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="9").status == 0
        assert all(len(record.read()) == 2 for record in records)
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="7").status == 0
        for record in records:
            assert [said.get("n") for said in record.read()] == [1], record.path


def settings_of(test: LauncherTest, project: str) -> settings.Host:
    """The host of another project of the test's home."""
    return type(test.host)(
        test.host.home,
        str(test.home / project),
        test.host.config_home,
        test.host.state_home,
    )


class DocumentTest(LauncherTest):
    def document(self, most: int = 1000) -> state.Document:
        return state.Document(str(self.work / "state" / "kept.json"), most)

    def test_a_document_is_written_whole_and_read_back(self):
        kept = self.document()
        assert kept.read() is None
        # On the disk before it has its name, which a power cut cannot
        # leave empty
        synced = unittest.mock.patch.object(files.os, "fsync", wraps=os.fsync)
        with synced as fsync, kept.locked():
            kept.write({"a": 1})
        fsync.assert_called_once()
        assert kept.read() == {"a": 1}
        assert Path(kept.path).stat().st_mode & 511 == 384
        with pytest.raises(ValueError, match="longer than 1000 bytes"):
            kept.write({"a": "x" * 1000})
        assert kept.read() == {"a": 1}

    def test_a_document_that_cannot_be_read_says_why_and_is_set_aside(self):
        kept = self.document(20)
        path = Path(kept.path)
        path.parent.mkdir(parents=True)
        for content, why in (
            ('{"a": 1', "it holds no JSON object"),
            ("[1, 2]", "it holds no JSON object"),
            ('{"a": "' + "x" * 30 + '"}', "longer than the 0 MB it is read to"),
        ):
            path.write_text(content)
            assert kept.read() == state.Unread(why)
        path.chmod(0)
        assert kept.read() == state.Unread(files.Unopened.CLOSED.value)
        path.chmod(0o600)
        aside = kept.set_aside()
        assert aside.startswith(f"{kept.path}{state.SET_ASIDE}")
        assert Path(aside).exists()
        assert kept.read() is None
        assert kept.set_aside() == ""

    def test_the_record_of_what_was_remembered_is_bounded_as_it_is_kept(self):
        most = 2 * remembered.MOST_REMEMBERED * 6 * 4096
        assert state.REMEMBERED_BYTES == most


class LockTest(LauncherTest):
    def test_a_lock_is_held_by_one_launcher_at_a_time(self):
        held = threading.Event()
        let_go = threading.Event()
        order: list[str] = []

        def first() -> None:
            with self.host.state.locked(state.Lock.LOGIN):
                held.set()
                let_go.wait(10)
                order.append("first")

        def second() -> None:
            with self.host.state.locked(state.Lock.LOGIN):
                order.append("second")

        one = threading.Thread(target=first)
        one.start()
        held.wait(10)
        two = threading.Thread(target=second)
        two.start()
        time.sleep(0.2)
        assert order == []
        let_go.set()
        for each in (one, two):
            each.join(10)
        assert order == ["first", "second"]
        assert (self.state / "login.lock").stat().st_mode & 511 == 384
        assert self.state.stat().st_mode & 511 == 448


class SeenTest(LauncherTest):
    """What the dashboard's container has of each place of the state
    directory, which it is given whole: said where State names it."""

    def places(self) -> dict[str, tuple[state.Seen | None, str]]:
        """Each place State names: what it says, and where it is."""
        found = {}
        for name, place in vars(state.State).items():
            if isinstance(place, property):
                value = getattr(self.host.state, name)
                path = value if isinstance(value, str) else value.path
                found[name] = (getattr(place.fget, "seen", None), path)
        return found

    def test_every_place_says_what_the_dashboard_has_of_it(self):
        # One that said nothing would be given because nobody thought of it
        places = self.places()
        assert len(places) > 30
        silent = [name for name, (seen, _) in places.items() if seen is None]
        assert silent == []

    def test_a_place_that_says_nothing_is_found(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(
            state.State,
            "forgotten_dir",
            property(lambda self: os.path.join(self.top, "forgotten")),
            raising=False,
        )
        assert self.places()["forgotten_dir"][0] is None
        assert self.host.state.top + "/forgotten" not in self.host.state.covered()

    def test_what_it_is_kept_from_is_a_directory_of_the_top_and_all_in_it(self):
        top = self.host.state.top
        covered = self.host.state.covered()
        assert covered == sorted(set(covered))
        assert all(os.path.dirname(path) == top for path in covered)
        for name, (seen, path) in self.places().items():
            inside = any(os.path.commonpath([path, each]) == each for each in covered)
            assert inside == (seen is state.Seen.COVERED), name

    def test_what_stays_in_sight_unread_is_a_file_of_the_top(self):
        # A directory can be covered, and is
        in_sight = {
            os.path.relpath(path, self.host.state.top)
            for seen, path in self.places().values()
            if seen is state.Seen.IN_SIGHT
        }
        assert in_sight == {
            "remembered.json",
            "passwd",
            "login-synced",
            "access-log-rotated",
        }
