#!/usr/bin/env python3
"""What a session took out of its transcript or put in, found by the
launcher's copy."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import unittest.mock
from pathlib import Path

from copies_harness import CopiedTest, call
from harness import prompts_at

from claude_airlock import files
from claude_airlock.budget import Budget, Spent
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts.copies import Beyond, put_aside


class RewrittenTest(CopiedTest):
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
