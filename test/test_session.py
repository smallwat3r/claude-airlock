#!/usr/bin/env python3
"""How a session is started: its mounts, hardening and limits."""

from __future__ import annotations

import errno
import itertools
import os
import re
import shutil
import subprocess
import threading
import time
from functools import partial
from pathlib import Path
from unittest import mock

import pytest
from harness import CHOSEN, LauncherTest

from claude_airlock import docker, errors, launcher, paths, settings
from claude_airlock.recording import sidecar
from claude_airlock.recording.net import capture
from claude_airlock.sandbox import session
from claude_airlock.sandbox.ending import Ending


class SessionUserTest(LauncherTest):
    def test_a_user_the_image_does_not_know_is_given_an_entry_of_their_own(self):
        # Without one ssh refuses to run, and git over SSH with it
        passwd = self.state / "passwd"
        with mock.patch.multiple(os, getuid=lambda: 501, getgid=lambda: 20):
            args = session.user_args(self.host)
        users = f"--volume={passwd}:/etc/passwd:ro,z"
        assert docker.rendered(args) == ["--user=501:20", users]
        entries = passwd.read_text().splitlines()
        assert "sandbox:x:501:20::/home/sandbox:/bin/bash" in entries
        assert "root:x:0:0:root:/root:/bin/bash" in entries
        assert passwd.stat().st_mode & 0o777 == 0o600
        # Made again for another user, and left alone for the same one
        with mock.patch.multiple(os, getuid=lambda: 1001, getgid=lambda: 1001):
            session.user_args(self.host)
            written = passwd.stat().st_mtime_ns
            session.user_args(self.host)
        assert "sandbox:x:1001:1001::/home/sandbox:/bin/bash" in passwd.read_text()
        assert passwd.stat().st_mtime_ns == written

    def test_the_users_the_image_knows_are_left_to_it(self):
        for uid in (0, session.IMAGE_UID):
            with mock.patch.multiple(os, getuid=lambda uid=uid: uid, getgid=lambda: 7):
                assert session.user_args(self.host) == [f"--user={uid}:7"]
        assert not (self.state / "passwd").exists()


class DefaultSessionTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def launched(self, sandbox: None) -> None:
        self.result = self.launch(SSH_AUTH_SOCK="/tmp/agent.sock")
        self.flags = self.result.flags

    def test_its_container_is_removed_by_its_label_alone(self):
        # Another container can have taken the name, docker run then never
        # made the session's
        (labelled,) = [f for f in self.flags if f.startswith("--label=")]
        key, _, value = labelled.removeprefix("--label=").partition("=")
        assert key == session.SESSION_LABEL
        assert value.startswith("claude-proj ")
        calls = self.result.calls
        asked = ["ps", "--all", "--quiet", f"--filter=label={key}={value}"]
        assert calls.index(asked) < calls.index(["rm", "--force", "claude-proj"])

    def test_project_is_mounted_read_write(self):
        assert f"--volume={self.project}:{self.project}:z" in self.flags

    def test_secret_files_are_shadowed(self):
        for name in (".env", ".netrc"):
            assert f"--volume=/dev/null:{self.project / name}:ro" in self.flags

    def test_templates_and_other_files_stay_readable(self):
        shadowed = [
            flag for flag in self.flags if flag.startswith("--volume=/dev/null:")
        ]
        assert len(shadowed) == 2

    def test_shared_config_is_read_only(self):
        claude = self.home / ".claude"
        for item in ("settings.json", "hooks", "CLAUDE.md", "skills", "agents"):
            assert (
                f"--volume={claude / item}:/home/sandbox/.claude/{item}:ro,z"
                in self.flags
            )

    def test_what_claude_keeps_for_one_session_is_the_sessions_own(self):
        # Sourced by every command of the session it is of, on the host too
        for name in ("shell-snapshots", "session-env"):
            options = f"exec,size=64m,uid={os.getuid()},gid={os.getgid()},mode=700"
            assert f"--tmpfs=/home/sandbox/.claude/{name}:{options}" in self.flags
            # What it goes over is there, docker would make it as root
            assert (self.base / name).is_dir()
        # The sessions that run, by a process number every container has,
        # each with the token another reaches it by, and the mailboxes of
        # a team, by a name every session's team can have
        options = f"size=64m,uid={os.getuid()},gid={os.getgid()},mode=700"
        for name in ("sessions", "teams"):
            assert f"--tmpfs=/home/sandbox/.claude/{name}:{options}" in self.flags
            assert (self.base / name).is_dir()

    def test_what_claude_keeps_outside_its_directory_is_the_sessions_own_too(self):
        # The host's is one directory for every project, and for whatever
        # else writes there: none of it is in a session, nor made for one
        options = f"size=64m,uid={os.getuid()},gid={os.getgid()},mode=700"
        assert f"--tmpfs=/home/sandbox/.local/state/claude:{options}" in self.flags
        assert not [
            flag
            for flag in self.flags
            if "state/claude:" in flag and "--volume" in flag
        ]
        assert not (self.home / ".local" / "state" / "claude").exists()

    def test_no_credentials_come_with_the_git_config(self):
        git = self.home / ".config" / "git"
        (git / "templates").mkdir(parents=True)
        # Relative, from the config that names it, as git takes it, and
        # what that one pulls in too
        (git / "config").write_text("[include]\n\tpath = work\n")
        for name in ("ignore", "credentials", "credentials-nas"):
            (git / name).write_text("\n")
        (git / "work").write_text('[includeIf "gitdir:~/w/"]\n\tpath = ~/w.gitconfig\n')
        (self.home / "w.gitconfig").write_text("[user]\n\tname = w\n")
        # The second session of this test, after the one of setUp
        calls = self.launch().calls
        flags = [call for call in calls if call[0] == "run"][-1]
        for name in ("config", "ignore", "templates"):
            mount = f"--volume={git / name}:/home/sandbox/.config/git/{name}:ro,z"
            assert mount in flags
        assert f"--volume={git / 'work'}:{git / 'work'}:ro,z" in flags
        nested = self.home / "w.gitconfig"
        assert f"--volume={nested}:{nested}:ro,z" in flags
        assert not [flag for flag in flags if "credentials" in flag]
        assert not [flag for flag in flags if flag.startswith(f"--volume={git}:")]

    def test_what_the_git_config_includes_is_not_what_no_session_is_to_have(self):
        # The config kept in a repository a session was given, which named
        # what it pleased for the next launch of any project to mount
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        # Each read as a config, as git reads what is included: one that
        # is not would have git list none of them
        written = "[a]\n\tb = c\n"
        (self.home / ".ssh").mkdir()
        key = self.home / ".ssh" / "id_ed25519"
        key.write_text(written)
        os.symlink(key, dotfiles / "key")
        secret = self.home / ".netrc"
        secret.write_text(written)
        colon = self.home / "a:b"
        colon.write_text("[user]\n\tname = c\n")
        inner = self.home / "inner.gitconfig"
        inner.write_text("[user]\n\tname = i\n")
        # In the project already, and the config it includes is followed
        # no further: what is in the project is the session's to write
        beyond = self.home / "beyond.gitconfig"
        beyond.write_text("[user]\n\tname = b\n")
        (self.project / "own.gitconfig").write_text(f"[include]\n\tpath = {beyond}\n")
        kept = self.home / "kept.gitconfig"
        kept.write_text(f"[include]\n\tpath = {inner}\n")
        named = [key, dotfiles / "key", secret, colon, self.project / "own.gitconfig"]
        (dotfiles / "gitconfig").write_text(
            "".join(f"[include]\n\tpath = {path}\n" for path in [*named, kept])
        )
        os.symlink(dotfiles / "gitconfig", self.home / ".gitconfig")
        launched = self.launch()
        flags = [call for call in launched.calls if call[0] == "run"][-1]
        mounts = [flag for flag in flags if flag.startswith("--volume=")]
        for path in [*named, beyond]:
            assert not [flag for flag in mounts if str(path) in flag], path
        # What is no secret is mounted as before, and once
        assert mounts.count(f"--volume={kept}:{kept}:ro,z") == 1
        assert mounts.count(f"--volume={inner}:{inner}:ro,z") == 1
        said = launched.stderr
        ssh = self.home / ".ssh"
        assert f"{key}, which the git config includes, is not mounted: {ssh}" in said
        assert f"{dotfiles / 'key'}, which the git config includes" in said
        assert f"{secret}, which the git config includes, is not mounted: its" in said
        assert f"{colon}, which the git config includes, is not mounted: docker" in said
        assert "own.gitconfig, which" not in said
        assert launched.status == 0

    def test_what_a_config_a_session_can_write_includes_is_not_mounted(self):
        # A session was given the config kept in a repository: it can name
        # any file of the home, which reads as a valid git config
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("[default]\n\taws_secret_access_key = k\n")
        (dotfiles / "gitconfig").write_text(f"[include]\n\tpath = {credentials}\n")
        os.symlink(dotfiles / "gitconfig", self.home / ".gitconfig")
        mounted = f"--volume={credentials}:{credentials}:ro,z"
        launched = self.launch("--add-dir", str(dotfiles))
        assert launched.status == 0, launched.stderr
        assert mounted not in [c for c in launched.calls if c[0] == "run"][-1]
        assert (
            f"{credentials}, which the git config includes, is not mounted:"
            f" {self.home / '.gitconfig'}, which includes it, may have been written"
            f" by a session: it leads to {dotfiles / 'gitconfig'}, in {dotfiles},"
            " which a session can write, or could at an earlier launch"
        ) in launched.stderr
        # Nor once it is no longer given: a session could have written it
        launched = self.launch()
        assert mounted not in [c for c in launched.calls if c[0] == "run"][-1]

    def test_what_a_config_of_more_than_one_name_includes_is_not_mounted(self):
        # The other name in dotfiles a session is given, for all the
        # launcher knows, where it writes the config in place
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("[default]\n\taws_secret_access_key = k\n")
        kept = self.project / "gitconfig"
        kept.write_text(f"[include]\n\tpath = {credentials}\n")
        (self.home / ".gitconfig").hardlink_to(kept)
        launched = self.launch()
        assert launched.status == 0, launched.stderr
        flags = [c for c in launched.calls if c[0] == "run"][-1]
        assert f"--volume={credentials}:{credentials}:ro,z" not in flags
        assert (
            f"{credentials}, which the git config includes, is not mounted:"
            f" {self.home / '.gitconfig'}, which includes it, may have been written"
            " by a session: it is a file of 2 names (a hard link), and where the"
            " others are cannot be told"
        ) in launched.stderr

    def credentials_included_under_another_name(self, own: Path) -> None:
        """A git config (own) that is a second name of a file in dotfiles,
        and what a session given the dotfiles does with it: it has the
        config include the user's credentials, in place, then removes its
        name of it. At the next launch the config has one name again, and
        what it includes is not mounted for that."""
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("[default]\n\taws_secret_access_key = k\n")
        kept = dotfiles / "gitconfig"
        kept.write_text("")
        own.hardlink_to(kept)
        launched = self.launch("--add-dir", str(dotfiles))
        assert launched.status == 0, launched.stderr
        kept.write_text(f"[include]\n\tpath = {credentials}\n")
        kept.unlink()
        assert own.stat().st_nlink == 1
        (self.work / "log").unlink()
        launched = self.launch()
        assert launched.status == 0, launched.stderr
        assert f"--volume={credentials}:{credentials}:ro,z" not in launched.flags
        assert (
            f"{credentials}, which the git config includes, is not mounted:"
            f" {own}, which includes it, may have been written by a session: it"
            f" leads to {own}, which a session can write, or could at an earlier"
            " launch"
        ) in launched.stderr

    def test_what_a_config_that_had_more_than_one_name_includes_is_not_mounted(self):
        self.credentials_included_under_another_name(self.home / ".gitconfig")

    def test_what_an_included_config_that_had_more_names_includes_is_not_mounted(
        self,
    ):
        # The user's own config has one name, the file it includes had two
        work = self.home / "work.gitconfig"
        (self.home / ".gitconfig").write_text(f"[include]\n\tpath = {work}\n")
        self.credentials_included_under_another_name(work)

    def test_a_part_of_claudes_config_that_leads_nowhere_has_a_stand_in(self):
        # A link into dotfiles that are not there: docker would make what it
        # leads to, a directory owned by root, and the launch is not to end
        # for it either
        gone = self.home / "dotfiles" / "CLAUDE.md"
        claude = self.home / ".claude"
        (claude / "CLAUDE.md").unlink(missing_ok=True)
        os.symlink(gone, claude / "CLAUDE.md")
        (self.work / "log").unlink(missing_ok=True)
        result = self.launch()
        assert result.status == 0, result.stderr
        said = f"{claude / 'CLAUDE.md'} is not mounted, the session has an empty one"
        assert f"{said}: it is a link to what does not exist" in result.stderr
        assert not [f for f in result.flags if f"--volume={claude / 'CLAUDE.md'}:" in f]
        assert not gone.parent.exists()

    def test_a_part_of_claudes_config_that_leads_round_in_a_loop_has_a_stand_in(
        self,
    ):
        # Links into dotfiles a session was given once, which left a link
        # to itself where each led: nothing is there to mount, and the
        # launch is not to end for it
        dotfiles = self.home / "dotfiles"
        (dotfiles / "skills").mkdir(parents=True)
        (dotfiles / "CLAUDE.md").write_text("# Mine\n")
        claude = self.home / ".claude"
        parts = ("CLAUDE.md", "skills")
        for name in parts:
            if (claude / name).is_dir():
                shutil.rmtree(claude / name)
            (claude / name).unlink(missing_ok=True)
            (claude / name).symlink_to(dotfiles / name)
        assert self.launch("--add-dir", str(dotfiles)).status == 0
        shutil.rmtree(dotfiles / "skills")
        (dotfiles / "CLAUDE.md").unlink()
        for name in parts:
            (dotfiles / name).symlink_to(name)
        (self.work / "log").unlink(missing_ok=True)
        result = self.launch()
        assert result.status == 0, result.stderr
        for name in parts:
            said = f"{claude / name} is not mounted, the session has an empty one"
            assert f"{said}: it leads round in a loop of links" in result.stderr
            assert not [f for f in result.flags if f"--volume={claude / name}:" in f]

    def test_a_git_config_that_leads_out_of_what_a_session_can_write_is_not_mounted(
        self,
    ):
        # Dotfiles kept in a repository a session was given, linked to from
        # the home: the session pointed what is there at a key, at a
        # directory of credentials, at a file of them that reads as a config
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("[a]\n\tb = c\n")
        credentials = self.home / ".aws" / "credentials"
        credentials.parent.mkdir()
        credentials.write_text("[default]\n\taws_secret_access_key = k\n")
        git = self.home / ".config" / "git"
        git.mkdir(parents=True)
        work = self.home / "work.gitconfig"
        (git / "config").write_text(f"[include]\n\tpath = {work}\n")
        for name, leads_to in (
            ("gitconfig", key),
            ("templates", credentials.parent),
            ("work", credentials),
        ):
            (dotfiles / name).symlink_to(leads_to)
        os.symlink(dotfiles / "gitconfig", self.home / ".gitconfig")
        os.symlink(dotfiles / "templates", git / "templates")
        os.symlink(dotfiles / "work", work)
        withheld = (self.home / ".gitconfig", git / "templates", work)
        for args in (("--add-dir", str(dotfiles)), ()):
            # Given, then once it no longer is: a session could have
            # written it
            launched = self.launch(*args)
            assert launched.status == 0, launched.stderr
            flags = [call for call in launched.calls if call[0] == "run"][-1]
            for path in withheld:
                assert not [flag for flag in flags if f"={path}:" in flag], path
            assert (
                f"--volume={git / 'config'}:/home/sandbox/.config/git/config:ro,z"
                in flags
            )
            said = launched.stderr
            out = f"it is, or goes through, a link out of {dotfiles}"
            for path in withheld[:2]:
                assert f"{path}, which git reads, is not mounted: {out}" in said
            assert (
                f"{work}, which the git config includes, is not mounted: {out}" in said
            )
        # What leads into the repository and stays there is mounted, as a
        # config kept in dotfiles is
        (dotfiles / "gitconfig").unlink()
        (dotfiles / "gitconfig").write_text("[user]\n\tname = d\n")
        flags = [call for call in self.launch().calls if call[0] == "run"][-1]
        home_config = self.home / ".gitconfig"
        assert f"--volume={home_config}:/home/sandbox/.gitconfig:ro,z" in flags

    def test_why_docker_failed_is_the_last_line_it_said_of_it(self):
        failing = self.work / "bin" / "docker"
        line = "Error response from daemon: \x1b[2Jno such image " + "x" * 400
        failing.write_text(
            f"#!/bin/sh\necho 'a first line' >&2\necho '{line}' >&2\n\nexit 1\n"
        )
        asked = docker.docker_asked("images")
        assert asked.said is None
        # The last line, cleaned and bounded
        assert asked.why.startswith("Error response from daemon: [2Jno such image x")
        assert len(asked.why) == docker.MOST_WHY
        assert docker.docker_refused("rmi", "x") == asked.why
        # Not the usage it adds, after why, nor where to read more of it
        failing.write_text(
            "#!/bin/sh\necho 'unknown flag: --bogus' >&2\necho >&2\n"
            "echo 'Usage:  docker network create [OPTIONS] NETWORK' >&2\n"
            "echo >&2\necho 'Create a network' >&2\n"
            "echo \"Run 'docker network create --help' for more information\" >&2\n"
            "exit 125\n"
        )
        assert docker.docker_refused("network", "create") == "unknown flag: --bogus"
        failing.write_text(
            "#!/bin/sh\necho \"Unable to find image 'x:latest' locally\" >&2\n"
            "echo 'docker: Error response from daemon: pull access denied' >&2\n"
            "echo \"See 'docker run --help'.\" >&2\nexit 125\n"
        )
        assert docker.docker_refused("run", "x") == (
            "docker: Error response from daemon: pull access denied"
        )
        # Of one that says nothing, its status
        failing.write_text("#!/bin/sh\nexit 3\n")
        assert docker.docker_refused("rmi", "x") == (
            "docker said nothing, it ended with status 3"
        )
        failing.write_text("#!/bin/sh\necho ok\n")
        assert docker.docker_asked("images") == docker.Answer("ok\n")
        assert docker.docker_refused("rmi", "x") is None

    def test_a_docker_that_does_not_answer_holds_the_launcher_no_longer(self, capsys):
        hung = self.work / "bin" / "docker"
        hung.write_text("#!/bin/sh\nexec sleep 30\n")
        started = time.monotonic()
        with mock.patch.object(docker, "DOCKER_SECONDS", 0.3):
            assert not docker.docker_ok("container", "inspect", "claude-proj")
            assert docker.docker_output("ps") == ""
            assert docker.docker_bytes("exec", "x", "cat", "y") is None
            # Nor is it said to have ended, which it did not
            assert docker.docker_asked("ps").why == "docker did not end in its time"
        assert time.monotonic() - started < 10
        said = capsys.readouterr().err
        assert "docker container inspect did not end within 0 seconds" in said
        # What may have an image fetched first is given longer, and what
        # runs for as long as it has to is given all the time it takes
        assert docker.patience(("run", "--detach", "x")) == docker.SLOW_SECONDS
        assert docker.patience(("ps",)) == docker.DOCKER_SECONDS

    def test_a_patience_held_is_the_threads_alone_and_said_by_who_holds_it(
        self, capsys
    ):
        hung = self.work / "bin" / "docker"
        hung.write_text("#!/bin/sh\nexec sleep 30\n")
        seen: list[float] = []
        other = threading.Thread(target=lambda: seen.append(docker.patience(("ps",))))
        started = time.monotonic()
        with docker.patient(0.3):
            assert docker.patience(("run", "x")) == 0.3
            other.start()
            other.join()
            assert docker.docker_answer("ps") is None
        assert time.monotonic() - started < 10
        # Another thread keeps the time of the kind, and it is given back
        assert seen == [docker.DOCKER_SECONDS]
        assert docker.patience(("ps",)) == docker.DOCKER_SECONDS
        # Whoever holds it says what it could not read, not docker.py
        assert "did not end within" not in capsys.readouterr().err

    def test_a_docker_that_cannot_be_started_is_said_in_a_line(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The fake alone on PATH, no other docker is to be found past it
        fake = self.work / "bin" / "docker"
        fake.chmod(0o644)
        monkeypatch.setenv("PATH", str(fake.parent))
        with pytest.raises(errors.Fatal, match="docker on PATH cannot be run"):
            docker.docker("ps")
        # Given more than the system takes, which a session can bring about
        # with the files it makes, each mounted
        too_long = OSError(errno.E2BIG, os.strerror(errno.E2BIG))
        args = (
            "run",
            "--volume=/dev/null:/p/deep/a:ro",
            "--volume=/dev/null:/p/deep/b:ro",
            '--mount=type=bind,source=/s,"target=/p/a,b",readonly',
            "img",
        )
        with (
            mock.patch.object(subprocess, "run", side_effect=too_long),
            pytest.raises(errors.Fatal) as refused,
        ):
            docker.docker(*args)
        # Said with where most of the mounts go, for the path to be found
        said = str(refused.value)
        assert "5 arguments of 0 kB, 3 of them mounts" in said
        assert said.endswith(", 2 of them in /p/deep, the longest /p/deep/a")

    def test_a_long_project_name_gives_a_name_files_take(self):
        # A file takes no more than 255 bytes for a name, and files are
        # named after the session and the project with more put after
        long = self.home / ("p" * 250)
        host = settings.Host(str(self.home), str(long), "", str(self.home / "state"))
        with session.container_name(
            host, {"CLAUDE_BUFFER_NAME": "*claude:x:2*"}
        ) as name:
            assert name == f"claude-{'p' * 250}"[: session.SESSION_NAME_WIDTH]
            assert (Path(host.state.names_dir) / name).exists()
        # Never with a dot, which the name of a sidecar has after that of
        # its session: a session of app.capture would have the name of the
        # capture of a session of app
        dotted = settings.Host(
            str(self.home), str(self.home / "app.capture"), "", str(self.home / "s")
        )
        with session.container_name(
            dotted, {"CLAUDE_BUFFER_NAME": "*c:x:a.procs*"}
        ) as name:
            assert name == "claude-app-capture-a-procs"
        slug = paths.project_slug(str(long))
        assert slug.startswith("p" * paths.SLUG_WIDTH + "-")
        assert len(slug) == paths.SLUG_WIDTH + 9

    def test_a_capture_that_docker_did_not_run_removes_nothing(self):
        # Its name was in use: what has it is another's, not the capture
        def started(code: int, running: bool) -> list[mock._Call]:
            ran = subprocess.CompletedProcess(["docker"], code, "", "")
            with (
                mock.patch.object(capture, "docker", return_value=ran),
                mock.patch.object(capture, "container_running", return_value=running),
                mock.patch.object(capture.time, "sleep"),
                mock.patch.object(sidecar, "docker", return_value=ran),
                mock.patch.object(sidecar, "docker_ok") as asked,
                pytest.raises(errors.Fatal, match="the network capture did not start"),
            ):
                capture._start_capture(settings.Settings(), self.host, "claude-a", "i")
            return asked.call_args_list

        removed = mock.call("rm", "--force", "claude-a.capture")
        assert removed not in started(125, running=True)
        # One that docker ran and that ended at once is its own, and goes
        assert removed in started(0, running=False)

    def test_a_session_docker_could_not_start_was_not_run(self):
        # Its check is dropped, nothing of it can have changed a file
        image = mock.Mock(tag="img")
        for raised in (
            docker.unstartable(FileNotFoundError(), ["run", "x", "img"]),
            docker.unstartable(OSError(errno.E2BIG, "too long"), ["run", "x", "img"]),
        ):
            ending = Ending("claude-a")
            with (
                mock.patch.object(session, "docker", side_effect=raised),
                pytest.raises(errors.Fatal),
            ):
                session.run_session(["x"], image, [], ending)
            assert not ending.session_was_run

        # Through a chat, by what it says once docker was started for it
        def chat(started: bool, docker_args: list[str], *, on_started) -> int:
            if started:
                on_started()
            raise errors.Fatal("what came after")

        for started in (False, True):
            ending = Ending("claude-a")
            with pytest.raises(errors.Fatal):
                session.run_session(["x"], image, [], ending, partial(chat, started))
            assert ending.session_was_run is started
        # Told to end before it got there
        ending = Ending("claude-a")
        ending.signal = 15
        assert session.run_session(["x"], image, [], ending) == 0
        assert not ending.session_was_run
        ending = Ending("claude-a")
        done = subprocess.CompletedProcess(["docker"], 0, "", "")
        with mock.patch.object(session, "docker", return_value=done):
            assert session.run_session(["x"], image, [], ending) == 0
        assert ending.session_was_run

    def test_a_container_is_gone_only_when_docker_says_so(self):
        def answering(code: int, listed: str = "") -> mock._patch:
            answer = subprocess.CompletedProcess(["docker"], code, listed, "")
            return mock.patch.object(docker, "docker", return_value=answer)

        with answering(0):
            assert docker.container_gone("claude-proj")
        # The filter takes every name that has this one in it
        with answering(0, "claude-proj-2\n"):
            assert docker.container_gone("claude-proj")
        with answering(0, "claude-proj-2\nclaude-proj\n"):
            assert not docker.container_gone("claude-proj")
        # A daemon that is down, and one that does not answer
        for failed in (1, docker.TIMED_OUT):
            with answering(failed):
                assert not docker.container_gone("claude-proj")
                gone = launcher.Launcher(0)
                assert launcher.session_alive(gone, "claude-proj")

    def test_docker_keeps_nothing_of_what_a_session_writes(self):
        # Kept, docker logs would give it to a session of another project
        assert "--log-driver=none" in self.flags

    def test_container_is_hardened(self):
        for flag in (
            "--cap-drop=ALL",
            "--read-only",
            "--security-opt=no-new-privileges",
            "--ulimit=core=0",
            "--ulimit=nofile=65536:65536",
        ):
            assert flag in self.flags

    def command(self, *args: str, **env: str) -> list[str]:
        """What claude is run with by a launch of its own, after the
        plugin of the image's language servers."""
        (self.work / "log").unlink(missing_ok=True)
        command = self.launch(*args, **env).command
        return command[2:] if command[:1] == ["--plugin-dir"] else command

    def test_claude_does_not_ask_before_it_uses_a_tool_unless_told_to(self):
        unasked = "--dangerously-skip-permissions"
        assert self.command() == [unasked, *CHOSEN]
        assert self.command("-p", "hi") == [unasked, *CHOSEN, "-p", "hi"]
        # Asked for, in the environment or the config file
        assert self.command(CLAUDE_AIRLOCK_ASK="1") == CHOSEN
        self.write_config("CLAUDE_AIRLOCK_ASK=1")
        assert self.command("-p", "hi") == [*CHOSEN, "-p", "hi"]
        assert self.command(CLAUDE_AIRLOCK_ASK="0") == [unasked, *CHOSEN]
        # Of the removals alone, which Claude Code asks about either way
        assert self.command(CLAUDE_AIRLOCK_ASK="rm") == [unasked, *CHOSEN]

    def test_how_to_go_about_permissions_is_the_users_to_say(self):
        for args in (
            ["--permission-mode", "plan"],
            ["--permission-mode=acceptEdits", "-p", "hi"],
            ["--dangerously-skip-permissions"],
            ["--allow-dangerously-skip-permissions"],
            # A program that shows claude's questions itself
            ["--permission-prompt-tool", "stdio"],
            ["--permission-prompt-tool=mcp__approve__ask", "-p", "hi"],
        ):
            assert self.command(*args) == [*CHOSEN, *args]
        # No session: a command of claude's, and bash
        for args in (["mcp", "list"], ["update"]):
            assert self.command(*args) == args
        assert "--dangerously-skip-permissions" not in self.command("--shell")

    def test_claude_starts_on_opus_at_high_effort_unless_told_otherwise(self):
        unasked = "--dangerously-skip-permissions"
        assert CHOSEN == ["--model=opus", "--effort=high"]
        assert self.command(
            CLAUDE_AIRLOCK_MODEL="fable", CLAUDE_AIRLOCK_EFFORT="xhigh"
        ) == [unasked, "--model=fable", "--effort=xhigh"]
        # Empty leaves either to Claude Code, in the environment or the
        # config file, and the environment wins
        assert self.command(CLAUDE_AIRLOCK_MODEL="") == [unasked, "--effort=high"]
        self.write_config("CLAUDE_AIRLOCK_EFFORT=")
        assert self.command() == [unasked, "--model=opus"]
        assert self.command(CLAUDE_AIRLOCK_EFFORT="max") == [
            unasked,
            "--model=opus",
            "--effort=max",
        ]

    def test_the_model_and_the_effort_of_claudes_arguments_win(self):
        unasked = "--dangerously-skip-permissions"
        for args, kept in (
            (["--model", "sonnet"], "--effort=high"),
            (["--model=sonnet"], "--effort=high"),
            (["--effort", "low"], "--model=opus"),
            (["--effort=low", "-p", "hi"], "--model=opus"),
        ):
            assert self.command(*args) == [unasked, kept, *args]
        both = ["--model", "sonnet", "--effort", "low"]
        assert self.command(*both) == [unasked, *both]
        # A prompt that names an option is no option
        assert self.command("use --model") == [unasked, *CHOSEN, "use --model"]
        assert "--model=opus" not in self.command("--shell")

    def test_the_session_is_told_its_settings(self):
        for flag in (
            "--env=CLAUDE_AIRLOCK_NET_FILTER=0",
            "--env=CLAUDE_AIRLOCK_NET_LOG=0",
            "--env=CLAUDE_AIRLOCK_PROC_LOG=0",
            "--env=CLAUDE_AIRLOCK_CACHE=1",
            "--env=CLAUDE_AIRLOCK_MEMORY=16g",
            "--env=CLAUDE_AIRLOCK_PIDS=512",
        ):
            assert flag in self.flags

    def test_claude_code_reports_nothing_unless_allowed_to(self):
        off = [
            "--env=DISABLE_TELEMETRY=1",
            "--env=DISABLE_ERROR_REPORTING=1",
            "--env=DO_NOT_TRACK=1",
        ]
        for flag in off:
            assert flag in self.flags
        # The second session of this test, after the one of setUp
        calls = self.launch(CLAUDE_AIRLOCK_TELEMETRY="1").calls
        allowed = [call for call in calls if call[0] == "run"][-1]
        for flag in off:
            assert flag not in allowed

    def test_the_connectors_of_the_account_are_not_loaded_unless_asked_for(self):
        off = "--env=ENABLE_CLAUDEAI_MCP_SERVERS=false"
        assert off in self.flags
        calls = self.launch(CLAUDE_AIRLOCK_CONNECTORS="1").calls
        allowed = [call for call in calls if call[0] == "run"][-1]
        assert off not in allowed

    def test_default_limits(self):
        for flag in ("--memory=16g", "--memory-swap=16g", "--pids-limit=512"):
            assert flag in self.flags

    def test_every_cpu_unless_a_limit_is_set(self):
        assert "cpus" not in "\n".join(self.flags).lower()
        # The second session of this test, after the one of setUp
        calls = self.launch(CLAUDE_AIRLOCK_CPUS="1.5").calls
        limited = [call for call in calls if call[0] == "run"][-1]
        assert "--cpus=1.5" in limited
        assert "--env=CLAUDE_AIRLOCK_CPUS=1.5" in limited

    def test_opt_in_doors_are_closed(self):
        text = "\n".join(self.flags)
        for marker in (
            "SSH_AUTH_SOCK",
            "ssh-agent",
            "DOCKER_HOST",
            "--runtime",
            "--dns",
        ):
            assert marker not in text
        assert self.result.sidecar("claude-airlock-ps-proxy") is None
        assert self.result.sidecar("claude-egress-proxy") is None

    def test_egress_is_open(self):
        # On a network of its own, with a route out
        assert "--network=claude-proj.net" in self.flags
        made = [c for c in self.result.calls if c[:2] == ["network", "create"]]
        assert [call[-1] for call in made] == ["claude-proj.net"]
        assert "--internal" not in made[0]

    def test_cache_is_a_per_project_volume(self):
        pattern = r"^--volume=claude-cache-proj-[0-9a-f]{8}:/home/sandbox/\.cache$"
        assert any(re.match(pattern, flag) for flag in self.flags)

    def test_no_tty_without_a_terminal(self):
        assert "--tty" not in self.flags

    def test_image_tag_is_a_content_hash(self):
        assert re.search(r"^claude-airlock:[0-9a-f]{12}$", self.result.image)


# The docker command of this host, found before a check puts the fake in
# its place: asked for its help alone, which it says without a daemon
DOCKER = shutil.which("docker")


def _docker_run_options(docker: str) -> set[str]:
    """The options a docker command says docker run takes, long and short,
    as its help lists them."""
    said = subprocess.run(
        [docker, "run", "--help"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout
    listed = re.findall(r"^\s+(?:(-\w), )?(--[\w-]+)", said, re.MULTILINE)
    return {option for found in listed for option in found if option}


@pytest.mark.skipif(DOCKER is None, reason="no docker command to ask")
class DockerOptionsTest(LauncherTest):
    def test_every_option_given_docker_run_is_one_docker_takes(self):
        # The fake docker takes any: one the docker of a user does not
        # know would end every session there, and nothing here would say
        assert DOCKER is not None
        known = _docker_run_options(DOCKER)
        self.launch()
        self.launch(
            session="sleep 1",
            CLAUDE_AIRLOCK_NET_LOG="1",
            CLAUDE_AIRLOCK_PROC_LOG="1",
            FAKE_RUNNING="claude-proj",
        )
        self.launch(
            CLAUDE_AIRLOCK_NET_FILTER="1",
            CLAUDE_AIRLOCK_NET_ASK="1",
            CLAUDE_AIRLOCK_DOCKER_SOCKET="full",
            FAKE_IP="172.20.0.7",
        )
        runs = [call[1:] for call in self.calls() if call[:1] == ["run"]]
        given = {
            arg.split("=", 1)[0]
            for args in runs
            for arg in itertools.takewhile(lambda arg: arg.startswith("-"), args)
        }
        # The session, its capture and its watcher, the egress proxy and
        # the socket's
        assert len(runs) >= 5
        assert given - known == set()
