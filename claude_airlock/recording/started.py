"""How the sandbox of each session was started: the runtime it runs under,
its image, its limits of memory, processes and CPUs, whether its network
is filtered, what is recorded of it, what is open to it beyond the
defaults, what is mounted next to the project, the plugins switched on
for it, the language servers its image gives it and where the user sends
the conversation besides Anthropic's API.

The launcher notes it as a session starts, and notes when the session is
over, in a record of its own (see notes.py). A chat says it first,
--trace shows it in its header and ahead of what the session did, and
--trace --follow as a session starts. A transcript tells none of it, and
the settings of a later day are not those a session ran with."""

from __future__ import annotations

import dataclasses
import math
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import Fatal
from ..events import Event, Kind, Who, flat
from ..notice import warn
from ..sandbox.mounts.extra_dirs import ExtraDir
from ..sandbox.net.socket_proxy import has_socket_proxy
from ..sandbox.runtime import Runtime
from ..settings import NO_MEMORY_LIMIT, NO_PROCESS_LIMIT, Host, Settings, SocketAccess
from ..state import stamped
from .notes import LEFT_OUT, Notes
from .records import TracedSession

# Of the transcripts a note of an end names, as many as are read, see
# note_end
MOST_WRITTEN_READ = 10
# What a note says a session did
STARTED = "started"
ENDED = "ended"
# What can be open to a session that is closed by default, as a start
# and the status of a chat name it
SSH_AGENT = "ssh-agent"
DOCKER_PS = "docker:ps"
DOCKER_FULL = "docker:full"
RW_CONFIG = "config:rw"
ALL_HISTORY = "history:all"
CONNECTORS = "connectors"
TELEMETRY = "telemetry"
# Files hidden or protected in a directory that folds case, which a
# session reads or writes under another case of their names, see
# folding.py
CASE_FOLDING = "case-folding"
# What the host listens on, which a filtered session's network has on it
# on a daemon that cannot keep it off, see Reach of networks.py
HOST_REACHED = "host:reachable"
# What a variable of the host's environment that holds a secret is said
# as among what is open, its name after this, see passed_secrets of
# session.py
ENV_PREFIX = "env:"
SOCKET_SHOWN = {SocketAccess.LIMITED: DOCKER_PS, SocketAccess.FULL: DOCKER_FULL}
# The lists of a note that are said when they hold anything, each with
# what it is said as
SAID_WHEN_ANY = (
    ("open", "open"),
    ("mounted", "dirs"),
    ("plugins", "plugins"),
    ("language servers", "servers"),
    ("model's API", "model_hosts"),
)


