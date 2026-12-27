"""A session in a tmux of its own, with CLAUDE_AIRLOCK_TMUX or --detach,
and --attach, which reaches it from another terminal. Against a fake tmux, which says
what it was given and runs the launcher in its window as tmux does."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import stat
import sys
import time
from pathlib import Path

import pytest
from harness import FOLDS_CASE, LAUNCH, LAUNCHER, LauncherTest, Result, Terminal

from claude_airlock import tmux
from claude_airlock.action import Action
from claude_airlock.sandbox.mounts.withheld import kept_out
from claude_airlock.settings import Host

PATIENCE = 30.0
# Says what it was given, with what it was told of a tmux it would run
# in, and answers list-sessions with FAKE_TMUX_PROJECTS, the project of
# each session by name, as tmux writes to a client: one it does not take
# for UTF-8, without -u, has all that is not printable ASCII as _, the
# tabs among it. With FAKE_TMUX_RUN, runs the command of a new session
# as tmux does, under it: its parent, with TMUX saying so, and each
# argument that ends with a backslash and a semicolon ending with the
# semicolon alone
FAKE_TMUX = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_TMUX_LOG"], "a") as log:
    told = {{name: os.environ.get(name) for name in ("TMUX", "TMUX_PANE")}}
    log.write(json.dumps({{"args": args, "cwd": os.getcwd(), **told}}) + "\\n")
socket = args[args.index("-S") + 1]
name = os.path.basename(socket)
if "new-session" in args and os.environ.get("FAKE_TMUX_RUN"):
    command = [
        arg[:-2] + ";" if arg.endswith("\\\\;") else arg
        for arg in args[args.index("--") + 1:]
    ]
    env = {{**os.environ, "TMUX": f"{{socket}},{{os.getpid()}},0", "TMUX_PANE": "%0"}}
    sys.exit(subprocess.run(command, env=env).returncode)
if "list-sessions" in args:
    projects = json.loads(os.environ.get("FAKE_TMUX_PROJECTS", "{{}}"))
    if name not in projects:
        sys.exit(1)
    said = f"{{name}}\\t1\\t1764600000\\t{{projects[name]}}"
    named = ("LC_ALL", "LC_CTYPE", "LANG")
    locale = next((os.environ[n] for n in named if os.environ.get(n)), "")
    utf8 = "UTF-8" in locale.upper() or "UTF8" in locale.upper()
    if not utf8 and "-u" not in args[: args.index("list-sessions")]:
        said = "".join(c if " " <= c <= "~" else "_" for c in said)
    print(said)
if "list-panes" in args:
    print("4242\\n4343")
"""
SAYS_DONE = "Enter closes this window"
# A script that runs the launcher at its terminal, and writes how it ended
SHELL = "/bin/sh"
ENDED = '"$@"; echo "launcher ended with $?"'


class TmuxTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def tmux_made(self, sandbox: None) -> None:
        self.fake = self.work / "bin" / "tmux"
        self.fake.write_text(FAKE_TMUX)
        self.fake.chmod(0o755)
        self.log = self.work / "tmux-log"
        self.sockets = self.state / "tmux"

    def tmux_calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def environment(self, **env: str) -> dict[str, str]:
        """The environment of a launch, as launch gives it."""
        return {
            **self.fake_docker_env(),
            "HOME": str(self.home),
            "TERM": "xterm",
            "FAKE_TMUX_LOG": str(self.log),
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_PROC_LOG": "0",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            "CLAUDE_AIRLOCK_TMUX": "1",
            **FOLDS_CASE,
            **env,
        }

    def at_a_terminal(
        self, *args: str, enter: bool = False, scripted: bool = False, **env: str
    ) -> str:
        """Run the launcher at a terminal until it ends, with Enter pressed
        once it says it is done when asked, and its exit status written
        after it when it is run as a script runs it (see ENDED). What it
        wrote."""
        launch = [*LAUNCH, *args]
        command = [SHELL, "-c", ENDED, "sh", *launch] if scripted else launch
        environment = self.environment(**env)
        running = Terminal(command, environment, PATIENCE, self.project)
        with contextlib.closing(running) as terminal:
            if enter:
                terminal.read_until(SAYS_DONE)
                terminal.type("\r")
            terminal.read_to_the_end()
            return terminal.text

    def launched(self, *args: str, **env: str) -> Result:
        """Run the launcher without a terminal, as launch does."""
        return self.launch(*args, **{**self.environment(), **env})

    def listening(self, name: str) -> socket.socket:
        """A server at the socket of a session of that name."""
        self.sockets.mkdir(parents=True, exist_ok=True, mode=0o700)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.cleanup.callback(server.close)
        server.bind(str(self.sockets / name))
        server.listen(8)
        return server

    def gone(self, name: str) -> None:
        """The socket a server that is gone leaves: there, with nothing
        listening at it. A file that is no socket would not do, macOS
        refuses to connect to one with ENOTSOCK, which is taken for a
        server that cannot be told."""
        self.sockets.mkdir(parents=True, exist_ok=True, mode=0o700)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(self.sockets / name))

    def runs(self) -> list[list[str]]:
        return [call for call in self.calls() if call[0] == "run"]


