#!/usr/bin/env python3
"""The directories mounted next to the project."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import sys
import tempfile
import unittest.mock
from pathlib import Path
from typing import Any

import pytest
from harness import CHOSEN, FOLDS_CASE, LauncherTest, Result

from claude_airlock import cli, notice, settings
from claude_airlock.action import Action
from claude_airlock.dashboard.host import sidecar
from claude_airlock.docker import Mount, Origin, RunArg, covering, mount_arg, rendered
from claude_airlock.errors import Fatal
from claude_airlock.sandbox.ending import Ending
from claude_airlock.sandbox.mounts import extra_dirs, home, remembered, withheld
from claude_airlock.sandbox.mounts.hidden import Hidden, hidden_files, to_cover
from claude_airlock.sandbox.mounts.placed import Placed, _agent_socket
from claude_airlock.sandbox.net.networks import Reach
from claude_airlock.sandbox.runtime import DOCKERS_OWN

# The bound of the files to hide, by its name for a patch: hidden is what
# the checks here call what a launch hides
MOST_HIDDEN = "claude_airlock.sandbox.mounts.hidden.MOST_HIDDEN"
# Root lists and enters a directory whatever its mode says
closed_to_its_owner = pytest.mark.skipif(
    os.getuid() == 0, reason="no directory is closed to root"
)


def planned_settings(env: dict[str, str] | None = None) -> settings.Settings:
    """The settings of a launch a check plans itself through
    cli.session_run_args, from env: let go ahead where the temporary
    directories fold case, as the launches of the harness are (see
    FOLDS_CASE of harness.py), for the project's .env not to refuse it,
    and without the dashboard, as they are too: a session run in-process
    would start it in the background, its docker run racing the check."""
    defaults = {**FOLDS_CASE, "CLAUDE_AIRLOCK_DASHBOARD": "0"}
    return settings.load_settings({**defaults, **(env or {})}, os.devnull)


class ExtraDirsTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def directories(self, sandbox: None) -> None:
        self.ref = self.home / "ref"
        self.shared = self.home / "claude-shared"

    def launch_anew(self, *args: str, **env: str):
        """Launch with nothing noted of the launches before it, for a
        check that looks at the session of more than one."""
        (self.work / "log").unlink(missing_ok=True)
        return self.launch(*args, **env)

    def test_read_only_dir(self):
        result = self.launch(
            "--add-dir-ro", "~/ref", "-p", "hello", CLAUDE_AIRLOCK_FEATURES=""
        )
        assert f"--volume={self.ref}:{self.ref}:ro,z" in result.flags
        unasked = ["--dangerously-skip-permissions", *CHOSEN]
        assert result.command == [f"--add-dir={self.ref}", *unasked, "-p", "hello"]

    def test_a_prompt_is_not_taken_for_a_directory(self):
        # --add-dir is variadic, as two arguments it would take the prompt
        result = self.launch("--add-dir", "~/ref", "hello", CLAUDE_AIRLOCK_FEATURES="")
        unasked = ["--dangerously-skip-permissions", *CHOSEN]
        assert result.command == [f"--add-dir={self.ref}", *unasked, "hello"]

    def test_read_write_dir_and_its_secrets(self):
        (self.ref / ".env").touch()
        flags = self.launch(f"--add-dir={self.ref}").flags
        assert f"--volume={self.ref}:{self.ref}:z" in flags
        assert f"--volume=/dev/null:{self.ref / '.env'}:ro" in flags

    def test_a_protected_path_is_read_only_inside_what_is_mounted(self):
        kit = self.shared / "kit"
        kit.mkdir(parents=True)
        (self.project / "docs").mkdir()
        self.write_config(f"CLAUDE_AIRLOCK_PROTECT=~/claude-shared/kit:{self.ref}")
        flags = self.launch(
            "--add-dir", "~/ref", CLAUDE_AIRLOCK_PROTECT="docs:~/not-mounted"
        ).flags
        # In the shared directory and in the project, on top of them
        assert f"--volume={self.shared}:{self.shared}:z" in flags
        for inside in (kit, self.project / "docs"):
            assert f"--volume={inside}:{inside}:ro,z" in flags
        # A mounted directory itself is mounted read-only, once
        assert f"--volume={self.ref}:{self.ref}:ro,z" in flags
        assert f"--volume={self.ref}:{self.ref}:z" not in flags
        # What is not mounted is not brought in
        assert not [flag for flag in flags if "not-mounted" in flag]
        assert f"--env=CLAUDE_AIRLOCK_PROTECT={kit}:{self.project / 'docs'}" in flags

    def test_a_directory_mounted_from_inside_a_protected_path_is_read_only(self):
        kit = self.shared / "kit"
        (kit / "sub").mkdir(parents=True)
        result = self.launch(
            "--add-dir", str(kit / "sub"), CLAUDE_AIRLOCK_PROTECT="~/claude-shared/kit"
        )
        flags = result.flags
        # Not writable again by being mounted on its own
        assert f"--volume={kit / 'sub'}:{kit / 'sub'}:ro,z" in flags
        assert f"--volume={kit / 'sub'}:{kit / 'sub'}:z" not in flags
        assert f"--volume={kit}:{kit}:ro,z" in flags
        assert (
            f"{kit / 'sub'} is mounted read-only: it is in ~/claude-shared/kit,"
            " which CLAUDE_AIRLOCK_PROTECT protects"
        ) in result.stderr
        # The protected path itself, mounted on its own, the same
        flags = self.launch_anew(
            "--add-dir", str(kit), CLAUDE_AIRLOCK_PROTECT="~/claude-shared/kit"
        ).flags
        assert f"--volume={kit}:{kit}:z" not in flags

    def test_the_directories_above_a_protected_path_are_held_in_place(self):
        deep = self.project / "a" / "b" / "kit"
        deep.mkdir(parents=True)
        nested = self.ref / "x" / "y"
        nested.mkdir(parents=True)
        inner = self.project / "a" / "b" / "kit" / "inner" / "most"
        inner.mkdir(parents=True)
        flags = self.launch(
            "--add-dir-ro",
            str(self.ref),
            CLAUDE_AIRLOCK_PROTECT=f"a/b/kit:{nested}:{inner}",
        ).flags
        # Mounted on themselves, writable: a mount cannot be renamed
        for above in (self.project / "a", self.project / "a" / "b"):
            assert f"--volume={above}:{above}:z" in flags
        assert f"--volume={deep}:{deep}:ro,z" in flags
        # Nothing writable inside what is read-only, mounted or protected
        for read_only in (self.ref / "x", deep / "inner"):
            assert f"--volume={read_only}:{read_only}:z" not in flags
        # Nor on the project itself
        assert flags.count(f"--volume={self.project}:{self.project}:z") == 1

    def test_the_directories_above_a_hidden_file_are_held_in_place(self):
        # A session cannot read the file, but it could move a directory
        # above it into one that is not looked into for files to hide
        deep = self.project / "apps" / "api"
        deep.mkdir(parents=True)
        (deep / ".env").touch()
        (self.ref / "kept" / "more").mkdir(parents=True)
        (self.ref / "kept" / "more" / ".env").touch()
        flags = self.launch("--add-dir-ro", "~/ref").flags
        for hidden in (deep / ".env", self.ref / "kept" / "more" / ".env"):
            assert f"--volume=/dev/null:{hidden}:ro" in flags
        for above in (self.project / "apps", deep):
            assert flags.count(f"--volume={above}:{above}:z") == 1
        # Not what is read-only anyway, nor the project, held as a mount
        for other in (self.ref / "kept", self.ref / "kept" / "more"):
            assert f"--volume={other}:{other}:z" not in flags
        assert flags.count(f"--volume={self.project}:{self.project}:z") == 1

    def test_a_directory_with_a_colon_above_a_hidden_file_is_held_the_long_way(self):
        # A session can make one: refused, every later launch would be
        odd = self.project / 'a:b,"c"'
        odd.mkdir()
        (odd / ".env").touch()
        result = self.launch()
        assert result.status == 0, result.stderr
        held = f'"source={self.project}/a:b,""c""","target={self.project}/a:b,""c"""'
        assert f"--mount=type=bind,{held}" in result.flags
        hidden = f'"target={self.project}/a:b,""c""/.env"'
        assert f"--mount=type=bind,source=/dev/null,{hidden},readonly" in result.flags

    def test_a_directory_with_a_colon_above_a_file_hidden_in_a_part_is_held_too(self):
        # In the plugins, which a session writes: refused, every later
        # launch of every project would be
        plugins = self.home / ".claude" / "plugins"
        odd = plugins / "a:b"
        odd.mkdir(parents=True)
        (odd / ".env").touch()
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        from_host.claude_part("plugins", "z", needed=True)
        inner = f"{settings.CONTAINER_CLAUDE}/plugins/a:b"
        flags = rendered(from_host.args)
        assert f"--mount=type=bind,source={odd},target={inner}" in flags
        hidden = f"--mount=type=bind,source=/dev/null,target={inner}/.env,readonly"
        assert hidden in flags
        # From where it is on the host, to where it is under the plugins
        placed = Placed.of([], self.host, [], from_host=from_host)
        assert placed.checked_args(from_host.args) == flags

    def test_a_link_in_a_part_to_a_file_read_unhidden_is_named_with_it(self):
        # A session that writes the plugins can leave it, for every later
        # launch to end: the user is told where it is
        readme = self.project / "README.md"
        readme.write_text("hello\n")
        plugins = self.home / ".claude" / "plugins"
        cache = plugins / "cache" / "x"
        cache.mkdir(parents=True)
        (cache / ".env").symlink_to(readme)
        said = (
            f"refusing to mount {plugins}: a link in it named as a file of secrets,"
            f" {cache / '.env'}, leads to {readme}, which is not hidden from a"
            " session: remove the link, a session may have made it, to have it"
            " mounted"
        )
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        with pytest.raises(Fatal, match=re.escape(said)):
            from_host.claude_part("plugins", "z", needed=True)

    def test_a_directory_held_for_two_reasons_is_mounted_once(self):
        kit = self.project / "apps" / "kit"
        kit.mkdir(parents=True)
        (self.project / "apps" / ".env").touch()
        (self.project / "apps" / "api").mkdir()
        (self.project / "apps" / "api" / ".env").touch()
        flags = self.launch(CLAUDE_AIRLOCK_PROTECT="apps/kit").flags
        above = self.project / "apps"
        assert flags.count(f"--volume={above}:{above}:z") == 1

    def test_a_directory_mounted_inside_another_is_held_in_place(self):
        # Read-only or not, what is above it could be renamed, and the
        # path made again with other content
        for name in ("lib", "data"):
            (self.project / "vendor" / "deep" / name).mkdir(parents=True)
        flags = self.launch(
            "--add-dir-ro", "vendor/deep/lib", "--add-dir", "vendor/deep/data"
        ).flags
        deep = self.project / "vendor" / "deep"
        assert f"--volume={deep / 'lib'}:{deep / 'lib'}:ro,z" in flags
        assert f"--volume={deep / 'data'}:{deep / 'data'}:z" in flags
        for above in (self.project / "vendor", deep):
            assert flags.count(f"--volume={above}:{above}:z") == 1

    @closed_to_its_owner
    def test_a_directory_that_cannot_be_looked_into_is_hidden_whole(
        self, subtests: pytest.Subtests
    ):
        # A session can make one so, for the file in it to go unhidden
        # at the next launch, and open it again then
        closed = self.project / "backend"
        closed.mkdir()
        (closed / ".env").touch()
        (closed / "deeper").mkdir()
        self.cleanup.callback(closed.chmod, 0o755)
        empty = self.state / "history" / "empty"
        # Not to be listed, then to be listed and not entered
        for mode in (0o000, 0o400):
            with subtests.test(mode=oct(mode)):
                closed.chmod(mode)
                result = self.launch_anew()
                assert f"--volume={empty}:{closed}:ro,z" in result.flags
                assert "cannot be looked into for files of secrets" in result.stderr
                assert f"  {closed}\n" in result.stderr
                assert list(empty.iterdir()) == []
        closed.chmod(0o755)
        result = self.launch_anew()
        assert f"--volume=/dev/null:{closed / '.env'}:ro" in result.flags
        assert "cannot be looked into" not in result.stderr

    @closed_to_its_owner
    def test_a_given_directory_closed_at_its_root_is_covered_alone(self):
        # A session owns the root of what it is given, and can close it.
        # Mounted, and covered at the same place, docker would refuse every
        # launch it is given to ("Duplicate mount point")
        shared = self.home / "shared"
        (shared / "notes").mkdir(parents=True)
        shared.chmod(0)
        self.cleanup.callback(shared.chmod, 0o755)
        empty = self.state / "history" / "empty"
        for given in ("--add-dir", "--add-dir-ro"):
            result = self.launch_anew(given, str(shared))
            assert result.status == 0, result.stderr
            onto = [flag for flag in result.flags if f":{shared}:" in flag]
            assert onto == [f"--volume={empty}:{shared}:ro,z"], given
            assert f"  {shared}\n" in result.stderr
            assert f"--add-dir={shared}" in result.command

    @closed_to_its_owner
    def test_the_project_closed_at_its_root_ends_the_launch(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # Covered whole, the session would have nothing of it: said with
        # the chmod, and nothing said of it holding nothing for the session
        shared = self.home / "shared"
        shared.mkdir()
        roots = [str(self.project), str(shared)]
        self.project.chmod(0)
        self.cleanup.callback(self.project.chmod, 0o755)
        said = (
            f"cannot look into {self.project} for files of secrets to hide, a"
            " session may have made it so: make it yours to use again (chmod"
            f" u+rwx {self.project}) for a session to start"
        )
        with pytest.raises(Fatal) as refused:
            hidden_files(planned_settings(), roots, needed=[str(self.project)])
        assert str(refused.value) == said
        assert "hold nothing" not in capsys.readouterr().err
        # A directory given next to it is covered as before
        self.project.chmod(0o755)
        shared.chmod(0)
        self.cleanup.callback(shared.chmod, 0o755)
        found = hidden_files(planned_settings(), roots, needed=[str(self.project)])
        assert found.covered == [str(shared)]

    def test_a_closed_directory_of_another_user_is_left_as_it_is(self):
        # Neither the launcher nor a session can open it, or change that
        closed = self.project / "data"
        closed.mkdir()
        project = str(self.project)
        assert to_cover(str(closed), project) == str(closed)
        with unittest.mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            assert to_cover(str(closed), project) is None
        # What is not as it was found closed is no other user's: a
        # session can have moved it aside, with what it holds
        for moved, now in (("none", "is gone"), (".env", "is no directory")):
            with pytest.raises(Fatal, match=f"{self.project / moved} {now} now"):
                to_cover(str(self.project / moved), project)

    @closed_to_its_owner
    def test_a_directory_closed_above_one_found_closed_is_covered_instead(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # A session that runs meanwhile closes the directory above the one
        # the walk found closed, before it is covered: the one found can
        # no longer be looked at, and would go uncovered
        above = self.project / "a"
        closed = above / "c"
        closed.mkdir(parents=True)
        (closed / ".env").write_text("TOKEN=1\n")
        (self.project / "zz").mkdir()
        closed.chmod(0)
        self.cleanup.callback(closed.chmod, 0o700)
        self.cleanup.callback(above.chmod, 0o700)
        walk = os.walk

        def closing_meanwhile(top: str, **options: Any):
            for step in walk(top, **options):
                yield step
                if step[0] == str(self.project / "zz"):
                    above.chmod(0)

        with unittest.mock.patch.object(os, "walk", closing_meanwhile):
            found = hidden_files(planned_settings(), [str(self.project)])
        assert found.covered == [str(above)]
        assert f"  {above}, closed since {closed} was found closed in it\n" in (
            capsys.readouterr().err
        )
        # The nearest that can be looked at, so long as it is in what is
        # mounted: past it, the launch ends
        assert to_cover(str(closed), str(self.project)) == str(above)
        with pytest.raises(Fatal, match=f"nothing up to {closed} can be looked at"):
            to_cover(str(closed), str(closed))

    def test_a_protected_path_named_through_a_link_elsewhere_is_refused_too(self):
        # A link of the user's into the shared directory, which is in no
        # mounted directory as it is written, and one in there that a
        # session could replace
        kit = self.shared / "kit"
        (kit / "real").mkdir(parents=True)
        (kit / "docs").symlink_to("real")
        (self.home / "kitlink").symlink_to(kit)
        result = self.launch(CLAUDE_AIRLOCK_PROTECT="~/kitlink/docs")
        self.assert_refused(
            result,
            "cannot protect ~/kitlink/docs: it is, or goes through, a link in"
            f" {self.shared}",
        )
        # Through the user's link alone, it is protected where it leads
        result = self.launch_anew(CLAUDE_AIRLOCK_PROTECT="~/kitlink/real")
        assert result.status == 0, result.stderr
        assert f"--volume={kit / 'real'}:{kit / 'real'}:ro,z" in result.flags

    def test_a_directory_to_hold_in_place_that_is_a_link_is_refused(self):
        # A mount over it would go where it leads, and hold nothing
        (self.project / "vendor" / "lib").mkdir(parents=True)
        (self.project / "v").symlink_to("vendor")
        result = self.launch("--add-dir", "v/lib")
        self.assert_refused(
            result,
            f"cannot mount at {self.project}/v: it goes through {self.project}/v,"
            " a link",
        )
        assert self.launch_anew("--add-dir", "vendor/lib").status == 0

    def test_a_protected_path_that_could_be_made_inside_is_refused(self):
        result = self.launch(CLAUDE_AIRLOCK_PROTECT="docs")
        self.assert_refused(result, "cannot protect docs: it does not exist")
        result = self.launch(CLAUDE_AIRLOCK_PROTECT=str(self.home / "proj"))
        self.assert_refused(result, "the project is in it")

    def test_home_directory_is_refused(self):
        result = self.launch(cwd=self.home)
        self.assert_refused(result, "it would defeat the sandbox")
        # And not remembered as a directory a session could write: every
        # later launch would hold back what leads into it, all of the home
        written = remembered.Remembered.load(self.host).written
        assert str(self.home) not in [each.path for each in written]

    def test_a_link_to_the_home_directory_is_refused(self):
        link = self.work / "elsewhere"
        link.symlink_to(self.home)
        result = self.launch("--add-dir", str(link))
        self.assert_refused(result, "it would defeat the sandbox")

    def test_what_is_kept_out_of_every_session_is_refused(
        self, subtests: pytest.Subtests
    ):
        (self.home / ".ssh").mkdir()
        self.write_config("")
        kept = self.home / ".ssh"
        for directory, refused in (
            ("~/.ssh", kept),
            ("~/.claude/skills", self.home / ".claude"),
            # Around the launcher's settings, and in its records
            ("~/.config", self.home / ".config" / "claude-airlock"),
            (str(self.state), self.state),
        ):
            with subtests.test(directory=directory):
                Path(self.state).mkdir(parents=True, exist_ok=True)
                result = self.launch("--add-dir-ro", directory)
                self.assert_refused(result, f"{refused} is not a session's to have")
        # As the project too, and by where a link leads
        result = self.launch(cwd=self.home / ".claude" / "skills")
        self.assert_refused(result, "is not a session's to have")
        link = self.work / "keys"
        link.symlink_to(kept)
        result = self.launch("--add-dir", str(link))
        self.assert_refused(result, "is not a session's to have")

    def test_the_dashboard_is_given_the_records_with_the_compiled_code_in_them(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The launcher keeps what it compiles of itself in its records: the
        # dashboard, given those as its own, is given them whole, and a
        # session neither, the compiled code by its own name once
        # XDG_STATE_HOME moved the records away from it
        top = self.host.state.top
        refused = "is not a session's to have, it would defeat the sandbox"
        monkeypatch.setattr(sys, "pycache_prefix", os.path.join(top, "pycache"))
        assert top in sidecar.Read.of(self.host).places
        with pytest.raises(Fatal, match=re.escape(f"{top} {refused}")):
            withheld.refuse_unsafe_dir(top, self.host)
        moved = self.work / "home-state" / "pycache"
        monkeypatch.setattr(sys, "pycache_prefix", str(moved))
        assert top in sidecar.Read.of(self.host).places
        with pytest.raises(Fatal, match=re.escape(f"{moved} {refused}")):
            withheld.refuse_unsafe_dir(str(moved.parent), self.host)

    def test_a_link_out_of_what_a_session_can_write_is_refused(self):
        # What a session could have left, to be given what it points to
        outside = self.home / "documents"
        outside.mkdir()
        (self.project / "vendor").symlink_to(outside)
        result = self.launch("--add-dir", "vendor")
        self.assert_refused(
            result, f"it is, or goes through, a link out of {self.project}"
        )
        self.shared.mkdir()
        (self.shared / "notes").symlink_to(outside)
        result = self.launch("--add-dir-ro", "~/claude-shared/notes")
        self.assert_refused(
            result, f"it is, or goes through, a link out of {self.shared}"
        )
        # Named by where it is, and a link the session cannot have made
        assert self.launch("--add-dir", str(outside)).status == 0
        mine = self.home / "mine"
        mine.symlink_to(outside)
        assert self.launch("--add-dir", str(mine)).status == 0
        # In a directory it can only read
        (self.ref / "more").symlink_to(outside)
        result = self.launch("--add-dir-ro", "~/ref", "--add-dir", "~/ref/more")
        assert result.status == 0, result.stderr

    @closed_to_its_owner
    def test_a_directory_whose_way_is_closed_to_the_launcher_is_refused(self):
        # A session of the project made vendor a link to the keys, and
        # closed the project: the launcher would not see the link, docker
        # would follow it as root. As a directory mounted next to the
        # project, as the project, and as a path to protect.
        keys = self.home / ".aws"
        keys.mkdir()
        vendor = self.project / "vendor"
        vendor.symlink_to(keys)
        self.project.chmod(0)
        self.cleanup.callback(self.project.chmod, 0o755)
        said = re.escape(
            f"it goes through {self.project}, which the launcher cannot look"
            " into, a session may have made it so: make it yours to read again"
            " (chmod u+rx)"
        )
        extra = [extra_dirs.ExtraDir(str(vendor))]
        with pytest.raises(Fatal, match=f"refusing to mount {vendor}: {said}"):
            extra_dirs.refuse_withheld_dirs(extra, self.host)
        started = dataclasses.replace(self.host, project_dir=str(vendor))
        with pytest.raises(Fatal, match=f"refusing to mount {vendor}: {said}"):
            extra_dirs.refuse_withheld_dirs([], started)
        protect = {"CLAUDE_AIRLOCK_PROTECT": str(vendor)}
        launch = settings.load_settings(protect, os.devnull)
        with pytest.raises(Fatal, match=f"cannot protect {vendor}: {said}"):
            extra_dirs.protected_dirs([], launch, self.host)
        # Open again, the link is seen for what it is
        self.project.chmod(0o755)
        with pytest.raises(Fatal, match=f"a link out of {self.project}"):
            extra_dirs.refuse_withheld_dirs(extra, self.host)

    @closed_to_its_owner
    def test_a_part_that_cannot_be_looked_into_is_not_mounted(self):
        # Nothing in it could be hidden: covered whole, it would be
        # mounted over itself
        agents = self.home / ".claude" / "agents"
        (agents / ".env").touch()
        agents.chmod(0)
        self.cleanup.callback(agents.chmod, 0o755)
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        refused = from_host.claude_part("agents", "ro,z")
        assert refused is not None
        assert refused.said == withheld.CANNOT_BE_LOOKED_INTO
        assert from_host.args == []

    def test_a_link_into_what_a_session_can_write_that_leads_out_is_refused(self):
        # The user keeps a link into the project, where a session pointed
        # what it leads to elsewhere, for the next launch to mount that
        outside = self.home / "documents"
        outside.mkdir()
        (self.project / "kit").symlink_to(outside)
        kit = self.home / "kit"
        kit.symlink_to(self.project / "kit")
        result = self.launch("--add-dir", str(kit))
        refused = f"it is, or goes through, a link out of {self.project}"
        self.assert_refused(result, refused)
        assert "Name the directory it leads to" in result.stderr
        # Into the project and no further, it is the project's
        (self.project / "kit").unlink()
        (self.project / "kit").mkdir()
        result = self.launch("--add-dir", str(kit))
        assert result.status == 0, result.stderr

    def test_a_dir_inside_the_project_has_its_secrets_hidden_once(self):
        inside = self.project / "sub"
        inside.mkdir()
        (inside / ".env").touch()
        flags = self.launch("--add-dir", "./sub").flags
        hidden = f"--volume=/dev/null:{inside / '.env'}:ro"
        assert flags.count(hidden) == 1

    def test_a_link_named_as_a_secret_has_what_it_leads_to_hidden(self):
        kept = self.project / "config" / "production.env"
        kept.parent.mkdir()
        kept.write_text("SECRET=1\n")
        (self.project / "apps").mkdir()
        (self.project / "apps" / ".envrc").symlink_to(kept)
        # Out of what the session has, and to no file: nothing to hide
        outside = self.work / "elsewhere.env"
        outside.touch()
        (self.project / ".netrc").unlink()
        (self.project / ".netrc").symlink_to(outside)
        (self.project / ".pypirc").symlink_to(self.project / "config")
        flags = self.launch().flags
        assert f"--volume=/dev/null:{kept}:ro" in flags
        assert not [flag for flag in flags if "elsewhere.env" in flag]
        assert f"--volume=/dev/null:{self.project / 'config'}:ro" not in flags

    def test_a_secret_with_a_colon_in_its_name_is_hidden_the_long_way(self):
        # A session can make one: refused, every later launch would be
        for name in (".env.a:b", '.env.a:b,"c"'):
            (self.project / name).touch()
        flags = self.launch().flags
        hidden = "--mount=type=bind,source=/dev/null,"
        assert f"{hidden}target={self.project}/.env.a:b,readonly" in flags
        quoted = f'"target={self.project}/.env.a:b,""c"""'
        assert f"{hidden}{quoted},readonly" in flags

    def test_a_secret_that_cannot_be_hidden_is_not_left_visible(self):
        (self.project / ".env.a:b\nc").touch()
        self.assert_refused(self.launch(), "cannot mount")

    @pytest.mark.parametrize("space", [" ", "\t", "\xa0", "\u3000"])
    def test_a_secret_with_a_colon_that_ends_in_white_space_is_refused_in_words(
        self, space: str
    ):
        # docker's reader of the long way takes no such path, and ended
        # each launch in words of its own
        secret = self.project / f".env.a:{space}"
        secret.touch()
        refused = f"cannot mount {str(secret)!r}: docker takes no path with a colon"
        self.assert_refused(self.launch(), f"{refused} that ends in white space")

    def test_white_space_of_pythons_alone_is_no_reason_to_refuse_a_secret(self):
        # docker's reader is of Go, where that is none, nor is what comes
        # before the end of a path any to either
        for name in (".env.a:\x1f", ".env.a: b"):
            (self.project / name).touch()
        flags = self.launch().flags
        for name in (".env.a:\x1f", ".env.a: b"):
            target = f"target={self.project}/{name}"
            assert f"--mount=type=bind,source=/dev/null,{target},readonly" in flags

    def test_a_path_protected_in_two_mounted_directories_is_mounted_once(self):
        kit = self.project / "sub" / "kit"
        kit.mkdir(parents=True)
        flags = self.launch(
            "--add-dir", "./sub", CLAUDE_AIRLOCK_PROTECT="sub/kit"
        ).flags
        assert flags.count(f"--volume={kit}:{kit}:ro,z") == 1

    def test_filesystem_root_is_refused(self):
        result = self.launch("--add-dir", "/")
        self.assert_refused(result, "it would defeat the sandbox")

    def test_a_directory_asked_for_read_only_is_read_only_whoever_else_names_it(
        self, subtests: pytest.Subtests
    ):
        # What one setting keeps a session from, another does not give back
        self.shared.mkdir()
        for args, env in (
            (["--add-dir-ro", "~/claude-shared"], {}),
            (["--add-dir", "~/claude-shared", "--add-dir-ro", "~/claude-shared"], {}),
            (["--add-dir-ro", "~/claude-shared", "--add-dir", "~/claude-shared"], {}),
            ([], {"CLAUDE_AIRLOCK_EXTRA_DIRS_RO": str(self.shared)}),
            (
                ["--add-dir", "~/claude-shared"],
                {"CLAUDE_AIRLOCK_EXTRA_DIRS_RO": str(self.shared)},
            ),
        ):
            with subtests.test(args=args, env=env):
                result = self.launch_anew(*args, **env)
                assert f"--volume={self.shared}:{self.shared}:ro,z" in result.flags
                assert f"--volume={self.shared}:{self.shared}:z" not in result.flags
                # Said to who asked for it writable after that
                last = [*env, *args][-2:-1] == ["--add-dir"]
                assert ("stays read-only" in result.stderr) == last

    def test_a_directory_asked_for_read_only_by_a_link_is_read_only(self):
        # The same directory by another name: mounted at each, it would be
        # writable at the one asked for writable
        self.shared.mkdir()
        link = self.home / "shared-link"
        link.symlink_to(self.shared)
        for args in (
            ["--add-dir", "~/claude-shared", "--add-dir-ro", "~/shared-link"],
            ["--add-dir-ro", "~/shared-link", "--add-dir", "~/claude-shared"],
        ):
            result = self.launch_anew(*args)
            volumes = [flag for flag in result.flags if flag.startswith("--volume=")]
            mounted = [flag for flag in volumes if str(self.shared) in flag]
            mounted += [flag for flag in volumes if str(link) in flag]
            assert len(mounted) == 1, mounted
            assert mounted[0].endswith(":ro,z")
            assert "it is mounted there alone" in result.stderr
        # Nor read-only by a link to the project
        (self.home / "project-link").symlink_to(self.project)
        refused = self.launch_anew("--add-dir-ro", "~/project-link")
        self.assert_refused(refused, "it is the project of this session")

    def test_a_read_only_directory_inside_a_writable_one_is_read_only_there(self):
        # ~/vendored as a link to a directory of the project, or of the
        # shared directory: read-only at its own path alone, it would be
        # writable where it is, the same files under another name
        vendor = self.project / "deep" / "vendor"
        kit = self.shared / "kit"
        for directory in (vendor, kit):
            directory.mkdir(parents=True)
        (self.home / "vendored").symlink_to(vendor)
        (self.home / "kit").symlink_to(kit)
        vendored, linked_kit = self.home / "vendored", self.home / "kit"
        result = self.launch("--add-dir-ro", "~/vendored", "--add-dir-ro", "~/kit")
        assert result.status == 0, result.stderr
        flags = result.flags
        for named, real in ((vendored, vendor), (linked_kit, kit)):
            assert f"--volume={named}:{named}:ro,z" in flags
            assert f"--volume={real}:{real}:ro,z" in flags
            assert f"{real} is mounted read-only: it is {named}" in result.stderr
        # Held in place where it is, it cannot be moved aside and made again
        held = self.project / "deep"
        assert f"--volume={held}:{held}:z" in flags
        protected = f"--env=CLAUDE_AIRLOCK_PROTECT={vendor}:{kit}"
        assert protected in flags
        # Named where it is, it is the directory mounted read-only itself
        flags = self.launch_anew("--add-dir-ro", str(vendor)).flags
        assert f"--volume={vendor}:{vendor}:ro,z" in flags
        assert not [flag for flag in flags if "CLAUDE_AIRLOCK_PROTECT" in flag]

    def test_the_project_asked_for_read_only_is_refused(self):
        result = self.launch("--add-dir-ro", ".")
        self.assert_refused(result, "cannot mount . read-only: it is the project")
        # Asked for as it is mounted anyway, it is passed over
        assert self.launch("--add-dir", ".").status == 0

    def test_default_shared_dir_is_mounted(self):
        self.shared.mkdir()
        flags = self.launch().flags
        assert f"--volume={self.shared}:{self.shared}:z" in flags

    def test_shared_dir_can_be_moved(self):
        self.shared.mkdir()
        flags = self.launch(CLAUDE_AIRLOCK_SHARED_DIR=str(self.ref)).flags
        assert f"--volume={self.ref}:{self.ref}:z" in flags
        assert not [flag for flag in flags if "claude-shared" in flag]

    def test_empty_shared_dir_setting_mounts_none(self):
        self.shared.mkdir()
        flags = self.launch(CLAUDE_AIRLOCK_SHARED_DIR="").flags
        assert not [flag for flag in flags if "claude-shared" in flag]

    def test_a_missing_named_shared_dir_aborts(self):
        result = self.launch(CLAUDE_AIRLOCK_SHARED_DIR="/nonexistent")
        self.assert_refused(result, "not a directory: /nonexistent")


class MountArgTest:
    def test_a_directory_with_a_colon_in_its_name_is_covered_the_long_way(self):
        # A session can make one: refused, every later launch would be
        with tempfile.TemporaryDirectory() as empty:
            assert covering(empty, "/p/a").arg == f"--volume={empty}:/p/a:ro,z"
            long = f"--mount=type=bind,source={empty},target=/p/a:b,readonly"
            assert covering(empty, "/p/a:b").arg == long
            with pytest.raises(Fatal):
                covering(empty, "/p/a:b\nc")

    def test_a_bind_source_that_is_not_there_is_refused(self):
        # Docker would make a directory of it, owned by root
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory, "moved.py")
            with pytest.raises(Fatal) as refused:
                mount_arg(str(missing), "/moved.py", "ro,z")
            assert "does not exist" in str(refused.value)
            assert not missing.exists()

    def test_a_source_that_is_there_and_a_volume_are_taken(self):
        with tempfile.TemporaryDirectory() as directory:
            there = Path(directory, "here.py")
            there.touch()
            assert (
                mount_arg(str(there), "/here.py", "ro,z")
                == f"--volume={there}:/here.py:ro,z"
            )
            # Not a link that leads nowhere: docker would make it where it
            # leads, as root
            dangling = Path(directory, "link")
            dangling.symlink_to(Path(directory, "nowhere"))
            with pytest.raises(Fatal, match="a link to what does not exist"):
                mount_arg(str(dangling), "/link")
        # Nor is a path of the machine docker runs in looked for on this one
        inside = "/run/host-services/ssh-auth.sock"
        assert (
            mount_arg(inside, "/tmp/agent.sock", daemons=True)
            == f"--volume={inside}:/tmp/agent.sock"
        )
        # A named volume has no path to be missing
        assert mount_arg("a-volume", "/data") == "--volume=a-volume:/data"

    def test_a_mount_that_is_not_utf8_is_refused_by_what_is_not(self):
        # docker sends mounts to the daemon as JSON, where what is not
        # UTF-8 becomes another character, for the mount to go elsewhere
        refusals = (
            (lambda: mount_arg(os.fsdecode(b"vol\xfc"), "/data"), "vol\\xfc"),
            (lambda: mount_arg("vol", os.fsdecode(b"/M\xfcller")), "at /M\\xfcller"),
            # Half a surrogate pair, as JSON can hold, by its number
            (lambda: mount_arg("vol", "/p/\ud800"), "at /p/\\ud800"),
            # The long way, for a colon
            (lambda: covering("/", os.fsdecode(b"/a:\xfc")).arg, "at /a:\\xfc"),
        )
        for made, named in refusals:
            with pytest.raises(Fatal) as refused:
                made()
            assert f"cannot mount {named}: the path is not UTF-8" in str(refused.value)


class WrittenTest:
    """What a session can write, or could at an earlier launch, as the
    one answer every place that asks it is given, see Written.reaches."""

    WRITES = "which a session can write, or could at an earlier launch"

    @pytest.fixture(autouse=True)
    def given_made(self, tmp_path: Path) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.given = self.top / "given"
        self.given.mkdir()
        self.written = withheld.Written.of([str(self.given)])

    def test_what_is_in_it_or_leads_into_it_is_said(self):
        kept = self.given / "kept"
        kept.write_text("")
        said = f"it leads to {kept}, in {self.given}, {self.WRITES}"
        assert self.written.reaches(str(kept)) == said
        # By where it leads, from anywhere
        link = self.top / "link"
        link.symlink_to(kept)
        assert self.written.reaches(str(link)) == said
        # And the directory itself
        said = f"it leads to {self.given}, {self.WRITES}"
        assert self.written.reaches(str(self.given)) == said
        # Not what is neither
        assert self.written.reaches(str(self.top)) == ""

    def test_what_goes_through_a_link_in_it_is_said(self):
        # Wherever the link leads: the session can point it elsewhere
        outside = self.top / "outside"
        outside.write_text("")
        (self.given / "out").symlink_to(outside)
        link = self.top / "link"
        link.symlink_to(self.given / "out")
        assert self.written.reaches(str(link)) == (
            f"it leads to {outside} through {self.given / 'out'}, a link in"
            f" {self.given}, {self.WRITES}"
        )
        assert self.written.reaches(str(outside)) == ""

    def test_a_loop_of_links_in_it_is_said(self):
        (self.given / "loop").symlink_to("loop")
        link = self.top / "link"
        link.symlink_to(self.given / "loop")
        said = f"it leads to {self.given / 'loop'}, in {self.given}, {self.WRITES}"
        assert self.written.reaches(str(link)) == said

    def test_a_file_of_more_than_one_name_is_said_but_where_names_are_not_asked(
        self,
    ):
        # Where the other is cannot be told, in what a session writes for
        # all the launcher knows
        kept = self.top / "kept"
        kept.write_text("")
        (self.top / "other").hardlink_to(kept)
        nothing = withheld.NOTHING_WRITTEN
        assert nothing.reaches(str(kept)) == (
            "it is a file of 2 names (a hard link), and where the others are"
            " cannot be told"
        )
        assert nothing.reaches(str(kept), names=False) == ""
        # Nor a directory, which has a name in each directory in it
        (self.top / "below").mkdir()
        assert nothing.reaches(str(self.top)) == ""

    def test_a_file_kept_as_written_for_its_names_is_said_by_them_while_it_has_them(
        self,
    ):
        kept = self.top / "kept"
        kept.write_text("")
        other = self.top / "other"
        other.hardlink_to(kept)
        assert withheld.more_names(str(kept)) == str(kept)
        link = self.top / "link"
        link.symlink_to(kept)
        assert withheld.more_names(str(link)) == str(kept)
        before = withheld.Written.of((), [remembered.WrittenDir.given(str(kept))])
        names = (
            "it is a file of 2 names (a hard link), and where the others are"
            " cannot be told"
        )
        assert before.reaches(str(kept)) == names
        assert before.reaches(str(link)) == names
        # With one name again, it is what a session could write
        other.unlink()
        assert withheld.more_names(str(kept)) == ""
        said = f"it leads to {kept}, {self.WRITES}"
        assert before.reaches(str(kept)) == said
        assert before.reaches(str(link)) == said
        # One a session writes at this launch is said as that
        other.hardlink_to(kept)
        assert withheld.Written.of([str(kept)]).reaches(str(kept)) == said

    @closed_to_its_owner
    def test_a_way_that_cannot_be_told_is_said(self):
        closed = self.top / "closed"
        (closed / "inside").mkdir(parents=True)
        closed.chmod(0)
        try:
            said = withheld.NOTHING_WRITTEN.reaches(str(closed / "inside" / "x"))
        finally:
            closed.chmod(0o755)
        assert said.startswith(f"it goes through {closed}, which the launcher cannot")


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


def targets(flags: list[str]) -> list[str]:
    """Where each mount of a docker run goes, the short way and the long."""
    found = []
    for flag in flags:
        if flag.startswith("--volume="):
            found.append(flag.split(":")[1])
        elif flag.startswith("--mount="):
            found += [
                p[len("target=") :] for p in flag.split(",") if p.startswith("target=")
            ]
    return found


class AcrossLaunchesTest(LauncherTest):
    """What a session can undo of what keeps it in, for the next launch."""

    @pytest.fixture(autouse=True)
    def outside_made(self, sandbox: None) -> None:
        self.ref = self.home / "ref"
        self.outside = self.home / "documents"
        self.outside.mkdir()

    def launch(self, *args: str, **options: Any) -> Result:
        """Launch with nothing noted of the launches before it: these
        look at the session of more than one."""
        (self.work / "log").unlink(missing_ok=True)
        return super().launch(*args, **options)

    def test_a_file_hidden_through_a_link_stays_hidden_once_the_link_is_gone(self):
        secrets = self.project / "config" / "dev.secrets"
        secrets.parent.mkdir()
        secrets.write_text("KEY=1\n")
        (self.project / ".env").unlink()
        (self.project / ".env").symlink_to("config/dev.secrets")
        hidden = f"--volume=/dev/null:{secrets}:ro"
        assert hidden in self.launch().flags
        # What a session can do: nothing named it a secret then
        (self.project / ".env").unlink()
        assert hidden in self.launch().flags
        # Held where it is, as a file hidden by its own name
        held = f"--volume={secrets.parent}:{secrets.parent}:z"
        assert held in self.launch().flags
        # Gone, and made again by its name: it is no longer remembered
        secrets.unlink()
        assert hidden not in self.launch().flags
        secrets.write_text("KEY=1\n")
        assert hidden not in self.launch().flags

    def test_a_protected_path_through_a_link_a_session_can_replace_is_refused(self):
        vendor = self.project / "vendor" / "docs"
        vendor.mkdir(parents=True)
        (self.project / "docs").symlink_to("vendor/docs")
        (self.project / "v").symlink_to("vendor")
        for raw in ("docs", "v/docs"):
            result = self.launch(CLAUDE_AIRLOCK_PROTECT=raw)
            self.assert_refused(result, f"cannot protect {raw}: it is, or goes through")
        # Out of every mount, as well
        (self.project / "out").symlink_to(self.outside)
        result = self.launch(CLAUDE_AIRLOCK_PROTECT="out")
        self.assert_refused(result, "cannot protect out: it is, or goes through")
        # Named by where it leads, and a link in what is read-only
        assert self.launch(CLAUDE_AIRLOCK_PROTECT="vendor/docs").status == 0
        (self.ref / "docs").mkdir()
        (self.ref / "linked").symlink_to("docs")
        result = self.launch(
            "--add-dir-ro", "~/ref", CLAUDE_AIRLOCK_PROTECT="~/ref/linked"
        )
        assert result.status == 0, result.stderr

    def test_a_project_deep_in_a_directory_mounted_with_it_is_held_in_place(self):
        # Moved under node_modules, the next launch would not look in it
        mono = self.home / "mono"
        web = mono / "apps" / "web"
        web.mkdir(parents=True)
        (web / ".env").touch()
        flags = self.launch("--add-dir", str(mono), cwd=web).flags
        assert f"--volume={mono / 'apps'}:{mono / 'apps'}:z" in flags
        assert f"--volume=/dev/null:{web / '.env'}:ro" in flags

    @closed_to_its_owner
    def test_what_is_covered_is_mounted_at_once_only(self):
        closed = self.project / "closed"
        closed.mkdir()
        (closed / "secret").write_text("KEY=1\n")
        (self.project / ".env").unlink()
        (self.project / ".env").symlink_to("closed/secret")
        closed.chmod(0o300)
        try:
            result = self.launch(CLAUDE_AIRLOCK_PROTECT="closed")
        finally:
            closed.chmod(0o700)
        assert result.status == 0, result.stderr
        found = targets(result.flags)
        assert found.count(str(closed)) == 1
        assert str(closed / "secret") not in found
        # Remembered all the same, for once it is opened again
        (self.project / ".env").unlink()
        assert f"--volume=/dev/null:{closed / 'secret'}:ro" in self.launch().flags

    @closed_to_its_owner
    def test_a_file_hidden_before_where_nothing_looks_stays_hidden(self):
        # Under node_modules, which is not looked into, in a directory a
        # session closed to the launcher, for the file to be forgotten and
        # readable once it opens it again
        closed = self.project / "node_modules" / "kept"
        closed.mkdir(parents=True)
        secrets = closed / "dev.secrets"
        secrets.write_text("KEY=1\n")
        (self.project / ".env").unlink()
        (self.project / ".env").symlink_to(secrets)
        hidden = f"--volume=/dev/null:{secrets}:ro"
        assert hidden in self.launch().flags
        (self.project / ".env").unlink()
        closed.chmod(0)
        self.cleanup.callback(closed.chmod, 0o700)
        result = self.launch()
        assert result.status == 0, result.stderr
        assert hidden in result.flags
        closed.chmod(0o700)
        assert hidden in self.launch().flags

    def test_a_file_hidden_only_as_remembered_is_said_with_how_to_forget_it(self):
        # A session can leave a link named as a file of secrets to a file
        # of the user's that holds none, and remove it once a launch has
        # seen it: the file reads as empty in every later session
        main = self.project / "src" / "main.py"
        main.parent.mkdir()
        main.write_text("print(1)\n")
        link = self.project / ".env.x"
        link.symlink_to(main)
        hidden = f"--volume=/dev/null:{main}:ro"
        result = self.launch()
        assert hidden in result.flags
        # Not said while the link is there, which says why
        assert "hidden only because" not in result.stderr
        link.unlink()
        result = self.launch()
        assert hidden in result.flags
        record = self.state / "remembered.json"
        assert (
            "1 file is hidden only because a link named as a file of secrets led"
            f" to it at an earlier launch, though the link is gone: {main}. To have"
            " it read again, remove its path from hidden_through_links in"
            f" {record}\n"
        ) in result.stderr
        # A line of its own in the record, by the directory it was found in
        text = record.read_text()
        assert f'"{main}"' in [line.strip() for line in text.splitlines()]
        kept = json.loads(text)
        kept["hidden_through_links"][str(self.project)].remove(str(main))
        record.write_text(json.dumps(kept))
        result = self.launch()
        assert hidden not in result.flags
        assert "hidden only because" not in result.stderr

    def test_a_file_of_a_part_hidden_only_as_remembered_is_kept_by_the_part(self):
        skills = self.home / ".claude" / "skills"
        creds = skills / "deploy" / "creds.json"
        creds.parent.mkdir()
        creds.write_text("{}\n")
        kept = {str(skills): (str(creds),)}
        roots = (str(self.project),)
        from_host = withheld.HostMounts(self.host, roots=roots, linked_before=kept)
        assert from_host.claude_part("skills", "ro,z") is None
        assert (from_host.searched, from_host.again) == ([str(skills)], [str(creds)])
        searched = [*roots, *from_host.searched]
        remembered.remember(
            self.host, hidden_through_links=from_host.linked, searched=searched
        )
        loaded = remembered.Remembered.load(self.host).hidden_through_links
        assert loaded == kept
        # Not hidden only as remembered while the link is there
        (creds.parent / ".env").symlink_to("creds.json")
        from_host = withheld.HostMounts(self.host, roots=roots, linked_before=kept)
        assert from_host.claude_part("skills", "ro,z") is None
        assert (from_host.linked, from_host.again) == ([str(creds)], [])

    @closed_to_its_owner
    def test_a_base_a_session_closed_ends_the_launch_with_the_chmod_to_run(self):
        # The base is every sandboxed session's ~/.claude, its mode theirs
        # to change: said, not a traceback, for every later launch
        home.prepare_home(self.host)
        self.cleanup.callback(self.base.chmod, 0o700)
        said = (
            f"cannot prepare {self.base} for a session (Permission denied), a"
            " session may have made it so: make it yours to use again (chmod"
            f" u+rwx {self.base}) for a session to start"
        )
        for mode in (0o000, 0o600, 0o500):
            self.base.chmod(mode)
            with pytest.raises(Fatal, match=re.escape(said)):
                home.prepare_home(self.host)
        self.base.chmod(0o700)
        home.prepare_home(self.host)

    def test_a_protected_path_that_is_hidden_is_mounted_once(self):
        result = self.launch(CLAUDE_AIRLOCK_PROTECT=".env")
        assert result.status == 0, result.stderr
        found = targets(result.flags)
        assert found.count(str(self.project / ".env")) == 1
        assert f"--volume=/dev/null:{self.project / '.env'}:ro" in result.flags

    def test_a_project_started_in_a_link_a_session_left_is_refused(self):
        # A session of the project made docs a link out of it, for the
        # next launch started there to mount what it leads to, writable
        assert self.launch().status == 0
        docs = self.project / "docs"
        docs.symlink_to(self.outside)
        result = self.launch(cwd=docs, PWD=str(docs))
        self.assert_refused(
            result,
            f"refusing to mount {docs}: it is, or goes through, a link out of"
            f" {self.project}",
        )
        assert "Start from the directory it leads to" in result.stderr
        # Nor remembered as a directory a session can write
        written = remembered.Remembered.load(self.host).written
        assert str(docs) not in [each.path for each in written]
        # Started from where it leads, it is a project like any other
        result = self.launch(cwd=self.outside)
        assert result.status == 0, result.stderr

    def test_a_link_left_where_a_session_could_write_is_refused_later(self):
        # Writable at one launch, read-only at the next: the link is the
        # doing of a session all the same
        assert self.launch("--add-dir", "~/ref").status == 0
        (self.ref / "more").symlink_to(self.outside)
        result = self.launch("--add-dir-ro", "~/ref", "--add-dir", "~/ref/more")
        self.assert_refused(result, f"it is, or goes through, a link out of {self.ref}")
        result = self.launch("--add-dir-ro", "~/ref/more")
        self.assert_refused(result, f"it is, or goes through, a link out of {self.ref}")

    def test_a_link_into_another_project_is_a_link_out_of_its_own(self):
        # Both written at earlier launches: a session of one leaves a link
        # to the other, for a launch of a third to give it what the
        # other's sessions wrote, or its user's secrets there
        one, other = self.home / "one", self.home / "other"
        (other / "sub").mkdir(parents=True)
        one.mkdir()
        for project in (one, other):
            assert self.launch(cwd=project).status == 0
        docs = one / "docs"
        docs.symlink_to(other / "sub")
        out = f"it is, or goes through, a link out of {one}"
        self.assert_refused(self.launch("--add-dir", str(docs)), out)
        self.assert_refused(self.launch(cwd=docs, PWD=str(docs)), out)
        # Into a directory given to write at this launch, it gives the
        # session nothing it does not have
        result = self.launch("--add-dir", str(other), "--add-dir", str(docs))
        assert result.status == 0, result.stderr

    def test_a_link_left_in_what_a_session_writes_of_claude_is_its_doing(self):
        # The plugins, and with CLAUDE_AIRLOCK_RW_CONFIG the configuration,
        # are the host's, written by every session: a link one leaves
        # there is as much its doing as one in the project
        claude = self.home / ".claude"
        market = claude / "plugins" / "market"
        market.mkdir(parents=True)
        (market / "kit").symlink_to(self.outside)
        kit = self.home / "kit"
        kit.symlink_to(market / "kit")
        out = f"it is, or goes through, a link out of {claude / 'plugins'}"
        self.assert_refused(self.launch("--add-dir", str(kit)), out)
        # The user's skills are a plugin's, which a session pointed out
        (market / "skills").symlink_to(self.outside)
        (claude / "skills").rmdir()
        (claude / "skills").symlink_to(market / "skills")
        result = self.launch()
        assert result.status == 0, result.stderr
        assert f"{claude / 'skills'} is not mounted" in result.stderr
        assert out in result.stderr
        assert not [f for f in result.flags if f.startswith(f"--volume={claude}/skil")]
        (claude / "skills").unlink()
        (claude / "skills").mkdir()
        # Written at one launch, the link left in hooks is the doing of a
        # session at the next, which does not write them
        launched = self.launch(CLAUDE_AIRLOCK_RW_CONFIG="1")
        assert launched.status == 0, launched.stderr
        (claude / "hooks" / "kit").symlink_to(self.outside)
        (self.home / "hooks-kit").symlink_to(claude / "hooks" / "kit")
        out = f"it is, or goes through, a link out of {claude / 'hooks'}"
        self.assert_refused(self.launch("--add-dir", "~/hooks-kit"), out)
        # Each kept as written, with where it led
        kept = remembered.Remembered.load(self.host).written
        led = {each.path: each.led for each in kept}
        for name in ("plugins", "projects", "hooks", "settings.json"):
            assert led[str(claude / name)] == str(claude / name), name

    def test_a_part_a_session_pointed_elsewhere_is_not_kept_as_written(self):
        # The plugins kept in a repository of dotfiles, which a session
        # pointed at the home: refused for that, and not remembered as
        # leading there, for every later launch to take the home for a
        # session's
        claude = self.home / ".claude"
        dotfiles = self.home / "dotfiles"
        (dotfiles / "plugins").mkdir(parents=True)
        (claude / "plugins").symlink_to(dotfiles / "plugins")
        assert self.launch("--add-dir", str(dotfiles)).status == 0
        (dotfiles / "plugins").rmdir()
        (dotfiles / "plugins").symlink_to(self.home)
        self.assert_refused(
            self.launch(),
            f"refusing to mount {claude / 'plugins'}: it is, or goes through, a"
            f" link out of {dotfiles}",
        )
        led = [each.led for each in remembered.Remembered.load(self.host).written]
        assert str(self.home) not in led
        # Put back, the next launch goes ahead
        (dotfiles / "plugins").unlink()
        (dotfiles / "plugins").mkdir()
        result = self.launch()
        assert result.status == 0, result.stderr

    def remembered_made_a_link(self) -> tuple[Path, Path]:
        """A monorepo and a directory in it, both written at earlier
        launches, where a session of the monorepo made the directory a
        link to ~/.aws, and left docs, a link there too. The monorepo and
        ~/.aws."""
        mono = self.home / "mono"
        front = mono / "front"
        front.mkdir(parents=True)
        for project in (mono, front):
            assert self.launch(cwd=project).status == 0
        aws = self.home / ".aws"
        aws.mkdir()
        (aws / "credentials").write_text("[default]\nkey = 1\n")
        front.rename(mono / "aside")
        front.symlink_to(aws)
        (mono / "docs").symlink_to(aws)
        return mono, aws

    def test_a_remembered_directory_made_a_link_vouches_for_nothing(self):
        # Where it leads now is the session's choice, not what was written
        mono, aws = self.remembered_made_a_link()
        docs = mono / "docs"
        out = f"it is, or goes through, a link out of {mono}"
        self.assert_refused(self.launch("--add-dir", str(docs)), out)
        self.assert_refused(self.launch(cwd=docs, PWD=str(docs)), out)
        front = mono / "front"
        self.assert_refused(self.launch(cwd=front, PWD=str(front)), out)
        # Nor is the git config, the user's link into dotfiles a session
        # pointed at the credentials
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        assert self.launch(cwd=dotfiles).status == 0
        (dotfiles / "gitconfig").symlink_to(aws / "credentials")
        (self.home / ".gitconfig").symlink_to(dotfiles / "gitconfig")
        result = self.launch()
        assert result.status == 0, result.stderr
        assert not [flag for flag in result.flags if ".gitconfig" in flag]
        assert f"a link out of {dotfiles}" in result.stderr

    def test_a_directory_kept_by_its_path_alone_is_taken_as_holds_back(self):
        # As an earlier version kept them: where each led is not known,
        # and where it leads now is not taken for it
        mono, _ = self.remembered_made_a_link()
        record = self.state / "remembered.json"
        kept = json.loads(record.read_text())
        kept["written"] = [each["path"] for each in kept["written"]]
        record.write_text(json.dumps(kept))
        docs = mono / "docs"
        out = f"it is, or goes through, a link out of {mono}"
        self.assert_refused(self.launch("--add-dir", str(docs)), out)
        # A link the user keeps in one, into it, is still let by
        (mono / "docs").unlink()
        (mono / "docs").symlink_to("aside")
        assert self.launch("--add-dir", str(docs)).status == 0
