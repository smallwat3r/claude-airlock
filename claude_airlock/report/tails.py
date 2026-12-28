"""The records --trace --follow reads as they grow, a tail for each: a
transcript of Claude Code's, the capture of a running session out of its
sidecar, what the watcher of its processes says, how the session is
doing, and the egress proxy's log. And what the sessions did on the
network since it was last asked, for a chat to say after each turn (see
Traffic). Each knows nothing of the others, see Follower of follow.py
for what puts them together."""

from __future__ import annotations

import dataclasses
import functools
import math
import os
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Protocol, Self

from ..events import Event, Kind, Stage, Who, flat
from ..files import (
    Dropped,
    Held,
    LineTail,
    Unreadable,
    file_id,
    line_entry,
    replaced,
)
from ..projects import projects_dir_of
from ..recording.net.answers import OVER, Answer
from ..recording.net.capture import (
    PARTS,
    CaptureSidecar,
    capture_files,
    captured_since,
    cut_short,
    died_so_far,
    lookups_whole,
)
from ..recording.net.egress_log import logged_since, logged_since_in
from ..recording.net.model_api import ANTHROPIC_ONLY, ModelPlaces, is_model_api
from ..recording.net.pcap import Capture, Connection, Marks, take_frames
from ..recording.net.pcap_file import PcapReader
from ..recording.net.uploads import PAUSE, Upload
from ..recording.proc.health import Ended, Sample
from ..recording.proc.host_health import PART
from ..recording.proc.processes import (
    SILENT_BEATS,
    ProcessRecord,
    Watcher,
    said_since,
)
from ..recording.procwatch import HEARTBEAT_EVERY, stamped_before
from .records.links import Links
from .records.net_events import (
    SAID_NO_MORE,
    NoMore,
    capture_events,
    listener_events,
    name_container,
    opened_events,
    proxy_event,
    say_new,
)
from .records.wire import Sent, Wire, answer_event, tunnel_to_model, upload_event
from .shown import over, reached, size
from .transcripts.entries import read_entries, title
from .transcripts.kinds import Entry
from .transcripts.transcript import Walk, WalkOptions

# Seconds between two questions to a watcher on how its session is doing:
# it says so every 30 seconds, and at once when a limit is near
HEALTH_EVERY = 10.0
# Seconds between two looks at whether a tcpdump of a capture has died
DIED_EVERY = 5.0
# Seconds after its last packet that an upload is
# shown: twice the pause that ends one, for what the clock of the capture
# and this one are apart
UPLOAD_OVER = 2 * PAUSE
# And seconds after its last packet that an answer of the model is shown,
# the pause that ends one and a little more for the same
ANSWER_OVER = OVER + 2.0
# Seconds after it was made that a connection is shown: what tells of it
# comes a moment later, the process its watcher found to hold it, what it
# asked a proxy for, its hello. Sooner when it was read at an earlier
# look, the clock of a capture can be ahead of this one.
SETTLE = 0.5
# A connection that is still open says how much it has carried each time
# that is so many bytes more one way, no more often than every so many
# seconds: what comes in is known by a packet of every 16 MB, see
# capture.py
PROGRESS_STEP = 1 << 24
PROGRESS_EVERY = 10.0
# Seconds without a line from what watches a session after which it is
# taken to have ended, or hung: it says it is there every HEARTBEAT_EVERY
SILENT_AFTER = SILENT_BEATS * HEARTBEAT_EVERY
# How much of the transcripts one look takes in, all of them together,
# once what they held when the following began is read: a session can
# write to as many as are followed as fast as they are read, and whoever
# looks has more to do than that (a chat listens to claude and to Ctrl-C
# between two looks). What is left is read by the next look. A megabyte
# of the shortest entries is a quarter of a second to take in
MOST_POLLED = 1 << 20
# The looks in a row that leave some of a transcript unread before it is
# said to be late: a result with a picture in it takes a few
LATE_AFTER = 10
# And the looks in a row that find a transcript no file that can be read
# before that is said: one that is written anew is gone for a moment
UNREAD_AFTER = 3
# How much of the end of a transcript is looked at for what happened
# before the following began: the last few events are shown of it, and
# the calls still running are in it. A session can make its transcript as
# long as the disk, and every megabyte of small entries is a quarter of a
# second and a dozen megabytes to hold: all of it would keep whoever
# starts to follow waiting, a chat that resumes a session too.
MOST_HISTORY = 4 << 20
# What a line says that is of a transcript
LAST_OF_HISTORY = f"its last {MOST_HISTORY >> 20} MB"
# And of its start for a title, when nothing that was followed gave one
TITLE_BYTES = 1 << 20
# The longest line of a transcript that is taken in as it is followed,
# far shorter than one a trace reads (LINE_LIMIT of files.py): the start
# of a line is held until its end comes, and a session can have a
# thousand transcripts followed. A result with a picture or a document in
# it is the longest line Claude Code writes, 2.2 MB of the 374 MB of real
# transcripts here: a picture is no more than the 5 MB the model's API
# takes of one, a document can be more, and a line past this is said to
# be, for --trace to show.
LIVE_LINE = 8 << 20
# And what all the transcripts one follower reads hold together of lines
# whose end has not come (see Held of files.py): a session writes a line
# at a time, and its subagents each theirs, a few lines of the longest at
# once. Past it a line is let go of, and said to be.
MOST_HELD = 64 << 20
# What stands for a line of a transcript that was let go of as it was
# followed (see Dropped of files.py), as an UNREADABLE line of it: --trace
# reads what the launcher copied of it, with lines up to LINE_LIMIT
LET_GO = {
    Dropped.TOO_LONG: (
        f"(a line longer than {LIVE_LINE >> 20} MB, too long to read as it is"
        " followed, see --trace)"
    ),
    Dropped.HOLE: "(a line with a hole of a sparse file in it, which is not read)",
    Dropped.NO_ROOM: (
        "(a line not read as it is followed: the transcripts followed hold"
        f" {MOST_HELD >> 20} MB of lines whose end has not come, see --trace)"
    ),
}


