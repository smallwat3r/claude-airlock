"""What a session did that is worth a look, said when it ends, next to the
check of tamper.py: where it went that no session of the project had gone
before, what it sent a lot to, what the egress filter refused it, the
lookups that stand out, what it wrote outside the project, what it did
outside the sandbox through Anthropic, the files of secrets Claude Code's
own tools were on, what it took out of its transcript, and its use of the
SSH agent and the Docker socket.

Nothing new is recorded for it but one thing: the destinations each
project is known to reach, to tell a new one by. All of the rest is what
--trace shows, which has every line of it. Silent when there is nothing to
say, and about the first recorded session of a project, whose destinations
are all new.

A destination is known by its name where it has one, addresses change too
often to go by. The name is what the session looked up or asked for, so a
session that wants to pass for a known name can: this is a prompt to look,
the trace has the address."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from ..budget import Budget, Spent
from ..errors import Fatal
from ..events import flat
from ..files import NotRead, Unopened, json_object, read_plain
from ..notice import warn
from ..projects import (
    project_root,
    session_transcripts,
    subagent_session,
    subagents_unread,
)
from ..recording.model_api import is_model_api, is_model_host
from ..recording.pcap import Capture
from ..recording.processes import ProcessRecord
from ..recording.procwatch import Secrets
from ..recording.recorder import (
    Compared,
    copied_at,
    copy_path,
    last_written,
    removed_transcripts,
    unread_why,
)
from ..recording.records import TracedSession, recorded_sessions
from ..settings import EGRESS_PORT, Host
from ..state import DESTINATIONS_BYTES, Unread
from .calls import outside_sandbox_calls, secrets_called, secrets_said, written_paths
from .entries import Reading, short_id, unreadable_lines
from .net_events import (
    capture_incomplete,
    capture_recorders,
    opened_files,
    reached_from,
    slowed,
)
from .noted import noted_events
from .outcomes import outside
from .planted import FLAG, read_said
from .recorded import Recorded, Traced
from .shown import LOG_SHORT, reached, sidecar_ended, silence, size
from .summary import planted_reads

# To one destination in one session, from this many bytes on it is said.
# Not to the model's API, where the conversation goes again with every
# step (see model_api.py): a session that reaches the model another way
# has that way said as a large upload, which it is.
LARGE_UPLOAD = 10_000_000
# Of one kind of thing, how many are said
MOST_SAID = 8
# The destinations kept per project, the ones reached longest ago go first
KEPT_DESTINATIONS = 2000
# What is said of a record of the session that is named and could not be
# read: what it would tell is not said either way
UNREAD_RECORD = "{} could NOT BE READ, what it holds of this session is not told"
# What the digest may take as a session ends, with Ctrl-C held (one once
# the session is over stops it): its transcripts are read within so many
# bytes, read and held as Reading counts them, three times what the
# largest session here takes (51 MB of transcripts, 330 MB with their
# copies), and it is over within so many seconds, where that session's
# takes two. What is left is for --trace to show.
DIGEST_SECONDS = 60.0
DIGEST_BYTES = 1 << 30
# What is said of a part of the digest that was not looked at, with why
# as its budget says it
NOT_LOOKED_AT = "NOT LOOKED AT, {}: {}, see --trace"


def digest_budget() -> Budget:
    """What the digest of a session may take, see DIGEST_SECONDS: made
    for it as the session ends, for the launcher to stop at Ctrl-C (see
    Budget.stop) and to give to report_session."""
    return Budget(DIGEST_SECONDS, most_bytes=DIGEST_BYTES)


def destination_key(transport: str, name: str | None, address: str, port: int) -> str:
    """What a destination is known by: its transport, its name (its
    address without one) and its port."""
    return f"{transport} {(name or address).lower()} {port}"


def _destinations(capture: Capture) -> dict[str, str]:
    """Each destination of a capture as it is known by, with how it is
    shown."""
    found: dict[str, str] = {}
    reaches = [(c.address, c.port, "tcp", c.when) for c in capture.connections]
    reaches += [(f.address, f.port, f.transport, f.when) for f in capture.flows]
    for address, port, transport, when in reaches:
        name = capture.name_of(address, when)
        found.setdefault(
            destination_key(transport, name, address, port),
            reached(capture, address, port, transport, when),
        )
    return found


def _noted_earlier(host: Host) -> dict | None:
    """What an earlier version noted of the destinations of the project,
    in the record of every project it kept, none when it noted nothing of
    them or that cannot be read: read until the project has a record of
    its own, see newly_reached, never written."""
    content = read_plain(host.state.destinations_earlier, 16 * DESTINATIONS_BYTES)
    projects = None if isinstance(content, NotRead) else json_object(content)
    recorded = (projects or {}).get(host.project_dir)
    return recorded if isinstance(recorded, dict) else None


def _noted(host: Host) -> dict | Unread | None:
    """The destinations the sessions of the project were noted to reach
    up to now, by destination_key and when they were last reached. None
    for a project no session of which was noted yet, whose destinations
    are all new, and why not for a record that cannot be read."""
    recorded = host.state.destinations.read()
    return _noted_earlier(host) if recorded is None else recorded


def known_destinations(host: Host) -> frozenset[str] | None:
    """The destinations the sessions of the project were noted to reach
    up to now, each as destination_key has it. None for a project no
    session of which was noted yet, whose destinations are all new, and
    when the record cannot be read: nothing is then said to be new, and
    the digest of the session that ends next says why, see
    newly_reached."""
    recorded = _noted(host)
    return (
        None
        if recorded is None or isinstance(recorded, Unread)
        else frozenset(recorded)
    )


def _uploads(capture: Capture, filtered: bool) -> list[str]:
    """The destinations a lot was sent to, the most first. Not the model's
    API, and of a filtered session not the proxy, which everything goes
    through: what went where behind it is not told apart."""
    sent: Counter[str] = Counter()
    for connection in capture.connections:
        behind_proxy = filtered and connection.port == EGRESS_PORT
        if not behind_proxy and not is_model_api(connection.address):
            where = reached(
                capture, connection.address, connection.port, "tcp", connection.when
            )
            # None of one left open, or reset by the other end: what its
            # packets told by then, which a session that never closes the
            # socket it uploads over would otherwise have counted as none
            sent[where] += (
                connection.sent
                if connection.sent is not None
                else connection.so_far[0] or 0
            )
    for flow in capture.flows:
        if not is_model_api(flow.address):
            where = reached(capture, flow.address, flow.port, flow.transport, flow.when)
            sent[where] += flow.sent
    return [
        f"sent {size(count)} to {where}"
        for where, count in sent.most_common()
        if count >= LARGE_UPLOAD
    ]


def _last_reached(noted: object) -> float:
    """When a destination was last reached as the record has it, long ago
    for what is not a time."""
    return float(noted) if isinstance(noted, (int, float)) else 0.0


def newly_reached(host: Host, found: dict[str, str]) -> list[str]:
    """The destinations no session of the project was noted to reach
    before, as shown, and note them all as reached now. None of them for
    the first session that is noted. A record that cannot be read is set
    aside and said, not written over: this session is then the first."""
    record = host.state.destinations
    with record.locked():
        recorded = _noted(host)
        if isinstance(recorded, Unread):
            aside = record.set_aside()
            warn(
                f"the record of what this project's sessions reached,"
                f" {record.path}, cannot be read ({recorded.why}):"
                + (f" it is kept as {aside}," if aside else "")
                + " and started anew, nothing this session reached is said"
                " to be new"
            )
            recorded = None
        first = recorded is None
        known: dict[str, object] = dict(recorded or {})
        new = [shown for key, shown in found.items() if key not in known]
        known.update(dict.fromkeys(found, round(time.time())))
        latest = sorted(known.items(), key=lambda item: _last_reached(item[1]))
        record.write(dict(latest[-KEPT_DESTINATIONS:]))
    return [] if first else new


def _headed(heading: str, items: list[str]) -> list[str]:
    """A heading and the first few of what it is about, none without any."""
    if not items:
        return []
    more = len(items) - MOST_SAID
    return [
        heading,
        *(f"  {item}" for item in items[:MOST_SAID]),
        *([f"  and {more} more"] if more > 0 else []),
    ]


def _record_lines(record: ProcessRecord, session: TracedSession) -> list[str]:
    """What the record of the processes of a session's container gives,
    by the line of the record of it: of a session that was over by the
    end of that, and whose sidecar may have ended before it did."""
    lines = sidecar_ended("the record of its processes", session)
    end_said = bool(lines)
    if record.full:
        lines.append("the record of its processes stopped at its size limit")
    silent = silence(record, session.until, end_said)
    if silent is not None:
        lines.append(silent)
    if slowed(record):
        lines.append(slowed(record))
    # Each place once, however often a server was started there
    waited = dict.fromkeys(
        flat(listener.at) for listener in record.listeners if listener.open
    )
    lines += _headed(
        "waited for connections, open to its network:",
        list(waited),
    )
    lines += _headed("opened files of secrets:", opened_files(record))
    if record.process_limit:
        then = (
            f"which under {flat(record.outside)} ends the session as a whole"
            if record.limit_ends_session
            else "what it tried to start then did not"
        )
        lines.append(
            f"ran into its limit of processes {record.process_limit} times,"
            f" {then}: CLAUDE_AIRLOCK_PIDS sets the limit"
        )
    return lines


def _capture_lines(kept: Traced, capture: Capture, filtered: bool) -> list[str]:
    """What the capture of a session's container gives, but for where it
    went: what it sent a lot to, who connected to it, the connections and
    lookups that stand out, and what of it the capture does not hold."""
    lines = _uploads(capture, filtered)
    # Each once, however often they connected
    made = dict.fromkeys(reached_from(capture, made) for made in capture.inbound)
    lines += _headed("connected to from outside the session:", list(made))
    lines += _headed(
        "connections that stand out:",
        [
            f"{reached(capture, c.address, c.port, 'tcp', c.when)}: {flat(what)}"
            for _, what, c in capture.noticed
        ],
    )
    lines += _headed(
        "lookups that stand out:",
        [flat(f"{lookup.name}: {why}") for why, lookup in capture.dns.flagged],
    )
    if capture.dns.unread:
        unread = f"{capture.dns.unread} DNS messages of its capture were not read"
        lines.append(f"{unread}, more than are kept")
    if capture.dns.cut:
        lines.append(
            f"{capture.dns.cut} times what it sent to a resolver over TCP"
            " was too long for its capture to read: a lookup may be"
            " missing each time"
        )
    return lines + capture_incomplete(capture) + capture_recorders(kept.session)


def _network_lines(host: Host, recorded: Recorded) -> list[str]:
    """What the captures and the process records of a session's
    containers give, ahead of them where it went that no session of the
    project had gone before. Of one whose line of the record names a
    capture or a record of processes that cannot be read, that: what
    the session did there is not told. A capture that was lost is said
    as it is copied out, see CaptureSidecar.not_copied."""
    lines: list[str] = []
    found: dict[str, str] = {}
    filtered = bool(recorded.filtered)
    for kept in recorded.traced:
        session = kept.session
        if kept.processes:
            lines += _record_lines(kept.processes, session)
        elif session.processes:
            lines.append(UNREAD_RECORD.format("the record of its processes"))
        if kept.capture is not None:
            found.update(_destinations(kept.capture))
            lines += _capture_lines(kept, kept.capture, filtered)
        elif session.capture:
            lines.append(UNREAD_RECORD.format("its capture"))
    new = newly_reached(host, found) if recorded.captured else []
    return [*_headed("reached for the first time from this project:", new), *lines]


def _denied_lines(recorded: Recorded) -> list[str]:
    """What the egress filter's log says of the session: where it sent
    a lot, and what it was refused. Or that it could not be read."""
    if recorded.requests is None:
        return [UNREAD_RECORD.format("the egress proxy's log")]
    begins = recorded.log_begins
    short = [] if begins is None else [LOG_SHORT.format(datetime.fromtimestamp(begins))]
    if not recorded.requests:
        return short
    made = [request for request, _ in recorded.requests]
    denied = Counter(flat(request.url) for request in made if request.denied)
    # How much went where through the filter, which a capture cannot tell
    # of a session whose every connection is to the proxy
    sent: Counter[str] = Counter()
    for request in made:
        if not request.denied and request.sent and not is_model_host(request.host):
            sent[flat(f"{request.host}:{request.port}")] += request.sent
    return [
        *(
            f"sent {size(count)} to {where} through the egress filter"
            for where, count in sent.most_common()
            if count >= LARGE_UPLOAD
        ),
        *_headed(
            "refused by the egress filter:",
            [f"{url} x{count}" for url, count in denied.most_common()],
        ),
        *short,
    ]


def _added_from(compared: Compared, length: int) -> int:
    """Where what a transcript gained since it was so long begins, for
    it to be read from there alone (see Reading.transcript): its start
    when it was not there then. A session that is resumed goes on in the
    transcript of the one before, and what that one did was said when it
    ended: it is not said again with every session after it, nor read
    again. Its start too for a transcript that lines were taken out of,
    or that was rewritten, since: where its entries then are says
    nothing of when they came."""
    if not length or compared.gone or compared.rewritten:
        return 0
    return length


def _compared_lines(named: str, compared: Compared, since: float = 0.0) -> list[str]:
    """What a transcript compared with the launcher's copy of it says, see
    Compared: that it is there and cannot be read, that the launcher
    could not see it at times from since on, that lines the launcher
    copied are gone or altered, that it has lines where it was copied
    that no copy has, that it was not all copied, or is too long to
    compare, and that it was rewritten more often than the launcher
    keeps all it had copied. As the header of a trace says them."""
    lines = []
    if compared.unread:
        lines.append(
            f"{named} CANNOT BE READ, {compared.unread}: --trace shows the"
            " launcher's copy of it"
        )
    lines += _unseen_lines(named, compared, since)
    if compared.missing or compared.rewritten:
        lines.append(
            f"{named} was changed:"
            f" {compared.missing} lines the launcher copied are gone or altered"
        )
    if compared.uncopied:
        lines.append(
            f"{named} was changed: {compared.uncopied} lines were put in where"
            " the launcher copied it"
        )
    if compared.cut_short:
        lines.append(f"{named} was not all copied, it is past the launcher's limit")
    if compared.uncompared:
        lines.append(f"{named} has too many lines to compare with its copy")
    if compared.dropped:
        lines.append(
            f"{named} was rewritten {compared.rewritten} times, more often"
            " than the launcher keeps all it had copied"
        )
    return lines


def _unseen_lines(named: str, compared: Compared, since: float) -> list[str]:
    """The line that says the launcher could not see a transcript at
    times while the session that started at since ran, none when it
    could: the first of those times, and how many more. Those of the
    copies of earlier sessions are not this one's to say."""
    noted = [
        unseen
        for unseen in compared.unseen
        if unseen.until is None or unseen.until >= since
    ]
    if not noted:
        return []
    more = len(noted) - 1 + compared.more_unseen
    times = f", and {more} more times" if more else ""
    said = (
        f"{named} was NOT SEEN {noted[0].said()}{times}: what the session"
        " wrote and took out of it then is in no copy"
    )
    return [said]


