"""What the events of sessions go through before they are shown, in a
trace and in what follows the sessions as they run: put in the order they
happened, each thing on the network said to be made during the tool call
that ran then, and those that were asked for chosen."""

from __future__ import annotations

import itertools
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..events import Event, Kind, Stage, Who, labelled
from .calls import call_label
from .layout import shown_what, went_wrong

# Of the call a connection is said to be made during
DURING_WIDTH = 60
# Seconds for which the timeline remembers a call that has ended, for the
# events of the network that are read later than they happened
TIMELINE_SLACK = 30.0
# No more calls than this are remembered, the ones started first go: a
# call whose result never comes is never known to have ended
MOST_CALLS = 10_000
# How many of those, the latest noted, the calls running when something
# happened on the network are looked for among, and how many of the
# running ones its during names, the latest started, the others counted:
# a session can leave thousands running, and every connection is marked
MOST_LOOKED_AT = 1000
MOST_DURING = 100

# What an event comes with, where it is not alone: the transcript it is
# from, for what follows several sessions


@dataclass(frozen=True)
class Filter:
    """Which events are shown, all of them unless told otherwise: with
    --only those of the kinds named (what the what column says, bash or
    net), with --failed those that tell of something gone wrong."""

    only: frozenset[str] = frozenset()
    failed: bool = False

    def __bool__(self) -> bool:
        return bool(self.only) or self.failed

    def wants(self, event: Event) -> bool:
        if self.only and not {event.what, shown_what(event.what)} & self.only:
            return False
        return went_wrong(event) or not self.failed

    def header(self) -> list[str]:
        """The line that says what was left out, none when nothing was:
        a trace kept in a file must not pass for a whole one."""
        said = [f"only {', '.join(sorted(self.only))}"] if self.only else []
        said += ["only what went wrong"] if self.failed else []
        return [labelled("shown", ", ".join(said))] if said else []


# The filter that leaves nothing out
EVERYTHING = Filter()


@dataclass
class RunningCall:
    """A tool call as the timeline knows it: from when to when it ran,
    what it is shown by, and whether a result is still to say when it
    ended, see Timeline."""

    started: float
    ended: float
    label: str
    waits: bool = False


