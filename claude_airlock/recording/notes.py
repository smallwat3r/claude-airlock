"""What the launcher notes of the sessions as they run: a record of Lines
of its state directory (see state.py), a file for each project with a
line per note, each with when it was, the project and the session it is
of, by its container.

The uses of the doors are one (see doors.py), what a chat found changed in
what Claude Code says another (see changes.py). Such a file is the
launcher's own, never mounted into a session. It is still read with care,
a line that does not hold up is passed over: several launchers write it at
once, and what a note holds may have been chosen by a session."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

from ..files import stamp_settled, stat_stamp
from ..state import Lines, T, stamped

# The longest line a note is added as: what it says can be a session's to
# choose in part (the plugins a project's settings switch on, what a door
# was asked, what claude said), and a record is read whole by what shows
# it. Thousands of lines are kept, and the longest of a launcher's own is a
# few kB. Of a note that would be longer, what is no short value (see
# _short) is left out and named under LEFT_OUT, for what reads it to say,
# and every value when that is still too long. Well within the longest
# line of a record, see LONGEST_LINE of state.py.
LONGEST_NOTE = 32 << 10
LEFT_OUT = "left_out"
# A text of a note that is kept in one that is too long, see _short
SHORT_TEXT = 200


@dataclass(frozen=True)
class Notes:
    """A record of notes, see Lines of state.py."""

    record: Lines

    def add(self, project: str, session: str, **said: object) -> None:
        """Add a note of a session to the record, stamped with when as
        Lines.add does, the oldest go past what is kept. No longer than
        LONGEST_NOTE: of one that would be, each value that is no short
        one is left out and named, see LEFT_OUT, and every value when that
        is still too long. Raises OSError when it cannot be written."""
        note = {"project": project, "session": session}
        # What is said of it does not stand in for whose it is
        line = json.dumps({**said, **note})
        if len(line) > LONGEST_NOTE:
            kept = {name: value for name, value in said.items() if _short(value)}
            left = sorted(name for name in said if name not in kept)
            if len(json.dumps({**kept, LEFT_OUT: left, **note})) > LONGEST_NOTE:
                kept, left = {}, sorted(said)
            said = {**kept, LEFT_OUT: left}
        self.record.add({**said, **note})

    def read(
        self, project: str, start: float, end: float, session: str | None = None
    ) -> list[dict]:
        """The notes of a project's sessions between two times, in the
        order they were added, from the first as a note is stamped (see
        stamped). Those of one session when it is named. None of a record
        that cannot be read, see Lines.unread."""
        since = stamped(start)
        found = []
        for said in self.record.read():
            try:
                when = float(said[T])
            except (ValueError, KeyError, TypeError):
                continue
            if (
                said.get("project") == project
                and since <= when <= end
                and session in (None, said.get("session"))
            ):
                found.append(said)
        return found


def _short(value: object) -> bool:
    """Whether a value of a note is kept in one that is too long: a
    switch, a number, or a text no longer than SHORT_TEXT. Not a list or
    an object, which can hold any number of them."""
    if isinstance(value, str):
        return len(value) <= SHORT_TEXT
    return value is None or isinstance(value, (bool, int, float))


class NewNotes:
    """The notes added to a record since it was last looked at, for what
    follows the sessions as they run. From when it is made: what was
    noted before is a trace's to show. The record is read again only
    once its file changed, by its stamp (see stat_stamp): it is looked at
    every second, and holds thousands of lines."""

    def __init__(self, notes: Notes, project: str, session: str | None = None):
        self._notes = notes
        self._project = project
        self._session = session
        # The time of the note given last, and how many of that very time
        # were given, several can be noted in one moment. From now as a
        # note is stamped (see stamped): one added later in the same
        # millisecond is stamped before now, and would be read again at
        # every look as if it were new
        self._since = stamped(time.time())
        self._given = 0
        # The stamp of the file as it was last read, none before that and
        # while it changed too lately for the stamp to tell it from what
        # is written next, see stamp_settled
        self._read_as: tuple[int, ...] | None = None

    def poll(self) -> list[dict]:
        """The notes added since the last time, none when the file has
        the stamp it had when it was last read."""
        try:
            about = os.stat(self._notes.record.path)
        except OSError:
            return []
        stamp = stat_stamp(about)
        if stamp == self._read_as:
            return []
        self._read_as = stamp if stamp_settled(about) else None
        new = []
        at_since = 0
        read = self._notes.read
        for note in read(self._project, self._since, float("inf"), self._session):
            when = float(note[T])
            if when == self._since:
                at_since += 1
                if at_since <= self._given:
                    continue
                self._given = at_since
            elif when > self._since:
                self._since, self._given, at_since = when, 1, 1
            # One noted out of order is given, the place is kept
            new.append(note)
        return new
