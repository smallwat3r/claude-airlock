"""Where what is kept of a run or of a conversation is on the host: each
record with what it is, its path, its size, when it was last written and
whether it is there, and when it is not, why (see Record). For the record
tab of a conversation, its own (see conversation_records) and those of
each run it was written in (see run_records), and for the page of a run
that shows no conversation, its own. From the run or the transcript a
route found by the ids it was given, never from a path a page names.

The dashboard reads the state directory and Claude Code's transcripts at
the paths the host has them at, with the host's HOME and XDG directories
(see Read and _options of sidecar.py): a path said here is where the file
is on the host. The egress proxy's log is in a volume of docker's, said
as one: where docker keeps a volume is docker's own, in a virtual machine
on macOS. What the dashboard is kept from of the state directory (see
State.covered) is said to be, it would look missing.

Of a file, what the system says of it (its kind, length and time), never
what it holds, and never through a link: a link is said as one. Of the
launcher's own records of Lines, how many of their lines are of a run,
as --trace reads them (see Notes). What a session names below the
directory of projects, the transcripts of its subagents and the
directories they are in, and so the launcher's copies of them, is its
own to name, any number of them: each is shown as text (see flat of
events.py), no longer than MOST_SHOWN, the first MOST_LISTED of a kind
in the order of their paths, and how many more, counted as far as
MOST_COUNTED names looked at."""

from __future__ import annotations

import dataclasses
import enum
import errno
import heapq
import os
import re
import stat
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from ...events import flat
from ...files import Unopened, opened_below
from ...projects import (
    MOST_SUBAGENT_DEPTH,
    MOST_SUBAGENT_DIRS,
    SUBAGENT_PREFIX,
    SUBAGENTS_DIR,
    TRANSCRIPT_SUFFIX,
    projects_dir,
)
from ...recording.api_calls import Call, call_record
from ...recording.changes import change_record
from ...recording.doors import door_record
from ...recording.net.capture import PARTS, capture_files
from ...recording.notes import Notes
from ...recording.proc.host_health import being_recorded
from ...recording.proc.processes import ALOUD_DIR, said_aloud
from ...recording.records import TracedSession, recorded_sessions
from ...recording.started import start_record
from ...recording.transcripts.copies import (
    ASIDE_SUFFIX,
    SUBAGENTS_SUFFIX,
    copy_path,
    put_aside,
)
from ...sandbox.net.egress_proxy import EGRESS_ACCESS_LOG, EGRESS_LOG_VOLUME
from ...settings import Host
from ...state import Lines
from .catalogue import Run
from .stored import (
    KEPT_FROM_BYTES,
    KEPT_FROM_RECORDED_BYTES,
    RecordsHeld,
    failed_file,
    figures_file,
    long_to_make,
    made_of_files,
    unsettled_file,
    view_file,
)

# Of the files of a kind a session names, as many as are listed, in the
# order of their paths, the others counted: a page of them is read at a
# glance, and a session can make tens of thousands
MOST_LISTED = 100
# Of the names in a directory a session fills and in those below it, as
# many as are looked at in all, the others not counted: the records are
# read each time a page of them opens
MOST_COUNTED = 100_000
# The most of a path that is shown, the rest cut: PATH_MAX of macOS, past
# any path the launcher or Claude Code makes and a page can show whole.
# A longer one is a session's doing, which a reader is told of
MOST_SHOWN = 1024
# What is said in the place of a path's end that was cut
CUT = "…"
# An earlier copy of a transcript, put aside as it was written over, see
# put_aside of copies.py: the name of the copy, when, and this ending
_PUT_ASIDE = re.compile(rf"(?P<copy>.+)\.[0-9]+{re.escape(ASIDE_SUFFIX)}")


class What(enum.StrEnum):
    """What a record is, as a page says it under the title of its kind."""

    TRANSCRIPT = "transcript"
    SUBAGENT = "subagent"
    # Where those of the subagents are, said where it is no directory
    SUBAGENTS = "their directory"
    COPY = "copy"
    # A copy put aside as its transcript was written over, see put_aside
    # of copies.py
    EARLIER = "earlier copy"
    SUBAGENT_COPY = "subagent's copy"
    SUBAGENT_EARLIER = "subagent's earlier"
    VIEW = "view"
    FIGURES = "figures"
    CAPTURE = "capture"
    PROCESSES = "process record"
    # What a watcher said of the programs as they started, see said_aloud
    # of processes.py
    ALOUD = "said aloud"
    API_LOG = "api log"
    # Where Claude Code leaves the requests, see api_log.py
    API_DROP = "api drop"
    EGRESS_LOG = "egress log"
    # The records of Lines a run has lines in
    STARTS = "starts"
    RECORDED = "recorded"
    DOORS = "door uses"
    CALLS = "api calls"
    CHANGES = "changes"


