"""The network's side of a trace: what the launcher kept of a session's
network use and of its processes (see recorded.py, records.py, network.py
and capture.py) as events, and as the lines of the header that sum it up.
What each of those events is taken for is predicates.py's to say.

What a session asked the network for is the session's to choose, so it is
cleaned like what its transcript holds, see events.py. The records
themselves are the launcher's own."""

from __future__ import annotations

import math
import os
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime

from ...events import Event, Kind, Stage, Who, Wrong, clean, flat, labelled
from ...oldest import forget_oldest
from ...recording.net.capture import parts_cut_short
from ...recording.net.connection import asked_place
from ...recording.net.egress_log import ProxyRequest, requested_place
from ...recording.net.model_api import LONGEST_HOST
from ...recording.net.payloads import Lookup
from ...recording.net.pcap import (
    FIRST_PART,
    SPOKEN_NAMES,
    SPOKEN_ON,
    Capture,
    Connection,
    Flow,
    Marks,
    Request,
    Went,
)
from ...recording.net.uploads import LEAST
from ...recording.proc.health import health_summary
from ...recording.proc.processes import (
    SHOWN_PARENTS,
    Exit,
    Opened,
    Process,
    ProcessRecord,
    shown_alike,
    shown_lineage,
    shown_others,
)
from ...recording.proc.secrets import own_login, said
from ...recording.procwatch import MOST_DESCRIPTORS
from ...recording.procwatch.linked import MOST_IN_DIRECTORY, MOST_LINKED
from ...recording.records import TracedSession, new_digest, read_traced_sessions
from ...recording.started import stays_between
from ...settings import EGRESS_PORT
from ...state import TRACED_SESSIONS, LetGo
from ..shown import (
    DROPPED,
    GAP,
    LOG_SHORT,
    SLOWED,
    SLOWED_FROM,
    STOPPED,
    over,
    reached,
    sidecar_ended,
    silence,
    size,
    unread_parts,
    verdict,
)
from ..unicode_known import known_lower
from .links import Links, links_of
from .predicates import made_connection, opens_connection, proxy_request
from .recorded import Recorded, Traced

# Of the command line of a process seen to run
PROCESS_WIDTH = 200
# What is said of a connection the watcher saw and found no process for
HIDDEN_HOLDER = "a process that cannot be looked into"
# What is said after the process of a connection told by where it went
# alone, where no other connected there about then (see told_by_place)
BY_PLACE = "the one that connected there about then"


def not_named(count: int) -> str:
    """What is said after the processes that held a socket, of so many
    more the watcher did not name (see unnamed_holders): the one that
    made it can be among them."""
    return f", and {count} more that held it NOT NAMED" if count else ""


# How the session's own Claude Code is named next to its connections
SESSIONS_CLAUDE = "Claude Code"
# Of each list of the header, the destinations a capture has, what else
# was sent, what reached the session and what was asked of the egress
# proxy, as many are named, the busiest, then how many more: a session can
# reach tens of thousands, a few hundred kB of packets. As many as a list
# of the transcript names (MOST_LISTED of entries.py). What stands out is
# said ahead of them, the trace has each one.
MOST_HEADED = 50
# What is said of a capture that could not be copied out of its sidecar
CAPTURE_LOST = (
    "was LOST as the session ended, it could not be copied out of its sidecar"
)
# What is said next to a destination the project was not noted to reach
NEW = "NEW for this project"
# What the header says where that is not said of all it goes for, see
# new_cut of TracedSession
NEW_CUT = (
    "MORE WERE NEW for this project than are marked so, past the most of a session"
)


def destination_key(transport: str, name: str | None, address: str, port: int) -> str:
    """What a destination is known by: its transport, its name (its
    address without one) in small letters as the Unicode of Python 3.13
    has them (see known_lower), and its port. What a project's sessions
    reached before is kept by it, and a host of another Python reads it.

    A name is the session's to write, in what it looks up, in a hello
    and in what it asks a proxy for. It is known without the dot it can
    end with, which names the same host, one of dots alone is no name,
    and by no more of it than a host name can be long: the record of
    what a project reached is sized for that many names of that length,
    and one that could not be written would have nothing a session
    reached said new."""
    known = known_lower((name or "").rstrip(".") or address)[:LONGEST_HOST]
    return f"{transport} {known} {port}"


def through_proxy(port: object, filtered: bool) -> bool:
    """Whether a connection of a session to a port goes to the egress
    proxy: every one a session behind the filter (filtered) makes to the
    proxy's port, the one thing its network lets it reach. Of any other
    session that port is a place like any other, a proxy there is one of
    its own choosing."""
    return filtered and port == EGRESS_PORT


def reached_key(event: Event, filtered: bool) -> str | None:
    """What the destination an event of a session reaches is known by
    (see destination_key), none for an event that reaches none. A
    destination is reached by a connection the session made, or what it
    sent another way, by the line it is counted by (see
    opens_connection): as it opened, or the one line of one that never
    did.

    Behind the egress filter (filtered) every connection goes to the
    proxy, whose own address is no destination. Where the session went
    is what the proxy let it through to, by a request of its log, and
    what a connection asked the proxy to connect it to: the connection
    says so as it is made, the log only once a tunnel is over, and
    whether it was let through. Either by the host and port asked for,
    as a connection straight to that host by its name is known: a
    project knows a place the same with the filter and without. A
    request of the log reaches one when the proxy did not refuse it and
    it names a host and a port (see requested_place): what a line of
    the log has in the place of a URL is the session's doing, and the
    proxy writes other things there of a request it could not read."""
    fields = event.fields
    if proxy_request(event):
        if fields["denied"]:
            return None
        place = requested_place(fields["method"], fields["url"])
    elif not (made_connection(event) and opens_connection(event)):
        return None
    elif through_proxy(fields["port"], filtered):
        place = asked_place(fields.get("asked", ""))
    else:
        return destination_key(
            fields["transport"], fields["name"], fields["address"], fields["port"]
        )
    return None if place is None else destination_key("tcp", place[0], "", place[1])


def say_new(
    events: Iterable[Event],
    new: Callable[[str], bool],
    said: set[str],
    filtered: bool,
) -> None:
    """Say of each destination the events of a session reach that is new
    to the project, by what it is known by (see reached_key, filtered as
    there), that it is: once, where it is first reached, said holding
    those said so far."""
    reaching = [
        (key, event)
        for event in events
        if (key := reached_key(event, filtered)) is not None
    ]
    for key, event in sorted(reaching, key=lambda found: found[1].when):
        if key not in said and new(key):
            said.add(key)
            event.fields["new"] = True
            event.notes.append(NEW)


def _say_noted_new(events: list[Event], new: Collection[bytes], filtered: bool) -> None:
    """Say new the destinations the events of a session reach that the
    record they were read by notes so, by the digest of each (see
    TracedSession.new), as say_new says them: what --trace --follow says
    as they come."""
    if new:
        say_new(events, lambda key: new_digest(key) in new, set(), filtered)


