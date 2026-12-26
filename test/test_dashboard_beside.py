"""Another session of a project in the time of a conversation, side by
side with its own or between two of its own in a container of the same
name: the trace of the conversation holds the record of both, and its
view says nothing of the other's as the conversation's own (see Sessions
of report/records/owners.py and made_view of dashboard/trace/views.py).
Every section of a view and every part of its summary is asked, by its
name: one added later is asked too. And the health of sessions that ran
at once, where which is the conversation's own is not known, is no one
series (see Tally of traces.py)."""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

import pytest
from dashboard_harness import first_copied, noted_start, sessions_all_along
from harness import LauncherTest, prompts_at

from claude_airlock import state
from claude_airlock.dashboard.trace import views
from claude_airlock.dashboard.trace.sections.commands import CommandQuery
from claude_airlock.dashboard.trace.traces import Choice
from claude_airlock.dashboard.trace.views import Section, TraceView
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.recording.api_calls import UNRECORDED, call_record
from claude_airlock.recording.changes import change_event, note_change
from claude_airlock.recording.doors import Door, note_use
from claude_airlock.recording.net.connection import Went
from claude_airlock.recording.net.egress_log import ProxyRequest
from claude_airlock.recording.started import NotedStay
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.records.api_events import call_event
from claude_airlock.report.records.door_events import use_event
from claude_airlock.report.records.net_events import name_container, proxy_event
from claude_airlock.report.records.owners import Sessions
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

OWN, OTHER = "claude-proj", "claude-proj-2"
# The two side by side, the first known for the conversation's own or not
KNOWN = sessions_all_along([OWN], OTHER)
UNKNOWN = sessions_all_along(None, OWN, OTHER)
# Three one after another, each in the container of that name: the
# conversation's own, another's, and its own again as it is carried on
IN_TURN = tuple(NotedStay(OWN, start, start + 60.0) for start in (0.0, 100.0, 200.0))
BETWEEN = Sessions(IN_TURN, frozenset({IN_TURN[0], IN_TURN[2]}))
MB = 1 << 20
# What the record of a session holds that no other's does: a word in each
# name of it, the port it listened on and the memory it used
OURS = ("ours", 38088, 300 * MB + 1)
THEIRS = ("theirs", 39099, 3500 * MB + 1)


def noted(container: str, mark: str) -> list[Event]:
    """What the launcher noted of the session of a container as it ran,
    made of its lines as a trace makes them: a signature the agent was
    refused, a request to the model, that more of those were only
    counted, and what a chat found changed."""
    signature = {"did": "sign", "what": f"a commit of {mark}", "refused": True}
    lines: list[tuple[Callable[[dict], Event | None], dict]] = [
        (use_event, {"door": Door.SSH_AGENT.value, **signature}),
        (call_event, {"model": f"{mark}-model", "answered": True, "sent": 10}),
        (call_event, {UNRECORDED: 3}),
        (change_event, {"what": f"a message of {mark}"}),
    ]
    made = [
        event({"t": 19.0 + at, "session": container, **said})
        for at, (event, said) in enumerate(lines)
    ]
    return [event for event in made if event is not None]


