"""The review of a conversation: each file it changed, what became of it,
and all that was done to it as one diff (see composed.py), of the whole
conversation or of one of its turns. Read of what a view keeps of the
file, see Changes.reviewed of sections/changes.py."""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass

from ...budget import Budget
from .composed import How, Step, composed


class Became(enum.StrEnum):
    """What became of a file by the changes of a conversation."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    # Made and removed again
    GONE = "gone"


@dataclass(frozen=True)
class ReviewedFile:
    """A file a conversation changed, for its review: its path, whether it
    is outside the project, the calls that changed it, all of them or
    those of one turn, and what those that did not fail changed (see
    Step), each by the place of its call among all of them."""

    place: int
    path: str
    outside: bool
    changes: dict[int, dict]
    more: int
    steps: list[tuple[int, Step]]

    @classmethod
    def read(cls, place: int, kept: Mapping, turn: int | None) -> ReviewedFile:
        """What a view keeps of a file, see Changes.reviewed."""
        file = kept["file"]
        changes = {
            at: change
            for at, change in enumerate(file["changes"])
            if turn is None or change["turn"] == turn
        }
        steps = [(at, Step.read(step)) for at, step in kept["steps"] if at in changes]
        return cls(place, file["path"], file["outside"], changes, file["more"], steps)

    @property
    def became(self) -> Became:
        """What became of it, as its first and last changes say."""
        if not self.steps:
            return Became.MODIFIED
        made, gone = self.steps[0][1].makes, self.steps[-1][1].removes
        if made:
            return Became.GONE if gone else Became.ADDED
        return Became.DELETED if gone else Became.MODIFIED

    def _head(self, added: int, removed: int) -> dict:
        return {
            "place": self.place,
            "path": self.path,
            "outside": self.outside,
            "became": self.became.value,
            "added": added,
            "removed": removed,
            "changes": len(self.changes),
            "failed": sum(one["failed"] is True for one in self.changes.values()),
            "last": max(one["t"] for one in self.changes.values()),
        }

    def listed(self, within: Budget) -> dict:
        """As the list of the files says it, composed within the time there
        is for all of them."""
        made = composed(self.steps, within)
        return self._head(made.added, made.removed)

    def said(self) -> dict | None:
        """Whole, with its diff: the calls each hunk is of by their place
        among those said with it. None where no call of the turn asked for
        changed it."""
        if not self.changes:
            return None
        made = composed(self.steps)
        return {
            **self._head(made.added, made.removed),
            "parts": made.parts,
            "calls": {str(at): change for at, change in self.changes.items()},
            # What changed it unseen, and what is not in the diff for its size
            "unseen": sum(step.how is How.UNSEEN for _, step in self.steps),
            "left_out": made.left_out + self.more,
        }
