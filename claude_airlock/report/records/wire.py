"""What a session sent as its capture saw it go (see uploads.py of
recording), as events: each upload with where it went, how much and for
how long, to the model's API and to anywhere else. A request to the model
is one, so the requests of a session show from outside it, whatever the
session says of them, and so does a push or a file it sent somewhere.

And next to that the requests a session says it made, when what Claude
Code sends is kept (see api_events.py): for each the upload to the
model's API that carried it and the connection that went over, and the
uploads there that no request accounts for. The first is the session's
own word, the second the launcher's. Put side by side, a request says
where it was seen from outside, and what went to the model with no
request noted for it does not go without a word. A request is looked for
by when Claude Code wrote it out, which is when it sent it, and by how
long it is: an upload is taken for it when it began about then and has
that much in it that no request before it took. Two requests sent at
once over one connection are one upload, which both are then said to be
in. Once all are placed, an upload that holds well past what the
requests in it account for says how much, on its own line: a request of
any length has room in an upload of any length, and what went to the
model's API at that time would otherwise go without a word.

And what came back from the model's API after each upload there (see
answers.py of recording): how long the answer took to begin, how much it
was and for how long it came.

An upload, what came back for it and the request it carried are tied by
one number, which starts with that of their connection (see links.py):
the three are lines of different times, with others between them.

Of a session behind the egress filter every packet goes to the proxy.
Where an upload went is then told by what its connection first asked the
proxy for (CONNECT), which the capture has: an upload over a tunnel to
the model's host is one to the model, and a request is placed among
those. The name is what the session asked the proxy for, and the proxy
is what connects to it. What came back through the proxy is not told
apart, a filtered session has no answers here.

What this does not tell: what an upload or an answer held, the capture
keeps no more of them than their headers."""

from __future__ import annotations

import functools
import math
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from ...events import Event, Kind, Who, Wrong, flat
from ...recording.net.answers import Answer
from ...recording.net.capture import parts_cut_short
from ...recording.net.connection import asked_place
from ...recording.net.model_api import ANTHROPIC_ONLY, MODEL_DOMAIN, ModelPlaces, Named
from ...recording.net.pcap import Capture
from ...recording.net.uploads import ELSEWHERE_PART, UPLOADS_PART, Upload, began_between
from ..shown import over, reached, size
from .links import Links, links_of
from .net_events import name_container, name_processes, through_proxy
from .recorded import Recorded

# Seconds an upload can end before its request says it was written out
# and still be its own, for what the two clocks are apart, and seconds it
# can begin after: a connection may have to be made first
EARLY = 1.0
LATE = 5.0
# Seconds an upload is looked for before a request was written out: one
# that began earlier and still went on then holds other requests too
LONGEST = 60.0
# The share of a request's length an upload has to have left for it
FITS = 0.5
# What an upload may hold past the requests placed in it and still be
# theirs: the headers of each, a few kB at most, what encryption adds,
# some tens of bytes in 16 kB, and what keeps the connection going. As
# bytes and as a share of what the requests took. Past that, what no
# request accounts for is said: a request of any length is placed in an
# upload of any length that has room for it, and what else went to the
# model's API with it would otherwise have no line of its own.
OVERHEAD_BYTES = 16 * 1024
OVERHEAD_SHARE = 0.05
# What is said of a request no upload was seen for, and of an upload no
# request was noted for, and of what of an upload no request placed in
# it accounts for
NOT_SEEN = "wire: no upload of its size seen"
UNNOTED = "no request noted for it"
UNACCOUNTED = "NO REQUEST ACCOUNTS FOR"
# What the note of an upload a request was placed in begins with
WIRE_NOTE = "wire: "
# What is said of an upload to the model's API that a lookup alone names
# the address of so, see Sent.by_lookup
BY_LOOKUP = "the model's API by a lookup alone"
# Of the addresses only a lookup names as the model's API, as many as the
# header names, the most sent to first: a session can look up as many
MOST_LOOKED_UP_SAID = 5
# What the row of the header that says where the model's API was reached
# is labelled
MODEL_ROW = "model api"