def recorded(
    container: str, mark: str, port: int, memory: int, after: float = 0.0
) -> list[Event]:
    """What the launcher recorded and noted of the session of a
    container, an event of each kind, some of them gone wrong, each
    naming its container and tagged with it, as those of a trace of
    several sessions are. after: so many seconds later than the
    conversation's own."""

    def of(when: float, kind: str, line: str, values: dict, bad: bool = False) -> Event:
        wrong = Wrong.THROUGHOUT if bad else Wrong.NO
        return Event(when, Who.SANDBOX, kind, [line], values, wrong=wrong)

    # A connection made while the conversation's call ran, as the trace
    # says of one of any container, and one refused then
    place = {"transport": "tcp", "address": "203.0.113.9", "port": 443}
    made = {**place, "name": f"{mark}.example", "during": ["t1"]}
    refused = {**made, "name": f"{mark}-refused.example", "outcome": Went.REFUSED}
    lost = {"name": f"{mark}-lost.example", "error": "NXDOMAIN"}
    denied = ProxyRequest(
        16.0, 0.1, "172.30.0.2", True, "CONNECT", f"{mark}-denied.example:443", 0
    )
    build = {"pid": 30, "ppid": 7, "exe": f"/usr/bin/{mark}-build"}
    opened = {"path": f"/w/.aws/{mark}", "secret": "aws", "said": "secrets (aws)"}
    used = {"memory": {"used": memory, "limit": 4096 * MB}, "cpu": 10.0}
    events = [
        of(11.0, Kind.EXEC, "claude", {"pid": 7, "ppid": 1, "exe": "/usr/bin/claude"}),
        of(12.0, Kind.EXEC, f"{mark}-build all", build),
        of(13.0, Kind.NET, f"tcp {made['name']}:443", made),
        of(14.0, Kind.NET, f"tcp {refused['name']}:443 refused", refused, bad=True),
        of(15.0, Kind.DNS, lost["name"], lost, bad=True),
        proxy_event(denied),
        of(17.0, Kind.LISTEN, "listen", {"address": "0.0.0.0", "port": port}),
        of(18.0, Kind.SECRET, f"{opened['path']}, OPENED", opened, bad=True),
        *noted(container, mark),
        of(30.0, Kind.HEALTH, "mem", dict(used)),
        of(50.0, Kind.HEALTH, "mem", dict(used)),
    ]
    name_container(events, container, True)
    return [dataclasses.replace(event, when=event.when + after) for event in events]


# The conversation: a prompt, a call that ran while both sessions did the
# same things, and a reply
CONVERSATION = (
    Event(1.0, Who.USER, Kind.PROMPT, ["build it"], {}),
    Event(
        10.0,
        Who.CLAUDE,
        "bash",
        ["$ make"],
        {
            "tool": "Bash",
            "id": "t1",
            "input": {"command": "make", "description": "build it all"},
            "failed": False,
            "seconds": 30.0,
        },
        "1",
        call=True,
    ),
    Event(45.0, Who.CLAUDE, Kind.REPLY, ["built"], {"text": "built"}),
)


def view_of(events: list[Event], sessions: Sessions = KNOWN) -> TraceView:
    """The view of a trace of those events, in the order they happened, of
    a conversation of those sessions."""
    events = sorted(events, key=lambda event: event.when)
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    return views.made_view(Path("c.jsonl"), trace, 9.0, sessions=sessions)


class Beside(NamedTuple):
    """Another session in the time of a conversation: the sessions of
    that time, the container the other ran in, and how long after the
    conversation's own it did what it did."""

    sessions: Sessions = KNOWN
    container: str = OTHER
    after: float = 0.0


# Side by side in a container of its own, and between two of the
# conversation's own in the container they ran in
CASES = {"side by side": Beside(), "one name": Beside(BETWEEN, OWN, 100.0)}


def beside(
    case: Beside = CASES["side by side"], more: Sequence[Event] = ()
) -> TraceView:
    """The view of the conversation, its own session's record and the
    other's in its trace, and more events with them."""
    theirs = recorded(case.container, *THEIRS, after=case.after)
    events = [*CONVERSATION, *recorded(OWN, *OURS), *theirs, *more]
    return view_of(events, case.sessions)


def marked(said: object, marks: tuple[str, int, int]) -> bool:
    """Whether something a view says holds anything of a session's
    record, by what that alone holds."""
    written = json.dumps(said)
    return any(str(mark) in written for mark in marks)