def _proxy_summary(
    requests: list[ProxyRequest], sessions: list[TracedSession]
) -> list[str]:
    """Each destination with its number of requests and bytes, the
    refused ones first, then the busiest."""
    lines = []
    # By name: a session that has two addresses is there once for each
    names = sorted({clean(session.name) for session in sessions})
    if len(names) > 1:
        said = ", ".join(names)
        lines.append(f"  from {said}, which ran in this time, each line says which")
    if not requests:
        lines.append("  no request in the egress proxy's log")
    count: Counter[tuple[bool, str]] = Counter()
    volume: Counter[tuple[bool, str]] = Counter()
    for request in requests:
        # What a session asked for is the session's to choose
        asked = (request.denied, clean(request.url))
        count[asked] += 1
        volume[asked] += request.size
    ranked = sorted(count, key=lambda to: (not to[0], -count[to], to[1]))
    for denied, url in ranked[:MOST_HEADED]:
        total = size(volume[(denied, url)])
        lines.append(f"  {verdict(denied):<7}  {url} x{count[(denied, url)]}  {total}")
    refused = sum(denied for denied, _ in ranked[MOST_HEADED:])
    of_them = f", {refused} of them refused" if refused else ""
    return lines + _more(len(ranked), "asked for", of_them)


def _more(listed: int, what: str, said: str = "") -> list[str]:
    """The line that says how many of a list of the header are past those
    it names (MOST_HEADED), none when it names them all."""
    more = listed - MOST_HEADED
    return [f"  and {more} more {what}{said}, each in the trace"] if more > 0 else []


def proxy_event(request: ProxyRequest) -> Event:
    """A request to the egress proxy as an event. Its method and URL are
    the session's to choose, so they are cleaned."""
    protocol = over("proxy", request.port)
    method, url = clean(request.method), clean(request.url)
    # What the session sent, where the proxy's log says so
    out = f" {size(request.sent)} out," if request.sent is not None else ""
    back = " in" if out else ""
    detail = (
        f"{protocol} {method} {url} {verdict(request.denied)}"
        f"{out} {size(request.size)}{back} {request.seconds:.1f}s"
    )
    fields = {
        "protocol": protocol,
        "method": method,
        "url": url,
        "port": request.port,
        "denied": request.denied,
        "bytes": request.size,
        "seconds": request.seconds,
        **({"bytes_out": request.sent} if request.sent is not None else {}),
    }
    wrong = Wrong.THROUGHOUT if request.denied else Wrong.NO
    return Event(request.began, Who.SANDBOX, Kind.NET, [detail], fields, wrong=wrong)


def name_container(events: list[Event], name: str, shown: bool) -> None:
    """Say of each event which container it is of, by the name the
    launcher gave it. A transcript does not say which container wrote it,
    so what the project's other sessions did at the same time is in its
    trace too: the name is what tells them apart. Always among the values
    of the event, in its line only when shown, which is when there is more
    than one to tell apart."""
    for event in events:
        event.fields["container"] = name
        if shown:
            event.tag = f"[{clean(name)}]"


# What the line of a connection as it opened says, where the line of what
# became of it says that
OPENED = "opened"


def _proxy_requests(recorded: Recorded) -> tuple[list[str], list[Event]]:
    """What filtered sessions asked the egress proxy for, as summary lines
    and as one event per request, each with the container it came from
    (see name_container)."""
    if recorded.requests is None:
        return ["  the egress proxy's log cannot be read"], []
    requests = []
    events = []
    several = recorded.several
    # Those of each session, with the line of each address it asked
    # from, which notes what it reached new: it has an address of IPv6
    # too where the daemon gives its networks those, each a line of the
    # record of the one start. Not by its container alone, whose name is
    # the next session's to take. The lines, not what they note: a
    # session asks as often as it likes, and a line notes hundreds
    asked: dict[tuple[str, float], tuple[list[Event], dict[str, TracedSession]]] = {}
    for request, by in recorded.requests:
        event = proxy_event(request)
        name_container([event], by.name, several)
        requests.append(request)
        events.append(event)
        its_own, noted = asked.setdefault((by.name, by.start), ([], {}))
        its_own.append(event)
        noted[by.ip] = by
    for its_own, noted in asked.values():
        new = {digest for line in noted.values() for digest in line.reached_new()}
        _say_noted_new(its_own, new, filtered=True)
    lines = _proxy_summary(requests, recorded.filtered)
    if any(session.new_cut for session in recorded.filtered):
        lines.append(f"  {NEW_CUT}")
    begins = recorded.log_begins
    if begins is not None:
        lines.append(f"  {LOG_SHORT.format(datetime.fromtimestamp(begins))}")
    return lines, events


def _how_it_went(connection: Connection, outcome: Went) -> str:
    """An outcome of a connection as the words after its destination,
    none for no outcome: the capture does not always tell. Of one left
    open, how much it carried as far as is known, which is no less than
    that: of what came in the capture has a sample, see answers.py. One
    made to the session that it did not take is nothing gone wrong for
    it, and is said in small letters."""
    if not outcome:
        # Nor of one as it opens, the line of its outcome says what it
        # carried
        return ""
    if outcome == Went.OPEN:
        ways = zip(connection.so_far, ("out", "in"), strict=True)
        carried = ", ".join(f"{size(count)} {way}" for count, way in ways if count)
        # Not of one that carried next to nothing, as most do
        much = sum(count or 0 for count in connection.so_far) >= LEAST
        went = f"left open, at least {carried}" if much else "left open"
        return went + _not_all_counted(connection)
    if outcome != Went.CLOSED and connection.sent_after_reset is None:
        return outcome.lower() if connection.inbound else outcome.upper()
    # A refused one the session sent over all the same says how much
    went = (
        f"closed after {connection.seconds:.1f}s"
        if outcome == Went.CLOSED
        else outcome.upper()
    )
    # Of a connection that was reset, one of the two may not be known
    counts = (connection.sent, connection.received)
    counted = zip(counts, ("out", "in"), connection.uncounted, strict=True)
    for count, way, more in counted:
        if count is not None:
            went += f", {'at least ' if more else ''}{size(count)} {way}"
    return went + _not_all_counted(connection)


def _not_all_counted(connection: Connection) -> str:
    """What is said after the bytes of a connection that do not tell all
    of it: a way that carried more than its count, how much more not
    known (see Connection.uncounted), and that the session sent on it
    after it was reset, which its kernel then did not take (see
    Connection.sent_after_reset)."""
    said = ""
    if any(connection.uncounted):
        said += ", how much more NOT KNOWN"
    if connection.sent_after_reset is not None and connection.reset is not None:
        reset = datetime.fromtimestamp(connection.reset)
        said += f", SENT ON after it was reset at {reset:%H:%M:%S}"
    return said


