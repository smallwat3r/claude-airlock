#!/usr/bin/env python3
"""The sidecar that captures: the script it runs, the session that joins it,
and what is copied out of it, by a later launcher too."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import threading
import time
import unittest.mock
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from capture_harness import CapturedTest
from harness import FOLDS_CASE, LauncherTest, Result, prompts_at
from packets import dns_response, pcap_file, sample_capture, tcp

from claude_airlock import cli, errors, launcher, settings, state
from claude_airlock.action import Action
from claude_airlock.dashboard.host.maker_start import Maker
from claude_airlock.recording import records, sidecar, started
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.net.pcap_file import PcapReader
from claude_airlock.recording.proc import processes
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.report.records import net_events
from claude_airlock.sandbox.ending import Ending
from claude_airlock.sandbox.mounts import home
from claude_airlock.sandbox.net.networks import Reach
from claude_airlock.sandbox.runtime import DOCKERS_OWN

# The header of a capture file, as tcpdump writes it once it captures
PCAP_HEADER_WRITTEN = "".join(
    f"\\{byte:03o}"
    for byte in struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1024, 113)
)
# A tcpdump that writes the header of its file and captures until it is
# told to stop, with what one part does before and after that, by the
# name of its file
FAKE_TCPDUMP = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -w) file=$2; shift ;; esac
  shift
done
case "$file" in */ring.pcap) file=${{file}}0 ;; esac
case "$file" in */{part}) {before} ;; *) {others} ;; esac
printf '{header}' >"$file"
case "$file" in */{part}) {after} ;; esac
trap 'exit 0' TERM
while :; do sleep 1 & wait $!; done
"""


def ended(group: int) -> None:
    """End what is left of a group of processes, none when it is gone."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


@pytest.mark.skipif(
    not Path("/proc/self/stat").exists(),
    reason="the sidecar's script reads how its tcpdumps are in /proc, of Linux",
)
class CaptureScriptTest:
    """The script the sidecar of a capture runs, here under a directory of
    its own, with a tcpdump that plays the part."""

    @pytest.fixture(autouse=True)
    def rooted(self, tmp_path: Path, cleanup: contextlib.ExitStack) -> None:
        self.root = tmp_path / "root"
        self.root.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.go = tmp_path / "go"
        # What the sidecar says: a file, the tcpdumps it leaves behind as
        # it ends would hold a pipe open
        self.said = tmp_path / "said"
        self.cleanup = cleanup

    def in_root(self, script: str) -> str:
        """A script of the sidecar with the files it names under root."""
        named = {part.file for part in capture_module.PARTS}
        named |= {capture_module.LATEST_DIRECTORY, capture_module.READY_FILE}
        paths = "|".join(map(re.escape, sorted(named, key=len, reverse=True)))
        return re.sub(f"(?<=[ >])({paths})", lambda m: f"{self.root}{m[1]}", script)

    def tcpdump(
        self, part: str, before: str = ":", after: str = ":", others: str = ":"
    ) -> None:
        fake = self.bin / "tcpdump"
        fake.write_text(
            FAKE_TCPDUMP.format(
                part=part,
                before=before,
                after=after,
                others=others,
                header=PCAP_HEADER_WRITTEN,
            )
        )
        fake.chmod(0o755)

    def started(self) -> subprocess.Popen:
        """The sidecar's script, with what it starts in a group of its own
        that goes with the check: docker ends them with the sidecar."""
        script = self.in_root(capture_module.CAPTURE_SCRIPT)
        filters = [part.filter for part in capture_module.PARTS]
        with open(self.said, "w") as said:
            sidecar = subprocess.Popen(
                ["sh", "-c", script, "sh", *filters],
                env={
                    **os.environ,
                    "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                },
                stderr=said,
                start_new_session=True,
            )
        self.cleanup.callback(sidecar.wait)
        self.cleanup.callback(ended, sidecar.pid)
        return sidecar

    def looked_for(self, looks: int) -> subprocess.Popen:
        """The launcher's look for the capture to run, in the sidecar."""
        script = self.in_root(capture_module.READY_SCRIPT)
        looked = subprocess.Popen(["sh", "-c", script, "sh", str(looks)])
        self.cleanup.callback(looked.wait)
        self.cleanup.callback(looked.kill)
        return looked

    @property
    def ready(self) -> bool:
        return Path(f"{self.root}{capture_module.READY_FILE}").exists()

    def test_a_tcpdump_that_fails_after_a_moment_ends_the_sidecar_unready(self):
        # It takes a moment to find it may not capture, the others capture
        said = "tcpdump: any: Operation not permitted"
        self.tcpdump("downloads.pcap", before=f"sleep 0.05; echo '{said}' >&2; exit 1")
        sidecar = self.started()
        assert sidecar.wait(timeout=60) == 1
        assert said in self.said.read_text()
        assert not self.ready
        assert self.looked_for(2).wait(timeout=60) == capture_module.NOT_READY

    def test_a_tcpdump_that_ends_before_the_others_capture_ends_the_sidecar(self):
        # It wrote its header and ended, the others are still on their way
        self.tcpdump(
            "downloads.pcap",
            after="exit 3",
            others=f"until [ -e {self.go} ]; do sleep 0.01; done",
        )
        sidecar = self.started()
        assert sidecar.wait(timeout=60) == 3
        assert not self.ready
        assert (self.root / "downloads.pcap.status").read_text() == "3\n"

    def test_the_capture_is_ready_once_every_part_captures(self):
        self.tcpdump(
            "downloads.pcap", before=f"until [ -e {self.go} ]; do sleep 0.01; done"
        )
        sidecar = self.started()
        looked = self.looked_for(10_000)
        time.sleep(0.5)
        # Eight capture, the ninth has not written its header yet
        assert (sidecar.poll(), looked.poll(), self.ready) == (None, None, False)
        self.go.touch()
        assert looked.wait(timeout=60) == 0
        for part in capture_module.PARTS:
            assert Path(f"{self.root}{part.first}").stat().st_size == 24
        # It runs on, and ends as it is told to
        assert sidecar.poll() is None
        sidecar.terminate()
        assert sidecar.wait(timeout=60) == 0


