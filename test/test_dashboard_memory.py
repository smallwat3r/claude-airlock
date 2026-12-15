"""What the dashboard holds at the worst of each of its parts, as its
bounds hold it (dashboard/data/memory.py), against the memory of its
container: past it, the container is ended."""

from __future__ import annotations

import dataclasses

from claude_airlock.dashboard.data import conversations, figures, reach
from claude_airlock.dashboard.data.live import MOST_QUEUED_BYTES
from claude_airlock.dashboard.data.memory import MEMORY, Bound, Memory
from claude_airlock.dashboard.host.sidecar import DASHBOARD_MEMORY
from claude_airlock.dashboard.trace.views import TRACE_BYTES
from claude_airlock.report.session_trace import transcripts_bytes
from claude_airlock.report.tails import MOST_HELD


class MemoryTest:
    def test_every_part_at_its_worst_fits_the_container(self):
        # With room for the projects followed live, each follower holding
        # all it may of lines whose end has not come
        assert MEMORY.most <= DASHBOARD_MEMORY << 20

    def test_the_dashboard_holds_to_the_bounds_counted(self):
        assert MEMORY.trace.counted == TRACE_BYTES
        assert MEMORY.figures.counted == figures.FIGURES_BYTES
        # Within what a trace reads its transcripts in, so that what one
        # reads whole the other does
        assert MEMORY.figures.counted == transcripts_bytes(TRACE_BYTES)
        assert MEMORY.remembered.counted == conversations.MOST_REMEMBERED_BYTES
        assert MEMORY.views.counted == conversations.MOST_TRACES_BYTES
        assert MEMORY.reach.counted == reach.REACH_BYTES
        assert MEMORY.streams.counted == MOST_QUEUED_BYTES
        assert MEMORY.follower.counted == MOST_HELD
        # Each of the views the launcher kept within what all may hold
        most_stored = conversations.MOST_TRACES_KEPT * conversations.STORED_HELD
        assert most_stored <= conversations.MOST_TRACES_BYTES

    def test_each_part_counts_at_its_worst(self):
        # One reading runs at a time, of a trace or of figures: the larger
        # counts, and every other part next to it
        nothing = Bound(0, 1.0)
        alone = Memory(
            process=1,
            trace=Bound(10, 0.5),
            figures=Bound(8, 1.0),
            remembered=nothing,
            views=nothing,
            reach=nothing,
            streams=nothing,
            follower=Bound(3, 1.0),
            followed=2,
        )
        assert alone.most == 1 + 8 + 2 * 3
        others = dataclasses.replace(
            alone,
            remembered=Bound(100, 0.75),
            views=Bound(100, 1.25),
            reach=Bound(100, 1.0),
            streams=Bound(4, 1.0),
        )
        assert others.most == alone.most + 75 + 125 + 100 + 4
        # A part that keeps the one thing given last past its count, alone,
        # at the most that one thing counts
        bigger = dataclasses.replace(others, views=Bound(100, 1.25, alone=200))
        assert bigger.most == others.most + 125