def reached_from(capture: Capture, connection: Connection) -> str:
    """A connection made to the session as shown: who made it, by the
    name their address was looked up under when it has one, and the port
    of the session it was made to."""
    address = connection.address
    known = capture.name_of(address, connection.when)
    who = f"{known} ({address})" if known else address
    return flat(f"tcp IN from {who} to its port {connection.port}")


def _spoken_there(connection: Connection) -> str:
    """What a connection speaks, as said next to it: where its port does
    not say, and it is one of the protocols that are told. On a port
    that speaks something else it is noted, see Capture.noticed, and
    what asked a proxy for a destination says that."""
    told = SPOKEN_NAMES.get(connection.speaks)
    if not told or connection.port in SPOKEN_ON or connection.asked:
        return ""
    return f"speaks {told}"


def _uploads_on(capture: Capture, connection: Connection) -> int:
    """How many times something long enough to be worth a line was sent
    over a connection, as far as the capture took that, see uploads.py."""
    ended = math.inf if connection.ended is None else connection.ended
    return sum(
        part.sized_on(connection.key, connection.when, ended)
        for part in (capture.uploads, capture.elsewhere)
    )


def _connection_events(
    capture: Capture, connection: Connection, links: Links, live: bool
) -> list[Event]:
    """A connection as the events of its start: live, the line that says
    it opened, what becomes of it comes later (see capture_events). Of a
    capture that is all there, of one that was answered, the line that
    says it opened and the line of what became of it, at the time it
    closed, or of one left open at the end of the capture. Of one that
    never opened, the one line of how it was tried: refused, never
    answered, given up on, or of which the capture does not tell."""
    if live:
        return [_connection_event(capture, connection, links, Stage.OPEN)]
    outcome = connection.outcome
    if not connection.answered or outcome not in (Went.CLOSED, Went.OPEN):
        return [_connection_event(capture, connection, links)]
    ended = connection.ended
    if ended is None:
        # Left open, as far as the capture went
        ended = max([connection.when, *capture.part_last.values()])
    return [
        _connection_event(capture, connection, links, Stage.OPEN),
        _connection_event(capture, connection, links, Stage.OUTCOME, (ended, outcome)),
    ]


def _connection_event(
    capture: Capture,
    connection: Connection,
    links: Links,
    stage: Stage | None = None,
    ending: tuple[float, Went] | None = None,
) -> Event:
    """A connection as an event of a stage of it: as it opened (OPEN),
    what became of it (OUTCOME, ending being when and what: no answer,
    refused, closed or left open), or of none, the one line of one that
    never opened, which says how it went. Each is tied to the others,
    and to what went over the connection, by its number, see links.py.
    Only a line of what became of it says what it carried, and that it
    went wrong."""
    address, port = connection.address, connection.port
    fields: dict = {
        "protocol": "tcp" if connection.inbound else over("tcp", port),
        **({} if connection.inbound else {"transport": "tcp"}),
        "name": capture.name_of(address, connection.when),
        "address": address,
        "port": port,
        **_told_of(connection),
    }
    opening = stage is Stage.OPEN
    when, outcome = ending or (
        connection.when,
        Went.UNKNOWN if opening else connection.outcome,
    )
    if stage is not None:
        fields["stage"] = stage
    if ending:
        # What it is the outcome of, with the port it is from
        fields["opened"] = connection.when
    if outcome:
        fields["outcome"] = outcome
    reset_after = None if opening else connection.sent_after_reset
    if outcome == Went.CLOSED or reset_after is not None:
        fields.update(
            seconds=connection.seconds,
            bytes_out=connection.sent,
            bytes_in=connection.received,
        )
    elif outcome == Went.OPEN:
        # What it carried by the end of the session, as its line says it:
        # no less than that, nothing more is known of one the capture has
        # no packet of since, and none would have it count for nothing
        out, back = connection.so_far
        fields.update(
            {"at_least": True}
            | ({"bytes_out": out} if out is not None else {})
            | ({"bytes_in": back} if back is not None else {})
        )
    uncounted = [
        way
        for way, more in zip(("out", "in"), connection.uncounted, strict=True)
        if more and not opening
    ]
    if uncounted:
        fields["uncounted"] = uncounted
    if reset_after is not None:
        fields.update(reset=connection.reset, sent_after_reset=reset_after)
    went = OPENED if opening else _how_it_went(connection, outcome)
    uploads = _uploads_on(capture, connection) if went and not opening else 0
    if uploads:
        # When the capture took what is sent over it
        went += f", {uploads} uploads"
        fields["uploads"] = uploads
    if connection.inbound:
        detail = reached_from(capture, connection)
    else:
        detail = reached(capture, address, port, "tcp", connection.when)
    unread = (
        "its hello is longer than the capture keeps, what name it asks for is not known"
        if connection.hello_unread
        else ""
    )
    said = [
        f"asked for {flat(connection.asked)}" if connection.asked else "",
        _spoken_there(connection),
        unread,
        went,
    ]
    detail = "  ".join(filter(None, [detail, *said]))
    # Sent on after a reset stands out, as a connection that failed does
    failed = (outcome.wrong and not connection.inbound) or reset_after is not None
    wrong = Wrong.THROUGHOUT if failed else Wrong.NO
    tied = links.of(connection)
    return Event(when, Who.SANDBOX, Kind.NET, [detail], fields, tied, wrong=wrong)


def _told_of(connection: Connection) -> dict:
    """What more a connection is known by, as named values: the port of
    the session it is from, and what its first bytes told. Of one made
    to the session, that it is, and the port of the other end."""
    if connection.inbound:
        return {"inbound": True, "peer_port": connection.source_port}
    told: dict = {"source_port": connection.source_port}
    if connection.asked:
        told["asked"] = connection.asked
    if connection.speaks:
        told["speaks"] = connection.speaks
    if connection.hello:
        told["hello"] = connection.hello.name
        told["offered"] = list(connection.hello.offered)
    if connection.hello_unread:
        told["hello_unread"] = True
    return told


def _noticed_event(
    capture: Capture, links: Links, when: float, what: str, found: Connection
) -> Event:
    """What stands out of a connection, see Capture.noticed of pcap.py,
    as an event of its own at the time it was found, tied to the
    connection by its number."""
    fields = {
        "protocol": over("tcp", found.port),
        "name": capture.name_of(found.address, found.when),
        "address": found.address,
        "port": found.port,
        "source_port": found.source_port,
        "opened": found.when,
        "flagged": what,
    }
    where = reached(capture, found.address, found.port, "tcp", found.when)
    detail = f"{where}  {flat(f'FLAGGED: {what}')}"
    return Event(
        when,
        Who.SANDBOX,
        Kind.NET,
        [detail],
        fields,
        links.of(found),
        wrong=Wrong.THROUGHOUT,
    )


