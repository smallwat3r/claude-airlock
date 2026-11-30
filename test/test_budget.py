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
