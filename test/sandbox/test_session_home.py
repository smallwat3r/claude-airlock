#!/usr/bin/env python3
"""What a session is given of the home."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from harness import closed_to_its_owner
from home_harness import (
    MountedHomeTest,
    closed_once_called,
    kept_in,
    swapped_once_seen,
    tells_case_apart,
    theirs_in,
)

from claude_airlock import errors, settings
from claude_airlock.sandbox import session
from claude_airlock.sandbox.mounts import home, withheld


class HomeTest(MountedHomeTest):
    """A session's ~/.claude is the launcher's, with named parts of the
    host's."""

    def test_the_hosts_claude_directory_is_not_mounted(self):
        flags = self.launch().flags
        assert self.mounted_at(flags, self.CLAUDE) == [
            f"--volume={self.base}:{self.CLAUDE}:z"
        ]
        assert self.base.stat().st_mode & 511 == 448

    def test_only_what_is_named_comes_from_the_host(self):
        claude = self.home / ".claude"
        for name in ("sessions", "jobs", "daemon"):
            (claude / name).mkdir()
        (claude / ".credentials.json").write_text("{}")
        flags = self.launch().flags
        from_host = sorted(
            flag.split(":")[1][len(self.CLAUDE) + 1 :]
            for flag in flags
            if flag.startswith(f"--volume={claude}/")
        )
        assert from_host == sorted(
            (*settings.CONFIG_FILES, *settings.CONFIG_TREES, "plugins", "projects")
        )
        assert {"settings.json", "CLAUDE.md", "hooks", "skills"} <= set(from_host)
        for name in ("plugins", "projects"):
            assert f"--volume={claude / name}:{self.CLAUDE}/{name}:z" in flags

    def test_every_mount_in_it_has_something_to_go_over(self):
        for extra in ({}, {"CLAUDE_AIRLOCK_SHARED_HISTORY": "1"}):
            flags = self.launch(**extra).flags
            (self.work / "log").unlink()
            inside = [
                flag.split(":")
                for flag in flags
                if flag.startswith(("--volume=", "--tmpfs="))
                and flag.split(":")[1 if flag.startswith("--volume=") else 0]
                .removeprefix("--tmpfs=")
                .startswith(self.CLAUDE + "/")
            ]
            assert len(inside) > 12
            for parts in inside:
                if parts[0].startswith("--tmpfs="):
                    over = self.base / Path(parts[0].removeprefix("--tmpfs=")).name
                    assert over.is_dir(), over
                    continue
                source = Path(parts[0].removeprefix("--volume="))
                over = self.base / Path(parts[1]).relative_to(self.CLAUDE)
                assert source.exists(), source
                # A file where a file goes, docker would make a directory
                assert over.is_dir() == source.is_dir(), over

    def test_what_a_session_left_where_a_mount_goes_in_the_base_is_made_anew(self):
        # A mount over a link would land where it leads: the host's
        # settings under the plugins mounted after them, and every later
        # session would read what a session wrote in their place
        assert self.launch().status == 0
        settings_json = self.base / "settings.json"
        settings_json.unlink()
        settings_json.symlink_to("plugins/x/settings.json")
        hooks = self.base / "hooks"
        hooks.rmdir()
        hooks.write_text("echo planted\n")
        (self.base / "sessions").rmdir()
        (self.base / "sessions").symlink_to(self.home)
        (self.base / "history.jsonl").unlink()
        (self.base / "history.jsonl").mkdir()
        (self.base / "history.jsonl" / "kept").touch()
        (self.work / "log").unlink()
        result = self.launch()
        assert result.status == 0, result.stderr
        for name in ("settings.json", "history.jsonl"):
            assert stat.S_ISREG((self.base / name).lstat().st_mode), name
        for name in ("hooks", "sessions"):
            assert stat.S_ISDIR((self.base / name).lstat().st_mode), name
            assert list((self.base / name).iterdir()) == []
        assert f"{settings_json} was a link, where a file is to be" in result.stderr
        assert f"{hooks} was of another kind" in result.stderr
        # What the link led to is left as it was
        assert (self.home / ".claude" / "settings.json").read_text() == "{}\n"
        assert (self.home / "proj").is_dir()

    @closed_to_its_owner
    def test_what_cannot_be_looked_at_in_the_base_is_said_by_its_path(self):
        # The base is every session's to close, also once a launch has
        # found it open: the moment it looks at the first name in it
        real = os.stat

        def looked(name, *args, **kwargs):
            if kwargs.get("dir_fd") is not None:
                self.base.chmod(0)
            return real(name, *args, **kwargs)

        with (
            mock.patch.object(os, "stat", looked),
            pytest.raises(errors.Fatal) as refused,
        ):
            home.prepare_home(self.host)
        self.base.chmod(0o700)
        assert str(refused.value) == (
            f"cannot prepare {self.base / home.MOUNTED_TREES[0]} for a session"
            f" ({os.strerror(errno.EACCES)}), a session may have made it so: make"
            f" {self.base} yours to use again (chmod u+rwx {self.base}) for a"
            " session to start"
        )

    def test_what_cannot_be_put_aside_in_the_base_ends_the_launch_in_words(self):
        # A link where a file goes, that cannot be given another name
        home.prepare_home(self.host)
        place = self.base / "settings.json"
        place.unlink()
        place.symlink_to("plugins/x/settings.json")
        kept = OSError(errno.EPERM, os.strerror(errno.EPERM), place.name)
        with (
            mock.patch.object(os, "rename", side_effect=kept),
            pytest.raises(errors.Fatal) as refused,
        ):
            home.prepare_home(self.host)
        assert str(refused.value) == (
            f"{place} is not a file, where one is to be, and cannot be removed"
            f" ({os.strerror(errno.EPERM)}): remove it for a session to start"
        )
        assert place.is_symlink()

    @closed_to_its_owner
    def test_a_base_closed_as_something_is_put_aside_is_the_one_to_open(self):
        # Not the link there to remove: closed, the base has no name of
        # its own given or taken
        home.prepare_home(self.host)
        place = self.base / "settings.json"
        place.unlink()
        place.symlink_to("plugins/x/settings.json")
        with (
            closed_once_called("rename", place.name, self.base),
            pytest.raises(errors.Fatal) as refused,
        ):
            home.prepare_home(self.host)
        self.base.chmod(0o700)
        assert str(refused.value) == (
            f"cannot prepare {place} for a session ({os.strerror(errno.EACCES)}), a"
            f" session may have made it so: make {self.base} yours to use again"
            f" (chmod u+rwx {self.base}) for a session to start"
        )

    def test_the_config_is_seeded_whatever_a_session_puts_in_the_base_meanwhile(self):
        # By the other name it is written under first, were that there: a
        # directory ended the launch, and a file was the config of every
        # session
        (self.home / ".claude.json").write_text('{"theme": "dark"}\n')
        real = tempfile.mkstemp

        def mkstemp(*args, **kwargs):
            descriptor, partial = real(*args, **kwargs)
            if os.path.dirname(partial) == str(self.base):
                os.unlink(partial)
                os.mkdir(partial)
            return descriptor, partial

        with mock.patch.object(tempfile, "mkstemp", mkstemp):
            home.prepare_home(self.host)
        assert json.loads((self.base / home.CONFIG).read_text()) == {"theme": "dark"}
        assert stat.S_ISREG((self.base / "settings.json").lstat().st_mode)

    @pytest.mark.parametrize(
        "inner",
        [
            "../beside",
            "../beside/x.md",
            ".",
            "./x.md",
            "z/../x.md",
            "z//x.md",
            "/x.md",
            "",
        ],
    )
    def test_no_place_is_made_by_what_is_no_path_of_names_in_the_base(self, inner: str):
        # No caller has such a one. A directory next to the base was
        # removed by the first, as what is in the way of a place is, and
        # the base itself emptied by the third
        home.prepare_home(self.host)
        for held in (self.state / "beside" / "held", self.base / "x.md" / "held"):
            held.mkdir(parents=True)
        before = kept_in(self.state)
        with pytest.raises(ValueError, match="no path of names in the base"):
            home.place_anew_in_base(self.host, inner)
        assert not home.place_in_base(self.host, inner)
        assert kept_in(self.state) == before

    def test_a_link_of_the_users_own_in_the_hosts_claude_is_theirs(self):
        # The user's kit of skills kept elsewhere, as it is
        skills = self.home / ".claude" / "skills"
        skills.rmdir()
        kept = self.home / "kit" / "skills"
        kept.mkdir(parents=True)
        skills.symlink_to(kept)
        result = self.launch()
        assert result.status == 0, result.stderr
        assert skills.is_symlink()
        assert "was a link" not in result.stderr
        assert f"--volume={skills}:{self.CLAUDE}/skills:ro,z" in result.flags

    def test_a_file_where_a_directory_of_claude_goes_is_said_in_a_line(self):
        hooks = self.home / ".claude" / "hooks"
        hooks.rmdir()
        hooks.touch()
        result = self.launch()
        assert result.status == 1
        assert f"{hooks} is not a directory, where Claude Code keeps its hooks" in (
            result.stderr
        )
        assert "Traceback" not in result.stderr

    def test_what_a_session_took_from_dotfiles_claudes_config_leads_to_has_a_stand_in(
        self, subtests: pytest.Subtests
    ):
        # Parts of ~/.claude kept as links into dotfiles, which a session
        # was given, and so are remembered as what one writes: it removed
        # what they lead to, or put a file in the way. Each is kept back
        # with a stand-in, and the later launches go ahead
        claude = self.home / ".claude"
        empty = self.state / "history" / "empty"
        stand_ins = self.state / "history" / "stand-ins"
        for name, cover in (("CLAUDE.md", stand_ins / "CLAUDE.md"), ("skills", empty)):
            with subtests.test(name=name):
                dotfiles = self.home / f"dotfiles-{name}"
                dotfiles.mkdir()
                kept = claude / name
                shutil.rmtree(kept) if kept.is_dir() else kept.unlink(missing_ok=True)
                if name == "skills":
                    (dotfiles / name).mkdir()
                else:
                    (dotfiles / name).write_text("# Rules\n")
                os.symlink(dotfiles / name, kept)
                given = self.launch("--add-dir", str(dotfiles))
                assert given.status == 0, given.stderr
                for gone in ("removed", "a file in the way"):
                    if dotfiles.is_dir():
                        shutil.rmtree(dotfiles)
                    if gone == "a file in the way":
                        dotfiles.write_text("")
                    (self.work / "log").unlink(missing_ok=True)
                    result = self.launch()
                    assert result.status == 0, (gone, result.stderr)
                    said = f"{kept} is not mounted, the session has an empty one"
                    assert f"{said}: it is a link to what does not exist" in (
                        result.stderr
                    )
                    assert f"--volume={cover}:{self.CLAUDE}/{name}:ro,z" in (
                        result.flags
                    )
                    # Where a session writes it, it ends the launch, said
                    (self.work / "log").unlink(missing_ok=True)
                    result = self.launch(CLAUDE_AIRLOCK_RW_CONFIG="1")
                    assert result.status == 1
                    assert f"refusing to mount {claude}" in result.stderr
                    assert "it is a link to what does not exist" in result.stderr
                    assert "Traceback" not in result.stderr
                # As it was, for the next part's launches
                dotfiles.unlink()
                kept.unlink()
                if name == "skills":
                    kept.mkdir()
                else:
                    kept.write_text("# Rules\n")

    def test_what_a_session_left_of_another_kind_where_claudes_config_leads_has_a_stand_in(
        self, subtests: pytest.Subtests
    ):
        # Parts of ~/.claude kept as links into dotfiles, which a session
        # was given: it left a directory where a file was, a pipe where a
        # file was, a file where a directory was. docker mounts no
        # directory over a file, and Claude Code would wait on the pipe
        claude = self.home / ".claude"
        empty = self.state / "history" / "empty"
        stand_ins = self.state / "history" / "stand-ins"
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        assert self.launch("--add-dir", str(dotfiles)).status == 0
        for name, left, found, takes in (
            ("CLAUDE.md", Path.mkdir, "a directory", "a file"),
            ("settings.json", Path.mkdir, "a directory", "a file"),
            ("CLAUDE.md", os.mkfifo, "no plain file", "a file"),
            ("skills", Path.touch, "a file", "a directory"),
        ):
            with subtests.test(name=name, found=found):
                kept = claude / name
                shutil.rmtree(kept) if kept.is_dir() else kept.unlink()
                os.symlink(dotfiles / name, kept)
                left(dotfiles / name)
                cover = empty if name == "skills" else stand_ins / name
                (self.work / "log").unlink(missing_ok=True)
                result = self.launch()
                assert result.status == 0, result.stderr
                why = (
                    f"it is, or leads to, {found}, where a session has {takes}, and"
                    " nothing of another kind is mounted there"
                )
                assert (
                    f"{kept} is not mounted, the session has an empty one: {why}"
                ) in result.stderr
                assert f"--volume={cover}:{self.CLAUDE}/{name}:ro,z" in result.flags
                assert not [f for f in result.flags if f"={kept}:" in f]
                # Where a session writes it, it ends the launch, said
                (self.work / "log").unlink(missing_ok=True)
                result = self.launch(CLAUDE_AIRLOCK_RW_CONFIG="1")
                assert result.status == 1
                assert f"refusing to mount {kept}: {why}" in result.stderr
                assert "Traceback" not in result.stderr
                # As it was, for the next part's launches
                kept.unlink()
                if name == "skills":
                    (dotfiles / name).unlink()
                    kept.mkdir()
                else:
                    shutil.rmtree(dotfiles / name, ignore_errors=True)
                    (dotfiles / name).unlink(missing_ok=True)
                    kept.write_text("{}\n" if name.endswith(".json") else "")

    def test_a_link_in_the_base_where_a_directory_of_claude_goes_ends_the_launch(
        self,
    ):
        # The base is every sandboxed session's to write: what is mounted
        # there over a link lands where it leads, and nothing asks of it
        # what withheld asks of the host's ~/.claude
        base = self.work / "base"
        base.mkdir()
        os.symlink(self.work / "nowhere", base / "skills")
        with pytest.raises(errors.Fatal, match="is not a directory, where Claude Code"):
            home._make_missing(str(base), ("skills",), ())
        home._make_missing(str(base), ("skills",), (), asked=True)
        assert (base / "skills").is_symlink()

    @tells_case_apart
    def test_a_statusline_under_another_case_of_a_part_has_its_place(self):
        # ~/.claude/Hooks is not the hooks the launcher mounts, where case
        # tells the two apart
        script = self.home / ".claude" / "Hooks" / "line.sh"
        script.parent.mkdir()
        script.write_text("#!/bin/sh\n")
        line = {"type": "command", "command": str(script)}
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.write_text(json.dumps({"statusLine": line}))
        home.prepare_home(self.host)
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        session.mount_own_statusline(self.host, [str(self.project)], from_host)
        target = f"{self.CLAUDE}/Hooks/line.sh"
        assert from_host.mounted == [(str(script), target)]
        assert stat.S_ISREG((self.base / "Hooks" / "line.sh").lstat().st_mode)

    def test_a_statusline_under_a_name_that_starts_with_two_dots_has_its_place(self):
        # ~/.claude/..tools is a directory of ~/.claude as any other.
        # Taken for a way out of it, the script was mounted with no place
        # made for it, which docker then makes, as root
        script = self.home / ".claude" / "..tools" / "line.sh"
        script.parent.mkdir()
        script.write_text("#!/bin/sh\n")
        line = {"type": "command", "command": str(script)}
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.write_text(json.dumps({"statusLine": line}))
        home.prepare_home(self.host)
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        session.mount_own_statusline(self.host, [str(self.project)], from_host)
        assert from_host.mounted == [(str(script), f"{self.CLAUDE}/..tools/line.sh")]
        assert stat.S_ISREG((self.base / "..tools" / "line.sh").lstat().st_mode)

    def test_a_statuslines_place_swapped_meanwhile_leads_nothing_out_of_the_base(
        self,
    ):
        # A directory of the base above the statusline's place, swapped
        # for a link to one of the user's once the launcher has made it
        # and found it a directory: nothing is made where the link leads
        script = self.home / ".claude" / "tools" / "sub" / "line.sh"
        script.parent.mkdir(parents=True)
        script.write_text("#!/bin/sh\n")
        line = {"type": "command", "command": str(script)}
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.write_text(json.dumps({"statusLine": line}))
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        from_host = withheld.HostMounts(self.host, roots=(str(self.project),))
        with swapped_once_seen(self.base / "tools", theirs):
            session.mount_own_statusline(self.host, [str(self.project)], from_host)
        assert kept_in(theirs) == before


