#!/usr/bin/env python3
"""How much of which transcripts the launcher copies at each look, and by
which bounds."""

from __future__ import annotations

import json
import os
import time
import unittest.mock

import pytest
from copies_harness import DAYS, CopiedTest, call
from harness import prompts_at

from claude_airlock import projects, settings
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts.copier import Copier, transcripts_copied
from claude_airlock.recording.transcripts.copies import put_aside

# How long a listing puts off the next, see LISTING_SHARE
LISTING_SHARE = copier_module.LISTING_SHARE


class TurnsTest(CopiedTest):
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
