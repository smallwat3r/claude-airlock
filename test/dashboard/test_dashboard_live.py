"""What the dashboard says as it happens: the queues of the pages that follow
it (live.py), and what the running sessions do."""

from __future__ import annotations

import dataclasses
import functools
import itertools
import json
import threading
import time
from pathlib import Path

import pytest
from dashboard_harness import Followed, docker_listing, noted_start
from harness import LauncherTest, wait_until

from claude_airlock.dashboard import api
from claude_airlock.dashboard.data import conversations, kept, live, queries
from claude_airlock.dashboard.data.catalogue import Catalogue, Project
from claude_airlock.dashboard.data.containers import Listing, list_containers
from claude_airlock.dashboard.trace import traces
from claude_airlock.dashboard.trace.traces import shown_of
from claude_airlock.dashboard.web.params import EventsAsked
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.recording.transcripts import copies
from claude_airlock.report.rounds import Round
from claude_airlock.settings import Host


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
