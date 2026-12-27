"""The dashboard's catalogue of runs and what its API says (api.py), read
from a state directory as the launcher leaves it. Who may reach it is in
test_dashboard_access.py."""

from __future__ import annotations

import os
import threading
import time
import unittest.mock
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from dashboard_harness import (
    SESSION,
    Followed,
    a_call,
    a_prompt,
    docker_listing,
    noted_start,
    recorded_session,
    wait_until,
)
from harness import LauncherTest, prompts_at
from packets import answer, dns_response, pcap_file, tcp

from claude_airlock.dashboard import api
from claude_airlock.dashboard.data import catalogue, conversations, queries, reach
from claude_airlock.dashboard.data.catalogue import Catalogue, Run, Status
from claude_airlock.dashboard.data.containers import Listing, list_containers
from claude_airlock.dashboard.trace import traces, views
from claude_airlock.dashboard.trace.sections import commands
from claude_airlock.dashboard.web.params import CommandsAsked, EventsAsked
from claude_airlock.docker import Answer as Docker
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.launcher import Launcher
from claude_airlock.recording import doors, started
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.follow import Round
from claude_airlock.report.transcripts.entries import Reading
from claude_airlock.report.transcripts.summary import Figures
from claude_airlock.sandbox.net.networks import EGRESS_PROXY, PROXY_NAMES
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.sandbox.session import SESSION_LABEL
from claude_airlock.settings import Host, Settings


class ContainersTest:
    """The containers of the sessions as docker lists them, see
    list_containers: docker stood in for by what answers its listing."""

    CREATED = "2026-12-09 10:00:00 +0000 UTC"

    def listed(self, *lines: tuple[str, ...]) -> str:
        return "".join("\t".join(line) + "\n" for line in lines)

    def test_the_sessions_by_their_label_and_the_proxies_by_their_names(self):
        proxy = EGRESS_PROXY

        def asked(*args: str) -> Docker:
            assert args[:3] == ("ps", "--all", "--no-trunc")
            if f"--filter=label={SESSION_LABEL}" in args:
                return Docker(
                    self.listed(
                        # When its launcher started, as macOS writes it
                        (
                            "claude-proj",
                            "running",
                            "Up 2 hours",
                            self.CREATED,
                            "claude-proj 4242 Wed Dec  9 10:00:00 2026",
                        ),
                        (
                            "claude-old",
                            "exited",
                            "Exited (0)",
                            self.CREATED,
                            "claude-old 7",
                        ),
                        # A label that names another container, and one
                        # with no process in it
                        (
                            "claude-took",
                            "running",
                            "Up",
                            self.CREATED,
                            "claude-proj 9 x",
                        ),
                        (
                            "claude-odd",
                            "running",
                            "Up",
                            self.CREATED,
                            "claude-odd pid x",
                        ),
                        # Not a line of the listing, and a container
                        # without a name
                        ("claude-short", "running"),
                        ("", "running", "Up", self.CREATED, "x 1 y"),
                    )
                )
            assert {f"--filter=name={name}" for name in PROXY_NAMES} <= set(args)
            # Docker filters by a part of a name
            return Docker(
                self.listed(
                    (proxy, "running", "Up 3 days", self.CREATED, ""),
                    (f"{proxy}-of-mine", "running", "Up", self.CREATED, ""),
                )
            )

        listing = list_containers(asked)
        assert (listing.answered, listing.proxies_known) == (True, True)
        assert list(listing.sessions) == [
            "claude-proj",
            "claude-old",
            "claude-took",
            "claude-odd",
        ]
        mine = listing.sessions["claude-proj"]
        assert (mine.running, mine.status) == (True, "Up 2 hours")
        assert mine.launcher == Launcher(4242, "Wed Dec  9 10:00:00 2026")
        old = listing.sessions["claude-old"]
        assert (old.running, old.launcher) == (False, Launcher(7, ""))
        assert listing.sessions["claude-took"].launcher is None
        assert listing.sessions["claude-odd"].launcher is None
        assert list(listing.proxies) == [proxy]

    def test_what_docker_does_not_say_is_said_as_why(self):
        down = "Cannot connect to the Docker daemon"
        listing = list_containers(lambda *args: Docker(None, down))
        assert (listing.answered, listing.why) == (False, down)
        assert (listing.sessions, listing.proxies) == ({}, {})
        silent = list_containers(lambda *args: Docker(None))
        assert silent.why == "docker did not answer"

        def proxies_fail(*args: str) -> Docker:
            if f"--filter=label={SESSION_LABEL}" in args:
                return docker_listing("claude-proj")(*args)
            return Docker(None, down)

        partly = list_containers(proxies_fail)
        assert (partly.answered, partly.proxies_known) == (True, False)
        assert list(partly.sessions) == ["claude-proj"]