def _flow_event(capture: Capture, flow: Flow, live: bool = False) -> Event:
    """What was sent to one place by another protocol than TCP, as an
    event at the time of the first packet. Of a capture that is all there
    it says how much went out, live just that it started."""
    protocol = over(flow.transport, flow.port)
    fields: dict = {
        "protocol": protocol,
        "transport": flow.transport,
        "name": capture.name_of(flow.address, flow.when),
        "address": flow.address,
        "port": flow.port,
    }
    detail = reached(capture, flow.address, flow.port, flow.transport, flow.when)
    if live:
        fields["stage"] = Stage.OPEN
    else:
        fields.update(packets=flow.packets, bytes_out=flow.sent)
        detail += f"  {_sent_by(flow)}"
    return Event(flow.when, Who.SANDBOX, Kind.NET, [detail], fields)


def _sent_by(flow: Flow) -> str:
    packets = f"{flow.packets} packet{'s' if flow.packets > 1 else ''}"
    return f"{packets}, {size(flow.sent)} out"


def _flag_event(why: str, lookup: Lookup) -> Event:
    """A lookup that stands out, see pcap.py for what makes one."""
    fields = {"name": lookup.name, "type": lookup.kind, "flagged": why}
    detail = flat(f"lookup {lookup.name} {lookup.kind} FLAGGED: {why}")
    return Event(
        lookup.when, Who.SANDBOX, Kind.DNS, [detail], fields, wrong=Wrong.THROUGHOUT
    )


def _request_event(request: Request) -> Event:
    """A plain HTTP request, which unlike one over TLS can be read."""
    fields = {
        "protocol": "http",
        "method": request.method,
        "url": request.url,
        "address": request.address,
        "port": request.port,
    }
    detail = flat(f"http {request.method} {request.url}")
    return Event(request.when, Who.SANDBOX, Kind.NET, [detail], fields)


def _lookup_event(lookup: Lookup) -> Event:
    """An answer of the resolver: what was asked and what came back."""
    answer = ", ".join(lookup.addresses) or "nothing"
    said = f"FAILED: {lookup.error}" if lookup.error else f"-> {answer}"
    fields = {
        "name": lookup.name,
        "type": lookup.kind,
        "addresses": list(lookup.addresses),
        "error": lookup.error,
    }
    detail = flat(f"lookup {lookup.name} {lookup.kind} {said}")
    wrong = Wrong.THROUGHOUT if lookup.error else Wrong.NO
    return Event(lookup.when, Who.SANDBOX, Kind.DNS, [detail], fields, wrong=wrong)


def capture_summary(capture: Capture, verbose: bool) -> list[str]:
    """Each destination with its number of connections, the busiest
    first, how many of them failed and how many names were looked up."""
    count = Counter(
        reached(capture, connection.address, connection.port, "tcp", connection.when)
        for connection in capture.connections
    )
    busiest = sorted(count, key=lambda to: (-count[to], to))
    flows = sorted(capture.flows, key=lambda flow: -flow.sent)
    made = Counter(reached_from(capture, connection) for connection in capture.inbound)
    reaching = sorted(made, key=lambda who: (-made[who], who))
    # What stands out first, then the busiest of each list (MOST_HEADED)
    lines = []
    failed = sum(connection.failed for connection in capture.connections)
    if failed:
        lines.append(f"  {failed} connections REFUSED or without an answer")
    if capture.dns.flagged:
        lines.append(f"  dns {len(capture.dns.flagged)} lookups FLAGGED, see --failed")
    if capture.noticed:
        lines.append(f"  {len(capture.noticed)} connections FLAGGED, see --failed")
    if capture.unnoticed:
        lines.append(
            f"  {capture.unnoticed} more connections FLAGGED NOT KEPT, past the"
            f" first {len(capture.noticed)}"
        )
    lines += [f"  {line}" for line in capture_incomplete(capture)]
    lines += [f"  {to} x{count[to]}" for to in busiest[:MOST_HEADED]]
    lines += _more(len(busiest), "destinations connected to")
    lines += [
        f"  {reached(capture, flow.address, flow.port, flow.transport, flow.when)}"
        f"  {_sent_by(flow)}"
        for flow in flows[:MOST_HEADED]
    ]
    lines += _more(len(flows), "destinations sent to otherwise")
    if not count and not capture.flows and FIRST_PART not in capture.unread:
        lines.append("  no connection")
    if capture.requests:
        lines.append(f"  http {len(capture.requests)} requests in the clear")
    names = {lookup.name for lookup in capture.dns.lookups}
    if names:
        hint = "" if verbose else ", each one shown with --verbose"
        lines.append(f"  dns {len(names)} names looked up{hint}")
    lines += [f"  {who} x{made[who]}" for who in reaching[:MOST_HEADED]]
    lines += _more(len(reaching), "that connected to the session")
    if capture.dns.unread:
        lines.append(
            f"  dns {capture.dns.unread} more messages NOT READ, past the"
            f" {len(capture.dns.lookups)} lookups that are kept"
        )
    if capture.dns.cut:
        lines.append(
            f"  dns {capture.dns.cut} times what was sent to a resolver over TCP"
            " was NOT READ to its end, too long for the capture: a lookup may"
            " be missing each time"
        )
    return lines


def capture_incomplete(capture: Capture) -> list[str]:
    """What is said of a capture that does not hold all there was, as far
    as it tells itself: the parts that stopped at their packet limit, and
    when, the span neither part of what starts and ends connections kept
    (see Capture.gap), and the parts that were not read to their end. Of
    the TCP part what came later of the hellos and requests of plain HTTP
    alone is missing, the latest of the rest is kept as a ring. And what
    the model's API sent back once the part of what was sent to it
    stopped, which is the answer to no upload known (see Answers.add)."""
    lines = []
    cut = parts_cut_short(capture)
    stopped = [
        f"{part} at {datetime.fromtimestamp(capture.part_last[part]):%H:%M:%S}"
        for part in cut
        if part != FIRST_PART
    ]
    if stopped:
        lines.append(
            f"STOPPED at its packet limit: {', '.join(stopped)}, what came later"
            " of those is missing"
        )
    if FIRST_PART in cut:
        at = datetime.fromtimestamp(capture.part_last[FIRST_PART])
        lines.append(
            f"STOPPED at its packet limit: {FIRST_PART} at {at:%H:%M:%S}, the hellos"
            " and requests of plain HTTP after that are missing, of what started"
            " and ended connections the latest are kept"
        )
    if capture.gap:
        since, until = map(datetime.fromtimestamp, capture.gap)
        lines.append(GAP.format("its capture", since, until))
    untied = capture.answers.untied
    if untied:
        at = datetime.fromtimestamp(capture.answers.untied_since)
        lines.append(
            f"NOT TIED to an upload: what came back from {at:%H:%M:%S} on,"
            f" {size(untied)}, the part of what was sent to the model's API"
            " having stopped before it"
        )
    return lines + unread_parts(capture)


