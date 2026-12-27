#!/usr/bin/env python3
"""The record of how the sandbox of each session was started, and what
--trace and what follows the sessions show of it."""

from __future__ import annotations

import dataclasses
import json
import re
import time
from pathlib import Path

from fakes import HOSTNET, INFO, docker_info, gvisor
from harness import LauncherTest, gvisor_socket, prompts_at

from claude_airlock import settings
from claude_airlock.events import Who
from claude_airlock.recording import notes, started
from claude_airlock.report.records.noted import NewlyNoted, noted_events
from claude_airlock.sandbox import plugins, runtime
from claude_airlock.sandbox.mounts.extra_dirs import ExtraDir


def note(when: float, session: str, did: str = started.STARTED) -> dict:
    return {"t": when, "session": session, "did": did}


class StartTest:
    def test_a_start_is_of_the_session_and_not_of_the_settings(self):
        chosen = settings.Settings(
            memory="8g",
            pids="256",
            cpus="1.5",
            net_filter=True,
            ssh_agent=True,
            rw_config=True,
            telemetry=True,
        )
        dirs = [ExtraDir("/home/me/ref", read_only=True), ExtraDir("/srv/data")]
        start = started.Start.of(
            chosen,
            gvisor("--network=host"),
            "claude-airlock:1a2b",
            dirs,
            ssh_agent=False,
        )
        assert start.runtime == "gVisor (gv)"
        assert (start.memory, start.pids, start.cpus) == ("8g", "256", "1.5")
        # No sidecar sees into a session under gVisor
        assert start.recorded == ("connections", "memory and CPU use")
        told = started.Start.of(
            chosen, gvisor("--network=host"), "", [], ssh_agent=False, told=True
        )
        # Unless gVisor tells what runs in it
        assert told.recorded == ("connections", "processes")
        # The host had no agent to forward
        assert start.open == ("config:rw", "telemetry")
        assert start.dirs == ("/home/me/ref (ro)", "/srv/data")

    def test_a_filter_that_asks_is_said_to_and_no_other(self):
        def network(start: started.Start) -> str:
            event = started.start_event(
                {**note(5.0, "claude-proj"), **dataclasses.asdict(start)}
            )
            assert event is not None
            return next(d for d in event.details if d.startswith("network: "))

        filtered = settings.Settings(net_filter=True, net_ask=True)
        asks = started.Start.of(
            filtered, runtime.DOCKERS_OWN, "", [], ssh_agent=False, net_ask=True
        )
        assert asks.network == "filtered, asks"
        assert (
            network(asks)
            == "network: filtered to the allowed domains, the user is asked about others"
        )
        # Asked for, where there was no place to ask: not of the settings
        silent = started.Start.of(
            filtered, runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        assert silent.network == "filtered"
        assert network(silent) == "network: filtered to the allowed domains"
        # A note of before there was this
        assert not started.Start.from_note({"net_filter": True}).net_ask

    def test_what_is_switched_off_is_not_said_to_be_recorded(self):
        chosen = settings.Settings(net_log=False, proc_log=False)
        start = started.Start.of(
            chosen, runtime.Runtime("runc"), "", [], ssh_agent=True
        )
        assert start.recorded == ()
        assert start.open == ("ssh-agent",)
        watched = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        assert watched.recorded == ("connections", "processes")
        assert watched.runtime == "docker's own runtime"

    def test_a_start_let_be_where_case_folds_says_so_among_what_is_open(self):
        # Files hidden or protected there are read or written under another
        # case of their names, see folding.py
        start = started.Start.of(
            settings.Settings(telemetry=True, case_folding=True),
            runtime.DOCKERS_OWN,
            "",
            [],
            ssh_agent=False,
        )
        assert start.open == ("telemetry",)
        folded = start.with_case_folding(["/Users/me/proj"])
        assert folded.open == ("telemetry", "case-folding")
        event = started.start_event(
            {**note(5.0, "claude-proj"), **dataclasses.asdict(folded)}
        )
        assert event is not None
        assert "open: telemetry, case-folding" in event.details
        # Where no directory folded, nothing was open for it
        assert start.with_case_folding([]) is start

    def test_a_start_is_shown_with_its_limits_and_what_is_open(self):
        said = {
            **note(5.0, "claude-proj"),
            "runtime": "gVisor (runsc)",
            "image": "claude-airlock:1a2b",
            "memory": "8g",
            "pids": "256",
            "cpus": "",
            "net_filter": True,
            "recorded": ["connections"],
            "open": ["ssh-agent"],
            "dirs": ["/srv/\x1b[31mdata"],
            "plugins": ["tool@market 1.2.0", "other@market"],
            "servers": ["gopls", "pyright"],
            "model_hosts": ["llm-gw.corp.test"],
        }
        event = started.start_event(said)
        assert (event.when, event.who, event.what) == (5.0, Who.SANDBOX, "started")
        assert event.details == [
            "claude-proj under gVisor (runsc), image claude-airlock:1a2b",
            "limits: memory 8g, processes 256, all CPUs",
            "network: filtered to the allowed domains",
            "recorded: connections",
            "open: ssh-agent",
            # Cleaned, a path is not the launcher's to choose
            "mounted: /srv/[31mdata",
            "plugins: tool@market 1.2.0, other@market",
            "language servers: gopls, pyright",
            "model's API: llm-gw.corp.test",
        ]
        assert event.fields["container"] == "claude-proj"
        assert (
            started.start_summary(event)
            == "claude-proj under gVisor (runsc), memory 8g, processes 256, all CPUs,"
            " network filtered"
        )
        # A limit set to none is said so, not as the value docker takes
        unlimited = started.start_event({**said, "memory": "0", "pids": "-1"})
        assert (
            unlimited.details[1]
            == "limits: no memory limit, no process limit, all CPUs"
        )
        # A note that holds less is still shown, one of an end is no event
        bare = started.start_event({**note(6.0, "claude-proj"), "cpus": 4, "open": "x"})
        assert bare.details[1] == "limits: memory , processes , all CPUs"
        assert len(bare.details) == 4
        assert started.start_event(note(7.0, "claude-proj", started.ENDED)) is None

    def test_the_sessions_that_ran_from_a_time_on_are_those_not_over_by_then(self):
        notes = [
            note(1.0, "claude-proj"),
            note(2.0, "claude-proj", started.ENDED),
            # Its launcher was killed, the next took the name
            note(3.0, "claude-proj"),
            note(4.0, "claude-proj"),
            note(5.0, "claude-proj-2"),
            note(6.0, "claude-proj-2", started.ENDED),
            note(7.0, "claude-proj-3"),
            note(9.0, "claude-proj-3", started.ENDED),
            note(11.0, "claude-proj-2"),
        ]
        running = started.running_between(notes, 8.0)
        assert [(found["t"], found["session"]) for found in running] == [
            (4.0, "claude-proj"),
            (7.0, "claude-proj-3"),
            (11.0, "claude-proj-2"),
        ]

    def test_a_session_over_in_the_millisecond_a_span_starts_ran_in_it(self):
        # A session shorter than the copier's look has its transcript
        # first copied as it ends: its end is noted a moment after that,
        # in the same millisecond, and stamped down to it
        copied = 1_800_000_000.6931
        notes = [
            note(1_800_000_000.561, "claude-proj"),
            note(1_800_000_000.693, "claude-proj", started.ENDED),
        ]
        running = started.running_between(notes, copied)
        assert [found["t"] for found in running] == [1_800_000_000.561]
        # Its stay widens the span back to when it started
        assert started._widest_stay(notes, copied, copied) == (
            1_800_000_000.561,
            copied,
        )

    def test_a_session_known_to_run_stays_up_to_now(self):
        notes = [
            # Its launcher was killed, nothing took the name since
            note(1.0, "claude-old"),
            note(2.0, "claude-proj"),
            note(3.0, "claude-proj", started.ENDED),
            note(4.0, "claude-proj"),
        ]
        # Not noted over: to the end of the span, as all that came since
        # may not be its own
        assert started._widest_stay(notes, 5.0, 6.0) == (1.0, 6.0)
        # Up to now where its container is known to run, the session not
        # over of that name being the last to take it. Not one whose
        # container no longer runs, nor one over
        assert started._widest_stay(
            notes, 5.0, 6.0, frozenset({"claude-proj"}), 9.0
        ) == (
            1.0,
            9.0,
        )
        assert started._widest_stay(
            notes, 2.5, 2.8, frozenset({"claude-proj"}), 9.0
        ) == (
            1.0,
            3.0,
        )


class LaunchTest(LauncherTest):
    def noted(self) -> list[dict]:
        said = Path(self.host.state.starts.path).read_text()
        return [json.loads(line) for line in said.splitlines()]

    def test_a_session_is_noted_as_it_starts_and_when_it_is_over(self):
        result = self.launch(
            CLAUDE_AIRLOCK_RUNTIME="runsc",
            CLAUDE_AIRLOCK_CPUS="2",
            CLAUDE_AIRLOCK_MEMORY="4g",
            FAKE_INFO=INFO,
            session="exit 3",
        )
        assert result.status == 3
        start, end = self.noted()
        assert (start["did"], end["did"]) == ("started", "ended")
        assert start["session"] == "claude-proj"
        assert start["project"] == str(self.project)
        assert start["runtime"] == "gVisor (runsc)"
        assert (start["memory"], start["pids"], start["cpus"]) == ("4g", "512", "2")
        assert start["image"] == result.image
        # Not worth a word when the session ends
        assert "of this session" not in result.stderr

    @gvisor_socket
    def test_processes_are_said_to_be_recorded_where_gvisor_tells_them(self):
        config = f"--pod-init-config={self.host.state.pod_init_config}"
        told = docker_info(runsc=[*HOSTNET, config], runsc_hostnet=HOSTNET)
        for chosen, recorded in (
            ("runsc", ["processes"]),
            ("runsc-hostnet", ["memory and CPU use"]),
        ):
            result = self.launch(
                CLAUDE_AIRLOCK_RUNTIME=chosen,
                CLAUDE_AIRLOCK_PROC_LOG="1",
                FAKE_INFO=told,
                FAKE_RUNNING="claude-proj",
                session="sleep 0.5",
            )
            assert result.status == 0, result.stderr
            start = self.noted()[-2]
            assert start["recorded"] == recorded, chosen

    def test_the_plugins_switched_on_are_noted_with_their_versions(self):
        claude = self.home / ".claude"
        (claude / "plugins").mkdir(parents=True, exist_ok=True)
        (claude / "settings.json").write_text(
            json.dumps(
                {
                    "enabledPlugins": {
                        "tool@market": True,
                        "off@market": False,
                        "local@market": True,
                        "gone@market": True,
                    }
                }
            )
        )
        installs = {
            "tool@market": [
                {"scope": "user", "version": "1.2.0"},
                {
                    "scope": "project",
                    "projectPath": str(self.project),
                    "version": "1.3.0",
                },
            ],
            "off@market": [{"scope": "user", "version": "2.0.0"}],
            "local@market": [{"scope": "user", "version": "0.1.0"}],
        }
        (claude / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"version": 2, "plugins": installs})
        )
        # The project's settings are over the user's, its own over both
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"off@market": True, "local@market": True}})
        )
        (self.project / ".claude" / "settings.local.json").write_text(
            json.dumps({"enabledPlugins": {"local@market": False}})
        )
        self.launch()
        start, _ = self.noted()
        assert start["plugins"] == [
            "gone@market",
            "off@market 2.0.0",
            "tool@market 1.3.0",
        ]

    def test_what_the_project_switches_on_is_noted_within_its_widths(self):
        # The project's settings are the session's to write, and the record
        # of starts is shared by every project: no name as long as a
        # settings file, and none of the user's left out without a word
        claude = self.home / ".claude"
        (claude / "plugins").mkdir(parents=True, exist_ok=True)
        (claude / "settings.json").write_text(
            json.dumps({"enabledPlugins": {"zz-real@market": True}})
        )
        long = "\u00e9" * 300_000
        installs = {long + "@m": [{"scope": "user", "version": "9" * 1000}]}
        # As long as a settings file is read to, in UTF-8
        (claude / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"version": 2, "plugins": installs}, ensure_ascii=False)
        )
        first = {f"!{number:03d}@x": True for number in range(plugins.MOST_PLUGINS)}
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "settings.json").write_text(
            json.dumps(
                {"enabledPlugins": {long + "@m": True, **first}}, ensure_ascii=False
            )
        )
        result = self.launch()
        assert result.status == 0, result.stderr
        start, _ = self.noted()
        noted = start["plugins"]
        assert len(noted) == plugins.MOST_PLUGINS + 1
        # Two sorted after those noted, the user's own among them, and said
        assert noted[-1] == "and 2 more"
        assert max(map(len, noted)) <= plugins.NAME_WIDTH + 3
        record = Path(self.host.state.starts.path)
        assert record.stat().st_size < notes.LONGEST_NOTE * 2
        # The longest name and version, cut and said to be
        (self.project / ".claude" / "settings.json").write_text(
            json.dumps({"enabledPlugins": {long + "@m": True}}, ensure_ascii=False)
        )
        assert plugins.enabled_plugins(str(claude), str(self.project)) == (
            "zz-real@market",
            "\u00e9" * plugins.NAME_WIDTH
            + "... "
            + "9" * plugins.VERSION_WIDTH
            + "...",
        )

    def test_a_note_too_long_says_what_was_left_out_of_it(self):
        record = started.start_record(self.host)
        long = ["x" * 1000] * 100
        record.add(
            str(self.project),
            "claude-proj",
            did=started.STARTED,
            runtime="runc",
            net_filter=True,
            plugins=long,
            dirs=["/srv/data"],
            image="i" * 1000,
        )
        line = Path(self.host.state.starts.path).read_text()
        assert len(line) <= notes.LONGEST_NOTE
        (said,) = record.read(str(self.project), 0.0, time.time() + 1)
        # What a note is known by is kept, and the short values
        assert (said["did"], said["session"], said["runtime"]) == (
            "started",
            "claude-proj",
            "runc",
        )
        assert said["net_filter"] is True
        assert said[notes.LEFT_OUT] == ["dirs", "image", "plugins"]
        event = started.start_event(said)
        assert event.details[-1] == "NOT NOTED, too long to be: dirs, image, plugins"
        assert event.fields[notes.LEFT_OUT] == ["dirs", "image", "plugins"]
        assert "plugins: " not in "\n".join(event.details)
        # One that is not too long is noted whole
        record.add(
            str(self.project), "claude-proj", did=started.ENDED, transcripts=long[:5]
        )
        assert (
            record.read(str(self.project), 0.0, time.time() + 1)[-1]["transcripts"]
            == long[:5]
        )

    def test_what_the_environment_held_it_to_is_noted_for_the_next(self):
        assert started.tightened_before(self.host) == {}
        self.launch(CLAUDE_AIRLOCK_MEMORY="4g", CLAUDE_AIRLOCK_SHADOW="*.pem:a=b")
        held_to = {"CLAUDE_AIRLOCK_MEMORY": "4g", "CLAUDE_AIRLOCK_SHADOW": "*.pem:a=b"}
        assert held_to.items() <= started.tightened_before(self.host).items()
        self.launch()
        assert "CLAUDE_AIRLOCK_MEMORY" not in started.tightened_before(self.host)

    def test_the_language_servers_of_the_image_are_noted(self):
        self.launch(CLAUDE_AIRLOCK_FEATURES="python go typst")
        assert self.noted()[0]["servers"] == ["gopls", "pyright"]
        # None for an image without any, nor for bash, given no plugin
        for args, features in (((), "typst"), (("--shell",), "go")):
            Path(self.host.state.starts.path).unlink()
            self.launch(*args, CLAUDE_AIRLOCK_FEATURES=features)
            assert self.noted()[0]["servers"] == []

    def test_settings_that_cannot_be_read_switch_no_plugin_on(self):
        claude = self.home / ".claude"
        (claude / "plugins").mkdir(parents=True, exist_ok=True)
        (claude / "plugins" / "installed_plugins.json").write_text("[1, 2")
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "settings.json").write_text(
            json.dumps({"enabledPlugins": ["tool@market"]})
        )
        (self.project / ".claude" / "settings.local.json").write_text(
            json.dumps({"enabledPlugins": {"tool@market": "yes", "": True}})
        )
        self.launch()
        start, _ = self.noted()
        assert start["plugins"] == []

    def test_a_trace_shows_how_the_session_was_started(self):
        self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_INFO=INFO)
        record = Path(self.host.state.starts.path)
        start, _ = record.read_text().splitlines()
        # As a session that still runs, or whose launcher was killed
        record.write_text(start + "\n")
        # The transcript begins after the session was started
        now = time.time()
        self.write_transcript("3fa9c0de", prompts_at(now + 60, now + 120))
        trace = self.launch("--trace").stdout
        summary = "claude-proj under runc, memory 16g, processes 512, all CPUs"
        assert f"# sandbox     {summary}, network filtered\n" in trace
        assert re.search(
            r"sandbox  started     claude-proj under runc, image \S+\n", trace
        )
        assert re.search(r"sandbox  started     recorded: nothing\n", trace)
        assert trace.index("limits: memory 16g") < trace.index("prompt      hello")
        as_json = self.launch("--trace", "--json").stdout.splitlines()
        first = json.loads(as_json[1])
        assert (first["who"], first["what"]) == ("sandbox", "started")
        assert first["container"] == "claude-proj"
        assert (first["memory"], first["net_filter"]) == ("16g", True)
        # The header is of the whole session, whatever is chosen of it
        failed = self.launch("--trace", "--failed").stdout
        assert "# sandbox     claude-proj" in failed
        assert "sandbox  started" not in failed
        # Not one that started after the transcript ends
        self.write_transcript("3fa9c0de", prompts_at(now - 3600, now - 3540))
        assert "started" not in self.launch("--trace").stdout
        # Nor one that was over before it begins
        started.note_end(self.host, "claude-proj")
        self.write_transcript("3fa9c0de", prompts_at(now + 60, now + 120))
        assert "started" not in self.launch("--trace").stdout

    def test_a_start_is_followed_as_it_is_noted_and_of_its_session(self):
        mine = NewlyNoted(self.host, "claude-proj")
        others = NewlyNoted(self.host, "claude-other")
        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        said = started.note_start(self.host, "claude-proj", start)
        started.note_end(self.host, "claude-proj")
        (event,) = mine.poll()
        assert event.details == said.details
        assert event.what == "started"
        assert others.poll() + mine.poll() == []
        # In the header of a trace by what is made of the events. Up to a
        # thousandth of a second ahead: rounded, a note can be of the next
        rows, events = noted_events(self.host, 0, time.time() + 0.001)
        assert rows == []
        assert [found.details for found in events] == [said.details]

    def test_the_end_of_a_session_names_the_transcripts_written_first_first(self):
        mine = self.transcripts / "3fa9c0de-0000-4000-8000-000000000000.jsonl"
        line = json.dumps(prompts_at(time.time())[0])
        result = self.launch(
            session=f"mkdir -p '{self.transcripts}'; echo '{line}' >> '{mine}'"
        )
        assert result.status == 0, result.stderr
        _, end = self.noted()
        top = self.home / ".claude" / "projects"
        assert end["transcripts"] == [str(mine.relative_to(top))]
        assert end["written"] == 1
        [stay] = started.noted_stays(self.host)
        assert stay.container == "claude-proj"
        assert stay.over is not None
        assert (stay.written, stay.many) == ((str(mine.relative_to(top)),), 1)

    def test_what_an_end_names_is_none_of_a_session_not_over_or_noted_before(self):
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        record = started.start_record(self.host)
        # Over by a launcher of before ends were noted with what was written
        started.note_start(self.host, "claude-old", start)
        record.add(str(self.project), "claude-old", did=started.ENDED)
        started.note_start(self.host, "claude-proj", start)
        old, running = started.noted_stays(self.host)
        assert (old.over is not None, old.written) == (True, None)
        assert (running.over, running.written) == (None, None)
        # Its launcher noted it over all the same, which the one that
        # runs is not
        assert (old.ended, running.ended) == (True, False)
        started.note_end(self.host, "claude-proj", ["a/x.jsonl", "a/\x1by.jsonl"], 7)
        _, ended = started.noted_stays(self.host)
        assert (ended.written, ended.many) == (("a/x.jsonl", "a/y.jsonl"), 7)
        assert ended.ended

    def test_a_session_over_by_the_next_of_its_name_was_not_noted_over(self):
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        # Its launcher was killed: the next session took its name
        started.note_start(self.host, "claude-proj", start)
        started.note_start(self.host, "claude-proj", start)
        killed, running = started.noted_stays(self.host)
        assert (killed.over is not None, killed.ended) == (True, False)
        assert (running.over, running.ended) == (None, False)

    def test_an_end_that_cannot_be_noted_is_said_and_holds_up_nothing(self, capsys):
        start = started.Start.of(
            settings.Settings(), runtime.DOCKERS_OWN, "", [], ssh_agent=False
        )
        started.note_start(self.host, "claude-proj", start)
        record = Path(self.host.state.starts.path)
        record.chmod(0o400)
        self.cleanup.callback(record.chmod, 0o600)
        started.note_end(self.host, "claude-proj", ["a/x.jsonl"], 1)
        said = capsys.readouterr().err
        assert "the end of the session in claude-proj could not be noted" in said
        assert "a plain --trace may show another session than this one" in said