def asked_for(capture: Capture, upload: Upload) -> str:
    """What the connection of an upload first asked a proxy to connect
    it to (host:port), empty when it asked for no such thing."""
    connection = capture.connection_of(upload.key, upload.began)
    return connection.asked if connection else ""


def tunnel_to_model(port: int, asked: str, filtered: bool, places: ModelPlaces) -> bool:
    """Whether a connection of a session to a port that asked a proxy
    for something is a tunnel through the egress proxy (see
    through_proxy, filtered as there) to the model's host: one of
    Anthropic's, or of the places given, see ModelPlaces. The proxy
    looks the name up, not the session."""
    place = asked_place(asked)
    return through_proxy(port, filtered) and place is not None and places.host(place[0])


@dataclass(frozen=True)
class Sent:
    """What a capture saw a session send, told apart: to the model, and
    to anywhere else, each in the order it began. Of a session behind
    the egress filter the first are those sent over a tunnel to the
    model's host, see tunnel_to_model. Of any other, those sent to the
    addresses Anthropic publishes for its API, which is the part of the
    capture they are in, and to those a lookup gave a name of the
    model's API (see ModelPlaces), from when it did, which are among
    those sent anywhere else: a name a session connects by is not taken
    for it, it can ask any proxy it reaches for any name. With links,
    the numbers the connections of the capture are told by, see
    links_of. With places, where the model's API is besides Anthropic's
    own."""

    capture: Capture
    filtered: bool = False
    links: Links | None = None
    places: ModelPlaces = ANTHROPIC_ONLY

    @functools.cached_property
    def looked_up(self) -> dict[str, Named]:
        """The addresses outside Anthropic's published ones that lookups
        gave a name of the model's API, see ModelPlaces.looked_up. None
        behind the egress filter, whose proxy does the lookups."""
        if self.filtered:
            return {}
        return self.places.looked_up(self.capture.dns.answered)

    @property
    def taken(self) -> bool:
        """Whether the capture took what is sent to the model at all."""
        parts = self.capture.part_packets
        if self.filtered:
            return ELSEWHERE_PART in parts
        return UPLOADS_PART in parts or (
            bool(self.looked_up) and ELSEWHERE_PART in parts
        )

    @property
    def cut_short(self) -> bool:
        """Whether what is sent to the model was not all taken, or
        cannot all be told to be that: behind the egress filter it takes
        the start of each connection, which says what the proxy was
        asked for."""
        cut = parts_cut_short(self.capture)
        if self.filtered:
            return ELSEWHERE_PART in cut or "tcp" in cut
        return UPLOADS_PART in cut or (bool(self.looked_up) and ELSEWHERE_PART in cut)

    def to_model(self, upload: Upload) -> bool:
        """Whether an upload among those sent anywhere else went to the
        model's API all the same, see Sent."""
        if self.filtered:
            asked = asked_for(self.capture, upload)
            return tunnel_to_model(upload.key[2], asked, self.filtered, self.places)
        return self.by_lookup(upload) is not None

    def by_lookup(self, upload: Upload) -> Named | None:
        """The name a lookup gave the address an upload went to as the
        model's API, by when it began, none for one it gave none."""
        named = self.looked_up.get(upload.key[1])
        return named if named is not None and named.since <= upload.began else None

    @functools.cached_property
    def _to_model(self) -> list[Upload]:
        """What went to the model, in the order it began: told apart
        once, as the capture is now, and not again for each request
        placed. A session sends as many uploads as it likes."""
        aside = [
            upload for upload in self.capture.elsewhere.all if self.to_model(upload)
        ]
        if self.filtered:
            return aside
        if not aside:
            return self.capture.uploads.all
        return sorted([*self.capture.uploads.all, *aside], key=lambda one: one.began)

    def model_between(self, start: float, end: float) -> list[Upload]:
        """What began to go to the model between two times."""
        return began_between(self._to_model, start, end)

    @property
    def model(self) -> list[Upload]:
        return self.model_between(-math.inf, math.inf)

    @property
    def others(self) -> list[Upload]:
        return [
            upload for upload in self.capture.elsewhere.all if not self.to_model(upload)
        ]


