"""The launcher's maker of the views of the conversations of a project
(see stored.py): a process of its own, which each session starts with
the dashboard (see maker_start.py). It makes the view of each of the
project's latest conversations that has none to give, the latest first,
and the figures alone of each other one, then, once the session is
over, those of what it wrote, and ends. The dashboard gives a page those
rather than make them as the page waits.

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
from contextlib import suppress
from pathlib import Path
from typing import IO, NamedTuple

from ...files import locked
from ...report.session_trace import TRACE_SECONDS
from ...settings import Host
from ..data.conversations import conversation_files, opens
from ..data.stored import (
    RecordsHeld,
    digestible,
    failed_before,
    figures_kept_as_made,
    kept_as_made,
    made_by,
    note_failed,
    pruned_views,
    still_unsettled,
    store_figures,
    store_view,
    view_stamps,
    worth_keeping,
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


def _worth_making(host: Host, path: Path, records: RecordsHeld) -> bool:
    """Whether the view of a conversation may be kept: a page can open it
    (see opens of conversations.py, which bounds its name so that every
    name made of it fits), and it is worth keeping, see worth_keeping."""
    return opens(path.stem) and worth_keeping(host, path, records)


def _passed_over(host: Host, path: Path) -> bool:
    """Whether the view of a conversation worth making is not to be made:
    it is kept as made, it would not be kept for the same reason as the
    last time it was made (see still_unsettled), or its making failed of
    its files as they are, see failed_before."""
    return (
        kept_as_made(host, path)
        or still_unsettled(host, path)
        or failed_before(host, path)
    )


class Kept(NamedTuple):
    """What a pass of the maker kept: how many views, and how many
    conversations' figures alone."""

    views: int
    figures: int


def make_views(host: Host, stop: threading.Event | None = None) -> Kept:
    """Make the view of each of a project's latest conversations that is
    worth keeping and has none to give, the latest first (see
    conversation_files), and keep those that are to be kept (see
    store_view), then the figures alone of each other one a page can open
    whose transcripts the dashboard would digest (see store_figures),
    once those of the others are let go of (see pruned_views), of one no
    longer worth keeping among them. Stopped between two once stop is
    set. One that cannot be made is said to the log and passed over."""
    files, _ = conversation_files(host)
    records = RecordsHeld(host)
    worth = [path for path in files if _worth_making(host, path, records)]
    viewed = set(worth)
    figured = [
        path
        for path in files
        if path not in viewed and opens(path.stem) and digestible(host, path)
    ]
    pruned_views(host, worth, figured)
    views = _views_kept(host, worth, stop)
    return Kept(views, _figures_kept(host, figured, stop))


def _views_kept(host: Host, worth: list[Path], stop: threading.Event | None) -> int:
    """Make the views worth keeping, see make_views. How many were kept."""
    kept = 0
    for path in worth:
        if stop is not None and stop.is_set():
            break
        if _passed_over(host, path):
            continue
        made = _made(host, path)
        if made is None:
            _said_too_large("the view of {} was not made", path)
        kept += bool(made)
    return kept


def _figures_kept(host: Host, figured: list[Path], stop: threading.Event | None) -> int:
    """Make the figures alone of the conversations figured that have none
    to give, see make_views. How many were kept. One whose making failed
    is made again at the next pass: its reading is bounded as the
    dashboard's is, see figures_budget of figures.py."""
    kept = 0
    for path in figured:
        if stop is not None and stop.is_set():
            break
        if figures_kept_as_made(host, path):
            continue
        made: bool | None
        try:
            made = store_figures(host, path)
        except MemoryError:
            made = None
        except Exception:  # noqa: BLE001, what a transcript holds is the session's to write
            made = _said_not_made("the figures of {} were not made", path)
        if made is None:
            _said_too_large("the figures of {} were not made", path)
        kept += bool(made)
    return kept


def _said_too_large(said: str, path: Path) -> None:
    """Say to the log that what was being made of a conversation, said of
    its path, takes more memory than the maker may, once what its making
    held is let go of: what saying it takes could fail too until then."""
    with suppress(MemoryError):
        print(
            f"{time.ctime()}: {said.format(path)}, it takes more memory than"
            " the maker may",
            file=sys.stderr,
        )


def _made(host: Host, path: Path) -> bool | None:
    """Whether the view of a conversation was kept, see store_view. None
    for one whose making took more memory than the maker may, which is
    said once what the making held is let go of: what saying it takes
    could fail too until then. One that cannot be made otherwise is said
    to the log with why, and passed over. Either is noted then, of its
    files as they were before (see note_failed), and not made again
    until they change."""
    made_of = view_stamps(host, path)
    try:
        return store_view(host, path, MAKING_SECONDS)
    except MemoryError:
        failed = None
    except Exception:  # noqa: BLE001, what a transcript holds is the session's to write
        failed = _said_not_made("the view of {} was not made", path)
    with suppress(MemoryError):
        note_failed(host, path, made_of)
    return failed


def _said_not_made(said: str, path: Path) -> bool | None:
    """Say to the log that what was being made of a conversation, said of
    its path, was not made, and why: False, or None where saying it takes
    more memory than the maker may, see _made."""
    try:
        print(f"{time.ctime()}: {said.format(path)}", file=sys.stderr)
        traceback.print_exc()
    except MemoryError:
        return None
    return False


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
