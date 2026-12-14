"""What the dashboard draws of the traffic of a place over time (see
Traffic of dashboard/trace/destinations.py): in fixed buckets of a span, a
bucket where something was carried never drawn empty, within a bounded
memory whatever a session did, and of the page of the network by the
runs that reached each place (see said_over_time of reach.py)."""

import math

import pytest

from claude_airlock.dashboard.data.catalogue import Project, Run, Status
from claude_airlock.dashboard.data.reach import Reach, said_over_time, summed
from claude_airlock.dashboard.trace.destinations import (
    TRAFFIC,
    Destination,
    Traffic,
    add_told,
)
from claude_airlock.events import Event, Kind, Who

START = 1_765_400_000.0
HOUR = 3600.0


def connection(when: float, sent: int = 0, back: int = 0) -> Event:
    """A connection the sandbox made to example.org, as a trace has it."""
    fields = {
        "transport": "tcp",
        "name": "example.org",
        "address": "93.184.215.14",
        "port": 443,
        "bytes_out": sent,
        "bytes_in": back,
    }
    return Event(when, Who.SANDBOX, Kind.NET.value, ["connection"], fields)


def test_a_place_reached_all_through_is_drawn_in_every_bucket_to_scale():
    traffic = Traffic()
    for second in range(0, 3600, 10):
        # Ten times as much in the last quarter of an hour
        traffic.add(START + second, 1, 10_000 if second >= 2700 else 1_000)
    drawn = traffic.drawn(START, START + HOUR)
    assert drawn is not None
    assert len(drawn.levels) == TRAFFIC.buckets
    assert drawn.by == "bytes"
    assert drawn.seconds == HOUR / TRAFFIC.buckets
    # Two minutes and a half a bucket: those of the last quarter hold
    # some 150,000, drawn full, the others a tenth of that, drawn low
    assert drawn.most == pytest.approx(150_000, rel=0.1)
    assert set(drawn.levels[: TRAFFIC.buckets * 3 // 4 - 1]) == {1}
    assert set(drawn.levels[TRAFFIC.buckets * 3 // 4 + 1 :]) == {TRAFFIC.levels}


def test_a_bucket_where_anything_was_carried_is_never_drawn_empty():
    traffic = Traffic()
    traffic.add(START, 1, 10**9)
    traffic.add(START + HOUR / 2, 1, 1)
    # A connection refused: nothing carried, it was still made
    traffic.add(START + HOUR * 3 / 4, 1, 0)
    traffic.add(START + HOUR, 1, 10**9)
    drawn = traffic.drawn(START, START + HOUR)
    assert drawn is not None
    middle, refused = TRAFFIC.buckets // 2, TRAFFIC.buckets * 3 // 4
    assert drawn.levels[middle] == 1
    assert drawn.levels[refused] == 1
    assert drawn.levels[0] == drawn.levels[-1] == TRAFFIC.levels
    assert drawn.levels[1] == 0


def test_a_place_nothing_was_carried_to_is_drawn_by_its_connections():
    traffic = Traffic()
    for _ in range(4):
        traffic.add(START, 1, 0)
    traffic.add(START + HOUR, 1, 0)
    drawn = traffic.drawn(START, START + HOUR)
    assert drawn is not None
    assert drawn.by == "connections"
    assert drawn.most == 4
    assert drawn.levels[0] == TRAFFIC.levels
    assert drawn.levels[-1] == TRAFFIC.levels // 4


def test_what_is_kept_is_bounded_whatever_the_times_and_their_order():
    traffic = Traffic()
    # A connection every second for a day, the latest first
    for second in range(86_400, 0, -1):
        traffic.add(START + second, 1, 10)
    # And some that no clock says
    for when in (math.nan, math.inf, -math.inf, 1e300, -1e300):
        traffic.add(when, 1, 10)
    assert len(traffic.connections) <= TRAFFIC.kept
    assert len(traffic.carried) <= TRAFFIC.kept
    assert sum(traffic.connections) == 86_400
    assert sum(traffic.carried) == 864_000
    drawn = traffic.drawn(START, START + 86_400)
    assert drawn is not None
    assert min(drawn.levels) >= TRAFFIC.levels - 1


def test_a_time_far_off_makes_one_bucket_and_holds_no_more():
    traffic = Traffic()
    traffic.add(START, 1, 10)
    traffic.add(2.0**39, 1, 10)
    traffic.add(-(2.0**39), 1, 10)
    assert len(traffic.connections) <= TRAFFIC.kept
    assert sum(traffic.connections) == 3


def test_what_was_kept_apart_adds_up_as_if_kept_together():
    early, late, whole = Traffic(), Traffic(), Traffic()
    for second in range(0, 600, 7):
        early.add(START + second, 1, second)
        whole.add(START + second, 1, second)
    for second in range(0, 7200, 31):
        late.add(START + 3600 + second, 1, 5)
        whole.add(START + 3600 + second, 1, 5)
    early.merge(late)
    assert sum(early.connections) == sum(whole.connections)
    assert sum(early.carried) == sum(whole.carried)
    span = (START, START + 3600 + 7200)
    assert early.drawn(*span) == whole.drawn(*span)


def test_a_span_of_no_length_is_drawn_whole_in_its_first_bucket():
    traffic = Traffic()
    traffic.add(START, 2, 100)
    drawn = traffic.drawn(START, START)
    assert drawn is not None
    assert drawn.levels[0] == TRAFFIC.levels
    assert set(drawn.levels[1:]) == {0}
    assert drawn.seconds == 0
    assert Traffic().drawn(START, START + HOUR) is None


def test_a_trace_s_places_say_their_traffic_over_its_span():
    places: dict = {}
    assert add_told(places, connection(START, 100, 900))
    assert add_told(places, connection(START + HOUR, 1, 9))
    (place,) = places.values()
    said = place.said((START, START + HOUR))
    assert said["traffic"]["levels"][0] == TRAFFIC.levels
    assert said["traffic"]["levels"][-1] == 1
    assert said["traffic"]["most"] == 1000
    # Without a span, as an older trace says it, and not kept
    assert place.said()["traffic"] is None
    assert place.said((None, None))["traffic"] is None
    untimed: dict = {}
    add_told(untimed, connection(START, 100, 900), timed=False)
    (kept,) = untimed.values()
    assert kept.traffic is None
    assert kept.said((START, START + HOUR))["traffic"] is None


def test_the_page_of_the_network_draws_each_run_at_when_it_reached_the_place():
    def reach(when: float, carried: int) -> Reach:
        place = Destination("tcp", "example.org", "", 443, count=1)
        place.bytes_out, place.first, place.last = carried, when, when + 5
        return Reach((place,), recorded=True, kept=True)

    project = Project.at("/home/me/web")
    runs = [
        (
            Run(project, "claude-web-1", START, START + 60, Status.ENDED),
            reach(START, 100),
        ),
        (
            Run(project, "claude-web-2", START + 10 * HOUR, None, Status.ENDED),
            reach(START + 10 * HOUR, 300),
        ),
    ]
    places = summed(runs)
    (said,) = said_over_time(runs, places, places)
    levels = said["traffic"]["levels"]
    assert levels[0] == math.ceil(100 / 300 * TRAFFIC.levels)
    assert levels[-1] == TRAFFIC.levels
    assert set(levels[1:-1]) == {0}
    assert said["traffic"]["seconds"] == (10 * HOUR + 5) / TRAFFIC.buckets
    assert said["traffic"]["start"] == START
    # Of those not shown, nothing is kept
    assert said_over_time(runs, places, []) == []
