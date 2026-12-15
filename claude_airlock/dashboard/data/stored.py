"""The views of the conversations as the launcher keeps them for the
dashboard (see views.py): a file of each in the state directory, made by
the maker each session starts (see maker.py), which the dashboard gives a
page rather than make it as the page waits (see stored_view), with the
figures its lists say of it (see stored_figures). Of a long conversation
alone, or one whose sessions recorded much (see worth_keeping): a short
one is made in less time than a page takes to be drawn. Of each other
conversation listed, its figures alone, in a file of their own (see
store_figures): a dashboard that starts lists every conversation, and
reading a thousand of them for their figures takes seconds.

A view kept is the one to give while:

  - it was made by the code that reads it, see made_by: what a view of a
    trace holds is that code's to say, and one another code made would
    be read as if this one had made it
  - every file it was made of is as it was (see made_of_files): its
    transcript and those of its subagents, the launcher's copies of each
    and of those of the subagents a session removed. The maker tells
    them by their stamps whole, as the host has them, which no session
    can put back (see view_stamps). The dashboard has them through a
    mount, which another system's file sharing gives inodes and times
    of its own: it tells them by their lengths and when they were
    written, and the transcripts, which a session writes and can put
    the times of back, by what they hold (see view_held)
  - every session that ran in its time was over as it was made, see
    SessionTrace.settled: what the launcher records of a session that
    runs is copied out as it ends.
  - what its trace read of the launcher's records is as it was, see
    NotedRecords: the launcher lets go of the oldest of them, and a
    trace made again then has none of what went (see looked.py of
    report/records). Its figures are of its transcripts alone, and given
    whatever the records hold now, see stored_figures.

Figures kept alone are the ones to give while they were made by the code
that reads them and every file they were made of is as it was, as of a
view: they are of its transcripts alone.

None is kept that the clock cut short (see TraceView.cut_by_time): the
maker runs at the lowest priority, as long as the machine is busy, and
the dashboard would give for good what a busier hour left out. Of one
not kept as a session of its time still ran, the maker notes as much,
and does not make it again while that holds (see still_unsettled). Nor
one whose making failed, while its files are as they were (see
failed_before)."""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import math
import os
import tempfile
import unicodedata
from collections.abc import Collection, Iterator
from contextlib import closing, suppress
from pathlib import Path
from typing import NamedTuple

from ...budget import Spent
from ...files import NotRead, json_object, private_dir, read_plain, stamp_of
from ...projects import (
    TRANSCRIPT_SUFFIX,
    own_dir_name,
    own_transcript_dirs,
    subagent_files,
)
from ...recording.records import TracedSession, recorded_sessions
from ...recording.transcripts.copies import CopyTimes, copy_path, removed_subagents
from ...report.records.looked import RecordsLooked, lines_let_go
from ...report.records.recorded import Recorded, session_files
from ...report.transcripts.entries import read_digest
from ...report.unicode_known import alike
from ...settings import Host
from ..trace.views import (
    SAVING_PREFIX,
    SAVING_SUFFIX,
    TRACE_BYTES,
    TraceView,
    made_trace,
)
from .figures import FiguresMade, figures_made, figures_reading, light_figures

