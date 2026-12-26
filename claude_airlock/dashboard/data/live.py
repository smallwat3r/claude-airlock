"""What the running sessions do, as they do it, for the pages that are
open: a Follower of follow.py for each project with a session that runs,
as --trace --follow runs one, and a stream of what they give to each page
(see Hub).

Nothing is followed while no page is open: the first page to open starts
the feed (see LiveFeed), and it stops once none has been for a while.
What it reads is what --trace --follow reads, at the pace it reads it,
but for what is read out of the sidecars, see LiveFeed._follower.

What a page is told:

  runs      every run, as the list of them says it, whenever that says
            something else than it did (see LiveFeed.payload)
  activity  each event of a running session, as a list of events gives
            it (see Shown.listed of traces.py), with its project, its
            conversation and its run where known, and what of it calls
            for a look at once (see alerts.py). One of a transcript no
            later than now, whatever time its line gives, see
            LiveFeed._dated. With what it is known by (see _known_by)
            and when the following that tells it began: each begins with
            the last events from before it, which a page may have from
            the one before
  note      what the following says of itself (NOT ALL FOLLOWED, LATE),
            and of a conversation whose lines are DATED AHEAD

Each page has a queue of its own, bounded by how many messages it holds
and by their bytes: one that does not read what it is sent is let go of,
and opens its stream anew, asking again for what it shows (see
Subscription)."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ...events import Event, Kind
from ...report.follow import INTERVAL, Follower
from ...report.records.owners import container_of
from ...report.stream import DATED_AHEAD
from ...report.transcripts.entries import DATED_AHEAD_WITHIN, short_id
from ..trace.alerts import alert_of
from ..trace.traces import health_point, shown_of
from .catalogue import Catalogue, Project, Run, Snapshot

# The most messages a page's queue holds before the page is let go of,
# and the most bytes of them: an event of 14 lines of a session's making
# is up to 180 kB as JSON, 2,000 of them 350 MB, and 16 pages can be open
MOST_QUEUED = 2000
MOST_QUEUED_BYTES = 4 << 20
# The most pages a stream is open to at once
MOST_SUBSCRIBERS = 16
# Seconds the feed goes on with no page open, for one that is opened
# again, before it stops
IDLE_SECONDS = 30.0
# Seconds between two looks at the runs, and the follower of a project
# whose runs all ended is kept for, for what they did last
RUNS_EVERY = 3.0
ENDED_KEPT_SECONDS = 60.0
# Of each running run, the latest points of its health kept, at the pace
# the watcher gives them (every 30 seconds, sooner near a limit): an hour
# and more
HEALTH_KEPT = 160
# Of each running run, the latest events kept for the list of runs
LATEST_KEPT = 1
# Of each project followed, the most conversations said to have lines
# dated ahead, each once: a session makes as many transcripts as it likes
MOST_SAID_AHEAD = 20


@dataclass(frozen=True)
class Message:
    """What a page is told: of what kind (see the module), as JSON."""

    kind: str
    data: str

    @property
    def size(self) -> int:
        """The bytes it takes in a queue: its JSON, which is ASCII."""
        return len(self.data)

    def framed(self) -> bytes:
        """As an event of a stream of server-sent events: the JSON never
        holds a line break, which would end it."""
        return f"event: {self.kind}\ndata: {self.data}\n\n".encode()


class Subscription:
    """A page's queue of what it is told, see Hub. Closed by the hub when
    the page does not read it, or when the dashboard stops."""

    def __init__(self) -> None:
        self._queue: collections.deque[Message] = collections.deque()
        self._bytes = 0
        self._ready = threading.Condition()
        self.closed = False

    def put(self, message: Message) -> bool:
        """Queue a message, false once the queue is closed or full, by
        MOST_QUEUED or by MOST_QUEUED_BYTES: an empty one takes a message
        of any size."""
        with self._ready:
            held = self._bytes + message.size
            full = len(self._queue) >= MOST_QUEUED or (
                bool(self._queue) and held > MOST_QUEUED_BYTES
            )
            if self.closed or full:
                return False
            self._queue.append(message)
            self._bytes = held
            self._ready.notify()
            return True

    def take(self, timeout: float) -> list[Message] | None:
        """What was queued, waiting for something up to timeout: empty
        when nothing came, None once closed."""
        with self._ready:
            if not self._queue and not self.closed:
                self._ready.wait(timeout)
            if self.closed and not self._queue:
                return None
            taken = list(self._queue)
            self._queue.clear()
            self._bytes = 0
            return taken

    def close(self) -> None:
        with self._ready:
            self.closed = True
            self._ready.notify_all()


class Hub:
    """The pages a stream is open to, each told every message."""

    def __init__(self, most: int = MOST_SUBSCRIBERS) -> None:
        self._most = most
        self._subscribers: list[Subscription] = []
        self._lock = threading.Lock()
        self._last_left = time.monotonic()

    def subscribe(self) -> Subscription | None:
        """A queue for a page, none past MOST_SUBSCRIBERS."""
        with self._lock:
            if len(self._subscribers) >= self._most:
                return None
            subscription = Subscription()
            self._subscribers.append(subscription)
            return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        subscription.close()
        with self._lock:
            with contextlib.suppress(ValueError):
                self._subscribers.remove(subscription)
            if not self._subscribers:
                self._last_left = time.monotonic()

    def publish(self, message: Message) -> None:
        """Tell every page, letting go of one whose queue is full."""
        with self._lock:
            subscribers = list(self._subscribers)
        for subscription in subscribers:
            if not subscription.put(message):
                self.unsubscribe(subscription)

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def idle_for(self) -> float:
        """Seconds since the last page left, 0 while one is open."""
        with self._lock:
            if self._subscribers:
                return 0.0
            return time.monotonic() - self._last_left

    def close_all(self) -> None:
        with self._lock:
            subscribers, self._subscribers = self._subscribers, []
        for subscription in subscribers:
            subscription.close()


@dataclass
class RunLive:
    """What the feed saw of one running run: the latest of its health, its
    latest event as a list gives it, how many events it saw of it, and
    of those how many told of something wrong. And when it saw the latest
    event of it but its health, by the clock that never goes back: the
    trace of a conversation of the run is behind once it is later than
    its making (see _KeptTrace.changed of conversations.py)."""

    health: collections.deque[dict] = field(
        default_factory=lambda: collections.deque(maxlen=HEALTH_KEPT)
    )
    latest: dict | None = None
    events: int = 0
    wrong: int = 0
    written_at: float = -math.inf

    def said(self) -> dict:
        return {
            "health": list(self.health),
            "latest": self.latest,
            "events": self.events,
            "wrong": self.wrong,
        }


@dataclass
class _Followed:
    """A project's follower, when it began to follow, when the project
    last had a run running, and the conversations of it said to have
    lines dated ahead."""

    follower: Follower
    since: float
    running_at: float
    ahead: set[Path] = field(default_factory=set)


def _known_by(slug: str, path: Path | None, event: Event) -> str:
    """What an event is known by, the same whichever following of its
    project tells it: whose it is, when it happened and what it is, and
    of a transcript's what it says. Not what one of the launcher's
    records says, which names the processes known by the time it is read.
    Nor what the following adds: its link, the call it was made during,
    the time it is told with (see LiveFeed._dated)."""
    whose, says = (
        (container_of(event), None) if path is None else (path.stem, event.details)
    )
    known = [slug, whose, event.when, event.who.value, event.what, says]
    return hashlib.blake2b(json.dumps(known).encode(), digest_size=16).hexdigest()


type Payload = Callable[[Snapshot, dict[str, RunLive]], dict]


class LiveFeed:
    """Follows the projects with a running session while a page is open,
    on a thread of its own, see the module."""

    def __init__(
        self,
        catalogue: Catalogue,
        hub: Hub,
        payload: Payload,
        follower: Callable[[Project], Follower] | None = None,
    ):
        self._catalogue = catalogue
        self.hub = hub
        self._payload = payload
        self._make_follower = follower or self._follower
        self._followed: dict[str, _Followed] = {}
        self._live: dict[str, RunLive] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._said_runs = ""
        self._runs_at = 0.0
        self._snapshot: Snapshot | None = None
        # Asked by another thread: figures that came, see refresh
        self._stirred = threading.Event()

    def live(self) -> dict[str, RunLive]:
        """What the feed saw of each running run, by its id."""
        with self._lock:
            return dict(self._live)

    def start(self) -> None:
        """Start the feed, unless it runs: its thread is let go of under
        the lock alone, once it found no page open there, see _run."""
        with self._lock:
            if self._thread is not None:
                return
            self._stopping.clear()
            self._thread = threading.Thread(
                target=self._run, name="dashboard-live", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def refresh(self) -> None:
        """Have the runs said again at the next look: what they say came
        from elsewhere (the figures of a conversation)."""
        self._stirred.set()

    def _follower(self, project: Project) -> Follower:
        """What follows a project: its transcripts, the records its
        launchers write, of docker what it lists, the one call the
        dashboard's proxy lets through (see sidecar.py), and the egress
        proxy's log where the host says it is mounted (see
        Host.egress_log). What a sidecar holds is read by docker exec,
        which it does not: but for the requests of the filtered sessions
        in that log, the network of a session is in its trace once it is
        over."""
        host = project.host(self._catalogue.base)
        return Follower(host, verbose=True, into_sidecars=False)

    def _run(self) -> None:
        """Look every INTERVAL seconds while a page is open or was lately,
        then stop: unless a page came as it was stopping, which start
        found the feed running for."""
        while True:
            while not self._stopping.is_set() and self.hub.idle_for() <= IDLE_SECONDS:
                try:
                    self.step()
                except Exception as problem:  # noqa: BLE001, said, the feed goes on
                    note = {"project": None, "text": f"the live feed failed: {problem}"}
                    self.hub.publish(Message("note", json.dumps(note)))
                self._stopping.wait(INTERVAL)
            with self._lock:
                if self.hub.count and not self._stopping.is_set():
                    continue
                self._followed.clear()
                self._snapshot = None
                self._said_runs = ""
                self._thread = None
                return

    def step(self) -> None:
        """One look: at the runs, every RUNS_EVERY seconds or once stirred,
        and at what each project followed gave."""
        now = time.time()
        if self._snapshot is None or now - self._runs_at >= RUNS_EVERY:
            self._snapshot = self._catalogue.snapshot()
            self._runs_at = now
            self._follow(self._snapshot, now)
            self._say_runs(self._snapshot)
        elif self._stirred.is_set():
            self._say_runs(self._snapshot)
        for slug, followed in list(self._followed.items()):
            self._poll(slug, followed)

    def _follow(self, snapshot: Snapshot, now: float) -> None:
        """Follow each project with a running run, and let go of those
        whose runs ended ENDED_KEPT_SECONDS ago."""
        running = {run.project.slug: run.project for run in snapshot.running}
        for slug, project in running.items():
            followed = self._followed.get(slug)
            if followed is None:
                self._followed[slug] = _Followed(
                    self._make_follower(project), since=now, running_at=now
                )
            else:
                followed.running_at = now
        for slug in list(self._followed):
            if now - self._followed[slug].running_at > ENDED_KEPT_SECONDS:
                del self._followed[slug]
        ids = {run.id for run in snapshot.running}
        with self._lock:
            for gone in set(self._live) - ids:
                del self._live[gone]

    def _say_runs(self, snapshot: Snapshot) -> None:
        """Tell the pages the runs once they say something else than they
        last did, by more than when they were listed, which every look
        changes: a page is not drawn again for nothing every few seconds."""
        self._stirred.clear()
        payload = self._payload(snapshot, self.live())
        said = json.dumps({**payload, "at": None}, allow_nan=False)
        if said != self._said_runs:
            self._said_runs = said
            self.hub.publish(Message("runs", json.dumps(payload, allow_nan=False)))

    def _poll(self, slug: str, followed: _Followed) -> None:
        try:
            found = followed.follower.poll()
        except Exception as problem:  # noqa: BLE001, said, the feed goes on
            note = {"project": slug, "text": f"following failed: {problem}"}
            self.hub.publish(Message("note", json.dumps(note)))
            return
        for text in found.notes:
            self.hub.publish(
                Message("note", json.dumps({"project": slug, "text": text}))
            )
        for path, event in found.events:
            self._tell(slug, followed, path, event)

    def _dated(self, slug: str, followed: _Followed, path: Path, when: float) -> float:
        """When an event of a transcript is told to have happened: when
        its line says, and no later than now. A line is the session's to
        date, and a page keeps the latest events by their times: those
        dated ahead would stay in its feed for good, and what happens
        after them, in any project, be dropped as older. Of a line dated
        further ahead than a clock drifts (see DATED_AHEAD_WITHIN) a
        note says so, as its trace does, once for a conversation and of
        no more than MOST_SAID_AHEAD of a project."""
        now = time.time()
        said = followed.ahead
        if (
            when > now + DATED_AHEAD_WITHIN
            and path not in said
            and len(said) < MOST_SAID_AHEAD
        ):
            said.add(path)
            text = f"{short_id(path)} has lines {DATED_AHEAD}: told as of now"
            if len(said) == MOST_SAID_AHEAD:
                text += ", and no more is said of others of this project"
            self.hub.publish(
                Message("note", json.dumps({"project": slug, "text": text}))
            )
        return min(when, now)

    def _tell(
        self, slug: str, followed: _Followed, path: Path | None, event: Event
    ) -> None:
        run = self._run_of(slug, path, event)
        listed = shown_of(event).listed(-1)
        if path is not None:
            listed["t"] = self._dated(slug, followed, path, listed["t"])
        said = {
            "id": _known_by(slug, path, event),
            "following": followed.since,
            "project": slug,
            "conversation": path.stem if path is not None else None,
            "run": run.id if run else None,
            "event": listed,
            "alert": alert_of(event),
        }
        if run is not None:
            self._note(run, event, listed)
        self.hub.publish(Message("activity", json.dumps(said, allow_nan=False)))

    def _note(self, run: Run, event: Event, listed: dict) -> None:
        with self._lock:
            live = self._live.setdefault(run.id, RunLive())
            live.events += 1
            live.wrong += listed["wrong"] > 0
            if event.kind is Kind.HEALTH:
                point = health_point(event)
                if point is not None:
                    live.health.append(point)
            else:
                live.latest = listed
                live.written_at = time.monotonic()

    def _run_of(self, slug: str, path: Path | None, event: Event) -> Run | None:
        """The running run an event is of: by the container the launcher
        recorded it in (see container_of of owners.py), or the one run
        of its project that runs. None where several run and the event
        is of a transcript, which does not say which container wrote
        it."""
        snapshot = self._snapshot
        if snapshot is None:
            return None
        runs = [run for run in snapshot.running if run.project.slug == slug]
        container = container_of(event)
        if container:
            return next((run for run in runs if run.container == container), None)
        return runs[0] if len(runs) == 1 else None