@dataclass(frozen=True)
class Start:
    """How the sandbox of one session was started. Of the session, not of
    the settings: the SSH agent and the Docker socket are only open when
    the host has them, and what is recorded depends on the runtime."""

    # The runtime as named to the user, see Runtime.shown
    runtime: str
    image: str
    # The limits as they were set, each as docker reads it
    memory: str
    pids: str
    # Empty for all of the machine's CPUs
    cpus: str
    net_filter: bool
    # Whether the user is asked about a host the filter does not allow
    net_ask: bool = False
    # What the launcher records of the session from outside it
    recorded: tuple[str, ...] = ()
    # What is open to the session that is closed by default
    open: tuple[str, ...] = ()
    # What is mounted next to the project, (ro) after a read-only one
    dirs: tuple[str, ...] = ()
    # The plugins switched on, each with its version, see plugins.py
    plugins: tuple[str, ...] = ()
    # The language servers of the image, given to claude as a plugin of
    # the launcher's own that no settings switch on, see image.py
    servers: tuple[str, ...] = ()
    # The hosts of the base URLs the user gave Claude Code, where the
    # model's API is besides Anthropic's (see ModelPlaces of model_api.py).
    # As they were before docker run, a session can write them later
    model_hosts: tuple[str, ...] = ()
    # The settings its environment held it to that the config file does
    # not, NAME=value each, see tightened of settings.py
    tightened: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        settings: Settings,
        runtime: Runtime,
        image: str,
        dirs: Iterable[ExtraDir],
        *,
        ssh_agent: bool,
        net_ask: bool = False,
        told: bool = False,
        plugins: Iterable[str] = (),
        servers: Iterable[str] = (),
    ) -> Start:
        """The start of a session with those settings, under that runtime
        and in a container of that image, the SSH agent forwarded or
        not, the user asked about the hosts its filter does not allow or
        not, told by the runtime what runs in it or not (see gvisor.py),
        with those plugins switched on and those language servers of the
        image."""
        recorded = []
        if settings.net_log:
            recorded.append("connections")
        if settings.proc_log:
            # Under a runtime no sidecar can see into, see host_health.py,
            # unless the runtime tells
            seen = runtime.JOINABLE or told
            recorded.append("processes" if seen else "memory and CPU use")
        if settings.api_log:
            # The session's own word, kept as it comes, see api_log.py
            recorded.append("requests to the model")
        socket = (
            settings.docker_socket if has_socket_proxy(settings) else SocketAccess.OFF
        )
        switches = (
            (ssh_agent, SSH_AGENT),
            (socket in SOCKET_SHOWN, SOCKET_SHOWN.get(socket, "")),
            (settings.rw_config, RW_CONFIG),
            (settings.shared_history, ALL_HISTORY),
            (settings.connectors, CONNECTORS),
            (settings.telemetry, TELEMETRY),
        )
        return cls(
            runtime=runtime.shown,
            image=image,
            memory=settings.memory,
            pids=settings.pids,
            cpus=settings.cpus,
            net_filter=settings.net_filter,
            net_ask=net_ask,
            recorded=tuple(recorded),
            open=tuple(name for on, name in switches if on),
            dirs=tuple(
                extra.path + (" (ro)" if extra.read_only else "") for extra in dirs
            ),
            plugins=tuple(plugins),
            servers=tuple(servers),
        )

    @classmethod
    def from_note(cls, said: dict) -> Start:
        """The start a note of the record tells of. The record is the
        launcher's own, it is still read with care and cleaned like the
        rest: a name or a path in it was not chosen by the launcher. Each
        value is read as what it is declared to be here, so a value added
        to a start is read too."""
        read = {name.name: _READ[str(name.type)] for name in dataclasses.fields(cls)}
        return cls(**{name: reader(said, name) for name, reader in read.items()})

    def with_case_folding(self, folding: Collection[str]) -> Start:
        """This start, of a session that CLAUDE_AIRLOCK_CASE_FOLDING let
        start with files hidden or protected in directories that fold
        case (folding, see folding.py), saying so among what is open.
        Itself where none did."""
        if not folding:
            return self
        return dataclasses.replace(self, open=(*self.open, CASE_FOLDING))

    def with_host_reached(self, reached: bool) -> Start:
        """This start, of a session that reaches what the host listens
        on through its network when reached, saying so among what is
        open. Itself where it does not."""
        if not reached:
            return self
        return dataclasses.replace(self, open=(*self.open, HOST_REACHED))

    def with_secrets_passed(self, names: Iterable[str]) -> Start:
        """This start, of a session passed the secrets of the host's
        environment of those names, saying so among what is open."""
        passed = tuple(ENV_PREFIX + name for name in names)
        return dataclasses.replace(self, open=(*self.open, *passed))

    def with_model_hosts(self, hosts: Iterable[str]) -> Start:
        """This start, of a session whose model's API is at those hosts
        besides Anthropic's, see model_hosts."""
        return dataclasses.replace(self, model_hosts=tuple(hosts))

    def with_tightened(self, said: Mapping[str, str]) -> Start:
        """This start, of a session its environment held to those
        settings, each by its variable, see tightened of settings.py."""
        settings = tuple(f"{name}={value}" for name, value in said.items())
        return dataclasses.replace(self, tightened=settings)

    def fields(self) -> dict[str, object]:
        """The start as the values of its event."""
        said = dataclasses.asdict(self)
        return {
            name: list(value) if isinstance(value, tuple) else value
            for name, value in said.items()
        }

    def under(self, container: str) -> str:
        """The container of the start and the runtime it runs under."""
        return f"{container} under {self.runtime or 'an unknown runtime'}"

    @property
    def limits(self) -> str:
        """The limits of the start, as they were set, and those set to
        none said so, not as the value docker takes for it."""
        memory = (
            "no memory limit"
            if self.memory == NO_MEMORY_LIMIT
            else f"memory {self.memory}"
        )
        processes = (
            "no process limit"
            if self.pids == NO_PROCESS_LIMIT
            else f"processes {self.pids}"
        )
        cpus = f"cpus {self.cpus}" if self.cpus else "all CPUs"
        return f"{memory}, {processes}, {cpus}"

    @property
    def network(self) -> str:
        if self.asks:
            return "filtered, asks"
        return "filtered" if self.net_filter else "open"

    @property
    def asks(self) -> bool:
        """Whether the user is asked about the hosts the filter does not
        allow. Only a filter asks, whatever a note says."""
        return self.net_filter and self.net_ask


