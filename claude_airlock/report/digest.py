"""What a session did that is worth a look, said when it ends, next to the
check of tamper.py: where it went that no session of the project had gone
before, what it sent a lot to, what the egress filter refused it, the
lookups that stand out, what it wrote outside the project, what it did
outside the sandbox through Anthropic, the files of secrets Claude Code's
own tools were on, what it took out of its transcript, and its use of the
SSH agent and the Docker socket.

Nothing new is recorded for it but the destinations each project is
known to reach, to tell a new one by, and those a session reached new,
with the line of its capture for its trace to say. All of the rest is
what --trace shows, which has every line of it. Silent when there is
nothing to say, and about the first recorded session of a project, whose
destinations are all new.

A destination is known by its name where it has one, addresses change too
often to go by. The name is what the session looked up or asked for, so a
session that wants to pass for a known name can: this is a prompt to look,
the trace has the address. Behind the egress filter a destination is what
the proxy let the session through to, the host and port asked of it, known
as a connection straight to that host is. What was sent is summed by host,
and in all (see _Hosts): a session chooses how it splits what it sends.

Of each kind of thing a few are named, each cut, then how many more:
what is named first is ranked so far as the session does not choose it,
by the order it does things in (see Reach.rank)."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..budget import Budget, Spent
from ..errors import Fatal
from ..events import Event, Kind, flat
from ..files import NotRead, Unopened, json_object, read_plain
from ..notice import warn
from ..paths import is_within
from ..projects import (
    project_root,
    session_transcripts,
    subagent_session,
    subagents_unread,
)
from ..recording.net.connection import Connection
from ..recording.net.model_api import ANTHROPIC_ONLY, ModelPlaces, is_model_api
from ..recording.net.pcap import Capture
from ..recording.proc.processes import ProcessRecord
from ..recording.procwatch import Secrets
from ..recording.records import (
    TracedSession,
    record_traced_session,
    recorded_sessions,
)
from ..recording.transcripts.compared import Compared, first_and_more
from ..recording.transcripts.copies import (
    Twice,
    Unseen,
    copy_path,
    last_written,
    removed_since,
    unread_why,
)
from ..settings import Host
from ..state import DESTINATIONS_BYTES, Unread
from .brief import shortened
from .records.net_events import (
    capture_incomplete,
    capture_recorders,
    destination_key,
    opened_files,
    proxy_event,
    reached_from,
    reached_key,
    slowed,
    through_proxy,
)
from .records.noted import noted_events
from .records.recorded import Recorded, Traced
from .records.wire import BY_LOOKUP, on_the_wire
from .shown import LOG_SHORT, reached, sidecar_ended, silence, size
from .transcripts.calls import (
    outside_sandbox_calls,
    secrets_called,
    secrets_said,
    written_paths,
)
from .transcripts.entries import Reading, short_id, unreadable_lines
from .transcripts.outcomes import outside, taken_path
from .transcripts.planted import FLAG, read_said
from .transcripts.summary import planted_reads
from .unicode_known import known_lower

# To one destination in one session, from this many bytes on it is said.
# Not to the model's API, where the conversation goes again with every
# step (see model_api.py): a session that reaches the model another way
# has that way said as a large upload, which it is, or as one to the
# model's API by a lookup alone, where a lookup alone names its address
# as that.
LARGE_UPLOAD = 10_000_000
# Of one kind of thing, how many are said
MOST_SAID = 8
# The destinations kept per project, the ones reached longest ago go first
KEPT_DESTINATIONS = 2000
# Of the destinations a session reached for the first time, no more than
# this many are noted to be known, those it reached first: one session
# that reaches thousands would push every one the project usually
# reaches out of the record, to be said new at every session after. A
# quarter of it, so that four such sessions in a row are needed for the
# usual ones that none of them reached to go. What it reached past them
# stays new, said again by the next session that reaches it: more is
# said for it, never less.
MOST_NEW_NOTED = KEPT_DESTINATIONS // 4
# The directory where the files a session writes are its own scratch, a
# tmpfs that goes with it (see SCRATCH of session.py): of those written
# outside the project they are said last
SCRATCH_DIR = "/tmp"  # noqa: S108, in the container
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


@dataclass
class Reach:
    """A destination as the digest says it: how it is shown, and what it
    is ranked by among the others (see rank), whether something of it
    stands out, the name it was reached by, empty for none, and how much
    was sent there."""

    shown: str
    flagged: bool = False
    name: str = ""
    sent: int = 0

    @property
    def under(self) -> str:
        """The domain its name is under, the name less its first label,
        none for one without a name."""
        _, _, rest = self.name.partition(".")
        return rest if "." in rest else self.name

    def rank(self, crowd: Counter[str]) -> tuple[bool, bool, int, int]:
        """What is said first: what stands out, then what was reached
        with no name, then what was sent the most, then what has the
        fewest others under its domain (crowd, by under) among those it
        is ranked with. A session chooses the order it reaches things
        in, and would have what matters be the one past those said:
        eight names under one domain come after one of its own."""
        return (not self.flagged, bool(self.name), -self.sent, crowd[self.under])


def _sent(connection: Connection) -> int:
    """What a session sent over a connection: what its packets told by
    then of one left open or reset by the other end, which a session that
    never closes the socket it uploads over would otherwise have counted
    as none."""
    if connection.sent is not None:
        return connection.sent
    return connection.so_far[0] or 0


def _sent_more(connection: Connection) -> bool:
    """Whether a session sent more over a connection than _sent says, how
    much more not known: its way out carried more than its count, as of
    one that went on once its part of the capture stopped, see
    Connection.uncounted."""
    return connection.uncounted[0]


def _destinations(capture: Capture, filtered: bool) -> dict[str, Reach]:
    """Each destination of a capture as it is known by, in the order it
    was first reached, with how it is shown and what it is ranked by: of
    the connections that stand out and the lookups that do. Not the
    egress proxy of a session behind the filter (filtered): where that
    one went is the proxy's log to say, see _let_through."""
    found: dict[str, Reach] = {}
    noticed = {id(connection) for _, _, connection in capture.noticed}
    looked_up = {known_lower(lookup.name) for _, lookup in capture.dns.flagged}
    reaches = [
        (c.address, c.port, "tcp", c.when, _sent(c), id(c) in noticed)
        for c in capture.connections
        if not through_proxy(c.port, filtered)
    ]
    reaches += [
        (f.address, f.port, f.transport, f.when, f.sent, False) for f in capture.flows
    ]
    for address, port, transport, when, sent, stands_out in reaches:
        name = capture.name_of(address, when)
        key = destination_key(transport, name, address, port)
        reach = found.get(key)
        if reach is None:
            shown = reached(capture, address, port, transport, when)
            reach = found[key] = Reach(shown, name=known_lower(name or ""))
        reach.flagged |= stands_out or known_lower(name or "") in looked_up
        reach.sent += sent
    return found


