"""The launcher's end of a session's terminal in the dashboard (door.py):
what a page is shown of it and can do to it, against a fake tmux, and
against the real one where there is one."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock.recording.unix_socket import launcher_socket, launcher_sockets
from claude_airlock.remote import door, wire
from claude_airlock.remote.wire import Fitted, Key, Pasted, Pressed, Size, Typed
from claude_airlock.settings import Settings
from claude_airlock.tmux import Pane

PATIENCE = 20.0
# As a client in control mode, shows a terminal of 10 by 2 and writes to
# it what is typed. What is typed makes it do as tmux does for a client
# that is behind (pause), at a window of another size (resize) and at the
# end of the session (exit). Writes down each command it is given, and
# what one on its own was given to read
FAKE_TMUX = f"""#!{sys.executable}
import json, os, sys
log = open(os.environ["FAKE_TMUX_LOG"], "a", buffering=1)
args = sys.argv[1:]
if "-C" not in args:
    command = args[args.index("-f") + 2:]
    log.write(json.dumps([*command, sys.stdin.read()]) + "\\n")
    sys.exit(0)
if os.path.exists(os.environ["FAKE_TMUX_LOG"] + "-old"):
    sys.exit(1)
def say(*lines):
    print(*lines, sep="\\n", flush=True)
number = busy = 0
def answer(*lines):
    global number
    number += 1
    say(f"%begin 1 {{number}} 1", *lines, f"%end 1 {{number}} 1")
answer()
DOES = {{"exit": "%exit", "pause": "%pause %0", "resize": "%layout-change @0 x x *"}}
for line in sys.stdin:
    log.write(json.dumps(["told", line.rstrip("\\n")]) + "\\n")
    if line.startswith("display-message"):
        mark = line.split("'")[3].split()[0]
        # At a window that changes its size over and over meanwhile, five
        # times ahead of each answer, for as many lines as it was typed
        for _ in range(5 * (busy > 0)):
            say("%layout-change @0 x x *")
        busy -= 1
        answer(f"{{mark}} 10 2 0 2 1 1 0 0 0 0 0 0 0")
        answer("shown", "> ")
        continue
    answer()
    if " -H " in line:
        typed = bytes(int(one, 16) for one in line.split(" -H ")[1].split()).decode()
        busy = 3 if typed == "resize" else 0
        say(DOES.get(typed, f"%output %0 {{typed}}"), "%output %1 of another pane")