class Seen(NamedTuple):
    """How long a transcript that is not followed yet was when it was
    looked at, and which file it was: another put in its place since,
    however long, is not read on from there. None for one that was not
    there. What a TranscriptTail of it starts from."""

    size: int
    file: tuple[int, int] | None

    @classmethod
    def of(cls, about: os.stat_result) -> Seen:
        return cls(about.st_size, file_id(about))

    def changed(self, now: Seen) -> bool:
        """Whether the transcript is not as it was seen, by how it is
        now: of another length, or another file."""
        return now.size != self.size or replaced(self.file, now.file)


# What is seen of a transcript that was not there: it is read from its
# start, whatever file it is
UNSEEN = Seen(0, None)


class Streak:
    """The looks in a row that found something, said once there are so
    many of them, and again only after a look that found nothing."""

    def __init__(self, after: int) -> None:
        self._after = after
        self._count = 0
        self._said = False

    def look(self, found: bool) -> None:
        self._count = self._count + 1 if found else 0

    def newly(self) -> bool:
        if self._count < self._after:
            self._said = self._said and bool(self._count)
            return False
        said, self._said = self._said, True
        return not said


class TranscriptTail:
    """A transcript read as it grows, from a place in it onward, a line
    at a time (see LineTail). It is the session's to write: a line longer
    than LIVE_LINE is dropped, not held in memory, and so is one that
    would have the transcripts followed with it hold more than held has
    room for (see Held of files.py), each said as an UNREADABLE line (see
    LET_GO). One written anew is read again as a transcript of its own,
    see newly_rewritten. Once it is no longer followed, what it holds is
    let go of, see let_go. How long it has gone without growing is for
    whoever follows it to let go of it by, see quiet."""

    def __init__(
        self,
        path: Path,
        project_dir: str,
        options: WalkOptions,
        *,
        held: Held,
        offset: int = 0,
        agents: Iterator[int] | None = None,
        file: tuple[int, int] | None = None,
    ):
        self.path = path
        # How what it holds is walked, and anew once it is written anew:
        # with agents, of a subagent, what it does says which it is of
        self._new_walk = functools.partial(Walk, project_dir, options, agents=agents)
        self._walk = self._new_walk()
        self._title: str | None = None
        # The looks that left some of it unread, see newly_behind, and
        # those that found it no file that can be read, see newly_unread
        self._behind = Streak(LATE_AFTER)
        self._unread = Streak(UNREAD_AFTER)
        # Its lines from offset on, of the file it was when that was
        # taken, with file, else of the one first opened. And whether it
        # was found written anew since that was said, see newly_rewritten
        self._lines = LineTail(
            path,
            LIVE_LINE,
            self._anew,
            offset,
            file,
            held=held,
            top=projects_dir_of(path),
        )
        self._rewritten = False
        # When a look last took in some of it, or it began to be followed
        self._grown = time.monotonic()
        # Whether it is read from within and not from its start, see
        # latest: what it holds before is not looked at
        self.cut = False

    def _history(self, size: int) -> int:
        """Where its last MOST_HISTORY bytes begin, size bytes long, for
        it to be read from there: what it holds before that is not looked
        at, see cut."""
        start = max(size - MOST_HISTORY, 0)
        self.cut = start > 0
        return start

    @classmethod
    def latest(
        cls, path: Path, project_dir: str, options: WalkOptions, held: Held
    ) -> Self:
        """A transcript read from where its last MOST_HISTORY bytes
        begin, for what happened before it was followed. A call from
        before that is not known: its result is not shown when it comes,
        as of a transcript that is followed from where it ends."""
        try:
            size = path.lstat().st_size
        except OSError:
            size = 0
        tail = cls(path, project_dir, options, held=held)
        tail._lines.read_from(tail._history(size))
        return tail

    @property
    def title(self) -> str:
        """The title of its session: the one an entry that was followed
        gave, else as the start of the transcript has it."""
        if self._title is None:
            self._title = title(read_entries(self.path, TITLE_BYTES))
        return self._title

    @property
    def agent(self) -> str:
        """Of a subagent's transcript, what its events are tied by (a3)
        once the first came, see Walk.agent: of the walk it is read by
        now, which one written anew has anew."""
        return self._walk.agent

    @property
    def polled(self) -> int:
        """How many bytes of it the last look took in."""
        return self._lines.taken

    def poll(self, most: int | None = MOST_POLLED) -> list[Event]:
        """The events of what was written since the last time, of no
        more of it than most bytes: the rest is for the next time. With
        none, of all there was when the look began, for what a
        transcript held before it was followed. A look that finds it no
        plain file that can be read (see open_plain) is counted for
        newly_unread, one that leaves some of it unread for
        newly_behind."""
        events: list[Event] = []
        for line in self._lines.new_lines(most):
            if line is None:
                entry: dict | None = Unreadable(LET_GO[self._lines.dropped])
            else:
                entry = line_entry(line)
            if entry:
                events += self._events(entry)
        self._unread.look(not self._lines.readable)
        if self._lines.readable:
            self._behind.look(self._lines.behind)
        if self._lines.taken:
            self._grown = time.monotonic()
        return events

    def quiet(self, seconds: float) -> bool:
        """Whether no look took in any of it for so many seconds, nor
        since it began to be followed: one that is written faster than
        it is read never is."""
        return time.monotonic() - self._grown >= seconds

    def moved(self, path: Path) -> None:
        """Go on reading it where it was moved to, from where it was read
        to: Claude Code moves a session's transcript to the directory of a
        worktree of the project and back. Another file found there is read
        as one written anew, as ever, see newly_rewritten."""
        self.path = path
        self._lines.moved(path, projects_dir_of(path))

    def let_go(self) -> None:
        """It is no longer followed: what it holds of a line whose end has
        not come is given back, for the transcripts followed instead."""
        self._lines.let_go()

    def newly_behind(self) -> bool:
        """Whether LATE_AFTER looks in a row left some of it unread,
        said once until one reads it to its end again: it is written
        faster than it is read, and what is shown of it is late."""
        return self._behind.newly()

    def newly_rewritten(self) -> bool:
        """Whether it was found written anew since the last time it was
        asked: emptied or cut short, written to past where it was read to
        too, or another file put in its place. A session can do that to
        its own transcript, to have what it did taken out, and what is
        written after would be read from where the one before was read
        to. It is read again as a transcript of its own, from where its
        last MOST_HISTORY bytes begin (cut says whether that is its
        start), and that is not to pass for what it always held."""
        said, self._rewritten = self._rewritten, False
        return said

    def newly_unread(self) -> bool:
        """Whether UNREAD_AFTER looks in a row found it no file that can
        be read, said once until it can be again: it was moved, removed,
        or a link was put in its place, which is not followed (see
        open_plain). A session can do that to its own transcript and go
        on writing through the link: what it does from then on is in no
        line, and is not to pass for nothing done."""
        return self._unread.newly()

    def _anew(self, size: int) -> int:
        """Read it again, size bytes long, as a transcript of its own, as
        one that begins to be followed is (see latest), and say so, see
        newly_rewritten: where it is read from, for its LineTail. By a
        walk of its own: the calls read before are none of what it holds
        now, nor is a call it has again under the same id another one of
        theirs."""
        self._walk = self._new_walk()
        self._rewritten = True
        return self._history(size)

    def _events(self, entry: dict) -> list[Event]:
        if entry.get("type") == Entry.AI_TITLE:
            self._title = title([entry])
        return self._walk.take(entry)