# What the file of a view ends with
VIEW_SUFFIX = ".sqlite"
# What the transcripts of a conversation hold at the least for its view
# to be kept, see worth_keeping. Measured on the 306 conversations of a
# project: every one whose view took more than a quarter of a second to
# make held more than this, 48 of them did, and the median took 12 ms
KEPT_FROM_BYTES = 5 << 20
# What the records of the sessions that ran in a conversation's time hold
# at the least for its view to be kept as well, see worth_keeping: their
# captures and the records of their processes, which its trace reads
# whole. Measured here, a capture is read at some 40 ms a MB and a record
# of processes at some 60 ms, so these take as long as the transcripts of
# KEPT_FROM_BYTES, about a quarter of a second
KEPT_FROM_RECORDED_BYTES = 4 << 20
# What a view kept notes of itself, see TraceView.noted: the code that
# made it, the stamps of the files it was made of, what its transcripts
# held, and what its trace looked at of the launcher's records (see
# NotedRecords)
MADE_BY = "made_by"
MADE_OF = "made_of"
HELD = "held"
RECORDS = "records"
# And the figures of its trace as its lists say them, see stored_figures
LISTED = "listed"
# The package (two up from here), and the modules whose code makes and
# reads a view, by their names in it: with what they import of it, see
# made_by
PACKAGE = Path(__file__).resolve().parents[2]
VIEW_MODULES = (("dashboard", "trace", "views"), ("dashboard", "data", "stored"))
# Of a time a stamp keeps, as many as are in a second: what another
# system's file sharing keeps of it for certain
STAMP_PER_SECOND = 1000
# What the maker notes of a conversation whose view it made and did not
# keep, as a session of its time still ran (see note_unsettled): next to
# where its view would be, ending so. What it notes besides the code and
# the stamps of the files, and the most of a note that is read: the
# stamps of a conversation of a thousand subagents take a fifth of it
UNSETTLED_SUFFIX = ".unsettled"
SPAN = "span"
MOST_NOTED = 1 << 20
# What the maker notes of a conversation whose view it failed to make (see
# note_failed), next to where its view would be, ending so
FAILED_SUFFIX = ".failed"
# Where the maker keeps the figures alone of a conversation whose view is
# not kept (see store_figures), next to where its view would be, ending so
FIGURES_SUFFIX = ".figures"
# What SQLite keeps beside a database as it writes it, named after it with
# one of these: its journal, and the log and memory of one written ahead
SQLITE_BESIDE = ("-journal", "-wal", "-shm")
# The most of the transcripts of a conversation that is read for what
# they hold (see view_held), as much as the dashboard reads of them for
# a trace (see TRACE_BYTES of views.py): the view of one that holds more
# is not kept, giving it would have the dashboard read all of that
MOST_DIGESTED = TRACE_BYTES

# Of each file, its name below its place, then its stamp as stat_stamp
# has it, none where it is not there: [name, device, inode, length,
# written, changed], the times in nanoseconds. How many values that is
STAMPED = 6

type Stamps = list[list[str | int]]


def view_file(host: Host, transcript: Path) -> Path:
    """Where the view of a conversation is kept: by the names of the
    directory of its transcript and of its file, as its copy is (see
    copy_path of copies.py), its suffix VIEW_SUFFIX."""
    name = transcript.name.removesuffix(TRANSCRIPT_SUFFIX) + VIEW_SUFFIX
    return Path(host.state.views_dir, own_dir_name(host, transcript.parent.name), name)


def _size(path: Path) -> int | None:
    """The length of a file, none for one that is not there. Not
    through a link."""
    try:
        return os.stat(path, follow_symlinks=False).st_size
    except OSError:
        return None


def transcripts_bytes(host: Host, transcript: Path) -> int:
    """What the transcripts of a conversation hold, as its trace reads
    them: its own and those of its subagents, or the launcher's copy of
    one that is gone, and the copies of those of its subagents a session
    removed."""
    total = 0
    for path in (transcript, *subagent_files(transcript)):
        size = _size(path)
        total += size if size is not None else _size(copy_path(host, path)) or 0
    for path in removed_subagents(host, transcript):
        total += _size(copy_path(host, path)) or 0
    return total


def worth_keeping(host: Host, transcript: Path, records: RecordsHeld) -> bool:
    """Whether the view of a conversation is worth keeping: whether it is
    long to make (see long_to_make), and digestible."""
    return digestible(host, transcript) and long_to_make(host, transcript, records)


def digestible(host: Host, transcript: Path) -> bool:
    """Whether the transcripts of a conversation hold no more than
    MOST_DIGESTED, as the dashboard reads them to tell what is kept of it
    is the one to give (see view_held): what holds more is not kept."""
    transcripts, _ = made_of_files(host, transcript)
    return sum(_size(path) or 0 for path in transcripts) <= MOST_DIGESTED