class RunInTmuxTest(TmuxTest):
    def test_a_session_runs_in_a_tmux_of_its_own(self):
        said = self.at_a_terminal("hello there", TMUX="/elsewhere/default,1,0")
        (call,) = self.tmux_calls()
        socket_path = str(self.sockets / "proj")
        assert call["args"][:4] == ["-S", socket_path, "-f", os.devnull]
        # As little of tmux to show as can be, and its prefix is Ctrl-a
        made = call["args"].index("new-session")
        assert call["args"][4:made] == [
            *("start-server", ";", "set-option", "-g", "status", "off", ";"),
            *("set-option", "-s", "escape-time", "10", ";"),
            *("set-option", "-g", "history-limit", "50000", ";"),
            *("set-option", "-g", "prefix", "C-a", ";"),
            *("unbind-key", "C-b", ";", "bind-key", "C-a", "send-prefix", ";"),
        ]
        assert call["args"][made : made + 3] == ["new-session", "-s", "proj"]
        # The launcher again, as it was started, with its arguments
        command = call["args"][call["args"].index("--") + 1 :]
        assert command[0] == sys.executable
        assert command[-2:] == [str(LAUNCHER), "hello there"]
        assert "-I" in command
        # Not under the tmux it was started in, which tmux refuses
        assert call["TMUX"] is None
        assert call["TMUX_PANE"] is None
        # Its sockets are the user's alone
        assert stat.S_IMODE(self.sockets.stat().st_mode) == 0o700
        # The session itself is the launcher's in the window to run
        assert self.runs() == [], said

    def test_the_launcher_in_its_window_runs_the_session_and_waits_to_be_read(self):
        said = self.at_a_terminal(
            "hello", enter=True, FAKE_TMUX_RUN="1", FAKE_SESSION="echo in-session"
        )
        assert "in-session" in said
        assert said.rindex(SAYS_DONE) > said.index("in-session")
        # tmux once, never again from its window
        assert len(self.tmux_calls()) == 1
        (run,) = self.runs()
        assert run[-1] == "hello"

    def test_how_the_session_ended_is_said_in_the_window(self):
        said = self.at_a_terminal(enter=True, FAKE_TMUX_RUN="1", FAKE_SESSION="exit 3")
        assert f"done with status 3, {SAYS_DONE}" in said

    def test_a_name_a_server_answers_at_is_passed_over(self):
        self.listening("proj")
        self.gone("proj-2")
        self.at_a_terminal()
        (call,) = self.tmux_calls()
        assert call["args"][:2] == ["-S", str(self.sockets / "proj-2")]
        made = call["args"].index("new-session")
        assert call["args"][made : made + 3] == ["new-session", "-s", "proj-2"]

    def test_what_ends_as_a_command_of_tmux_does_is_passed_on_as_it_is(self):
        typed = ["fix it;", ";", "x\\;", "a;b", ""]
        self.at_a_terminal(*typed, enter=True, FAKE_TMUX_RUN="1")
        (call,) = self.tmux_calls()
        written = call["args"][-len(typed) :]
        assert written == ["fix it\\;", "\\;", "x\\\\;", "a;b", ""]
        (run,) = self.runs()
        assert run[-len(typed) :] == typed

    def test_the_name_is_what_tmux_takes_as_it_is(self):
        host = Host(str(self.home), "/x/my.proj #{pid}", "/c", "/s")
        assert tmux._session_name(host, {}) == "my-proj-pid"
        buffer = {"CLAUDE_BUFFER_NAME": "*claude:/x/:main:2*"}
        assert tmux._session_name(host, buffer) == "my-proj-pid-2"
        nameless = Host(str(self.home), "/x/...", "/c", "/s")
        assert tmux._session_name(nameless, {}) == tmux.UNNAMED
        long = Host(str(self.home), "/x/" + "a" * 40 + "-b", "/c", "/s")
        assert tmux._session_name(long, {}) == "a" * tmux.LONGEST_NAME

    def test_its_tmux_conf_is_read_after_what_the_launcher_tells_tmux(self):
        config = self.home / ".config" / "claude-airlock" / "tmux.conf"
        config.parent.mkdir(parents=True)
        config.write_text("set -g status on\n")
        self.at_a_terminal()
        (call,) = self.tmux_calls()
        # Nothing as it starts, then what QUIET says, then tmux.conf,
        # which can change any of it, before the session is made
        assert call["args"][2:5] == ["-f", os.devnull, "start-server"]
        made = call["args"].index("new-session")
        told = call["args"][4:made]
        assert told[-3:] == ["source-file", str(config), ";"]
        assert told.index("status") < told.index("source-file")

    def test_a_tmux_conf_a_session_can_write_is_refused(self):
        # A link into the project, of a session that ran there
        assert self.launch().status == 0
        planted = self.project / "tmux.conf"
        planted.write_text("run-shell 'touch /tmp/owned'\n")
        config = self.home / ".config" / "claude-airlock" / "tmux.conf"
        config.parent.mkdir(parents=True)
        config.symlink_to(planted)
        said = self.at_a_terminal()
        assert f"refusing to read {config}" in said
        assert self.tmux_calls() == []

    def test_without_a_terminal_the_session_runs_without_tmux(self):
        result = self.launched("-p", "hello")
        assert result.status == 0, result.stderr
        assert self.tmux_calls() == []
        assert len(self.runs()) == 1

    @pytest.mark.parametrize(
        "args",
        [
            ("-p", "hello"),
            ("--version",),
            ("mcp", "list"),
            ("--input-format", "stream-json"),
        ],
    )
    def test_claude_without_a_conversation_runs_without_tmux(self, args):
        said = self.at_a_terminal(*args)
        assert self.tmux_calls() == []
        assert SAYS_DONE not in said
        assert len(self.runs()) == 1

    @pytest.mark.parametrize(
        "args", [("-c", "make test"), ("run.sh", "--fast"), ("-l",)]
    )
    def test_bash_given_arguments_runs_without_tmux_and_ends_as_it_did(self, args):
        # As claude-airlock --shell -c 'make test' && git push reads it:
        # tmux would end with 0, whatever bash ended with
        said = self.at_a_terminal(
            "--shell", *args, scripted=True, FAKE_SESSION="exit 3"
        )
        assert self.tmux_calls() == []
        assert "launcher ended with 3" in said
        assert SAYS_DONE not in said
        (run,) = self.runs()
        assert "--entrypoint=bash" in run
        assert run[-len(args) :] == list(args)

    def test_bash_without_arguments_runs_in_tmux(self):
        self.at_a_terminal("--shell")
        (call,) = self.tmux_calls()
        assert call["args"][-2:] == [str(LAUNCHER), "--shell"]
        assert self.runs() == []

    def test_at_a_terminal_tmux_cannot_run_at_it_is_said(self):
        said = self.at_a_terminal(TERM="dumb")
        assert "CLAUDE_AIRLOCK_TMUX=1, but tmux cannot run at this terminal" in said
        assert self.tmux_calls() == []
        assert len(self.runs()) == 1

    def test_without_tmux_the_launch_is_refused(self):
        self.fake.unlink()
        # The fake docker's directory alone: no tmux of the machine's
        said = self.at_a_terminal(PATH=str(self.work / "bin"))
        assert "tmux is not on PATH, CLAUDE_AIRLOCK_TMUX=1 runs" in said
        assert self.runs() == []

    def test_what_runs_no_session_is_not_run_in_tmux(self):
        self.at_a_terminal("--dockerfile")
        assert self.tmux_calls() == []

    def test_off_it_is_not_run_in_tmux(self):
        self.at_a_terminal(CLAUDE_AIRLOCK_TMUX="0")
        assert self.tmux_calls() == []
        assert len(self.runs()) == 1