def _let_through(recorded: Recorded) -> dict[TracedSession, dict[str, Reach]]:
    """Each destination the egress proxy let filtered sessions through
    to, as it is known by (see reached_key), in the order it was first
    asked for, by the line of the record of the address it was asked
    from: where a session behind the filter went, whose connections all
    go to the proxy. None where the proxy's log cannot be read."""
    found: dict[TracedSession, dict[str, Reach]] = {}
    for request, by in recorded.requests or ():
        asked = proxy_event(request)
        key = reached_key(asked, filtered=True)
        if key is None:
            continue
        host = known_lower(request.host)
        shown = flat(f"{asked.fields['protocol']} {host}:{request.port}")
        reach = found.setdefault(by, {}).setdefault(key, Reach(shown, name=host))
        reach.sent += request.sent or 0
    return found


def _add_reached(found: dict[str, Reach], there: dict[str, Reach]) -> None:
    """Add the destinations one record reached to those found so far, a
    destination of both as one."""
    for key, reach in there.items():
        had = found.setdefault(key, reach)
        if had is not reach:
            had.flagged |= reach.flagged
            had.sent += reach.sent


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


class _Hosts:
    """What was sent, summed by host: the destinations that share an
    address or a name are one, whatever their ports. A session that
    sends a lot in parts, to ten ports of one address, to ten addresses
    of one name or to one address under ten names, has it said as one.
    Each host by what was sent to each of its destinations as shown, and
    whether that is the least of it."""

    def __init__(self) -> None:
        self._above: dict[str, str] = {}
        self._sent: dict[str, Counter[str]] = {}
        # The destinations, as shown, that may have been sent more than
        # is counted, see _sent_more
        self._more: set[str] = set()

    def _top(self, node: str) -> str:
        """The address or name that stands for the host a node is of."""
        top = self._above.setdefault(node, node)
        while top != self._above[top]:
            top = self._above[top]
        # Each on the way to it then goes there in one step
        while self._above[node] != top:
            self._above[node], node = top, self._above[node]
        return top

    def add(
        self,
        shown: str,
        address: str | None,
        name: str | None,
        sent: int,
        more: bool = False,
    ) -> None:
        """What was sent to a destination as shown, reached at an address
        (none through a proxy, which looked it up) by a name or by none,
        more than that when told."""
        if more:
            self._more.add(shown)
        nodes = [f"address {address}"] if address else []
        nodes += [f"name {known_lower(name)}"] if name else []
        at = self._top(nodes[0] if nodes else f"shown {shown}")
        for node in nodes[1:]:
            by = self._top(node)
            if by != at:
                self._above[by] = at
                self._sent.setdefault(at, Counter()).update(self._sent.pop(by, {}))
        self._sent.setdefault(at, Counter())[shown] += sent

    def lines(self, through: str = "") -> tuple[list[str], int]:
        """The hosts a lot was sent to, the most first, each by the
        destination it was sent the most to and how many others of it
        there are, with what was said of them in all."""
        lines = []
        said = 0
        hosts = sorted(self._sent.values(), key=lambda sent: -sum(sent.values()))
        for sent in hosts:
            total = sum(sent.values())
            if total < LARGE_UPLOAD:
                break
            said += total
            (most, _), *others = [one for one in sent.most_common() if one[1]]
            more = f" and {len(others)} more of the same host" if others else ""
            sum_of = f"{self._least(sent)}{size(total)}"
            lines.append(f"sent {sum_of} to {shortened(most)}{more}{through}")
        return lines, said

    def _least(self, sent: Iterable[str]) -> str:
        """What is said ahead of a sum of what was sent to destinations,
        as shown, that is the least of it: of one that may have been sent
        more, see _sent_more."""
        return "at least " if any(shown in self._more for shown in sent) else ""

    def total(self) -> int:
        return sum(sum(sent.values()) for sent in self._sent.values())

    def total_said(self) -> str:
        """All that was sent, said as a size, the least of it when so."""
        every = [shown for sent in self._sent.values() for shown in sent]
        return f"{self._least(every)}{size(self.total())}"

    def __len__(self) -> int:
        """How many destinations something was sent to."""
        return sum(
            bool(count) for sent in self._sent.values() for count in sent.values()
        )


