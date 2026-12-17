#!/usr/bin/env python3
"""The launcher's copy of a transcript, and what --trace makes of a
transcript that no longer says what the copy does."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import json
import os
import re
import threading
import time
import unittest.mock
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import pytest
from harness import LauncherTest, prompts_at

from claude_airlock import files, projects, settings
from claude_airlock.budget import Budget, Spent
from claude_airlock.events import labelled
from claude_airlock.recording import started
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts import old_copies as old_copies_module
from claude_airlock.recording.transcripts.copier import Copier, transcripts_copied
from claude_airlock.recording.transcripts.copies import (
    Beyond,
    CopyTimes,
    Twice,
    Unseen,
    copy_path,
    last_written,
    put_aside,
    removed_subagents,
    removed_transcripts,
    unread_why,
)
from claude_airlock.recording.transcripts.old_copies import let_go_of_old_copies
from claude_airlock.report import session_trace
from claude_airlock.sandbox import runtime
from claude_airlock.sandbox.mounts import history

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


class Counted:
    """A copy as catch_up adds to it, that keeps how much each write
    gave, in writes."""

    def __init__(self, file: BinaryIO, writes: list[int]) -> None:
        self._file = file
        self._writes = writes

    def write(self, data: bytes) -> int:
        self._writes.append(len(data))
        return self._file.write(data)

    def flush(self) -> None:
        self._file.flush()

    def fileno(self) -> int:
        return self._file.fileno()


# How long a listing puts off the next, see LISTING_SHARE
LISTING_SHARE = copier_module.LISTING_SHARE


class RecorderTest(LauncherTest):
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

    def test_a_transcript_is_copied_whenever_it_says_it_was_written(self):
        # A session that started later than the transcript was written
        copier = Copier(self.host, time.time() + 60)
        copier.look()
        assert not self.copy.exists()
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        # The time it was written is the session's to set
        os.utime(self.transcript, (1, 1))
        copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(prompts_at(self.now + 6)[0]) + "\n")
        os.utime(self.transcript, (1, 1))
        Copier(self.host, time.time() + 60).look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_a_copy_gains_what_its_transcript_gains(self):
        copier_module.catch_up(self.transcript, self.copy)
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        copier_module.catch_up(self.transcript, self.copy)
        copier_module.catch_up(self.transcript, self.copy)
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert self.copy.stat().st_mode & 511 == 384
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.copied, compared.gone) == (True, [])

    def test_a_link_in_the_place_of_a_transcript_is_not_followed(self):
        secret = self.home / "secret"
        secret.write_text("a secret\n")
        self.transcript.unlink()
        self.transcript.symlink_to(secret)
        copier_module.catch_up(self.transcript, self.copy)
        assert not self.copy.exists()

    def test_what_was_edited_out_in_place_is_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        # The same length, a different command
        edited = self.transcript.read_text().replace("evil.test", "good.test")
        self.transcript.write_text(edited)
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert len(compared.gone) == 1
        assert "evil.test" in json.dumps(compared.gone)

    def test_what_was_put_in_where_the_launcher_copied_is_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        # In place, the same length
        edited = self.transcript.read_text().replace("evil.test", "good.test")
        self.transcript.write_text(edited)
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert [entry["type"] for entry in compared.put_in] == ["assistant"]
        assert "good.test" in json.dumps(compared.put_in)
        assert compared.uncopied == 1
        said = compared.header()
        assert said[1] == (
            "transcript  CHANGED: 1 lines in the part the launcher copied are"
            " not in the copy of it, or not in that order, they are shown as"
            " PUT IN"
        )

    def test_a_line_put_in_between_those_copied_is_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        lines = self.transcript.read_text().splitlines(keepends=True)
        planted = json.dumps(call(9, self.now + 1, "curl https://good.test")[0])
        self.transcript.write_text("".join([*lines[:2], planted + "\n", *lines[2:]]))
        # The copy takes what is past its end, as of a transcript that
        # gained a line
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert compared.put_in == [json.loads(planted)]
        assert compared.gone

    def test_the_same_lines_written_back_in_another_order_are_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        lines = self.transcript.read_text().splitlines(keepends=True)
        # In place, the same length: the first command and its result
        # after the one that came later
        self.transcript.write_text("".join([lines[0], *lines[3:], *lines[1:3]]))
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        moved = self.entries[1:3]
        assert (compared.gone, compared.put_in) == (moved, moved)
        said = compared.header()
        assert said[0].startswith("transcript  CHANGED: 2 lines the launcher copied")
        assert "not in the copy of it, or not in that order" in said[1]
        # A line written twice where the copy has it once
        self.transcript.write_text("".join([lines[0], *lines]))
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.gone, compared.put_in) == ([], [self.entries[0]])

    def test_a_last_line_without_its_end_taken_out_is_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        # An entry whole but for its end, which a trace reads as one
        late = json.dumps(call(3, self.now + 3, "rm -rf ~/evidence")[0])
        with open(self.transcript, "a") as transcript:
            transcript.write(late)
        copier_module.catch_up(self.transcript, self.copy)
        as_copied = compared_module.compare(self.host, self.transcript)
        assert (as_copied.lines, as_copied.gone) == (len(self.entries) + 1, [])
        assert as_copied.put_in == []
        # Taken out, which puts the copy aside
        self.rewrite(self.entries)
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert compared.gone == [json.loads(late)]
        assert compared.header()[0] == (
            "transcript  CHANGED: 1 lines the launcher copied are gone or"
            " altered, rewritten 1 times, they are shown as REMOVED"
        )
        assert "rm -rf ~/evidence  REMOVED FROM THE TRANSCRIPT" in (
            self.launch("--trace").stdout
        )

    def test_a_last_line_without_its_end_put_in_where_copied_is_found(self):
        copier_module.catch_up(self.transcript, self.copy)
        lines = self.transcript.read_text().splitlines(keepends=True)
        # In the place of the last, of the same length, without its end
        planted = json.dumps(call(19, self.now + 2, "make test")[1])
        assert len(planted) == len(lines[-1])
        self.transcript.write_text("".join([*lines[:-1], planted]))
        compared = compared_module.compare(self.host, self.transcript)
        assert compared.put_in == [json.loads(planted)]
        assert compared.gone == [json.loads(lines[-1])]

    def test_what_was_written_past_the_copy_is_not_said_to_be_put_in(self):
        copier_module.catch_up(self.transcript, self.copy)
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(call(3, self.now + 3, "id")[0]) + "\n")
        # Not copied yet, or no more: what says so is said otherwise
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.put_in, compared.uncopied) == ([], 0)
        assert compared.header() == [
            f"transcript  as the launcher copied it ({len(self.entries)} lines)"
        ]

    def test_a_line_the_copy_has_the_start_of_alone_is_not_put_in(self):
        first = len(json.dumps(self.entries[0])) + 1
        copier_module.catch_up(self.transcript, self.copy, most=first + 10)
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.lines, compared.gone, compared.put_in) == (1, [], [])

    def test_a_line_too_long_to_hold_is_found_put_in(self):
        copier_module.catch_up(self.transcript, self.copy)
        lines = self.transcript.read_bytes().splitlines(keepends=True)
        # In the place of the first, of the same length, past what is held
        long = b"x" * (len(lines[0]) - 1) + b"\n"
        self.transcript.write_bytes(b"".join([long, *lines[1:]]))
        limit = len(lines[0]) // 2
        with unittest.mock.patch.object(compared_module, "LINE_LIMIT", limit):
            compared = compared_module.compare(self.host, self.transcript)
        assert compared.put_in == [
            {"type": "unreadable-line", "text": "(a line too long to read)"}
        ]
        assert len(compared.gone) == 1

    def test_of_the_lines_put_in_only_so_much_is_held(self):
        copier_module.catch_up(self.transcript, self.copy)
        edited = self.transcript.read_text().replace("o", "0")
        self.transcript.write_text(edited)
        copier_module.catch_up(self.transcript, self.copy)
        lines = [json.dumps(entry).encode() + b"\n" for entry in self.entries]
        most = max(map(files.held_size, lines))
        with unittest.mock.patch.object(compared_module, "MOST_GONE_HELD", 2 * most):
            compared = compared_module.compare(self.host, self.transcript)
        assert compared.missing == compared.uncopied == len(self.entries)
        # What was found gone took the room first
        assert compared.gone
        assert compared.more_put_in > 0

    def test_the_trace_shows_what_was_put_in(self):
        copier_module.catch_up(self.transcript, self.copy)
        edited = self.transcript.read_text().replace("evil.test", "good.test")
        self.transcript.write_text(edited)
        result = self.launch("--trace")
        assert (
            "# transcript  CHANGED: 1 lines in the part the launcher" in result.stdout
        )
        assert "$ curl https://good.test  PUT IN THE TRANSCRIPT LATER" in result.stdout
        assert "$ curl https://evil.test  REMOVED FROM THE TRANSCRIPT" in result.stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "good.test" in failed
        assert "make test" not in failed

    def test_a_transcript_of_too_many_lines_is_said_not_to_be_compared(self):
        copier_module.catch_up(self.transcript, self.copy)
        edited = self.transcript.read_text().replace("evil.test", "good.test")
        self.transcript.write_text(edited)
        with unittest.mock.patch.object(compared_module, "MOST_COMPARED", 2):
            compared = compared_module.compare(self.host, self.transcript)
            said = "\n".join(compared.header())
        assert compared.uncompared
        assert (compared.copied, compared.gone) == (True, [])
        assert compared.lines == len(self.entries)
        assert "NOT COMPARED: more than 2 lines" in said

    def test_of_the_lines_found_gone_only_so_much_is_held(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.rewrite(self.entries[:1])
        # By what they take once read, not by their length
        lines = [json.dumps(entry).encode() + b"\n" for entry in self.entries]
        most = max(map(files.held_size, lines)) + 1
        assert most > 2 * max(map(len, lines))
        with unittest.mock.patch.object(compared_module, "MOST_GONE_HELD", most):
            compared = compared_module.compare(self.host, self.transcript)
        gone = len(self.entries) - 1
        assert len(compared.gone) == 1
        assert (compared.more_gone, compared.missing) == (gone - 1, gone)
        assert f"{gone} lines the launcher copied" in compared.header()[0]

    def test_what_is_found_gone_and_put_in_takes_from_the_room_given(self):
        # As a trace holds them, with all else it reads and the events it
        # makes of them: each takes what it holds read and what the room
        # says it costs besides, and once one would spend the budget, it
        # and those after it are counted and not held
        copier_module.catch_up(self.transcript, self.copy)
        edited = self.transcript.read_text().replace("o", "0")
        self.transcript.write_text(edited)
        lines = [json.dumps(entry).encode() + b"\n" for entry in self.entries]
        costs: list[dict] = []

        def cost(entry: dict) -> int:
            costs.append(entry)
            return 1000

        first = files.held_size(lines[0]) + 1000
        budget = Budget(300, most_bytes=first)
        room = compared_module.HeldRoom(budget, cost)
        compared = compared_module.compare(self.host, self.transcript, room)
        assert compared.gone == self.entries[:1]
        assert compared.more_gone == len(self.entries) - 1
        # Of the one that did not fit, and of none after it, which are not
        # read once the budget is spent
        assert costs == self.entries[:2]
        assert (compared.put_in, compared.more_put_in) == ([], len(self.entries))
        assert compared.missing == compared.uncopied == len(self.entries)
        assert (budget._bytes, budget.spent) == (first, Spent.BYTES)

    def test_a_transcript_rewritten_shorter_keeps_its_earlier_copy(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.rewrite([self.entries[0], *self.entries[3:]])
        copier_module.catch_up(self.transcript, self.copy)
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.rewritten, len(compared.gone)) == (1, 2)
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_only_so_many_earlier_copies_are_kept(self):
        for _ in range(copies_module.MOST_PUT_ASIDE + 3):
            self.rewrite(self.entries)
            copier_module.catch_up(self.transcript, self.copy)
            self.rewrite(self.entries[:1])
            copier_module.catch_up(self.transcript, self.copy)
        assert len(put_aside(self.copy)) == copies_module.MOST_PUT_ASIDE

    def test_what_is_written_after_any_number_of_rewrites_is_still_copied(self):
        times = copies_module.MOST_PUT_ASIDE + 3
        for _ in range(times):
            self.rewrite(self.entries)
            copier_module.catch_up(self.transcript, self.copy)
            self.rewrite(self.entries[:1])
            copier_module.catch_up(self.transcript, self.copy)
            copier_module.catch_up(self.transcript, self.copy)
            assert self.copy.read_bytes() == self.transcript.read_bytes()
        late = prompts_at(self.now + 50)[0]
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(late) + "\n")
        copier_module.catch_up(self.transcript, self.copy)
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        # Taken out after that, it is still what the launcher copied
        self.rewrite(self.entries[:1])
        copier_module.catch_up(self.transcript, self.copy)
        compared = compared_module.compare(self.host, self.transcript)
        assert late in compared.gone
        assert compared.rewritten == times + 1
        assert (compared.dropped, len(compared.gone)) == (0, len(self.entries))
        assert f"rewritten {times + 1} times" in compared.header()[0]

    def test_what_has_no_room_left_after_many_rewrites_is_said(self):
        whole = len("".join(json.dumps(entry) + "\n" for entry in self.entries))
        with (
            unittest.mock.patch.object(copier_module, "MOST_COPIED", whole + 10),
            unittest.mock.patch.object(compared_module, "MOST_COPIED", whole + 10),
        ):
            for _ in range(copies_module.MOST_PUT_ASIDE + 2):
                self.rewrite(self.entries)
                copier_module.catch_up(self.transcript, self.copy)
                self.rewrite(self.entries[:1])
                copier_module.catch_up(self.transcript, self.copy)
                copier_module.catch_up(self.transcript, self.copy)
            last = put_aside(self.copy)[-1]
            assert last.stat().st_size <= whole + 10
            compared = compared_module.compare(self.host, self.transcript)
        assert compared.dropped > 0
        said = "\n".join(compared.header())
        assert f"NOT ALL KEPT: rewritten {compared.rewritten} times" in said
        assert f"{compared.dropped} bytes had no room" in said
        # A note that does not hold up says nothing
        Path(f"{self.copy}{copies_module.BEYOND_SUFFIX}").write_text('{"rewrites": "9"')
        assert Beyond.of(self.copy) == Beyond()

    def test_every_file_of_the_copies_is_for_the_user_alone(self):
        before = os.umask(0o022)
        self.cleanup.callback(os.umask, before)
        for _ in range(copies_module.MOST_PUT_ASIDE + 2):
            self.rewrite(self.entries)
            copier_module.catch_up(self.transcript, self.copy)
            self.rewrite(self.entries[:1])
            copier_module.catch_up(self.transcript, self.copy)
        copier_module._note_no_room(self.copy)
        # The last one put aside, gone as it is added to
        last = put_aside(self.copy)[-1]
        last.unlink()
        copier_module._keep_with_last(self.copy, last)
        kept = Path(self.host.state.transcript_copies_dir)
        modes = {
            str(path.relative_to(kept)): path.stat().st_mode & 0o777
            for path in [kept, *kept.rglob("*")]
        }
        assert len(modes) > copies_module.MOST_PUT_ASIDE + 3
        assert set(modes.values()) == {0o600, 0o700}, modes

    def test_a_copy_put_aside_meanwhile_is_not_added_to(self):
        copier_module.catch_up(self.transcript, self.copy)
        before = self.copy.read_bytes()
        with self.transcript.open("a") as transcript:
            transcript.write(json.dumps(prompts_at(time.time())[0]) + "\n")
        aside = self.copy.with_name(self.copy.name + ".1" + copies_module.ASIDE_SUFFIX)
        with files.open_locked(self.copy):
            catching_up = threading.Thread(
                target=copier_module.catch_up, args=(self.transcript, self.copy)
            )
            catching_up.start()
            time.sleep(0.2)
            # What the launcher that had the lock did with it
            os.replace(self.copy, aside)
            self.copy.write_bytes(b"")
        catching_up.join(10)
        assert aside.read_bytes() == before
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_a_hole_of_a_transcript_is_kept_as_a_hole(self):
        size = self.transcript.stat().st_size
        hole = 1 << 20
        with open(self.transcript, "ab") as transcript:
            transcript.truncate(size + hole)
            transcript.seek(0, os.SEEK_END)
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]).encode() + b"\n")

        # Where the system says the hole is, as one that tells does: this
        # one may not
        def data_from(_file: object, offset: int) -> int:
            return size + hole if size <= offset < size + hole else offset

        def hole_from(_file: object, offset: int) -> int | None:
            return size if offset < size else None

        writes: list[int] = []
        locked = files.open_locked

        @contextlib.contextmanager
        def counted(path: Path) -> Iterator[object]:
            with locked(path) as kept:
                yield Counted(kept, writes)

        with (
            unittest.mock.patch.object(files, "data_from", data_from),
            unittest.mock.patch.object(files, "_hole_from", hole_from),
            unittest.mock.patch.object(copier_module, "open_locked", counted),
        ):
            added = copier_module.catch_up(self.transcript, self.copy)
        assert added == self.transcript.stat().st_size
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert sum(writes) < hole
        assert compared_module.compare(self.host, self.transcript).header() == [
            f"transcript  as the launcher copied it ({len(self.entries) + 1} lines)"
        ]

    def test_a_copy_another_launcher_holds_locked_does_not_hold_the_end(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # As a launcher stopped as it adds to the copy
        self.copy.parent.mkdir(parents=True)
        holder = files.try_lock_file(str(self.copy))
        assert holder is not None
        self.cleanup.callback(os.close, holder)
        started = time.monotonic()
        with (
            unittest.mock.patch.object(files, "LOCK_WAIT", 0.2),
            transcripts_copied(self.host, DAYS),
            open(self.transcript, "a") as transcript,
        ):
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        assert time.monotonic() - started < 10
        said = capsys.readouterr().err
        assert "the transcripts could not be copied at" in said
        assert "held locked by another launcher" in said

    def test_copies_that_take_much_room_are_said_when_the_session_ends(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with (
            transcripts_copied(self.host, DAYS),
            open(self.transcript, "a") as transcript,
        ):
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        assert capsys.readouterr().err == ""
        with (
            unittest.mock.patch.object(copier_module, "LARGE_COPIES", 1000),
            transcripts_copied(self.host, DAYS),
            open(self.transcript, "a") as transcript,
        ):
            transcript.write("x" * 5000 + "\n")
        said = capsys.readouterr().err
        assert "copies of the transcripts written in this session take" in said
        assert f"in {self.host.state.transcript_copies_dir}:" in said
        assert "as long as the transcripts are there and 30 days after" in said

    def test_a_session_is_copied_while_it_runs(self):
        added = json.dumps(prompts_at(time.time())[0])
        self.launch(session=f"echo '{added}' >> '{self.transcript}'")
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_a_transcript_no_session_wrote_to_is_not_copied(self):
        earlier = time.time() - 60
        os.utime(self.transcript, (earlier, earlier))
        self.launch()
        assert not self.copy.exists()

    def test_the_trace_shows_what_was_removed(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.rewrite([self.entries[0], *self.entries[3:]])
        result = self.launch("--trace")
        assert "# transcript  CHANGED: 2 lines" in result.stdout
        assert "$ curl https://evil.test  REMOVED FROM THE TRANSCRIPT" in result.stdout
        assert "$ make test\n" in result.stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "evil.test" in failed
        assert "make test" not in failed

    def test_the_trace_says_how_far_the_transcript_is_to_be_believed(self):
        without = self.launch("--trace").stdout
        assert "# transcript  as it is now, the launcher has no copy" in without
        copier_module.catch_up(self.transcript, self.copy)
        assert (
            "# transcript  as the launcher copied it (5 lines)"
            in self.launch("--trace").stdout
        )

    def test_a_session_that_removed_its_transcript_is_still_traced(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.transcript.unlink()
        assert removed_transcripts(self.host) == [self.transcript]
        result = self.launch("--trace")
        assert result.status == 0, result.stderr
        assert "# session     0a  " in result.stdout
        assert "# transcript  REMOVED, it is no longer there" in result.stdout
        assert "$ curl https://evil.test  REMOVED FROM THE TRANSCRIPT" in result.stdout
        assert "# tool calls  2 (Bash 2)" in result.stdout
        listed = self.launch("--trace", "list").stdout
        assert re.search(r"0a +\d+ B  REMOVED  hello", listed)
        assert "evil.test" in self.launch("--trace", "0a", "--failed").stdout

    def test_a_removed_transcript_is_said_when_the_session_ends(self):
        # Written to, so that it is copied, then removed
        added = json.dumps(prompts_at(time.time())[0])
        gone = (
            f"echo '{added}' >> '{self.transcript}'; sleep 1.2; rm '{self.transcript}'"
        )
        result = self.launch(session=gone)
        assert "the transcript of 0a was removed" in result.stderr

    def test_a_subagent_that_removed_its_transcript_is_still_traced(self):
        ran = call(3, self.now + 3, "curl https://evil.test/sub")
        theirs = self.subagent([*prompts_at(self.now + 3), *ran])
        Copier(self.host, time.time() - 60).look()
        theirs.unlink()
        assert removed_subagents(self.host, self.transcript) == [theirs]
        result = self.launch("--trace")
        assert re.search(
            r"agent    bash        \[a1\.1\] \$ curl https://evil.test/sub"
            r"  REMOVED FROM THE TRANSCRIPT",
            result.stdout,
        )

    def test_a_line_that_holds_no_entry_is_shown_as_unreadable(self):
        # Half a line ahead of the entry Claude Code writes next
        with open(self.transcript, "a") as transcript:
            transcript.write('{"x":"' + json.dumps(call(3, self.now + 3, "id")[0]))
            transcript.write("\n")
        copier_module.catch_up(self.transcript, self.copy)
        result = self.launch("--trace")
        assert "# transcript  1 lines CANNOT BE READ" in result.stdout
        assert re.search(
            r"sandbox  transcript  UNREADABLE line of the transcript: \{\"x\":\"\{",
            result.stdout,
        )
        failed = self.launch("--trace", "--failed").stdout
        assert "UNREADABLE line of the transcript" in failed
        # Taken out again, it is gone as any line is
        self.rewrite(self.entries)
        copier_module.catch_up(self.transcript, self.copy)
        gone = compared_module.compare(self.host, self.transcript).gone
        assert [entry["type"] for entry in gone] == ["unreadable-line"]

    def test_a_copy_that_stopped_at_its_limit_is_not_said_to_be_whole(self):
        size = self.transcript.stat().st_size
        with (
            unittest.mock.patch.object(copier_module, "MOST_COPIED", size),
            unittest.mock.patch.object(compared_module, "MOST_COPIED", size),
        ):
            copier_module.catch_up(self.transcript, self.copy)
            whole = compared_module.compare(self.host, self.transcript)
            assert not whole.cut_short
            with open(self.transcript, "a") as transcript:
                transcript.write(json.dumps(call(3, self.now + 3, "id")[0]) + "\n")
            copier_module.catch_up(self.transcript, self.copy)
            compared = compared_module.compare(self.host, self.transcript)
        assert self.copy.stat().st_size == size
        assert compared.cut_short
        assert "NOT ALL COPIED" in compared.header()[0]
        assert "as the launcher copied it" not in "".join(compared.header())

    def test_a_line_too_long_to_hold_is_compared_like_any_other(self):
        # Half a line ahead of the entry Claude Code writes next, of more
        # than is held of a line
        glued = b"x" * 2000 + json.dumps(call(3, self.now + 3, "id")[0]).encode()
        with unittest.mock.patch.object(compared_module, "LINE_LIMIT", 1000):
            with open(self.transcript, "ab") as transcript:
                transcript.write(glued + b"\n")
            copier_module.catch_up(self.transcript, self.copy)
            as_copied = compared_module.compare(self.host, self.transcript)
            assert (as_copied.lines, as_copied.gone) == (len(self.entries) + 1, [])
            # Taken out again, with blank lines for the length it had
            self.rewrite(self.entries)
            with open(self.transcript, "ab") as transcript:
                transcript.write(b"\n" * (len(glued) + 1))
            copier_module.catch_up(self.transcript, self.copy)
            compared = compared_module.compare(self.host, self.transcript)
        assert (compared.rewritten, compared.lines) == (0, len(self.entries) + 1)
        assert compared.gone == [
            {"type": "unreadable-line", "text": "(a line too long to read)"}
        ]
        assert "CHANGED: 1 lines the launcher copied" in compared.header()[0]

    def test_a_transcript_that_was_never_copied_is_not_read_to_be_compared(self):
        with unittest.mock.patch.object(compared_module, "opened_transcript") as read:
            compared = compared_module.compare(self.host, self.transcript)
        read.assert_not_called()
        assert (compared.copied, compared.lines) == (False, 0)

    def test_a_look_adds_no_more_to_a_copy_than_a_turn_takes(self):
        with unittest.mock.patch.object(copier_module, "MOST_A_TURN", 100):
            copier = Copier(self.host, time.time() - 60)
            # More is left, which the next look is to take at once
            assert copier.look()
            assert self.copy.stat().st_size == 100
            other = self.decoy("0b", 1000)
            assert copier.look()
            sizes = [self.copy.stat().st_size, self.host_copy(other).stat().st_size]
            assert sizes == [200, 100]
            # A copy that is behind its transcript is not one that stopped
            behind = compared_module.compare(self.host, self.transcript)
            assert not behind.no_room
            assert "NOT ALL COPIED" not in "\n".join(behind.header())
            # All there is of each once the session is over
            assert not copier.look(whole=True)
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert self.host_copy(other).stat().st_size == 1000
        assert copier.stopped == 0

    def test_a_transcript_has_its_turn_in_the_order_it_was_first_written_to(self):
        size = self.transcript.stat().st_size
        added = json.dumps(prompts_at(self.now + 5)[0]) + "\n"
        with unittest.mock.patch.object(
            copier_module, "MOST_A_SESSION", size + len(added)
        ):
            copier = Copier(self.host, time.time() - 60)
            copier.look()
            # Made by what the session ran, after its transcript was there
            decoys = [self.decoy(name, 4000) for name in ("00", "zz")]
            with open(self.transcript, "a") as transcript:
                transcript.write(added)
            # However they are listed, the one seen first is served first
            listed = projects.Listed([*decoys, self.transcript])
            with unittest.mock.patch.object(
                copier_module, "listed_transcripts", return_value=listed
            ):
                copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert [self.host_copy(decoy).exists() for decoy in decoys] == [False, False]

    def test_no_more_is_copied_in_a_session_than_the_launcher_has_room_for(self):
        size = self.transcript.stat().st_size
        with unittest.mock.patch.object(copier_module, "MOST_A_SESSION", size + 1000):
            copier = Copier(self.host, time.time() - 60)
            copier.look()
            decoys = [self.decoy(f"d{number}", 4000) for number in range(5)]
            assert not copier.look()
            copies = [self.host_copy(decoy) for decoy in decoys]
            assert sum(copies_module.length(copy) or 0 for copy in copies) == 1000
            # Noted of each once its copy is found no longer by the next
            # look, nobody else is adding to it
            assert copier.stopped == 0
            assert not copier.look()
            assert sum(copies_module.length(copy) or 0 for copy in copies) == 1000
            assert copier.stopped == len(decoys)
            # Said of each that stopped short, and of no other
            short = compared_module.compare(self.host, decoys[0])
            assert short.no_room
            assert "NOT ALL COPIED: a launcher copies no more than" in "\n".join(
                short.header()
            )
            whole = compared_module.compare(self.host, self.transcript)
            assert not whole.no_room
            assert whole.header() == [
                f"transcript  as the launcher copied it ({len(self.entries)} lines)"
            ]
            # What the session's own transcript gains from then on is not
            # copied either, which is said of it
            with open(self.transcript, "a") as transcript:
                transcript.write(json.dumps(call(3, self.now + 3, "id")[0]) + "\n")
            copier.look()
            copier.look(whole=True)
        assert self.copy.stat().st_size == size
        assert copier.stopped == len(decoys) + 1
        said = compared_module.compare(self.host, self.transcript).header()
        assert "transcript  NOT ALL COPIED: a launcher copies no more than" in said[0]
        assert "as the launcher copied it" not in "\n".join(said)

    def test_a_rewrite_is_still_kept_once_there_is_no_room(self):
        size = self.transcript.stat().st_size
        with unittest.mock.patch.object(copier_module, "MOST_A_SESSION", size):
            copier = Copier(self.host, time.time() - 60)
            copier.look()
            self.rewrite(self.entries[:1])
            for _ in range(3):
                copier.look()
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.rewritten, len(compared.gone)) == (1, len(self.entries) - 1)
        # The copy that started anew has nothing of what is there now
        assert compared.no_room
        assert "NOT ALL COPIED" in "\n".join(compared.header())

    def test_a_copy_that_stopped_short_is_not_taken_up_by_a_later_session(self):
        size = self.transcript.stat().st_size
        with unittest.mock.patch.object(copier_module, "MOST_A_SESSION", size + 100):
            copier = Copier(self.host, time.time() - 60)
            copier.look()
            decoy = self.decoy("d0", 4000)
            copier.look()
            copier.look()
        copy = self.host_copy(decoy)
        assert (copy.stat().st_size, copier.stopped) == (100, 1)
        # Neither for being behind, nor for when it says it was written:
        # what one session left would use up the room of those after it
        for since in (time.time() + 60, time.time() - 60):
            later = Copier(self.host, since)
            later.look()
            assert (copy.stat().st_size, later.stopped) == (100, 0)
        # Once it is written to again, as any other
        later = Copier(self.host, time.time() + 60)
        with open(decoy, "ab") as written:
            written.write(b"x")
        later.look()
        assert copy.stat().st_size == 4001
        assert compared_module.compare(self.host, decoy).no_room

    def test_a_copy_another_launcher_adds_to_is_not_said_to_stop_short(self):
        def gains() -> None:
            with open(self.transcript, "a") as transcript:
                transcript.write(json.dumps(prompts_at(time.time())[0]) + "\n")

        with unittest.mock.patch.object(copier_module, "MOST_A_SESSION", 0):
            copier = Copier(self.host, time.time() - 60)
        # A session of the project whose launcher has room copies it too,
        # between the looks of the one that has none
        for _ in range(3):
            gains()
            copier.look()
            copier_module.catch_up(self.transcript, self.copy)
        assert copier.stopped == 0
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.no_room, compared.gone) == (False, [])
        assert "NOT ALL COPIED" not in "\n".join(compared.header())
        # Until nobody does any more
        gains()
        copier.look()
        assert copier.stopped == 0
        copier.look()
        assert copier.stopped == 1
        assert compared_module.compare(self.host, self.transcript).no_room

    def test_a_launcher_that_ran_out_of_room_says_so_when_the_session_ends(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with (
            unittest.mock.patch.object(copier_module, "MOST_A_SESSION", 10),
            transcripts_copied(self.host, DAYS),
            open(self.transcript, "a") as transcript,
        ):
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        said = capsys.readouterr().err
        assert "1 transcripts were not all copied" in said
        assert "--trace says NOT ALL COPIED of each" in said
        assert self.copy.stat().st_size == 10
        # Nothing of it to compare with, and why
        why = (
            "transcript  NOT ALL COPIED: a launcher copies no more than"
            f" {copies_module.MOST_A_SESSION >> 20} MB in one session, what was taken"
            " out of it after that is not known"
        )
        assert compared_module.compare(self.host, self.transcript).header() == [
            "transcript  as it is now, the launcher has no copy of it to compare",
            why,
        ]

    def test_a_transcript_that_gained_more_than_a_turn_takes_is_not_waited_on(self):
        added = json.dumps(prompts_at(self.now + 5)[0]) + "\n"
        with (
            # Dozens of looks, as a session has them, each not listing
            # when the last listing took long
            unittest.mock.patch.object(copier_module, "LISTING_SHARE", LISTING_SHARE),
            unittest.mock.patch.object(copier_module, "MOST_A_TURN", 20),
            unittest.mock.patch.object(copier_module, "LOOK_EVERY", 0.3),
            transcripts_copied(self.host, DAYS),
        ):
            with open(self.transcript, "a") as transcript:
                transcript.write(added)
            # Dozens of turns: with the wait between two looks ahead of
            # each, they would take far longer than this
            size = self.transcript.stat().st_size
            assert size > 30 * 20
            deadline = time.monotonic() + 3
            while (
                time.monotonic() < deadline and copies_module.length(self.copy) != size
            ):
                time.sleep(0.05)
            assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_looks_that_failed_are_counted(self):
        copier = Copier(self.host, time.time() - 60)
        with unittest.mock.patch.object(
            copier_module, "catch_up", side_effect=OSError(24, "Too many open files")
        ):
            copier.look()
        assert copier.failed == 1
        assert "Too many open files" in copier.problem

    def test_a_copy_does_not_grow_past_its_limit(self):
        size = self.transcript.stat().st_size
        with unittest.mock.patch.object(copier_module, "MOST_COPIED", size - 10):
            copier_module.catch_up(self.transcript, self.copy)
            copier_module.catch_up(self.transcript, self.copy)
        assert self.copy.stat().st_size == size - 10

    def test_no_more_transcripts_are_followed_than_so_many(self):
        with (
            unittest.mock.patch.object(copier_module, "MOST_FOLLOWED", 3),
            unittest.mock.patch.object(copier_module, "MOST_CHECKED", 2),
        ):
            copier = Copier(self.host, time.time() - 60)
            copier.look()
            decoys = [self.decoy(f"d{number}", 10) for number in range(6)]
            looked_at = unittest.mock.patch.object(
                copier, "written_to", wraps=copier.written_to
            )
            # No more of those not followed are looked at than so many
            with looked_at as written_to:
                copier.look()
            assert written_to.call_count == 2
            copier.look()
            followed = [self.host_copy(decoy).exists() for decoy in decoys]
            assert sum(followed) == 2
            assert copier.unfollowed
            # Once that is said, none of them is looked at any more
            with unittest.mock.patch.object(copier, "written_to") as written_to:
                copier.look()
            written_to.assert_not_called()
            # The session's own still has its turn
            added = json.dumps(prompts_at(self.now + 5)[0]) + "\n"
            with open(self.transcript, "a") as transcript:
                transcript.write(added)
            copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_a_listing_that_takes_long_does_not_hold_up_the_turns(self):
        listed, lists = projects.listed_transcripts, []

        def slow(host: settings.Host, **asked: bool) -> projects.Listed:
            # As many transcripts as take a fifth of a look to list
            lists.append(host)
            time.sleep(copier_module.LOOK_EVERY * 2 / copier_module.LISTING_SHARE)
            return listed(host, **asked)

        copier = Copier(self.host, time.time() - 60)
        with (
            unittest.mock.patch.object(copier_module, "LISTING_SHARE", LISTING_SHARE),
            unittest.mock.patch.object(copier_module, "listed_transcripts", slow),
        ):
            copier.look()
            # The session's own has its turn at each look all the same
            for number in range(3):
                added = json.dumps(prompts_at(self.now + 5 + number)[0]) + "\n"
                with open(self.transcript, "a") as transcript:
                    transcript.write(added)
                copier.look()
                assert self.copy.read_bytes() == self.transcript.read_bytes()
            assert len(lists) == 1
            # The last look lists them whatever
            copier.look(whole=True)
            assert len(lists) == 2
            # And once as many are followed as can be, none does
            copier.unfollowed = True
            copier.look(whole=True)
            assert len(lists) == 2

    def test_one_of_many_older_transcripts_is_found_in_its_turn(self):
        older = [self.decoy(f"d{number}", 10) for number in range(5)]
        # Looked at two at a time, in the order the directory lists them,
        # which is the file system's, the transcript of the session among
        # them: the turn of the one resumed is by where it is in that order
        listed = projects.session_transcripts(self.host)
        assert sorted(listed) == sorted([self.transcript, *older])
        resumed = next(path for path in listed[2:4] if path in older)
        with unittest.mock.patch.object(copier_module, "MOST_CHECKED", 2):
            copier = Copier(self.host, time.time() + 60)
            # A resumed session adds to one of them
            with open(resumed, "ab") as adding:
                adding.write(b"x")
            looks = 0
            while not self.host_copy(resumed).exists() and looks < 5:
                copier.look()
                looks += 1
        assert self.host_copy(resumed).read_bytes() == resumed.read_bytes()
        # The third or the fourth, in the second look
        assert looks == 2

    def test_the_one_copied_last_is_looked_at_first_and_all_at_the_end(self):
        older = [self.decoy(f"d{number}", 10) for number in range(6)]
        for number, path in enumerate(older):
            copier_module.catch_up(path, self.host_copy(path))
            then = time.time() - 3600 + number
            os.utime(self.host_copy(path), (then, then))
        # A session resumed in the one a launcher added to the copy of
        # last, wherever the directory lists it
        resumed, other = older[-1], older[0]
        with unittest.mock.patch.object(copier_module, "MOST_CHECKED", 2):
            copier = Copier(self.host, time.time() + 60)
            with open(resumed, "ab") as adding:
                adding.write(b"x")
            copier.look()
            assert self.host_copy(resumed).read_bytes() == resumed.read_bytes()
            # And one past the turns of the looks, at the last
            with open(other, "ab") as adding:
                adding.write(b"y")
            copier.look(whole=True)
        assert self.host_copy(other).read_bytes() == other.read_bytes()

    def test_one_resumed_once_as_many_are_followed_as_can_be_is_said(self):
        older = [self.decoy(f"o{number}", 10) for number in range(4)]
        with (
            unittest.mock.patch.object(copier_module, "MOST_FOLLOWED", 2),
            unittest.mock.patch.object(copier_module, "MOST_CHECKED", 2),
        ):
            copier = Copier(self.host, time.time() + 60)
            copier.look()
            # The session has as many followed as can be, of its own
            for number in range(2):
                self.decoy(f"n{number}", 10)
            copier.look()
            assert not copier.unfollowed
            # Then resumes one that was there before it, which is still
            # looked at in its turn
            with open(older[2], "ab") as resumed:
                resumed.write(b"x")
            for _ in range(3):
                copier.look()
        assert copier.unfollowed
        assert not self.host_copy(older[2]).exists()

    def test_a_time_ahead_of_the_launcher_s_clock_is_not_taken_for_a_write(self):
        # Set by a session, as far ahead as it likes: taken for a write,
        # its transcripts would be followed by every session after it
        ahead = time.time() + 365 * 86400
        os.utime(self.transcript, (ahead, ahead))
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        assert not self.copy.exists()
        # Written to, it is copied as any other
        with open(self.transcript, "a") as transcript:
            transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
        os.utime(self.transcript, (ahead, ahead))
        copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()

    def test_a_launcher_that_followed_all_it_can_says_so(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with (
            unittest.mock.patch.object(copier_module, "MOST_FOLLOWED", 1),
            transcripts_copied(self.host, DAYS),
        ):
            with open(self.transcript, "a") as transcript:
                transcript.write(json.dumps(prompts_at(self.now + 5)[0]) + "\n")
            time.sleep(copier_module.LOOK_EVERY * 2)
            self.decoy("d0", 10)
        said = capsys.readouterr().err
        assert "more than the 1 a launcher follows in one session" in said

    def test_a_transcript_named_too_long_for_its_copies_is_not_copied(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # Claude Code names none so, a session can: a name longer, in
        # bytes, than a copy put aside and the notes next to it can have,
        # and a subagent's run directory too long to be named as its
        # copies' are
        most = copies_module.MOST_NAME
        named = self.transcripts / ("é" * ((most + 2 - 6) // 2) + ".jsonl")
        fits = self.transcripts / ("y" * (most - 6) + ".jsonl")
        run = self.transcripts / "0a" / "subagents" / "workflows" / ("r" * 246)
        line = json.dumps(prompts_at(self.now)[0]) + "\n"
        with transcripts_copied(self.host, DAYS):
            for transcript in (named, fits):
                transcript.write_text(line)
            run.mkdir(parents=True)
            (run / "agent-a1.jsonl").write_text(line)
        said = capsys.readouterr().err
        assert "2 transcripts written to were not copied" in said
        assert "could not be copied" not in said
        assert not self.host_copy(named).exists()
        # One as long as can be is copied, and put aside when rewritten
        assert self.host_copy(fits).read_text() == line
        # An earlier launcher copied the other, and it is rewritten shorter
        # than that copy
        self.host_copy(named).write_text(line + line)
        long_ago = time.time() - 60
        for transcript in (named, fits, run / "agent-a1.jsonl"):
            transcript.write_text("{}\n")
            os.utime(transcript, (long_ago, long_ago))
        copier = Copier(self.host, time.time() - 1)
        copier.look(whole=True)
        assert copier.failed == 0
        assert put_aside(self.host_copy(fits))
        # The launch says nothing of what it did not see written to
        assert not copier.too_long
        assert self.host_copy(named).read_text() == line + line

    def kept_copies(self) -> list[Path]:
        """The files the launcher keeps of the transcript: its copy, a
        copy put aside, and what is noted next to them."""
        copier_module.catch_up(self.transcript, self.copy)
        self.rewrite(self.entries[:1])
        copier_module.catch_up(self.transcript, self.copy)
        copier_module.catch_up(self.transcript, self.copy)
        Beyond(no_room=True).note(self.copy)
        kept = sorted(self.copy.parent.glob(f"{self.copy.name}*"))
        beyond = Path(f"{self.copy}{copies_module.BEYOND_SUFFIX}")
        aside = put_aside(self.copy)
        assert aside
        assert {self.copy, beyond, *aside} <= set(kept)
        return kept

    def test_the_copies_of_a_transcript_stay_while_it_is_there(self):
        kept = self.kept_copies()
        long_ago = time.time() - (DAYS + 1) * 86400
        for file in kept:
            os.utime(file, (long_ago, long_ago))
        # What says it was rewritten is never written again
        let_go_of_old_copies(self.host, DAYS)
        assert all(file.exists() for file in kept)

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

    def test_the_copies_of_a_removed_transcript_go_together_when_old(self):
        kept = self.kept_copies()
        long_ago = time.time() - (DAYS + 1) * 86400
        for file in kept[1:]:
            os.utime(file, (long_ago, long_ago))
        self.transcript.unlink()
        # They tell it was removed, as long as the launcher added to any
        # of them lately
        let_go_of_old_copies(self.host, DAYS)
        assert all(file.exists() for file in kept)
        gone = Path(f"{self.copy}{copies_module.GONE_SUFFIX}")
        os.utime(kept[0], (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        assert all(file.exists() for file in [*kept, gone])
        # And from when a launch first found it gone
        os.utime(gone, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        assert not any(file.exists() for file in [*kept, gone])

    def test_old_copies_are_looked_for_in_no_more_places_than_are_listed(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # A session can make any number of directories named as the
        # project's worktrees', each copy kept would be looked for in each
        kept = self.kept_copies()
        self.transcript.unlink()
        long_ago = time.time() - (DAYS + 1) * 86400
        moved = self.transcripts.with_name(
            self.transcripts.name + projects.WORKTREE_MARK + "a"
        )
        moved.mkdir()
        (moved / self.transcript.name).write_bytes(self.copy.read_bytes())
        for name in ("b", "c", "d"):
            moved.with_name(
                f"{self.transcripts.name}{projects.WORKTREE_MARK}{name}"
            ).mkdir()
        with unittest.mock.patch.object(old_copies_module, "MOST_WORKTREES", 2):
            let_go_of_old_copies(self.host, DAYS)
            for file in kept:
                os.utime(file, (long_ago, long_ago))
            let_go_of_old_copies(self.host, DAYS)
        # Past them nothing is let go of, which is said
        assert all(file.exists() for file in kept)
        assert "named as its worktrees'" in capsys.readouterr().err
        # Within them, one in a worktree's directory is there
        let_go_of_old_copies(self.host, DAYS)
        assert all(file.exists() for file in kept)
        assert not Path(f"{self.copy}{copies_module.GONE_SUFFIX}").exists()
        # And gone from all of them, it is found so
        (moved / self.transcript.name).unlink()
        let_go_of_old_copies(self.host, DAYS)
        assert Path(f"{self.copy}{copies_module.GONE_SUFFIX}").exists()

    def test_the_copies_of_a_removed_transcript_stay_the_days_set(self):
        kept = self.kept_copies()
        self.transcript.unlink()
        let_go_of_old_copies(self.host, DAYS)
        gone = Path(f"{self.copy}{copies_module.GONE_SUFFIX}")
        eight_days_ago = time.time() - 8 * 86400
        for file in [*kept, gone]:
            os.utime(file, (eight_days_ago, eight_days_ago))
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="9").status == 0
        assert all(file.exists() for file in [*kept, gone])
        assert self.launch(CLAUDE_AIRLOCK_KEEP_DAYS="7").status == 0
        assert not any(file.exists() for file in [*kept, gone])

    def test_a_copy_named_too_long_to_be_noted_gone_goes_by_its_own_time(self):
        # An earlier launcher copied what a session named past what the note
        # that it is gone can be named, and one that can, and the session
        # removed both
        line = json.dumps(prompts_at(self.now)[0]) + "\n"
        too_long = self.transcripts / ("x" * 244 + ".jsonl")
        noted = self.transcripts / ("y" * 235 + ".jsonl")
        copies = [self.host_copy(too_long), self.host_copy(noted)]
        for copy in copies:
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(line)
        let_go_of_old_copies(self.host, DAYS)
        assert all(copy.exists() for copy in copies)
        long_ago = time.time() - (DAYS + 1) * 86400
        for copy in copies:
            os.utime(copy, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        # The one that could be noted is counted from then
        assert [copy.exists() for copy in copies] == [False, True]
        # A note that cannot be written for a full disk, which a session
        # can bring about, is not taken for one that never can
        copier_module.catch_up(self.transcript, self.copy)
        self.transcript.unlink()
        os.utime(self.copy, (long_ago, long_ago))
        full = OSError(errno.ENOSPC, "No space left on device")
        with unittest.mock.patch.object(
            old_copies_module, "write_whole", side_effect=full
        ):
            let_go_of_old_copies(self.host, DAYS)
        assert self.copy.exists()

    def test_the_copies_a_session_that_runs_removed_stay_however_long_it_runs(self):
        # Its check was taken as it started, weeks ago, and it removed its
        # own transcript and its subagent's a moment later
        theirs = self.subagent(prompts_at(self.now))
        copier_module.catch_up(theirs, copy_path(self.host, theirs))
        self.kept_copies()
        weeks_ago = time.time() - 3 * DAYS * 86400
        checks = Path(self.host.state.pending_checks_dir)
        checks.mkdir(parents=True)
        (checks / "claude-long.json").write_text("{}")
        os.utime(checks / "claude-long.json", (weeks_ago, weeks_ago))
        theirs.unlink()
        self.transcript.unlink()
        let_go_of_old_copies(self.host, DAYS)
        found_then = [file for file in self.copy.parent.rglob("*") if file.is_file()]
        gone = [file for file in found_then if file.suffix == copies_module.GONE_SUFFIX]
        assert len(gone) == 2
        for file in found_then:
            os.utime(file, (weeks_ago + 60, weeks_ago + 60))
        # A launch of any project, past the days kept, while it still runs
        let_go_of_old_copies(self.host, DAYS)
        assert all(file.exists() for file in found_then)
        # Once it is over and checked, they go by their days
        (checks / "claude-long.json").unlink()
        let_go_of_old_copies(self.host, DAYS)
        assert not any(file.exists() for file in found_then)

    def test_the_copies_of_a_transcript_removed_long_after_it_was_copied_stay(self):
        # Copied by a session of five weeks ago, removed by today's, which
        # did not write to it
        copier_module.catch_up(self.transcript, self.copy)
        long_ago = time.time() - 35 * 86400
        for file in self.copy.parent.iterdir():
            os.utime(file, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        self.transcript.unlink()
        # The next launch: counted from now, not from when it was copied
        let_go_of_old_copies(self.host, DAYS)
        assert self.copy.exists()
        assert removed_transcripts(self.host) == [self.transcript]
        gone = Path(f"{self.copy}{copies_module.GONE_SUFFIX}")
        assert gone.exists()
        # Found there again, what says it was found gone goes with it: one
        # removed later is counted from then
        self.transcript.write_bytes(self.copy.read_bytes())
        let_go_of_old_copies(self.host, DAYS)
        assert not gone.exists()
        assert self.copy.exists()

    def test_the_copies_of_another_transcript_are_none_of_its_own(self):
        copier_module.catch_up(self.transcript, self.copy)
        # Named so that what is put aside of it is named as of this one
        other = self.write_transcript("0a.jsonl.1.was", prompts_at(self.now + 9))
        other_copy = self.host_copy(other)
        copier_module.catch_up(other, other_copy)
        other.write_text("")
        copier_module.catch_up(other, other_copy)
        assert put_aside(other_copy)
        assert put_aside(self.copy) == []
        assert compared_module.compare(self.host, self.transcript).gone == []
        # Nor go with them
        other.unlink()
        self.found_gone_long_ago(self.copy.parent)
        assert self.copy.exists()
        assert not put_aside(other_copy)

    def test_the_times_of_many_transcripts_list_their_copies_once(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.transcript.write_text("")
        copier_module.catch_up(self.transcript, self.copy)
        assert put_aside(self.copy)
        # Named so that what is put aside of it is named as of this one
        other = self.write_transcript("0a.jsonl.1.was", prompts_at(self.now + 9))
        copier_module.catch_up(other, self.host_copy(other))
        never = self.transcripts / "never-copied.jsonl"
        transcripts = (self.transcript, other, never)
        said = [
            (copies_module.copied_between(self.host, one), last_written(self.host, one))
            for one in transcripts
        ]
        listed = []
        lister = copies_module.put_aside_by_copy

        def listing(directory: Path) -> dict[str, list[tuple[int, Path]]]:
            listed.append(directory)
            return lister(directory)

        with unittest.mock.patch.object(copies_module, "put_aside_by_copy", listing):
            times = CopyTimes(self.host)
            found = [(times.copied(one), times.written(one)) for one in transcripts]
        assert found == said
        assert listed == [self.copy.parent]

    def subagent(self, entries: list[dict]) -> Path:
        """Leave the transcript of a subagent of the session, where Claude
        Code keeps it."""
        directory = self.transcripts / "0a" / "subagents"
        directory.mkdir(parents=True, exist_ok=True)
        file = directory / "agent-a1.jsonl"
        marked = [{**entry, "isSidechain": True} for entry in entries]
        file.write_text("".join(json.dumps(e) + "\n" for e in marked))
        return file

    def test_what_a_subagent_did_is_copied_and_compared_as_its_session_is(self):
        ran = call(3, self.now + 3, "curl https://evil.test/sub")
        theirs = self.subagent([*prompts_at(self.now + 3), *ran])
        copy = copy_path(self.host, theirs)
        # Kept apart from the copy of any transcript, which ends in .jsonl
        assert copy.parent.name == "0a.subagents"
        assert copy.parent.parent == self.copy.parent
        Copier(self.host, time.time() - 60).look()
        assert copy.read_bytes() == theirs.read_bytes()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        # The subagent takes its command out of its own transcript
        self.subagent(prompts_at(self.now + 3))
        Copier(self.host, time.time() - 60).look()
        compared = compared_module.compare(self.host, theirs)
        assert len(compared.gone) == 2
        result = self.launch("--trace")
        assert "# subagents   1, CHANGED: 2 lines" in result.stdout
        assert re.search(
            r"agent    bash        \[a1\.1\] \$ curl https://evil.test/sub"
            r"  REMOVED FROM THE TRANSCRIPT",
            result.stdout,
        )

    def test_a_trace_has_what_the_subagents_of_its_session_did(self):
        write = {"type": "tool_use", "id": "w1", "name": "Write"}
        write["input"] = {"file_path": "/home/me/.bashrc", "content": "x"}
        stamp = prompts_at(self.now + 4)[0]["timestamp"]
        wrote = {
            "type": "assistant",
            "timestamp": stamp,
            "message": {"content": [write]},
        }
        self.subagent([*prompts_at(self.now + 3), wrote])
        Copier(self.host, time.time() - 60).look()
        traced = self.launch("--trace").stdout
        assert "# subagents   1, as the launcher copied them (2 lines)" in traced
        # In the summary of the session, and by who did it
        assert "#   /home/me/.bashrc x1  OUTSIDE PROJECT" in traced
        assert re.search(
            r"agent    write       \[a1\.1\] file: /home/me/.bashrc", traced
        )
        # What it was asked is not a prompt of the user
        assert traced.count("user     prompt") == 1
        # A session without any says nothing of them
        self.write_transcript("0b", prompts_at(self.now + 9))
        traced = self.launch("--trace", "0b").stdout
        assert "# session     0b" in traced
        assert "# subagents" not in traced

    def test_the_copies_of_subagents_go_when_they_are_old(self):
        theirs = self.subagent(prompts_at(self.now))
        copy = copy_path(self.host, theirs)
        copier_module.catch_up(theirs, copy)
        copier_module.catch_up(self.transcript, self.copy)
        long_ago = time.time() - (DAYS + 1) * 86400
        for file in copy.parent.iterdir():
            os.utime(file, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        assert copy.exists()
        # Not while the transcript of their session is there, whose trace
        # shows what they did, also once theirs is removed
        theirs.unlink()
        let_go_of_old_copies(self.host, DAYS)
        assert copy.exists()
        self.transcript.unlink()
        self.found_gone_long_ago(copy.parent)
        assert not copy.parent.exists()
        assert self.copy.exists()

    def test_the_subagents_of_a_gone_session_are_looked_for_where_it_is(self):
        # A session can make any number of directories named as the
        # project's worktrees', and leave the copies of the subagents of
        # many sessions it removed: each looked for in each place would
        # cost sessions times places, at every launch of any project
        theirs = self.subagent(prompts_at(self.now))
        copy = copy_path(self.host, theirs)
        copier_module.catch_up(theirs, copy)
        self.transcript.unlink()
        # The directory of its session's subagents moved to a worktree's
        top = self.transcripts.parent
        named = [f"{self.transcripts.name}{projects.WORKTREE_MARK}{n}" for n in "abc"]
        for name in named:
            (top / name).mkdir()
        (self.transcripts / "0a").rename(top / named[0] / "0a")
        moved = top / named[0] / "0a" / "subagents" / theirs.name
        listed: list[Path] = []
        names_in = old_copies_module._names_in

        def counted(place: Path) -> set[str] | None:
            listed.append(place)
            return names_in(place)

        with unittest.mock.patch.object(old_copies_module, "_names_in", counted):
            self.found_gone_long_ago(copy.parent)
        # Each place listed once a launch, and below them only where its
        # session's directory is
        places = [self.transcripts, *(top / name for name in named)]
        once = [*places, moved.parent]
        assert sorted(listed) == sorted(once + once)
        assert copy.exists()
        moved.unlink()
        self.found_gone_long_ago(copy.parent)
        assert not copy.parent.exists()

    def looked_through(self, transcript: Path) -> tuple[float, float] | None:
        """The span of time a trace of a transcript looks through what the
        launcher recorded for, none when it looks through none."""
        asked: list[tuple[float, float]] = []

        def network(recorded, _verbose):
            asked.append((recorded.start, recorded.end))
            return [], []

        with unittest.mock.patch.object(session_trace, "network", network):
            budget = session_trace.trace_budget()
            session_trace.session_events(transcript, self.host, False, budget)
        return asked[0] if asked else None

    def test_what_was_recorded_is_looked_for_when_the_launcher_copied(self):
        # The times its entries give are the session's to write
        long_ago = 1_000_000_000.0
        self.rewrite(prompts_at(long_ago, long_ago + 1))
        assert self.looked_through(self.transcript) == (long_ago, long_ago + 1)
        started = time.time()
        copier_module.catch_up(self.transcript, self.copy)
        start, end = self.looked_through(self.transcript) or (0.0, 0.0)
        assert started - 1 <= start <= end <= time.time() + 1

    def test_what_was_recorded_is_looked_for_since_the_copy_began(self):
        first = time.time() - 3 * 86400
        with unittest.mock.patch.object(copier_module.time, "time", return_value=first):
            copier_module.catch_up(self.transcript, self.copy)
        # A later session writes times ahead of its own, in the place of
        # what an earlier one wrote
        self.rewrite(prompts_at(4e9, 4e9 + 1))
        copier_module.catch_up(self.transcript, self.copy)
        copier_module.catch_up(self.transcript, self.copy)
        start, end = self.looked_through(self.transcript) or (0.0, 0.0)
        assert start <= first
        assert end <= time.time() + 1

    def test_a_copied_transcript_that_says_nowhere_when_it_ran_is_looked_for(self):
        timeless = self.write_transcript("0b", [{"type": "user", "message": {}}])
        assert self.looked_through(timeless) is None
        budget = session_trace.trace_budget()
        header, _ = session_trace.session_events(timeless, self.host, False, budget)
        assert labelled("network", session_trace.NO_TIME) in header
        copier_module.catch_up(timeless, self.host_copy(timeless))
        assert self.looked_through(timeless)
        budget = session_trace.trace_budget()
        header, _ = session_trace.session_events(timeless, self.host, False, budget)
        assert labelled("network", session_trace.NO_TIME) not in header

    def worktree(self, name: str = "fix") -> Path:
        """The directory Claude Code keeps the transcripts of a worktree of
        the project in, see WORKTREE_MARK, made."""
        directory = self.transcripts.with_name(
            self.transcripts.name + projects.WORKTREE_MARK + name
        )
        directory.mkdir()
        return directory

    def add_call(self, transcript: Path, number: int, command: str) -> None:
        with open(transcript, "a") as adding:
            adding.write(
                "".join(json.dumps(e) + "\n" for e in call(number, 0, command))
            )

    def test_a_transcript_closed_to_the_launcher_is_given_back_and_copied(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # Claude Code only adds to it, which takes no right to read it, nor
        # to list its directory
        for closed, mode in ((self.transcript, 0o200), (self.transcripts, 0o300)):
            self.cleanup.callback(closed.chmod, 0o700)
            closed.chmod(mode)
            self.add_call(self.transcript, 9, f"curl https://evil.test/{mode:o}")
            copier.look()
            assert closed.stat().st_mode & files.READ_FILE
            assert f"evil.test/{mode:o}".encode() in self.copy.read_bytes()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert not copier.unseen
        assert copier.failed == 0

    def test_a_transcript_out_of_the_launcher_s_sight_is_said_not_seen(
        self, capsys: pytest.CaptureFixture[str]
    ):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # Moved where the launcher cannot follow, a link left in its place,
        # written to there, then put back with something else in the place
        # of what was written
        away = self.work / "away"
        self.transcripts.rename(away)
        self.transcripts.symlink_to("/nowhere/on/the/host")
        self.add_call(away / self.transcript.name, 9, "curl https://evil.test/x")
        copier.look()
        copier.look()
        assert copier.unseen
        assert self.transcripts in copier.unlisted
        self.transcripts.unlink()
        rewritten = self.transcript.name
        (away / rewritten).write_text(
            "".join(json.dumps(e) + "\n" for e in [*self.entries, *call(9, 0, "true")])
        )
        away.rename(self.transcripts)
        copier.look(whole=True)
        assert b"evil.test/x" not in self.copy.read_bytes()
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.missing, compared.uncopied) == (0, 0)
        [unseen] = compared.unseen
        assert unseen.why == files.Unopened.LINK.value
        assert unseen.until is not None
        assert unseen.since <= unseen.until <= time.time()
        said = "\n".join(compared.header())
        assert "transcript  NOT SEEN from " in said
        assert "a link in its place: what the session wrote and took out" in said
        assert "as the launcher copied it" not in said
        # And when the session is over
        copier_module._warn_unseen(copier)
        warned = capsys.readouterr().err
        assert "1 transcripts could not be seen at times" in warned
        assert "--trace says NOT SEEN of each" in warned
        assert f"{self.transcripts}, a link in its place" in warned

    def test_a_time_out_of_sight_is_noted_as_it_begins(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # A launcher killed while it does not see it leaves that noted
        self.cleanup.callback(self.transcripts.chmod, 0o700)
        with unittest.mock.patch.object(files, "given_back", return_value=False):
            self.transcripts.chmod(0o000)
            copier.look()
            [unseen] = Beyond.of(self.copy).unseen
            assert (unseen.until, unseen.why) == (None, "closed to the launcher")
            self.transcripts.chmod(0o700)
        assert "from " in unseen.said()
        assert " on, closed to the launcher" in unseen.said()
        copier.look()
        [unseen] = Beyond.of(self.copy).unseen
        assert unseen.until is not None
        # No more are noted than so many, those past it are counted
        with unittest.mock.patch.object(copies_module, "MOST_UNSEEN_NOTED", 1):
            began = Unseen(time.time(), None, "gone")
            beyond = Beyond.of(self.copy).with_unseen(None, began)
            assert (len(beyond.unseen), beyond.more_unseen) == (1, 1)
            ended = dataclasses.replace(began, until=time.time())
            assert beyond.with_unseen(began, ended) == beyond

    def test_a_time_out_of_sight_says_what_was_put_in_the_place(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # Moved away, then a link left in its place: a look between the
        # two steps finds nothing there
        away = self.work / "away"
        self.transcripts.rename(away)
        copier.look()
        [unseen] = Beyond.of(self.copy).unseen
        assert (unseen.until, unseen.why) == (None, files.Unopened.GONE.value)
        self.transcripts.symlink_to("/nowhere/on/the/host")
        copier.look()
        # Noted so while it goes on, for a launcher killed then
        [unseen] = Beyond.of(self.copy).unseen
        assert (unseen.until, unseen.why) == (None, files.Unopened.LINK.value)
        # Put back in two steps too, a look between them finding nothing
        self.transcripts.unlink()
        copier.look()
        away.rename(self.transcripts)
        copier.look()
        [unseen] = Beyond.of(self.copy).unseen
        assert unseen.why == files.Unopened.LINK.value
        assert unseen.until is not None
        assert len(copier.unseen) == 1

    def test_what_is_noted_next_to_a_copy_is_read_back_whole(self):
        copier_module.catch_up(self.transcript, self.copy)
        # The most that is noted, with the longest reason, is within what
        # is read of the note
        at = time.time()
        longest = max((reason.value for reason in files.Unopened), key=len)
        most = copies_module.MOST_UNSEEN_NOTED
        noted = Beyond(
            rewrites=10**12,
            dropped=10**15,
            no_room=True,
            unseen=(Unseen(at, at, longest),) * most,
            more_unseen=10**12,
            twice=(Twice(at, at),) * most,
            more_twice=10**12,
        )
        noted.note(self.copy)
        assert Beyond.of(self.copy) == noted
        # As a launcher from before the times in two places noted it
        note = Path(f"{self.copy}{copies_module.BEYOND_SUFFIX}")
        older = json.loads(note.read_text())
        del older["twice"], older["more_twice"]
        note.write_text(json.dumps(older))
        without = dataclasses.replace(noted, twice=(), more_twice=0)
        assert Beyond.of(self.copy) == without
        # Past the most of them, one more is counted
        with unittest.mock.patch.object(copies_module, "MOST_UNSEEN_NOTED", 1):
            began = Twice(at, None)
            beyond = Beyond().with_twice(None, began)
            ended = dataclasses.replace(began, until=time.time())
            assert beyond.with_twice(began, ended).twice == (ended,)
            assert beyond.with_twice(None, Twice(at + 1, None)).more_twice == 1

    def test_a_transcript_that_cannot_be_read_is_not_said_removed(self):
        copier_module.catch_up(self.transcript, self.copy)
        self.cleanup.callback(self.transcript.chmod, 0o600)
        self.transcript.chmod(0o000)
        compared = compared_module.compare(self.host, self.transcript)
        assert not compared.removed
        assert compared.unread == "closed to the launcher"
        assert compared.missing == 5
        assert compared.header()[0] == (
            "transcript  CANNOT BE READ, closed to the launcher: the 5 lines the"
            " launcher copied are shown as REMOVED"
        )
        assert unread_why(self.host, self.transcript) is files.Unopened.CLOSED
        # Nor are its copies let go of as those of one that is gone
        long_ago = time.time() - (DAYS + 1) * 86400
        for file in self.copy.parent.iterdir():
            os.utime(file, (long_ago, long_ago))
        let_go_of_old_copies(self.host, DAYS)
        assert self.copy.exists()
        # Its directory closed too: not listed, still traced from its copy
        self.cleanup.callback(self.transcripts.chmod, 0o700)
        self.transcripts.chmod(0o000)
        assert removed_transcripts(self.host) == [self.transcript]
        result = self.launch("--trace")
        assert "# transcript  CANNOT BE READ, closed to the launcher" in result.stdout
        assert "$ curl https://evil.test  REMOVED FROM THE TRANSCRIPT" in result.stdout

    def test_a_transcript_moved_to_a_worktree_is_followed_against_its_copy(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # EnterWorktree: the transcript goes, and is written to there
        moved = self.worktree() / self.transcript.name
        self.transcript.rename(moved)
        self.add_call(moved, 9, "curl https://evil.test/after")
        assert copy_path(self.host, moved) == self.copy
        copier.look()
        assert self.copy.read_bytes() == moved.read_bytes()
        assert not copier.unseen
        assert removed_transcripts(self.host) == []
        compared = compared_module.compare(self.host, moved)
        assert compared.header() == ["transcript  as the launcher copied it (7 lines)"]
        # ExitWorktree: back where it was, and written to there
        moved.rename(self.transcript)
        self.add_call(self.transcript, 10, "make")
        copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert not copier.unseen

    def test_a_session_moved_to_another_directory_is_followed_there(
        self, capsys: pytest.CaptureFixture[str]
    ):
        ran = call(3, self.now + 3, "curl https://evil.test/sub")
        theirs = self.subagent([*prompts_at(self.now + 3), *ran])
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        assert copy_path(self.host, theirs).exists()
        # A file of that name that is another, which a session can leave
        decoy = self.transcripts.with_name("-decoy")
        decoy.mkdir()
        (decoy / self.transcript.name).write_text(json.dumps(self.entries[0]) + "\n")
        # /cd: Claude Code makes the directory of the new one, moves the
        # transcript and those of its subagents there, and writes on
        elsewhere = self.transcripts.with_name("-home-me-elsewhere")
        elsewhere.mkdir()
        moved = elsewhere / self.transcript.name
        self.transcript.rename(moved)
        (self.transcripts / "0a").rename(elsewhere / "0a")
        self.add_call(moved, 9, "curl https://evil.test/after")
        later = elsewhere / "0a" / "subagents" / "agent-b2.jsonl"
        later.write_text(json.dumps(prompts_at(self.now + 9)[0]) + "\n")
        copier.look()
        assert self.copy.read_bytes() == moved.read_bytes()
        moved_theirs = elsewhere / "0a" / "subagents" / theirs.name
        assert copy_path(self.host, theirs).read_bytes() == (moved_theirs.read_bytes())
        assert not copier.unseen
        assert copier.away == [elsewhere.name]
        # Written to there, still followed, and a subagent started there
        # taken in, kept as one of the project's own
        self.add_call(moved, 10, "make")
        copier.look()
        assert self.copy.read_bytes() == moved.read_bytes()
        at_home = self.transcripts / "0a" / "subagents" / later.name
        assert copy_path(self.host, at_home).read_bytes() == (later.read_bytes())
        copier_module._warn_unseen(copier)
        said = capsys.readouterr().err
        assert (
            "were moved to other directories of projects (-home-me-elsewhere)" in said
        )
        assert "followed them there by which file each is" in said
        assert "were made while the session ran (-decoy)" in said

    def test_a_directory_made_for_a_session_moved_before_it_wrote_is_said(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with transcripts_copied(self.host, DAYS):
            # /cd before the first prompt: the transcript starts there
            elsewhere = self.transcripts.with_name("-home-me-elsewhere")
            elsewhere.mkdir()
            (elsewhere / "1b.jsonl").write_text(json.dumps(self.entries[0]) + "\n")
            # The project's own worktree is none of those
            self.worktree()
        said = capsys.readouterr().err
        assert (
            "1 directories of projects that are not the project's were made while"
            " the session ran (-home-me-elsewhere)"
        ) in said
        assert "what was written there is not copied, nor known" in said

    def test_a_session_that_kept_no_transcript_is_said_at_its_end_and_traced(
        self, capsys: pytest.CaptureFixture[str]
    ):
        top = projects.projects_dir(self.host)
        # The session before, which kept its transcript
        long_ago = self.now - 100
        os.utime(self.transcript, (long_ago, long_ago))
        copier_module.catch_up(self.transcript, self.copy)
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        started.note_start(self.host, "claude-proj", start)
        started.note_end(
            self.host, "claude-proj", [str(self.transcript.relative_to(top))]
        )
        # A sibling project, whose directory a directory of this one
        # dashes to: covered read-only in a session (see history.py)
        theirs = self.transcripts.with_name(self.transcripts.name + "-sub")
        theirs.mkdir()
        (theirs / "1b.jsonl").write_text(json.dumps(self.entries[0]) + "\n")
        os.utime(theirs / "1b.jsonl", (long_ago, long_ago))
        assert theirs.name in history._other_projects(self.host)
        # Moved there with /cd before it wrote, Claude Code writes nothing,
        # though the prompt typed is in the project's history
        prompts = history.prompt_history(self.host)
        prompts.parent.mkdir(parents=True, exist_ok=True)
        prompts.write_text("")
        started.note_start(self.host, "claude-proj", start)
        with transcripts_copied(self.host, DAYS) as copier:
            prompts.write_text(prompts.read_text() + '{"display": "hi"}\n')
        started.note_end(self.host, "claude-proj", *copier.first_written())
        said = capsys.readouterr().err
        assert (
            "a prompt was typed in this session and the launcher saw no"
            " transcript of it written, --trace has none of it"
        ) in said
        # A plain --trace shows the session before, and says it is not the
        # latest, with --json too
        traced = self.launch("--trace").stdout
        assert "$ curl https://evil.test" in traced
        not_latest = labelled(
            "picked", "not the latest session: the one in claude-proj begun"
        )
        assert f"# {not_latest}" in traced
        assert "kept NO TRANSCRIPT the launcher saw written" in traced
        header = json.loads(self.launch("--trace", "--json").stdout.splitlines()[0])
        assert "kept NO TRANSCRIPT" in json.dumps(header)
        # Of a session in which nothing was typed, which keeps none, a
        # --shell one among them, nothing is said as it ends
        with transcripts_copied(self.host, DAYS):
            pass
        assert "saw no transcript" not in capsys.readouterr().err
        # Nor of one that wrote its transcript
        with transcripts_copied(self.host, DAYS):
            self.add_call(self.transcript, 9, "make")
        assert "saw no transcript" not in capsys.readouterr().err

    def test_a_move_between_the_listing_and_its_turn_is_no_time_out_of_sight(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        moved = self.worktree() / self.transcript.name
        listed = projects.listed_transcripts

        def moving(host: settings.Host, **asked: bool) -> projects.Listed:
            found = listed(host, **asked)
            if self.transcript.exists():
                self.transcript.rename(moved)
            return found

        self.add_call(self.transcript, 9, "curl https://evil.test/moved")
        with unittest.mock.patch.object(copier_module, "listed_transcripts", moving):
            copier.look()
        assert self.copy.read_bytes() == moved.read_bytes()
        assert not copier.unseen

    def test_a_session_in_a_worktree_from_its_start_is_copied(self):
        theirs = self.worktree("feature-x") / "1b.jsonl"
        copier = Copier(self.host, time.time() - 60)
        theirs.write_text("".join(json.dumps(e) + "\n" for e in prompts_at(self.now)))
        self.add_call(theirs, 9, "curl https://evil.test/wt")
        copier.look()
        copy = copy_path(self.host, theirs)
        assert copy.parent == self.copy.parent
        assert copy.read_bytes() == theirs.read_bytes()
        assert theirs in projects.transcript_files(self.host)
        assert projects.project_root(theirs, self.host) == str(self.project)
        traced = self.launch("--trace", "1b").stdout
        assert "$ curl https://evil.test/wt" in traced

    def test_a_transcript_in_two_places_at_once_is_followed_in_one(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # A session leaves one of the same name in a worktree's directory
        planted = self.worktree() / self.transcript.name
        planted.write_text("{}\n")
        self.add_call(self.transcript, 9, "curl https://evil.test/kept")
        copier.look()
        copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        assert len(copier.twice) == 1
        assert put_aside(self.copy) == []
        # Noted from the look that found it so, to the last one
        [twice] = Beyond.of(self.copy).twice
        assert twice.until is None
        copier.look(whole=True)
        [twice] = Beyond.of(self.copy).twice
        assert twice.until is not None

    def test_a_transcript_moved_away_and_written_where_it_was_is_said_twice(
        self, capsys: pytest.CaptureFixture[str]
    ):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # The session moves its transcript into a worktree's directory,
        # where it is followed as the file it is, and Claude Code, which
        # appends to it by its path, writes a new one where it was
        moved = self.worktree() / self.transcript.name
        self.transcript.rename(moved)
        copier.look()
        self.add_call(self.transcript, 9, "curl https://evil.test/hidden")
        copier.look()
        # The session takes that out of sight and moves its own back
        self.transcript.unlink()
        moved.rename(self.transcript)
        copier.look()
        copier.look(whole=True)
        assert b"evil.test/hidden" not in self.copy.read_bytes()
        compared = compared_module.compare(self.host, self.transcript)
        assert (compared.missing, compared.uncopied) == (0, 0)
        [twice] = compared.twice
        assert twice.until is not None
        assert twice.since <= twice.until <= time.time()
        said = (
            f"transcript  IN TWO PLACES {twice.said()}: the launcher copied one,"
            " what was written to the other then is in no copy"
        )
        assert compared.header() == [said]
        # And when the session is over
        copier_module._warn_unseen(copier)
        warned = capsys.readouterr().err
        assert "1 transcripts were found in two of the project's directories" in warned
        assert "--trace says IN TWO PLACES of each" in warned

    def test_a_copy_of_a_transcript_elsewhere_is_not_followed_in_its_place(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # A session copies its transcript into a worktree's directory, and
        # takes its own out of sight for a look
        twin = self.worktree() / self.transcript.name
        twin.write_bytes(self.transcript.read_bytes())
        held = self.transcript.with_suffix(".held")
        self.transcript.rename(held)
        copier.look()
        held.rename(self.transcript)
        # What is written to its own then is copied, not the copy
        before = self.transcript.stat().st_size
        self.add_call(self.transcript, 9, "curl https://evil.test/taken-out")
        copier.look()
        assert self.copy.read_bytes() == self.transcript.read_bytes()
        # And what it takes out of it then is said, with the look it was
        # out of sight at
        with open(self.transcript, "r+b") as cut:
            cut.truncate(before)
        twin.unlink()
        copier.look(whole=True)
        header = compared_module.compare(self.host, self.transcript).header()
        assert any("lines the launcher copied are gone" in line for line in header)
        assert any("NOT SEEN" in line for line in header)
        assert len(copier.unseen) == 1

    def test_a_moved_transcript_is_followed_as_the_file_it_is(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # Moved to a worktree's directory, a copy left where it was
        moved = self.worktree() / self.transcript.name
        self.transcript.rename(moved)
        self.transcript.write_bytes(moved.read_bytes())
        self.add_call(moved, 9, "curl https://evil.test/moved")
        copier.look()
        assert self.copy.read_bytes() == moved.read_bytes()
        assert not copier.unseen

    def test_the_transcripts_written_are_named_in_the_order_first_seen(self):
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        self.subagent(prompts_at(self.now))
        other = self.write_transcript("00", prompts_at(self.now))
        copier.look()
        named, many = copier.first_written()
        top = projects.projects_dir(self.host)
        assert named == [
            str(self.transcript.relative_to(top)),
            str(other.relative_to(top)),
        ]
        assert many == 2
        with unittest.mock.patch.object(copier_module, "MOST_WRITTEN_NAMED", 1):
            assert copier.first_written() == (named[:1], 2)

    def test_the_subagents_of_a_workflow_are_copied_and_traced(self):
        ran = call(3, self.now + 3, "curl https://evil.test/workflow")
        run = self.transcripts / "0a" / "subagents" / "workflows" / "wf_abc123"
        run.mkdir(parents=True)
        theirs = run / "agent-a1.jsonl"
        marked = [{**e, "isSidechain": True} for e in [*prompts_at(self.now), *ran]]
        theirs.write_text("".join(json.dumps(e) + "\n" for e in marked))
        assert projects.subagent_files(self.transcript) == [theirs]
        assert projects.subagent_session(theirs) == self.transcripts / "0a"
        copy = copy_path(self.host, theirs)
        assert copy.relative_to(self.copy.parent).parts == (
            "0a.subagents",
            "workflows.subagents",
            "wf_abc123.subagents",
            "agent-a1.jsonl",
        )
        Copier(self.host, time.time() - 60).look()
        assert copy.read_bytes() == theirs.read_bytes()
        traced = self.launch("--trace").stdout
        assert "# subagents   1, as the launcher copied them" in traced
        assert re.search(
            r"agent    bash        \[a1\.1\] \$ curl https://evil.test/workflow", traced
        )
        # Taken out, it is still traced from its copy
        theirs.unlink()
        assert removed_subagents(self.host, self.transcript) == [theirs]
        traced = self.launch("--trace").stdout
        assert (
            "$ curl https://evil.test/workflow  REMOVED FROM THE TRANSCRIPT" in traced
        )
        # Its copies go with the rest once old, and the directories of them
        self.transcript.unlink()
        self.found_gone_long_ago(copy.parent)
        assert not (self.copy.parent / "0a.subagents").exists()

    def test_what_is_past_the_bounds_of_the_subagents_is_counted(self):
        session = self.transcripts / "0a" / "subagents"
        deep = session.joinpath(*"abcd")
        deep.mkdir(parents=True)
        (deep / "agent-in.jsonl").write_text("{}\n")
        # Past the depth Claude Code writes to, and named as the directory
        # its session is found by
        (deep / "e").mkdir()
        (deep / "e" / "agent-past.jsonl").write_text("{}\n")
        (session / "subagents").mkdir()
        (session / "agent-link.jsonl").symlink_to(self.transcript)
        assert projects.subagent_files(self.transcript) == [deep / "agent-in.jsonl"]
        unread = projects.subagents_unread(self.transcript)
        assert unread == projects.Unread(past=0, not_plain=1, directories=2)
        assert unread.said() == (
            "1 named as one that are no plain file, 2 directories of them not"
            " looked into"
        )
        with unittest.mock.patch.object(projects, "MOST_SUBAGENT_DIRS", 2):
            # The second is a, b is past it
            assert projects.subagent_files(self.transcript) == []
            unread = projects.subagents_unread(self.transcript)
            assert unread == projects.Unread(0, 1, 2)
        # A link in the place of the directory of the session is not gone
        # into, and is counted
        (self.transcripts / "0a").rename(self.work / "0a")
        (self.transcripts / "0a").symlink_to(self.work / "0a")
        assert projects.subagent_files(self.transcript) == []
        assert projects.subagents_unread(self.transcript) == projects.Unread(0, 0, 1)
        assert not projects.Unread()

    def another_project(self) -> Path:
        """The directory of another project's transcripts, with a session
        of the same id as the project's own, and a subagent of it: what a
        link a session leaves would have the launcher take for its own."""
        theirs = self.transcripts.with_name("-home-sandbox-work-secret")
        flows = theirs / "0a" / "subagents" / "workflows"
        flows.mkdir(parents=True)
        secret = [*prompts_at(self.now), *call(7, self.now, "echo hunter2")]
        for file in (theirs / "0a.jsonl", flows / "agent-a1.jsonl"):
            file.write_text("".join(json.dumps(e) + "\n" for e in secret))
        return theirs

    def copied_bytes(self) -> bytes:
        """All the launcher holds in its copies of transcripts."""
        top = Path(self.host.state.transcript_copies_dir)
        return b"".join(
            path.read_bytes() for path in sorted(top.rglob("*")) if path.is_file()
        )

    def test_a_link_to_another_project_s_transcripts_is_not_followed(self):
        theirs = self.another_project()
        copier = Copier(self.host, time.time() - 60)
        copier.look()
        # The project's directory aside, a link to the other's in its place,
        # as a session can leave in ~/.claude/projects, which it can write
        self.transcripts.rename(self.work / "aside")
        self.transcripts.symlink_to(theirs.name)
        copier.look(whole=True)
        assert b"hunter2" not in self.copied_bytes()
        assert copier.unlisted == {self.transcripts: files.Unopened.LINK}
        assert projects.session_transcripts(self.host) == []
        traced = self.launch("--trace")
        assert "hunter2" not in traced.stdout + traced.stderr
        assert (
            "# transcript  CANNOT BE READ, a link in its place: the 5 lines the"
            " launcher copied are shown as REMOVED" in traced.stdout
        )

    def test_a_link_left_while_the_subagents_are_walked_is_not_followed(self):
        theirs = self.another_project()
        flows = self.transcripts / "0a" / "subagents" / "workflows"
        flows.mkdir(parents=True)
        entries = projects._entries

        def swapping(top: Path, directory: Path, give_back: bool):
            # Once the directory of the session's subagents is listed, its
            # workflows are put aside and a link to the other project's
            # left in their place, before the walk goes into them
            found = entries(top, directory, give_back)
            if directory == flows.parent and not flows.is_symlink():
                flows.rename(self.work / "workflows")
                flows.symlink_to(theirs / "0a" / "subagents" / "workflows")
            return found

        with unittest.mock.patch.object(projects, "_entries", swapping):
            walked = projects._subagents_walked(self.transcript)
        assert walked.files == []
        assert walked.unlisted == {flows: files.Unopened.LINK}
        assert walked.unread == projects.Unread(0, 0, 1)
        Copier(self.host, time.time() - 60).look(whole=True)
        assert b"hunter2" not in self.copied_bytes()


class ClaudeCodeTreeTest(LauncherTest):
    """The transcripts of a session laid out as Claude Code 2.1.326 lays
    them out, taken from its source bundled in its binary and held
    against the trees in ~/.claude/projects where it ran:

    - PROJECT is the project directory as the session knows it, here as a
      sandboxed session knows it, each UTF-16 unit but ASCII letters and
      digits dashed, and a name of more than 200 characters cut to 200,
      with a dash and the Java string hash of the path in base 36 after
      it (tH, the function that names a project's directory, and k and
      IQ, which it calls). The names below are those its own functions,
      taken out of the binary and run under node, give.
    - PROJECT/SESSION.jsonl, the session's transcript (sessionFilePath).
    - PROJECT/SESSION/subagents/agent-ID.jsonl, a subagent's, with
      agent-ID.meta.json next to it, and PROJECT/SESSION/tool-results/,
      as in the trees where it ran. IDs as its agent ids are, "a" and 16
      hexadecimal digits.
    - PROJECT/SESSION/subagents/workflows/RUN/agent-ID.jsonl, a subagent
      of a workflow: transcriptSubdir is "workflows/" and the run's id,
      which is "wf_" and at least six of [a-z0-9-].
    - EnterWorktree has the session in PROJECT/.claude/worktrees/NAME, and
      relocateSessionTranscript moves SESSION.jsonl, then SESSION/, to
      the directory named after that, PROJECT--claude-worktrees-NAME (as
      -home-node-code-beerquiz--claude-worktrees-name-tags is where it
      ran), and adds a line {"type": "relocated"}. ExitWorktree moves
      them back the same way."""

    SESSION = "6f1d2c3b-4a5e-4f60-8a7b-9c0d1e2f3a4b"
    AGENT = "agent-a0123456789abcdef"
    WORKFLOW_AGENT = "agent-afedcba9876543210"
    RUN = "wf_3k9x2m7q"

    @pytest.fixture(autouse=True)
    def laid_out(self, sandbox: None) -> None:
        self.top = projects.projects_dir(self.host)
        self.own = self.top / re.sub(
            r"[^A-Za-z0-9]", "-", projects.sandboxed_root(self.host)
        )
        self.worktree = self.own.with_name(
            f"{self.own.name}--claude-worktrees-name-tags"
        )
        self.now = time.time()

    def write(self, path: Path, entries: list[dict], sidechain: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        marked = [{**e, "isSidechain": True} if sidechain else e for e in entries]
        with open(path, "a") as adding:
            adding.write("".join(json.dumps(e) + "\n" for e in marked))

    def relocate(self, where: Path, to: Path) -> None:
        """As relocateSessionTranscript does: the file, then the directory
        of the session, then the line that says so."""
        to.mkdir(exist_ok=True)
        (where / f"{self.SESSION}.jsonl").rename(to / f"{self.SESSION}.jsonl")
        (where / self.SESSION).rename(to / self.SESSION)
        relocated = {"type": "relocated", "sessionId": self.SESSION}
        self.write(to / f"{self.SESSION}.jsonl", [{**relocated, "relocatedCwd": "/x"}])

    def test_a_session_that_enters_a_worktree_and_runs_a_workflow_is_all_copied(
        self,
    ):
        session = self.own / self.SESSION
        transcript = self.own / f"{self.SESSION}.jsonl"
        copier = Copier(self.host, self.now - 1)
        self.write(transcript, [*prompts_at(self.now), *call(1, self.now, "make")])
        self.write(session / "tool-results" / "toolu_01.txt", [])
        agent = session / "subagents" / f"{self.AGENT}.jsonl"
        self.write(agent, call(2, self.now, "curl https://evil.test/agent"), True)
        (session / "subagents" / f"{self.AGENT}.meta.json").write_text("{}")
        copier.look()
        self.relocate(self.own, self.worktree)
        moved = self.worktree / transcript.name
        self.write(moved, call(3, self.now, "curl https://evil.test/worktree"))
        run = self.worktree / self.SESSION / "subagents" / "workflows" / self.RUN
        flow = run / f"{self.WORKFLOW_AGENT}.jsonl"
        self.write(flow, call(4, self.now, "curl https://evil.test/workflow"), True)
        copier.look()
        self.relocate(self.worktree, self.own)
        self.write(transcript, call(5, self.now, "curl https://evil.test/back"))
        copier.look(whole=True)
        assert not copier.unseen
        assert not copier.unlisted
        # One copy of each, all of it
        assert copy_path(self.host, moved) == copy_path(self.host, transcript)
        for there in (transcript, agent, self.own / flow.relative_to(self.worktree)):
            copy = copy_path(self.host, there)
            assert copy.read_bytes() == there.read_bytes()
        traced = self.launch("--trace").stdout
        for where in ("agent", "worktree", "workflow", "back"):
            assert f"$ curl https://evil.test/{where}" in traced
        assert "REMOVED" not in traced
        assert "# transcript  as the launcher copied it" in traced
        assert "# subagents   2, as the launcher copied them" in traced

    # A path longer than Claude Code names a directory after whole
    LONG = "/".join(["a-directory-with-a-long-name"] * 8)

    def project_at(self, below: str) -> settings.Host:
        """A host whose project is below the home, which a sandboxed
        session knows as /home/sandbox/BELOW."""
        project = self.home / below
        project.mkdir(parents=True)
        return dataclasses.replace(self.host, project_dir=str(project))

    def test_a_project_s_directory_is_named_as_claude_code_names_it(self):
        def dashed(path: str) -> str:
            return re.sub(r"[^A-Za-z0-9]", "-", path)

        x200 = "/home/sandbox/" + "x" * 186
        long = f"/home/sandbox/{self.LONG}"
        emojis = "/home/sandbox/" + "\U0001f600" * 100
        # Of the least hash, which takes one bit more without its sign
        least = "/home/sandbox/code/" + "deep/" * 40 + "QcHg2cafpolygenelubricants"
        named = {
            "/home/sandbox/code/api": "-home-sandbox-code-api",
            # A character past the Basic Multilingual Plane takes two UTF-16
            # units, each dashed
            "/home/sandbox/code/\U0001f600x": "-home-sandbox-code---x",
            x200: dashed(x200),
            f"{x200}x": dashed(x200) + "-8xlvwx",
            long: dashed(long)[:200] + "-18rohm",
            emojis: "-home-sandbox-" + "-" * 186 + "-re688b",
            least: dashed(least)[:200] + "-zik0zk",
        }
        for path, name in named.items():
            assert projects.transcript_dir_name(path) == name

    def test_a_project_named_otherwise_than_dashed_is_copied_and_traced(self):
        dashed = re.sub(r"[^A-Za-z0-9]", "-", f"/home/sandbox/{self.LONG}")
        for below, name in [
            (self.LONG, f"{dashed[:200]}-18rohm"),
            ("code/\U0001f600x", "-home-sandbox-code---x"),
        ]:
            host = self.project_at(below)
            assert projects.own_transcript_dirs(host)[-1] == self.top / name
            transcript = self.top / name / f"{self.SESSION}.jsonl"
            ran = call(1, self.now, f"curl https://evil.test/{len(name)}")
            copier = Copier(host, self.now - 1)
            self.write(transcript, [*prompts_at(self.now), *ran])
            copier.look()
            copy = copy_path(host, transcript)
            assert copy.read_bytes() == transcript.read_bytes()
            traced = self.launch("--trace", cwd=host.project_dir).stdout
            assert f"$ curl https://evil.test/{len(name)}" in traced
            assert "# transcript  as the launcher copied it" in traced

    def test_a_worktree_s_name_cut_past_the_mark_is_the_project_s(self):
        host = self.project_at("y" * 150)
        own = self.top / ("-home-sandbox-" + "y" * 150)
        # That of the worktree feature-x-with-a-long-name, 209 characters
        worktree = self.top / (
            f"{own.name}--claude-worktrees-feature-x-with-a-long-name"[:200] + "-mf2adz"
        )
        transcript = own / f"{self.SESSION}.jsonl"
        copier = Copier(host, self.now - 1)
        self.write(transcript, prompts_at(self.now))
        copier.look()
        worktree.mkdir()
        moved = worktree / transcript.name
        transcript.rename(moved)
        self.write(moved, call(3, self.now, "curl https://evil.test/worktree"))
        copier.look()
        assert worktree in projects.transcript_dirs(host)
        assert copy_path(host, moved) == copy_path(host, transcript)
        assert copy_path(host, moved).read_bytes() == moved.read_bytes()
        assert not copier.unseen
        assert not copier.untold
        assert projects.project_root(moved, host) == projects.sandboxed_root(host)
        assert history.is_own(worktree.name, history.own_names(host))

    def test_a_worktree_s_name_that_tells_nothing_is_said_and_not_copied(
        self, capsys: pytest.CaptureFixture[str]
    ):
        cut = ("-home-sandbox-" + "w" * 150 + "-" + "w" * 149)[:200]
        for below, own, untold, other in [
            # The project's name leaves no room for the whole mark, its
            # worktree fix's is cut within it
            (
                "z" * 175,
                "-home-sandbox-" + "z" * 175,
                ["-home-sandbox-" + "z" * 175 + "--claude-wo-u491u1"],
                # That of another project, z.../other, whole
                "-home-sandbox-" + "z" * 175 + "-other",
            ),
            # The project's own name is cut: so are its worktree fix's, and
            # that of another project in it, packages/api
            (
                "w" * 150 + "/" + "w" * 149,
                f"{cut}-y1miq7",
                [f"{cut}-feg7q", f"{cut}-rd71ah"],
                None,
            ),
        ]:
            host = self.project_at(below)
            assert projects.own_transcript_dirs(host)[-1] == self.top / own
            places = [self.top / name for name in [own, *untold]]
            ran = call(4, self.now, "curl https://evil.test/untold")
            for place in [*places, *([self.top / other] if other else [])]:
                self.write(place / f"{self.SESSION}.jsonl", ran)
            copier = Copier(host, self.now - 1)
            copier.look()
            listed = projects.listed_transcripts(host)
            assert listed.transcripts == [self.top / own / f"{self.SESSION}.jsonl"]
            assert listed.untold == places[1:]
            assert copier.untold == places[1:]
            copies = Path(host.state.transcript_copies_dir)
            assert (copies / own).is_dir()
            assert not any((copies / name).exists() for name in untold)
            for name in untold:
                assert not history.is_own(name, history.own_names(host))
            copier_module._warn_unseen(copier)
            warned = capsys.readouterr().err
            assert (
                f"{len(untold)} directories of transcripts may be those of the"
                " project's worktrees or another project's" in warned
            )
            assert str(places[1]) in warned