class Found(enum.StrEnum):
    """What is at the path of a record."""

    FILE = "file"
    DIRECTORY = "directory"
    # A link, said and never followed: what it leads to is a session's to
    # choose, and no record
    LINK = "link"
    # A pipe, a socket or a device where a file is to be
    OTHER = "other"
    # Nothing, its note says why
    MISSING = "missing"
    # What the dashboard cannot look at, its note says why
    UNSEEN = "unseen"


class Why(enum.StrEnum):
    """Why a record is not where it would be, or what is to be said of
    one that is, as a page says it."""

    LINK = "a link, not followed"
    LINK_ON_THE_WAY = "a link in the place of a directory on its way, not followed"
    OTHER_ON_THE_WAY = "something else in the place of a directory on its way"
    CLOSED = "closed to the dashboard"
    COVERED = (
        "the dashboard is not given it: its directory is covered in the"
        " dashboard's container"
    )
    NOT_YET = (
        "not made yet: the launcher copies it out of the sidecar as the session ends"
    )
    BEING_WRITTEN = "being written: the launcher finishes it as the session ends"
    SAID_ALOUD = (
        "what the watcher said so far, the record itself is copied out as the"
        " session ends"
    )
    LOST = "lost: it could not be copied out of its sidecar as the session ended"
    LET_GO = (
        "let go of: the launcher keeps what a session left for the days set"
        " (CLAUDE_AIRLOCK_KEEP_DAYS), and the latest within a most of its own"
    )
    UNNAMED = (
        "no record names one: the launcher was killed before it kept it, or"
        " the line that named it was let go of with its age"
    )
    UNKNOWN = "not known: how the session was started was not noted"
    NO_REQUEST = "none kept: no request of it was noted with its bodies"
    NO_REQUEST_YET = "none kept yet: each is kept as it is sent"
    UNLOGGED = (
        "not given to the dashboard: its volume was not there as the dashboard"
        " started, the next session that starts it gives it"
    )
    TRANSCRIPT_GONE = "removed: the launcher's copy of it is what is read"
    GONE = "removed"
    GONE_SINCE = "gone since it was listed"
    NO_COPY = (
        "none: the launcher copies a transcript as a session of the project writes it"
    )
    COPY_OF_GONE = "its transcript is gone: this copy is what is read of it"
    UNSETTLED = (
        "not kept: a session of its time still ran as it was made, it is made"
        " again once that is over"
    )
    NOT_MADE = (
        "not kept: the next session of the project that starts the"
        " dashboard makes it, unless later conversations fill the room kept"
        " for the project or its file is kept under a later name, and it is"
        " read as it is opened"
    )
    FIGURES_NOT_MADE = (
        "not kept: the next session of the project that starts the"
        " dashboard makes them, unless later conversations fill the room kept"
        " for the project or their file is kept under a later name, and they"
        " are read as they are listed"
    )
    FAILED = (
        "not made: its making failed, the log of the views says why, it is"
        " made again once its files change"
    )


@dataclass(frozen=True)
class Record:
    """A file or a directory a run or a conversation left, or where one
    would be: what it is, its path, what is there, its length and when it
    was last written where it is a file, what more there is to say of it
    (why it is missing, that it is a link), how many lines of a record
    of Lines are of the run, and the volume of docker it is in, empty for
    a path of the host."""

    what: str
    path: str
    found: Found
    size: int | None = None
    written: float | None = None
    note: str = ""
    lines: int | None = None
    volume: str = ""

    def said(self) -> dict:
        """As the API says it, its path as it may be shown, see shown."""
        path, altered = shown(self.path)
        return {
            "what": self.what,
            "path": path,
            "altered": altered,
            "volume": self.volume,
            "found": self.found.value,
            "size": self.size,
            "written": self.written,
            "note": self.note,
            "lines": self.lines,
        }


