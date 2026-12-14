"""What the dashboard holds in memory, part by part, in a container that
is ended past its memory (DASHBOARD_MEMORY of sidecar.py) and started
again, RESTARTS times at the most: a session writes as much as it likes
of what the dashboard reads. Each part is held to a bound, counted as
what is read and kept is (see Budget), and the most it took of resident
memory was measured as so many times that count. Each part can be at
its worst at once: what they come to together, with room for the
projects followed live, is what the container is given (see
test_dashboard_memory.py)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...report.session_trace import transcripts_bytes
from ...report.tails import MOST_HELD
from ..trace.views import TRACE_BYTES
from .live import MOST_QUEUED_BYTES


@dataclass(frozen=True)
class Bound:
    """A part of what the dashboard holds: the most bytes it is counted
    at, and the most it was measured to take of resident memory, as so
    many times that. And of one that keeps the one thing it was given
    last past that count, alone, the most that one thing counts."""

    counted: int
    worst: float
    alone: int = 0

    @property
    def most(self) -> int:
        """The most bytes it takes."""
        return math.ceil(max(self.counted, self.alone) * self.worst)


@dataclass(frozen=True)
class Memory:
    """What the dashboard holds, see the module: what the process takes
    before it reads anything, the one reading of the transcripts of a
    conversation that runs at a time, for its trace or for its figures
    (see Conversations), what the makings of the running runs'
    conversations worked out (see Remembering), the views kept (see
    TraceMaker), the reach of one run, read next to a reading (see
    Reaches), what the pages' streams hold (see Hub), and the lines a
    follower holds of each project followed live (see LiveFeed), with
    how many projects there is room for."""

    process: int
    trace: Bound
    figures: Bound
    remembered: Bound
    views: Bound
    reach: Bound
    streams: Bound
    follower: Bound
    followed: int

    @property
    def most(self) -> int:
        """What it holds at the worst of each part, in bytes."""
        reading = max(self.trace.most, self.figures.most)
        held = (self.remembered, self.views, self.reach, self.streams)
        followers = self.followed * self.follower.most
        return self.process + reading + sum(one.most for one in held) + followers


MEMORY = Memory(
    # What the process takes before it reads anything, 89 MB as measured
    # once it imported what it runs
    process=90 << 20,
    # Of resident memory as a trace and its view are made, of the worst
    # transcripts built (results of a few bytes, a line each or a thousand
    # to a line, prompts, calls, a thousand subagents, results of 1 MB):
    # at most 0.86 times its count. Its captures take more of theirs, and
    # can take all the transcripts leave (see CAPTURES_SHARE of
    # session_trace.py): of 300,000 packets each a place of its own,
    # counting 586 MB, the making peaked at 605 MB, 1.03 times, 791 MB at
    # this. Of a conversation counting 527 MB with a capture whose every
    # part is full, given up on as soon as it held more than what that
    # left (see TooManyPackets of pcap.py), the making took 513 MB. Claude
    # Code's take less than half of it: the largest conversation here, 82
    # MB of transcripts, counts 478 MB with the launcher's copies of them
    # and takes 184 MB. The bound is kept where the budget of a trace is
    # made, as nothing of trace/ imports data/
    trace=Bound(TRACE_BYTES, 1.03),
    # Figures are read within what the trace's transcripts are, as those
    # are read (see transcripts_read of session_trace.py), so that what
    # one reads whole the other does. Read so, a transcript counts more
    # than its lines alone, at which the worst transcripts built took at
    # most 0.8 times their count. And they hold a part of what the making
    # of a trace does at the same count, the same reading without its
    # events or its view: no more than 0.86 times, 495 MB at it
    figures=Bound(transcripts_bytes(TRACE_BYTES), 0.86),
    # What is held is no more than what is counted, 0.92 times of it of
    # nothing but lines of a few bytes, about half of Claude Code's
    remembered=Bound(512 << 20, 0.92),
    # As TraceView.bytes counts them, the pages of their databases, which
    # SQLite holds with 7% more: next to nothing else of a view is held,
    # 4 kB of one of 1,000 turns. No more, for the room of the projects
    # followed: a view of a conversation that is not long is made again in
    # a quarter of a second at the most, and one that is long the launcher
    # keeps (see stored.py), which takes a look at its files to open
    # again. The one just kept is kept past it, alone: a view made at the
    # budget of its trace counts 164 MB at the most of the worst
    # transcripts built, and of captures whose every packet is a place of
    # its own 157 MB of 586 MB counted, some 206 MB at the budget
    views=Bound(192 << 20, 1.07, alone=206 << 20),
    # Some 98,000 packets, as many as a trace of the dashboard keeps its
    # captures (see CAPTURES_SHARE of session_trace.py), about one part of
    # a capture at its limit (PACKET_LIMIT of pcap.py), where a capture
    # holds a few thousand as a rule. No more, for the room of the
    # projects followed. Measured, as the process grew, a capture of
    # 300,000 packets, its connections, lookups and flows full, took 525
    # MB to rank its places, and one with every part full 919 MB: past
    # this, each is given up on as soon as it holds more packets than it
    # takes (see TooManyPackets of pcap.py). One of 190,000 packets read
    # whole took 371 MB, about as many megabytes as it counts
    reach=Bound(192 << 20, 1.0),
    # Every page is told the same messages, each held once however many
    # queues hold it, and the queue of the page most behind holds all
    # those the others hold, as live.py counts it
    streams=Bound(MOST_QUEUED_BYTES, 1.0),
    # The lines of the transcripts of a project whose end has not come,
    # as tails.py counts them
    follower=Bound(MOST_HELD, 1.0),
    # How many projects there is room for each with sessions running and
    # its follower at its worst: past them, at the worst of each part,
    # the container is ended
    followed=4,
)