def _sent_lines(hosts: _Hosts, through: str = "", alone: bool = False) -> list[str]:
    """What was sent where a lot was, by host (see _Hosts), and a line
    for all that was sent elsewhere than the model's API when that is a
    lot and more than those say: a session can send it in parts each too
    small to be said, to as many hosts as it likes. Alone, of what went
    to the model's API by a lookup alone, which is said as that."""
    lines, said = hosts.lines(through)
    total = hosts.total()
    if total >= LARGE_UPLOAD and total > said:
        elsewhere = "" if alone else ", elsewhere than the model's API"
        lines.append(
            f"sent {hosts.total_said()} in all to {len(hosts)} destinations"
            f"{through}{elsewhere}"
        )
    return lines


def _uploads(
    capture: Capture, filtered: bool, places: ModelPlaces = ANTHROPIC_ONLY
) -> list[str]:
    """The hosts a lot was sent to, the most first, and all that was sent,
    see _sent_lines. Not to the addresses Anthropic publishes for the
    model's API, and of a filtered session not to the proxy, which
    everything goes through: what went where behind it is not told apart
    here, see _denied_lines. What went to an address a lookup alone names
    as the model's API (see ModelPlaces) is said apart, as that: a
    session can have a lookup name any address so."""
    hosts = _Hosts()
    looked_up = {} if filtered else places.looked_up(capture.dns.answered)
    by_lookup = _Hosts()
    for connection in capture.connections:
        behind_proxy = through_proxy(connection.port, filtered)
        if not behind_proxy and not is_model_api(connection.address):
            address, port, when = connection.address, connection.port, connection.when
            named = looked_up.get(address)
            sent_to = by_lookup if named and named.since <= when else hosts
            sent_to.add(
                reached(capture, address, port, "tcp", when),
                address,
                capture.name_of(address, when),
                _sent(connection),
                _sent_more(connection),
            )
    for flow in capture.flows:
        if not is_model_api(flow.address):
            hosts.add(
                reached(capture, flow.address, flow.port, flow.transport, flow.when),
                flow.address,
                capture.name_of(flow.address, flow.when),
                flow.sent,
            )
    return _sent_lines(hosts) + _sent_lines(by_lookup, f", {BY_LOOKUP}", alone=True)