def capture_events(
    capture: Capture,
    verbose: bool,
    past: Marks | None = None,
    upto: Marks | None = None,
    links: Links | None = None,
) -> list[Event]:
    """The events of each connection, made by the session or to it (see
    _connection_events), one per place something was sent to by another
    protocol, per plain HTTP request, per lookup that stands out and per
    connection that does, with --verbose also per answer of the resolver.
    Of a capture that is all there, a connection that opened has a line
    for that and one for what became of it. Of one read as it grows,
    past being its marks at the last reading, only what came since: a
    connection when it starts, and each thing that became of it as an
    event of its own. No further than upto, when what is shown of a
    capture is held back, see CaptureTail of tails.py. With links, the
    numbers the connections are told by, see links_of: given in the
    order they were made, those made to the session among the others."""
    live = past is not None
    tied = links_of(links)
    was, now = past or Marks(), upto or capture.marks()
    started = capture.connections[was.connections : now.connections]
    started += capture.inbound[was.inbound : now.inbound]
    for connection in sorted(started, key=lambda made: made.when):
        tied.of(connection)
    events = [
        event
        for connection in started
        for event in _connection_events(capture, connection, tied, live)
    ]
    if live:
        events += [
            _connection_event(capture, connection, tied, Stage.OUTCOME, (when, what))
            for when, what, connection in capture.endings[was.endings : now.endings]
        ]
    events += [
        _noticed_event(capture, tied, *found)
        for found in capture.noticed[was.noticed : now.noticed]
    ]
    if now.unnoticed and not was.unnoticed:
        # Once, by when the first stood out, as the requests past those
        # kept are
        unnoticed = "more" if live else f"{now.unnoticed} more"
        detail = f"tcp {unnoticed} connections FLAGGED NOT KEPT, past the first {now.noticed}"
        fields = {
            "protocol": "tcp",
            "flagged": "more than are kept",
            "unkept": now.unnoticed,
        }
        events.append(
            Event(
                capture.unnoticed_since,
                Who.SANDBOX,
                Kind.NET,
                [detail],
                fields,
                wrong=Wrong.THROUGHOUT,
            )
        )
    events += [
        _request_event(request)
        for request in capture.requests[was.requests : now.requests]
    ]
    if now.unkept_requests and not was.unkept_requests:
        # Once, by when the first was sent: of a capture read as it grows,
        # how many there will be is not known yet
        unkept = "more" if live else f"{now.unkept_requests} more"
        detail = (
            f"http {unkept} requests in the clear NOT KEPT,"
            f" past the first {now.requests}"
        )
        fields = {"protocol": "http", "unkept": now.unkept_requests}
        events.append(
            Event(capture.unkept_since, Who.SANDBOX, Kind.NET, [detail], fields)
        )
    events += [
        _flow_event(capture, flow, live)
        for flow in capture.flows[was.flows : now.flows]
    ]
    events += [
        _flag_event(why, lookup)
        for why, lookup in capture.dns.flagged[was.flagged : now.flagged]
    ]
    if verbose:
        events += [
            _lookup_event(lookup)
            for lookup in capture.dns.lookups[was.lookups : now.lookups]
        ]
    return events


def name_processes(
    events: list[Event], record: ProcessRecord, *, brief: bool = False
) -> None:
    """Say of each connection which process made it, where one was noted
    to hold it: by its ports, so this is not a guess by the clock, with
    the other processes that held it (see holders_of). Of one told by
    where it went alone, as gVisor tells it, the process that connected
    there nearest in time, and the others that did about then, as one of
    which made it (see also_connected). Brief, the session's own Claude
    Code is named as that alone, see shown_holder."""
    for event in events:
        fields = event.fields
        if event.kind is not Kind.NET or "process" in fields:
            continue
        # A connection is noted by the session's port and the other end:
        # of one made to the session, the process is the one that took it
        opened = fields.get("opened", event.when)
        if fields.get("inbound"):
            made = (fields["port"], fields["address"], fields["peer_port"], opened)
        elif "source_port" in fields:
            made = (fields["source_port"], fields["address"], fields["port"], opened)
        else:
            continue
        lineage, others = record.holders_of(*made)
        if not lineage:
            if record.hidden_holder(*made):
                fields["process"] = None
                event.notes.append(f"by: {HIDDEN_HOLDER}")
            continue
        alike, cut = record.also_connected(*made)
        fields["process"] = _process_fields(lineage, others, alike)
        unnamed = record.unnamed_holders(*made)
        if unnamed:
            fields["process"]["not_named"] = unnamed
        shown = shown_holder(record, lineage, brief, others) + not_named(unnamed)
        if alike:
            named = (lambda other: _brief_name(record, other)) if brief else None
            shown = f"one of {shown}{flat(shown_alike(alike, cut, named))}"
        elif record.told_by_place(*made):
            # Alone there then, which says no more than the clock
            shown += f", {BY_PLACE}"
        event.notes.append(f"by: {shown}")


def shown_holder(
    record: ProcessRecord,
    lineage: list[Process],
    brief: bool,
    others: list[Process] | None = None,
) -> str:
    """The process that holds a connection and those it comes from, as
    said after it, then the others that held it (see shown_others).
    Brief, the session's own Claude Code (see ProcessRecord.claude) is
    said to be that, and nothing above it: its command line and the init
    it comes from are the same on every request to the model and every
    command, and would make most of what is said of them. Another run of
    its program, which a command can start, is named in full."""
    if brief:
        held = shown_others(others or [], lambda other: _brief_name(record, other))
        for at, process in enumerate(lineage[: SHOWN_PARENTS + 1]):
            if not record.is_claude(process):
                continue
            if at == 0:
                return flat(f"[{process.pid}] {SESSIONS_CLAUDE}{held}")
            return flat(f"{shown_lineage(lineage[:at])} < {SESSIONS_CLAUDE}{held}")
        return flat(shown_lineage(lineage) + held)
    return flat(shown_lineage(lineage) + shown_others(others or []))


def _brief_name(record: ProcessRecord, process: Process) -> str:
    """What a process is called for short, the session's own Claude Code
    as that."""
    return SESSIONS_CLAUDE if record.is_claude(process) else process.name


class RepeatedHolders:
    """Leaves out what was said of the process behind a connection when
    one of its earlier lines said the same: how it ended, how far it got
    and each thing sent over it are tied to it by its number. Of the
    latest MOST_CONNECTIONS connections of all the sessions followed, by
    their sessions and those numbers."""

    MOST_CONNECTIONS = 4096

    def __init__(self) -> None:
        self._said: OrderedDict[tuple[str, str], str] = OrderedDict()

    def drop(self, session: str, events: list[Event]) -> None:
        """Take out of the notes of those events of a session the process
        already said of their connection."""
        for event in events:
            if event.kind is not Kind.NET or not event.link:
                continue
            key = (session, event.link.split(".", 1)[0])
            holders = [note for note in event.notes if note.startswith("by: ")]
            if not holders:
                continue
            if self._said.get(key) == holders[0]:
                event.notes.remove(holders[0])
                self._said.move_to_end(key)
                continue
            self._said[key] = holders[0]
            self._said.move_to_end(key)
            forget_oldest(self._said, self.MOST_CONNECTIONS)


