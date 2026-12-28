#!/usr/bin/env python3
"""--trace --follow of what a session's watcher says aloud, and of a docker
that does not answer."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from follow_harness import DONE, Following, WatchedTest, add
from packets import UNNAMED, answer, pcap_file, sample_capture, tcp
from transcribed import prompt

from claude_airlock import docker as docker_module
from claude_airlock.events import Kind
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.proc import processes
from claude_airlock.recording.proc.host_health import HealthRecord
from claude_airlock.recording.procwatch import Note
from claude_airlock.report import follow, follow_network, rounds


class FollowWatcherTest(WatchedTest):
    def test_how_a_session_is_doing_shows_as_its_watcher_says_it(self):
        about = {
            "project": str(self.project),
            "start": self.now,
            "pid": os.getpid(),
            "launched": "",
        }
        # Where the watcher says it, a file of the launcher's
        said = Path(processes.aloud_path(self.host, "claude-proj.procs"))
        lines = [
            # From before the following began, and not about its health
            {"t": self.now - 60, "health": {"mem": [1, 2**34]}},
            {"t": self.now + 60, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x"]},
            {"t": self.now + 60, "health": {"mem": [2**31, 2**34], "cpu": 12.0}},
            {"t": self.now + 61, "oom": 1, "gone": [[812, 2**33, "node"]]},
            "not a line of it",
        ]
        said.write_text("".join(json.dumps(line) + "\n" for line in lines))
        following = Following(self, FAKE_PS=f"claude-proj.procs\t{json.dumps(about)}")
        shown = following.until("OUT OF MEMORY")
        assert shown.count("sandbox  health") == 2
        assert "sandbox  health      mem 2g of 16g (12%)  cpu 12%" in shown
        assert "gone since: [812] node 8g" in shown
        # Read on from where it was, nothing of it is shown again
        add(self.file, self.last)
        assert "health" not in following.until(DONE)
        # Read on the host: neither docker's log of the watcher, which a
        # session given the docker socket can read too, nor anything run
        # next to the session
        assert [c for c in self.calls() if c[:1] in (["logs"], ["exec"])] == []

    def watched(self, *lines: dict) -> str:
        """The watcher of the session next to its capture, which says
        these lines aloud, to the file of the launcher's it is given:
        what docker lists of the two."""
        about = {
            "project": str(self.project),
            "start": self.now,
            "pid": os.getpid(),
            "launched": "",
        }
        said = Path(processes.aloud_path(self.host, "claude-proj.procs"))
        said.write_text("".join(json.dumps(line) + "\n" for line in lines))
        return f"{self.ps}\nclaude-proj.procs\t{json.dumps(about)}"

    def test_a_connection_says_which_process_made_it_as_it_is_made(self):
        then = time.time() - 5
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([(then, tcp("198.51.100.7", 443), True)]))
        both = self.watched(
            {"t": then - 1, "pid": 640, "ppid": 1, "exe": "/bin/bash", "argv": ["sh"]},
            {
                "t": then,
                "pid": 812,
                "ppid": 640,
                "exe": "/usr/bin/curl",
                "argv": ["curl", "-sS", "https://good.test"],
            },
            {
                "t": then,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {"t": then, "listen": 8080, "on": "0.0.0.0", "pids": [812]},
        )
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        who = "by: [812] curl -sS https://good.test < bash"
        assert f"tcp/https 198.51.100.7:443  opened  {who}" in shown
        assert f"listen      tcp 0.0.0.0:8080  OPEN to its network  {who}" in shown
        # Nothing is run next to the session for it, the watcher is heard
        assert [
            c[:2] for c in self.calls() if c[:1] == ["exec"] and "sh" not in c
        ] == []

    def test_the_process_of_a_connection_is_said_once_and_claude_briefly(self):
        then = time.time() - 5
        captured = self.work / "capture.pcap"
        # One connection opened, used and closed, one of Claude Code's own
        # and one of a claude a command started, the two to a port without a
        # name: which ports have one is the host's services file to say
        captured.write_bytes(
            pcap_file(
                [
                    (then, tcp("198.51.100.7", 443), True),
                    (then, answer("198.51.100.7", 443), False),
                    (
                        then + 0.1,
                        tcp("198.51.100.7", 443, 0x18, b"x" * 500, 1, 1),
                        True,
                    ),
                    (then + 1, tcp("198.51.100.7", 443, 0x11, b"", 501, 1), True),
                    (then + 1, answer("198.51.100.7", 443, 0x11, 1, 502), False),
                    (then + 2, tcp("198.51.100.8", UNNAMED), True),
                    (then + 3, tcp("198.51.100.9", UNNAMED), True),
                ]
            )
        )
        claude = "/usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        init = ["/sbin/docker-init", "--", "claude"]
        both = self.watched(
            {"t": then - 9, "pid": 1, "ppid": 0, "exe": init[0], "argv": init},
            {
                "t": then - 9,
                "pid": 2,
                "ppid": 1,
                "exe": claude,
                "argv": ["claude", "-p"],
            },
            {"t": then - 1, "pid": 640, "ppid": 2, "exe": "/bin/bash", "argv": ["sh"]},
            {
                "t": then,
                "pid": 812,
                "ppid": 640,
                "exe": "/usr/bin/curl",
                "argv": ["curl", "-sS", "https://good.test"],
            },
            {
                "t": then,
                "pid": 813,
                "ppid": 640,
                "exe": claude,
                "argv": ["claude", "-p"],
            },
            {
                "t": then,
                "port": 40443,
                "to": "198.51.100.7",
                "to_port": 443,
                "pids": [812],
            },
            {
                "t": then,
                "port": 40000 + UNNAMED,
                "to": "198.51.100.8",
                "to_port": UNNAMED,
                "pids": [2],
            },
            {
                "t": then,
                "port": 40000 + UNNAMED,
                "to": "198.51.100.9",
                "to_port": UNNAMED,
                "pids": [813],
            },
        )
        curl = "by: [812] curl -sS https://good.test < bash"
        nested = "by: [813] claude.exe -p < bash < Claude Code"
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        # Up to the session's Claude Code
        assert f"[n1] tcp/https 198.51.100.7:443  opened  {curl} < Claude Code" in shown
        (closed,) = [line for line in shown.splitlines() if "closed after" in line]
        assert "by: " not in closed
        assert f"[n2] tcp 198.51.100.8:{UNNAMED}  opened  by: [2] Claude Code" in shown
        assert f"[n3] tcp 198.51.100.9:{UNNAMED}  opened  {nested}" in shown
        # Verbose, all of it is said
        verbose = Following(
            self, "--verbose", FAKE_PS=both, FAKE_CAPTURE=str(captured)
        ).until(DONE)
        (closed,) = [line for line in verbose.splitlines() if "closed after" in line]
        assert f"{curl} < claude.exe < docker-init" in closed
        assert "by: [2] claude.exe -p < docker-init" in verbose

    def test_a_watcher_that_says_no_more_aloud_is_said_once(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        both = self.watched({"t": time.time() - 5, "note": "hushed"})
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        shown = following.until("no longer said")
        assert (
            "# processes   which process makes a connection is no longer said as"
            " claude-proj runs" in shown
        )
        add(self.file, self.last)
        assert "no longer said" not in following.until(DONE)

    def test_what_a_watcher_says_no_more_of_is_said_as_what_it_is(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        then = time.time() - 5
        # A command line written to read as the watcher's word is none
        forged = '\n{"t": 1.0, "note": "hushed"}\n'
        both = self.watched(
            {"t": then, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x", forged]},
            {"t": then, "note": "opened hushed"},
            {"t": then, "note": "listeners hushed"},
            {"t": then, "note": "starts hushed"},
        )
        following = Following(self, FAKE_PS=both, FAKE_CAPTURE=str(captured))
        shown = following.until("wait for connections are no longer said")
        assert (
            "# processes   the files of secrets its processes open are no longer"
            " said as claude-proj runs, its watcher said as much as it says aloud:"
            " --trace has them all once the session is over\n"
        ) in shown
        assert (
            "# processes   its sockets that start to wait for connections are no"
            " longer said as claude-proj runs" in shown
        )
        add(self.file, self.last)
        shown += following.until(DONE)
        assert shown.count("no longer said") == 2
        # Neither what it still says, nor what is not shown as it is said
        assert "which process makes a connection" not in shown
        assert "programs it starts" not in shown

    @staticmethod
    def looked(network: follow_network.NetworkFollower, looks: int = 1) -> list[str]:
        """What so many looks of what follows the network give, one after
        the other as the dashboard has it look, without reading into a
        sidecar: the first line of each event."""
        shown = []
        for _ in range(looks):
            found = rounds.Round()
            network.paced(found, False, False)
            shown += [event.lines[0] for _, event in found.events]
        return shown

    def test_what_a_session_recorded_from_outside_did_last_is_shown_once_over(self):
        record = HealthRecord.begin(self.host, "claude-proj", "runsc")
        record.note(note=Note.MONITORED)
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        record.note_at(None, False, cat)
        login = {"opened": "/home/me/.config/gh/hosts.yml", "secret": "gh"}
        record.note_at(None, True, {**login, "pids": [7]})
        network = follow.Follower(self.host, True, into_sidecars=False).network
        gh = "/home/me/.config/gh/hosts.yml, the login of gh, OPENED  by: [7] cat x"
        assert self.looked(network) == [gh]
        # Its last moment: a key is read, under a name written to draw on
        # the terminal, it runs out of memory, and its record is kept
        key = {"opened": "/home/me/.ssh/id_ed25519\n\x1b[2J", "secret": "ssh"}
        record.note_at(None, True, {**key, "pids": [7]})
        record.note(oom=1, gone=[[7, 2**33, "cat"]])
        record.keep(self.host, time.time())
        last = self.looked(network, rounds.LOOK_EVERY)
        assert last[0] == (
            "/home/me/.ssh/id_ed25519\\n[2J, a file of SSH, OPENED  by: [7] cat x"
        )
        assert last[1:] == [
            "OUT OF MEMORY, a process was ended for it  gone since: [7] cat 8g"
        ]
        # Once: its record is read no more
        assert self.looked(network, 2 * rounds.LOOK_EVERY) == []
        assert network._records == {}
        assert network._over == []

    def said_aloud(self, started: float, *lines: dict) -> tuple[Path, str]:
        """The file the watcher of claude-proj started then says aloud to,
        as its launcher began it, with what the watcher said since, and
        what docker lists of that watcher."""
        watcher = processes.Watcher.name_for("claude-proj")
        about = {
            "project": str(self.project),
            "start": started,
            "pid": os.getpid(),
            "launched": "",
        }
        whose = {"t": started, "note": Note.WHOSE, "session": "claude-proj", **about}
        aloud = Path(processes.aloud_path(self.host, watcher))
        aloud.write_text("".join(json.dumps(line) + "\n" for line in (whose, *lines)))
        return aloud, f"{watcher}\t{json.dumps(about)}"

    def test_what_a_watcher_said_last_is_shown_once_its_session_is_over(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        aloud, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        # Up to the look that asks docker again which watchers run
        assert self.looked(network, rounds.LOOK_EVERY) == []
        # Its last moment: a key is read, under a name written to draw on
        # the terminal, and the session ends, its watcher with it
        key = {"opened": "/home/me/.ssh/id_ed25519\n\x1b[2J", "secret": "ssh"}
        with open(aloud, "a") as said:
            said.write(json.dumps({"t": time.time(), **key, "pids": [7]}) + "\n")
        monkeypatch.setenv("FAKE_PS", "")
        assert self.looked(network) == [
            "/home/me/.ssh/id_ed25519\\n[2J, a file of SSH, OPENED  by: [7] cat x"
        ]
        assert network._watchers == {}
        assert self.looked(network, 2 * rounds.LOOK_EVERY) == []

    def test_what_the_next_session_of_a_name_says_is_not_read_as_the_last_of_one(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        aloud, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        assert self.looked(network, rounds.LOOK_EVERY) == []
        # Over, and the next session of the project has its name by the
        # next look at what docker lists: its watcher was given a file of
        # the same name, which holds more than was read of the first
        key = {"opened": "/home/me/.ssh/id_ed25519", "secret": "ssh", "pids": [9]}
        later = [{"t": self.now + 5, **cat, "pid": 9, "argv": ["cat", "y" * 200]}]
        later.append({"t": self.now + 6, **key})
        aloud, listed = self.said_aloud(self.now + 5, *later)
        monkeypatch.setenv("FAKE_PS", listed)
        shown = self.looked(network, 2 * rounds.LOOK_EVERY)
        # Said once, by what follows the session it is of
        assert len(shown) == 1
        assert shown[0].startswith("/home/me/.ssh/id_ed25519, a file of SSH, OPENED")
        (tail,) = network._watchers.values()
        assert [process.pid for process in tail.record.processes] == [9]
        # Nor is a file that is gone read: its launcher let go of it
        aloud.unlink()
        monkeypatch.setenv("FAKE_PS", "")
        assert self.looked(network, 2 * rounds.LOOK_EVERY) == []

    def test_what_the_next_session_of_a_name_says_is_read_once_as_it_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        cat = {"pid": 7, "ppid": 1, "exe": "/usr/bin/cat", "argv": ["cat", "x"]}
        _, listed = self.said_aloud(self.now, {"t": self.now, **cat})
        monkeypatch.setenv("FAKE_PS", listed)
        network = follow.Follower(self.host, True, into_sidecars=False).network
        # The look that asks docker which watchers run: the next ones read
        # what is said alone, until docker is asked again
        assert self.looked(network) == []
        # Meanwhile the session is over and the next of the project runs
        # in a container of its name: its watcher was given a file of the
        # same name, which holds more than was read of the first
        key = {"opened": "/home/me/.ssh/id_ed25519", "secret": "ssh", "pids": [9]}
        later = [{"t": self.now + 5, **cat, "pid": 9, "argv": ["cat", "y" * 200]}]
        later.append({"t": self.now + 6, **key})
        _, listed = self.said_aloud(self.now + 5, *later)
        monkeypatch.setenv("FAKE_PS", listed)
        # Not read on by what followed the first, from where that was
        assert self.looked(network, rounds.LOOK_EVERY - 1) == []
        (first,) = network._watchers.values()
        assert [process.pid for process in first.record.processes] == [7]
        # Once docker is asked, by what follows the second, from its
        # start: said once, with the process the second is known to run
        shown = self.looked(network, 2 * rounds.LOOK_EVERY)
        assert len(shown) == 1
        assert shown[0].startswith(
            "/home/me/.ssh/id_ed25519, a file of SSH, OPENED  by: [9] cat yyy"
        )
        (second,) = network._watchers.values()
        assert [process.pid for process in second.record.processes] == [9]


class FollowDockerTest(WatchedTest):
    def followed_here(
        self, monkeypatch: pytest.MonkeyPatch, **env: str
    ) -> tuple[follow.Follower, list[float]]:
        """The session followed in this process, as a chat follows it,
        against the fake docker, with what more it is run with, and the
        clock the follower goes by, moved on by hand. What its capture
        holds was made a while ago, and is all shown at the first look."""
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        for name, value in {"FAKE_PS": self.ps, "FAKE_CAPTURE": str(captured)}.items():
            monkeypatch.setenv(name, value)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        clock = [time.monotonic()]
        monkeypatch.setattr(follow_network.time, "monotonic", lambda: clock[0])
        return follow.Follower(self.host, verbose=False), clock

    @staticmethod
    def network_notes(found: rounds.Round) -> list[str]:
        return [
            note.split(maxsplit=1)[1] for note in found.notes if note.startswith("net")
        ]

    def capture_reads(self) -> int:
        """How many times the capture was read so far."""
        script = capture_module.READ_SCRIPT
        return sum(
            c[:2] == ["exec", self.SIDECAR] and script in c for c in self.calls()
        )

    def test_docker_that_cannot_be_started_is_said_once_and_asked_again(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A process docker could not be given: said in its own words, not
        # as docker that was not found, and asked again later rather than
        # given up on for good
        follower, clock = self.followed_here(monkeypatch)
        unforked = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        said = []
        with mock.patch.object(docker_module.subprocess, "run", side_effect=unforked):
            for _ in range(rounds.LOOK_EVERY + 2):
                said += self.network_notes(follower.poll())
                clock[0] += follow_network.QUIET_MOST
        # Nor is it said that no session is recorded: that is not known
        assert said == [
            (
                f"{rounds.NOT_ALL_FOLLOWED} while docker fails (docker ps cannot be"
                " started: Resource temporarily unavailable), it is asked again later"
            )
        ]
        # Once it answers, the next read looks at what runs, and says so
        assert self.network_notes(follower.poll()) == [
            "following the capture of claude-proj",
            "all followed again, from where it was: docker answers",
        ]
        clock[0] += follow_network.QUIET_MOST
        assert self.network_notes(follower.poll()) == []

    def test_a_source_docker_fails_for_does_not_end_the_read_of_the_others(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The capture of a filtered session cannot be read, docker
        # failing for it alone: the proxy's log of it still is, and the
        # follow or the chat goes on
        mine = "172.20.0.5"
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps(
                {
                    "name": "claude-proj",
                    "project": str(self.project),
                    "ip": mine,
                    "start": self.now,
                }
            )
            + "\n"
        )
        log = self.work / "access.log"
        log.touch()
        follower, clock = self.followed_here(
            monkeypatch,
            FAKE_PS=f"{self.ps}\nclaude-proj",
            FAKE_ACCESS_LOG=str(log),
        )
        follower.poll()
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT evil.test:443"
                " - -\n"
            )
        add(self.file, prompt("more"))
        ran = subprocess.run

        def run(command: list[str], *args: Any, **options: Any) -> Any:
            if command[1:3] == ["exec", self.SIDECAR]:
                raise OSError(errno.ENOMEM, "Cannot \x1b[31mallocate\nmemory")
            return ran(command, *args, **options)

        clock[0] += 1
        with mock.patch.object(docker_module.subprocess, "run", run):
            found = follower.poll()
        requests = [
            event.fields["url"] for _, event in found.events if event.kind is Kind.NET
        ]
        assert requests == ["evil.test:443"]
        # What docker said is shown made safe, on the line of the note
        assert self.network_notes(found) == [
            (
                f"{rounds.NOT_ALL_FOLLOWED} while docker fails (docker exec cannot be"
                " started: Cannot [31mallocate\\nmemory), it is asked again later"
            )
        ]

    def test_a_daemon_that_does_not_answer_is_not_asked_again_for_a_while(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Each docker command waits for its time to run out while the
        # daemon hangs, on the thread a chat listens to claude on: the
        # first of a read that does not answer ends the read, and the
        # network is left unread for a while, what the transcripts give
        # meanwhile too
        follower, clock = self.followed_here(monkeypatch)
        follower.poll()
        ran = subprocess.run

        def hanging(command: list[str], *args: Any, **options: Any) -> Any:
            if command[1:2] == ["exec"]:
                clock[0] += follow_network.FOLLOW_SECONDS
                return subprocess.CompletedProcess(command, docker_module.TIMED_OUT)
            return ran(command, *args, **options)

        clock[0] += follow_network.QUIET_MOST
        with mock.patch.object(docker_module.subprocess, "run", hanging):
            started = len(self.calls())
            hung = follower.poll()
            # Neither the status of the capture nor anything after it
            assert self.calls()[started:] == []
            for _ in range(10):
                add(self.file, prompt("more"))
                clock[0] += 1
                follower.poll()
        assert self.network_notes(hung) == [
            (
                f"{rounds.NOT_ALL_FOLLOWED} while docker fails (docker did not answer"
                f" within {follow_network.FOLLOW_SECONDS:.0f} seconds), it is asked again later"
            )
        ]
        assert len(self.calls()) == started
        clock[0] += follow_network.UNANSWERED_WAIT
        assert "docker answers" in self.network_notes(follower.poll())[-1]

    def test_docker_is_asked_less_often_while_nothing_comes(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A read of the network is a docker command for each capture, and
        # a docker ps or two at every few: some a second for as long as a
        # chat lasts, each a trip into the virtual machine of Docker
        # Desktop. While nothing comes there are fewer and fewer of them,
        # and one at every look again as soon as something comes
        follower, clock = self.followed_here(monkeypatch)
        # As a chat looks while a turn runs
        pace = 0.5

        def looks(count: int, grow: bool = False) -> tuple[int, int]:
            """How many reads of the capture so many looks made, and how
            many docker commands."""
            reads, started = self.capture_reads(), len(self.calls())
            for _ in range(count):
                if grow:
                    add(self.file, prompt("more"))
                follower.poll()
                clock[0] += pace
            return self.capture_reads() - reads, len(self.calls()) - started

        looks(4)
        # A minute in which nothing comes: a read every QUIET_MOST seconds
        # once the waits grew to that, where there was one at every look
        minute = 60 / pace
        reads, quiet = looks(int(minute))
        assert (
            60 / follow_network.QUIET_MOST
            <= reads
            <= 60 / follow_network.QUIET_MOST + 4
        )
        # With each the status of the capture at the most, and the docker
        # ps of the two kinds of sidecar every LOOK_EVERY reads: there were
        # nearly two docker commands at every look
        assert quiet <= reads * (2 + 2 / rounds.LOOK_EVERY) + 2
        assert quiet < minute / 3
        # What a transcript gives has the network read at every look
        assert looks(10, grow=True)[0] == 10
        # And so has what the capture takes in, at the look after it
        looks(int(2 * follow_network.QUIET_MOST / pace))
        more = pcap_file([(time.time() - 1, tcp("192.0.2.44", 6379), True)])
        with open(self.work / "capture.pcap", "ab") as growing:
            growing.write(more[24:])
        read = [looks(1)[0] for _ in range(int(follow_network.QUIET_MOST / pace) + 1)]
        assert read[read.index(1) + 1] == 1
