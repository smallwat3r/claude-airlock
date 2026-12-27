"""The JSON API of the dashboard, version 1: what each route answers, a
method of Dashboard each, with no HTTP in it (web/ serves them). Every
route here reads, none changes anything: what types into a terminal and
what starts a session are web/'s own.

  GET /api/v1/meta                           the version of the API and
                                             of the dashboard, and when
                                             it started
  GET /api/v1/overview                       the host, the totals, the
                                             runs and the projects
  GET /api/v1/runs[?slug=SLUG&...]           the runs a query takes, a
                                             page at a time
  GET /api/v1/runs/RUN                       one run, its conversations
                                             and its records
  GET /api/v1/projects                       every project
  GET /api/v1/projects/SLUG                  one, and what its
                                             conversations come to
  GET /api/v1/projects/SLUG/conversations[?q=...]
                                             its conversations a query
                                             takes, a page at a time
  GET /api/v1/projects/SLUG/code             its files as they are on
                                             disk, where the dashboard
                                             is given them
  GET /api/v1/projects/SLUG/code/file?path=PATH
                                             what one of them holds
  GET /api/v1/network[?slug=SLUG&...]        the places the runs
                                             reached, a page at a time,
                                             and what each project
                                             carried to each host
  GET /api/v1/index                          what a page searches: the
                                             projects, runs and latest
                                             conversations of all, in
                                             brief
  GET /api/v1/projects/SLUG/conversations/ID the trace of a conversation:
                                             its header, figures and
                                             what its events come to,
                                             its records and the runs
                                             it was written in
  GET .../ID/events[?who=&what=&not_who=&not_what=&call=&wrong=&q=...
      &flag=&not_flag=&order=&offset=&limit=]
                                             its events, those chosen,
                                             a page at a time, the
                                             latest first with order=desc
  GET .../ID/events/N[?made=MADE]            one event, whole: with made,
                                             of the trace made then alone
  GET .../ID/commands[?is=&not_is=&program=&not_program=&tree=&not_tree=
      &q=&sort=&order=&offset=&limit=]
                                             the programs it started,
                                             those chosen, a page at a
                                             time
  GET .../ID/review[?turn=N]                 the files it changed, or a
                                             turn of it, each with the
                                             lines its changes come to
  GET .../ID/review/N[?turn=N&made=MADE]     what it changed in one of
                                             them, as one diff
  GET .../ID/turns, timeline, troubles, changes, processes
                                             a section of its trace,
                                             see Section of views.py
  GET /api/v1/stream                         what the running sessions
                                             do, see live.py

A trace is made as it is first asked for, and again once its transcript
changed. A route that needs one waits for it a moment (see wait), then
says it is being read, for the page to ask again: BeingRead of
conversations.py.

What a value says is what --trace says of it, not always under the name
--trace --json gives it: the figures of a conversation are named as the
page shows them. Times are seconds since the epoch, a length of time
seconds, a size bytes. A list given a page at a time says
how many of all it holds the query took (total), how many it holds
(all), from where the page starts (offset), see queries.py, and how many
it does not hold of what there is (left_out): of a project the latest
conversations are listed, see MOST_LISTED of conversations.py."""

from __future__ import annotations

import enum
import json
import math
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .. import __version__
from ..errors import Fatal
from ..recording.started import Start
from ..recording.transcripts.copies import last_written
from ..recording.unix_socket import launcher_socket, launcher_sockets
from ..report.follow import Follower
from ..report.session_list import SessionRow
from ..sandbox.net.networks import EGRESS_PROXY
from ..settings import Host
from .data.catalogue import Catalogue, Project, Run, Snapshot, Status
from .data.code import Code, below, hidden_names
from .data.containers import Listing, list_containers
from .data.conversations import NOTHING_ONGOING, Conversations, Ongoing, opens
from .data.live import Hub, LiveFeed, RunLive
from .data.mix import Mixed
from .data.queries import (
    ConversationFacts,
    ConversationQuery,
    PlaceQuery,
    RunFacts,
    RunQuery,
    ran_since,
)
from .data.reach import (
    MOST_RUNS_READ,
    Captures,
    Reach,
    Reaches,
    flows,
    said_over_time,
    summed,
)
from .data.records import conversation_records, run_records
from .trace.sections.commands import CommandQuery
from .trace.ties import FOLLOWED
from .trace.traces import Choice
from .trace.views import Section, TraceView