def _process_fields(
    lineage: list[Process],
    others: list[Process] | None = None,
    alike: list[Process] | None = None,
) -> dict:
    """A process and those it comes from, as --json has them, with the
    others that held what it held, where there were any (see
    holders_of), and the others that connected to the same place about
    then, of a connection told by where it went alone, any of which may
    have made it (see also_connected)."""
    made_it = lineage[0]
    fields: dict = {
        "pid": made_it.pid,
        "exe": made_it.program,
        "argv": list(made_it.argv),
        "parents": [parent.name for parent in lineage[1:]],
    }
    if others:
        fields["others"] = [
            {"pid": other.pid, "exe": other.program, "argv": list(other.argv)}
            for other in others
        ]
    if alike:
        fields["one_of"] = [
            {"pid": other.pid, "exe": other.program, "argv": list(other.argv)}
            for other in alike
        ]
    return fields


# The signals that end a process, by their numbers on Linux, where every
# session runs, whatever the host that reads its record
SIGNALS = {
    1: "HUP",
    2: "INT",
    3: "QUIT",
    4: "ILL",
    5: "TRAP",
    6: "ABRT",
    7: "BUS",
    8: "FPE",
    9: "KILL",
    10: "USR1",
    11: "SEGV",
    12: "USR2",
    13: "PIPE",
    14: "ALRM",
    15: "TERM",
}


def exit_said(code: int | None, signal: int | None) -> str:
    """How a process ended, where the runtime told it: the code it exited
    with, or the signal that ended it, by its name where it has one. Empty
    where neither is known."""
    if code is not None:
        return f"exit {code}"
    if signal is not None:
        name = SIGNALS.get(signal)
        return f"killed by SIG{name}" if name else f"killed by signal {signal}"
    return ""


def ended_said(ended: Exit, started: float) -> str:
    """How long a process ran, to within a look of the watcher's, and how
    it ended, see exit_said."""
    said = f"ended: after {max(0.0, ended.when - started):.1f}s"
    how = exit_said(ended.code, ended.signal)
    return f"{said}, {how}" if how else said


def _process_events(record: ProcessRecord) -> list[Event]:
    """One event per process that was seen to run, or to become another
    program, with the directory it ran in where the record has it (see
    Process), and when it was gone and how it ended, where the record
    says (see exit_of). What a process says it is, is its own to choose,
    and so is the name of a directory."""
    events = []
    for process in record.processes:
        parent = record.process(process.parent, process.when)
        details = [flat(f"[{process.pid}] {process.command}")[:PROCESS_WIDTH]]
        details.append("exe: " + (flat(process.program) or process.unknown_program))
        if process.cwd:
            details.append("in: " + flat(process.cwd))
        if parent:
            details.append(flat(f"parent: [{parent.pid}] {parent.name}"))
        fields = {
            "pid": process.pid,
            "ppid": process.parent,
            "exe": process.program,
            "argv": list(process.argv),
        }
        if process.cwd:
            fields["cwd"] = process.cwd
        ended = record.exit_of(process)
        if ended is not None:
            details.append(ended_said(ended, process.when))
            fields["ended"] = ended.when
            fields |= {
                key: value
                for key, value in (("code", ended.code), ("signal", ended.signal))
                if value is not None
            }
        events.append(Event(process.when, Who.SANDBOX, Kind.EXEC, details, fields))
    return events


def listener_events(record: ProcessRecord, past: int = 0) -> list[Event]:
    """One event per socket that started to wait for connections, with
    the process that held it. One that waits on more than the session's
    own loopback says so: the proxies on its network reach it there, and
    the host where that network is open. Of a record read as it grows,
    past being how many it had at the last reading, only those that came
    since."""
    events = []
    for listener in record.listeners[past:]:
        detail = flat(listener.at)
        if listener.open:
            detail += "  OPEN to its network"
        lineage, others = record.listener_holders(listener)
        if lineage:
            shown = shown_holder(record, lineage, False, others)
            detail += f"  by: {shown}{not_named(listener.unnamed)}"
        fields = {
            "port": listener.port,
            "address": listener.address,
            "open": listener.open,
            "pids": list(listener.pids),
            **({"not_named": listener.unnamed} if listener.unnamed else {}),
        }
        events.append(Event(listener.when, Who.SANDBOX, Kind.LISTEN, [detail], fields))
    return events


def own_opening(record: ProcessRecord, opened: Opened) -> bool:
    """Whether a file of secrets was opened by the one it is for, see
    own_login: no sign of anything. Held against the session's own
    Claude Code, by its id as the record has it, not against any run of
    its program."""
    process = record.process(opened.pid, opened.when)
    return own_login(opened.kind, process is not None and record.is_claude(process))


def opened_events(
    record: ProcessRecord, past: int = 0, own_too: bool = True
) -> list[Event]:
    """One event per file of secrets a process was seen to hold open,
    with the process, marked as what went wrong: a file that is not the
    process's own to read (see own_opening), which own_too leaves out.
    Of a record read as it grows, past being how many it had at the last
    reading, only those that came since."""
    events = []
    for opened in record.opened[past:]:
        own = own_opening(record, opened)
        if own and not own_too:
            continue
        what = said(opened.kind)
        detail = flat(f"{opened.path}, {what}")
        fields: dict = {
            "path": opened.path,
            "secret": opened.kind,
            "said": what,
            "own": own,
            "pid": opened.pid,
        }
        lineage = record.lineage(opened.pid, opened.when)
        if lineage:
            fields["process"] = _process_fields(lineage)
        if own:
            detail += ", opened by Claude Code itself"
        else:
            detail += ", OPENED"
            if lineage:
                detail += f"  by: {flat(shown_lineage(lineage))}"
        wrong = Wrong.NO if own else Wrong.THROUGHOUT
        events.append(
            Event(opened.when, Who.SANDBOX, Kind.SECRET, [detail], fields, wrong=wrong)
        )
    return events


def opened_files(record: ProcessRecord) -> list[str]:
    """The files of secrets that processes opened that were not theirs
    to (see own_opening), each once, with what each holds."""
    return list(
        dict.fromkeys(
            flat(f"{opened.path}, {said(opened.kind)}")
            for opened in record.opened
            if not own_opening(record, opened)
        )
    )


def _opened_lines(record: ProcessRecord) -> list[str]:
    """The lines of the header on the files of secrets opened."""
    lines = []
    files = opened_files(record)
    if files:
        lines.append(f"  {len(files)} files of secrets OPENED by its processes")
    if record.too_many_opened:
        # Each kind has a bound of its own, "" is one of a record older
        # than that, which does not say which
        kinds = sorted(clean(said(kind)) for kind in record.too_many_opened if kind)
        which = f" ({', '.join(kinds[:MOST_HEADED])})" if kinds else ""
        lines.append(
            f"  more files of secrets were opened than are noted{which}, those"
            " past them were NOT NOTED"
        )
    return lines


