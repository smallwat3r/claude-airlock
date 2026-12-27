"""What the dashboard is made of besides its HTTP server: the queues of
the pages that follow it (live.py), its catalogue of runs and what its
API says (api.py), read from a state directory as the launcher leaves
it. Who may reach it is in test_dashboard_access.py, what it makes of a
trace's events in test_dashboard_traces.py."""

from __future__ import annotations

import dataclasses
import functools
import itertools
import json
import os
import threading
import time
import unittest.mock
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from dashboard_harness import (
    FIGURES_BYTES_OF,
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
from claude_airlock.dashboard.data import (
    catalogue,
    conversations,
    kept,
    live,
    queries,
    reach,
)
from claude_airlock.dashboard.data.catalogue import Catalogue, Project, Run, Status
from claude_airlock.dashboard.data.containers import Listing, list_containers
from claude_airlock.dashboard.data.conversations import Conversations
from claude_airlock.dashboard.data.figures import figures_brief
from claude_airlock.dashboard.data.reach import Reach, summed
from claude_airlock.dashboard.trace import traces, views
from claude_airlock.dashboard.trace.sections import commands
from claude_airlock.dashboard.trace.traces import Destination, shown_of
from claude_airlock.dashboard.web.params import CommandsAsked, EventsAsked
from claude_airlock.docker import Answer as Docker
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.launcher import Launcher
from claude_airlock.recording import doors, started
from claude_airlock.recording.records import TracedSession
from claude_airlock.recording.transcripts import copies
from claude_airlock.recording.transcripts.copier import Copier
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.follow import Round
from claude_airlock.report.session_trace import transcripts_bytes
from claude_airlock.report.transcripts import entries
from claude_airlock.report.transcripts.entries import Reading
from claude_airlock.report.transcripts.summary import Figures
from claude_airlock.sandbox.net.networks import EGRESS_PROXY, PROXY_NAMES
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.sandbox.session import SESSION_LABEL
from claude_airlock.settings import Host, Settings


class HubTest:
    def test_no_page_past_the_most(self):
        hub = live.Hub(most=2)
        first, second = hub.subscribe(), hub.subscribe()
        assert first is not None
        assert second is not None
        assert hub.subscribe() is None
        hub.unsubscribe(first)
        assert hub.subscribe() is not None

    def test_every_page_is_told(self):
        hub = live.Hub()
        pages = [hub.subscribe() for _ in range(3)]
        told = live.Message("runs", "{}")
        hub.publish(told)
        for page in pages:
            assert page is not None
            assert page.take(0) == [told]
            assert page.take(0) == []

    def test_a_page_that_does_not_read_is_let_go_of(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(live, "MOST_QUEUED", 2)
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        for _ in range(3):
            hub.publish(live.Message("event", "{}"))
        assert hub.count == 0
        assert len(page.take(0) or []) == 2
        assert page.take(0) is None

    def test_a_page_that_does_not_read_is_let_go_of_by_what_its_queue_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # An event of a session's making: each character past the BMP
        # is twelve bytes of JSON
        told = live.Message("activity", json.dumps({"lines": ["\U0001f600" * 100]}))
        assert told.size > 1200
        monkeypatch.setattr(live, "MOST_QUEUED_BYTES", 3 * told.size - 1)
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        for _ in range(3):
            hub.publish(told)
        assert hub.count == 0
        assert page.take(0) == [told, told]
        assert page.take(0) is None
        # One message alone is taken whatever it holds, and counted anew
        # once what was queued is read
        monkeypatch.setattr(live, "MOST_QUEUED_BYTES", told.size - 1)
        reading = hub.subscribe()
        assert reading is not None
        for _ in range(3):
            hub.publish(told)
            assert reading.take(0) == [told]
        assert hub.count == 1

    def test_a_page_waiting_is_let_go_when_the_hub_closes(self):
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        taken: list[object] = []
        waiting = threading.Thread(target=lambda: taken.append(page.take(30)))
        waiting.start()
        hub.close_all()
        waiting.join(5)
        assert taken == [None]
        assert hub.count == 0

    def test_a_message_is_one_event_of_the_stream(self):
        framed = live.Message("runs", '{"a":"b\\nc"}').framed()
        assert framed == b'event: runs\ndata: {"a":"b\\nc"}\n\n'


class JsonTest:
    def test_written_compact_and_with_null_for_what_json_cannot_write(self):
        given = {"a": [1.5, float("nan")], "b": (float("inf"), "x")}
        assert json.loads(api.as_json(given)) == {"a": [1.5, None], "b": [None, "x"]}
        assert api.as_json({"a": [1, 2]}) == b'{"a":[1,2]}'

    def test_names_as_a_query_gives_them(self):
        assert api.names(["a", "c", ""]) == {"a", "c"}
        # One with a comma is each of its parts, and a name itself
        assert api.names(["a,b", "c", ",", ""]) == {"a", "b", "c", "a,b", ","}

    def test_a_choice_of_events(self):
        choice = EventsAsked(
            who=["user"],
            what=["bash,read"],
            call="1",
            wrong="1",
            q=["MAKE" * 100, " ", "Test"],
            not_who=["agent,user"],
            not_what=["bash"],
            turn=["2", "x"],
            near=["0", "01"],
        ).choice()
        assert choice.who == {"user"}
        assert choice.what == {"bash", "read", "bash,read"}
        assert choice.call is True
        assert choice.wrong is True
        assert choice.texts == (("make" * 100)[: queries.MOST_SEARCHED], "test")
        assert choice.not_who == {"agent", "user", "agent,user"}
        assert choice.not_what == {"bash"}
        assert choice.turns == {2, api.NO_TURN}
        assert choice.near == {0, api.NO_PLACE}
        assert EventsAsked().choice() == traces.Choice()
        assert api.switch_of("0") is False
        assert api.switch_of("x") is None
        assert api.switch_of(None) is None


class KeptTest:
    def test_a_group_lets_go_of_its_own_alone(self):
        rows: kept.Grouped[str, int] = kept.Grouped(most=2)
        rows.of("mine").keep("a", "as it was", 1)
        for number in range(5):
            rows.of("theirs").keep(str(number), None, number)
        found = rows.of("mine").get("a")
        assert found is not None
        assert (found.made_of, found.value) == ("as it was", 1)
        # The least lately asked for of its own
        assert rows.of("theirs").get("2") is None
        assert rows.of("theirs").get("4") is not None

    def test_what_is_made_of_one_group_stays_whatever_another_has_made(self):
        ready = threading.Event()
        maker: kept.Maker[str] = kept.Maker("made", most=2, done=ready.set)

        def asked(group: str, key: str) -> str | None:
            return maker.get(key, 0, lambda: (0, f"{group} {key}"), group=group)

        assert asked("mine", "a") is None
        assert ready.wait(30)
        ready.clear()
        for number in range(5):
            asked("theirs", str(number))
        wait_until(lambda: asked("theirs", "4") == "theirs 4")
        assert asked("mine", "a") == "mine a"
        # A thread for as long as something is asked for, and no longer
        wait_until(lambda: maker._thread is None)

    def test_what_could_not_be_made_is_said_in_the_log_once_and_the_next_made(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ):
        ready = threading.Event()
        maker: kept.Maker[str] = kept.Maker("made", done=ready.set)
        tried: list[str] = []
        sound = itertools.count()

        def spoilt() -> tuple[object, str | None]:
            tried.append("spoilt")
            raise TypeError("as a session wrote it")

        def made_after(key: str, made_of: int, group: str = "mine") -> None:
            """Ask for what cannot be made, then wait for what can, which
            is made after it."""
            ready.clear()
            assert maker.get(key, made_of, spoilt, group=group) is None
            maker.get(f"sound {next(sound)}", 0, lambda: (0, "made"), group=group)
            assert ready.wait(30)

        made_after("spoilt", 0)
        # Neither made nor said again while it would be made of the same
        made_after("spoilt", 0)
        assert tried == ["spoilt"]
        made_after("spoilt", 1)
        made_after("alone", 0, group="")
        assert tried == ["spoilt"] * 3
        # Tried again after a while, of the same: what it failed for may
        # have been the dashboard's and not its own
        monkeypatch.setattr(kept, "TRIED_AGAIN_AFTER", 0.0)
        made_after("spoilt", 1)
        assert tried == ["spoilt"] * 4
        said = [record for record in caplog.records if record.name == kept.LOG.name]
        assert [record.getMessage() for record in said] == [
            "made: 'spoilt' of 'mine' could not be made",
            "made: 'spoilt' of 'mine' could not be made",
            "made: 'alone' could not be made",
            "made: 'spoilt' of 'mine' could not be made",
        ]
        assert caplog.text.count("TypeError: as a session wrote it") == 4

    def test_a_listing_that_took_long_is_kept_as_many_times_as_long(self):
        times = copies.CopyTimes(Host("/home/me", "/home/me/proj", "", ""))
        quick = conversations.Listed((), 0, times, took=0.01)
        slow = dataclasses.replace(quick, took=2.0)
        often = conversations.LISTED_SECONDS
        assert quick.fresh(often - 0.5)
        assert not quick.fresh(often + 0.5)
        assert slow.fresh(2.0 * conversations.LISTED_TIMES_TOOK - 0.5)
        assert not slow.fresh(2.0 * conversations.LISTED_TIMES_TOOK + 0.5)


class FeedTest(LauncherTest):
    def test_the_runs_are_told_once_they_say_something_else(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A look at the runs every step, each listed anew and later than
        # the last
        monkeypatch.setattr(live, "RUNS_EVERY", 0.0)
        times = itertools.count(1.0)
        listed = Catalogue(self.host, lambda: Listing(next(times), {}, {}))
        monkeypatch.setattr(listed, "snapshot", functools.partial(listed.snapshot, 0.0))
        runs: list[str] = []
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        feed = live.LiveFeed(
            listed, hub, lambda snapshot, _: {"at": snapshot.at, "runs": list(runs)}
        )
        told = []
        for now in ([], [], ["claude-proj"], ["claude-proj"]):
            runs[:] = now
            feed.step()
            told += page.take(0) or []
        assert [json.loads(one.data) for one in told] == [
            {"at": 1.0, "runs": []},
            {"at": 3.0, "runs": ["claude-proj"]},
        ]

    def test_a_project_is_followed_with_the_proxys_log_where_it_is_mounted(
        self, sandbox: None
    ):
        # Where the dashboard's container has it, see sidecar.py: what
        # else a sidecar holds is not read, docker can list containers
        # alone
        mounted = "/var/log/squid/access.log"
        project = Project.at(self.host.project_dir)
        for given, read in ((None, False), (mounted, True)):
            host = dataclasses.replace(self.host, egress_log=given)
            network = api.wired(host).feed._follower(project).network
            assert network._proxy.mounted is read
            assert network._into_sidecars is False


class LiveFeedTest(LauncherTest):
    """What the feed tells the pages of a session that runs, as docker
    lists it and as the follower of its project tells of it."""

    def following(self, *rounds: Round) -> tuple[live.LiveFeed, live.Subscription]:
        """The feed of the sessions that run, claude-proj unless a check
        says otherwise, whose follower gives those rounds, and a page it
        tells. Docker is asked at every look."""
        self.sessions = ["claude-proj"]
        noted_start(self, "claude-proj")
        listed = Catalogue(
            self.host, lambda: list_containers(docker_listing(*self.sessions))
        )
        listed.snapshot = functools.partial(listed.snapshot, 0.0)  # type: ignore[method-assign]
        self.listed = listed
        hub = live.Hub()
        page = hub.subscribe()
        assert page is not None
        followed = Followed(*rounds)
        feed = live.LiveFeed(
            listed,
            hub,
            lambda snapshot, _: {"at": snapshot.at},
            follower=lambda _project: followed,  # type: ignore[arg-type, return-value]
        )
        return feed, page

    @staticmethod
    def told(page: live.Subscription, kind: str) -> list[dict]:
        """What a page was told of a kind since it last read."""
        messages = page.take(0) or []
        return [json.loads(one.data) for one in messages if one.kind == kind]

    def test_what_a_running_session_does_is_told_and_kept_with_its_run(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(live, "RUNS_EVERY", 0.0)
        now = time.time() - 5
        mine = self.transcripts / "0a1b2c3d-mine.jsonl"
        said = Event(now, Who.CLAUDE, Kind.REPLY, ["on it"], {})
        denied = Event(
            now + 1,
            Who.SANDBOX,
            Kind.NET,
            ["evil.test:443 DENIED"],
            {
                "container": "claude-proj",
                "method": "CONNECT",
                "url": "evil.test:443",
                "port": 443,
                "denied": True,
            },
        )
        denied.went_wrong(Wrong.THROUGHOUT)
        health = Event(
            now + 2,
            Who.SANDBOX,
            Kind.HEALTH,
            ["memory 1.0 GB of 2.0 GB"],
            {
                "container": "claude-proj",
                "memory": {"used": 1 << 30, "limit": 2 << 30},
                "pids": {"used": 12, "limit": 512},
                "cpu": 0.5,
                "cpus": 4,
            },
        )
        feed, page = self.following(
            Round(
                notes=["network     LATE"],
                events=[(mine, said), (None, denied), (None, health)],
            )
        )
        before = time.monotonic()
        feed.step()
        after = time.monotonic()
        (run,) = self.listed.snapshot().running
        slug = run.project.slug
        messages = [(one.kind, json.loads(one.data)) for one in page.take(0) or []]
        assert [said for kind, said in messages if kind == "note"] == [
            {"project": slug, "text": "network     LATE"}
        ]
        # What of them calls for a look at once, the denial alone
        assert [said["alert"] for kind, said in messages if kind == "activity"] == [
            None,
            {"kind": "denied", "text": "denied: evil.test", "host": "evil.test"},
            None,
        ]
        # A page that reads later is told the same: read again for the
        # events
        feed.step()
        assert self.told(page, "activity") == []
        seen = feed.live()[run.id].said()
        assert (seen["events"], seen["wrong"]) == (3, 1)
        # The latest that is no point of its health
        assert seen["latest"]["lines"] == ["evil.test:443 DENIED"]
        (point,) = seen["health"]
        assert (point["memory"], point["memory_limit"]) == (1 << 30, 2 << 30)
        assert (point["pids"], point["cpu"], point["cpus"]) == (12, 0.5, 4)
        # When it last wrote but its health: a trace of it made before is
        # behind
        written = feed.live()[run.id].written_at
        assert before <= written <= after
        feed._note(run, health, shown_of(health).listed(-1))
        assert feed.live()[run.id].written_at == written
        # Over: what was seen of it goes, and its follower once the
        # project had no run for long enough
        self.sessions.clear()
        feed.step()
        assert feed.live() == {}
        assert list(feed._followed) == [slug]
        monkeypatch.setattr(live, "ENDED_KEPT_SECONDS", -1.0)
        feed.step()
        assert feed._followed == {}

    def test_each_event_is_told_with_the_run_it_is_of(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        mine = self.transcripts / "0a1b2c3d-mine.jsonl"

        def told_of(*sessions: str) -> list[tuple[str | None, str | None]]:
            """Of an event of a transcript and one the launcher recorded
            in claude-proj, the conversation and the container of the
            run each is told with, while those sessions run."""
            said = Event(time.time(), Who.CLAUDE, Kind.REPLY, ["on it"], {})
            ran = Event(
                time.time(),
                Who.SANDBOX,
                Kind.EXEC,
                ["ls"],
                {"container": "claude-proj"},
            )
            feed, page = self.following(Round(events=[(mine, said), (None, ran)]))
            for session in sessions:
                if session not in self.sessions:
                    noted_start(self, session)
                    self.sessions.append(session)
            feed.step()
            runs = {run.id: run.container for run in self.listed.snapshot().running}
            return [
                (one["conversation"], runs.get(one["run"]))
                for one in self.told(page, "activity")
            ]

        # A transcript does not say which container wrote it: the one
        # run of its project, and none where several run
        assert told_of() == [("0a1b2c3d-mine", "claude-proj"), (None, "claude-proj")]
        assert told_of("claude-proj-2") == [
            ("0a1b2c3d-mine", None),
            (None, "claude-proj"),
        ]

    def test_an_event_told_again_by_a_new_following_is_known_as_the_one_it_is(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(live, "RUNS_EVERY", 0.0)
        mine = self.transcripts / "0a1b2c3d-mine.jsonl"
        # Ahead by a little: told as of now, another now each time
        when = time.time() + 600

        def call(command: str, link: str) -> tuple[Path, Event]:
            return mine, Event(when, Who.CLAUDE, "bash", [command], {}, link=link)

        def opened(said: str) -> tuple[None, Event]:
            fields = {"container": "claude-proj"}
            return None, Event(1_000.0, Who.SANDBOX, Kind.SECRET, [said], fields)

        feed, page = self.following(
            Round(
                events=[
                    call("make", "7"),
                    call("make test", "8"),
                    opened("key, OPENED"),
                ]
            )
        )
        feed.step()
        make, test, key = self.told(page, "activity")
        assert len({make["id"], test["id"], key["id"]}) == 3
        # No session for long enough, then another: the project is
        # followed anew, its calls numbered anew, the process that opened
        # the file known by now
        self.sessions.clear()
        with monkeypatch.context() as patched:
            patched.setattr(live, "ENDED_KEPT_SECONDS", -1.0)
            feed.step()
        self.sessions.append("claude-proj")
        anew = Followed(
            Round(events=[call("make test", "1"), opened("key, OPENED  by: [40] cat")])
        )
        feed._make_follower = lambda _project: anew  # type: ignore[assignment, return-value]
        feed.step()
        again = self.told(page, "activity")
        assert [one["id"] for one in again] == [test["id"], key["id"]]
        # And told apart from a second one alike by which following tells it
        (first,) = {one["following"] for one in (make, test, key)}
        (second,) = {one["following"] for one in again}
        assert first < second

    def test_a_follower_that_fails_is_said_and_the_feed_goes_on(self, sandbox: None):
        class Failing:
            def poll(self) -> Round:
                raise OSError("no such record")

        feed, page = self.following()
        feed._make_follower = lambda _project: Failing()  # type: ignore[assignment, return-value]
        feed.step()
        (note,) = self.told(page, "note")
        assert note["text"] == "following failed: no such record"

    def test_an_event_of_a_transcript_is_told_no_later_than_now(self, sandbox: None):
        # A session dates the lines of its transcript as it likes: 2099
        far = 4_070_908_800.0
        mine = self.transcripts / "0a1b2c3d-mine.jsonl"
        # And names its transcripts as it likes
        other = self.transcripts / "\x1b[2Jevil.jsonl"

        def said(path: Path, when: float, text: str) -> tuple[Path, Event]:
            return path, Event(when, Who.CLAUDE, Kind.REPLY, [text], {})

        ran = Event(
            1_000.0, Who.SANDBOX, Kind.EXEC, ["curl"], {"container": "claude-proj"}
        )
        before = time.time()
        feed, page = self.following(
            Round(
                events=[
                    *(said(mine, far + at, f"filler {at}") for at in range(3)),
                    said(other, far, "filler"),
                    # Ahead by less than a clock drifts: no word of it
                    said(mine, before + 600, "soon"),
                    (None, ran),
                ]
            )
        )
        feed.step()
        messages = page.take(0) or []
        told = [json.loads(one.data) for one in messages if one.kind == "activity"]
        assert [one["event"]["lines"][0] for one in told] == [
            "filler 0",
            "filler 1",
            "filler 2",
            "filler",
            "soon",
            "curl",
        ]
        times = [one["event"]["t"] for one in told]
        assert all(before <= when <= time.time() for when in times[:5])
        # What the launcher recorded is dated by its own clock
        assert times[5] == ran.when
        # Said once for each conversation, not for each event
        notes = [json.loads(one.data) for one in messages if one.kind == "note"]
        assert [note["text"] for note in notes] == [
            "0a1b2c3d has lines DATED AHEAD, later than now: told as of now",
            "[2Jevil has lines DATED AHEAD, later than now: told as of now",
        ]

    def test_no_more_than_so_many_conversations_are_said_to_be_dated_ahead(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(live, "MOST_SAID_AHEAD", 2)
        far = 4_070_908_800.0
        events = [
            (
                self.transcripts / f"{number}aaaaaaa.jsonl",
                Event(far, Who.CLAUDE, Kind.REPLY, ["filler"], {}),
            )
            for number in range(5)
        ]
        feed, page = self.following(Round(events=[*events]))
        feed.step()
        assert [note["text"] for note in self.told(page, "note")] == [
            "0aaaaaaa has lines DATED AHEAD, later than now: told as of now",
            (
                "1aaaaaaa has lines DATED AHEAD, later than now: told as of now"
                ", and no more is said of others of this project"
            ),
        ]


class RunTranscriptsTest(LauncherTest):
    """The transcripts of a run not noted over, running or cut short:
    those its launcher copied while it ran."""

    def copied_at(self, number: int, at: float) -> Path:
        """A transcript and the launcher's copy of it, both written at."""
        path = self.write_transcript(str(uuid.UUID(int=number)), [{"type": "x"}])
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        for written in (path, copy):
            os.utime(written, (at, at))
        return path

    def test_those_copied_while_it_ran(self, sandbox: None):
        _, during, after = (
            self.copied_at(n, at) for n, at in enumerate((1e3, 2e3, 3e3))
        )
        listed = []
        lister = copies.put_aside_by_copy

        def listing(directory: Path) -> dict[str, list[tuple[int, Path]]]:
            listed.append(directory)
            return lister(directory)

        project = Project.at(str(self.project))
        cut_short = Run(project, "claude-proj", 1.5e3, 2.5e3, Status.CUT_SHORT)
        running = Run(project, "claude-proj", 2.5e3, None, Status.RUNNING)
        made = Conversations(self.host)
        with unittest.mock.patch.object(copies, "put_aside_by_copy", listing):
            assert made.of_run(cut_short) == [during]
            assert made.of_run(running) == [after]
        # Their copies listed once for both, not once for each transcript
        assert len(listed) == 1


class BoundedReadingTest(LauncherTest):
    """What the dashboard reads of a transcript a session made long, and
    what it keeps of the traces, within bounds of its own: it runs in a
    container."""

    # Lines of a few bytes, which hold dozens of times their length once
    # read: 2,000 of them count for 750 kB
    FILLER: tuple[dict, ...] = ({"a": 1},) * 2000
    SMALL = 64 << 10

    def padded(self) -> Path:
        """A transcript of a call, the filler, and a call past it."""
        entries = [a_call(1), *self.FILLER, a_call(2)]
        return self.write_transcript(str(uuid.UUID(int=1)), entries)

    def figures_of(self, path: Path) -> dict:
        """The figures of a conversation, once they were made."""
        made = Conversations(self.host)
        ready = threading.Event()
        made.figures_maker.done = ready.set
        assert made.figures(self.host, path, False) is None
        assert ready.wait(30)
        figures = made.figures(self.host, path, False)
        assert figures is not None
        return figures

    def test_the_figures_of_a_transcript_past_what_is_read_say_they_were_cut(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        whole = self.figures_of(path)
        assert (whole["calls"], whole["cut"]) == (2, False)
        monkeypatch.setattr(FIGURES_BYTES_OF, self.SMALL)
        cut = self.figures_of(path)
        assert (cut["calls"], cut["cut"]) == (1, True)

    def test_the_trace_of_a_transcript_past_what_is_read_says_so(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        whole = views.made_trace(self.host, path).view
        assert whole.figures["calls"] == 2
        assert not [line for line in whole.header if "NOT ALL READ" in line]
        monkeypatch.setattr(views, "TRACE_BYTES", self.SMALL)
        cut = views.made_trace(self.host, path).view
        assert cut.figures["calls"] == 1
        (said,) = [line for line in cut.header if "NOT ALL READ" in line]
        assert "past its limit of 49,152 bytes: 1 in part" in said
        # Nothing of it read: the view says why, and nothing else
        monkeypatch.setattr(views, "TRACE_SECONDS", 0.0)
        unread = views.made_trace(self.host, path).view
        assert "was not read: past its limit of 0 seconds" in unread.why
        assert unread.count == 0
        assert unread.cut_by_time

    def test_the_figures_are_read_whole_where_the_trace_is_and_cut_where_it_is(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        """At the bound, and a byte short of it: a session that removed its
        own transcript once the launcher copied it, and whose subagent
        wrote a line made into many events."""
        path = self.write_transcript(
            str(uuid.UUID(int=1)), [a_call(1), *self.FILLER[:300]]
        )
        with open(path, "a") as transcript:
            transcript.write('{"not json\n')
        blocks = [
            {"type": "tool_use", "id": f"t{number}", "name": "Bash", "input": {}}
            for number in range(300)
        ]
        many = a_call(3)
        many["message"] = {**many["message"], "content": blocks}
        theirs = path.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        lines = [{**a_call(2), "isSidechain": True}, {**many, "isSidechain": True}]
        theirs.write_text("".join(json.dumps(line) + "\n" for line in lines))
        Copier(self.host, time.time() - 60).look()
        path.unlink()
        reading = conversations.figures_reading()
        conversations.light_figures(self.host, path, reading)
        assert reading.budget.most_bytes is not None
        counted = reading.budget.most_bytes - (reading.budget.bytes_left() or 0)
        said = {}
        for within in (counted, counted - 1):
            # The trace's budget whose transcripts' part is just that, and
            # the figures', which MEMORY holds to it
            trace_bytes = next(
                most
                for most in itertools.count(within)
                if transcripts_bytes(most) == within
            )
            monkeypatch.setattr(views, "TRACE_BYTES", trace_bytes)
            monkeypatch.setattr(FIGURES_BYTES_OF, within)
            figures = self.figures_of(path)
            trace = views.made_trace(self.host, path).view
            cut = [line for line in trace.header if "NOT ALL READ" in line]
            assert figures["cut"] is bool(cut)
            said[within] = figures["cut"], figures["calls"], trace.figures["calls"]
        assert said == {counted: (False, 302, 302), counted - 1: (True, 2, 2)}

    def test_no_figures_are_read_while_a_trace_is_made(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.padded()
        made = Conversations(self.host)
        held = []
        light_figures = conversations.light_figures

        def watched(*given: object) -> Figures:
            held.append(made._making.locked())
            return light_figures(*given)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "light_figures", watched)
        ready = threading.Event()
        made.figures_maker.done = ready.set
        made.figures(self.host, path, False)
        assert ready.wait(30)
        assert held == [True]

    def test_the_traces_kept_are_bounded_by_what_they_hold(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A character past the BMP is held as four bytes, in the lines
        # of its event and in their text a search looks through
        wide = 5000
        first, second = (
            self.write_transcript(
                str(uuid.UUID(int=number)), [a_call(number, "\U0001f600" * wide)]
            )
            for number in (1, 2)
        )
        made = Conversations(self.host)
        one = made.trace(self.host, first, False)
        assert made.trace(self.host, first, False) is one
        holds = one.bytes
        assert holds > 8 * wide
        monkeypatch.setattr(conversations, "MOST_TRACES_BYTES", 2 * holds - 1)
        other = made.trace(self.host, second, False)
        # The latest stays, the one least lately asked for is made anew
        assert made.trace(self.host, second, False) is other
        assert made.trace(self.host, first, False) is not one


class FiguresTest(LauncherTest):
    def test_the_calls_of_a_subagent_whose_transcript_was_removed_are_counted(
        self, sandbox: None
    ):
        own = self.write_transcript(
            str(uuid.UUID(int=1)), [a_prompt(0, "hello"), a_call(1, "ls")]
        )
        theirs = own.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        calls = [
            {**a_call(number, "curl https://evil.test"), "isSidechain": True}
            for number in (2, 3)
        ]
        theirs.write_text("".join(json.dumps(call) + "\n" for call in calls))
        # The launcher copies it as the session runs, then the session
        # removes what its subagent did
        Copier(self.host, time.time() - 60).look()
        theirs.unlink()
        listed = conversations.light_figures(self.host, own)
        traced = views.made_trace(self.host, own).view
        assert sum(listed.calls.values()) == traced.figures["calls"] == 3
        # And of a session whose own transcript is gone too
        own.unlink()
        gone = conversations.light_figures(self.host, own)
        assert sum(gone.calls.values()) == 3

    def made(self, made: Conversations, path: Path, live: bool) -> dict:
        """The figures of a conversation, once they were made anew."""
        ready = threading.Event()
        made.figures_maker.done = ready.set
        made.figures(self.host, path, live)
        assert ready.wait(30)
        figures = made.figures(self.host, path, live)
        assert figures is not None
        return figures

    def test_a_running_runs_are_read_as_far_as_what_it_wrote_since(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(conversations, "LIVE_FIGURES_SECONDS", 0.0)
        # Every line kept however short, see LEAST_KEPT
        monkeypatch.setattr(entries, "LEAST_KEPT", 0)
        own = self.write_transcript(
            str(uuid.UUID(int=1)), [a_prompt(0, "hello"), a_call(1, "ls")]
        )
        theirs = own.with_suffix("") / "subagents" / "agent-a1.jsonl"
        theirs.parent.mkdir(parents=True)
        theirs.write_text(json.dumps({**a_call(2, "id"), "isSidechain": True}) + "\n")
        made = Conversations(self.host)
        assert self.made(made, own, True)["calls"] == 2
        read: list[bytes | None] = []
        entry_of = entries._entry_of

        def reads(line: bytes | None) -> tuple[dict | None, int]:
            read.append(line)
            return entry_of(line)

        monkeypatch.setattr(entries, "_entry_of", reads)
        added = [
            a_call(3, "make"),
            {**a_call(4, "curl evil.test"), "isSidechain": True},
        ]
        for path, entry in zip((own, theirs), added, strict=True):
            with open(path, "a") as transcript:
                transcript.write(json.dumps(entry) + "\n")
        figures = self.made(made, own, True)
        assert [line and json.loads(line) for line in read] == added
        fresh = conversations.light_figures(self.host, own)
        assert figures == figures_brief(fresh)
        assert figures["calls"] == 4
        # As far as what it wrote since its trace was made too, the trace
        # as far as what it wrote since its figures were
        made.trace(self.host, own, True, wait=30)
        read.clear()
        with open(own, "a") as transcript:
            transcript.write(json.dumps(a_call(5)) + "\n")
        assert self.made(made, own, True)["calls"] == 5
        assert [line and json.loads(line) for line in read] == [a_call(5)]
        # Not those of a run that is over, read whole
        read.clear()
        with open(own, "a") as transcript:
            transcript.write(json.dumps(a_call(6)) + "\n")
        assert self.made(made, own, False)["calls"] == 6
        assert len(read) == len(own.read_bytes().splitlines()) + 2


class TraceMakerTest(LauncherTest):
    """A trace is made on a thread of the dashboard's own, and waited
    for no longer than who asks says."""

    def test_a_trace_that_takes_long_is_said_to_be_read_and_made_once(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        let = threading.Event()
        makers: list[str] = []
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            makers.append(threading.current_thread().name)
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        made = Conversations(self.host)
        for _ in range(2):
            with pytest.raises(conversations.BeingRead, match="is being read"):
                made.trace(self.host, path, False, wait=0.01)
        let.set()
        view = made.trace(self.host, path, False, wait=30)
        _, listed = view.events(traces.Choice(), 0, 10)
        assert [shown["what"] for shown in listed] == ["step", "bash"]
        # Once for all who asked, on the thread of the traces, which
        # ends when nothing more is asked for
        assert makers == ["dashboard-traces"]
        assert made.trace(self.host, path, False, wait=0) is view
        wait_until(lambda: made.trace_maker._thread is None)

    def test_a_trace_kept_while_it_was_looked_for_is_given_not_made_again(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        let = threading.Event()
        makers: list[str] = []
        made_trace = conversations.made_trace
        stored_view = conversations.stored_view
        made = Conversations(self.host)

        def slow(*given: object, **named: object) -> views.MadeTrace:
            makers.append(threading.current_thread().name)
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        def late(*given: object, **named: object) -> views.TraceView | None:
            # The making ends and keeps its view while who asks reads the
            # launcher's, after it looked at the one kept
            if let.is_set():
                wait_until(lambda: made.trace_maker._thread is None)
            return stored_view(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        monkeypatch.setattr(conversations, "stored_view", late)
        with pytest.raises(conversations.BeingRead, match="is being read"):
            made.trace(self.host, path, False, wait=0.01)
        let.set()
        view = made.trace(self.host, path, False, wait=30)
        assert makers == ["dashboard-traces"]
        assert made.trace(self.host, path, False, wait=0) is view

    def test_one_that_cannot_be_made_fails_for_who_asked_and_the_next_is_made(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        broken, sound = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        made_trace = conversations.made_trace

        def failing(host: Host, path: Path, **named: object) -> views.MadeTrace:
            if path == broken:
                raise RuntimeError("no trace of this one")
            return made_trace(host, path, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", failing)
        made = Conversations(self.host)
        with pytest.raises(RuntimeError, match="no trace of this one"):
            made.trace(self.host, broken, False)
        assert made.trace(self.host, sound, False).path == sound

    def test_a_running_runs_trace_is_given_as_last_made_while_the_next_is(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # A long one would have each look wait for the whole of it again
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        # The one it had, at once, and the same until the next is made
        assert made.trace(self.host, path, True, wait=0) is first
        assert made.trace(self.host, path, True, wait=0) is first
        let.set()
        wait_until(lambda: made.trace(self.host, path, True, wait=0) is not first)
        assert made.trace(self.host, path, True, wait=0).made > first.made

    def test_a_running_runs_trace_is_made_with_what_the_last_making_worked_out(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path, over = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        given: list[views.Remade | None] = []
        made_trace = conversations.made_trace

        def noted(
            host: Host,
            path: Path,
            remade: views.Remade | None = None,
            ongoing: frozenset[str] = frozenset(),
        ) -> views.MadeTrace:
            given.append(remade)
            return made_trace(host, path, remade=remade, ongoing=ongoing)

        monkeypatch.setattr(conversations, "made_trace", noted)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(3)) + "\n")
        # The next waited for, made by then
        wait_until(lambda: made.trace(self.host, path, True, wait=30) is not first)
        assert made.trace(self.host, path, True, wait=0).count > first.count
        remade = given[0]
        assert remade is not None
        assert given == [remade, remade]
        # Not one of a run that is over, made from nothing, which leaves
        # what was remembered of the other as it was
        made.trace(self.host, over, False, wait=30)
        assert given[2:] == [None]
        assert made.remembering._kept[str(path)][0] is remade
        wait_until(lambda: made.trace_maker._thread is None)

    def remade_given(self, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
        """What each making of a trace is made with from now on, by the
        name of its conversation, and the making of every trace asked
        for again at once."""
        given: list[tuple[str, object]] = []
        made_trace = conversations.made_trace

        def noted(
            host: Host,
            path: Path,
            remade: views.Remade | None = None,
            ongoing: frozenset[str] = frozenset(),
        ) -> views.MadeTrace:
            given.append((path.stem, remade))
            return made_trace(host, path, remade=remade, ongoing=ongoing)

        monkeypatch.setattr(conversations, "made_trace", noted)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        return given

    def made_again(self, made: Conversations, *paths: Path) -> None:
        """Each conversation written to and its trace made again, in turn."""
        for path in paths:
            self.written_and_made(made, path)

    def written_and_made(self, made: Conversations, path: Path) -> None:
        """One conversation written to and its trace made again."""
        before = made.trace(self.host, path, True, wait=30).count
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(9)) + "\n")
        wait_until(lambda: made.trace(self.host, path, True, wait=30).count > before)

    def test_several_running_runs_traces_are_each_made_with_their_own(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # Two pages each watch one, a refresh of the one between two of
        # the other's
        one, other = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        given = self.remade_given(monkeypatch)
        made = Conversations(self.host)
        for path in (one, other):
            made.trace(self.host, path, True, wait=30)
        self.made_again(made, one, other, one, other)
        first = dict(given[:2])
        assert {stem for stem, _ in given[2:]} == {one.stem, other.stem}
        assert all(remade is first[stem] for stem, remade in given[2:])
        assert first[one.stem] is not first[other.stem]

    def test_what_is_remembered_is_held_within_its_bounds(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        one, other = (
            self.write_transcript(
                str(uuid.UUID(int=number)), [a_call(number, "x" * 5000)]
            )
            for number in (1, 2)
        )
        given = self.remade_given(monkeypatch)
        made = Conversations(self.host)
        remembering = made.remembering
        made.trace(self.host, one, True, wait=30)
        holds = remembering.bytes
        assert holds > 5000
        # Not both: the one least lately made is let go of first
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 2 * holds - 1)
        made.trace(self.host, other, True, wait=30)
        assert list(remembering._kept) == [str(other)]
        self.made_again(made, one)
        assert given[-1][1] is not given[0][1]
        assert list(remembering._kept) == [str(one)]
        # Nor more of them than so many
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 4 * holds)
        monkeypatch.setattr(conversations, "MOST_REMEMBERED", 1)
        self.made_again(made, other)
        assert list(remembering._kept) == [str(other)]

    def test_one_that_holds_more_than_all_may_is_made_with_nothing(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # Not with what would be let go of once made, each time
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        given = self.remade_given(monkeypatch)
        monkeypatch.setattr(conversations, "MOST_REMEMBERED_BYTES", 0)
        made = Conversations(self.host)
        made.trace(self.host, path, True, wait=30)
        self.made_again(made, path, path)
        assert given[0][1] is not None
        assert given[1:] == [(path.stem, None)] * 2
        # Its figures too
        monkeypatch.setattr(conversations, "LIVE_FIGURES_SECONDS", 0.0)
        assert made.figures_maker._read(self.host, path, True)[1].prompts == 0
        assert made.remembering._kept[str(path)][0] is None

    def test_what_was_worked_out_is_let_go_of_when_nothing_is_asked_for(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        one, other = (
            self.write_transcript(str(uuid.UUID(int=number)), [a_call(number)])
            for number in (1, 2)
        )
        made = Conversations(self.host)
        remembering = made.remembering
        for path in (one, other):
            made.trace(self.host, path, True, wait=30)
        assert list(remembering._kept) == [str(one), str(other)]
        # Each once it was not made for REMEMBERED_SECONDS, as if the one
        # had not been for that long
        with remembering._lock:
            remade, last = remembering._kept[str(one)]
            remembering._kept[str(one)] = (
                remade,
                last - conversations.REMEMBERED_SECONDS,
            )
            remembering._kept_more.notify()
        wait_until(lambda: list(remembering._kept) == [str(other)])
        # And all once none was, the thread that held them gone
        monkeypatch.setattr(conversations, "REMEMBERED_SECONDS", 0.1)
        with remembering._lock:
            remembering._kept_more.notify()
        wait_until(lambda: remembering._thread is None)
        assert not remembering._kept
        assert remembering.bytes == 0

    def test_a_running_runs_trace_not_made_again_is_given_as_kept(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        tried = threading.Event()

        def failing(*_given: object, **_named: object) -> views.MadeTrace:
            tried.set()
            raise RuntimeError("no trace of this one")

        monkeypatch.setattr(conversations, "made_trace", failing)
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")

        def given_as_kept() -> bool:
            # While its making is not tried yet, and once it failed
            assert made.trace(self.host, path, True, wait=30) is first
            return tried.is_set()

        wait_until(given_as_kept)
        assert made.trace(self.host, path, True, wait=30) is first

    def test_a_trace_is_not_made_again_sooner_than_its_making_took(self):
        view = views.unmade_view(Path("a.jsonl"), 0.0, "", None)
        quick = conversations._KeptTrace(view, 0, 100.0, 0.1, "as it was")
        slow = conversations._KeptTrace(view, 0, 100.0, 40.0, "as it was")
        # Of a session that is over: as long as its files are as they were
        assert quick.fresh(self.host, "as it was", None, False, 9000.0)
        assert not quick.fresh(self.host, "changed", None, False, 101.0)
        # Of a running one: made anew soon once its files changed, or once
        # its run wrote since its making began, which its sandbox records
        # without its transcripts. Else now and then all the same: the
        # readings of its health grow it too
        changed = 100.0 + conversations.LIVE_TRACE_CHANGED_SECONDS
        kept = 100.0 + conversations.LIVE_TRACE_SECONDS
        assert quick.fresh(self.host, "changed", None, True, changed - 0.5)
        assert not quick.fresh(self.host, "changed", None, True, changed + 0.5)
        assert not quick.fresh(self.host, "as it was", None, True, changed + 0.5, 100.0)
        assert quick.fresh(self.host, "as it was", None, True, changed + 0.5, 99.9)
        assert quick.fresh(self.host, "as it was", None, True, kept - 1)
        assert not quick.fresh(self.host, "as it was", None, True, kept + 1)
        # One that took long to make is given for as long, whatever
        # changed: it would be in the making for good, and never given.
        # Of a running one, for so many times as long: a page that follows
        # it asks for it as soon as its session writes
        assert slow.fresh(self.host, "changed", "other runs", False, 139.0)
        assert not slow.fresh(self.host, "changed", None, False, 141.0)
        every = 100.0 + 40.0 * conversations.LIVE_MADE_EVERY
        assert slow.fresh(self.host, "changed", None, True, every - 1)
        assert not slow.fresh(self.host, "changed", None, True, every + 1)

    def test_a_page_is_told_when_a_running_runs_next_trace_comes(
        self, sandbox: None, monkeypatch: pytest.MonkeyPatch
    ):
        # However long its makings take on a slow machine
        monkeypatch.setattr(conversations, "LIVE_MADE_EVERY", 0.0)
        path = self.write_transcript(str(uuid.UUID(int=1)), [a_call(1)])
        made = Conversations(self.host)
        view = made.trace(self.host, path, True, wait=30)
        # As its files were: made anew once its network may have grown
        newer = made.newer(self.host, path, view)
        assert not newer.behind
        assert conversations.LIVE_TRACE_SECONDS - 5 < newer.seconds
        assert newer.seconds <= conversations.LIVE_TRACE_SECONDS
        # Its run wrote since, which its sandbox records without its
        # transcripts: sooner
        newer = made.newer(
            self.host, path, view, conversations.Ongoing(written_at=time.monotonic())
        )
        assert newer.behind
        assert newer.seconds <= conversations.LIVE_TRACE_CHANGED_SECONDS
        # Its session wrote since: sooner too
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(2)) + "\n")
        newer = made.newer(self.host, path, view)
        assert newer.behind
        assert newer.seconds <= conversations.LIVE_TRACE_CHANGED_SECONDS
        # A newer one kept, at once
        monkeypatch.setattr(conversations, "LIVE_TRACE_CHANGED_SECONDS", 0.0)
        wait_until(lambda: made.trace(self.host, path, True, wait=30) is not view)
        assert made.newer(self.host, path, view) == conversations.Newer(True, 0.0)
        later = made.trace(self.host, path, True, wait=30)
        assert not made.newer(self.host, path, later).behind
        # One in the making, in about as long as the last took
        let = threading.Event()
        made_trace = conversations.made_trace

        def slow(*given: object, **named: object) -> views.MadeTrace:
            let.wait(30)
            return made_trace(*given, **named)  # type: ignore[arg-type]

        monkeypatch.setattr(conversations, "made_trace", slow)
        with open(path, "a") as transcript:
            transcript.write(json.dumps(a_call(3)) + "\n")
        assert made.trace(self.host, path, True, wait=0) is later
        took = made.trace_maker._kept[str(path)].took
        assert made.newer(self.host, path, later) == conversations.Newer(True, took)
        let.set()
        wait_until(lambda: made.trace_maker._thread is None)

    def test_a_view_made_while_its_session_ran_is_made_again_once_it_is_over(
        self, sandbox: None
    ):
        # The session that writes the conversation runs, its start noted
        noted_start(self, "claude-proj")
        now = time.time()
        path = self.write_transcript(
            str(uuid.UUID(int=1)), prompts_at(now + 1, now + 2)
        )
        made = Conversations(self.host)
        first = made.trace(self.host, path, True, wait=30)
        assert not first.settled
        # Past the time its making took, which it is given for whatever
        # changed
        time.sleep(made.trace_maker._kept[str(path)].took)
        # Given as it is once no run is said to run, while the records of
        # the runs are as they were: a session whose launcher was killed
        # is never noted over, and would have it made again at each look
        assert made.trace(self.host, path, False, wait=30) is first
        # Over, its records copied out: made again with them, then given
        # as long as its files are as they were
        started.note_end(self.host, "claude-proj", [], 0)
        again = made.trace(self.host, path, False, wait=30)
        assert again is not first
        assert again.settled
        assert made.trace(self.host, path, False, wait=30) is again
        # One made once its session was over is not made again for a run
        # that starts or ends later
        noted_start(self, "claude-other")
        assert made.trace(self.host, path, False, wait=30) is again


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


class OrderedTest:
    def test_those_without_a_value_stay_last_whichever_way(self):
        items = [("a", 2), ("b", None), ("c", 1), ("d", ""), ("e", 2)]
        down = queries.ordered(items, lambda item: item[1], True)
        up = queries.ordered(items, lambda item: item[1], False)
        # As they were given where their values are the same
        assert [name for name, _ in down] == ["a", "e", "c", "b", "d"]
        assert [name for name, _ in up] == ["c", "a", "e", "b", "d"]


class _Facts:
    """What a run query looks at of a run, as RunFacts gives it."""

    def __init__(self, run: Run, hay: str = "", reached: Reach | None = None):
        self.run = run
        self.hay = hay
        self.reached = reached


def a_run(
    path: str = "/home/me/code/api",
    container: str = "claude-api",
    start: float = 100.0,
    over: float | None = 200.0,
    status: Status = Status.ENDED,
    net_filter: bool = False,
) -> Run:
    began = started.Start.of(
        Settings(net_filter=net_filter),
        Runtime("runc"),
        "claude-airlock:0",
        [],
        ssh_agent=False,
    )
    return Run(Project.at(path), container, start, over, status, began)


def reached(*hosts: str, **counts: int) -> Reach:
    places = []
    for host in hosts:
        place = Destination("tcp/https", host, "", 443)
        for name, count in counts.items():
            setattr(place, name, count)
        places.append(place)
    return Reach(tuple(places), recorded=True, kept=True)


class RunQueryTest:
    def test_by_status_network_project_and_words(self):
        api_run = _Facts(a_run(), "api claude-api fix the build")
        web_run = _Facts(
            a_run(
                "/home/me/code/web",
                "claude-web",
                status=Status.RUNNING,
                net_filter=True,
            ),
            "web claude-web",
        )
        both = [api_run, web_run]

        def taken(**asked: object) -> list[str]:
            chosen, _ = queries.RunQuery(**asked).chosen(both)  # type: ignore[arg-type]
            return [facts.run.container for facts in chosen]

        assert taken() == ["claude-api", "claude-web"]
        assert taken(statuses=frozenset({"running"})) == ["claude-web"]
        assert taken(not_statuses=frozenset({"running"})) == ["claude-api"]
        assert taken(nets=frozenset({"filtered"})) == ["claude-web"]
        assert taken(not_nets=frozenset({"filtered"})) == ["claude-api"]
        # A word of the project's name or slug
        assert taken(projects=frozenset({"we"})) == ["claude-web"]
        assert taken(not_projects=frozenset({"we"})) == ["claude-api"]
        assert taken(texts=("fix", "build")) == ["claude-api"]
        assert taken(texts=("fix", "nowhere")) == []
        assert taken(sort="start", descending=False) == ["claude-api", "claude-web"]

    def test_since_a_time_a_run_ran_at(self):
        over = _Facts(a_run(start=100.0, over=200.0))
        running = _Facts(
            a_run(container="claude-web", over=None, status=Status.RUNNING)
        )
        # Not noted over: by when it started
        cut = _Facts(
            a_run(
                container="claude-cut", start=300.0, over=None, status=Status.CUT_SHORT
            )
        )

        def taken(
            since: float | None = None, not_since: float | None = None
        ) -> list[str]:
            query = queries.RunQuery(since=since, not_since=not_since)
            chosen, _ = query.chosen([over, running, cut])
            return sorted(facts.run.container for facts in chosen)

        assert taken(since=200.0) == ["claude-api", "claude-cut", "claude-web"]
        assert taken(since=250.0) == ["claude-cut", "claude-web"]
        assert taken(not_since=250.0) == ["claude-api"]
        assert taken(since=350.0) == ["claude-web"]

    def test_where_a_run_reached_once_it_is_read(self):
        read = _Facts(a_run(), reached=reached("pypi.org"))
        pending = _Facts(a_run(container="claude-other"))
        query = queries.RunQuery(reached=frozenset({"pypi"}))
        chosen, waiting = query.chosen([read, pending])
        assert [facts.run.container for facts in chosen] == ["claude-api"]
        assert waiting == 1
        against = queries.RunQuery(not_reached=frozenset({"pypi"}))
        assert against.takes(read) is False
        assert against.takes(_Facts(a_run(), reached=reached("github.com"))) is True
        # Unless it is asked, what it reached is never looked at
        assert queries.RunQuery().takes(pending) is True


class FlowsTest:
    """What each project carried to each host, for the page of the
    network to draw as a flow from the projects to the hosts."""

    def place(self, host: str, port: int = 443, **counts: int) -> Destination:
        place = Destination("tcp/https", host, "", port)
        for name, count in counts.items():
            setattr(place, name, count)
        return place

    def flows(self, *reached: tuple[Run, Reach]) -> dict:
        return reach.flows(reached, summed(reached))

    def test_each_project_to_each_host_with_what_went_between(self):
        api_run = a_run()
        web_run = a_run("/home/me/code/web", "claude-web", 300.0, 400.0)
        said = self.flows(
            (
                api_run,
                Reach(
                    (
                        # One host by its two ports
                        self.place("pypi.org", count=2, bytes_out=10, bytes_in=90),
                        self.place("pypi.org", 80, count=1, bytes_in=20),
                        self.place("db.test", 5432, count=3, refused=2, unanswered=1),
                    )
                ),
            ),
            (web_run, Reach((self.place("pypi.org", count=1, bytes_in=400),))),
            # A second run of the project counts as a session more
            (
                a_run(start=500.0, over=600.0),
                Reach((self.place("pypi.org", count=1, bytes_in=5, denied=1),)),
            ),
        )
        assert [one["name"] for one in said["projects"]] == ["web", "api"]
        assert said["projects"][1]["slug"] == api_run.project.slug
        assert [one["host"] for one in said["hosts"]] == ["pypi.org", "db.test"]
        pypi, db = said["hosts"]
        assert (pypi["ports"], pypi["sessions"], pypi["connections"]) == (
            [80, 443],
            3,
            5,
        )
        assert (db["failed"], db["denied"], db["named"]) == (3, 0, True)
        links = {(one["project"], one["host"]): one for one in said["links"]}
        assert set(links) == {(0, 0), (1, 0), (1, 1)}
        api_pypi = links[1, 0]
        assert (api_pypi["bytes_out"], api_pypi["bytes_in"]) == (10, 115)
        assert (api_pypi["sessions"], api_pypi["denied"]) == (2, 1)
        assert (said["projects_left_out"], said["hosts_left_out"]) == (0, 0)

    def test_of_the_places_chosen_alone(self):
        run = a_run()
        both = (
            run,
            Reach(
                (
                    self.place("pypi.org", count=2),
                    self.place("db.test", 5432, count=1, refused=1),
                )
            ),
        )
        failed = queries.PlaceQuery(is_=frozenset({"failed"})).chosen(summed([both]))
        said = reach.flows([both], failed)
        assert [one["host"] for one in said["hosts"]] == ["db.test"]
        assert [one["connections"] for one in said["projects"]] == [1]

    def test_past_the_most_kept_the_others_are_summed_as_one(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Those that carried the most, connected the most and went wrong
        # the most are kept, each up to the most: a host the proxy denied
        # is not lost among the others
        monkeypatch.setattr(reach, "MOST_FLOW_HOSTS", 1)
        run = a_run()
        said = self.flows(
            (
                run,
                Reach(
                    (
                        self.place("big.test", count=1, bytes_in=1000),
                        self.place("chatty.test", count=50, bytes_in=10),
                        self.place("denied.test", count=1, denied=1),
                        self.place("quiet.test", count=1, bytes_in=5),
                        self.place("still.test", count=1, bytes_in=1),
                    )
                ),
            )
        )
        assert [one["host"] for one in said["hosts"]] == [
            "big.test",
            "chatty.test",
            "denied.test",
        ]
        assert said["hosts_left_out"] == 2
        others = [one for one in said["links"] if one["host"] == -1]
        assert [(one["connections"], one["bytes_in"]) for one in others] == [(2, 6)]

    def test_an_address_without_a_name_and_ports_past_the_most(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(reach, "MOST_FLOW_PORTS", 2)
        address = Destination("tcp/9000", "", "198.51.100.7", 9000, count=1)
        places = (
            address,
            *(self.place("many.test", port, count=1) for port in (3, 1, 2)),
        )
        said = self.flows((a_run(), Reach(places)))
        hosts = {one["host"]: one for one in said["hosts"]}
        assert hosts["198.51.100.7"]["named"] is False
        assert (hosts["many.test"]["ports"], hosts["many.test"]["ports_left_out"]) == (
            [1, 2],
            1,
        )

    def test_nothing_reached_flows_nowhere(self):
        assert self.flows() == {
            "projects": [],
            "hosts": [],
            "links": [],
            "projects_left_out": 0,
            "hosts_left_out": 0,
        }


class PlaceQueryTest:
    def test_by_port_protocol_what_it_is_and_words(self):
        run = a_run()
        places = summed(
            [
                (run, reached("pypi.org", count=2)),
                (run, reached("files.example", count=1, refused=1)),
            ]
        )

        def taken(**asked: object) -> list[str]:
            query = queries.PlaceQuery(**asked)  # type: ignore[arg-type]
            return sorted(one.host for one in query.chosen(places))

        assert taken() == ["files.example", "pypi.org"]
        assert taken(is_=frozenset({"failed"})) == ["files.example"]
        assert taken(not_is=frozenset({"failed"})) == ["pypi.org"]
        assert taken(ports=frozenset({"443"})) == ["files.example", "pypi.org"]
        assert taken(not_ports=frozenset({"443"})) == []
        # A word of the protocol
        assert taken(protocols=frozenset({"https"})) == ["files.example", "pypi.org"]
        assert taken(texts=("pypi",)) == ["pypi.org"]
        assert queries.PlaceQuery(projects=frozenset({"api"})).takes_run(run)
        assert not queries.PlaceQuery(not_projects=frozenset({"api"})).takes_run(run)

    def test_the_places_of_many_runs_summed_up(self):
        first, later = a_run(), a_run("/home/me/code/web", "claude-web", 300.0, 400.0)
        early = reached("pypi.org", count=2, bytes_out=10, last=150)
        late = reached("pypi.org", count=1, bytes_out=5, last=350)
        (place,) = summed([(first, early), (later, late)])
        said = place.said()
        assert (said["connections"], said["bytes_out"], said["sessions"]) == (3, 15, 2)
        assert [one["name"] for one in said["projects"]] == ["api", "web"]
        assert said["latest_session"] == later.id