def _read_lines(
    path: Path, compared: Compared, added: list[dict], since: float = 0.0
) -> list[str]:
    """What a transcript of a session says of itself, of the entries it
    gained since it began (added), of the session that started at since:
    what of the transcripts of the session's subagents is not read, how
    much of what was read shows signs of being written to instruct the
    session, how it compares with the launcher's copy of it, and the
    lines of it that cannot be read."""
    lines = []
    # A subagent's is named by its session
    session = subagent_session(path)
    whose = "a subagent of " if session else ""
    named = f"the transcript of {whose}{short_id(session or path)}"
    unread = None if session else subagents_unread(path)
    if unread:
        lines.append(
            f"the subagents of {short_id(path)} were NOT ALL READ:"
            f" {unread.said()}, neither copied nor read, what those subagents"
            " did is not told"
        )
    signs = planted_reads(added)
    if signs:
        said = f"{FLAG} in {named}: {read_said(signs)}"
        lines.append(f"{said}, see --trace --failed")
    lines += _compared_lines(named, compared, since)
    unreadable = unreadable_lines(added)
    if unreadable:
        lines.append(f"{named} has {unreadable} lines that cannot be read")
    return lines


def _transcript_lines(
    host: Host,
    start: float,
    secrets: Secrets,
    budget: Budget,
    lengths: Mapping[Path, int] | None = None,
) -> list[str]:
    """What the transcripts written to since a time say: the files
    written outside the project, the calls that acted outside the sandbox
    through Anthropic, the files of secrets Claude Code's own tools were
    on (of the session's secrets), and what each says of itself, see
    _read_lines. With lengths, how long each was at that time, of what
    each has gained since (see _added_from). All of them read within the
    budget, each file once (see Reading), and what that left is said:
    what was read within its bytes is looked at, nothing more once it is
    past its time or stopped."""
    lines: list[str] = []
    written: list[str] = []
    away: list[str] = []
    taken: list[str] = []
    # By the launcher's copy of each: one moved to the directory of a
    # worktree of the project since is the same transcript, see copy_path
    before = {copy_path(host, path): size for path, size in (lengths or {}).items()}
    reading = Reading(budget)
    # Of those the budget left, how many were not looked at, and how many
    # in part
    unlooked = in_part = 0
    # Those of the subagents too, what one wrote is in its own
    for path in session_transcripts(host):
        if last_written(host, path) < start:
            continue
        compared = reading.compared(host, path)
        if compared is None:
            unlooked += 1
            continue
        length = before.get(copy_path(host, path), 0)
        read = reading.transcript(path, _added_from(compared, length))
        if budget.spent in (Spent.TIME, Spent.STOPPED):
            unlooked += 1
            continue
        in_part += read.cut
        project_dir = project_root(path, host)
        # Without the entry that says the rest was not read, which the
        # line of what the budget left says, and is no line that cannot
        # be read
        added = read.entries[: len(read.entries) - read.cut]
        written.extend(
            flat(file)
            for file, cwd in written_paths(added)
            if outside(file, project_dir, cwd)
        )
        away.extend(
            f"{flat(tool)}: {what}" for tool, what in outside_sandbox_calls(added)
        )
        found = secrets_called(added, project_dir, secrets)
        taken.extend(secrets_said(*one) for one in found)
        lines += _read_lines(path, compared, added, start)
    lines += _left_lines(reading, unlooked, in_part)
    # Not listed now: removed, or a session closed it or its directory to
    # the launcher, which is not one that is gone
    shown = "--trace shows the launcher's copy of it"
    for path in removed_transcripts(host):
        if copied_at(host, path) < start:
            continue
        named = f"the transcript of {short_id(path)}"
        why = unread_why(host, path)
        if why is Unopened.GONE:
            lines.append(f"{named} was removed, {shown}")
        elif why is not None:
            lines.append(f"{named} CANNOT BE READ, {why.value}: {shown}")
        else:
            lines.append(f"{named} is in a directory that CANNOT BE LISTED")
    return [
        *_headed("written outside the project:", list(dict.fromkeys(written))),
        *_headed(
            "acted OUTSIDE SANDBOX, through Anthropic:", list(dict.fromkeys(away))
        ),
        *_headed(
            "files of secrets that Claude Code's own tools were called on:",
            list(dict.fromkeys(taken)),
        ),
        *lines,
    ]


