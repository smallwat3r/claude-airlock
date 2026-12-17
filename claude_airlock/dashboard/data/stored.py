"""The views of the conversations as the launcher keeps them for the
dashboard (see views.py): a file of each in the state directory, made by
the maker each session starts (see maker.py), which the dashboard gives a
page rather than make it as the page waits (see stored_view). Of a long
conversation alone, or one whose sessions recorded much (see
long_to_make): a short one is made in less time than a page takes to be
drawn. And the figures of each conversation listed, as its lists say
them, in a file of their own (see store_figures): a dashboard that
starts lists every conversation, and reading a thousand of them for
their figures takes seconds.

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
    report/records).

Figures kept are the ones to give while they were made by the code that
reads them and every file they were made of is as it was, as of a view:
they are of its transcripts alone (see stored_figures).

Neither is kept that the clock cut short (see TraceView.cut_by_time):
the maker runs at the lowest priority, as long as the machine is busy,
and the dashboard would give for good what a busier hour left out. Of a
view not kept as a session of its time still ran, the maker notes as
much, and does not make it again while that holds (see
still_unsettled). Nor one whose making failed, while its files are as
they were (see failed_before).

What is kept is bounded on disk, of a project and of all of them: of a
project the latest conversations kept first, of all of them the projects
a session ran in lately (see MOST_STORED and pruned_views). It is kept of a
file once, by the latest of its names (see identities): a session gives
a transcript as many names as it likes at no cost of disk. The dashboard
makes what is not kept as a page asks for it, as it does of a short
conversation."""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import math
import os
import tempfile
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ...budget import Spent
from ...files import NotRead, file_id, json_object, private_dir, read_plain, stamp_of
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


@dataclass(frozen=True)
class StoreBound:
    """The most bytes what the maker keeps takes on disk, see
    pruned_views: of a project, its views, the figures of its
    conversations and what it noted of them, and of every project."""

    project: int
    every: int


# What the file of a view ends with
VIEW_SUFFIX = ".sqlite"
# What the transcripts of a conversation hold at the least for its view
# to be kept, see long_to_make. Measured on the 306 conversations of a
# project: every one whose view took more than a quarter of a second to
# make held more than this, 48 of them did, and the median took 12 ms
KEPT_FROM_BYTES = 5 << 20
# What the records of the sessions that ran in a conversation's time hold
# at the least for its view to be kept as well, see long_to_make: their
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
# What figures kept note besides the first three: themselves, as the
# lists say them, see stored_figures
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
# Where the maker keeps the figures of a conversation (see store_figures),
# next to where its view would be, ending so
FIGURES_SUFFIX = ".figures"
# What SQLite keeps beside a database as it writes it, named after it with
# one of these: its journal, and the log and memory of one written ahead
SQLITE_BESIDE = ("-journal", "-wal", "-shm")
# The most of the transcripts of a conversation that is read for what
# they hold (see view_held), as much as the dashboard reads of them for
# a trace (see TRACE_BYTES of views.py): the view of one that holds more
# is not kept, giving it would have the dashboard read all of that
MOST_DIGESTED = TRACE_BYTES
# The most what the maker keeps takes on disk, see StoreBound. Measured
# on nine long conversations here, a view takes 0.05 to 0.52 times what
# its transcripts hold, 0.3 of all of them: the project with the most
# has 59 long conversations of 1.3 GB, whose views would take some 400
# MB, 680 MB at the most. A project's is held to three times that, and
# all of them to four of those, the latest kept first: the dashboard
# makes the view of another as a page opens it, as it does of a short
# one. A session can write what makes views of three times its bytes,
# calls of Bash and their results: it fills its project's with 700 MB
# of transcripts of its own
MOST_STORED = StoreBound(project=2_000_000_000, every=8_000_000_000)
# What the names of what the maker keeps of a conversation end with: its
# view, what it noted of one not kept or whose making failed, and its
# figures
STORED_SUFFIXES = (VIEW_SUFFIX, UNSETTLED_SUFFIX, FAILED_SUFFIX, FIGURES_SUFFIX)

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


