"""The files a conversation changed, worked out of the events of its trace
as they are gone through once: each file with the calls that changed it, in
the order they came, and each call by its number, when it came and in which
turn, its tool, why Claude made it, how many lines it added and removed, and
whether it failed. Those a command changed too, as far as Claude Code noted
them. A view says of them what they all come to (see Changes.said), and
keeps each file apart (see Changes.reviewed) with the steps its changes are
composed of to one diff (see composed.py, and TraceView.review)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import NamedTuple

from ....events import Event, Stage, Who, clean, flat
from ....report.transcripts.calls import PUT_IN, file_path
from ....report.transcripts.kinds import Tool
from ....report.transcripts.outcomes import FILE_TOOLS
from ..composed import MOST_ROWS, How, Step, hunks_read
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
# The most of a trace's changes kept to be composed, as the length of
# their texts, and of one call's, which has no more than MOST_ROWS lines
# either: of what is past it, only that it changed the file is kept
MOST_KEPT = 16 << 20
MOST_OF_A_CALL = 1 << 20


def _counted(tool: str, event: Event, asked: dict) -> tuple[int, int]:
    """The lines a call added and removed, as far as what it was asked
    says: of an edit, as the diff its event holds has it, of a call that
    writes a file whole, the lines it put there, what it took away untold.
    Its result can say more, see Changes._step."""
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

    link: str
    when: float
    turn: int
    tool: str
    why: str
    added: int
    removed: int
    failed: bool | None
    # Whether a subagent made it
    agent: bool = False

    def said(self) -> dict:
        return {
            "link": self.link,
            "t": self.when,
            "turn": self.turn,
            "tool": self.tool,
            "why": self.why,
            "added": self.added,
            "removed": self.removed,
            "failed": self.failed,
            "agent": self.agent,
        }


def _written(tool: str, asked: dict, noted: dict) -> Step:
    """What a call of a tool that writes a file changed in it: by the diff
    Claude Code noted with its result, else, as of a call of a subagent,
    by what it was asked."""
    patch = noted.get("patch") or {}
    makes = patch.get("created") is True
    if hunks := hunks_read(patch.get("diff", ())):
        return Step(How.PATCH, hunks, makes=makes)
    if tool == Tool.WRITE:
        return Step(How.WHOLE, new=clean(asked.get("content", "")), makes=makes)
    if tool == Tool.EDIT:
        old, new = (clean(asked.get(key, "")) for key in ("old_string", "new_string"))
        if not old:
            # Taken for a file that is not there, or holds nothing
            return Step(How.WHOLE, new=new, makes=True)
        return Step(How.SWAP, old=old, new=new, every=asked.get("replace_all") is True)
    if tool in PUT_IN and (put := clean(asked.get(PUT_IN[tool][0], ""))):
        return Step(How.SWAP, new=put)
    return Step(How.UNSEEN)


def _ran(changed: dict) -> Step:
    """What a command changed in a file, as Claude Code noted it with its
    result, see ChangedFile of outcomes.py."""
    hunks = hunks_read(changed.get("diff", ()))
    makes, removes = (changed.get(key) is True for key in ("created", "deleted"))
    how = How.PATCH if hunks else How.UNSEEN
    return Step(how, hunks, makes=makes, removes=removes)


def _lines_in(step: Step) -> tuple[int, int]:
    """The lines the hunks of a step add and remove."""
    lines = [line[:1] for hunk in step.hunks for line in hunk.lines]
    return lines.count("+"), lines.count("-")


def _length(step: Step) -> int:
    """The length of the texts of a step, a line of a hunk with its
    break."""
    held = sum(len(line) + 1 for hunk in step.hunks for line in hunk.lines)
    return held + len(step.old) + len(step.new)


def _lines_held(step: Step) -> int:
    """The lines a step has composed, whatever is in them."""
    held = sum(len(hunk.lines) for hunk in step.hunks)
    return held + step.old.count("\n") + step.new.count("\n")


class Asked(NamedTuple):
    """A call whose result has not come: the file it changes, the place of
    the change among those of the file, and what it was asked."""

    file: FileChanges
    at: int
    asked: dict

    @property
    def change(self) -> Change:
        return self.file.changes[self.at]


@dataclass
class FileChanges:
    """A file and the calls that changed it."""

    path: str
    outside: bool
    changes: list[Change] = field(default_factory=list)
    more: int = 0
    # What each of its changes that did not fail changed, by the place of
    # it among them
    steps: list[tuple[int, Step]] = field(default_factory=list)

    def add(self, change: Change) -> bool:
        """A call that changed it, said or counted alone: whether it is
        said."""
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
        }


@dataclass
class Changes:
    """The files of a trace and their changes, as its events are gone
    through in the order they happened, see add."""

    files: dict[str, FileChanges] = field(default_factory=dict)
    # The calls that changed a file past the most said
    unlisted: int = 0
    # The turns the calls on the files said came in
    turns: set[int] = field(default_factory=set)
    turn: int = 0
    # The changes said whose result has not come, by their number
    running: dict[str, Asked] = field(default_factory=dict)
    # The length of what is kept of the steps of every file
    kept: int = 0

    def add(self, place: int, event: Event) -> None:
        """An event of the trace: a prompt that starts a turn, a call that
        changes a file, or the result of one told apart."""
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
                done.change.failed = values.get("failed") is True
                self._step(done, values)
            self._ran(event)
            return
        self._ran(event)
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
            event.link,
            event.when,
            self.turn,
            tool,
            why_of(event),
            added,
            removed,
            failed,
            event.who is Who.AGENT,
        )
        if not self._changed(changed, change):
            return
        made = Asked(changed, len(changed.changes) - 1, asked)
        if stage == Stage.CALL:
            self.running[event.link] = made
        else:
            self._step(made, values)

    def _step(self, done: Asked, noted: dict) -> None:
        """Keep what a call that did not fail changed, by its result."""
        change = done.change
        if change.failed is False:
            step = _written(change.tool, done.asked, noted)
            if step.hunks:
                change.added, change.removed = _lines_in(step)
            self._keep(done.file, done.at, step)

    def _keep(self, file: FileChanges, at: int, step: Step) -> None:
        """Keep what the change at a place among those of a file changed,
        within MOST_KEPT."""
        length = _length(step)
        long = length > MOST_OF_A_CALL or _lines_held(step) > MOST_ROWS
        if long or self.kept + length > MOST_KEPT:
            step = Step(How.UNSEEN, makes=step.makes, removes=step.removes)
        else:
            self.kept += length
        file.steps.append((at, step))

    def _ran(self, event: Event) -> None:
        """The files a command changed, as its result says them."""
        for noted in event.fields.get("changed") or ():
            path = flat(noted.get("path"))[:PATH_WIDTH]
            file = self._file(path, noted.get("outside"))
            if file is None:
                self.unlisted += 1
                continue
            step = _ran(noted)
            tool = event.fields.get("tool")
            change = Change(
                event.link,
                event.when,
                self.turn,
                tool if isinstance(tool, str) else event.what,
                why_of(event),
                *_lines_in(step),
                # What it changed it did, however it ended
                False,
                event.who is Who.AGENT,
            )
            if self._changed(file, change):
                self._keep(file, len(file.changes) - 1, step)

    def _changed(self, file: FileChanges, change: Change) -> bool:
        """A call that changed a file, counted: whether it is said."""
        self.turns.add(change.turn)
        return file.add(change)

    def _file(self, path: str, outside: object) -> FileChanges | None:
        """The file a call changed, none past the most said."""
        known = self.files.get(path)
        if known is not None:
            return known
        if len(self.files) >= MOST_FILES:
            return None
        made = self.files[path] = FileChanges(path, outside is True)
        return made

    def reviewed(self) -> Iterator[tuple[int, dict]]:
        """What the changes of each file are composed of, by the place of
        the file among them, for a view to keep apart (see views.py)."""
        for place, file in enumerate(self.files.values()):
            steps = [[at, step.as_json()] for at, step in file.steps]
            yield place, {"file": file.said(), "steps": steps}

    def said(self) -> dict:
        """What the changes come to: how many files and calls, and the
        turns they came in."""
        return {
            "files": len(self.files),
            "unlisted": self.unlisted,
            "changes": sum(len(one.changes) + one.more for one in self.files.values()),
            "turns": sorted(self.turns),
        }