# Every part of what a view says: its sections, and what its summary holds
PARTS = [
    *(("section", name.value) for name in Section),
    *(("summary", name) for name in sorted(beside().summary())),
]


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize(("where", "name"), PARTS)
def test_no_part_of_a_view_says_another_sessions_record_as_its_own(
    where: str, name: str, case: str
):
    other = CASES[case]
    view = beside(other)
    said = view.section(Section(name)) if where == "section" else view.summary()[name]
    if (where, name) == ("section", Section.PROCESSES):
        # The programs of both are drawn, the other's named with its
        # container and under no call of the conversation's
        theirs = [one for one in said["programs"] if one["container"]]
        named = [(one["container"], one["call"]) for one in theirs]
        assert named == [(other.container, "")] * 2
        own = [one for one in said["programs"] if not one["container"]]
        said = {**said, "programs": own}
    assert not marked(said, THEIRS)


# The parts that list what every session did, each line of the other's
# named with its container, and what the summary says of the others
OF_BOTH = {
    ("section", "processes"),
    ("summary", "events"),
    ("summary", "commands"),
    ("summary", "others"),
}
# Of the tally, what counts the events as their list has them
OF_THE_LIST = ("kinds", "who", "wrong", "last")


def own_said(view: TraceView, where: str, name: str) -> object:
    """A part of what a view says, but for what of the tally counts the
    events of every session, as their list has them."""
    if where == "section":
        return view.section(Section(name))
    said = view.summary()[name]
    if name != "tally":
        return said
    counted = {**said["counted"], "kinds": None}
    return {**said, **dict.fromkeys(OF_THE_LIST), "counted": counted}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize(
    ("where", "name"), [part for part in PARTS if part not in OF_BOTH]
)
def test_each_part_of_a_view_is_as_of_the_conversation_alone_in_its_time(
    where: str, name: str, case: str
):
    # The other's events after its own: each of its own is at the place
    # it has alone. Names are not all a part can take of them: a count,
    # a time that runs on, a span its own are drawn over
    later = CASES[case]._replace(after=100.0)
    alone = view_of([*CONVERSATION, *recorded(OWN, *OURS)], later.sessions)
    assert own_said(beside(later), where, name) == own_said(alone, where, name)


@pytest.mark.parametrize(("where", "name"), PARTS)
def test_what_no_noted_session_accounts_for_in_its_own_container_is_its_own(
    where: str, name: str
):
    # Its session is noted to start after its first events and to end
    # before its last: a capture is started before the note, and the
    # recorders of a session can have another clock than its launcher.
    # Each part is as of a session noted all along, nothing another's
    events = [*CONVERSATION, *recorded(OWN, *OURS)]
    noted_late = NotedStay(OWN, 20.0, 40.0)
    sessions = Sessions((noted_late,), frozenset({noted_late}))
    said = [
        view.section(Section(name)) if where == "section" else view.summary()[name]
        for view in (view_of(events, sessions), view_of(events))
    ]
    assert said[0] == said[1]


def ran(when: float, pid: int, ppid: int, name: str) -> Event:
    """A program started in the container the project's sessions take."""
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{name}", "container": OWN}
    return Event(when, Who.SANDBOX, Kind.EXEC, [name], values)


def test_a_session_between_two_of_its_own_numbers_its_processes_anew():
    # Each session numbers its processes from 1: a program of the one
    # between, started by a process its record never noted, under the
    # pid of a shell the conversation's call ran
    events = [
        *CONVERSATION,
        ran(5.0, 7, 1, "claude"),
        ran(12.0, 30, 7, "ours-shell"),
        ran(13.0, 31, 30, "ours-make"),
        ran(120.0, 44, 30, "theirs-curl"),
    ]
    view = view_of(events, BETWEEN)
    programs = view.section(Section.PROCESSES)["programs"]
    under = {one["name"]: (one["container"], bool(one["call"])) for one in programs}
    assert under == {
        "claude": ("", False),
        "ours-shell": ("", True),
        "ours-make": ("", True),
        "theirs-curl": (OWN, False),
    }
    _, commands = view.commands(CommandQuery(), 0, 100)
    assert [bool(one["call"]) for one in commands] == [False, True, True, False]


