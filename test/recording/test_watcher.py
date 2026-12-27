#!/usr/bin/env python3
"""What the watcher sees of the processes of a session and of who holds its
connections."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest
from harness import reads_proc
from processes_harness import noted, ran

from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import procwatch
from claude_airlock.recording.proc import processes
from claude_airlock.recording.procwatch import watcher
from claude_airlock.report.records import net_events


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