class Wire:
    """What captures saw go to the model's API, given out to the
    requests that account for it: each request is placed once, in the
    order the requests were made, and takes its length of the upload it
    is placed in."""

    def __init__(self) -> None:
        # How much of each upload the requests placed in it took, and
        # those requests. By what the upload is, a capture keeps each for
        # as long as it is
        self._taken: dict[int, int] = {}
        self._placed: dict[int, list[Event]] = {}

    def _left(self, upload: Upload) -> int:
        return upload.sent - self._taken.get(id(upload), 0)

    def _found(self, seen: Sent, asked: float, sent: int) -> Upload | None:
        """The upload a request written out at a time is in, none when
        none was seen then that has room for it: the one whose room is
        nearest to its length, of two as near one no request took of
        yet. Not one no request took of whatever its length: two
        requests sent at once are one upload, and the second would be
        placed in any other that went to the model's API meanwhile."""
        about_then = [
            upload
            for upload in seen.model_between(asked - LONGEST, asked + LATE)
            if upload.ended >= asked - EARLY and self._left(upload) >= sent * FITS
        ]
        if not about_then:
            return None
        return min(
            about_then,
            key=lambda upload: (
                abs(self._left(upload) - sent),
                id(upload) in self._taken,
            ),
        )

    def place(self, event: Event, seen: Sent) -> None:
        """Say of a request where the capture of its session saw it go.
        Nothing of one that does not say when it was written out, nor
        when the capture did not take what is sent to the model. Nor of
        one whose length is not known, its body withheld or not found,
        which is marked unmeasured instead, see _summary: any upload
        would have room for it, and one written out by the session would
        pass for seen."""
        asked = event.fields.get("asked_at")
        if event.kind is not Kind.REQUEST or not isinstance(asked, float):
            return
        if not seen.taken:
            return
        sent = event.fields.get("sent")
        if not isinstance(sent, int) or isinstance(sent, bool) or sent <= 0:
            event.fields["unmeasured"] = True
            return
        capture = seen.capture
        upload = self._found(seen, asked, sent)
        if upload is None:
            # Not of a part that stopped: what came later is missing
            if not seen.cut_short:
                event.notes.append(NOT_SEEN)
                event.fields["wire"] = None
            return
        shared = id(upload) in self._taken
        self._taken[id(upload)] = self._taken.get(id(upload), 0) + sent
        self._placed.setdefault(id(upload), []).append(event)
        connection = capture.connection_of(upload.key, upload.began)
        among = "with another request in " if shared else ""
        # By the number of the upload, which its answer has too, and
        # the line of its connection the start of it
        tied = links_of(seen.links).of_upload(capture, upload)
        unseen = "" if connection else " on a connection not seen to open"
        event.notes.append(f"{WIRE_NOTE}{among}[{tied}] {size(upload.sent)}{unseen}")
        event.fields["wire"] = {
            **_upload_fields(upload),
            "shared": shared,
            "opened": connection.when if connection else None,
        }

    def unaccounted(self, seen: Sent) -> list[Upload]:
        """The uploads to the model's API that no request was placed in,
        those long enough to be worth a line."""
        return [
            upload
            for upload in seen.model
            if upload.sized and id(upload) not in self._taken
        ]

    def past(self, upload: Upload) -> int:
        """How much of an upload the requests placed in it do not account
        for, 0 within what their headers and encryption add (see
        OVERHEAD_BYTES), and of one no request was placed in."""
        taken = self._taken.get(id(upload))
        if taken is None:
            return 0
        left = upload.sent - taken
        return left if left > OVERHEAD_BYTES + taken * OVERHEAD_SHARE else 0

    def placed(self, upload: Upload) -> list[Event]:
        """The requests placed in an upload, in the order they were."""
        return self._placed.get(id(upload), [])

    def said_past(self, seen: Sent) -> list[tuple[Upload, int]]:
        """The uploads to the model's API that hold well past what the
        requests placed in them account for, see past, each with how much
        that is, the first first. Said on each of those requests, by its
        note of the upload and as "unaccounted" with it: once all are
        placed, two sent at once are one upload."""
        found = []
        for upload in seen.model:
            past = self.past(upload)
            if not past:
                continue
            found.append((upload, past))
            for request in self.placed(upload):
                request.notes = [
                    f"{note}, {size(past)} of it {UNACCOUNTED}"
                    if note.startswith(WIRE_NOTE)
                    else note
                    for note in request.notes
                ]
                on_the_wire = request.fields.get("wire")
                if isinstance(on_the_wire, dict):
                    on_the_wire["unaccounted"] = past
        return found


