"""Sessions started from the dashboard, as --dashboard does it
(host/starter.py): what it takes of who asks, and what it runs for it,
against what stands for the launcher."""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from dashboard_harness import noted_start
from harness import ROOT, LauncherTest

from claude_airlock.dashboard.host import starter
from claude_airlock.files import private_dir
from claude_airlock.paths import project_slug
from claude_airlock.recording.started import STARTED, start_record
from claude_airlock.recording.unix_socket import launcher_socket, launcher_sockets
from claude_airlock.remote import wire
from claude_airlock.remote.wire import NotStarted
from claude_airlock.sandbox.mounts.remembered import Remembered, WrittenDir
from claude_airlock.settings import Settings

PATIENCE = 20.0
PID = 4242
TURNED_ON = (
    "CLAUDE_AIRLOCK_DASHBOARD_URL=https://machine.tailnet.test",
    "CLAUDE_AIRLOCK_DASHBOARD_TERMINAL=1",
    "CLAUDE_AIRLOCK_DASHBOARD_START=1",
)
# Writes down how it was run, then says and ends as it is told next to it
FAKE_LAUNCHER = """import json, os, sys
here = os.path.dirname(sys.argv[0])
with open(os.path.join(here, "ran"), "a") as ran:
    said = {"args": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)}
    ran.write(json.dumps(said) + "\\n")
with open(os.path.join(here, "does")) as does:
    out, err, status = json.load(does)
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(status)
"""


