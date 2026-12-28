#!/usr/bin/env python3
"""--trace --follow of the network: the connections of the capture and the
requests of the egress proxy's log as they come."""

from __future__ import annotations

import dataclasses
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from follow_harness import DONE, Following, WatchedTest, add
from packets import (
    answer,
    dns_response,
    knock,
    pcap_file,
    sample_capture,
    taken_up,
    tcp,
)
from transcribed import call, prompt

from claude_airlock.events import Kind
from claude_airlock.recording import doors
from claude_airlock.recording.net import capture as capture_module
from claude_airlock.recording.started import Start, note_end, note_start
from claude_airlock.report import follow, rounds, tails
from claude_airlock.report.records import net_events
from claude_airlock.sandbox.runtime import DOCKERS_OWN
from claude_airlock.settings import EGRESS_PORT, Settings


class FollowNetworkTest(WatchedTest):
    def test_what_the_other_parts_of_the_capture_hold_is_followed_too(self):
        main, dns = self.work / "capture.pcap", self.work / "dns.pcap"
        main.write_bytes(pcap_file([(self.now + 2, tcp("198.51.100.7", 443), True)]))
        answer_ = dns_response("good.test", "198.51.100.7")
        dns.write_bytes(pcap_file([(self.now + 1, answer_, False)]))
        following = Following(
            self,
            FAKE_PS=self.ps,
            FAKE_CAPTURE=str(main),
            FAKE_CAPTURE_DNS=str(dns),
        )
        shown = following.until("198.51.100.7")
        assert "tcp/https good.test (198.51.100.7):443" in shown

    def test_a_tcpdump_that_died_is_said_while_following(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self,
            FAKE_PS=self.ps,
            FAKE_CAPTURE=str(captured),
            FAKE_CAPTURE_DIED="dns:137",
        )
        shown = following.until("INCOMPLETE")
        assert (
            "# network     the capture of claude-proj is INCOMPLETE, a recorder"
            " ended before the session did: dns (status 137)" in shown
        )
        # Once, not at every look
        add(self.file, self.last)
        assert "INCOMPLETE" not in following.until(DONE)

    def test_a_tcpdump_at_its_packet_limit_is_not_said_to_have_died(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured), FAKE_CAPTURE_DIED="dns:0"
        )
        add(self.file, self.last)
        assert "INCOMPLETE" not in following.until(DONE)

    def test_connections_show_as_the_capture_grows(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        shown = following.until("203.0.113.9")
        assert "# network     following the capture of claude-proj" in shown
        assert (
            "sandbox  net         [n1] tcp/https good.test (198.51.100.7):443" in shown
        )
        assert "lookup" not in shown
        # Made a while ago: a connection is shown once it has had the
        # moment in which what tells of it comes
        more = pcap_file([(time.time() - 1, tcp("192.0.2.44", 6379), True)])
        with open(captured, "ab") as growing:
            # Without the header of the file, and the packet in two parts
            growing.write(more[24:-10])
        add(self.file, prompt("in between"))
        assert "192.0.2.44" not in following.until("in between")
        with open(captured, "ab") as growing:
            growing.write(more[-10:])
        add(self.file, self.last)
        shown = following.until(DONE)
        # Numbered after those the capture had before
        assert shown.count("sandbox  net         [n4] tcp/redis 192.0.2.44:6379") == 1
        assert "198.51.100.7" not in shown
        # Every part of the capture is read by one command, from where
        # each was read to
        script = tails.captured_since.__globals__["READ_SCRIPT"]
        reads = [c for c in self.calls() if c[:1] == ["exec"] and script in c]
        assert reads[0][:6] == ["exec", self.SIDECAR, "sh", "-c", script, "sh"]
        assert reads[0][6] == str(capture_module.READ_MOST)
        # The ring of the latest part too, whose file of that name is never
        # there: what it has is read from its copy once the session ended
        assert reads[0][7:10] == [
            "/capture.pcap:0",
            "/latest/ring.pcap:0",
            "/dns.pcap:0",
        ]
        assert len(reads[0][7:]) == len(tails.PARTS)
        assert f"/capture.pcap:{len(sample_capture(self.now))}" in reads[1]

    def test_what_becomes_of_a_connection_shows_when_it_does(self):
        captured = self.work / "capture.pcap"
        there = "198.51.100.7"
        opened = [
            (self.now + 1, tcp(there, 443, sequence=1000), True),
            (self.now + 1, answer(there, 443, sequence=5000), False),
        ]
        captured.write_bytes(pcap_file(opened))
        following = Following(
            self, "--json", FAKE_PS=self.ps, FAKE_CAPTURE=str(captured)
        )
        shown = map(json.loads, following.until(there).splitlines())
        (start,) = (event for event in shown if event["what"] == "net")
        assert (start["stage"], start.get("outcome")) == ("open", None)
        closing = tcp(there, 443, 0x11, sequence=1101, acknowledged=5201)
        with open(captured, "ab") as growing:
            growing.write(pcap_file([(self.now + 4, closing, True)])[24:])
        end = json.loads(following.until(there).splitlines()[-1])
        assert (end["stage"], end["outcome"]) == ("outcome", "closed")
        assert (end["seconds"], end["bytes_out"], end["bytes_in"]) == (3.0, 100, 200)
        assert end["source_port"] == start["source_port"]

    def test_a_connection_is_put_with_the_call_running_then(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        following.until("long ago")
        now = datetime.fromtimestamp(time.time(), UTC).isoformat()
        running = call("t1", "Bash", command="curl good.test")
        add(self.file, {**running, "timestamp": now})
        following.until("$ curl good.test")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        shown = following.until("198.51.100.7")
        assert "198.51.100.7:443  opened  during: [1] $ curl good.test\n" in shown

    def test_a_call_from_before_the_session_was_started_is_not_running_in_it(self):
        # Left without a result by a session that was ended while it ran,
        # in a transcript the session of now goes on in
        add(self.file, call("t0", "Bash", command="npm install"))
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        following.until("$ npm install")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        shown = following.until("198.51.100.7")
        assert "198.51.100.7:443  opened  (no call running)\n" in shown

    def test_verbose_adds_the_lookups(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now))
        following = Following(
            self, "--verbose", FAKE_PS=self.ps, FAKE_CAPTURE=str(captured)
        )
        shown = following.until("203.0.113.9")
        assert "sandbox  dns         lookup good.test" in shown

    def test_the_requests_of_a_filtered_session_show_as_they_are_logged(self):
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-gone", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.write_text(
            f"{self.now:.3f} 0 {mine} TCP_DENIED/403 9 CONNECT before.test:443 - -\n"
        )
        following = Following(
            self, FAKE_PS="claude-proj\nclaude-egress-proxy", FAKE_ACCESS_LOG=str(log)
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT"
                " \x1b[31mevil.test:443 - -\n"
                f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                " theirs.test:443 - -\n"
                f"{self.now + 7:.3f} 200 {mine} TCP_TUNNEL/200 4000 CONNECT half"
            )
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "net         proxy/https CONNECT [31mevil.test:443 DENIED 300 B" in shown
        for absent in ("before.test", "theirs.test", "half", "\x1b"):
            assert absent not in shown

    def test_without_into_sidecars_the_proxys_log_is_read_where_mounted(self):
        # As the dashboard follows, given the volume of the proxy's log:
        # what a filtered session asks of the proxy shows as it runs, and
        # docker is asked to list containers alone
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-gone", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.write_text(
            f"{self.now:.3f} 0 {mine} TCP_DENIED/403 9 CONNECT before.test:443 - -\n"
        )
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        follower = follow.Follower(mounted, verbose=True, into_sidecars=False)
        before = len(self.calls())

        def asked() -> list[tuple[str, object]]:
            found = follower.poll()
            return [
                (str(event.fields["url"]), event.fields["container"])
                for _, event in found.events
                if event.kind is Kind.NET
            ]

        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            # Not what was logged before the following began
            assert asked() == []
            with open(log, "a") as logged:
                logged.write(
                    f"{self.now + 5:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT"
                    " denied.test:443 - -\n"
                    f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                    " theirs.test:443 - -\n"
                    f"{self.now + 7:.3f} 200 {mine} TCP_TUNNEL/200 4000 CONNECT half"
                )
            assert asked() == [("denied.test:443", "claude-proj")]
            with open(log, "a") as logged:
                logged.write(" - -\n")
            assert asked() == [("half", "claude-proj")]
        calls = self.calls()[before:]
        assert any(call[0] == "ps" for call in calls)
        assert not [call for call in calls if call[0] in ("exec", "cp", "logs")]

    def test_a_host_the_proxy_let_a_session_through_to_is_new_as_it_is_logged(self):
        # As the dashboard follows a filtered session, with no capture
        # read: where it went is what the proxy let it through to
        mine = "172.20.0.5"
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        known = net_events.destination_key("tcp", "good.test", "", 443)
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({known: 1}))
        log = self.work / "access.log"
        log.write_text("")
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        follower = follow.Follower(mounted, verbose=True, into_sidecars=False)
        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            follower.poll()
            asked = (
                ("TCP_TUNNEL/200", "good.test:443"),
                ("TCP_DENIED/403", "evil.test:443"),
                ("TCP_TUNNEL/200", "paste.test:443"),
                ("TCP_TUNNEL/200", "paste.test:443"),
            )
            with open(log, "a") as logged:
                for later, (said, url) in enumerate(asked):
                    line = f"{self.now + later:.3f} 0 {mine} {said} 50 CONNECT {url}"
                    logged.write(f"{line} - -\n")
            new = [
                (event.fields["url"], net_events.NEW in event.notes)
                for _, event in follower.poll().events
                if event.kind is Kind.NET
            ]
        assert new == [
            ("good.test:443", False),
            ("evil.test:443", False),
            ("paste.test:443", True),
            ("paste.test:443", False),
        ]

    def test_a_session_started_beside_has_every_line_followed_say_which(self):
        # Two sessions of the project run by the record of starts, one
        # behind the egress filter and the other with nothing recorded of
        # it: what the proxy logs of the first says which container it is
        # of as a use of a door does, by the one count of sessions. What
        # follows the first alone has nothing to tell apart
        mine = "172.20.0.5"
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        for name, filtered in (("claude-proj", True), ("claude-proj-2", False)):
            start = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, name, start)
        log = self.work / "access.log"
        log.write_text("")
        mounted = dataclasses.replace(self.host, egress_log=str(log))
        asked = f"0 {mine} TCP_TUNNEL/200 50 CONNECT good.test:443 - -"

        def followed(container: str | None) -> dict[str, str]:
            follower = follow.Follower(
                mounted, verbose=True, container=container, into_sidecars=False
            )
            follower.poll()
            with open(log, "a") as logged:
                logged.write(f"{self.now:.3f} {asked}\n")
            # A note is of the thousandth of a second it was added in
            with mock.patch.object(time, "time", return_value=time.time() + 5):
                doors.note_use(self.host, "claude-proj", doors.Door.DOCKER, path="/x")
            return {event.what: event.tag for _, event in follower.poll().events}

        with mock.patch.dict(
            os.environ, {"FAKE_PS": "claude-proj\nclaude-egress-proxy"}
        ):
            tagged = {"net": "[claude-proj]", "docker": "[claude-proj]"}
            assert followed(None) == tagged
            assert followed("claude-proj") == {"net": "", "docker": ""}

    def test_sessions_followed_together_are_told_apart_by_container(self):
        mine, other = "172.20.0.5", "172.20.0.9"
        sessions = [
            {"name": "claude-proj", "project": str(self.project), "ip": mine},
            {"name": "claude-proj-2", "project": str(self.project), "ip": other},
        ]
        self.state.mkdir(parents=True)
        (self.state / "net-sessions.jsonl").write_text(
            "".join(json.dumps({**s, "start": self.now}) + "\n" for s in sessions)
        )
        log = self.work / "access.log"
        log.touch()
        following = Following(
            self,
            FAKE_PS="claude-proj\nclaude-proj-2\nclaude-egress-proxy",
            FAKE_ACCESS_LOG=str(log),
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT"
                " mine.test:443 - -\n"
                f"{self.now + 6:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT"
                " theirs.test:443 - -\n"
            )
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "net         [claude-proj] proxy/https CONNECT mine.test:443" in shown
        assert (
            "net         [claude-proj-2] proxy/https CONNECT theirs.test:443" in shown
        )

    def test_a_filtered_session_is_followed_with_its_capture(self):
        # As CLAUDE_AIRLOCK_NET_FILTER=1 has it: the proxy's log and the
        # capture, both read in one follow
        mine = "172.20.0.5"
        self.state.mkdir(parents=True)
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        log = self.work / "access.log"
        log.touch()
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(
            self,
            FAKE_PS=f"{self.ps}\nclaude-proj\nclaude-egress-proxy",
            FAKE_CAPTURE=str(captured),
            FAKE_ACCESS_LOG=str(log),
        )
        following.until("long ago")
        with open(log, "a") as logged:
            logged.write(
                f"{self.now + 5:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT"
                " mine.test:443 - -\n"
            )
        assert "proxy/https CONNECT mine.test:443" in following.until("mine.test")
        with open(captured, "ab") as growing:
            growing.write(
                pcap_file([(time.time(), tcp("198.51.100.7", 443), True)])[24:]
            )
        assert "198.51.100.7:443" in following.until("198.51.100.7")

    def test_a_host_new_behind_the_filter_is_said_once_of_capture_and_log(self):
        # The capture has a connection ask the proxy for a host as it is
        # made, the proxy's log has the request once its tunnel is over:
        # the two are one reach of the host, new on the first of them
        mine, proxy = "172.20.0.5", "172.20.0.2"
        self.state.mkdir(parents=True)
        session = {"name": "claude-proj", "project": str(self.project), "ip": mine}
        (self.state / "net-sessions.jsonl").write_text(
            json.dumps({**session, "start": self.now}) + "\n"
        )
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-proj", filtered)
        # Not the first session of the project, whose places are all new
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({"tcp usual.test 443": 1}))
        log = self.work / "access.log"
        log.touch()
        captured = self.work / "capture.pcap"
        captured.write_bytes(pcap_file([]))
        following = Following(
            self,
            FAKE_PS=f"{self.ps}\nclaude-proj\nclaude-egress-proxy",
            FAKE_CAPTURE=str(captured),
            FAKE_ACCESS_LOG=str(log),
        )
        shown = following.until("long ago")
        ask = b"CONNECT paste.test:443 HTTP/1.1\r\n\r\n"
        made = time.time()
        tunnel = [
            (made, tcp(proxy, EGRESS_PORT, sequence=100), True),
            (made, answer(proxy, EGRESS_PORT, sequence=500), False),
            (made + 0.01, tcp(proxy, EGRESS_PORT, 0x18, ask, sequence=101), True),
        ]
        with open(captured, "ab") as growing:
            growing.write(pcap_file(tunnel)[24:])
        shown += following.until("asked for paste.test:443")
        with open(log, "a") as logged:
            logged.write(
                f"{made + 1:.3f} 0 {mine} TCP_TUNNEL/200 50 CONNECT paste.test:443 - -\n"
            )
        shown += following.until("CONNECT paste.test:443")
        new = [line for line in shown.splitlines() if net_events.NEW in line]
        assert len(new) == 1
        assert "asked for paste.test:443" in new[0]

    def test_a_capture_is_told_where_the_model_is_by_its_session_s_start(self):
        gateway = "llm-gw.corp.test"
        start = Start.of(Settings(), DOCKERS_OWN, "", [], ssh_agent=False)
        start = start.with_model_hosts([gateway])
        note_start(self.host, "claude-proj", start)
        # Over, its name is the next session's to take
        note_start(self.host, "claude-old", start)
        note_end(self.host, "claude-old")
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecars = [
            (capture_module.CaptureSidecar.name_for(name), self.now)
            for name in ("claude-proj", "claude-old", "claude-new")
        ]
        network._follow_captures(sidecars, rounds.Round())

        def hosts() -> dict[str, frozenset[str]]:
            tails = network._captures.values()
            return {tail.session: tail.places.hosts for tail in tails}

        assert hosts() == {
            "claude-proj": {gateway},
            "claude-old": frozenset(),
            "claude-new": frozenset(),
        }
        # Noted after its capture was started, as a launch does
        note_start(self.host, "claude-new", start)
        network.poll_notes(rounds.Round())
        assert hosts()["claude-new"] == {gateway}

    def test_a_capture_is_told_its_session_is_filtered_by_its_start(self):
        # Before anything of the session is shown of its capture: by its
        # address that is known only once the session is up, and what it
        # asked the proxy for would be told as the proxy's own address
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-proj", filtered)
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecars = [
            (capture_module.CaptureSidecar.name_for(name), self.now)
            for name in ("claude-proj", "claude-new")
        ]
        network._follow_captures(sidecars, rounds.Round())

        def behind() -> dict[str, bool]:
            return {tail.session: tail.filtered for tail in network._captures.values()}

        assert behind() == {"claude-proj": True, "claude-new": False}
        note_start(self.host, "claude-new", filtered)
        network.poll_notes(rounds.Round())
        assert behind() == {"claude-proj": True, "claude-new": True}

    def test_the_next_start_of_a_container_is_not_told_to_the_capture_before(self):
        # A session ends and the next takes the name of its container,
        # started another way, while the capture of the first waits for
        # its last look: what is read of it then is still of a session
        # started as the first was
        gateway = "llm-gw.corp.test"
        for filtered in (True, False):
            first = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", first)
            network = follow.Follower(self.host, verbose=False).network
            # A note is of the thousandth of a second it was added in
            time.sleep(0.002)
            sidecar = (capture_module.CaptureSidecar.name_for("claude-proj"), self.now)
            network._follow_captures([sidecar], rounds.Round())
            (tail,) = network._captures.values()
            note_end(self.host, "claude-proj")
            later = Start.of(
                Settings(net_filter=not filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", later.with_model_hosts([gateway]))
            network.poll_notes(rounds.Round())
            assert (tail.filtered, tail.places.hosts) == (filtered, frozenset())
            note_end(self.host, "claude-proj")

    def test_the_start_of_a_session_never_over_is_not_told_to_the_next_capture(self):
        # A launcher was killed: its session is never noted over, and is
        # the one of its container's name that runs, by the record, until
        # the next start is noted, which is after the next capture is
        # started. A capture followed in that time is not told the start
        # of the session before, started another way, and is told its
        # own as it is noted
        gateway = "llm-gw.corp.test"
        for filtered in (True, False):
            killed = Start.of(
                Settings(net_filter=not filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", killed.with_model_hosts(["old.test"]))
            # A note is of the thousandth of a second it was added in
            time.sleep(0.002)
            network = follow.Follower(self.host, verbose=False).network
            name = capture_module.CaptureSidecar.name_for("claude-proj")
            network._follow_captures([(name, time.time())], rounds.Round())
            (tail,) = network._captures.values()
            assert (tail.filtered, tail.places.hosts) == (False, frozenset())
            time.sleep(0.002)
            own = Start.of(
                Settings(net_filter=filtered), DOCKERS_OWN, "", [], ssh_agent=False
            )
            note_start(self.host, "claude-proj", own.with_model_hosts([gateway]))
            network.poll_notes(rounds.Round())
            assert (tail.filtered, tail.places.hosts) == (filtered, {gateway})
            note_end(self.host, "claude-proj")

    def test_a_start_noted_is_told_to_its_capture_ahead_of_the_read(self):
        # A start is noted once the capture of its session is started, and
        # before anything of the session is in it: the capture is told of
        # it ahead of the read that shows what it took
        network = follow.Follower(self.host, verbose=False).network
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        sidecar = (capture_module.CaptureSidecar.name_for("claude-new"), self.now)
        network._follow_captures([sidecar], rounds.Round())
        (tail,) = network._captures.values()
        assert not tail.filtered
        filtered = Start.of(
            Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        note_start(self.host, "claude-new", filtered)
        told: list[bool] = []

        def read(found: rounds.Round, read: bool = True) -> bool:
            told.append(tail.filtered)
            return False

        with (
            mock.patch.object(network, "poll", side_effect=read),
            mock.patch.object(network, "look"),
        ):
            network.paced(rounds.Round(), first=False, stirred=True)
        assert told == [True]

    def test_a_destination_the_project_did_not_reach_before_is_said_to_be_new(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        record = Path(self.host.state.destinations.path)
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"tcp good.test 443": 1}))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        shown = following.until(DONE)
        assert "tcp/postgres 10.0.0.7:5432  opened  NEW for this project" in shown
        assert shown.count("NEW for this project") == 2
        known_ones = [line for line in shown.splitlines() if "good.test" in line]
        assert known_ones
        assert not [line for line in known_ones if "NEW" in line]

    def test_nothing_is_new_to_a_project_that_has_no_record_yet(self):
        captured = self.work / "capture.pcap"
        captured.write_bytes(sample_capture(self.now - 60))
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        add(self.file, self.last)
        assert "NEW" not in following.until(DONE)

    def test_who_connects_to_the_session_shows_as_they_do(self):
        then, them = time.time() - 5, "172.20.0.9"
        captured = self.work / "capture.pcap"
        captured.write_bytes(
            pcap_file(
                [
                    (then, knock(them, 8080), False),
                    (then, taken_up(them, 8080), True),
                ]
            )
        )
        following = Following(self, FAKE_PS=self.ps, FAKE_CAPTURE=str(captured))
        shown = following.until(them)
        assert (
            "sandbox  net         [n1] tcp IN from 172.20.0.9 to its port 8080" in shown
        )
