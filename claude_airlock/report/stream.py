"""What the events of sessions go through before they are shown, in a
trace and in what follows the sessions as they run: put in the order they
happened, each thing on the network said to be made during the tool call
that ran then, and those that were asked for chosen."""

from __future__ import annotations

import bisect
import itertools
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime

from ..budget import Budget
from ..events import Event, Kind, Stage, Who, Wrong, labelled
from .layout import shown_what, went_wrong
from .transcripts.calls import call_label
from .transcripts.entries import Dated, Dating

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
# What the events of a line of a transcript dated before a line ahead of
# it say of themselves, and those of one dated after now, see Placing,
# and the field each is said by in --json
DATED_BACK = "DATED BACK, written after a line dated {}"
DATED_AHEAD = "DATED AHEAD, later than now"
DATED_BACK_FIELD = "dated_back"
DATED_AHEAD_FIELD = "dated_ahead"
# What a connection made while a call of a line dated back says it ran
# says after the call it was made during, and the field that says so
DURING_DATED_BACK = "(a call DATED BACK says it ran then too)"
DURING_DATED_BACK_FIELD = "during_dated_back"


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
    one, and no other: one that ended already keeps its end.

    Nor is a call of a line dated back or ahead (see Placing): when it
    ran is not known. What happened on the network while one dated back
    says it ran says so after the call it is said to be made during:
    either that line was written later than it says, or one ahead of it
    was dated ahead of when it was written, as it can be up to now, and
    the call named may not be the one that ran then.

    How many calls there are, how they are dated and how long each runs
    is the session's to write, so what an event costs here does not go by
    them: the calls are looked through for those to let go of as often
    as it takes to cost what was noted since (see _forget), and for
    those running among the latest noted alone (see _mark). Within a
    budget, that of a trace, nothing is taken once its time is up: what
    happened on the network from then on is counted, see unmarked."""

    def __init__(self, within: Budget | None = None) -> None:
        # By their ids, the id noted under last at the end, each with the
        # calls noted under it in their order
        self._calls: dict[str, deque[RunningCall]] = {}
        # How many calls are kept, of all ids
        self._kept = 0
        # The latest time seen, the events of the network can come late
        self._now = 0.0
        # From when the calls are next looked through for those to let
        # go of, not with every one of them, how many the last look left
        # kept and how many were noted since, see _forget
        self._next_look = 0.0
        self._left_kept = 0
        self._noted_since = 0
        # The latest calls noted as _mark looks through them, none once
        # one more is noted or some are let go of, see _latest_noted
        self._latest: list[tuple[str, RunningCall]] | None = None
        # What the events are taken within, none for no bound, and how
        # many things on the network were not held against the calls
        # once its time was up
        self._within = within
        self.unmarked = 0
        # When the container of each session was started, by its name
        self._began: dict[str, float] = {}
        # When the calls of lines dated back say they ran, as spans that
        # do not meet, by where each starts and where each ends, see
        # dated_back
        self._back_from: list[float] = []
        self._back_to: list[float] = []

    def dated_back(self, spans: Iterable[tuple[float, float]]) -> None:
        """Note when the calls of lines of the transcripts dated back say
        they ran, see Placing: all of them, before the events are
        taken."""
        starts: list[float] = []
        ends: list[float] = []
        noted = zip(self._back_from, self._back_to, strict=True)
        for start, end in sorted([*noted, *spans]):
            if ends and start <= ends[-1]:
                ends[-1] = max(ends[-1], end)
            else:
                starts.append(start)
                ends.append(end)
        self._back_from, self._back_to = starts, ends

    def _over_dated_back(self, when: float) -> bool:
        """Whether a call dated back says it ran at a time, see
        dated_back."""
        at = bisect.bisect_right(self._back_from, when) - 1
        return at >= 0 and when <= self._back_to[at]

    def began(self, container: str, when: float) -> None:
        """Note when the container of a session was started. A call that
        was issued before is not what anything in that container was
        made during: it is of an earlier one, whose transcript the
        session goes on in, and has no result when that one was ended
        while it ran."""
        self._began[container] = when

    def let_go(self) -> None:
        """Let go of every call, for what goes on in another transcript,
        whose calls are looked through as those of a timeline that held
        none (see _forget): when the containers were started is still
        known."""
        self._calls.clear()
        self._kept = self._left_kept = self._noted_since = 0
        self._latest = None

    def take(self, event: Event) -> None:
        """Note a tool call or its result, or mark an event of the
        network, or a file of secrets opened, with the calls running at
        its time. Neither once the time of what it is taken within is
        up: a call not noted would have what came during it marked as
        made during none, so from then on nothing is marked, and what
        would be is counted."""
        fields = event.fields
        if fields.get(DATED_BACK_FIELD) or fields.get(DATED_AHEAD_FIELD):
            # Of a line whose time is not when it was written, see Placing
            return
        marked = _made_during_calls(event)
        if self._within is not None and self._within.spent is not None:
            self.unmarked += marked
            return
        # No later than it is: an entry is the session's to date, and one
        # dated ahead would have all that is read after it be too long ago
        self._now = max(self._now, min(event.when, time.time()))
        call = fields.get("id")
        if event.call and isinstance(call, str):
            self._note(event, call)
        elif marked:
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
        self._noted_since += 1
        self._latest = None
        self._forget()

    def _forget(self) -> None:
        """Let go of the calls that ended too long ago to be the one
        anything read from now on was made during, and of the oldest
        past MOST_CALLS: of the id noted under longest ago, the first
        noted. As calls are noted, not as the network is marked: what
        follows a session without a capture marks nothing, and still runs
        for as long as the session does.

        The look for those that ended goes through every call kept. It
        is taken no sooner than TIMELINE_SLACK after the last one, by
        the times the events give, nor before as many calls were noted
        as that one left kept: a session dates its lines as it likes,
        each past the slack after the one before with every result
        last, and a look at each call would go through all of them. So
        a look costs what was noted since the last. A call that ended
        is kept the longer for it, which changes nothing it is said of:
        it ended before anything that is marked from now on. It is one
        of those looked through meanwhile, in the place of an earlier
        one where more than MOST_LOOKED_AT are kept."""
        if self._now >= self._next_look and self._noted_since >= self._left_kept:
            self._next_look = self._now + TIMELINE_SLACK
            forgotten = self._now - TIMELINE_SLACK
            for call, noted in list(self._calls.items()):
                left = deque(ran for ran in noted if ran.ended >= forgotten)
                self._kept -= len(noted) - len(left)
                if left:
                    self._calls[call] = left
                else:
                    del self._calls[call]
            self._left_kept, self._noted_since = self._kept, 0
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
        running = [
            (call, ran)
            for call, ran in self._latest_noted()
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
        else:
            # The one started last: the others are what it runs within, a
            # subagent for one
            _, latest = max(running, key=lambda found: found[1].started)
            more = f" (+{len(running) - 1} more)" if len(running) > 1 else ""
            event.notes.append(f"during: {latest.label}{more}")
        if self._over_dated_back(event.when):
            event.notes.append(DURING_DATED_BACK)
            event.fields[DURING_DATED_BACK_FIELD] = True

    def _latest_noted(self) -> list[tuple[str, RunningCall]]:
        """The latest MOST_LOOKED_AT calls noted, the latest first, each
        with its id: listed once for all that is marked until one more
        is noted or some are let go of. A session can make any number of
        connections between two calls, and each is held against these."""
        if self._latest is None:
            noted = (
                (call, ran)
                for call, of_id in reversed(self._calls.items())
                for ran in reversed(of_id)
            )
            self._latest = list(itertools.islice(noted, MOST_LOOKED_AT))
        return self._latest


def _made_during_calls(event: Event) -> bool:
    """Whether an event is of what is said to be made during the calls
    running then, see Timeline: a file of secrets opened, and what
    happened on the network."""
    if event.kind is Kind.SECRET:
        return True
    return (
        event.kind is Kind.NET
        # A connection when it is made, not what comes of it later
        and event.fields.get("stage") not in (Stage.OUTCOME, Stage.PROGRESS)
        # Not what Claude Code sends to the model, which no call makes
        and not event.fields.get("model_api")
    )


def ordered[Found](
    found: Iterable[Found],
    event: Callable[[Found], Event],
    timeline: Timeline,
    chosen: Filter,
    placed: Callable[[Found], float] | None = None,
) -> list[Found]:
    """What was found in the order it happened, each event of it taken by
    the timeline, and of that what is chosen. Every event goes by the
    timeline, one that is not shown may be the call another was made
    during. By the time of each event, or where each is placed when
    that is given, see Placing."""
    # Stable, so what a transcript has at the same time keeps its order
    in_order = sorted(found, key=placed or (lambda one: event(one).when))
    for one in in_order:
        timeline.take(event(one))
    return [one for one in in_order if chosen.wants(event(one))]


def _a_call(event: Event) -> bool:
    """Whether an event is of a call as it was issued, not of a result
    told apart from it."""
    return event.call and event.fields.get("stage") != Stage.RESULT


def _ran(call: Event) -> tuple[float, float]:
    """From when to when a call of a transcript that is all there says
    it ran, by the times of its line and of the line of its result."""
    seconds = call.fields.get("seconds")
    length = seconds if isinstance(seconds, (int, float)) else 0.0
    return call.when, call.when + max(length, 0.0)


class Placing:
    """Where the events of a trace go among each other: those of a
    transcript in the order its lines were written, the others at their
    time. A session can add lines to its transcript dated as it likes:
    two written last and dated back would be told as having happened in
    the middle, and a connection made then said to be made during their
    call. So the events of each line are placed at the time it gives, or
    at the latest of the lines ahead of it where it gives one before
    that, see written_order. Those of a line dated back by more than a
    session's lines come out of their order, or ahead of now, say so
    (DATED_BACK, DATED_AHEAD) and go wrong: their time is shown as the
    line gives it, it is not taken for when the session ran (see
    entry_times), and nothing is said to be made during their call. Not
    those of what Claude Code dates back itself, what was queued while
    claude worked, which are placed where it was given all the same.

    What is walked apart, what was put in a transcript and what was
    taken out of it, is placed at its time: each of it says already that
    it is not what the launcher copied."""

    def __init__(self, now: float | None = None) -> None:
        self._now = time.time() if now is None else now
        # Each event found with where it is placed
        self._found: list[tuple[float, Event]] = []
        # When the calls of lines dated back say they ran, see
        # Timeline.dated_back
        self._back: list[tuple[float, float]] = []
        # How many lines are dated back, and ahead
        self.back = 0
        self.ahead = 0

    def written(self, lines: Iterable[tuple[Dating, list[Event]]]) -> None:
        """Place the events of the lines of a transcript, each with how
        it is dated, in the order of its lines."""
        # The lines dated ahead before any in order, placed with the first
        first: list[Event] = []
        for dating, events in lines:
            ahead = dating.ahead
            # Each line counted by the time it gives, not one dated as
            # the line before it
            dates = dating.stamp is not None
            if dating.dated is Dated.AHEAD:
                self._said(events, DATED_AHEAD, DATED_AHEAD_FIELD)
                self.ahead += dates
                if ahead is None:
                    first += events
                    continue
                placed = ahead
            elif ahead is None:
                placed = dating.when
            else:
                placed = max(dating.when, ahead)
                if dating.dated is Dated.BACK and not dating.queued:
                    stamp = f"{datetime.fromtimestamp(ahead):%Y-%m-%d %H:%M:%S}"
                    self._said(events, DATED_BACK.format(stamp), DATED_BACK_FIELD)
                    self.back += dates
                    self._back += map(_ran, filter(_a_call, events))
            self._found += ((placed, event) for event in [*first, *events])
            first.clear()
        self._found += ((self._now, event) for event in first)

    def happened(self, events: Iterable[Event]) -> None:
        """Place events at their time."""
        self._found += ((event.when, event) for event in events)

    @staticmethod
    def _said(events: list[Event], note: str, field: str) -> None:
        """Have the events of a line say how it is dated, those of the
        session's: not the launcher's word on a line it could not read."""
        for event in events:
            if event.who is Who.SANDBOX:
                continue
            event.notes.append(note)
            event.fields[field] = True
            event.alerts.add(0)
            event.went_wrong(Wrong.PART)

    def ordered(self, timeline: Timeline, chosen: Filter) -> list[Event]:
        """The events placed in order, see ordered: the timeline told
        first when the calls of lines dated back say they ran."""
        timeline.dated_back(self._back)
        found = ordered(
            self._found, lambda one: one[1], timeline, chosen, lambda one: one[0]
        )
        return [event for _, event in found]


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
