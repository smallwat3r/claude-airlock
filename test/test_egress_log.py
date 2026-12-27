#!/usr/bin/env python3
"""The egress proxy's log of a filtered session, and what is said of it."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import threading
import time
import unittest.mock

import pytest
from harness import LauncherTest

from claude_airlock import settings
from claude_airlock.recording import records
from claude_airlock.recording.net import address, egress_log
from claude_airlock.report.records import net_events
from claude_airlock.report.records.recorded import Recorded
from claude_airlock.sandbox.net import egress_proxy


class EgressLogTest(LauncherTest):
    """The egress proxy's log: read within bounds, and kept within its
    limit for as long as a filtered session adds to it."""

    @pytest.fixture(autouse=True)
    def access_log(self, sandbox: None) -> None:
        self.log = self.work / "access.log"
        self.lines = [
            f"{1000 + n}.000 0 172.20.0.5 TCP_DENIED/403 9 CONNECT n{n}.test:443 - -\n"
            for n in range(40)
        ]
        self.log.write_text("".join(self.lines[20:]))
        self.rotated = self.work / "access.log.0"
        self.rotated.write_text("".join(self.lines[:20]))

    def end_of_log(self, most: int) -> subprocess.CompletedProcess:
        """What the proxy's container would give of the log."""
        script = egress_log.end_of_log(str(self.log), most)
        return subprocess.run(["sh", "-c", script], capture_output=True, check=False)

    def test_no_more_than_the_end_of_the_log_is_read(self):
        whole = "".join(self.lines).encode()
        assert self.end_of_log(len(whole) + 1).stdout == whole
        # The end of the two files together, the rotated one first
        most = len(whole) // 2 + 30
        assert self.end_of_log(most).stdout == whole[-most:]
        self.rotated.unlink()
        assert self.end_of_log(len(whole)).stdout == self.log.read_bytes()
        self.log.unlink()
        assert self.end_of_log(len(whole)).returncode != 0

    def test_the_proxy_is_asked_for_no_more_than_is_read(
        self, capsys: pytest.CaptureFixture[str]
    ):
        with unittest.mock.patch.dict(os.environ, {"FAKE_ACCESS_LOG": str(self.log)}):
            requests = egress_log.logged_requests()
        assert requests is not None
        assert [request.host for request in requests] == [
            f"n{n}.test" for n in range(20, 40)
        ]
        (asked,) = (call for call in self.calls() if call[0] == "exec")
        assert asked[-1].endswith(f"| tail -c {egress_log.MOST_READ + 1}")
        # As the user that owns the log, root there has not the
        # capabilities it would take to read it
        assert asked[:3] == ["exec", "--user=proxy", "claude-egress-proxy"]
        assert capsys.readouterr().err == ""

    def test_a_log_longer_than_is_read_is_said_to_be(
        self, capsys: pytest.CaptureFixture[str]
    ):
        most = len("".join(self.lines)) // 2 + 30
        # A byte more than is read is asked for, which tells
        given = self.end_of_log(most + 1).stdout
        with unittest.mock.patch.object(egress_log, "MOST_READ", most):
            read = egress_log._whole(given).decode()
            assert egress_log._whole(given[1:]) == given[1:]
        # From the first line that is all there
        assert read.splitlines(keepends=True) == self.lines[-len(read.splitlines()) :]
        assert 15 < len(read.splitlines()) < 25
        said = capsys.readouterr().err
        assert said.count("the egress proxy's log is longer than") == 1

    def test_what_was_logged_since_is_read_a_bounded_piece_at_a_time(self):
        logged = self.log.read_bytes()

        def since(*offset: str, most: int = 10**6) -> bytes:
            script = egress_log.log_since(most)
            asked = ["sh", "-c", script, "sh", str(self.log), *offset]
            return subprocess.run(asked, capture_output=True, check=True).stdout

        assert since() == f"{len(logged)}\n".encode()
        assert since("100") == b"100\n" + logged[100:]
        assert since("100", most=250) == b"100\n" + logged[100:350]
        # Rotated since: from its start
        assert since(str(len(logged) + 5), most=250) == b"0\n" + logged[:250]

        with (
            unittest.mock.patch.object(egress_log, "MOST_READ", 250),
            unittest.mock.patch.object(egress_log, "docker_bytes") as given,
        ):
            given.return_value = b"100\n" + logged[100:350]
            offset, requests = egress_log.logged_since(100)
            # As the user that owns the log, see the read of its end
            assert given.call_args.args[:3] == (
                "exec",
                "--user=proxy",
                "claude-egress-proxy",
            )
            # As far as the last line that is all there
            assert offset == 100 + logged[100:350].rfind(b"\n") + 1
            assert len(requests) == logged[100:offset].count(b"\n") - 1
            # What is no line at all is passed over, not asked for again
            given.return_value = b"100\n" + b"x" * 250
            assert egress_log.logged_since(100) == (350, [])
            given.return_value = b"100\n" + b"x" * 249
            assert egress_log.logged_since(100) == (100, [])

    def test_where_it_is_mounted_it_is_read_as_in_the_proxys_container(self):
        # As the dashboard reads it, from its volume: what the script of
        # logged_since gives, at its end, past a place, and rotated since
        logged = self.log.read_bytes()
        path = str(self.log)
        with (
            unittest.mock.patch.object(egress_log, "MOST_READ", 250),
            unittest.mock.patch.object(egress_log, "docker_bytes") as given,
        ):
            for offset in (None, 100, len(logged) + 5):
                asked = [] if offset is None else [str(offset)]
                script = ["sh", "-c", egress_log.log_since(250), "sh", path, *asked]
                given.return_value = subprocess.run(
                    script, capture_output=True, check=True
                ).stdout
                mounted = egress_log.logged_since_in(path, offset)
                assert mounted == egress_log.logged_since(offset)
            # Without docker
            assert given.call_count == 3
        assert egress_log.logged_since_in(f"{path}.none", 0) is None

    def test_where_it_is_mounted_its_end_is_read_as_the_proxys_shell_reads_it(self):
        # As a trace in the dashboard reads it, from its volume: what
        # end_of_log gives, marked, of both files cut anywhere, of the
        # current one alone, and none without it
        whole = len("".join(self.lines))
        current = self.log.stat().st_size
        path = str(self.log)

        def shell(most: int) -> bytes | None:
            script = egress_log.end_of_log(path, most, marked=True)
            ran = subprocess.run(["sh", "-c", script], capture_output=True, check=False)
            return ran.stdout if ran.returncode == 0 else None

        for most in (10, current, current + 1, current + 75, whole, whole + 10):
            assert egress_log._end_in(path, most) == shell(most)
        self.rotated.unlink()
        assert egress_log._end_in(path, whole) == shell(whole) == self.log.read_bytes()
        with unittest.mock.patch.object(egress_log, "docker") as asked:
            read = egress_log.proxy_log(mounted=path)
        assert asked.call_count == 0
        assert (len(read.requests), read.shortened) == (20, False)
        self.log.unlink()
        assert egress_log._end_in(path, whole) is shell(whole) is None
        assert egress_log.raw_log(mounted=path) is None

    def test_a_trace_reads_the_log_where_the_host_has_it_mounted(self):
        # As the dashboard's traces do: a filtered session's requests
        # while it runs, without docker
        session = records.TracedSession(
            "claude-proj", str(self.project), 1010.0, "172.20.0.5"
        )
        mounted = dataclasses.replace(self.host, egress_log=str(self.log))
        with unittest.mock.patch.object(egress_log, "docker") as asked:
            recorded = Recorded(mounted, [session], 1010.0, 1030.0)
            made = [request.url for request, _ in recorded.requests or []]
        assert asked.call_count == 0
        # Of the rotated file too
        assert made == [f"n{n}.test:443" for n in range(10, 31)]

    def test_a_log_that_was_rotated_says_so_ahead_of_what_it_holds(self):
        whole = "".join(self.lines).encode()
        script = egress_log.end_of_log(str(self.log), len(whole), marked=True)

        def given(_stderr: int | None = None, _mounted: str | None = None) -> bytes:
            asked = ["sh", "-c", script]
            return subprocess.run(asked, capture_output=True, check=True).stdout

        assert given() == b"# rotated\n" + whole
        with unittest.mock.patch.object(egress_log, "raw_log", given):
            read = egress_log.proxy_log()
        assert (len(read.requests), read.shortened) == (40, True)
        assert read.begins == 1000.0
        # One that was not holds all that was logged, as far as is known
        self.rotated.unlink()
        assert given() == self.log.read_bytes()
        with unittest.mock.patch.object(egress_log, "raw_log", given):
            read = egress_log.proxy_log()
        assert (len(read.requests), read.shortened, read.begins) == (20, False, None)

    def test_a_line_is_told_apart_by_the_whitespace_of_ascii_alone(self):
        # A URL the session wrote with what text takes for a space or for
        # the end of a line: the line says how much was sent all the same
        logged = b"".join(
            b"1000.000 50 172.20.0.5 TCP_MISS/200 9 POST http://up.test/a"
            + odd.encode()
            + b"b - HIER_DIRECT/192.0.2.1 text/plain 3000059\n"
            for odd in map(chr, (0xA0, 0x2028, 0x85, 0x1C, 0x3000))
        )
        with unittest.mock.patch.object(egress_log, "raw_log", lambda *_: logged):
            read = egress_log.proxy_log()
        assert [(r.method, r.sent) for r in read.requests] == [("POST", 3000059)] * 5
        with unittest.mock.patch.object(
            egress_log, "docker_bytes", return_value=b"0\n" + logged
        ):
            _, requests = egress_log.logged_since(0)
        assert [request.sent for request in requests] == [3000059] * 5
        (first, *_) = logged.split(b"\n")
        url = f"http://up.test/a{chr(0xA0)}b"
        assert egress_log.parse_proxy_request(first).url == url

    def test_a_request_is_of_the_session_it_began_in(self):
        # A tunnel is logged as it closes: one of a session that ended,
        # logged once the next was given its address, is still the first's
        address = "172.20.0.5"
        first = records.TracedSession("one", "/p", 100.0, address, until=200.0)
        second = records.TracedSession("two", "/p", 200.0, address)
        logged = [
            egress_log.parse_proxy_request(
                f"{ended:.3f} {lasted} {address} TCP_TUNNEL/200 9 CONNECT"
                f" {name}.test:443 - -".encode()
            )
            for ended, lasted, name in (
                (250, 100_000, "old"),
                (260, 5000, "new"),
                # Begun a moment before the first started, by the clock
                # of the proxy, which is not the launcher's
                (100.05, 100, "early"),
            )
        ]
        for sessions in ([first, second], [second, first]):
            made = egress_log.requests_made(logged, sessions, 0.0, 1000.0)
            assert [(request.host, by.name) for request, by in made] == [
                ("old.test", "one"),
                ("new.test", "two"),
                ("early.test", "one"),
            ]
        # And of the time it was open in
        assert list(egress_log.requests_made(logged[:1], [first], 260.0, 1e3)) == []

    def rotations(self) -> list[list[str]]:
        return [call for call in self.calls() if "squid -k rotate" in call[-1]]

    def test_the_log_is_kept_within_its_limit_while_a_filtered_session_runs(self):
        often = unittest.mock.patch.object(egress_proxy, "ROTATE_EVERY", 0.1)
        address_given = unittest.mock.patch.dict(os.environ, {"FAKE_IP": "172.20.0.5"})
        session = ("claude-proj", "claude-proj")
        # Not for a session the proxy logs nothing of
        unfiltered = settings.Settings(net_filter=False)
        recorded = address.session_address_recorded(unfiltered, self.host, *session)
        with often, address_given, recorded:
            time.sleep(0.4)
        assert self.rotations() == []
        filtered = settings.Settings(net_filter=True)
        recorded = address.session_address_recorded(filtered, self.host, *session)
        with often, address_given, recorded:
            deadline = time.monotonic() + 20
            while len(self.rotations()) < 3 and time.monotonic() < deadline:
                time.sleep(0.05)
        # Again and again for as long as it runs, when over the limit
        assert len(self.rotations()) >= 3
        assert f"-gt {egress_proxy.EGRESS_LOG_LIMIT} ]" in self.rotations()[0][-1]

    def test_two_launchers_have_the_log_rotated_once(self):
        # Squid rotates once told, not as it is: a second launcher
        # that looked in between would find the log still over the limit,
        # and a second rotation drop the full one just rotated out
        both = [
            threading.Thread(target=egress_proxy.rotate_access_log, args=(self.host,))
            for _ in range(2)
        ]
        for each in both:
            each.start()
        for each in both:
            each.join(10)
        assert len(self.rotations()) == 1
        # Again once ROTATE_EVERY is past, by whichever launcher
        with unittest.mock.patch.object(egress_proxy, "ROTATE_EVERY", 0.0):
            egress_proxy.rotate_access_log(self.host)
        assert len(self.rotations()) == 2

    def test_a_session_is_known_by_every_address_it_was_given(self):
        # On a daemon that gives its networks IPv6 too a session has an
        # address of each kind, and asks the proxy from the one it likes
        began = time.time()
        self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5 FD00:0:0::5")
        sessions = records.recorded_sessions(self.host, began - 1, time.time() + 1)
        assert [(session.name, session.ip) for session in sessions] == [
            ("claude-proj", "172.20.0.5"),
            ("claude-proj", "fd00::5"),
        ]
        callers = {
            "172.20.0.5": "four",
            "fd00::5": "six",
            "fd00:0:0:0::5": "six-written-long",
            "fd00::9": "theirs",
        }
        # Asked once the session had started, however long that took
        asked = time.time()
        logged = [
            egress_log.parse_proxy_request(
                f"{asked:.3f} 0 {caller} TCP_DENIED/403 9 CONNECT {name}.test:443 - -".encode()
            )
            for caller, name in callers.items()
        ]
        made = egress_log.requests_made(logged, sessions, began - 1, asked + 60)
        assert [request.host for request, _ in made] == [
            "four.test",
            "six.test",
            "six-written-long.test",
        ]


class ProxySummaryTest:
    def test_what_was_asked_of_the_proxy_is_named_the_refused_first(self):
        def logged(name: str, denied: bool) -> egress_log.ProxyRequest:
            how = "TCP_DENIED/403" if denied else "TCP_TUNNEL/200"
            line = f"1.000 0 172.20.0.5 {how} 9 CONNECT {name}:443 - -"
            request = egress_log.parse_proxy_request(line.encode())
            assert request is not None
            return request

        refused = [logged(f"r{n}.test", denied=True) for n in range(55)]
        let_through = [logged(f"a{n}.test", denied=False) for n in range(10)]
        lines = net_events._proxy_summary([*let_through, *refused], [])
        named = [line for line in lines if line.startswith("  DENIED")]
        assert len(named) == net_events.MOST_HEADED
        assert lines[-1] == (
            "  and 15 more asked for, 5 of them refused, each in the trace"
        )