class CaptureSessionTest(CapturedTest):
    def test_the_session_joins_a_sidecar_that_captures(self):
        result = self.captured()
        assert f"--network=container:{self.SIDECAR}" in result.flags
        sidecar = result.sidecar(self.SIDECAR)
        for flag in (
            # The session's own network, which the session is on through it
            "--network=claude-proj.net",
            "--cap-drop=ALL",
            "--cap-add=NET_RAW",
            "--entrypoint=sh",
        ):
            assert flag in sidecar
        # It runs tcpdump and outlives it: the session's way out is the
        # sidecar's, and would go with one that ended at its packet limit
        script = sidecar[sidecar.index("-c") + 1]
        assert script.count("tcpdump $common") == len(capture_module.PARTS) == 9
        # Of what is sent somewhere the headers alone, and of what comes
        # in no more than says where a packet is in its stream. What the
        # model sends back comes in many packets, its part takes more. Of
        # what starts a connection, a hello whole as a link carries it,
        # and the latest of that as a ring of three files of 4 MB
        own = {
            "tcp": " -s 2048 -c 100000",
            "latest": " -s 2048 -C 4 -W 3",
            "uploads": " -s 160 -c 100000",
            "elsewhere": " -s 160 -c 100000",
            "answers": " -s 96 -c 200000",
            "downloads": " -s 96 -c 100000",
        }
        assert script.startswith('common="-i any -p -n -U -Z root --immediate-mode')
        assert "mkdir -p /latest\n" in script
        # The files whose headers say the capture runs
        written = script.split("for file in ")[1]
        for number, part in enumerate(capture_module.PARTS, 1):
            flags = own.get(part.name, " -c 100000")
            started = f"tcpdump $common{flags} -w {part.file}"
            assert f'{started} "${{{number}}}" &' in script
            # Its status next to its file, and whether it captures by the
            # header of the first file it writes
            first = part.file + ("0" if part.ring else "")
            checked = f'check {part.name} {part.file}.status "${part.name}"'
            assert script.count(checked) == 2
            assert f" {first} " in f" {written.split(';')[0]} "
        stopped = '"$tcp" "$latest" "$dns" "$direct" "$flows" "$uploads"'
        stopped += ' "$elsewhere" "$answers" "$downloads"'
        assert f"trap 'kill {stopped} 2>" in script
        assert "while :" in script
        # A tcpdump for each part, and the filter of each after the script
        filters = sidecar[sidecar.index("sh", sidecar.index("-c")) + 1 :]
        assert filters == [part.filter for part in capture_module.PARTS]
        # The session joins it once its capture runs, not before
        ready = next(c for c in result.calls if c[:2] == ["exec", self.SIDECAR])
        assert ready[2:5] == ["sh", "-c", capture_module.READY_SCRIPT]
        run = next(c for c in result.calls if c[0] == "run" and c != sidecar)
        calls = result.calls
        assert calls.index(sidecar) < calls.index(ready) < calls.index(run)

    def test_no_session_joins_a_capture_not_known_to_run(self):
        said = "tcpdump: any: You don't have permission to perform this capture"
        calls: list[list[str]] = []
        removed: list[bool] = []

        def started(waited: int, running: bool) -> None:
            # docker runs the sidecar, and its look for the capture ends so
            calls.clear()
            removed.clear()

            def docker(*args: str, **_: object) -> subprocess.CompletedProcess:
                calls.append(list(args))
                ended = waited if args[0] == "exec" else 0
                return subprocess.CompletedProcess(args, ended, "", "")

            sidecar = capture_module.CaptureSidecar
            with (
                unittest.mock.patch.object(capture_module, "docker", docker),
                unittest.mock.patch.object(
                    capture_module, "container_running", return_value=running
                ),
                unittest.mock.patch.object(sidecar, "last_said", return_value=said),
                unittest.mock.patch.object(
                    sidecar, "remove", lambda _: removed.append(True)
                ),
            ):
                capture_module._start_capture(
                    settings.Settings(), self.host, "claude-a", "i"
                )

        started(0, running=True)
        assert [call[0] for call in calls] == ["run", "exec"]
        looks = capture_module.READY_SECONDS / capture_module.READY_EVERY
        assert calls[1] == [
            "exec",
            "claude-a.capture",
            *("sh", "-c", capture_module.READY_SCRIPT, "sh", str(round(looks))),
        ]
        assert removed == []
        # A tcpdump that failed however long after it started, one that
        # never got to capture, and docker that cannot tell: none is
        # joined, and the sidecar goes
        for waited, running, why in (
            (1, False, "it is not running"),
            (0, False, "it is not running"),
            (capture_module.NOT_READY, True, "it was not capturing after 20 seconds"),
            (125, True, "docker could not tell whether it was capturing"),
        ):
            with pytest.raises(errors.Fatal) as refused:
                started(waited, running)
            assert str(refused.value) == (
                "the network capture did not start, CLAUDE_AIRLOCK_NET_LOG=0 runs a"
                f" session without it, {why}:\n{said}"
            )
            assert removed == [True]

    def test_a_filtered_session_is_captured_inside_the_filter(self):
        result = self.captured(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5")
        sidecar = result.sidecar(self.SIDECAR)
        assert "--network=claude-proj.net" in sidecar
        assert "--dns=127.0.0.1" in sidecar
        assert f"--network=container:{self.SIDECAR}" in result.flags
        assert "--dns=127.0.0.1" not in result.flags
        assert "--env=HTTPS_PROXY=http://claude-egress-proxy:3128" in result.flags
        sessions = (self.state / "net-sessions.jsonl").read_text()
        assert '"ip": "172.20.0.5"' in sessions

    def test_capturing_is_the_default(self):
        assert settings.load_settings({}, str(self.work / "none")).net_log

    def test_switched_off_nothing_is_captured(self):
        result = self.launch()
        assert result.sidecar(self.SIDECAR) is None
        assert "--network=claude-proj.net" in result.flags

    def test_the_capture_is_copied_out_and_the_sidecar_removed(self):
        result = self.captured()
        (copied,) = (self.state / "captures").glob("*.pcap")
        assert copied.read_bytes() == self.capture_file.read_bytes()
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert session["capture"] == copied.name
        assert session["project"] == str(self.project)
        ending = [c[0] for c in result.calls if self.SIDECAR in c[-1] or c[0] == "cp"]
        stopped = ending.index("stop")
        # Copied out and asked what its tcpdumps said, once it is stopped
        after = ending[stopped + 1 : -1]
        assert sorted(after) == ["cp"] * (len(after) - 1) + ["logs"]
        assert ending[-1] == "rm"

    def test_the_other_parts_are_copied_out_beside_the_main_one(self):
        dns = self.work / "dns.pcap"
        dns.write_bytes(
            pcap_file([(self.now + 1, dns_response("a.test", "192.0.2.9"), False)])
        )
        self.captured(FAKE_CAPTURE_DNS=str(dns))
        (main,) = (self.state / "captures").glob("*.pcap")
        beside = sorted(p.name for p in (self.state / "captures").iterdir())
        # Each part writes its file as it starts, the flows part too
        assert beside == sorted(
            main.name + part.suffix for part in capture_module.PARTS
        )
        assert (main.parent / (main.name + ".dns")).read_bytes() == dns.read_bytes()
        flows = main.parent / (main.name + ".flows")
        assert len(flows.read_bytes()) == 24
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert "lookup a.test" in self.launch("--trace", "--verbose").stdout

    def test_parts_whose_capture_was_let_go_of_are_let_go_of(self):
        captures = self.state / "captures"
        captures.mkdir(parents=True, exist_ok=True)
        (captures / "claude-gone-1.pcap.dns").write_bytes(b"x")
        (captures / "claude-kept-2.pcap").write_bytes(b"x")
        (captures / "claude-kept-2.pcap.dns").write_bytes(b"x")
        self.captured()
        assert not (captures / "claude-gone-1.pcap.dns").exists()
        assert (captures / "claude-kept-2.pcap.dns").exists()

    def test_a_tcpdump_that_died_is_said_in_the_record_and_the_trace(self):
        self.captured(FAKE_CAPTURE_DIED="dns:137")
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert session["stopped"] == "dns (status 137)"
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        assert "INCOMPLETE, a recorder ended before the session did" in stdout
        assert "dns (status 137)" in stdout

    def test_packets_the_kernel_dropped_are_counted_in_the_record(self):
        # What each tcpdump says as it ends, the four of them together
        said = (
            "tcpdump: listening on any, link-type LINUX_SLL2 (Linux cooked v2),"
            " snapshot length 1024 bytes\n"
            "812 packets captured\n830 packets received by filter\n"
            "12 packets dropped by kernel\n"
            "3 packets captured\n3 packets received by filter\n"
            # One whose end came after the start of the next one's line
            "0 packets dropped by kernel40 packets captured\n\n"
            "41 packets received by filter\n1 packet dropped by kernel\n"
            "0 packets captured\n0 packets received by filter\n"
            "0 packets dropped by kernel\n"
        )
        assert capture_module.dropped_packets(said) == 13
        assert capture_module.dropped_packets("") == 0
        assert capture_module.dropped_packets("7 packets dropped by interface\n") == 0
        output = self.work / "said"
        output.write_text(said)
        self.captured(FAKE_PROXY_LOG=str(output))
        (session,) = records.read_traced_sessions(self.host)
        assert session.dropped == 13
        # Said in a trace of the session, and when it ends
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        said = "its capture is INCOMPLETE, 13 packets came faster than they were taken"
        assert f"#   {said}: what they told of is missing\n" in (
            self.launch("--trace").stdout
        )
        (asked,) = (call for call in self.calls() if call[0] == "logs")
        assert asked[1:] == [f"--tail={capture_module.SAID_LINES}", self.SIDECAR]
        # Nothing of it for a capture that took all there was
        output.write_text("0 packets dropped by kernel\n" * 4)
        self.captured(FAKE_PROXY_LOG=str(output))
        line = (self.state / "net-sessions.jsonl").read_text().splitlines()[-1]
        assert "dropped" not in line
        # Nor from a line of the record that does not hold up
        for dropped in ('"many"', "-5", "true", "[13]"):
            kept = records.TracedSession.from_line(
                json.loads(line[:-1] + f', "dropped": {dropped}' + "}")
            )
            assert kept is not None
            assert kept.dropped == 0

    def test_a_capture_that_could_not_be_copied_out_is_said_lost(self):
        # What the sidecar said last, and no capture to copy out of it
        said = self.work / "said"
        said.write_text("tcpdump: listening on any\n0 packets dropped by kernel\n")
        self.capture_file.unlink()
        result = self.captured(FAKE_PROXY_LOG=str(said))
        assert "the capture of claude-proj was LOST" in result.stderr
        assert "\n0 packets dropped by kernel\n" in result.stderr
        assert list((self.state / "captures").glob("*")) == []
        (session,) = records.read_traced_sessions(self.host)
        assert (session.capture, session.capture_lost) == ("", True)
        # A trace tells it from a session that was not captured
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        assert "its capture was LOST as the session ended" in stdout
        assert "CLAUDE_AIRLOCK_NET_LOG=0" not in stdout
        # Not from a line that does not say so
        line = {"name": "c", "project": "/p", "start": 5.0, "end": 9.0}
        assert records.TracedSession.from_line(line) is None
        lost = {**line, "capture_lost": "yes"}
        assert records.TracedSession.from_line(lost) is None

    def test_a_tcpdump_that_ended_at_its_limit_is_not_a_death(self):
        self.captured(FAKE_CAPTURE_DIED="dns:0")
        (session,) = map(
            json.loads, (self.state / "net-sessions.jsonl").read_text().splitlines()
        )
        assert "stopped" not in session

    def test_a_part_that_could_not_be_copied_out_is_said(self):
        self.captured(FAKE_CAPTURE_UNCOPIED="dns latest")
        (main,) = (self.state / "captures").glob("*.pcap")
        for suffix in (".dns", ".latest"):
            assert (main.parent / (main.name + suffix)).read_bytes() == b""
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        for part in ("dns", "latest"):
            assert (
                f"#   its capture is INCOMPLETE, its part {part} is EMPTY: it could"
                " not be copied out of its sidecar, or was never written\n"
            ) in stdout
        # What the others have is said all the same
        assert "tcp/https good.test (198.51.100.7):443 x1" in stdout

    def test_a_tcpdump_whose_status_was_not_written_ended_all_the_same(self):
        self.captured(FAKE_CAPTURE_DIED="dns:empty")
        (session,) = records.read_traced_sessions(self.host)
        assert session.stopped == "dns (its status not written)"

    def test_the_latest_part_has_no_limit_and_ends_only_when_it_dies(self):
        self.captured(FAKE_CAPTURE_DIED="latest:0")
        (session,) = records.read_traced_sessions(self.host)
        assert session.stopped == "latest (status 0)"

    def test_the_ring_of_the_latest_part_is_copied_out_as_one(self):
        ring = self.work / "ring"
        ring.mkdir()
        # Gone round once: the newest was begun a moment ago, the oldest
        # holds what came long after the first part stopped
        (ring / "ring.pcap1").write_bytes(
            pcap_file([(self.now + 20, tcp("192.0.2.20", 443), True)])
        )
        (ring / "ring.pcap2").write_bytes(
            pcap_file([(self.now + 21, tcp("192.0.2.21", 443), True)])
        )
        (ring / "ring.pcap0").write_bytes(pcap_file([])[:24])
        (ring / "ring.pcap.status").write_text("0\n")
        self.captured(FAKE_CAPTURE_LATEST=str(ring))
        (main,) = (self.state / "captures").glob("*.pcap")
        latest = main.with_name(main.name + ".latest")
        reader = PcapReader()
        times = [when for when, _, _ in reader.feed(latest.read_bytes())]
        assert times == pytest.approx([self.now + 20, self.now + 21], abs=1e-5)
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 30)))
        stdout = self.launch("--trace").stdout
        assert "tcp/https 192.0.2.20:443 x1" in stdout
        assert "tcp/https 192.0.2.21:443 x1" in stdout
        # Between the last the first part has and the first of the ring
        assert "#   its capture has a GAP from " in stdout

    def start_noted(self, recorded: tuple[str, ...]) -> None:
        start = started.Start("runc", "", "16g", "512", "", False, recorded=recorded)
        started.note_start(self.host, "claude-proj", start)

    def test_a_session_whose_record_is_not_there_says_why(self):
        self.start_noted(("connections", "processes"))
        copier = Copier(self.host, time.time())
        now = time.time()
        self.write_transcript("0a", prompts_at(now, now + 10))
        # Copied by its launcher, as the transcript of a sandboxed session
        # is: a trace looks from when to when it was
        copier.look(whole=True)
        stdout = self.launch("--trace").stdout
        for what in ("its capture", "the record of its processes"):
            assert (
                f"#   claude-proj: {what} is NOT IN THE TRACE until the session is"
                " over: see --trace --follow while it runs\n"
            ) in stdout
        assert "CLAUDE_AIRLOCK_NET_LOG=0" not in stdout
        # Over, which a launcher notes once its recorders are done, after
        # the last copy: its line went with older ones or was not written
        started.note_end(self.host, "claude-proj", *copier.first_written())
        stdout = self.launch("--trace").stdout
        assert (
            "#   claude-proj: its capture is NO LONGER KEPT, its line of the record"
            f" went with older ones (the latest {state.TRACED_SESSIONS.lines} are kept),"
            " or could not be written as the session ended\n"
        ) in stdout
        assert "NOT IN THE TRACE" not in stdout

    def test_a_session_whose_capture_is_in_the_record_says_no_more(self):
        self.captured()
        self.write_transcript("0a", prompts_at(self.now, time.time() + 10))
        stdout = self.launch("--trace").stdout
        assert "#   captured in claude-proj from " in stdout
        assert "its capture is NO LONGER KEPT" not in stdout
        assert "its capture is NOT IN THE TRACE" not in stdout

    def test_a_session_that_recorded_nothing_is_said_not_recorded(self):
        self.start_noted(())
        now = time.time()
        self.write_transcript("0a", prompts_at(now, now + 10))
        stdout = self.launch("--trace").stdout
        assert "# network     not recorded (CLAUDE_AIRLOCK_NET_LOG=0" in stdout

    def test_a_sidecar_that_ended_before_its_session_is_said(self):
        self.captured()
        record = self.state / "net-sessions.jsonl"
        (line,) = map(json.loads, record.read_text().splitlines())
        line.update(ended_early=self.now + 5, how_ended="exited 137, out of memory")
        record.write_text(json.dumps(line) + "\n")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        stdout = self.launch("--trace").stdout
        at = datetime.fromtimestamp(self.now + 5)
        assert (
            f"#   its capture is INCOMPLETE from {at:%H:%M:%S}, its sidecar ended"
            " before the session did: exited 137, out of memory\n"
        ) in stdout
        # And of one docker could not be asked about
        line.update(ended_early=None, how_ended="docker did not answer")
        record.write_text(json.dumps(line) + "\n")
        stdout = self.launch("--trace").stdout
        assert (
            "#   its capture may be INCOMPLETE, whether its sidecar ran until the"
            " session ended is NOT KNOWN: docker did not answer\n"
        ) in stdout
        # Nor are the lookups held to be whole
        found = capture_module.session_capture(
            self.host, records.TracedSession.from_line(line)
        )
        assert found is not None
        assert not found.lookups_whole

    def test_the_record_of_processes_says_its_sidecar_ended(self):
        record = processes.ProcessRecord()
        ran = {"t": 1.0, "pid": 5, "ppid": 1, "exe": "/bin/x", "argv": ["x"]}
        record.take(json.dumps(ran))
        session = records.TracedSession(
            "claude-proj",
            "/p",
            0.0,
            processes="p",
            end=200.0,
            ended_early=100.0,
            how_ended="exited 137",
        )
        said = net_events.watched_summary(record, False, 200.0, session=session)
        at = datetime.fromtimestamp(100.0)
        assert said[1] == (
            f"  the record of its processes is INCOMPLETE from {at:%H:%M:%S}, its"
            " sidecar ended before the session did: exited 137"
        )
        assert net_events.watched_summary(record, False, 200.0)[1:2] != said[1:2]

    def test_what_is_kept_is_for_the_user_alone(self):
        self.captured()
        for directory in (self.state, self.state / "captures"):
            assert directory.stat().st_mode & 511 == 448


