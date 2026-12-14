"""Every project of the state directory and each of its runs: a run is
one sandbox, from the start its launcher noted to the end it noted (see
started.py), with how it was started and whether it runs now.

The projects are those with a record of starts, each in a directory of
its own under RECORDS (see state.py), and those an earlier version noted
in the one file of every project. Which of the runs runs now is docker's
word (see containers.py): a run not noted over whose container docker
lists as running runs, one docker no longer has was cut short, its
launcher killed, and of one docker did not say, nothing is known.

What is worked out here is kept for a moment and shared by the requests
that come meanwhile (see Catalogue): a page asks every few seconds, and
several pages can be open."""

from __future__ import annotations

import dataclasses
import enum
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ...launcher import Launcher
from ...paths import project_slug
from ...projects import projects_dir
from ...recording.started import STARTED, NotedStay, Start, noted_stays, start_record
from ...settings import Host
from ...state import RECORDS, STARTS, STARTS_FILE, Lines
from .containers import Container, Listing, list_containers

# Seconds a catalogue is kept for the requests that come after it
FRESH_SECONDS = 2.0
# What separates the parts of a run's id: no name of a project's records
# nor of a container has it, see docker_safe_name of paths.py
ID_SEPARATOR = "~"


class Status(enum.StrEnum):
    """What became of a run, as far as is known."""

    # Its container runs
    RUNNING = "running"
    # Its launcher noted it over
    ENDED = "ended"
    # Over without its launcher noting so: another run took its name, or
    # docker no longer has its container. Its launcher was killed.
    CUT_SHORT = "cut-short"
    # Not noted over, and docker did not say
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Project:
    """A project of the state directory, by its path, and the name of its
    records, see project_slug."""

    path: str
    slug: str

    @classmethod
    def at(cls, path: str) -> Project:
        return cls(path, project_slug(path))

    @property
    def name(self) -> str:
        return os.path.basename(self.path.rstrip(os.sep)) or self.path

    def host(self, base: Host) -> Host:
        """The host as a launcher in the project finds it."""
        return dataclasses.replace(base, project_dir=self.path)


@dataclass(frozen=True)
class Run:
    """One sandbox of a project: the container it ran in, when it started
    and was over (none for one not noted over), what became of it, how
    it was started (none of a note that did not say), the transcripts its
    launcher saw written while it ran, by where they were below the
    directory of projects, the session's own first (none of a run not
    noted to end), how many they were, and the launcher docker's label
    names."""

    project: Project
    container: str
    start: float
    over: float | None
    status: Status
    started: Start | None = None
    written: tuple[str, ...] | None = None
    many: int = 0
    launcher: Launcher | None = None

    @property
    def id(self) -> str:
        return ID_SEPARATOR.join(
            (self.project.slug, self.container, str(int(self.start * 1000)))
        )

    @property
    def running(self) -> bool:
        return self.status is Status.RUNNING

    def transcripts(self, base: Host) -> list[Path]:
        """The transcripts noted as the run's, where each is now."""
        top = projects_dir(self.project.host(base))
        return [top / named for named in self.written or ()]


@dataclass(frozen=True)
class Snapshot:
    """The projects and their runs at a moment, the latest run first, with
    what docker listed then."""

    at: float
    projects: tuple[Project, ...]
    runs: tuple[Run, ...]
    listing: Listing

    def run(self, run_id: str) -> Run | None:
        return next((run for run in self.runs if run.id == run_id), None)

    def project(self, slug: str) -> Project | None:
        return next((one for one in self.projects if one.slug == slug), None)

    def runs_of(self, project: Project) -> list[Run]:
        return [run for run in self.runs if run.project == project]

    @property
    def running(self) -> list[Run]:
        return [run for run in self.runs if run.running]


def starts_records(top: str) -> list[Lines]:
    """The record of starts of every project of a state directory, each
    with the file an earlier version kept every project's in."""
    earlier = os.path.join(top, STARTS_FILE)
    directory = os.path.join(top, RECORDS)
    try:
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries if entry.is_dir())
    except OSError:
        names = []
    return [
        Lines(os.path.join(directory, name, STARTS_FILE), STARTS, earlier)
        for name in names
    ]


def known_projects(top: str) -> list[Project]:
    """The projects whose sessions were noted, by the paths the notes
    give, those that are no absolute path passed over: the record is the
    launcher's, and still read with care."""
    paths: set[str] = set()
    for record in starts_records(top):
        for note in record.read():
            path = note.get("project")
            if isinstance(path, str) and os.path.isabs(path):
                paths.add(path)
    return [Project.at(path) for path in sorted(paths)]


def _starts_of(host: Host) -> dict[tuple[str, float], Start]:
    """How each run of a project was started, by its container and the
    time of its start."""
    notes = start_record(host).read(host.project_dir, 0.0, math.inf)
    return {
        (str(note.get("session")), float(note["t"])): Start.from_note(note)
        for note in notes
        if note.get("did") == STARTED
    }


def _status(stay: NotedStay, listing: Listing) -> tuple[Status, Container | None]:
    """What became of a run, and its container as docker listed it."""
    if stay.over is not None:
        # By the launcher's word, not by what its note holds: one of
        # before a launcher named the transcripts names none
        return (Status.ENDED if stay.ended else Status.CUT_SHORT), None
    container = listing.sessions.get(stay.container)
    if not listing.answered:
        return Status.UNKNOWN, None
    if container is not None and container.running:
        return Status.RUNNING, container
    return Status.CUT_SHORT, container


def _runs_of(project: Project, base: Host, listing: Listing) -> list[Run]:
    """The runs of a project, as its record of starts has them, see
    noted_stays. A run not noted over is the latest of its name: one of
    the same name noted later is over by then."""
    host = project.host(base)
    starts = _starts_of(host)
    runs = []
    for stay in noted_stays(host):
        status, container = _status(stay, listing)
        runs.append(
            Run(
                project,
                stay.container,
                stay.start,
                stay.over,
                status,
                starts.get((stay.container, stay.start)),
                stay.written,
                stay.many,
                container.launcher if container else None,
            )
        )
    return runs


def take_snapshot(base: Host, listing: Listing) -> Snapshot:
    """The projects and the runs of a state directory, with what docker
    listed, the latest run first."""
    projects = known_projects(base.state.top)
    runs = [run for project in projects for run in _runs_of(project, base, listing)]
    runs.sort(key=lambda run: (run.running, run.start), reverse=True)
    return Snapshot(listing.at, tuple(projects), tuple(runs), listing)


class Catalogue:
    """The latest snapshot, taken anew once it is FRESH_SECONDS old by
    the first request that asks for it while the others wait for that
    one: one listing of docker however many ask at once. As old as since
    it was taken, not since its listing began: a docker that takes
    longer to answer than a snapshot is kept would have each of those
    who waited list again, one after the other."""

    def __init__(
        self,
        base: Host,
        lister: Callable[[], Listing] = list_containers,
    ):
        self._base = base
        self._lister = lister
        self._taking = threading.Lock()
        self._latest: Snapshot | None = None
        # When the latest was taken, by the clock that never goes back
        self._taken = 0.0

    @property
    def base(self) -> Host:
        return self._base

    def snapshot(self, fresh: float = FRESH_SECONDS) -> Snapshot:
        """The latest snapshot, taken anew when it is older than fresh."""
        with self._taking:
            latest = self._latest
            if latest is not None and time.monotonic() - self._taken < fresh:
                return latest
            latest = take_snapshot(self._base, self._lister())
            self._latest = latest
            self._taken = time.monotonic()
            return latest
