"""The launcher's maker of the views of the conversations of a project
(see stored.py): a process of its own, which each session starts with
the dashboard (see maker_start.py). It makes the figures of each of the
project's latest conversations that has none to give, the latest first,
then the view of each long one, then, once the session is over, those
of what it wrote, and ends. The dashboard gives a page those rather
than make them as the page waits.

A process of its own, at the lowest priority (NICENESS): a long
conversation takes seconds of a CPU to make the view of, and the
launcher's own process runs line mode, which would wait on it. It is
started before the session is, which waits for it to have imported all
it runs, and read what tells that code from another (see made_by of
stored.py): a session that can write the launcher's checkout could
change it meanwhile, and what changed would run on the host (see
reaches_launcher of sandbox/check/build_files.py). It outlives the
launcher for as long as the last views take, in a session of its own,
out of the reach of a Ctrl-C at the terminal.

It is told the host on the first line it reads, and that the session is
over by the end of what it reads: the launcher closes what it writes to
it as the session is over, and whatever ends the launcher closes it too.
Makers of one project make views one at a time, under a lock of the
project's, and what went wrong goes to a log of the project's, both
next to the views.

It holds itself to MOST_MEMORY as it starts making them: a session
writes what it reads, and one making that would take more than that
fails that view alone.
"""

from __future__ import annotations

import json
import os
import resource
import sys
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import IO, NamedTuple

from ...files import locked
from ...report.session_trace import TRACE_SECONDS
from ...settings import Host
from ..data.conversations import conversation_files, opens
from ..data.stored import (
    MadeOf,
    RecordsHeld,
    Stamps,
    digestible,
    failed_before,
    figures_kept_as_made,
    kept_as_made,
    long_to_make,
    made_by,
    made_of_files,
    note_failed,
    pruned_views,
    still_unsettled,
    store_figures,
    store_view,
    view_stamps,
)
from .maker_start import HOST_FIELDS, LOCK_SUFFIX, OVER, READY, STARTED, project_file

# The priority the maker runs at, the lowest there is
NICENESS = 19
# Seconds a view may take to be made here, as long as --trace takes: no
# page waits for it
MAKING_SECONDS = TRACE_SECONDS
# Where the maker says it is ready, see _said_ready
STDOUT = 1
# The most address space the maker may take, set on itself before it
# makes any view (see _bounded): past it, what it asks for more fails, a
# MemoryError that fails the view being made alone (see make_views). As
# much as the dashboard may take in its container (DASHBOARD_MEMORY of
# sidecar.py), twice the 800 MB measured of the worst making within the
# trace budget, of a transcript of results of a few bytes that the
# budget cut short, where the largest conversation here takes 320 MB.
# Near it a making goes on slower before it fails, three to four times
# as slow here, as Python takes from malloc what its arenas cannot have.
# RLIMIT_AS, which Linux holds every mapping to, and gVisor too, which
# holds none to RLIMIT_DATA. macOS takes it and holds nothing to it (it
# names there the most kept resident, which is not enforced), nor to
# RLIMIT_DATA past what brk gives, which its allocator does not use:
# there the trace budget alone bounds a making.
MOST_MEMORY = 2 << 30


class Kept(NamedTuple):
    """What a pass of the maker kept: how many views, and of how many
    conversations the figures."""

    views: int
    figures: int


def make_views(host: Host, stop: threading.Event | None = None) -> Kept:
    """Make the figures of each of a project's latest conversations that
    have none to give, the latest first (see conversation_files), and
    keep them (see store_figures), then the view of each that is long to
    make (see long_to_make), and keep those that are to be kept (see
    store_view), once what was kept of the others is let go of (see
    pruned_views). The figures first: a dashboard that starts lists every
    conversation, and opens few. Of one a page cannot open (see opens of
    conversations.py, which bounds its name so that every name made of
    it fits), or whose transcripts hold more than the dashboard digests
    (see digestible), nothing. The files of each are listed once a pass,
    see made_of_files. Stopped between two once stop is set. One that
    cannot be made is said to the log and passed over."""
    files, _ = conversation_files(host)
    records = RecordsHeld(host)
    figured: dict[Path, MadeOf] = {}
    for path in files:
        if opens(path.stem):
            made_of = made_of_files(host, path)
            if digestible(made_of):
                figured[path] = made_of
    viewed = {
        path: made_of
        for path, made_of in figured.items()
        if long_to_make(made_of, records)
    }
    pruned_views(host, viewed, figured)
    figures = _kept(host, figured, stop, _figures_made)
    return Kept(_kept(host, viewed, stop, _view_made), figures)


def _kept(
    host: Host,
    listed: dict[Path, MadeOf],
    stop: threading.Event | None,
    made: Callable[[Host, Path, Stamps], bool],
) -> int:
    """Make what made makes of each conversation listed, in turn, until
    stop is set, see make_views: given the stamps of its files as they
    are then, see view_stamps. How many it kept."""
    kept = 0
    for path, made_of in listed.items():
        if stop is not None and stop.is_set():
            break
        kept += made(host, path, view_stamps(host, path, made_of))
    return kept


