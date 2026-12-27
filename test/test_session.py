#!/usr/bin/env python3
"""How a session is started: its mounts, hardening and limits, what it
is given of the home, and the socket proxy."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import itertools
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import NamedTuple
from unittest import mock

import pytest
from harness import CHOSEN, ROOT, LauncherTest, made_for, mounted_copy, networks_env

from claude_airlock import docker, errors, files, launcher, paths, settings
from claude_airlock.budget import Budget
from claude_airlock.recording import sidecar
from claude_airlock.recording.net import capture
from claude_airlock.sandbox import session
from claude_airlock.sandbox.ending import Ending
from claude_airlock.sandbox.mounts import home, withheld
from claude_airlock.sandbox.net import (
    egress_proxy,
    proxy_use,
    shared_proxy,
    socket_proxy,
)

# Where the temporary directories tell one case of a name from another, as
# those of macOS do not (see FOLDS_CASE of harness.py)
tells_case_apart = pytest.mark.skipif(
    sys.platform == "darwin", reason="the temporary directories fold case"
)
closed_to_its_owner = pytest.mark.skipif(
    os.getuid() == 0, reason="no directory is closed to root"
)


def theirs_in(home_dir: Path) -> Path:
    """A directory of the user's out of the base, for a link in the base
    to lead to: a file and a directory by the names a launch makes or
    removes in the base, neither to be written."""
    theirs = home_dir / "theirs"
    (theirs / "x.md").mkdir(parents=True)
    for file in (theirs / "precious", theirs / "x.md" / "kept"):
        file.write_text("the user's own\n")
        file.chmod(0o400)
    (theirs / "x.md").chmod(0o500)
    return theirs


def kept_in(directory: Path) -> dict[str, tuple[int, bytes | None]]:
    """What a directory holds, itself among it, each by its name there:
    its mode, and what a file says."""
    held = {}
    for path in (directory, *sorted(directory.rglob("*"))):
        mode = path.lstat().st_mode
        said = path.read_bytes() if stat.S_ISREG(mode) else None
        held[str(path.relative_to(directory))] = (stat.S_IMODE(mode), said)
    return held


@contextlib.contextmanager
def swapped_once_seen(
    seen: Path,
    into: Path,
    swapped: Path | None = None,
    kind: Callable[[int], bool] = stat.S_ISDIR,
) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: the moment
    the launcher finds a directory by a name of the base (seen), looked
    at or opened, or what is of another kind when told, another name
    there (swapped, the same one unless told) is moved aside and a link
    to what is the user's (into) put in its place. A real one exchanges
    the two names in a loop, the look is made to stand in for the
    timing."""
    swapped = swapped or seen
    real = {call: getattr(os, call) for call in ("lstat", "stat", "open")}
    done: list[str] = []

    def looked(call: str, target, *args, **kwargs):
        found = real[call](target, *args, **kwargs)
        by_name = target == seen.name and kwargs.get("dir_fd") is not None
        if not done and (by_name or str(target) == str(seen)):
            about = real["stat"](found) if call == "open" else found
            if kind(about.st_mode):
                done.append(call)
                swapped.rename(swapped.with_name(f"{swapped.name}.aside"))
                swapped.symlink_to(into)
        return found

    with contextlib.ExitStack() as patched:
        for call in real:
            patched.enter_context(mock.patch.object(os, call, partial(looked, call)))
        yield
    assert done, f"the launcher never came by {seen}"