def test_what_its_own_session_did_is_said_whatever_the_other_did_after():
    view = beside(Beside(after=100.0))
    tally = view.summary()["tally"]
    assert sorted(one["name"] for one in tally["network"]["listed"]) == [
        "ours-denied.example",
        "ours-refused.example",
        "ours.example",
    ]
    assert (tally["network"]["denied"], tally["dns"]["failed"]) == (1, 1)
    assert tally["secrets"] == [{"name": "/w/.aws/ours (aws)", "count": 1}]
    assert [at["most"] for at in tally["listening"]] == [
        [{"name": str(OURS[1]), "count": 1}]
    ]
    # A signature it was refused, of the two both sessions were
    assert tally["doors"] == {"uses": {Door.SSH_AGENT.value: 1}, "denied": 1}
    assert tally["programs"] == [
        {"name": "claude", "count": 1},
        {"name": "ours-build", "count": 1},
    ]
    health = tally["health"]
    assert [point["memory"] for point in health["points"]] == [OURS[2]] * 2
    assert (health["samples"], health["at_once"]) == (2, False)
    (turn,) = view.section(Section.TURNS)["turns"]
    hosts = ["ours.example", "ours-refused.example"]
    assert (turn["connections"], turn["hosts"], turn["wrong"]) == (2, hosts, 6)
    # Claude worked until its own reply, not until the other's request
    assert turn["took"] == 44.0
    timeline = view.section(Section.TIMELINE)
    assert [one["host"] for one in timeline["net"]] == [*hosts, "ours-denied.example"]
    # No later than its own last event
    assert timeline["end"] == 50.0
    troubles = view.section(Section.TROUBLES)["troubles"]
    assert len(troubles) == view.summary()["troubles"]["events"] == 6


def test_what_was_noted_of_its_session_after_it_is_not_claude_at_work_in_it():
    # Its session went on to its next conversation, as after /clear: the
    # requests to the model noted of it then, and what a chat found
    # changed, are its record's, in no turn of this one
    later = [
        dataclasses.replace(event, when=event.when + 3000.0)
        for event in noted(OWN, "ours")
    ]
    view = view_of([*CONVERSATION, *recorded(OWN, *OURS), *later])
    (turn,) = view.section(Section.TURNS)["turns"]
    assert (turn["took"], turn["model"]) == (44.0, 14.0)


def test_the_other_session_is_named_with_how_much_of_it_was_left_out():
    theirs = recorded(OTHER, *THEIRS)
    said = beside().summary()["others"]
    assert said == {
        "own_known": True,
        "sessions": [OTHER],
        "alike": [],
        "counted": {"all": 1, "count": len(theirs)},
    }
    # None of a conversation alone in its time
    alone = view_of([*CONVERSATION, *recorded(OWN, *OURS)])
    assert alone.summary()["others"] == {
        "own_known": True,
        "sessions": [],
        "alike": [],
        "counted": {"all": 0, "count": 0},
    }


def test_the_other_sessions_past_the_most_named_are_counted():
    # A conversation carried on for days: every session of the project
    # meanwhile is in its trace
    many = [
        Event(20.0, Who.SANDBOX, Kind.HEALTH, ["mem"], {"container": f"claude-{at}"})
        for at in range(views.MOST_OTHERS + 3)
        for _ in range(at + 1)
    ]
    said = view_of([*CONVERSATION, *many]).summary()["others"]
    assert len(said["sessions"]) == views.MOST_OTHERS
    # Those of the most events first
    assert said["sessions"][0] == f"claude-{views.MOST_OTHERS + 2}"
    assert said["counted"] == {"all": views.MOST_OTHERS + 3, "count": len(many)}


def test_the_events_and_the_commands_list_what_both_did():
    view = beside()
    events = [*CONVERSATION, *recorded(OWN, *OURS), *recorded(OTHER, *THEIRS)]
    total, listed = view.events(Choice(), 0, 100)
    assert total == len(events)
    # Each of the other's starting with its container, as its trace has it
    theirs = [one for one in listed if one["lines"][0].startswith(f"[{OTHER}] ")]
    assert len(theirs) == len(recorded(OTHER, *THEIRS))
    assert view.summary()["tally"]["wrong"] == 12
    _, commands = view.commands(CommandQuery(), 0, 100)
    assert [one["container"] for one in commands] == ["", OTHER, "", OTHER]