def _figures_made(host: Host, path: Path, stamps: Stamps) -> bool:
    """Whether the figures of a conversation were made and kept, see
    store_figures: none of those kept as made of its files as their
    stamps are. One whose making failed is made again at the next pass:
    its reading is bounded as the dashboard's is, see figures_budget of
    figures.py."""
    if figures_kept_as_made(host, path, stamps):
        return False
    said = "the figures of {} were not made"
    return bool(_tried(said, path, lambda: store_figures(host, path)))


def _passed_over(host: Host, path: Path, stamps: Stamps) -> bool:
    """Whether the view of a conversation is not to be made, of its files
    as their stamps are: it is kept as made, it would not be kept for the
    same reason as the last time it was made (see still_unsettled), or
    its making failed of those files, see failed_before."""
    return (
        kept_as_made(host, path, stamps)
        or still_unsettled(host, path, stamps)
        or failed_before(host, path, stamps)
    )


def _view_made(host: Host, path: Path, stamps: Stamps) -> bool:
    """Whether the view of a conversation was made and kept, see
    store_view: none of one passed over, see _passed_over. One whose
    making failed is noted, of its files as their stamps were before
    (see note_failed), and not made again until they change."""
    if _passed_over(host, path, stamps):
        return False
    said = "the view of {} was not made"
    made = _tried(said, path, lambda: store_view(host, path, MAKING_SECONDS))
    if made is None:
        with suppress(MemoryError):
            note_failed(host, path, stamps)
    return bool(made)


def _tried(said: str, path: Path, making: Callable[[], bool]) -> bool | None:
    """What a making of a conversation's figures or view gave, whether
    they were kept, see making. None where it failed, said to the log of
    its path (see said) with why, or, where that takes more memory than
    the maker may, that it does: once what the making held is let go of,
    saying it could fail too until then."""
    try:
        return making()
    except MemoryError:
        pass
    except Exception:  # noqa: BLE001, what a transcript holds is the session's to write
        if _said_why(said, path):
            return None
    with suppress(MemoryError):
        print(
            f"{time.ctime()}: {said.format(path)}, it takes more memory than"
            " the maker may",
            file=sys.stderr,
        )
    return None


def _said_why(said: str, path: Path) -> bool:
    """Say to the log that what was being made of a conversation, said of
    its path, was not made, and why. Whether it was: not where that takes
    more memory than the maker may, see _tried."""
    try:
        print(f"{time.ctime()}: {said.format(path)}", file=sys.stderr)
        traceback.print_exc()
    except MemoryError:
        return False
    return True


def _bounded(most: int) -> None:
    """Hold the maker to so much address space, see MOST_MEMORY, unless it
    is held to less already."""
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if soft != resource.RLIM_INFINITY and soft <= most:
        return
    if hard != resource.RLIM_INFINITY:
        most = min(most, hard)
    with suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (most, hard))


def _host_told(line: bytes) -> Host | None:
    """The host as the launcher tells it, none for what is not one."""
    try:
        told = json.loads(line)
    except ValueError:
        return None
    if not isinstance(told, dict) or not all(
        isinstance(told.get(name), str) for name in HOST_FIELDS
    ):
        return None
    return Host(*(told[name] for name in HOST_FIELDS))


def _read_to_end(stream: IO[bytes], over: threading.Event) -> None:
    """Read what the launcher writes until it closes it, then say the
    session is over."""
    with suppress(OSError):
        while stream.read(1 << 12):
            pass
    over.set()


def _passed(host: Host, stop: threading.Event | None, said: str) -> None:
    """One pass over the views of a project, under its lock, said to the
    log with how many were kept and how long it took."""
    began = time.monotonic()
    with locked(project_file(host, LOCK_SUFFIX)):
        kept = make_views(host, stop)
    took = time.monotonic() - began
    print(
        f"{time.ctime()}: {said}, {kept.views} views and the figures of"
        f" {kept.figures} conversations kept in {took:.1f} s",
        file=sys.stderr,
    )


def _said_ready() -> None:
    """Tell the launcher the maker is ready, see the module, on what it
    reads that from, which then leads nowhere: the launcher reads no more
    of it."""
    with suppress(OSError):
        os.write(STDOUT, READY)
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, STDOUT)
    os.close(nowhere)


def main() -> int:
    """The maker, see the module: the views of the project of the host
    it is told, as the session runs, then those of what it wrote once it
    is over. Its exit status."""
    host = _host_told(sys.stdin.buffer.readline())
    if host is None:
        print("the maker of the views was told no host", file=sys.stderr)
        return 2
    # Of the code as it is now, see the module, and said to be: what it
    # imports is, as it runs this
    made_by()
    _said_ready()
    with suppress(OSError):
        os.nice(NICENESS)
    over = threading.Event()
    reader = threading.Thread(
        target=_read_to_end, args=(sys.stdin.buffer, over), daemon=True
    )
    reader.start()
    _bounded(MOST_MEMORY)
    _passed(host, over, STARTED)
    over.wait()
    _passed(host, None, OVER)
    return 0