def _last_reached(noted: object) -> float:
    """When a destination was last reached as the record has it, long ago
    for what is not a time."""
    return float(noted) if isinstance(noted, (int, float)) else 0.0


def newly_reached(host: Host, found: Collection[str]) -> list[str]:
    """Of the destinations found, each as destination_key has it, those
    no session of the project was noted to reach before, in the order of
    found, and note them as reached now: those known, and of the new ones
    the first MOST_NEW_NOTED. None of them for the first session that is
    noted. A record that cannot be read is set aside and said, not
    written over: this session is then the first."""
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
        new = [key for key in found if key not in known]
        noted = [key for key in found if key in known] + new[:MOST_NEW_NOTED]
        known.update(dict.fromkeys(noted, round(time.time())))
        latest = sorted(known.items(), key=lambda item: _last_reached(item[1]))
        record.write(dict(latest[-KEPT_DESTINATIONS:]))
    return [] if first else new


def _headed(heading: str, items: list[str]) -> list[str]:
    """A heading and the first few of what it is about, none without any,
    each cut as the header of a trace cuts it: what they name is the
    session's to make as long as it likes."""
    if not items:
        return []
    more = len(items) - MOST_SAID
    return [
        heading,
        *(f"  {shortened(item)}" for item in items[:MOST_SAID]),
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


def _capture_lines(
    kept: Traced, capture: Capture, filtered: bool, places: ModelPlaces
) -> list[str]:
    """What the capture of a session's container gives, but for where it
    went: what it sent a lot to, who connected to it, the connections and
    lookups that stand out, and what of it the capture does not hold.
    With where the model's API is, see _uploads."""
    lines = _uploads(capture, filtered, places)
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
    if capture.unnoticed:
        lines.append(
            f"{capture.unnoticed} more connections of its capture stood out and"
            f" were not kept, past the first {len(capture.noticed)}"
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
    project had gone before: by its captures, and behind the egress
    filter by what the proxy let it through to. Of one whose line of
    the record names a capture or a record of processes that cannot be
    read, that: what the session did there is not told. A capture that
    was lost is said as it is copied out, see CaptureSidecar.not_copied."""
    lines: list[str] = []
    found: dict[str, Reach] = {}
    # Each line of the record that tells where the session went, of a
    # capture or of an address the proxy was asked from, with the
    # destinations reached by it
    reached_by: list[tuple[TracedSession, list[str]]] = []
    filtered = bool(recorded.filtered)
    for kept in recorded.traced:
        session = kept.session
        if kept.processes:
            lines += _record_lines(kept.processes, session)
        elif session.processes:
            lines.append(UNREAD_RECORD.format("the record of its processes"))
        if kept.capture is not None:
            reached_there = _destinations(kept.capture, filtered)
            reached_by.append((session, list(reached_there)))
            _add_reached(found, reached_there)
            places = recorded.places(session)
            lines += _capture_lines(kept, kept.capture, filtered, places)
        elif session.capture:
            lines.append(UNREAD_RECORD.format("its capture"))
    for by, asked in _let_through(recorded).items():
        reached_by.append((by, list(asked)))
        _add_reached(found, asked)
    told = recorded.captured or (filtered and recorded.requests is not None)
    new = _new_lines(host, found if told else None, reached_by)
    return [*new, *lines]


def _new_lines(
    host: Host,
    found: dict[str, Reach] | None,
    reached_by: Iterable[tuple[TracedSession, list[str]]],
) -> list[str]:
    """Where a session went that no session of the project had gone
    before (see newly_reached), of what its records found, none where
    no record tells where it went: those that stand out first, see
    Reach.rank. And how many of them were not noted to be known, past
    MOST_NEW_NOTED. Those noted are noted with the line of each record
    that reached them too, given with what each reached, see
    _noted_new."""
    if found is None:
        return []
    keys = newly_reached(host, found)
    _noted_new(host, reached_by, keys)
    reaches = [found[key] for key in keys]
    crowd = Counter(reach.under for reach in reaches)
    new = [reach.shown for reach in sorted(reaches, key=lambda one: one.rank(crowd))]
    lines = _headed("reached for the first time from this project:", new)
    unnoted = len(new) - MOST_NEW_NOTED
    if unnoted > 0:
        lines.append(
            f"  {unnoted} of them are not noted to be known, past the"
            f" {MOST_NEW_NOTED} one session adds: the next session that"
            " reaches them has them said again"
        )
    return lines


def _noted_new(
    host: Host, reached_by: Iterable[tuple[TracedSession, list[str]]], new: list[str]
) -> None:
    """Note again each line of the record that tells where the session
    went, of a capture or of an address the egress proxy was asked from,
    with the destinations reached by it of those that are new and noted
    to be known (see newly_reached), for a trace of the session to say
    them new: a fact once it is over, which a later session that reaches
    them does not change. MOST_NEW_NOTED of them at the most, each by a
    digest (see TracedSession.new), a line is no longer for what a
    session reached: that it reached more is noted, for the trace to say
    that it does not mark them all. Not a line that reached none. One
    that cannot be written is passed over, the digest says them all the
    same."""
    noted, more = set(new[:MOST_NEW_NOTED]), set(new[MOST_NEW_NOTED:])
    for session, reached_there in reached_by:
        its_own = [key for key in reached_there if key in noted]
        cut = not more.isdisjoint(reached_there)
        if its_own or cut:
            with suppress(OSError):
                record_traced_session(host, session.noting_new(its_own, cut))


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
    # of a session whose every connection is to the proxy. By the host it
    # asked for, the proxy is what looked up its address
    hosts = _Hosts()
    for request, session in recorded.requests:
        if request.denied or not request.sent:
            continue
        # Of the session's model, as its start noted where that was
        if not recorded.places(session).host(request.host):
            place = f"{request.host}:{request.port}" if request.place else request.url
            hosts.add(flat(place), None, request.host, request.sent)
    return [
        *_sent_lines(hosts, " through the egress filter"),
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
    lines += _twice_lines(named, compared, since)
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
    if compared.not_compared:
        lines.append(
            f"{named} was NOT COMPARED with its copies, {compared.not_compared}"
        )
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
    noted = _of_the_session(compared.unseen, since)
    if not noted:
        return []
    said = (
        f"{named} was NOT SEEN {first_and_more(noted, compared.more_unseen)}:"
        " what the session wrote and took out of it then is in no copy"
    )
    return [said]


def _twice_lines(named: str, compared: Compared, since: float) -> list[str]:
    """The line that says the launcher found a transcript in two places
    at once at times while the session that started at since ran, none
    when it did not, as _unseen_lines says those it could not see it."""
    noted = _of_the_session(compared.twice, since)
    if not noted:
        return []
    said = (
        f"{named} was IN TWO PLACES {first_and_more(noted, compared.more_twice)}:"
        " the launcher copied one, what was written to the other then is in no"
        " copy"
    )
    return [said]


def _of_the_session[T: (Unseen, Twice)](times: Iterable[T], since: float) -> list[T]:
    """Of the times noted next to a copy, those of the session that
    started at since: still going on, or ended after it started."""
    return [one for one in times if one.until is None or one.until >= since]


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
    # Each with whether it is in the session's scratch
    written: list[tuple[str, bool]] = []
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
            (flat(file), is_within(taken_path(file, project_dir, cwd), SCRATCH_DIR))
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
    lines += _removed_lines(host, start, lengths or {})
    return [
        *_headed("written outside the project:", _scratch_last(written)),
        *_headed(
            "acted OUTSIDE SANDBOX, through Anthropic:", list(dict.fromkeys(away))
        ),
        *_headed(
            "files of secrets that Claude Code's own tools were called on:",
            list(dict.fromkeys(taken)),
        ),
        *lines,
    ]


def _scratch_last(written: list[tuple[str, bool]]) -> list[str]:
    """The files written outside the project, each once, those in the
    session's scratch last (see SCRATCH_DIR), the others in the order
    they were written: what a session leaves there goes with it, and one
    that writes there first would have what outlives it be past those
    said."""
    once: dict[str, bool] = {}
    for file, scratch in written:
        once.setdefault(file, scratch)
    return sorted(once, key=lambda file: once[file])


def _removed_lines(host: Host, start: float, there: Iterable[Path]) -> list[str]:
    """What became of the transcripts that are not listed now, of those
    that were there as the session started and of those the launcher
    copied since (see removed_since): removed, or closed to the launcher,
    or in a directory that cannot be listed, which is not one that is
    gone. One that ran before and that the session did not write to is
    as much the session's to remove, and what it did is then in the
    launcher's copy alone, where there is one. No more than MOST_SAID of
    them, those of sessions first, and how many more: a session can
    remove any number."""
    removed = sorted(
        removed_since(host, start, there),
        key=lambda path: subagent_session(path) is not None,
    )
    lines = []
    for path in removed[:MOST_SAID]:
        session = subagent_session(path)
        whose = "a subagent of " if session else ""
        named = f"the transcript of {whose}{short_id(session or path)}"
        copied = copy_path(host, path).is_file()
        shown = (
            "--trace shows the launcher's copy of it"
            if copied
            else "the launcher has NO COPY of it"
        )
        why = unread_why(host, path)
        if why is Unopened.GONE:
            lines.append(f"{named} was removed, {shown}")
        elif why is not None:
            lines.append(f"{named} CANNOT BE READ, {why.value}: {shown}")
        else:
            lines.append(f"{named} is in a directory that CANNOT BE LISTED")
    more = len(removed) - MOST_SAID
    if more > 0:
        lines.append(f"and {more} more transcripts removed or out of sight")
    return lines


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


def _wire_rows(noted: list[Event], read: list[Recorded]) -> list[tuple[str, str]]:
    """Of a session whose requests to the model are noted, the rows a
    trace has of where its capture saw them go (see on_the_wire): how
    many were seen there and how many NOT SEEN, the uploads to the
    model's API no request accounts for, and all that went there. The
    session's own word next to the launcher's, as a trace says it. None
    without requests noted, of which the uploads to the model's API are
    the conversation, said by a trace, nor once the network was not
    read."""
    if not read or not any(event.kind is Kind.REQUEST for event in noted):
        return []
    rows, _ = on_the_wire(noted, read[0])
    return rows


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
    # What the network part read, for the requests noted to be placed in
    # what its capture saw go
    read: list[Recorded] = []

    def network() -> list[str]:
        sessions = [
            found
            for found in recorded_sessions(host, start, end)
            if found.name == session and found.start >= start - 1
        ]
        recorded = Recorded(host, sessions, start, end)
        read.append(recorded)
        return [*_network_lines(host, recorded), *_denied_lines(recorded)]

    def noted() -> list[str]:
        rows, events = noted_events(host, start, end, session)
        return [f"{about} {said}" for about, said in rows + _wire_rows(events, read)]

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