@dataclass(frozen=True)
class Traffic:
    """What sessions did on the network in some time, summed: the
    connections they made and to how many places, those that were
    refused or found not to be answered then, the requests the egress filter
    refused, the connections made to them from outside, and the bytes
    each way, as far as the capture tells of those: of a connection
    still open to anywhere but the model's API, what came in is known to
    within 16 MB."""

    connections: int = 0
    hosts: int = 0
    failed: int = 0
    denied: int = 0
    inbound: int = 0
    sent: int = 0
    received: int = 0

    def __bool__(self) -> bool:
        return any(dataclasses.astuple(self))

    def __add__(self, other: Traffic) -> Traffic:
        both = zip(dataclasses.astuple(self), dataclasses.astuple(other), strict=True)
        return Traffic(*(mine + theirs for mine, theirs in both))

    @property
    def said(self) -> str:
        """As the line of a chat says it, empty when there was none."""
        parts = []
        if self.connections:
            made = (
                "1 connection"
                if self.connections == 1
                else f"{self.connections} connections"
            )
            hosts = "1 host" if self.hosts == 1 else f"{self.hosts} hosts"
            parts.append(f"{made} to {hosts}")
        if self.sent or self.received:
            parts.append(f"{size(self.sent)} out, {size(self.received)} in")
        if self.failed:
            parts.append(f"{self.failed} FAILED")
        if self.denied:
            parts.append(f"{self.denied} DENIED")
        if self.inbound:
            parts.append(f"{self.inbound} made to it from outside")
        return ", ".join(parts)