def start_record(host: Host) -> Notes:
    """The record of how the sessions were started, and when each was
    over."""
    return Notes(host.state.starts)


def note_start(host: Host, session: str, start: Start) -> Event:
    """Add how a session was started to the record, for the container of
    that name. Returns it as the event it is shown as."""
    said = {"did": STARTED, **dataclasses.asdict(start)}
    start_record(host).add(host.project_dir, session, **said)
    return _shown({**said, "t": time.time(), "session": session})


def tightened_before(host: Host) -> dict[str, str]:
    """The settings the environment of this project's latest session held
    it to, each by its variable, see Start.tightened: none of a project
    none is noted of. Fatal where that was too long to be noted, one
    started without them would be held to less, and nothing would say
    so."""
    notes = start_record(host).read(host.project_dir, 0.0, math.inf)
    starts = [note for note in notes if note.get("did") == STARTED]
    latest: dict = starts[-1] if starts else {}
    if "tightened" in _texts(latest, LEFT_OUT):
        raise Fatal(
            "the settings the environment of its last session held it to were"
            " too long to be noted"
        )
    said = (text.partition("=") for text in Start.from_note(latest).tightened)
    return {name: value for name, _, value in said}


def note_end(
    host: Host, session: str, written: Sequence[str] = (), many: int = 0
) -> None:
    """Add to the record that the session of a container is over: its
    name is the next session's to take, which a trace must not take for
    this one. With the transcripts of sessions its launcher saw written
    while it ran, the first so many, each by where it was below the
    directory of projects, in the order it first saw each written, and
    how many they were in all (see first_written of copier.py): the
    first is the session's own, by the launcher's word, and which one
    is the latest session is not left to which transcript was written to
    last, a command left running in the session can choose that (see
    the trace). Said and passed over when it cannot be noted, a session
    can fill the disk: what is said of the session comes next, and the
    check of what it left."""
    try:
        start_record(host).add(
            host.project_dir,
            session,
            did=ENDED,
            transcripts=list(written),
            written=many,
        )
    except OSError as problem:
        warn(
            f"the end of the session in {session} could not be noted"
            f" ({problem.strerror}): a plain --trace may show another"
            " session than this one, name it to be sure"
        )


@dataclass(frozen=True)
class NotedStay:
    """A session of the record of starts, with what its launcher noted
    when it was over: the container it ran in, when it started, when it
    was over (none for one not noted to be, see _stays: it still runs,
    or its launcher was killed), whether its launcher noted it over
    (not one that is over by the next session's taking its name alone),
    and the transcripts its launcher saw written while it ran, the first
    first, and how many they were (see note_end). None of those for one
    whose launcher noted none, one not over or of before a launcher
    did."""

    container: str
    start: float
    over: float | None
    written: tuple[str, ...] | None = None
    many: int = 0
    ended: bool = False


def noted_stays(host: Host) -> list[NotedStay]:
    """This project's sessions as the record of starts has them, in the
    order they began, each with what was noted when it was over, see
    NotedStay."""
    notes = start_record(host).read(host.project_dir, 0.0, math.inf)
    found: list[NotedStay] = []
    # Where in found the session of each name that is not over is
    there: dict[object, int] = {}
    for note in notes:
        session = note.get("session")
        if session in there:
            at = there.pop(session)
            over = float(note["t"])
            ended = note.get("did") == ENDED
            written = _written(note) if ended else None
            many = note.get("written") if ended else 0
            found[at] = dataclasses.replace(
                found[at],
                over=over,
                written=written,
                many=many if type(many) is int and many > 0 else len(written or ()),
                ended=ended,
            )
        if note.get("did") == STARTED:
            there[session] = len(found)
            found.append(NotedStay(_text(note, "session"), float(note["t"]), None))
    return found


def _written(note: dict) -> tuple[str, ...] | None:
    """The transcripts a note of an end names, see note_end, none for one
    that names none, of before a launcher did. The record is the
    launcher's own, the names in it are what a session called its
    files, cleaned as the rest."""
    named = note.get("transcripts")
    if not isinstance(named, list):
        return None
    return tuple(
        flat(name) for name in named[:MOST_WRITTEN_READ] if isinstance(name, str)
    )