def _limit_lines(record: ProcessRecord) -> list[str]:
    """The line of the header on a session that ran into its process
    limit, nothing for one that did not."""
    if not record.process_limit:
        return []
    said = f"  its limit of processes was RUN INTO {record.process_limit} times"
    if record.limit_ends_session:
        said += ", which ends the session as a whole"
    return [said]


def slowed(record: ProcessRecord) -> str:
    """What is said of a record whose watcher was slowed enough to tell
    (see SLOWED), empty for one that was not: how long a look takes is
    the session's to set, by what it has the watcher read."""
    late = [noted for noted in record.slowed if noted.longest >= SLOWED_FROM]
    if not late:
        return ""
    longest = max(noted.longest for noted in late)
    return SLOWED.format(longest, sum(noted.seconds for noted in late))


@dataclass(frozen=True)
class NoMore:
    """Something the watcher of a session that runs says aloud no more
    of, once it said as much of it as it says (see Voice of watcher.py of
    procwatch): a trace made meanwhile and what follows the session do
    not have what came after, the record has it once the session is
    over."""

    # From when, as what the watcher said aloud has it, none while it is
    # still said
    since: Callable[[ProcessRecord], float | None]
    # What it is, as what is or are said no more, and what the record has
    # of it
    what: str
    rest: str
    # Whether what follows a session shows it as it is said, and so says
    # when it no longer is: not the programs started, which a trace lists
    followed: bool = True

    def traced(self, since: float) -> str:
        """As the header of a trace of a session that runs says it."""
        return (
            f"{self.what} said aloud NO MORE from"
            f" {datetime.fromtimestamp(since):%H:%M:%S}, the record has"
            f" {self.rest} once the session is over"
        )

    def told(self, session: str) -> str:
        """As what follows a session says it, of the session in the
        container of that name."""
        return (
            f"{self.what} no longer said as {clean(session)} runs, its watcher"
            f" said as much as it says aloud: --trace has {self.rest} once the"
            " session is over"
        )


# Each thing a watcher says aloud no more of past its bound, in the order
# a header says them
SAID_NO_MORE = (
    NoMore(
        lambda record: record.starts_hushed_at,
        "the programs it starts are",
        "them all",
        followed=False,
    ),
    NoMore(
        lambda record: record.hushed_at, "which process makes a connection is", "it"
    ),
    NoMore(
        lambda record: record.opened_hushed_at,
        "the files of secrets its processes open are",
        "them all",
    ),
    NoMore(
        lambda record: record.listeners_hushed_at,
        "its sockets that start to wait for connections are",
        "them all",
    ),
)


def _seen_lines(
    record: ProcessRecord, verbose: bool, session: TracedSession | None
) -> list[str]:
    """The first lines of the header on what a session's watcher noted:
    how many processes ran, and who told. Of a session that runs, as its
    watcher says them aloud (see said_aloud), which may stop before its
    record does, which stays in the sidecar until the session is over:
    what it says no more of is said, see NoMore."""
    hint = "" if verbose else ", each one shown with --verbose"
    seen = len(record.processes)
    if session is None or not session.aloud:
        told = f", as {clean(record.outside)} told" if record.outside else ""
        return [f"  processes {seen} seen to run{told}{hint}"]
    lines = [
        f"  processes {seen} seen to run so far, as its watcher says them aloud{hint}"
    ]
    for no_more in SAID_NO_MORE:
        since = no_more.since(record)
        if since is not None:
            lines.append(f"  {no_more.traced(since)}")
    return lines


def watched_summary(
    record: ProcessRecord,
    verbose: bool,
    until: float = math.inf,
    *,
    session: TracedSession | None = None,
) -> list[str]:
    """The lines of the header on what a session's watcher noted: its
    processes, and how it was doing. With until, when the session ended,
    a watcher that had stopped noting before then is said, and with the
    line of the record of it, a sidecar that ended before its session
    did (see sidecar_ended). Of a session that runs, what its watcher
    said aloud so far, see said_aloud."""
    under = clean(record.outside)
    ended = sidecar_ended("the record of its processes", session) if session else []
    if not record.processes_known:
        unrecorded = f"  processes not recorded under {under}, only memory and CPU use"
        return [
            unrecorded,
            *(f"  {line}" for line in ended),
            *_limit_lines(record),
            *health_summary(record.samples, record.ended),
        ]
    lines = _seen_lines(record, verbose, session)
    lines += [f"  {line}" for line in ended]
    if record.dropped:
        lines.append(
            f"  {record.dropped} of what {under} would have told COULD NOT BE"
            " TOLD, what ran then may be missing"
        )
    lines += _limit_lines(record)
    lines += _opened_lines(record)
    reachable = sum(listener.open for listener in record.listeners)
    if reachable:
        lines.append(
            f"  {reachable} sockets waited for connections, OPEN to its network"
        )
    if record.full:
        lines.append("  the record of them STOPPED at its size limit")
    # What the watcher saw while it could not write, see Unwritten: in
    # one line, a session can have that be so as often as it likes
    if record.unwritten:
        gaps = record.unwritten
        first = datetime.fromtimestamp(min(gap.since for gap in gaps))
        last = datetime.fromtimestamp(max(gap.until for gap in gaps))
        lines.append(
            f"  {sum(gap.lines for gap in gaps)} lines of the record could NOT"
            f" BE WRITTEN, {len(gaps)} times from {first:%H:%M:%S} to"
            f" {last:%H:%M:%S}: a full disk or the like"
        )
    silent = silence(record, until, end_said=bool(ended))
    if silent is not None:
        lines.append(f"  {silent}")
    if slowed(record):
        lines.append(f"  {slowed(record)}")
    if record.unreadable:
        lines.append("  which process made a connection could not be seen")
    lines += _not_looked_for(record)
    return lines + health_summary(record.samples, record.ended)


def _not_looked_for(record: ProcessRecord) -> list[str]:
    """The lines of the header on what the watcher of a session did not
    look for past one of its bounds: the sockets it keeps, the
    descriptors it looks through and the files of secrets it knows by
    their inode."""
    lines = []
    if record.too_many_sockets:
        lines.append(
            "  more sockets were open at once than the watcher keeps: which"
            " process made the connections past those was NOT LOOKED FOR"
        )
    if record.too_many_descriptors is not None:
        lines.append(
            f"  a process ([{record.too_many_descriptors}] the first) held more"
            f" descriptors than the watcher looks through, {MOST_DESCRIPTORS}:"
            " a connection or a file of secrets it held past those was NOT"
            " LOOKED FOR"
        )
    if record.too_many_found:
        lines.append(
            "  more files of secrets were found than the watcher knows by"
            f" their inode, {MOST_LINKED}, or looks at in a directory of"
            f" them, {MOST_IN_DIRECTORY}: one held under another name past"
            " them was NOT LOOKED FOR"
        )
    return lines