def test_what_a_transcript_holds_is_the_conversations_whatever_it_names():
    # A call whose values name the other session's container, as a tool
    # of the session's naming may: no event of the launcher's
    forged = Event(
        30.0,
        Who.CLAUDE,
        "mcp__x__run",
        ["run"],
        {"tool": "mcp__x__run", "id": "t2", "container": OTHER, "failed": True},
        "2",
        call=True,
        wrong=Wrong.THROUGHOUT,
    )
    # And a line of it the launcher could not read, which names none
    unreadable = Event(
        31.0,
        Who.SANDBOX,
        Kind.TRANSCRIPT,
        ["UNREADABLE line of the transcript: {"],
        {"unreadable_line": True, "text": "{"},
        wrong=Wrong.THROUGHOUT,
    )
    view = view_of([*CONVERSATION, forged, unreadable])
    assert view.summary()["others"]["counted"] == {"all": 0, "count": 0}
    (turn,) = view.section(Section.TURNS)["turns"]
    assert (turn["calls"], turn["failed"], turn["wrong"]) == (2, 1, 2)
    assert [one["what"] for one in view.section(Section.TROUBLES)["troubles"]] == [
        "mcp__x__run",
        "transcript",
    ]


def test_where_its_own_sessions_are_not_known_every_one_is_counted_and_said():
    # As while one of them still runs, and for good of a conversation
    # that is not the first its session wrote
    view = beside(Beside(UNKNOWN))
    (turn,) = view.section(Section.TURNS)["turns"]
    assert turn["connections"] == 4
    assert marked(view.summary()["tally"]["network"], THEIRS)
    both = [*recorded(OWN, *OURS), *recorded(OTHER, *THEIRS)]
    assert view.summary()["others"] == {
        "own_known": False,
        "sessions": [OWN, OTHER],
        "alike": [],
        "counted": {"all": 2, "count": len(both)},
    }
    # The one session of its time is taken for its own, and nothing said
    alone = view_of([*CONVERSATION, *recorded(OWN, *OURS)], UNKNOWN)
    assert alone.summary()["others"] == {
        "own_known": False,
        "sessions": [],
        "alike": [],
        "counted": {"all": 0, "count": 0},
    }


def reading(when: float, container: str, memory: int) -> Event:
    """A reading of the health of the session of a container."""
    values = {"container": container, "memory": {"used": memory, "limit": 4096 * MB}}
    return Event(when, Who.SANDBOX, Kind.HEALTH, ["mem"], values)


def test_the_health_of_sessions_that_ran_at_once_is_no_one_series():
    # Not known which is the conversation's own: a line through the
    # readings of both would be of neither
    health = beside(Beside(UNKNOWN)).summary()["tally"]["health"]
    assert health == {"points": [], "samples": 0, "out_of_memory": 0, "at_once": True}
    # Nor with a third that ran alone after them, and a process of one
    # ended for want of memory is counted all the same
    ended = Event(91.0, Who.SANDBOX, Kind.HEALTH, ["oom"], {"out_of_memory": 1})
    later = [
        reading(90.0, "claude-proj-3", 1),
        reading(95.0, "claude-proj-3", 1),
        ended,
    ]
    health = beside(Beside(UNKNOWN), more=later).summary()["tally"]["health"]
    assert health == {"points": [], "samples": 0, "out_of_memory": 1, "at_once": True}


def test_the_health_of_sessions_one_after_another_is_one_series():
    later = [reading(when, OTHER, THEIRS[2]) for when in (60.0, 90.0)]
    view = view_of([*CONVERSATION, *recorded(OWN, *OURS), *later], UNKNOWN)
    health = view.summary()["tally"]["health"]
    assert [point["memory"] for point in health["points"]] == [
        OURS[2],
        OURS[2],
        THEIRS[2],
        THEIRS[2],
    ]
    assert (health["samples"], health["at_once"]) == (4, False)


