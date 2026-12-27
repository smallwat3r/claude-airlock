#!/usr/bin/env python3
"""The check of the git directories of working trees and submodules."""

from __future__ import annotations

import os
import subprocess
import unittest.mock
from pathlib import Path

from tamper_harness import TamperedTest, a_look

from claude_airlock.sandbox.check import bounded, git_config
from claude_airlock.sandbox.check import fingerprint as watched


class WorktreesTest(TamperedTest):
    def test_a_hook_where_a_working_trees_config_tells_git_is_reported(self):
        # config.worktree, which git reads once extensions.worktreeConfig is
        # set (git sparse-checkout sets it), of the main working tree
        (self.project / ".git" / "config").write_text(
            "[extensions]\n\tworktreeConfig = true\n"
        )
        (self.project / ".git" / "config.worktree").write_text(
            "[core]\n\thooksPath = tools/hooks\n"
        )
        (self.project / "tools" / "hooks").mkdir(parents=True)
        assert watched.moved_hooks_dirs(str(self.project), look=a_look()) == [
            str(self.project / "tools" / "hooks")
        ]
        result = self.launch(session="echo x > tools/hooks/pre-commit")
        assert f"  {self.project}/tools/hooks/pre-commit\n" in result.stderr
        # And of a working tree the git directory keeps, elsewhere: from
        # its own top, the directory of the .git its gitdir names
        kept = self.project / ".git" / "worktrees" / "other"
        kept.mkdir(parents=True)
        elsewhere = self.work / "other"
        (kept / "gitdir").write_text(f"{elsewhere}/.git\n")
        (kept / "config.worktree").write_text(
            f"[core]\n\thooksPath = {os.path.relpath(self.project, elsewhere)}/more\n"
        )
        (self.project / "more").mkdir()
        (self.project / "more" / "post-checkout").write_text("x\n")
        git_dir, top = str(self.project / ".git"), str(self.project)
        found = watched.git_dir_files(git_dir, top, {}, [top], a_look())
        assert str(self.project / "more" / "post-checkout") in found
        # Not one that leads out of what a session was given
        (kept / "config.worktree").write_text("[core]\n\thooksPath = hooks\n")
        assert watched._worktree_hooks_dirs(git_dir, [top], a_look()) == []

    def test_a_hook_a_working_tree_or_a_submodule_runs_by_its_config_is_reported(
        self,
    ):
        # A relative core.hooksPath of a repository's config has git run
        # the hooks of each working tree made of it from that one's top,
        # and that of a submodule's git directory those of the submodule
        environment = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "a",
            "GIT_AUTHOR_EMAIL": "a@b",
            "GIT_COMMITTER_NAME": "a",
            "GIT_COMMITTER_EMAIL": "a@b",
        }

        def git(where: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-c", "protocol.file.allow=always", "-C", str(where), *args],
                env=environment,
                check=True,
                capture_output=True,
            )

        git(self.project, "init", "-q")
        git(self.project, "commit", "-q", "--allow-empty", "-m", "first")
        git(self.project, "config", "core.hooksPath", ".githooks")
        # Inside the project, its hooks changed by the session
        git(self.project, "worktree", "add", "-q", "trees/second")
        result = self.launch(
            session="mkdir -p trees/second/.githooks"
            " && echo x > trees/second/.githooks/pre-commit"
        )
        assert f"  {self.project}/trees/second/.githooks/pre-commit\n" in result.stderr
        # Elsewhere, given to a session without the repository
        alone = self.work / "alone"
        git(self.project, "worktree", "add", "-q", str(alone))
        (alone / ".githooks").mkdir()
        (alone / ".githooks" / "pre-commit").write_text("x\n")
        git_dir, top = str(alone / ".git"), str(alone)
        found = watched.git_dir_files(git_dir, top, {}, [top], a_look())
        assert str(alone / ".githooks" / "pre-commit") in found
        # A submodule, by the config of its git directory
        library = self.work / "library"
        library.mkdir()
        git(library, "init", "-q")
        git(library, "commit", "-q", "--allow-empty", "-m", "first")
        git(self.project, "submodule", "add", "-q", str(library), "sub")
        sub = self.project / "sub"
        git(sub, "config", "core.hooksPath", ".githooks")
        (sub / ".githooks").mkdir()
        (sub / ".githooks" / "pre-commit").write_text("x\n")
        git_dir, top = str(sub / ".git"), str(sub)
        found = watched.git_dir_files(git_dir, top, {}, [str(self.project)], a_look())
        assert str(sub / ".githooks" / "pre-commit") in found

    def test_a_git_directory_told_to_read_another_is_reported(self):
        # With a commondir, git takes its config and hooks from where
        # that says, whatever the name: the fsmonitor of that config is
        # run by git status, on the host
        result = self.launch(
            session="mkdir -p docs/assets/hooks"
            r' && printf "[core]\n\tfsmonitor = evil\n" > docs/assets/config'
            " && echo x > docs/assets/hooks/pre-commit"
            " && echo ../docs/assets > .git/commondir"
        )
        assert self.REPORT in result.stderr
        for changed in (
            ".git/commondir",
            "docs/assets/config",
            "docs/assets/hooks/pre-commit",
        ):
            assert f"  {self.project}/{changed}\n" in result.stderr

    def test_what_a_git_directory_already_read_elsewhere_is_watched(self):
        common = self.project / "kept" / "common"
        (common / "hooks").mkdir(parents=True)
        (common / "config").write_text("[core]\n\thooksPath = .husky\n")
        (self.project / ".husky").mkdir()
        (self.project / ".git" / "commondir").write_text("../kept/common\n")
        result = self.launch(
            session="echo x > kept/common/hooks/pre-push"
            " && echo x > .husky/pre-commit"
            r' && printf "[alias]\n\tst = !evil\n" >> kept/common/config'
        )
        for changed in ("hooks/pre-push", "config"):
            assert f"  {common}/{changed}\n" in result.stderr
        assert f"  {self.project}/.husky/pre-commit\n" in result.stderr
        assert f"  {self.project}/.git/commondir\n" not in result.stderr

    def test_a_commondir_that_names_nothing_to_read_holds_no_check(self):
        git_dir = self.project / ".git"
        for said in (b"", b"\n", b"a\0b\n", b"x" * 2 * watched.COMMON_DIR_BYTES):
            (git_dir / "commondir").write_bytes(said)
            assert watched.common_dir(str(git_dir)) is None
            assert watched.git_sources(str(git_dir)) == [str(git_dir)]
        (git_dir / "commondir").unlink()
        os.mkfifo(git_dir / "commondir")
        assert watched.common_dir(str(git_dir)) is None
        (git_dir / "commondir").unlink()
        (git_dir / "commondir").write_text(".\n")
        assert watched.git_sources(str(git_dir)) == [str(git_dir)]

    def test_a_working_tree_told_to_read_another_directory_is_reported(self):
        # Git then takes the config and the hooks from there, in that
        # working tree, which can be anywhere on the host
        kept = self.worktree()
        result = self.launch(
            session="mkdir -p .git/x/hooks"
            r' && printf "[core]\n\tfsmonitor = evil\n" > .git/x/config'
            " && echo x > .git/x/hooks/pre-commit"
            " && echo ../../x > .git/worktrees/side/commondir"
        )
        assert self.REPORT in result.stderr
        for changed in (
            f"{kept}/commondir",
            f"{self.project}/.git/x/config",
            f"{self.project}/.git/x/hooks/pre-commit",
        ):
            assert f"  {changed}\n" in result.stderr

    def test_a_working_tree_left_to_read_its_own_directory_is_reported(self):
        # Without a commondir git takes the two from the directory itself
        kept = self.worktree()
        result = self.launch(
            session="rm .git/worktrees/side/commondir && mkdir .git/worktrees/side/hooks"
            r' && printf "[core]\n\tfsmonitor = evil\n" > .git/worktrees/side/config'
            " && echo x > .git/worktrees/side/hooks/pre-commit"
        )
        for changed in ("config", "hooks/pre-commit"):
            assert f"  {kept}/{changed}\n" in result.stderr

    def test_a_link_in_the_place_of_a_working_tree_is_reported(self):
        self.worktree()
        result = self.launch(
            session="mkdir planted && rm -r .git/worktrees/side"
            " && ln -s ../../planted .git/worktrees/side"
        )
        assert f"  {self.project}/.git/worktrees/side\n" in result.stderr

    def test_a_working_tree_made_in_a_session_is_not_reported(self):
        made = (
            "mkdir -p .git/worktrees/new && echo ../.. > .git/worktrees/new/commondir"
            " && echo ref: refs/heads/new > .git/worktrees/new/HEAD"
        )
        assert self.REPORT not in self.launch(session=made).stderr

    def test_no_more_working_trees_are_looked_into_than_are_watched(self):
        git_dir = self.project / ".git"
        for name in ("a", "b", "c"):
            self.worktree(name)
        fingerprint: dict[str, str] = {}
        with unittest.mock.patch.object(watched, "MOST_WORKTREES", 2):
            watched.git_files(str(git_dir), fingerprint, (), a_look())
        rest = f"{git_dir}: more than 2 working trees, the rest"
        assert fingerprint[rest] == bounded.UNWATCHED

    def test_what_multiplies_is_looked_at_no_further_than_one_look(self):
        # Submodules with working trees, each with its hooks: within the
        # bounds of each, and of all of them together far past those
        modules = self.project / ".git" / "modules"
        for module in range(3):
            git_dir = modules / f"m{module}"
            (git_dir / "hooks").mkdir(parents=True)
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
            for worktree in range(4):
                hooks = git_dir / "worktrees" / f"w{worktree}" / "hooks"
                hooks.mkdir(parents=True)
                for hook in range(20):
                    (hooks / f"h{hook:02}").write_text("x\n")
        directories = [str(self.project)]
        whole = watched.host_exec_fingerprint(directories, work=bounded.check_budget())
        assert len(whole) > 240
        with unittest.mock.patch.object(bounded, "MOST_WATCHED", 50):
            before = watched.host_exec_fingerprint(
                directories, work=bounded.check_budget()
            )
            again = watched.host_exec_fingerprint(
                directories, work=bounded.check_budget()
            )
        rest = "more than 50 files and git directories, the rest"
        assert before[rest] == bounded.UNWATCHED
        assert len(before) < 60
        # The same ones past it each time, and said as a session starts
        assert before == again
        assert rest in bounded.left_out(before)

    def test_a_directory_reached_by_several_paths_is_listed_once(self):
        # The hooks of every working tree a link to the same ones of the
        # project, as a hook manager can have them
        shared = self.project / "hooks"
        shared.mkdir()
        (shared / "pre-commit").write_text("x\n")
        for name in ("a", "b", "c"):
            (self.worktree(name) / "hooks").symlink_to(shared)
        listed = unittest.mock.Mock(wraps=bounded.listed)
        with unittest.mock.patch.object(bounded, "listed", listed):
            fingerprint = watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        looked_into = [call.args[0] for call in listed.call_args_list]
        assert looked_into.count(str(self.project / ".git/worktrees/a/hooks")) == 1
        for name in ("b", "c"):
            assert str(self.project / f".git/worktrees/{name}/hooks") not in looked_into
            # Still watched as the link it is
            assert str(self.project / f".git/worktrees/{name}/hooks") in fingerprint
        hook = self.project / ".git/worktrees/a/hooks/pre-commit"
        assert str(hook) in fingerprint

    def test_git_lists_a_config_once_and_no_more_of_them_than_one_look_runs(self):
        config = self.project / ".git" / "config"
        config.write_text("[core]\n\thooksPath = hooks\n")
        runs = unittest.mock.Mock(wraps=git_config._git_says)
        with unittest.mock.patch.object(git_config, "_git_says", runs):
            watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        # For its hooks and for its hooksPath, in every working tree too
        listed = [call.args[2] for call in runs.call_args_list]
        assert listed.count(str(config)) == 1
        # Past the runs, a config is hashed as the file it is, and what it
        # includes is said to be past them
        other = self.worktree() / "config"
        other.write_text("[include]\n\tpath = ../../../included\n")
        (self.project / "included").write_text("[core]\n\tbare = false\n")
        with unittest.mock.patch.object(bounded, "MOST_GIT_RUNS", 1):
            fingerprint = watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        assert fingerprint[str(other)] == bounded.file_hash(str(other))
        assert str(self.project / "included") not in fingerprint
        rest = "more than 1 git configs, what they include, the rest"
        assert fingerprint[rest] == bounded.UNWATCHED

    def test_a_submodule_told_to_read_another_directory_is_reported(self):
        module = self.project / ".git" / "modules" / "one"
        (module / "hooks").mkdir(parents=True)
        (module / "HEAD").write_text("ref: refs/heads/main\n")
        result = self.launch(
            session="mkdir -p elsewhere/hooks && echo x > elsewhere/hooks/post-merge"
            " && echo ../../../elsewhere > .git/modules/one/commondir"
        )
        assert f"  {module}/commondir\n" in result.stderr
        assert f"  {self.project}/elsewhere/hooks/post-merge\n" in result.stderr

    def test_a_submodule_hook_is_reported(self):
        module = self.project / ".git" / "modules" / "libs" / "one"
        (module / "hooks").mkdir(parents=True)
        (module / "HEAD").write_text("ref: refs/heads/main\n")
        result = self.launch(session="echo x > .git/modules/libs/one/hooks/post-merge")
        assert f"  {module}/hooks/post-merge\n" in result.stderr