class Summed(NamedTuple):
    """How much a capture held when what its session did on the network
    was last summed, see CaptureTail.traffic: how many connections it
    made, were made to it and came to an end, and the bytes each way."""

    connections: int = 0
    inbound: int = 0
    endings: int = 0
    sent: int = 0
    received: int = 0


class NewlyOver[Item]:
    """Of a list that grows at its end, the items that are over since it
    was last asked: each is given once, when it is found to be over,
    whatever those before it are. One that goes on for long does not
    hold back those that began after it."""

    def __init__(self) -> None:
        # Those before this place were given, and of those from it on
        # the ones noted here, each by what it is
        self._before = 0
        self._given: set[int] = set()

    def of(self, items: Sequence[Item], over: Callable[[Item], bool]) -> list[Item]:
        found = []
        for item in items[self._before :]:
            if id(item) not in self._given and over(item):
                self._given.add(id(item))
                found.append(item)
        while self._before < len(items) and id(items[self._before]) in self._given:
            self._given.discard(id(items[self._before]))
            self._before += 1
        return found


def _read_from(file: Path, offset: int) -> bytes:
    """What a copy of a part of a capture holds past an offset, nothing
    for one that is not there: a part that wrote nothing is not copied.
    The launcher's own file, which a packet limit bounds."""
    try:
        with open(file, "rb") as copy:
            copy.seek(offset)
            return copy.read()
    except OSError:
        return b""


class NewPlaces:
    """Says which destinations a followed session reaches are new to its
    project, each once of all that tells of it: behind the egress filter
    its capture and the proxy's log each have a line of the same reach.
    By the destinations the project was noted to reach when the session
    began to be followed (known), none for a project with no record of
    them yet: all of them would be new."""

    def __init__(self, known: frozenset[str] | None) -> None:
        self.known = known
        self._said: set[str] = set()

    def say(self, events: list[Event], filtered: bool) -> None:
        """Say them of what events of the session reach, as a trace says
        them once the session is over (see say_new): filtered, of a
        session behind the egress filter."""
        known = self.known
        if known is not None:
            say_new(events, lambda key: key not in known, self._said, filtered)