@dataclass(frozen=True)
class Shelf:
    """Records of one kind, as a page lists them under a title: those
    listed, how many more there are (more_of says of what), and whether
    that is all of them or as many as were counted (see MOST_COUNTED)."""

    title: str
    records: tuple[Record, ...]
    more: int = 0
    more_of: str = ""
    counted: bool = True

    def said(self) -> dict:
        return {
            "title": self.title,
            "records": [record.said() for record in self.records],
            "more": self.more,
            "more_of": self.more_of,
            "counted": self.counted,
        }


def shown(path: str) -> tuple[str, bool]:
    """A path as a page may show it, and whether that is other than the
    path: as text, on one line (see flat), and no longer than MOST_SHOWN.
    A name below the directory of projects is a session's to choose, with
    what a terminal or a page would act on, a line break and thousands of
    characters."""
    text = flat(path)
    if len(text) > MOST_SHOWN:
        text = text[: MOST_SHOWN - len(CUT)] + CUT
    return text, text != path


def _found(mode: int) -> Found:
    if stat.S_ISREG(mode):
        return Found.FILE
    if stat.S_ISDIR(mode):
        return Found.DIRECTORY
    return Found.LINK if stat.S_ISLNK(mode) else Found.OTHER


def _of(what: str, path: str, about: os.stat_result, note: str = "") -> Record:
    """A record that is there, as the system says it is: of a link, of
    the link itself."""
    found = _found(about.st_mode)
    if found is Found.LINK:
        note = Why.LINK
    plain = found is Found.FILE
    return Record(
        what,
        path,
        found,
        about.st_size if plain else None,
        about.st_mtime if found is not Found.OTHER else None,
        note,
    )


def _covered(host: Host, path: str) -> bool:
    """Whether a path is in a directory of the state the dashboard is kept
    from, see State.covered."""
    return any(os.path.commonpath((path, top)) == top for top in host.state.covered())


def _kept(host: Host, what: str, path: str, missing: str, note: str = "") -> Record:
    """A file or a directory of the launcher's own, in the state directory,
    as the system says it is, or missing for the reason given. No session
    writes there, it is still never looked at through a link."""
    if _covered(host, path):
        return Record(what, path, Found.UNSEEN, note=Why.COVERED)
    try:
        about = os.lstat(path)
    except FileNotFoundError:
        return Record(what, path, Found.MISSING, note=missing)
    except OSError as problem:
        return Record(what, path, Found.UNSEEN, note=problem.strerror or Why.CLOSED)
    return _of(what, path, about, note)


# How a directory a session can write is said, by why it was not opened
_ON_THE_WAY = {
    Unopened.LINK: (Found.LINK, Why.LINK_ON_THE_WAY),
    Unopened.OTHER: (Found.OTHER, Why.OTHER_ON_THE_WAY),
    Unopened.CLOSED: (Found.UNSEEN, Why.CLOSED),
}


def _below(top: Path, what: str, path: Path, missing: str, note: str = "") -> Record:
    """A file a session can write, below one of the user's own directories
    (top), as the system says it is: each directory on its way opened by
    its name in the one above, never through a link, see opened_below. Of
    one that is not there, the reason given."""
    parent = opened_below(top, path.parent)
    if isinstance(parent, Unopened):
        found, why = _ON_THE_WAY.get(parent, (Found.MISSING, missing))
        return Record(what, str(path), found, note=why)
    try:
        about = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return Record(what, str(path), Found.MISSING, note=missing)
    except OSError as problem:
        return Record(
            what, str(path), Found.UNSEEN, note=problem.strerror or Why.CLOSED
        )
    finally:
        os.close(parent)
    return _of(what, str(path), about, note)


@dataclass(frozen=True)
class _Named:
    """Files a session names, as they are looked for in a directory and
    those below it: what a name is, none for one that is none of them,
    and whether a directory of a name is gone into."""

    what: Callable[[str], str | None]
    into: Callable[[str], bool]


@dataclass
class _Count:
    """Of a walk through what a session named: the files of the kind
    found, the names looked at, the directories gone into, and whether a
    name or a directory could not be looked at (see _missed)."""

    found: int = 0
    looked: int = 0
    directories: int = 0
    missed: bool = False

    @property
    def full(self) -> bool:
        """Whether as many names were looked at as are, see MOST_COUNTED."""
        return self.looked >= MOST_COUNTED

    @property
    def whole(self) -> bool:
        """Whether every name was looked at."""
        return not self.full and not self.missed