class DetachTest(TmuxTest):
    """--detach, a session started in tmux and left there, by a launcher
    without a terminal, whatever CLAUDE_AIRLOCK_TMUX says."""

    def detached(self, *args: str, **env: str) -> Result:
        return self.launched("--detach", *args, CLAUDE_AIRLOCK_TMUX="0", **env)

    def test_it_is_started_with_no_terminal_attached_and_named(self):
        result = self.detached("hello there", TMUX="/elsewhere/default,1,0")
        assert result.status == 0, result.stderr
        assert result.stdout == "proj\n"
        assert "claude-airlock --attach proj shows it" in result.stderr
        (call,) = self.tmux_calls()
        assert call["args"][:2] == ["-S", str(self.sockets / "proj")]
        made = call["args"].index("new-session")
        assert call["args"][made : made + 4] == ["new-session", "-d", "-s", "proj"]
        # The launcher again, with its arguments
        assert call["args"][-3:] == [str(LAUNCHER), "--detach", "hello there"]
        assert call["TMUX"] is None
        # Which the window is to run
        assert self.runs() == []

    def test_it_is_started_in_the_project_that_is_named(self):
        other = self.home / "other proj;"
        other.mkdir()
        shown = f"--detach=~/{other.name}"
        result = self.launched(shown, "hello", CLAUDE_AIRLOCK_TMUX="0")
        assert result.stdout == "other-proj\n", result.stderr
        # Told the launcher of the window too, which is not left to find it
        # by where tmux runs it
        (call,) = self.tmux_calls()
        assert call["args"][-2:] == [shown[:-1] + "\\;", "hello"]
        assert call["cwd"] == str(other)

    def test_a_link_put_in_the_place_of_the_project_is_not_followed(self):
        # By a session of the directory above it: to the user's keys, which
        # the working directory would be, told by no link
        above = self.home / "all"
        (above / "proj").mkdir(parents=True)
        self.launched(f"--detach={above}", CLAUDE_AIRLOCK_TMUX="0")
        secrets = self.home / "secrets"
        secrets.mkdir()
        (above / "proj").rmdir()
        (above / "proj").symlink_to(secrets)
        result = self.launched(f"--detach={above}/proj", CLAUDE_AIRLOCK_TMUX="0")
        assert result.status == 1
        assert f"refusing to mount {above}/proj: it is, or goes" in result.stderr
        assert len(self.tmux_calls()) == 1

    def test_a_project_not_there_or_not_named_whole_is_refused(self):
        for named, why in (
            (f"{self.home}/gone", f"{self.home}/gone: No such file or directory"),
            ("proj", "name the project by its whole path, or from ~, got: proj"),
            ("", "--detach= requires a path"),
        ):
            result = self.launched(f"--detach={named}", CLAUDE_AIRLOCK_TMUX="0")
            assert result.status == 1
            assert why in result.stderr
        assert self.tmux_calls() == []

    def test_the_launcher_in_its_window_runs_the_session(self):
        said = self.at_a_terminal(
            "--detach", "hello", FAKE_TMUX_RUN="1", CLAUDE_AIRLOCK_TMUX="0"
        )
        assert len(self.tmux_calls()) == 1, said
        (run,) = self.runs()
        assert run[-1] == "hello"

    def test_one_typed_in_a_tmux_of_the_launchers_starts_another(self):
        # Under a shell of its window, not as what the window runs
        server = str(self.sockets / "proj")
        self.listening("proj")
        result = self.detached(TMUX=f"{server},{os.getpid() + 1},0", TMUX_PANE="%1")
        assert result.stdout == "proj-2\n", result.stderr

    @pytest.mark.parametrize(
        "args",
        [
            ("-p", "hello"),
            ("mcp", "list"),
            ("--rebuild",),
            ("--attach",),
            ("--dashboard",),
        ],
    )
    def test_what_is_no_session_to_come_back_to_is_refused(self, args):
        result = self.detached(*args)
        assert result.status == 1
        assert "--detach starts a session to come back to" in result.stderr
        assert self.tmux_calls() == self.calls() == []

    def test_after_shell_it_is_an_argument_of_bash(self):
        result = self.launched("--shell", "--detach", CLAUDE_AIRLOCK_TMUX="0")
        assert result.status == 0, result.stderr
        assert self.tmux_calls() == []
        assert self.runs()[0][-1] == "--detach"

    def test_bash_is_started_so_when_it_is_asked_for_first(self):
        result = self.detached("--shell")
        assert result.status == 0, result.stderr
        assert self.tmux_calls()[0]["args"][-2:] == ["--detach", "--shell"]

    def test_what_refuses_a_session_refuses_it_before_tmux(self):
        result = self.detached("--add-dir", "/")
        assert result.status == 1
        assert self.tmux_calls() == []

    def test_a_tmux_that_does_not_start_it_is_told(self):
        self.fake.write_text("#!/bin/sh\necho no server >&2\nexit 1\n")
        result = self.detached()
        assert result.status == 1
        assert "tmux did not start the session: no server" in result.stderr
        self.fake.unlink()
        # The fake docker's directory alone: no tmux of the machine's
        result = self.detached(PATH=str(self.work / "bin"))
        assert "tmux is not on PATH, --detach runs a session in it" in result.stderr

    def test_the_launcher_of_a_session_is_what_its_first_pane_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("FAKE_TMUX_LOG", str(self.log))
        assert tmux.launcher_in(self.host, "proj") is None
        monkeypatch.setattr(tmux, "found", lambda name: str(self.fake))
        assert tmux.launcher_in(self.host, "proj") == 4242
        assert "=proj" in self.tmux_calls()[0]["args"]
        self.fake.write_text("#!/bin/sh\nexit 1\n")
        assert tmux.launcher_in(self.host, "proj") is None

    def test_the_sessions_that_run_are_counted_by_what_answers(self):
        assert tmux.held_count(self.host) == 0
        self.listening("proj")
        self.listening("proj-2")
        self.gone("other")
        assert tmux.held_count(self.host) == 2


