"""What an event of the launcher's record of a sandbox is, and what it
stands for, as whatever counts or shows the record asks it: whether it
is of the record at all and not of a transcript, a connection the
session made or one made to it, a request it made through the egress
proxy and where that asked to go, which part of a connection a line is
and whether it is the one the connection is counted by, what stands out,
a file of secrets opened that was not the opener's to read, and how many
uses of a door an event stands for, those refused among them.

The events are made by net_events.py and door_events.py. What each is
taken for is said here once, for --trace stats (see stats.py), what sums
a session up (see reached.py and tally.py) and the dashboard to ask
rather than work out again."""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from urllib.parse import urlsplit

from ...events import Event, Kind, Stage, Who, Wrong
from ...recording.doors import REFUSED, UNRECORDED
from ...recording.net.connection import Went
from ...settings import EGRESS_PORT
from ..unicode_known import known_lower

# Who what the transcripts give is of. The rest is what the launcher
# recorded, in the trace of every session that ran at the time, and so
# are the events of these kinds, which the launchers noted of claude or
# a subagent: the requests to the model, what a chat found changed.
FROM_TRANSCRIPTS = frozenset({Who.USER, Who.CLAUDE, Who.AGENT})
NOTED_OF_CLAUDE = frozenset({Kind.REQUEST, Kind.CHANGED})


def of_the_record(event: Event) -> bool:
    """Whether an event is of what the launcher recorded, and not of
    what a transcript holds, see FROM_TRANSCRIPTS. A session cannot have
    one of its transcript pass for the record's: a tool it names after a
    kind the launchers note is a call, of no kind (see Event.kind)."""
    return event.who not in FROM_TRANSCRIPTS or event.kind in NOTED_OF_CLAUDE


def made_connection(event: Event) -> bool:
    """Whether an event is of a connection the session made, or of what
    it sent another way than over TCP: those say how they were carried,
    see _connection_event and _flow_event of net_events.py."""
    return event.kind is Kind.NET and "transport" in event.fields


def taken_connection(event: Event) -> bool:
    """Whether an event is of a connection made to the session, see
    _told_of of net_events.py."""
    return event.kind is Kind.NET and event.fields.get("inbound") is True


class Part(enum.StrEnum):
    """Which part of a connection a line is, as a page tags it, see
    part_of."""

    OPEN = "open"
    CLOSE = "close"
    LEFT_OPEN = "left open"
    # As it is followed, what became of one that never opened
    REFUSED = "refused"
    NO_ANSWER = "no answer"
    SO_FAR = "so far"
    UPLOAD = "upload"
    ANSWER = "answer"


# The part of the line of what became of a connection, by its outcome
_PART_OF_OUTCOME: dict[object, Part] = {
    Went.CLOSED: Part.CLOSE,
    Went.OPEN: Part.LEFT_OPEN,
    Went.REFUSED: Part.REFUSED,
    Went.NO_ANSWER: Part.NO_ANSWER,
}


def part_of(event: Event) -> Part | None:
    """Which part of a connection a line of the sandbox is: its opening,
    what became of it, how far it got while open, or something sent
    over it or an answer of the model. None for any other line, that of
    a connection that never opened among them: its one line says how it
    went."""
    if event.who is not Who.SANDBOX or event.kind is not Kind.NET:
        return None
    values = event.fields
    stage = values.get("stage")
    if stage == Stage.OPEN:
        return Part.OPEN
    if stage == Stage.OUTCOME:
        return _PART_OF_OUTCOME.get(values.get("outcome"))
    if stage == Stage.PROGRESS:
        return Part.SO_FAR
    if values.get("upload") is True:
        return Part.UPLOAD
    if values.get("answer") is True:
        return Part.ANSWER
    return None


def opens_connection(event: Event) -> bool:
    """Whether an event of a connection is the one it is counted by: the
    line that says it opened, or the one line of one that never opened
    (see _connection_events of net_events.py). Not the line of what
    became of it, which alone says what it carried and how it went, nor
    one of how far it got while open."""
    return event.fields.get("stage") not in (Stage.OUTCOME, Stage.PROGRESS)


def proxy_request(event: Event) -> bool:
    """Whether an event is of a request to the egress proxy, see
    proxy_event of net_events.py."""
    return event.kind is Kind.NET and "denied" in event.fields


def asked_host(values: Mapping[str, object]) -> str:
    """The host a request to the egress proxy asked for, by the values
    of its event: that of its URL, or the one it asked to be connected
    to, empty when it names none. In small letters as the Unicode of
    Python 3.13 has them, see known_lower."""
    url = str(values.get("url"))
    try:
        host = _host_written(urlsplit(url if "//" in url else f"//{url}").netloc)
    except ValueError:
        host = ""
    return known_lower(host)


def asked_for(values: Mapping[str, object]) -> str:
    """Where a request to the egress proxy asked to go, by the values of
    its event: its host (see asked_host), the URL itself when it names
    none, in small letters as the host is."""
    return asked_host(values) or known_lower(str(values.get("url")))


def _host_written(netloc: str) -> str:
    """The host of the place a URL names, as the hostname of urlsplit
    has it but as it is written: that is in small letters, by the Unicode
    of the Python that reads it."""
    _, _, place = netloc.rpartition("@")
    _, bracketed, within = place.partition("[")
    if bracketed:
        return within.partition("]")[0]
    return place.partition(":")[0]


def proxied_containers(events: Iterable[Event]) -> set[object]:
    """The containers that went out through the egress proxy, by the
    requests to it the events have of them, see name_container of
    net_events.py."""
    return {event.fields.get("container") for event in events if proxy_request(event)}


def to_the_proxy(event: Event, proxied: AbstractSet[object]) -> bool:
    """Whether an event is of a connection a proxied container made to the
    egress proxy, and that went through to it: what it asked the proxy
    for is told by the proxy's log, and counted by where it asked to go.
    One that was refused or not answered asked the proxy for nothing, and
    is counted as what it is."""
    values = event.fields
    return (
        values.get("port") == EGRESS_PORT
        and values.get("container") in proxied
        and event.wrong is Wrong.NO
    )


def stands_out(event: Event) -> bool:
    """Whether an event is of a connection or a lookup that stands out,
    see _noticed_event and _flag_event of net_events.py."""
    return event.kind in (Kind.NET, Kind.DNS) and bool(event.fields.get("flagged"))


def opened_secret(event: Event) -> bool:
    """Whether an event is of a file of secrets that a process opened
    and that is not its own to read, see opened_events of
    net_events.py."""
    return event.kind is Kind.SECRET and not event.fields.get("own")


def unnoted_uses(event: Event) -> int:
    """How many uses of a door an event says were counted and not noted
    one by one: none of an event of a use, nor yet of the one that says
    this began."""
    return sum(event.fields.get(UNRECORDED, {}).values())


def uses_of(event: Event) -> int:
    """How many uses of a door an event stands for: one of a use, those
    it counts of one that says they were not noted one by one."""
    return unnoted_uses(event) if UNRECORDED in event.fields else 1


def refused(event: Event) -> int:
    """How many uses of a door an event stands for that the session was
    refused, which the record keeps apart from what it was let do (see
    SessionUses of doors.py): one of a use the launcher, the agent or the
    session's end refused, or the socket proxy denied, which is told as
    wrong, and of one that says uses were not noted one by one, those it
    counts as refused."""
    if UNRECORDED not in event.fields:
        return int(event.wrong is not Wrong.NO)
    return sum(
        number
        for kind, number in event.fields[UNRECORDED].items()
        if kind.partition(" ")[0] == REFUSED
    )
