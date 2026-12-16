"""The history of the projects of the machine, for its page: what their
sessions and conversations did, hour by hour, as far back as what is
kept of them goes, no further than LONGEST.

By the hours of the page's own time zone: a page gives how far into an
hour of UTC its hours start (see History), of a time zone whose offset is
not a whole number of hours, and sums the hours into its days and its
hours of the week. An hour is said by its number since the epoch, so
shifted.

Of each hour and project, how long its sandboxes ran (see Run of
catalogue.py), how long Claude worked, the prompts it was given, its
calls and those that failed. Of each hour, project and model, what the
steps of that model used, with what that cost and what the cache saved
it, where Claude Code says what its conversation cost (see Hours of
hours.py)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .catalogue import Project, Run
from .hours import OTHER_MODEL, SLOT, Hours

# Seconds of an hour, and the longest the history goes back: 53 weeks,
# the columns a year's calendar takes
HOUR = 3600
LONGEST = 53 * 7 * 86400
# The most models the history keeps apart, those whose steps cost the
# most: the steps of the others are summed as OTHER_MODEL's
MODELS_APART = 8


@dataclass
class _Did:
    """What a project did in an hour, see the module."""

    sandbox: float = 0.0
    worked: float = 0.0
    prompts: int = 0
    calls: int = 0
    failed: int = 0


@dataclass
class _Spent:
    """What the steps of a model used in an hour, of a project, and what
    those of them whose conversation's cost is known cost and saved."""

    steps: int = 0
    out: int = 0
    new: int = 0
    written: int = 0
    from_cache: int = 0
    cost: float = 0.0
    saved: float = 0.0
    # Steps whose conversation's cost is not known
    unpriced: int = 0


@dataclass
class History:
    """The history of the projects as its parts are added (see add_run
    and add_hours), from since to now, in hours starting shift seconds
    into those of UTC."""

    now: float
    shift: int = 0
    since: float = field(init=False)
    projects: list[Project] = field(default_factory=list)
    places: dict[str, int] = field(default_factory=dict)
    did: dict[tuple[int, int], _Did] = field(default_factory=dict)
    spent: dict[tuple[int, int, str], _Spent] = field(default_factory=dict)
    conversations: int = 0
    unpriced: int = 0

    def __post_init__(self) -> None:
        self.since = self.now - LONGEST

    def hour(self, at: float) -> int:
        """The hour a moment is in."""
        return int((at + self.shift) // HOUR)

    def _project(self, project: Project) -> int:
        """Where a project is among those the rows name."""
        place = self.places.get(project.slug)
        if place is None:
            place = self.places[project.slug] = len(self.projects)
            self.projects.append(project)
        return place

    def _did(self, hour: int, project: int) -> _Did:
        return self.did.setdefault((hour, project), _Did())

    def add_run(self, run: Run) -> None:
        """How long a sandbox ran, until now for one that runs, by the
        hours it ran in. Of one not noted over, nothing: when it ended is
        not known."""
        end = self.now if run.running else run.over
        if end is None:
            return
        start, end = max(run.start, self.since), min(end, self.now)
        project = self._project(run.project)
        at = start
        while at < end:
            hour = self.hour(at)
            upto = min(end, (hour + 1) * HOUR - self.shift)
            self._did(hour, project).sandbox += upto - at
            at = upto

    def add_hours(self, project: Project, hours: Hours) -> None:
        """What a conversation of a project did, by the hours of its
        slots (see hours.py): each slot is in one of them, every time
        zone being a whole number of slots from UTC."""
        index = self._project(project)
        first = int(self.since // SLOT)
        self.conversations += 1
        for slot, work in hours.work.items():
            if slot < first:
                continue
            did = self._did(self.hour(slot * SLOT), index)
            did.worked += work.worked
            did.prompts += work.prompts
            did.calls += work.calls
            did.failed += work.failed
        priced = hours.per_priced
        steps = 0
        for (slot, model), used in hours.used.items():
            if slot < first:
                continue
            key = (self.hour(slot * SLOT), index, model)
            spent = self.spent.setdefault(key, _Spent())
            spent.steps += used.steps
            spent.out += used.out
            spent.new += used.new
            spent.written += used.written
            spent.from_cache += used.from_cache
            steps += used.steps
            if priced is None:
                spent.unpriced += used.steps
            else:
                spent.cost += used.priced * priced
                spent.saved += used.saved * priced
        self.unpriced += priced is None and steps > 0

    def said(self) -> dict:
        """The history as its page is given it: the projects and the
        models the rows name by their place, the work of each hour and
        project, and what each model used then. Hours and projects in
        which nothing was done are left out."""
        models = _models_kept(self.spent)
        spent: dict[tuple[int, int, int], _Spent] = {}
        for (hour, project, model), one in self.spent.items():
            key = (hour, project, models.index(_kept_as(model, models)))
            summed = spent.setdefault(key, _Spent())
            for name in vars(one):
                setattr(summed, name, getattr(summed, name) + getattr(one, name))
        return {
            "shift": self.shift,
            "since": self.since,
            "projects": [
                {"slug": one.slug, "name": one.name, "path": one.path}
                for one in self.projects
            ],
            "models": models,
            "work": [
                [
                    hour,
                    project,
                    round(did.sandbox, 1),
                    round(did.worked, 1),
                    did.prompts,
                    did.calls,
                    did.failed,
                ]
                for (hour, project), did in sorted(self.did.items())
                if did.sandbox or did.worked or did.prompts or did.calls
            ],
            "used": [
                [
                    hour,
                    project,
                    model,
                    one.steps,
                    one.out,
                    one.new,
                    one.written,
                    one.from_cache,
                    round(one.cost, 6),
                    round(one.saved, 6),
                    one.unpriced,
                ]
                for (hour, project, model), one in sorted(spent.items())
            ],
            "conversations": self.conversations,
            "unpriced": self.unpriced,
        }


def _models_kept(spent: dict[tuple[int, int, str], _Spent]) -> list[str]:
    """The models kept apart, those whose steps cost the most, then read
    the most, and OTHER_MODEL where there are more."""
    weight: dict[str, tuple[float, int]] = {}
    for (_, _, model), one in spent.items():
        cost, read = weight.get(model, (0.0, 0))
        weight[model] = (cost + one.cost, read + one.new + one.written + one.from_cache)
    ranked = sorted(weight, key=lambda model: weight[model], reverse=True)
    if len(ranked) <= MODELS_APART:
        return ranked
    apart = [model for model in ranked if model != OTHER_MODEL]
    return [*apart[: MODELS_APART - 1], OTHER_MODEL]


def _kept_as(model: str, kept: list[str]) -> str:
    return model if model in kept else OTHER_MODEL


def history_of(
    now: float,
    shift: int,
    runs: Iterable[Run],
    hours: Iterable[tuple[Project, Hours]],
) -> History:
    """The history of runs and of the hours of conversations of their
    projects, see History."""
    history = History(now, shift)
    for run in runs:
        history.add_run(run)
    for project, one in hours:
        history.add_hours(project, one)
    return history