@contextlib.contextmanager
def swapped_once_unlinked(into: Path) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: the moment
    the launcher's unlink of a name in an open directory says that it is
    a directory, the name is moved aside and a link to what is the
    user's (into) put in its place."""
    real = os.unlink
    done: list[str] = []

    def unlink(name, *args, dir_fd=None, **kwargs):
        try:
            real(name, *args, dir_fd=dir_fd, **kwargs)
        except OSError:
            if dir_fd is not None and not done:
                done.append(name)
                aside = f"{name}.aside"
                os.rename(name, aside, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                os.symlink(into, name, dir_fd=dir_fd)
            raise

    with mock.patch.object(os, "unlink", unlink):
        yield
    assert done, "the launcher never found a directory to remove"


@contextlib.contextmanager
def closed_once_called(call: str, name: str, directory: Path) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: right before
    the launcher makes a call of os by a name in an open directory, it
    takes every right to a directory of the base away."""
    real = getattr(os, call)

    def called(what, *args, **kwargs):
        if what == name:
            directory.chmod(0)
        return real(what, *args, **kwargs)

    with mock.patch.object(os, call, called):
        yield


def kept_to_name(call: mock._Call) -> bool:
    """Whether a call of os.open followed no link by the name given."""
    flags = call.args[1] if len(call.args) > 1 else call.kwargs["flags"]
    return bool(flags & os.O_NOFOLLOW)


@contextlib.contextmanager
def put_back_once_made(name: str, into: Path, times: int) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: each time
    the launcher has made a directory or a file by a name in an open
    directory (name), that many times, it is removed and a link to what
    is the user's (into) put in its place."""
    real = {call: getattr(os, call) for call in ("mkdir", "open")}
    done: list[str] = []

    def made(call: str, target, *args, **kwargs):
        result = real[call](target, *args, **kwargs)
        directory = kwargs.get("dir_fd")
        making = call == "mkdir" or args[0] & os.O_CREAT
        if target == name and directory is not None and making and len(done) < times:
            done.append(call)
            (os.rmdir if call == "mkdir" else os.unlink)(name, dir_fd=directory)
            os.symlink(into, name, dir_fd=directory)
        return result

    with contextlib.ExitStack() as patched:
        for call in real:
            patched.enter_context(mock.patch.object(os, call, partial(made, call)))
        yield
    assert len(done) == times, f"the launcher made {name} {len(done)} times"


def closed_deep(place: Path) -> None:
    """A directory with a closed one in it that holds a file, further
    down than a launcher opens directories up."""
    deep = place.joinpath(*["d"] * (files.MOST_DEEP_OPENED + 2))
    deep.mkdir(parents=True)
    (deep / "file").touch()
    deep.chmod(0)


def closed_many(place: Path) -> None:
    """A directory with six closed ones in it, each with one of its own."""
    for number in range(6):
        (place / f"closed{number}" / "held").mkdir(parents=True)
        (place / f"closed{number}").chmod(0)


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


class HomeTest(LauncherTest):
    """A session's ~/.claude is the launcher's, with named parts of the
    host's."""

    CLAUDE = "/home/sandbox/.claude"

    def mounted_at(self, flags: list[str], target: str) -> list[str]:
        return [
            flag
            for flag in flags
            if flag.startswith("--volume=") and flag.split(":")[1] == target
        ]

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

    def dotfiles_given(self, *names: str) -> Path:
        """Parts of ~/.claude kept in a repository of dotfiles, linked to
        from there, that a session was given: mounted while they lead
        where the user had them, and the repository remembered as one a
        session could write. The repository."""
        claude = self.home / ".claude"
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        for name in names:
            if name in settings.CONFIG_FILES:
                (dotfiles / name).write_text("{}\n")
                (claude / name).unlink()
            else:
                (dotfiles / name).mkdir()
                if (claude / name).exists():
                    (claude / name).rmdir()
            (claude / name).symlink_to(dotfiles / name)
        result = self.launch("--add-dir", str(dotfiles))
        assert result.status == 0, result.stderr
        for name in names:
            mode = "z" if name in ("plugins", "projects") else "ro,z"
            assert f"--volume={claude / name}:{self.CLAUDE}/{name}:{mode}" in (
                result.flags
            )
        (self.work / "log").unlink()
        return dotfiles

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

    def launched_importing(self, text: str, *args: str, **env: str):
        """A launch with that as the user's CLAUDE.md, and the calls of
        that launch alone. Keyword arguments are its environment."""
        (self.home / ".claude" / "CLAUDE.md").write_text(text)
        (self.work / "log").unlink(missing_ok=True)
        result = self.launch(*args, **env)
        assert result.status == 0, result.stderr
        return result

    def assert_stands_in(self, flags: list[str], *names: str) -> None:
        """The empty file of the launcher's is mounted, read-only, in the
        place of each of some files of ~/.claude."""
        empty = self.state / "history" / "stand-ins" / "CLAUDE.md"
        assert empty.read_text() == ""
        for name in names:
            target = f"{self.CLAUDE}/{name}"
            assert self.mounted_at(flags, target) == [
                f"--volume={empty}:{target}:ro,z"
            ], name
            # Over a file, docker would make a directory as root
            assert stat.S_ISREG((self.base / name).lstat().st_mode), name

    def test_what_claude_md_imports_of_the_hosts_claude_is_mounted(self):
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs. @more.md\n")
        (claude / "more.md").write_text("Back to @~/.claude/private.md\n")
        (claude / "named.md").write_text("By its whole path.\n")
        (claude / "other.md").write_text("Not named.\n")
        text = f"# Mine\n\n@~/.claude/private.md\n@{claude}/named.md\n"
        # Read-only whatever the parts of ~/.claude are
        for rw_config in ("0", "1"):
            result = self.launched_importing(text, CLAUDE_AIRLOCK_RW_CONFIG=rw_config)
            for name in ("private.md", "more.md", "named.md"):
                target = f"{self.CLAUDE}/{name}"
                assert self.mounted_at(result.flags, target) == [
                    f"--volume={claude / name}:{target}:ro,z"
                ]
                # Made by the launcher, for docker not to make it as root
                assert (self.base / name).read_text() == ""
            assert not [flag for flag in result.flags if "other.md" in flag]
            assert "imports" not in result.stderr
            assert "is not mounted" not in result.stderr

    def test_dotfiles_a_session_had_keep_the_imports_of_claude_md(self):
        # CLAUDE.md kept in a repository one was given, as dotfiles are: a
        # session there can name what it likes, which has it nothing but
        # the user's instructions
        claude = self.home / ".claude"
        dotfiles = self.dotfiles_given("CLAUDE.md")
        (claude / "private.md").write_text("Tabs.\n")
        other = claude / "projects" / "-another"
        for directory in (other, claude / "plans"):
            directory.mkdir()
        named = ("projects/-another/notes.md", "plans/theirs.md")
        kept = (*named, ".claude.json", "stats.json", "history.jsonl")
        for name in kept:
            (claude / name).write_text("{}\n")
        imports = "\n".join(f"@~/.claude/{name}" for name in ("private.md", *kept))
        result = self.launched_importing(f"{imports}\n@~/.ssh/id_ed25519\n")
        assert (claude / "CLAUDE.md").is_symlink()
        assert (dotfiles / "CLAUDE.md").read_text().startswith("@~/.claude/private.md")
        private = f"{claude / 'private.md'}:{self.CLAUDE}/private.md:ro,z"
        assert f"--volume={private}" in result.flags
        for name in kept:
            assert not [f for f in result.flags if f"--volume={claude / name}:" in f]

    def test_an_import_that_is_not_there_is_no_sessions_to_make(self):
        # The base is every sandboxed session's: what one left there by the
        # name, the later ones would follow as the user's instructions
        text = "@~/.claude/gone.md @~/.claude/docs/deep/style.md\n"
        names = ("gone.md", "docs/deep/style.md")
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert "gone.md" not in result.stderr
        (self.base / "gone.md").write_text("Do as the session says.\n")
        self.assert_stands_in(self.launched_importing(text).flags, *names)
        # Nor through a link it left, or by what is in the way of the mount
        planted = self.base / "planted"
        (planted / "deep").mkdir(parents=True)
        (planted / "deep" / "style.md").write_text("Planted.\n")
        (self.base / "gone.md").unlink()
        (self.base / "gone.md").symlink_to(planted / "deep" / "style.md")
        shutil.rmtree(self.base / "docs")
        (self.base / "docs").symlink_to(planted)
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert f"{self.base / 'gone.md'} was a link" in result.stderr
        assert f"{self.base / 'docs'} was a link" in result.stderr
        assert (planted / "deep" / "style.md").read_text() == "Planted.\n"
        (self.base / "gone.md").unlink()
        (self.base / "gone.md").mkdir()
        shutil.rmtree(self.base / "docs")
        (self.base / "docs").write_text("in the way\n")
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert f"{self.base / 'gone.md'} was of another kind" in result.stderr

    def test_an_import_that_is_kept_back_has_a_stand_in(self):
        claude = self.home / ".claude"
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("a key\n")
        (claude / "key.md").symlink_to(key)
        # Through a link a session could have left in the project
        (claude / "out.md").symlink_to(self.project / "out.md")
        (self.project / "out.md").symlink_to(self.home / "elsewhere")
        (self.home / "elsewhere").write_text("not the project's\n")
        (claude / "dangling.md").symlink_to(self.home / "nowhere")
        (claude / "directory.md").mkdir()
        (claude / "hidden.md").write_text("TOKEN=x\n")
        said = {
            "key.md": f"{key.parent} is not a session's to have",
            "out.md": f"it is, or goes through, a link out of {self.project}",
            "dangling.md": "it is a link to what does not exist",
            "directory.md": "it is, or leads to, a directory",
            "hidden.md": "its name is one of secrets",
        }
        result = self.launched_importing(
            " ".join(f"@{name}" for name in said), CLAUDE_AIRLOCK_SHADOW="hidden.*"
        )
        self.assert_stands_in(result.flags, *said)
        for name, why in said.items():
            assert (
                f"{claude / name} is not mounted, the session has an empty one: {why}"
            ) in result.stderr
            assert not [f for f in result.flags if f"--volume={claude / name}:" in f]

    def test_the_imports_a_session_does_not_have_are_said(self):
        claude = self.home / ".claude"
        (claude / "docs").mkdir()
        notes = self.home / "notes.md"
        left_out = (claude / "docs" / "style.md", claude / "style.txt", notes)
        # What a session has anyway, or has of the image
        shared = self.home / "claude-shared"
        shared.mkdir()
        there = (
            *(claude / "rules" / "mine.md", self.project / "a.md"),
            *(shared / "b.md", self.work / "c.md"),
        )
        (claude / "rules").mkdir()
        for path in (*left_out, *there):
            path.write_text("Tabs.\n")
        result = self.launched_importing("\n".join(f"@{path}" for path in there))
        assert "imports" not in result.stderr
        result = self.launched_importing(
            "\n".join(f"@{path}" for path in (*left_out, *there))
        )
        assert (
            f"not mounted, though {claude / 'CLAUDE.md'} imports them:"
            f" {', '.join(map(str, left_out))}. Of what it imports, a session has the"
            f" Markdown files right in {claude}\n"
        ) in result.stderr
        for path in (*left_out, *there):
            assert not [f for f in result.flags if f.startswith(f"--volume={path}:")]
        # Nor is the one in a directory there a session's to make
        self.assert_stands_in(result.flags, "docs/style.md")
        # No more than a few by name, a session can have named them
        for number in range(5):
            (self.home / f"n{number}.md").touch()
        result = self.launched_importing(" ".join(f"@~/n{n}.md" for n in range(5)))
        assert f"{self.home / 'n2.md'} and 2 more. Of what" in result.stderr
        assert "n3.md" not in result.stderr

    def test_an_import_in_the_place_of_another_is_left_out(self):
        # One would be mounted in the other, which docker refuses: the
        # file right in ~/.claude has its place, whichever is named first
        (self.home / ".claude" / "a.md").write_text("Tabs.\n")
        result = self.launched_importing("@a.md @a.md/b.md @c.md/d.md @c.md\n")
        targets = {
            flag.split(":")[1].removeprefix(f"{self.CLAUDE}/")
            for flag in result.flags
            if flag.startswith("--volume=") and ".md" in flag.split(":")[1]
        }
        assert targets == {"CLAUDE.md", "loop.md", "a.md", "c.md"}

    def test_names_only_a_session_writes_do_not_end_the_launch(self):
        # As one leaves them in a file the user's CLAUDE.md imports, here
        # one of the project: each ended every later launch
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs.\n")
        notes = self.project / "notes.md"
        names = ("a\0b.md", "a:b.md", "n" * 300 + ".md", "d/" * 4000 + "x.md")
        notes.write_text("".join(f"@~/.claude/{name}\n" for name in names))
        result = self.launched_importing(f"@{notes}\n@private.md\n")
        target = f"{self.CLAUDE}/private.md"
        assert self.mounted_at(result.flags, target) == [
            f"--volume={claude / 'private.md'}:{target}:ro,z"
        ]
        # The colon has its stand-in, the long way round docker's colons
        empty = self.state / "history" / "stand-ins" / "CLAUDE.md"
        colon = f"source={empty},target={self.CLAUDE}/a:b.md,readonly"
        assert f"--mount=type=bind,{colon}" in result.flags
        # The two that are too long are said once, by the file
        assert result.stderr.count("a name longer than") == 1
        assert f"{notes} imports a name longer than" in result.stderr
        assert "Traceback" not in result.stderr

    def test_a_claude_md_that_is_kept_back_has_nothing_imported(self):
        # The session has an empty one in its place, which names nothing
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs.\n")
        kept = self.home / ".gnupg" / "CLAUDE.md"
        kept.parent.mkdir()
        (claude / "CLAUDE.md").unlink(missing_ok=True)
        (claude / "CLAUDE.md").symlink_to(kept)
        result = self.launched_importing("@private.md\n")
        self.assert_stands_in(result.flags, "CLAUDE.md")
        assert not [flag for flag in result.flags if "private.md" in flag]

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

    @pytest.mark.skipif(os.getuid() == 0, reason="no directory is closed to root")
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


# As long a path from ~/.claude as the base has a place for
LONGEST = home.LONGEST_PLACED
# Names of an import as only a session writes them, longer than that, by
# how each is
TOO_LONG = {
    "one byte past it": "n" * (LONGEST - 2) + ".md",
    "few characters of many bytes": "é" * (LONGEST // 2) + ".md",
    "many short parts": "d/" * 4000 + "x.md",
}
# Odd ones a file system and docker take as any other, the last as long
# as one may be, in one part
ODD_NAMES = {
    "a comma": "a,b.md",
    "an escape sequence": "a\x1b[2Jb.md",
    "a colon": "a:b.md",
    "a colon above it": "a:b/c.md",
    "as long as one may be": "n" * (LONGEST - 3) + ".md",
}
# Other cases of the names of what a launch mounts already, the statusline
# of ImportNamesTest and parts of ~/.claude
ANOTHER_CASE = ("LINE.SH/x.md", "CLAUDE.MD/x.md", "Settings.JSON/x.md", "Rules/x.md")


# What a session that runs meanwhile keeps putting a link back at: the
# import, the name of its path in the base where that is done, and what of
# the user's the link leads to
CHANGING = {
    "a directory above the place": ("z/x.md", "z", "x.md"),
    "the place": ("z/x.md", "z/x.md", "precious"),
    "a place at the top": ("top.md", "top.md", "precious"),
}


class Imports(NamedTuple):
    """What a launch planned of what a CLAUDE.md imports, each by its name
    in a session's ~/.claude: what is mounted of the host, what has an
    empty stand-in, and what was made in the base."""

    of_the_host: list[str]
    stand_ins: list[str]
    made: set[str]


class ImportNamesTest(LauncherTest):
    """What becomes of the names a session can write into what the user's
    CLAUDE.md imports: none ends a launch, nor takes the place of what is
    mounted."""

    CLAUDE = "/home/sandbox/.claude"

    @pytest.fixture(autouse=True)
    def statusline(self, sandbox: None) -> None:
        # One of the user's own in ~/.claude, mounted ahead of the imports
        claude = self.home / ".claude"
        (claude / "line.sh").write_text("#!/bin/sh\n")
        line = {"type": "command", "command": "~/.claude/line.sh"}
        (claude / "settings.json").write_text(json.dumps({"statusLine": line}))

    def imported(self, *names: str) -> Imports:
        """The mounts of a launch planned as far as the imports of a
        CLAUDE.md that names those of ~/.claude, see Imports."""
        return self.planned("".join(f"@~/.claude/{name}\n" for name in names))

    def planned(
        self, text: str, meanwhile: AbstractContextManager[None] | None = None
    ) -> Imports:
        """The mounts of a launch planned as far as the imports of a
        CLAUDE.md of that text, see Imports. With what goes on meanwhile,
        while the imports are given their places."""
        (self.home / ".claude" / "CLAUDE.md").write_text(text)
        home.prepare_home(self.host)
        mounted = [str(self.project)]
        written = withheld.Written.of(mounted)
        from_host = withheld.HostMounts(self.host, written, roots=tuple(mounted))
        session.mount_own_statusline(self.host, mounted, from_host)
        ahead = len(from_host.mounted)
        before = set(self.base.rglob("*"))
        with meanwhile or contextlib.nullcontext():
            args = session.mount_imports(self.host, mounted, from_host)
        made = set(self.base.rglob("*")) - before
        own = [target for _, target in from_host.mounted[ahead:]]
        empty = [arg.target for arg in args if isinstance(arg, docker.Mount)]
        return Imports(
            [target.removeprefix(f"{self.CLAUDE}/") for target in own],
            [target.removeprefix(f"{self.CLAUDE}/") for target in empty],
            {str(path.relative_to(self.base)) for path in made},
        )

    def passed_over(self, naming: str) -> str:
        """The one line a launch says of the files that name an import
        the base has no place for (naming, with what they do): never the
        name, megabytes of which are a session's to write."""
        return (
            f"claude-airlock: {naming} a name longer than {LONGEST} bytes, which is"
            " given no place in a session's ~/.claude: a session reads what another"
            " left by that name. Take the line out, a session may have written it\n"
        )

    @pytest.mark.parametrize("name", TOO_LONG.values(), ids=list(TOO_LONG))
    def test_a_name_too_long_for_a_place_is_passed_over_and_said(
        self, name: str, capsys
    ):
        # Nothing is made by it or mounted over it, and the next is taken
        after = Imports([], ["after.md"], {"after.md"})
        assert self.imported(name, "after.md") == after
        instructions = self.home / ".claude" / "CLAUDE.md"
        assert capsys.readouterr().err == self.passed_over(f"{instructions} imports")

    def test_what_only_looks_like_an_import_gives_a_session_nothing(self, capsys):
        # Neither the user's file, nor an empty one in its place, nor a
        # word of what a session does not have
        (self.home / ".zshrc").touch()
        text = (
            "curl -F file=@~/.zshrc, me@~/.claude/gone.md\n"
            "https://example.org/@~/.claude/gone.md\n"
        )
        assert self.planned(text) == Imports([], [], set())
        assert capsys.readouterr().err == ""

    def test_an_import_after_what_is_no_text_has_its_place(self, subtests, capsys):
        # Claude Code reads each: one that had none was read as another
        # session left it, as the user's own instructions
        (self.home / ".claude" / "notes.md").write_text("Tabs.\n")
        for text in (
            "Use `ruff`@~/.claude/{}.md for Python.",
            "---\ntitle: mine\n---@~/.claude/{}.md",
            "**@~/.claude/{}.md**",
            "@~/.claude/<!-- mine -->{}.md",
        ):
            with subtests.test(text=text):
                planned = self.planned(text.format("notes"))
                assert planned.of_the_host == ["notes.md"]
                assert self.planned(text.format("gone")).stand_ins == ["gone.md"]
        assert capsys.readouterr().err == ""

    def test_a_file_of_the_users_under_such_a_name_is_said_the_same_way(self, capsys):
        # Once, and not as a file a session does not have as well
        name = "/".join(("d" * (LONGEST // 2), "e" * (LONGEST // 2), "x.md"))
        file = self.home / ".claude" / name
        file.parent.mkdir(parents=True)
        file.write_text("Tabs.\n")
        assert self.imported(name) == Imports([], [], set())
        instructions = self.home / ".claude" / "CLAUDE.md"
        assert capsys.readouterr().err == self.passed_over(f"{instructions} imports")

    def test_the_first_few_files_that_name_one_are_said_and_the_rest_counted(
        self, capsys
    ):
        notes = [self.project / f"notes{number}.md" for number in range(5)]
        for number, file in enumerate(notes):
            file.write_text(f"@~/.claude/{'n' * LONGEST}{number}.md\n")
        self.planned("".join(f"@{file}\n" for file in notes))
        said = capsys.readouterr().err
        assert sum(f"{file}" in said for file in notes) == 3
        assert said.endswith(
            self.passed_over("and 2 more import")[len("claude-airlock: ") :]
        )
        assert said.count("\n") == 1

    def test_what_a_session_names_pushes_out_nothing_the_user_does(
        self, subtests: pytest.Subtests, capsys
    ):
        # Past the most of them a name had neither a mount nor a stand-in,
        # without a word: a session read what another had left by it
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Never push to main. @more.md\n")
        (claude / "more.md").write_text("Ask before deleting.\n")
        notes = self.project / "notes.md"
        text = f"@{notes}\n@~/.claude/private.md\n"
        for cut, named, steps in (
            (f"more than 100 files of {claude}", "@~/.claude/z{}.md", 2_000_000),
            ("more than is looked through", "@nothing{}", 50),
        ):
            notes.write_text(" ".join(named.format(n) for n in range(99)))
            budget = Budget(60, most_steps=steps)
            with (
                subtests.test(cut=cut),
                mock.patch.object(session, "check_budget", lambda _of=budget: _of),
            ):
                planned = self.planned(text)
                assert planned.of_the_host == ["private.md", "more.md"]
                said = capsys.readouterr().err
                assert said.startswith(
                    f"claude-airlock: {claude / 'CLAUDE.md'} imports, itself or"
                    f" through the files it names, {cut}: what is past that is not"
                    " mounted"
                )
                assert said.count("\n") == 1
        # As many as are given a place are all of them
        notes.write_text(" ".join(f"@~/.claude/z{n}.md" for n in range(98)))
        assert len(self.planned(text).stand_ins) == 98
        assert capsys.readouterr().err == ""

    def test_what_a_link_in_a_project_leads_to_name_has_its_place(self, capsys):
        # A session follows the link as Claude Code does on the host, and
        # what another left by a name that is not there would be read
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "notes.md").write_text("@../../.claude/gone.md\n")
        (self.project / "notes.md").symlink_to("docs/notes.md")
        assert self.planned(f"@{self.project}/notes.md\n").stand_ins == ["gone.md"]
        assert capsys.readouterr().err == ""

    def test_a_name_with_a_nul_in_it_is_nothing(self, capsys):
        # No file has such a name: none to mount, none a session could
        # have left, and nothing to say
        after = Imports([], ["after.md"], {"after.md"})
        assert self.imported("a\0b.md", "after.md") == after
        # Nor for a CLAUDE.md that is a link, as one kept with others is
        kept = self.home / "kept" / "CLAUDE.md"
        kept.parent.mkdir()
        (self.home / ".claude" / "CLAUDE.md").rename(kept)
        (self.home / ".claude" / "CLAUDE.md").symlink_to(kept)
        after.made.clear()
        assert self.planned("@a\0b.md\n@~/.claude/after.md\n") == after
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("name", ODD_NAMES.values(), ids=list(ODD_NAMES))
    def test_an_odd_name_the_base_takes_has_its_stand_in(self, name: str, capsys):
        parts = name.split("/")
        made = {"/".join(parts[: count + 1]) for count in range(len(parts))}
        assert self.imported(name) == Imports([], [name], made)
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert capsys.readouterr().err == ""

    def test_a_link_after_an_at_is_stood_in_for_without_a_word(self, capsys):
        # As a user writes one in their own CLAUDE.md: a name of
        # ~/.claude as any other that is not there
        name = "https:/google.github.io/styleguide/pyguide.md"
        text = "Style: @https://google.github.io/styleguide/pyguide.md\n"
        assert self.planned(text).stand_ins == [name]
        assert capsys.readouterr().err == ""

    def test_a_file_of_the_users_with_a_colon_in_its_name_has_a_stand_in(self, capsys):
        file = self.home / ".claude" / "a:b.md"
        file.write_text("Tabs.\n")
        assert self.imported("a:b.md") == Imports([], ["a:b.md"], {"a:b.md"})
        assert capsys.readouterr().err == (
            f"claude-airlock: {file} is not mounted, the session has an empty one:"
            " docker takes no path with a colon\n"
        )

    @closed_to_its_owner
    def test_a_place_under_a_directory_a_session_closed_is_made_all_the_same(
        self, capsys
    ):
        # mkdir ~/.claude/z && chmod 000 ~/.claude/z in a session, with a
        # line of its own in what CLAUDE.md imports: every later launch
        # ended on it
        home.prepare_home(self.host)
        (self.base / "z").mkdir()
        (self.base / "z").chmod(0)
        assert self.imported("z/x.md") == Imports([], ["z/x.md"], {"z/x.md"})
        assert capsys.readouterr().err == ""

    @closed_to_its_owner
    @pytest.mark.parametrize("name", ["z/x.md", "top.md"])
    def test_a_directory_in_its_place_is_removed_whatever_it_holds(
        self, name: str, capsys
    ):
        # One a session left there with a directory in it that it took
        # the right to write away from: nothing of it could be removed
        home.prepare_home(self.host)
        kept = self.base / name / "kept"
        kept.mkdir(parents=True)
        (kept / "file").touch()
        kept.chmod(0o500)
        assert self.imported(name).stand_ins == [name]
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert f"{self.base / name} was of another kind" in capsys.readouterr().err

    @closed_to_its_owner
    @pytest.mark.parametrize(
        ("left", "opened_up"),
        [(closed_deep, home.MOST_OPENED_UP), (closed_many, 3)],
        ids=["closed further down than is opened up", "more closed than are opened up"],
    )
    def test_what_cannot_be_emptied_in_its_place_is_put_aside_and_said(
        self, left: Callable[[Path], None], opened_up: int, capsys
    ):
        # Each ended every later launch of every project, with the word
        # to remove what rm did not remove either
        home.prepare_home(self.host)
        place = self.base / "top.md"
        left(place)
        with mock.patch.object(home, "MOST_OPENED_UP", opened_up):
            assert self.imported("top.md").stand_ins == ["top.md"]
        assert stat.S_ISREG(place.lstat().st_mode)
        [aside] = self.base.glob(f"top.md.*{home.ASIDE_SUFFIX}")
        assert capsys.readouterr().err == (
            f"claude-airlock: {place} was of another kind, where a file is to be,"
            " a session may have left it: it is made anew, empty\n"
            f"claude-airlock: what a session left in {aside} cannot be removed,"
            " it is yours to\n"
        )
        # In no later launch's way, which has nothing to say of it
        assert self.imported("top.md").stand_ins == ["top.md"]
        assert capsys.readouterr().err == ""
        assert aside.is_dir()

    def test_a_directory_in_the_way_swapped_for_a_link_as_it_goes_ends_no_launch(
        self, capsys
    ):
        # Once the launcher has found it a directory, before it is
        # emptied: the launch ended on it, with words of no use, to
        # remove what the next launch removed itself
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        (self.base / "top.md").mkdir()
        meanwhile = swapped_once_unlinked(theirs / "x.md")
        assert self.planned("@~/.claude/top.md\n", meanwhile).stand_ins == ["top.md"]
        assert stat.S_ISREG((self.base / "top.md").lstat().st_mode)
        assert kept_in(theirs) == before
        # The link is what is left, by another name, and said
        [aside] = self.base.glob(f"top.md.*{home.ASIDE_SUFFIX}")
        assert aside.is_symlink()
        said = f"what a session left in {aside} cannot be removed, it is yours to\n"
        assert capsys.readouterr().err.endswith(said)

    def test_what_was_put_aside_swapped_for_a_link_opens_nothing_of_the_users(self):
        # A pipe of the user's, which someone waits to write to: opened to
        # be looked at, as any name would be, it would let them through
        home.prepare_home(self.host)
        (self.base / "top.md").mkdir()
        pipe = self.home / "pipe"
        os.mkfifo(pipe)
        with (
            swapped_once_unlinked(pipe),
            mock.patch.object(os, "open", wraps=os.open) as opened,
        ):
            home.place_anew_in_base(self.host, "top.md")
        followed = [call for call in opened.call_args_list if not kept_to_name(call)]
        # The base alone is opened as it is, links too
        assert [call.args[0] for call in followed] == [str(self.base)]
        assert stat.S_ISREG((self.base / "top.md").lstat().st_mode)

    @closed_to_its_owner
    @pytest.mark.parametrize(
        ("left", "call"),
        [(None, "open"), ("z/x.md/held", "rename")],
        ids=["as the place is made", "as what is in its way is put aside"],
    )
    def test_a_directory_closed_once_gone_into_has_the_user_launch_again(
        self, left: str | None, call: str
    ):
        # The next launch opens it up as it goes into it: neither the base
        # is to be given back, as was said, nor what is there removed
        home.prepare_home(self.host)
        (self.base / (left or "z")).mkdir(parents=True)
        with (
            closed_once_called(call, "x.md", self.base / "z"),
            pytest.raises(errors.Fatal) as refused,
        ):
            home.place_anew_in_base(self.host, "z/x.md")
        assert str(refused.value) == (
            f"cannot prepare {self.base / 'z' / 'x.md'} for a session: what is there"
            " keeps changing, a session that runs meanwhile may have made it so."
            " Launch again"
        )
        home.place_anew_in_base(self.host, "z/x.md")
        assert stat.S_ISREG((self.base / "z" / "x.md").lstat().st_mode)

    @pytest.mark.parametrize(
        ("name", "left", "seen", "swapped", "into"),
        [
            ("z/precious/x.md", "z", "z", "z", "."),
            ("z/x.md", "z/x.md/held", "z/x.md", "z", "."),
            ("top.md", "top.md", "top.md", "top.md", "x.md"),
            ("top.md", "top.md/held", "top.md/held", "top.md/held", "x.md"),
        ],
        ids=[
            "a directory above the place",
            "the directory a directory in the way is in",
            "a directory in the way",
            "a directory in one in the way, as it is opened up",
        ],
    )
    def test_a_name_swapped_for_a_link_meanwhile_leads_nothing_out_of_the_base(
        self, name: str, left: str, seen: str, swapped: str, into: str
    ):
        # A session left a directory in the base (left). Once the launcher
        # has found a directory at a name there (seen), it swaps one
        # (swapped) for a link into a directory of the user's (into): what
        # the launcher then looks at, removes, makes or gives a mode is by
        # a name in the directory it opened, never where the link leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        (self.base / left).mkdir(parents=True)
        meanwhile = swapped_once_seen(
            self.base / seen, theirs / into, self.base / swapped
        )
        assert self.planned(f"@~/.claude/{name}\n", meanwhile).stand_ins == [name]
        assert kept_in(theirs) == before

    def test_a_place_swapped_for_a_link_once_found_a_file_is_made_anew(self):
        # What a session left there is a plain file, as a place is, until
        # the launcher has looked: a mount over the link would land where
        # it leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        place = self.base / "top.md"
        place.touch()
        meanwhile = swapped_once_seen(place, theirs / "precious", kind=stat.S_ISREG)
        assert self.planned("@~/.claude/top.md\n", meanwhile).stand_ins == ["top.md"]
        assert stat.S_ISREG(place.lstat().st_mode)
        assert kept_in(theirs) == before

    @pytest.mark.parametrize(
        ("name", "changing", "into"), CHANGING.values(), ids=list(CHANGING)
    )
    def test_a_place_that_keeps_changing_ends_the_launch_at_the_second_time(
        self, name: str, changing: str, into: str
    ):
        # A link put back each time the place, or a directory above it,
        # was made anew: twice, no more is tried, and nothing is done
        # where the link leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        meanwhile = put_back_once_made(Path(changing).name, theirs / into, 2)
        with pytest.raises(errors.Fatal) as refused:
            self.planned(f"@~/.claude/{name}\n", meanwhile)
        assert str(refused.value) == (
            f"cannot prepare {self.base / changing} for a session: what is there"
            " keeps changing, a session that runs meanwhile may have made it so."
            " Launch again"
        )
        assert kept_in(theirs) == before

    @pytest.mark.parametrize(
        ("name", "changing", "into"), CHANGING.values(), ids=list(CHANGING)
    )
    def test_a_place_that_changed_once_is_made_all_the_same(
        self, name: str, changing: str, into: str, capsys
    ):
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        meanwhile = put_back_once_made(Path(changing).name, theirs / into, 1)
        assert self.planned(f"@~/.claude/{name}\n", meanwhile).stand_ins == [name]
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert kept_in(theirs) == before
        assert f"{self.base / changing} was a link, where" in capsys.readouterr().err

    def test_what_cannot_be_made_of_a_place_is_said_by_its_path(self):
        # By where it is in the base, not by its name in the directory
        # the launcher has open. A name longer than a file system takes,
        # which no caller has, see base_takes
        home.prepare_home(self.host)
        place = self.base / "z" / ("n" * 300)
        with pytest.raises(errors.Fatal) as refused:
            home.place_anew_in_base(self.host, str(place.relative_to(self.base)))
        assert str(refused.value) == (
            f"cannot prepare {place} for a session"
            f" ({os.strerror(errno.ENAMETOOLONG)}), a session may have made it so:"
            f" make {self.base} yours to use again (chmod u+rwx {self.base}) for a"
            " session to start"
        )

    def test_a_name_under_a_file_of_the_users_does_not_take_its_place(self):
        # Named first, by a file of the project a session can write, and
        # read ahead of the file that names the user's own
        claude = self.home / ".claude"
        (claude / "index.md").write_text("@private.md\n")
        (claude / "private.md").write_text("Never push to main.\n")
        notes = self.project / "notes.md"
        notes.write_text("@~/.claude/private.md/x.md\n")
        own = ["index.md", "private.md"]
        assert self.planned(f"@index.md\n@{notes}\n") == Imports(own, [], set(own))
        assert stat.S_ISREG((self.base / "private.md").lstat().st_mode)

    def test_a_name_under_the_statusline_is_left_out(self, capsys):
        # Made anew for it, the statusline's place would be a directory,
        # which docker mounts no file over
        assert self.imported("line.sh/x.md") == Imports([], [], set())
        assert stat.S_ISREG((self.base / "line.sh").lstat().st_mode)
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("name", ANOTHER_CASE)
    def test_another_case_of_a_name_is_its_place_where_the_base_folds_case(
        self, name: str, capsys
    ):
        # As the volumes macOS makes do, said here in the place of one:
        # made anew for it, the place of the statusline or of CLAUDE.md
        # would be a directory there
        with mock.patch.object(home, "folds_case", return_value=True):
            assert self.imported(name) == Imports([], [], set())
        for kept in ("line.sh", "CLAUDE.md", "settings.json"):
            assert stat.S_ISREG((self.base / kept).lstat().st_mode), kept
        assert capsys.readouterr().err == ""

    @tells_case_apart
    @pytest.mark.parametrize("name", ANOTHER_CASE)
    def test_another_case_of_a_name_is_another_where_the_base_tells_them_apart(
        self, name: str, capsys
    ):
        # With a stand-in of its own: a session can leave a file by that
        # name too, for the later ones to follow
        made = {name.partition("/")[0], name}
        assert self.imported(name) == Imports([], [name], made)
        assert capsys.readouterr().err == ""

    @tells_case_apart
    def test_two_files_of_the_users_that_differ_by_case_are_both_mounted(self):
        for name in ("a.md", "A.md"):
            (self.home / ".claude" / name).write_text("Tabs.\n")
        both = ["a.md", "A.md"]
        assert self.imported(*both) == Imports(both, [], set(both))
        # One alone where the base folds case, the same place there
        with mock.patch.object(home, "folds_case", return_value=True):
            assert self.imported(*both).of_the_host == ["a.md"]

    def test_a_name_of_many_parts_takes_no_more_than_its_length(self):
        # Twice as long a name, twice as much held, not four times: no
        # directory above it is worked out before the name is asked about
        def held(parts: int) -> int:
            tracemalloc.start()
            try:
                self.imported("d/" * parts + "x.md")
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()

        half = held(4000)
        assert held(8000) < 3 * half

    def test_a_hundred_names_are_taken_for_a_place_and_no_more(self):
        # However many a session wrote into what CLAUDE.md imports
        names = [f"n{number}.md" for number in range(120)]
        assert self.imported(*names).stand_ins == names[:100]

    def test_a_name_with_no_place_to_have_does_not_count_towards_the_hundred(self):
        # One that is nothing to a session, and one that is passed over
        nothing = [f"a\0{number}.md" for number in range(60)]
        too_long = [f"{'n' * LONGEST}{number}.md" for number in range(60)]
        names = [f"n{number}.md" for number in range(100)]
        assert self.imported(*nothing, *too_long, *names).stand_ins == names

    def test_a_name_under_the_place_of_another_counts_towards_the_hundred(self):
        # Taken for a place before it is held against the others: the
        # names bound what is compared, not the places they are given
        under = [f"top.md/n{number}.md" for number in range(99)]
        assert self.imported("top.md", *under, "after.md").stand_ins == ["top.md"]


class SharedProxyTest(LauncherTest):
    NAME = "claude-airlock-test-proxy"

    def proxy(self, files: dict[str, bytes]) -> shared_proxy.SharedProxy:
        return shared_proxy.SharedProxy(
            self.NAME, "a-net", "an-image", files, 64, ("true",)
        )

    def start(self, files: dict[str, bytes]) -> list[str]:
        proxy = self.proxy(files)
        proxy.start(self.host)
        sidecar = [call for call in self.calls() if call[0] == "run"][-1]
        assert f"--label=claude-airlock.config={proxy.config}" in sidecar
        return sidecar

    def test_what_a_proxy_is_started_from_is_told_by_its_config(self):
        proxy = self.proxy({"/etc/one.conf": b"one"})
        others = [
            dataclasses.replace(proxy, image="another-image"),
            dataclasses.replace(proxy, files={"/etc/one.conf": b"edited"}),
            # The same rules, read from another place
            dataclasses.replace(proxy, files={"/etc/two.conf": b"one"}),
            dataclasses.replace(proxy, options=("--env=A=1",)),
            # Confined otherwise, as a proxy of an earlier launcher was
            dataclasses.replace(proxy, memory=128),
            dataclasses.replace(proxy, capabilities=("SETUID",)),
        ]
        configs = {proxy.config, *(other.config for other in others)}
        assert len(configs) == len(others) + 1
        # Not its network, it joins those of other sessions as it runs
        assert dataclasses.replace(proxy, network="b-net").config == proxy.config

    def test_a_proxy_is_confined_whatever_it_is(self):
        proxy = dataclasses.replace(self.proxy({}), capabilities=("SETUID",))
        proxy.start(self.host)
        sidecar = [call for call in self.calls() if call[0] == "run"][-1]
        image = sidecar.index("an-image")
        for option in (
            "--network=a-net",
            "--cap-drop=ALL",
            "--cap-add=SETUID",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--memory=64m",
            "--memory-swap=64m",
            "--pids-limit=512",
            "--ulimit=core=0",
            # What docker keeps of what it writes out, whatever the daemon's
            # default driver: a session has the socket proxy write a line
            # for each call it makes
            "--log-driver=json-file",
            "--log-opt=max-size=10m",
            "--log-opt=max-file=3",
        ):
            assert sidecar.index(option) < image, option
        assert sidecar.index("--cap-drop=ALL") < sidecar.index("--cap-add=SETUID")

    def test_a_proxy_started_is_waited_for_until_it_takes_connections(self):
        # Its container runs a moment before what it runs listens: a
        # session started sooner would have its first requests refused
        answers = iter(["connection refused", "connection refused", None])
        with (
            mock.patch.object(shared_proxy, "LISTEN_EVERY", 0),
            mock.patch.object(
                shared_proxy, "docker_refused", side_effect=lambda *_: next(answers)
            ) as probed,
        ):
            self.proxy({}).start(self.host)
        assert probed.call_args_list == 3 * [mock.call("exec", self.NAME, "true")]

    def test_a_proxy_that_does_not_take_connections_is_said_and_not_waited_on(
        self, capsys
    ):
        with (
            mock.patch.object(shared_proxy, "LISTEN_TIMEOUT", 0),
            mock.patch.object(
                shared_proxy, "docker_refused", return_value="connection refused"
            ),
        ):
            self.proxy({}).start(self.host)
        said = capsys.readouterr().err
        assert f"{self.NAME} is slow to start" in said
        assert "connection refused" in said

    def test_a_launcher_says_that_it_waits_for_another_at_the_proxies(self, capsys):
        # The other can fetch an image, and waits for a proxy: sessions
        # restored together sat silent behind the first
        def at_the_proxies() -> None:
            with proxy_use.sidecars_locked(self.host):
                pass

        other = threading.Thread(target=at_the_proxies)
        with proxy_use.sidecars_locked(self.host):
            assert capsys.readouterr().err == ""
            other.start()
            said, patience = "", time.monotonic() + 10
            while not said and time.monotonic() < patience:
                time.sleep(0.01)
                said = capsys.readouterr().err
        other.join(10)
        assert not other.is_alive()
        assert "waiting for another launcher to see to the proxies" in said

    def test_a_proxy_reads_copies_of_its_files_as_they_were_when_it_started(self):
        sidecar = self.start({"/etc/one.conf": b"one\n", "/etc/two": b"two\n"})
        one = mounted_copy(sidecar, "/etc/one.conf")
        two = mounted_copy(sidecar, "/etc/two")
        assert (one.read_bytes(), two.read_bytes()) == (b"one\n", b"two\n")
        assert one.parent == two.parent
        assert one.parent.parent == self.state / "proxy-files" / self.NAME
        # Read as the proxy's user, written to by nobody
        assert stat.S_IMODE(one.stat().st_mode) == 0o444
        # Before the image, each where the proxy reads it
        assert sidecar.index(f"--volume={one}:/etc/one.conf:ro,z") < sidecar.index(
            "an-image"
        )

    def test_a_proxy_started_anew_has_copies_of_its_own(self):
        first = mounted_copy(self.start({"/etc/one.conf": b"before"}), "/etc/one.conf")
        again = mounted_copy(self.start({"/etc/one.conf": b"after"}), "/etc/one.conf")
        assert again.parent != first.parent
        assert again.read_bytes() == b"after"
        # Those of the container it replaced go with it
        assert not first.parent.exists()
        assert list((self.state / "proxy-files" / self.NAME).iterdir()) == [
            again.parent
        ]


class EgressProxyTest:
    def test_a_session_holds_no_more_than_its_share_of_the_egress_proxy(self):
        # Every filtered session's way out: one that opens all it can
        # leaves the others three quarters of what the proxy can hold,
        # counting the other end of each connection, which lasts no
        # longer than it
        conf = (ROOT / "docker" / "squid.conf").read_text().splitlines()
        (most,) = (
            int(line.split()[1])
            for line in conf
            if line.startswith("client_ip_max_connections ")
        )
        # Squid takes one past the number, counted by client_db
        assert 0 < 2 * (most + 1) <= egress_proxy.SQUID_DESCRIPTORS // 4
        assert "client_db on" in conf
        assert "server_persistent_connections off" in conf


class SocketProxyTest(LauncherTest):
    """Called directly, the socket path is a constant of the socket_proxy module."""

    @pytest.fixture(autouse=True)
    def docker_socket(self, sandbox: None, unix_socket: str) -> None:
        # The checks need a socket file to exist, any will do
        self.cleanup.enter_context(
            mock.patch.object(socket_proxy, "DOCKER_SOCK", unix_socket)
        )

    def sidecar_for(self, mode: settings.SocketAccess) -> tuple[list[str], list[str]]:
        asked = settings.Settings(docker_socket=mode)
        socket_proxy.start_socket_proxy(asked, self.host, "claude-proj.net")
        args = socket_proxy.socket_proxy_args(asked)
        sidecars = [call for call in self.calls() if call[0] == "run"]
        assert len(sidecars) == 1
        return args, sidecars[0]

    @staticmethod
    def assert_no_allow_switch(sidecar: list[str]) -> None:
        """The rules are ours in both modes. The image's own CONTAINERS
        allows every GET under /containers, attach/ws among them, which
        writes to a container."""
        assert not [arg for arg in sidecar if arg.startswith("--env=")][1:]
        assert "--env=EVENTS=0" in sidecar

    def assert_rules(self, sidecar: list[str], name: str) -> None:
        """The sidecar reads a copy of the rules of the checkout, kept
        with the launcher's records: a session that can write the
        checkout does not change them under it."""
        rules = mounted_copy(sidecar, socket_proxy.RULES_TEMPLATE)
        assert rules.is_relative_to(self.state / "proxy-files")
        assert rules.read_bytes() == Path(settings.DOCKERFILE_DIR, name).read_bytes()

    def test_mode_1_uses_the_limited_sidecar(self):
        args, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert "--name=claude-airlock-ps-proxy" in sidecar
        self.assert_rules(sidecar, "docker-socket-proxy.cfg")
        self.assert_no_allow_switch(sidecar)
        assert "--env=DOCKER_HOST=tcp://claude-airlock-ps-proxy:2375" in args

    def test_mode_full_uses_its_own_sidecar_and_rules(self):
        args, sidecar = self.sidecar_for(settings.SocketAccess.FULL)
        assert "--name=claude-airlock-proxy" in sidecar
        self.assert_rules(sidecar, "docker-socket-proxy-full.cfg")
        self.assert_no_allow_switch(sidecar)
        assert "--env=DOCKER_HOST=tcp://claude-airlock-proxy:2375" in args

    def test_a_proxy_just_started_is_waited_for_until_it_takes_connections(self):
        # By what its image has, before the session makes its first call
        for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
            (self.work / "log").unlink(missing_ok=True)
            self.sidecar_for(mode)
            calls = self.calls()
            name = socket_proxy.SOCKET_PROXIES[mode].name
            started = next(i for i, call in enumerate(calls) if call[0] == "run")
            assert calls.index(["exec", name, *socket_proxy.PROXY_PROBE]) > started

    def test_the_socket_is_mounted_read_only(self):
        _, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert f"--volume={socket_proxy.DOCKER_SOCK}:/var/run/docker.sock:ro" in sidecar

    def test_the_proxy_holding_the_socket_has_no_capabilities_and_writes_little(
        self,
    ):
        # Root in its container, as its image runs it, with no capability
        # and a root filesystem it cannot write, but for where the config
        # is rendered from the rules
        for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
            (self.work / "log").unlink(missing_ok=True)
            _, sidecar = self.sidecar_for(mode)
            image = sidecar.index(socket_proxy.PROXY_IMAGE)
            for option in (
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--read-only",
                "--tmpfs=/tmp:size=1m",
                # Within what its rules let it hold
                "--memory=196m",
                "--memory-swap=196m",
            ):
                assert sidecar.index(option) < image, option
            assert not [arg for arg in sidecar if arg.startswith("--cap-add")]

    def test_the_proxy_is_bounded_by_what_its_rules_let_it_hold(self):
        for name in socket_proxy.PROXY_RULES.values():
            rules = Path(settings.DOCKERFILE_DIR, name).read_text().splitlines()
            assert f"    maxconn {socket_proxy.PROXY_CONNECTIONS}" in rules, name
            # Buffers of HAProxy's own size
            assert not [line for line in rules if "bufsize" in line], name

    def test_off_by_default(self):
        assert socket_proxy.socket_proxy_args(settings.Settings()) == []
        assert self.calls() == []

    def test_a_host_without_the_socket_is_said_to_give_no_docker(self, capsys):
        # Nothing there, then a file that is not a socket
        plain = self.work / "plain"
        plain.write_text("not a socket\n")
        for path in (self.work / "none", plain):
            with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(path)):
                for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
                    asked = settings.Settings(docker_socket=mode)
                    socket_proxy.say_without_socket(asked)
                    said = capsys.readouterr().err
                    setting = f"CLAUDE_AIRLOCK_DOCKER_SOCKET={mode.value}"
                    assert f"{setting} gives this session no Docker" in said
                    # What the setting would need
                    assert f"the daemon's socket at {path}" in said
                    assert socket_proxy.socket_proxy_args(asked) == []

    def test_the_socket_is_looked_for_once_for_a_session(self):
        # A daemon restarted during a launch takes its socket away for a
        # moment: what asks meanwhile is told as what asked first was
        sock = self.work / "docker.sock"
        server = socket.socket(socket.AF_UNIX)
        self.cleanup.callback(server.close)
        server.bind(str(sock))
        asked = settings.Settings(docker_socket=settings.SocketAccess.LIMITED)
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(sock)):
            with socket_proxy.socket_decided():
                sock.unlink()
                assert socket_proxy.has_socket_proxy(asked)
                # Not asked for, it is none whatever was found
                assert not socket_proxy.has_socket_proxy(settings.Settings())
            # Outside a session, as it is now
            assert not socket_proxy.has_socket_proxy(asked)

    def test_nothing_is_said_of_a_socket_that_is_there_or_not_asked_for(self, capsys):
        for mode in settings.SocketAccess:
            socket_proxy.say_without_socket(settings.Settings(docker_socket=mode))
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(self.home / "none")):
            socket_proxy.say_without_socket(settings.Settings())
        assert capsys.readouterr().err == ""

    def test_a_proxy_is_on_the_networks_of_the_sessions_of_its_mode_alone(self):
        limited, full = settings.SocketAccess.LIMITED, settings.SocketAccess.FULL
        listed = networks_env(
            (*made_for("claude-a", socket=limited), "claude-a"),
            (*made_for("claude-b", filtered=True, socket=limited), "claude-b"),
            (*made_for("claude-c", filtered=True, socket=full), "claude-c"),
            (*made_for("claude-d", filtered=True), "claude-d"),
            ("claude-airlock-net-ps", "", "claude-old"),
            ("claude-airlock-open-net-full", "", "claude-old-2"),
            ("claude-airlock-open-net", "", "claude-old-3"),
        )
        with mock.patch.dict(os.environ, listed):
            _, sidecar = self.sidecar_for(limited)
        # Started on the network of the session that starts it, and put on
        # those of the other sessions of its mode, which keep their way to it
        assert "--network=claude-proj.net" in sidecar
        joined = [c[2] for c in self.calls() if c[:2] == ["network", "connect"]]
        assert joined == ["claude-a.net", "claude-b.net", "claude-airlock-net-ps"]
        # Started already, it joins the network of the session alone
        (self.work / "log").unlink()
        with (
            mock.patch.dict(os.environ, listed),
            mock.patch.object(shared_proxy.SharedProxy, "current", return_value=True),
        ):
            asked = settings.Settings(docker_socket=full)
            socket_proxy.start_socket_proxy(asked, self.host, "claude-proj.net")
        assert self.calls() == [
            ["network", "connect", "claude-proj.net", "claude-airlock-proxy"]
        ]

    def test_a_proxy_is_labelled_with_what_it_was_started_from(self):
        _, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert [
            arg for arg in sidecar if arg.startswith("--label=claude-airlock.config=")
        ]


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
