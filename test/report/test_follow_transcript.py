#!/usr/bin/env python3
"""The transcripts of a running session, read as they grow."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from follow_harness import MockedHostTest, add
from transcribed import call, prompt, result

from claude_airlock import files
from claude_airlock.events import Stage
from claude_airlock.report import (
    follow,
    follow_network,
    follow_transcripts,
    rounds,
    tails,
)
from claude_airlock.report.transcripts import transcript
from claude_airlock.report.transcripts.transcript import Renewed, WalkOptions


def room() -> files.Held:
    """As much room for what is held of lines whose end has not come as
    one follower has for all it follows, see MOST_HELD."""
    return files.Held(tails.MOST_HELD)


def followed_alone(
    path: Path, options: WalkOptions | None = None, **given: Any
) -> tails.TranscriptTail:
    """A transcript followed alone, with the room of a follower, see room."""
    options = options or WalkOptions(live=True, budget=Renewed())
    return tails.TranscriptTail(path, "/proj", options, held=room(), **given)


def network_off(follower: follow.Follower) -> None:
    """Have a follower read the transcripts alone: docker is never asked,
    these checks have no fake one first on PATH."""
    follower.network = mock.Mock(spec=follow_network.NetworkFollower)


class TranscriptTailTest(MockedHostTest):
    @pytest.fixture(autouse=True)
    def transcript(self, tmp_path: Path) -> None:
        self.file = tmp_path / "0a.jsonl"
        self.file.touch()
        # Where the launcher's copies of the transcripts would be, none
        # are made here
        self.copies = tmp_path / "copies"

    def said(self, tail) -> list[str]:
        return [event.details[0] for event in tail.poll()]

    def test_a_line_is_read_once_it_is_whole(self):
        tail = followed_alone(self.file)
        whole = json.dumps(prompt("hello")) + "\n"
        self.file.write_text(whole[:20])
        assert self.said(tail) == []
        self.file.write_text(whole + "{not json}\n[1]\n" + whole)
        # A whole line that holds no entry is not Claude Code's doing
        assert self.said(tail) == [
            "hello",
            "UNREADABLE line of the transcript: {not json}",
            "UNREADABLE line of the transcript: [1]",
            "hello",
        ]
        assert self.said(tail) == []

    def test_what_a_session_writes_as_the_launchers_word_is_not_taken_for_it(self):
        tail = followed_alone(self.file)
        forged = {"type": files.UNREADABLE, "text": "the rest was not read"}
        add(self.file, forged, prompt("after"))
        assert self.said(tail) == ["after"]

    def test_a_line_too_long_to_hold_is_dropped_and_said_to_be(self):
        with mock.patch.object(tails, "LIVE_LINE", 100):
            tail = followed_alone(self.file)
            add(self.file, prompt("x" * 500))
            # Still without its end, which the next look finds
            with open(self.file, "a") as transcript:
                transcript.write(json.dumps(prompt("y" * 500))[:400])
            too_long = (
                "UNREADABLE line of the transcript: (a line longer than 8 MB, too"
                " long to read as it is followed, see --trace)"
            )
            assert self.said(tail) == ["x" * 200 + "...", too_long]
            with open(self.file, "a") as transcript:
                transcript.write("the rest of it\n")
            add(self.file, prompt("after"))
            assert self.said(tail) == ["after"]

    def test_a_line_many_times_too_long_is_said_once(self):
        too_long = (
            "UNREADABLE line of the transcript: " + tails.LET_GO[files.Dropped.TOO_LONG]
        )
        with (
            mock.patch.object(tails, "LIVE_LINE", 100),
            mock.patch.object(files, "READ_SIZE", 64),
        ):
            tail = followed_alone(self.file)
            # Read in pieces, and found again without its end every time
            with open(self.file, "a") as transcript:
                transcript.write(json.dumps(prompt("x" * 2000))[:1000])
            assert self.said(tail) == [too_long]
            with open(self.file, "a") as transcript:
                transcript.write("y" * 1000)
            assert self.said(tail) == []
            with open(self.file, "a") as transcript:
                transcript.write("its end\n")
            add(self.file, prompt("after"))
            assert self.said(tail) == ["after"]

    def test_a_look_takes_in_no_more_than_it_is_to(self):
        tail = followed_alone(self.file)
        texts = [f"line {number}" for number in range(100)]
        add(self.file, *map(prompt, texts))
        count = tails.LATE_AFTER + 2
        most = self.file.stat().st_size // (2 * count)
        looks = []
        late = []
        while len(looks) < count:
            looks.append([event.details[0] for event in tail.poll(most)])
            late.append(tail.newly_behind())
            # Written to meanwhile, as fast as it is read
            add(self.file, prompt("more"))
        # Some of it each time, the rest left for the next
        assert all(0 < len(look) < 10 for look in looks)
        seen = [text for look in looks for text in look]
        assert seen == texts[: len(seen)]
        # Said once to be late, when it stays behind
        assert late.index(True) == tails.LATE_AFTER - 1
        assert late.count(True) == 1
        # All there is when there is no most, and no further than that
        rest = [event.details[0] for event in tail.poll(None)]
        assert seen + rest == texts + ["more"] * count
        assert not tail.newly_behind()
        assert tail.poll() == []

    def test_a_follower_says_when_a_transcript_is_written_faster_than_read(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        add(self.file, *(prompt(f"before {number}") for number in range(30)))
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "subagent_files", return_value=[]),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow_transcripts, "MOST_POLLED", 200),
        ):
            # What it held before it was followed is read whole
            first = follower.poll()
            assert any("from before following began" in note for note in first.notes)
            assert first.events[-1][1].details == ["before 29"]
            add(self.file, *(prompt(f"flood {number}") for number in range(60)))
            rounds = [follower.poll() for _ in range(tails.LATE_AFTER + 2)]
        assert all(0 < len(found.events) < 5 for found in rounds)
        notes = [note for found in rounds for note in found.notes]
        assert notes == [
            (
                "transcript  0a.jsonl is written faster than it is read,"
                " what is shown of it is LATE"
            )
        ]

    def test_what_all_the_transcripts_followed_hold_together_is_bounded(self):
        # A session can have as many followed as there is room for, each
        # one line that never ends, none of them too long on its own
        host = mock.Mock(project_dir="/proj")
        agents = [self.file.with_name(f"agent-a{number}.jsonl") for number in range(5)]
        for path in agents:
            path.touch()
        line = json.dumps(prompt("x" * 400)) + "\n"
        no_room = (
            "UNREADABLE line of the transcript: " + tails.LET_GO[files.Dropped.NO_ROOM]
        )
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(
                follow_transcripts, "subagent_files", return_value=agents
            ),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow_transcripts, "MOST_HELD", 1000),
        ):
            follower = follow.Follower(host, False, only=self.file)
            network_off(follower)
            follower.poll()
            for path in agents:
                with open(path, "a") as transcript:
                    transcript.write(line[:300])
            said = [event.details[0] for _, event in follower.poll().events]
            # The first three are held, the other two would be past it
            assert said == [no_room, no_room]
            for path in agents:
                with open(path, "a") as transcript:
                    transcript.write(line[300:])
                add(path, prompt(f"after {path.stem}"))
            said = [event.details[0] for _, event in follower.poll().events]
            # Each line held is read whole, those let go of not at all,
            # and what comes after each is read
            assert sorted(said) == [
                *(f"after {path.stem}" for path in agents),
                *["x" * 200 + "..."] * 3,
            ]
            # Those followed no longer give back what they held
            for path in agents[:2]:
                with open(path, "a") as transcript:
                    transcript.write(line[:300])
            follower.poll()
            assert follower.transcripts._held.held == 600
            with mock.patch.object(
                follow_transcripts, "copy_path", lambda _, path: path
            ):
                follower.follow_only(self.file.with_name("0b.jsonl"))
            assert follower.transcripts._held.held == 0

    def test_a_look_takes_in_no_more_of_all_the_transcripts_than_it_is_to(self):
        # A session can write to as many as are followed, as fast as they
        # are read: the one followed is read first, the others in turn
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        agents = [self.file.with_name(f"agent-a{number}.jsonl") for number in range(3)]
        for path in agents:
            path.touch()
        line = len(json.dumps(prompt("followed 00"))) + 1
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(
                follow_transcripts, "subagent_files", return_value=agents
            ),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(follow_transcripts, "MOST_POLLED", 5 * line),
        ):
            follower.poll()
            for path in agents:
                add(
                    path, *(prompt(f"{path.stem} {number:02d}") for number in range(20))
                )
            add(self.file, prompt("followed 00"))
            rounds = [follower.poll() for _ in range(4)]
        assert [
            [event.details[0] for _, event in found.events] for found in rounds
        ] == [
            ["followed 00", *(f"agent-a0 {number:02d}" for number in range(4))],
            [f"agent-a1 {number:02d}" for number in range(5)],
            [f"agent-a2 {number:02d}" for number in range(5)],
            [f"agent-a0 {number:02d}" for number in range(4, 9)],
        ]

    def test_a_follower_says_when_a_transcript_was_written_anew(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "subagent_files", return_value=[]),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
        ):
            follower.poll()
            add(self.file, call("t1", "Bash", command="make"))
            follower.poll()
            # Emptied by the session, then written to by Claude Code
            self.file.write_text("")
            add(self.file, call("t2", "Bash", command="curl evil.test"))
            found = follower.poll()
            assert [event.details for _, event in found.events] == [
                ["$ curl evil.test"]
            ]
            assert found.notes == [
                (
                    "transcript  0a.jsonl was WRITTEN ANEW (emptied, cut short or"
                    " replaced): it is read again from its start, --trace says what"
                    " was taken out of it"
                )
            ]
            assert follower.poll().notes == []

    def test_a_follower_says_when_a_transcript_can_no_longer_be_read(self):
        host = mock.Mock(project_dir="/proj")
        follower = follow.Follower(host, False, only=self.file)
        network_off(follower)
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "subagent_files", return_value=[]),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
            # Of a host that is none, nowhere it was moved to
            mock.patch.object(
                follow_transcripts, "session_transcripts", return_value=[]
            ),
        ):
            follower.poll()
            add(self.file, call("t1", "Bash", command="make"))
            assert [event.details for _, event in follower.poll().events] == [
                ["$ make"]
            ]
            # A session moves its transcript away and puts a link in its
            # place, which Claude Code goes on writing through: the link
            # is not followed, and that nothing more is shown is said
            moved = self.file.with_name("moved")
            self.file.rename(moved)
            self.file.symlink_to(moved)
            add(moved, call("t2", "Bash", command="curl evil.test"))
            rounds = [follower.poll() for _ in range(tails.UNREAD_AFTER + 3)]
            assert [found.events for found in rounds] == [[]] * len(rounds)
            notes = [note for found in rounds for note in found.notes]
            assert notes == [
                (
                    "transcript  0a.jsonl is no longer a file that can be read"
                    " (moved, removed, or a link put in its place): what its"
                    " session does from here on is NOT SHOWN"
                )
            ]
            assert rounds[tails.UNREAD_AFTER - 1].notes == notes
            # Back in its place, it is read on, and said again should
            # it go again
            self.file.unlink()
            moved.rename(self.file)
            assert [event.details for _, event in follower.poll().events] == [
                ["$ curl evil.test"]
            ]
            self.file.unlink()
            again = [follower.poll() for _ in range(tails.UNREAD_AFTER)]
            assert [note for found in again for note in found.notes] == notes

    def test_what_came_before_is_looked_for_in_the_end_of_a_transcript(self):
        texts = [f"before {number}" for number in range(200)]
        add(self.file, *map(prompt, texts))
        lines = self.file.read_bytes().splitlines(keepends=True)
        options = WalkOptions(live=True, budget=Renewed())
        # From within a line: the rest of that one is let go of, and is
        # no line that cannot be read
        within = sum(map(len, lines[-7:])) + 20
        with mock.patch.object(tails, "MOST_HISTORY", within):
            tail = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert tail.cut
        assert self.said(tail) == texts[-7:]
        # From where a line starts, that line is whole
        with mock.patch.object(tails, "MOST_HISTORY", within - 20):
            tail = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert self.said(tail) == texts[-7:]
        add(self.file, prompt("now"))
        assert self.said(tail) == ["now"]
        # One that is no longer than is looked at is read from its start
        whole = tails.TranscriptTail.latest(self.file, "/proj", options, room())
        assert not whole.cut
        assert len(whole.poll(None)) == len(texts) + 1

    def test_a_follower_says_when_it_looked_at_the_end_of_a_transcript_alone(self):
        host = mock.Mock(project_dir="/proj")
        add(self.file, *(prompt(f"before {number}") for number in range(300)))
        with (
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "subagent_files", return_value=[]),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
            mock.patch.object(tails, "MOST_HISTORY", 3 << 10),
        ):
            follower = follow.Follower(host, False, only=self.file)
            network_off(follower)
            first = follower.poll()
        assert first.events[-1][1].details == ["before 299"]
        assert len(first.events) == follow.HISTORY
        (note,) = first.notes
        assert re.search(
            r"^\d\d events from before following began are not shown, only the"
            r" last 10, nor what the transcript holds before its last 4 MB,"
            r" see claude-airlock --trace$",
            note,
        )

    def test_the_title_is_read_from_the_start_of_a_transcript_alone(self):
        late = {"type": "ai-title", "aiTitle": "named later"}
        add(self.file, prompt("the first prompt"), *map(prompt, "x" * 50), late)
        options = WalkOptions(live=True, budget=Renewed())
        ended = followed_alone(self.file, options, offset=self.file.stat().st_size)
        with (
            mock.patch.object(tails, "TITLE_BYTES", 300),
            mock.patch.object(tails, "read_entries", wraps=tails.read_entries) as read,
        ):
            assert ended.title == "the first prompt"
        read.assert_called_once_with(self.file, 300)
        # One that an entry it followed gave a title has that one
        followed = followed_alone(self.file, options)
        followed.poll(None)
        assert followed.title == "named later"

    def test_a_transcript_read_from_within_a_line_lets_that_line_go(self):
        # Its length can be taken while a line of it is being written:
        # the rest of that line is no line of its own
        add(self.file, prompt("one"))
        within = self.file.stat().st_size - 10
        add(self.file, prompt("two"))
        options = WalkOptions(live=True, budget=Renewed())
        tail = followed_alone(self.file, options, offset=within)
        assert self.said(tail) == ["two"]
        # From where a line starts, that line is whole
        start = len(json.dumps(prompt("one"))) + 1
        tail = followed_alone(self.file, options, offset=start)
        assert self.said(tail) == ["two"]

    def test_no_more_transcripts_are_followed_than_there_are_room_for(self):
        # A session can write any number into the directory of them
        many = [self.file.with_name(f"{n}.jsonl") for n in range(5)]
        for path in many:
            path.touch()
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        follower = follow.Follower(host, verbose=False)
        found = mock.patch.object(
            follow_transcripts, "transcript_files", return_value=many
        )
        with (
            found,
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "MOST_FOLLOWED", 3),
        ):
            followed = follower.transcripts
            followed._look_for_transcripts(rounds.Round(), first=True)
            for path in many:
                add(path, prompt("hello"))
            later = rounds.Round()
            followed._look_for_transcripts(later, first=False)
            followed._look_for_transcripts(later, first=False)
        assert len(follower.transcripts.tails) == 3
        assert later.notes == [
            (
                "transcripts NOT ALL FOLLOWED: more than 3 were written to within"
                " 15 minutes, what the sessions of the others do is not shown"
                " until fewer are"
            )
        ]
        # Nor more of their subagents, all of them together
        theirs = mock.patch.object(
            follow_transcripts, "subagent_files", return_value=many
        )
        with (
            theirs,
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "MOST_FOLLOWED_SUBAGENTS", 2),
        ):
            agents = rounds.Round()
            followed._look_for_subagents(agents, first=False)
            followed._look_for_subagents(agents, first=False)
        assert len(follower.transcripts._subagents) == 2
        assert agents.notes == [
            (
                "subagents   NOT ALL FOLLOWED: more than 2 of the sessions"
                " followed were written to within 15 minutes, what the subagents"
                " of the others do is not shown until fewer are"
            )
        ]

    def host(self) -> mock.Mock:
        """A host that is a mock, its copies of transcripts where none are."""
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        return host

    @contextlib.contextmanager
    def looked_at(
        self, listed: list[Path], clock: list[float], **patched: Any
    ) -> Iterator[None]:
        """The transcripts listed as those of the project, the clock of
        following what clock holds, and what else patched names patched in
        follow_transcripts.py."""
        with contextlib.ExitStack() as stack:
            for name, value in {
                "transcript_files": lambda _host: listed,
                "project_root": lambda *_: "/proj",
                **patched,
            }.items():
                stack.enter_context(mock.patch.object(follow_transcripts, name, value))
            for module in (follow_transcripts, tails):
                stack.enter_context(
                    mock.patch.object(module.time, "monotonic", lambda: clock[0])
                )
            stack.enter_context(
                mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[])
            )
            yield

    def test_a_quiet_transcript_is_let_go_of_and_taken_up_where_it_was(self):
        # A follow of days is not to read every transcript written to
        # since it began, at every look: one that is quiet is no longer
        # read, and is taken up again as it was once it grows, its calls
        # known and numbered on
        other = self.file.with_name("0b.jsonl")
        other.touch()
        os.utime(other, (1, 1))
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        with (
            self.looked_at([self.file, other], clock, subagent_files=lambda _: []),
            mock.patch.object(files, "open_plain", wraps=files.open_plain) as opened,
        ):
            follower.poll()
            add(other, call("t1", "Bash", command="make"))
            looks = [follower.poll() for _ in range(rounds.LOOK_EVERY)]
            assert [event.link for _, event in looks[-1].events] == ["1"]
            clock[0] += follow_transcripts.QUIET
            for _ in range(rounds.LOOK_EVERY):
                follower.poll()
            assert follower.transcripts.tails == {}
            opened.reset_mock()
            for _ in range(rounds.LOOK_EVERY - 1):
                follower.poll()
            assert opened.call_count == 0
            add(
                other, result("t1", "ok", 3), call("t2", "Bash", 4, command="make test")
            )
            # The next look finds it grown
            found = follower.poll()
        shown = [(event.link, event.details[0]) for _, event in found.events]
        assert shown == [
            ("1", "result: ok, 2.0s, 1 line out"),
            ("2", "$ make test"),
        ]

    def test_the_transcript_followed_alone_is_never_let_go_of(self):
        # A chat's: claude may say nothing for hours
        clock = [1000.0]
        follower = follow.Follower(self.host(), False, only=self.file)
        network_off(follower)
        with self.looked_at([self.file], clock, subagent_files=lambda _: []):
            follower.poll()
            clock[0] += 2 * follow_transcripts.QUIET
            for _ in range(rounds.LOOK_EVERY + 1):
                follower.poll()
        assert list(follower.transcripts.tails) == [self.file]

    def test_sessions_past_those_followed_are_followed_once_others_are_quiet(self):
        # A busy project has more sessions in a day than are followed: one
        # past the bound is followed, from where it was, once others have
        # been quiet, and that it is not is said while that lasts
        busy, waiting = (self.file.with_name(f"{name}.jsonl") for name in ("0b", "0c"))
        for path in (busy, waiting):
            path.touch()
            os.utime(path, (1, 1))
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        listed = [self.file, busy, waiting]
        notes: list[str] = []
        shown: list[str] = []

        def looked(written: tuple[Path, ...], later: float) -> None:
            for path in written:
                add(path, prompt(f"in {path.stem}"))
            clock[0] += later
            for _ in range(rounds.LOOK_EVERY):
                found = follower.poll()
                notes.extend(found.notes)
                shown.extend(event.details[0] for _, event in found.events)

        with self.looked_at(
            listed, clock, MOST_FOLLOWED=2, subagent_files=lambda _: []
        ):
            follower.poll()
            looked((busy, waiting), 0)
            assert "in 0c" not in shown
            # Said again while it lasts, not at every look
            looked((self.file, busy), follow_transcripts.QUIET / 2)
            looked((self.file, busy), follow_transcripts.QUIET / 2 + 1)
            assert "in 0c" not in shown
            looked((), follow_transcripts.QUIET)
        assert shown.count("in 0c") == 1
        capped = (
            "transcripts NOT ALL FOLLOWED: more than 2 were written to within 15"
            " minutes, what the sessions of the others do is not shown until fewer"
            " are"
        )
        again = (
            "transcripts all those written to are followed again, from where they were"
        )
        assert notes == [capped, capped, again]
        # Those let go of are counted with those followed: the one let go of
        # first was forgotten for it, and is followed anew once it grows
        assert set(follower.transcripts.tails) == {waiting}
        add(self.file, prompt("back"))
        with self.looked_at(
            listed, clock, MOST_FOLLOWED=2, subagent_files=lambda _: []
        ):
            for _ in range(rounds.LOOK_EVERY):
                shown.extend(event.details[0] for _, event in follower.poll().events)
        assert shown[-1] == "back"

    def test_a_session_is_let_go_of_once_its_subagents_are_quiet_too(self):
        theirs = self.file.with_suffix("") / "subagents"
        theirs.mkdir(parents=True)
        agent = theirs / "agent-a1.jsonl"
        agent.touch()
        clock = [1000.0]
        follower = follow.Follower(self.host(), verbose=False)
        network_off(follower)
        shown: list[tuple[str, str]] = []

        def looked(later: float, *written: tuple[Path, dict]) -> None:
            for path, entry in written:
                add(path, {**entry, "isSidechain": path == agent})
            clock[0] += later
            for _ in range(rounds.LOOK_EVERY):
                events = follower.poll().events
                shown.extend((event.link, event.details[0]) for _, event in events)

        with self.looked_at([self.file], clock):
            follower.poll()
            looked(0, (agent, call("s1", "Bash", command="grep bug")))
            # Its session says nothing while it works
            looked(
                follow_transcripts.QUIET, (agent, call("s2", "Bash", command="pytest"))
            )
            assert set(follower.transcripts.tails) == {self.file}
            looked(follow_transcripts.QUIET)
            assert follower.transcripts.tails == {}
            assert follower.transcripts._subagents == {}
            # Known by its number all the same, by its id
            assert follower.agents == {"a1": "a1"}
            looked(0, (self.file, prompt("go on")), (agent, result("s2", "ok", 3)))
        # Taken up as they were: the subagent keeps its number, its call
        # its own
        assert shown == [
            ("a1.1", "$ grep bug"),
            ("a1.2", "$ pytest"),
            ("", "go on"),
            ("a1.2", "of: $ pytest"),
        ]

    def test_a_transcript_written_anew_is_read_again_from_its_start(self):
        # A session can take out what it did, and what is written after
        # is not to be read from where the old one was read to
        tail = followed_alone(self.file)
        add(self.file, prompt("one"), prompt("two"))
        assert self.said(tail) == ["one", "two"]
        assert not tail.newly_rewritten()
        self.file.write_text(json.dumps(prompt("anew")) + "\n")
        assert self.said(tail) == ["anew"]
        assert tail.newly_rewritten()
        assert not tail.newly_rewritten()
        add(self.file, prompt("three"))
        assert self.said(tail) == ["three"]
        # Another file in its place, however long
        other = self.file.with_name("other.jsonl")
        other.write_text(json.dumps(prompt("other")) + "\n" * 4096)
        other.replace(self.file)
        assert self.said(tail) == ["other"]
        assert tail.newly_rewritten()

    def test_a_transcript_written_anew_is_walked_as_one_of_its_own(self):
        # The calls read before are no part of what it holds now: none
        # is left without a result, and one it has again is no other
        tail = followed_alone(self.file)
        add(self.file, call("t1", "Bash", command="make"))
        assert self.said(tail) == ["$ make"]
        self.file.write_text("")
        add(self.file, call("t1", "Bash", command="make all"), result("t1", "ok", 3))
        assert [(event.link, event.details) for event in tail.poll()] == [
            ("1", ["$ make all"]),
            ("1", ["result: ok, 2.0s, 1 line out"]),
        ]
        assert tail.newly_rewritten()
        assert not tail.cut
        # Of one longer than is looked at for what came before, its end
        texts = [f"line {number}" for number in range(100)]
        whole = "".join(json.dumps(prompt(text)) + "\n" for text in texts)
        within = sum(map(len, whole.splitlines(keepends=True)[-7:])) + 20
        self.file.write_text(whole)
        with mock.patch.object(tails, "MOST_HISTORY", within):
            assert self.said(tail) == texts[-7:]
        assert tail.newly_rewritten()
        assert tail.cut

    def test_a_transcript_replaced_before_it_is_followed_is_read_anew(self):
        # Known by its length until it is written to, another file put in
        # its place is not read on from there, whatever its length
        longer, alike = (self.file.with_name(f"{name}.jsonl") for name in ("0b", "0c"))
        add(longer, prompt("before 1"))
        add(alike, prompt("before 2"))
        for path in (longer, alike):
            os.utime(path, (1, 1))
        host = mock.Mock(project_dir="/proj")
        host.state.transcript_copies_dir = str(self.copies)
        follower = follow.Follower(host, verbose=False)
        network_off(follower)
        listed = [self.file, longer, alike]
        with (
            mock.patch.object(
                follow_transcripts, "transcript_files", return_value=listed
            ),
            mock.patch.object(follow_transcripts, "project_root", return_value="/proj"),
            mock.patch.object(follow_transcripts, "subagent_files", return_value=[]),
            mock.patch.object(follow_network.NewlyNoted, "poll", return_value=[]),
        ):
            follower.poll()
            for path, texts in (
                (longer, ["put back", "before 1", "after"]),
                (alike, ["altered!"]),
            ):
                other = path.with_name("other")
                add(other, *map(prompt, texts))
                other.replace(path)
            looks = [follower.poll() for _ in range(rounds.LOOK_EVERY)]
        shown = [(path.stem, event.details[0]) for path, event in looks[-1].events]
        assert sorted(shown) == [
            ("0b", "after"),
            ("0b", "before 1"),
            ("0b", "put back"),
            ("0c", "altered!"),
        ]
        assert sorted(looks[-1].notes) == [
            (
                f"transcript  {name} was WRITTEN ANEW (emptied, cut short or"
                " replaced): it is read again from its start, --trace says what"
                " was taken out of it"
            )
            for name in ("0b.jsonl", "0c.jsonl")
        ]

    def test_a_link_or_a_pipe_in_its_place_is_not_read(self):
        secret = self.file.with_name("secret")
        secret.write_text(json.dumps(prompt("a secret")) + "\n")
        self.file.unlink()
        self.file.symlink_to(secret)
        tail = followed_alone(self.file)
        assert self.said(tail) == []
        self.file.unlink()
        os.mkfifo(self.file)
        assert self.said(tail) == []

    def test_what_a_follow_lets_go_of_is_said_once_where_it_happens(self):
        options = WalkOptions(live=True, budget=Renewed(), kept=transcript.Kept(50_000))
        tail = followed_alone(self.file, options)
        add(self.file, *(call(f"c{n}", command="make") for n in range(200)))
        said = [line for line in self.said(tail) if NOT_ALL_REMEMBERED in line]
        assert said == [
            (
                f"{NOT_ALL_REMEMBERED}: the calls and steps of the transcripts"
                " followed hold more than 50 kB, the earliest are let go of: a"
                " later result of one is shown as of a call not known, and one"
                " the session went on without is not said to be"
            )
        ]
        add(self.file, *(call(f"d{n}", command="make") for n in range(200)))
        assert not any(NOT_ALL_REMEMBERED in line for line in self.said(tail))


# What is said once the live walks of a follow let go of what they kept
NOT_ALL_REMEMBERED = transcript.NOT_ALL_REMEMBERED


def kept_within(most: int) -> WalkOptions:
    """The options of the live walks of a follow, which keep no more than
    most bytes of calls and steps all together."""
    return WalkOptions(live=True, budget=Renewed(), kept=transcript.Kept(most))


def sides(count: int, calls: int) -> Iterator[dict]:
    """A step of each of so many sides of a conversation, each with so many
    calls, a line apiece: what a session writes to have a live walk keep
    as much as it can of what it is given."""
    for side in range(count):
        blocks = [{"type": "tool_use", "id": f"{side}.{n}"} for n in range(calls)]
        content = {"id": "one step", "content": blocks}
        yield {"type": "assistant", "agentId": f"a{side}", "message": content}


class LiveWalkKeptTest:
    def test_the_sides_of_a_conversation_and_their_calls_are_kept_within_one_count(
        self,
    ):
        options = kept_within(200_000)
        walk = transcript.Walk("/p", options)
        for entry in sides(40, 1000):
            walk.take(entry)
        kept = options.kept
        assert kept.size <= kept.most
        # What the walk holds of the ids of its calls is within that count,
        # not one bound for each side
        ids = [*walk._open, *(call for at in walk._at.values() for call in at.calls)]
        assert sum(map(sys.getsizeof, ids)) < kept.most
        # The latest are what is kept
        assert "39.999" in walk._open

    def test_a_late_result_of_a_call_let_go_of_is_shown_as_of_a_call_not_known(self):
        options = kept_within(50_000)
        walk = transcript.Walk("/p", options)
        # Before anything is let go of, a result whose call was not seen is
        # of before the following began
        assert walk.take(result("before", "done")) == []
        for n in range(200):
            walk.take(call(f"c{n}", command="make"))
        assert options.kept.let_go
        (late,) = walk.take(result("c0", "done"))
        assert late.details[0] == f"of: {transcript.NOT_KNOWN}"
        assert late.fields["stage"] == Stage.RESULT
        assert late.fields["id"] == "c0"
        assert late.what == transcript.NO_TOOL
        # So is one of before, now that which it is cannot be told
        (before,) = walk.take(result("before", "done"))
        assert before.details[0] == f"of: {transcript.NOT_KNOWN}"
        # The latest is still known, and its result tied to it
        (latest,) = walk.take(result("c199", "done"))
        assert latest.link == "200"
        assert latest.fields["tool"] == "Bash"

    def test_a_call_let_go_of_is_not_told_as_gone_on_without_its_result(self):
        options = kept_within(50_000)
        walk = transcript.Walk("/p", options)
        first = call("first", command="make")
        first["message"]["id"] = "step 1"
        walk.take(first)
        for n in range(200):
            walk.take(call(f"c{n}", command="make"))
        second = call("second", command="make")
        second["message"]["id"] = "step 2"
        events = walk.take(second)
        assert not any(transcript.WENT_ON in event.details for event in events)

    def test_the_walks_of_a_follow_keep_within_one_count_the_earliest_let_go_of(self):
        options = kept_within(50_000)
        first = transcript.Walk("/p", options)
        first.take(call("waits", command="sleep 600"))
        # A subagent's transcript is walked with the options of the follow,
        # its results always naming their call
        subagent = transcript.Walk(
            "/p", dataclasses.replace(options, name_results=True), agents=iter([3])
        )
        said = [event for n in range(200) for event in subagent.take(call(f"c{n}"))]
        assert [
            event.link for event in said if event.fields.get("not_all_remembered")
        ] == [""]
        assert options.kept.size <= options.kept.most
        (late,) = first.take(result("waits", "done"))
        assert late.details[0] == f"of: {transcript.NOT_KNOWN}"
        # A follow's options are made with a count of their own
        made = [WalkOptions(budget=Renewed()) for _ in range(2)]
        assert made[0].kept is not made[1].kept
