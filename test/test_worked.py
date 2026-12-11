"""What a making works out, kept for the next making of the same thing
(report/worked.py)."""

from __future__ import annotations

import pytest

from claude_airlock.report.worked import ENTRY_HELD, Worked


class Counted:
    """Values of a Worked, each a list of its key, with the keys each was
    worked out anew for."""

    def __init__(self, worked: Worked[str, list[str]]) -> None:
        self.worked = worked
        self.made: list[str] = []

    def of(self, key: str) -> list[str]:
        def work() -> list[str]:
            self.made.append(key)
            return [key]

        return self.worked.of(key, work)


class WorkedTest:
    def test_what_the_last_making_worked_out_is_given_again(self):
        counted = Counted(Worked())
        with counted.worked.making():
            first = counted.of("a")
            counted.of("b")
            assert counted.of("a") is first
        with counted.worked.making():
            assert counted.of("a") is first
            counted.of("c")
        assert counted.made == ["a", "b", "c"]

    def test_what_a_making_did_not_ask_for_is_let_go_of(self):
        counted = Counted(Worked())
        with counted.worked.making():
            counted.of("a")
        with counted.worked.making():
            counted.of("b")
        assert len(counted.worked) == 1
        with counted.worked.making():
            counted.of("a")
        assert counted.made == ["a", "b", "a"]

    def test_a_making_that_fails_keeps_what_it_asked_for_alone(self):
        counted = Counted(Worked())
        with counted.worked.making():
            counted.of("a")
            counted.of("b")

        def failing() -> None:
            with counted.worked.making():
                counted.of("a")
                raise RuntimeError

        with pytest.raises(RuntimeError):
            failing()
        with counted.worked.making():
            counted.of("a")
            counted.of("b")
        assert counted.made == ["a", "b", "b"]

    def test_once_a_value_is_given_once_a_making(self):
        # What tells values apart by what they are has each of its own
        counted = Counted(Worked(once=True))
        with counted.worked.making():
            first, second = counted.of("a"), counted.of("a")
        assert first == second
        assert first is not second
        with counted.worked.making():
            again = counted.of("a"), counted.of("a")
        assert again[0] is second
        assert again[1] is not second
        assert counted.made == ["a", "a", "a"]

    def test_what_is_held_for_the_next_is_counted(self):
        # Each value with what its entry holds besides
        worked: Worked[str, str] = Worked(once=True, size=len)
        with worked.making():
            worked.of("a", lambda: "xx")
            worked.of("b", lambda: "yyy")
            # The first of the two is the making's alone
            worked.of("a", lambda: "zzzz")
        assert worked.bytes == 7 + 2 * ENTRY_HELD
        with worked.making():
            worked.of("b", lambda: "")
        assert worked.bytes == 3 + ENTRY_HELD

    def test_nothing_is_worked_out_outside_a_making(self):
        # Nothing would let it go
        counted = Counted(Worked())
        with pytest.raises(RuntimeError, match="outside a making"):
            counted.of("a")
        assert (len(counted.worked), counted.made) == (0, [])

    def test_a_making_within_a_making_is_refused(self):
        # It would let go of what the other worked out
        counted = Counted(Worked())
        with counted.worked.making():
            first = counted.of("a")
            within = pytest.raises(RuntimeError, match="within a making")
            with within, counted.worked.making():
                pass
            assert counted.of("a") is first
        with counted.worked.making():
            assert counted.of("a") is first
        assert counted.made == ["a"]