class CaptureTail:
    """The capture of a running session, read as it grows. With known,
    the destinations its project was noted to reach, for the ones that
    are new to be said (see NewPlaces), with filtered, whether the
    session is behind the egress filter, and with numbers, the count its
    connections are numbered by when other captures are too, see
    links.py. With places, where the model's API is besides Anthropic's
    own, see ModelPlaces."""

    def __init__(
        self,
        sidecar: str,
        verbose: bool,
        known: frozenset[str] | None = None,
        filtered: bool = False,
        numbers: Iterator[int] | None = None,
        places: ModelPlaces = ANTHROPIC_ONLY,
    ):
        self.sidecar = sidecar
        self.places = places
        self.session = CaptureSidecar.session_of(sidecar)
        self._verbose = verbose
        # Where each part of the capture has been read to, and its reader
        self._offsets = {part.name: 0 for part in PARTS}
        self._readers = {part.name: PcapReader() for part in PARTS}
        # Which of the uploads were shown, those to the model's API and
        # those to anywhere else, and which of the answers
        self._uploads_told = {True: NewlyOver[Upload](), False: NewlyOver[Upload]()}
        self._answers_told = NewlyOver[Answer]()
        # What it has read so far, for what places a request on the wire
        self.capture = Capture()
        self.filtered = filtered
        # Whether it was told how its session was started, see started
        self._started = False
        # What its lines are tied by, and what it saw go to the model's
        # API as given out to the requests that are noted, see wire.py:
        # for as long as the capture is, whose uploads that knows by
        # what they are
        self.links = Links(numbers)
        self.wire = Wire()
        # What it saw go, told apart, until it takes in more, see seen
        self._seen: Sent | None = None
        # How much of it was shown, and how much it held at the last
        # look: what was there then has had its moment, see SETTLE
        self._shown = Marks()
        self._read = Marks()
        # Of each connection said to be still open, how much it had
        # carried each way then, and when that was
        self._progress: dict[int, tuple[int, int, float]] = {}
        # What says the destinations it reaches that are new
        self.new = NewPlaces(known)
        # How much there was when what the session did was last summed
        self._summed = Summed()
        self._said_cut_short = False
        # The parts already said to have died, and when that was last asked
        self._said_died = ""
        self._asked_died = 0.0
        # How many bytes the last look took in, of all the parts, for
        # whoever reads it to know how often to (see Pace of follow_network.py)
        self.taken = 0

    def started(self, filtered: bool, places: ModelPlaces) -> None:
        """Tell it how its session was started, as the start noted:
        whether behind the egress filter, where its connections all go
        to the proxy, and where its model's API is besides Anthropic's
        own. Once: a start of its container noted later is the next
        session's, which takes the name while this capture is still
        followed, until its last look."""
        if not self._started:
            self._started = True
            self.filtered, self.places = filtered, places

    @property
    def seen(self) -> Sent:
        """What it saw the session send, told apart, see wire.py: once
        for all that is placed in it and shown of it until it takes in
        more, its session is found to be behind the egress filter, or
        where its model's API is is found."""
        seen = self._seen
        if (
            seen is None
            or seen.capture is not self.capture
            or seen.filtered != self.filtered
            or seen.places is not self.places
        ):
            seen = self._seen = Sent(
                self.capture, self.filtered, self.links, self.places
            )
        return seen

    def poll(self) -> list[Event]:
        """What the capture has since the last time: the connections that
        opened, what became of the open ones, the plain HTTP requests, and
        with --verbose the lookups. Nothing while it cannot be read: it can
        again later, or its session has ended. Docker that cannot be
        started is Fatal, see unstartable of docker.py."""
        offsets = {part.file: self._offsets[part.name] for part in PARTS}
        self.taken = 0
        read, whole = captured_since(self.sidecar, offsets)
        self.taken = sum(map(len, read.values()))
        self._take(read, whole)
        return self._events(over=False)

    def last_look(self, copied: Path) -> list[Event]:
        """What the capture holds past where it was read to, out of the
        copy its launcher made of it as the session ended, see collect of
        sidecar.py: the last connections, uploads and answers of the
        session, which the sidecar, stopped, no longer gives. All of it,
        nothing more comes."""
        read = {
            part.file: _read_from(file, self._offsets[part.name])
            for part, file in zip(PARTS, capture_files(copied), strict=True)
        }
        self._take(read, whole=True, over=True)
        return self._events(over=True)

    def _take(self, read: Mapping[str, bytes], whole: bool, over: bool = False) -> None:
        """Take in what was read past where each part was read to. Of a
        capture that is over, what is still held of its lookups is cut,
        and a hello that does not say all it could is not waited for any
        more: nothing more comes."""
        self._seen = None
        for part in PARTS:
            data = read[part.file]
            if data:
                self._offsets[part.name] += len(data)
                frames = self._readers[part.name].feed(data)
                take_frames(self.capture, frames, part.name)
        if over:
            self.capture.dns.finish()
        if whole:
            # Once every part is read as far as it goes, and not against
            # lookups that are known to be missing
            self.capture.lookups_whole = not self._said_died and lookups_whole(
                self.capture
            )
            self.capture.look_at_hellos(over=over)
            self.capture.note_sends_cut()

    def _events(self, over: bool) -> list[Event]:
        """What is to be shown of what was taken in: of a capture that is
        over, all of it, and no connection is still open."""
        upto = self.capture.marks() if over else self._settled()
        events = capture_events(
            self.capture, self._verbose, self._shown, upto, self.links
        )
        self._shown, self._read = upto, self.capture.marks()
        self.new.say(events, self.filtered)
        return [
            *events,
            *self._uploads_over(over),
            *self._answers_over(over),
            *([] if over else self._still_open()),
        ]

    def _settled(self) -> Marks:
        """How much of the capture is shown by now: all of it, but for
        the connections made less than SETTLE seconds ago and read at
        this look, with what became of them and what stands out of them.
        They are shown next time, with what came of them meanwhile."""
        now = self.capture.marks()
        fresh = time.time() - SETTLE
        held: set[int] = set()

        def settled(made: list[Connection], read: int, shown: int) -> int:
            """How many of some connections are shown: those shown
            before, those read at an earlier look, and of the rest the
            first that are old enough."""
            count = max(read, shown)
            while count < len(made) and made[count].when <= fresh:
                count += 1
            held.update(id(connection) for connection in made[count:])
            return count

        capture = self.capture
        made = settled(capture.connections, self._read.connections, self._shown[0])
        inbound = settled(capture.inbound, self._read.inbound, self._shown.inbound)
        endings = self._shown.endings
        while endings < now.endings and id(capture.endings[endings][2]) not in held:
            endings += 1
        noticed = self._shown.noticed
        while noticed < now.noticed and id(capture.noticed[noticed][2]) not in held:
            noticed += 1
        # What stood out past those kept after them
        unnoticed = now.unnoticed if noticed == now.noticed else self._shown.unnoticed
        return now._replace(
            connections=made,
            inbound=inbound,
            endings=endings,
            noticed=noticed,
            unnoticed=unnoticed,
        )

    def _uploads_over(self, over: bool = False) -> list[Event]:
        """The uploads that are over since the last time, to the model's
        API and to anywhere else, those long enough to be worth a line,
        each as an event: one is over once nothing was sent on its
        connection for longer than the pause that ends it, by the clock
        of this side. Each when it is, see NewlyOver: one that goes on,
        a long push or a connection that is sent a little to all the
        time, does not keep the others from showing."""
        events = []
        seen = self.seen
        quiet = math.inf if over else time.time() - UPLOAD_OVER
        parts = ((True, self.capture.uploads), (False, self.capture.elsewhere))
        for to_model, part in parts:
            told = self._uploads_told[to_model]
            for upload in told.of(part.all, lambda sent: sent.ended < quiet):
                if upload.sized:
                    model = to_model or seen.to_model(upload)
                    events.append(
                        upload_event(self.capture, upload, model, links=self.links)
                    )
        return events

    def _answers_over(self, over: bool = False) -> list[Event]:
        """The answers of the model's API that are over since the last
        time, each as an event: one is over once another began on its
        connection, or nothing came on it for longer than the pause that
        ends one, by the clock of this side."""
        answers = self.capture.answers
        quiet = math.inf if over else time.time() - ANSWER_OVER
        ended = self._answers_told.of(
            answers.all,
            lambda answer: answers.superseded(answer) or answer.ended < quiet,
        )
        return [answer_event(self.capture, answer, self.links) for answer in ended]

    def _still_open(self) -> list[Event]:
        """The connections that are still open and have carried a lot
        more since it was last said, each as an event, see
        PROGRESS_STEP: a long download or upload is not quiet until it
        is over. Not those to the model's API, nor behind the egress
        filter a tunnel to its host: each thing sent there has a line of
        its own."""
        events = []
        now = time.monotonic()
        still = self.capture.still_open()
        there = {id(connection) for connection in still}
        self._progress = {
            known: said for known, said in self._progress.items() if known in there
        }
        for connection in still:
            to_model = is_model_api(connection.address) or tunnel_to_model(
                connection.port, connection.asked, self.filtered, self.places
            )
            if connection.inbound or to_model:
                continue
            out, back = (count or 0 for count in connection.so_far)
            said_out, said_back, said_at = self._progress.get(
                id(connection), (0, 0, -math.inf)
            )
            more = max(out - said_out, back - said_back) >= PROGRESS_STEP
            if more and now - said_at >= PROGRESS_EVERY:
                self._progress[id(connection)] = (out, back, now)
                events.append(
                    _progress_event(self.capture, connection, out, back, self.links)
                )
        return events

    def traffic(self) -> Traffic:
        """What the session did on the network since this was last
        asked, see Traffic. Not what its egress filter refused it, which
        the capture does not tell. A connection fails when it is refused
        or found not to be answered, which can be after it was summed as
        made: a failure is counted when it comes, by what became of the
        connections since."""
        capture = self.capture
        was = self._summed
        new = capture.connections[was.connections :]
        hosts = {
            connection.asked
            or capture.name_of(connection.address, connection.when)
            or connection.address
            for connection in new
        }
        failed = sum(
            what.wrong and not connection.inbound
            for _, what, connection in capture.endings[was.endings :]
        )
        out, back = capture.carried()
        self._summed = Summed(
            len(capture.connections),
            len(capture.inbound),
            len(capture.endings),
            out,
            back,
        )
        return Traffic(
            connections=len(new),
            hosts=len(hosts),
            failed=failed,
            inbound=len(capture.inbound) - was.inbound,
            sent=max(out - was.sent, 0),
            received=max(back - was.received, 0),
        )

    def newly_died(self) -> str:
        """The parts whose tcpdump is found to have died since the last
        time, empty as a rule. Asked every DIED_EVERY seconds: what such a
        part would have captured since is missing, and a session that goes
        on is not to look quiet for it."""
        now = time.monotonic()
        if now - self._asked_died < DIED_EVERY:
            return ""
        self._asked_died = now
        found = died_so_far(self.sidecar)
        if found == self._said_died:
            return ""
        self._said_died = found
        return found

    def newly_cut_short(self) -> bool:
        """Whether the capture ran into its packet limit, once."""
        if self._said_cut_short or not cut_short(self.capture):
            return False
        self._said_cut_short = True
        return True