def _text(said: dict, key: str) -> str:
    """A value of a note as text on one line, empty for one that is not
    text."""
    value = said.get(key)
    return flat(value) if isinstance(value, str) else ""


def _texts(said: dict, key: str) -> tuple[str, ...]:
    """A list of a note as texts, each on one line."""
    values = said.get(key)
    # A list as read from the record, a tuple as the launcher noted it
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(flat(value) for value in values if isinstance(value, str))


def _switch(said: dict, key: str) -> bool:
    """A value of a note that is on or off, off for one that is neither."""
    return said.get(key) is True


# How each value of a start is read from a note, by what Start declares
# it to be
_READ: dict[str, Callable[[dict, str], Any]] = {
    "str": _text,
    "bool": _switch,
    "tuple[str, ...]": _texts,
}


def start_event(said: dict) -> Event | None:
    """A note of the record as an event, none for one that is not the
    start of a session."""
    return _shown(said) if said.get("did") == STARTED else None


def _shown(said: dict) -> Event:
    """The note of a start as an event. What was too long to be noted
    (see LONGEST_NOTE of notes.py) is said to be, by its name: the lines
    that would say it are not there."""
    start = Start.from_note(said)
    container = _text(said, "session")
    left = _texts(said, LEFT_OUT)
    filtered = "filtered to the allowed domains" if start.net_filter else "open"
    if start.asks:
        filtered += ", the user is asked about others"
    details = [
        start.under(container) + (f", image {start.image}" if start.image else ""),
        f"limits: {start.limits}",
        f"network: {filtered}",
        "recorded: " + (", ".join(start.recorded) or "nothing"),
        # Said when there is any
        *(
            f"{label}: " + ", ".join(getattr(start, key))
            for label, key in SAID_WHEN_ANY
            if getattr(start, key)
        ),
        *([f"NOT NOTED, too long to be: {', '.join(left)}"] if left else []),
    ]
    fields = {"container": container, **start.fields()}
    if left:
        fields[LEFT_OUT] = list(left)
    return Event(float(said["t"]), Who.SANDBOX, Kind.STARTED, details, fields)


def start_summary(event: Event) -> str:
    """A start in one line, for the header of a trace."""
    start = Start.from_note(event.fields)
    where = start.under(event.fields["container"])
    return f"{where}, {start.limits}, network {start.network}"


def _stays(notes: list[dict]) -> list[tuple[dict, float | None]]:
    """Of the notes of a record, in the order they were added, the start
    of each session with when it was over, in the order they began. A
    session is over when it is noted to be, and one whose launcher was
    killed when the next takes the name of its container: none for one
    that is neither, it still runs or nothing came after it."""
    found: list[tuple[dict, float | None]] = []
    # Where in found the session of each name that is not over is
    there: dict[object, int] = {}
    for note in notes:
        session = note.get("session")
        if session in there:
            at = there.pop(session)
            found[at] = (found[at][0], float(note["t"]))
        if note.get("did") == STARTED:
            there[session] = len(found)
            found.append((note, None))
    return found


def running_between(notes: list[dict], start: float) -> list[dict]:
    """Of the notes of a record up to some time, the starts of the
    sessions that ran at some point from start on: those that began
    since, and those that were not over by then, see _stays. From start
    as a note is stamped, see stamped: one stamped in its millisecond
    may have been noted after it."""
    since = stamped(start)
    return [
        note
        for note, over in _stays(notes)
        if float(note["t"]) >= since or over is None or over >= since
    ]


def _widest_stay(
    notes: list[dict],
    start: float,
    end: float,
    ongoing: frozenset[str] = frozenset(),
    now: float = 0.0,
) -> tuple[float, float]:
    """The span of time from start to end, made as long as the stay of
    the sessions of the notes that ran at some point of it: from when
    the first was started to when the last was over. Not past the end
    for one that is not noted to be over: it still runs, or its launcher
    was killed, and all that came since is not its own. Up to now for
    one whose container is known to run (ongoing): the session not over
    of a container's name is the last to take it, see _stays. From start
    as a note is stamped, see running_between."""
    since = stamped(start)
    spans = [
        (float(note["t"]), _stayed_until(note, over, end, ongoing, now))
        for note, over in _stays(notes)
    ]
    there = [(first, last) for first, last in spans if first <= end and last >= since]
    return (
        min([start, *(first for first, _ in there)]),
        max([end, *(last for _, last in there)]),
    )


