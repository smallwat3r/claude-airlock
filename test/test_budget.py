"""The budget of work whose size a session decides, see budget.py."""

from __future__ import annotations

from claude_airlock.budget import Budget, Spent


class Clock:
    """A clock the checks move by hand."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class BudgetTest:
    def test_bytes_and_steps_are_taken_until_a_piece_would_spend_them(self):
        budget = Budget(60, most_bytes=10, most_steps=3, clock=Clock())
        assert budget.take(size=4, steps=1)
        assert budget.bytes_left() == 6
        assert budget.take(size=6)
        assert budget.spent is None
        # The piece that would go past is not done, nor anything after it
        assert not budget.take(size=1)
        assert budget.spent is Spent.BYTES
        assert not budget.take(steps=1)
        assert budget.bytes_left() == 0
        assert budget.said() == "past its limit of 10 bytes"

    def test_steps_spend_it_as_bytes_do(self):
        budget = Budget(60, most_steps=2, clock=Clock())
        assert budget.take(steps=2)
        assert not budget.take(steps=1)
        assert budget.spent is Spent.STEPS
        assert budget.said() == "past its limit of 2 steps"

    def test_the_deadline_spends_it_whatever_is_left(self):
        clock = Clock()
        budget = Budget(30, most_bytes=1 << 30, clock=clock)
        assert budget.take(size=1)
        assert budget.spent is None
        clock.now += 30
        assert not budget.take()
        assert budget.spent is Spent.TIME
        assert budget.said() == "past its limit of 30 seconds"
        # Once spent it stays so, a clock going back changes nothing
        clock.now -= 60
        assert budget.spent is Spent.TIME
        assert not budget.take()

    def test_the_user_stops_it_at_the_next_take(self):
        budget = Budget(60, clock=Clock())
        assert budget.take(size=1 << 40)
        budget.stop()
        assert not budget.take()
        assert budget.spent is Spent.STOPPED
        assert budget.said() == "stopped by Ctrl-C"

    def test_a_budget_without_bounds_of_a_kind_takes_any_of_it(self):
        budget = Budget(60, clock=Clock())
        assert budget.take(size=1 << 50, steps=1 << 50)
        assert budget.bytes_left() is None
        assert budget.said() == ""

    def test_a_limit_in_megabytes_is_said_so(self):
        budget = Budget(60, most_bytes=512 << 20, clock=Clock())
        assert not budget.take(size=(512 << 20) + 1)
        assert budget.said() == "past its limit of 512 MB"


class PartTest:
    """A part of a budget for the work that comes first, which stops short
    of what is kept for the work after it."""

    def test_it_stops_short_of_what_is_kept_and_the_work_after_has_it(self):
        budget = Budget(60, most_bytes=100, clock=Clock())
        assert budget.take(size=20)
        part = budget.short_of(30)
        assert part.bytes_left() == 50
        assert part.take(size=40)
        # What the part takes its whole takes too
        assert budget.bytes_left() == 40
        assert not part.take(size=11)
        assert part.spent is Spent.BYTES
        assert part.said() == "past its limit of 50 bytes"
        assert not part.take()
        # Which the work after does not spend, and has what is kept
        assert budget.spent is None
        assert budget.take(size=40)
        assert not budget.take(size=1)
        assert budget.said() == "past its limit of 100 bytes"

    def test_its_steps_leave_the_work_after_going(self):
        budget = Budget(60, most_bytes=100, most_steps=10, clock=Clock())
        assert budget.take(steps=4)
        part = budget.short_of(0)
        assert part.take(steps=6)
        assert not part.take(steps=1)
        assert part.spent is Spent.STEPS
        assert budget.spent is None
        assert budget.take(size=100)

    def test_it_keeps_nothing_past_what_is_left(self):
        budget = Budget(60, most_bytes=10, clock=Clock())
        part = budget.short_of(20)
        assert part.bytes_left() == 0
        assert not part.take(size=1)
        assert budget.take(size=10)
        # Of a budget without a bound of bytes, nor has its part
        unbounded = Budget(60, clock=Clock()).short_of(1 << 30)
        assert unbounded.bytes_left() is None
        assert unbounded.take(size=1 << 40)

    def test_it_has_the_deadline_of_its_whole(self):
        clock = Clock()
        budget = Budget(30, most_bytes=100, clock=clock)
        clock.now += 20
        part = budget.short_of(10)
        clock.now += 10
        assert not part.take()
        assert part.spent is Spent.TIME
        assert part.said() == "past its limit of 30 seconds"
        assert budget.spent is Spent.TIME

    def test_it_is_stopped_with_its_whole(self):
        budget = Budget(60, clock=Clock())
        part = budget.short_of(0)
        budget.stop()
        assert not part.take()
        assert part.spent is Spent.STOPPED

    def test_one_by_time_is_spent_by_the_deadline_and_a_stop_alone(self):
        clock = Clock()
        budget = Budget(30, most_bytes=10, most_steps=1, clock=clock)
        assert not budget.take(size=11)
        part = budget.by_time()
        # Not by what its whole took, nor by what is asked of it
        assert part.take(size=11, steps=2)
        clock.now += 30
        assert not part.take()
        assert part.spent is Spent.TIME
        assert part.said() == "past its limit of 30 seconds"
        stopped = Budget(30, most_bytes=10, clock=clock)
        part = stopped.by_time()
        stopped.stop()
        assert part.spent is Spent.STOPPED
