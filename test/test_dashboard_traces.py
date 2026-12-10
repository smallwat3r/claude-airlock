"""What the dashboard makes of the events of a trace (traces.py) and of
the captures of the runs (reach.py): what a conversation comes to, by
destination, tool, program and file, and which captures are a run's."""

from __future__ import annotations

import dataclasses
from collections import Counter

from claude_airlock.dashboard.catalogue import Project, Run, Status
from claude_airlock.dashboard.reach import Captures
from claude_airlock.dashboard.traces import (
    MOST_LISTED,
    Tally,
    figures_said,
)
from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording.net.connection import Went
from claude_airlock.recording.net.egress_log import ProxyRequest
from claude_airlock.recording.records import TracedSession
from claude_airlock.report.records.net_events import (
    name_container,
    proxied_containers,
    proxy_event,
)
from claude_airlock.report.transcripts.summary import Written, session_figures
from claude_airlock.settings import EGRESS_PORT


def connection(name: str, port: int, **fields: object) -> Event:
    """A connection as the record of the network gives it."""
    values = {
        "protocol": "tcp/https",
        "name": name,
        "address": "10.0.0.7",
        "port": port,
    }
    return Event(1.0, Who.SANDBOX, Kind.NET, [name], values | fields)


class TallyTest:
    def test_connections_not_made_are_counted_by_destination(self):
        tally = Tally()
        for event in (
            connection("db", 5432, outcome=Went.REFUSED),
            connection("db", 5432, outcome=Went.REFUSED),
            connection("db", 5432, outcome=Went.NO_ANSWER),
            connection("db", 5432, outcome=Went.CLOSED, bytes_out=10, bytes_in=20),
            connection("pypi.org", 443, outcome=Went.CLOSED, bytes_out=900),
        ):
            tally.add(event)
        network = tally.said()["network"]
        assert (network["refused"], network["unanswered"]) == (2, 1)
        # Those that failed first, whatever the others carried
        db, pypi = network["listed"]
        assert (db["name"], db["count"], db["refused"], db["unanswered"]) == (
            "db",
            4,
            2,
            1,
        )
        assert (pypi["refused"], pypi["unanswered"]) == (0, 0)

    def test_requests_to_the_egress_proxy_are_counted_where_they_asked_to_go(self):
        # As --trace counts them: the connections of a proxied container
        # to the proxy are what its requests went over, not counted again,
        # and the proxy's log has no address of where they went
        def asked(url: str, denied: bool = False) -> Event:
            request = ProxyRequest(
                10.0, 0.5, "172.20.0.5", denied, "CONNECT", url, 4000, 300
            )
            event = proxy_event(request)
            name_container([event], "claude-proj", True)
            return event

        def to_the_proxy(container: str) -> Event:
            return connection(
                "egress-proxy",
                EGRESS_PORT,
                transport="tcp",
                container=container,
                outcome=Went.CLOSED,
                bytes_out=700,
                bytes_in=9000,
            )

        events = [
            asked("Vite.dev:443"),
            asked("vite.dev:443"),
            asked("http://denied.test/x", denied=True),
            to_the_proxy("claude-proj"),
            to_the_proxy("claude-other"),
        ]
        tally = Tally(proxied_containers(events))
        for event in events:
            tally.add(event)
        network = tally.said()["network"]
        listed = {(one["name"], one["port"]): one for one in network["listed"]}
        assert set(listed) == {
            ("vite.dev", 443),
            ("denied.test", 80),
            ("egress-proxy", EGRESS_PORT),
        }
        vite = listed["vite.dev", 443]
        assert (vite["protocol"], vite["address"], vite["count"]) == (
            "proxy/https",
            "",
            2,
        )
        assert (vite["bytes_out"], vite["bytes_in"]) == (600, 8000)
        assert (network["connections"], network["denied"]) == (4, 1)
        # Of a container that asked the proxy for nothing, as it is
        assert listed["egress-proxy", EGRESS_PORT]["bytes_in"] == 9000

    def test_a_connection_refused_by_the_session_is_not_its_failure(self):
        tally = Tally()
        tally.add(connection("peer", 8080, outcome=Went.REFUSED, inbound=True))
        (listed,) = tally.said()["network"]["listed"]
        assert (listed["refused"], listed["inbound"]) == (0, 1)


class CountedTest:
    """A list of what a trace comes to gives MOST_LISTED of it, the
    largest first, and says how many there are and what they come to."""

    def test_the_programs_past_the_most_listed(self):
        tally = Tally()
        for at in range(MOST_LISTED + 3):
            ran = Event(1.0, Who.SANDBOX, Kind.EXEC, [f"p{at}"], {"exe": f"/bin/p{at}"})
            tally.add(ran)
            tally.add(ran)
        said = tally.said()
        assert len(said["programs"]) == MOST_LISTED
        assert said["counted"] == {
            "programs": {"all": MOST_LISTED + 3, "count": 2 * (MOST_LISTED + 3)},
            "secrets": {"all": 0, "count": 0},
            "listening": {"all": 0, "count": 0},
        }

    def test_the_files_written_past_the_most_listed(self):
        paths = [f"/elsewhere/f{at}" for at in range(MOST_LISTED + 2)]
        figures = dataclasses.replace(
            session_figures([], "/project"),
            written=Written(Counter(paths), set(paths[1:])),
            pages=Counter({"a.test": 3, "b.test": 1}),
        )
        said = figures_said(figures)
        assert len(said["written"]) == len(said["written_outside"]) == MOST_LISTED
        assert said["counted"] == {
            "written": {"all": MOST_LISTED + 2, "count": MOST_LISTED + 2},
            "written_outside": {"all": MOST_LISTED + 1, "count": MOST_LISTED + 1},
            "pages": {"all": 2, "count": 4},
        }


def a_run(
    path: str = "/home/me/code/api",
    container: str = "claude-api",
    start: float = 100.0,
    over: float | None = 200.0,
) -> Run:
    """A run as the record of captures tells one: by its project, its
    container and when it was there."""
    return Run(Project.at(path), container, start, over, Status.ENDED)


class CapturesTest:
    def test_a_runs_captures_are_those_of_its_container_in_its_time(self):
        path = "/home/me/code/api"

        def line(
            name: str, start: float, end: float | None, file: str = "c"
        ) -> TracedSession:
            return TracedSession(name, path, start, capture=file, end=end)

        before = line("claude-api", 10.0, 90.0, "before")
        own = line("claude-api", 99.0, 200.0, "own")
        other = line("claude-web", 120.0, 150.0, "other")
        after = line("claude-api", 300.0, 400.0, "after")
        unrecorded = TracedSession("claude-api", path, 100.0, ip="172.20.0.5")
        captures = Captures([after, other, own, before, unrecorded])
        # A capture starts before its run is noted to
        assert captures.of(a_run(start=100.0, over=200.0)) == (own,)
        assert captures.of(a_run(start=300.0, over=None)) == (after,)
        assert captures.of(a_run(container="claude-none")) == ()
        assert captures.of(a_run("/home/me/code/elsewhere")) == ()
