"""What --trace stats (Stats of report/stats.py) and the dashboard's view
of a trace (Tally of dashboard/trace/traces.py) make of the same events,
compared on every count they share: thousands of them, seeded, made at
random of what the launcher records of a sandbox and of what a session
writes in its transcript, with what a session chooses in them (the paths
it opens, the programs it runs, the names it looks up, the tools it names
after the kinds of the record) and fields missing or of another type.

The record is counted once for both (see RecordTally of tally.py), and
what a trace flagged by its events (see SessionTrace.flags): a count
either side makes again on its own, without a guard the other has, is
found here."""

from __future__ import annotations

import dataclasses
import random
from collections.abc import Callable

import pytest

from claude_airlock.dashboard.trace.traces import Tally, flagged_said
from claude_airlock.events import Event, Kind, Stage, Who, Wrong
from claude_airlock.recording.doors import UNRECORDED
from claude_airlock.recording.net.connection import Went
from claude_airlock.recording.proc import secrets
from claude_airlock.report.records.predicates import proxied_containers
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.stats import Stats
from claude_airlock.report.transcripts.summary import (
    PUT_IN_FIELD,
    REMOVED_FIELD,
    Flagged,
    session_figures,
)
from claude_airlock.settings import EGRESS_PORT

# The seeds, and how many events each makes: thousands in all, within
# what a test takes
SEEDS = range(4)
EVENTS = 2500
# What a session can have the launcher record as a name: of a file it
# opens, a program it runs, a name it looks up, an address it listens
# at, a host it asks the egress proxy for
TEXTS = (
    "",
    "?",
    "None",
    "/",
    "a/b/",
    "..",
    "/bin/sh",
    "/home/sandbox/.ssh/id_rsa",
    "/home/sandbox/.claude/.credentials.json",
    "x" * 300,
    "névé",
    "\x1b[2J",
    "\u202e",
    "a\nb",
    "a (ssh)",
    "a (b",
    "b)",
    "\udc80",
    "refused sign",
    "ssh-agent",
    "secret",
)
# A field the launcher writes, of another type or none
ODD: tuple[object, ...] = (
    None,
    0,
    1,
    -1,
    2**40,
    1.5,
    True,
    False,
    [],
    ["a"],
    {},
    {"a": 1},
)
# What an event of the transcript is named, a call by its tool: a session
# names its tools, after the kinds of the record too
NAMES = (*(kind.value for kind in Kind), "Bash", "Read", "Exec", "secret ", "docker\n")
# The kinds of a use of a door only counted, as SessionUses of doors.py
# writes them, and some it does not
COUNTED = ("sign", "refused sign", "refused", "GET /x", "refusedsign", " refused x")
# What an event says of being taken out of a transcript or put in, as
# session_trace.py marks one (True), and of other types
MARKS = (True, True, 1, "yes", "true", False, None, [True])


@dataclasses.dataclass
class Hostile:
    """Events made at random, see the module."""

    rng: random.Random

    def text(self) -> object:
        """A name of the session's, now and then of another type."""
        return self.rng.choice(TEXTS if self.rng.random() < 0.8 else ODD)

    def some(self, fields: dict[str, Callable[[], object]]) -> dict:
        """Values of those fields, each left out now and then."""
        return {
            name: made() for name, made in fields.items() if self.rng.random() < 0.85
        }

    def secret(self) -> dict:
        kind = self.rng.choice([*secrets.Kind, self.text()])
        return {
            **self.some({"path": self.text, "secret": lambda: kind, "pid": self.text}),
            **self.some(
                {
                    "said": lambda: (
                        secrets.said(kind) if isinstance(kind, str) else kind
                    ),
                    "own": lambda: self.rng.choice([True, False, None, 1, 0, "", "no"]),
                }
            ),
        }

    def program(self) -> dict:
        return self.some({"exe": self.text, "argv": self.text})

    def listener(self) -> dict:
        return self.some(
            {
                "address": self.text,
                "port": lambda: self.rng.choice([8080, "8080", 0, None, self.text()]),
                "open": lambda: self.rng.choice([True, False, 1, "true", None]),
            }
        )

    def lookup(self) -> dict:
        found = self.some({"name": self.text, "error": self.text, "type": self.text})
        if self.rng.random() < 0.3:
            found["flagged"] = self.text()
        return found

    def door(self) -> dict:
        if self.rng.random() < 0.3:
            counted = {
                self.rng.choice(COUNTED): self.rng.randint(1, 9000)
                for _ in range(self.rng.randint(0, 3))
            }
            return {UNRECORDED: counted, "error": "not recorded one by one"}
        return self.some(
            {
                "did": lambda: self.rng.choice(["sign", "list", self.text()]),
                "denied": lambda: self.rng.choice([True, False, None, 1]),
                "path": self.text,
            }
        )

    def network(self) -> dict:
        """A connection, a request through the egress proxy or one made
        to the session, as the launcher writes them, to places a session
        names: what the network's counts read is told by told_of of
        reached.py and Network of stats.py as they are."""
        shape = self.rng.random()
        place = {
            "protocol": "tcp/https",
            "name": self.text(),
            "address": self.rng.choice(["10.0.0.1", "10.0.0.2"]),
            "port": self.rng.choice([443, 80, EGRESS_PORT]),
            "container": self.rng.choice(["claude-a", "claude-b"]),
        }
        if shape < 0.3:
            return {
                **place,
                "url": self.text(),
                "method": self.rng.choice(["CONNECT", "GET"]),
                "denied": self.rng.choice([True, False]),
                "bytes": self.rng.randint(0, 1000),
            }
        if shape < 0.4:
            return {**place, "inbound": True, "stage": self.rng.choice(list(Stage))}
        return {
            **place,
            "transport": "tcp",
            "stage": self.rng.choice([Stage.OPEN, Stage.OUTCOME, Stage.PROGRESS]),
            "outcome": self.rng.choice(list(Went)),
            "bytes_out": self.rng.randint(0, 1000),
            "bytes_in": self.rng.randint(0, 1000),
            **({"flagged": self.text()} if self.rng.random() < 0.1 else {}),
        }

    def makers(self) -> dict[Kind, Callable[[], dict]]:
        """What makes the values of an event of the record, by its kind."""
        return {
            Kind.SECRET: self.secret,
            Kind.EXEC: self.program,
            Kind.LISTEN: self.listener,
            Kind.DNS: self.lookup,
            Kind.SSH_AGENT: self.door,
            Kind.DOCKER: self.door,
            Kind.NET: self.network,
        }

    def event(self, when: float) -> Event:
        """An event of the record, of its kind and now and then with the
        values of another kind as well, or one of a transcript named as
        one, which holds what those hold."""
        makers = self.makers()
        if self.rng.random() < 0.75:
            who, call = Who.SANDBOX, False
            what = self.rng.choice([*makers, *Kind])
        else:
            who = self.rng.choice([Who.USER, Who.CLAUDE, Who.AGENT])
            what, call = self.rng.choice(NAMES), self.rng.random() < 0.5
        maker = makers.get(Kind(what)) if what in Kind else None
        fields = maker() if maker else {}
        if who is not Who.SANDBOX or self.rng.random() < 0.05:
            fields |= self.rng.choice(list(makers.values()))()
        return Event(
            when,
            who,
            str(what),
            [f"line {when}"],
            fields,
            wrong=self.rng.choice(list(Wrong)),
            call=call,
        )