def transcripts_bytes(made_of: MadeOf) -> int:
    """What the transcripts of a conversation hold, by its files (see
    made_of_files), as its trace reads them: its own and those of its
    subagents, or the launcher's copy of one that is gone, and the copies
    of those of its subagents a session removed."""
    count = len(made_of.transcripts)
    copies = made_of.copies
    total = 0
    for path, copy in zip(made_of.transcripts, copies[:count], strict=True):
        size = _size(path)
        total += size if size is not None else _size(copy) or 0
    return total + sum(_size(copy) or 0 for copy in copies[count:])


def digestible(made_of: MadeOf) -> bool:
    """Whether the transcripts of a conversation, by its files (see
    made_of_files), hold no more than MOST_DIGESTED, as the dashboard
    reads them to tell what is kept of it is the one to give (see
    view_held): of one that holds more, nothing is kept."""
    return sum(_size(path) or 0 for path in made_of.transcripts) <= MOST_DIGESTED


def long_to_make(made_of: MadeOf, records: RecordsHeld) -> bool:
    """Whether the view of a conversation is long to make, by its files
    (see made_of_files): whether its transcripts hold KEPT_FROM_BYTES, or
    the records of the sessions that ran in its time
    KEPT_FROM_RECORDED_BYTES (see RecordsHeld). What its making takes
    follows how many events it has, which only its reading tells, and
    their length goes with that: a look at its files tells it, where
    making the view of a short one to find out would cost what keeping it
    saves."""
    return (
        transcripts_bytes(made_of) >= KEPT_FROM_BYTES
        or records.of(made_of) >= KEPT_FROM_RECORDED_BYTES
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

    def of(self, made_of: MadeOf) -> int:
        """What the records of the sessions that ran in the time of a
        conversation hold, by its files (see made_of_files): from when to
        when the launcher copied its transcripts, as its trace looks for
        them (see _when_ran of session_trace.py), by the launcher's clock.
        None of one it copied none of, which ran outside the sandbox."""
        if not self._sessions:
            return 0
        times = [
            when
            for path in (*made_of.transcripts, *made_of.removed)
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


class MadeOf(NamedTuple):
    """The files the trace of a conversation is made of, see
    made_of_files: its transcripts, its own and those of its subagents,
    which a session writes, those of its subagents a session removed, by
    where each was, and the launcher's copies of each of those, in that
    order."""

    transcripts: list[Path]
    removed: list[Path]
    copies: list[Path]


def made_of_files(host: Host, transcript: Path) -> MadeOf:
    """The files the trace of a conversation is made of, as traced_session
    of session_trace.py reads them, see MadeOf. Listed as they are now:
    a session adds the transcripts of its subagents as it runs."""
    transcripts = [transcript, *subagent_files(transcript)]
    removed = removed_subagents(host, transcript)
    copies = [copy_path(host, path) for path in (*transcripts, *removed)]
    return MadeOf(transcripts, removed, copies)


def identities(made_of: MadeOf) -> frozenset[tuple[int, int]]:
    """Which files the transcripts of a conversation are, by its files (see
    made_of_files): the device and inode of each that is there (see
    file_id of files.py), not through a link. A session gives a file as
    many names as it likes, in its directory of transcripts and in those
    of its subagents, at no cost of disk, each listed as a conversation or
    a subagent of its own. The launcher's copies are its own, one of each
    name."""
    found: set[tuple[int, int]] = set()
    for path in made_of.transcripts:
        with suppress(OSError):
            found.add(file_id(os.stat(path, follow_symlinks=False)))
    return frozenset(found)


def _stamped(path: Path, top: Path) -> list[str | int]:
    """The stamp of a file (see Stamps), by its name below top. Not
    through a link."""
    return [path.relative_to(top).as_posix(), *(stamp_of(path) or ())]


def view_stamps(host: Host, transcript: Path, made_of: MadeOf | None = None) -> Stamps:
    """The stamps of the files the view of a conversation is made of, as
    listed in made_of, else as they are now (see made_of_files), as
    values a view keeps: the transcripts by their names below the
    directory of the conversation's own, the copies below that of the
    copies."""
    if made_of is None:
        made_of = made_of_files(host, transcript)
    copied = Path(host.state.transcript_copies_dir)
    return [
        *(_stamped(path, transcript.parent) for path in made_of.transcripts),
        *(_stamped(path, copied) for path in made_of.copies),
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
    view = TraceView.opened(view_file(host, transcript), transcript)
    if view is None:
        return None
    records = NotedRecords.read(view.noted(RECORDS))
    if (
        view.settled
        and records is not None
        and records.holds(host)
        and _as_noted(host, transcript, view.noted)
    ):
        return view
    view.close()
    return None


def stored_figures(
    host: Host, transcript: Path, made_of: MadeOf | None = None
) -> FiguresMade | None:
    """The figures kept of the conversation of a transcript (see
    store_figures), as its lists say them (see FiguresMade), while they
    are the ones to give, see the module: as the dashboard tells it, of
    its files as listed in made_of, else as they are now. None
    without."""
    noted = _noted(figures_file(host, transcript))
    if noted is None or not _as_noted(host, transcript, noted.get, made_of):
        return None
    return FiguresMade.read(noted.get(LISTED))


def _as_noted(
    host: Host,
    transcript: Path,
    noted: Callable[[str], object],
    made_of: MadeOf | None = None,
) -> bool:
    """Whether what is kept of the conversation of a transcript is as
    noted, by what noted gives of each of its notes, as the dashboard
    tells it: made by this code, of files that are as they were by what
    of their stamps holds across systems, and of transcripts that hold
    what they held. Of its files as listed in made_of, else as they are
    now."""
    if noted(MADE_BY) != made_by():
        return False
    if made_of is None:
        made_of = made_of_files(host, transcript)
    stamps = _across(noted(MADE_OF))
    if stamps is None or stamps != _across(view_stamps(host, transcript, made_of)):
        return False
    # Read last, the stamps tell most changes at the cost of a look
    held = noted(HELD)
    return held is not None and held == view_held(made_of.transcripts)


def kept_as_made(host: Host, transcript: Path, stamps: Stamps | None = None) -> bool:
    """Whether the view kept of the conversation of a transcript is the
    one to give, as the maker tells it, which has the files as the host
    does: by their stamps whole, those given, else as they are now (see
    view_stamps), and NotedRecords.holds. A view it keeps is of a time
    every session of which was over (see store_view)."""
    view = TraceView.opened(view_file(host, transcript), transcript)
    if view is None:
        return False
    with closing(view):
        if view.noted(MADE_BY) != made_by():
            return False
        if stamps is None:
            stamps = view_stamps(host, transcript)
        if view.noted(MADE_OF) != stamps:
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


def _note(file: Path, noted: dict[str, object]) -> bool:
    """Note what the maker made of a conversation, or did not, by this
    code (see _noted), in the place of what was noted: none past
    MOST_NOTED. Whether it was noted."""
    said = json.dumps({MADE_BY: made_by(), **noted})
    if len(said) > MOST_NOTED:
        return False
    private_dir(str(file.parent))
    _written_whole(file, said.encode())
    return True


def _noted(file: Path) -> dict | None:
    """What the maker noted of a conversation (see _note), none for no
    note or one of other code."""
    read = read_plain(file, MOST_NOTED)
    noted = None if isinstance(read, NotRead) else json_object(read)
    if noted is None or noted.get(MADE_BY) != made_by():
        return None
    return noted


def _noted_of(
    host: Host, transcript: Path, file: Path, stamps: Stamps | None
) -> dict | None:
    """What the maker noted of the conversation of a transcript (see
    _noted), while it was of its files as they are, by their stamps
    whole as the host has them: those given, else taken now (see
    view_stamps). None otherwise."""
    noted = _noted(file)
    if noted is None:
        return None
    if stamps is None:
        stamps = view_stamps(host, transcript)
    return noted if noted.get(MADE_OF) == stamps else None


def note_unsettled(
    host: Host, transcript: Path, made_of: Stamps, span: tuple[float, float]
) -> None:
    """Note that the view of a conversation was made and not kept, as a
    session that ran in its time still ran: of the files as their stamps
    were (see view_stamps), its records looked through over that span of
    time. None past MOST_NOTED, made again each time."""
    _note(unsettled_file(host, transcript), {MADE_OF: made_of, SPAN: list(span)})


def still_unsettled(host: Host, transcript: Path, stamps: Stamps | None = None) -> bool:
    """Whether the view of a conversation that was made and not kept (see
    note_unsettled) would not be kept if it were made again: by the same
    code, of the files as they were, and a session that ran in its time
    still runs, as the records the trace reads say, see Recorded. It is
    not made again for nothing meanwhile, which can take minutes: a
    session can run for days, and one whose launcher was killed is over
    only once another takes the name of its container. Of the files by
    their stamps given, else taken now, see view_stamps."""
    noted = _noted_of(host, transcript, unsettled_file(host, transcript), stamps)
    if noted is None:
        return False
    span = noted.get(SPAN)
    if not isinstance(span, list) or len(span) != 2:
        return False
    start, end = span
    if not all(_time(when) for when in (start, end)):
        return False
    return not Recorded.between(host, float(start), float(end)).settled


def failed_file(host: Host, transcript: Path) -> Path:
    """Where the maker notes that the making of the view of a conversation
    failed, see note_failed."""
    return view_file(host, transcript).with_suffix(FAILED_SUFFIX)


def note_failed(host: Host, transcript: Path, made_of: Stamps) -> None:
    """Note that the making of the view of a conversation failed, of the
    files as their stamps were before it (see view_stamps): what a session
    wrote fails the same making again, at every pass of every session's
    maker, and a making can take a minute. None past MOST_NOTED, nor
    where it cannot be written, a disk that is full among them: made
    again each time."""
    with suppress(OSError):
        _note(failed_file(host, transcript), {MADE_OF: made_of})


def failed_before(host: Host, transcript: Path, stamps: Stamps | None = None) -> bool:
    """Whether the making of the view of a conversation failed (see
    note_failed) by the same code, of the files as they are, by their
    stamps given, else taken now (see view_stamps): it is not made again
    until either changes."""
    failed = failed_file(host, transcript)
    return _noted_of(host, transcript, failed, stamps) is not None


def _taken_before(host: Host, transcript: Path) -> tuple[Stamps, list[str]] | None:
    """What is noted of the files of a conversation with what is kept of
    it, taken before it is made: their stamps (see view_stamps), then
    what its transcripts hold (see view_held). None of transcripts past
    MOST_DIGESTED, of which nothing is kept."""
    files = made_of_files(host, transcript)
    made_of = view_stamps(host, transcript, files)
    held = view_held(files.transcripts)
    return None if held is None else (made_of, held)


def store_view(host: Host, transcript: Path, seconds: float) -> bool:
    """Make the view of the conversation of a transcript, within so many
    seconds, and keep it in the place of the one kept, unless it is not
    to be given (see the module), noting what it looked at of the
    launcher's records (see NotedRecords). Whether it was kept. What it
    notes of its files is taken before it is made (see _taken_before),
    and their stamps again after, as of the records: one written to or
    let go of meanwhile has it made again. One not kept as a session of
    its time still ran is noted so, see note_unsettled."""
    taken = _taken_before(host, transcript)
    if taken is None:
        return False
    made_of, held = taken
    made = made_trace(host, transcript, seconds)
    view = made.view
    if not view.settled and view.span is not None:
        note_unsettled(host, transcript, made_of, view.span)
    if not view.settled or view.cut_by_time:
        return False
    records = NotedRecords.of(host, made.looked)
    if view_stamps(host, transcript) != made_of or not records.holds(host, whole=True):
        return False
    file = view_file(host, transcript)
    private_dir(str(file.parent))
    view.save(
        file,
        {MADE_BY: made_by(), MADE_OF: made_of, HELD: held, RECORDS: records._asdict()},
    )
    for noted in (unsettled_file(host, transcript), failed_file(host, transcript)):
        with suppress(FileNotFoundError):
            os.unlink(noted)
    return True


def figures_file(host: Host, transcript: Path) -> Path:
    """Where the figures of a conversation are kept, see store_figures."""
    return view_file(host, transcript).with_suffix(FIGURES_SUFFIX)


def store_figures(host: Host, transcript: Path) -> bool:
    """Make the figures of the conversation of a transcript as the
    dashboard reads them (see light_figures), and keep them as its lists
    say them (see stored_figures), in the place of those kept: a
    dashboard that starts lists them without reading its transcripts for
    their entries. Noted as a view is (see _taken_before), and the stamps
    of its files again after: one written to meanwhile has them made
    again. Whether they were kept: not those the clock cut short (see the
    module), nor of transcripts past MOST_DIGESTED, nor past
    MOST_NOTED."""
    taken = _taken_before(host, transcript)
    if taken is None:
        return False
    made_of, held = taken
    reading = figures_reading()
    figures = light_figures(host, transcript, reading)
    cut = bool(reading.cut or reading.left)
    if cut and reading.budget.spent is Spent.TIME:
        return False
    if view_stamps(host, transcript) != made_of:
        return False
    listed = figures_made(figures, cut).as_json()
    noted = {MADE_OF: made_of, HELD: held, LISTED: listed}
    return _note(figures_file(host, transcript), noted)


def figures_kept_as_made(
    host: Host, transcript: Path, stamps: Stamps | None = None
) -> bool:
    """Whether the figures kept of the conversation of a transcript are
    the ones to give, as the maker tells it, which has the files as the
    host does: by their stamps whole, those given, else taken now (see
    view_stamps)."""
    figures = figures_file(host, transcript)
    return _noted_of(host, transcript, figures, stamps) is not None


def _saving(name: str) -> bool:
    """Whether a file of the views is what a saving left (see TraceView.save
    and _written_whole), or what SQLite keeps beside the database it
    writes, by its name with SQLITE_BESIDE after."""
    return name.startswith(SAVING_PREFIX) and name.endswith(
        tuple(SAVING_SUFFIX + beside for beside in ("", *SQLITE_BESIDE))
    )


def kept_files(host: Host, transcript: Path, viewed: bool) -> tuple[Path, ...]:
    """Where what the maker keeps of the conversation of a transcript is:
    its figures, and of one whose view it makes (viewed), that view and
    what it notes of one not kept or whose making failed."""
    figures = figures_file(host, transcript)
    if not viewed:
        return (figures,)
    made = (unsettled_file(host, transcript), failed_file(host, transcript))
    return (figures, view_file(host, transcript), *made)


class StoreRoom:
    """The room the store of a project leaves what the maker keeps of its
    conversations, see MOST_STORED: of each in turn, the latest first,
    while what is kept of those before it takes less than
    MOST_STORED.project. The one that reaches the bound is kept whole, so
    that the store passes it by one conversation at most: one past it
    would be made at each pass and let go of at the next. Of the
    conversations whose view is made, viewed."""

    def __init__(self, host: Host, viewed: Collection[Path]) -> None:
        self._host = host
        self._viewed = viewed
        # What is kept of the conversations taken so far
        self._held = 0

    @property
    def left(self) -> bool:
        """Whether the next conversation is kept."""
        return self._held < MOST_STORED.project

    def took(self, transcript: Path) -> tuple[Path, ...]:
        """Count what is kept of the conversation of a transcript as it is
        now, the next in turn, and where it is, see kept_files."""
        files = kept_files(self._host, transcript, transcript in self._viewed)
        self._held += sum(_size(file) or 0 for file in files)
        return files


class Pruned(NamedTuple):
    """What pruned_views let go of: of how many of the conversations listed
    nothing is kept past the room of their project's store (see
    StoreRoom), and of how many other projects all that their stores kept,
    for the room of all of them."""

    past: int
    elsewhere: int


def pruned_views(
    host: Host, viewed: Collection[Path], figured: Iterable[Path]
) -> Pruned:
    """Remove the views kept of a project's conversations and what was
    noted of those not kept (see note_unsettled and note_failed), but
    those of the conversations whose view is made (viewed), the latest
    long to make (see make_views of maker.py): of a conversation past the
    latest, gone, or no longer long to make (see long_to_make), whose
    view may hold what the launcher let go of since. And the figures kept
    (see store_figures), but those of the transcripts figured, the latest
    first, among which those viewed are. Of those, what the room of the
    project's store leaves, the latest kept first (see StoreRoom). And
    what a saving cut short left (see _saving), none of which is
    underway: by the lock of the project's makers, see maker.py. Then
    what other projects' stores keep, past the room of all (see
    _pruned_elsewhere). What was let go of, see Pruned."""
    room = StoreRoom(host, viewed)
    kept: set[Path] = set()
    places = {Path(host.state.views_dir, d.name) for d in own_transcript_dirs(host)}
    past = 0
    for path in figured:
        places.add(view_file(host, path).parent)
        if room.left:
            kept.update(room.took(path))
        else:
            past += 1
    for place in places:
        _pruned_in(place, kept)
        # Passed now, see _pruned_elsewhere
        with suppress(OSError):
            os.utime(place)
    return Pruned(past, _pruned_elsewhere(host, places))


def _pruned_in(place: Path, kept: Collection[Path]) -> None:
    """Remove what the maker keeps of conversations in a place of the
    store (see STORED_SUFFIXES), but what is kept, and what a saving cut
    short left there."""
    try:
        entries = list(os.scandir(place))
    except OSError:
        return
    for entry in entries:
        name = entry.name
        saving = _saving(name)
        stored = name.endswith(STORED_SUFFIXES) and Path(entry.path) not in kept
        if (saving or stored) and not entry.is_dir(follow_symlinks=False):
            with suppress(FileNotFoundError):
                os.unlink(entry.path)


class _Store(NamedTuple):
    """What the maker keeps of another project's conversations, in its
    place of the store: when a pass of its maker was last there, in
    nanoseconds (see pruned_views), what it takes, and its files."""

    passed: int
    size: int
    files: list[str]


def _stores_elsewhere(host: Host, places: Collection[Path]) -> list[_Store]:
    """The stores of the projects but that of the places given, not
    through a link: what the maker keeps in each (see STORED_SUFFIXES).
    Not what a saving left, which another project's maker may be
    writing."""
    try:
        tops = list(os.scandir(host.state.views_dir))
    except OSError:
        return []
    found: list[_Store] = []
    for top in tops:
        if not top.is_dir(follow_symlinks=False) or Path(top.path) in places:
            continue
        with suppress(OSError):
            found.append(_store_in(top))
    return found


def _store_in(top: os.DirEntry[str]) -> _Store:
    """What the maker keeps of a project's conversations in its place of
    the store, see _Store."""
    size = 0
    files: list[str] = []
    for entry in os.scandir(top.path):
        with suppress(OSError):
            if entry.name.endswith(STORED_SUFFIXES) and entry.is_file(
                follow_symlinks=False
            ):
                size += entry.stat(follow_symlinks=False).st_size
                files.append(entry.path)
    return _Store(top.stat(follow_symlinks=False).st_mtime_ns, size, files)


def _pruned_elsewhere(host: Host, places: Collection[Path]) -> int:
    """Remove all that the stores of other projects keep, but those of
    the places given, the store whose maker passed there least lately
    first, while they take more than the room of all leaves once the
    project of the places has the room of one (MOST_STORED.every less
    MOST_STORED.project): what a project no session ran in lately keeps
    goes first, whole, its views with what was noted of them, and is made
    again at its next pass. The one whose session runs has all the room
    it may take. Of how many projects."""
    stores = sorted(_stores_elsewhere(host, places))
    held = sum(store.size for store in stores)
    room = MOST_STORED.every - MOST_STORED.project
    pruned = 0
    for store in stores:
        if held <= room:
            break
        for file in store.files:
            with suppress(FileNotFoundError):
                os.unlink(file)
        held -= store.size
        pruned += 1
    return pruned