class CaptureLeftBehindTest(CapturedTest):
    """The capture of a launcher that was killed, collected by a later one."""

    def test_a_capture_left_behind_that_could_not_be_copied_out_is_said(self):
        self.capture_file.unlink()
        result = self.left_behind(pid=2**22 - 7)
        assert "the capture of claude-old was LOST" in result.stderr
        assert ["rm", "--force", "claude-old.capture"] in result.calls
        # When its session ended is not known, nothing is noted of it
        assert records.read_traced_sessions(self.host) == []

    def left_behind(self, listed: str = "FAKE_PS", **launcher) -> Result:
        """A launch that finds the sidecar of an earlier session, started
        by the launcher its label names, running, or stopped when listed
        is FAKE_PS_STOPPED."""
        about = {"project": "/elsewhere", "start": 5, **launcher}
        return self.launch(
            FAKE_CAPTURE=str(self.capture_file),
            **{listed: f"claude-old.capture\t{json.dumps(about)}"},
        )

    def assert_collected(self, result: Result) -> None:
        assert ["rm", "--force", "claude-old.capture"] in result.calls
        assert (self.state / "captures" / "claude-old.capture-5.pcap").exists()

    def test_a_capture_left_by_a_killed_session_is_collected(self):
        self.assert_collected(self.left_behind(pid=2**22 - 7))

    def test_a_capture_left_behind_that_stopped_is_collected(self):
        # A container docker lists with --all alone
        self.assert_collected(self.left_behind("FAKE_PS_STOPPED", pid=2**22 - 7))

    def test_the_capture_of_a_running_session_is_left_alone(self):
        me = os.getpid()
        for mine in (
            {"pid": me},
            {"pid": me, "launched": launcher.process_started(me)},
        ):
            result = self.left_behind(**mine)
            # But for the container of the session that just ran
            touched = [c for c in result.calls if c[0] in ("stop", "cp", "rm")]
            assert {tuple(call) for call in touched} == {
                ("rm", "--force", "claude-proj")
            }

    def test_another_process_with_the_id_of_a_launcher_is_not_taken_for_it(self):
        assert launcher.process_started(os.getpid())
        self.assert_collected(self.left_behind(pid=os.getpid(), launched="earlier"))

    def test_a_capture_left_behind_ends_when_it_was_last_written_to(self):
        # Over an hour before the next launcher ran and collected it: its
        # last connection, then a last lookup
        ended = float(round(self.now - 3600))
        dns = self.work / "dns.pcap"
        dns.write_bytes(
            pcap_file([(ended, dns_response("a.test", "192.0.2.9"), False)])
        )
        os.utime(self.capture_file, (ended - 50, ended - 50))
        os.utime(dns, (ended, ended))
        docker_ok = sidecar.docker_ok

        def copied_as_docker_does(*args: str) -> bool:
            # With the time the file has in the sidecar, which docker cp
            # keeps and the fake docker does not: of each file of the ring
            # of the latest part in its directory
            done = docker_ok(*args)
            if done and args[0] == "cp":
                source = dns if args[1].endswith("/dns.pcap") else self.capture_file
                copied = Path(args[-1])
                for file in copied.iterdir() if copied.is_dir() else [copied]:
                    shutil.copystat(source, file)
            return done

        about = {"project": str(self.project), "start": ended - 200, "pid": 2**22 - 7}
        environment = {
            "FAKE_PS": f"claude-old.capture\t{json.dumps(about)}",
            "FAKE_CAPTURE": str(self.capture_file),
            "FAKE_CAPTURE_DNS": str(dns),
        }
        with (
            unittest.mock.patch.dict(os.environ, environment),
            unittest.mock.patch.object(sidecar, "docker_ok", copied_as_docker_does),
            unittest.mock.patch.object(
                capture_module, "docker_ok", copied_as_docker_does
            ),
        ):
            capture_module.CaptureSidecar.collect_left_behind(self.host)
        (session,) = records.read_traced_sessions(self.host)
        assert (session.name, session.end) == ("claude-old", ended)

    def test_two_launchers_started_together_collect_a_sidecar_once(self):
        # Both find the sidecar of a session that ended without its
        # launcher, as sessions restored after a killed editor do
        about = {"project": str(self.project), "start": 5, "pid": 2**22 - 7}
        removed: list[str] = []
        docker_ok = sidecar.docker_ok
        listed = capture_module.CaptureSidecar.listed.__func__

        def slow(*args: str) -> bool:
            if args[0] == "stop":
                time.sleep(0.3)
            if args[0] == "rm":
                removed.append(args[-1])
            return docker_ok(*args)

        def still_there(
            cls: type[capture_module.CaptureSidecar], ended_too: bool = False
        ) -> list[capture_module.CaptureSidecar]:
            # As docker lists them: not one that was removed
            found = listed(cls, ended_too) or []
            return [one for one in found if one.name not in removed]

        environment = {
            "FAKE_PS": f"claude-old.capture\t{json.dumps(about)}",
            "FAKE_CAPTURE": str(self.capture_file),
        }
        both = [
            threading.Thread(
                target=cli.collect_all_left_behind,
                args=(self.host, settings.Settings().keep_days),
            )
            for _ in range(2)
        ]
        with (
            unittest.mock.patch.dict(os.environ, environment),
            unittest.mock.patch.object(sidecar, "docker_ok", slow),
            unittest.mock.patch.object(
                capture_module.CaptureSidecar, "listed", classmethod(still_there)
            ),
            unittest.mock.patch.object(cli, "warn") as warned,
        ):
            for each in both:
                each.start()
            for each in both:
                each.join(30)
        (session,) = records.read_traced_sessions(self.host)
        assert session.name == "claude-old"
        assert removed == ["claude-old.capture"]
        (said,) = warned.call_args_list
        assert "waiting for another launcher to collect" in said.args[0]
        captures = self.state / "captures"
        assert [file.name for file in captures.glob("*.pcap")] == [
            "claude-old.capture-5.pcap"
        ]
        assert not list(captures.glob(f"*{sidecar.COPYING}"))


