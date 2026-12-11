"""The commands of a session as the dashboard lists them (see
dashboard/commands.py): what a search looks through."""

from __future__ import annotations

from claude_airlock.dashboard.commands import made_commands
from claude_airlock.events import Event, Kind, Who


def ran(pid: int, ppid: int, *argv: str, when: float = 1.0, **fields: object) -> Event:
    """A program started, as the record of processes gives it."""
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values | fields)


def test_a_search_looks_through_small_letters_every_python_has_alike():
    # A capital letter Unicode assigned after 15.1, which a Python that
    # knows it lowers and an older one leaves: the views of either are
    # searched alike
    (echo,) = made_commands([ran(10, 1, "echo", "ꟋAΑΣ")]).kept
    assert echo.text.split() == ["echo", "Ɤaας"]