class AttachTest(TmuxTest):
    def attached(self, *args: str, **projects: str) -> Result:
        """--attach, with the sessions of a project each by name."""
        env = {"FAKE_TMUX_PROJECTS": json.dumps(projects)}
        return self.launched("--attach", *args, **env)

    def attached_to(self, result: Result) -> str:
        """The session the last call of tmux attached to."""
        assert result.status == 0, result.stderr
        args = self.tmux_calls()[-1]["args"]
        assert args[2:5] == ["-f", os.devnull, "attach-session"]
        assert args[5] == "-t"
        assert args[1] == str(self.sockets / args[6].removeprefix("="))
        return args[6]

    def test_the_one_session_is_attached_to(self):
        self.listening("other")
        result = self.attached(other="/elsewhere")
        assert self.attached_to(result) == "=other"

    def test_the_session_of_this_project_comes_first(self):
        self.listening("other")
        self.listening("proj")
        result = self.attached(other="/elsewhere", proj=str(self.project))
        assert self.attached_to(result) == "=proj"

    def test_a_session_is_found_whatever_the_locale(self):
        # Python gives what it runs a locale of UTF-8 for C or POSIX,
        # unless LC_ALL says which
        self.listening("proj")
        projects = {"proj": str(self.project)}
        result = self.launched(
            "--attach", FAKE_TMUX_PROJECTS=json.dumps(projects), LC_ALL="C"
        )
        assert self.attached_to(result) == "=proj"
        # And what it says of a session is as it is
        projects = {"proj": "/ailleurs/théâtre"}
        result = self.launched(
            "--attach", "--list", FAKE_TMUX_PROJECTS=json.dumps(projects), LC_ALL="C"
        )
        assert result.stdout.startswith("proj "), result.stderr
        assert "/ailleurs/théâtre  since " in result.stdout

    def test_a_session_is_named_whole_or_by_how_it_starts(self):
        self.listening("proj")
        self.listening("proj-2")
        projects = {"proj": str(self.project), "proj-2": str(self.project)}
        assert self.attached_to(self.attached("proj", **projects)) == "=proj"
        assert self.attached_to(self.attached("proj-", **projects)) == "=proj-2"

    def test_several_are_listed_for_one_to_be_named(self):
        self.listening("one")
        self.listening("two")
        result = self.attached(one="/a", two=str(self.home / "b"))
        assert result.status == 1
        assert "one " in result.stdout
        assert "/a  since " in result.stdout
        assert "~/b  since" in result.stdout
        assert "1 attached" in result.stdout
        assert "2 sessions run in tmux, claude-airlock --attach NAME" in result.stderr
        assert all("attach-session" not in c["args"] for c in self.tmux_calls())

    def test_a_name_no_session_has_is_refused_with_those_there_are(self):
        self.listening("one")
        result = self.attached("two", one="/a")
        assert result.status == 1
        assert "one " in result.stdout
        assert "no session in tmux is named two" in result.stderr

    def test_without_a_session_it_says_how_to_start_one(self):
        # A socket nothing answers at, of a server that is gone
        self.sockets.mkdir(parents=True, mode=0o700)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as gone:
            gone.bind(str(self.sockets / "proj"))
        result = self.attached(proj=str(self.project))
        assert result.status == 1
        assert "no session runs in tmux, CLAUDE_AIRLOCK_TMUX=1 starts one" in (
            result.stderr
        )

    def test_a_socket_a_server_left_is_let_go_of_once_old(self):
        self.listening("proj")
        self.sockets.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in ("left", "new"):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as gone:
                gone.bind(str(self.sockets / name))
        old = time.time() - tmux.LEFT_SECONDS - 10
        os.utime(self.sockets / "left", (old, old))
        result = self.attached(proj=str(self.project))
        assert self.attached_to(result) == "=proj"
        assert sorted(os.listdir(self.sockets)) == ["new", "proj"]

    def test_a_server_without_the_session_is_passed_over(self):
        self.listening("proj")
        self.listening("other")
        result = self.attached(other="/elsewhere")
        assert self.attached_to(result) == "=other"

    def test_it_takes_one_name_at_most(self):
        for args in (("one", "two"), ("--list", "one"), ("--other",)):
            result = self.attached(*args)
            assert result.status == 1
            assert "--attach takes the name of a session, --list, or nothing" in (
                result.stderr
            )

    def test_list_lists_each_session_and_attaches_to_none(self):
        self.listening("proj")
        self.listening("other")
        result = self.attached("--list", proj=str(self.project), other="/elsewhere")
        assert result.status == 0, result.stderr
        lines = result.stdout.splitlines()
        assert [line.split()[0] for line in lines] == ["other", "proj"]
        assert "/elsewhere  since " in lines[0]
        assert result.stderr == ""
        assert all("attach-session" not in c["args"] for c in self.tmux_calls())

    def test_list_lists_the_one_session_too(self):
        self.listening("proj")
        result = self.attached("--list", proj=str(self.project))
        assert result.status == 0, result.stderr
        assert result.stdout.startswith("proj ")
        assert all("attach-session" not in c["args"] for c in self.tmux_calls())

    def test_list_says_when_no_session_runs(self):
        result = self.attached("--list")
        assert result.status == 0
        assert result.stdout == ""
        assert "no session runs in tmux, CLAUDE_AIRLOCK_TMUX=1 starts one" in (
            result.stderr
        )