API = "/api/v1"
# The ended runs the overview and the live feed give
RECENT_RUNS = 60
# Of a list given a page at a time (the runs, the conversations of a
# project, the places reached), how many a page holds by default and at
# the most
PAGE = 100
MOST_PAGE = 500
# Of the events of a trace, how many a page of them holds by default and
# at the most
PAGE_EVENTS = 200
MOST_PAGE_EVENTS = 1000
# What a part of a path a route takes is made of: the ids of runs,
# projects and conversations, and the place of an event
SEGMENT = re.compile(r"[A-Za-z0-9_.~-]{1,400}")
# Seconds a day has, for the totals of the last one
DAY = 86400.0
# The most runs and conversations the index of the search holds, the
# latest of each: the conversations within what the cache of their rows
# keeps (MOST_KEPT of kept.py), with room for the pages' own
MOST_INDEXED_RUNS = 2000
MOST_INDEXED_CONVERSATIONS = 2000
# What a value of links that ties no event is taken as: none is tied to
# it, an event's ties hold no empty value (see _chosen of views.py)
NO_LINK = ""
# The number of a turn, as turn:N gives it, and the place of an event,
# as near:N does, and what a value that is none of either is taken as: no
# turn is 0, no event is at -1
TURN_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
PLACE = re.compile(r"0|[1-9][0-9]{0,11}")
NO_TURN = 0
NO_PLACE = -1
# A range of turns as turn:FIRST-LAST gives it, both of it, each as
# TURN_NUMBER takes it: a zoom over a thousand turns asks for them as one
TURN_RANGE = re.compile(
    rf"(?P<first>{TURN_NUMBER.pattern})-(?P<last>{TURN_NUMBER.pattern})"
)


# No code of any project, for a dashboard that is given none
NO_CODE = Code()


class Starts(enum.StrEnum):
    """Whether a session can be started from the dashboard, see
    host/starter.py."""

    # The user has not turned it on
    OFF = "off"
    # No --dashboard runs on the host to start it
    DOWN = "down"
    UP = "up"


class CodeShown(enum.StrEnum):
    """Whether the code of a project is shown, see data/code.py."""

    # The user has not turned it on
    OFF = "off"
    # The dashboard was not given it: it was started before the first
    # session of the project, or its launcher kept it back
    MISSING = "missing"
    ON = "on"


class NotFound(Exception):
    """What a route answers when what it is asked for is not there: why,
    said to the page."""


class OutOfBounds(Exception):
    """What a route answers when what it is asked for is past a bound of
    the API's that no model of a query holds it to: why, said to the
    page, as a 400."""


class Stale(Exception):
    """What a route answers when what it is asked for is named by its
    place in a trace that was made anew since: when the trace was made
    now, for the page to read its list again."""

    def __init__(self, made: float):
        super().__init__("the trace was read again since, its events are other ones")
        self.made = made


def names(given: Iterable[str]) -> frozenset[str]:
    """A list of names as a query gives them, name=a,b or name=a&name=b.
    A value with a comma in it is a name too, whole: a session names its
    tools, and the events of one named "a,b" are chosen by that name."""
    found: set[str] = set()
    for value in given:
        found.update(part for part in value.split(",") if part)
        if "," in value:
            found.add(value)
    return frozenset(found)