def hostile_events(seed: int) -> list[Event]:
    """EVENTS made at random of a seed, each at a time of its own: the
    record is the launcher's, an event of it is one of its kind at a time
    (see _event_key of stats.py)."""
    made = Hostile(random.Random(seed))  # noqa: S311
    return [made.event(1000.0 + at) for at in range(EVENTS)]


def marked(events: list[Event], seed: int) -> list[Event]:
    """Those events, some of them marked as taken out of a transcript
    or put in, or both, by a value of any type."""
    rng = random.Random(-1 - seed)  # noqa: S311
    for event in events:
        for name in (REMOVED_FIELD, PUT_IN_FIELD):
            if rng.random() < 0.1:
                event.fields[name] = rng.choice(MARKS)
    return events


def traced(events: list[Event]) -> SessionTrace:
    return SessionTrace([], events, session_figures([], "/p"), "", 0, Flagged())


def both(events: list[Event]) -> tuple[dict, Stats]:
    """What the dashboard's view and --trace stats make of a trace of
    those events."""
    tally = Tally(proxied_containers(events))
    for event in events:
        tally.add(event)
    stats = Stats("/p")
    stats.add("0a", traced(events))
    return tally.said(), stats


@pytest.mark.parametrize("seed", SEEDS)
class TalliesTest:
    def test_the_uses_of_the_doors_are_counted_alike(self, seed):
        said, stats = both(hostile_events(seed))
        assert said["doors"]["uses"] == dict(stats.network.doors)
        assert sum(stats.network.doors.values()) > 0

    def test_the_files_of_secrets_opened_are_counted_alike(self, seed):
        said, stats = both(hostile_events(seed))
        opened = stats.network.secrets.totals["opened"]
        assert said["counted"]["secrets"]["count"] == opened > 0

    def test_the_processes_seen_to_run_are_counted_alike(self, seed):
        said, stats = both(hostile_events(seed))
        assert said["counted"]["programs"]["count"] == stats.network.processes > 0

    def test_the_connections_and_those_denied_are_counted_alike(self, seed):
        said, stats = both(hostile_events(seed))
        network = stats.network
        totals = network.destinations.totals
        made = totals["connections"] + totals["requests"] + network.inbound
        assert said["network"]["connections"] == made > 0
        assert said["network"]["denied"] == totals["denied"] > 0

    def test_what_was_taken_out_and_put_in_is_counted_alike(self, seed):
        trace = traced(marked(hostile_events(seed), seed))
        stats = Stats("/p")
        stats.add("0a", trace)
        flagged = flagged_said(trace)
        counted = (flagged["removed"], flagged["put_in"])
        assert counted == (stats.flags.removed, stats.flags.put_in)
        assert min(counted) > 0
        # By the mark the trace gives them alone, True, not by a value
        # that reads as true
        for name, one in zip((REMOVED_FIELD, PUT_IN_FIELD), counted, strict=True):
            assert one < sum(bool(event.fields.get(name)) for event in trace.events)