def test_a_window_command_is_told_by_its_parent():
    parent = os.getppid()
    assert tmux.window_command({"TMUX": f"/s/a,b,{parent},0"})
    assert not tmux.window_command({"TMUX": f"/s/a,{parent + 1},0"})
    assert not tmux.window_command({"TMUX": "nonsense"})
    assert not tmux.window_command({})


def test_the_session_the_launcher_runs_in_is_named_by_its_socket(tmp_path: Path):
    host = Host(str(tmp_path), str(tmp_path / "p"), "/c", str(tmp_path / "s"))
    socket_path = os.path.join(host.state.tmux_dir, "proj-2")
    assert tmux.held_name(host, {"TMUX": f"{socket_path},1,0"}) == "proj-2"
    # The user's own tmux, and none
    assert tmux.held_name(host, {"TMUX": "/tmp/tmux-1/default,1,0"}) == ""
    assert tmux.held_name(host, {}) == ""


def test_the_pane_the_launcher_runs_in_is_what_tmux_calls_it(tmp_path: Path):
    host = Host(str(tmp_path), str(tmp_path / "p"), "/c", str(tmp_path / "s"))
    socket_path = os.path.join(host.state.tmux_dir, "proj-2")
    inside = {"TMUX": f"{socket_path},1,0", "TMUX_PANE": "%12"}
    assert tmux.own_pane(host, inside) == tmux.Pane(socket_path, "proj-2", "%12")
    # The user's own tmux, none, and no name of a pane's
    assert tmux.own_pane(host, {**inside, "TMUX": "/tmp/tmux-1/default,1,0"}) is None
    assert tmux.own_pane(host, {}) is None
    for pane in ("", "12", "%", "%1; run-shell id", "%1\n"):
        assert tmux.own_pane(host, {**inside, "TMUX_PANE": pane}) is None


