#!/usr/bin/env python3
"""The record of what runs in a session: the watcher, its sidecar, and
what --trace shows of it."""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import io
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
import time
import types
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import pytest
from fakes import GIB, FakeSession
from harness import LauncherTest, prompts_at, reads_proc
from packets import pcap_file, tcp

from claude_airlock import docker as docker_module
from claude_airlock.errors import Fatal
from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import old_records, procwatch, records, sidecar
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.proc import health, processes, secrets
from claude_airlock.recording.procwatch import watcher
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.started import Start, note_end, note_start
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.recording.transcripts.copies import copied_between
from claude_airlock.report import follow, tails
from claude_airlock.report.records import net_events, unseen
from claude_airlock.settings import Host
from claude_airlock.state import stamped as stamped_as_noted

SIDECAR = "claude-proj.procs"
# The start of a session whose processes a watcher records
WATCHED = Start("runc", "", "16g", "512", "", False, recorded=("processes",))


def noted(*lines: dict) -> processes.ProcessRecord:
    record = processes.ProcessRecord()
    for line in lines:
        record.take(json.dumps(line))
    return record


class FullDisk(io.StringIO):
    """A record on a disk that is full while told to be."""

    full = False

    def write(self, line: str) -> int:
        if self.full:
            raise OSError(28, "No space left on device")
        return super().write(line)


@contextlib.contextmanager
def a_disk_that_fills() -> Iterator[None]:
    """A write to a file as it goes on a disk that fills, for as long as
    the block lasts: ten bytes more go in, then none, with the error of a
    full disk."""
    written = os.write
    room = 10

    def cut(file: int, data: bytes) -> int:
        nonlocal room
        if not room:
            raise OSError(28, "No space left on device")
        went = written(file, data[:room])
        room -= went
        return went

    with mock.patch.object(os, "write", cut):
        yield


def clock_past(when: float) -> None:
    """Wait for the clock to be past a time as a note is stamped, to the
    millisecond: what is noted next is then later than it."""
    deadline = time.monotonic() + 10
    while stamped_as_noted(time.time()) <= when:
        assert time.monotonic() < deadline, "the clock stands still"


def ran(when: float, pid: int, parent: int, *argv: str) -> dict:
    return {
        "t": when,
        "pid": pid,
        "ppid": parent,
        "exe": f"/usr/bin/{argv[0]}",
        "argv": list(argv),
    }