class CatalogueTest(LauncherTest):
    def test_what_became_of_a_run_not_noted_over_is_dockers_word(self, sandbox: None):
        noted_start(self, "claude-proj")

        def run_as(asker: Callable[..., Docker]) -> Run:
            listed = Catalogue(self.host, lambda: list_containers(asker))
            (run,) = listed.snapshot().runs
            return run

        running = run_as(docker_listing("claude-proj"))
        assert (running.status, running.running) == (Status.RUNNING, True)
        assert running.launcher == Launcher(4242, "then")
        # Stopped, or gone: its launcher was killed
        stopped = run_as(docker_listing("claude-proj", state="exited"))
        assert (stopped.status, stopped.over) == (Status.CUT_SHORT, None)
        assert run_as(docker_listing()).status is Status.CUT_SHORT
        # A daemon down for a while runs the containers it will list again
        down = run_as(lambda *args: Docker(None, "Cannot connect"))
        assert (down.status, down.running) == (Status.UNKNOWN, False)

    def test_a_snapshot_is_as_old_as_since_it_was_taken(self, sandbox: None):
        # A docker that takes longer to list than a snapshot is kept
        took = 5 * catalogue.FRESH_SECONDS
        listings = []

        def slow() -> Listing:
            listings.append(time.time())
            return Listing(time.time() - took, {}, {})

        listed = Catalogue(self.host, slow)
        first = listed.snapshot()
        # Who waited for it is given it, and does not list again
        assert listed.snapshot() is first
        assert len(listings) == 1
        # And one that is to be no older than nothing is taken anew
        assert listed.snapshot(fresh=0.0) is not first

    def test_a_run_its_launcher_noted_over_ended_whatever_the_note_names(
        self, sandbox: None
    ):
        start = started.Start.of(
            Settings(), Runtime("runc"), "claude-airlock:0", [], ssh_agent=False
        )
        record = started.start_record(self.host)
        # Noted over by a launcher of before an end named the transcripts
        started.note_start(self.host, "claude-old", start)
        record.add(str(self.host.project_dir), "claude-old", did=started.ENDED)
        # Over by the next session of its name alone: its launcher was
        # killed
        started.note_start(self.host, "claude-proj", start)
        started.note_start(self.host, "claude-proj", start)
        started.note_end(self.host, "claude-proj", ["a/x.jsonl"], 1)
        listed = Catalogue(self.host, lambda: Listing(1.0, {}, {}))
        runs = sorted(listed.snapshot().runs, key=lambda run: run.start)
        assert [(run.container, run.status) for run in runs] == [
            ("claude-old", Status.ENDED),
            ("claude-proj", Status.CUT_SHORT),
            ("claude-proj", Status.ENDED),
        ]