class TurnedOnTest(LauncherTest):
    """With CLAUDE_AIRLOCK_DASHBOARD_START in the config file, in no
    environment of direnv's."""

    @pytest.fixture(autouse=True)
    def turned_on(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        self.write_config(*TURNED_ON)
        for name in ("DIRENV_DIR", "ANTHROPIC_API_KEY", "GH_TOKEN"):
            monkeypatch.delenv(name, raising=False)

    def written_by_a_session(self, directory: str | Path) -> None:
        """A directory a session was given to write, at an earlier launch
        or by one that runs."""
        given = WrittenDir.given(str(directory))
        Remembered(written=(given,)).save(self.host)


class StarterTest(TurnedOnTest):
    @pytest.fixture(autouse=True)
    def listening(self, turned_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
        noted_start(self, "claude-proj")
        self.slug = project_slug(str(self.project))
        self.kept = self.work / "launcher"
        self.kept.mkdir()
        launcher = self.kept / "claude-airlock"
        launcher.write_text(FAKE_LAUNCHER)
        self.does(out="proj-2\n")
        monkeypatch.setattr(sys, "argv", [str(launcher), "--dashboard"])
        # The sessions that run in tmux, as their servers answer
        self.held = 0
        self.launchers: dict[str, int] = {"proj-2": PID}
        monkeypatch.setattr(starter, "held_count", lambda host: self.held)
        monkeypatch.setattr(
            starter, "launcher_in", lambda host, name: self.launchers.get(name)
        )
        # Where the launcher that is started shows its terminal
        terminals = private_dir(self.host.state.terminals_dir)
        self.door = Path(launcher_socket(terminals, PID))
        self.door.touch()
        self.starter = starter.Starter(self.host)
        self.cleanup.callback(self.starter.close)

    def does(self, out: str = "", err: str = "", status: int = 0) -> None:
        """What the launcher says and ends with from now on."""
        (self.kept / "does").write_text(json.dumps([out, err, status]))

    def ran(self) -> list[dict]:
        path = self.kept / "ran"
        lines = path.read_text().splitlines() if path.exists() else []
        return [json.loads(line) for line in lines]

    def answered(self, line: bytes) -> bytes:
        """What is answered a line that asks for something."""
        path = launcher_socket(self.host.state.starters_dir, os.getpid())
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as asker:
            asker.settimeout(PATIENCE)
            asker.connect(path)
            asker.sendall(line)
            with asker.makefile("rb") as lines:
                return lines.readline()

    def started(self, project: str) -> int:
        return wire.start_answered(self.answered(wire.start(project)))

    def refused(self, project: str) -> str:
        with pytest.raises(NotStarted) as problem:
            self.started(project)
        return str(problem.value)

    def test_a_session_is_started_in_the_project_that_is_asked_for(self):
        assert self.started(self.slug) == PID
        (ran,) = self.ran()
        # By its path, not as where it is run: see the link put there below
        assert ran["args"] == [f"--detach={self.project}"]
        assert ran["cwd"] == "/"

    def test_it_is_given_the_environment_but_no_setting_nor_terminal_of_it(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        kept_back = {
            "CLAUDE_AIRLOCK_NET_FILTER",
            "CLAUDE_BUFFER_NAME",
            "INSIDE_EMACS",
            "TMUX",
            "TMUX_PANE",
        }
        for name in ("EDITOR", *kept_back):
            monkeypatch.setenv(name, "0")
        self.started(self.slug)
        given = self.ran()[0]["env"]
        assert given["EDITOR"] == "0"
        assert given["PATH"] == os.environ["PATH"]
        assert not kept_back & set(given)
        assert not [name for name in given if name.startswith("CLAUDE_AIRLOCK_")]

    def noted(self, **said: object) -> None:
        """A later session of the project, as its launcher noted it."""
        record = start_record(self.host)
        record.add(str(self.project), "claude-proj", did=STARTED, **said)

    def test_what_the_environment_held_the_last_session_to_holds_this_one(self):
        # A .envrc of the project, which nothing loads here
        held_to = ["CLAUDE_AIRLOCK_NET_FILTER=1", "CLAUDE_AIRLOCK_SHADOW=*.pem:a=b"]
        self.noted(tightened=held_to)
        self.started(self.slug)
        given = self.ran()[0]["env"]
        assert given["CLAUDE_AIRLOCK_NET_FILTER"] == "1"
        assert given["CLAUDE_AIRLOCK_SHADOW"] == "*.pem:a=b"
        # Not what the config file holds it to by now, nor of an earlier one
        self.write_config(*TURNED_ON, "CLAUDE_AIRLOCK_NET_FILTER=1")
        self.started(self.slug)
        assert "CLAUDE_AIRLOCK_NET_FILTER" not in self.ran()[1]["env"]
        self.noted(tightened=[])
        self.started(self.slug)
        assert "CLAUDE_AIRLOCK_SHADOW" not in self.ran()[2]["env"]

    def test_where_that_is_not_known_none_is_started(self):
        self.noted(left_out=["plugins", "tightened"])
        assert "too long to be noted" in self.refused(self.slug)
        assert self.ran() == []

    def test_none_is_started_once_a_session_could_write_the_launcher(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        launcher = sys.argv[0]
        (self.home / "bin").mkdir()
        link = self.home / "bin" / "claude-airlock"
        link.symlink_to(self.kept / "claude-airlock")
        python = self.home / "python"
        python.mkdir()
        for what, given in (
            (launcher, ROOT),
            (launcher, ROOT / "docker"),
            (launcher, self.kept),
            # The link it is started by, in a repository of dotfiles say
            (str(link), link.parent),
        ):
            monkeypatch.setattr(sys, "argv", [what, "--dashboard"])
            self.written_by_a_session(given)
            assert "from a clone that no session is given" in self.refused(self.slug)
        # And the Python it runs on, that of a project's .venv
        monkeypatch.setattr(sys, "argv", [launcher, "--dashboard"])
        self.written_by_a_session(python)
        for of_python in ("prefix", "base_prefix"):
            with monkeypatch.context() as patched:
                patched.setattr(sys, of_python, str(python))
                assert f"{python}: it leads to" in self.refused(self.slug)
        assert self.ran() == []
        self.written_by_a_session(self.project)
        assert self.started(self.slug) == PID

    def test_none_is_started_in_the_project_that_holds_the_launcher(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Whatever is remembered: its own session could write it
        monkeypatch.setattr(starter, "reaches_launcher", lambda given: any(given))
        assert "could have changed claude-airlock itself" in self.refused(self.slug)

    def test_none_is_started_with_the_environment_of_a_project(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("DIRENV_DIR", "-/srv/other")
        said = self.refused(self.slug)
        assert "the environment direnv made for /srv/other" in said
        assert self.ran() == []

    def test_none_is_started_once_it_is_turned_off_or_cannot_be_told(self):
        self.write_config(*TURNED_ON[:-1])
        assert self.refused(self.slug) == "CLAUDE_AIRLOCK_DASHBOARD_START is off now"
        self.write_config("CLAUDE_AIRLOCK_NETFILTER=1")
        assert "CLAUDE_AIRLOCK_NETFILTER" in self.refused(self.slug)
        assert self.ran() == []

    def test_why_the_launcher_refused_is_told_not_what_it_warned_of(self):
        warned = "claude-airlock: no agent ran on the host\n"
        why = "claude-airlock: refusing to mount /x:\n  it is a link\n"
        self.does(err=warned + why, status=1)
        assert self.refused(self.slug) == "refusing to mount /x: it is a link"
        self.does(status=1)
        assert "nor say why" in self.refused(self.slug)

    @pytest.mark.parametrize("asked", ["proj", "/etc", "../proj", "--shell"])
    def test_no_project_is_taken_but_by_the_name_of_its_records(self, asked: str):
        assert "no session ran in this project" in self.refused(asked)
        assert self.refused(str(self.project))
        assert self.ran() == []

    def test_no_more_are_started_than_the_most_in_tmux(self):
        self.held = starter.MOST_HELD
        assert "end one" in self.refused(self.slug)
        assert self.ran() == []
        self.held -= 1
        assert self.started(self.slug) == PID

    def test_a_session_over_at_once_is_told(self):
        self.launchers = {}
        assert "over as soon as" in self.refused(self.slug)

    def test_it_is_told_once_its_terminal_is_shown(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.door.unlink()
        slept: list[float] = []

        def shown_later(seconds: float) -> None:
            slept.append(seconds)
            if len(slept) == 3:
                self.door.touch()

        monkeypatch.setattr(
            starter, "time", SimpleNamespace(sleep=shown_later, monotonic=lambda: 0.0)
        )
        assert self.started(self.slug) == PID
        assert len(slept) == 3

    def test_one_whose_terminal_is_not_shown_is_told_with_how_to_reach_it(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.door.unlink()
        monkeypatch.setattr(starter, "SHOWING_SECONDS", 0.0)
        assert "claude-airlock --attach proj-2 shows it" in self.refused(self.slug)

    def test_a_launcher_that_takes_too_long_is_let_go_of(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(starter, "STARTING_SECONDS", 0.0)
        assert "took too long" in self.refused(self.slug)

    @pytest.mark.parametrize(
        "line",
        [
            b"\n",
            b"--shell\n",
            b'{"start": ["proj"]}\n',
            b'{"start": ""}\n',
            b'{"type": "keys", "text": "a"}\n',
            b"x" * (wire.MOST_START + 1),
        ],
    )
    def test_who_asks_for_anything_else_starts_nothing(self, line: bytes):
        with pytest.raises(NotStarted):
            wire.start_answered(self.answered(line))
        assert self.ran() == []
        # And the next is answered still
        assert self.started(self.slug) == PID

    @pytest.mark.parametrize("problem", [RuntimeError("odd"), OSError("odd")])
    def test_one_that_fails_is_told_and_said_and_the_next_is_answered(
        self,
        problem: Exception,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ):
        def fails(top: str) -> list:
            raise problem

        with monkeypatch.context() as patched:
            patched.setattr(starter, "known_projects", fails)
            why = f"{type(problem).__name__}: odd"
            assert self.refused(self.slug) == f"the launcher failed, {why}"
        assert f"was not started, {why}" in capsys.readouterr().err
        assert self.started(self.slug) == PID

    def test_none_is_started_for_a_page_that_is_gone(self):
        # Asked while another was started, for longer than it waited
        path = launcher_socket(self.host.state.starters_dir, os.getpid())
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as first,
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as gone,
        ):
            first.settimeout(PATIENCE)
            first.connect(path)
            gone.connect(path)
            gone.sendall(wire.start(self.slug))
            gone.close()
            first.sendall(wire.start(self.slug))
            with first.makefile("rb") as lines:
                assert wire.start_answered(lines.readline()) == PID
        assert self.started(self.slug) == PID
        assert len(self.ran()) == 2

    def test_the_socket_is_the_users_alone_and_goes_with_the_command(self):
        directory = self.host.state.starters_dir
        (path,) = launcher_sockets(directory)
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
        self.starter.close()
        assert launcher_sockets(directory) == []


class SessionsStartedTest(TurnedOnTest):
    """When --dashboard listens for the sessions it is to start."""

    ON = Settings(dashboard_start=True)

    @pytest.fixture(autouse=True)
    def with_tmux(self, turned_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
        # As the launcher found it, see programs.py
        monkeypatch.setattr(starter, "found", "/usr/bin/{}".format)

    def listening(self) -> list[str]:
        return launcher_sockets(self.host.state.starters_dir)

    def test_for_as_long_as_it_runs_where_turned_on(self):
        with starter.sessions_started(self.ON, self.host, "linux"):
            assert len(self.listening()) == 1
        assert self.listening() == []

    def test_never_otherwise(self, capsys: pytest.CaptureFixture[str]):
        with starter.sessions_started(Settings(), self.host, "linux"):
            assert self.listening() == []
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize(
        ("platform", "there", "why"),
        [
            ("darwin", True, "CLAUDE_AIRLOCK_DASHBOARD_START=1 works on Linux alone"),
            ("linux", False, "tmux is not on PATH"),
        ],
    )
    def test_where_it_cannot_the_dashboard_runs_and_that_is_said(
        self,
        platform: str,
        there: bool,
        why: str,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ):
        if not there:
            monkeypatch.setattr(starter, "found", lambda name: None)
        with starter.sessions_started(self.ON, self.host, platform):
            assert self.listening() == []
        assert f"the dashboard starts no session: {why}" in capsys.readouterr().err

    def test_what_each_session_is_passed_of_its_environment_is_said(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ):
        with starter.sessions_started(self.ON, self.host, "linux"):
            assert capsys.readouterr().err == ""
        monkeypatch.setenv("GH_TOKEN", "of-the-terminal")
        # Of the config file's, not of this environment's
        monkeypatch.setenv("CLAUDE_AIRLOCK_PASS_ENV", "OTHER")
        monkeypatch.setenv("OTHER", "x")
        with starter.sessions_started(self.ON, self.host, "linux"):
            pass
        said = capsys.readouterr().err
        assert "in any project, is passed GH_TOKEN of this terminal" in said
        assert "of-the-terminal" not in said

    def test_why_none_would_be_started_is_said_first_and_to_who_asks(
        self, capsys: pytest.CaptureFixture[str]
    ):
        self.written_by_a_session(ROOT)
        with starter.sessions_started(self.ON, self.host, "linux"):
            assert len(self.listening()) == 1
        said = capsys.readouterr().err
        assert "the dashboard starts no session: a session could have" in said

    def test_a_socket_that_cannot_be_made_is_said(
        self, capsys: pytest.CaptureFixture[str]
    ):
        Path(self.host.state.top).mkdir(parents=True)
        Path(self.host.state.starters_dir).touch()
        with starter.sessions_started(self.ON, self.host, "linux"):
            pass
        assert "the launcher cannot listen for it" in capsys.readouterr().err
