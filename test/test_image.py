#!/usr/bin/env python3
"""The image a session runs in, and an installed launcher."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from harness import LAUNCHER, LauncherTest, Result

from claude_airlock import settings
from claude_airlock.sandbox import image
from claude_airlock.sandbox.mounts.withheld import OwnFiles


def an_image(number: int, *tags: str, built_as: str | None = None) -> dict:
    """An image of the fake docker, by its id, its tags and the label the
    launcher gives what it builds, none without built_as."""
    labels = {} if built_as is None else {image.IMAGE_LABEL: built_as}
    return {"id": "sha256:" + str(number) * 64, "tags": list(tags), "labels": labels}


# What docker says of an image a container uses, as the fake has it
IN_USE = "Error response from daemon: conflict: unable to remove repository reference"


class ImageTest(LauncherTest):
    def image_id(self, tag: str) -> str:
        """The id of the image of a tag, as the fake docker has it now."""
        listed = subprocess.run(
            [
                self.work / "bin" / "docker",
                "images",
                "--no-trunc",
                "--format={{.ID}}",
                tag,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return listed.stdout.strip()

    def test_prune_removes_the_images_of_before(self):
        current = self.launch().image
        # Of the launcher's: one built before images were labelled, one a
        # rebuild left untagged, one a container uses. And another
        # program's, left untagged, and one of the launcher's the user
        # tagged in a repository of their own
        old = an_image(1, "claude-airlock:0ld")
        left = an_image(2, built_as=current)
        used = an_image(3, "claude-airlock:u5ed", built_as="claude-airlock:u5ed")
        theirs = an_image(4)
        mine = an_image(5, "mine:kept", built_as="claude-airlock:k3pt")
        result = self.launch(
            "--prune",
            FAKE_IMAGES=json.dumps([old, left, used, theirs, mine]),
            FAKE_RUNNING_IMAGES=used["id"],
        )
        assert result.status == 0, result.stderr
        removed = [call[1] for call in result.calls if call[0] == "rmi"]
        # Never the one the settings ask for now, never by force, those
        # with a tag by it, the others by their id
        assert removed == ["claude-airlock:0ld", "claude-airlock:u5ed", left["id"]]
        assert "removed  claude-airlock:0ld" in result.stdout
        assert "removed  222222222222, untagged" in result.stdout
        # Why one is kept, in docker's words
        assert f"kept     claude-airlock:u5ed: {IN_USE}" in result.stdout
        assert f"2 images removed, kept as current: {current}" in result.stdout
        assert "docker builder prune, docker image prune" in result.stdout

    def built_tag(self) -> str:
        """The tag of the image the launcher built last."""
        build = [call for call in self.calls() if call[0] == "build"][-1]
        return next(arg[6:] for arg in build if arg.startswith("--tag="))

    def test_every_image_is_built_with_the_launchers_label(self):
        current = self.launch().image
        (build,) = [call for call in self.calls() if call[0] == "build"]
        assert f"--label={image.IMAGE_LABEL}={current}" in build

    def test_a_rebuild_removes_the_image_it_replaces(self):
        first = self.launch("--rebuild")
        assert first.status == 0, first.stderr
        # Nothing was there before the first
        assert not [call for call in first.calls if call[0] == "rmi"]
        current = self.built_tag()
        replaced = self.image_id(current)
        result = self.launch("--rebuild")
        assert result.status == 0, result.stderr
        build = [call for call in result.calls if call[0] == "build"][-1]
        assert "--no-cache" in build
        assert [call for call in result.calls if call[0] == "rmi"] == [
            ["rmi", replaced]
        ]
        assert f"Removed {replaced[7:19]}, the image {current} was before" in (
            result.stderr
        )
        assert self.image_id(current) not in ("", replaced)
        # Nothing of it is left to prune
        pruned = self.launch("--prune")
        assert f"0 images removed, kept as current: {current}" in pruned.stdout

    def test_a_rebuild_says_nothing_of_an_image_the_daemon_kept_nothing_of(self):
        # Some keep no image a build moved the tag off
        self.launch("--rebuild")
        current = self.built_tag()
        replaced = self.image_id(current)
        result = self.launch("--rebuild", FAKE_BUILD_DROPS="1")
        assert result.status == 0, result.stderr
        assert ["rmi", replaced] in result.calls
        assert replaced[7:19] not in result.stderr

    def test_a_rebuild_keeps_the_image_it_replaces_where_a_container_uses_it(self):
        current = self.launch().image
        used = self.image_id(current)
        result = self.launch("--rebuild", FAKE_RUNNING_IMAGES=used)
        assert result.status == 0, result.stderr
        said = f"Kept {used[7:19]}, the image {current} was before: {IN_USE}"
        assert said in result.stderr
        assert "claude-airlock --prune removes it once no container uses it" in (
            result.stderr
        )
        # Untagged, prune finds it by its label, and says why it stays
        pruned = self.launch("--prune", FAKE_RUNNING_IMAGES=used)
        assert ["rmi", used] in pruned.calls[-2:]
        assert f"kept     {used[7:19]}, untagged: {IN_USE}" in pruned.stdout

    def test_images_docker_cannot_list_are_neither_removed_nor_guessed_at(self):
        pruned = self.launch("--prune", FAKE_IMAGES_FAIL="1")
        self.assert_refused(
            pruned,
            "docker could not list the images, none was removed: failed to"
            " connect to the docker API",
        )
        assert not [call for call in pruned.calls if call[0] == "rmi"]
        self.launch("--rebuild")
        result = self.launch("--rebuild", FAKE_IMAGES_FAIL="1")
        assert result.status == 0, result.stderr
        assert not [call for call in result.calls if call[0] == "rmi"]
        said = f"Whether the rebuild left the image {self.built_tag()} was before"
        assert said in result.stderr

    def test_feature_names_cannot_escape_the_directory(self):
        result = self.launch(CLAUDE_AIRLOCK_FEATURES="../../etc/passwd")
        self.assert_refused(result, "invalid feature name")

    def test_feature_selection_is_sorted_and_unique(self):
        host = settings.detect_host({"HOME": str(self.home)})
        selection = settings.Settings(features="typst,go go")
        assert image.selected_features(selection, host, OwnFiles(host)) == [
            "go",
            "typst",
        ]

    def test_claude_md_lists_what_was_built(self):
        self.launch(CLAUDE_AIRLOCK_FEATURES="go")
        claude_md = (self.work / "out" / "CLAUDE.md").read_text()
        assert re.search(r"(?m)^- Go ", claude_md)
        assert "KiCad" not in claude_md
        assert "Placeholder" not in claude_md

    def write_feature(self, name: str, *lines: str) -> Path:
        directory = self.home / ".config" / "claude-airlock" / "features"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name}.Dockerfile").write_text("\n".join(lines) + "\n")
        return directory

    def test_a_feature_brings_those_it_requires(self):
        self.write_feature(
            "mine", "# claude-feat-requires: go", "# claude-feat-md: My tool"
        )
        self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        claude_md = (self.work / "out" / "CLAUDE.md").read_text()
        assert re.search(r"(?m)^- Go ", claude_md)
        assert re.search(r"(?m)^- My tool$", claude_md)

    def test_an_unknown_required_feature_aborts(self):
        self.write_feature("mine", "# claude-feat-requires: nothere")
        result = self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        self.assert_refused(result, "unknown feature: nothere")

    def test_claude_gets_the_language_servers_of_the_image(self):
        result = self.launch("-p", "hello", CLAUDE_AIRLOCK_FEATURES="go typst")
        assert result.command[:2] == ["--plugin-dir", image.PLUGIN_DIR]
        manifest = (
            self.work / "out" / "claude.plugin" / ".claude-plugin" / "plugin.json"
        )
        servers = json.loads(manifest.read_text())["lspServers"]
        assert list(servers) == ["gopls"]
        assert servers["gopls"]["command"] == "gopls"

    def test_an_image_without_language_servers_gives_claude_no_plugin(self):
        result = self.launch(CLAUDE_AIRLOCK_FEATURES="typst")
        assert "--plugin-dir" not in result.command

    def test_a_language_server_line_that_is_not_json_is_refused(self):
        self.write_feature("mine", "# claude-feat-lsp: {gopls}")
        result = self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        self.assert_refused(result, "is not JSON")

    def test_the_former_claude_md_marker_is_refused(self):
        self.write_feature("mine", "# claude: My tool")
        result = self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        self.assert_refused(result, 'are now written "# claude-feat-md: "')

    def test_a_feature_brings_its_files_to_the_build(self):
        tool = self.write_feature("mine", "COPY mine/tool /usr/local/bin/") / "mine"
        tool.mkdir()
        (tool / "tool").write_text("one\n")
        self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        assert (self.work / "out" / "mine" / "tool").read_text() == "one\n"
        # An edited file is another image, like an edited fragment
        (tool / "tool").write_text("two\n")
        self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        built = {call[1] for call in self.calls() if call[0] == "build"}
        assert len(built) == 2

    def test_claude_code_is_built_from_its_lock(self):
        # Whatever the features: what the tail installs it from, by version
        # and checksum, in the context under a name no feature can have
        self.launch(CLAUDE_AIRLOCK_FEATURES="")
        out = self.work / "out" / image.CLAUDE_CODE_CONTEXT
        assert sorted(path.name for path in out.iterdir()) == [
            "package-lock.json",
            "package.json",
        ]
        own = Path(settings.DOCKERFILE_DIR, image.CLAUDE_CODE_DIR)
        assert (out / "package-lock.json").read_bytes() == (
            own / "package-lock.json"
        ).read_bytes()
        assert "." in image.CLAUDE_CODE_CONTEXT

    def test_what_is_left_in_a_features_directory_is_not_the_features(self):
        tool = self.write_feature("mine", "COPY mine/ /opt/mine/") / "mine"
        (tool / "lib").mkdir(parents=True)
        (tool / "lib" / "tool").write_text("one\n")
        self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        # By Finder, Python and an editor, in it and under it
        (tool / ".DS_Store").write_text("finder")
        (tool / "lib" / "tool~").write_text("before")
        (tool / "lib" / "__pycache__").mkdir()
        (tool / "lib" / "__pycache__" / "tool.cpython-314.pyc").write_text("made")
        self.launch(CLAUDE_AIRLOCK_FEATURES="mine")
        out = self.work / "out" / "mine"
        assert sorted(str(path.relative_to(out)) for path in out.rglob("*")) == [
            "lib",
            "lib/tool",
        ]
        # The same image as without them
        built = {call[1] for call in self.calls() if call[0] == "build"}
        assert len(built) == 1

    def test_every_feature_assembles(self):
        result = self.launch("--dockerfile")
        assert result.status == 0
        assert re.search(r"(?m)^ENTRYPOINT", result.stdout)

    def test_what_outlives_a_session_comes_last_in_the_path(self):
        # A command left in ~/.cache must not stand in for one of the image
        paths = re.findall(r'(?m)^ENV PATH="(.*)"$', self.launch("--dockerfile").stdout)
        kept = [path for path in paths if "/.cache/" in path]
        assert kept
        for path in kept:
            before, _, after = path.partition("${PATH}")
            assert "/.cache/" not in before
            assert "/.cache/" in after


class FeaturesWrittenTest(LauncherTest):
    """The features of the user's own are read only where no session
    writes: kept as links into a repository of dotfiles a session was
    given, a session would build a fragment of its own into the image of
    every project, run as root, with its words in the image's CLAUDE.md."""

    @pytest.fixture(autouse=True)
    def dotfiles_given(self, sandbox: None) -> None:
        self.dotfiles = self.home / "dotfiles"
        self.dotfiles.mkdir()
        assert self.launch("--add-dir", str(self.dotfiles)).status == 0
        self.features = self.home / ".config" / "claude-airlock" / "features"
        self.features.mkdir(parents=True)

    def launch(self, *args: str, **options: Any) -> Result:
        """Launch with nothing noted of the launches before it: these
        look at more than one."""
        (self.work / "log").unlink(missing_ok=True)
        return super().launch(*args, **options)

    def kept(self, name: str, text: str, link: Path) -> Path:
        """A file of the features kept in the repository, a link to it
        where the launcher reads it. The file."""
        kept = self.dotfiles / name
        kept.write_text(text)
        link.symlink_to(kept)
        return kept

    def refused(self, path: Path, kept: Path) -> str:
        return (
            f"refusing to read {path}: it leads to {kept}, in {self.dotfiles},"
            " which a session can write"
        )

    def test_a_list_of_features_kept_where_a_session_writes_is_refused(self):
        listing = self.features.parent / "features.txt"
        kept = self.kept("features.txt", "go\n", listing)
        self.assert_refused(self.launch(), self.refused(listing, kept))
        self.assert_refused(self.launch("--rebuild"), self.refused(listing, kept))
        # Not read where the environment selects
        assert self.launch(CLAUDE_AIRLOCK_FEATURES="go").status == 0

    def test_a_fragment_kept_where_a_session_writes_is_refused_when_read(self):
        fragment = self.features / "mine.Dockerfile"
        kept = self.kept("mine.Dockerfile", "RUN true\n", fragment)
        said = self.refused(fragment, kept)
        self.assert_refused(self.launch(CLAUDE_AIRLOCK_FEATURES="mine"), said)
        # Every feature is read where none is selected
        self.assert_refused(self.launch("--dockerfile"), said)
        # One that is not selected is not read
        assert self.launch(CLAUDE_AIRLOCK_FEATURES="go").status == 0
        # Nor a file the build copies with the fragment
        fragment.unlink()
        fragment.write_text("COPY mine/ /opt/mine/\n")
        (self.features / "mine" / "lib").mkdir(parents=True)
        tool = self.features / "mine" / "lib" / "tool"
        kept = self.kept("tool", "one\n", tool)
        said = self.refused(tool, kept)
        self.assert_refused(self.launch(CLAUDE_AIRLOCK_FEATURES="mine"), said)
        # Nor what is copied through a link to a directory there
        tool.unlink()
        (self.dotfiles / "lib").mkdir()
        (self.dotfiles / "lib" / "tool").write_text("one\n")
        (self.features / "mine" / "lib").rmdir()
        (self.features / "mine" / "lib").symlink_to(self.dotfiles / "lib")
        lib = self.features / "mine" / "lib"
        said = self.refused(lib, self.dotfiles / "lib")
        self.assert_refused(self.launch(CLAUDE_AIRLOCK_FEATURES="mine"), said)

    def test_a_directory_of_features_where_a_session_writes_is_refused(self):
        # A fragment a session put there would stand in for one of the
        # checkout of its name
        self.features.rmdir()
        (self.dotfiles / "features").mkdir()
        self.features.symlink_to(self.dotfiles / "features")
        said = self.refused(self.features, self.dotfiles / "features")
        self.assert_refused(self.launch(CLAUDE_AIRLOCK_FEATURES="go"), said)
        # None of it is read where no feature is selected
        assert self.launch(CLAUDE_AIRLOCK_FEATURES="").status == 0


