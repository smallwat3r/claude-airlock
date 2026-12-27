#!/usr/bin/env python3
"""What is kept of a capture once its session is over: its line in the record,
the places it reached new, and what --trace shows of it."""

from __future__ import annotations

import json
import unittest.mock
from datetime import UTC, datetime
from pathlib import Path

from capture_harness import CapturedTest
from harness import prompts_at
from packets import (
    UNNAMED,
    answer,
    dns_failure,
    dns_response,
    ipv4,
    ipv6,
    pcap_file,
    read_parts,
    tcp,
    tcp_header,
    udp,
)

from claude_airlock import settings, state
from claude_airlock.events import Event
from claude_airlock.recording import records
from claude_airlock.recording.net import egress_log, model_api
from claude_airlock.report.records import net_events


class CaptureRecordTest(CapturedTest):
    def test_only_the_latest_sessions_stay_in_the_record(self):
        host = settings.detect_host({"HOME": str(self.home)})
        Path(host.state.top).mkdir(parents=True)
        Path(host.state.traced_sessions.path).write_text("cut off by a killed launch")
        # As the record keeps them, at a count each add can count up to
        bound = state.Kept(40)
        with unittest.mock.patch.object(state, "TRACED_SESSIONS", bound):
            # The oldest go once there are a quarter more than are kept,
            # the line cut off among them
            for number in range(bound.past - 1):
                session = records.TracedSession(
                    f"s{number}", "/p", float(number + 1), ip="10.0.0.1"
                )
                records.record_traced_session(host, session)
            assert len(records.read_traced_sessions(host)) == bound.past - 1
            records.record_traced_session(
                host, records.TracedSession("last", "/p", 1e9, ip="10.0.0.1")
            )
            kept = records.read_traced_sessions(host)
        assert len(kept) == bound.lines
        first = bound.past - bound.lines
        assert (kept[0].name, kept[-1].name) == (f"s{first}", "last")

    def test_a_line_of_the_record_that_does_not_hold_up_is_passed_over(self):
        for line in (
            '{"name": "a", "project": "/p", "start": 1e999, "ip": "10.0.0.1"}',
            '{"name": "a", "project": "/p", "start": 5, "capture": "a.pcap"}',
            '{"name": "a", "project": "/p", "start": 5}',
            '{"name": 1, "project": "/p", "start": 5, "ip": "10.0.0.1"}',
        ):
            assert records.TracedSession.from_line(json.loads(line)) is None, line
        kept = records.TracedSession.from_line(
            {"name": "a", "project": "/p", "start": 5, "end": 9}
            | {"capture": "../../etc/passwd"}
        )
        assert kept.capture == "passwd"

    def test_what_a_capture_reached_new_is_read_as_its_line_notes_it(self):
        line = {"name": "a", "project": "/p", "start": 5, "end": 9, "capture": "a.pcap"}
        session = records.TracedSession.from_line(line)
        assert session is not None
        reached = ["tcp a.test 443", "udp 10.0.0.7 53"]
        noted = session.noting_new(reached)
        assert len(noted.new) == 2 * records.NEW_DIGEST
        for cut in (False, True):
            noted = session.noting_new(reached, cut)
            assert records.TracedSession.from_line(noted.as_line()) == noted
            assert noted.new_cut is cut
        assert noted.reached_new() == set(map(records.new_digest, reached))
        # What is not a whole number of digests in hex is none, the line is
        # read all the same
        for said in ("zz", "ab" * (records.NEW_DIGEST + 1), 7, reached):
            kept = records.TracedSession.from_line(line | {"new": said})
            assert kept is not None
            assert kept.new == b""
        # The line of the address of a filtered session notes what the
        # proxy let it through to from there, one of processes nothing
        filtered = {"name": "a", "project": "/p", "start": 5, "ip": "10.0.0.1"}
        kept = records.TracedSession.from_line(filtered | {"new": noted.new.hex()})
        assert kept is not None
        assert kept.reached_new() == noted.reached_new()
        ran = {"name": "a", "project": "/p", "start": 5, "end": 9, "processes": "a"}
        kept = records.TracedSession.from_line(ran | {"new": noted.new.hex()})
        assert kept is not None
        assert kept.new == b""

    def test_a_line_noted_again_stands_for_the_one_before(self):
        host = settings.detect_host({"HOME": str(self.home)})
        first = records.TracedSession("a", "/p", 5.0, capture="a.pcap", end=9.0)
        between = records.TracedSession("b", "/p", 6.0, ip="10.0.0.1")
        other = records.TracedSession("b", "/p", 6.0, ip="fd00::5")
        noted = first.noting_new(["tcp a.test 443"])
        asked = between.noting_new(["tcp b.test 443"])
        for line in (first, between, other, noted, asked):
            records.record_traced_session(host, line)
        assert records.read_traced_sessions(host) == [noted, asked, other]

    def test_a_place_is_known_alike_behind_the_filter_and_without(self):
        # Behind the egress filter every connection goes to the proxy:
        # where a session went is what it asked the proxy for, known as a
        # connection straight to that host is, and the proxy is no place
        proxy = "172.20.0.2"
        ask = b"CONNECT Paste.test:443 HTTP/1.1\r\nHost: Paste.test:443\r\n\r\n"
        tunnel = [
            (10.0, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
            (
                10.1,
                answer(proxy, settings.EGRESS_PORT, sequence=5000, acknowledged=1001),
                False,
            ),
            (10.2, tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001), True),
        ]
        silent = [(11.0, tcp(proxy, settings.EGRESS_PORT), True)]
        straight = [
            (9.0, dns_response("paste.test", "203.0.113.9"), False),
            (10.0, tcp("203.0.113.9", 443), True),
        ]

        def reached(frames: list, filtered: bool) -> list[str | None]:
            made = net_events.capture_events(read_parts(frames), verbose=False)
            return [net_events.reached_key(event, filtered) for event in made]

        place = net_events.destination_key("tcp", "paste.test", "203.0.113.9", 443)
        assert reached(straight, filtered=False) == [place]
        # As it opened, not by what became of it
        assert reached(tunnel, filtered=True) == [place, None]
        assert reached(silent, filtered=True) == [None]
        # A proxy a session without the filter chose is a place like any
        assert reached(tunnel, filtered=False) == [
            net_events.destination_key("tcp", None, proxy, settings.EGRESS_PORT),
            None,
        ]

        def logged(url: str, denied: bool = False) -> Event:
            request = egress_log.ProxyRequest(
                12.0, 1.0, "172.20.0.5", denied, "CONNECT", url, 500, 100
            )
            return net_events.proxy_event(request)

        let_through, refused = logged("paste.test:443"), logged("evil.test:443", True)
        assert net_events.reached_key(let_through, filtered=True) == place
        assert net_events.reached_key(refused, filtered=True) is None
        # Said new once of all that tells of it, where it was first reached
        (opened, left), said = (
            net_events.capture_events(read_parts(tunnel), False),
            set(),
        )
        net_events.say_new(
            [let_through, refused, opened, left], lambda key: True, said, filtered=True
        )
        assert said == {place}
        assert opened.notes[-1] == net_events.NEW
        assert not any("new" in other.fields for other in (let_through, refused, left))

    def test_a_place_is_one_however_a_session_writes_its_name(self):
        # What a connection asks the proxy for is the session's to write,
        # and what the proxy logs of a request is what the session sent:
        # no way of writing it has a place be another, pass for a known
        # one, or be known by a name of any length
        proxy = "172.20.0.2"

        def asked(target: bytes) -> str | None:
            ask = b"CONNECT " + target + b" HTTP/1.1\r\n\r\n"
            tunnel = [
                (10.0, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
                (10.2, tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001), True),
            ]
            made, *_ = net_events.capture_events(read_parts(tunnel), verbose=False)
            return net_events.reached_key(made, filtered=True)

        def logged(url: str, method: str = "CONNECT") -> str | None:
            line = f"12.000 5 172.20.0.5 TCP_TUNNEL/200 50 {method} {url} - - - 9"
            request = egress_log.parse_proxy_request(line.encode())
            assert request is not None
            return net_events.reached_key(net_events.proxy_event(request), True)

        def place(name: str, port: int = 443) -> str:
            return net_events.destination_key("tcp", name, "", port)

        # The dot a name can end with names the same host, and the
        # zeros a port can start with the same port
        for written in ("paste.test.:443", "paste.test:000443"):
            assert asked(written.encode()) == logged(written) == place("paste.test")
        assert asked(b"[2001:DB8::1]:443") == place("2001:db8::1")
        # The host is all there is ahead of the last colon, in what a
        # connection asks for and in the line the proxy logs of it alike,
        # and brackets come off an address alone
        for written in (
            "http://known.test/",
            "known.test#@paste.test",
            "known.test#.paste.test",
            "known.test/@paste.test",
            "[known.test",
            "[known.test]",
        ):
            target = f"{written}:443"
            assert asked(target.encode()) == logged(target) == place(written)
            assert place(written) != place("known.test")
        # What names no host or no port there is, is no place
        for nowhere in (
            ":443",
            "...:443",
            "paste.test",
            "paste.test:",
            "paste.test:x",
            "paste.test:0",
            "paste.test:65536",
            "paste.test:99999999999",
        ):
            assert asked(nowhere.encode()) is None, nowhere
            assert logged(nowhere) is None, nowhere
        # Nor digits that are not those of ASCII, or more of them than a
        # number is read from, which the log has as the session sent them
        for nowhere in ("paste.test:\u0664\u0664\u0663", f"paste.test:{'9' * 5000}"):
            assert logged(nowhere) is None, nowhere[:20]
        # A page asked of the proxy is the place its URL names, its
        # port read as one asked for is
        for page in ("http://Paste.test./x", "http://paste.test:000080/x"):
            assert logged(page, "GET") == place("paste.test", 80), page
        for nowhere in (
            "http:///x",
            "http://[@paste.test/",
            "http://.../x",
            "http://paste.test:0/",
            "http://paste.test:65536/",
            "http://paste.test:80:90/",
        ):
            assert logged(nowhere, "GET") is None, nowhere
        # Nor is what the proxy writes of a request it could not read
        assert logged("error:invalid-request", "NONE") is None
        # A name of dots alone is none, its place is known by its address
        there = "203.0.113.9"
        assert net_events.destination_key(
            "tcp", "..", there, 443
        ) == net_events.destination_key("tcp", None, there, 443)
        # A name longer than a host name can be is known by that much
        longest = len(place("n" * model_api.LONGEST_HOST))
        assert len(logged(f"http://{'n' * 20_000}.test:443/", "GET") or "") == longest

    def test_a_place_reached_through_the_proxy_and_straight_is_new_where_first(self):
        # A session behind the filter reaches what is on its own network
        # straight, and can ask the proxy for it too: its trace knows
        # what a connection asked the proxy for as the place it is, and
        # says it new on the first line that reached it
        proxy = "172.20.0.2"
        ask = f"CONNECT {proxy}:{UNNAMED} HTTP/1.1\r\n\r\n".encode()
        through = [
            (self.now + 1, tcp(proxy, settings.EGRESS_PORT, sequence=1000), True),
            (
                self.now + 1.2,
                tcp(proxy, settings.EGRESS_PORT, 0x18, ask, 1001, 5001),
                True,
            ),
        ]
        straight = (self.now + 2, tcp(proxy, UNNAMED), True)
        self.capture_file.write_bytes(pcap_file([*through, straight]))
        # Not the first session of the project, whose places are all new
        reached = Path(self.host.state.destinations.path)
        reached.parent.mkdir(parents=True, exist_ok=True)
        reached.write_text(json.dumps({"tcp usual.test 443": 1}))
        self.captured(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        events = map(json.loads, self.launch("--trace", "--json").stdout.splitlines())
        new = [
            (event.get("asked"), event["port"]) for event in events if "new" in event
        ]
        assert new == [(f"{proxy}:{UNNAMED}", settings.EGRESS_PORT)]

    def test_a_session_noted_before_what_it_reached_new_was_says_none_new(self):
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({"tcp good.test 443": 1}))
        self.captured()
        # As the record of a launcher that noted none, or of a session
        # whose launcher ended before it could say
        lines = Path(self.host.state.traced_sessions.path)
        noted = [json.loads(line) for line in lines.read_text().splitlines()]
        assert [line.get("new") for line in noted] == [None, unittest.mock.ANY]
        lines.write_text(json.dumps(noted[0]) + "\n")
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        assert "NEW" not in self.launch("--trace").stdout


