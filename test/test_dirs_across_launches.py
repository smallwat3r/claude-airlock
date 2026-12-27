#!/usr/bin/env python3
"""What one launch leaves of the directories next to the project for the
next."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from harness import LauncherTest, Result, closed_to_its_owner

from claude_airlock.errors import Fatal
from claude_airlock.sandbox.mounts import home, remembered, withheld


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