class InstallTest(LauncherTest):
    def test_the_launcher_can_be_symlinked(self):
        link = self.work / "bin" / "claude-airlock"
        link.symlink_to(LAUNCHER)
        process = subprocess.run(
            [sys.executable, str(link), "--dockerfile"],
            cwd=self.project,
            env={**self.fake_docker_env(), "HOME": str(self.home)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert process.returncode == 0, process.stderr
        assert re.search(r"(?m)^ENTRYPOINT", process.stdout)

    def test_help_is_the_launchers_own(self):
        # Also with a config file it would refuse, and without docker
        self.write_config("CLAUDE_AIRLOCK_NET_FILTR=1")
        for option in ("--help", "-h"):
            result = self.launch(option)
            assert result.status == 0, result.stderr
            assert "claude-airlock --trace" in result.stdout
            assert "CLAUDE_AIRLOCK_NET_FILTER" in result.stdout
            assert result.calls == []

    def launched_with(self, command: str | None = None, **env: str):
        """A launch with that command as the statusline of the settings,
        or as they are, and the calls of that launch alone. Keyword
        arguments are its environment."""
        if command is not None:
            settings_json = {"statusLine": {"type": "command", "command": command}}
            settings_file = self.home / ".claude" / "settings.json"
            settings_file.write_text(json.dumps(settings_json))
        (self.work / "log").unlink(missing_ok=True)
        return self.launch(**env)

    def test_no_statusline_is_mounted_unless_settings_name_one(self):
        # But for the label of the session's container, each launch's own
        def flags(command: str | None = None) -> list[str]:
            launched = self.launched_with(command).flags
            return [f for f in launched if not f.startswith("--label=")]

        before = flags()
        assert not [f for f in before if "statusline" in f]
        assert flags("") == before

    def test_a_statusline_of_the_users_own_is_mounted_where_settings_name_it(self):
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        for command in (
            str(own),
            "~/bin/own-statusline --wide",
            f"bash -e {own}",
            "/bin/bash ~/bin/own-statusline",
        ):
            flags = self.launched_with(command).flags
            assert f"--volume={own}:/home/sandbox/bin/own-statusline:ro,z" in flags
            assert len([f for f in flags if "statusline" in f]) == 1

    def test_a_statusline_in_the_claude_directory_has_its_place_in_the_base(self):
        own = self.home / ".claude" / "status" / "line.sh"
        own.parent.mkdir(parents=True)
        own.write_text("#!/bin/sh\n")
        flags = self.launched_with("~/.claude/status/line.sh").flags
        assert f"--volume={own}:/home/sandbox/.claude/status/line.sh:ro,z" in flags
        # Made by the launcher, empty, for docker not to make it as root
        place = self.base / "status" / "line.sh"
        assert place.read_text() == ""
        # What a session left in the base where the file goes is not
        # mounted through
        place.unlink()
        place.symlink_to("/etc/passwd")
        assert not [f for f in self.launched_with().flags if "line.sh" in f]
        place.parent.rename(self.base / "kept")
        place.parent.symlink_to(self.base / "kept")
        assert not [f for f in self.launched_with().flags if "line.sh" in f]

    def test_what_is_mounted_already_is_not_mounted_as_a_statusline(self):
        # With ~/.claude, with the project, or as the settings themselves
        hook = self.home / ".claude" / "hooks" / "status.sh"
        hook.touch()
        inside = self.project / "status.sh"
        inside.touch()
        for command in (str(hook), str(inside), "~/.claude/settings.json"):
            flags = self.launched_with(command).flags
            assert not [f for f in flags if f.endswith("status.sh:ro,z")]
            assert len([f for f in flags if "/settings.json:" in f]) == 1

    def test_no_other_file_of_the_host_is_mounted_as_a_statusline(self):
        secrets = self.home / ".netrc"
        secrets.write_text("machine example.org password hunter2\n")
        (self.home / "linked").symlink_to(secrets)
        (self.home / "a:b").touch()
        (self.home / "dir").mkdir()
        outside = self.work / "outside-statusline"
        outside.touch()
        before = len(self.launched_with().flags)
        for command in (
            "~/.netrc",
            "~/linked",
            "~/a:b",
            "~/dir",
            "~/missing",
            str(outside),
            "/bin/sh ~/.netrc",
            "cat ~/dir",
            "npx -y some-statusline@latest",
            "bash -c 'echo \"unclosed",
            "",
        ):
            result = self.launched_with(command)
            assert result.status == 0, (command, result.stderr)
            assert len(result.flags) == before, command
        said = self.launched_with("~/.netrc").stderr
        assert "is not mounted: its name is one of secrets" in said

    def test_what_is_kept_out_of_every_session_is_no_statusline(self):
        # Where a session can write the settings, it names the file
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("a key\n")
        (self.home / "status").symlink_to(key)
        config = self.home / ".config" / "claude-airlock" / "config"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.touch()
        before = len(self.launched_with().flags)
        for command in (
            "~/.ssh/id_ed25519",
            "cat ~/.ssh/id_ed25519",
            # By where it leads too
            "~/status",
            "bash ~/.config/claude-airlock/config",
        ):
            result = self.launched_with(command)
            assert result.status == 0, (command, result.stderr)
            assert len(result.flags) == before, command
            assert "is not a session's to have" in result.stderr, command
        said = self.launched_with("~/status").stderr
        assert (
            f"the statusline {self.home}/status is not mounted: {self.home}/.ssh"
            " is not a session's to have"
        ) in said
        # One of the user's own in ~/.claude is mounted as before
        own = self.home / ".claude" / "line.sh"
        own.touch()
        assert [f for f in self.launched_with(str(own)).flags if "line.sh" in f]

    def test_a_statusline_that_leads_out_of_what_a_session_can_write_is_not_mounted(
        self,
    ):
        # Kept in the project, a link to it from the home: a session there
        # pointed it at what holds secrets under a name that says nothing
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("aws_secret_access_key = k\n")
        (self.home / ".claude.json").write_text('{"mcpServers": {}}\n')
        line = self.home / "bin" / "status.sh"
        line.parent.mkdir()
        line.symlink_to(self.project / "status.sh")
        for secret in (credentials, self.home / ".claude.json"):
            (self.project / "status.sh").unlink(missing_ok=True)
            (self.project / "status.sh").symlink_to(secret)
            result = self.launched_with(str(line))
            assert result.status == 0, result.stderr
            assert not [f for f in result.flags if "status.sh" in f], secret
            assert (
                f"the statusline {line} is not mounted: it is, or goes through, a"
                f" link out of {self.project}, which a session could have made"
            ) in result.stderr
        # The project's own file is mounted as before
        (self.project / "status.sh").unlink()
        (self.project / "status.sh").write_text("#!/bin/sh\n")
        flags = self.launched_with(str(line)).flags
        assert f"--volume={line}:/home/sandbox/bin/status.sh:ro,z" in flags

    def test_no_statusline_is_mounted_that_settings_a_session_writes_name(self):
        # Kept as a link into a directory a session is given, a repository
        # of dotfiles: a session there names the file, for the next launch
        # of any project to mount, the user's own script or any other
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("aws_secret_access_key = k\n")
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.unlink(missing_ok=True)
        settings_file.symlink_to(self.project / "settings.json")
        for named in (credentials, own):
            (self.project / "settings.json").write_text(
                json.dumps({"statusLine": {"type": "command", "command": str(named)}})
            )
            result = self.launched_with()
            assert result.status == 0, result.stderr
            assert not [f for f in result.flags if str(named) in f], named
            assert (
                f"the statusline {named} is not mounted: {settings_file}, which names"
                " it, may have been written by a session: it leads to"
                f" {self.project}/settings.json, in {self.project}, which a session"
                " can write, or could at an earlier launch"
            ) in result.stderr
        # Nor through a link there that leads out, which a session points at
        # settings of its own
        elsewhere = self.work / "settings.json"
        (self.project / "settings.json").rename(elsewhere)
        (self.project / "settings.json").symlink_to(elsewhere)
        result = self.launched_with()
        assert result.status == 0, result.stderr
        assert not [f for f in result.flags if str(own) in f]
        assert (
            f"the statusline {own} is not mounted: {settings_file}, which names it,"
            f" may have been written by a session: it leads to {elsewhere} through"
            f" {self.project}/settings.json, a link in {self.project}, which a"
            " session can write, or could at an earlier launch"
        ) in result.stderr

    def test_no_statusline_is_mounted_that_settings_of_more_than_one_name_name(self):
        # The other name in a directory a session is given, for all the
        # launcher knows, where it writes them in place
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        kept = self.project / "settings.json"
        kept.write_text(
            json.dumps({"statusLine": {"type": "command", "command": str(own)}})
        )
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.unlink(missing_ok=True)
        settings_file.hardlink_to(kept)
        result = self.launched_with()
        assert result.status == 0, result.stderr
        assert not [f for f in result.flags if "own-statusline" in f]
        assert (
            f"the statusline {own} is not mounted: {settings_file}, which names it,"
            " may have been written by a session: it is a file of 2 names (a hard"
            " link), and where the others are cannot be told"
        ) in result.stderr

    def test_settings_that_had_more_than_one_name_name_no_statusline_to_mount(self):
        # The settings a second name of the file kept in dotfiles, which a
        # session is given: it writes them in place, then removes its name
        # of them, and they have one name again at the next launch
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        kept = dotfiles / "settings.json"
        kept.write_text("{}\n")
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.unlink()
        settings_file.hardlink_to(kept)
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("[default]\naws_secret_access_key = k\n")
        mounted = f"--volume={credentials}:/home/sandbox/.aws/credentials:ro,z"
        assert self.launch("--add-dir", str(dotfiles)).status == 0
        named = {"statusLine": {"type": "command", "command": str(credentials)}}
        kept.write_text(json.dumps(named))
        kept.unlink()
        assert settings_file.stat().st_nlink == 1
        assert json.loads(settings_file.read_text()) == named
        said = (
            f"the statusline {credentials} is not mounted: {settings_file}, which"
            f" names it, may have been written by a session: it leads to"
            f" {settings_file}, which a session can write, or could at an earlier"
            " launch"
        )
        result = self.launched_with()
        assert result.status == 0, result.stderr
        assert mounted not in result.flags
        assert said in result.stderr
        # Nor once the user gave them a name of their own, as a launch
        # says to: what they say is what the session wrote
        copy = settings_file.with_name("copy")
        copy.write_text(settings_file.read_text())
        copy.replace(settings_file)
        result = self.launched_with()
        assert mounted not in result.flags
        assert said in result.stderr

    def test_settings_of_more_than_one_name_are_said_so_at_every_launch(self):
        # Kept as written since the first, and said by what the user can
        # put right while they have the names
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        kept = self.home / "kept-settings.json"
        kept.write_text(
            json.dumps({"statusLine": {"type": "command", "command": str(own)}})
        )
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.unlink()
        settings_file.hardlink_to(kept)
        for _ in range(2):
            result = self.launched_with()
            assert result.status == 0, result.stderr
            assert (
                f"the statusline {own} is not mounted: {settings_file}, which names"
                " it, may have been written by a session: it is a file of 2 names"
                " (a hard link), and where the others are cannot be told"
            ) in result.stderr

    def test_settings_a_session_wrote_once_name_no_statusline_to_mount(self):
        # With CLAUDE_AIRLOCK_RW_CONFIG the settings are the session's to
        # write, and what it named stays named at later launches without
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        mounted = f"--volume={own}:/home/sandbox/bin/own-statusline:ro,z"
        assert mounted in self.launched_with(str(own)).flags
        for rw_config in ("1", "0"):
            result = self.launched_with(CLAUDE_AIRLOCK_RW_CONFIG=rw_config)
            assert result.status == 0, result.stderr
            assert mounted not in result.flags, rw_config
            assert (
                f"the statusline {own} is not mounted: {self.home}/.claude/settings.json,"
                " which names it, may have been written by a session: it leads to"
                f" {self.home}/.claude/settings.json, which a session can write, or"
                " could at an earlier launch"
            ) in result.stderr

    def test_settings_that_are_not_mounted_name_no_statusline_to_mount(self):
        # Kept where no session is to have them: the session has an empty
        # stand-in for them
        own = self.home / "bin" / "own-statusline"
        own.parent.mkdir()
        own.touch()
        kept = self.home / ".gnupg" / "settings.json"
        kept.parent.mkdir()
        kept.write_text(
            json.dumps({"statusLine": {"type": "command", "command": str(own)}})
        )
        settings_file = self.home / ".claude" / "settings.json"
        settings_file.unlink(missing_ok=True)
        settings_file.symlink_to(kept)
        result = self.launched_with()
        assert result.status == 0, result.stderr
        assert not [f for f in result.flags if "own-statusline" in f]
        assert (
            f"the statusline {own} is not mounted: {settings_file}, which names it, is"
            f" not mounted either: {kept.parent} is not a session's to have"
        ) in result.stderr