def test_what_runs_tmux_is_not_told_of_the_one_it_is_in():
    told = {"TMUX": "/s/a,1,0", "TMUX_PANE": "%0", "TERM": "xterm"}
    assert tmux.outside_tmux(told) == {"TERM": "xterm"}


def test_a_tmux_conf_is_read_as_it_is_named():
    # source-file takes its path for a glob pattern
    told = tmux._started("/conf/a[b]*?\\x/tmux.conf", Action.RUN)
    assert told[-3:] == ["source-file", "/conf/a\\[b]\\*\\?\\\\x/tmux.conf", ";"]
    assert "source-file" not in tmux._started(None, Action.RUN)


def test_line_mode_alone_may_put_a_text_on_the_clipboard():
    # Line mode cleans every escape of the session's, /copy is the
    # launcher's own. Claude Code's UI writes to the terminal as it likes
    clipboard = ["set-option", "-s", "set-clipboard", "on", ";"]
    told = tmux._started(None, Action.LINE_MODE)
    assert told[-len(clipboard) :] == clipboard
    for action in (Action.RUN, Action.SHELL):
        assert "set-clipboard" not in tmux._started(None, action)


def test_held_until_read_says_nothing_without_a_terminal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    with open(os.devnull) as nothing:
        monkeypatch.setattr(sys, "stdin", nothing)
        tmux.held_until_read(0)
    assert capsys.readouterr().err == ""


def test_the_sockets_are_in_the_records_no_session_is_given(tmp_path: Path):
    host = Host(str(tmp_path), str(tmp_path / "p"), "/c", str(tmp_path / "s"))
    # Tmux's own, those the dashboard types into a session at, and the one
    # it asks for a new session at
    state = host.state
    for directory in (state.tmux_dir, state.terminals_dir, state.starters_dir):
        assert kept_out(os.path.join(directory, "proj"), host) == host.state.top
