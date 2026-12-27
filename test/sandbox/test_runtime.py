#!/usr/bin/env python3
"""Sessions under gVisor: how the launcher recognises the runtime, what
it reports and refuses at launch, and the record of memory and CPU use it
writes from outside the session."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast
from unittest import mock

import conftest
import pytest
from fakes import GIB, HOSTNET, INFO, FakeSession, docker_info, gvisor
from harness import LauncherTest, group_telling, in_a_session_of_its_own, prompts_at

from claude_airlock import docker, settings
from claude_airlock.launcher import Launcher
from claude_airlock.recording import started
from claude_airlock.recording.proc import cpu_inside, host_health, processes
from claude_airlock.recording.procwatch import (
    HEARTBEAT_EVERY,
    LineFile,
    Note,
    cgroup,
    cpu_reader,
)
from claude_airlock.report import shown, tails
from claude_airlock.sandbox import limits, runtime
from claude_airlock.sandbox.mounts.home import LIVE_SESSIONS

CONTAINER = "0a1b2c3d4e5f"


class FullDisk:
    """A file of lines on a disk that is full, as a LineFile writes it:
    each line fails as the write of a full disk does. Where /dev/full is
    not, on macOS."""

    def write(self, line: str) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def flush(self) -> None:
        """Nothing is held to be written."""

    def close(self) -> None:
        """Nothing is open."""


class RuntimeTest:
    def test_a_flag_is_read_in_every_form_runsc_accepts(self):
        for args in (("--network=host",), ("-network=host",), ("--network", "host")):
            registered = runtime.Registered("gv", args=args)
            assert registered.flag("network") == "host"
        twice = runtime.Registered("gv", args=("--network=none", "--network=host"))
        assert twice.flag("network") == "host"
        other = runtime.Registered("gv", args=("--host-uds=open", "network"))
        assert other.flag("network") is None
        assert runtime.Registered("gv").flag("network") is None

    def test_an_unknown_runtime_is_handled_like_dockers_own(self):
        known = runtime.known_runtime(runtime.Registered("crun", "/usr/bin/crun"))
        assert known == runtime.Runtime("crun")
        assert known.shown == "crun"
        assert known.JOINABLE
        assert known.notes(settings.Settings()) == []
        assert known.process_limit("512") == "512"
        assert runtime.DOCKERS_OWN.shown == "docker's own runtime"

    def test_gvisor_is_recognised_by_its_program_and_read_from_its_arguments(self):
        plain = gvisor()
        assert isinstance(plain, runtime.Gvisor)
        assert not plain.JOINABLE
        assert plain.shown == "gVisor (gv)"
        assert "--host-uds=open" in plain.no_host_sockets
        asked = settings.Settings()
        assert [n for n in plain.notes(asked) if "do not resolve" in n]
        hostnet = gvisor(*HOSTNET, path="/opt/runsc")
        assert (hostnet.JOINABLE, hostnet.no_host_sockets) == (False, "")
        assert not [n for n in hostnet.notes(asked) if "resolve" in n]
        assert gvisor("--host-uds=create").no_host_sockets

    def test_arguments_that_are_not_visible_are_assumed_to_be_right(self):
        said = {"runtimeType": "io.containerd.runsc.v1"}
        shim = runtime.known_runtime(runtime.Registered.read("gv", said))
        assert isinstance(shim, runtime.Gvisor)
        assert shim.no_host_sockets == ""
        assert not [n for n in shim.notes(settings.Settings()) if "resolve" in n]

    def test_gvisor_raises_the_process_limit_by_what_it_uses_itself(self):
        assert gvisor().process_limit("512") == "2176"
        # Docker reads anything that is not a positive number itself
        for unlimited in ("-1", "0", "many"):
            assert gvisor().process_limit(unlimited) == unlimited

    def test_unrecorded_processes_are_only_mentioned_when_recording_is_on(self):
        recording = gvisor().notes(settings.Settings(proc_log=True))
        assert [n for n in recording if "processes are not recorded" in n]
        silent = gvisor().notes(settings.Settings(proc_log=False))
        assert not [n for n in silent if "processes are not recorded" in n]


class WorkersTest:
    """How many workers these checks run on, see conftest.py."""

    def workers(
        self,
        monkeypatch: pytest.MonkeyPatch,
        limit: str | None,
        cpus: str | None = None,
    ) -> int | None:
        for name, value in (("PIDS", limit), ("CPUS", cpus)):
            monkeypatch.delenv(f"CLAUDE_AIRLOCK_{name}", raising=False)
            if value is not None:
                monkeypatch.setenv(f"CLAUDE_AIRLOCK_{name}", value)
        monkeypatch.setattr(conftest.os, "process_cpu_count", lambda: 24)
        return conftest.pytest_xdist_auto_num_workers(mock.Mock())

    def test_a_sandbox_gets_the_workers_its_process_limit_has_room_for(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        assert self.workers(monkeypatch, "512") == 16
        # Never more than there are cores, and never none
        assert self.workers(monkeypatch, "4096") == 24
        assert self.workers(monkeypatch, "16") == 1

    def test_a_sandbox_with_a_cpu_limit_gets_no_more_workers_than_cpus(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        assert self.workers(monkeypatch, "512", cpus="4") == 4
        assert self.workers(monkeypatch, "512", cpus="2.5") == 3
        assert self.workers(monkeypatch, "512", cpus="0.5") == 1
        # Still no more than the process limit has room for
        assert self.workers(monkeypatch, "64", cpus="4") == 2
        # No limit of CPUs, or none that is one, leaves the cores
        for unlimited in ("", "0", "nan", "inf", "-2", "four"):
            assert self.workers(monkeypatch, "512", cpus=unlimited) == 16

    def test_outside_a_sandbox_the_cores_are_counted_as_ever(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # None leaves the count to pytest-xdist
        assert self.workers(monkeypatch, None) is None
        assert self.workers(monkeypatch, "-1") is None


class LaunchTest(LauncherTest):
    def test_under_another_runtime_nothing_changes(self):
        result = self.launch(CLAUDE_AIRLOCK_RUNTIME="runc", FAKE_INFO=INFO)
        assert "--pids-limit=512" in result.flags
        assert "gVisor" not in result.stderr
        assert not [flag for flag in result.flags if "CLAUDE_AIRLOCK_KERNEL" in flag]

    def test_under_gvisor_the_launcher_says_what_a_session_lacks(self):
        result = self.launch(
            CLAUDE_AIRLOCK_RUNTIME="runsc-hostnet",
            CLAUDE_AIRLOCK_PROC_LOG="1",
            FAKE_INFO=INFO,
            FAKE_RUNNING="claude-proj",
            session="sleep 0.5",
        )
        assert result.status == 0, result.stderr
        assert "under gVisor (runsc-hostnet):" in result.stderr
        assert "processes are not recorded" in result.stderr
        assert "ended as a whole" in result.stderr
        assert "do not resolve" not in result.stderr
        assert "--pids-limit=2176" in result.flags
        # The session is still told the limit from the setting, and that
        # it is ended as a whole at it, which nothing in it can find out
        assert "--env=CLAUDE_AIRLOCK_PIDS=512" in result.flags
        assert "--env=CLAUDE_AIRLOCK_KERNEL=gVisor" in result.flags
        # No watcher is started: it would see gVisor's kernel, not the session
        assert result.sidecar("claude-proj.procs") is None

    def test_the_default_runtime_of_the_daemon_is_recognised_too(self):
        info = docker_info("runsc", runsc=HOSTNET)
        result = self.launch(FAKE_INFO=info)
        assert "under gVisor (runsc)" in result.stderr
        assert "--env=CLAUDE_AIRLOCK_KERNEL=gVisor" in result.flags

    def test_a_runtime_docker_did_not_say_is_said_to_be_a_guess(self):
        result = self.launch(FAKE_INFO_FAILS="1")
        assert result.status == 0, result.stderr
        # With why, as docker said it
        said = "docker info did not answer (failed to connect to the docker API"
        assert said in result.stderr
        assert "taken for docker's own runtime" in result.stderr
        # Not where it answered, nor of a runtime it does not list, which
        # docker run refuses with its own word
        for env in ({"FAKE_INFO": INFO}, {"CLAUDE_AIRLOCK_RUNTIME": "kata"}):
            assert said not in self.launch(**env).stderr

    def test_the_launcher_warns_that_names_do_not_resolve_on_gvisors_own_stack(self):
        result = self.launch(CLAUDE_AIRLOCK_RUNTIME="runsc", FAKE_INFO=INFO)
        assert result.status == 0, result.stderr
        assert "names do not resolve" in result.stderr
        assert "--network=host" in result.stderr

    def test_the_agent_is_refused_when_host_sockets_cannot_be_reached(self):
        agent = {"SSH_AUTH_SOCK": "/tmp/agent.sock", "CLAUDE_AIRLOCK_SSH_AGENT": "1"}
        refused = self.launch(CLAUDE_AIRLOCK_RUNTIME="runsc", FAKE_INFO=INFO, **agent)
        self.assert_refused(refused, "the SSH agent cannot be reached under gVisor")
        assert "--host-uds=open" in refused.stderr
        reached = self.launch(
            CLAUDE_AIRLOCK_RUNTIME="runsc-hostnet", FAKE_INFO=INFO, **agent
        )
        assert reached.status == 0, reached.stderr

    def trace_of(self, lines: list[dict]) -> str:
        """The trace of a session whose record the launcher wrote from
        outside, with the given lines."""
        now = time.time()
        directory = self.state / "processes"
        directory.mkdir(parents=True)
        name = "claude-proj.procs-5.jsonl"
        started = {"t": now, "note": "started", "outside": "gVisor (runsc-hostnet)"}
        (directory / name).write_text(
            "".join(
                json.dumps({"t": now + 1, **line}) + "\n" for line in [started, *lines]
            )
        )
        session: dict[str, object] = {
            "name": "claude-proj",
            "project": str(self.project),
        }
        session.update(start=now, processes=name, end=now + 10)
        (self.state / "net-sessions.jsonl").write_text(json.dumps(session) + "\n")
        self.write_transcript("0a", prompts_at(now, now + 10))
        result = self.launch("--trace")
        assert result.status == 0, result.stderr
        return result.stdout

    def test_the_trace_shows_health_and_says_processes_were_not_recorded(self):
        health = {"mem": [2 * GIB, 16 * GIB], "cpu": 80.0, "seconds": 30.0}
        shown = self.trace_of([{"health": health}])
        assert "#   processes not recorded under gVisor (runsc-hostnet)" in shown
        assert "seen to run" not in shown
        assert "sandbox  health      mem 2g of 16g (12%)  cpu 80%" in shown
        assert "#   memory 2g of 16g (12%) at most" in shown
        assert "RUN INTO" not in shown

    def test_the_trace_says_that_the_process_limit_ended_the_session(self):
        shown = self.trace_of([{"limit": "pids", "hits": 2}])
        assert (
            "#   its limit of processes was RUN INTO 2 times, which ends the"
            " session as a whole" in shown
        )


class LimitsTest(LauncherTest):
    """What docker says of a session's limits while it runs, listened to
    from outside it."""

    @contextlib.contextmanager
    def watched(self) -> Iterator[tuple[limits.LimitsHit, list[subprocess.Popen]]]:
        """limits_watched, with the docker events it started."""
        started: list[subprocess.Popen] = []
        popen = docker.docker_popen

        def kept(*args: str, **options: object) -> subprocess.Popen:
            started.append(popen(*args, **options))
            return started[-1]

        with (
            mock.patch.object(docker, "docker_popen", kept),
            limits.limits_watched(settings.Settings(memory="2g"), "claude-proj") as hit,
        ):
            yield hit, started

    def test_what_docker_said_is_heard_and_its_pipe_closed_after(self, monkeypatch):
        monkeypatch.setenv("FAKE_EVENTS", "1 oom claude-proj\n2 oom claude-proj")
        with self.watched() as (hit, started):
            started[0].wait(10.0)
        assert hit.out_of_memory == 2
        assert "ran into its memory limit of 2g 2 times" in hit.lines()[0]
        assert started[0].stdout is not None
        assert started[0].stdout.closed

    def test_only_the_sessions_own_container_running_out_of_memory_counts(
        self, monkeypatch
    ):
        # Docker's filter of a container takes the name for the start of
        # one: another session of the project, the session's sidecars and
        # a project named alike are given too, and are none of its own
        others = ("claude-proj-2", "claude-proj.procs", "claude-proj.capture")
        events = [f"{at} oom {name}" for at, name in enumerate(others, start=1)]
        events += ["4 oom claude-projector", "5 oom claude-proj", "6 oom other"]
        monkeypatch.setenv("FAKE_EVENTS", "\n".join(events))
        with self.watched() as (hit, started):
            started[0].wait(10.0)
        assert hit.out_of_memory == 1
        assert hit.lines()[0].startswith("ran into its memory limit of 2g, what")
        asked = next(call for call in self.calls() if call[0] == "events")
        assert asked[1] == "--filter=container=claude-proj"
        assert asked[3].endswith("{{.Actor.Attributes.name}}")

    def test_a_docker_that_does_not_end_when_told_is_ended_all_the_same(self):
        stubborn = self.work / "bin" / "docker"
        stubborn.write_text("#!/bin/sh\ntrap '' TERM\nexec sleep 30\n")
        with self.watched() as (hit, started):
            pass
        assert started[0].returncode == -signal.SIGKILL
        assert started[0].stdout is not None
        assert started[0].stdout.closed
        assert hit.lines() == []

    def test_what_listens_to_docker_is_out_of_reach_of_a_ctrl_c(self):
        # A Ctrl-C at the terminal is a SIGINT to the launcher's process
        # group, how a chat interrupts a turn: docker events is in a
        # session of its own, which it does not reach
        told = self.work / "group"
        (self.work / "bin" / "docker").write_text(group_telling(told, "events"))
        with self.watched():
            assert in_a_session_of_its_own(told)

    def test_events_that_end_before_the_session_are_followed_again(self, monkeypatch):
        # Docker gave an event, then ended (killed, its daemon restarted):
        # followed again from just after the time of that event, and read
        # up to the end once more, nothing is said to be missing
        monkeypatch.setenv("FAKE_EVENTS", "1700000000000000005 oom claude-proj")
        monkeypatch.setattr(docker, "FOLLOW_AGAIN_AFTER", 0.1)

        def followed() -> list[list[str]]:
            return [call for call in self.calls() if call[0] == "events"]

        with self.watched() as (hit, _):
            deadline = time.monotonic() + 10
            while len(followed()) < 2 and time.monotonic() < deadline:
                time.sleep(0.05)
        assert hit.out_of_memory == 1
        first, again, *_, last = followed()
        assert not [arg for arg in first if arg.startswith("--since=")]
        assert again[-1] == "--since=1700000000.000000006"
        assert last[-1].startswith("--until=")
        assert hit.lines() == [
            (
                "ran into its memory limit of 2g, what it ran was ended for it:"
                " CLAUDE_AIRLOCK_MEMORY sets the limit"
            )
        ]

    def test_events_that_could_not_be_read_again_are_said(self, monkeypatch):
        monkeypatch.setenv("FAKE_FOLLOW_FAILS", "1")
        with self.watched() as (hit, started):
            started[0].wait(10.0)
        (said,) = hit.lines()
        assert said.startswith("whether it ran into its memory limit was NOT HEARD")
        assert said.endswith(
            "docker's events of it ended and could not be read again (docker"
            " ended with status 1)"
        )


def proc_stat(proc: Path, pid: int, name: str, started: int, user: int, kernel: int):
    """The stat of a process in a /proc, as Linux writes it."""
    figures = ["S", *["0"] * 10, str(user), str(kernel), *["0"] * 6, str(started)]
    (proc / str(pid)).mkdir(parents=True)
    (proc / str(pid) / "stat").write_text(f"{pid} ({name}) {' '.join(figures)}\n")


class AtWorkTest:
    """Whether claude is at work, by the records it keeps of itself."""

    @pytest.fixture(autouse=True)
    def a_session(self, tmp_path: Path) -> None:
        self.proc, self.sessions = tmp_path / "proc", tmp_path / "sessions"
        self.sessions.mkdir()
        proc_stat(self.proc, 7, "claude", 300, 10, 5)

    def record(self, name: str = "7.json", **said: object) -> Path:
        path = self.sessions / name
        about = {"pid": 7, "procStart": "300", "status": "busy"}
        path.write_text(json.dumps({**about, **said}))
        return path

    def at_work(self) -> bool:
        return cpu_reader.at_work(str(self.sessions), str(self.proc))

    def test_claude_is_at_work_while_its_record_says_so(self):
        assert not self.at_work()
        self.record()
        assert self.at_work()
        for status in ("idle", "waiting", None):
            self.record(status=status)
            assert not self.at_work()

    def test_one_of_several_at_work_is_enough(self):
        proc_stat(self.proc, 8, "claude", 400, 1, 1)
        self.record(status="idle")
        self.record("8.json", pid=8, procStart="400")
        assert self.at_work()

    def test_one_that_was_killed_at_work_is_not_at_work(self):
        # Gone, its pid another process's, or one it does not tell
        self.record("9.json", pid=9)
        self.record("8.json", pid=-7)
        self.record("large.json", pid=10**4000)
        self.record(procStart="299")
        self.record("none.json", pid=None)
        assert not self.at_work()

    def test_what_is_no_record_is_passed_over(self, tmp_path: Path):
        elsewhere = self.record().rename(tmp_path / "elsewhere")
        (self.sessions / "link.json").symlink_to(elsewhere)
        os.mkfifo(self.sessions / "pipe.json")
        (self.sessions / "directory.json").mkdir()
        for name, said in {
            "list.json": "[]",
            "deep.json": "[" * cpu_reader.SESSION_BYTES,
            "bytes.json": "\udcff",
        }.items():
            (self.sessions / name).write_bytes(said.encode("utf-8", "surrogateescape"))
        self.record("long.json", cwd="x" * cpu_reader.SESSION_BYTES)
        self.record("7.key")
        assert not self.at_work()
        assert not cpu_reader.at_work(str(tmp_path / "none"), str(self.proc))

    def test_nothing_is_left_open_whatever_the_session_puts_there(self):
        def next_descriptor() -> int:
            opened = os.open(os.devnull, os.O_RDONLY)
            os.close(opened)
            return opened

        (self.sessions / "directory.json").mkdir()
        os.mkfifo(self.sessions / "pipe.json")
        (self.sessions / "none.json").write_text("no record")
        self.record("idle.json", status="idle")
        before = next_descriptor()
        for _ in range(3):
            assert not self.at_work()
        assert next_descriptor() == before

    def test_no_more_names_are_gone_through_than_so_many(self):
        for count in range(5):
            self.record(f"{count}.json", status="idle")
        with (
            mock.patch.object(cpu_reader, "MOST_SESSIONS", 3),
            mock.patch.object(cpu_reader, "_record", return_value={}) as read,
        ):
            assert not self.at_work()
        assert read.call_count == 3

    def test_the_records_are_looked_for_where_a_session_has_them(self):
        assert f"{settings.CONTAINER_CLAUDE}/sessions" == cpu_reader.SESSIONS
        assert "sessions" in LIVE_SESSIONS


class CpuReaderTest:
    def test_each_process_is_read_but_its_own(self, tmp_path: Path):
        proc = tmp_path / "proc"
        # A name is the process's to choose, a parenthesis in it too
        proc_stat(proc, 7, "a) 9 9 (b", 300, 10, 5)
        proc_stat(proc, 8, "node", 400, 100, 20)
        proc_stat(proc, 9, "python3", 500, 1, 1)
        (proc / "self").mkdir()
        (proc / "10").mkdir()
        assert sorted(cpu_reader.used(str(proc), own=9)) == [
            [7, 300, 15],
            [8, 400, 120],
        ]
        with mock.patch.object(cpu_reader, "MOST_READ", 1):
            assert len(cpu_reader.used(str(proc), own=9)) == 1
        assert cpu_reader.used(str(tmp_path / "none"), own=9) == []

    @staticmethod
    def readings(capsys: pytest.CaptureFixture[str], lasting: list[float]) -> int:
        """How many readings the reader says before it ends, its sleeps
        lasting what lasting says in turn, then SHORT_SLEEPS_MOST of them
        not at all. One more sleep fails at once, rather than read on."""
        sleeps = iter([*lasting, *[0.0] * cpu_reader.SHORT_SLEEPS_MOST])
        now = 0.0

        def sleep(_: float) -> None:
            nonlocal now
            slept = next(sleeps, None)
            assert slept is not None, "the reader slept on"
            now += slept

        clock = types.SimpleNamespace(monotonic=lambda: now, sleep=sleep)
        with (
            mock.patch.object(cpu_reader, "time", clock),
            mock.patch.object(cpu_reader, "used", return_value=[]),
            mock.patch.object(cpu_reader, "at_work", return_value=False),
        ):
            cpu_reader.main()
        return len(capsys.readouterr().out.splitlines())

    def test_the_reader_ends_when_its_sleeps_no_longer_last(self, capsys):
        assert self.readings(capsys, []) == cpu_reader.SHORT_SLEEPS_MOST

    def test_a_sleep_that_lasts_starts_the_count_of_short_ones_again(self, capsys):
        whole, short = cpu_reader.READ_EVERY, cpu_reader.READ_EVERY / 2 - 0.1
        most = cpu_reader.SHORT_SLEEPS_MOST
        fewer = [short] * (most - 1)
        lasting = [whole, *fewer, whole, *fewer, whole]
        # A reading before each sleep
        assert self.readings(capsys, lasting) == len(lasting) + most

    def test_the_reader_runs_from_its_text_on_python_alone(self):
        reader = subprocess.Popen(
            [sys.executable, *cpu_inside.ARGV[1:]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert reader.stdin is not None
        assert reader.stdout is not None
        reader.stdin.write(cpu_inside.SOURCE)
        reader.stdin.close()
        try:
            line = reader.stdout.readline()
        finally:
            reader.kill()
            reader.wait()
        reading = cpu_inside.reading_of(line, 1.0)
        assert reading is not None
        if os.path.isdir("/proc"):
            # This process is among those read, the reader itself is not
            assert os.getpid() in reading.used
            assert reader.pid not in reading.used

    def test_what_is_no_reading_is_not_taken(self):
        said = cpu_inside.reading_of(b"[100, [[7, 300, 15]], true]\n", 2.0)
        assert said == cpu_inside.Reading(2.0, 100, {7: (300, 15)}, at_work=True)
        too_many = [[pid, 1, 1] for pid in range(cpu_reader.MOST_READ + 1)]
        for wrong in (
            b"",
            b"x",
            b"{}",
            b"[100]",
            b"[100, []]",
            b"[100, [], 1]",
            b"[0, [], false]",
            b"[true, [], false]",
            b"[100, [[7, 300]], false]",
            b"[100, [[7, -1, 3]], false]",
            b"[100, [[7, 1, 3.5]], false]",
            b"[100, [[7, 1, true]], false]",
            b"[100, [[7, 1, 9223372036854775808]], false]",
            b"[" * 100_000,
            json.dumps([100, too_many, False]).encode(),
        ):
            assert cpu_inside.reading_of(wrong, 1.0) is None, wrong[:40]

    def test_readings_are_kept_as_they_come_and_an_end_is_noted(self):
        reader = cpu_inside.Reader()
        longest = b"[100, [" + b" " * cpu_inside.LONGEST_LINE + b"]]\n"
        said = b"[100, [[7, 1, 2]], false]\n" + longest + b"x\n"
        said += b"[100, [[7, 1, 5]], false]\n"
        reader.take(io.BytesIO(said), threading.Event())
        latest = reader.latest
        assert latest is not None
        assert latest.used == {7: (1, 5)}
        assert reader.ended is not None
        # Told to stop, its end is none of the session's doing
        stopped = threading.Event()
        stopped.set()
        quiet = cpu_inside.Reader()
        quiet.take(io.BytesIO(b""), stopped)
        assert quiet.ended is None


def noted_as(noted: list[dict]) -> Callable[..., None]:
    """A note of a record that keeps each line it is given in noted."""
    return lambda **said: noted.append(said)


class HostHealthTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def cgroups_made(self, sandbox: None) -> None:
        # A fake cgroup tree of a host, holding the cgroup of one container
        self.cgroups = self.work / "cgroup"
        self.cgroup = self.cgroups / "system.slice" / f"docker-{CONTAINER}.scope"
        self.session = FakeSession(self.work / "session", self.cgroup)
        self.proc = self.work / "proc"
        self.cleanup.enter_context(
            mock.patch.object(host_health, "CGROUPS", str(self.cgroups))
        )

    def in_cgroup(self, pid: int, said: str) -> None:
        (self.proc / str(pid)).mkdir(parents=True, exist_ok=True)
        (self.proc / str(pid) / "cgroup").write_text(said)

    def test_the_cgroup_of_a_container_is_found_through_its_process(self):
        self.in_cgroup(7, f"0::/system.slice/docker-{CONTAINER}.scope\n")
        found = host_health.cgroup_of(7, CONTAINER, str(self.proc))
        assert found == str(self.cgroup)

    def test_a_cgroup_not_named_after_the_container_is_rejected(self):
        # An unrelated process of this host, as when the daemon runs elsewhere
        self.in_cgroup(7, "0::/user.slice\n")
        (self.cgroups / "user.slice").mkdir()
        assert host_health.cgroup_of(7, CONTAINER, str(self.proc)) == ""
        # Cgroup version 1, which has one line per controller
        self.in_cgroup(8, f"4:memory:/docker/{CONTAINER}\n")
        assert host_health.cgroup_of(8, CONTAINER, str(self.proc)) == ""
        # A path that would lead outside the cgroup tree
        self.in_cgroup(9, f"0::/../../{CONTAINER}\n")
        assert host_health.cgroup_of(9, CONTAINER, str(self.proc)) == ""
        assert host_health.cgroup_of(10, CONTAINER, str(self.proc)) == ""

    def sessions_noted(self) -> list[dict]:
        noted = Path(self.host.state.traced_sessions.path).read_text()
        return [json.loads(line) for line in noted.splitlines()]

    def watched(self, looks: int) -> host_health.HealthRecord:
        """The record of a session after the given number of looks, with
        its use growing between them."""
        stop = threading.Event()
        used = iter(range(looks))

        def wait(seconds: float) -> bool:
            step = next(used, None)
            if step is None:
                return True
            self.session.use(memory=2.0 + step, cpu_seconds=3.0 * (step + 1))
            return False

        watched = host_health.Watched()
        with (
            mock.patch.object(
                host_health, "container_process", lambda name: (7, CONTAINER)
            ),
            mock.patch.object(
                host_health, "cgroup_of", lambda *found: str(self.cgroup)
            ),
            mock.patch.object(stop, "wait", wait),
        ):
            host_health.watch(
                self.host, "claude-proj", "gVisor (gv)", watched, None, stop
            )
        assert watched.record is not None
        assert watched.measured
        return watched.record

    def recorded_without_cgroup(
        self, told: bool, last: bool = False, behind: bool = False
    ) -> str:
        """A session whose cgroup is not found (cgroup version 1, a daemon
        elsewhere), with a monitor that is told of curl when it is, as
        gVisor tells of it, and of wget last, written as it finishes, and
        not done by then where it is behind. What the launcher says when
        it is over."""

        class Monitor:
            def __init__(self) -> None:
                self.told = False
                self.made = False
                self.record: host_health.HealthRecord | None = None

            def sandbox_made(self) -> None:
                self.made = True

            def name_of(self, pid: int) -> str:
                return "?"

            def attach(self, record: host_health.HealthRecord, container: str) -> None:
                assert self.made
                assert container == CONTAINER
                self.record = record
                if told:
                    self.told = True
                    curl = {"pid": 812, "ppid": 1, "exe": "/usr/bin/curl", "argv": []}
                    record.note_at(None, False, curl)

            def finish(self) -> bool:
                if last and self.record:
                    wget = {"pid": 813, "ppid": 1, "exe": "/usr/bin/wget", "argv": []}
                    self.record.note_at(None, False, wget)
                return not behind

        monitor = Monitor()
        with (
            mock.patch.object(
                host_health, "container_process", lambda name: (7, CONTAINER)
            ),
            mock.patch.object(host_health, "cgroup_of", lambda *found: ""),
            mock.patch.object(host_health, "SOON_OVER", 0.0),
            contextlib.redirect_stderr(io.StringIO()) as said,
            host_health.health_recorded(
                self.host, "claude-proj", "gVisor (gv)", monitor
            ),
        ):
            pass
        return said.getvalue()

    def test_what_runs_is_recorded_when_the_cgroup_is_not_found(self):
        said = self.recorded_without_cgroup(told=True)
        (noted,) = self.sessions_noted()
        kept = Path(self.host.state.process_records_dir, noted["processes"])
        read = processes.read_record(kept)
        assert [process.pid for process in read.processes] == [812]
        assert read.samples == []
        # Memory and CPU use alone were not recorded, and that is said
        assert "memory and CPU use of this session was not recorded" in said

    def test_what_the_monitor_was_told_last_is_written_before_it_is_kept(self):
        said = self.recorded_without_cgroup(told=True, last=True)
        (noted,) = self.sessions_noted()
        kept = Path(self.host.state.process_records_dir, noted["processes"])
        read = processes.read_record(kept)
        assert [process.pid for process in read.processes] == [812, 813]
        assert "MISSING" not in said

    def test_a_monitor_still_reading_as_the_record_is_kept_is_said(self):
        said = self.recorded_without_cgroup(told=True, behind=True)
        assert (
            "what gVisor (gv) told last of this session may be MISSING from its"
            " record, it was still being read once the session ended"
        ) in said

    def test_a_record_that_could_not_be_made_says_what_was_not_recorded(self):
        def unmade(*args: object) -> host_health.HealthRecord:
            raise OSError(28, "No space left on device")

        with mock.patch.object(host_health.HealthRecord, "begin", unmade):
            said = self.recorded_without_cgroup(told=True)
        assert (
            "neither the memory and CPU use of this session nor what ran in it"
            " was recorded, its record could not be made: [Errno 28] No space"
            " left on device"
        ) in said
        # Said once, by why nothing was recorded: not by the cgroup
        assert "cgroup" not in said
        assert not Path(self.host.state.traced_sessions.path).exists()
        # Without a monitor, of the memory and CPU use alone
        watched = host_health.Watched(unmade="it could not")
        with contextlib.redirect_stderr(io.StringIO()) as alone:
            host_health._say_unrecorded(watched, None, 0.0)
        assert alone.getvalue() == (
            "claude-airlock: the memory and CPU use of this session was not"
            " recorded, its record could not be made: it could not\n"
        )

    def test_a_record_without_cgroup_nor_what_ran_is_not_kept(self):
        said = self.recorded_without_cgroup(told=False)
        assert not Path(self.host.state.traced_sessions.path).exists()
        assert list(Path(self.host.state.process_records_dir).glob("*")) == []
        assert "memory and CPU use of this session was not recorded" in said

    def test_health_is_written_in_the_format_of_the_watcher(self):
        record = self.watched(looks=2)
        assert record.path.name.endswith(".jsonl.part")
        assert record.path.stat().st_mode & 511 == 384
        assert processes.watcher_started(record.path)
        read = processes.read_record(record.path)
        assert read.outside == "gVisor (gv)"
        (sample,) = read.samples
        assert sample.memory == (2 * GIB, 16 * GIB)
        assert sample.cpus == 1.5
        # No process count, because the cgroup counts the runtime's threads,
        # and nothing that is only visible from inside the session
        assert sample.pids is None
        assert (sample.tmpfs, sample.largest) == ({}, ())

    def test_the_busiest_under_gvisor_are_those_the_reader_says(self):
        class Read:
            latest: cpu_inside.Reading | None = None
            ended: float | None = None

        noted: list[dict] = []
        reader = Read()
        names = {7: "node", 8: "python3"}
        health = host_health.ReadHealth(
            lambda **said: noted.append(said), reader, lambda pid: names.get(pid, "?")
        )

        def lines() -> list[dict]:
            return [said["health"] for said in noted if "health" in said]

        reader.latest = cpu_inside.Reading(10.0, 100, {7: (1, 100), 8: (2, 50)})
        self.session.use(memory=1.0, cpu_seconds=1.0)
        health.look_at(str(self.cgroup), 100.0)
        # Over the 30 seconds between the two readings: a process that
        # started since used all it says
        reader.latest = cpu_inside.Reading(
            40.0, 100, {7: (1, 4600), 8: (2, 350), 9: (3, 30)}
        )
        self.session.use(memory=1.0, cpu_seconds=60.0)
        health.look_at(str(self.cgroup), 130.0)
        assert lines()[-1]["busy"] == [
            [7, 150.0, "node"],
            [8, 10.0, "python3"],
            [9, 1.0, "?"],
        ]
        # No reading since: no busiest, rather than those of before
        health.look_at(str(self.cgroup), 160.0)
        assert "busy" not in lines()[-1]
        # The reader ended: said once, on a line well after it did, the
        # reader ends with the session a moment before its cgroup goes
        reader.ended = 189.0
        health.look_at(str(self.cgroup), 190.0)
        assert "busy_unread" not in lines()[-1]
        health.look_at(str(self.cgroup), 220.0)
        assert lines()[-1]["busy_unread"] is True
        health.look_at(str(self.cgroup), 250.0)
        assert "busy_unread" not in lines()[-1]
        assert len(lines()) == 5

    def test_the_lines_go_on_under_gvisor_while_the_reader_says_claude_works(self):
        class Read:
            latest: cpu_inside.Reading | None = None
            ended: float | None = None

        noted: list[dict] = []
        reader = Read()
        health = host_health.ReadHealth(
            lambda **said: noted.append(said), reader, lambda _pid: "?"
        )
        self.session.use(cpu_seconds=1.0)

        def looked(since: float, seconds: float) -> list[dict]:
            """The lines of so many seconds of next to no CPU."""
            before = len(noted)
            for at in range(int(since), int(since + seconds), 10):
                health.look_at(str(self.cgroup), float(at))
            lines = [said["health"] for said in noted[before:]]
            return [line for line in lines if not line.get("unsaid")]

        reader.latest = cpu_inside.Reading(10.0, 100, {}, at_work=True)
        assert not any("quiet" in line for line in looked(100, 3600))
        # What a reader that ended said last is not taken for now
        reader.ended = 3700.0
        assert [line.get("quiet") for line in looked(3700, 3600)][-1] is True

    def test_the_reader_is_started_under_gvisor_where_a_monitor_names(self):
        class Monitor:
            told = True

            def sandbox_made(self) -> None: ...

            def attach(
                self, record: host_health.HealthRecord, container: str
            ) -> None: ...

            def name_of(self, pid: int) -> str:
                return "?"

        started: list[tuple] = []

        def popen(*args: str, **options: object) -> subprocess.Popen:
            started.append((args, options))
            return subprocess.Popen(
                [sys.executable, "-c", "pass"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )

        stop = threading.Event()
        with (
            mock.patch.object(
                host_health, "container_process", lambda name: (7, CONTAINER)
            ),
            mock.patch.object(
                host_health, "cgroup_of", lambda *found: str(self.cgroup)
            ),
            mock.patch.object(stop, "wait", lambda seconds: True),
            mock.patch.object(cpu_inside, "docker_popen", popen),
        ):
            # A record each, by the name of its session
            for session, monitor in (("claude-proj", None), ("claude-two", Monitor())):
                host_health.watch(
                    self.host,
                    session,
                    "gVisor (gv)",
                    host_health.Watched(),
                    monitor,
                    stop,
                )
        # Once, with a monitor alone, by the container's id, in a session
        # of its own: Ctrl-C at the terminal is the chat's
        ((args, options),) = started
        assert args == ("exec", "-i", "--workdir=/", CONTAINER, *cpu_inside.ARGV)
        assert options["start_new_session"] is True

    def test_running_into_the_process_limit_is_noted_in_the_record(self):
        self.session.set("pids.events", "max 3")
        read = processes.read_record(self.watched(looks=1).path)
        assert read.process_limit == 3
        assert read.limit_ends_session
        # Under Docker's own runtime it does not, the watcher's record says
        assert not processes.ProcessRecord().limit_ends_session

    def test_the_process_limit_is_noted_as_soon_as_it_is_run_into(self):
        events = self.cgroup / "pids.events"
        events.write_text("max 0\n")

        def count(hits: int) -> None:
            # In one write over what was there, as the kernel changes it:
            # the file is never seen empty
            with open(events, "r+b", buffering=0) as file:
                file.write(b"max %d\n" % hits)

        noted: list[dict] = []
        stop = threading.Event()
        watcher = threading.Thread(
            target=host_health.watch_limits,
            args=(str(self.cgroup), noted_as(noted), self.out_of_memory(noted), stop),
            daemon=True,
        )
        watcher.start()
        count(1)
        for _ in range(100):
            if noted:
                break
            time.sleep(0.05)
        # Counted once more as the session ends, and nothing new after that
        count(2)
        stop.set()
        watcher.join(5)
        assert not watcher.is_alive()
        assert noted == [{"limit": "pids", "hits": 1}, {"limit": "pids", "hits": 2}]

    def test_what_is_counted_just_as_the_watcher_is_stopped_is_noted_too(self):
        events = self.cgroup / "pids.events"
        events.write_text("max 1\n")
        noted: list[int] = []
        stop = threading.Event()
        read = host_health._process_limit_hits

        def then_stopped(descriptor: int) -> int | None:
            # The limit is run into once more and the session ends, both
            # right after the watcher has read the count
            hits = read(descriptor)
            if not stop.is_set():
                with open(events, "r+b", buffering=0) as file:
                    file.write(b"max 2\n")
                stop.set()
            return hits

        with (
            mock.patch.object(host_health, "_process_limit_hits", then_stopped),
            mock.patch.object(host_health, "ASK_EVERY", 0.01),
        ):
            host_health.watch_limits(
                str(self.cgroup),
                lambda **said: noted.append(said["hits"]),
                cgroup.OutOfMemory(self.fail, since=0),
                stop,
            )
        assert noted == [1, 2]

    def test_a_cgroup_that_does_not_count_them_is_not_waited_on(self):
        never = threading.Event()
        ended = cgroup.OutOfMemory(self.fail, since=0)
        # No pids.events nor memory.events, as without the controllers:
        # returns at once
        (self.cgroup / "memory.events").unlink()
        host_health.watch_limits(str(self.cgroup), self.fail, ended, never)
        for name in ("pids.events", "memory.events"):
            self.session.set(name, "nothing of use")
        host_health.watch_limits(str(self.cgroup), self.fail, ended, never)

    def out_of_memory(self, noted: list[dict]) -> cgroup.OutOfMemory:
        """What notes the processes ended for want of memory, from none
        on as the launcher's own does, to noted."""
        return cgroup.OutOfMemory(noted_as(noted), since=0)

    def count_kills(self, kills: int) -> None:
        """The kernel's count of the processes it ended for want of
        memory, in one write over what was there, as the kernel changes
        it: the file is never seen empty."""
        with open(self.cgroup / "memory.events", "r+b", buffering=0) as file:
            file.write(b"low 0\nhigh 0\nmax %d\noom %d\noom_kill %d\n" % ((kills,) * 3))

    def test_an_out_of_memory_is_noted_as_soon_as_the_kernel_counts_it(self):
        noted: list[dict] = []
        stop = threading.Event()
        watcher = threading.Thread(
            target=host_health.watch_limits,
            args=(str(self.cgroup), self.fail, self.out_of_memory(noted), stop),
            daemon=True,
        )
        watcher.start()
        self.count_kills(1)
        for _ in range(100):
            if noted:
                break
            time.sleep(0.05)
        # Noted before the cgroup goes, a moment after the kill: no look
        # at the health came in between
        assert noted == [{"oom": 1, "gone": []}]
        # Once more as the session ends, and nothing new after that
        self.count_kills(2)
        stop.set()
        watcher.join(5)
        assert not watcher.is_alive()
        assert noted == [{"oom": 1, "gone": []}, {"oom": 2, "gone": []}]

    def test_an_out_of_memory_is_noted_once_whoever_reads_it_first(self):
        noted: list[dict] = []
        ended = self.out_of_memory(noted)
        health = cgroup.CgroupHealth(noted_as(noted), ended)
        stopped = threading.Event()
        stopped.set()
        self.count_kills(1)
        # The look at the health reads it first, the wait reads the same
        health.look_at(str(self.cgroup), 1.0)
        host_health.watch_limits(str(self.cgroup), self.fail, ended, stopped)
        self.count_kills(2)
        # And the other way round
        host_health.watch_limits(str(self.cgroup), self.fail, ended, stopped)
        health.look_at(str(self.cgroup), 2.0)
        ooms = [said for said in noted if "oom" in said]
        assert ooms == [{"oom": 1, "gone": []}, {"oom": 2, "gone": []}]

    def test_an_out_of_memory_is_in_the_record_once(self):
        # A kill as the session starts, before any look: the cgroup is the
        # container's own, its count is of this session
        self.count_kills(1)
        record = self.watched(looks=2).path
        lines = [json.loads(line) for line in record.read_text().splitlines()]
        assert [line["oom"] for line in lines if "oom" in line] == [1]
        (ended,) = processes.read_record(record).ended
        assert ended.times == 1

    @staticmethod
    def fail(**said: object) -> None:
        raise AssertionError(said)

    def test_a_finished_record_is_listed_for_the_trace(self):
        record = self.watched(looks=1)
        assert host_health.running_health(self.host) == [
            (str(record.path), "claude-proj", record.start)
        ]
        record.keep(self.host, record.start + 9)
        assert host_health.running_health(self.host) == []
        (noted,) = self.sessions_noted()
        assert noted["name"] == "claude-proj"
        assert noted["end"] == record.start + 9
        kept = Path(self.host.state.process_records_dir, noted["processes"])
        assert kept.name.endswith(".jsonl")
        assert processes.read_record(kept).outside == "gVisor (gv)"

    def test_the_trace_of_a_session_that_runs_has_what_its_record_has_so_far(self):
        start = started.Start(
            "gVisor (gv)",
            "",
            "16g",
            "512",
            "",
            False,
            recorded=("processes", "memory and CPU use"),
        )
        started.note_start(self.host, "claude-proj", start)
        record = host_health.HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        # Told what runs, as gVisor tells it
        record.note(note=Note.MONITORED)
        record.note_at(
            record.start + 1,
            False,
            {"pid": 60, "ppid": 2, "exe": "/usr/bin/git", "argv": ["git", "status"]},
        )
        self.write_transcript("0a", prompts_at(record.start, record.start + 10))
        stdout = self.launch("--trace", "--verbose").stdout
        assert "processes 1 seen to run, as gVisor (gv) told" in stdout
        assert "  exec        [60] git status" in stdout
        assert "NOT IN THE TRACE" not in stdout
        # Once kept, from its line of the record alone
        record.keep(self.host, record.start + 20)
        stdout = self.launch("--trace", "--verbose").stdout
        assert stdout.count("processes 1 seen to run") == 1
        assert stdout.count("[60] git status") == 1

    def test_lines_that_could_not_be_written_are_said_once_one_can_be(self):
        # A session can fill the disk the record is on for a moment, to
        # have what ran then go without a word
        record = self.watched(looks=1)
        kept = record._file
        assert kept is not None
        record._file = FullDisk()
        record.note_at(
            record.start + 2, False, {"pid": 60, "ppid": 2, "exe": "/c", "argv": ["c"]}
        )
        record.note(health={"mem": [1, 2]})
        record._file = kept
        record.note_at(
            record.start + 4,
            False,
            {"pid": 70, "ppid": 2, "exe": "/ls", "argv": ["ls"]},
        )
        record.keep(self.host, record.start + 9)
        (noted,) = self.sessions_noted()
        read = processes.read_record(
            Path(self.host.state.process_records_dir, noted["processes"])
        )
        (gap,) = read.unwritten
        assert gap.lines == 2
        assert [process.pid for process in read.processes] == [70]

    def kept_with_a_full_disk(self, room_at_the_end: bool) -> processes.ProcessRecord:
        """The record of a session whose disk was full from a moment on,
        that has room again as the record is kept or not, as it reads."""
        record = self.watched(looks=1)
        kept = record._file
        assert kept is not None
        record._file = cast(LineFile, FullDisk())
        record.note_at(
            record.start + 2, False, {"pid": 60, "ppid": 2, "exe": "/c", "argv": ["c"]}
        )
        if room_at_the_end:
            record._file = kept
        else:
            kept.close()
        record.keep(self.host, record.start + 9)
        (noted,) = self.sessions_noted()
        path = Path(self.host.state.process_records_dir, noted["processes"])
        return processes.read_record(path)

    def test_lines_unwritten_to_the_end_are_said_as_the_record_is_kept(self, capsys):
        # No line comes after the last to say them: the disk has room again
        # once the session's container is gone, as it is kept
        read = self.kept_with_a_full_disk(room_at_the_end=True)
        (gap,) = read.unwritten
        assert gap.lines == 1
        assert read.noted_processes(read.watched_from or 0.0, gap.until) is None
        assert "NOT BE WRITTEN" not in capsys.readouterr().err

    def test_lines_that_still_cannot_be_written_are_said_to_the_user(self, capsys):
        # A session can keep the disk full until it is over: the record
        # cannot say what it is missing, the launcher says it then
        self.kept_with_a_full_disk(room_at_the_end=False)
        said = capsys.readouterr().err
        assert "the record of this session could NOT BE WRITTEN from" in said
        assert "(1 of its lines), nor can it say so" in said

    def test_the_launcher_says_it_is_still_there_as_the_watcher_does(self):
        record = self.watched(looks=1)
        stop = threading.Event()
        beats = iter([False, False, True])
        with mock.patch.object(stop, "wait", lambda seconds: next(beats)):
            record.beat(stop)
        record.keep(self.host, record.start + 9)
        (noted,) = self.sessions_noted()
        path = Path(self.host.state.process_records_dir, noted["processes"])
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        assert sum(line.get("note") == Note.ALIVE for line in lines) == 2
        read = processes.read_record(path)
        assert read.beat == HEARTBEAT_EVERY
        # Heard of to the last, and not past a silence longer than it keeps
        assert read.silent_from(read.heard + HEARTBEAT_EVERY) is None
        later = read.heard + 3 * HEARTBEAT_EVERY
        assert read.silent_from(later) == read.heard
        assert read.noted_processes(read.heard, later) is None
        said = shown.silence(read, later, end_said=False)
        assert said is not None
        assert "INCOMPLETE, its launcher said nothing after" in said

    def test_readings_after_a_time_are_read_from_a_growing_record(self):
        record = self.watched(looks=2)
        tail = tails.RecordTail(str(record.path), "claude-proj")
        (sample,) = tail.health_since(record.start - 1)
        assert sample.memory == (2 * GIB, 16 * GIB)
        assert tail.health_since(time.time() + 1) == []
        assert tails.RecordTail(str(self.work / "none"), "x").health_since(0.0) == []

    def test_a_growing_record_is_taken_a_whole_line_at_a_time(self):
        record = self.watched(looks=1)
        tail = tails.RecordTail(str(record.path), "claude-proj")
        tail.poll()
        with open(record.path, "a", encoding="utf-8") as file:
            file.write('{"t": 5.0, "listen": 8080, "on": "0.0.0.0", "pi')
        assert tail.poll() == []
        with open(record.path, "a", encoding="utf-8") as file:
            file.write('ds": []}\n')
        (event,) = tail.poll()
        assert "tcp 0.0.0.0:8080  OPEN to its network" in event.details[0]

    def test_the_next_launcher_finishes_the_record_of_a_killed_one(self):
        record = self.watched(looks=1)
        # This launcher is alive, so its record is left alone
        host_health.collect_left_behind(self.host)
        assert record.path.exists()
        gone = Launcher(2**22 - 7, "long ago")
        with mock.patch.object(host_health.HealthRecord, "found", lambda path: record):
            record.launcher = gone
            host_health.collect_left_behind(self.host)
        assert not record.path.exists()
        (noted,) = self.sessions_noted()
        assert noted["project"] == str(self.project)

    def test_a_file_without_a_valid_first_line_is_not_a_record(self):
        directory = Path(self.host.state.process_records_dir)
        directory.mkdir(parents=True)
        for name, said in (
            ("a", ""),
            ("b", "{}"),
            ("c", '{"note": "started"}'),
            ("d", "["),
        ):
            (directory / f"{name}.jsonl.part").write_text(said + "\n")
        assert host_health.being_written(self.host) == []
