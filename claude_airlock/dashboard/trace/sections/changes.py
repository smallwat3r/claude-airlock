"""The files a conversation changed, as its view says them (see views.py),
worked out of the events of its trace as they are gone through once: each
file with the calls that changed it, in the order they came, and each call
by the place of its event, its number, when it came and in which turn, its
tool, why Claude made it, how many lines it added and removed, and whether
it failed. A page asks for them apart from the trace (see Dashboard.section
of api.py), and for what one changed by its event, whose lines hold the
diff of an edit, or what a write put in the file (see calls.py)."""

from __future__ import annotations

from dataclasses import dataclass, field

from ....events import Event, Stage, flat
from ....report.transcripts.calls import PUT_IN, file_path
from ....report.transcripts.outcomes import FILE_TOOLS
from ..ties import why_of
from .turns import starts_turn

# The most files said, the first changed, and of each the most calls
# said, its first: the calls of the others are counted
MOST_FILES = 500
MOST_CHANGES = 200
# The most of a path said, as long as a path can be on Linux
PATH_WIDTH = 4096
# What the lines of an edit's event that add and remove one start with
ADDED = "diff: +"
REMOVED = "diff: -"


def _counted(tool: str, event: Event, asked: dict) -> tuple[int, int]:
    """The lines a call added and removed: of an edit, as the diff its
    event holds says, of a call that writes a file whole, the lines it put
    there, what it took away untold."""
    if tool in PUT_IN:
        put = asked.get(PUT_IN[tool][0])
        return (len(put.splitlines()) if isinstance(put, str) else 0), 0
    added = sum(line.startswith(ADDED) for line in event.lines)
    removed = sum(line.startswith(REMOVED) for line in event.lines)
    return added, removed


@dataclass
class Change:
    """A call that changed a file, see the module. failed: None while its
    result has not come."""

    place: int
    link: str
    when: float
    turn: int
    tool: str
    why: str
    added: int
    removed: int
    failed: bool | None

    def said(self) -> dict:
        return {
            "i": self.place,
            "link": self.link,
            "t": self.when,
            "turn": self.turn,
            "tool": self.tool,
            "why": self.why,
            "added": self.added,
            "removed": self.removed,
            "failed": self.failed,
        }


@dataclass
class ChangedFile:
    """A file and the calls that changed it."""

    path: str
    outside: bool
    changes: list[Change] = field(default_factory=list)
    more: int = 0
    added: int = 0
    removed: int = 0
    last: float = 0.0

    def add(self, change: Change) -> bool:
        """A call that changed it, counted whether or not it is said:
        whether it is."""
        self.added += change.added
        self.removed += change.removed
        self.last = max(self.last, change.when)
        if len(self.changes) >= MOST_CHANGES:
            self.more += 1
            return False
        self.changes.append(change)
        return True

    def said(self) -> dict:
        return {
            "path": self.path,
            "outside": self.outside,
            "changes": [change.said() for change in self.changes],
            "more": self.more,
            "added": self.added,
            "removed": self.removed,
            "failed": sum(change.failed is True for change in self.changes),
            "first": self.changes[0].when if self.changes else None,
            "last": self.last,
        }


@dataclass
class Changes:
    """The files of a trace and their changes, as its events are gone
    through in the order they happened, see add."""

    files: dict[str, ChangedFile] = field(default_factory=dict)
    # The calls that changed a file past the most said
    unlisted: int = 0
    turn: int = 0
    # The changes said whose result has not come, by their number
    running: dict[str, Change] = field(default_factory=dict)

    def add(self, place: int, event: Event) -> None:
        """An event at its place in the trace: a prompt that starts a turn,
        a call that changes a file, or the result of one told apart."""
        if starts_turn(event):
            self.turn += 1
            return
        if not event.call:
            return
        values = event.fields
        stage = values.get("stage")
        if stage == Stage.RESULT:
            done = self.running.pop(event.link, None)
            if done is not None:
                done.failed = values.get("failed") is True
            return
        tool = values.get("tool")
        asked = values.get("input")
        if tool not in FILE_TOOLS or not isinstance(asked, dict):
            return
        path = file_path(asked)
        if path is None:
            return
        changed = self._file(flat(path)[:PATH_WIDTH], values.get("outside_project"))
        if changed is None:
            self.unlisted += 1
            return
        # Of a trace read whole, a call whose result has not come says
        # nothing of how it ended either
        ended = values.get("failed")
        failed = ended if isinstance(ended, bool) and stage != Stage.CALL else None
        added, removed = _counted(tool, event, asked)
        change = Change(
            place,
            event.link,
            event.when,
            self.turn,
            tool,
            why_of(event),
            added,
            removed,
            failed,
        )
        if changed.add(change) and stage == Stage.CALL:
            self.running[event.link] = change

    def _file(self, path: str, outside: object) -> ChangedFile | None:
        """The file a call changed, none past the most said."""
        known = self.files.get(path)
        if known is not None:
            return known
        if len(self.files) >= MOST_FILES:
            return None
        made = self.files[path] = ChangedFile(path, outside is True)
        return made

    def said(self) -> dict:
        """The files, in the order they were first changed, and what they
        all come to."""
        files = self.files.values()
        return {
            "files": [one.said() for one in files],
            "unlisted": self.unlisted,
            "changes": sum(len(one.changes) + one.more for one in files),
            "added": sum(one.added for one in files),
            "removed": sum(one.removed for one in files),
        }