def test_a_container_taken_again_between_its_sessions_is_no_session_at_once():
    # Its own in one container, another's in a second, its own again in
    # the first, none of them at once: the name of the first is one
    # session's, then another's
    turns = [(OWN, 0.0), (OTHER, 1000.0), (OWN, 2000.0)]
    ran = tuple(NotedStay(name, start, start + 100.0) for name, start in turns)
    readings = [
        reading(stay.start + after, stay.container, OURS[2])
        for stay in ran
        for after in (10.0, 20.0)
    ]
    for own in (None, frozenset(ran)):
        health = view_of(readings, Sessions(ran, own)).summary()["tally"]["health"]
        assert [point["t"] for point in health["points"]] == [
            10.0,
            20.0,
            1010.0,
            1020.0,
            2010.0,
            2020.0,
        ]
        assert (health["samples"], health["at_once"]) == (6, False)


def test_another_session_in_a_container_of_its_own_is_said_with_when_it_ran():
    theirs = recorded(OWN, *THEIRS, after=100.0)
    assert beside(CASES["one name"]).summary()["others"] == {
        "own_known": True,
        "sessions": [OWN],
        # Nothing but its time tells its events from the conversation's
        "alike": [{"name": OWN, "from": 100.0, "to": 160.0}],
        "counted": {"all": 1, "count": len(theirs)},
    }


