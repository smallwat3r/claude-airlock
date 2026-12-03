"""Sessions started with --unlisted: noted by their id, passed over by
line mode's /resume and by --continue, and kept as any session is."""

from __future__ import annotations

import os
import sys

from chat_harness import LineModeTest
from harness import LauncherTest

from claude_airlock.report import unlisted
from claude_airlock.sandbox import claude_args

# Another session of the project, which is listed
KEPT = "3fa9c0de-0000-4000-8000-000000000001"
# One that is not
NOTED = "5b1e7a20-0000-4000-8000-000000000002"

# Played in place of the container: the session of the id the launcher
# gave claude writes its transcript
WRITES = """
import json, os
from pathlib import Path
with open(os.environ["FAKE_LOG"]) as log:
    run = [call for call in map(json.loads, log) if call[0] == "run"][-1]
named = (arg for arg in run if arg.startswith("--session-id="))
session = next(named).split("=", 1)[1]
transcripts = Path(os.environ["TRANSCRIPTS"])
transcripts.mkdir(parents=True, exist_ok=True)
said = {"type": "user", "message": {"content": "commit this"}}
(transcripts / f"{session}.jsonl").write_text(json.dumps(said) + "\\n")
Path(os.environ["SAID"]).write_text(session)
"""


class UnlistedTest(LauncherTest):
    def unlisted(self, *args: str):
        """Launch an unlisted session, played by WRITES, and the id it
        was given."""
        script = self.work / "session.py"
        script.write_text(WRITES)
        said = self.work / "said"
        result = self.launch(
            "--unlisted",
            *args,
            session=f"{sys.executable} {script}",
            TRANSCRIPTS=str(self.transcripts),
            SAID=str(said),
        )
        return result, said.read_text() if said.exists() else ""

    def noted(self) -> frozenset[str]:
        return unlisted.unlisted_sessions(self.host)

    def test_the_session_is_noted_by_the_id_claude_is_given_and_kept(self):
        result, session = self.unlisted()
        assert result.status == 0, result.stderr
        assert f"--session-id={session}" in result.command
        assert self.noted() == {session}
        # Nothing of it is removed, --trace has it as any
        assert (self.transcripts / f"{session}.jsonl").exists()
        listed = self.launch("--trace", "list")
        assert session[:8] in listed.stdout

    def test_a_session_is_not_noted_without_the_option(self):
        result = self.launch()
        assert result.status == 0, result.stderr
        assert not any(arg.startswith("--session-id") for arg in result.command)
        assert self.noted() == frozenset()

    def test_it_goes_with_line_mode_and_is_not_given_to_claude(self):
        result, session = self.unlisted("--line-mode", "--model", "opus")
        assert result.status == 0, result.stderr
        assert "--unlisted" not in result.command
        assert f"--session-id={session}" in result.command

    def test_it_is_for_a_new_session(self):
        for asked in (
            ["--resume", KEPT],
            ["--continue"],
            [f"--session-id={KEPT}"],
            ["mcp", "list"],
            ["--version"],
        ):
            result = self.launch("--unlisted", *asked)
            self.assert_refused(result, "--unlisted starts a new session of claude")

    def test_it_is_for_a_session_of_claude(self):
        result = self.launch("--unlisted", "--rebuild")
        self.assert_refused(result, "--unlisted is for a session of claude")
        assert "not with --rebuild" in result.stderr
        # Help is given all the same
        helped = self.launch("--unlisted", "--help")
        assert helped.status == 0, helped.stderr
        # After --shell it is bash's, as all that follows
        shell = self.launch("--shell", "--unlisted")
        assert shell.status == 0, shell.stderr
        assert shell.command[-1] == "--unlisted"
        assert self.noted() == frozenset()

    def test_continue_goes_on_with_the_latest_session_that_is_listed(self):
        kept = self.write_transcript(KEPT, [{"type": "user"}])
        latest = self.write_transcript(NOTED, [{"type": "user"}])
        os.utime(kept, (1000, 1000))
        os.utime(latest, (2000, 2000))
        # As it is while no session is unlisted
        result = self.launch("--continue", "--model", "opus")
        assert result.command[-3:] == ["--continue", "--model", "opus"]
        unlisted.note_unlisted(self.host, NOTED)
        for asked in ("--continue", "-c"):
            # The calls of this launch alone
            (self.work / "log").unlink()
            result = self.launch(asked, "--model", "opus")
            assert result.status == 0, result.stderr
            assert result.command[-3:] == [f"--resume={KEPT}", "--model", "opus"]

    def test_continue_is_left_to_claude_with_no_other_session(self):
        self.write_transcript(NOTED, [{"type": "user"}])
        unlisted.note_unlisted(self.host, NOTED)
        result = self.launch("--continue")
        assert result.command[-1] == "--continue"


class UnlistedChatTest(LineModeTest):
    def test_resume_does_not_list_an_unlisted_session(self):
        self.write_transcript(KEPT, [{"type": "user", "message": {"content": "hi"}}])
        noted = [{"type": "user", "message": {"content": "commit this"}}]
        self.write_transcript(NOTED, noted)
        unlisted.note_unlisted(self.host, NOTED)
        done = self.chat("/resume\n")
        assert done.returncode == 0, done.stderr
        assert KEPT[:8] in done.stdout
        assert NOTED[:8] not in done.stdout
        assert "commit this" not in done.stdout

    def test_one_can_still_be_resumed_by_its_id(self):
        self.write_transcript(NOTED, [{"type": "user"}])
        unlisted.note_unlisted(self.host, NOTED)
        done = self.chat(f"/resume {NOTED[:8]}\n")
        assert f"resuming {NOTED}" in done.stdout

    def test_one_resumed_from_an_unlisted_chat_is_listed(self):
        self.write_transcript(KEPT, [{"type": "user"}])
        done = self.chat(f"/resume {KEPT[:8]}\n", "--unlisted")
        assert done.returncode == 0, done.stderr
        first, second = self.session_calls()
        noted = [arg for arg in first if arg.startswith("--session-id=")]
        assert len(noted) == 1
        assert not any(arg.startswith("--session-id=") for arg in second)
        assert f"--resume={KEPT}" in second
        assert unlisted.unlisted_sessions(self.host) == {noted[0].split("=", 1)[1]}


class ArgumentsTest:
    def test_what_says_which_session_runs(self):
        for args in (
            ["--resume"],
            ["-r", KEPT],
            ["--continue"],
            ["-c"],
            [f"--session-id={KEPT}"],
            ["--fork-session"],
            ["--from-pr", "12"],
        ):
            assert claude_args.says_session(args), args
        assert not claude_args.says_session(["--model", "opus", "-p", "hi"])

    def test_what_makes_a_session(self):
        for args in ([], ["-p", "hi"], ["--model", "opus"]):
            assert claude_args.makes_a_session(args), args
        for args in (["mcp", "list"], ["--version"], ["-v"]):
            assert not claude_args.makes_a_session(args), args