def _progress_event(
    capture: Capture, connection: Connection, out: int, back: int, links: Links
) -> Event:
    """A connection that is still open, as an event of now: for how long
    it has been, and how much it has carried so far. Tied to the line
    that said it opened by its number."""
    address, port = connection.address, connection.port
    open_for = round(max(time.time() - connection.when, 0.0), 1)
    asked = f"  asked for {flat(connection.asked)}" if connection.asked else ""
    detail = (
        f"{reached(capture, address, port, 'tcp', connection.when)}{asked}"
        f"  still open after {open_for:.0f}s, {size(out)} out, {size(back)} in so far"
    )
    fields = {
        **({"asked": connection.asked} if connection.asked else {}),
        "protocol": over("tcp", port),
        "name": capture.name_of(address, connection.when),
        "address": address,
        "port": port,
        "source_port": connection.source_port,
        "stage": Stage.PROGRESS,
        "opened": connection.when,
        "seconds": open_for,
        "bytes_out": out,
        "bytes_in": back,
    }
    tied = links.of(connection)
    return Event(time.time(), Who.SANDBOX, Kind.NET, [detail], fields, tied)


class ProcessTail:
    """What is said of the processes of a running session, read as it is
    said from the file it is said to, path: how the session is doing,
    each connection and each socket that waits for them with the
    processes that hold it, the files of secrets they open, and the
    processes (see procwatch/watcher.py). A line still being written is taken
    once it is whole, see said_since of processes.py."""

    def __init__(self, session: str, path: str) -> None:
        self.session = session
        self.path = path
        # Where it was read to, and the first line read of it, none before
        # one was: what the file is told by from another of its name
        self._offset = 0
        self._first: str | None = None
        # What was said so far, as a record of the session's processes
        self.record = ProcessRecord()
        self._listeners = 0
        self._opened = 0
        # What it was said to say aloud no more of, see newly_hushed
        self._said_hushed: set[NoMore] = set()

    def poll(self) -> list[Event]:
        """Take in what was said since the last time. The sockets that
        started to wait for connections since and the files of secrets
        opened, as events."""
        self._take()
        return self._newly_noted()

    def last_look(self) -> list[Event]:
        """What was said from the last time to the end, as poll gives
        it, once the session is over: all of it, however much, nothing
        more comes. What was said in its last moment came after the last
        poll, and is what a session that does something and ends itself
        did. Nothing where the file is not the one read so far, see
        _take, nor of one no line was read of, which nothing tells from
        the next of its name."""
        if self._first is None:
            return []
        read_to = -1
        while self._offset > read_to:
            read_to = self._offset
            self._take()
        return self._newly_noted()

    def _newly_noted(self) -> list[Event]:
        """The sockets that started to wait for connections and the files
        of secrets opened since this was last asked, of what was taken
        in, as events."""
        events = listener_events(self.record, self._listeners)
        events += opened_events(self.record, self._opened, own_too=False)
        self._listeners = len(self.record.listeners)
        self._opened = len(self.record.opened)
        return events

    def _take(self) -> None:
        """Take in the lines said since the last time, none of them
        twice, of the file read so far alone, by its first line (see
        said_since). The next session of a name is given a file of the
        name the one before had, and can be before what follows next asks
        docker which sessions run: what is said there is for its own tail
        to read, from its start, not for this one from where it was."""
        lines, read_to = said_since(self.path, self._offset, self._first)
        if lines and not self._offset:
            self._first = lines[0]
        self._offset = read_to
        for line in lines:
            self.record.take(line)

    def health_since(self, since: float) -> list[Sample | Ended]:
        """How the session was doing later than a time, as far as read."""
        samples = (one for one in self.record.samples if not one.unsaid)
        said: list[Sample | Ended] = [*samples, *self.record.ended]
        return sorted(
            (one for one in said if one.when > since), key=lambda one: one.when
        )

    @property
    def last_said(self) -> float:
        """When the last line read was said, of whatever kind."""
        return self.record.last_line

    def newly_hushed(self) -> list[NoMore]:
        """What it was said that no more is said aloud of, each once: of
        connections and their processes, of the files of secrets opened
        and of the sockets that wait, what is shown as it is said (see
        NoMore)."""
        new = [
            no_more
            for no_more in SAID_NO_MORE
            if no_more.followed
            and no_more not in self._said_hushed
            and no_more.since(self.record) is not None
        ]
        self._said_hushed.update(new)
        return new