def _stayed_until(
    note: dict, over: float | None, end: float, ongoing: frozenset[str], now: float
) -> float:
    """Until when a session stayed, as _widest_stay takes it."""
    if over is not None:
        return over
    return now if note.get("session") in ongoing else end


def stay_between(
    host: Host, start: float, end: float, ongoing: frozenset[str] = frozenset()
) -> tuple[float, float]:
    """The span of time from start to end, made as long as the stay of
    this project's sessions that ran at some point of it, see
    _widest_stay: up to now for those of the containers known to run
    (ongoing). What a session did is looked for over all of its stay,
    see Recorded.stay."""
    notes = start_record(host).read(host.project_dir, 0.0, math.inf)
    return _widest_stay(notes, start, end, ongoing, time.time())


def start_events(
    host: Host, start: float, end: float, session: str | None = None
) -> tuple[list[tuple[str, str]], list[Event]]:
    """How this project's sessions that ran between two times were
    started, as events. Of one session when it is named. A session is
    started before its transcript begins, so the start of one is looked
    for from before the first of the two times. No summary rows: a start
    is not worth a word when a session ends, a trace makes its own of the
    events (see start_summary)."""
    notes = start_record(host).read(host.project_dir, 0.0, end, session)
    events = map(start_event, running_between(notes, start))
    found = [event for event in events if event]
    return [], sorted(found, key=lambda event: event.when)


@dataclass(frozen=True)
class Stay:
    """A session of the record of starts: the container it ran in, what
    was recorded of it, when it started, when it was over, none for one
    that is not noted to be (see _stays), where its model's API was
    besides Anthropic's (see Start.model_hosts), and whether its network
    was filtered."""

    container: str
    recorded: tuple[str, ...]
    start: float
    over: float | None
    model_hosts: tuple[str, ...] = ()
    filtered: bool = False

    def holds(self, session: TracedSession) -> bool:
        """Whether a session of the record of what was recorded is this
        one: of its container, and there at some point of its stay. Its
        line can begin before it, a capture is started first."""
        until = math.inf if self.over is None else self.over
        return (
            session.name == self.container
            and session.start <= until
            and (session.end is None or session.end >= self.start)
        )

    def asked_from(self, line: TracedSession) -> TracedSession | None:
        """A line of the record that tells of an address a session of
        this container was given (see recorded_sessions), as it is this
        session's: from when its start was noted to when it was over,
        and no longer than the address was its container's. A session
        asks the egress proxy for nothing before its start is noted nor
        once it is over, and the line of an address begins before the
        first and ends only once the address is given again, which may
        be never. None where it is not this session's: of another
        container, of a session whose network was not filtered, noted
        once it was over, or given again by the time it started."""
        until = math.inf if self.over is None else self.over
        if not self.filtered or line.name != self.container:
            return None
        if line.start > until or line.until <= self.start:
            return None
        return dataclasses.replace(
            line, start=max(line.start, self.start), until=min(line.until, until)
        )


def stays_between(host: Host, start: float, end: float) -> list[Stay]:
    """This project's sessions that ran at some point between two times,
    as the record of starts has them, in the order they began: for a
    trace to tell a session whose record is not written yet, or no longer
    kept, from one that was not recorded, and where the model's API of
    each was. From start as a note is stamped, see running_between.

    Each is over when the record says it was, however long after the
    second of the two times: all of the record is read for that, not
    what was noted up to then alone. A trace looks from when to when the
    transcript of a session was copied, and the end of a session is
    noted after its last copy, once its recorders are done: read up to
    there, every session that is over would be one that still runs, to
    be told as that, and given what the session that runs now in a
    container of its name says aloud (see said_aloud of processes.py)."""
    notes = start_record(host).read(host.project_dir, 0.0, math.inf)
    since = stamped(start)
    found = []
    for note, over in _stays(notes):
        began = float(note["t"])
        if began <= end and (began >= since or over is None or over >= since):
            said = Start.from_note(note)
            container = _text(note, "session")
            found.append(
                Stay(
                    container,
                    said.recorded,
                    began,
                    over,
                    said.model_hosts,
                    said.net_filter,
                )
            )
    return found


def running_stay(host: Host, container: str) -> Stay | None:
    """The session of a container that runs, as the record of starts has
    it: the latest of that container not noted to be over. None for one
    whose start is not noted yet, a capture is started before it is."""
    running = [
        stay
        for stay in stays_between(host, time.time(), math.inf)
        if stay.container == container and stay.over is None
    ]
    return running[-1] if running else None
