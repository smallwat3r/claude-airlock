#!/usr/bin/env python3
"""The launcher's copy of a transcript, and what --trace makes of a
transcript that no longer says what the copy does."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
import unittest.mock
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import pytest
from copies_harness import DAYS, CopiedTest
from harness import prompts_at

from claude_airlock import files, projects
from claude_airlock.events import labelled
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts.copier import Copier, transcripts_copied
from claude_airlock.recording.transcripts.copies import put_aside, removed_transcripts
from claude_airlock.report import session_trace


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


class RecorderTest(CopiedTest):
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
