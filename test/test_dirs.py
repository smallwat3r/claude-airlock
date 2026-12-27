#!/usr/bin/env python3
"""The directories mounted next to the project."""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import tempfile
import unittest.mock
from pathlib import Path
from typing import Any

import pytest
from dirs_harness import planned_settings
from harness import CHOSEN, LauncherTest, closed_to_its_owner

from claude_airlock import settings
from claude_airlock.dashboard.host import sidecar
from claude_airlock.docker import covering, mount_arg, rendered
from claude_airlock.errors import Fatal
from claude_airlock.sandbox.mounts import extra_dirs, remembered, withheld
from claude_airlock.sandbox.mounts.hidden import hidden_files, to_cover
from claude_airlock.sandbox.mounts.placed import Placed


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