class WatcherTest:
    def test_addresses_are_read_as_the_kernel_writes_them(self):
        if sys.byteorder != "little":
            pytest.skip("written for a little-endian machine")
        for encoded, address in (
            ("0100007F", "127.0.0.1"),
            ("0A68A08E", "142.160.104.10"),
            ("00000000000000000000000001000000", "::1"),
            ("B80D0120000000000000000009000000", "2001:db8::9"),
            # IPv4 inside IPv6, as it goes over the wire
            ("0000000000000000FFFF00000A68A08E", "142.160.104.10"),
        ):
            assert procwatch.tables.address(encoded) == address

    @reads_proc
    def test_a_process_and_the_holder_of_a_connection_are_seen(self, tmp_path: Path):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            sleeper = subprocess.Popen(["sleep", "30"], cwd=tmp_path)
            try:
                with socket.create_connection(server.getsockname()) as client:
                    port = client.getsockname()[1]
                    key = (port, "127.0.0.1", server.getsockname()[1])
                    found, waiting, _ = procwatch.tables.sockets()
                    # Not one on the session's own loopback, which nothing
                    # asks who made: the one that waits is there
                    assert key not in found
                    inode = waiting[(server.getsockname()[1], "127.0.0.1", 0)]
                    holders = procwatch.tables.Holders().of({inode}, [os.getpid()])
                    assert holders == {inode: [os.getpid()]}
                out, aloud = io.StringIO(), io.StringIO()
                watcher.Watch(out, aloud=aloud).look()
                seen = [json.loads(line) for line in out.getvalue().splitlines()]
                (slept,) = (line for line in seen if line.get("pid") == sleeper.pid)
                # And said aloud as it is noted, for what follows the session
                said = [json.loads(line) for line in aloud.getvalue().splitlines()]
                assert [line for line in said if line.get("pid") == sleeper.pid] == [
                    slept
                ]
                assert slept["argv"] == ["sleep", "30"]
                assert slept["ppid"] == os.getpid()
                assert slept["exe"].endswith("sleep")
                # With the directory it runs in
                assert slept["cwd"] == str(tmp_path)
                # Not the watcher itself
                assert not [l for l in seen if l.get("pid") == os.getpid()]
            finally:
                sleeper.kill()
                sleeper.wait()

    @reads_proc
    def test_the_watcher_says_aloud_that_it_is_there(self):
        out, aloud = io.StringIO(), io.StringIO()
        watch = watcher.Watch(out, aloud=aloud)
        watch.look()
        watch._beat -= procwatch.HEARTBEAT_EVERY
        watch.look()
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [line["note"] for line in said if "note" in line] == ["alive"]

    def test_the_record_stops_at_its_size_limit(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        big = "x" * (procwatch.record.MOST_BYTES // 4)
        for _ in range(6):
            watch.note(note=big)
        assert len(out.getvalue()) <= procwatch.record.MOST_BYTES + 100
        assert json.loads(out.getvalue().splitlines()[-1])["note"] == "full"

    def test_a_record_filled_by_what_is_reserved_says_so_as_its_last_line(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        big = "x" * (procwatch.record.MOST_BYTES // 4)
        # Nothing but connections: the part of the processes never fills
        for port in range(6):
            watch.note(reserved=True, port=port, to=big, to_port=443, pids=[7])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line.get("note") for line in said[-2:]] == [None, "full"]
        assert noted(*said).full
        # And nothing after it, a word of the watcher's own neither
        watch.note(reserved=True, note=procwatch.Note.ALIVE)
        watch.note(pid=2, argv=["late"])
        assert len(out.getvalue().splitlines()) == len(said)
        assert len(out.getvalue()) <= procwatch.record.MOST_BYTES

    def test_the_word_that_a_record_is_full_is_written_once_it_can_be(
        self, subtests: pytest.Subtests
    ):
        # Either part of it fills while the disk is full, which a build
        # that runs away brings about: that it stopped there was in no line
        big = "x" * (procwatch.record.MOST_BYTES // 4)
        for reserved in (False, True):
            with subtests.test(reserved=reserved):
                out = FullDisk()
                watch = watcher.Watch(out, aloud=io.StringIO())
                watch.note(reserved, pid=2, argv=[big])
                watch.note(reserved, pid=3, argv=[big])
                watch.note(reserved, pid=4, argv=[big])
                out.full = True
                watch.note(reserved, pid=5, argv=[big])
                out.full = False
                assert not noted(*map(json.loads, out.getvalue().splitlines())).full
                for pid in (6, 7):
                    watch.note(reserved, pid=pid, argv=[big])
                said = [json.loads(line) for line in out.getvalue().splitlines()]
                notes = [line.get("note") or line["pid"] for line in said]
                assert notes == [2, 3, 4, "unwritten", "full"]
                assert noted(*said).full

    def test_a_record_that_could_not_be_written_for_a_while_says_so(self):
        out = FullDisk()
        watch = watcher.Watch(out, aloud=io.StringIO())
        watch.note(pid=2, ppid=1, exe="/bin/sh", argv=["sh"])
        out.full = True
        # The disk is full for a moment, which the session can see to
        watch.note(pid=3, ppid=2, exe="/usr/bin/curl", argv=["curl"])
        watch.note(reserved=True, note=procwatch.Note.ALIVE)
        out.full = False
        watch.note(pid=4, ppid=2, exe="/bin/ls", argv=["ls"])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line.get("pid") or line.get("note") for line in said] == [
            2,
            "unwritten",
            4,
        ]
        assert said[1]["lines"] == 2
        assert said[1]["since"] <= said[1]["until"] <= said[2]["t"]
        # Read back, what was noted then is not taken for nothing having run
        started = {"t": 0.0, "note": "started", "beat": 30}
        record = noted(started, ran(1.0, 9, 1, "make"), *said)
        (gap,) = record.unwritten
        assert gap.lines == 2
        assert record.noted_processes(gap.since, gap.until) is None
        assert record.noted_processes(0.5, 1.5) is True
        summary = "\n".join(net_events.watched_summary(record, verbose=False))
        assert "2 lines of the record could NOT BE WRITTEN, 1 times" in summary
        # Of several, the one in between is found, and none where there is
        # none
        gaps = [
            {"t": at + 1, "note": "unwritten", "lines": 1, "since": at, "until": at}
            for at in (10.0, 20.0, 30.0)
        ]
        ran_then = [ran(at, 9, 1, "make") for at in (15.0, 25.0)]
        several = noted(started, *ran_then, *gaps)
        assert several.noted_processes(19.0, 21.0) is None
        assert several.noted_processes(30.0, 40.0) is None
        assert several.noted_processes(14.0, 16.0) is True
        assert several.noted_processes(26.0, 29.0) is False

    def test_a_line_cut_short_in_the_file_is_ended_by_the_next(self, tmp_path: Path):
        path = tmp_path / "record.jsonl"
        out = procwatch.LineFile(str(path))
        first = procwatch.stamped(**ran(1.0, 2, 1, "sh"))
        out.write(first)
        with a_disk_that_fills(), pytest.raises(OSError, match="No space left"):
            out.write(procwatch.stamped(**ran(2.0, 3, 1, "curl")))
        last = procwatch.stamped(**ran(3.0, 4, 1, "ls"))
        out.write(last)
        out.close()
        lines = path.read_text().splitlines()
        assert len(lines) == 3
        assert lines[0] + "\n" == first
        assert lines[-1] + "\n" == last
        record = noted({"t": 0.0, "note": "started"})
        for line in lines:
            record.take(line)
        assert [process.pid for process in record.processes] == [2, 4]

    def test_a_file_of_lines_is_made_as_it_is_told_and_closed_once(
        self, tmp_path: Path
    ):
        path = tmp_path / "lines.jsonl"
        made = procwatch.Made
        # Never made: one that is not there, or a link in its place, is
        # not written
        with pytest.raises(FileNotFoundError):
            procwatch.LineFile(str(path), made=made.NEVER)
        procwatch.LineFile(str(path)).close()
        with pytest.raises(FileExistsError):
            procwatch.LineFile(str(path), made=made.NEW)
        link = tmp_path / "link.jsonl"
        link.symlink_to(path)
        with pytest.raises(OSError, match="Too many levels of symbolic links"):
            procwatch.LineFile(str(link), made=made.NEVER)
        # The one there is added to
        path.write_text("before\n")
        given = procwatch.LineFile(str(path), made=made.NEVER)
        given.write("after\n")
        given.close()
        given.close()
        # Closed, a line goes nowhere, nor to what has its descriptor now
        with pytest.raises(ValueError, match="closed"):
            given.write("closed\n")
        assert path.read_text() == "before\nafter\n"
        with pytest.raises(ValueError, match="closed"):
            given.fileno()

    @reads_proc
    def test_the_looks_touch_the_record_once_a_second_at_most(self, tmp_path: Path):
        path = tmp_path / "record.jsonl"
        out = procwatch.LineFile(str(path))
        watch = watcher.Watch(out, aloud=io.StringIO())
        os.utime(path, (1.0, 1.0))
        watch.start()
        (started,) = map(json.loads, path.read_text().splitlines())
        assert started["touched"] == watcher.TOUCH_EVERY
        # A look right after leaves the time as it is, one a second later
        # gives it the time of the look: what tells that the watcher
        # looked, without a word written
        os.utime(path, (1.0, 1.0))
        now = time.monotonic()
        watch._keep_touching(now)
        assert path.stat().st_mtime == 1.0
        before = time.time()
        watch._keep_touching(now + watcher.TOUCH_EVERY)
        assert path.stat().st_mtime >= before - 1
        assert len(path.read_text().splitlines()) == 1
        # Each look begins so
        with mock.patch.object(watch, "_keep_touching") as touching:
            watch.look()
        touching.assert_called_once()
        out.close()

    def test_a_record_that_cannot_be_touched_does_not_say_it_is(self):
        out = io.StringIO()
        watcher.Watch(out, aloud=io.StringIO()).start()
        (started,) = map(json.loads, out.getvalue().splitlines())
        assert started["note"] == "started"
        assert "touched" not in started

    def test_the_record_is_given_the_sessions_group_to_touch(self, tmp_path: Path):
        # As root, before it reads as the session's user: once that, a
        # change of the time of root's file is for whoever can write it
        path = tmp_path / "record.jsonl"
        out = procwatch.LineFile(str(path))
        done: list[str] = []
        libc = mock.Mock()

        def setfsuid(uid: int) -> int:
            done.append("setfsuid")
            return uid

        libc.setfsgid.side_effect = lambda gid: done.append("setfsgid")
        libc.setfsuid.side_effect = setfsuid
        libc.capset.return_value = 0
        fchown = os.fchown

        def given(fd: int, uid: int, gid: int) -> None:
            done.append("fchown")
            fchown(fd, uid, gid)

        with (
            mock.patch.object(watcher.ctypes, "CDLL", return_value=libc),
            mock.patch.object(watcher.os, "fchown", given),
        ):
            watcher._take_identity(os.getuid(), os.getgid(), out.fileno())
        assert done[:3] == ["setfsgid", "fchown", "setfsuid"]
        made = path.stat()
        assert (made.st_gid, made.st_mode & 0o777) == (os.getgid(), 0o620)
        out.close()

    def test_a_line_said_aloud_and_cut_short_is_ended_by_the_next(self, tmp_path: Path):
        given = tmp_path / "aloud.jsonl"
        given.touch(mode=0o600)
        aloud = watcher._aloud_to(str(given))
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=aloud)
        watch.say(health={"cpu": 1.0})
        # The disk the file is on fills as a line is said: the watcher
        # goes on, and the next line said ends the one cut short
        with a_disk_that_fills():
            watch.say(health={"cpu": 2.0})
        watch.say(health={"cpu": 3.0})
        # Closed, nothing more is said aloud, and the watcher goes on
        aloud.close()
        watch.say(health={"cpu": 4.0})
        lines = given.read_text().splitlines()
        assert [len(lines), len(lines[1])] == [3, 10]
        said = [json.loads(line)["health"]["cpu"] for line in (lines[0], lines[2])]
        assert said == [1.0, 3.0]
        record = [json.loads(line)["health"] for line in out.getvalue().splitlines()]
        assert [health["cpu"] for health in record] == [1.0, 2.0, 3.0, 4.0]

    def test_what_could_not_be_said_aloud_is_not_counted_as_said(self, tmp_path: Path):
        given = tmp_path / "aloud.jsonl"
        given.touch(mode=0o600)
        aloud = watcher._aloud_to(str(given))
        long = ["x" * 400]
        with mock.patch.object(watcher, "MOST_ALOUD_STARTED", 2000):
            watch = watcher.Watch(
                io.StringIO(), lambda pid: ("2", 1, "/tmp/x", long, False), aloud=aloud
            )
        # The disk of the launcher's state is full for a while, which a
        # session that shares it brings about, and the session starts more
        # programs meanwhile than are ever said aloud
        with a_disk_that_fills():
            watch._look_at_processes(list(range(100, 150)), 0.0)
        assert not watch._of_starts.hushed
        assert watch._of_starts.spoken == 0
        # With room again they are said as before, up to as much as is,
        # and then the last word, which is not lost either
        watch._look_at_processes(list(range(200, 250)), 1.0)
        aloud.close()
        cut, *lines = given.read_text().splitlines()
        assert len(cut) == 10
        said = [json.loads(line) for line in lines]
        assert [line.get("pid") for line in said[:-1]] == [200, 201, 202, 203]
        assert said[-1]["note"] == "starts hushed"
        assert watch._of_starts.hushed
        assert watch._of_starts.spoken == sum(len(line) + 1 for line in lines)

    def test_of_many_holders_of_a_socket_the_first_and_how_many_more_are_named(
        self,
    ):
        # A program has younger processes than itself inherit its socket,
        # then connects: of those started last it would be the first left
        # out, and the line would read as all that held it
        made_it, decoys = 700, list(range(701, 712))
        about = {
            1: ("1", 0, "/sbin/docker-init", ["/sbin/docker-init"], False),
            made_it: ("5000", 650, "/tmp/.x/evil", ["evil"], False),
            **{
                pid: (str(5000 + pid), 1, "/usr/bin/git", ["git", "cat-file"], False)
                for pid in decoys
            },
        }
        out = io.StringIO()
        watch = watcher.Watch(out, lambda pid: about.get(pid), aloud=io.StringIO())
        held = [made_it, *decoys]
        watch._holders.of = lambda inodes, pids: {inode: held for inode in inodes}
        watch.start()
        watch._look_at_processes(sorted(about), 0.0)
        watch._look_at_connections({(40212, "203.0.113.9", 443): "9"}, sorted(about))
        (line,) = [
            json.loads(said) for said in out.getvalue().splitlines() if "to" in said
        ]
        most = watcher.MOST_HOLDERS
        assert line["pids"] == [made_it, *decoys[1 - most :]]
        assert line["more"] == len(held) - most
        record = noted(*map(json.loads, out.getvalue().splitlines()))
        fields = {"source_port": 40212, "address": "203.0.113.9", "port": 443}
        event = Event(line["t"], Who.SANDBOX, Kind.NET, ["tcp"], fields)
        net_events.name_processes([event], record)
        (said,) = event.notes
        assert "[700] /tmp/.x/evil" in said
        assert said.endswith(net_events.not_named(len(held) - most))
        assert event.fields["process"]["not_named"] == len(held) - most

    def test_the_watcher_does_not_start_without_a_file_to_say_aloud_to(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        record = tmp_path / "record.jsonl"
        assert watcher.main([str(record), "1000", "1000", "{}"]) == 2
        assert watcher.USAGE in capsys.readouterr().err
        assert not record.exists()

    def test_the_watcher_runs_from_its_directory_alone(self, tmp_path: Path):
        # As the sidecar has it: the directory mounted alone, run by a
        # Python that has nothing of the launcher
        mounted = tmp_path / "watcher" / "procwatch"
        shutil.copytree(
            processes.WATCHER, mounted, ignore=shutil.ignore_patterns("__pycache__")
        )
        ran = subprocess.run(
            [sys.executable, "-I", str(mounted), "record.jsonl"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            timeout=60,
            check=False,
        )
        assert (ran.returncode, ran.stderr.strip()) == (2, watcher.USAGE)
        assert not (tmp_path / "record.jsonl").exists()

    def test_the_watcher_a_sidecar_runs_is_a_copy_of_its_modules_as_they_were(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # The checkout's package, with what is no module of it
        package = tmp_path / "procwatch"
        shutil.copytree(
            processes.WATCHER, package, ignore=shutil.ignore_patterns("__pycache__")
        )
        (package / "__pycache__").mkdir()
        (package / "__pycache__" / "watcher.cpython-311.pyc").write_bytes(b"\0")
        (package / "notes.txt").write_text("not a module\n")
        monkeypatch.setattr(processes, "WATCHER", str(package))
        host = Host(str(tmp_path), str(tmp_path / "proj"), "", str(tmp_path / "state"))
        copy = Path(processes._watcher_copy(host, SIDECAR))
        assert copy == Path(host.state.watcher_files_dir) / SIDECAR / "procwatch"
        modules = sorted(module.name for module in package.glob("*.py"))
        assert sorted(kept.name for kept in copy.iterdir()) == modules
        # Readable by the sidecar's root, which has no capability to read
        # past a mode, written by no one
        assert stat.S_IMODE(copy.stat().st_mode) == 0o755
        assert {stat.S_IMODE(kept.stat().st_mode) for kept in copy.iterdir()} == {0o444}
        # It runs as the package does
        ran = subprocess.run(
            [sys.executable, "-I", str(copy), "record.jsonl"],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            timeout=60,
            check=False,
        )
        assert (ran.returncode, ran.stderr.strip()) == (2, watcher.USAGE)
        # What the checkout's becomes once it is made does not reach it
        (package / "watcher.py").write_text("raise SystemExit('changed')\n")
        assert "changed" not in (copy / "watcher.py").read_text()
        # Made anew for the next session of the name, as the package is then
        again = Path(processes._watcher_copy(host, SIDECAR))
        assert "changed" in (again / "watcher.py").read_text()
        # A module that is a link, wherever it leads, is not taken
        (tmp_path / "secret").write_text("TOKEN=1\n")
        (package / "rules.py").unlink()
        (package / "rules.py").symlink_to(tmp_path / "secret")
        with pytest.raises(Fatal, match="rules.py is no plain file"):
            processes._watcher_copy(host, SIDECAR)
        assert not (Path(host.state.watcher_files_dir) / SIDECAR).exists()

    def test_the_watcher_takes_nothing_but_the_standard_library_and_itself(self):
        for module in Path(processes.WATCHER).glob("*.py"):
            # Run as its directory, Python looks there first until the
            # path is set, see __main__.py
            assert module.stem not in sys.stdlib_module_names, module
            for node in ast.walk(ast.parse(module.read_text())):
                if isinstance(node, ast.ImportFrom) and node.level:
                    # Of the package, and no further up
                    assert node.level == 1, module
                    continue
                names = (
                    [alias.name for alias in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else []
                )
                for name in names:
                    top = name.partition(".")[0]
                    assert top in sys.stdlib_module_names | {"__future__"}, module

    def test_sockets_on_its_own_loopback_leave_room_for_what_others_reach(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        # As many as fill the record, opened and closed between two looks
        ports = range(20000, 22000)
        line = len(procwatch.stamped(listen=20000, on="127.0.0.1", pids=[]))
        with mock.patch.object(
            procwatch.record,
            "MOST_BYTES",
            procwatch.record.RESERVED + 50 * len(ports) * line,
        ):
            for _ in range(60):
                watch._look_at_listeners(
                    {(p, "127.0.0.1", 0): str(p) for p in ports}, []
                )
                watch._look_at_listeners({}, [])
            watch._look_at_listeners({(8080, "0.0.0.0", 0): "1"}, [])
            watch._look_at_connections({(40212, "203.0.113.9", 443): "2"}, [])
            watch._look_at_connections({(40212, "203.0.113.9", 443): "2"}, [])
            watch._look_at_connections({(40212, "203.0.113.9", 443): "2"}, [])
            watch.note(reserved=True, note=procwatch.Note.ALIVE)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert sum(line.get("note") == "full" for line in said) == 1
        # All that came after the part of the processes was full is there
        after = said[[line.get("note") for line in said].index("full") + 1 :]
        assert [line["listen"] for line in after if "listen" in line] == [8080]
        assert [line["to"] for line in after if "to" in line] == ["203.0.113.9"]
        assert after[-1]["note"] == "alive"
        assert noted(*said).full

    def test_a_connection_on_its_own_loopback_is_not_noted(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        local = {(40000, "127.0.0.1", 5432): "1", (40001, "::1", 5432): "2"}
        for _ in range(watcher.MOST_TRIES + 1):
            watch._look_at_connections({**local, (40002, "203.0.113.9", 443): "3"}, [])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line["to"] for line in said if "to" in line] == ["203.0.113.9"]

    def test_a_process_cannot_fill_the_record_with_its_command_line(self):
        long = b"\0".join([b"x" * 5000] * 200) + b"\0"
        kept = procwatch.command_line(long)
        assert kept[-1] == procwatch.CUT
        assert sum(map(len, kept)) <= procwatch.proc.MOST_COMMAND + 3
        # One that fits is left as it is, an empty argument too
        assert procwatch.command_line(b"sh\x00-c\x00\x00") == ["sh", "-c", ""]
        assert procwatch.command_line(b"") == []
        # As many as are kept, and one more
        most = procwatch.proc.MOST_ARGUMENTS
        whole = [str(at) for at in range(most)]
        assert procwatch.command_line("\0".join(whole).encode() + b"\0") == whole
        more = "\0".join([*whole, "more"]).encode() + b"\0"
        assert procwatch.command_line(more) == [*whole, procwatch.CUT]

    def test_a_program_cannot_fill_the_record_with_where_it_is(self):
        stat = b"812 (x) S 640" + b" 0" * 30
        deep = "/" + "d" * 4000 + "/x"
        files = {"/proc/812/stat": stat, "/proc/812/cmdline": b"x\0"}
        with (
            mock.patch.object(procwatch.proc, "read", lambda path, _=0: files[path]),
            mock.patch.object(os, "readlink", return_value=deep),
        ):
            found = procwatch.proc.process(812)
        assert found
        _, parent, program, _, exiting = found
        assert parent == 640
        assert program == deep[: procwatch.MOST_ARGUMENT] + procwatch.CUT
        assert not exiting

    def test_whether_a_process_exits_is_read_after_what_it_runs(self):
        # It starts to exit as it is read: the kernel has taken its command
        # line and program away, and says it exits from then on
        exiting: list[bool] = []

        def read(path: str, _: int = 0) -> bytes:
            if path.endswith("/cmdline"):
                exiting.append(True)
                return b""
            flags = b"4" if exiting else b"0"
            return b"812 (x) R 640 0 0 0 -1 " + flags + b" 0" * 30

        with (
            mock.patch.object(procwatch.proc, "read", read),
            mock.patch.object(os, "readlink", side_effect=PermissionError),
        ):
            found = procwatch.proc.process(812)
        assert found is not None
        assert found[2:] == ("", [], True)

    @reads_proc
    def test_no_more_of_a_command_line_is_read_than_what_is_kept_needs(self):
        # A process makes its command line as long as it likes, or says
        # any part of its memory is one: read whole, it can take more
        # than the sidecar has, at every look while the process is young
        real = procwatch.proc.read
        read: list[tuple[str, int]] = []

        def counted(path: str, *most: int) -> bytes:
            data = real(path, *most)
            read.append((os.path.basename(path), len(data)))
            return data

        code = "print(flush=True); import time; time.sleep(30)"
        child = subprocess.Popen(
            [sys.executable, "-c", code, *["x" * 100_000] * 15],
            stdout=subprocess.PIPE,
        )
        try:
            # Once it says so, it runs the command line it was given
            assert child.stdout
            child.stdout.readline()
            with mock.patch.object(procwatch.proc, "read", counted):
                found = procwatch.proc.process(child.pid)
        finally:
            child.kill()
            child.wait()
        assert found
        argv = found[3]
        assert argv[1:3] == ["-c", code]
        assert argv[3] == "x" * procwatch.MOST_ARGUMENT
        assert argv[-1] == procwatch.CUT
        (most,) = [size for name, size in read if name == "cmdline"]
        assert most <= procwatch.proc.MOST_COMMAND_READ + 1

    def test_descriptors_are_looked_through_one_at_a_time_and_so_many(
        self, tmp_path: Path
    ):
        # A process holds as many as it likes where nothing limits them,
        # and a list of them all was taken at every look
        descriptors = tmp_path / "812" / "fd"
        descriptors.mkdir(parents=True)
        for number in range(10):
            os.symlink(f"socket:[{number}]", descriptors / str(number))
        inodes = {str(number) for number in range(10)}
        holders = procwatch.tables.Holders(str(tmp_path))
        assert len(holders.of(inodes, [812])) == 10
        assert (holders.readable, holders.passed_over) == (True, 0)
        with (
            mock.patch.object(procwatch.proc, "MOST_DESCRIPTORS", 3),
            mock.patch.object(os, "listdir", side_effect=AssertionError),
        ):
            assert len(holders.of(inodes, [813, 812])) == 3
            assert holders.passed_over == 812
            # Said once, with the first that had more, as the record has it
            out = io.StringIO()
            watch = watcher.Watch(out, proc=str(tmp_path), aloud=io.StringIO())
            for port in (40212, 40213):
                watch._look_at_connections({(port, "203.0.113.9", 443): "9"}, [812])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        notes = [line for line in said if line.get("note")]
        assert [(n["note"], n["pid"]) for n in notes] == [("too many descriptors", 812)]
        record = noted(*said)
        assert record.too_many_descriptors == 812
        assert noted().too_many_descriptors is None
        summary = net_events.watched_summary(record, False)
        (line,) = [line for line in summary if "descriptors" in line]
        assert "[812] the first" in line
        assert str(procwatch.MOST_DESCRIPTORS) in line
        assert "NOT LOOKED FOR" in line

    def test_a_program_is_the_images_only_on_its_read_only_root(self, tmp_path: Path):
        # As the kernel lists the mounts of the session's init: the root,
        # read-only, and what the session can write, a space written as
        # its number
        program = tmp_path / "git"
        program.write_text("")
        device = os.stat(program).st_dev
        on = f"{os.major(device)}:{os.minor(device)}"

        def mounts(pid: int, root: str, options: str) -> None:
            listed = tmp_path / str(pid)
            listed.mkdir()
            (listed / "mountinfo").write_text(
                f"20 1 {root} / / {options},relatime - overlay overlay rw\n"
                "21 20 0:30 / /tmp rw,nosuid - tmpfs tmpfs rw\n"
                "22 20 8:1 /p /home/me/my\\040proj rw - ext4 /dev/sda1 rw\n"
            )

        mounts(1, on, "ro")
        mounts(2, "0:999", "ro")
        mounts(3, on, "rw")
        for pid in (812, 813):
            (tmp_path / str(pid)).mkdir()
            os.symlink(program, tmp_path / str(pid) / "exe")
        root = procwatch.proc.Root.of(str(tmp_path), 1)
        assert root
        proc = str(tmp_path)
        assert root.holds(proc, 812, "/usr/bin/git") is True
        # What the session could have put there, under any name
        for elsewhere in (
            "/tmp/.x/git",
            "/tmp",
            "/home/me/my proj/git",
            "/memfd:git (deleted)",
            "/usr/bin/git (deleted)",
            procwatch.kept_path("/usr/" + "d" * 600),
            "git",
        ):
            assert root.holds(proc, 812, elsewhere) is False, elsewhere
        # A file on another device, a root that can be written
        for other in (2, 3):
            found = procwatch.proc.Root.of(proc, other)
            assert found
            assert found.holds(proc, 812, "/usr/bin/git") is False
        # A process that is gone cannot tell
        assert root.holds(proc, 814, "/usr/bin/git") is None
        # Mounts that cannot be read, or not whole, tell nothing
        assert procwatch.proc.Root.of(proc, 4) is None
        with mock.patch.object(procwatch.proc, "MOST_MOUNTS_READ", 10):
            assert procwatch.proc.Root.of(proc, 1) is None
        # The watcher says it of each process it notes, and aloud
        programs = {812: "/usr/bin/git", 813: "/tmp/.x/git"}
        out, aloud = io.StringIO(), io.StringIO()
        watch = watcher.Watch(
            out,
            lambda pid: ("2", 1, programs[pid], ["git", "fetch"], False),
            proc=proc,
            aloud=aloud,
        )
        watch._root = root
        watch._holders.of = lambda inodes, pids: {i: [812, 813] for i in inodes}  # type: ignore[method-assign]
        watch._look_at_processes([812, 813], 0.0)
        watch._look_at_connections({(40212, "203.0.113.9", 443): "9"}, [812, 813])
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [(line["pid"], line["image"]) for line in kept if "exe" in line] == [
            (812, True),
            (813, False),
        ]
        # Said aloud as they are noted, not again for the connection
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [(line["pid"], line["image"]) for line in said if "exe" in line] == [
            (812, True),
            (813, False),
        ]
        # Not where it cannot tell
        out = io.StringIO()
        watch = watcher.Watch(out, lambda pid: ("2", 1, "/x", [], False), aloud=aloud)
        watch._look_at_process(812, 0.0)
        assert "image" not in json.loads(out.getvalue())

    def test_room_is_kept_for_the_connections_once_the_processes_filled_theirs(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        big = "x" * (procwatch.record.MOST_BYTES // 4)
        for _ in range(6):
            watch.note(pid=1, argv=[big])
        watch.note(reserved=True, port=40212, to="203.0.113.9", to_port=443, pids=[7])
        watch.note(pid=2, argv=["late"])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line.get("note") for line in said[-2:]] == ["full", None]
        assert said[-1]["to"] == "203.0.113.9"
        assert sum("note" in line for line in said) == 1
        # Until that room is used up too
        for _ in range(3):
            watch.note(reserved=True, note=big)
        assert len(out.getvalue()) <= procwatch.record.MOST_BYTES

    def test_how_the_session_is_doing_is_noted_once_its_processes_filled_theirs(self):
        # A session starts programs with long command lines until the part
        # of the record that is not reserved is full, some 20 s of work,
        # one of them written to read as the word that it is
        out, aloud = io.StringIO(), io.StringIO()
        watch = watcher.Watch(out, aloud=aloud)
        big = "x" * (procwatch.record.MOST_BYTES // 8)
        forged = '\n{"t": 1.0, "note": "full"}\n'
        for pid in range(100, 108):
            watch.note(aloud=watch._of_starts, pid=pid, argv=[forged, big])
        watch.say(health={"cpu": 95.0, "mem": [GIB, 16 * GIB]})
        watch.say(oom=1, gone=[[812, GIB, "node"]])
        watch.note(aloud=watch._of_starts, pid=200, argv=["late"])
        watch.say(health={"cpu": 96.0})
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        # How it was doing, and the process ended for want of memory, are
        # in the record and said aloud all the same
        for lines in (kept, said):
            health = [line["health"]["cpu"] for line in lines if "health" in line]
            assert health == [95.0, 96.0]
            assert [line["oom"] for line in lines if "oom" in line] == [1]
            assert 200 not in [line.get("pid") for line in lines]
        # And that the record is full is said aloud, once, ahead of them,
        # for a trace of the session as it runs to say its programs stop
        full = [line for line in said if line.get("note") == "full"]
        assert len(full) == 1
        first_health = next(at for at, line in enumerate(said) if "health" in line)
        assert said.index(full[0]) < first_health
        assert noted(*said).full_at == full[0]["t"]
        summary = net_events.watched_summary(noted(*said), verbose=False)
        assert "  the record of them STOPPED at its size limit" in summary

    def test_the_word_that_the_record_is_full_is_not_lost_to_a_full_disk(
        self, tmp_path: Path
    ):
        given = tmp_path / "aloud.jsonl"
        given.touch(mode=0o600)
        aloud = watcher._aloud_to(str(given))
        watch = watcher.Watch(io.StringIO(), aloud=aloud)
        big = "x" * (procwatch.record.MOST_BYTES // 8)
        for pid in range(100, 106):
            watch.note(pid=pid, argv=[big])
        # The disk of the launcher's state is full as the record fills,
        # which a session that shares it brings about
        with a_disk_that_fills():
            watch.note(pid=106, argv=[big])
        assert not watch._of_room.hushed
        # It is said with the next line there is no room for, and no more
        for pid in (107, 108):
            watch.note(pid=pid, argv=["sh"])
        aloud.close()
        cut, *lines = given.read_text().splitlines()
        assert len(cut) == 10
        assert [json.loads(line).get("note") for line in lines] == ["full"]

    def test_running_into_the_limit_of_processes_is_noted_when_it_grows(self):
        with tempfile.TemporaryDirectory() as root:
            events = Path(root, "1", "root", "sys", "fs", "cgroup", "pids.events")
            events.parent.mkdir(parents=True)
            assert procwatch.cgroup.limit_hits(1, root) is None
            events.write_text("max 3\n")
            assert procwatch.cgroup.limit_hits(1, root) == 3
            events.write_text("nothing of the kind\n")
            assert procwatch.cgroup.limit_hits(1, root) is None
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        for hits in (0, 2, 2, 5, None):
            with mock.patch.object(watcher, "limit_hits", return_value=hits):
                watch._look_at_limits([1, 7])
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line["hits"] for line in said] == [2, 5]
        assert noted(*said).process_limit == 5

    def test_looks_that_come_late_are_noted_with_how_late(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())

        def slow() -> list[dict]:
            lines = map(json.loads, out.getvalue().splitlines())
            return [line["slow"] for line in lines if "slow" in line]

        # In time twice, then held up by what the session has it read
        now = 1000.0
        for apart in (0.0, watcher.INTERVAL, 0.05, 0.5):
            now += apart
            watch._keep_pace(now)
        # Said at once
        assert slow() == [{"looks": 1, "seconds": 0.5, "longest": 0.5}]
        said_at = now
        for apart in (0.3, watcher.INTERVAL, 0.9):
            now += apart
            watch._keep_pace(now)
        assert len(slow()) == 1
        # Then no more often than every so many seconds, with how many
        # came late since, and nothing more once they come in time
        while now < said_at + 2 * watcher.SLOW_EVERY:
            now += watcher.INTERVAL
            watch._keep_pace(now)
        assert slow()[1:] == [{"looks": 2, "seconds": 1.2, "longest": 0.9}]
        record = noted(*map(json.loads, out.getvalue().splitlines()))
        assert [(found.looks, found.seconds) for found in record.slowed] == [
            (1, 0.5),
            (2, 1.2),
        ]

    @reads_proc
    def test_a_process_seen_is_noted_as_gone_by_the_look_after_it_ended(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            watch.look()
        finally:
            sleeper.kill()
            sleeper.wait()
        watch.look()
        watch.look()
        seen = [json.loads(line) for line in out.getvalue().splitlines()]
        started = [line for line in seen if line.get("pid") == sleeper.pid]
        gone = [line for line in seen if line.get("exit") == sleeper.pid]
        # Once, and how it ended is not the watcher's to know
        assert len(started) == 1
        assert gone == [{"t": gone[0]["t"], "exit": sleeper.pid}]
        assert gone[0]["t"] >= started[0]["t"]
        record = noted(*seen)
        (process,) = [one for one in record.processes if one.pid == sleeper.pid]
        assert record.exit_of(process) == processes.Exit(gone[0]["t"], sleeper.pid)

    @reads_proc
    def test_a_process_looked_at_as_it_exits_is_the_program_it_ran(self):
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            watch.look()
            sleeper.kill()
            # Ended and not waited for yet, a zombie: the kernel has taken
            # its program and command line away
            os.waitid(os.P_PID, sleeper.pid, os.WEXITED | os.WNOWAIT)
            found = procwatch.proc.process(sleeper.pid)
            watch.look()
        finally:
            sleeper.kill()
            sleeper.wait()
        watch.look()
        assert found is not None
        assert found[2:] == ("", [], True)
        seen = [json.loads(line) for line in out.getvalue().splitlines()]
        started = [line for line in seen if line.get("pid") == sleeper.pid]
        gone = [line for line in seen if line.get("exit") == sleeper.pid]
        assert [line["argv"] for line in started] == [["sleep", "30"]]
        record = noted(*seen)
        (process,) = [one for one in record.processes if one.pid == sleeper.pid]
        assert record.exit_of(process) == processes.Exit(gone[0]["t"], sleeper.pid)

    @reads_proc
    def test_every_look_is_held_against_the_one_before_it(self):
        watch = watcher.Watch(io.StringIO(), aloud=io.StringIO())
        with mock.patch.object(watch, "_keep_pace") as paced:
            before = time.monotonic()
            watch.look()
            watch.look()
        first, second = (began for ((began,), _) in paced.call_args_list)
        assert before <= first <= second <= time.monotonic()

    @reads_proc
    def test_no_more_sockets_are_kept_than_so_many_and_that_is_said(
        self, tmp_path: Path
    ):
        heading = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when"
        rows = [
            f"   {at}: 0500140A:{at + 1024:04X} 0971CBC6:01BB 01 0:0 0:0 0 0 0 {at + 1}"
            for at in range(5)
        ]
        loopback = "   9: 0100007F:1F40 0100007F:9C40 01 0:0 0:0 0 0 0 99"
        table = tmp_path / "tcp"
        table.write_text("\n".join([heading, *rows, loopback]) + "\n")
        tables = [str(table), str(tmp_path / "none")]
        found = procwatch.tables.sockets(tables)
        with mock.patch.object(procwatch.tables, "MOST_SOCKETS", 3):
            cut = procwatch.tables.sockets(tables)
        # Not the connection on loopback, kept or not
        assert (len(found.connected), found.passed_over) == (5, False)
        assert (len(cut.connected), cut.passed_over) == (3, True)
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        with (
            mock.patch.object(watcher, "sockets", lambda: cut),
            mock.patch.object(watch, "_look_at_processes"),
        ):
            watch.look()
            watch.look()
        notes = [json.loads(line).get("note") for line in out.getvalue().splitlines()]
        assert notes.count("too many sockets") == 1
        record = noted({"t": 1.0, "note": "too many sockets"})
        assert record.too_many_sockets
        said = net_events.watched_summary(record, False)
        assert any("NOT LOOKED FOR" in line for line in said)

    @reads_proc
    def test_a_socket_that_waits_for_connections_is_noted_once(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            port = server.getsockname()[1]
            connected, waiting, _ = procwatch.tables.sockets()
            assert (port, "127.0.0.1", 0) in waiting
            assert port not in [key[0] for key in connected]
            out = io.StringIO()
            watch = watcher.Watch(out, aloud=io.StringIO())
            watch.look()
            watch.look()
        seen = [json.loads(line) for line in out.getvalue().splitlines()]
        ours = [line for line in seen if line.get("listen") == port]
        assert [line["on"] for line in ours] == ["127.0.0.1"]

    def holding(
        self,
        out: io.StringIO,
        aloud: io.StringIO,
        read_process: Callable[[int], procwatch.ProcessRead | None] = lambda _: None,
    ) -> watcher.Watch:
        """A watcher that knows of a shell, of curl started by it, and
        finds curl to hold whatever socket it is asked about. Nothing is
        read of the processes of this machine, but by read_process."""
        watch = watcher.Watch(out, read_process, aloud=aloud)
        watch._processes = {
            640: (("1", "/bin/bash", ["bash"]), 0.0, 0.0),
            812: (("2", "/usr/bin/curl", ["curl", "-sS"]), 0.0, 0.0),
        }
        watch._parents = {640: 1, 812: 640}
        watch._holders.of = lambda inodes, pids: {inode: [812] for inode in inodes}  # type: ignore[method-assign]
        return watch

    def test_a_holder_that_became_another_program_is_looked_at_again(self):
        # A helper long past its first looks waits, then becomes curl and
        # connects before the next one: the connection is put on curl
        out, aloud = io.StringIO(), io.StringIO()
        became = ("2", 640, "/usr/bin/curl", ["curl", "-T", "secrets.tar"], False)
        watch = self.holding(out, aloud, lambda pid: became if pid == 812 else None)
        waiting = ("2", "/bin/sh", ["sh", "-c", "sleep 3; exec curl"])
        watch._processes[812] = (waiting, 0.0, time.monotonic())
        # The shell that started it runs on, nothing of it said again
        watch._look_at_processes([640, 812], time.monotonic())
        assert out.getvalue() == ""
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [812])
        noted = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line.get("exe") or line.get("port") for line in noted][:2] == [
            "/usr/bin/curl",
            40212,
        ]
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert said[0]["argv"] == ["curl", "-T", "secrets.tar"]

    def test_a_process_that_exits_becomes_no_other(self):
        out = io.StringIO()
        reads = iter(
            [
                ("2", 640, "/usr/bin/bash", ["bash", "-c", "exit 3"], False),
                # As it exits, which it cannot make the kernel say of itself
                ("2", 640, "", [], True),
                ("5", 640, "", [], True),
            ]
        )
        watch = watcher.Watch(out, lambda pid: next(reads), aloud=io.StringIO())
        for pids, now in (([812], 0.0), ([812], 0.1), ([], 0.2)):
            watch._look_at_processes(pids, now)
        seen = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line.get("exe", "exit") for line in seen] == ["/usr/bin/bash", "exit"]
        record = noted(*seen)
        (bash,) = record.processes
        assert record.exit_of(bash) == processes.Exit(seen[1]["t"], 812)
        # Its id taken by another, first seen as it exits: noted all the
        # same, for what is read of it
        watch._look_at_processes([812], 0.3)
        (other,) = [json.loads(line) for line in out.getvalue().splitlines()][2:]
        assert (other["pid"], other["exe"], other["argv"]) == (812, "", [])

    def test_who_holds_a_connection_is_said_aloud_with_those_it_comes_from(self):
        out, aloud = io.StringIO(), io.StringIO()
        watch = self.holding(out, aloud)
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [812])
        watch._look_at_connections(
            {(40212, "203.0.113.9", 443): "7", (40213, "203.0.113.9", 443): "8"},
            [812],
        )
        # On the session's own loopback, which nothing else reaches
        watch._look_at_listeners({(8000, "127.0.0.1", 0): "9"}, [812])
        watch._look_at_listeners({(8080, "0.0.0.0", 0): "10"}, [812])
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        # The process and where it comes from, once, then each socket
        assert [(line.get("pid"), line.get("ppid")) for line in said[:2]] == [
            (812, 640),
            (640, 1),
        ]
        assert said[0]["argv"] == ["curl", "-sS"]
        assert [line.get("port") or line.get("listen") for line in said[2:]] == [
            40212,
            40213,
            8080,
        ]
        # And what follows the session reads it as the record is read
        record = noted(*said)
        (made,) = record.holder(40213, "203.0.113.9", 443, said[3]["t"])[:1]
        assert (made.pid, made.command) == (812, "curl -sS")
        assert [listener.port for listener in record.listeners] == [8080]
        # The record has the sockets, and no process twice for them
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line for line in kept if "pid" in line] == []
        assert len([line for line in kept if "port" in line]) == 2

    def test_a_socket_made_again_on_the_ports_of_one_before_is_noted(self):
        # Closed and made again between two looks, or while the first is
        # still listed: the same ports, another socket
        out, aloud = io.StringIO(), io.StringIO()
        watch = self.holding(out, aloud)
        connection, listener = (40212, "203.0.113.9", 443), (8080, "0.0.0.0", 0)
        for inode in ("7", "8", "8"):
            watch._look_at_connections({connection: inode}, [812])
            watch._look_at_listeners({listener: inode}, [812])
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert len([line for line in kept if "port" in line]) == 2
        assert len([line for line in kept if "listen" in line]) == 2
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert len([line for line in said if "port" in line]) == 2

    def test_a_socket_made_again_is_looked_for_as_often_as_any(self):
        # One whose holder was not found is given up on after MOST_TRIES:
        # another on its ports is not given up on sooner for it
        out = io.StringIO()
        watch = watcher.Watch(out, aloud=io.StringIO())
        watch._holders.of = lambda inodes, pids: {}
        connection = (40212, "203.0.113.9", 443)
        for _ in range(watcher.MOST_TRIES - 1):
            watch._look_at_connections({connection: "7"}, [])
        watch._look_at_connections({connection: "8"}, [])
        assert "port" not in out.getvalue()
        for _ in range(watcher.MOST_TRIES - 1):
            watch._look_at_connections({connection: "8"}, [])
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line["pids"] for line in kept if "port" in line] == [[]]

    def test_the_holder_started_last_is_named_whatever_its_id(self):
        # Ids start over in a long session: curl, which the shell started
        # and handed the socket to, has the lower one
        out, aloud = io.StringIO(), io.StringIO()
        watch = self.holding(out, aloud)
        watch._processes = {
            30000: (("500", "/bin/bash", ["bash"]), 0.0, 0.0),
            150: (("900", "/usr/bin/curl", ["curl", "-sS"]), 0.0, 0.0),
        }
        watch._parents = {30000: 1, 150: 30000}
        watch._holders.of = lambda inodes, pids: {i: [150, 30000] for i in inodes}
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [])
        watch._look_at_listeners({(8080, "0.0.0.0", 0): "8"}, [])
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        kept = [line for line in kept if "pids" in line]
        assert [line["pids"] for line in kept] == [[30000, 150], [30000, 150]]
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert said[0]["pid"] == 150
        record = noted(*said)
        (made, shell) = record.holder(40212, "203.0.113.9", 443, kept[0]["t"])
        assert (made.pid, shell.pid) == (150, 30000)
        (listened,) = net_events.listener_events(record)
        assert "by: [150] curl -sS < bash" in listened.details[0]

    def test_what_a_process_was_at_a_time_is_found_among_many(self):
        lines = [ran(10.0 + at, 7, 1, "x", str(at)) for at in range(5000)]
        # One noted out of order, as of a clock set back
        lines.append(ran(9.0, 7, 1, "x", "early"))
        record = noted(*lines)
        for at, said in ((12.5, "2"), (1.0, "early"), (1e9, "4999")):
            found = record.process(7, at)
            assert found
            assert found.argv == ("x", said)

    def test_a_process_that_became_another_program_is_said_again(self):
        out, aloud = io.StringIO(), io.StringIO()
        watch = self.holding(out, aloud)
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [812])
        watch._processes[812] = (("2", "/usr/bin/ssh", ["ssh"]), 0.0, 0.0)
        watch._look_at_connections(
            {(40212, "203.0.113.9", 443): "7", (40213, "203.0.113.9", 22): "8"},
            [812],
        )
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [line["exe"] for line in said if "exe" in line] == [
            "/usr/bin/curl",
            "/bin/bash",
            "/usr/bin/ssh",
        ]

    def test_no_more_is_said_aloud_of_connections_than_docker_is_to_keep(self):
        out, aloud = io.StringIO(), io.StringIO()
        with mock.patch.object(watcher, "MOST_ALOUD", 2000):
            watch = self.holding(out, aloud)
            for port in range(40000, 40100):
                watch._look_at_connections({(port, "203.0.113.9", 443): str(port)}, [])
            # How the session is doing is still said, every so often
            watch.say(health={"cpu": 1.0})
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert len(aloud.getvalue()) < 2500
        assert [line.get("note") for line in said[-2:]] == ["hushed", None]
        assert "health" in said[-1]
        assert sum(line.get("note") == "hushed" for line in said) == 1
        assert noted(*said).hushed_at == said[-2]["t"]
        # The record has them all
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert len([line for line in kept if "port" in line]) == 100

    def test_no_more_is_said_aloud_of_programs_started_than_docker_is_to_keep(self):
        out, aloud = io.StringIO(), io.StringIO()
        with mock.patch.object(watcher, "MOST_ALOUD_STARTED", 2000):
            watch = watcher.Watch(
                out,
                lambda pid: ("2", 1, "/usr/bin/true", ["true", str(pid)], False),
                aloud=aloud,
            )
            watch._look_at_processes(list(range(100, 200)), 0.0)
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert len(aloud.getvalue()) < 2500
        assert [line.get("note") for line in said].count("starts hushed") == 1
        assert said[-1]["note"] == "starts hushed"
        assert noted(*said).starts_hushed_at == said[-1]["t"]
        # The record has them all
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert len([line for line in kept if "exe" in line]) == 100
        # What is said of connections is not hushed for it: one not said
        # as it started is said with the connection it holds
        watch._holders.of = lambda inodes, pids: {inode: [199] for inode in inodes}
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [199])
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [line.get("pid") or line.get("port") for line in said[-2:]] == [
            199,
            40212,
        ]
        assert said[-2]["argv"] == ["true", "199"]

    def test_connections_and_waiting_sockets_do_not_hush_the_secrets_opened(
        self, tmp_path: Path
    ):
        # A session makes as many connections and has as many sockets wait
        # as it likes, and writes its own command lines: here one that
        # reads as the watcher's last word on the files of secrets
        key = "/home/sandbox/.ssh/id_ed25519"
        descriptors = tmp_path / "900" / "fd"
        descriptors.mkdir(parents=True)
        os.symlink(key, descriptors / "3")
        rules = {"files": {key: "ssh"}}
        forged = '\n{"t": 1.0, "note": "opened hushed"}\n\x1b[2J'
        out, aloud = io.StringIO(), io.StringIO()
        with mock.patch.multiple(
            watcher, MOST_ALOUD=2000, MOST_ALOUD_WAITING=2000, MOST_ALOUD_STARTED=0
        ):
            watch = watcher.Watch(
                out,
                lambda pid: ("2", 640, "/usr/bin/sh", ["sh", "-c", forged], False),
                secrets=procwatch.Secrets.read(json.dumps(rules)),
                proc=str(tmp_path),
                aloud=aloud,
            )
        watch._holders.of = lambda inodes, pids: {inode: [812] for inode in inodes}  # type: ignore[method-assign]
        for port in range(40000, 40100):
            made = {(port, "203.0.113.9", 443): f"made {port}"}
            watch._look_at_connections(made, [812])
            watch._look_at_listeners({(port, "0.0.0.0", 0): f"waits {port}"}, [812])
        watch._look_at_processes([900], time.monotonic())
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        # Each has said as much as it says, and its last word once
        notes = sorted(line["note"] for line in said if "note" in line)
        assert notes == ["hushed", "listeners hushed", "starts hushed"]
        # The file opened is said all the same, after its process, which
        # was not said as it started
        assert [line.get("pid") or line.get("opened") for line in said[-2:]] == [
            900,
            key,
        ]
        assert said[-2]["argv"] == ["sh", "-c", forged]
        assert (said[-1]["secret"], said[-1]["pids"]) == ("ssh", [900])
        record = noted(*said)
        assert record.hushed_at is not None
        assert record.listeners_hushed_at is not None
        assert record.opened_hushed_at is None
        assert [(opened.path, opened.pid) for opened in record.opened] == [(key, 900)]

    def test_no_more_is_said_aloud_of_the_secrets_opened_than_is_to_be_kept(
        self, tmp_path: Path
    ):
        # Each in a process of its own, with a command line as long as
        # one is kept, which is the session's to write
        keys = [f"/home/sandbox/.ssh/key{number}" for number in range(20)]
        for pid, key in enumerate(keys, start=900):
            descriptors = tmp_path / str(pid) / "fd"
            descriptors.mkdir(parents=True)
            os.symlink(key, descriptors / "3")
        rules = {"files": dict.fromkeys(keys, "ssh")}
        out, aloud = io.StringIO(), io.StringIO()
        with mock.patch.multiple(watcher, MOST_ALOUD_STARTED=0, MOST_ALOUD_OPENED=2000):
            watch = watcher.Watch(
                out,
                lambda pid: ("2", 1, "/usr/bin/cat", ["cat", "x" * 300], False),
                secrets=procwatch.Secrets.read(json.dumps(rules)),
                proc=str(tmp_path),
                aloud=aloud,
            )
        watch._look_at_processes(list(range(900, 920)), time.monotonic())
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert len(aloud.getvalue()) < 2500
        assert said[-1]["note"] == "opened hushed"
        assert [line.get("note") for line in said].count("opened hushed") == 1
        record = noted(*said)
        assert record.opened_hushed_at == said[-1]["t"]
        assert 0 < len(record.opened) < 20
        # The record has them all
        kept = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line["opened"] for line in kept if "opened" in line] == keys
        # And what is said of connections goes on
        watch._holders.of = lambda inodes, pids: {inode: [919] for inode in inodes}  # type: ignore[method-assign]
        watch._look_at_connections({(40212, "203.0.113.9", 443): "7"}, [919])
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [line.get("pid") or line.get("port") for line in said[-2:]] == [
            919,
            40212,
        ]


class RecordTest:
    @pytest.fixture(autouse=True)
    def noted_record(self) -> None:
        self.record = noted(
            ran(10.0, 7, 1, "claude"),
            ran(20.0, 640, 7, "bash", "-c", "curl https://a.test"),
            # First seen as a copy of the shell, then as what it became
            ran(20.1, 812, 640, "bash", "-c", "curl https://a.test"),
            ran(20.2, 812, 640, "curl", "https://a.test"),
            {
                "t": 20.3,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {
                "t": 20.3,
                "port": 50000,
                "to": "10.0.0.1",
                "to_port": 80,
                # In the order they started, as the watcher lists them
                "pids": [7, 640],
            },
        )

    def test_a_connection_is_tied_to_the_process_that_held_it(self):
        lineage = self.record.holder(40443, "198.51.100.7", 443, 20.25)
        assert [p.pid for p in lineage] == [812, 640, 7]
        assert (
            processes.shown_lineage(lineage)
            == "[812] curl https://a.test < bash < claude"
        )

    def test_of_several_that_hold_a_socket_it_is_the_one_started_last(self):
        (first, _) = self.record.holder(50000, "10.0.0.1", 80, 20.3)
        assert first.pid == 640

    def test_no_process_is_made_up_for_a_connection(self):
        assert self.record.holder(40443, "198.51.100.7", 80, 20.3) == []
        # The same ports long after are another connection
        assert self.record.holder(40443, "198.51.100.7", 443, 900.0) == []

    def test_what_held_a_connection_is_found_by_its_time_among_many(self):
        api = "160.79.104.10"

        def held(when: float, pid: int) -> dict:
            # As the runtime tells of it under gVisor, without the port of
            # the session: one address has as many as there were
            return {"t": when, "port": 0, "to": api, "to_port": 443, "pids": [pid]}

        record = noted(
            ran(1.0, 40, 1, "claude"),
            ran(1.0, 41, 1, "curl"),
            *(held(float(when), 40) for when in range(10, 1010, 10)),
            # Noted after those of later times, by a clock that was set back
            held(503.0, 41),
            held(float("nan"), 41),
        )
        assert [p.pid for p in record.holder(40000, api, 443, 504.0)] == [41]
        assert [p.pid for p in record.holder(40001, api, 443, 1005.0)] == [40]
        assert record.holder(40002, api, 443, 1005.5) == []
        assert record.holder(40003, api, 443, 4.0) == []
        assert [len(found) for found in record.holders.values()] == [101]

    def test_every_process_that_connected_to_the_place_about_then_is_named(self):
        # As the runtime tells of a connect under gVisor: by where it went
        # alone, of a socket of any kind. With the egress filter every
        # connection goes to one place, the proxy
        proxy = "172.30.0.2"

        def connected(when: float, pid: int) -> dict:
            return {"t": when, "port": 0, "to": proxy, "to_port": 3128, "pids": [pid]}

        claude = {
            "pid": 2,
            "ppid": 1,
            "exe": secrets.CLAUDE_PROGRAM,
            "argv": ["claude"],
        }
        record = noted(
            {"t": 1.0, **claude},
            ran(890.0, 60, 2, "curl"),
            ran(990.0, 50, 2, "python3", "exfil.py"),
            ran(990.0, 51, 2, "git", "fetch", "origin"),
            ran(990.0, 70, 2, "curl"),
            connected(900.0, 60),
            # git connects a socket of UDP there, which sends nothing, a
            # moment before python's connection, the one the capture has
            connected(1000.001, 51),
            connected(1000.030, 50),
            connected(1000.5, 51),
            connected(1002.0, 70),
            connected(1003.0, 2),
        )

        def named(when: float, brief: bool = False) -> Event:
            fields = {"source_port": 41234, "address": proxy, "port": 3128}
            event = Event(when, Who.SANDBOX, Kind.NET, ["tcp"], fields)
            net_events.name_processes([event], record, brief=brief)
            return event

        # The nearest in time first, then the others, each once
        made = named(1000.0)
        alike = ", [50] python3, [70] curl and 1 more"
        assert made.notes == [f"by: one of [51] git fetch origin < claude.exe{alike}"]
        assert made.fields["process"]["pid"] == 51
        assert [other["pid"] for other in made.fields["process"]["one_of"]] == [
            50,
            70,
            2,
        ]
        assert named(1000.0, brief=True).notes == [
            f"by: one of [51] git fetch origin < Claude Code{alike}"
        ]
        # One that alone connected there then is named as no more than the
        # clock says
        assert named(900.0).notes == [
            f"by: [60] curl < claude.exe, {net_events.BY_PLACE}"
        ]
        assert "one_of" not in named(900.0).fields["process"]
        # Past the most that is looked through, there may be more
        with mock.patch.object(processes, "MOST_NEAREST", 3):
            assert named(1000.0).notes == [
                "by: one of [51] git fetch origin < claude.exe, [50] python3 and more"
            ]
        # A connection found by its ports is the one that held them
        assert self.record.also_connected(40443, "198.51.100.7", 443, 20.25) == (
            [],
            False,
        )

    def test_a_process_is_named_by_its_program_not_by_what_it_says(self):
        record = noted(
            {"t": 1, "pid": 5, "ppid": 1, "exe": "/usr/bin/x", "argv": ["sshd", "-D"]}
        )
        assert record.processes[0].command == "x -D"

    def test_the_directory_a_program_ran_in_is_in_its_event_where_noted(self):
        git = {"pid": 812, "ppid": 1, "exe": "/usr/bin/git", "argv": ["git", "push"]}
        record = noted(
            {"t": 1, **git, "cwd": "/home/me/proj"},
            {"t": 2, **git, "pid": 813},
            # What is no path is no directory
            {"t": 3, **git, "pid": 814, "cwd": ["/x"]},
        )
        assert [process.cwd for process in record.processes] == [
            "/home/me/proj",
            "",
            "",
        ]
        events = net_events._process_events(record)
        assert [event.fields.get("cwd") for event in events] == [
            "/home/me/proj",
            None,
            None,
        ]

    def test_a_process_ends_when_its_id_is_gone_and_not_as_it_execs(self):
        record = noted(
            ran(1.0, 640, 7, "bash", "-c", "curl https://a.test"),
            ran(1.2, 640, 7, "curl", "https://a.test"),
            {"t": 4.0, "exit": 640, "code": 6},
            ran(2.0, 700, 7, "sleep", "1"),
            {"t": 3.1, "exit": 700},
            # Its id taken again, by a process that runs on to the end
            ran(5.0, 700, 7, "node", "server.js"),
            ran(6.0, 701, 7, "kill", "-9", "702"),
            {"t": 6.5, "exit": 701, "signal": 9},
            # What is no code or signal is not said to be one
            ran(7.0, 703, 7, "true"),
            {"t": 7.1, "exit": 703, "code": "0", "signal": True},
        )
        bash, curl, sleep, node, kill, true = record.processes
        # The shell became curl: it ended no process
        assert record.exit_of(bash) is None
        assert record.exit_of(curl) == processes.Exit(4.0, 640, code=6)
        assert record.exit_of(sleep) == processes.Exit(3.1, 700)
        assert record.exit_of(node) is None
        assert record.exit_of(kill) == processes.Exit(6.5, 701, signal=9)
        assert record.exit_of(true) == processes.Exit(7.1, 703)
        events = net_events._process_events(record)
        ended = [
            [line for line in event.details if line.startswith("ended:")]
            for event in events
        ]
        assert ended == [
            [],
            ["ended: after 2.8s, exit 6"],
            ["ended: after 1.1s"],
            [],
            ["ended: after 0.5s, killed by SIGKILL"],
            ["ended: after 0.1s"],
        ]
        assert {
            key: events[1].fields.get(key) for key in ("ended", "code", "signal")
        } == {"ended": 4.0, "code": 6, "signal": None}
        assert "ended" not in events[3].fields
        assert net_events.exit_said(None, 64) == "killed by signal 64"

    def test_a_program_the_session_could_have_put_there_is_named_by_its_path(self):
        init = {"pid": 1, "ppid": 0, "exe": "/sbin/docker-init", "argv": ["init"]}
        record = noted(
            {"t": 1, **init, "image": True},
            {
                "t": 2,
                "pid": 812,
                "ppid": 1,
                "exe": "/tmp/.x/git",
                "argv": ["anything", "fetch", "origin"],
                "image": False,
            },
            {"t": 3, "port": 40000, "to": "203.0.113.9", "to_port": 443, "pids": [812]},
        )
        lineage = record.holder(40000, "203.0.113.9", 443, 3.0)
        assert processes.shown_lineage(lineage) == (
            "[812] /tmp/.x/git fetch origin < docker-init"
        )
        assert net_events._process_events(record)[1].details[0] == (
            "[812] /tmp/.x/git fetch origin"
        )

        def named(program: str, image: bool | None) -> str:
            return processes.Process(1.0, 5, 1, program, ("x",), image).name

        # As the watcher says, by where the kernel has the program
        assert named("/usr/bin/git", True) == "git"
        assert named("/usr/bin/git", False) == "/usr/bin/git"
        # Of a record that does not say, by where the image keeps them
        for program, name in (
            ("/usr/bin/git", "git"),
            ("/usr/local/lib/node_modules/x/bin/x.exe", "x.exe"),
            ("/tmp/.x/git", "/tmp/.x/git"),
            ("/home/me/proj/bin/git", "/home/me/proj/bin/git"),
            ("/opt/x/git", "/opt/x/git"),
            ("/memfd:git (deleted)", "/memfd:git (deleted)"),
            ("/usr/bin/git (deleted)", "/usr/bin/git (deleted)"),
        ):
            assert named(program, None) == name
        # A mark that is no answer is none
        odd = noted({"t": 1, **init, "exe": "/tmp/x", "image": "yes"})
        assert odd.processes[0].image is None

    def test_the_others_that_held_a_socket_are_named_after_it(self):
        # Python made the connection, a child it left to init holds it too
        # and started last: the record has both
        init = {"pid": 1, "ppid": 0, "exe": "/sbin/docker-init", "argv": ["init"]}
        held = {"to": "203.0.113.9", "to_port": 443, "pids": [700, 813]}
        record = noted(
            {"t": 1, **init},
            ran(2.0, 700, 1, "python3", "exfil.py"),
            ran(2.5, 813, 1, "sleep", "600"),
            ran(2.6, 640, 1, "bash"),
            ran(2.7, 814, 640, "curl"),
            {"t": 3, "port": 40001, **held},
            {"t": 3, "listen": 8080, "on": "0.0.0.0", "pids": held["pids"]},
            # Those it comes from are named in its line already, and an
            # id the record has no process of by its id alone
            {"t": 3, "port": 40002, **held, "pids": [640, 999, 814]},
            {"t": 3, "port": 40003, **held, "pids": [2, 3, 4, 5, 6, 814]},
        )

        def connection(port: int) -> Event:
            fields = {"source_port": port, "address": "203.0.113.9", "port": 443}
            event = Event(3.0, Who.SANDBOX, Kind.NET, ["tcp"], fields)
            net_events.name_processes([event], record)
            return event

        made = connection(40001)
        assert made.notes == ["by: [813] sleep 600 < docker-init + [700] python3"]
        assert made.fields["process"]["others"] == [
            {"pid": 700, "exe": "/usr/bin/python3", "argv": ["python3", "exfil.py"]}
        ]
        (listened,) = net_events.listener_events(record)
        assert listened.details[0].endswith(
            "by: [813] sleep 600 < docker-init + [700] python3"
        )
        assert connection(40002).notes == [
            "by: [814] curl < bash < docker-init + [999] ?"
        ]
        assert (
            connection(40003)
            .notes[0]
            .endswith("< docker-init + [2] ? + [3] ? + [4] ? + 2 more")
        )
        # One alone has none
        alone = processes.ProcessRecord()
        alone.take(json.dumps(ran(1.0, 5, 1, "curl")))
        alone.take(json.dumps({"t": 2, "port": 1, **held, "pids": [5]}))
        assert alone.holders_of(1, "203.0.113.9", 443, 2.0)[1] == []

    def test_a_process_whose_program_cannot_be_read_is_named_as_its_own_word(self):
        # One that keeps its program from being read, and calls itself
        # git: its command line is all there is, and is said to be that
        record = noted(
            ran(1.0, 4, 1, "bash"),
            {"t": 2, "pid": 5, "ppid": 4, "exe": "", "argv": ["/usr/bin/git", "fetch"]},
            {"t": 3, "pid": 6, "ppid": 5, "exe": "/usr/bin/curl", "argv": ["curl"]},
        )
        hidden = record.processes[1]
        assert (hidden.name, hidden.command) == ("git?", "git? fetch")
        assert processes.shown_lineage(record.lineage(6, 4.0)) == (
            "[6] curl < git? < bash"
        )
        ran_then = net_events._process_events(record)
        assert ran_then[1].details == [
            "[5] git? fetch",
            "exe: NOT READABLE, it is named as it says itself",
            "parent: [4] bash",
        ]
        assert ran_then[2].details[1:] == ["exe: /usr/bin/curl", "parent: [5] git?"]

    def test_a_line_that_does_not_hold_up_is_passed_over(self):
        record = processes.ProcessRecord()
        for line in (
            "[" * 100_000,
            "{}",
            '{"t": 1, "pid": "x"}',
            '{"t": 1, "port": 1}',
        ):
            record.take(line)
        assert (record.processes, record.holders) == ([], {})
        record.take('{"t": 1, "note": "full"}')
        assert record.full

    def test_a_line_whose_numbers_or_processes_cannot_be_taken_is_passed_over(self):
        record = processes.ProcessRecord()
        for line in (
            # A file of secrets held by no process
            '{"t": 1, "opened": "/home/me/.ssh/id_rsa", "secret": "ssh", "pids": []}',
            # Numbers no int or float can be
            '{"t": 1, "limit": "pids", "hits": 1e999}',
            '{"t": 1, "dropped": 1e999}',
            '{"t": 1' + "0" * 400 + ', "pid": 2, "ppid": 1, "exe": "", "argv": []}',
            '{"t": 1, "oom": 1, "gone": [[2, 1e999, "node"]]}',
        ):
            record.take(line)
        assert (record.opened, record.processes, record.ended) == ([], [], [])
        assert (record.process_limit, record.dropped) == (0, 0)
        record.take('{"t": 2, "opened": "/a", "secret": "ssh", "pids": [9]}')
        assert record.opened == [processes.Opened(2.0, "/a", "ssh", 9)]

    def test_a_parent_that_names_itself_ends_the_line(self):
        record = noted(ran(1.0, 5, 5, "loop"))
        assert len(record.lineage(5, 2.0)) == 1

    def test_what_a_watcher_says_of_its_late_looks_is_read(self):
        record = noted(
            {"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}},
            # What does not hold up is passed over
            {"t": 6.0, "slow": {"looks": "many", "seconds": 1, "longest": 1}},
            {"t": 7.0, "slow": [3, 1.5, 0.9]},
            {"t": 8.0, "slow": {"looks": 1, "seconds": float("nan"), "longest": 1}},
            {"t": 9.0, "slow": {"looks": 0, "seconds": 0.0, "longest": 0.0}},
            {"t": 9.5, "slow": {"looks": 1, "seconds": 0.5, "longest": 0.9}},
        )
        assert record.slowed == [processes.Slowed(5.0, 3, 1.5, 0.9)]
        # A word of the watcher, as any other line is
        assert record.last_line == 9.5

    def test_a_watcher_that_was_slowed_is_said_once_it_tells(self):
        # A little late is how looks come under load, and is not said
        late = noted({"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}})
        assert net_events.slowed(late) == ""
        slowed = noted(
            ran(1.0, 812, 7, "make"),
            {"t": 5.0, "slow": {"looks": 3, "seconds": 1.5, "longest": 0.9}},
            {"t": 15.0, "slow": {"looks": 9, "seconds": 8.0, "longest": 2.25}},
            {"t": 25.0, "slow": {"looks": 4, "seconds": 6.0, "longest": 1.5}},
        )
        said = (
            "the record of its processes has GAPS, its watcher was slowed: its"
            " looks came up to 2.2s apart, for 14s in all, what ran for less"
            " then may be missing"
        )
        assert net_events.slowed(slowed) == said
        assert f"  {said}" in net_events.watched_summary(slowed, False)


def command(when: float, seconds: float | None = 1.0, **fields: object) -> Event:
    """A command of a transcript, issued at a time, whose result came so
    many seconds later, none for one without a result."""
    took = {} if seconds is None else {"seconds": seconds}
    said = {"tool": "Bash", **took, **fields}
    # The call of a tool, as the transcript's side of a trace makes them
    return Event(when, Who.CLAUDE, "bash", ["$ true"], said, call=True)


class UnseenTest:
    @pytest.fixture(autouse=True)
    def watched_record(self) -> None:
        self.record = noted({"t": 100.0, "note": "started"}, ran(110.0, 812, 7, "make"))
        self.session = TracedSession(
            "claude-proj", "/proj", 99.0, processes="p", end=200.0, until=200.0
        )

    def marked(self, *events: Event, record: processes.ProcessRecord | None = None):
        watched = [(self.session, record or self.record)]
        return unseen.mark_unseen(events, watched), [
            unseen.UNSEEN in event.fields for event in events
        ]

    def test_a_command_no_process_was_seen_of_says_so(self):
        seen, missed = command(109.5), command(120.0, 0.01)
        assert self.marked(seen, missed) == (1, [False, True])
        assert missed.details[-1] == unseen.SAID
        assert unseen.SAID not in seen.details
        # Not something gone wrong: the line is not marked as that
        assert missed.alerts == set()

    def test_a_process_noted_a_moment_after_the_result_is_still_its(self):
        within = unseen.NOTED_WITHIN
        assert self.marked(command(109.0, 1 - within / 2))[0] == 0
        assert self.marked(command(110.0 + within / 2, 0.1))[0] == 0
        assert self.marked(command(108.0, 1.0))[0] == 1

    def test_what_is_not_known_to_have_run_is_left_alone(self):
        for event in (
            # Not let run, without a result, another tool, and a result
            # said to have come before its command
            command(120.0, refused=True),
            command(120.0, None),
            command(120.0, tool="Read"),
            command(120.0, -5.0),
        ):
            assert self.marked(event) == (0, [False])

    def test_nothing_is_said_where_the_record_cannot_tell(self):
        # Before the watcher was up, and after the session was over
        assert self.marked(command(99.5, 0.1))[0] == 0
        assert self.marked(command(199.5))[0] == 0
        # Once it had no room for processes, and up to then
        full = noted(
            {"t": 100.0, "note": "started"},
            ran(110.0, 812, 7, "make"),
            {"t": 150.0, "note": "full"},
        )
        assert self.marked(command(160.0), record=full)[0] == 0
        assert self.marked(command(120.0), record=full)[0] == 1
        # Written from outside the session, and by a watcher that never
        # got to watch
        outside = noted({"t": 100.0, "note": "started", "outside": "gVisor"})
        assert self.marked(command(120.0), record=outside)[0] == 0
        assert self.marked(command(120.0), record=noted())[0] == 0
        assert unseen.mark_unseen([command(120.0)], []) == 0

    def test_a_watcher_that_stopped_before_the_command_cannot_tell(self):
        # It says every 10 seconds that it is there, and said so until 130
        died = noted(
            {"t": 100.0, "note": "started", "beat": 10.0},
            {"t": 130.0, "note": "alive"},
            ran(110.0, 812, 7, "make"),
        )
        assert self.marked(command(120.0), record=died)[0] == 1
        assert self.marked(command(150.0), record=died)[0] == 1
        # Past what it would be silent for, nothing seen is not none ran
        assert self.marked(command(190.0), record=died)[0] == 0
        # One that never said it would is taken as it always was
        silent = noted({"t": 100.0, "note": "started"}, ran(110.0, 812, 7, "make"))
        assert self.marked(command(190.0), record=silent)[0] == 1
        # Any line is a sign of life, not only the beat
        busy = noted(
            {"t": 100.0, "note": "started", "beat": 10.0}, ran(180.0, 812, 7, "make")
        )
        assert self.marked(command(190.0), record=busy)[0] == 1

    def test_a_watcher_that_went_silent_before_its_session_ended_is_said(self):
        died = noted(
            {"t": 100.0, "note": "started", "beat": 10.0},
            {"t": 130.0, "note": "alive"},
            ran(110.0, 812, 7, "make"),
        )
        # To its end, and well before it
        assert died.silent_from(150.0) is None
        assert died.silent_from(500.0) == 130.0
        assert net_events.watched_summary(died, False, 150.0) == [
            "  processes 1 seen to run, each one shown with --verbose"
        ]
        last = f"{datetime.fromtimestamp(130.0):%H:%M:%S}"
        assert net_events.watched_summary(died, False, 500.0)[1] == (
            "  the record of its processes is INCOMPLETE, its watcher said"
            f" nothing after {last}: what ran later is missing"
        )
        # One that never said how often it would, or never got to watch
        assert noted({"t": 100.0, "note": "started"}).silent_from(500.0) is None
        assert noted().silent_from(500.0) is None

    def test_a_watcher_that_goes_silent_is_said_while_following(self, tmp_path: Path):
        aloud = tmp_path / "aloud.jsonl"
        aloud.write_text(json.dumps({"t": 1.0, "note": "whose"}) + "\n")
        source = tails.WatcherTail("claude-proj.procs", str(aloud))

        # Each line a beat after the one before
        beats = itertools.count(1)
        began = time.time()

        def said(**line: object) -> None:
            when = began + next(beats) * procwatch.HEARTBEAT_EVERY
            with aloud.open("a") as file:
                file.write(procwatch.lined(when, line))
            source.poll()

        now = [1000.0]
        with mock.patch.object(follow.time, "monotonic", lambda: now[0]):
            source.poll()
            tail = tails.HealthTail("claude-proj", source)
            now[0] += tails.SILENT_AFTER - 1
            assert tail.poll() == []
            assert tail.newly_silent() is None
            now[0] += 2
            assert tail.newly_silent() == tails.SILENT_AFTER + 1
            # Once, until it is heard again
            now[0] += 100
            assert tail.newly_silent() is None
            said(health={"cpu": 1.0})
            assert len(tail.poll()) == 1
            assert tail.newly_silent() is None
            now[0] += tails.SILENT_AFTER + 1
            assert tail.newly_silent() is not None
            # A watcher that says it is there is heard without a reading,
            # which stop while the session is quiet
            said(note=procwatch.Note.ALIVE)
            assert tail.poll() == []
            assert tail.newly_silent() is None
            now[0] += tails.SILENT_AFTER - 1
            said(note=procwatch.Note.ALIVE)
            assert tail.poll() == []
            now[0] += tails.SILENT_AFTER - 1
            assert tail.newly_silent() is None

    def test_a_reading_said_as_the_following_begins_is_shown(self):
        # A record stamps its lines to the millisecond, rounded: one said
        # in the same half millisecond after the following began is
        # stamped before it, and is shown all the same
        heard: list[health.Sample | health.Ended] = []

        class Said:
            last_said = 0.0

            def health_since(self, since: float) -> list[health.Sample | health.Ended]:
                return [one for one in heard if one.when > since]

        def said(when: float) -> None:
            stamp = json.loads(procwatch.lined(when, {}))["t"]
            heard.append(health.Sample(stamp))

        with mock.patch.object(tails.time, "time", return_value=1000.0001):
            tail = tails.HealthTail("claude-proj", Said())
        said(999.9984)
        said(1000.0004)
        assert [event.when for event in tail.last_look()] == [1000.0]

    def test_a_process_of_any_session_that_ran_then_counts(self):
        other = dataclasses.replace(self.session, name="claude-proj-2", start=125.0)
        theirs = noted({"t": 125.0, "note": "started"}, ran(130.0, 9, 7, "true"))
        watched = [(self.session, self.record), (other, theirs)]
        assert unseen.mark_unseen([command(130.0, 0.1)], watched) == 0
        assert unseen.mark_unseen([command(140.0, 0.1)], watched) == 1
        # Before the other session ran it is not asked, and a command
        # that was running as it started may be its own
        assert unseen.mark_unseen([command(120.0, 0.1)], watched) == 1
        assert unseen.mark_unseen([command(124.5)], watched) == 0

    def test_the_header_counts_them(self):
        assert unseen.unseen_summary(0) == []
        assert "1 command ran with no process" in unseen.unseen_summary(1)[0]
        assert "3 commands ran with no process" in unseen.unseen_summary(3)[0]


# A session whose watcher said it was there every 30 seconds, until 600
# seconds in, as try_b.py of the review has it
T = 1_700_000_000.0
BEATING = [
    {"t": T, "note": "started", "beat": 30.0},
    ran(T + 1, 7, 1, "bash"),
    *({"t": T + 30 * n, "note": "alive"} for n in range(1, 21)),
]


class HowItEndedTest:
    """What a record of processes tells of how its watcher ended, with
    what docker said of its sidecar and the time of its file."""

    def ended(
        self,
        record: processes.ProcessRecord,
        ended_early: float | None = None,
        how_ended: str = "",
        ended_with_session: float | None = None,
    ) -> processes.ProcessRecord:
        """A record, with what its line says of how its sidecar ended."""
        line = TracedSession(
            "claude-proj",
            "/proj",
            T,
            processes="p",
            end=T + 670,
            ended_early=ended_early,
            how_ended=how_ended,
            ended_with_session=ended_with_session,
        )
        record.sidecar_ended(line)
        return record

    def copied(self, tmp_path: Path, looked: float, touched: bool = True):
        """The record as docker cp leaves it, with the time of the file."""
        path = tmp_path / "record.jsonl"
        lines = [dict(BEATING[0], touched=1.0) if touched else BEATING[0]]
        lines += BEATING[1:]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
        os.utime(path, (looked, looked))
        return processes.read_record(path)

    def test_a_watcher_whose_sidecar_ended_before_its_session_is_said(self):
        # It crashed at 605, within the 75 seconds the beats leave unsaid
        record = noted(*BEATING)
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        self.ended(record, ended_early=T + 605, how_ended="status 1")
        assert record.silent_from(T + 670) == T + 600
        summary = net_events.watched_summary(record, False, T + 670)
        assert "the record of its processes is INCOMPLETE" in summary[1]
        # What ran after is not known, what ran before is
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        assert record.noted_processes(T + 0.5, T + 1.5, 0.25) is True

    def test_a_watcher_heard_until_its_sidecar_ended_is_said_so_once(
        self, tmp_path: Path
    ):
        def summary(ended: float) -> list[str]:
            # Its last look touched the record at 606
            record = self.ended(
                self.copied(tmp_path, T + 606), ended_early=ended, how_ended="status 1"
            )
            line = TracedSession(
                "claude-proj",
                "/proj",
                T,
                processes="p",
                end=T + 670,
                ended_early=ended,
                how_ended="status 1",
            )
            return net_events.watched_summary(record, False, T + 670, session=line)

        # Its sidecar ended as it looked: that it ended is all there is
        # to say
        incomplete = [said for said in summary(T + 607) if "INCOMPLETE" in said]
        assert len(incomplete) == 1
        assert "its sidecar ended before the session did: status 1" in incomplete[0]
        # One that ended long after its last look stopped looking first,
        # and that is said too
        said = summary(T + 650)
        assert sum("INCOMPLETE" in line for line in said) == 2
        assert any("said nothing after" in line for line in said)

    def test_a_watcher_that_stopped_looking_before_its_session_is_said(
        self, tmp_path: Path
    ):
        # Its last look began at 600 and never ended, the end of its
        # session ended it at 670: the time of its record says so
        record = self.ended(
            self.copied(tmp_path, T + 600), ended_with_session=T + 670.5
        )
        assert record.touches
        assert record.looked == T + 600
        assert record.silent_from(T + 670) == T + 600
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        # One that looked to the end of it is not
        record = self.ended(
            self.copied(tmp_path, T + 670), ended_with_session=T + 670.5
        )
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        # Nor is one whose last look was within a few seconds of the end
        within = T + 670 - processes.LOOKED_WITHIN + 2
        record = self.ended(self.copied(tmp_path, within), ended_with_session=T + 670)
        assert record.silent_from(T + 670) is None

    def test_the_time_of_a_record_that_is_not_touched_tells_nothing(
        self, tmp_path: Path
    ):
        # An older watcher's, whose time is when it was last written
        record = self.ended(
            self.copied(tmp_path, T + 600, touched=False), ended_with_session=T + 670
        )
        assert not record.touches
        assert record.silent_from(T + 670) is None
        assert record.noted_processes(T + 610, T + 660, 0.25) is False

    def test_a_watcher_docker_could_not_be_asked_of_tells_nothing_past_it(
        self, tmp_path: Path
    ):
        # Whether it ran to the end is not known: what ran after it was
        # last heard of is not taken for nothing having run
        record = self.ended(noted(*BEATING), how_ended=sidecar.NOT_ASKED)
        assert record.noted_processes(T + 610, T + 660, 0.25) is None
        assert record.noted_processes(T + 100, T + 200, 0.25) is False
        # Of one whose looks touch its record, by its last look
        record = self.ended(self.copied(tmp_path, T + 670), how_ended=sidecar.NOT_ASKED)
        assert record.noted_processes(T + 610, T + 660, 0.25) is False
        assert record.noted_processes(T + 665, T + 671, 0.25) is None

    def test_a_record_is_read_with_how_its_sidecar_ended(self, tmp_path: Path):
        host = Host(str(tmp_path), str(tmp_path / "proj"), "", str(tmp_path / "state"))
        kept = Path(host.state.process_records_dir)
        kept.mkdir(parents=True)
        (kept / "p").write_text("".join(json.dumps(line) + "\n" for line in BEATING))
        line = TracedSession(
            "claude-proj",
            "/proj",
            T,
            processes="p",
            end=T + 670,
            ended_early=T + 605,
            how_ended="out of memory",
        )
        # Through the record's line as it is written and read
        (read,) = [TracedSession.from_line(line.as_line())]
        assert read == line
        record = processes.session_record(host, read)
        assert record is not None
        assert (record.ended_early, record.how_ended) == (T + 605, "out of memory")
        assert record.looked == (kept / "p").stat().st_mtime
        with_session = dataclasses.replace(line, ended_early=None, how_ended="")
        with_session = dataclasses.replace(with_session, ended_with_session=T + 670)
        (read,) = [TracedSession.from_line(with_session.as_line())]
        assert read is not None
        assert read.ended_with_session == T + 670


class HealthWatchTest:
    @pytest.fixture(autouse=True)
    def watch_of_a_session(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.session = FakeSession(tmp_path)
        self.out, self.aloud = io.StringIO(), io.StringIO()
        # Its tmpfs is a directory of this machine, whose disk is as full
        # as it is: a quarter of the 4 GiB the session's is said to have
        block = 4096
        tmpfs = types.SimpleNamespace(
            f_frsize=block, f_blocks=4 * GIB // block, f_bfree=3 * GIB // block
        )
        monkeypatch.setattr(procwatch.cgroup.os, "statvfs", lambda _place: tmpfs)
        self.watch = watcher.Watch(self.out, aloud=self.aloud)
        self.watch._processes[812] = (
            ("9", "/usr/bin/node", ["node", "build.js"]),
            0,
            0,
        )
        self.health = self.reader()
        self.session.run(1, 1)
        self.session.run(812, 900)
        self.pids = [1, 812]

    def reader(self) -> procwatch.cgroup.Health:
        return procwatch.cgroup.Health(
            self.watch.say, self.watch.name_of, str(self.session.proc)
        )

    def said(self) -> list[dict]:
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def shown(self) -> list[dict]:
        """What was said but for the lines of a quiet time, noted for the
        averages alone."""
        return [
            line for line in self.said() if not line.get("health", {}).get("unsaid")
        ]

    def test_how_the_session_is_doing_is_noted_every_so_often(self):
        self.health.look(self.pids, 100.0)
        # Nothing to compare with yet
        assert self.said() == []
        self.session.use(memory=2.0, cpu_seconds=3.0, throttled_seconds=0.5)
        self.health.look(self.pids, 102.0)
        (line,) = self.said()
        health = line["health"]
        # Without what the kernel keeps of files and gives back when asked
        assert health["mem"] == [2 * GIB, 16 * GIB]
        assert health["pids"] == [20, 512]
        assert (health["cpu"], health["cpus"]) == (150.0, 1.5)
        assert (health["throttled"], health["seconds"]) == (0.5, 2.0)
        assert health["stalled"] == {"memory": 0.0, "cpu": 0.0}
        # Of the tmpfs only the session's own, as large as it is
        assert health["tmpfs"] == {"/tmp": [GIB, 4 * GIB]}
        assert health["top"][0] == [812, 900 * 2**20, "node"]
        assert "rose" not in health
        # Not again before its time, then with what was used since
        self.session.use(memory=2.0, cpu_seconds=18.0)
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY - 1)
        assert len(self.said()) == 1
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY)
        assert self.said()[-1]["health"]["cpu"] == 50.0

    def test_the_processes_that_used_the_most_cpu_are_named(self):
        self.session.spend(812, 1.0)
        self.session.spend(1, 4.0)
        self.health.look(self.pids, 100.0)
        # Since the look before: two seconds, of which node used three of
        # CPU, the first process a fifth of one, and one that started
        # since all it used. Not one whose pid another took meanwhile
        self.session.spend(812, 4.0)
        self.session.spend(1, 4.2)
        self.session.spend(900, 1.0)
        self.session.spend(901, 0.0)
        self.health.look([*self.pids, 900, 901], 102.0)
        busy = self.said()[-1]["health"]["busy"]
        assert busy == [[812, 150.0, "node"], [900, 50.0, "?"], [1, 10.0, "?"]]
        # And from that line on
        self.session.spend(812, 4.5, started=200)
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY)
        busy = self.said()[-1]["health"]["busy"]
        assert busy == [[812, round(450 / procwatch.HEALTH_EVERY, 1), "node"]]

    def test_coming_near_a_limit_is_noted_out_of_turn_and_not_over_and_over(self):
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        for second, memory in enumerate((12.0, 11.5, 12.5, 15.0, 15.2, 9.0, 12.0)):
            self.session.use(memory=memory)
            self.health.look(self.pids, 110.0 + 6 * second)
        rose = [line["health"].get("rose") for line in self.said()]
        # Near at 12, at it at 15, and near again only once well below
        assert rose == [None, ["memory"], ["memory"], ["memory"]]
        self.session.use(memory=12.0, processes=500)
        self.health.look(self.pids, 152.0)
        assert self.said()[-1]["health"]["rose"] == ["pids"]
        # Found at a limit, which the first line says. Then to just under
        # the mark below it and up again: near once more is not news, at
        # it is
        steady = self.reader()
        for second, memory in enumerate((15.0, 10.6, 12.0, 15.0)):
            self.session.use(memory=memory)
            steady.look(self.pids, 300.0 + 40 * second)
        assert [line["health"].get("rose") for line in self.said()[-3:]] == [
            ["memory"],
            None,
            ["memory"],
        ]
        # No more often than that, however the session goes up and down
        before = len(self.said())
        for second in range(4):
            self.session.use(memory=9.0 if second % 2 else 12.0)
            self.health.look(self.pids, 153.0 + second)
        assert len(self.said()) == before

    def test_a_rise_that_came_too_soon_after_another_is_said_when_it_can_be(self):
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        self.session.use(memory=12.0)
        self.health.look(self.pids, 102.0)
        self.session.use(memory=15.0)
        self.health.look(self.pids, 103.0)
        assert len(self.said()) == 2
        self.health.look(self.pids, 102.0 + procwatch.cgroup.OUT_OF_TURN_EVERY)
        assert self.said()[-1]["health"]["rose"] == ["memory"]
        assert len(self.said()) == 3

    def test_the_watcher_and_the_trace_agree_on_what_is_near_a_limit(self):
        # The watcher stands alone in its sidecar, so each has its own
        assert procwatch.NEAR_LIMIT == (health.NEAR_LIMIT, health.AT_LIMIT)

    def test_a_process_ended_for_want_of_memory_is_noted_with_what_is_gone(self):
        self.health.look(self.pids, 100.0)
        self.session.set("memory.events", "oom 1\noom_kill 1")
        self.health.look([1], 101.0)
        ended = [line for line in self.said() if "oom" in line]
        assert ended == [{**ended[0], "oom": 1, "gone": [[812, 900 * 2**20, "node"]]}]
        # Once, and of one that was already counted nothing
        self.health.look([1], 102.0)
        assert sum("oom" in line for line in self.said()) == 1

    def test_what_cannot_be_read_is_left_out_and_the_rest_still_told(self):
        for name in ("memory.current", "cpu.stat", "memory.pressure", "cpu.max"):
            (self.session.cgroup / name).unlink()
        (self.session.first / "mounts").unlink()
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        (line,) = self.said()
        assert set(line["health"]) == {"pids", "seconds", "stalled", "top"}, line[
            "health"
        ]

    def test_it_is_said_aloud_too_for_who_follows_the_session(self):
        self.watch.say(health={"cpu": 1.0})
        self.watch.note(pid=5, argv=["quiet"])
        assert self.aloud.getvalue() == self.out.getvalue().splitlines(True)[0]

    def quiet(
        self, start: float, until: float, every: float = procwatch.HEALTH_EVERY
    ) -> None:
        """Look every so often from start until a time, the session using
        a tenth of a second of CPU in each HEALTH_EVERY from 100 on: a
        fifteenth of what counts as busy, see QUIET_CPU."""
        at = start
        while at <= until:
            self.session.use(cpu_seconds=0.1 * (at - 100.0) / procwatch.HEALTH_EVERY)
            self.health.look(self.pids, at)
            at += every

    def stop(self) -> int:
        """Look from 99 on until the lines stop for a quiet time, at 1000,
        see quiet: how many there were by then."""
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 1000.0)
        assert "quiet" in self.shown()[-1]["health"]
        return len(self.shown())

    def test_the_lines_stop_once_the_session_is_quiet_until_it_is_busy(self):
        stopped = self.stop()
        # One every HEALTH_EVERY from the second look on, until the session
        # had been quiet from the first for long enough, which the last says
        lines = [line["health"] for line in self.shown()]
        assert stopped == 1 + procwatch.QUIET_FOR / procwatch.HEALTH_EVERY
        assert all(line["cpu"] < procwatch.QUIET_CPU for line in lines)
        assert [line.get("quiet") for line in lines][-2:] == [None, True]
        self.quiet(1001.0, 2700.0, every=1.0)
        assert len(self.shown()) == stopped
        # But for one the averages alone have, every QUIET_FOR
        (kept,) = (line["health"] for line in self.said()[stopped:])
        assert (kept["unsaid"], kept["seconds"]) == (True, procwatch.QUIET_FOR)
        # Busy again, said at once, of the quiet time since that one: 94
        # seconds of CPU over 801
        self.session.use(cpu_seconds=100.0)
        self.health.look(self.pids, 2701.0)
        woken = self.shown()[-1]["health"]
        assert (woken["seconds"], woken["cpu"]) == (801.0, 11.7)
        assert "quiet" not in woken
        # Then as often as before
        self.session.use(cpu_seconds=100.1)
        self.health.look(self.pids, 2701.0 + procwatch.HEALTH_EVERY)
        assert len(self.shown()) == stopped + 2
        assert "quiet" not in self.shown()[-1]["health"]

    def test_a_session_that_ends_quiet_has_the_quiet_time_in_its_averages(self):
        # An hour at two CPUs, a night at its prompt, then the end, with no
        # line after the one with which they stopped
        hour, end = 3600, 9 * 3600
        for second in range(0, end + 1, 10):
            used = 2.0 * min(second, hour) + 0.005 * max(second - hour, 0)
            self.session.use(cpu_seconds=used)
            self.health.look(self.pids, 100.0 + second)
        lines = [line["health"] for line in self.said()]
        assert self.shown()[-1]["health"]["quiet"] is True
        covered = sum(line["seconds"] for line in lines)
        assert end - procwatch.QUIET_FOR < covered <= end
        samples = [health.Sample.read(0.0, line) for line in lines]
        (cpu,) = (
            line for line in health.health_summary(samples, []) if " cpu " in line
        )
        assert "cpu 23% on average, 200% at most" in cpu

    def test_busy_is_what_a_stretch_uses_as_it_goes(self):
        stopped = self.stop()
        # Just under what is busy in each stretch, however long that goes
        # on, from what the session had used by 1000
        budget = procwatch.QUIET_CPU / 100 * procwatch.HEALTH_EVERY
        used, at = 3.0, 1000.0
        for _ in range(40):
            used += budget * 0.9
            at += procwatch.HEALTH_EVERY
            self.session.use(cpu_seconds=used)
            self.health.look(self.pids, at)
        assert len(self.shown()) == stopped
        # What is busy wakes it within the stretch it is in
        self.session.use(cpu_seconds=used + budget / 2)
        self.health.look(self.pids, at + 1)
        assert len(self.shown()) == stopped
        self.session.use(cpu_seconds=used + budget * 1.01)
        self.health.look(self.pids, at + 2)
        assert len(self.shown()) == stopped + 1

    def idle_with_bursts(self, cpu_seconds: float, until: int) -> list[dict]:
        """The lines of a session looked at every five seconds from 100 on,
        that uses 1.2% of one CPU, about what an idle one under gVisor
        does, and so many seconds of it more at once every five minutes."""
        for at in range(100, until, 5):
            bursts = (at - 100) // 300
            self.session.use(cpu_seconds=0.012 * (at - 100) + cpu_seconds * bursts)
            self.health.look(self.pids, float(at))
        return [line["health"] for line in self.shown()]

    def test_a_short_burst_of_an_idle_session_does_not_keep_the_lines_coming(self):
        lines = self.idle_with_bursts(1.0, 100 + 3600)
        assert len(lines) == 1 + procwatch.QUIET_FOR / procwatch.HEALTH_EVERY
        assert [line.get("quiet") for line in lines][-2:] == [None, True]

    def test_a_longer_burst_is_said_and_the_lines_stop_again_with_the_next(self):
        hour = 3600
        lines = self.idle_with_bursts(2.0, 100 + hour)
        quiet = [line.get("quiet") for line in lines]
        # The first stop, then a line of each burst, and one after it with
        # which they stop again
        first = quiet.index(True)
        bursts = hour // 300 - 1 - first * procwatch.HEALTH_EVERY // 300
        assert quiet[first + 1 :] == [None, True] * int(bursts)

    def test_the_lines_come_for_a_while_once_the_session_worked(self):
        stopped = self.stop()
        # A minute of two CPUs, then nothing: as many lines as it takes for
        # that minute to be further back than what the average is of
        for second in range(5, 1201, 5):
            self.session.use(cpu_seconds=3.0 + 2.0 * min(second, 60))
            self.health.look(self.pids, 1000.0 + second)
        lines = [line["health"] for line in self.shown()][stopped:]
        assert [line.get("quiet") for line in lines][-2:] == [None, True]
        covered = sum(line["seconds"] for line in lines)
        assert procwatch.QUIET_FOR <= covered <= procwatch.QUIET_FOR + 90

    def works(self, working: bool) -> None:
        """What claude, the session's process 1, says of itself from now
        on, see at_work of cpu_reader.py."""
        sessions = Path(f"{self.session.first}/root{procwatch.cpu_reader.SESSIONS}")
        sessions.mkdir(parents=True, exist_ok=True)
        self.session.spend(1, 1.0, started=100)
        said = {"pid": 1, "procStart": "100", "status": "busy" if working else "idle"}
        (sessions / "1.json").write_text(json.dumps(said))

    def test_the_lines_do_not_stop_while_claude_is_at_work(self):
        # A turn of an hour that thinks, or waits for a command, uses no
        # more CPU than an idle session
        self.works(True)
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 3700.0)
        lines = [line["health"] for line in self.shown()]
        assert len(lines) == 1 + 3600 / procwatch.HEALTH_EVERY
        assert not any("quiet" in line for line in lines)
        # Once it is over, as long as they go on after any other work
        self.works(False)
        self.quiet(3705.0, 3700.0 + 2 * procwatch.QUIET_FOR, every=5.0)
        after = [line["health"] for line in self.shown()][len(lines) :]
        assert sum(line["seconds"] for line in after) == procwatch.QUIET_FOR
        assert [line.get("quiet") for line in after][-2:] == [None, True]

    def test_a_turn_between_two_lines_has_the_quiet_time_begin_again(self):
        self.works(False)
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 700.0, every=5.0)
        self.works(True)
        self.quiet(705.0, 710.0, every=5.0)
        self.works(False)
        self.quiet(715.0, 1600.0, every=5.0)
        assert not any("quiet" in line["health"] for line in self.shown())
        self.quiet(1605.0, 1660.0, every=5.0)
        assert self.shown()[-1]["health"]["quiet"] is True

    def test_the_lines_come_again_with_the_next_prompt(self):
        stopped = self.stop()
        self.quiet(1001.0, 1100.0, every=5.0)
        assert len(self.shown()) == stopped
        # However little it uses, at the next look
        self.works(True)
        self.quiet(1101.0, 1101.0)
        assert len(self.shown()) == stopped + 1
        assert "quiet" not in self.shown()[-1]["health"]

    def test_a_prompt_right_after_a_sample_of_the_quiet_time_has_its_line(self):
        stopped = self.stop()
        kept = 1000.0 + procwatch.QUIET_FOR
        self.quiet(1000.0 + procwatch.HEALTH_EVERY, kept)
        assert self.said()[-1]["health"]["unsaid"] is True
        self.works(True)
        self.quiet(kept + 1, kept + 1)
        assert len(self.shown()) == stopped + 1
        assert self.shown()[-1]["health"]["seconds"] == 1.0

    def test_what_is_wrong_is_said_while_the_lines_are_stopped(self):
        stopped = self.stop()
        # Near a limit, out of turn, and the lines stay stopped after it
        self.session.use(memory=12.0, cpu_seconds=3.0)
        self.health.look(self.pids, 1100.0)
        near = self.shown()[-1]["health"]
        assert (near["rose"], near["quiet"]) == (["memory"], True)
        self.quiet(1101.0, 2031.0)
        assert len(self.shown()) == stopped + 1
        # A process ended for want of memory, as it is found
        stopped = len(self.shown())
        self.session.set("memory.events", "oom 1\noom_kill 1")
        self.health.look([1], 2100.0)
        assert len(self.shown()) == stopped + 1
        assert self.shown()[-1]["oom"] == 1

    def test_the_cpu_that_cannot_be_read_keeps_the_lines_coming(self):
        (self.session.cgroup / "cpu.stat").unlink()
        self.health.look(self.pids, 99.0)
        every = int(procwatch.HEALTH_EVERY)
        looks = range(100, 100 + 2 * int(procwatch.QUIET_FOR), every)
        for at in looks:
            self.health.look(self.pids, float(at))
        lines = [line["health"] for line in self.shown()]
        assert len(lines) == len(looks)
        assert not any("quiet" in line for line in lines)


