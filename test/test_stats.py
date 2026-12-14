"""--trace stats: what the sessions of a project did, summed up, each
session's transcripts counted as its header counts them and what the
launcher recorded of the sandbox counted once, and --since, which picks
the sessions for it, --trace list and --trace all."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from datetime import datetime

import pytest
from harness import LauncherTest, prompts_at
from packets import answer, read_parts, sample_capture, tcp
from transcribed import call, prompt, result

from claude_airlock.errors import Fatal
from claude_airlock.events import Event, Kind, Who, labelled
from claude_airlock.recording.net.egress_log import ProxyRequest
from claude_airlock.recording.proc import processes, secrets
from claude_airlock.recording.records import read_traced_sessions
from claude_airlock.report import stats, stats_shown, trace_args
from claude_airlock.report.records import api_events, net_events
from claude_airlock.report.records.door_events import use_event
from claude_airlock.report.records.predicates import made_connection
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts import programs, summary
from claude_airlock.report.transcripts.entries import title

STEP_USAGE = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 20,
    "cache_read_input_tokens": 1000,
    "output_tokens": 50,
}


def step(step_id: str, second: int, **usage: int) -> dict:
    """An entry of a step of the model, with what the API said it used."""
    return {
        "type": "assistant",
        "timestamp": f"2026-01-02T10:00:{second:02d}Z",
        "message": {"id": step_id, "content": [], "usage": {**STEP_USAGE, **usage}},
    }


def cost(dollars: float) -> dict:
    return {"type": "cost-state", "totalCostUSD": dollars}


def traced(entries: list[dict]) -> SessionTrace:
    """The trace of a session of the project /p whose transcript holds
    those entries, without events of its own."""
    figures = summary.session_figures(entries, "/p")
    return SessionTrace([], [], figures, title(entries), 0, summary.Flagged())


class ProgramsTest:
    @pytest.mark.parametrize(
        ("command", "ran"),
        [
            ("npm test", ["npm"]),
            ("cd web && FOO=1 npm run build 2>&1 | tail -20", ["cd", "npm", "tail"]),
            (
                "if [ -f x ]; then make; else ./configure; fi",
                ["[", "make", "configure"],
            ),
            ("for f in a b; do pytest $f; done", ["pytest"]),
            (
                "python3 - <<EOF\nimport os; os.system('x')\nEOF\ngit status",
                ["python3", "git"],
            ),
            ("/usr/bin/env node x.js > out.txt", ["node"]),
            ("make \\\n  all && ls", ["make", "ls"]),
            ("time nohup ./run.sh &", ["run.sh"]),
            ("(cd a; ls) && { git diff; }", ["cd", "ls", "git"]),
            ("cat < in.txt | grep -c x", ["cat", "grep"]),
            # One the shell would not read is taken a word at a time
            ('echo "unterminated', ["echo"]),
        ],
    )
    def test_a_command_is_counted_by_the_programs_it_runs(self, command, ran):
        assert list(programs.programs(command)) == ran

    def test_a_program_is_cleaned_and_cut(self):
        (program,) = programs.programs("\x1b[31m" + "x" * 100)
        assert "\x1b" not in program
        assert len(program) == programs.PROGRAM_WIDTH

    def test_a_long_word_takes_no_longer_than_its_length(self):
        # shlex adds to a word a character at a time, which takes the
        # square of its length
        started = time.monotonic()
        long = "x" * 2_000_000
        assert list(programs.programs(long)) == [long[: programs.PROGRAM_WIDTH]]
        quoted = f'echo "{"y" * 2_000_000}" && ls'
        assert list(programs.programs(quoted)) == ["echo", "ls"]
        # Nor a quoted one with blanks in it, one word to shlex all the same
        spaced = 'echo "' + ("y" * 4000 + " ") * 500 + '" && ls'
        assert list(programs.programs(spaced)) == ["echo", "ls"]
        assert time.monotonic() - started < 2


class TallyTest:
    def test_names_past_those_kept_are_counted_as_left_out(self, monkeypatch):
        monkeypatch.setattr(stats, "MOST_KEPT", 2)
        tally: stats.Tally[str] = stats.Tally()
        for name in ("a", "b", "a", "c", "d"):
            tally.add(name, calls=1, failed=name == "a")
        assert dict(tally.counts["a"]) == {"calls": 2, "failed": 2}
        assert len(tally) == 2
        assert tally.left_out == 2
        # What was left out is in the totals
        assert dict(tally.totals) == {"calls": 5, "failed": 2}
        # The text says how many more there are than it names
        monkeypatch.setattr(stats_shown, "MOST_SHOWN", 1)
        lines = stats_shown._listed(tally, stats.by("calls"), lambda name, counts: name)
        assert lines == [
            "  a",
            "  ... 1 more, see --json",
            "  ... and 2 counted past the 2 kept",
        ]

    def test_tools_past_those_kept_are_counted_as_left_out(self, monkeypatch):
        # A transcript names its tools as it likes, any number of them
        monkeypatch.setattr(stats, "MOST_KEPT", 2)
        summed = stats.Stats("/p")
        for session, tools in (
            ("0a", ("Read", "Edit", "Edit", "Read", "Read")),
            ("0b", ("Grep", "Bash", "Bash")),
        ):
            calls = [call(f"c{at}", tool) for at, tool in enumerate(tools)]
            summed.add(session, traced(calls))
        assert len(summed.calls) == 2
        assert summed.calls.left_out == 2
        assert summed.calls.totals["calls"] == 8
        # Those of the tool whose commands are counted are counted all
        assert summed.command_calls == 2
        assert "tool calls  8 (Read 3, Edit 2, and 2 counted past the 2 kept)" in (
            stats_shown.stats_lines(summed)
        )
        said = json.loads(stats_shown.stats_json(summed))
        assert said["calls"] == {"Read": 3, "Edit": 2}
        assert said["left_out"] == {"calls": 2}
        assert sum(one["calls"] for one in said["per_session"]) == 8

    def test_each_kind_of_flag_is_said(self):
        named = {one.name for one in dataclasses.fields(stats.Flags)}
        assert set(stats_shown.FLAGS_SAID) == named
        every = stats.Flags(*range(1, len(named) + 1))
        said = stats_shown._flags_said(every)
        assert said.count(", ") == len(named)
        assert stats_shown._flags_said(stats.Flags()) == ""

    def test_names_are_ranked_highest_first_then_by_name(self):
        tally: stats.Tally[str] = stats.Tally()
        for name, outside in (("b", 0), ("a", 0), ("z", 1), ("b", 0)):
            tally.add(name, writes=1, outside=outside)
        assert [name for name, _ in tally.most(stats.by("writes"))] == ["b", "a", "z"]
        files = tally.most(stats_shown.FILES_RANK)
        assert [name for name, _ in files] == ["z", "b", "a"]

    def test_an_event_the_launcher_recorded_is_counted_once(self):
        network = stats.Network()
        fields = {
            "protocol": "tcp/https",
            "transport": "tcp",
            "name": "Good.Test",
            "address": "198.51.100.7",
            "port": 443,
            "source_port": 40443,
            "bytes_out": 5,
            "bytes_in": 7,
            "container": "claude-proj",
        }
        detail = ["tcp/https good.test (198.51.100.7):443  closed after 1s"]
        made = Event(1.0, Who.SANDBOX, Kind.NET, detail, fields, "n1")
        # As the trace of another session that ran at the time has it
        again = Event(1.0, Who.SANDBOX, Kind.NET, detail, dict(fields), "n7")
        other = Event(1.0, Who.SANDBOX, Kind.NET, detail, {**fields, "source_port": 1})
        for event in (made, again, other):
            network.add(event)
        assert dict(network.destinations.counts[("tcp/https", "good.test", 443)]) == {
            "connections": 2,
            "failed": 0,
            "bytes_out": 10,
            "bytes_in": 14,
        }

    def test_a_command_put_in_a_transcript_later_is_not_counted(self):
        # The transcript's as the launcher copied it: a command put in
        # where it was copied is flagged, not counted as one that ran
        summed = stats.Stats("proj")
        fields = {"tool": "Bash", "input": {"command": "make all"}}
        for more in ({}, {"put_in": True}, {"removed": True}):
            event = Event(1.0, Who.CLAUDE, "Bash", ["bash"], {**fields, **more})
            event.call = True
            summed._add_command(event)
        assert dict(summed.commands.counts) == {"make": {"calls": 1, "failed": 0}}
        put_in = Event(1.0, Who.CLAUDE, "Bash", ["bash"], {**fields, "put_in": True})
        twice = dataclasses.replace(traced([]), events=[put_in, put_in])
        assert twice.flagged_events(summary.Flag.PUT_IN) == 2

    def test_uses_of_a_door_not_recorded_one_by_one_count_as_many(self):
        network = stats.Network()
        said = {"t": 1.0, "door": "ssh-agent"}
        lines = [
            {**said, "did": "sign", "key": "SHA256:abc"},
            # That they began to be counted, then how many there were
            {**said, "t": 2.0, "unrecorded": True},
            {**said, "t": 3.0, "unrecorded": {"sign": 3, "refused sign": 2}},
            {"t": 4.0, "door": "docker", "unrecorded": {"GET /containers": 4}},
        ]
        for line in lines:
            event = use_event(line)
            assert event is not None
            network.add(event)
        assert network.doors == {"ssh-agent": 6, "docker": 4}
        assert labelled("doors", "used: docker 4, ssh-agent 6") in (
            stats_shown._network_lines(network)
        )

    def test_each_file_of_secrets_opened_is_said_with_how_often_it_was(self):
        record = processes.ProcessRecord()
        home = "/home/sandbox"
        claude = {"exe": secrets.CLAUDE_PROGRAM, "argv": ["claude"]}
        key, login = f"{home}/.ssh/id_rsa", f"{home}/.config/gh/hosts.yml"
        lines = [
            {"t": 1.0, "note": "started"},
            {"t": 1.0, "pid": 2, "ppid": 1, **claude},
            {"t": 2.0, "pid": 7, "ppid": 2, "exe": "/bin/cat", "argv": ["cat"]},
            # Claude Code reading its own login, which is no sign of anything
            {
                "t": 3.0,
                "opened": f"{home}/.claude/.credentials.json",
                "secret": "claude",
                "pids": [2],
            },
            {"t": 4.0, "opened": key, "secret": "ssh", "pids": [7]},
            {"t": 5.0, "opened": key, "secret": "ssh", "pids": [7]},
            {"t": 6.0, "opened": login, "secret": "gh", "pids": [7]},
        ]
        for line in lines:
            record.take(json.dumps(line))
        summed = stats.Stats("/p")
        events = net_events.opened_events(record)
        summed.add("0a", dataclasses.replace(traced([]), events=events))
        assert stats_shown._network_lines(summed.network) == [
            labelled("secrets", "2 files of secrets opened"),
            f"  {key}, {secrets.said('ssh')} x2",
            f"  {login}, {secrets.said('gh')} x1",
        ]
        opened = json.loads(stats_shown.stats_json(summed))["secrets_opened"]
        assert [one["opened"] for one in opened] == [2, 1]

    def test_a_request_to_the_model_is_counted_once_it_is_seen_on_the_wire(self):
        said = {"t": 10.0, "session": "claude-proj", "answered": True, "sent": 900}

        def noted(**more: object) -> Event:
            event = api_events.call_event({**said, "asked": 7.0, **more})
            assert event is not None
            return event

        # As the trace of a session whose capture was not read has it,
        # then as those of two that were
        unplaced, placed, again = noted(), noted(), noted()
        for event in (placed, again):
            event.fields["wire"] = {"bytes": 1000}
        # Of a subagent, and one no upload was seen for
        theirs = noted(t=11.0, source="agent:a1")
        theirs.fields["wire"] = {"bytes": 2000}
        unseen = noted(t=12.0)
        unseen.fields["wire"] = None
        # What was not noted one by one went in uploads no request was
        # placed in, which are counted as those
        more = api_events.call_event({"t": 13.0, "unrecorded": 5})
        # By kind, as the uses of a door are
        assert more is not None
        assert more.fields["unrecorded"] == {"request": 5}
        summed = stats.Stats("/p")
        for event in (unplaced, placed, again, theirs, unseen, more):
            assert event is not None
            summed.add("0a", dataclasses.replace(traced([]), events=[event]))
        assert summed.network.model_requests == 2

    def test_a_connection_left_open_counts_what_it_carried_by_then(self):
        now, there = time.time(), "203.0.113.9"
        sent = [
            (now + 1 + n, tcp(there, 443, 0x18, b"x" * 1000, 1 + n * 10_000_000), True)
            for n in range(31)
        ]
        capture = read_parts(
            [(now, tcp(there, 443), True), (now, answer(there, 443), False), *sent]
        )
        opened, event = [
            event
            for event in net_events.capture_events(capture, verbose=False)
            if made_connection(event)
        ]
        assert "left open, at least 300 MB out" in event.details[0]
        assert (event.fields["bytes_out"], event.fields["at_least"]) == (
            300_001_000,
            True,
        )
        # Counted once, by the line of it as it opened, and what it
        # carried by the line of what became of it
        network = stats.Network()
        network.add(opened)
        network.add(event)
        assert network.destinations.totals["connections"] == 1
        assert network.destinations.totals["bytes_out"] == 300_001_000
        assert stats_shown._reached_said(network.destinations) == (
            "1 connections to 1 destinations, 300 MB out, 1 left open, counted as"
            " far as they were seen"
        )

    def test_what_went_through_the_egress_proxy_is_counted_once(self):
        # 5 MB through one tunnel: the connection to the proxy, and the
        # request in its log
        fields = {"transport": "tcp", "address": "172.20.0.2", "port": 3128}
        tunnel = Event(1.0, Who.SANDBOX, Kind.NET, ["tcp/proxy"], dict(fields))
        tunnel.fields |= {"protocol": "tcp/proxy", "bytes_out": 5_000_000}
        request = ProxyRequest(
            3.0, 2.0, "172.20.0.5", False, "CONNECT", "a.test:443", 9
        )
        proxied = net_events.proxy_event(dataclasses.replace(request, sent=5_000_000))
        net_events.name_container([tunnel, proxied], "claude-proj", False)
        summed = stats.Stats("/p")
        summed.add("0a", dataclasses.replace(traced([]), events=[tunnel, proxied]))
        reached = summed.network.destinations
        assert (len(reached), reached.totals["bytes_out"]) == (1, 5_000_000)
        # Not of a session the trace has no request through it of: its
        # own proxy on that port is a destination like any other
        own = Event(1.0, Who.SANDBOX, Kind.NET, ["tcp/proxy"], dict(fields))
        own.fields |= {"protocol": "tcp/proxy", "bytes_out": 7, "source_port": 1}
        net_events.name_container([own], "claude-other", False)
        summed.add("0b", dataclasses.replace(traced([]), events=[own]))
        assert len(summed.network.destinations) == 2

    def test_records_that_are_not_whole_are_said_with_the_sums(self):
        gone = ["network", "  its capture is NO LONGER KEPT"]
        # What comes ahead of the network is the transcript's to write
        written = ["session     0b  the build is INCOMPLETE", "network"]
        summed = stats.Stats("/p")
        for session, header in (("0a", gone), ("0b", written)):
            summed.add(session, dataclasses.replace(traced([]), header=header))
        shown = stats_shown.stats_lines(summed)
        assert (
            labelled(
                "records",
                "NOT WHOLE for 1 sessions, marked below: what is no longer kept, was"
                " lost or could not be read is in none of these sums, see --trace"
                " SESSION",
            )
            in shown
        )
        assert sum("NOT WHOLE  " in line for line in shown) == 1
        assert [one.whole for one in summed.sessions] == [False, True]
        said = json.loads(stats_shown.stats_json(summed))
        assert said["not_whole"] == 1
        assert [one["whole"] for one in said["per_session"]] == [False, True]

    def test_the_cost_of_a_session_is_its_own_not_a_subagent_s(self):
        theirs = {**cost(0.01), "isSidechain": True}
        assert summary.session_cost([cost(41.2), theirs]) == 41.2
        assert summary.session_cost([theirs]) is None


class SinceTest:
    def test_since_is_a_span_back_from_now_or_a_time(self):
        now = 1_800_000_000.0
        assert trace_args.since_time("30m", now) == now - 1800
        assert trace_args.since_time("7d", now) == now - 7 * 86400
        assert trace_args.since_time("2w", now) == now - 14 * 86400
        local = datetime(2026, 11, 20).timestamp()
        assert trace_args.since_time("2026-11-20", now) == local
        for wrong in ("", "7", "d", "-1d", "7y", "999999d", "tomorrow", "2026-13-01"):
            with pytest.raises(Fatal):
                trace_args.since_time(wrong, now)

    def test_since_is_given_once_and_to_what_is_of_several_sessions(self):
        for args in (
            ["stats", "--since", "7d"],
            ["list", "--since=2026-11-20"],
            ["all", "--json", "--since", "1h"],
        ):
            assert trace_args.trace_options(args, ("--json",)).since is not None
        for args in (
            ["--since", "7d"],
            ["3fa9", "--since", "7d"],
            ["stats", "--since", "7d", "--since", "1d"],
            ["stats", "--since"],
        ):
            with pytest.raises(Fatal):
                trace_args.trace_options(args, ())


class StatsTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def sessions(self, sandbox: None) -> None:
        self.write_transcript(
            "0a",
            [
                prompt("fix the build"),
                step("s1", 1),
                call("c1", "Bash", command="npm test && git status"),
                result("c1", "failed", failed=True),
                step("s2", 3),
                # Each entry of a step says what the whole step used
                step("s2", 3),
                call("c2", "Bash", second=4, command="npm run lint"),
                result("c2", "ok", second=5),
                call("c3", "Write", second=6, file_path="/etc/hosts", content="x"),
                result("c3", "ok", second=7),
                call("c4", "WebFetch", second=8, url="https://docs.test/a"),
                cost(1.25),
            ],
        )
        self.write_transcript(
            "0b",
            [
                prompt("again", 20),
                step("s3", 21, output_tokens=5),
                call("c1", "Write", second=22, file_path="src/main.go", content="x"),
                call("c2", "Write", second=23, file_path="src/main.go", content="y"),
                call("c3", "Bash", second=24, command="\x1b]0;owned\x07npm ci"),
                cost(0.5),
            ],
        )

    def stats(self, *args: str) -> str:
        shown = self.launch("--trace", "stats", *args)
        assert shown.status == 0, shown.stderr
        return shown.stdout

    def test_the_sessions_are_summed_up_as_their_headers_count_them(self):
        shown = self.stats()
        for expected in (
            "# prompts     2\n",
            "# tool calls  7 (Bash 3, Write 3, WebFetch 1)\n",
            "# failed      1\n",
            "# tokens      105 out, 3.1k in (3.0k from the cache), over 3 steps",
            "# cost        $1.75\n",
            "# flagged     1 files written OUTSIDE PROJECT, see --trace SESSION --failed",
            "# commands    by the programs they run, of 3 calls of Bash",
            "#   npm x2, 1 of them FAILED\n",
            # Read as the shell reads it: the escape ahead of it ends in a ;
            "#   ownednpm x1\n",
            "#   git x1, 1 of them FAILED\n",
            "#   src/main.go x2\n",
            "#   /etc/hosts x1  OUTSIDE PROJECT\n",
            "#   docs.test x1\n",
        ):
            assert expected in shown, expected
        assert shown.index("  0b  ") < shown.index("  0a  ")
        assert re.search(
            r"#   \S+ \S+  0a        +1 prompts +4 calls +1 failed +\$1\.25"
            r"  1 FLAGGED  fix the build",
            shown,
        )
        # What the sessions wrote is cleaned
        assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", shown)
        assert "]0;ownednpm" not in shown

    def test_the_stats_as_json_name_every_count(self):
        (line,) = self.stats("--json").splitlines()
        said = json.loads(line)
        assert said["what"] == "stats"
        assert (said["sessions"], said["prompts"], said["failed"]) == (2, 2, 1)
        assert said["calls"] == {"Bash": 3, "Write": 3, "WebFetch": 1}
        assert said["tokens"] == {"out": 105, "read": 3090, "cached": 3000, "steps": 3}
        assert (said["cost"], said["costed_sessions"]) == (1.75, 2)
        assert said["flagged"]["outside_project"] == 1
        assert said["commands"][0] == {"program": "npm", "calls": 2, "failed": 1}
        assert {"path": "/etc/hosts", "writes": 1, "outside": True} in said[
            "files_written"
        ]
        assert [one["session"] for one in said["per_session"]] == ["0b", "0a"]
        assert said["since"] is None

    def test_since_leaves_out_what_was_last_written_before(self):
        old = self.transcripts / "0a.jsonl"
        os.utime(old, (1, 1))
        (line,) = self.stats("--json", "--since", "1d").splitlines()
        said = json.loads(line)
        assert [one["session"] for one in said["per_session"]] == ["0b"]
        assert said["since"] is not None
        assert "# since       " in self.stats("--since", "1d")
        listed = self.launch("--trace", "list", "--since", "1d").stdout
        assert "0b" in listed
        assert "0a" not in listed
        every = self.launch("--trace", "all", "--json", "--since", "1d").stdout
        assert {json.loads(one)["session"] for one in every.splitlines()} == {"0b"}

    def test_stats_take_since_and_json_alone(self):
        for args in (("--only", "bash"), ("--failed",), ("--verbose",), ("--follow",)):
            refused = self.launch("--trace", "stats", *args)
            assert refused.status != 0, args
            assert "usage:" in refused.stderr

    def test_with_no_session_since_the_stats_say_so(self):
        for name in ("0a", "0b"):
            os.utime(self.transcripts / f"{name}.jsonl", (1, 1))
        assert (
            self.stats("--since", "1h")
            .splitlines()[0]
            .startswith("# stats       0 sessions of ")
        )


class NetworkStatsTest(LauncherTest):
    def test_what_two_sessions_at_the_same_time_reached_is_counted_once(
        self, sandbox: None
    ):
        self.now = time.time()
        capture = self.work / "capture.pcap"
        capture.write_bytes(sample_capture(self.now))
        self.launch(CLAUDE_AIRLOCK_NET_LOG="1", FAKE_CAPTURE=str(capture))
        # By when the session was noted to start, however long the launcher
        # took to get there: a transcript is tied to the sessions that ran
        # in its span
        (session,) = read_traced_sessions(self.host)
        began = session.start
        self.write_transcript("0a", prompts_at(began, began + 10))
        alone = self.launch("--trace", "stats").stdout
        # Its trace has the same capture: a transcript does not say which
        # container wrote it
        self.write_transcript("0b", prompts_at(began - 5, began + 5))
        both = self.launch("--trace", "stats").stdout
        assert "tcp/https good.test" in self.launch("--trace", "0b").stdout
        assert "# network     3 connections to 3 destinations\n" in alone
        assert "# network     3 connections to 3 destinations\n" in both
        assert "#   tcp/https good.test:443 x1\n" in both
        (line,) = self.launch("--trace", "stats", "--json").stdout.splitlines()
        destinations = json.loads(line)["destinations"]
        assert {"protocol": "tcp/postgres", "name": "10.0.0.7", "port": 5432} == {
            key: destinations[-1][key] for key in ("protocol", "name", "port")
        }


class FilteredStatsTest(LauncherTest):
    def test_a_filtered_session_is_counted_by_what_it_asked_the_proxy_for(
        self, sandbox: None
    ):
        self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_IP="172.20.0.5")
        now = time.time()
        self.write_transcript("0a", prompts_at(now, now + 10))
        mine, other = "172.20.0.5", "172.20.0.9"
        log = [
            f"{now + 5:.3f} 200 {mine} TCP_TUNNEL/200 4000 CONNECT good.test:443 - -",
            f"{now + 6:.3f} 100 {mine} TCP_TUNNEL/200 1000 CONNECT good.test:443 - -",
            f"{now + 7:.3f} 0 {mine} TCP_DENIED/403 300 CONNECT evil.test:443 - -",
            f"{now + 8:.3f} 0 {mine} TCP_DENIED/403 9 CONNECT \x1b[31mesc.test:443 - -",
            # Of another session, which this one's trace does not have
            f"{now + 5:.3f} 0 {other} TCP_TUNNEL/200 50 CONNECT theirs.test:443 - -",
        ]
        access_log = self.work / "access.log"
        access_log.write_text("\n".join(log) + "\n")
        shown = self.launch("--trace", "stats", FAKE_ACCESS_LOG=str(access_log)).stdout
        assert (
            "# network     4 requests through the egress proxy to 3 destinations,"
            " 5 kB in, 2 DENIED\n" in shown
        )
        assert (
            "#   proxy/https good.test:443 2 requests through the egress proxy,"
            in shown
        )
        assert (
            "#   proxy/https evil.test:443 1 requests through the egress proxy,"
            " 300 B in, 1 DENIED\n" in shown
        )
        assert "theirs.test" not in shown
        assert "\x1b" not in shown
        (line,) = self.launch(
            "--trace", "stats", "--json", FAKE_ACCESS_LOG=str(access_log)
        ).stdout.splitlines()
        said = json.loads(line)
        assert said["reached"] == {
            "requests": 4,
            "denied": 2,
            "bytes_out": 0,
            "bytes_in": 5309,
        }
        good = said["destinations"][0]
        assert (good["name"], good["requests"], good["denied"]) == ("good.test", 2, 0)