def is_upload(event: Event) -> bool:
    """Whether an event is of something long sent over a connection, see
    upload_event."""
    return event.kind is Kind.NET and event.fields.get("upload") is True


def to_the_model(event: Event) -> bool:
    """Whether an event is of what was sent to the model's API or came
    back from it, see upload_event and answer_event."""
    return event.kind is Kind.NET and event.fields.get("model_api") is True


def seen_on_the_wire(event: Event) -> bool:
    """Whether an event is of a request to the model that was placed in
    an upload the capture of its session saw, see Wire.place. That
    upload is then no event of its own, see on_the_wire."""
    return event.kind is Kind.REQUEST and isinstance(event.fields.get("wire"), dict)


def _upload_fields(upload: Upload) -> dict[str, object]:
    source_port, address, port = upload.key
    return {
        "address": address,
        "port": port,
        "source_port": source_port,
        "at": upload.began,
        "seconds": upload.seconds,
        "bytes": upload.sent,
    }


def upload_event(
    capture: Capture,
    upload: Upload,
    to_model: bool,
    unnoted: bool = False,
    links: Links | None = None,
    past: tuple[int, int] = (0, 0),
    by_lookup: Named | None = None,
) -> Event:
    """An upload as an event: where it went, how much and for how long,
    and whether that was the model's API, by a lookup alone when only one
    names its address so (by_lookup, see Sent.by_lookup). Unnoted, it is said that no
    request was noted for it, of one to the model by a session whose
    requests are: not said to be wrong, Claude Code asks that host for
    more than the model. With past, how much of one to the model the
    requests placed in it do not account for, and how many they are
    (see Wire.past), which is said to be wrong: the session's own record
    tells nothing of that much, sent at the time it says it sent
    something else. Tied to its connection and to what came back for it
    by its number, with links those the capture is told by."""
    source_port, address, port = upload.key
    connection = capture.connection_of(upload.key, upload.began)
    asked = connection.asked if connection else ""
    detail = reached(capture, address, port, "tcp", upload.began)
    if asked:
        detail += f"  asked for {flat(asked)}"
    detail += f"  upload of {size(upload.sent)} in {upload.seconds:.1f}s"
    if unnoted:
        detail += f", {UNNOTED}"
    if by_lookup is not None:
        detail += f", {BY_LOOKUP}"
    unaccounted, placed = past
    if unaccounted:
        detail += (
            f", {size(unaccounted)} of it {UNACCOUNTED}, past the {placed}"
            " requests placed in it"
        )
    fields: dict[str, object] = {
        "protocol": over("tcp", port),
        "name": capture.name_of(address, upload.began),
        "address": address,
        "port": port,
        "source_port": source_port,
        "upload": True,
        "model_api": to_model,
        "bytes_out": upload.sent,
        "seconds": upload.seconds,
        **({"asked": asked} if asked else {}),
        # When its connection was made, which its process is known by
        **({"opened": connection.when} if connection else {}),
        **({"unnoted": True} if unnoted else {}),
        **({"unaccounted": unaccounted, "placed": placed} if unaccounted else {}),
        **({"model_by_lookup": by_lookup.name} if by_lookup else {}),
    }
    tied = links_of(links).of_upload(capture, upload)
    event = Event(upload.began, Who.SANDBOX, Kind.NET, [detail], fields, tied)
    if unaccounted:
        event.went_wrong(Wrong.THROUGHOUT)
    return event