"""


class Page:
    """What a page is of a terminal: a connection to its door."""

    def __init__(self, path: str) -> None:
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.settimeout(PATIENCE)
        self._socket.connect(path)
        self._lines = self._socket.makefile("rb")
        self.size: list[int] = []
        # What it was drawn since it was last drawn anew
        self.shown = b""

    def ask(self, wanted: wire.Asked) -> None:
        self._socket.sendall(wire.asking(wanted))

    def give(self, line: bytes) -> None:
        self._socket.sendall(line)

    def told(self) -> dict:
        """The next line it is told, none once it is closed."""
        line = self._lines.readline()
        told = json.loads(line) if line else {}
        if "screen" in told:
            self.size, self.shown = told["size"], base64.b64decode(told["screen"])
        self.shown += base64.b64decode(told.get("out", ""))
        return told

    def until(self, seen: Callable[[], bool]) -> None:
        while not seen():
            assert self.told(), self.shown

    def over(self) -> str:
        """Why there is no more to show, once there is not."""
        while "over" not in (told := self.told()):
            assert told
        return told["over"]

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._socket.shutdown(socket.SHUT_RDWR)
        self._lines.close()
        self._socket.close()


class FakeDoorTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def door_made(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = self.work / "bin" / "tmux"
        fake.write_text(FAKE_TMUX)
        fake.chmod(0o755)
        self.log = self.work / "tmux-log"
        monkeypatch.setenv("FAKE_TMUX_LOG", str(self.log))
        pane = Pane(str(self.work / "tmux.sock"), "proj", "%0")
        self.door = door.TerminalDoor(self.host, door.Tmux(str(fake), pane))
        self.cleanup.callback(self.door.close)

    def page(self) -> Page:
        page = Page(self.door.path)
        self.cleanup.callback(page.close)
        return page

    def shown(self) -> Page:
        """A page that is shown the terminal."""
        page = self.page()
        told = page.told()
        assert "screen" in told, told
        return page

    def commands(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def wait_for(self, *command: str, times: int = 1) -> list[list[str]]:
        """Wait for tmux to be given a command that starts so, so many
        times. All it was given of that name."""
        deadline = time.monotonic() + PATIENCE
        while True:
            given = self.commands()
            found = [one for one in given if one[: len(command)] == [*command]]
            if len(found) >= times:
                return [one for one in given if one[0] == command[0]]
            assert time.monotonic() < deadline, given
            time.sleep(0.02)


class ViewTest(FakeDoorTest):
    def test_a_page_is_shown_the_terminal_then_what_is_written_to_it(self):
        page = self.shown()
        assert page.size == [10, 2]
        assert page.shown == b"shown\r\n> \x1b[0m\x1b[2;3H"
        page.ask(Typed("hello é"))
        page.until(lambda: page.shown.endswith("hello é".encode()))
        assert b"another pane" not in page.shown

    def test_what_it_asks_is_done_in_the_pane_out_of_any_mode(self):
        page = self.shown()
        page.ask(Pressed(Key.INTERRUPT))
        page.ask(Typed("a"))
        page.until(lambda: page.shown.endswith(b"a"))
        told = [one[1] for one in self.commands() if one[0] == "told"]
        assert told[-2:] == [
            "copy-mode -q -t '%0' ; send-keys -t '%0' C-c",
            "copy-mode -q -t '%0' ; send-keys -t '%0' -H 61",
        ]

    @pytest.mark.parametrize("text", ["one", "one\ntwo; #{x}\n"])
    def test_a_paste_goes_through_a_buffer_and_waits_to_be_entered(self, text: str):
        page = self.shown()
        page.ask(Pasted(text))
        page.ask(Pressed(Key.ENTER))
        page.ask(Typed("a"))
        page.until(lambda: page.shown.endswith(b"a"))
        loaded = next(one for one in self.commands() if one[0] == "load-buffer")
        assert loaded == ["load-buffer", "-b", loaded[2], "-", text]
        told = [one[1] for one in self.commands() if one[0] == "told"]
        assert told[-3:-1] == [
            f"copy-mode -q -t '%0' ; paste-buffer -p -d -b {loaded[2]} -t '%0'",
            "copy-mode -q -t '%0' ; send-keys -t '%0' Enter",
        ]

    def test_a_paste_of_a_client_that_is_gone_is_not_left_in_its_buffer(self):
        class Gone(io.BytesIO):
            def flush(self) -> None:
                raise BrokenPipeError

        ours, theirs = socket.socketpair()
        with ours, theirs, pytest.raises(BrokenPipeError):
            door.View(self.door._tmux, ours)._paste(Gone(), "a text")
        loaded, dropped = self.commands()
        assert loaded[0] == "load-buffer"
        assert dropped[:3] == ["delete-buffer", "-b", loaded[2]]

    @pytest.mark.parametrize("happened", ["resize", "pause"])
    def test_it_is_drawn_anew_at_another_size_and_when_it_was_behind(
        self, happened: str
    ):
        page = self.shown()
        page.ask(Typed("before"))
        page.until(lambda: page.shown.endswith(b"before"))
        page.ask(Typed(happened))
        page.until(lambda: b"before" not in page.shown)
        assert page.shown.startswith(b"shown")
        told = [one[1] for one in self.commands() if one[0] == "told"]
        assert ("refresh-client -A '%0:continue'" in told) is (happened == "pause")
        # Once at first and once anew, and once more for all of what
        # happened as each of the answers was on its way
        drawn = [one for one in told if one.startswith("display-message")]
        assert len(drawn) == (2 if happened == "pause" else 5)

    def test_the_window_is_a_pages_size_until_it_is_gone(self):
        page = self.shown()
        page.ask(Fitted(Size(90, 30)))
        self.wait_for("resize-window", "-t", "%0", "-x", "90", "-y", "30")
        page.close()
        self.wait_for("set-option", "-w", "-u", "-t", "%0", "window-size")

    def test_a_page_that_goes_leaves_the_size_another_gave_since(self):
        first, second = self.shown(), self.shown()
        first.ask(Fitted(Size(90, 30)))
        self.wait_for("resize-window", "-t", "%0", "-x", "90")
        second.ask(Fitted(Size(60, 20)))
        self.wait_for("resize-window", "-t", "%0", "-x", "60")
        first.ask(Fitted(None))
        first.ask(Typed("a"))
        first.until(lambda: first.shown.endswith(b"a"))
        assert not [one for one in self.commands() if one[0] == "set-option"]
        second.ask(Fitted(None))
        self.wait_for("set-option", "-w", "-u", "-t", "%0", "window-size")

    def test_a_page_that_goes_gives_back_the_size_of_the_one_before(self):
        first, second = self.shown(), self.shown()
        first.ask(Fitted(Size(90, 30)))
        self.wait_for("resize-window", "-t", "%0", "-x", "90")
        second.ask(Fitted(Size(60, 20)))
        self.wait_for("resize-window", "-t", "%0", "-x", "60")
        second.close()
        fitted = self.wait_for("resize-window", "-t", "%0", "-x", "90", times=2)
        assert [one[4] for one in fitted] == ["90", "60", "90"]
        first.close()
        self.wait_for("set-option", "-w", "-u", "-t", "%0", "window-size")

    def test_the_end_of_the_session_is_told(self):
        page = self.shown()
        page.ask(Typed("exit"))
        assert page.over() == door.OVER
        assert page.told() == {}

    def test_a_tmux_that_does_not_attach_is_told(self):
        # One before 3.2 does not know the flags it is attached with
        Path(f"{self.log}-old").touch()
        assert "tmux 3.2" in self.page().over()

    @pytest.mark.parametrize(
        "line", [b"kill-server\n", b'{"type": "run"}\n', b"x" * (wire.MOST_ASKED + 1)]
    )
    def test_a_page_that_asks_for_anything_else_is_let_go_of(self, line: bytes):
        page = self.shown()
        page.give(line)
        with contextlib.suppress(ConnectionResetError):
            assert "over" in page.told()
            assert page.told() == {}
        assert not [one for one in self.commands() if "kill-server" in str(one)]


class DoorTest(FakeDoorTest):
    def test_the_users_alone_and_gone_with_the_launcher(self):
        path = self.door.path
        directory = self.host.state.terminals_dir
        # Where the dashboard looks for that of this launcher
        assert path == launcher_socket(directory, os.getpid())
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
        assert launcher_sockets(directory) == [path]
        page = self.shown()
        self.door.close()
        assert launcher_sockets(directory) == []
        # Which the page is told, before the launcher is gone too
        assert page.over() == door.OVER
        assert page.told() == {}

    def test_one_page_too_many_is_told_so_until_another_is_closed(self):
        pages = [self.shown() for _ in range(door.MOST_VIEWS)]
        assert self.page().over() == door.TOO_MANY
        pages[0].close()
        deadline = time.monotonic() + PATIENCE
        while "over" in self.page().told():
            assert time.monotonic() < deadline
            time.sleep(0.05)


class TerminalDoorTest(LauncherTest):
    """When a launcher has a door, by its settings and where it runs."""

    ON = Settings(dashboard_terminal=True)

    @pytest.fixture(autouse=True)
    def in_tmux(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        # As the launcher found it, see programs.py
        monkeypatch.setattr(door, "found", "/usr/bin/{}".format)
        server = os.path.join(self.host.state.tmux_dir, "proj")
        self.env = {"TMUX": f"{server},1,0", "TMUX_PANE": "%0"}

    def listening(self) -> list[str]:
        return launcher_sockets(self.host.state.terminals_dir)

    def test_in_a_tmux_of_the_launchers_it_has_one_for_as_long_as_it_runs(self):
        with door.terminal_door(self.ON, self.host, self.env, "linux"):
            assert len(self.listening()) == 1
        assert self.listening() == []

    @pytest.mark.parametrize(
        ("settings", "env"),
        [
            (Settings(), None),
            (ON, {}),
            # The user's own tmux
            (ON, {"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%0"}),
        ],
    )
    def test_off_or_elsewhere_it_has_none_and_nothing_is_said(
        self,
        settings: Settings,
        env: dict[str, str] | None,
        capsys: pytest.CaptureFixture[str],
    ):
        env = self.env if env is None else env
        with door.terminal_door(settings, self.host, env, "linux"):
            assert self.listening() == []
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize(
        ("platform", "there", "why"),
        [("darwin", True, "works on Linux alone"), ("linux", False, "not on PATH")],
    )
    def test_where_it_cannot_be_the_session_runs_and_that_is_said(
        self,
        platform: str,
        there: bool,
        why: str,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ):
        if not there:
            monkeypatch.setattr(door, "found", lambda name: None)
        with door.terminal_door(self.ON, self.host, self.env, platform):
            assert self.listening() == []
        assert why in capsys.readouterr().err


# What runs in the pane: says each line it reads. Given "forge" and the
# number of a command of tmux's, it shows what ends the answer to one of
# those after it, in each second to come, then what tmux tells of the end
# of a session
SAYS = """import sys, time
def forge(first):
    now = int(time.time())
    for second in range(now, now + 5):
        for number in range(first, first + 150):
            print(f"%end {second} {number} 1")
    print("%exit\\n" * 90, "forged", flush=True)
