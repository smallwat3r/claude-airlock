"""The programs of the host the launcher runs, docker, git, ps, security
and tmux: each found once where PATH leads first and run from there, and
refused where a session can write it. A docker a session left in a
directory of the project on PATH (direnv's PATH_add, node_modules/.bin)
would run on the host as the user. And what docker reads by itself, its
own config, refused where a session can write it: the plugins it names
would run the same."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from harness import FAKE_DOCKER, LauncherTest, Result

from claude_airlock import programs, settings
from claude_airlock.sandbox.mounts.withheld import OwnFiles, Written

# A program a session leaves, which says that it ran
PLANTED = '#!/bin/sh\ntouch "$0.ran"\n'


class ProgramsWrittenTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def tools_made(self, sandbox: None) -> None:
        # A directory of the project on PATH, as direnv's PATH_add has it
        self.tools = self.project / "bin"
        self.tools.mkdir()
        self.fakes = self.work / "bin"

    def launch(self, *args: str, **options: Any) -> Result:
        """Launch with nothing noted of the launches before it: these
        look at more than one."""
        (self.work / "log").unlink(missing_ok=True)
        return super().launch(*args, **options)

    def planted(
        self, directory: Path, name: str = "docker", text: str = PLANTED
    ) -> Path:
        """A program of that name left in a directory. The program."""
        directory.mkdir(parents=True, exist_ok=True)
        program = directory / name
        program.write_text(text)
        program.chmod(0o755)
        return program

    def ran(self, program: Path) -> bool:
        return Path(f"{program}.ran").exists()

    def path(self, *first: Path, last: Path | None = None) -> str:
        """The PATH of the launches here, with directories ahead of it,
        and one after it."""
        after = [str(last)] if last else []
        return os.pathsep.join(
            [*map(str, first), self.fake_docker_env()["PATH"], *after]
        )

    def refused(
        self, found: Path, directory: Path, name: str = "docker", through: str = ""
    ) -> str:
        """What is said of a program found where a session writes."""
        leads = os.path.realpath(found)
        how = f" through {through}, a link" if through else ","
        return (
            f"refusing to run {found}, the {name} your PATH finds first: it leads"
            f" to {leads}{how} in {directory}, which a session can write, or could"
            " at an earlier launch. It would run on the host as you"
        )

    def test_a_program_a_session_could_leave_on_path_is_never_run(self):
        # A session of the project ran: it can have left one there since
        assert self.launch().status == 0
        planted = self.planted(self.tools)
        said = self.refused(planted, self.project)
        # Before anything is done, whatever the launcher is asked
        for action in ((), ("--trace",), ("--dockerfile",), ("--rebuild",)):
            result = self.launch(*action, PATH=self.path(self.tools))
            assert result.status == 1
            assert said in result.stderr
            assert result.calls == []
        assert not self.ran(planted)
        # Found after the launcher's own, it is not the one run, nor looked
        # for by what that runs
        result = self.launch(PATH=self.path(last=self.tools))
        assert result.status == 0, result.stderr
        assert not self.ran(planted)

    def test_each_program_the_launcher_runs_is_held_to_it(self):
        assert self.launch().status == 0
        for name in programs.RUN:
            planted = self.planted(self.tools, name)
            # The fake docker ahead of it, but for docker itself
            first = [self.tools] if name == "docker" else [self.tools, self.fakes]
            result = self.launch(PATH=self.path(*first))
            assert self.refused(planted, self.project, name) in result.stderr
            assert result.calls == []
            planted.unlink()

    def test_a_program_that_leads_where_a_session_writes_is_refused(self):
        assert self.launch().status == 0
        # The user's own directory, a link of it into the project
        mine = self.home / "tools"
        mine.mkdir()
        planted = self.planted(self.project / "scripts")
        (mine / "docker").symlink_to(planted)
        said = self.refused(mine / "docker", self.project)
        self.assert_refused(self.launch(PATH=self.path(mine)), said)
        # Or through a link in it that leads out, which a session points
        elsewhere = self.planted(self.home / "elsewhere")
        (self.project / "scripts" / "docker").unlink()
        (self.project / "scripts" / "docker").symlink_to(elsewhere)
        through = str(self.project / "scripts" / "docker")
        said = self.refused(mine / "docker", self.project, through=through)
        self.assert_refused(self.launch(PATH=self.path(mine)), said)
        # Or the directory on PATH a link into it
        (self.project / "scripts" / "docker").unlink()
        planted = self.planted(self.project / "scripts")
        (mine / "docker").unlink()
        mine.rmdir()
        mine.symlink_to(self.project / "scripts")
        said = self.refused(mine / "docker", self.project)
        self.assert_refused(self.launch(PATH=self.path(mine)), said)
        assert not self.ran(planted)
        assert not self.ran(elsewhere)

    def test_a_program_in_a_directory_this_session_is_given_is_refused(self):
        # Never given to a session: the user's own, run until the
        # directories of the launch are known, and refused before the
        # session starts, which could write it for the launcher to run
        # as it ends
        found = self.planted(self.tools, text=FAKE_DOCKER)
        said = self.refused(found, self.project)
        self.assert_refused(self.launch(PATH=self.path(self.tools)), said)
        mine = self.home / "tools"
        found = self.planted(mine, text=FAKE_DOCKER)
        said = self.refused(found, mine)
        result = self.launch("--add-dir", str(mine), PATH=self.path(mine))
        self.assert_refused(result, said)

    def test_what_the_programs_run_is_looked_for_where_no_session_writes(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Where each was found, and PATH, as they were before
        monkeypatch.setattr(programs, "_found", {})
        monkeypatch.setenv("PATH", os.environ["PATH"])
        host = settings.detect_host({"HOME": str(self.home)})
        own = OwnFiles(host)
        linked = self.home / "linked"
        linked.symlink_to(self.tools)
        given = ["", "relative", str(self.tools), str(linked), str(self.fakes)]
        own.running(os.pathsep.join(given))
        # No directory a session writes is known yet, those that would be
        # looked for from the project are left out
        assert os.environ["PATH"] == os.pathsep.join(given[2:])
        assert programs.program("docker") == str(self.fakes / "docker")
        # A directory of the project is left out once it is known as one,
        # by its path or where it leads
        own.again(Written.of([str(self.project)]))
        assert os.environ["PATH"] == str(self.fakes)
        assert programs.program("docker") == str(self.fakes / "docker")
        # Not found: by its name, which PATH then does not find either
        assert programs.program("security") == "security"
        # With no directory of PATH left, never the empty PATH, by which a
        # program is looked for in the project: the system's own
        own.running(os.pathsep.join(given[:4]))
        assert os.environ["PATH"] == os.defpath
        assert programs.program("docker") == "docker"


class DockerConfigWrittenTest(LauncherTest):
    """What docker reads by itself each time it is run, its own config,
    where a session can write it: kept in a repository of dotfiles a
    session is given, as the launcher's own config can be. docker looks
    for its plugins where that config says, and docker build runs one."""

    @pytest.fixture(autouse=True)
    def dotfiles_made(self, sandbox: None) -> None:
        self.dotfiles = self.home / "dotfiles"
        self.kept = self.dotfiles / "docker"
        self.kept.mkdir(parents=True)
        (self.kept / "config.json").write_text("{}\n")
        self.own = self.home / ".docker"

    def launch(self, *args: str, **options: Any) -> Result:
        """Launch with nothing noted of the launches before it: these
        look at more than one."""
        (self.work / "log").unlink(missing_ok=True)
        return super().launch(*args, **options)

    def session_names_a_plugin(self) -> Path:
        """What a session given the dotfiles leaves there: a directory of
        plugins named in docker's config, and a docker-buildx in it for
        the next docker build to run. The plugin."""
        plugins = self.kept / "plugins"
        plugins.mkdir()
        plugin = plugins / "docker-buildx"
        plugin.write_text(PLANTED)
        plugin.chmod(0o755)
        config = {"cliPluginsExtraDirs": [str(plugins)]}
        (self.kept / "config.json").write_text(json.dumps(config))
        return plugin

    def refused(self, read: Path, leads: Path | None = None) -> str:
        """What is said of something docker reads that leads into the
        dotfiles."""
        return (
            f"refusing to run docker, which reads {read}: it leads to"
            f" {leads or os.path.realpath(read)}, in {self.dotfiles}, which a"
            " session can write, or could at an earlier launch. It decides which"
            " plugins docker runs on the host as you"
        )

    def test_a_config_of_docker_a_session_wrote_is_never_read_by_docker(self):
        # A session was given the dotfiles, and docker's config is kept
        # there since
        assert self.launch("--add-dir", str(self.dotfiles)).status == 0
        plugin = self.session_names_a_plugin()
        self.own.mkdir()
        (self.own / "config.json").symlink_to(self.kept / "config.json")
        said = self.refused(self.own / "config.json")
        # Before docker is run at all, whatever the launcher is asked
        for action in ((), ("--trace",), ("--dockerfile",), ("--rebuild",)):
            result = self.launch(*action)
            assert result.status == 1
            assert said in result.stderr
            assert result.calls == []
        assert not Path(f"{plugin}.ran").exists()

    def test_a_config_of_docker_this_session_is_given_is_refused(self):
        self.own.mkdir()
        (self.own / "config.json").symlink_to(self.kept / "config.json")
        # Never given to a session, it is the user's own
        assert self.launch().status == 0
        # Refused before the session starts, which could write it for the
        # launcher's docker to read as it ends
        result = self.launch("--add-dir", str(self.dotfiles))
        self.assert_refused(result, self.refused(self.own / "config.json"))

    def test_each_thing_docker_reads_by_itself_is_held_to_it(self):
        assert self.launch("--add-dir", str(self.dotfiles)).status == 0
        self.own.mkdir()
        (self.kept / "cli-plugins").mkdir()
        (self.kept / "contexts").mkdir()
        for name in programs.DOCKER_READS:
            assert (self.kept / name).exists()
            (self.own / name).symlink_to(self.kept / name)
            result = self.launch()
            assert self.refused(self.own / name) in result.stderr
            assert result.calls == []
            (self.own / name).unlink()
        # Or its whole directory a link there
        self.own.rmdir()
        self.own.symlink_to(self.kept)
        result = self.launch()
        assert self.refused(self.own / "config.json") in result.stderr
        assert result.calls == []

    def test_a_config_of_docker_under_another_name_is_refused(self):
        # The same file under two names, as some keep their dotfiles: a
        # session writes it in place under the other
        assert self.launch("--add-dir", str(self.dotfiles)).status == 0
        self.own.mkdir()
        os.link(self.kept / "config.json", self.own / "config.json")
        self.session_names_a_plugin()
        result = self.launch()
        assert result.status == 1
        assert (
            f"refusing to run docker, which reads {self.own / 'config.json'}: it"
            " is a file of 2 names (a hard link)"
        ) in result.stderr
        assert result.calls == []

    def test_the_directory_docker_is_told_to_read_is_the_one_asked_about(self):
        assert self.launch("--add-dir", str(self.dotfiles)).status == 0
        self.session_names_a_plugin()
        # Named by the variable docker takes it from, in the dotfiles
        result = self.launch(DOCKER_CONFIG=str(self.kept))
        assert self.refused(self.kept / "config.json") in result.stderr
        assert result.calls == []
        # Relative, it is looked for from the project, which a session
        # was given
        result = self.launch(DOCKER_CONFIG="tools/docker")
        assert result.status == 1
        assert (
            "refusing to run docker, which reads tools/docker/config.json: it"
            f" leads to {self.project}/tools/docker/config.json, in {self.project},"
        ) in result.stderr
        assert result.calls == []
        # Named elsewhere, the one of the home is not read by docker, and
        # is not asked about
        self.own.symlink_to(self.kept)
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        assert self.launch(DOCKER_CONFIG=str(elsewhere)).status == 0
        # Set but empty is not set, to docker
        result = self.launch(DOCKER_CONFIG="")
        assert self.refused(self.own / "config.json") in result.stderr
