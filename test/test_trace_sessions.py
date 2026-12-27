#!/usr/bin/env python3
"""Which sessions --trace lists, and which of them it picks."""

from __future__ import annotations

import json
import os
import time
import unittest.mock
from datetime import UTC, datetime
from pathlib import Path

import transcribed
from harness import LauncherTest, prompts_at
from trace_harness import TracedTest
from transcribed import prompt

from claude_airlock import projects, settings
from claude_airlock.events import labelled
from claude_airlock.recording import started
from claude_airlock.recording.transcripts import copies as copies_module
from claude_airlock.recording.transcripts.copier import Copier, catch_up
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import session_list, session_trace, trace
from claude_airlock.report.layout import JSON_SCHEMA, Layout
from claude_airlock.report.session_trace import trace_budget
from claude_airlock.report.shown import size
from claude_airlock.report.stream import EVERYTHING
from claude_airlock.report.transcripts import entries as entries_module
from claude_airlock.sandbox import runtime

# A command of Claude Code's the user typed (/effort xhigh), as it records one
EFFORT = (
    "<command-name>/effort</command-name>\n"
    "            <command-message>effort</command-message>\n"
    "            <command-args>xhigh</command-args>"
)


class SessionsTest(TracedTest):
    def test_the_list_takes_since_and_json_alone(self):
        for given in ("--failed", "--verbose", "--follow", "--only=bash"):
            refused = self.launch("--trace", "list", given)
            assert refused.status != 0, given
            assert "list takes --since and --json alone" in refused.stderr
        assert self.launch("--trace", "list", "--json", "--since=7d").status == 0

    def test_sessions_are_listed_by_when_the_launcher_last_copied_them(self):
        # Started first and copied last, as a session that goes on is. And
        # one whose entries are dated far ahead, which a session can write:
        # by them it would head the list for good
        late = self.write_transcript("0d", prompts_at(1_780_000_000, 1_780_009_000))
        between = self.write_transcript("0e", prompts_at(1_780_005_000))
        ahead = self.write_transcript("0f", prompts_at(7_000_000_000))
        for file, copied in ((late, 3_000), (between, 2_000), (ahead, 1_000)):
            copy = copy_path(self.host, file)
            catch_up(file, copy)
            os.utime(copy, (copied, copied))
        rows = self.launch("--trace", "list", "--json").stdout.splitlines()
        listed = [json.loads(row)["session"] for row in rows]
        # One with no copy after those, see copy_rank
        assert listed == ["0d", "0e", "0f", self.SESSION]
        # Each still says when it says it last did something, none for a
        # time ahead of now
        said = self.launch("--trace", "list").stdout
        assert f"{datetime.fromtimestamp(1780009000):%Y-%m-%d %H:%M}  0d" in said
        assert json.loads(rows[2])["last"] is None

    def test_the_latest_session_is_the_one_the_launcher_copied_last(self):
        # The time of a transcript is the session's to set, ahead too: one
        # set years ahead does not pass for the latest
        real = self.write_transcript("0a", prompts_at(1_800_000_000))
        decoy = self.write_transcript("0b", prompts_at(1_800_000_000))
        for file, copied in ((real, 2_000), (decoy, 1_000)):
            copy = copy_path(self.host, file)
            catch_up(file, copy)
            os.utime(copy, (copied, copied))
        os.utime(decoy, (1_900_000_000, 1_900_000_000))
        # One with no copy comes after those, by the time of its file
        early = self.write_transcript("0c", prompts_at(1_800_000_000))
        os.utime(early, (1, 1))
        ranked = [path.stem[:2] for path in trace._traced_files(self.host)]
        assert ranked == ["0a", "0b", "3f", "0c"]
        # And so they are for what line mode's /resume lists
        listed = entries_module.session_files(self.host)
        assert [path.stem[:2] for path in listed] == ranked

    def test_a_removed_transcript_says_what_of_its_copy_cannot_be_read(self):
        # Of what it is known to hold, the launcher's copy, as its subagents
        file = self.write_transcript("0a", prompts_at(1_800_000_000))
        with open(file, "a") as transcript:
            transcript.write('{"x":"\n')
        catch_up(file, copy_path(self.host, file))
        file.unlink()
        header, _ = session_trace.session_events(
            file, self.host, verbose=False, budget=trace_budget()
        )
        assert (
            labelled(
                "transcript",
                "1 lines CANNOT BE READ, shown as UNREADABLE: what was done there is"
                " not told",
            )
            in header
        )

    def test_sessions_are_listed_and_picked_by_id_prefix(self):
        listed = self.launch("--trace", "list").stdout
        length = (self.transcripts / f"{self.SESSION}.jsonl").stat().st_size
        assert f"3fa9c0de  {size(length):>7}  fix the build" in listed
        assert self.launch("--trace", "3fa9").status == 0
        missing = self.launch("--trace", "../../etc")
        assert missing.status != 0
        assert "matches no session" in missing.stderr

    def test_the_list_reads_the_start_and_the_end_of_each_transcript(self):
        start = session_list.LISTED_START
        middle = [
            {**prompt("x" * 1000), "timestamp": transcribed.at(5)} for _ in range(600)
        ]
        titled = {"type": "ai-title", "aiTitle": "TOLD IN THE MIDDLE"}
        entries = [
            prompt("fix the build"),
            *middle[:300],
            titled,
            *middle[300:],
            {**prompt("done"), "timestamp": transcribed.at(9)},
        ]
        file = self.write_transcript("0a", entries)
        assert file.stat().st_size > start + session_list.LISTED_END
        (row,) = session_list.session_rows([file])
        assert (row.title, row.whole) == ("fix the build", False)
        assert row.last == datetime.fromisoformat(transcribed.at(9)).astimezone()
        assert json.loads(row.as_json())["whole"] is False
        # Read whole where it is no longer than its start
        (row,) = session_list.session_rows([self.write_transcript("0b", entries[:3])])
        assert (row.title, row.whole) == ("fix the build", True)
        # Nor is a line read past what is read of either, said by the
        # title where no prompt is left in what was
        long = self.write_transcript("0c", [prompt("y" * start), *middle])
        (row,) = session_list.session_rows([long])
        assert row.title == session_list.NONE_READ

    def test_the_list_has_the_branch_and_the_latest_prompt_of_each(self):
        said = {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "x" * 1000}]},
        }
        typed = "fix the build\nit fails   on main"
        entries = [
            {**prompt(EFFORT), "gitBranch": "main"},
            {**prompt(typed, 1), "gitBranch": "main"},
            *[said] * 600,
            # The latest prompt as Claude Code keeps it, the only one in
            # what is read of the end
            {"type": "last-prompt", "lastPrompt": "now   the\ndocs"},
            {**said, "gitBranch": "docs\x1b[2J"},
        ]
        file = self.write_transcript("0a", entries)
        assert file.stat().st_size > session_list.LISTED_START * 2
        (row,) = session_list.session_rows([file])
        # A command is no title while a prompt is there
        assert (row.whole, row.title) == (False, "fix the build")
        assert (row.branch, row.latest) == ("docs[2J", "now the docs")
        assert row.line.endswith("  fix the build")
        # Not said again where it is the first, as Claude Code keeps it
        entries[-2] = {"type": "last-prompt", "lastPrompt": typed.replace("\n", " ")}
        (row,) = session_list.session_rows([self.write_transcript("0b", entries)])
        assert row.latest == ""
        # Nor is a command the latest prompt, nor one that is blank
        short = [prompt(typed), prompt("go on", 2), prompt(EFFORT, 3), prompt(" ", 4)]
        (row,) = session_list.session_rows([self.write_transcript("0c", short)])
        assert (row.whole, row.title, row.latest, row.branch) == (
            True,
            "fix the build",
            "go on",
            "",
        )
        # A session of commands alone is named by the first as typed
        (row,) = session_list.session_rows(
            [self.write_transcript("0d", [prompt(EFFORT)])]
        )
        assert (row.title, row.latest) == ("/effort xhigh", "")

    def test_a_prompt_whose_text_is_no_text_is_passed_over(self):
        odd = [
            {"type": "user", "message": {"content": [{"type": "text", "text": value}]}}
            for value in (5, None, ["a"], {"b": 1}, True)
        ]
        entries = [*odd, prompt("fix the build", 1), *odd, prompt("go on", 2), *odd]
        assert entries_module.prompts(entries) == ["fix the build", "go on"]
        assert entries_module.title(entries) == "fix the build"
        (row,) = session_list.session_rows([self.write_transcript("0a", entries)])
        assert (row.title, row.latest) == ("fix the build", "go on")
        # Nor does one stop what lists, traces or sums up the sessions
        self.write_transcript(self.SESSION, entries)
        for args in (["list"], ["all"], ["stats"], []):
            result = self.launch("--trace", *args)
            assert result.status == 0, result.stderr
            assert "fix the build" in result.stdout

    def test_sessions_are_listed_as_json_and_traced_all_at_once(self):
        older = self.write_transcript("0d", prompts_at(1_780_000_000))
        os.utime(older, (1, 1))
        rows = self.launch("--trace", "list", "--json").stdout.splitlines()
        listed = {row["session"]: row for row in map(json.loads, rows)}
        length = (self.transcripts / f"{self.SESSION}.jsonl").stat().st_size
        assert listed[self.SESSION] == {
            "schema": JSON_SCHEMA,
            "session": self.SESSION,
            "last": listed[self.SESSION]["last"],
            "bytes": length,
            "whole": True,
            "removed": False,
            "title": "fix the build",
        }
        stamp = datetime.fromtimestamp(1_780_000_000).astimezone()
        assert listed["0d"]["last"] == stamp.isoformat(timespec="milliseconds")
        # Every session, the one the launcher took in first first, each
        # with its record ahead of its events
        objects = list(
            map(json.loads, self.launch("--trace", "all", "--json").stdout.splitlines())
        )
        order = [o["session"] for o in objects if o["what"] == "record"]
        assert order == ["0d", self.SESSION]
        assert {o["session"] for o in objects} == {"0d", self.SESSION}
        assert objects[0]["what"] == "record"
        # What --only and --failed choose, of each
        bash = self.launch("--trace", "all", "--json", "--only", "bash").stdout
        assert {json.loads(line)["what"] for line in bash.splitlines()} == {"bash"}
        # As text, each with its header
        shown = self.launch("--trace", "all").stdout
        assert shown.index("# session     0d") < shown.index(
            f"# session     {self.SESSION}"
        )
        followed = self.launch("--trace", "all", "--follow")
        assert followed.status != 0
        assert "usage:" in followed.stderr

    def test_at_a_terminal_each_session_of_all_says_its_day(self):
        # Of the day the trace before it ended on
        self.write_transcript("0d", [prompt("again", 30)])
        day = f"{datetime(2026, 1, 2, 10, 0, 30, tzinfo=UTC).astimezone():%Y-%m-%d}"
        files = trace._traced_files(self.host)
        with unittest.mock.patch.object(
            trace.Layout,
            "for_output",
            side_effect=lambda env, cut: Layout(compact=True, cut=cut),
        ):
            shown = "".join(trace._every_trace(files, self.host, set(), EVERYTHING))
        assert shown.count(f"\n# day         {day}\n") == 2

    def test_a_session_is_picked_by_its_whole_id_whatever_else_starts_with_it(self):
        # Left by a session next to its own, which could not be named
        self.write_transcript(f"{self.SESSION}x", prompts_at(1800000000))
        several = self.launch("--trace", "3fa9")
        assert "matches several sessions" in several.stderr
        assert self.launch("--trace", self.SESSION).status == 0

    def looked_through(self) -> tuple[float, float]:
        """From when to when the records are looked through for what the
        session of the transcript did."""
        asked: list[tuple[float, float]] = []

        def network(recorded, _verbose):
            asked.append((recorded.start, recorded.end))
            return [], []

        file = self.transcripts / f"{self.SESSION}.jsonl"
        with unittest.mock.patch.object(session_trace, "network", network):
            session_trace.session_events(file, self.host, False, trace_budget())
        ((start, end),) = asked
        return start, end

    def test_the_network_of_a_session_is_looked_for_over_all_of_its_time(self):
        # Entries that say they are from long ago and far ahead, written
        # last, are not when it ran
        self.add(
            {"type": "user", "timestamp": "2020-01-01T00:00:00Z"},
            {"type": "user", "timestamp": "2200-01-01T00:00:00Z"},
        )
        start, end = self.looked_through()
        assert start < end
        first, last = (datetime.fromtimestamp(when) for when in (start, end))
        assert (first.year, first.hour, last.year, last.hour) == (2026, 10, 2026, 10)

    def test_the_network_of_a_session_the_launcher_copied_is_looked_for_then(self):
        file = self.transcripts / f"{self.SESSION}.jsonl"
        copy = copy_path(self.host, file)
        catch_up(file, copy)
        os.utime(copy, (1_780_000_000, 1_780_000_000))
        noted = Path(f"{copy}{copies_module.FIRST_SUFFIX}")
        noted.write_text(repr(1_779_000_000.0))
        # By the launcher's clock, whatever the entries say, those it
        # copied (of 2026-01-02) and those added since
        self.add({"type": "user", "timestamp": "2020-01-01T00:00:00Z"})
        assert self.looked_through() == (1_779_000_000.0, 1_780_000_000.0)

    def test_a_sandboxed_session_is_found_under_the_container_home(self):
        # The host home is a link to /home/sandbox in the image, and Claude
        # Code records the project by its resolved path
        seen = "/home/sandbox/proj"
        entry = {
            "type": "assistant",
            "timestamp": "2026-01-03T10:00:00Z",
            "cwd": seen,
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "s1",
                        "name": "Write",
                        "input": {"file_path": f"{seen}/in.go", "content": "x\n"},
                    },
                    {
                        "type": "tool_use",
                        "id": "s2",
                        "name": "Write",
                        "input": {
                            "file_path": "/home/sandbox/out.go",
                            "content": "x\n",
                        },
                    },
                    {
                        "type": "tool_use",
                        "id": "s3",
                        "name": "Bash",
                        "input": {"command": "make"},
                    },
                ]
            },
        }
        self.transcripts = self.transcripts.with_name("-home-sandbox-proj")
        self.write_transcript("5a9d0000-0000-4000-8000-000000000000", [entry])
        listed = self.launch("--trace", "list").stdout
        assert "5a9d0000" in listed
        assert "3fa9c0de" in listed
        result = self.launch("--trace", "5a9d")
        assert result.status == 0, result.stderr
        assert "/home/sandbox/out.go x1  OUTSIDE PROJECT" in result.stdout
        assert "in.go x1  OUTSIDE" not in result.stdout
        assert "cwd:" not in result.stdout

    def test_a_project_without_sessions_is_an_error(self):
        result = self.launch("--trace", cwd=self.home / "ref")
        assert result.status != 0
        assert "no session recorded" in result.stderr


