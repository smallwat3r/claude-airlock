#!/usr/bin/env python3
"""What a session is left to see of what Claude Code remembers: its own
project's history, not that of the others."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import pytest
from harness import LauncherTest

from claude_airlock import projects
from claude_airlock.errors import Fatal
from claude_airlock.files import Unopened
from claude_airlock.sandbox.mounts import history

CLAUDE = "/home/sandbox/.claude"


def _opened(directory: Path) -> None:
    """Give a directory a check closed back to the user, while it is one."""
    if directory.is_dir() and not directory.is_symlink():
        directory.chmod(0o700)


class HistoryTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def projects_kept(self, sandbox: None) -> None:
        self.projects = self.home / ".claude" / "projects"
        self.own = self.transcripts.name
        for name in (
            self.own,
            f"{self.own}--claude-worktrees-fix",
            # Another project whose name starts like this one's
            f"{self.own}-other",
            "-somewhere-else",
            "odd:name",
        ):
            (self.projects / name).mkdir(parents=True)
        (self.projects / "a-file").touch()
        lines = [
            {"display": "mine", "project": str(self.project)},
            {"display": "theirs", "project": "/somewhere/else"},
        ]
        (self.home / ".claude" / "history.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines) + "not json\n"
        )

    def covered(self, flags: list[str]) -> list[str]:
        """The directories of projects that an empty one is mounted over."""
        empty = f"--volume={self.state / 'history' / 'empty'}:{CLAUDE}/projects/"
        return [
            flag[len(empty) : -len(":ro,z")]
            for flag in flags
            if flag.startswith(empty) and flag.endswith(":ro,z")
        ]

    def test_the_transcripts_of_other_projects_are_covered(self):
        flags = self.launch().flags
        # In the order of their names, which that of the project's place decides
        others = sorted(["-somewhere-else", f"{self.own}-other"])
        assert self.covered(flags) == others

    def test_what_is_kept_per_project_is_mounted_in_place_of_the_shared(self):
        flags = self.launch().flags
        (store,) = (self.state / "history").glob("proj-*")
        for name in ("file-history", "paste-cache", "history.jsonl"):
            assert f"--volume={store / name}:{CLAUDE}/{name}:z" in flags
        # What each is mounted over is there, docker would make it as root
        assert (self.base / "file-history").is_dir()
        assert (self.base / "history.jsonl").is_file()
        # And the host's are not made for it
        assert not (self.home / ".claude" / "file-history").exists()
        assert store.stat().st_mode & 511 == 448

    def test_the_prompt_history_starts_from_the_projects_own_lines(self):
        self.launch()
        (kept,) = (self.state / "history").glob("proj-*/history.jsonl")
        assert [
            json.loads(line)["display"] for line in kept.read_text().splitlines()
        ] == ["mine"]
        # And is not started again by a later session
        kept.write_text("")
        self.launch()
        assert kept.read_text() == ""

    def test_a_directory_mounted_next_to_the_project_brings_no_history(self):
        flags = self.launch("--add-dir", str(self.home / "ref")).flags
        assert "-somewhere-else" in self.covered(flags)

    def test_shared_when_asked_for(self):
        flags = self.launch(CLAUDE_AIRLOCK_SHARED_HISTORY="1").flags
        assert self.covered(flags) == []
        assert "--env=CLAUDE_AIRLOCK_SHARED_HISTORY=1" in flags
        # The host's, which are no longer there with all of its ~/.claude
        shared = self.home / ".claude"
        for name in ("file-history", "paste-cache", "history.jsonl"):
            assert f"--volume={shared / name}:{CLAUDE}/{name}:z" in flags
        assert (shared / "paste-cache").is_dir()
        assert not list((self.state / "history").glob("proj-*"))

    def test_a_shared_history_a_session_made_lead_elsewhere_ends_the_launch(self):
        # The prompt history kept in a repository a session was given, and
        # linked to from ~/.claude: the session made it a link to a key,
        # then to where nothing is yet, for the launcher to make a file
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        shared = self.home / ".claude" / "history.jsonl"
        shared.rename(dotfiles / "history.jsonl")
        shared.symlink_to(dotfiles / "history.jsonl")
        launched = self.launch(
            "--add-dir", str(dotfiles), CLAUDE_AIRLOCK_SHARED_HISTORY="1"
        )
        assert launched.status == 0, launched.stderr
        assert f"--volume={shared}:{CLAUDE}/history.jsonl:z" in launched.flags
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("a key\n")
        planted = self.home / ".config" / "autostart" / "planted.desktop"
        for leads_to in (key, planted):
            (dotfiles / "history.jsonl").unlink()
            (dotfiles / "history.jsonl").symlink_to(leads_to)
            (self.work / "log").unlink()
            self.assert_refused(
                self.launch(CLAUDE_AIRLOCK_SHARED_HISTORY="1"),
                f"refusing to mount {shared}: it is, or goes through, a link out of"
                f" {dotfiles}, which a session could have made",
            )
        assert not planted.exists()
        assert not planted.parent.exists()

    def test_more_other_projects_than_can_be_covered_end_the_launch(self):
        # A session that can write ~/.claude/projects can make any number,
        # each a mount: docker would be given more than the system takes
        with mock.patch.object(history, "MOST_COVERED", 2):
            assert len(history._other_projects(self.host)) == 2
        with (
            mock.patch.object(history, "MOST_COVERED", 1),
            pytest.raises(
                Fatal,
                match=f"more than 1 directories of other projects in {self.projects}",
            ),
        ):
            history._other_projects(self.host)

    @pytest.mark.skipif(os.getuid() == 0, reason="no directory is closed to root")
    def test_projects_that_cannot_be_listed_end_the_launch(self):
        # A session can take the right to list them away, for the next one
        # to start with none of them covered, and give it back then
        self.cleanup.callback(self.projects.chmod, 0o700)
        for mode in (0o000, 0o300):
            self.projects.chmod(mode)
            result = self.launch()
            assert result.status != 0
            assert f"{self.projects} cannot be listed" in result.stderr
            assert f"chmod u+rwx {self.projects}" in result.stderr
            assert not [call for call in result.calls if call[0] == "run"]
        self.projects.chmod(0o700)
        assert self.covered(self.launch().flags)

    @pytest.mark.skipif(os.getuid() == 0, reason="no directory is closed to root")
    def test_the_projects_own_transcripts_closed_end_the_launch(self):
        # A session can take away the rights to the project's own
        # transcripts, for the next session to keep none: covered as a
        # directory that may hold secrets when closed, or mounted as it is
        # once the copier gives back the right to read it
        worktree = self.projects / f"{self.own}--claude-worktrees-fix"
        for directory, modes in (
            (self.transcripts, (0o000, 0o500)),
            (worktree, (0o000, 0o500)),
            (self.projects, (0o500,)),
        ):
            self.cleanup.callback(_opened, directory)
            for mode in modes:
                for shared in ("0", "1"):
                    directory.chmod(mode)
                    launched = self.launch(CLAUDE_AIRLOCK_SHARED_HISTORY=shared)
                    self.assert_refused(launched, f"chmod u+rwx {directory}")
                    assert "a session may have made it so" in launched.stderr
                    assert "files of secrets" not in launched.stderr
            directory.chmod(0o700)
        # Nor a link in the place of the project's own, which Claude Code
        # would write through, and the launcher copies nothing through
        self.transcripts.rmdir()
        self.transcripts.symlink_to(self.projects / "-somewhere-else")
        for shared in ("0", "1"):
            self.assert_refused(
                self.launch(CLAUDE_AIRLOCK_SHARED_HISTORY=shared),
                f"{self.transcripts} is no directory, where Claude Code keeps the"
                " transcripts of this project",
            )
        # One that is not there Claude Code makes
        self.transcripts.unlink()
        launched = self.launch()
        assert launched.status == 0, launched.stderr
        assert self.own not in self.covered(launched.flags)

    def test_no_more_of_the_prompt_history_is_read_than_its_end(self):
        shared = self.home / ".claude" / "history.jsonl"
        lines = [
            {"display": f"mine {n}", "project": str(self.project)} for n in range(50)
        ]
        shared.write_text("".join(json.dumps(line) + "\n" for line in lines))
        kept = [json.loads(line)["display"] for line in history._own_prompts(self.host)]
        assert kept == [line["display"] for line in lines]
        # The latest, those of its end, and no line cut at its start
        width = len(json.dumps(lines[-1])) + 1
        with mock.patch.object(history, "PROMPTS_READ", 3 * width + 5):
            kept = history._own_prompts(self.host)
        assert [json.loads(line)["display"] for line in kept] == [
            "mine 47",
            "mine 48",
            "mine 49",
        ]
        with mock.patch.object(history, "MOST_PROMPTS", 2):
            kept = history._own_prompts(self.host)
        assert [json.loads(line)["display"] for line in kept] == ["mine 48", "mine 49"]

    def test_a_prompt_history_that_is_no_file_holds_no_launch(self):
        shared = self.home / ".claude" / "history.jsonl"
        shared.unlink()
        os.mkfifo(shared)
        assert history._own_prompts(self.host) == []

    def test_the_directories_of_worktrees_are_the_projects_own(self):
        worktree = self.projects / f"{self.own}--claude-worktrees-fix"
        # Covered as none of another project's, and taken as the project's
        # own where its transcripts are looked for, as they are made
        assert history.own_names(self.host) >= {self.own}
        assert worktree.name not in history.own_names(self.host)
        assert history.is_own(worktree.name, {self.own})
        assert worktree in projects.transcript_dirs(self.host)
        later = self.projects / f"{self.own}--claude-worktrees-later"
        later.mkdir()
        assert later in projects.transcript_dirs(self.host)
        # Not what Claude Code remembers the project by, it keeps that by
        # the repository's main checkout
        assert not [
            memory
            for memory in projects.memory_dirs(self.host)
            if projects.WORKTREE_MARK in memory
        ]
        # Not through a link in the place of one
        later.rmdir()
        later.symlink_to(self.projects / "-somewhere-else")
        listed = projects.listed_transcripts(self.host)
        assert later not in projects.transcript_dirs(self.host)
        assert listed.unlisted == {later: Unopened.LINK}

    def test_the_directory_claude_code_names_a_project_by_is_not_covered(self):
        below = "/".join(["a-directory-with-a-long-name"] * 8)
        # As Claude Code names them, see test_copies.py: cut past 200
        # characters with a hash added, two dashes for a character past
        # the Basic Multilingual Plane
        dashed = "-home-sandbox-" + below.replace("/", "-")
        for path, own, not_its in [
            (below, f"{dashed[:200]}-18rohm", dashed),
            ("code/\U0001f600x", "-home-sandbox-code---x", "-home-sandbox-code--x"),
        ]:
            project = self.home / path
            project.mkdir(parents=True)
            for name in (own, not_its):
                (self.projects / name).mkdir()
            launched = self.launch(cwd=project)
            assert launched.status == 0, launched.stderr
            covered = self.covered(launched.flags)
            assert own not in covered
            assert not_its in covered
            assert self.own in covered
            # The docker calls of the next launch alone
            (self.work / "log").unlink()