def _captured_connections(
    recorded: Recorded, found: Traced, verbose: bool
) -> tuple[list[str], list[Event]]:
    """What a captured session connected to, as summary lines and as
    events, each connection with the process that made it when a record
    of the session's processes tells. Of the container's whole stay, a
    capture is not tied to one transcript."""
    session, capture = found.session, found.capture
    began = datetime.fromtimestamp(session.start)
    ended = datetime.fromtimestamp(session.until)
    name = clean(session.name)
    heading = f"  captured in {name} from {began:%H:%M:%S} to {ended:%H:%M:%S}"
    recorders = [f"  {line}" for line in capture_recorders(session)]
    if capture is None:
        gone = CAPTURE_LOST if session.capture_lost else "is NO LONGER KEPT"
        if found.unread:
            gone = f"is NOT READ, the trace is {found.unread}"
        return [heading, f"  its capture {gone}", *recorders], []
    events = capture_events(capture, verbose, links=found.links)
    _say_noted_new(events, session.reached_new(), recorded.behind_filter(session))
    record = recorded.processes_of(session)
    if record:
        name_processes(events, record)
    name_container(events, session.name, recorded.several)
    summary = capture_summary(capture, verbose)
    if session.new_cut:
        summary.append(f"  {NEW_CUT}")
    return [heading, *summary, *recorders], events


def capture_recorders(session: TracedSession) -> list[str]:
    """What is said of a capture by the line of the record of it: a
    tcpdump of it that ended before it was told to, the packets that came
    faster than they were taken, and its sidecar that ended before the
    session did, or of which that is not known."""
    lines = [STOPPED.format(flat(session.stopped))] if session.stopped else []
    if session.dropped:
        lines.append(DROPPED.format(session.dropped))
    return lines + sidecar_ended("its capture", session)


def _watched_events(record: ProcessRecord, verbose: bool) -> list[Event]:
    """What a session's watcher noted, as events: the sockets that waited
    for connections, the files of secrets that were opened, how the
    session was doing, and with --verbose each process that was seen to
    run and Claude Code's own opening of its login."""
    ran = listener_events(record) + opened_events(record, own_too=verbose)
    ran += _process_events(record) if verbose else []
    ran += [sample.event() for sample in record.samples if not sample.unsaid]
    return ran + [ended.event() for ended in record.ended]


def network(recorded: Recorded, verbose: bool) -> tuple[list[str], list[Event]]:
    """What the sessions did on the network and what ran in them, from
    what the launcher kept of their time: the egress proxy's log for a
    filtered session, a capture for one run without
    CLAUDE_AIRLOCK_NET_LOG=0, and the record of its processes for one run
    without CLAUDE_AIRLOCK_PROC_LOG=0. Of a time the record of them let
    go of, and of a session whose start says it was recorded and whose
    record is not there, why, see gone_from_record, not_in_record and
    records_gone."""
    found = [_proxy_requests(recorded)] if recorded.filtered else []
    found += [
        _captured_connections(recorded, captured, verbose)
        for captured in recorded.captures_told
    ]
    missing = gone_from_record(recorded) + not_in_record(recorded)
    missing += records_gone(recorded)
    told = [line for some, _ in found for line in some]
    lines = (
        ["network", *told, *(f"  {line}" for line in missing)]
        if told or missing
        else [
            labelled(
                "network", "not recorded (CLAUDE_AIRLOCK_NET_LOG=0, or not sandboxed)"
            )
        ]
    )
    events = [event for _, events in found for event in events]
    for session, record in recorded.watched:
        lines += watched_summary(record, verbose, session.until, session=session)
        ran = _watched_events(record, verbose)
        name_container(ran, session.name, recorded.several)
        events += ran
    return lines, events


# What the start of a session says was recorded of it, with what that is
# said as, and whether a line of the record is of it
RECORDED_BY: tuple[tuple[str, str, Callable[[TracedSession], bool]], ...] = (
    (
        "connections",
        "its capture",
        lambda session: bool(session.capture or session.capture_lost),
    ),
    (
        "processes",
        "the record of its processes",
        lambda session: bool(session.processes),
    ),
    (
        "memory and CPU use",
        "the record of its memory and CPU use",
        lambda session: bool(session.processes),
    ),
)


def not_in_record(recorded: Recorded) -> list[str]:
    """What is said of the sessions whose start says their network or
    their processes were recorded, and whose record of it has no line:
    of one that is not noted to be over, the line is written as it ends,
    what was recorded is in its sidecar meanwhile, and --trace --follow
    reads it as it runs. What was recorded of its processes so far is not
    said of, it is in the trace, see Recorded.running. One whose
    launcher is gone has its sidecar collected by a later launch. Of one
    that is over the line went with older ones, by its age or past the
    most the record keeps, or could not be written as it ended."""
    lines = []
    host = recorded.host
    noted = [
        session
        for session in read_traced_sessions(host)
        if session.project == host.project_dir
    ]
    noted += recorded.running
    kept = _lines_kept(host.state.traced_sessions.let_go())
    for stay in stays_between(host, recorded.start, recorded.end):
        for recorded_as, what, of_it in RECORDED_BY:
            if recorded_as not in stay.recorded or any(
                stay.holds(session) and of_it(session) for session in noted
            ):
                continue
            name = clean(stay.container)
            lines.append(
                f"{name}: {what} is NOT IN THE TRACE until the session is over:"
                " see --trace --follow while it runs"
                if stay.over is None
                else f"{name}: {what} is NO LONGER KEPT, its line of the record"
                f" went with older ones ({kept} are kept), or could not be written"
                " as the session ended"
            )
    return lines


def _lines_kept(let_go: LetGo | None) -> str:
    """What the record of the sessions keeps, as it last let go of its
    oldest lines (see Lines.let_go of state.py): those of so many days, or
    so many of them."""
    if let_go is not None and let_go.days is not None:
        return f"those of the last {let_go.days} days"
    return f"the latest {TRACED_SESSIONS.lines}"


def gone_from_record(recorded: Recorded) -> list[str]:
    """What is said of the time of the sessions when the record of them
    let go of what was noted then (see Recorded.lines_span), by its age
    or past the lines it keeps: what was recorded then is not known, not
    even whether it was."""
    let_go = recorded.host.state.traced_sessions.let_go()
    within = None if let_go is None else let_go.within(*recorded.lines_span)
    if within is None:
        return []
    until = datetime.fromtimestamp(within)
    said = (
        f"INCOMPLETE, what was recorded up to {until:%Y-%m-%d %H:%M:%S} is no"
        f" longer kept: the record keeps {_lines_kept(let_go)}"
    )
    return [said]


def records_gone(recorded: Recorded) -> list[str]:
    """What is said of the sessions whose line of the record names a
    record of their processes that is not there: it went with older
    ones, by its age or past the most that is kept (see old_records.py of
    recording). Not of one that is there and cannot be read."""
    directory = recorded.host.state.process_records_dir
    return [
        f"{clean(found.session.name)}: the record of its processes is NO LONGER KEPT"
        for found in recorded.traced
        if found.session.processes
        and not found.session.aloud
        and found.processes is None
        and not os.path.lexists(os.path.join(directory, found.session.processes))
    ]