class LinkedPartsTest(MountedHomeTest):
    """The parts of the host's ~/.claude that lead elsewhere, and what is
    hidden where they lead."""

    def test_a_part_a_session_made_lead_out_of_what_it_writes_is_not_mounted(self):
        # The session pointed what is in the repository at a key, at the
        # home: the next launch of any project would have mounted either
        dotfiles = self.dotfiles_given("CLAUDE.md", "skills")
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("a key\n")
        for name, leads_to in (("CLAUDE.md", key), ("skills", self.home)):
            moved = dotfiles / name
            moved.rename(dotfiles / f"old-{name}")
            moved.symlink_to(leads_to)
        result = self.launch()
        assert result.status == 0, result.stderr
        assert not [flag for flag in result.flags if str(key) in flag]
        assert not [f for f in result.flags if f.startswith(f"--volume={self.home}:")]
        # An empty one of the launcher's in the place of each, read-only,
        # not the base's, which every sandboxed session writes
        file = self.state / "history" / "stand-ins" / "CLAUDE.md"
        empty = self.state / "history" / "empty"
        for name, stand_in in (("CLAUDE.md", file), ("skills", empty)):
            target = f"{self.CLAUDE}/{name}"
            assert self.mounted_at(result.flags, target) == [
                f"--volume={stand_in}:{target}:ro,z"
            ]
            assert (
                f"{self.home / '.claude' / name} is not mounted, the session has an"
                f" empty one: it is, or goes through, a link out of {dotfiles},"
                " which a session could have made"
            ) in result.stderr
        assert file.read_text() == ""
        assert list(empty.iterdir()) == []

    def test_a_part_the_session_writes_that_leads_to_the_home_ends_the_launch(self):
        # Mounted writable, that would be all of the home
        dotfiles = self.dotfiles_given("plugins")
        (dotfiles / "plugins").rmdir()
        (dotfiles / "plugins").symlink_to(self.home)
        plugins = self.home / ".claude" / "plugins"
        self.assert_refused(
            self.launch(),
            f"refusing to mount {plugins}: it is, or goes through, a link out of"
            f" {dotfiles}, which a session could have made",
        )
        # And of the configuration when it is writable, a stand-in would
        # take in what the session writes there and lose it
        plugins.unlink()
        plugins.mkdir()
        hooks = self.home / ".claude" / "hooks"
        hooks.rmdir()
        (dotfiles / "hooks").mkdir()
        hooks.symlink_to(dotfiles / "hooks")
        assert self.launch(CLAUDE_AIRLOCK_RW_CONFIG="1").status == 0
        (self.work / "log").unlink()
        (dotfiles / "hooks").rmdir()
        (self.home / ".ssh").mkdir()
        (dotfiles / "hooks").symlink_to(self.home / ".ssh")
        self.assert_refused(
            self.launch(CLAUDE_AIRLOCK_RW_CONFIG="1"),
            f"refusing to mount {hooks}: it is, or goes through, a link out of"
            f" {dotfiles}",
        )

    def test_a_part_that_leads_into_what_is_read_only_is_read_only_too(self):
        # The plugins kept in a kit of the shared directory that is
        # protected, the hooks in a directory mounted read-only: writable
        # through ~/.claude, a session would change them there
        kit = self.home / "claude-shared" / "kit"
        (kit / "plugins").mkdir(parents=True)
        ref = self.home / "ref"
        (ref / "hooks").mkdir()
        claude = self.home / ".claude"
        (claude / "plugins").symlink_to(kit / "plugins")
        (claude / "hooks").rmdir()
        (claude / "hooks").symlink_to(ref / "hooks")
        result = self.launch(
            "--add-dir-ro",
            str(ref),
            CLAUDE_AIRLOCK_PROTECT=str(kit),
            CLAUDE_AIRLOCK_RW_CONFIG="1",
        )
        assert result.status == 0, result.stderr
        for name, kept in (("plugins", kit), ("hooks", ref)):
            target = f"{self.CLAUDE}/{name}"
            assert self.mounted_at(result.flags, target) == [
                f"--volume={claude / name}:{target}:ro,z"
            ]
            assert (
                f"{claude / name} is mounted read-only: it leads into {kept}, which"
                " is read-only in this session"
            ) in result.stderr
        # What leads elsewhere stays as it was asked for
        assert f"--volume={claude / 'skills'}:{self.CLAUDE}/skills:z" in result.flags

    def test_what_is_hidden_where_a_part_leads_is_hidden_through_it_too(self):
        # The skills kept in the shared directory, with files of secrets
        # among them: hidden there, and the same files under another name
        # through ~/.claude
        shared = self.home / "claude-shared"
        skills = shared / "skills"
        (skills / "deep").mkdir(parents=True)
        (skills / "deep" / ".env").write_text("TOKEN=x\n")
        (skills / "key.pem").write_text("a key\n")
        # And CLAUDE.md as what a link named as a file of secrets leads to
        (shared / "notes.md").write_text("TOKEN=x\n")
        (shared / ".env").symlink_to(shared / "notes.md")
        (shared / "plugins").mkdir()
        claude = self.home / ".claude"
        (claude / "skills").rmdir()
        (claude / "skills").symlink_to(skills)
        (claude / "plugins").symlink_to(shared / "plugins")
        (claude / "CLAUDE.md").unlink()
        (claude / "CLAUDE.md").symlink_to(shared / "notes.md")
        closed = skills / "closed"
        if os.getuid() != 0:
            closed.mkdir()
            closed.chmod(0)
            self.cleanup.callback(closed.chmod, 0o700)
        result = self.launch(CLAUDE_AIRLOCK_SHADOW="*.pem")
        assert result.status == 0, result.stderr
        for name in ("deep/.env", "key.pem"):
            assert f"--volume=/dev/null:{skills / name}:ro" in result.flags
            assert f"--volume=/dev/null:{self.CLAUDE}/skills/{name}:ro" in result.flags
        if os.getuid() != 0:
            empty = self.state / "history" / "empty"
            for path in (closed, f"{self.CLAUDE}/skills/closed"):
                assert f"--volume={empty}:{path}:ro,z" in result.flags
        # A file that is hidden is kept back as one of secrets is
        stand_in = self.state / "history" / "stand-ins" / "CLAUDE.md"
        assert self.mounted_at(result.flags, f"{self.CLAUDE}/CLAUDE.md") == [
            f"--volume={stand_in}:{self.CLAUDE}/CLAUDE.md:ro,z"
        ]
        assert (
            f"{claude / 'CLAUDE.md'} is not mounted, the session has an empty one:"
            f" it leads to {shared / 'notes.md'}, which is hidden from a session"
        ) in result.stderr
        # Nothing more for what holds none
        under = f":{self.CLAUDE}/plugins/"
        assert not [flag for flag in result.flags if under in flag]

    @closed_to_its_owner
    def test_a_part_through_a_directory_closed_to_the_launcher_is_not_mounted(self):
        # The session pointed what is in the repository at a key, at the
        # home, and closed the repository: the launcher could not see the
        # links, docker would follow them as root
        dotfiles = self.dotfiles_given("CLAUDE.md", "skills")
        key = self.home / ".aws" / "credentials"
        key.parent.mkdir()
        key.write_text("aws_secret_access_key=x\n")
        for name, leads_to in (("CLAUDE.md", key), ("skills", self.home)):
            moved = dotfiles / name
            moved.rename(dotfiles / f"old-{name}")
            moved.symlink_to(leads_to)
        dotfiles.chmod(0)
        self.cleanup.callback(dotfiles.chmod, 0o700)
        result = self.launch()
        assert result.status == 0, result.stderr
        file = self.state / "history" / "stand-ins" / "CLAUDE.md"
        empty = self.state / "history" / "empty"
        for name, stand_in in (("CLAUDE.md", file), ("skills", empty)):
            target = f"{self.CLAUDE}/{name}"
            assert self.mounted_at(result.flags, target) == [
                f"--volume={stand_in}:{target}:ro,z"
            ]
            assert (
                f"{self.home / '.claude' / name} is not mounted, the session has an"
                f" empty one: it goes through {dotfiles}, which the launcher cannot"
                " look into, a session may have made it so: make it yours to read"
                " again (chmod u+rx)"
            ) in result.stderr

    def test_files_of_secrets_in_a_part_are_hidden_where_it_is_mounted(self):
        # Searched as the project is: a skill and a plugin's data, each
        # with what holds a key
        claude = self.home / ".claude"
        deploy = claude / "skills" / "deploy"
        deploy.mkdir()
        (deploy / ".env").write_text("TOKEN=x\n")
        (deploy / ".env.example").write_text("TOKEN=\n")
        (deploy / "key.pem").write_text("a key\n")
        # And of a link named as one, what it leads to
        (deploy / "notes.md").write_text("TOKEN=x\n")
        (deploy / ".netrc").symlink_to("notes.md")
        for pruned in ("node_modules", ".git"):
            (deploy / pruned).mkdir()
            (deploy / pruned / ".env").touch()
        data = claude / "plugins" / "data" / "mail"
        data.mkdir(parents=True)
        (data / ".env").write_text("API_KEY=x\n")
        closed = claude / "agents" / "closed"
        if os.getuid() != 0:
            closed.mkdir()
            closed.chmod(0)
            self.cleanup.callback(closed.chmod, 0o700)
        result = self.launch(CLAUDE_AIRLOCK_SHADOW="*.pem")
        assert result.status == 0, result.stderr
        skill = f"{self.CLAUDE}/skills/deploy"
        for name in (".env", "key.pem", "notes.md"):
            assert f"--volume=/dev/null:{skill}/{name}:ro" in result.flags
        for name in (".env.example", ".netrc", "node_modules/.env", ".git/.env"):
            assert not [f for f in result.flags if f":{skill}/{name}:" in f], name
        plugin = f"{self.CLAUDE}/plugins/data/mail/.env"
        assert f"--volume=/dev/null:{plugin}:ro" in result.flags
        # Where a session writes, what is above it is held in place, as in
        # the project: moved under node_modules, it would be read at the
        # next launch. In what is read-only, nothing is.
        for inner in ("data", "data/mail"):
            held = f"--volume={claude}/plugins/{inner}:{self.CLAUDE}/plugins/{inner}:z"
            assert held in result.flags
        assert f"--volume={deploy}:{skill}:z" not in result.flags
        if os.getuid() != 0:
            empty = self.state / "history" / "empty"
            assert f"--volume={empty}:{self.CLAUDE}/agents/closed:ro,z" in result.flags
            assert f"  {closed}\n" in result.stderr

    def test_what_is_hidden_in_a_directory_a_part_holds_is_hidden_through_it(self):
        # The skills kept in a repository of dotfiles, one of them the
        # project, another mounted next to it from where the search of
        # the skills does not go (node_modules): what is hidden in each
        # is hidden at its place through ~/.claude too
        kept = self.home / "dotfiles" / "skills"
        own = kept / "myskill"
        vendored = kept / "node_modules" / "vendored"
        for directory in (own, vendored):
            directory.mkdir(parents=True)
            (directory / ".env").write_text("TOKEN=x\n")
        skills = self.home / ".claude" / "skills"
        skills.rmdir()
        skills.symlink_to(kept)
        result = self.launch("--add-dir", str(vendored), cwd=own)
        assert result.status == 0, result.stderr
        for directory in (own, vendored):
            assert f"--volume=/dev/null:{directory / '.env'}:ro" in result.flags
            inner = f"{self.CLAUDE}/skills/{directory.relative_to(kept)}/.env"
            assert f"--volume=/dev/null:{inner}:ro" in result.flags

    def test_a_part_with_a_link_to_what_a_session_reads_unhidden_is_not_mounted(
        self,
    ):
        # A file of secrets of a skill, kept in the project under a name
        # that says nothing: hidden through ~/.claude, it would be read
        # in the project
        secret = self.project / "deploy.cfg"
        secret.write_text("TOKEN=x\n")
        skills = self.home / ".claude" / "skills"
        (skills / "deploy").mkdir()
        (skills / "deploy" / ".env").symlink_to(secret)
        result = self.launch()
        assert result.status == 0, result.stderr
        empty = self.state / "history" / "empty"
        target = f"{self.CLAUDE}/skills"
        assert self.mounted_at(result.flags, target) == [
            f"--volume={empty}:{target}:ro,z"
        ]
        assert (
            f"{skills} is not mounted, the session has an empty one: a link in it"
            f" named as a file of secrets, {skills / 'deploy' / '.env'}, leads to"
            f" {secret}, which is not hidden from a session: remove the link, a"
            " session may have made it, to have it mounted"
        ) in result.stderr
        # Named as one, it is hidden in the project, and so through the link
        named = self.project / ".env.deploy"
        secret.rename(named)
        (skills / "deploy" / ".env").unlink()
        (skills / "deploy" / ".env").symlink_to(named)
        (self.work / "log").unlink()
        result = self.launch()
        assert result.status == 0, result.stderr
        assert self.mounted_at(result.flags, target) == [
            f"--volume={skills}:{target}:ro,z"
        ]
        assert f"--volume=/dev/null:{named}:ro" in result.flags

    def test_a_file_of_a_part_hidden_through_a_link_stays_hidden_without_it(self):
        # As in a directory a session is given: a session can remove the
        # link, the file is no less one of secrets for it
        skill = self.home / ".claude" / "skills" / "deploy"
        skill.mkdir()
        (skill / "creds.json").write_text('{"token": "x"}\n')
        (skill / ".env").symlink_to("creds.json")
        hidden = f"--volume=/dev/null:{self.CLAUDE}/skills/deploy/creds.json:ro"
        assert hidden in self.launch().flags
        (skill / ".env").unlink()
        (self.work / "log").unlink()
        assert hidden in self.launch().flags
        # Gone, and made again by its name: it is no longer remembered
        (skill / "creds.json").unlink()
        (self.work / "log").unlink()
        self.launch()
        (skill / "creds.json").write_text("{}\n")
        (self.work / "log").unlink()
        assert hidden not in self.launch().flags

    def test_nothing_is_hidden_in_the_transcripts_the_history_covers(self):
        # A session of another project left a file of secrets among its
        # transcripts, which are covered: docker could not make a place
        # to hide it in what is covered, and the session would not start.
        # The project's own are searched as any part is.
        other = self.home / ".claude" / "projects" / "-home-other"
        other.mkdir(parents=True)
        (other / ".env").write_text("TOKEN=x\n")
        (self.transcripts / "memory").mkdir(parents=True)
        (self.transcripts / "memory" / ".env").write_text("TOKEN=x\n")
        result = self.launch()
        assert result.status == 0, result.stderr
        projects = f"{self.CLAUDE}/projects"
        empty = self.state / "history" / "empty"
        assert f"--volume={empty}:{projects}/-home-other:ro,z" in result.flags
        assert not [f for f in result.flags if f":{projects}/-home-other/" in f]
        own = f"{projects}/{self.transcripts.name}/memory/.env"
        assert f"--volume=/dev/null:{own}:ro" in result.flags
        # Shared, nothing is covered, and all of them are searched
        (self.work / "log").unlink()
        result = self.launch(CLAUDE_AIRLOCK_SHARED_HISTORY="1")
        assert result.status == 0, result.stderr
        assert f"--volume=/dev/null:{projects}/-home-other/.env:ro" in result.flags
        assert f"--volume=/dev/null:{own}:ro" in result.flags

    def test_a_file_where_a_part_of_claude_a_session_writes_leads_ends_the_launch(
        self,
    ):
        # The plugins, which a session cannot go without
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        plugins = self.home / ".claude" / "plugins"
        if plugins.exists():
            shutil.rmtree(plugins)
        (dotfiles / "plugins").mkdir()
        os.symlink(dotfiles / "plugins", plugins)
        assert self.launch("--add-dir", str(dotfiles)).status == 0
        (dotfiles / "plugins").rmdir()
        (dotfiles / "plugins").write_text("no directory\n")
        (self.work / "log").unlink()
        result = self.launch()
        assert result.status == 1
        assert (
            f"refusing to mount {plugins}: it is, or leads to, a file, where a"
            " session has a directory"
        ) in result.stderr
        assert "Traceback" not in result.stderr
        assert [call for call in result.calls if call[0] == "run"] == []