class CaptureTraceTest(CapturedTest):
    def trace(self, *args: str) -> str:
        self.captured()
        self.write_transcript("0a", prompts_at(self.now, self.until(self.now + 10)))
        result = self.launch("--trace", *args)
        assert result.status == 0, result.stderr
        return result.stdout

    def test_the_trace_lists_what_was_reached(self):
        stdout = self.trace()
        for expected in (
            "#   captured in claude-proj from ",
            "#   tcp/https good.test (198.51.100.7):443 x1",
            "#   tcp/postgres 10.0.0.7:5432 x1",
            f"#   tcp sni.test (203.0.113.9):{UNNAMED} x1",
            "#   dns 1 names looked up",
            # The second connection that was made
            "sandbox  net         [n2] tcp/postgres 10.0.0.7:5432",
        ):
            assert expected in stdout
        assert ":8000" not in stdout
        assert ":9000" not in stdout
        assert "lookup" not in stdout

    def test_the_trace_shows_what_was_sent_other_than_by_tcp(self):
        tunnel = "a" * 50 + ".t.test"
        self.capture_file.write_bytes(
            pcap_file(
                [
                    (self.now + 1, dns_response("quic.test", "198.51.100.8"), False),
                    (
                        self.now + 2,
                        ipv4(17, "172.20.0.5", "198.51.100.8", udp(443)),
                        True,
                    ),
                    (
                        self.now + 3,
                        ipv6(6, "2001:db8::5", "2001:db8::9", tcp_header(443, 0x02)),
                        True,
                    ),
                    (self.now + 4, dns_failure(tunnel), False),
                ]
            )
        )
        stdout = self.trace()
        for expected in (
            "#   udp/https quic.test (198.51.100.8):443  1 packet, 108 B out",
            "#   tcp/https [2001:db8::9]:443 x1",
            "#   dns 1 lookups FLAGGED, see --failed",
            "sandbox  net         udp/https quic.test (198.51.100.8):443  1 packet, 108 B out",
            "sandbox  net         [n1] tcp/https [2001:db8::9]:443",
            f"sandbox  dns         lookup {tunnel} A FLAGGED: an unusually long name",
        ):
            assert expected in stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "FLAGGED" in failed
        assert "quic.test" not in failed.split("# time")[1]

    def test_verbose_adds_the_lookups(self):
        looked_up = "sandbox  dns         lookup good.test A -> 198.51.100.7"
        assert looked_up in self.trace("--verbose")

    def detailed(self, *args: str, **env: str) -> str:
        """The trace of a session that ran curl, with what the capture
        has of two connections during it and one after."""
        ok, shut = "198.51.100.7", "198.51.100.8"
        asked = b"GET /a HTTP/1.1\r\nHost: plain.test\r\n\r\n"
        packets = [
            (self.now + 2, tcp(ok, 80, sequence=1000), True),
            (self.now + 2, answer(ok, 80, sequence=5000), False),
            (self.now + 2, tcp(ok, 80, 0x18, asked, sequence=1001), True),
            (self.now + 3, tcp(ok, 80, 0x11, sequence=2501, acknowledged=25001), True),
            (self.now + 4, tcp(shut, 443), True),
            (self.now + 4, answer(shut, 443, flags=0x14), False),
            (self.now + 8, dns_failure("nope.test"), False),
            (self.now + 9, tcp(ok, 22), True),
        ]
        self.capture_file.write_bytes(pcap_file(packets))
        self.captured()
        first, last = prompts_at(self.now, self.until(self.now + 10))
        stamp = datetime.fromtimestamp
        ran: dict[str, object] = {"type": "tool_use", "id": "t1", "name": "Bash"}
        ran["input"] = {"command": "curl plain.test/a"}
        call = {"type": "assistant", "message": {"content": [ran]}}
        call["timestamp"] = stamp(self.now + 1, UTC).isoformat()
        done = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
        result = {"type": "user", "message": {"content": [done]}}
        result["timestamp"] = stamp(self.now + 5, UTC).isoformat()
        self.write_transcript("0a", [first, call, result, last])
        traced = self.launch("--trace", *args, **env)
        assert traced.status == 0, traced.stderr
        return traced.stdout

    def test_a_connection_says_how_it_went_and_during_which_call(self):
        stdout = self.detailed("--verbose")
        # The call by its number, as its own line has it
        during = "  during: [1] $ curl plain.test/a\n"
        for expected in (
            # Each connection by its number, in the order they were made:
            # one that opened as it did, during the call, then as it closed
            "[n1] tcp/http 198.51.100.7:80  opened" + during,
            "[n1] tcp/http 198.51.100.7:80  closed after 1.0s, 2 kB out, 20 kB in\n",
            "net         http GET http://plain.test/a" + during,
            "[n2] tcp/https 198.51.100.8:443  REFUSED" + during,
            "[n3] tcp/ssh 198.51.100.7:22  (no call running)\n",
            "dns         lookup nope.test A FAILED: no such name\n",
            "#   1 connections REFUSED or without an answer",
            "#   http 1 requests in the clear",
        ):
            assert expected in stdout

    def test_what_went_wrong_on_the_network_stands_out(self):
        coloured = self.detailed("--verbose", FORCE_COLOR="1")
        alert = "\x1b[1;31msandbox  "
        assert (
            alert + "net         [n2] tcp/https 198.51.100.8:443  REFUSED" in coloured
        )
        assert alert + "dns         lookup nope.test" in coloured

    def test_json_has_how_a_connection_went(self):
        events = [json.loads(line) for line in self.detailed("--json").splitlines()]
        opened, asked, closed, refused, left = (e for e in events if e["what"] == "net")
        # One that opened has a line for that and one for how it went
        assert (opened["stage"], closed["stage"]) == ("open", "outcome")
        assert closed["opened"] == opened["time"]
        assert "outcome" not in opened
        assert "bytes_out" not in opened
        assert (closed["outcome"], closed["seconds"]) == ("closed", 1.0)
        assert (closed["bytes_out"], closed["bytes_in"]) == (1500, 20000)
        # The calls it was made during are those of its opening
        assert (opened["during"], left["during"]) == (["t1"], [])
        assert "during" not in closed
        assert "stage" not in refused
        assert (asked["method"], asked["url"]) == ("GET", "http://plain.test/a")
        assert (refused["outcome"], left.get("outcome")) == ("refused", None)
        (call,) = (e for e in events if e.get("tool") == "Bash")
        assert call["id"] == "t1"
        (failed,) = (e for e in events if e["what"] == "dns")
        assert (failed["type"], failed["error"]) == ("A", "no such name")

    def test_json_has_connections_and_lookups(self):
        events = [json.loads(line) for line in self.trace("--json").splitlines()]
        # Each connection by its line as it opened, or the one line of one
        # that never did
        reached = [
            e for e in events if e["what"] == "net" and e.get("stage") != "outcome"
        ]
        assert [
            (e["protocol"], e["name"], e["address"], e["port"]) for e in reached
        ] == [
            ("tcp/https", "good.test", "198.51.100.7", 443),
            ("tcp/postgres", None, "10.0.0.7", 5432),
            ("tcp", "sni.test", "203.0.113.9", UNNAMED),
        ]
        (lookup,) = (e for e in events if e["what"] == "dns")
        assert (lookup["who"], lookup["name"]) == ("sandbox", "good.test")

    def test_the_trace_says_what_was_new_to_the_project_as_the_session_ended(self):
        # Of the three places, the project's earlier sessions were noted
        # to reach one: a name and an address are new
        known = Path(self.host.state.destinations.path)
        known.parent.mkdir(parents=True)
        known.write_text(json.dumps({f"tcp sni.test {UNNAMED}": 1}))
        stdout = self.trace()
        new = [line for line in stdout.splitlines() if "NEW" in line]
        assert len(new) == 2
        # Each where it was first reached, as --trace --follow says it
        opened = "[n1] tcp/https good.test (198.51.100.7):443  opened  NEW for this"
        assert opened in new[0]
        assert "[n2] tcp/postgres 10.0.0.7:5432  NEW for this" in new[1]
        traced = self.launch("--trace", "--json").stdout
        events = [json.loads(line) for line in traced.splitlines()]
        marked = [(e["name"], e["address"]) for e in events if e.get("new")]
        assert marked == [("good.test", "198.51.100.7"), (None, "10.0.0.7")]
        # A fact once the session is over: what later sessions note does
        # not change it
        known.write_text(json.dumps({}))
        assert self.launch("--trace").stdout.count("NEW for this project") == 2
        known.unlink()
        assert self.launch("--trace").stdout.count("NEW for this project") == 2