def answer_event(capture: Capture, answer: Answer, links: Links | None = None) -> Event:
    """What came back from the model's API after an upload, as an event
    at the time it began: how much, for how long, and how long after the
    upload it began. The rest of one that was quiet for a while says it
    is that. Which upload it is to is said by its number, that of the
    upload, with links those the capture is told by."""
    source_port, address, port = answer.key
    connection = capture.connection_of(answer.key, answer.began)
    where = reached(capture, address, port, "tcp", answer.began)
    about = f"{size(answer.received)} in {answer.seconds:.1f}s"
    if answer.rest:
        detail = f"{where}  the rest of its answer, {about}"
    else:
        detail = (
            f"{where}  answer of {about}, began {answer.waited:.1f}s after its upload"
        )
    fields: dict[str, object] = {
        "protocol": over("tcp", port),
        "name": capture.name_of(address, answer.began),
        "address": address,
        "port": port,
        "source_port": source_port,
        "answer": True,
        "model_api": True,
        "bytes_in": answer.received,
        "seconds": answer.seconds,
        "waited": answer.waited,
        "upload_at": answer.upload.began,
        # When its connection was made, which its process is known by
        **({"opened": connection.when} if connection else {}),
        **({"rest": True} if answer.rest else {}),
    }
    tied = links_of(links).of_upload(capture, answer.upload)
    return Event(answer.began, Who.SANDBOX, Kind.NET, [detail], fields, tied)


def on_the_wire(
    events: list[Event], recorded: Recorded
) -> tuple[list[tuple[str, str]], list[Event]]:
    """What the captures of some sessions saw them send, next to the
    requests among some events. Each request is placed in the capture of
    the session it is of, by its container and its time, and the uploads
    no request was placed in are given as events, each with the process
    that made its connection where that is known: those to the model's
    API, and those to anywhere else. Of a session whose requests are
    noted, the first are the uploads no request accounts for, and said
    to be. Of any other they are all there is to tell of its requests.
    So is an upload to the model's API that holds well past the requests
    placed in it, said to be that, see Wire.said_past. With what that
    comes to as summary rows, none when no capture took what a session
    sends."""
    captured = [
        (
            found.session,
            Sent(
                found.capture,
                recorded.behind_filter(found.session),
                found.links,
                recorded.places(found.session),
            ),
        )
        for found in recorded.captured
        if found.capture
        and {UPLOADS_PART, ELSEWHERE_PART} & found.capture.part_packets.keys()
    ]
    if not captured:
        return [], []
    wire = Wire()
    requests = [
        event
        for event in events
        if event.kind is Kind.REQUEST
        and isinstance(event.fields.get("asked_at"), float)
    ]
    for event in sorted(requests, key=lambda event: event.fields["asked_at"]):
        asked = event.fields["asked_at"]
        for session, seen in captured:
            ran_then = session.start - EARLY <= asked <= session.until + LATE
            if ran_then and session.name == event.fields.get("container"):
                wire.place(event, seen)
                break
    # The sessions whose requests are noted, by their containers
    noted = {event.fields.get("container") for event in requests}
    others: list[Event] = []
    # Every upload to the model's API, and of those that requests were
    # placed in how much more each holds than they account for
    to_model: list[Upload] = []
    past: list[int] = []
    # What went to addresses only a lookup names as the model's API
    looked_up: Counter[tuple[str, str]] = Counter()
    for session, seen in captured:
        capture = seen.capture
        unnoted = session.name in noted
        tied = links_of(seen.links)
        found = [
            upload_event(
                capture, upload, True, unnoted, tied, by_lookup=seen.by_lookup(upload)
            )
            for upload in wire.unaccounted(seen)
        ]
        for upload, more in wire.said_past(seen):
            placed = (more, len(wire.placed(upload)))
            named = seen.by_lookup(upload)
            found.append(
                upload_event(
                    capture, upload, True, links=tied, past=placed, by_lookup=named
                )
            )
            past.append(more)
        to_model += (upload for upload in seen.model if upload.sized)
        for upload in seen.model:
            named = seen.by_lookup(upload)
            if named is not None and upload.sized:
                looked_up[upload.key[1], named.name] += upload.sent
        found += [
            upload_event(capture, upload, False, links=tied)
            for upload in seen.others
            if upload.sized
        ]
        found += [answer_event(capture, answer, tied) for answer in capture.answers.all]
        found.sort(key=lambda event: event.when)
        record = recorded.processes_of(session)
        if record:
            name_processes(found, record)
        name_container(found, session.name, recorded.several)
        others += found
    rows = _summary(requests, others, to_model, past)
    # Of the base URLs each session's Claude Code was given
    hosts = {host for _, seen in captured for host in seen.places.hosts}
    return rows + _model_rows(requests, others, to_model, looked_up, hosts), others


