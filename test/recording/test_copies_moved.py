#!/usr/bin/env python3
"""The copies of a transcript that moved, or went out of the launcher's
sight."""

from __future__ import annotations

import dataclasses
import json
import os
import time
import unittest.mock
from pathlib import Path

import pytest
from copies_harness import DAYS, CopiedTest, call
from harness import prompts_at

from claude_airlock import files, projects, settings
from claude_airlock.events import labelled
from claude_airlock.recording import started
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts.copier import Copier, transcripts_copied
from claude_airlock.recording.transcripts.copies import (
    Beyond,
    Twice,
    Unseen,
    copy_path,
    put_aside,
    removed_transcripts,
    unread_why,
)
from claude_airlock.recording.transcripts.old_copies import let_go_of_old_copies
from claude_airlock.sandbox import runtime
from claude_airlock.sandbox.mounts import history


class MovedTest(CopiedTest):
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