def finite(value: object) -> object:
    """A value with null for each number JSON has no way to write."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: finite(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(inner) for inner in value]
    return value


def as_json(value: object) -> bytes:
    try:
        text = json.dumps(value, allow_nan=False, separators=(",", ":"))
    except ValueError:
        text = json.dumps(finite(value), separators=(",", ":"))
    return text.encode()


def _start_said(start: Start | None) -> dict | None:
    if start is None:
        return None
    return {**start.fields(), "network": start.network, "limits": start.limits}


def _row_said(row: SessionRow) -> dict:
    """A conversation as a list gives it, with whether a page can open it
    by its id: every transcript is listed, whatever a session named it."""
    return {
        "id": row.path.stem,
        "opens": opens(row.path.stem),
        "title": row.title,
        "latest": row.latest,
        "branch": row.branch,
        "last": row.last.timestamp() if row.last else None,
        "bytes": row.bytes,
        "whole": row.whole,
        "removed": row.removed,
    }


def _project_ref(project: Project) -> dict:
    """A project as a run or a conversation names it."""
    return {"slug": project.slug, "name": project.name, "path": project.path}


def _run_ref(run: Run) -> dict:
    """A run as a conversation names the runs it was written in."""
    return {
        "id": run.id,
        "container": run.container,
        "status": run.status.value,
        "start": run.start,
        "over": run.over,
    }


def _last_seen(run: Run, now: float) -> float:
    """When a run was last known to be there: now while it runs."""
    if run.running:
        return now
    return run.over or run.start


class Dashboard:
    """What the routes read: the catalogue of runs, the conversations and
    the live feed, see the module."""

    def __init__(
        self,
        catalogue: Catalogue,
        conversations: Conversations,
        reaches: Reaches,
        *,
        starting: bool = False,
        code: Code = NO_CODE,
        terminals_at: str = "",
    ):
        self.catalogue = catalogue
        self.code = code
        # Whether the user has sessions started from it
        self._starting = starting
        # The address they are typed into from, see Access of access.py
        self._terminals_at = terminals_at
        self.conversations = conversations
        self.reaches = reaches
        self.feed: LiveFeed | None = None
        self.started = time.time()

    def _live(self) -> dict[str, RunLive]:
        return self.feed.live() if self.feed is not None else {}

    def _reach(self) -> Callable[[Run], Reach | None]:
        """What each run reached, as last read, the record of captures
        read once, when first asked for."""
        read: list[Captures] = []

        def reach(run: Run) -> Reach | None:
            if not read:
                read.append(self.reaches.captures())
            return self.reaches.of(run, read[0])

        return reach

    def _facts(
        self, run: Run, now: float, reach: Callable[[Run], Reach | None] | None = None
    ) -> RunFacts:
        base = self.catalogue.base
        return RunFacts(run, self.conversations, base, now, reach or self._reach())

    # What each run says

    def run_said(
        self, run: Run, live: Mapping[str, RunLive], whole: bool = False
    ) -> dict:
        """A run as the list of them says it, see said_of."""
        return self.said_of(self._facts(run, time.time()), live, whole)

    def said_of(
        self, facts: RunFacts, live: Mapping[str, RunLive], whole: bool = False
    ) -> dict:
        """A run as the list of them says it: how it was started, its
        own conversation, the figures of that one once they were made,
        and what the feed saw of it while it runs. With whole, each of
        its conversations."""
        run, host, paths, row = facts.run, facts.host, facts.paths, facts.row
        seen = live.get(run.id)
        said: dict[str, object] = {
            "id": run.id,
            "project": _project_ref(run.project),
            "container": run.container,
            "status": run.status.value,
            "start": run.start,
            "over": run.over,
            "started": _start_said(run.started),
            "launcher": run.launcher.pid if run.launcher else None,
            "conversation": _row_said(row) if row is not None else None,
            "conversations": len(paths),
            "written": run.many,
            "figures": facts.figures,
            "live": seen.said() if seen is not None else None,
            "terminal": self._terminal_of(run) if run.running else None,
        }
        if whole:
            said["all_conversations"] = [
                {
                    **_row_said(self.conversations.row(host, path)),
                    "figures": self.conversations.figures(host, path, run.running),
                }
                for path in paths
            ]
            # Of a run not noted over they are looked for among the
            # latest of its project alone
            noted = run.written is not None
            said["left_out"] = 0 if noted else self.conversations.listed(host).left_out
        return said

    def _terminal_of(self, run: Run) -> int | None:
        """The process id of the launcher of a run, which its terminal is
        asked for by, where that shows it, see remote/door.py."""
        if run.launcher is None:
            return None
        listened = self.catalogue.base.state.terminals_dir
        shown = os.path.exists(launcher_socket(listened, run.launcher.pid))
        return run.launcher.pid if shown else None

    @property
    def starters_dir(self) -> str:
        """Where a session is asked for, see web/starting.py."""
        return self.catalogue.base.state.starters_dir

    @property
    def starts(self) -> Starts:
        """Whether a session can be started from here."""
        if not self._starting:
            return Starts.OFF
        return Starts.UP if launcher_sockets(self.starters_dir) else Starts.DOWN

    def runs_said(self, snapshot: Snapshot, live: Mapping[str, RunLive]) -> list[dict]:
        """The running runs and the latest RECENT_RUNS others."""
        running = snapshot.running
        others = [run for run in snapshot.runs if not run.running][:RECENT_RUNS]
        return [self.run_said(run, live) for run in (*running, *others)]

    def payload(self, snapshot: Snapshot, live: dict[str, RunLive]) -> dict:
        """What the live feed tells a page of the runs, see live.py."""
        return {
            "at": snapshot.at,
            "host": self._host_said(snapshot),
            "totals": self._totals(snapshot, live),
            "runs": self.runs_said(snapshot, live),
        }

    def _host_said(self, snapshot: Snapshot) -> dict:
        listing = snapshot.listing
        proxies = {
            name: {"state": one.state, "status": one.status}
            for name, one in sorted(listing.proxies.items())
        }
        return {
            "docker": {"answered": listing.answered, "why": listing.why},
            "proxies": proxies if listing.proxies_known else None,
            "egress_proxy": EGRESS_PROXY,
            "state_dir": self.catalogue.base.state.top,
            "version": __version__,
            "starts": self.starts.value,
            "terminals_at": self._terminals_at,
            "code": self.code.shown,
        }

    def _totals(self, snapshot: Snapshot, live: Mapping[str, RunLive]) -> dict:
        """What the runs of the last day come to, of those whose figures
        were made: partial says how many were not yet."""
        since = snapshot.at - DAY
        day = [run for run in snapshot.runs if ran_since(run, since)]
        cost = 0.0
        calls = failed = prompts = partial = 0
        for run in day:
            host = run.project.host(self.catalogue.base)
            paths = self.conversations.of_run(run)
            figures = (
                self.conversations.figures(host, paths[0], run.running)
                if paths
                else None
            )
            if figures is None:
                partial += bool(paths)
                continue
            cost += figures["cost"] or 0.0
            calls += figures["calls"]
            failed += figures["failed"]
            prompts += figures["prompts"]
        return {
            "running": len(snapshot.running),
            "projects": len(snapshot.projects),
            "active_projects": len({run.project.slug for run in day}),
            "runs_day": len(day),
            "cost_day": cost,
            "calls_day": calls,
            "failed_day": failed,
            "prompts_day": prompts,
            "partial": partial,
            "alerts_live": sum(one.wrong for one in live.values()),
        }

    # The routes

    def meta(self) -> dict:
        return {"version": __version__, "started": self.started}

    def overview(self) -> dict:
        snapshot = self.catalogue.snapshot()
        return {
            **self.payload(snapshot, self._live()),
            "projects": self._projects_said(snapshot),
        }

    def _scope(self, slug: str) -> tuple[Snapshot, list[Run]]:
        """The runs of the project of a slug, or of all when none is
        given, the running first, then the latest."""
        snapshot = self.catalogue.snapshot()
        if not slug:
            return snapshot, list(snapshot.runs)
        project = snapshot.project(slug)
        if project is None:
            raise NotFound("no such project")
        return snapshot, snapshot.runs_of(project)

    def runs(
        self,
        slug: str = "",
        query: RunQuery | None = None,
        offset: int = 0,
        limit: int = PAGE,
    ) -> dict:
        """The runs of the project of a slug, or of all, that a query
        takes, limit of them from the one at offset. Of a query that asks
        what they reached, only the latest MOST_RUNS_READ are looked
        through, the others left out, and those whose captures are not
        read yet are pending."""
        query = query or RunQuery()
        snapshot, runs = self._scope(slug)
        looked, left_out = runs, 0
        if query.asks_reach:
            looked, left_out = runs[:MOST_RUNS_READ], max(0, len(runs) - MOST_RUNS_READ)
        reach = self._reach()
        facts = [self._facts(run, snapshot.at, reach) for run in looked]
        chosen, pending = query.chosen(facts)
        offset = min(offset, len(chosen))
        live = self._live()
        return {
            "at": snapshot.at,
            "total": len(chosen),
            "all": len(runs),
            "offset": offset,
            "pending": pending,
            "left_out": left_out,
            "runs": [
                self.said_of(one, live) for one in chosen[offset : offset + limit]
            ],
        }

    def run(self, run_id: str) -> dict:
        """A run and each of its conversations."""
        snapshot = self.catalogue.snapshot()
        found = snapshot.run(run_id)
        if found is None:
            raise NotFound("no such run")
        return {"run": self.run_said(found, self._live(), whole=True)}

    def records_of_run(self, run_id: str) -> dict:
        """The records of a run: where what was recorded of its sandbox
        and the launcher's lines of it are on the host, see records.py.
        Those of its conversations are theirs, see
        records_of_conversation."""
        snapshot = self.catalogue.snapshot()
        found = snapshot.run(run_id)
        if found is None:
            raise NotFound("no such run")
        host = found.project.host(self.catalogue.base)
        records = run_records(host, found, snapshot.at)
        return {"records": [shelf.said() for shelf in records]}

    def _projects_said(self, snapshot: Snapshot) -> list[dict]:
        said = []
        for project in snapshot.projects:
            runs = snapshot.runs_of(project)
            said.append(
                {
                    **_project_ref(project),
                    "runs": len(runs),
                    "running": sum(run.running for run in runs),
                    "last": max(
                        (_last_seen(run, snapshot.at) for run in runs), default=None
                    ),
                    "cut_short": sum(run.status is Status.CUT_SHORT for run in runs),
                }
            )
        said.sort(key=lambda one: (one["running"], one["last"] or 0.0), reverse=True)
        return said

    def _project_said(self, snapshot: Snapshot, project: Project) -> dict:
        """A project as the list of them says it."""
        said = self._projects_said(snapshot)
        return next(one for one in said if one["slug"] == project.slug)

    def projects(self) -> dict:
        snapshot = self.catalogue.snapshot()
        return {"projects": self._projects_said(snapshot)}

    def index(self) -> dict:
        """What the search of a page looks through, see MOST_INDEXED_RUNS:
        each project, each run by its own conversation's title, and the
        latest conversations of every project, by when each was last
        written, read no further than that for those left out, and not
        at all for those a project does not list (see MOST_LISTED of
        conversations.py)."""
        snapshot = self.catalogue.snapshot()
        base = self.catalogue.base
        runs = []
        for run in snapshot.runs[:MOST_INDEXED_RUNS]:
            host = run.project.host(base)
            paths = self.conversations.of_run(run)
            row = self.conversations.row(host, paths[0]) if paths else None
            runs.append(
                {
                    "id": run.id,
                    "project": run.project.slug,
                    "container": run.container,
                    "status": run.status.value,
                    "start": run.start,
                    "title": row.title if row is not None else "",
                    "latest": row.latest if row is not None else "",
                }
            )
        written = []
        unlisted = 0
        for project in snapshot.projects:
            host = project.host(base)
            listed = self.conversations.listed(host)
            unlisted += listed.left_out
            written += [
                (listed.times.written(path), project.slug, host, path)
                for path in listed.files
            ]
        written.sort(key=lambda one: one[0], reverse=True)
        conversations = [
            {"project": slug, **_row_said(self.conversations.row(host, path))}
            for _, slug, host, path in written[:MOST_INDEXED_CONVERSATIONS]
        ]
        return {
            "at": snapshot.at,
            "projects": self._projects_said(snapshot),
            "runs": runs,
            "conversations": conversations,
            "left_out": {
                "runs": max(0, len(snapshot.runs) - MOST_INDEXED_RUNS),
                "conversations": unlisted
                + max(0, len(written) - MOST_INDEXED_CONVERSATIONS),
            },
        }

    def _project(self, slug: str) -> tuple[Snapshot, Project]:
        snapshot = self.catalogue.snapshot()
        project = snapshot.project(slug)
        if project is None:
            raise NotFound("no such project")
        return snapshot, project

    def _conversation_facts(
        self, snapshot: Snapshot, project: Project
    ) -> tuple[list[ConversationFacts], int]:
        """The conversations of a project that are listed, the latest
        first, and how many are not (see Listed of conversations.py).
        Nothing of any is read yet, see ConversationFacts."""
        host = project.host(self.catalogue.base)
        running = self._running_since(snapshot, project)
        listed = self.conversations.listed(host)
        facts = [
            ConversationFacts(
                path,
                running is not None and listed.times.written(path) >= running,
                self.conversations,
                host,
            )
            for path in listed.files
        ]
        return facts, listed.left_out

    def project(self, slug: str) -> dict:
        """A project, and what its conversations come to, of those listed
        whose figures were made: pending says how many were not yet, and
        left_out how many are not listed."""
        snapshot, project = self._project(slug)
        conversations, left_out = self._conversation_facts(snapshot, project)
        figures = [one.figures for one in conversations if one.figures is not None]
        return {
            "project": self._project_said(snapshot, project),
            "conversations": len(conversations),
            "left_out": left_out,
            "totals": {
                name: sum(one[name] or 0 for one in figures)
                for name in ("prompts", "calls", "failed", "cost")
            },
            "pending": len(conversations) - len(figures),
        }

    def project_stats(self, slug: str) -> dict:
        """What the conversations of a project did, summed (see mix.py),
        of those listed whose figures were made: pending says how many
        were not yet, and left_out how many are not listed."""
        snapshot, project = self._project(slug)
        conversations, left_out = self._conversation_facts(snapshot, project)
        mixed = Mixed()
        for one in conversations:
            if one.mix is not None:
                mixed.add(one.mix)
        return {
            **mixed.said(),
            "left_out": left_out,
            "pending": len(conversations) - mixed.conversations,
        }

    def project_conversations(
        self,
        slug: str,
        query: ConversationQuery | None = None,
        offset: int = 0,
        limit: int = PAGE,
    ) -> dict:
        """The conversations of a project a query takes, limit of them
        from the one at offset, of those listed: left_out says how many
        are not. The page is taken before anything of a conversation is
        read where the query lets it (see ConversationQuery.chosen), and
        pending says how many of the page have no figures yet, of all
        those taken where the order is of figures."""
        query = query or ConversationQuery()
        snapshot, project = self._project(slug)
        conversations, left_out = self._conversation_facts(snapshot, project)
        chosen = query.chosen(conversations)
        offset = min(offset, len(chosen))
        page = chosen[offset : offset + limit]
        awaited = chosen if query.by_figures else page
        return {
            "at": snapshot.at,
            "total": len(chosen),
            "all": len(conversations),
            "offset": offset,
            "left_out": left_out,
            "pending": sum(one.figures is None for one in awaited),
            "conversations": [
                {**_row_said(one.row), "live": one.live, "figures": one.figures}
                for one in page
            ],
        }

    def code_files(self, slug: str) -> dict:
        """The files of a project as they are on disk, by the directories
        they are in, or why they are not shown, see CodeShown."""
        snapshot, project = self._project(slug)
        state, names = self._code_of(project)
        said = {
            "state": state.value,
            "project": self._project_said(snapshot, project),
        }
        if state is not CodeShown.ON:
            return said
        found = self.code.listed(project.slug, names)
        return {
            **said,
            "dirs": [
                {"path": path, "files": files} for path, files in found.dirs.items()
            ],
            "passed_over": sorted(found.passed_over),
            "hidden": found.hidden,
            "cut": found.cut,
        }

    def code_file(self, slug: str, path: str) -> dict:
        """What a file of a project holds, by its path below it, or why
        that is not shown, see NotShown of data/code.py."""
        _, project = self._project(slug)
        state, names = self._code_of(project)
        asked = below(path)
        if state is not CodeShown.ON or asked is None:
            raise NotFound("no such file")
        read = self.code.read(project.slug, asked, names)
        return {
            "path": str(asked),
            "size": read.size,
            "written": read.written,
            "text": read.text,
            "why": read.why and read.why.value,
            "cut": read.cut,
        }

    def _code_of(self, project: Project) -> tuple[CodeShown, tuple[str, ...]]:
        """Whether the code of a project is shown, and the names of its
        files that are not: none of it where those cannot be told."""
        if not self.code.shown:
            return CodeShown.OFF, ()
        if not self.code.has(project.slug):
            return CodeShown.MISSING, ()
        try:
            return CodeShown.ON, hidden_names(project.host(self.catalogue.base))
        except Fatal:
            return CodeShown.MISSING, ()

    def network(
        self,
        slug: str = "",
        query: PlaceQuery | None = None,
        offset: int = 0,
        limit: int = PAGE,
    ) -> dict:
        """The places the runs of the project of a slug, or of all, that a
        query takes reached, limit of them from the one at offset, with
        what was done at those it takes in all, and what each project
        carried to each of their hosts (see flows of reach.py). Of the
        latest MOST_RUNS_READ runs, the others left out: what the others
        reached is read in the background, as a page asks, see
        reach.py."""
        query = query or PlaceQuery()
        snapshot, runs = self._scope(slug)
        runs = [run for run in runs if query.takes_run(run)]
        looked = runs[:MOST_RUNS_READ]
        captures = self.reaches.captures()
        read: list[tuple[Run, Reach]] = []
        pending = running = not_recorded = not_kept = not_read = 0
        for run in looked:
            reach = self.reaches.of(run, captures)
            if reach is None:
                pending += 1
                continue
            if not reach.recorded:
                running += run.running
                not_recorded += not run.running
            elif reach.unread:
                not_read += 1
            elif not reach.kept:
                not_kept += 1
            read.append((run, reach))
        places = summed(read)
        chosen = query.chosen(places)
        offset = min(offset, len(chosen))
        return {
            "at": snapshot.at,
            "total": len(chosen),
            "all": len(places),
            "offset": offset,
            "totals": {
                "connections": sum(one.place.count for one in chosen),
                "refused": sum(one.place.refused for one in chosen),
                "unanswered": sum(one.place.unanswered for one in chosen),
                "denied": sum(one.place.denied for one in chosen),
                "bytes_out": sum(one.place.bytes_out for one in chosen),
                "bytes_in": sum(one.place.bytes_in for one in chosen),
            },
            "sessions": {
                "all": len(runs),
                "read": len(read) - running - not_recorded - not_kept - not_read,
                "pending": pending,
                "running": running,
                "not_recorded": not_recorded,
                "not_kept": not_kept,
                "not_read": not_read,
                "left_out": len(runs) - len(looked),
                "places_left_out": sum(reach.left_out for _, reach in read),
            },
            "places": said_over_time(read, chosen, chosen[offset : offset + limit]),
            "flows": flows(read, chosen),
        }

    @staticmethod
    def _running_since(snapshot: Snapshot, project: Project) -> float | None:
        """When the earliest of a project's running runs started, none when
        none runs."""
        starts = [run.start for run in snapshot.running if run.project == project]
        return min(starts) if starts else None

    def _found(self, slug: str, conversation: str) -> tuple[Snapshot, Project, Path]:
        """The transcript of a conversation of the project of a slug."""
        snapshot, project = self._project(slug)
        host = project.host(self.catalogue.base)
        path = self.conversations.find(host, conversation)
        if path is None:
            raise NotFound("no such conversation")
        return snapshot, project, path

    def _trace(
        self, slug: str, conversation: str, wait: float | None
    ) -> tuple[TraceView, bool]:
        """The trace of a conversation of the project of a slug, see
        _trace_of."""
        return self._trace_of(*self._found(slug, conversation), wait)

    def _trace_of(
        self, snapshot: Snapshot, project: Project, path: Path, wait: float | None
    ) -> tuple[TraceView, bool]:
        """The trace of a transcript of a project, and whether a running
        session of the project may still write to it. Waited for up to
        wait seconds while it is made, as long as it takes without,
        BeingRead of conversations.py past it."""
        host = project.host(self.catalogue.base)
        live = self._written_live(snapshot, project, host, path)
        ongoing = self._ongoing(snapshot, project) if live else NOTHING_ONGOING
        return self.conversations.trace(host, path, live, wait, ongoing), live

    def _written_live(
        self, snapshot: Snapshot, project: Project, host: Host, path: Path
    ) -> bool:
        """Whether a running session of a project, of the host given, may
        still write to a transcript of it: one runs, and the transcript
        was written since it started."""
        running = self._running_since(snapshot, project)
        return running is not None and last_written(host, path) >= running

    def _ongoing(self, snapshot: Snapshot, project: Project) -> Ongoing:
        """What is known of the runs of a project that run, see Ongoing:
        the containers they run in, and when the live feed last saw one
        write something but its health (see RunLive.written_at), never
        where it saw none."""
        running = [run for run in snapshot.running if run.project == project]
        live = self._live()
        written = (live[run.id].written_at for run in running if run.id in live)
        return Ongoing(
            frozenset(run.container for run in running),
            max(written, default=-math.inf),
        )

    def conversation(
        self, slug: str, conversation: str, wait: float | None = None
    ) -> dict:
        """The trace of a conversation, its project and the runs it was
        written in, the latest first. Of one a running session may still
        write to, whether its transcripts changed since its trace was
        made, and in how many seconds a newer one comes, see Newer: a page
        that follows it asks again then."""
        snapshot, project, path = self._found(slug, conversation)
        view, live = self._trace_of(snapshot, project, path, wait)
        host = project.host(self.catalogue.base)
        newer = (
            self.conversations.newer(host, path, view, self._ongoing(snapshot, project))
            if live
            else None
        )
        return {
            "trace": view.summary(),
            "project": _project_ref(project),
            "live": live,
            "behind": newer is not None and newer.behind,
            "newer_in": None if newer is None else round(newer.seconds, 3),
            "runs": [
                _run_ref(run) for run in self._written_in(snapshot, project, path)
            ],
        }

    def _written_in(
        self, snapshot: Snapshot, project: Project, path: Path
    ) -> list[Run]:
        """The runs a conversation of a project was written in, the latest
        first."""
        return [
            run
            for run in snapshot.runs_of(project)
            if path in self.conversations.of_run(run)
        ]

    def records_of_conversation(self, slug: str, conversation: str) -> dict:
        """The records of a conversation, all that is kept of it on the
        host (see records.py): its own, its transcripts with the
        launcher's copies of them and its view, then those of each run it
        was written in, the latest first. Read apart from its trace, which
        a page that follows it reads again as it changes."""
        snapshot, project, path = self._found(slug, conversation)
        host = project.host(self.catalogue.base)
        return {
            "records": [shelf.said() for shelf in conversation_records(host, path)],
            "runs": [
                {
                    "run": _run_ref(run),
                    "records": [
                        shelf.said() for shelf in run_records(host, run, snapshot.at)
                    ],
                }
                for run in self._written_in(snapshot, project, path)
            ],
        }

    def conversation_brief(self, slug: str, conversation: str) -> dict:
        """What is known of a conversation before its trace is read, which
        never waits for it: its row as a list gives it, its figures and
        the tools it called most as the dashboard last made them in the
        background (see FiguresMaker), none before they first are, and
        whether a running session may still write to it."""
        snapshot, project, path = self._found(slug, conversation)
        host = project.host(self.catalogue.base)
        live = self._written_live(snapshot, project, host, path)
        made = self.conversations.made(host, path, live)
        return {
            "project": _project_ref(project),
            "conversation": _row_said(self.conversations.row(host, path)),
            "figures": None if made is None else made.brief,
            "mix": None if made is None else made.mix.brief(),
            "live": live,
        }

    def events(
        self,
        slug: str,
        conversation: str,
        choice: Choice,
        offset: int = 0,
        limit: int = PAGE_EVENTS,
        latest_first: bool = False,
        wait: float | None = None,
    ) -> dict:
        """The events of a trace that a choice takes, limit of them from
        the one at offset, in the order they happened or the latest
        first: past the last, none."""
        view, _ = self._trace(slug, conversation, wait)
        total, listed = view.events(choice, offset, limit, latest_first)
        return {
            "made": view.made,
            "total": total,
            "all": view.count,
            "offset": min(offset, total),
            "events": listed,
        }

    def section(
        self,
        slug: str,
        conversation: str,
        name: Section,
        wait: float | None = None,
    ) -> dict:
        """A section of the trace of a conversation, see Section: such as
        its turns, each from a prompt to the next (see turns.py), what
        went wrong in it, those alike once (see troubles.py), or the
        files it changed, each with the calls that changed it (see
        changes.py). Of its timeline, when its calls ran, its steps came
        and its connections were opened (see timeline.py), with the span
        of each of its turns and whether a call of it runs still. Of its
        processes, each program it started under the one that started it
        (see Commands.tree of commands.py)."""
        view, _ = self._trace(slug, conversation, wait)
        said = {"made": view.made, **view.section(name)}
        if name is Section.TIMELINE:
            said["turns"] = [
                {key: turn[key] for key in ("n", "start", "took", "prompt", "running")}
                for turn in view.section(Section.TURNS)["turns"]
            ]
        return said

    def commands(
        self,
        slug: str,
        conversation: str,
        query: CommandQuery | None = None,
        offset: int = 0,
        limit: int = PAGE,
        wait: float | None = None,
    ) -> dict:
        """The commands a conversation ran that a query takes, all of them
        in the order they ran without one, limit of them from the one at
        offset: past the last, none."""
        view, _ = self._trace(slug, conversation, wait)
        total, said = view.commands(query or CommandQuery(), offset, limit)
        return {
            "made": view.made,
            "total": total,
            "all": view.commands_count,
            "offset": min(offset, total),
            "commands": said,
        }

    def review(
        self,
        slug: str,
        conversation: str,
        turn: int | None = None,
        wait: float | None = None,
    ) -> dict:
        """The files a conversation changed, or one turn of it, each with
        what all the changes of it come to, see TraceView.review, and the
        turns that changed any."""
        view, _ = self._trace(slug, conversation, wait)
        files = view.review(turn)
        return {
            "made": view.made,
            "files": files,
            "turns": view.turns_reviewed(),
            "added": sum(file["added"] for file in files),
            "removed": sum(file["removed"] for file in files),
            "unlisted": view.section(Section.CHANGES)["unlisted"],
        }

    def reviewed(
        self,
        slug: str,
        conversation: str,
        place: int,
        turn: int | None = None,
        made: float | None = None,
        wait: float | None = None,
    ) -> dict:
        """What a conversation changed in a file, or one turn of it, as
        one diff, by the place of the file in its review. With made, Stale
        when the trace is another by now, see event."""
        view, _ = self._trace(slug, conversation, wait)
        if made is not None and made != view.made:
            raise Stale(view.made)
        found = view.reviewed(place, turn)
        if found is None:
            raise NotFound("no such file")
        return {"made": view.made, "file": found}

    def event(
        self,
        slug: str,
        conversation: str,
        place: int,
        made: float | None = None,
        wait: float | None = None,
    ) -> dict:
        """The event at a place of a trace, whole. With made, when the
        trace the place was read from was made (see events): Stale when
        the trace is another by now. A trace of a session that runs is
        made anew every few seconds, and a record that comes late, a
        request the egress proxy logs as it ends, moves every place
        after it."""
        view, _ = self._trace(slug, conversation, wait)
        if made is not None and made != view.made:
            raise Stale(view.made)
        found = view.event(place)
        if found is None:
            raise NotFound("no such event")
        return {
            "made": view.made,
            "event": found,
            "kept": found["values"] is not None,
        }


def switch_of(value: str | None) -> bool | None:
    """A choice between some events and the others, as a query gives it:
    1 for the ones, 0 for the others, anything else for both."""
    return None if value not in ("0", "1") else value == "1"


def links_of(given: Iterable[str]) -> frozenset[str]:
    """The values of what ties events (see ties.py) a query gives: one
    that is none takes nothing, as it is typed, see NO_LINK."""
    return frozenset(value if FOLLOWED.fullmatch(value) else NO_LINK for value in given)


def numbers_of(
    given: Iterable[str], pattern: re.Pattern[str], none: int
) -> frozenset[int]:
    """The numbers a query gives as lists of them (see names), each as a
    pattern takes it, the turns or the places of events: a value it does
    not take is none, which takes nothing, as it is typed."""
    return frozenset(
        int(value) if pattern.fullmatch(value) else none for value in names(given)
    )


def turns_of(given: Iterable[str]) -> tuple[frozenset[int], frozenset[tuple[int, int]]]:
    """The turns a query gives as lists of them (see names): the numbers
    of some, and ranges of them, each its first and its last (see
    TURN_RANGE), never made into every number they hold. A value that is
    neither, or a range whose first is past its last, is no turn (see
    NO_TURN), which takes nothing, as it is typed."""
    numbers: set[int] = set()
    ranges: set[tuple[int, int]] = set()
    for value in names(given):
        ranged = TURN_RANGE.fullmatch(value)
        if TURN_NUMBER.fullmatch(value):
            numbers.add(int(value))
        elif ranged and int(ranged["first"]) <= int(ranged["last"]):
            ranges.add((int(ranged["first"]), int(ranged["last"])))
        else:
            numbers.add(NO_TURN)
    return frozenset(numbers), frozenset(ranges)


@dataclass(frozen=True)
class Wired:
    """The dashboard of a host's state directory, with the hub of the
    pages that follow it and the feed that tells them, not yet started."""

    dashboard: Dashboard
    hub: Hub
    feed: LiveFeed


def wired(
    host: Host,
    lister: Callable[[], Listing] = list_containers,
    follower: Callable[[Project], Follower] | None = None,
    *,
    starting: bool = False,
    code: Code = NO_CODE,
    terminals_at: str = "",
) -> Wired:
    """The dashboard of a host's state directory, see Wired: docker
    listed by lister, and each project with a session that runs followed
    by what follower makes, the feed's own without one. starting: whether
    the user has sessions started from it. code: the code of the projects,
    where the user has it shown. terminals_at: the address the sessions are
    typed into from, where they are."""
    catalogue = Catalogue(host, lister)
    hub = Hub()
    conversations = Conversations(host)
    made = Dashboard(
        catalogue,
        conversations,
        Reaches(host),
        starting=starting,
        code=code,
        terminals_at=terminals_at,
    )
    feed = LiveFeed(catalogue, hub, made.payload, follower)
    made.feed = feed
    # Figures made since the runs were last said have them said again
    conversations.figures_maker.done = feed.refresh
    return Wired(made, hub, feed)
