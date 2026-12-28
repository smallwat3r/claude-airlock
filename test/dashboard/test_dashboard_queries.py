"""What is asked of the runs of the dashboard: which of them, in what order,
and the places they reached."""

from __future__ import annotations

import pytest

from claude_airlock.dashboard.data import queries, reach
from claude_airlock.dashboard.data.catalogue import Project, Run, Status
from claude_airlock.dashboard.data.reach import Reach, summed
from claude_airlock.dashboard.trace.traces import Destination
from claude_airlock.recording import started
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.settings import Settings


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


def test_a_list_has_a_value_for_every_sort_a_page_can_name():
    assert queries.RUN_SORTS.keys() == set(queries.RunSort)
    assert queries.PLACE_SORTS.keys() == set(queries.PlaceSort)
    # The order they are listed in has none: they are left as they are
    listed = {queries.ConversationSort.LAST}
    assert queries.CONVERSATION_SORTS.keys() == set(queries.ConversationSort) - listed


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
        assert taken(descending=False) == ["claude-api", "claude-web"]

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