# Why a name listed in a walk may not be looked at an instant later, with
# nothing of it left out: a session removed it, or put a file or a link
# in its place, which the walk does not go into either (a link opened
# with O_NOFOLLOW is ENOTDIR on Linux, ELOOP elsewhere)
_GONE_SINCE = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})


def _missed(problem: OSError, count: _Count) -> None:
    """Of a name or a directory a walk could not look at, why: one gone
    since it was listed leaves nothing out, any other (denied, out of
    descriptors) leaves the count not whole, so a page never says that is
    all of them when it is not."""
    if problem.errno not in _GONE_SINCE:
        count.missed = True


def _opened_in(parent: int, name: str, count: _Count) -> int | None:
    """A directory of a name in an open one, never through a link, none
    when it cannot be gone into, see _missed."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as problem:
        _missed(problem, count)
        return None


def _gone_into(
    entry: os.DirEntry[str], depth: int, named: _Named, count: _Count
) -> bool:
    """Whether a directory of a walk is gone into: one of a name the kind
    goes into, not through a link, no deeper than the subagents of a
    session are looked for and while there were fewer than as many, see
    MOST_SUBAGENT_DEPTH of projects.py."""
    try:
        directory = entry.is_dir(follow_symlinks=False)
    except OSError as problem:
        _missed(problem, count)
        return False
    return (
        directory
        and named.into(entry.name)
        and depth < MOST_SUBAGENT_DEPTH
        and count.directories < MOST_SUBAGENT_DIRS
    )


type Walked = tuple[tuple[str, ...], str]


def _named_in(
    descriptor: int, below: tuple[str, ...], named: _Named, count: _Count
) -> Iterator[Walked]:
    """The files of a kind in an open directory and in those below it,
    each by its path below where the walk began and what it is. Each
    directory is gone into as it is met (see _gone_into) and closed once
    looked through, so the walk holds a descriptor or two a level, never
    one for each directory a session made side by side: a container's
    limit of them is shared with every route and connection."""
    try:
        entries = os.scandir(descriptor)
    except OSError as problem:
        _missed(problem, count)
        return
    with entries:
        for entry in entries:
            if count.full:
                return
            count.looked += 1
            what = named.what(entry.name)
            if what is not None:
                count.found += 1
                yield (*below, entry.name), what
            elif _gone_into(entry, len(below), named, count):
                child = _opened_in(descriptor, entry.name, count)
                if child is None:
                    continue
                count.directories += 1
                try:
                    yield from _named_in(child, (*below, entry.name), named, count)
                finally:
                    os.close(child)


def _named_below(opened: int, named: _Named, count: _Count) -> Iterator[Walked]:
    """The files of a kind in an open directory and in those below it, see
    _named_in, the directory closed once the walk is over."""
    try:
        yield from _named_in(opened, (), named, count)
    finally:
        os.close(opened)


@dataclass(frozen=True)
class _Listed:
    """What is listed of the files of a kind: the first MOST_LISTED, each
    by its path and what it is, how many there are in all of those
    counted, and whether that is all of them."""

    first: tuple[tuple[Path, str], ...] = ()
    found: int = 0
    whole: bool = True


def _listed(top: Path, start: Path, named: _Named) -> _Listed | Record:
    """The files of a kind a session named below a directory (start), in
    the order of their paths, see _Listed. Or the directory as a record,
    where it is something else than a directory: a link, said and not
    followed. Nothing where it is not there."""
    opened = opened_below(top, start)
    if opened is Unopened.GONE:
        return _Listed()
    if opened is Unopened.LINK or opened is Unopened.OTHER:
        return _below(top, What.SUBAGENTS, start, Why.GONE)
    if isinstance(opened, Unopened):
        return Record(What.SUBAGENTS, str(start), Found.UNSEEN, note=Why.CLOSED)
    count = _Count()
    try:
        first = heapq.nsmallest(MOST_LISTED, _named_below(opened, named, count))
    except OSError:
        first = []
        count.missed = True
    return _Listed(
        tuple((start.joinpath(*parts), what) for parts, what in first),
        count.found,
        count.whole,
    )


def _of_subagent(name: str) -> bool:
    return name.startswith(SUBAGENT_PREFIX) and name.endswith(TRANSCRIPT_SUFFIX)


# The transcripts of a session's subagents, as Claude Code keeps them in
# SESSION/subagents and below, as subagent_files of projects.py looks for
# them: not in a directory named subagents again
SUBAGENTS = _Named(
    lambda name: What.SUBAGENT if _of_subagent(name) else None,
    lambda name: name != SUBAGENTS_DIR,
)


def _copy_of_subagent(name: str) -> str | None:
    if _of_subagent(name):
        return What.SUBAGENT_COPY
    aside = _PUT_ASIDE.fullmatch(name)
    if aside is not None and _of_subagent(aside["copy"]):
        return What.SUBAGENT_EARLIER
    return None


# The launcher's copies of those, in SESSION.subagents and below, see
# copy_path of copies.py
SUBAGENT_COPIES = _Named(
    _copy_of_subagent, lambda name: name.endswith(SUBAGENTS_SUFFIX)
)


def _shelf(
    title: str,
    records: Sequence[Record],
    listed: _Listed | Record,
    made: Callable[[Path, str], Record],
    more_of: str,
) -> Shelf:
    """A shelf of records, then those of the files of a kind a session
    named, each made as it is now, with how many more there are."""
    if isinstance(listed, Record):
        return Shelf(title, (*records, listed))
    found = tuple(made(path, what) for path, what in listed.first)
    more = listed.found - len(found)
    return Shelf(title, (*records, *found), more, more_of, listed.whole)


def _transcript(top: Path, path: Path, copied: bool) -> Record:
    """A conversation's own transcript: removed, where the launcher's copy
    of it is what is read."""
    gone = Why.TRANSCRIPT_GONE if copied else Why.GONE
    return _below(top, What.TRANSCRIPT, path, gone)


def _copy(host: Host, transcript: Path) -> Record:
    return _kept(host, What.COPY, str(copy_path(host, transcript)), Why.NO_COPY)


def _view(host: Host, transcript: Path) -> Record:
    """The view the launcher kept of a conversation for the dashboard, or
    why there is none, see stored.py."""
    missing: str
    if os.path.lexists(failed_file(host, transcript)):
        missing = Why.FAILED
    elif os.path.lexists(unsettled_file(host, transcript)):
        missing = Why.UNSETTLED
    elif not long_to_make(made_of_files(host, transcript), RecordsHeld(host)):
        missing = (
            f"none kept: a view is kept of a conversation of"
            f" {KEPT_FROM_BYTES >> 20} MB or more, or whose sessions recorded"
            f" {KEPT_FROM_RECORDED_BYTES >> 20} MB or more, another is read as it"
            " is opened"
        )
    else:
        missing = Why.NOT_MADE
    return _kept(host, What.VIEW, str(view_file(host, transcript)), missing)


def _figures(host: Host, transcript: Path) -> Record:
    """The figures the launcher kept of a conversation for the dashboard's
    lists, see store_figures of stored.py."""
    figures = str(figures_file(host, transcript))
    return _kept(host, What.FIGURES, figures, Why.FIGURES_NOT_MADE)


def conversation_records(host: Host, transcript: Path) -> list[Shelf]:
    """The records of a conversation, by its transcript: the transcript
    and those of its subagents, the launcher's copies of each, those put
    aside and of the subagents' a session removed, and the view and the
    figures the launcher kept of it. Of the subagents', the first
    MOST_LISTED of each, see the module."""
    top = projects_dir(host)
    copy = _copy(host, transcript)
    own = _transcript(top, transcript, copy.found is Found.FILE)
    session = transcript.with_suffix("")
    subagents = _listed(top, session / SUBAGENTS_DIR, SUBAGENTS)
    aside = tuple(
        _kept(host, What.EARLIER, str(path), Why.GONE_SINCE)
        for path in put_aside(copy_path(host, transcript))
    )
    copies_top = Path(host.state.transcript_copies_dir)
    copies = copy_path(host, transcript).with_name(f"{session.name}{SUBAGENTS_SUFFIX}")

    def subagent(path: Path, what: str) -> Record:
        return _below(top, what, path, Why.GONE_SINCE)

    def subagent_copy(path: Path, what: str) -> Record:
        record = _below(copies_top, what, path, Why.GONE_SINCE)
        if what != What.SUBAGENT_COPY or record.found is not Found.FILE:
            return record
        below = path.relative_to(copies)
        dirs = (name.removesuffix(SUBAGENTS_SUFFIX) for name in below.parts[:-1])
        of = session.joinpath(SUBAGENTS_DIR, *dirs, path.name)
        there = _below(top, "", of, Why.GONE).found is not Found.MISSING
        return record if there else dataclasses.replace(record, note=Why.COPY_OF_GONE)

    return [
        _shelf("transcripts", (own,), subagents, subagent, "of subagents"),
        _shelf(
            "the launcher's copies",
            (copy, *aside),
            _listed(copies_top, copies, SUBAGENT_COPIES),
            subagent_copy,
            "copies of subagents'",
        ),
        Shelf(
            "kept for the dashboard",
            (_view(host, transcript), _figures(host, transcript)),
        ),
    ]


def _run_lines(host: Host, run: Run, until: float) -> list[TracedSession]:
    """The lines of the record of what was recorded of sessions besides
    their transcript that are a run's, see records.py: of its project and
    container, begun by the time it was over and over after it started.
    Its sidecars are started before its start is noted, and the address
    of an earlier run of its name is over once this one is given it."""
    return [
        line
        for line in recorded_sessions(host, run.start, until)
        if line.name == run.container
        and line.start <= until
        and (line.end if line.end is not None else line.until) > run.start
    ]


def _asked(run: Run, *recorded: str) -> bool | None:
    """Whether the launcher was to record that of a run, as its start
    says: none when its start was not noted."""
    if run.started is None:
        return None
    return any(what in run.started.recorded for what in recorded)


def _not_there(run: Run, asked: bool | None, setting: str, running: str) -> str:
    """Why nothing names a record of a run: off as it started, not made
    while it runs, its start not noted, or not kept."""
    if asked is False:
        return f"not recorded: {setting} was off"
    if run.running:
        return running
    return Why.UNKNOWN if asked is None else Why.UNNAMED


def _captures(host: Host, run: Run, lines: Sequence[TracedSession]) -> list[Record]:
    """A run's capture, each of its parts that is there, or why there is
    none, see capture.py."""
    directory = host.state.captures_dir
    found: list[Record] = []
    for line in lines:
        if line.capture_lost:
            found.append(Record(What.CAPTURE, directory, Found.MISSING, note=Why.LOST))
        elif line.capture:
            main, *others = capture_files(Path(directory, line.capture))
            found.append(_kept(host, What.CAPTURE, str(main), Why.LET_GO))
            parts = (
                _kept(host, f"{What.CAPTURE}: {part.name}", str(file), "")
                for part, file in zip(PARTS[1:], others, strict=True)
            )
            found += [part for part in parts if part.found is not Found.MISSING]
    if found:
        return found
    asked = _asked(run, "connections")
    why = _not_there(run, asked, "CLAUDE_AIRLOCK_NET_LOG", Why.NOT_YET)
    return [Record(What.CAPTURE, directory, Found.MISSING, note=why)]


def _processes(host: Host, run: Run, lines: Sequence[TracedSession]) -> list[Record]:
    """A run's record of processes, or while it runs what is written of it
    so far: by gVisor's runtime on the host, or what its watcher said
    aloud. Or why there is none, see processes.py."""
    directory = host.state.process_records_dir
    found = [
        _kept(host, What.PROCESSES, os.path.join(directory, line.processes), Why.LET_GO)
        for line in lines
        if line.processes
    ]
    if run.running:
        found += [
            _kept(
                host,
                What.PROCESSES,
                os.path.join(directory, line.processes),
                Why.GONE_SINCE,
                Why.BEING_WRITTEN,
            )
            for line in being_recorded(host)
            if line.name == run.container
        ]
        found += [
            _kept(
                host,
                What.ALOUD,
                os.path.join(directory, ALOUD_DIR, line.processes),
                Why.GONE_SINCE,
                Why.SAID_ALOUD,
            )
            for line in said_aloud(host, [(run.container, run.start)])
        ]
    if found:
        return found
    asked = _asked(run, "processes", "memory and CPU use")
    why = _not_there(run, asked, "CLAUDE_AIRLOCK_PROC_LOG", Why.NOT_YET)
    return [Record(What.PROCESSES, directory, Found.MISSING, note=why)]


def _directory_size(path: str) -> int | None:
    """What the files of a directory of the launcher's own hold, none when
    it cannot be listed: no more than MOST_COUNTED of them looked at."""
    size = 0
    try:
        with os.scandir(path) as entries:
            for at, entry in enumerate(entries):
                if at >= MOST_COUNTED:
                    break
                about = entry.stat(follow_symlinks=False)
                size += about.st_size if stat.S_ISREG(about.st_mode) else 0
    except OSError:
        return None
    return size


def _requests(host: Host, run: Run, notes: Sequence[dict]) -> list[Record]:
    """Where the bodies of a run's requests to the model are kept, by the
    lines of the record of them, see api_log.py. Or why there are none."""
    kept = {Call.from_note(said).kept.partition("/")[0] for said in notes}
    shelves = sorted(os.path.basename(name) for name in kept if name)
    found = []
    for name in shelves:
        path = os.path.join(host.state.api_bodies_dir, name)
        record = _kept(host, What.API_LOG, path, Why.LET_GO)
        if record.found is Found.DIRECTORY:
            record = dataclasses.replace(record, size=_directory_size(path))
        found.append(record)
    asked = _asked(run, "requests to the model")
    if not found:
        why = _not_there(run, asked, "CLAUDE_AIRLOCK_API_LOG", Why.NO_REQUEST_YET)
        if asked and not run.running:
            why = Why.NO_REQUEST
        directory = host.state.api_bodies_dir
        found.append(Record(What.API_LOG, directory, Found.MISSING, note=why))
    if run.running and asked:
        # Where Claude Code leaves them, which the launcher takes them out
        # of as they come: the session's to write, kept from the dashboard
        drop = os.path.join(host.state.api_drop_dir, run.container)
        found.append(_kept(host, What.API_DROP, drop, Why.GONE))
    return found


def _egress_log(host: Host, run: Run) -> list[Record]:
    """The egress proxy's log, of a filtered run: in a volume of docker's,
    which the dashboard is given once it is there as it starts, where
    Host.egress_log says. Said by its name in the volume."""
    if run.started is None or not run.started.net_filter:
        return []
    name = os.path.basename(EGRESS_ACCESS_LOG)
    if host.egress_log is None:
        record = Record(What.EGRESS_LOG, name, Found.UNSEEN, note=Why.UNLOGGED)
    else:
        record = _kept(host, What.EGRESS_LOG, host.egress_log, Why.GONE)
    return [dataclasses.replace(record, path=name, volume=EGRESS_LOG_VOLUME)]


def _noted(
    host: Host, run: Run, until: float, lines: Sequence[TracedSession]
) -> tuple[list[Record], list[dict]]:
    """The records of Lines a run has lines in, with how many: how it was
    started and ended, what was recorded of it, its uses of the doors,
    its requests to the model and what a chat of it found changed. And
    the lines of its requests, which say where their bodies are."""
    project = host.project_dir

    def of(notes: Notes) -> list[dict]:
        return notes.read(project, run.start, until, run.container)

    calls = of(call_record(host))
    counted: list[tuple[str, Lines, int]] = [
        (What.STARTS, host.state.starts, len(of(start_record(host)))),
        (What.RECORDED, host.state.traced_sessions, len(lines)),
        (What.DOORS, host.state.door_uses, len(of(door_record(host)))),
        (What.CALLS, host.state.calls, len(calls)),
        (What.CHANGES, host.state.changes, len(of(change_record(host)))),
    ]
    found = []
    for what, record, count in counted:
        if count:
            kept = _kept(host, what, record.path, Why.GONE)
            found.append(dataclasses.replace(kept, lines=count))
    return found, calls


def run_records(host: Host, run: Run, now: float) -> list[Shelf]:
    """The records of a run, of the host of its project: what was recorded
    of its sandbox (its capture, its record of processes, its requests to
    the model, the egress proxy's log of a filtered one) and the lines of
    the launcher's records that are of it. Its conversations have their
    own, see conversation_records."""
    until = run.over if run.over is not None else now
    lines = _run_lines(host, run, until)
    noted, calls = _noted(host, run, until, lines)
    sandbox = [
        *_captures(host, run, lines),
        *_processes(host, run, lines),
        *_requests(host, run, calls),
        *_egress_log(host, run),
    ]
    return [
        Shelf("recorded of its sandbox", tuple(sandbox)),
        Shelf("lines of it in the launcher's records", tuple(noted)),
    ]
