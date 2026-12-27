#!/usr/bin/env python3
"""How the watcher is run, and what it writes and says aloud: by which
bounds, and what becomes of a line that could not be written."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest
from fakes import GIB
from harness import reads_proc
from processes_harness import SIDECAR, noted, ran

from claude_airlock.errors import Fatal
from claude_airlock.recording import procwatch
from claude_airlock.recording.proc import processes
from claude_airlock.recording.procwatch import watcher
from claude_airlock.report.records import net_events
from claude_airlock.settings import Host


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


class WatcherRunTest:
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


class WatcherRecordTest:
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


class WatcherAloudTest:
    @reads_proc
    def test_the_watcher_says_aloud_that_it_is_there(self):
        out, aloud = io.StringIO(), io.StringIO()
        watch = watcher.Watch(out, aloud=aloud)
        watch.look()
        watch._beat -= procwatch.HEARTBEAT_EVERY
        watch.look()
        said = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [line["note"] for line in said if "note" in line] == ["alive"]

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