def long_to_make(host: Host, transcript: Path, records: RecordsHeld) -> bool:
    """Whether the view of a conversation is long to make: whether its
    transcripts hold KEPT_FROM_BYTES, or the records of the sessions that
    ran in its time KEPT_FROM_RECORDED_BYTES (see RecordsHeld). What its
    making takes follows how many events it has, which only its reading
    tells, and their length goes with that: a look at its files tells it,
    where making the view of a short one to find out would cost what
    keeping it saves."""
    return (
        transcripts_bytes(host, transcript) >= KEPT_FROM_BYTES
        or records.of(transcript) >= KEPT_FROM_RECORDED_BYTES
    )


class RecordsHeld:
    """What the records of a project's sessions hold, by when each ran:
    its captures and the record of its processes. Of the conversations
    of a pass of the maker, or of the one the dashboard lists the records
    of: the record of the sessions is read once, as this is made, the
    copies of each directory of transcripts listed once (see CopyTimes),
    and the files of a session looked at once, as it is first of a
    conversation's time."""

    def __init__(self, host: Host) -> None:
        self._host = host
        self._copies = CopyTimes(host)
        self._sessions = recorded_sessions(host, 0.0, math.inf)
        # What the files of each session hold, by its place among them
        self._held: dict[int, int] = {}

    def of(self, transcript: Path) -> int:
        """What the records of the sessions that ran in the time of a
        conversation hold: from when to when the launcher copied its
        transcripts, as its trace looks for them (see _when_ran of
        session_trace.py), by the launcher's clock. None of one it copied
        none of, which ran outside the sandbox."""
        if not self._sessions:
            return 0
        transcripts, _ = made_of_files(self._host, transcript)
        removed = removed_subagents(self._host, transcript)
        times = [
            when
            for path in (*transcripts, *removed)
            for when in self._copies.copied(path) or ()
        ]
        if not times:
            return 0
        first, last = min(times), max(times)
        return sum(
            self._held_by(at)
            for at, session in enumerate(self._sessions)
            if session.start <= last and session.until >= first
        )

    def _held_by(self, at: int) -> int:
        """What the files of the session at a place hold, see
        _recorded_bytes."""
        held = self._held.get(at)
        if held is None:
            held = self._held[at] = _recorded_bytes(self._host, self._sessions[at])
        return held


def _recorded_bytes(host: Host, session: TracedSession) -> int:
    """What is kept of a session that a trace reads whole, see
    session_files: of the files that are there."""
    return sum(_size(file) or 0 for file in session_files(host, session))


def made_of_files(host: Host, transcript: Path) -> tuple[list[Path], list[Path]]:
    """The files the trace of a conversation is made of, as traced_session
    of session_trace.py reads them: its transcripts, its own and those of
    its subagents, which a session writes, and the launcher's copies of
    each and of those of its subagents a session removed."""
    transcripts = [transcript, *subagent_files(transcript)]
    removed = removed_subagents(host, transcript)
    return transcripts, [copy_path(host, path) for path in (*transcripts, *removed)]


def _stamped(path: Path, top: Path) -> list[str | int]:
    """The stamp of a file (see Stamps), by its name below top. Not
    through a link."""
    return [path.relative_to(top).as_posix(), *(stamp_of(path) or ())]


def view_stamps(host: Host, transcript: Path) -> Stamps:
    """The stamps of the files the view of a conversation is made of (see
    made_of_files), as values a view keeps: the transcripts by their
    names below the directory of the conversation's own, the copies
    below that of the copies."""
    transcripts, copies = made_of_files(host, transcript)
    copied = Path(host.state.transcript_copies_dir)
    return [
        *(_stamped(path, transcript.parent) for path in transcripts),
        *(_stamped(path, copied) for path in copies),
    ]


