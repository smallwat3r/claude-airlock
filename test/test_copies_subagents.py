#!/usr/bin/env python3
"""The copies of the transcripts of subagents, and where Claude Code keeps
those of a project."""

from __future__ import annotations

import dataclasses
import json
import re
import time
import unittest.mock
from pathlib import Path

import pytest
from copies_harness import CopiedTest, call
from harness import LauncherTest, prompts_at

from claude_airlock import files, projects, settings
from claude_airlock.recording.transcripts import compared as compared_module
from claude_airlock.recording.transcripts import copier as copier_module
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.recording.transcripts.copies import copy_path, removed_subagents
from claude_airlock.sandbox.mounts import history


class SubagentsTest(CopiedTest):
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
