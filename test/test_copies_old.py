#!/usr/bin/env python3
"""How long the copies of a transcript that is gone are kept."""

from __future__ import annotations

import errno
import json
import os
import time
import unittest.mock
from pathlib import Path

import pytest
from copies_harness import DAYS, CopiedTest
from harness import prompts_at

from claude_airlock import projects
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts import old_copies as old_copies_module
from claude_airlock.recording.transcripts.copies import (
    Beyond,
    CopyTimes,
    copy_path,
    last_written,
    put_aside,
    removed_transcripts,
)
from claude_airlock.recording.transcripts.old_copies import let_go_of_old_copies


class OldCopiesTest(CopiedTest):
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