def _across(stamps: object) -> list[object] | None:
    """What of the stamps of files holds across systems (see the module):
    the name of each, its length and when it was written, to the
    millisecond (see STAMP_PER_SECOND). None for what are no stamps."""
    if not isinstance(stamps, list):
        return None
    found: list[object] = []
    for stamped in stamps:
        if not isinstance(stamped, list) or len(stamped) not in (1, STAMPED):
            return None
        if len(stamped) == 1:
            found.append(stamped)
            continue
        name, _, _, size, written, _ = stamped
        if not isinstance(written, int):
            return None
        found.append([name, size, written * STAMP_PER_SECOND // 1_000_000_000])
    return found


def view_held(transcripts: list[Path]) -> list[str] | None:
    """What the transcripts of a conversation hold, each by its digest
    (see read_digest), none where they hold more than MOST_DIGESTED to
    read."""
    left = MOST_DIGESTED
    held = []
    for path in transcripts:
        found = read_digest(path, left)
        if found is None:
            return None
        digest, read = found
        held.append(digest)
        left -= read
    return held


def _module_file(name: tuple[str, ...]) -> Path | None:
    """The file of a module of the package by its name in it, none for a
    name that is no module's: what was imported from one."""
    place = PACKAGE.joinpath(*name)
    for file in (place / "__init__.py", place.with_suffix(".py")):
        if file.is_file():
            return file
    return None


def _imports(node: ast.AST) -> Iterator[ast.Import | ast.ImportFrom]:
    """The import statements of a module's tree, within any other
    statement too: by its statements alone, an expression holds none."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Import | ast.ImportFrom):
            yield child
        elif isinstance(child, ast.stmt | ast.excepthandler | ast.match_case):
            yield from _imports(child)


def _imported(
    source: bytes, name: tuple[str, ...], package: bool
) -> Iterator[tuple[str, ...]]:
    """The names in the package of what a module of it imports, modules
    or what is in them, by the statements of its source: whether or not
    they run. package, whether the module is that of a package, which
    what it imports is named from."""
    within = name if package else name[:-1]
    for node in _imports(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = within[: len(within) - node.level + 1]
                found = (*base, *node.module.split(".")) if node.module else base
            elif node.module and node.module.split(".")[0] == PACKAGE.name:
                found = tuple(node.module.split(".")[1:])
            else:
                continue
            yield found
            for alias in node.names:
                yield (*found, alias.name)
        else:
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == PACKAGE.name:
                    yield tuple(parts[1:])


def _made_from() -> dict[Path, bytes]:
    """The source of each module of the package the views are made and
    read by, see VIEW_MODULES, and of each they import, and each
    package any of them is in."""
    sources: dict[Path, bytes] = {}
    asked: list[tuple[str, ...]] = list(VIEW_MODULES)
    while asked:
        name = asked.pop()
        for length in range(len(name) + 1):
            part = name[:length]
            file = _module_file(part)
            if file is None or file in sources:
                continue
            sources[file] = file.read_bytes()
            asked += _imported(sources[file], part, file.name == "__init__.py")
    return sources


def _unicode() -> bytes:
    """The Unicode of the Python that makes or reads the views, as far as
    made_by tells it: none from that of the oldest the launcher runs on
    to the newest whose characters are known (see unicode_known.py),
    which read a text alike, else its version. The maker runs the
    launcher's Python, the dashboard its image's 3.15."""
    version = unicodedata.unidata_version
    return b"" if alike(version) else version.encode()


@functools.cache
def made_by() -> str:
    """What tells the code that makes and reads the views from another: a
    hash of the Unicode of the Python that runs it (see _unicode) and of
    the source of each module it is made of (see _made_from), by where
    each is in the package. Read once, as the first view is made or
    read: a module changed after that is not what the process runs, and
    a process that makes views reads it as it starts (see maker.py)."""
    digest = hashlib.sha256()
    unicode = _unicode()
    digest.update(len(unicode).to_bytes(8, "big") + unicode)
    sources = _made_from()
    for file in sorted(sources, key=lambda one: one.relative_to(PACKAGE).as_posix()):
        for part in (file.relative_to(PACKAGE).as_posix().encode(), sources[file]):
            digest.update(len(part).to_bytes(8, "big") + part)
    return digest.hexdigest()[:16]


def _names(noted: object) -> list[str] | None:
    """The names a list of what NotedRecords notes of each file or
    directory begins with, none for what is no such list, or names one
    by its absolute path, as none below the state directory is."""
    if not isinstance(noted, list):
        return None
    names = [
        each[0]
        for each in noted
        if isinstance(each, list)
        and each
        and isinstance(each[0], str)
        and not Path(each[0]).is_absolute()
    ]
    return names if len(names) == len(noted) else None


def _time(value: object) -> bool:
    """Whether a value read from JSON is a time."""
    return type(value) in (int, float)


class NotedRecords(NamedTuple):
    """What a view notes of what its trace looked at of the launcher's
    records (see RecordsLooked), as values it keeps: over what span of
    time, how far each record of Lines let go of what was noted then, the
    stamps of the files (see Stamps), and whether each directory is
    there, each by its name below the state directory. Of a trace that
    looked at none, no span and nothing else."""

    span: list[float] | None
    let_go: list[float | None]
    files: Stamps
    dirs: list[list[str | bool]]

    @classmethod
    def of(cls, host: Host, looked: RecordsLooked | None) -> NotedRecords:
        """What a view notes of what its trace looked at."""
        if looked is None:
            return cls(None, [], [], [])
        top = Path(host.state.top)
        return cls(
            list(looked.span),
            list(looked.let_go),
            [
                [path.relative_to(top).as_posix(), *(stamp or ())]
                for path, stamp in looked.files
            ],
            [[path.relative_to(top).as_posix(), there] for path, there in looked.dirs],
        )

    @classmethod
    def read(cls, noted: object) -> NotedRecords | None:
        """What a view noted, as _asdict gives it, none for anything else."""
        if not isinstance(noted, dict) or noted.keys() != set(cls._fields):
            return None
        span, let_go, files, dirs = (noted[name] for name in cls._fields)
        if span is None:
            valid = all(one == [] for one in (let_go, files, dirs))
        else:
            valid = (
                isinstance(span, list)
                and len(span) == 2
                and all(_time(when) for when in span)
                and isinstance(let_go, list)
                and all(one is None or _time(one) for one in let_go)
                and _names(files) is not None
                and _across(files) is not None
                and _names(dirs) is not None
                and all(len(one) == 2 and isinstance(one[1], bool) for one in dirs)
            )
        return cls(span, let_go, files, dirs) if valid else None

    def holds(self, host: Host, whole: bool = False) -> bool:
        """Whether what the trace looked at of the launcher's records is
        as noted: no record of Lines let go of more of its time, and its
        files and directories are as they were, the files by their stamps
        whole as the maker tells them (whole), else by what of them holds
        across systems, as the dashboard does (see _across)."""
        if self.span is None:
            return True
        top = Path(host.state.top)
        start, end = self.span
        now = NotedRecords.of(
            host,
            RecordsLooked.taken(
                (start, end),
                lines_let_go(host),
                (top / str(name) for name, *_ in self.files),
                (top / str(name) for name, _ in self.dirs),
            ),
        )
        if whole:
            return now == self
        files = _across(now.files) == _across(self.files)
        return files and now._replace(files=[]) == self._replace(files=[])


def stored_view(host: Host, transcript: Path) -> TraceView | None:
    """The view kept of the conversation of a transcript, while it is the
    one to give, see the module: as the dashboard tells it, through a
    mount. None without one."""
    return _stored(host, transcript, records=True)


def stored_figures(host: Host, transcript: Path) -> FiguresMade | None:
    """The figures kept of the conversation of a transcript, as its lists
    say them (see FiguresMade), while they are the ones to give: those
    kept alone (see store_figures), or those the view kept of it notes
    (see stored_view), of the same transcripts, read within the same
    bound of bytes, as the dashboard would read them for those. Whatever
    the records its trace looked at hold now, the figures are of its
    transcripts alone. None without either, and of a view whose trace
    could not be made."""
    alone = _figures_alone(host, transcript)
    if alone is not None:
        return alone
    view = _stored(host, transcript, records=False)
    if view is None:
        return None
    with closing(view):
        return FiguresMade.read(view.noted(LISTED))


def _figures_alone(host: Host, transcript: Path) -> FiguresMade | None:
    """The figures kept alone of the conversation of a transcript (see
    store_figures) while they are the ones to give, as the dashboard
    tells it of a view (see _given): made by this code, of files that are
    as they were by what of their stamps holds across systems, and of
    transcripts that hold what they held. None without."""
    noted = _noted(figures_file(host, transcript))
    if noted is None:
        return None
    made_of = _across(noted.get(MADE_OF))
    if made_of is None or made_of != _across(view_stamps(host, transcript)):
        return None
    transcripts, _ = made_of_files(host, transcript)
    held = noted.get(HELD)
    if held is None or held != view_held(transcripts):
        return None
    return FiguresMade.read(noted.get(LISTED))


def _stored(host: Host, transcript: Path, records: bool) -> TraceView | None:
    """The view kept of the conversation of a transcript while it is the
    one to give, see stored_view: whatever the records its trace looked
    at hold now, unless records. None without one."""
    view = TraceView.opened(view_file(host, transcript), transcript)
    if view is None:
        return None
    if _given(host, transcript, view, records):
        return view
    view.close()
    return None


def _given(host: Host, transcript: Path, view: TraceView, records: bool) -> bool:
    """Whether a view kept of the conversation of a transcript is the one
    to give, see _stored."""
    if view.noted(MADE_BY) != made_by() or not view.settled:
        return False
    made_of = _across(view.noted(MADE_OF))
    if made_of is None or made_of != _across(view_stamps(host, transcript)):
        return False
    if records:
        noted = NotedRecords.read(view.noted(RECORDS))
        if noted is None or not noted.holds(host):
            return False
    # Read last, the stamps tell most changes at the cost of a look
    transcripts, _ = made_of_files(host, transcript)
    held = view.noted(HELD)
    return held is not None and held == view_held(transcripts)


def kept_as_made(host: Host, transcript: Path) -> bool:
    """Whether the view kept of the conversation of a transcript is the
    one to give, as the maker tells it, which has the files as the host
    does: by their stamps whole, see view_stamps and NotedRecords.holds. A
    view it keeps is of a time every session of which was over (see
    store_view)."""
    view = TraceView.opened(view_file(host, transcript), transcript)
    if view is None:
        return False
    with closing(view):
        if view.noted(MADE_BY) != made_by():
            return False
        if view.noted(MADE_OF) != view_stamps(host, transcript):
            return False
        records = NotedRecords.read(view.noted(RECORDS))
        return records is not None and records.holds(host, whole=True)


def unsettled_file(host: Host, transcript: Path) -> Path:
    """Where the maker notes that the view of a conversation was made and
    not kept, see note_unsettled."""
    return view_file(host, transcript).with_suffix(UNSETTLED_SUFFIX)


def _written_whole(file: Path, data: bytes) -> None:
    """Write a file in the place of the one there, whole under another
    name in the same directory first, as a view is saved (see
    TraceView.save): what a maker killed meanwhile leaves is pruned with
    the views, see pruned_views."""
    handle, making = tempfile.mkstemp(
        prefix=SAVING_PREFIX, suffix=SAVING_SUFFIX, dir=file.parent
    )
    try:
        with os.fdopen(handle, "wb") as written:
            written.write(data)
        os.replace(making, file)
    except BaseException:
        with suppress(OSError):
            os.unlink(making)
        raise


def note_unsettled(
    host: Host, transcript: Path, made_of: Stamps, span: tuple[float, float]
) -> None:
    """Note that the view of a conversation was made and not kept, as a
    session that ran in its time still ran: by this code, of the files
    as their stamps were (see view_stamps), its records looked through
    over that span of time. None past MOST_NOTED, made again each time."""
    noted = json.dumps({MADE_BY: made_by(), MADE_OF: made_of, SPAN: list(span)})
    if len(noted) <= MOST_NOTED:
        _written_whole(unsettled_file(host, transcript), noted.encode())


def _noted(file: Path) -> dict | None:
    """What the maker noted of a view it did not keep (see note_unsettled
    and note_failed), or of the figures it kept alone (see
    store_figures), none for no note or one of other code."""
    read = read_plain(file, MOST_NOTED)
    noted = None if isinstance(read, NotRead) else json_object(read)
    if noted is None or noted.get(MADE_BY) != made_by():
        return None
    return noted


def still_unsettled(host: Host, transcript: Path) -> bool:
    """Whether the view of a conversation that was made and not kept (see
    note_unsettled) would not be kept if it were made again: by the same
    code, of the files as they were, and a session that ran in its time
    still runs, as the records the trace reads say, see Recorded. It is
    not made again for nothing meanwhile, which can take minutes: a
    session can run for days, and one whose launcher was killed is over
    only once another takes the name of its container."""
    noted = _noted(unsettled_file(host, transcript))
    if noted is None:
        return False
    span = noted.get(SPAN)
    if not isinstance(span, list) or len(span) != 2:
        return False
    start, end = span
    if not all(_time(when) for when in (start, end)):
        return False
    if noted.get(MADE_OF) != view_stamps(host, transcript):
        return False
    return not Recorded.between(host, float(start), float(end)).settled


def failed_file(host: Host, transcript: Path) -> Path:
    """Where the maker notes that the making of the view of a conversation
    failed, see note_failed."""
    return view_file(host, transcript).with_suffix(FAILED_SUFFIX)


def note_failed(host: Host, transcript: Path, made_of: Stamps) -> None:
    """Note that the making of the view of a conversation failed, by this
    code, of the files as their stamps were before it (see view_stamps):
    what a session wrote fails the same making again, at every pass of
    every session's maker, and a making can take a minute. None past
    MOST_NOTED, nor where it cannot be written, a disk that is full among
    them: made again each time."""
    noted = json.dumps({MADE_BY: made_by(), MADE_OF: made_of})
    if len(noted) > MOST_NOTED:
        return
    file = failed_file(host, transcript)
    with suppress(OSError):
        private_dir(str(file.parent))
        _written_whole(file, noted.encode())


def failed_before(host: Host, transcript: Path) -> bool:
    """Whether the making of the view of a conversation failed (see
    note_failed) by the same code, of the files as they are: it is not
    made again until either changes."""
    noted = _noted(failed_file(host, transcript))
    return noted is not None and noted.get(MADE_OF) == view_stamps(host, transcript)


def store_view(host: Host, transcript: Path, seconds: float) -> bool:
    """Make the view of the conversation of a transcript, within so many
    seconds, and keep it in the place of the one kept, unless it is not
    to be given (see the module), noting the figures of its trace as its
    lists say them (see stored_figures), and what it looked at of the
    launcher's records (see NotedRecords). Whether it was kept. What it
    notes of its files is taken before it is made, and their stamps again
    after, as of the records: one written to or let go of meanwhile has
    it made again. One not kept as a session of its time still ran is
    noted so, see note_unsettled."""
    made_of = view_stamps(host, transcript)
    transcripts, _ = made_of_files(host, transcript)
    held = view_held(transcripts)
    if held is None:
        return False
    made = made_trace(host, transcript, seconds)
    view = made.view
    file = view_file(host, transcript)
    private_dir(str(file.parent))
    if not view.settled and view.span is not None:
        note_unsettled(host, transcript, made_of, view.span)
    if not view.settled or view.cut_by_time:
        return False
    records = NotedRecords.of(host, made.looked)
    if view_stamps(host, transcript) != made_of or not records.holds(host, whole=True):
        return False
    notes: dict[str, object] = {
        MADE_BY: made_by(),
        MADE_OF: made_of,
        HELD: held,
        RECORDS: records._asdict(),
    }
    if made.figures is not None:
        notes[LISTED] = figures_made(made.figures, made.cut).as_json()
    view.save(file, notes)
    for noted in (unsettled_file(host, transcript), failed_file(host, transcript)):
        with suppress(FileNotFoundError):
            os.unlink(noted)
    return True


def figures_file(host: Host, transcript: Path) -> Path:
    """Where the figures alone of a conversation are kept, see
    store_figures."""
    return view_file(host, transcript).with_suffix(FIGURES_SUFFIX)


def store_figures(host: Host, transcript: Path) -> bool:
    """Make the figures of the conversation of a transcript as the
    dashboard reads them (see light_figures), and keep them alone, as its
    lists say them (see stored_figures), in the place of those kept: of
    one whose view is not kept, a dashboard that starts lists them
    without reading its transcripts for their entries. Noted with the
    code that made them, the stamps of the files they were made of and
    what its transcripts hold (see view_held), taken before they are
    made, and the stamps again after: one written to meanwhile has them
    made again. Whether they were kept: not those the clock cut short
    (see the module), nor of transcripts past MOST_DIGESTED, nor past
    MOST_NOTED."""
    made_of = view_stamps(host, transcript)
    transcripts, _ = made_of_files(host, transcript)
    held = view_held(transcripts)
    if held is None:
        return False
    reading = figures_reading()
    figures = light_figures(host, transcript, reading)
    cut = bool(reading.cut or reading.left)
    if cut and reading.budget.spent is Spent.TIME:
        return False
    if view_stamps(host, transcript) != made_of:
        return False
    noted = json.dumps(
        {
            MADE_BY: made_by(),
            MADE_OF: made_of,
            HELD: held,
            LISTED: figures_made(figures, cut).as_json(),
        }
    )
    if len(noted) > MOST_NOTED:
        return False
    file = figures_file(host, transcript)
    private_dir(str(file.parent))
    _written_whole(file, noted.encode())
    return True


def figures_kept_as_made(host: Host, transcript: Path) -> bool:
    """Whether the figures kept alone of the conversation of a transcript
    are the ones to give, as the maker tells it, which has the files as
    the host does: by their stamps whole, see view_stamps."""
    noted = _noted(figures_file(host, transcript))
    return noted is not None and noted.get(MADE_OF) == view_stamps(host, transcript)


def _saving(name: str) -> bool:
    """Whether a file of the views is what a saving left (see TraceView.save
    and _written_whole), or what SQLite keeps beside the database it
    writes, by its name with SQLITE_BESIDE after."""
    return name.startswith(SAVING_PREFIX) and name.endswith(
        tuple(SAVING_SUFFIX + beside for beside in ("", *SQLITE_BESIDE))
    )


def pruned_views(
    host: Host, listed: Collection[Path], figured: Collection[Path]
) -> int:
    """Remove the views kept of a project's conversations and what was
    noted of those not kept (see note_unsettled and note_failed), but
    those of the transcripts listed, the latest worth keeping (see
    make_views of maker.py): of a conversation past the latest, gone, or
    no longer worth keeping (see worth_keeping), whose view may hold what
    the launcher let go of since. And the figures kept alone (see
    store_figures), but those of the transcripts figured, the latest
    others. And what a saving cut short left (see _saving), none of which
    is underway: by the lock of the project's makers, see maker.py. How
    many were removed."""
    kept = {view_file(host, path) for path in listed}
    kept |= {unsettled_file(host, path) for path in listed}
    kept |= {failed_file(host, path) for path in listed}
    kept |= {figures_file(host, path) for path in figured}
    places = {file.parent for file in kept}
    places |= {Path(host.state.views_dir, d.name) for d in own_transcript_dirs(host)}
    removed = 0
    for place in places:
        try:
            entries = list(os.scandir(place))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            saving = _saving(name)
            view = (
                name.endswith(
                    (VIEW_SUFFIX, UNSETTLED_SUFFIX, FAILED_SUFFIX, FIGURES_SUFFIX)
                )
                and Path(entry.path) not in kept
            )
            if (saving or view) and not entry.is_dir(follow_symlinks=False):
                with suppress(FileNotFoundError):
                    os.unlink(entry.path)
                    removed += 1
    return removed