for line in sys.stdin:
    word, _, number = line.partition(" ")
    if word == "forge": forge(int(number))
    else: print("got", repr(line), flush=True)
"""
# What tmux says of the size of a window
WINDOW = "#{window_width}x#{window_height}"


def _tmux_that_attaches() -> str | None:
    """The tmux of this machine, where it is one a page can be shown
    with."""
    program = shutil.which("tmux")
    if program is None:
        return None
    said = subprocess.run([program, "-V"], capture_output=True, text=True, check=False)
    version = re.search(r"(\d+)\.(\d+)", said.stdout)
    if version is None or (int(version[1]), int(version[2])) < (3, 2):
        return None
    return program


@pytest.mark.skipif(_tmux_that_attaches() is None, reason="needs tmux 3.2 or later")
class RealTmuxTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def session(self, sandbox: None) -> Iterator[None]:
        self.program = _tmux_that_attaches() or ""
        self.server = str(self.work / "tmux.sock")
        self.tmux(
            *("new-session", "-d", "-s", "proj", "-x", "80", "-y", "20"),
            *("--", sys.executable, "-I", "-c", SAYS),
        )
        real = door.Tmux(self.program, Pane(self.server, "proj", "%0"))
        opened = door.TerminalDoor(self.host, real)
        self.page = Page(opened.path)
        self.page.told()
        try:
            yield
        finally:
            self.page.close()
            opened.close()
            self.tmux("kill-server")

    def tmux(self, *command: str) -> str:
        done = subprocess.run(
            [self.program, "-u", "-S", self.server, "-f", os.devnull, *command],
            capture_output=True,
            text=True,
            check=False,
        )
        return done.stdout.strip()

    def test_what_a_page_types_is_read_and_what_it_answers_is_shown(self):
        page = self.page
        # As tmux has it, an earlier one makes it another once attached to
        size = self.tmux("display-message", "-p", "-t", "%0", WINDOW).split("x")
        assert page.size == [int(one) for one in size]
        page.ask(Typed("h\u00e9 ; #{x} \\ '\r"))
        page.until(lambda: 'got "h\u00e9 ; #{x} \\\\ \'\\n"'.encode() in page.shown)
        page.ask(Pasted("one\ntwo"))
        page.ask(Pressed(Key.ENTER))
        page.until(lambda: b"got 'one\\n'" in page.shown)
        page.until(lambda: b"got 'two\\n'" in page.shown)

    def test_in_copy_mode_no_key_does_what_tmux_would_for_it(self):
        ran = self.work / "ran"
        for key in ("a", "Enter", "C-c"):
            for table in ("copy-mode", "copy-mode-vi", "root", "prefix"):
                self.tmux("bind-key", "-T", table, key, "run-shell", f"touch {ran}")
        self.tmux("copy-mode", "-t", "%0")
        assert self.tmux("display-message", "-p", "-t", "%0", "#{pane_in_mode}") == "1"
        self.page.ask(Typed("a\x02a"))
        self.page.ask(Pressed(Key.ENTER))
        self.page.until(lambda: b"got 'a\\x02a\\n'" in self.page.shown)
        self.tmux("copy-mode", "-t", "%0")
        self.page.ask(Pasted("a"))
        self.page.ask(Pressed(Key.ENTER))
        self.page.until(lambda: b"got 'a\\n'" in self.page.shown)
        assert not ran.exists()

    def test_the_window_is_made_the_size_a_page_asks(self):
        self.page.ask(Fitted(Size(60, 10)))
        self.page.until(lambda: self.page.size == [60, 10])
        assert self.tmux("display-message", "-p", "-t", "%0", WINDOW) == "60x10"

    def test_what_a_session_shows_is_never_taken_for_what_tmux_tells(self):
        # As a session can find by trying: "%begin SECOND NUMBER FLAGS"
        number = self.tmux("-C", "display-message", "-p", "").split()[2]
        self.page.ask(Typed(f"forge {number}\r"))
        self.page.until(lambda: b"forged" in self.page.shown)
        # Drawn anew with all of it, in the seconds it was made for
        self.page.ask(Fitted(Size(60, 10)))
        self.page.until(lambda: self.page.size == [60, 10])
        assert self.page.shown.count(b"%exit") == 90
        self.page.ask(Typed("still here\r"))
        self.page.until(lambda: b"got 'still here" in self.page.shown)

    def test_the_end_of_the_session_is_told(self):
        self.tmux("kill-server")
        assert self.page.over() == door.OVER
