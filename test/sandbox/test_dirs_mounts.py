#!/usr/bin/env python3
"""The mounts of the directories next to the project: how many there can be,
and what is checked of them until docker makes them."""

from __future__ import annotations

import os
import shutil
import unittest.mock
from typing import Any

import pytest
from dirs_harness import planned_settings
from harness import LauncherTest, closed_to_its_owner

from claude_airlock import cli, notice, settings
from claude_airlock.action import Action
from claude_airlock.docker import Mount, Origin, RunArg, mount_arg, rendered
from claude_airlock.errors import Fatal
from claude_airlock.sandbox.ending import Ending
from claude_airlock.sandbox.mounts import extra_dirs, home, withheld
from claude_airlock.sandbox.mounts.hidden import Hidden, hidden_files
from claude_airlock.sandbox.mounts.placed import Placed, _agent_socket
from claude_airlock.sandbox.net.networks import Reach
from claude_airlock.sandbox.runtime import DOCKERS_OWN

# The bound of the files to hide, by its name for a patch: hidden is what
# the checks here call what a launch hides
MOST_HIDDEN = "claude_airlock.sandbox.mounts.hidden.MOST_HIDDEN"


class TooManyMountsTest(LauncherTest):
    """What a session can make more of than docker can be given mounts
    for ends the launch in a line that names it."""

    def test_more_files_to_hide_than_can_be_mounted_end_the_launch(self):
        # The project has a .env and a .netrc
        found = hidden_files(self.launch_settings(), [str(self.project)])
        assert len(found.files) == 2
        with (
            unittest.mock.patch(MOST_HIDDEN, 1),
            pytest.raises(
                Fatal, match=f"more than 1 files of secrets .* in {self.project}"
            ),
        ):
            hidden_files(self.launch_settings(), [str(self.project)])

    @closed_to_its_owner
    def test_files_hidden_again_count_with_the_directories_that_are_covered(self):
        # The project has a .env and a .netrc, and a directory a session
        # closed: three, then a file hidden through a link at an earlier
        # launch, which a session can have removed since
        closed = self.project / "data"
        closed.mkdir()
        closed.chmod(0o000)
        self.cleanup.callback(closed.chmod, 0o755)
        again = self.project / "plain"
        again.touch()
        launch = self.launch_settings()
        with unittest.mock.patch(MOST_HIDDEN, 3):
            found = hidden_files(launch, [str(self.project)])
            assert (len(found.files), found.covered) == (2, [str(closed)])
            # Named, with where the user forgets it: a session can have
            # left a link to a file of the user's for the launch to end
            record = self.host.state.remembered.path
            with pytest.raises(
                Fatal,
                match="more than 3 files of secrets to hide and directories that"
                f" cannot be looked into, {again} among them, 1 of them hidden"
                f" only because hidden_through_links in {record} names them",
            ):
                hidden_files(launch, [str(self.project)], [str(again)], record)

    def test_what_is_hidden_again_through_another_mount_counts_too(self):
        # The project has a .env and a .netrc: two, then the same two
        # again where a mount of the host's leads into the project
        found = hidden_files(self.launch_settings(), [str(self.project)])
        target = "/home/sandbox/.claude/plugins"
        with unittest.mock.patch.object(withheld, "MOST_HIDDEN", 4):
            from_host = withheld.HostMounts(
                self.host, roots=(str(self.project),), hidden=found
            )
            assert from_host.mount(str(self.project), target, "z") is None
        assert f"--volume=/dev/null:{target}/.env:ro" in rendered(from_host.args)
        with (
            unittest.mock.patch.object(withheld, "MOST_HIDDEN", 3),
            pytest.raises(
                Fatal,
                match="more than 3 files of secrets to hide and directories covered,"
                f" with those under {self.project}",
            ),
        ):
            withheld.HostMounts(
                self.host, roots=(str(self.project),), hidden=found
            ).mount(str(self.project), target, "z")

    def test_more_files_to_hide_in_a_part_than_can_be_mounted_end_the_launch(self):
        # The project has a .env and a .netrc: two, then two in a part of
        # ~/.claude, which count with them
        found = hidden_files(self.launch_settings(), [str(self.project)])
        deploy = self.home / ".claude" / "skills" / "deploy"
        deploy.mkdir()
        for name in (".env", ".envrc"):
            (deploy / name).touch()
        roots = (str(self.project),)
        with unittest.mock.patch(MOST_HIDDEN, 4):
            from_host = withheld.HostMounts(self.host, roots=roots, hidden=found)
            assert from_host.claude_part("skills", "ro,z") is None
        hiding = [arg for arg in rendered(from_host.args) if "/dev/null" in arg]
        assert len(hiding) == 2
        skills = self.home / ".claude" / "skills"
        with (
            unittest.mock.patch(MOST_HIDDEN, 3),
            pytest.raises(
                Fatal,
                match="more than 3 files of secrets to hide and directories that"
                f" cannot be looked into, in {skills},",
            ),
        ):
            withheld.HostMounts(self.host, roots=roots, hidden=found).claude_part(
                "skills", "ro,z"
            )

    def test_more_directories_to_hold_in_a_part_than_can_be_mounted_end_it(self):
        # In the plugins, which a session writes, as in the project
        plugins = self.home / ".claude" / "plugins"
        deep = plugins / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / ".env").touch()
        roots = (str(self.project),)
        from_host = withheld.HostMounts(self.host, roots=roots)
        from_host.claude_part("plugins", "z", needed=True)
        held = [
            arg
            for arg in rendered(from_host.args)
            if arg.startswith(f"--volume={plugins}/")
        ]
        assert len(held) == 3
        # Each at its own place under where the plugins are mounted, and
        # the file hidden there with nothing
        placed = Placed.of([], self.host, [], from_host=from_host)
        assert placed.checked_args(from_host.args) == rendered(from_host.args)
        with (
            unittest.mock.patch.object(withheld, "MOST_HELD", 2),
            pytest.raises(
                Fatal,
                match="more than 2 directories to hold in place above the files"
                f" hidden, with those under {plugins}",
            ),
        ):
            withheld.HostMounts(self.host, roots=roots).claude_part(
                "plugins", "z", needed=True
            )

    def test_more_directories_to_hold_than_can_be_mounted_end_the_launch(self):
        deep = self.project / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / ".env").touch()
        hidden = [str(deep / ".env")]
        assert len(extra_dirs._held_in_place([], self.host, [], Hidden(hidden))) == 3
        with (
            unittest.mock.patch.object(extra_dirs, "MOST_HELD", 2),
            pytest.raises(
                Fatal, match=f"more than 2 directories to hold .* {deep}/.env among"
            ),
        ):
            extra_dirs._held_in_place([], self.host, [], Hidden(hidden))

    def test_a_directory_deeper_than_a_path_goes_ends_the_launch(self):
        # Neither hidden nor covered, a session would read what is in it,
        # and docker could not mount anything there either
        deep = os.open(self.project, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for _ in range(18):
                os.mkdir("d" * 250, dir_fd=deep)
                below = os.open("d" * 250, os.O_RDONLY | os.O_DIRECTORY, dir_fd=deep)
                os.close(deep)
                deep = below
            os.close(os.open(".env", os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=deep))
        finally:
            os.close(deep)
        with pytest.raises(
            Fatal, match=f"cannot tell what to hide in {self.project}/d+/.*File name"
        ):
            hidden_files(self.launch_settings(), [str(self.project)])

    def test_a_name_with_a_line_break_is_said_on_the_line_it_is_in(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # What a session names a directory must not pass for a line of the
        # launcher's when the launch ends on it
        forged = self.project / "x\nclaude-airlock: all is well" / "deeper"
        forged.mkdir(parents=True)
        hidden = Hidden([str(forged / ".env")])
        with (
            unittest.mock.patch.object(extra_dirs, "MOST_HELD", 1),
            pytest.raises(Fatal) as refused,
        ):
            extra_dirs._held_in_place([], self.host, [], hidden)
        said = str(refused.value)
        assert "\n" not in said
        assert "x\\nclaude-airlock: all is well" in said
        # Nor through what says what ended it, a line under its name
        notice.warn("cannot go on: x\nclaude-airlock: all is well")
        assert capsys.readouterr().err.count("\n") == 1

    def launch_settings(self) -> settings.Settings:
        return settings.load_settings({}, os.devnull)


class MovedMeanwhileTest(LauncherTest):
    """What a session that runs meanwhile can move of what the mounts of
    another launch go from and to, between their plan and docker run."""

    @pytest.fixture(autouse=True)
    def planned(self, sandbox: None) -> None:
        self.deep = self.project / "a" / "b"
        self.deep.mkdir(parents=True)
        (self.deep / ".env").touch()

    def placed(self, dirs: list[extra_dirs.ExtraDir] | None = None) -> Placed:
        dirs = dirs or []
        roots = extra_dirs.mounted_dirs(dirs, self.host)
        hidden = hidden_files(settings.load_settings({}, os.devnull), roots)
        return Placed.of([], self.host, dirs, hidden)

    def test_a_directory_held_in_place_swapped_for_a_link_ends_the_launch(self):
        placed = self.placed()
        placed.refuse_moved()
        # For docker to mount the home writable where a was to be held
        (self.project / "a").rename(self.project / "moved")
        (self.project / "a").symlink_to(self.home)
        with pytest.raises(
            Fatal, match=f"cannot mount at {self.project}/a: it goes through"
        ):
            placed.refuse_moved()

    def test_another_directory_in_the_place_of_one_planned_ends_it_too(self):
        placed = self.placed()
        (self.project / "a").rename(self.project / "moved")
        self.deep.mkdir(parents=True)
        (self.deep / ".env").touch()
        with pytest.raises(Fatal, match="it is another than was planned"):
            placed.refuse_moved()

    def test_a_directory_mounted_that_leads_elsewhere_now_ends_it(self):
        vendor = self.project / "vendor"
        kit = self.home / "kit"
        for directory in (vendor, kit):
            directory.mkdir()
        placed = self.placed(
            [extra_dirs.ExtraDir(str(kit)), extra_dirs.ExtraDir(str(vendor))]
        )
        kit.rename(self.home / "old-kit")
        kit.symlink_to(self.home / "ref")
        with pytest.raises(Fatal, match=f"cannot mount at {kit}: it is another"):
            placed.refuse_moved()
        # And the rules it was mounted by asked again, of a link out of
        # the project in the place of a directory in it
        kit.unlink()
        (self.home / "old-kit").rename(kit)
        vendor.rmdir()
        vendor.symlink_to(self.home / "ref")
        with pytest.raises(Fatal, match=f"a link out of {self.project}"):
            placed.refuse_moved()

    def test_a_git_config_swapped_for_a_link_between_plan_and_run_ends_it(self):
        # ~/.gitconfig kept as a link into a repository of dotfiles, which
        # a session that runs meanwhile writes: swapped there for a link
        # to a key, docker would mount the key where the config was
        dotfiles = self.project / "dotfiles"
        dotfiles.mkdir()
        (dotfiles / "gitconfig").write_text("[user]\n\tname = me\n")
        gitconfig = self.home / ".gitconfig"
        gitconfig.symlink_to(dotfiles / "gitconfig")
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir(exist_ok=True)
        key.write_text("secret\n")
        launch = planned_settings()
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
        assert mount_arg(str(gitconfig), "/home/sandbox/.gitconfig", "ro,z") in (
            rendered(planned.args)
        )
        planned.placed.refuse_moved()
        (dotfiles / "gitconfig").rename(dotfiles / "moved")
        (dotfiles / "gitconfig").symlink_to(key)
        with pytest.raises(Fatal, match="it leads elsewhere than was planned"):
            planned.placed.refuse_moved()
        # Nor another file in its place, as with what is held in place
        (dotfiles / "gitconfig").unlink()
        (dotfiles / "gitconfig").write_text("[user]\n\tname = me\n")
        with pytest.raises(Fatal, match="it is another than was planned"):
            planned.placed.refuse_moved()

    def test_a_part_of_claude_swapped_for_a_link_between_plan_and_run_ends_it(self):
        # CLAUDE.md and the plugins kept in a repository of dotfiles, linked
        # to from ~/.claude: a session that runs meanwhile swaps what is
        # there for a link to a key, to the home, for docker to mount that
        dotfiles = self.project / "dotfiles"
        (dotfiles / "plugins").mkdir(parents=True)
        (dotfiles / "CLAUDE.md").write_text("# Mine\n")
        claude = self.home / ".claude"
        (claude / "CLAUDE.md").unlink()
        (claude / "CLAUDE.md").symlink_to(dotfiles / "CLAUDE.md")
        (claude / "plugins").symlink_to(dotfiles / "plugins")
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir(exist_ok=True)
        key.write_text("secret\n")
        launch = planned_settings()
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        for name, leads_to, options in (
            ("CLAUDE.md", key, "ro,z"),
            ("plugins", self.home, "z"),
        ):
            planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
            target = f"/home/sandbox/.claude/{name}"
            assert mount_arg(str(claude / name), target, options) in rendered(
                planned.args
            )
            planned.placed.refuse_moved()
            (dotfiles / name).rename(dotfiles / f"old-{name}")
            (dotfiles / name).symlink_to(leads_to)
            with pytest.raises(
                Fatal, match=f"{claude / name}: it leads elsewhere than was planned"
            ):
                planned.placed.refuse_moved()
            (dotfiles / name).unlink()
            (dotfiles / f"old-{name}").rename(dotfiles / name)

    def test_what_is_swapped_once_the_rules_are_asked_ends_it(self):
        # The git config and the plugins kept in a repository of dotfiles,
        # which a session that runs meanwhile writes: it swaps both while
        # the rest is planned, after the rules were asked of them, for a
        # link to a key and a link to the home
        dotfiles = self.project / "dotfiles"
        (dotfiles / "plugins").mkdir(parents=True)
        (dotfiles / "gitconfig").write_text("[user]\n\tname = me\n")
        gitconfig = self.home / ".gitconfig"
        gitconfig.symlink_to(dotfiles / "gitconfig")
        plugins = self.home / ".claude" / "plugins"
        plugins.symlink_to(dotfiles / "plugins")
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir(exist_ok=True)
        key.write_text("secret\n")
        launch = planned_settings()
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        history_args = cli.history_args

        def then_swapped(*args: Any) -> list[RunArg]:
            for name, leads_to in (("gitconfig", key), ("plugins", self.home)):
                (dotfiles / name).rename(dotfiles / f"old-{name}")
                (dotfiles / name).symlink_to(leads_to)
            return history_args(*args)

        with unittest.mock.patch.object(cli, "history_args", then_swapped):
            planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
        for path, name in ((gitconfig, "gitconfig"), (plugins, "plugins")):
            with pytest.raises(
                Fatal, match=f"{path}: it leads elsewhere than was planned"
            ):
                planned.placed.refuse_moved()
            (dotfiles / name).unlink()
            (dotfiles / f"old-{name}").rename(dotfiles / name)
        planned.placed.refuse_moved()

    def test_what_holds_a_hidden_file_swapped_before_the_plan_is_done_ends_it(self):
        # Another directory in its place right after the walk found the
        # file, with the same names: what was hidden was hidden in the
        # one that was walked
        data = self.home / ".claude" / "plugins" / "data"
        (data / "mail").mkdir(parents=True)
        (data / "mail" / ".env").write_text("API_KEY=x\n")
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        from_host.claude_part("plugins", "z", needed=True)
        data.rename(data.parent / "moved")
        (data / "mail").mkdir(parents=True)
        (data / "mail" / ".env").touch()
        placed = Placed.of([], self.host, [], from_host=from_host)
        with pytest.raises(Fatal, match="it is another than was planned"):
            placed.refuse_moved()

    @closed_to_its_owner
    def test_a_way_closed_to_the_launcher_between_plan_and_run_ends_it(self):
        # CLAUDE.md kept as a link into a repository of dotfiles, which a
        # session that runs meanwhile closes once it is mounted: what is
        # there then cannot be told, and docker would follow a link there
        dotfiles = self.project / "dotfiles"
        dotfiles.mkdir()
        (dotfiles / "CLAUDE.md").write_text("# Mine\n")
        claude_md = self.home / ".claude" / "CLAUDE.md"
        claude_md.unlink()
        claude_md.symlink_to(dotfiles / "CLAUDE.md")
        written = withheld.Written.of([str(self.project)])
        from_host = withheld.HostMounts(self.host, written, roots=(str(self.project),))
        assert from_host.claude_part("CLAUDE.md", "ro,z") is None
        dotfiles.chmod(0)
        self.cleanup.callback(dotfiles.chmod, 0o755)
        placed = Placed.of([], self.host, [], from_host=from_host)
        with pytest.raises(
            Fatal,
            match=f"refusing to mount {claude_md}: it goes through {dotfiles},"
            " which the launcher cannot look into",
        ):
            placed.refuse_moved()

    def test_what_holds_a_file_hidden_in_a_part_swapped_for_a_link_ends_it(self):
        # The plugins, which a session that runs meanwhile writes: what
        # holds a file of secrets there swapped for a link, docker would
        # hold the home in its place, and hide what is where that leads,
        # not the file
        data = self.home / ".claude" / "plugins" / "data"
        (data / "mail").mkdir(parents=True)
        (data / "mail" / ".env").write_text("API_KEY=x\n")
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        from_host.claude_part("plugins", "z", needed=True)
        target = "/home/sandbox/.claude/plugins/data"
        args = rendered(from_host.args)
        assert f"--volume=/dev/null:{target}/mail/.env:ro" in args
        assert f"--volume={data}:{target}:z" in args
        placed = Placed.of([], self.host, [], from_host=from_host)
        placed.refuse_moved()
        data.rename(data.parent / "moved")
        data.symlink_to(self.home)
        with pytest.raises(
            Fatal, match=f"cannot mount at {data}: it goes through {data}, a link"
        ):
            placed.refuse_moved()
        # Nor another directory in its place
        data.unlink()
        (data / "mail").mkdir(parents=True)
        (data / "mail" / ".env").touch()
        with pytest.raises(Fatal, match="it is another than was planned"):
            placed.refuse_moved()

    def test_a_cover_over_another_projects_transcripts_moved_ends_it(self):
        # A directory a session that runs meanwhile made in the projects:
        # swapped for a link, docker would follow it from where the
        # projects are mounted, for the empty directory to cover what the
        # link leads to in the new session, the project for one. Gone,
        # docker would make it as root.
        other = self.home / ".claude" / "projects" / "-made-by-a-session"
        other.mkdir(parents=True)
        home.prepare_home(self.host)
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(planned_settings(), self.host, image, Action.RUN, [], [], [])
        planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
        empty = self.state / "history" / "empty"
        target = f"/home/sandbox/.claude/projects/{other.name}"
        assert f"--volume={empty}:{target}:ro,z" in rendered(planned.args)
        planned.placed.refuse_moved()
        other.rename(other.parent / "moved")
        other.symlink_to("/home/sandbox/proj")
        with pytest.raises(
            Fatal, match=f"cannot mount at {other}: it goes through {other}, a link"
        ):
            planned.placed.refuse_moved()
        other.unlink()
        with pytest.raises(Fatal, match=f"cannot mount at {other}: No such file"):
            planned.placed.refuse_moved()
        other.mkdir()
        with pytest.raises(Fatal, match="it is another than was planned"):
            planned.placed.refuse_moved()
        other.rmdir()
        (other.parent / "moved").rename(other)
        planned.placed.refuse_moved()

    def test_every_path_of_the_home_mounted_is_looked_at_again(self):
        # Whatever mounts it: each part of ~/.claude, the shared history,
        # what CLAUDE.md imports, the git config and the statusline, all
        # kept in a repository of dotfiles a session writes. One that went
        # round HostMounts would not be looked at again before docker run.
        dotfiles = self.project / "dotfiles"
        dotfiles.mkdir()
        claude = self.home / ".claude"
        home.prepare_home(self.host)
        trees = (*settings.CONFIG_TREES, "plugins", "projects", "file-history")
        for name in (*trees, *settings.CONFIG_FILES, "paste-cache", "history.jsonl"):
            # But the settings, the user's own: where a session writes
            # them they name no statusline to mount
            if name == "settings.json":
                continue
            kept = dotfiles / name.replace("/", "-")
            if name.endswith((".json", ".md", ".jsonl")):
                kept.write_text("{}\n")
            else:
                kept.mkdir()
            shutil.rmtree(claude / name, ignore_errors=True)
            (claude / name).unlink(missing_ok=True)
            (claude / name).symlink_to(kept)
        (dotfiles / "CLAUDE.md").write_text("@~/.claude/private.md\n")
        (dotfiles / "private.md").write_text("Tabs.\n")
        (claude / "private.md").symlink_to(dotfiles / "private.md")
        (dotfiles / "gitconfig").write_text("[user]\n\tname = me\n")
        (self.home / ".gitconfig").symlink_to(dotfiles / "gitconfig")
        (dotfiles / "line.sh").write_text("#!/bin/sh\n")
        (self.home / "line.sh").symlink_to(dotfiles / "line.sh")
        (claude / "settings.json").write_text(
            '{"statusLine": {"type": "command", "command": "~/line.sh"}}\n'
        )
        shared = {"CLAUDE_AIRLOCK_SHARED_HISTORY": "1"}
        launch = planned_settings(shared)
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
        own = (str(self.project), str(self.state))
        sources = {
            arg.removeprefix("--volume=").split(":")[0]
            for arg in rendered(planned.args)
            if arg.startswith(f"--volume={self.home}/")
        }
        from_home = {source for source in sources if not source.startswith(own)}
        assert len(from_home) == len(trees) + len(settings.CONFIG_FILES) + 5
        held = {seen.path for seen in planned.placed.seen if seen.below is not None}
        # Each that leads into the repository, all but the settings
        assert from_home - {str(claude / "settings.json")} == held

    def test_what_moves_between_the_plan_and_docker_run_ends_the_launch(self):
        planned = cli.session_run_args

        def then_moved(*args: Any) -> cli.RunArgs:
            run_args = planned(*args)
            (self.project / "a").rename(self.project / "moved")
            (self.project / "a").symlink_to(self.home)
            return run_args

        off = ("NET_LOG", "PROC_LOG", "LINE_MODE")
        launch = planned_settings({f"CLAUDE_AIRLOCK_{name}": "0" for name in off})
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        with (
            unittest.mock.patch.object(cli, "session_run_args", then_moved),
            pytest.raises(Fatal, match="it goes through"),
            cli.recorded_session(
                plan, "claude-proj", Ending("claude-proj"), DOCKERS_OWN, "", Reach.OPEN
            ),
        ):
            pytest.fail("the session was run")
        assert [call for call in self.calls() if call[0] == "run"] == []
        # Nor a container of its name removed, which would be another's
        assert ["rm", "--force", "claude-proj"] not in self.calls()


class CheckedMountsTest(LauncherTest):
    """Each mount of a session goes from what its origin says, all of
    them checked at once right before docker run, see
    Placed.checked_args."""

    def planned(self, dirs: list[extra_dirs.ExtraDir] | None = None) -> cli.RunArgs:
        launch = planned_settings()
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, dirs or [], [], [])
        home.prepare_home(self.host)
        return cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")

    def refused(self, planned: cli.RunArgs, *added: RunArg) -> str:
        with pytest.raises(Fatal) as refused:
            planned.placed.checked_args([*planned.args, *added])
        return str(refused.value)

    def test_what_a_session_is_planned_is_given_as_it_was_spelt(self):
        planned = self.planned()
        assert planned.placed.checked_args(planned.args) == rendered(planned.args)
        assert any(isinstance(arg, Mount) for arg in planned.args)

    def test_a_mount_spelt_as_an_option_is_refused(self):
        planned = self.planned()
        for spelt in (
            f"--volume={self.home}:/h",
            f"--mount=type=bind,source={self.home},target=/h",
            "--volumes-from=another",
            "-v",
        ):
            assert "a mount that was not checked" in self.refused(planned, spelt)

    def test_a_path_of_the_host_past_host_mounts_is_refused(self):
        # What the transcripts were before b63b52a: mounted without
        # withheld or the search for secrets
        planned = self.planned()
        claude = self.home / ".claude"
        (claude / "projects").mkdir(exist_ok=True)
        for origin in (Origin.HOST, Origin.LAUNCHER, Origin.INSIDE):
            mount = Mount(str(claude / "projects"), "/home/sandbox/.claude/x", origin)
            assert f"it is said to be {origin.value}" in self.refused(planned, mount)
        # Nor where HostMounts mounted another
        settings_json = (str(claude / "settings.json"), "/home/sandbox/x")
        mount = Mount(*settings_json, Origin.HOST, read_only=True)
        assert "did not mount it there" in self.refused(planned, mount)

    def test_the_launchers_records_are_none_of_its_own_a_session_is_given(self):
        planned = self.planned()
        copies = self.host.state.transcript_copies_dir
        escape = os.path.join(self.host.state.history_dir, "..", "transcripts")
        for source in (copies, escape, self.host.state.top):
            mount = Mount(source, "/x", Origin.LAUNCHER)
            said = self.refused(planned, mount)
            assert "in no part of it this session is given" in said
        # What it is given of them is
        drop = os.path.join(self.host.state.api_drop_dir, "claude-proj")
        mount = Mount(drop, "/x", Origin.LAUNCHER)
        planned.placed.checked_args([*planned.args, mount])

    def test_of_the_launchers_own_a_session_is_given_its_own_alone(self):
        # Of the project, of the session, in the mode it is given in: not
        # another project's history, nor another session's drop or socket,
        # nor what covers or stands in for every session, writable
        planned = self.planned()
        state = self.host.state
        socket = f"0123456789ab-{os.getpid()}.sock"
        for source in (
            os.path.join(state.history_dir, "other-0123abcd"),
            os.path.join(state.api_drop_dir, "claude-other"),
            os.path.join(state.agent_sockets_dir, socket),
            state.history_dir,
            state.api_drop_dir,
            state.agent_sockets_dir,
        ):
            mount = Mount(source, "/x", Origin.LAUNCHER)
            said = self.refused(planned, mount)
            assert "in no part of it this session is given" in said
        stand_in = os.path.join(state.history_dir, home.STAND_INS, "settings.json")
        for source in (state.empty_dir, stand_in, state.users_file):
            writable = Mount(source, "/x", Origin.LAUNCHER)
            assert "and is given read-only" in self.refused(planned, writable)
            read_only = Mount(source, "/x", Origin.LAUNCHER, read_only=True)
            planned.placed.checked_args([*planned.args, read_only])
        # Its own, by the name its container is given
        drop = os.path.join(state.api_drop_dir, "claude-proj")
        own = (
            drop,
            _agent_socket(self.host, "claude-proj"),
            os.path.join(state.history_store, "paste-cache"),
        )
        for source in own:
            mount = Mount(source, "/x", Origin.LAUNCHER)
            planned.placed.checked_args([*planned.args, mount])
        # None without a name, or with more than one
        unnamed = [
            arg
            for arg in planned.args
            if not (isinstance(arg, str) and arg.startswith("--name="))
        ]
        for named in ([], ["--name=claude-proj", "--name=claude-other"]):
            with pytest.raises(Fatal, match="in no part of it this session is given"):
                planned.placed.checked_args(
                    [*unnamed, *named, Mount(drop, "/x", Origin.LAUNCHER)]
                )

    def test_a_directory_given_read_only_stays_so(self):
        (self.home / "ro").mkdir()
        (self.home / "rw").mkdir()
        dirs = [
            extra_dirs.ExtraDir(str(self.home / "ro"), read_only=True),
            extra_dirs.ExtraDir(str(self.home / "rw")),
        ]
        planned = self.planned(dirs)
        ro = str(self.home / "ro")
        writable = Mount(ro, ro, Origin.GIVEN)
        assert "and is given read-only" in self.refused(planned, writable)
        # Nor is a directory not given, or one given elsewhere
        for source, target in ((str(self.home), str(self.home)), (ro, "/x")):
            mount = Mount(source, target, Origin.GIVEN, read_only=True)
            assert "not one at its own path" in self.refused(planned, mount)

    def test_a_path_inside_goes_to_its_own_place(self):
        planned = self.planned()
        inside = str(self.project / ".git")
        planned.placed.checked_args([Mount(inside, inside, Origin.INSIDE)])
        for source, target in (
            (inside, "/elsewhere"),
            (str(self.home), str(self.home)),
            (f"{self.project}/../.ssh", f"{self.project}/../.ssh"),
        ):
            mount = Mount(source, target, Origin.INSIDE)
            assert "not one at its own place" in self.refused(planned, mount)

    def test_nothing_inside_what_is_read_only_is_mounted_writable(self):
        # A writable directory given inside a read-only one, with a path
        # protected in it: what holds that in place is in what is writable
        deep = self.home / "ro" / "rw" / "a" / "b"
        deep.mkdir(parents=True)
        (self.home / "ro" / "x").mkdir()
        dirs = [
            extra_dirs.ExtraDir(str(self.home / "ro"), read_only=True),
            extra_dirs.ExtraDir(str(self.home / "ro" / "rw")),
        ]
        launch = planned_settings()
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, dirs, [str(deep)], [])
        home.prepare_home(self.host)
        planned = cli.session_run_args(plan, "claude-proj", DOCKERS_OWN, "")
        held = str(self.home / "ro" / "rw" / "a")
        assert f"--volume={held}:{held}:z" in planned.placed.checked_args(planned.args)
        # Not in the read-only one, nor in what is protected
        for path in (self.home / "ro" / "x", deep / "c"):
            mount = Mount(str(path), str(path), Origin.INSIDE)
            assert "read-only in the session" in self.refused(planned, mount)
        # Nor in a part of ~/.claude mounted read-only
        skills = self.home / ".claude" / "skills"
        (skills / "one").mkdir()
        mount = Mount(
            str(skills / "one"), "/home/sandbox/.claude/skills/one", Origin.INSIDE
        )
        assert "is mounted read-only" in self.refused(planned, mount)

    def test_what_hides_is_nothing_read_only(self):
        planned = self.planned()
        target = str(self.project / ".env")
        for mount in (
            Mount(str(self.home), target, Origin.HIDES, read_only=True),
            Mount("/dev/null", target, Origin.HIDES),
            Mount(str(self.home), target, Origin.COVERS, read_only=True),
        ):
            assert "read-only" in self.refused(planned, mount)

    def test_of_the_daemon_and_the_volumes_only_the_agent_and_the_cache(self):
        planned = self.planned()
        daemon = Mount("/var/run/docker.sock", "/x", Origin.DAEMON)
        assert "/run/host-services/ssh-auth.sock" in self.refused(planned, daemon)
        volume = Mount("claude-cache-other-12345678", "/x", Origin.VOLUME)
        assert "not that of the project" in self.refused(planned, volume)

    def test_every_origin_is_checked(self):
        planned = self.planned()
        for origin in Origin:
            mount = Mount("/nowhere/at/all", "/x", origin)
            assert origin.value in self.refused(planned, mount)

    def test_a_mount_not_accounted_for_ends_the_launch_before_docker_run(self):
        planned = cli.session_run_args
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("secret\n")

        def past_withheld(*args: Any) -> cli.RunArgs:
            run_args = planned(*args)
            mount = Mount(str(key.parent), "/home/sandbox/.ssh", Origin.HOST)
            return run_args._replace(args=[*run_args.args, mount])

        off = ("NET_LOG", "PROC_LOG", "LINE_MODE")
        launch = planned_settings({f"CLAUDE_AIRLOCK_{name}": "0" for name in off})
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        with (
            unittest.mock.patch.object(cli, "session_run_args", past_withheld),
            pytest.raises(Fatal, match="HostMounts did not mount it there"),
            cli.recorded_session(
                plan, "claude-proj", Ending("claude-proj"), DOCKERS_OWN, "", Reach.OPEN
            ),
        ):
            pytest.fail("the session was run")
        assert [call for call in self.calls() if call[0] == "run"] == []