def _model_rows(
    requests: list[Event],
    others: list[Event],
    to_model: list[Upload],
    looked_up: Counter[tuple[str, str]],
    hosts: Collection[str],
) -> list[tuple[str, str]]:
    """The row that says where the model's API was reached outside the
    addresses Anthropic publishes, by a lookup alone (see Sent.by_lookup),
    the most sent to first, and how much went there. Or, of a session
    that says it asked the model or sent something somewhere, that it was
    reached at no address known to be its: its requests are then not
    seen on the wire, and the conversation may be among what was sent
    elsewhere. None when neither is so."""
    if looked_up:
        named = [
            f"{flat(address)} as {flat(name)} ({size(sent)})"
            for (address, name), sent in looked_up.most_common(MOST_LOOKED_UP_SAID)
        ]
        more = len(looked_up) - MOST_LOOKED_UP_SAID
        listed = ", ".join(named) + (f", and {more} more" if more > 0 else "")
        said = (
            "reached at addresses only a lookup names, not among those"
            f" Anthropic publishes: {listed}"
        )
        return [(MODEL_ROW, said)]
    sent = any(event.fields.get("upload") for event in others)
    if to_model or not (requests or sent):
        return []
    shown = ", ".join(sorted(map(flat, hosts)))
    given = f" or {shown}, of the base URL Claude Code was given" if hosts else ""
    said = (
        "reached at NO ADDRESS KNOWN to be its: none Anthropic publishes, nor"
        f" one a lookup gave a name under {MODEL_DOMAIN}{given}. What went to"
        " it is among what was sent elsewhere"
    )
    return [(MODEL_ROW, said)]


def _summary(
    requests: list[Event], others: list[Event], to_model: list[Upload], past: list[int]
) -> list[tuple[str, str]]:
    """The rows that sum up what was seen on the wire: of the requests
    that are noted how many were seen there, and how many were not looked
    for there, those of no length that is known, the uploads to the
    model's API that are no request of those, and those that hold well
    past the requests placed in them (past, how much more each). Then
    every upload to the model's API, whatever accounts for it, which is
    what the session's own record is to be held against, and what was
    sent anywhere else, each when there is any."""
    rows = []
    seen = sum(bool(event.fields.get("wire")) for event in requests)
    unseen = sum(event.fields.get("wire", 0) is None for event in requests)
    unmeasured = sum(bool(event.fields.get("unmeasured")) for event in requests)
    unnoted = sum(bool(event.fields.get("unnoted")) for event in others)
    if requests:
        said = f"{seen} seen on the wire"
        if unseen:
            said += f", {unseen} NOT SEEN there"
        if unmeasured:
            said += f", {unmeasured} not looked for (their length is not known)"
        if unnoted:
            said += f", {unnoted} uploads to the model's API with no request noted"
        if past:
            said += (
                f", {size(sum(past))} in {len(past)} uploads to the model's API"
                f" that {UNACCOUNTED}"
            )
        rows.append(("requests", said))
    if to_model:
        sent = sum(upload.sent for upload in to_model)
        rows.append(
            ("uploads", f"{len(to_model)} to the model's API, {size(sent)} sent")
        )
    elsewhere = [
        event
        for event in others
        if event.fields.get("upload") and not event.fields["model_api"]
    ]
    if elsewhere:
        sent = sum(event.fields["bytes_out"] for event in elsewhere)
        rows.append(("uploads", f"{len(elsewhere)} elsewhere, {size(sent)} sent"))
    answers = [event for event in others if event.fields.get("answer")]
    if answers:
        came = sum(event.fields["bytes_in"] for event in answers)
        whole = sum(not event.fields.get("rest") for event in answers)
        rows.append(("answers", f"{whole} from the model's API, {size(came)} received"))
    return rows
