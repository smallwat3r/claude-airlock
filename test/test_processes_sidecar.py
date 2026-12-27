#!/usr/bin/env python3
"""The sidecar that records the processes of a session, and what --trace
shows of its record."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import pytest
from fakes import GIB
from harness import LauncherTest, prompts_at
from packets import pcap_file, tcp
from processes_harness import SIDECAR, ran

from claude_airlock import docker as docker_module
from claude_airlock.recording import old_records, procwatch, records, sidecar
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.proc import processes, secrets
from claude_airlock.recording.procwatch import watcher
from claude_airlock.recording.started import Start, note_end, note_start
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.recording.transcripts.copies import copied_between
from claude_airlock.settings import Host
from claude_airlock.state import stamped as stamped_as_noted

# The start of a session whose processes a watcher records
WATCHED = Start("runc", "", "16g", "512", "", False, recorded=("processes",))


def clock_past(when: float) -> None:
    """Wait for the clock to be past a time as a note is stamped, to the
    millisecond: what is noted next is then later than it."""
    deadline = time.monotonic() + 10
    while stamped_as_noted(time.time()) <= when:
        assert time.monotonic() < deadline, "the clock stands still"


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