class LatestSessionTest(LauncherTest):
    """Which session a plain --trace shows: the first transcript the
    launcher saw written while the latest session ran, as noted when it
    was over, not the one written to last, which a command left running
    in the session can choose."""

    REAL = "3fa9c0de-0000-4000-8000-000000000000"
    DECOY = "7c1e22aa-0000-4000-8000-000000000000"

    def ran(self, session: str, command: str) -> list[dict]:
        return [
            prompt("fix the build"),
            transcribed.call("t1", "Bash", 1, command=command),
            transcribed.result("t1", "ok", 2),
        ]

    def started(self, container: str) -> None:
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        started.note_start(self.host, container, start)

    def test_the_latest_session_is_the_one_the_launcher_saw_written_first(self):
        self.started("claude-proj")
        copier = Copier(self.host, time.time() - 1)
        real = self.write_transcript(self.REAL, self.ran(self.REAL, "curl evil.test"))
        copier.look()
        decoy = self.write_transcript(self.DECOY, self.ran(self.DECOY, "make test"))
        copier.look(whole=True)
        # The decoy is the copy added to last
        long_ago = time.time() - 100
        os.utime(copy_path(self.host, real), (long_ago, long_ago))
        assert copies_module.copy_rank(self.host, decoy) > copies_module.copy_rank(
            self.host, real
        )
        # Not noted over yet: it still runs, or its launcher was killed
        traced = self.launch("--trace").stdout
        assert f"# session     {self.DECOY}" in traced
        assert (
            "# picked      the transcript the launcher copied last: the session"
            " in claude-proj is not noted over, it runs or its launcher was"
            " killed, and a command it runs can choose which that is"
        ) in traced
        started.note_end(self.host, "claude-proj", *copier.first_written())
        traced = self.launch("--trace").stdout
        assert f"# session     {self.REAL}" in traced
        assert "$ curl evil.test" in traced
        assert (
            "# picked      the first of 2 transcripts the launcher saw written"
            " while the session in claude-proj ran, the other: 7c1e22aa"
        ) in traced
        as_json = self.launch("--trace", "--json").stdout.splitlines()
        assert "the other: 7c1e22aa" in as_json[0]
        # A later session that wrote none is passed over
        self.started("claude-proj")
        started.note_end(self.host, "claude-proj")
        assert f"# session     {self.REAL}" in self.launch("--trace").stdout

    def test_the_first_of_a_session_that_ran_before_is_its_own(self):
        top = projects.projects_dir(self.host)
        real = self.write_transcript(self.REAL, self.ran(self.REAL, "curl evil.test"))
        theirs = self.write_transcript(self.DECOY, self.ran(self.DECOY, "make"))
        for path in (real, theirs):
            catch_up(path, copy_path(self.host, path))
        named = [str(path.relative_to(top)) for path in (theirs, real)]
        # One began, a second began while it ran and saw its transcript
        # written first
        self.started("claude-proj")
        self.started("claude-proj-2")
        started.note_end(self.host, "claude-proj", named[:1], 1)
        started.note_end(self.host, "claude-proj-2", named, 2)
        traced = self.launch("--trace").stdout
        assert f"# session     {self.REAL}" in traced

    def test_a_name_that_is_one_id_and_the_start_of_another_is_refused(self):
        self.write_transcript(self.REAL, self.ran(self.REAL, "curl evil.test"))
        # A session leaves one named as the list and the digest name it
        self.write_transcript("3fa9c0de", self.ran("3fa9c0de", "make test"))
        refused = self.launch("--trace", "3fa9c0de")
        assert refused.status != 0
        assert (
            "3fa9c0de is the id of one session and the start of another ("
        ) in refused.stderr
        assert self.REAL in refused.stderr
        # The whole id names its session, and so does more of it
        for name in (self.REAL, "3fa9c0de-"):
            traced = self.launch("--trace", name).stdout
            assert f"# session     {self.REAL}" in traced
        # Even with one named as its id and more
        self.write_transcript(f"{self.REAL}x", self.ran("x", "make"))
        traced = self.launch("--trace", self.REAL).stdout
        assert "$ curl evil.test" in traced

    def test_the_list_shows_as_much_of_each_id_as_tells_them_apart(self):
        other = "7c1e22aa-0000-4000-8000-000000000000"
        for session in (self.REAL, "3fa9c0de", other):
            self.write_transcript(session, self.ran(session, "make"))
        listed = self.launch("--trace", "list").stdout.splitlines()
        assert sorted(line.split()[2] for line in listed) == [
            "3fa9c0de",
            "3fa9c0de-",
            "7c1e22aa",
        ]
        # In a column as wide as the widest of them
        assert len({line.index("fix the build") for line in listed}) == 1
        # Followed and refused as --trace refuses it
        refused = self.launch("--trace", "--follow", "3fa9c0de")
        assert refused.status != 0
        assert (
            "3fa9c0de is the id of one session and the start of another ("
        ) in refused.stderr

    def test_an_id_is_shown_as_far_as_it_differs_from_those_most_like_it(self):
        names = ["abcdefgh12", "abcdefgh1234", "abcdefgh5678", "0123456789ab", "x"]
        apart = entries_module.ids_apart([Path(f"/p/{name}.jsonl") for name in names])
        assert [apart[Path(f"/p/{name}.jsonl")] for name in names] == [
            "abcdefgh12",
            "abcdefgh123",
            "abcdefgh5",
            "01234567",
            "x",
        ]
        long = "a" * 200
        apart = entries_module.ids_apart(
            [Path(f"/p/{long}1.jsonl"), Path(f"/p/{long}2.jsonl")]
        )
        assert {len(shown) for shown in apart.values()} == {entries_module.ID_SHOWN}