class Timeline:
    """Says of each thing on the network which tool call was running when
    it happened, from the events in the order they come. That is not proof
    the call did it, a connection is known by its container and not by the
    command that opened it, but a connection made while one command ran is
    as a rule that command's, and one made while none ran is Claude Code's
    own or that of something left running.

    Live, a call runs until its result comes, and one whose session was
    ended meanwhile has none: it would run for ever, and everything on
    the network from then on be said to be made during it. What follows
    the sessions says what it knows of that: a call the model went on
    without (see Walk), and when the container of each session was
    started (see began), which no call from before runs in.

    Every call is kept, also one under the id of a call noted before: a
    transcript is the session's to add to, and a line written later
    under the id of the call that made a connection is not to take that
    call's place. A result ends the calls under its id that wait for
    one, and no other: one that ended already keeps its end."""

    def __init__(self) -> None:
        # By their ids, the id noted under last at the end, each with the
        # calls noted under it in their order
        self._calls: dict[str, deque[RunningCall]] = {}
        # How many calls are kept, of all ids
        self._kept = 0
        # The latest time seen, the events of the network can come late
        self._now = 0.0
        # From when the calls are next looked through for those to let
        # go of, not with every one of them
        self._next_look = 0.0
        # When the container of each session was started, by its name
        self._began: dict[str, float] = {}

    def began(self, container: str, when: float) -> None:
        """Note when the container of a session was started. A call that
        was issued before is not what anything in that container was
        made during: it is of an earlier one, whose transcript the
        session goes on in, and has no result when that one was ended
        while it ran."""
        self._began[container] = when

    def let_go(self) -> None:
        """Let go of every call, for what goes on in another transcript:
        when the containers were started is still known."""
        self._calls.clear()
        self._kept = 0

    def take(self, event: Event) -> None:
        """Note a tool call or its result, or mark an event of the
        network, or a file of secrets opened, with the calls running at
        its time."""
        fields = event.fields
        # No later than it is: an entry is the session's to date, and one
        # dated ahead would have all that is read after it be too long ago
        self._now = max(self._now, min(event.when, time.time()))
        call = fields.get("id")
        if event.call and isinstance(call, str):
            self._note(event, call)
        elif (
            event.kind is Kind.NET
            # A connection when it is made, not what comes of it later
            and fields.get("stage") not in (Stage.OUTCOME, Stage.PROGRESS)
            # Not what Claude Code sends to the model, which no call makes
            and not fields.get("model_api")
        ) or event.kind is Kind.SECRET:
            self._mark(event)

    def _note(self, event: Event, call: str) -> None:
        fields = event.fields
        stage = fields.get("stage")
        if stage == Stage.RESULT:
            for ran in self._calls.get(call, ()):
                if ran.waits:
                    ran.ended, ran.waits = event.when, False
            return
        # Live a call runs until its result comes. In a transcript that
        # is all there it ran for as long as its result says, and one
        # whose result does not say is not known to have run at all,
        # unless a result told apart from it comes (of the other part of
        # a transcript lines were taken out of).
        seconds = fields.get("seconds")
        length = seconds if isinstance(seconds, (int, float)) else None
        ended = float("inf") if stage == Stage.CALL else event.when + (length or 0.0)
        waits = stage == Stage.CALL or length is None
        # As its line has it: one taken out of the transcript says so
        # here too
        named = "  ".join([call_label(event) or fields["tool"], *event.notes])
        ran = RunningCall(event.when, ended, named[:DURING_WIDTH], waits)
        # Among the latest noted, as a call of its own, next to those
        # noted under its id before
        noted = self._calls.pop(call, None) or deque()
        noted.append(ran)
        self._calls[call] = noted
        self._kept += 1
        self._forget()

    def _forget(self) -> None:
        """Let go of the calls that ended too long ago to be the one
        anything read from now on was made during, and of the oldest
        past MOST_CALLS: of the id noted under longest ago, the first
        noted. As calls are noted, not as the network is marked: what
        follows a session without a capture marks nothing, and still runs
        for as long as the session does."""
        if self._now >= self._next_look:
            self._next_look = self._now + TIMELINE_SLACK
            forgotten = self._now - TIMELINE_SLACK
            for call, noted in list(self._calls.items()):
                left = deque(ran for ran in noted if ran.ended >= forgotten)
                self._kept -= len(noted) - len(left)
                if left:
                    self._calls[call] = left
                else:
                    del self._calls[call]
        while self._kept > MOST_CALLS:
            oldest = next(iter(self._calls))
            noted = self._calls[oldest]
            noted.popleft()
            self._kept -= 1
            if not noted:
                del self._calls[oldest]

    def _mark(self, event: Event) -> None:
        if event.when < self._now - TIMELINE_SLACK:
            # Too long ago to tell: the calls of then are forgotten
            return
        container = event.fields.get("container")
        since = self._began.get(container, 0.0) if isinstance(container, str) else 0.0
        latest_noted = itertools.islice(
            (
                (call, ran)
                for call, noted in reversed(self._calls.items())
                for ran in reversed(noted)
            ),
            MOST_LOOKED_AT,
        )
        running = [
            (call, ran)
            for call, ran in latest_noted
            if since <= ran.started <= event.when <= ran.ended
        ]
        # In the order they were noted
        running.reverse()
        named = running
        if len(running) > MOST_DURING:
            named = sorted(running, key=lambda found: found[1].started)[-MOST_DURING:]
            event.fields["during_more"] = len(running) - MOST_DURING
        # Each id once, those of two calls under it are one in --json
        event.fields["during"] = list(dict.fromkeys(call for call, _ in named))
        if not running:
            event.notes.append("(no call running)")
            return
        # The one started last: the others are what it runs within, a
        # subagent for one
        _, latest = max(running, key=lambda found: found[1].started)
        more = f" (+{len(running) - 1} more)" if len(running) > 1 else ""
        event.notes.append(f"during: {latest.label}{more}")


def ordered[Found](
    found: Iterable[Found],
    event: Callable[[Found], Event],
    timeline: Timeline,
    chosen: Filter,
) -> list[Found]:
    """What was found in the order it happened, each event of it taken by
    the timeline, and of that what is chosen. Every event goes by the
    timeline, one that is not shown may be the call another was made
    during."""
    # Stable, so what a transcript has at the same time keeps its order
    in_order = sorted(found, key=lambda one: event(one).when)
    for one in in_order:
        timeline.take(event(one))
    return [one for one in in_order if chosen.wants(event(one))]


def record_event(when: float, lines: list[str]) -> Event:
    """What is said above the events as one of them, for JSON Lines,
    which has no other place for it: the lines as they are. Among them
    is what says that a record is not all there (a transcript CHANGED or
    NOT ALL COPIED, a capture STOPPED or INCOMPLETE), which the events
    read as if nothing were missing do not tell."""
    return Event(when, Who.SANDBOX, Kind.RECORD, [], {"lines": lines})


def wants_record(chosen: Filter) -> bool:
    """Whether the lines above the events are given with them: also
    with --failed, they say what is missing, and not with --only unless
    it names them."""
    return not chosen.only or Kind.RECORD in chosen.only