class WatcherTail(ProcessTail):
    """What the watcher of a running session says aloud, read as it grows
    from the file it says it to, path (see aloud_path of processes.py):
    of the processes, each as it starts, until what is said of them
    reaches MOST_ALOUD_STARTED of watcher.py, and those that hold a socket
    or a file of secrets. Not the record of all that ran, which stays in
    the sidecar."""

    def __init__(self, watcher: str, path: str) -> None:
        super().__init__(Watcher.session_of(watcher), path)


class RecordTail(ProcessTail):
    """The record a launcher writes of a session it records from outside
    (see host_health.py), read as it grows: how the session is doing,
    and what its runtime told of what runs in it (see gvisor.py). The
    file is the launcher's, on the host, all of it is read."""

    def __init__(self, path: str, session: str) -> None:
        super().__init__(session, path)

    def last_look(self) -> list[Event]:
        """Of the record as it is kept once its session is over: the
        same file, under its name without what marks one that is still
        written (see HealthRecord.keep), read on from where it was."""
        self.path = self.path.removesuffix(PART)
        return super().last_look()

    def health_since(self, since: float) -> list[Sample | Ended]:
        """As far as written, not only as far as polled: the file is the
        launcher's own, cheap to read, and what --trace follows asks for
        how the session is doing at times of its own."""
        self._take()
        return super().health_since(since)