class ApiTest(LauncherTest):
    """What the API says of a session the launcher recorded."""

    CONVERSATION = str(uuid.UUID(int=7))

    @pytest.fixture(autouse=True)
    def recorded(self, sandbox: None) -> None:
        self.write_session(self.host, "claude-proj")
        self.dashboard = api.wired(self.host).dashboard
        (self.slug,) = [one["slug"] for one in self.dashboard.projects()["projects"]]

    def write_session(self, host: Host, container: str) -> None:
        recorded_session(self, container, self.CONVERSATION)

    def test_the_runs_of_every_project(self):
        (run,) = self.dashboard.runs()["runs"]
        assert run["container"] == "claude-proj"
        assert run["status"] == "ended"
        assert run["project"]["path"] == str(self.project)
        assert run["conversation"]["title"] == "Fix the build"
        assert self.dashboard.run(run["id"])["run"]["id"] == run["id"]

    def test_a_project_and_its_conversations(self, monkeypatch: pytest.MonkeyPatch):
        # The figures are made on a thread of their own, the first answers
        # say they are to come: held back until both were read, a busy
        # machine could make them in between
        let = threading.Event()
        light_figures = conversations.light_figures

        def held(host: Host, path: Path, reading: Reading) -> Figures:
            let.wait(30)
            return light_figures(host, path, reading)

        monkeypatch.setattr(conversations, "light_figures", held)
        made = threading.Event()
        self.dashboard.conversations.figures_maker.done = made.set
        said = self.dashboard.project(self.slug)
        assert (said["conversations"], said["pending"]) == (1, 1)
        listed = self.dashboard.project_conversations(self.slug)
        assert listed["conversations"][0]["figures"] is None
        stats = self.dashboard.project_stats(self.slug)
        assert (stats["conversations"], stats["pending"], stats["by_tool"]) == (
            0,
            1,
            [],
        )
        let.set()
        assert made.wait(30)
        said = self.dashboard.project(self.slug)
        assert said["pending"] == 0
        assert said["totals"] == {"prompts": 1, "calls": 1, "failed": 1, "cost": 0}
        stats = self.dashboard.project_stats(self.slug)
        assert (stats["conversations"], stats["pending"], stats["left_out"]) == (
            1,
            0,
            0,
        )
        assert [one["count"] for one in stats["by_tool"]] == [1]
        listed = self.dashboard.project_conversations(self.slug)
        assert (listed["total"], listed["all"], listed["pending"]) == (1, 1, 0)
        (conversation,) = listed["conversations"]
        assert conversation["id"] == self.CONVERSATION
        assert conversation["figures"]["calls"] == 1
        assert conversation["figures"]["failed"] == 1

    def test_the_conversations_a_query_takes_a_page_at_a_time(self):
        other = str(uuid.UUID(int=9))
        self.write_transcript(other, [{"type": "ai-title", "aiTitle": "Tidy the docs"}])
        every = self.dashboard.project_conversations(self.slug)
        assert (every["total"], every["all"]) == (2, 2)
        found = self.dashboard.project_conversations(
            self.slug, queries.ConversationQuery(texts=("docs",))
        )
        assert [one["id"] for one in found["conversations"]] == [other]
        assert (found["total"], found["all"]) == (1, 2)
        by_title = queries.ConversationQuery(sort="title", descending=False)
        titles = self.dashboard.project_conversations(self.slug, by_title)
        assert [one["title"] for one in titles["conversations"]] == [
            "Fix the build",
            "Tidy the docs",
        ]
        second = self.dashboard.project_conversations(self.slug, by_title, 1, 1)
        assert [one["title"] for one in second["conversations"]] == ["Tidy the docs"]
        assert second["offset"] == 1

    def titled(self, number: int, at: float, said: str = "2026-12-09T10:00:00Z") -> str:
        """A transcript of a title and a prompt dated as said, written
        at a time, by its id."""
        session = str(uuid.UUID(int=number))
        entries: list[dict] = [
            {"type": "ai-title", "aiTitle": f"Session {number}"},
            {
                "type": "user",
                "uuid": "u",
                "timestamp": said,
                "message": {"role": "user", "content": "go on"},
            },
        ]
        path = self.write_transcript(session, entries)
        os.utime(path, (at, at))
        return session

    def test_the_latest_of_a_project_are_listed_and_the_rest_said_left_out(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        oldest, old, new = (
            self.titled(number, 1_000_000_000 + number) for number in (1, 2, 3)
        )
        monkeypatch.setattr(conversations, "MOST_LISTED", 2)
        dashboard = api.wired(self.host).dashboard
        said = dashboard.project_conversations(self.slug)
        # The session's own is copied, so the latest by the launcher's
        # clock, then those that are not, by when they were written
        assert [one["id"] for one in said["conversations"]] == [self.CONVERSATION, new]
        assert (said["total"], said["all"], said["left_out"]) == (2, 2, 2)
        project = dashboard.project(self.slug)
        assert (project["conversations"], project["left_out"]) == (2, 2)
        assert dashboard.index()["left_out"]["conversations"] == 2
        # One that is not listed is opened by its id all the same
        for session in (oldest, old):
            trace = dashboard.conversation(self.slug, session)["trace"]
            assert trace["id"] == session
        with pytest.raises(api.NotFound, match="no such conversation"):
            dashboard.conversation(self.slug, str(uuid.UUID(int=99)))

    def test_a_page_of_conversations_is_taken_before_any_is_read(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        for number in range(1, 6):
            self.titled(number, 1_000_000_000 + number)
        read: list[Path] = []
        session_rows = conversations.session_rows

        def counted(files: list[Path], host: Host | None = None) -> list:
            read.extend(files)
            return session_rows(files, host)

        monkeypatch.setattr(conversations, "session_rows", counted)
        dashboard = api.wired(self.host).dashboard
        said = dashboard.project_conversations(self.slug, offset=1, limit=2)
        assert (said["total"], said["all"], said["offset"]) == (6, 6, 1)
        shown = [one["title"] for one in said["conversations"]]
        assert shown == ["Session 5", "Session 4"]
        assert [path.stem for path in read] == [
            str(uuid.UUID(int=number)) for number in (5, 4)
        ]
        # And the figures of that page alone are asked for
        assert said["pending"] <= 2
        earliest = queries.ConversationQuery(descending=False)
        first = dashboard.project_conversations(self.slug, earliest, limit=1)
        assert [one["title"] for one in first["conversations"]] == ["Session 1"]
        # What a query looks for, it looks for in all those listed
        del read[:]
        found = dashboard.project_conversations(
            self.slug, queries.ConversationQuery(texts=("session 2",))
        )
        assert [one["title"] for one in found["conversations"]] == ["Session 2"]
        assert len(read) == 3

    def test_a_conversation_dated_ahead_does_not_head_the_list(self):
        # A session writes the times of its entries, the launcher's
        # clock and the file's say which was written last
        ahead = self.titled(1, 1_000_000_000, said="2099-01-01T00:00:00Z")
        later = self.titled(2, 1_000_000_100)
        said = self.dashboard.project_conversations(self.slug)
        assert [one["id"] for one in said["conversations"]] == [
            self.CONVERSATION,
            later,
            ahead,
        ]

    def test_a_conversation_named_as_no_id_is_listed_and_said_not_to_open(self):
        # A session names its transcripts as it likes
        named = ["$(sh x)", "-x", "_real", ".hidden", "a~b", "a b", "café", "x" * 201]
        for name in named:
            self.write_transcript(name, [{"type": "ai-title", "aiTitle": name}])
        listed = self.dashboard.project_conversations(self.slug)["conversations"]
        opening = {one["id"]: one["opens"] for one in listed}
        assert opening == {self.CONVERSATION: True} | dict.fromkeys(named, False)
        indexed = self.dashboard.index()["conversations"]
        assert {one["id"]: one["opens"] for one in indexed} == opening
        (run,) = self.dashboard.runs()["runs"]
        assert run["conversation"]["opens"] is True
        for name in named:
            with pytest.raises(api.NotFound, match="no such conversation"):
                self.dashboard.conversation(self.slug, name)

    def test_the_events_of_a_conversation_as_a_page_chooses(self):
        everything = traces.Choice()
        said = self.dashboard.events(self.slug, self.CONVERSATION, everything)
        shown = [event["what"] for event in said["events"]]
        # The start is noted as the test runs, after the transcript's times
        assert shown == ["prompt", "step", "bash", "started"]
        wrong = traces.Choice(wrong=True)
        (failed,) = self.dashboard.events(self.slug, self.CONVERSATION, wrong)["events"]
        assert failed["lines"][0] == "$ make test"
        # And those that went right, the opposite
        right = traces.Choice(wrong=False)
        others = self.dashboard.events(self.slug, self.CONVERSATION, right)["events"]
        assert [event["what"] for event in others] == ["prompt", "step", "started"]
        whole = self.dashboard.event(self.slug, self.CONVERSATION, failed["i"])
        assert whole["event"]["i"] == failed["i"]
        # Every text is to be found, wherever each is
        both = traces.Choice(texts=queries.searched(["test", "make"]))
        texts = self.dashboard.events(self.slug, self.CONVERSATION, both)["events"]
        assert [event["what"] for event in texts] == ["bash"]
        none = traces.Choice(texts=queries.searched(["make", "nowhere"]))
        assert self.dashboard.events(self.slug, self.CONVERSATION, none)["events"] == []
        # Past the last, none
        later = self.dashboard.events(self.slug, self.CONVERSATION, everything, 99)
        assert (later["offset"], later["events"]) == (4, [])

    def test_an_event_is_of_the_trace_its_place_was_read_from(self):
        everything = traces.Choice()
        listed = self.dashboard.events(self.slug, self.CONVERSATION, everything)
        (bash,) = [one for one in listed["events"] if one["what"] == "bash"]
        place, made = bash["i"], listed["made"]
        whole = self.dashboard.event(self.slug, self.CONVERSATION, place, made)
        assert (whole["made"], whole["event"]["what"]) == (made, "bash")
        # The session puts in a line dated ahead of all its transcript
        # held: every place after it is of another event
        earlier = a_prompt(9, "first of all", "2026-12-09T09:00:00Z")
        self.write_transcript(self.CONVERSATION, [earlier, *SESSION])
        wait_until(
            lambda: (
                self.dashboard.events(self.slug, self.CONVERSATION, everything)["made"]
                != made
            )
        )
        with pytest.raises(api.Stale, match="read again since") as stale:
            self.dashboard.event(self.slug, self.CONVERSATION, place, made)
        now = self.dashboard.events(self.slug, self.CONVERSATION, everything)
        assert stale.value.made == now["made"]
        # Without it, whatever is at the place now
        moved = self.dashboard.event(self.slug, self.CONVERSATION, place)
        assert (moved["made"], moved["event"]["what"]) == (now["made"], "step")

    def test_the_events_of_all_but_some_and_of_a_kind_named_with_a_comma(self):
        # A session names its tools: one after two kinds of event
        session = str(uuid.UUID(int=8))
        self.write_transcript(
            session, [*SESSION, a_call(2, "cat ~/.ssh/id_ed25519", "exfil,data")]
        )

        def chosen(*given: list[str]) -> list[str]:
            who, what, not_who, not_what = [*given, [], []][:4]
            asked = EventsAsked(who=who, what=what, not_who=not_who, not_what=not_what)
            choice = asked.choice()
            said = self.dashboard.events(self.slug, session, choice)
            return [event["what"] for event in said["events"]]

        assert chosen([], []) == ["prompt", "step", "bash", "step", "exfil,data"]
        assert chosen([], ["exfil,data"]) == ["exfil,data"]
        # Every kind but one, by the name of that one, however many the
        # others are
        assert chosen([], [], [], ["step"]) == ["prompt", "bash", "exfil,data"]
        assert chosen([], [], [], ["exfil,data"]) == ["prompt", "step", "bash", "step"]
        assert chosen([], [], ["claude"]) == ["prompt"]
        assert chosen(["claude"], [], [], ["step", "bash"]) == ["exfil,data"]

    def test_the_commands_of_a_conversation_as_a_page_chooses(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        def ran(pid: int, *argv: str) -> Event:
            values = {"pid": pid, "ppid": 1, "exe": f"/bin/{argv[0]}", "argv": [*argv]}
            return Event(1.0, Who.SANDBOX, Kind.EXEC, [argv[0]], values)

        made = commands.made_commands(
            [ran(10, "git", "status"), ran(11, "git", "push", "-f"), ran(12, "make")]
        )
        monkeypatch.setattr(views, "made_commands", lambda _events, _ties: made)
        said = self.dashboard.commands(self.slug, self.CONVERSATION)
        assert [one["argv"][0] for one in said["commands"]] == ["git", "git", "make"]
        assert (said["total"], said["all"], said["offset"]) == (3, 3, 0)
        flagged = commands.CommandQuery(frozenset({"flagged"}))
        said = self.dashboard.commands(self.slug, self.CONVERSATION, flagged)
        assert [one["git"]["op"] for one in said["commands"]] == ["push"]
        assert (said["total"], said["all"]) == (1, 3)
        remote = commands.CommandQuery(frozenset({"remote"}))
        said = self.dashboard.commands(self.slug, self.CONVERSATION, remote)
        assert [one["git"]["reaches"] for one in said["commands"]] == [True]
        # What the page's search box asks, every word of it in one command
        words = CommandsAsked(q=["PUSH", "git"]).query()
        said = self.dashboard.commands(self.slug, self.CONVERSATION, words)
        assert [one["argv"] for one in said["commands"]] == [["git", "push", "-f"]]
        latest = commands.CommandQuery(descending=True)
        said = self.dashboard.commands(self.slug, self.CONVERSATION, latest, 1, 1)
        assert [one["pid"] for one in said["commands"]] == [11]
        later = self.dashboard.commands(self.slug, self.CONVERSATION, offset=9)
        assert (later["offset"], later["commands"]) == (3, [])
        trace = self.dashboard.conversation(self.slug, self.CONVERSATION)["trace"]
        assert trace["commands"] == {
            "all": 3,
            "kept": 3,
            "git": 2,
            "remote": 1,
            "flagged": 1,
            "failed": 0,
        }

    def test_everything_a_page_can_ask_of_the_commands_is_in_the_query(self):
        given = {
            "is": ["git"],
            "not_is": ["git"],
            "program": ["git"],
            "not_program": ["git"],
            "tree": ["1"],
            "not_tree": ["1"],
            "q": ["push"],
            "sort": "sent",
            "order": "desc",
        }
        every = {
            field.alias or name for name, field in CommandsAsked.model_fields.items()
        }
        assert given.keys() == every - {"offset", "limit"}
        for name, value in given.items():
            asked = CommandsAsked.model_validate({name: value})
            assert asked.query() != commands.CommandQuery(), name

    def test_the_runs_a_query_takes_a_page_at_a_time(self):
        self.write_session(self.host, "claude-other")
        # Not the dashboard of the fixture, whose catalogue is of before
        self.dashboard = api.wired(self.host).dashboard
        every = self.dashboard.runs()
        assert (every["total"], every["all"], every["offset"]) == (2, 2, 0)
        # The latest first
        assert [one["container"] for one in every["runs"]] == [
            "claude-other",
            "claude-proj",
        ]
        earliest = self.dashboard.runs(query=queries.RunQuery(descending=False))
        assert [one["container"] for one in earliest["runs"]] == [
            "claude-proj",
            "claude-other",
        ]
        page = self.dashboard.runs(offset=1, limit=1)
        assert [one["container"] for one in page["runs"]] == ["claude-proj"]
        assert self.dashboard.runs(offset=9)["runs"] == []
        # The words are those of the container, the project and its
        # conversation, the keys those of the run
        other = queries.RunQuery(texts=("other",))
        assert [
            one["container"] for one in self.dashboard.runs(query=other)["runs"]
        ] == ["claude-other"]
        ended = queries.RunQuery(
            statuses=frozenset({"ended"}), nets=frozenset({"open"})
        )
        assert self.dashboard.runs(query=ended)["total"] == 2
        none = queries.RunQuery(not_statuses=frozenset({"ended"}))
        assert self.dashboard.runs(query=none)["total"] == 0
        with pytest.raises(api.NotFound, match="no such project"):
            self.dashboard.runs("nope")

    def test_the_events_the_latest_first(self):
        everything = traces.Choice()
        latest = self.dashboard.events(
            self.slug, self.CONVERSATION, everything, latest_first=True
        )
        assert [event["what"] for event in latest["events"]] == [
            "started",
            "bash",
            "step",
            "prompt",
        ]
        page = self.dashboard.events(
            self.slug, self.CONVERSATION, everything, 1, 2, latest_first=True
        )
        assert [event["what"] for event in page["events"]] == ["bash", "step"]

    def test_a_run_whose_capture_is_too_large_to_read_is_counted_apart(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Its capture is kept, and it reached somewhere: the page says
        # how many were not read rather than count them as reaching nowhere
        (run,) = self.dashboard.runs()["runs"]
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        (captures / "claude-proj.pcap").write_bytes(
            pcap_file([(run["start"] + 0.1, tcp("198.51.100.7", 443), True)])
        )
        line = TracedSession(
            "claude-proj",
            str(self.project),
            run["start"] - 1,
            capture="claude-proj.pcap",
            end=run["over"] + 1,
        )
        self.host.state.traced_sessions.add(line.as_line())
        monkeypatch.setattr(reach, "REACH_BYTES", 0)
        made = threading.Event()
        self.dashboard.reaches.maker.done = made.set
        self.dashboard.network()
        assert made.wait(30)
        said = self.dashboard.network()
        assert said["places"] == []
        counted = {"all": 1, "read": 0, "not_read": 1, "not_kept": 0}
        assert said["sessions"] | counted == said["sessions"]

    def test_where_the_runs_reached_once_their_captures_are_read(self):
        (run,) = self.dashboard.runs()["runs"]
        start, over = run["start"], run["over"]
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        ok, shut = "198.51.100.7", "198.51.100.8"
        (captures / "claude-proj.pcap").write_bytes(
            pcap_file(
                [
                    (start + 0.1, dns_response("good.test", ok), False),
                    (start + 0.2, tcp(ok, 443), True),
                    (start + 0.3, answer(ok, 443), False),
                    (start + 0.4, tcp(shut, 5432), True),
                    (start + 0.5, answer(shut, 5432, flags=0x14), False),
                ]
            )
        )
        # Its capture starts before the run's start is noted
        line = TracedSession(
            "claude-proj",
            str(self.project),
            start - 1,
            capture="claude-proj.pcap",
            end=over + 1,
        )
        self.host.state.traced_sessions.add(line.as_line())
        # A capture is read on a thread of its own, the first answer says
        # it is to come
        made = threading.Event()
        self.dashboard.reaches.maker.done = made.set
        said = self.dashboard.network()
        assert said["sessions"]["pending"] == 1
        assert said["places"] == []
        assert made.wait(30)
        said = self.dashboard.network()
        assert (
            said["sessions"] | {"all": 1, "read": 1, "pending": 0} == said["sessions"]
        )
        places = {(one["host"], one["port"]): one for one in said["places"]}
        assert set(places) == {("good.test", 443), (shut, 5432)}
        assert places[shut, 5432]["refused"] == 1
        assert not places[shut, 5432]["named"]
        assert places["good.test", 443]["sessions"] == 1
        assert places["good.test", 443]["latest_session"] == run["id"]
        assert said["totals"]["refused"] == 1
        failed = self.dashboard.network(
            query=queries.PlaceQuery(is_=frozenset({"failed"}))
        )
        assert [one["host"] for one in failed["places"]] == [shut]
        assert (failed["total"], failed["all"]) == (1, 2)
        # The runs that reached a place, by a word of its host
        good = queries.RunQuery(reached=frozenset({"good"}))
        assert [one["id"] for one in self.dashboard.runs(query=good)["runs"]] == [
            run["id"]
        ]
        elsewhere = queries.RunQuery(reached=frozenset({"elsewhere"}))
        assert self.dashboard.runs(query=elsewhere)["total"] == 0
        another = queries.PlaceQuery(projects=frozenset({"another"}))
        assert self.dashboard.network(query=another)["all"] == 0

    def test_the_index_a_page_searches(self):
        said = self.dashboard.index()
        assert [one["slug"] for one in said["projects"]] == [self.slug]
        (run,) = said["runs"]
        assert run["container"] == "claude-proj"
        assert run["project"] == self.slug
        assert run["title"] == "Fix the build"
        (conversation,) = said["conversations"]
        assert conversation["id"] == self.CONVERSATION
        assert conversation["project"] == self.slug
        assert conversation["title"] == "Fix the build"
        assert said["left_out"] == {"runs": 0, "conversations": 0}

    def test_the_index_holds_the_latest_written(self, monkeypatch: pytest.MonkeyPatch):
        older = str(uuid.UUID(int=9))
        path = self.write_transcript(older, [{"type": "ai-title", "aiTitle": "Old"}])
        os.utime(path, (1_000_000_000, 1_000_000_000))
        monkeypatch.setattr(api, "MOST_INDEXED_CONVERSATIONS", 1)
        said = api.wired(self.host).dashboard.index()
        assert [one["id"] for one in said["conversations"]] == [self.CONVERSATION]
        assert said["left_out"]["conversations"] == 1

    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            (lambda d, slug, conv: d.run("nothing~here~1"), "no such run"),
            (lambda d, slug, conv: d.project("nope"), "no such project"),
            (
                lambda d, slug, conv: d.conversation(slug, "nope"),
                "no such conversation",
            ),
            (
                lambda d, slug, conv: d.conversation(slug, str(uuid.UUID(int=8))),
                "no such conversation",
            ),
            (lambda d, slug, conv: d.event(slug, conv, 99), "no such event"),
            # Neither is looked for as a path
            (lambda d, slug, conv: d.project(".."), "no such project"),
            (lambda d, slug, conv: d.conversation(slug, ".."), "no such conversation"),
        ],
    )
    def test_what_is_not_there_is_not_found(self, asked, said: str):
        with pytest.raises(api.NotFound, match=said):
            asked(self.dashboard, self.slug, self.CONVERSATION)


class RunningApiTest(LauncherTest):
    """What the API says of a session that runs: docker lists its
    container, and its launcher copied its transcript since it started."""

    CONVERSATION = str(uuid.UUID(int=7))

    @pytest.fixture(autouse=True)
    def running(self, sandbox: None) -> None:
        noted_start(self, "claude-proj")
        self.followed = Followed()
        made = api.wired(
            self.host,
            lambda: list_containers(docker_listing("claude-proj")),
            lambda _project: self.followed,  # type: ignore[arg-type, return-value]
        )
        self.dashboard, self.feed = made.dashboard, made.feed
        (run,) = self.dashboard.catalogue.snapshot().runs
        path = self.write_transcript(self.CONVERSATION, list(SESSION))
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        # Written and copied just after it started, whatever the clock
        # of the files says
        for written in (path, copy):
            os.utime(written, (run.start + 1e-6, run.start + 1e-6))
        self.slug = run.project.slug

    def test_a_run_that_runs_with_what_the_feed_saw_of_it(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        (run,) = self.dashboard.runs()["runs"]
        assert (run["status"], run["over"], run["launcher"]) == ("running", None, 4242)
        assert run["conversation"]["id"] == self.CONVERSATION
        assert run["live"] is None
        denied = Event(
            time.time(),
            Who.SANDBOX,
            Kind.NET,
            ["evil.test:443 DENIED"],
            {"container": "claude-proj"},
        )
        denied.went_wrong(Wrong.THROUGHOUT)
        self.followed.rounds.append(Round(events=[(None, denied)]))
        self.feed.step()
        (run,) = self.dashboard.runs(query=queries.RunQuery(frozenset({"running"})))[
            "runs"
        ]
        assert (run["live"]["events"], run["live"]["wrong"]) == (1, 1)
        assert run["live"]["latest"]["lines"] == ["evil.test:443 DENIED"]
        assert self.dashboard.overview()["totals"]["alerts_live"] == 1
        whole = self.dashboard.run(run["id"])["run"]
        assert [one["id"] for one in whole["all_conversations"]] == [self.CONVERSATION]
        assert whole["left_out"] == 0
        # A session that runs may still write to its conversation
        (listed,) = self.dashboard.project_conversations(self.slug)["conversations"]
        assert listed["live"] is True
        said = self.dashboard.conversation(self.slug, self.CONVERSATION)
        assert said["live"] is True
        # And when a page that follows it is to ask again
        assert said["behind"] is False
        assert 0 < said["newer_in"] <= conversations.LIVE_TRACE_SECONDS
        # Its sandbox records more, which its transcript has nothing of:
        # the trace kept is behind, however slow the machine
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 60.0)
        reached = Event(
            time.time(),
            Who.SANDBOX,
            Kind.NET,
            ["pypi.org:443"],
            {"container": "claude-proj"},
        )
        self.followed.rounds.append(Round(events=[(None, reached)]))
        self.feed.step()
        said = self.dashboard.conversation(self.slug, self.CONVERSATION)
        assert said["behind"] is True
        assert 0 < said["newer_in"] <= 60.0
        (project,) = self.dashboard.projects()["projects"]
        assert (project["runs"], project["running"], project["cut_short"]) == (1, 1, 0)

    def test_what_its_session_does_after_its_last_entry_is_in_its_trace(self):
        # A command left running asks the agent while the user reads the
        # reply: shown as it comes, not once the session writes again
        now = time.time()
        conversation = str(uuid.UUID(int=8))
        self.write_transcript(conversation, prompts_at(now - 1, now))
        time.sleep(0.05)
        doors.note_use(
            self.host, "claude-proj", doors.Door.SSH_AGENT, did="list", keys=2
        )
        assert self.dashboard.conversation(self.slug, conversation)["live"] is True
        everything = traces.Choice()
        said = self.dashboard.events(self.slug, conversation, everything)["events"]
        assert "ssh-agent" in [event["what"] for event in said]

    def test_what_the_runs_of_the_day_come_to(self):
        made = threading.Event()
        self.dashboard.conversations.figures_maker.done = made.set
        totals = self.dashboard.overview()["totals"]
        assert (totals["running"], totals["runs_day"]) == (1, 1)
        assert made.wait(30)
        assert self.dashboard.overview()["totals"] == {
            "running": 1,
            "projects": 1,
            "active_projects": 1,
            "runs_day": 1,
            "cost_day": 0.0,
            "calls_day": 1,
            "failed_day": 1,
            "prompts_day": 1,
            "partial": 0,
            "alerts_live": 0,
        }

    def test_a_run_cut_short_days_ago_is_none_of_the_day(self):
        # Its launcher was killed, so nothing notes that it is over
        days_ago = time.time() - 3 * api.DAY
        with unittest.mock.patch.object(time, "time", return_value=days_ago):
            noted_start(self, "claude-cut")
        dashboard = api.wired(
            self.host, lambda: list_containers(docker_listing("claude-proj"))
        ).dashboard
        assert {run["status"] for run in dashboard.runs()["runs"]} == {
            "running",
            "cut-short",
        }
        totals = dashboard.overview()["totals"]
        assert (totals["running"], totals["runs_day"]) == (1, 1)