class SessionEndTest(LauncherTest):
    """What is done once a session is over, the session run through
    named_session in this process with each step noted as it is taken:
    what is said of it (its digest), its end noted, the maker of the views
    told it is over."""

    @pytest.fixture(autouse=True)
    def steps_noted(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        self.steps: list[str] = []
        # Whether the record had what the session reached new as its end
        # was noted
        self.new_by_its_end = False
        digest, note_end, over = cli.report_session, cli.note_end, Maker.over

        def digested(*args: Any, **kwargs: Any) -> None:
            self.steps.append("digest")
            digest(*args, **kwargs)

        def ended(*args: Any) -> None:
            self.steps.append("end")
            traced = records.read_traced_sessions(self.host)
            self.new_by_its_end = any(session.new for session in traced)
            note_end(*args)

        def told(maker: Maker) -> None:
            self.steps.append("maker")
            over(maker)

        monkeypatch.setattr(cli, "report_session", digested)
        monkeypatch.setattr(cli, "note_end", ended)
        monkeypatch.setattr(Maker, "over", told)

    def ended(self, **env: str) -> int:
        """Run a session of the project, with the settings of a launch of
        the harness (see LauncherTest.launch) and those of env. Its exit
        status."""
        environ = {
            **FOLDS_CASE,
            "CLAUDE_AIRLOCK_DASHBOARD": "0",
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_PROC_LOG": "0",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            **env,
        }
        launch = settings.load_settings(environ, os.devnull)
        image = unittest.mock.Mock(tag="img", language_servers=())
        plan = cli.Plan(launch, self.host, image, Action.RUN, [], [], [])
        home.prepare_home(self.host)
        ending = Ending("claude-proj")
        return cli.named_session(plan, "claude-proj", ending, DOCKERS_OWN, Reach.OPEN)

    def test_a_session_is_said_of_before_its_end_is_noted_and_the_maker_told(self):
        assert self.ended() == 0
        assert self.steps == ["digest", "end", "maker"]

    def test_a_session_whose_recorder_failed_is_not_said_of_and_still_ends(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # One that fails on its way out, a full disk: what the session's
        # records hold is not whole
        @contextlib.contextmanager
        def failing(*_: object) -> Iterator[None]:
            yield
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(cli, "login_shared", failing)
        with pytest.raises(OSError, match="No space left on device"):
            self.ended()
        assert self.steps == ["end", "maker"]

    def test_what_a_session_reached_new_is_noted_before_its_end(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # The views of a session's conversation are made once its end is
        # noted: what was new to the project is in the record by then
        capture = self.work / "capture.pcap"
        capture.write_bytes(sample_capture(time.time()))
        monkeypatch.setenv("FAKE_CAPTURE", str(capture))
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({"tcp good.test 443": 1}))
        assert self.ended(CLAUDE_AIRLOCK_NET_LOG="1") == 0
        assert self.new_by_its_end


class CaptureSidecarEndedTest(LauncherTest):
    """How the capture's sidecar ended, as docker says before it is
    stopped, on the line its capture is noted with: one that ended by
    itself does not read as a capture of the whole session."""

    @pytest.fixture(autouse=True)
    def capture_file_made(self, sandbox: None) -> None:
        self.now = time.time()
        self.capture_file = self.work / "capture.pcap"
        self.capture_file.write_bytes(sample_capture(self.now))

    def captured(self, ended: dict | None) -> records.TracedSession:
        """The line of a captured session whose sidecar docker says is
        so, none for one docker does not answer of."""
        self.launch(
            session="sleep 0.5",
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            FAKE_SIDECAR_ENDED=json.dumps({"capture": ended}),
        )
        (line,) = records.read_traced_sessions(self.host)
        assert line.capture
        return line

    def test_a_sidecar_that_ended_by_itself_is_noted_so(self):
        finished = datetime.fromtimestamp(int(self.now), UTC).isoformat()
        ended = {
            "Status": "exited",
            "Running": False,
            "ExitCode": 137,
            "OOMKilled": True,
            "FinishedAt": finished.replace("+00:00", ".5Z"),
        }
        line = self.captured(ended)
        assert line.how_ended == "out of memory"
        assert line.ended_early is not None
        assert line.ended_with_session is None

    def test_a_sidecar_that_ran_until_it_was_stopped_is_not(self):
        line = self.captured({})
        assert (line.ended_early, line.how_ended) == (None, "")

    def test_a_sidecar_docker_could_not_be_asked_of_is_not_known_to_have_run(self):
        line = self.captured(None)
        assert line.ended_early is None
        assert line.how_ended == sidecar.NOT_ASKED

    def test_a_lost_capture_says_how_its_sidecar_ended(self):
        # What ended the sidecar may be what lost the capture
        self.capture_file.unlink()
        finished = datetime.fromtimestamp(int(self.now), UTC).isoformat()
        ended = {
            "Status": "exited",
            "Running": False,
            "ExitCode": 1,
            "OOMKilled": False,
            "FinishedAt": finished.replace("+00:00", "Z"),
        }
        self.launch(
            session="sleep 0.5",
            CLAUDE_AIRLOCK_NET_LOG="1",
            FAKE_CAPTURE=str(self.capture_file),
            FAKE_SIDECAR_ENDED=json.dumps({"capture": ended}),
        )
        (line,) = records.read_traced_sessions(self.host)
        assert (line.capture, line.capture_lost) == ("", True)
        assert line.ended_early is not None
        assert line.how_ended