class HealthSource(Protocol):
    """What says how a session is doing, see
    NetworkFollower._health_sources: its readings later than a time, and
    when it last said anything at all. It says it is still there every
    HEARTBEAT_EVERY seconds, and the readings stop while the session is
    quiet (see QUIET_FOR of procwatch)."""

    def health_since(self, since: float) -> list[Sample | Ended]: ...

    @property
    def last_said(self) -> float: ...


class HealthTail:
    """The health readings of one session, polled at intervals from the
    moment the following began, from its source."""

    def __init__(self, session: str, source: HealthSource) -> None:
        self.session = session
        self._source = source
        # Not what was said before, as a record stamps it: a reading said
        # as the following begins is not missed
        self._since = stamped_before(time.time())
        self._asked = 0.0
        # When the source last said something as last seen, when that
        # was seen, and whether it was said that it has not for too long,
        # see newly_silent
        self._last_said = source.last_said
        self._heard = time.monotonic()
        self._said_silent = False

    def poll(self) -> list[Event]:
        now = time.monotonic()
        if now - self._asked < HEALTH_EVERY:
            return []
        self._asked = now
        found = self._source.health_since(self._since)
        if found:
            self._since = max(one.when for one in found)
        said = self._source.last_said
        if said > self._last_said:
            self._last_said = said
            self._heard, self._said_silent = now, False
        return [one.event() for one in found]

    def last_look(self) -> list[Event]:
        """How the session was doing from the last reading given to its
        end, whenever that was last asked for, once the session is over:
        its last readings come with its end, a process of it ended for
        want of memory among them."""
        return [one.event() for one in self._source.health_since(self._since)]

    def newly_silent(self) -> float | None:
        """The seconds without a line from the source, once they are
        more than SILENT_AFTER, and again only after one came: what
        watches the session has ended or hung, and what it notes of the
        session, its processes too, is missing from then on. None as a
        rule."""
        silent = time.monotonic() - self._heard
        if self._said_silent or silent <= SILENT_AFTER:
            return None
        self._said_silent = True
        return silent


class ProxyTail:
    """The egress proxy's log, read as it grows from where it ended when
    the following began: through the proxy's container, or at path, where
    its volume is mounted, see logged_since_in."""

    def __init__(self, path: str | None = None) -> None:
        self._offset: int | None = None
        self._path = path

    @property
    def mounted(self) -> bool:
        """Whether the log is read where it is mounted, without docker."""
        return self._path is not None

    def poll(self, addresses: dict[str, str], several: bool) -> list[Event]:
        """The requests logged since the last time that came from one of
        the addresses, each with the container that has the address (see
        name_container)."""
        found = (
            logged_since(self._offset)
            if self._path is None
            else logged_since_in(self._path, self._offset)
        )
        if found is None:
            return []
        self._offset, requests = found
        events = []
        for request in requests:
            if request.address in addresses:
                event = proxy_event(request)
                name_container([event], addresses[request.address], several)
                events.append(event)
        return events