class NotedTest(LauncherTest):
    """With what the launchers of both sessions noted of them, read as a
    trace reads it."""

    @pytest.fixture(autouse=True)
    def ticking(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each note a second after the one before: a check notes them
        faster than its clock ticks."""
        ticks = itertools.count(state.stamp_now())
        monkeypatch.setattr(state, "stamp_now", lambda: next(ticks))

    def test_what_was_noted_of_the_other_session_is_none_of_the_conversations(self):
        began = time.time()
        # Its own begun while its session alone ran, the other after
        noted_start(self, OWN)
        own = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        first_copied(self, own)
        noted_start(self, OTHER)
        other = self.write_transcript("bbbb", prompts_at(began, began + 3600))
        top = transcript_dir_name(str(self.project))
        written = [f"{top}/{own.name}", f"{top}/{other.name}"]
        # What the other session did, as its launcher notes it
        note_use(self.host, OTHER, Door.SSH_AGENT, did="sign", refused=True)
        requests = call_record(self.host)
        requests.add(str(self.project), OTHER, model="m", answered=True, sent=10)
        requests.add(str(self.project), OTHER, **{UNRECORDED: 3})
        note_change(self.host, OTHER, "a message line mode does not know")
        started.note_end(self.host, OTHER, written, 2)
        started.note_end(self.host, OWN, written, 2)
        view = views.made_trace(self.host, own).view
        summary = view.summary()
        # Its start and the four things noted of it
        assert summary["others"]["sessions"] == [OTHER]
        assert summary["others"]["counted"] == {"all": 1, "count": 5}
        assert summary["tally"]["doors"] == {"uses": {}, "denied": 0}
        assert summary["troubles"] == {"events": 0}
        first = view.section(Section.TURNS)["turns"][0]
        # Claude did nothing in it: not at work until the other's request
        assert (first["took"], first["wrong"]) == (0.0, 0)
        # Each line of the other's says whose it is, its start by its name
        _, listed = view.events(Choice(not_who=frozenset({"user"})), 0, 100)
        lines = [one["lines"][0] for one in listed]
        assert [line.partition(" ")[0] for line in lines] == [
            OWN,
            OTHER,
            *[f"[{OTHER}]"] * 4,
        ]

    def refused(self, container: str) -> None:
        """A signature the agent refused a session, as its launcher notes
        it."""
        note_use(self.host, container, Door.SSH_AGENT, did="sign", refused=True)

    def written(self, *transcripts: Path) -> list[str]:
        """The transcripts a launcher saw written, as it notes them."""
        top = transcript_dir_name(str(self.project))
        return [f"{top}/{path.name}" for path in transcripts]

    def test_two_prompted_in_another_order_than_they_began_are_not_told_apart(self):
        # Both started, the later one prompted first: each launcher saw
        # the other's transcript written, then the conversation's
        began = time.time()
        noted_start(self, OWN)
        noted_start(self, OTHER)
        other = self.write_transcript("bbbb", prompts_at(began, began + 3600))
        first_copied(self, other)
        own = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        first_copied(self, own)
        self.refused(OTHER)
        started.note_end(self.host, OTHER, self.written(other, own), 2)
        started.note_end(self.host, OWN, self.written(other, own), 2)
        for path in (own, other):
            summary = views.made_trace(self.host, path).view.summary()
            # Neither is said to be another's, least of all its own: the
            # view counts what both did, and says so
            others = summary["others"]
            assert (others["own_known"], others["sessions"]) == (False, [OTHER, OWN])
            assert summary["tally"]["doors"]["denied"] == 1

    def test_a_session_between_two_of_its_own_in_their_container_is_another(self):
        # Its session on Monday, one of another conversation on Tuesday,
        # its own carried on on Wednesday, each alone and all in the one
        # container a project's sessions take
        began = time.time()
        own = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        other = self.write_transcript("bbbb", prompts_at(began, began + 3600))
        for path in (own, other):
            noted_start(self, OWN)
            first_copied(self, path)
            if path == other:
                self.refused(OWN)
            started.note_end(self.host, OWN, self.written(path), 1)
        noted_start(self, OWN)
        added = state.stamp_now()
        os.utime(copy_path(self.host, own), (added, added))
        started.note_end(self.host, OWN, self.written(own), 1)
        _, tuesday, _ = started.noted_stays(self.host)
        view = views.made_trace(self.host, own).view
        summary = view.summary()
        others = summary["others"]
        assert (others["own_known"], others["sessions"]) == (True, [OWN])
        # Its start and the signature it was refused
        assert others["counted"] == {"all": 1, "count": 2}
        assert others["alike"] == [
            {"name": OWN, "from": tuesday.start, "to": tuesday.over}
        ]
        assert summary["tally"]["doors"] == {"uses": {}, "denied": 0}
        assert summary["troubles"] == {"events": 0}

    def test_its_session_whose_start_went_by_its_age_is_not_another(self):
        # A line of the record goes by when it was added: the start of a
        # long session before the rest of what was noted of it. The
        # conversation is carried on in a second session of that container
        began = time.time()
        own = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        noted_start(self, OWN)
        first_copied(self, own)
        self.refused(OWN)
        started.note_end(self.host, OWN, self.written(own), 1)
        noted_start(self, OWN)
        added = state.stamp_now()
        os.utime(copy_path(self.host, own), (added, added))
        self.refused(OWN)
        started.note_end(self.host, OWN, self.written(own), 1)
        first, _ = started.noted_stays(self.host)
        for record in self.host.state.aged_records():
            record.let_go_of_older(first.start + 0.5 + state.DAY, 1)
        assert len(started.noted_stays(self.host)) == 1
        summary = views.made_trace(self.host, own).view.summary()
        assert summary["others"]["counted"] == {"all": 0, "count": 0}
        # The signature each of its sessions was refused
        assert summary["tally"]["doors"]["denied"] == 2

    def test_one_carried_on_in_a_session_that_runs_alone_says_no_other(self):
        began = time.time()
        own = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        noted_start(self, OWN)
        first_copied(self, own)
        started.note_end(self.host, OWN, self.written(own), 1)
        # The second runs, its launcher adds to the copy
        noted_start(self, OWN)
        added = state.stamp_now()
        os.utime(copy_path(self.host, own), (added, added))
        self.refused(OWN)
        others = views.made_trace(self.host, own).view.summary()["others"]
        # Both are its own, and there is no other session
        assert (others["own_known"], others["sessions"]) == (True, [])
        assert others["counted"] == {"all": 0, "count": 0}