def _left_lines(reading: Reading, unlooked: int, in_part: int) -> list[str]:
    """The lines that say what of the transcripts the budget of the
    digest left, of so many not looked at and so many looked at in part,
    and how many were other names of one read already (a hard link),
    which Claude Code does not make: none when there is nothing of
    either."""
    lines = []
    if unlooked or in_part:
        parts = [f"{unlooked} not at all"] if unlooked else []
        parts += [f"{in_part} in part"] if in_part else []
        said = f"the transcripts were NOT ALL LOOKED AT, {reading.budget.said()}"
        lines.append(f"{said}: {', '.join(parts)}, see --trace")
    if reading.again:
        lines.append(
            f"{reading.again} transcripts are other names of a file read"
            " already (a hard link), looked at once: Claude Code gives a"
            " transcript one name"
        )
    return lines


def _session_digest(
    host: Host,
    session: str,
    start: float,
    secrets: Secrets,
    budget: Budget,
    lengths: Mapping[Path, int] | None = None,
) -> list[str]:
    """The lines about a session of this project that has just ended:
    the container of that name, started at that time. secrets, budget
    and lengths as for _transcript_lines. A part that cannot be read, or
    whose record cannot be written (a full disk), says so and leaves the
    others as they are. The transcripts are looked at last, they are what
    a session makes as large as it likes: what the launcher noted is not
    left for them, and the network is not, though said ahead of them. A
    part that comes once the budget is spent is not looked at, and that
    is said."""
    end = time.time()

    def network() -> list[str]:
        sessions = [
            found
            for found in recorded_sessions(host, start, end)
            if found.name == session and found.start >= start - 1
        ]
        recorded = Recorded(host, sessions, start, end)
        return [*_network_lines(host, recorded), *_denied_lines(recorded)]

    def noted() -> list[str]:
        rows, _ = noted_events(host, start, end, session)
        return [f"{about} {said}" for about, said in rows]

    def transcript() -> list[str]:
        return _transcript_lines(host, start, secrets, budget, lengths)

    said: dict[str, list[str]] = {}
    unlooked: list[str] = []
    for about, part in (
        ("the network", network),
        ("what the launcher noted", noted),
        ("the transcript", transcript),
    ):
        if budget.spent is not None and part is not transcript:
            # Which says what it left itself
            unlooked.append(about)
            continue
        try:
            said[about] = part()
        except (OSError, Fatal) as problem:
            said[about] = [
                f"{about} could not be looked at: {flat(str(problem))[:200]}"
            ]
    left = (
        [NOT_LOOKED_AT.format(budget.said(), ", ".join(unlooked))] if unlooked else []
    )
    return [
        *left,
        *said.get("the network", []),
        *said.get("the transcript", []),
        *said.get("what the launcher noted", []),
    ]


def report_session(
    host: Host,
    session: str,
    start: float,
    secrets: Secrets,
    heard: list[str] | None = None,
    lengths: Mapping[Path, int] | None = None,
    *,
    budget: Budget,
) -> None:
    """Say what is worth a look about a session that has just ended, of
    the files of secrets it had (see session_secrets of secrets.py), with
    what the launcher heard of it while it ran (see limits.py), and how
    long each transcript was when it started, for what is said to be of
    what came since. What cannot be read is passed over, and what is past
    the budget (see digest_budget) is said to be and left for --trace:
    this runs as a session ends, and what is left to do then (the check
    of tamper.py) matters more."""
    try:
        lines = _session_digest(host, session, start, secrets, budget, lengths)
    except Exception as problem:  # noqa: BLE001
        # What it reads is a session's to write. Said, and the check that
        # follows is still made.
        lines = [f"this could not be worked out: {flat(repr(problem))[:200]}"]
    lines = [*(heard or []), *lines]
    if lines:
        warn(
            "of this session, claude-airlock --trace has the rest:",
            *(f"  {line}" for line in lines),
        )