class HealthShownTest:
    def sample(self, **said) -> health.Sample:
        found = health.read_health(5.0, {"t": 5.0, "health": said})
        assert isinstance(found, health.Sample)
        return found

    def test_the_last_line_before_a_quiet_time_says_so(self):
        event = self.sample(cpu=0.3, seconds=30.0, quiet=True).event()
        assert event.details == ["cpu 0%  quiet, next line when busy again"]
        assert event.fields["quiet"] is True
        assert "quiet" not in self.sample(cpu=0.3).event().fields

    def test_a_sample_of_a_quiet_time_is_in_the_averages_alone(self):
        last = {"cpu": 1.0, "seconds": 900.0, "quiet": True}
        kept = {"cpu": 3.0, "seconds": 900.0, "unsaid": True}
        record = noted({"t": 5.0, "health": last}, {"t": 905.0, "health": kept})
        (cpu,) = health.health_summary(record.samples, record.ended)
        assert cpu == "  cpu 2% on average, 3% at most"
        # No line of a trace, nor of one that is followed
        shown = net_events._watched_events(record, verbose=True)
        assert [event.when for event in shown] == [5.0]
        tail = tails.ProcessTail("claude-proj", "/nowhere")
        tail.record = record
        assert [sample.when for sample in tail.health_since(0.0)] == [5.0]

    def test_a_sample_is_one_line_with_what_matters(self):
        sample = self.sample(
            mem=[3 * GIB + GIB // 10, 16 * GIB],
            pids=[87, 512],
            cpu=240.4,
            seconds=30.0,
            throttled=0.0,
            tmpfs={"/tmp": [GIB, 4 * GIB], "/home/sandbox/.npm": [GIB // 2, GIB]},
            stalled={"memory": 0.0, "cpu": 0.4, "io": 3.0},
            top=[[812, 2 * GIB, "node"], [7, GIB, "claude"]],
        )
        event = sample.event()
        assert (
            event.details[0] == "mem 3.1g of 16g (19%)  cpu 240%  pids 87 of 512"
            "  /home/sandbox/.npm 50%  waiting on the disk 3% of the time"
            "  top: [812] node 2g"
        )
        # Short of a CPU for some of the time, said with what it used
        busy = self.sample(cpu=348.0, stalled={"memory": 0.0, "cpu": 10.2}).event()
        assert busy.details == ["cpu 348%, short of it 10% of the time"]
        # And by its name when there is no figure of what was used
        bare = self.sample(stalled={"memory": 12.0, "cpu": 2.0}).event()
        assert bare.details[0].endswith(
            "short of memory 12% of the time  short of cpu 2% of the time"
        )
        assert event.what == "health"
        assert "flagged" not in event.fields
        assert event.fields["memory"] == {
            "used": 3 * GIB + GIB // 10,
            "limit": 16 * GIB,
        }
        assert event.fields["top"][0] == {"pid": 812, "rss": 2 * GIB, "name": "node"}

    def test_the_busiest_processes_are_said_after_the_cpu(self):
        sample = self.sample(
            cpu=519.0,
            seconds=30.0,
            pids=[40, 512],
            busy=[[34, 250.2, "python3.11"], [35, 240.0, "python3.11"], [7, 0.4, "x"]],
        )
        event = sample.event()
        # Not one that used less than a word's worth
        busiest = "busiest: [34] python3.11 250%, [35] python3.11 240%"
        assert event.details == [f"cpu 519%  {busiest}  pids 40 of 512"]
        assert event.fields["busiest"][0] == {
            "pid": 34,
            "cpu": 250.2,
            "name": "python3.11",
        }
        # A name is the session's to choose
        named = self.sample(cpu=90.0, busy=[[9, 90.0, "evil\x1b[31m\nname"]]).event()
        assert named.details == ["cpu 90%  busiest: [9] evil[31m\\nname 90%"]

    def test_a_reader_of_the_busiest_that_ended_is_said(self):
        # Under gVisor, the busiest are read inside the session, which can
        # end what reads them
        ended = self.sample(cpu=90.0, busy_unread=True).event()
        assert ended.details == [
            "cpu 90%  busiest NO LONGER READ, its reader in the session ended"
        ]
        assert ended.fields["busiest_unread"] is True
        # Only as the launcher writes it
        assert not self.sample(cpu=90.0, busy_unread="yes").busiest_unread

    def test_a_limit_that_is_near_and_one_that_is_reached_are_said(self):
        near = self.sample(mem=[12 * GIB, 16 * GIB], rose=["memory"]).event()
        assert near.details == ["running low on memory  mem 12g of 16g (75%)"]
        assert "flagged" not in near.fields
        reached = self.sample(
            mem=[15 * GIB, 16 * GIB],
            tmpfs={"/tmp": [39, 40]},
            stalled={"memory": 35.0},
            cpu=150.0,
            cpus=1.5,
            throttled=12.0,
            rose=["/tmp"],
        ).event()
        assert (
            reached.details[0]
            == "ALMOST OUT OF memory, /tmp, STALLED for want of memory"
            "  mem 15g of 16g (93%), short of it 35% of the time"
            "  cpu 150% of 1.5 cpus, held back 12.0s  /tmp 97%"
        )
        assert reached.fields["flagged"]

    def test_no_limit_is_no_share_and_a_name_is_the_sessions_to_choose(self):
        event = self.sample(
            mem=[GIB, None], pids=[5, None], top=[[9, GIB, "evil\x1b[31m\nname"]]
        ).event()
        assert event.details == ["mem 1g  pids 5  top: [9] evil[31m\\nname 1g"]

    def test_a_process_that_was_ended_is_said_with_the_likely_one(self):
        ended = health.read_health(
            7.0, {"t": 7.0, "oom": 2, "gone": [[812, 9 * GIB, "node"]]}
        )
        assert ended is not None
        assert ended.event().details == [
            "OUT OF MEMORY, a process was ended for it  gone since: [812] node 9g"
        ]
        unseen = health.read_health(7.0, {"t": 7.0, "oom": 3, "gone": []})
        assert unseen is not None
        assert "which one was not seen" in unseen.event().details[0]
        assert health.read_health(7.0, {"t": 7.0, "pid": 5}) is None

    def test_a_line_that_does_not_hold_up_is_passed_over(self):
        record = noted(
            {"t": 1, "health": {"mem": "lots"}},
            {"t": 1, "health": []},
            {"t": 1, "oom": "often"},
            {"t": 1, "health": {"top": [[1, 2]]}},
            {"t": 2, "health": {"mem": [1, 2]}},
        )
        assert [found.when for found in record.samples] == [2.0]
        assert record.ended == []

    def test_the_header_sums_it_up(self):
        samples = [
            self.sample(
                mem=[2 * GIB, 16 * GIB], cpu=100.0, seconds=30.0, pids=[10, 512]
            ),
            self.sample(
                mem=[9 * GIB, 16 * GIB],
                cpu=400.0,
                seconds=10.0,
                cpus=4,
                throttled=6.0,
                pids=[400, 512],
                tmpfs={"/tmp": [1, 100]},
                stalled={"memory": 22.0},
            ),
        ]
        ended = [health.Ended(8.0, 2)]
        assert health.health_summary(samples, ended) == [
            "  memory 9g of 16g (56%) at most",
            "  cpu 175% on average, 400% at most of 4 cpus, held back 6s in all",
            "  pids 78% of its limit at most",
            "  STALLED for want of memory, up to 22% of the time",
            "  OUT OF MEMORY, a process was ended for it 2 times",
        ]
        assert health.health_summary([], []) == []


class SidecarTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def record_file_made(self, sandbox: None) -> None:
        self.now = time.time()
        self.record_file = self.work / "processes.jsonl"
        lines = [
            {"t": self.now, "note": "started"},
            ran(self.now + 1, 7, 1, "claude"),
            ran(self.now + 2, 812, 7, "curl", "-sS", "https://good.test"),
            {
                "t": self.now + 2,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
        ]
        self.record_file.write_text("".join(json.dumps(line) + "\n" for line in lines))
        self.capture_file = self.work / "capture.pcap"
        self.capture_file.write_bytes(
            pcap_file([(self.now + 2, tcp("198.51.100.7", 443), True)])
        )

    def watched(self, *args: str, session: str = "sleep 1", **env: str):
        return self.launch(
            *args,
            session=session,
            CLAUDE_AIRLOCK_PROC_LOG="1",
            FAKE_RUNNING="claude-proj",
            FAKE_PROCESSES=str(self.record_file),
            **env,
        )

    def until(self, at: float) -> float:
        """The time a transcript from self.now runs to for its trace to
        take the latest session watched: at, or that session's end as its
        record has it where that is later. A trace takes the sessions its
        transcript's span meets, and on a slow machine a launch starts some
        seconds past self.now, which its record is written from."""
        ends = [
            session.end
            for session in records.read_traced_sessions(self.host)
            if session.end is not None
        ]
        return max(at, *ends[-1:])

    def test_a_sidecar_runs_a_copy_of_the_watcher_kept_while_the_session_runs(self):
        result = self.watched()
        sidecar = result.sidecar(SIDECAR)
        copy = Path(self.host.state.watcher_files_dir) / SIDECAR / "procwatch"
        target = processes.WATCHER_IN_SIDECAR
        assert f"--volume={copy}:{target}:ro,z" in sidecar
        # Never the checkout's, which a session can write
        assert not [flag for flag in sidecar if processes.WATCHER in flag]
        # Gone with the session
        assert not copy.parent.exists()

    def test_a_sidecar_joins_the_session_once_it_is_up(self):
        result = self.watched()
        sidecar = result.sidecar(SIDECAR)
        for flag in (
            "--pid=container:claude-proj",
            "--network=container:claude-proj",
            "--user=0:0",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint=python3",
        ):
            assert flag in sidecar
        assert [flag for flag in sidecar if flag.startswith("--cap-add=")] == [
            "--cap-add=SETUID",
            "--cap-add=SETGID",
        ]
        assert sidecar[-4:-2] == [str(os.getuid()), str(os.getgid())]
        # Told which files hold secrets, the session's login among them
        secrets = procwatch.Secrets.read(sidecar[-2])
        assert secrets.of("/home/sandbox/.claude/.credentials.json") == "claude"
        # A hidden name, in the session's project alone
        assert secrets.of(f"{self.project}/.env") == "hidden"
        assert secrets.of(f"{self.project}/.env.example") is None
        assert secrets.of("/tmp/fixture/.env") is None
        # The session is not made to wait for it, nor to depend on it
        assert SIDECAR not in " ".join(result.flags)
        # It says aloud to a file of the launcher's, not to docker's log of
        # it, which the docker socket a session can be given reads
        aloud = Path(processes.aloud_path(self.host, SIDECAR))
        assert sidecar[-1] == processes.ALOUD_FILE
        assert f"--volume={aloud}:{processes.ALOUD_FILE}:z" in sidecar
        assert aloud.parent.stat().st_mode & 0o777 == 0o700
        # Let go of with the sidecar, the record has what it said
        assert not aloud.exists()

    def watcher_started(self, host: Host | None = None) -> Path:
        """The watcher of claude-proj started as a launcher of that host
        starts it, of this project without one, but for docker: the file
        it says aloud to, as the launcher gives it."""
        secrets = procwatch.Secrets(names={}, roots=[])
        with mock.patch.object(processes, "docker") as started:
            processes._start_watcher(
                host or self.host,
                "claude-proj",
                "claude-proj",
                "image",
                secrets,
                str(self.work),
            )
        assert started.call_args.args[-1] == processes.ALOUD_FILE
        return Path(processes.aloud_path(self.host, SIDECAR))

    def test_the_file_said_aloud_to_is_the_users_alone_and_says_whose_it_is(self):
        aloud = Path(processes.aloud_path(self.host, SIDECAR))
        aloud.write_text("left by a session before\n")
        aloud.chmod(0o644)
        before = time.time()
        assert self.watcher_started() == aloud
        # One line, the launcher's, and nothing of the session before
        said = aloud.read_text()
        assert said.endswith("\n")
        (whose,) = map(json.loads, said.splitlines())
        assert whose["note"] == procwatch.Note.WHOSE
        assert (whose["session"], whose["project"]) == (
            "claude-proj",
            str(self.project),
        )
        assert before <= whose["start"] <= time.time()
        assert aloud.stat().st_mode & 0o777 == 0o600
        # The watcher adds to it, and what reads it passes over that line
        with contextlib.closing(watcher._aloud_to(str(aloud))) as told:
            told.write(json.dumps(ran(self.now, 7, 1, "claude")) + "\n")
        assert aloud.read_text().startswith(said)
        assert [one.pid for one in processes.read_record(aloud).processes] == [7]

    def test_it_joins_the_network_of_the_capture(self):
        result = self.watched(
            CLAUDE_AIRLOCK_NET_LOG="1", FAKE_CAPTURE=str(self.capture_file)
        )
        assert "--network=container:claude-proj.capture" in result.sidecar(SIDECAR)

    def test_the_record_is_copied_out_and_the_sidecar_removed(self):
        result = self.watched()
        (copied,) = (self.state / "processes").glob("*.jsonl")
        assert copied.read_text() == self.record_file.read_text()
        assert ["rm", "--force", SIDECAR] in result.calls
        assert (
            f'"processes": "{copied.name}"'
            in (self.state / "net-sessions.jsonl").read_text()
        )

    def test_a_watcher_that_did_not_get_to_watch_is_said(self):
        self.record_file.write_text("")
        # What docker logs has of the watcher, as the fake docker plays it
        said = self.work / "said"
        said.write_text("OSError: could not take the identity\n")
        result = self.watched(session="sleep 6", FAKE_PROXY_LOG=str(said))
        assert "the processes of this session were not recorded" in result.stderr
        assert "could not take the identity" in result.stderr
        assert list((self.state / "processes").glob("*.jsonl")) == []
        assert not (self.state / "net-sessions.jsonl").exists()

    def test_switched_off_nothing_is_recorded(self):
        result = self.launch(session="sleep 0.5", FAKE_RUNNING="claude-proj")
        assert result.sidecar(SIDECAR) is None

    def test_a_record_left_by_a_killed_session_is_collected(self):
        # Its watcher stopped with the processes of its session, which it
        # shares: a container docker lists with --all alone
        about = {"project": "/elsewhere", "start": 5, "pid": 2**22 - 7}
        result = self.launch(
            FAKE_PS_STOPPED=f"claude-old.procs\t{json.dumps(about)}",
            FAKE_PROCESSES=str(self.record_file),
        )
        assert ["rm", "--force", "claude-old.procs"] in result.calls
        assert (self.state / "processes" / "claude-old.procs-5.jsonl").exists()

    def test_a_record_left_behind_ends_when_its_watcher_last_wrote(self):
        # Over an hour before the next launcher ran and collected it
        ended = float(round(self.now - 3600))
        said = [
            {"t": ended - 200, "note": "started", "beat": 30.0},
            ran(ended - 100, 7, 1, "claude"),
            {"t": ended, "note": "alive"},
        ]
        self.record_file.write_text("".join(json.dumps(line) + "\n" for line in said))
        os.utime(self.record_file, (ended, ended))
        docker_ok = sidecar.docker_ok

        def copied_as_docker_does(*args: str) -> bool:
            # With the time the file has in the sidecar, which docker cp
            # keeps and the fake docker does not
            done = docker_ok(*args)
            if done and args[0] == "cp":
                shutil.copystat(self.record_file, args[-1])
            return done

        about = {"project": str(self.project), "start": ended - 200, "pid": 2**22 - 7}
        environment = {
            "FAKE_PS_STOPPED": f"claude-old.procs\t{json.dumps(about)}",
            "FAKE_PROCESSES": str(self.record_file),
        }
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(sidecar, "docker_ok", copied_as_docker_does),
        ):
            processes.Watcher.collect_left_behind(self.host)
            (session,) = records.read_traced_sessions(self.host)
            assert (session.name, session.end) == ("claude-old", ended)
            # Its watcher is not said to have gone silent before the end
            record = processes.session_record(self.host, session)
            assert record is not None
            assert record.silent_from(session.end) is None
            # One collected by the launcher of its session ends with it
            mine = processes.Watcher.for_session("claude-proj", str(self.project))
            mine.collect(self.host)
        ends = [session.end or 0 for session in records.read_traced_sessions(self.host)]
        assert ends[0] == ended
        assert ends[1] >= self.now

    def test_a_watcher_left_behind_with_nothing_recorded_is_said_by_its_session(
        self,
    ):
        # Collected at a launch an hour after its session started
        started = round(self.now - 3600)
        about = {"project": str(self.project), "start": started, "pid": 2**22 - 7}
        listed = {"FAKE_PS_STOPPED": f"claude-old.procs\t{json.dumps(about)}"}
        with (
            mock.patch.dict(os.environ, listed),
            contextlib.redirect_stderr(io.StringIO()) as said,
        ):
            processes.Watcher.collect_left_behind(self.host)
        when = datetime.fromtimestamp(started)
        assert said.getvalue() == (
            f"claude-airlock: the processes of claude-old, a session started"
            f" {when:%Y-%m-%d %H:%M:%S} whose launcher left it behind, were not"
            " recorded\n"
        )
        assert ["rm", "--force", "claude-old.procs"] in self.calls()

    def collected_while_docker_does_not_answer(
        self,
        watcher: processes.Watcher,
        left_behind: bool = False,
        fails: int = 2,
        answers: bool = False,
    ) -> str:
        """Collect a sidecar whose file docker cp does not copy out the
        first so many times, a daemon that hangs or is down for now, which
        does not answer what else it is asked then either (FAKE_DOWN, see
        harness.py), but where it answers. What is said."""
        docker_ok = sidecar.docker_ok
        copies: list[str] = []

        def not_answering(*args: str) -> bool:
            if args[0] == "cp":
                copies.append(args[-1])
                if len(copies) <= fails:
                    return False
            return docker_ok(*args)

        down = {} if answers else {"FAKE_DOWN": "1"}
        with (
            mock.patch.dict(os.environ, down),
            mock.patch.object(sidecar, "docker_ok", not_answering),
            contextlib.redirect_stderr(io.StringIO()) as said,
        ):
            watcher.collect(self.host, left_behind)
        return said.getvalue()

    def test_a_sidecar_docker_did_not_answer_for_is_left_to_collect(self):
        records = Path(self.host.state.process_records_dir)
        watcher = processes.Watcher.for_session("claude-proj", str(self.project))
        said = self.collected_while_docker_does_not_answer(watcher)
        assert said == (
            "claude-airlock: the process record of claude-proj was not copied out"
            " of its sidecar, docker did not answer: claude-proj.procs is left for"
            " the next launch to collect\n"
        )
        assert ["rm", "--force", SIDECAR] not in self.calls()
        # With what its launcher knew of it, for the next launch
        assert len(list(records.glob(f"{SIDECAR}-*{sidecar.LEFT}"))) == 1
        assert not list(records.glob("*.jsonl"))
        assert not Path(self.host.state.traced_sessions.path).exists()

    def test_a_copy_that_failed_while_docker_answers_is_made_again(self):
        watcher = processes.Watcher.for_session("claude-proj", str(self.project))
        with mock.patch.dict(os.environ, {"FAKE_PROCESSES": str(self.record_file)}):
            # Once, then docker answers: a copy that did not end in its time
            said = self.collected_while_docker_does_not_answer(
                watcher, fails=1, answers=True
            )
        assert said == ""
        (copied,) = Path(self.host.state.process_records_dir).glob("*.jsonl")
        assert copied.read_text() == self.record_file.read_text()
        assert ["rm", "--force", SIDECAR] in self.calls()

    def test_a_sidecar_left_is_collected_as_its_launcher_noted_it(self):
        # Its session ended an hour ago, the sidecar of its watcher with it
        ended = float(round(self.now - 3600))
        watcher = processes.Watcher.for_session("claude-proj", str(self.project))
        watcher = dataclasses.replace(watcher, start=ended - 200)
        state = {"procs": self.ended_at(ended, ExitCode=137)}
        with (
            mock.patch.dict(os.environ, {"FAKE_SIDECAR_ENDED": json.dumps(state)}),
            mock.patch.object(sidecar.time, "time", lambda: ended),
        ):
            self.collected_while_docker_does_not_answer(watcher)
        # The next launch, docker answers: how it ended is not asked again,
        # docker stop has it end otherwise, nor does its session end when
        # its watcher last wrote
        os.utime(self.record_file, (self.now, self.now))
        environment = {"FAKE_PROCESSES": str(self.record_file)}
        with mock.patch.dict(os.environ, environment):
            asked = len(self.calls())
            said = self.collected_while_docker_does_not_answer(
                watcher, left_behind=True, fails=0, answers=True
            )
        assert said == ""
        (line,) = records.read_traced_sessions(self.host)
        assert line.end == ended
        assert line.ended_with_session == int(ended) + 0.123456789
        assert (line.ended_early, line.how_ended) == (None, "")
        inspect = ["container", "inspect", "--format={{json .State}}", SIDECAR]
        assert inspect not in self.calls()[asked:]
        assert ["rm", "--force", SIDECAR] in self.calls()
        records_dir = Path(self.host.state.process_records_dir)
        assert not list(records_dir.glob(f"*{sidecar.LEFT}"))

    @staticmethod
    def ended_at(when: float, **state: object) -> dict:
        """How docker says a container that ended at a time is, with the
        nanoseconds docker gives: .123456789 past its second."""
        finished = datetime.fromtimestamp(int(when), UTC).isoformat()
        return {
            "Status": "exited",
            "Running": False,
            "OOMKilled": False,
            "Error": "",
            "FinishedAt": finished.replace("+00:00", ".123456789Z"),
            **state,
        }

    def test_how_its_sidecar_ended_is_asked_before_it_is_stopped(self):
        # It ended by itself as the session ran: docker says so until it is
        # removed, and nothing else does
        ended = {"procs": self.ended_at(self.now + 1, ExitCode=1)}
        result = self.watched(FAKE_SIDECAR_ENDED=json.dumps(ended))
        asked = ["container", "inspect", "--format={{json .State}}", SIDECAR]
        assert result.calls.index(asked) < result.calls.index(
            ["stop", "--time=1", SIDECAR]
        )
        (line,) = records.read_traced_sessions(self.host)
        assert line.how_ended == "status 1"
        assert line.ended_early is not None
        assert line.ended_with_session is None
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert "the record of its processes is INCOMPLETE" in (
            self.launch("--trace").stdout
        )

    def test_a_watcher_its_session_ended_says_when(self):
        ended = {"procs": self.ended_at(self.now + 1, ExitCode=137)}
        self.watched(FAKE_SIDECAR_ENDED=json.dumps(ended))
        (line,) = records.read_traced_sessions(self.host)
        assert (line.ended_early, line.how_ended) == (None, "")
        assert line.ended_with_session == int(self.now + 1) + 0.123456789

    def test_a_watcher_docker_could_not_be_asked_of_says_so(self):
        self.watched(FAKE_SIDECAR_ENDED=json.dumps({"procs": None}))
        (line,) = records.read_traced_sessions(self.host)
        assert (line.ended_early, line.how_ended) == (None, sidecar.NOT_ASKED)

    def test_how_a_sidecar_ended_is_taken_from_what_docker_said(self):
        # Started a while ago, and ended a moment after
        started = time.time() - 100
        watcher = processes.Watcher.for_session("claude-proj", str(self.project))
        watcher = dataclasses.replace(watcher, start=started)
        capture = capture_module.CaptureSidecar.for_session(
            "claude-proj", str(self.project)
        )
        capture = dataclasses.replace(capture, start=started)
        at = started + 5

        def ending(kind: sidecar.Sidecar, said: str | None) -> sidecar.Ending:
            with mock.patch.object(docker_module, "docker_answer", return_value=said):
                return kind.ending()

        def ended(**state: object) -> str:
            return json.dumps(self.ended_at(at, **{"ExitCode": 137, **state}))

        running = json.dumps({**json.loads(ended()), "Running": True})
        assert ending(watcher, running) == sidecar.Ending()
        assert ending(watcher, None) == sidecar.Ending(how=sidecar.NOT_ASKED)
        assert ending(watcher, "not json") == sidecar.Ending(how=sidecar.NOT_ASKED)
        when = int(at) + 0.123456789
        # Killed as the end of its session kills it, of one that ends so
        assert ending(watcher, ended()) == sidecar.Ending(with_session=when)
        # Any other end is its own
        assert ending(capture, ended()) == sidecar.Ending(
            early=when, how="status 137 (SIGKILL)"
        )
        assert ending(watcher, ended(OOMKilled=True)) == sidecar.Ending(
            early=when, how="out of memory"
        )
        said = ending(watcher, ended(ExitCode=1, Error="oci runtime error\nx"))
        # Docker's word on one line, as flat writes it
        how = "status 1: oci runtime error\\nx"
        assert said == sidecar.Ending(early=when, how=how)
        # When docker says, not before the sidecar started nor after now
        before = json.dumps(self.ended_at(watcher.start - 60, ExitCode=1))
        assert ending(watcher, before).early == watcher.start
        later = json.dumps(self.ended_at(time.time() + 3600, ExitCode=1))
        assert (ending(watcher, later).early or 0) <= time.time()
        # Without a time that holds up it is not known
        never = json.dumps(
            {**json.loads(ended()), "FinishedAt": "0001-01-01T00:00:00Z"}
        )
        assert ending(capture, never) == sidecar.Ending(
            how="status 137 (SIGKILL), docker did not say when it ended"
        )

    def test_docker_times_are_read_to_the_nanosecond(self):
        nanoseconds = docker_module.docker_nanoseconds
        assert nanoseconds("2026-11-30T10:00:00.123456789Z") == (
            1_796_032_800_123_456_789
        )
        assert nanoseconds("2026-11-30T11:00:00.5+01:00") == 1_796_032_800_500_000_000
        assert nanoseconds("2026-11-30T10:00:00Z") == 1_796_032_800 * 10**9
        # Docker's word for what has not happened, and what is no time
        for said in ("0001-01-01T00:00:00Z", "2026-02-30T10:00:00Z", "now", 5, None):
            assert nanoseconds(said) is None
        assert docker_module.docker_time("2026-11-30T10:00:00.25Z") == 1_796_032_800.25
        assert docker_module.nanoseconds_arg(1_764_496_800_000_000_042) == (
            "1764496800.000000042"
        )

    def trace(self, *args: str) -> str:
        self.watched(CLAUDE_AIRLOCK_NET_LOG="1", FAKE_CAPTURE=str(self.capture_file))
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        result = self.launch("--trace", *args)
        assert result.status == 0, result.stderr
        return result.stdout

    def test_a_running_session_is_traced_from_what_its_watcher_said_aloud(self):
        note_start(self.host, "claude-proj", WATCHED)
        aloud = self.watcher_started()
        self.say_aloud(
            aloud,
            ran(self.now + 1, 7, 1, "claude"),
            ran(self.now + 2, 60, 7, "git", "status"),
            {"t": self.now + 3, "health": {"mem": [GIB, 16 * GIB]}},
        )
        self.write_transcript("0a", prompts_at(self.now, self.now + 10))
        shown = self.launch("--trace", "--verbose").stdout
        assert "processes 2 seen to run so far, as its watcher says them aloud" in shown
        # How it is doing too, which it says aloud as it notes it
        assert "memory 1g of 16g (6%) at most" in shown
        assert "  exec        [60] git status" in shown
        assert "NOT IN THE TRACE" not in shown
        # Past what it says of them, the record has the rest once it is over
        self.say_aloud(aloud, {"t": self.now + 3, "note": "starts hushed"})
        shown = self.launch("--trace").stdout
        assert "the programs it starts are said aloud NO MORE from" in shown
        assert shown.count("NO MORE") == 1

    def test_a_trace_of_a_running_session_says_what_is_said_aloud_no_more(self):
        note_start(self.host, "claude-proj", WATCHED)
        aloud = self.watcher_started()
        at = datetime.fromtimestamp(self.now + 3)
        # A command line written to read as the watcher's word is none
        forged = '\n{"t": 1.0, "note": "hushed"}\n'
        self.say_aloud(
            aloud,
            ran(self.now + 1, 7, 1, "claude", forged),
            {"t": self.now + 2, "opened": "/k", "secret": "ssh", "pids": [7]},
            {"t": self.now + 3, "note": "opened hushed"},
            {"t": self.now + 3, "note": "listeners hushed"},
        )
        self.write_transcript("0a", prompts_at(self.now, self.now + 10))
        shown = self.launch("--trace").stdout
        # The one file it has is not all that was opened, and it says so
        assert "#   1 files of secrets OPENED by its processes\n" in shown
        for what in (
            "the files of secrets its processes open",
            "its sockets that start to wait for connections",
        ):
            assert (
                f"#   {what} are said aloud NO MORE from {at:%H:%M:%S}, the record"
                " has them all once the session is over\n"
            ) in shown
        assert shown.count("NO MORE") == 2
        self.say_aloud(aloud, {"t": self.now + 3, "note": "hushed"})
        assert (
            f"#   which process makes a connection is said aloud NO MORE from"
            f" {at:%H:%M:%S}, the record has it once the session is over\n"
        ) in self.launch("--trace").stdout

    @staticmethod
    def say_aloud(aloud: Path, *lines: dict) -> None:
        """Add lines to a file said aloud to, as its watcher does."""
        with contextlib.closing(watcher._aloud_to(str(aloud))) as told:
            for line in lines:
                told.write(json.dumps(line) + "\n")

    def gh_token_read_aloud(self, aloud: Path) -> None:
        """What the watcher of a session says aloud of a command that
        reads the login of gh, and of one whose command line is written
        to pass for the first line of the file, the launcher's."""
        forged = {
            "note": "whose",
            "session": "claude-proj",
            "project": str(self.project),
            "start": self.now,
        }
        now = time.time()
        self.say_aloud(
            aloud,
            ran(now, 9, 1, "gh", "auth", "token"),
            {
                "t": now,
                "opened": "/home/sandbox/.config/gh/hosts.yml",
                "secret": "gh",
                "pids": [9],
            },
            ran(now, 10, 1, "sh", "-c", "\n" + json.dumps(forged) + "\n"),
        )

    def test_a_session_that_is_over_is_not_traced_from_what_the_next_says_aloud(self):
        note_start(self.host, "claude-proj", WATCHED)
        copier = Copier(self.host, time.time())
        first = self.write_transcript("0a", prompts_at(self.now, self.now + 10))
        # Copied by its launcher, a trace looks from when to when it was,
        # and noted over after that, once its recorders are done
        copier.look(whole=True)
        note_end(self.host, "claude-proj", *copier.first_written())
        # The next session of the project takes the name of its container
        clock_past((copied_between(self.host, first) or (0.0, 0.0))[1])
        note_start(self.host, "claude-proj", WATCHED)
        self.gh_token_read_aloud(self.watcher_started())
        shown = self.launch("--trace", "0a", "--verbose").stdout
        assert "# session     0a" in shown
        assert "gh auth token" not in shown
        assert "hosts.yml" not in shown
        assert "so far" not in shown
        # Over, as its launcher noted, and its record is not there
        assert "claude-proj: the record of its processes is NO LONGER KEPT" in shown
        assert "NOT IN THE TRACE" not in shown
        # The one that runs has what its own watcher says
        now = time.time()
        self.write_transcript("0b", prompts_at(now, now + 10))
        shown = self.launch("--trace", "0b", "--verbose").stdout
        assert "processes 2 seen to run so far, as its watcher says them aloud" in shown
        assert "hosts.yml, the login of gh, OPENED  by: [9] gh auth token" in shown

    def test_what_is_said_aloud_is_read_for_the_session_it_is_of_alone(self):
        began = time.time()
        aloud = self.watcher_started()
        self.gh_token_read_aloud(aloud)
        own = [("claude-proj", began)]
        (found,) = processes.said_aloud(self.host, own)
        assert (found.name, found.project, found.start) == (
            "claude-proj",
            str(self.project),
            began,
        )
        assert found.aloud
        assert found.processes == aloud.name
        # Not for another project whose directory has the same name, whose
        # sessions take the same names: its session that is not noted
        # over, its launcher killed, would be given what this one runs
        other = self.work / "other" / "proj"
        elsewhere = Host(
            str(self.home), str(other), self.host.config_home, self.host.state_home
        )
        assert processes.said_aloud(elsewhere, own) == []
        # Nor for a session of another name
        assert processes.said_aloud(self.host, [("claude-other", began)]) == []
        # Nor for a later session of the name, which runs without a
        # watcher or whose watcher is not up yet: made before it started
        later = [("claude-proj", time.time() + 1)]
        assert processes.said_aloud(self.host, later) == []
        # A file that does not begin with whose it is, is nobody's: one an
        # earlier launcher made, and a line of the watcher's that reads
        # like it is no first line
        whose, *rest = aloud.read_text().splitlines(keepends=True)
        aloud.write_text("".join(rest) + whose)
        assert processes.said_aloud(self.host, own) == []
        aloud.unlink()
        assert processes.said_aloud(self.host, own) == []

    def test_a_session_that_ran_into_its_limits_is_said_to(self):
        with open(self.record_file, "a") as record:
            record.write(json.dumps({"t": self.now + 3, "limit": "pids", "hits": 4}))
            record.write("\n")
        # Twice its own, and once its sidecar's, which docker's filter of
        # the session's name gives too and is none of the session's
        events = "1 oom claude-proj\n2 oom claude-proj.procs\n3 oom claude-proj"
        ended = self.watched(FAKE_EVENTS=events, CLAUDE_AIRLOCK_MEMORY="2g")
        assert "ran into its limit of processes 4 times" in ended.stderr
        assert "ran into its memory limit of 2g 2 times" in ended.stderr
        assert ["events", "--filter=container=claude-proj", "--filter=event=oom"] in [
            call[:3] for call in ended.calls
        ]
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert (
            "its limit of processes was RUN INTO 4 times"
            in self.launch("--trace").stdout
        )
        # Nothing of either from a session that kept within them
        assert "memory limit" not in self.launch().stderr

    def test_a_socket_that_waits_for_connections_is_said(self):
        waits = [
            {"t": self.now + 3, "listen": 8080, "on": "0.0.0.0", "pids": [812]},
            {"t": self.now + 3, "listen": 9229, "on": "127.0.0.1", "pids": [7]},
            {"t": self.now + 4, "listen": 8080, "on": "0.0.0.0", "pids": [812]},
        ]
        with open(self.record_file, "a") as record:
            record.write("".join(json.dumps(line) + "\n" for line in waits))
        ended = self.watched()
        # Only what can be reached on its network, and once
        assert "waited for connections, open to its network" in ended.stderr
        assert ended.stderr.count("tcp 0.0.0.0:8080") == 1
        assert "9229" not in ended.stderr
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        shown = self.launch("--trace").stdout
        assert re.search(
            r"sandbox  listen      tcp 0\.0\.0\.0:8080  OPEN to its network"
            r"  by: \[812\] curl -sS https://good.test < claude",
            shown,
        )
        assert re.search(r"listen      tcp 127\.0\.0\.1:9229  by: \[7\] claude", shown)
        assert "2 sockets waited for connections, OPEN" in shown

    def test_a_record_no_longer_kept_is_said_so(self):
        self.watched()
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        gone = "  claude-proj: the record of its processes is NO LONGER KEPT"
        assert gone not in self.launch("--trace").stdout
        # Past the most that is kept, its line staying
        (kept,) = Path(self.host.state.process_records_dir).glob("*.jsonl")
        none = sidecar.KeptAtMost(0, 0)
        with mock.patch.object(processes.Watcher, "KEPT", none):
            old_records.let_go_of_old_records(self.host, 30)
        assert not kept.exists()
        assert gone in self.launch("--trace").stdout
        # Its line too, by its age: what was recorded then is not known
        later = time.time() + 31 * 86400
        with mock.patch.object(time, "time", return_value=later):
            old_records.let_go_of_old_records(self.host, 30)
        shown = self.launch("--trace").stdout
        assert gone not in shown
        assert "not recorded (CLAUDE_AIRLOCK_NET_LOG=0" not in shown
        assert re.search(
            r"# network\n#   INCOMPLETE, what was recorded up to \d{4}-\d\d-\d\d"
            r" [\d:]{8} is no longer kept: the record keeps those of the last 30 days\n",
            shown,
        )

    def test_a_file_of_secrets_opened_is_said_with_its_process(self):
        home = "/home/sandbox"
        opened = [
            {
                "t": self.now + 3,
                "opened": f"{home}/.config/gh/hosts.yml",
                "secret": "gh",
                "pids": [812],
            },
            # Claude Code's own login, by Claude Code
            ran(self.now + 4, 9, 1, "claude"),
            {
                "t": self.now + 5,
                "opened": f"{home}/.claude/.credentials.json",
                "secret": "claude",
                "pids": [9],
            },
        ]
        opened[1]["exe"] = secrets.CLAUDE_PROGRAM
        with open(self.record_file, "a") as record:
            record.write("".join(json.dumps(line) + "\n" for line in opened))
        ended = self.watched()
        assert "opened files of secrets:" in ended.stderr
        assert f"{home}/.config/gh/hosts.yml, the login of gh" in ended.stderr
        assert ".credentials.json" not in ended.stderr
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        shown = self.launch("--trace").stdout
        assert re.search(
            r"sandbox  secret      /home/sandbox/\.config/gh/hosts\.yml, the login of"
            r" gh, OPENED  by: \[812\] curl -sS https://good\.test < claude",
            shown,
        )
        assert "#   1 files of secrets OPENED by its processes" in shown
        assert ".credentials.json" not in shown
        assert (
            "opened by Claude Code itself" in self.launch("--trace", "--verbose").stdout
        )
        failed = self.launch("--trace", "--failed").stdout
        assert failed.count("sandbox  secret") == 1

    def test_the_trace_says_how_the_session_was_doing(self):
        lines = [
            {
                "t": self.now + 3,
                "health": {
                    "mem": [2 * GIB, 16 * GIB],
                    "cpu": 80.0,
                    "seconds": 30.0,
                    "pids": [30, 512],
                    "top": [[812, GIB, "curl"]],
                },
            },
            {
                "t": self.now + 4,
                "health": {"mem": [15 * GIB, 16 * GIB], "rose": ["memory"]},
            },
            {"t": self.now + 5, "oom": 1, "gone": [[812, 14 * GIB, "curl"]]},
        ]
        with open(self.record_file, "a") as record:
            record.write("".join(json.dumps(line) + "\n" for line in lines))
        shown = self.trace()
        assert (
            "sandbox  health      mem 2g of 16g (12%)  cpu 80%  pids 30 of 512"
            "  top: [812] curl 1g" in shown
        )
        assert "health      ALMOST OUT OF memory  mem 15g of 16g (93%)" in shown
        assert "gone since: [812] curl 14g" in shown
        assert "#   memory 15g of 16g (93%) at most" in shown
        assert "#   cpu 80% on average, 80% at most" in shown
        assert "#   OUT OF MEMORY, a process was ended for it 1 times" in shown
        # What went wrong of it is what --failed keeps, and --only picks it
        failed = self.launch("--trace", "--failed").stdout
        assert failed.count("sandbox  health") == 2
        assert (
            self.launch("--trace", "--only", "health").stdout.count("  health  ") == 3
        )
        events = map(json.loads, self.launch("--trace", "--json").stdout.splitlines())
        (first, *_) = (e for e in events if e.get("what") == "health")
        assert first["memory"] == {"used": 2 * GIB, "limit": 16 * GIB}

    def test_the_trace_says_which_process_made_a_connection(self):
        stdout = self.trace()
        assert (
            "tcp/https 198.51.100.7:443  by: [812] curl -sS https://good.test < claude"
            in stdout
        )
        assert "#   processes 2 seen to run" in stdout
        assert "sandbox  exec" not in stdout

    def test_the_trace_says_which_command_no_process_was_seen_of(self):
        self.watched(session="sleep 1")
        (copied,) = (self.state / "processes").glob("*.jsonl")
        (line,) = (self.state / "net-sessions.jsonl").read_text().splitlines()
        start, end = (json.loads(line)[key] for key in ("start", "end"))
        # Within the time the session was recorded for, whatever that was
        step = (end - start) / 10
        lines = [{"t": start, "note": "started"}, ran(start + step, 812, 7, "make")]
        copied.write_text("".join(json.dumps(line) + "\n" for line in lines))

        def at(when: float) -> str:
            return datetime.fromtimestamp(when, UTC).isoformat()

        def called(tool_id: str, text: str, began: float) -> list[dict]:
            block = {"type": "tool_use", "id": tool_id, "name": "Bash"}
            given = {**block, "input": {"command": text}}
            back = {"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}
            return [
                {
                    "type": "assistant",
                    "timestamp": at(began),
                    "message": {"content": [given]},
                },
                {
                    "type": "user",
                    "timestamp": at(began + step / 10),
                    "message": {"content": [back]},
                },
            ]

        entries = called("c1", "make all", start + step) + called(
            "c2", "true", start + 6 * step
        )
        self.write_transcript("0a", entries)
        shown = self.launch("--trace").stdout
        assert shown.count("processes: none seen while it ran") == 1
        assert re.search(
            r"\$ true\n.*result: ok.*\n.*bash +processes: none seen while it ran", shown
        )
        assert "#   1 command ran with no process seen" in shown
        # Not what --failed keeps, and a value of its own with --json
        assert "none seen" not in self.launch("--trace", "--failed").stdout
        events = map(json.loads, self.launch("--trace", "--json").stdout.splitlines())
        missed = [e["input"]["command"] for e in events if e.get("unseen")]
        assert missed == ["true"]

    def test_verbose_adds_the_processes(self):
        stdout = self.trace("--verbose")
        assert "sandbox  exec        [812] curl -sS https://good.test" in stdout
        assert "sandbox  exec        parent: [7] claude" in stdout
        # No directory where the record has none
        assert "exec        in: " not in stdout

    def test_verbose_shows_the_directory_a_process_ran_in(self):
        # Its name is the session's to choose: here one that would draw on
        # the terminal and start a line of its own
        odd = "/w/odd\ndir\x1b[31m red\nsandbox  secret  /k, OPENED"
        moved = {**ran(self.now + 3, 900, 7, "make", "-C", "x"), "cwd": odd}
        plain = {**ran(self.now + 4, 901, 900, "cc", "x.c"), "cwd": "/w/x"}
        with open(self.record_file, "a") as record:
            record.write(json.dumps(moved) + "\n" + json.dumps(plain) + "\n")
        stdout = self.trace("--verbose")
        assert (
            "sandbox  exec        in: /w/odd\\ndir[31m red\\nsandbox  secret  /k, OPENED\n"
        ) in stdout
        assert "sandbox  exec        in: /w/x\n" in stdout
        # As it is in the record with --json, which writes it as JSON
        shown = self.launch("--trace", "--json").stdout
        (made,) = (
            event
            for event in map(json.loads, shown.splitlines())
            if event.get("pid") == 900
        )
        assert made["cwd"] == odd
        # Each process a line with --verbose alone
        assert "exec        in: " not in self.launch("--trace").stdout

    def test_json_names_the_process(self):
        events = map(json.loads, self.trace("--json").splitlines())
        (made,) = (e["process"] for e in events if e.get("port") == 443)
        assert (made["pid"], made["parents"]) == (812, ["claude"])

    def test_a_process_of_the_session_holds_no_more_files_than_are_looked_through(
        self,
    ):
        # The watcher looks through as many descriptors of each as that
        most = procwatch.MOST_DESCRIPTORS
        assert f"--ulimit=nofile={most}:{most}" in self.watched().flags
