"""Reviewing what a session did: what it ran, where and why, what it wrote
and what it reached on the network, in the order it happened.

From the transcript Claude Code keeps of each session in ~/.claude/projects
(every prompt, reply, tool call and result), and from what the launcher
kept of the session's network use (see records.py, network.py and
capture.py). The reading of the transcript is in transcript.py, the
network's side of a trace in net_events.py and the two put together in
session_trace.py. This is the command, and how what it shows is shown.

The output is plain text, one event per line or lines. In a file or a pipe
each line starts with when, who and what, so any line grep finds says it
all. On a terminal an event says so once, on its first line, see Layout.
The header lines start with a #. With --json it is JSON Lines instead, an
object per event, for jq or a database.

The transcript is written from inside the sandbox, a session could rewrite
its own. The launcher copies it as it is written (see recording/transcripts), and
what the copy has that the transcript no longer does is shown as removed.
Nothing in a transcript is trusted here: control characters are dropped
before anything is printed. The network record, the record of processes
and that of the SSH agent and Docker socket are the launcher's own.

Which session is the latest is the launcher's word too: the first
transcript its copier saw written while the latest session ran, as noted
when it was over (see note_end of started.py), not the one written to
last, which a command left running in the session can choose. Of a
session that is not noted over, or by a launcher that noted none, it is
the one copied last, and the header says so, see _latest."""

from __future__ import annotations

import functools
import os
import pydoc
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path

from ..budget import Budget
from ..errors import Fatal
from ..events import flat, labelled
from ..projects import projects_dir
from ..recording.started import NotedStay, noted_stays
from ..recording.transcripts.copies import (
    copy_path,
    copy_rank,
    last_written,
    removed_transcripts,
)
from ..settings import Host
from .layout import Layout, event_json
from .session_list import session_rows
from .session_trace import session_events, trace_budget, traced_session
from .stats import session_stats
from .stats_shown import stats_json, stats_lines
from .stream import EVERYTHING, Filter, record_event, wants_record
from .trace_args import (
    ALL,
    LIST,
    STATS,
    TraceArgs,
    picked_session,
    trace_options,
)
from .transcripts.entries import SHORT_ID, name_clash, session_files, sessions_named


def _traced_files(host: Host) -> list[Path]:
    """The transcripts a trace can be of, the latest session first (see
    copy_rank): the project's, and those the launcher has a copy of
    that are no longer there, each by where it was. A session that
    removed its transcript is then still the session it was, with what
    the launcher copied of it."""
    removed = removed_transcripts(host)
    try:
        files = session_files(host)
    except Fatal:
        if not removed:
            raise
        files = []

    return sorted(
        [*files, *removed], key=functools.partial(copy_rank, host), reverse=True
    )


def render(
    path: Path,
    host: Host,
    verbose: bool,
    layout: Layout,
    budget: Budget,
    chosen: Filter = EVERYTHING,
    picked: list[str] | None = None,
) -> str:
    """The trace as text, within the budget (see trace_budget): the
    header, then every event that is chosen. With picked, the lines that
    say how the session was picked, after that which names it, see
    _latest."""
    header, events = session_events(path, host, verbose, budget, chosen)
    header = [*header[:1], *(picked or []), *header[1:]]
    lines = layout.header([*header, "", layout.columns])
    lines += layout.events(events)
    return "\n".join(lines) + "\n"


def render_json(
    path: Path,
    host: Host,
    budget: Budget,
    chosen: Filter = EVERYTHING,
    picked: list[str] | None = None,
) -> str:
    """The trace as JSON Lines, an object per event, nothing shortened.
    Every line names its session, so the traces of several can go into one
    file or table. First what the text has above its events, see
    record_event, with how it was picked and within the budget as render
    has it."""
    header, events = session_events(
        path, host, verbose=True, budget=budget, chosen=chosen, lines=False
    )
    header = [*header[:1], *(picked or []), *header[1:]]
    when = events[0].when if events else time.time()
    told = [record_event(when, header), *events] if wants_record(chosen) else events
    return "".join(event_json(path.stem, event) + "\n" for event in told)


def _list_sessions(files: list[Path], host: Host, as_json: bool) -> str:
    """One line per session, see SessionRow, or one object."""
    rows = session_rows(files, host)
    return "".join((row.as_json() if as_json else row.line) + "\n" for row in rows)


def _every_trace(
    files: list[Path], host: Host, options: set[str], chosen: Filter
) -> Iterator[str]:
    """The trace of each session of the project, the earliest first: in
    the order the launcher copied them, which a session cannot set, see
    copy_rank. As JSON Lines, each starts with its record and every line
    names its session. As text, a blank line between two, each laid out
    on its own: at a terminal a day is said under its header, whatever
    the day the trace before it ended on. Each a trace of its own, within
    a budget of its own."""
    for at, path in enumerate(reversed(files)):
        if "--json" in options:
            yield render_json(path, host, trace_budget(), chosen)
            continue
        verbose = "--verbose" in options
        layout = Layout.for_output(os.environ, cut=not verbose)
        traced = render(path, host, verbose, layout, trace_budget(), chosen)
        yield ("\n" if at else "") + traced


def _show(text: str) -> None:
    """Through the pager on a terminal, as it is when piped. pydoc gives
    the pager a LESS of its own, which has less show colours."""
    if sys.stdout.isatty():
        pydoc.pager(text)
    else:
        sys.stdout.write(text)


def _show_each(parts: Iterable[str]) -> None:
    """Through the pager on a terminal, all at once. Piped, each part as
    it is made: the traces of every session together can be more than is
    worth holding."""
    if sys.stdout.isatty():
        _show("".join(parts))
        return
    for part in parts:
        sys.stdout.write(part)


def _show_list(files: list[Path], host: Host, given: TraceArgs) -> None:
    """The sessions, a line each, or with --json an object each."""
    _show(_list_sessions(files, host, "--json" in given.options))


def _show_all(files: list[Path], host: Host, given: TraceArgs) -> None:
    """The trace of every session, see _every_trace."""
    _show_each(_every_trace(files, host, given.options, given.chosen))


def _show_stats(files: list[Path], host: Host, given: TraceArgs) -> None:
    """The sessions summed up (see stats.py), from the trace of each with
    every event, each within a budget of its own: as the lines of a
    header, with --json as one object."""
    stats = session_stats(
        host.project_dir,
        files,
        given.since,
        lambda path: traced_session(path, host, True, trace_budget(), lines=False),
    )
    if "--json" in given.options:
        _show(stats_json(stats))
        return
    layout = Layout.for_output(os.environ)
    _show("\n".join(layout.header(stats_lines(stats))) + "\n")


# Of the other sessions a header names by their ids, as many
MOST_NAMED = 3
# What is shown of the sessions for each name --trace takes in the place
# of one, see trace_args.py
OF_EVERY_SESSION: dict[str, Callable[[list[Path], Host, TraceArgs], None]] = {
    LIST: _show_list,
    ALL: _show_all,
    STATS: _show_stats,
}


def trace(host: Host, args: list[str]) -> int:
    """Show what a session of this project did: the latest one, or the one
    whose id starts with the given text, as text or with --json as JSON
    Lines, all of it or what --only and --failed choose. Or what is shown
    of every session by the name given instead, see OF_EVERY_SESSION,
    with --since of those last written since then."""
    given = trace_options(args, ("--verbose", "--json"))
    files = _traced_files(host)
    if given.since is not None:
        files = [path for path in files if last_written(host, path) >= given.since]
    of_every = OF_EVERY_SESSION.get(given.name or "")
    if of_every is not None:
        of_every(files, host, given)
        return 0
    if given.name:
        path, picked = _named(files, given.name)
    else:
        path, picked = _latest(host, files)
    budget = trace_budget()
    if "--json" in given.options:
        _show(render_json(path, host, budget, given.chosen, picked))
    else:
        verbose = "--verbose" in given.options
        layout = Layout.for_output(os.environ, cut=not verbose)
        _show(render(path, host, verbose, layout, budget, given.chosen, picked))
    return 0


def _named(files: list[Path], name: str) -> tuple[Path, list[str] | None]:
    """The one transcript whose session id starts with name, see
    sessions_named, and the line of the header that says it is in more
    than one place where it is, none where it is not. A name that is the
    whole id of one and the start of another names neither, and they are
    said: a session can leave a transcript named as the start of
    another's id, which is what the list and the digest name a session
    by. Of one in two of the project's directories at once, its own and
    a worktree's, the one copied last."""
    found = sessions_named(files, name)
    if len(found) > 1 and all(path.stem == name for path in found):
        said = (
            f"the one copied last of {len(found)} transcripts of this session"
            " in the project's directories at once, see --trace list"
        )
        return found[0], [labelled("picked", said)]
    clash = name_clash(found, name)
    if clash:
        raise Fatal(clash)
    return picked_session(files, name), None


def _latest(host: Host, files: list[Path]) -> tuple[Path, list[str]]:
    """The transcript of the latest session, the latest first of files
    (see _traced_files), and the lines of the header that say how it was
    picked, none where there is nothing to say. By the record of starts:
    the first transcript the launcher saw written while the latest
    session that wrote one ran (see note_end), but for the first of an
    earlier session that ran then too, which is that one's own. Of a
    session that is not noted over (it still runs, or its launcher was
    killed), and of one whose launcher noted none, the one copied last
    (see copy_rank), which a command left running in the session can
    choose, and the header says so. The same without a note, of a
    project whose sessions ran before the launcher noted them, or
    without it. The sessions noted over that kept none of their own are
    passed over, and said, see _none_kept."""
    top = projects_dir(host)
    # The latest of the same copy, a transcript in two of the project's
    # directories at once
    copied = {copy_path(host, path): path for path in reversed(files)}
    stays = noted_stays(host)
    # Those passed over that kept none, the latest first
    none_kept: list[NotedStay] = []
    for at in range(len(stays) - 1, -1, -1):
        stay = stays[at]
        if stay.over is None or stay.written is None:
            picked = labelled("picked", _copied_last(stay))
            return files[0], [*_none_kept(none_kept), picked]
        theirs = _first_of_others(host, stays[:at], stay)
        for named in stay.written:
            copy = copy_path(host, top / named)
            if copy in copied and copy not in theirs:
                return copied[copy], [
                    *_none_kept(none_kept),
                    *_picked_lines(host, stay, copy),
                ]
        if all(copy_path(host, top / named) in theirs for named in stay.written):
            none_kept.append(stay)
    if not copy_rank(host, files[0])[0]:
        # Of sessions run without the launcher, which copied none
        return files[0], _none_kept(none_kept)
    # The record of starts keeps the latest lines of every project
    said = (
        "the transcript the launcher copied last: no session noted in the"
        " record of starts names one that is here, and a command it ran"
        " could choose which that is, see --trace list"
    )
    return files[0], [*_none_kept(none_kept), labelled("picked", said)]


def _none_kept(stays: list[NotedStay]) -> list[str]:
    """The line of the header that says the sessions that ran after the
    one shown kept no transcript of their own the launcher saw written
    (see note_end), by the latest of them, none where none did: the trace
    of an earlier session would read as the latest otherwise. A --shell
    session keeps none, nor does one in which nothing was said, and
    neither does Claude Code moved (/cd, set_cwd of the SDK) before it
    wrote into the directory of another project, which is read-only in a
    session (see history.py): nothing the launcher has tells which."""
    if not stays:
        return []
    latest = stays[0]
    more = len(stays) - 1
    others = f" (and {more} before it)" if more else ""
    said = (
        f"not the latest session: the one in {flat(latest.container)} begun"
        f" {datetime.fromtimestamp(latest.start):%Y-%m-%d %H:%M}{others} kept NO"
        " TRANSCRIPT the launcher saw written, as a --shell session, one in which"
        " nothing was said, or Claude Code moved (/cd) before it wrote into the"
        " directory of another project, read-only in a session"
    )
    return [labelled("picked", said)]


def _copied_last(stay: NotedStay) -> str:
    """What the header says of a pick by the copy added to last, for a
    session that is not noted over or whose launcher noted not what it
    wrote."""
    container = flat(stay.container)
    why = (
        f"the session in {container} is not noted over, it runs or its"
        " launcher was killed"
        if stay.over is None
        else f"the launcher of the session in {container} noted not what it wrote"
    )
    return (
        f"the transcript the launcher copied last: {why}, and a command it"
        " runs can choose which that is, see --trace list"
    )


def _first_of_others(
    host: Host, earlier: list[NotedStay], stay: NotedStay
) -> set[Path]:
    """The copies of the transcripts the sessions that began before one
    and ran while it did saw written first: their own, which the
    launcher of the later one saw written too. One over in the moment
    the other began ran with it, as far as the record tells, its times
    are of a thousandth of a second."""
    top = projects_dir(host)
    return {
        copy_path(host, top / other.written[0])
        for other in earlier
        if other.written and (other.over is None or other.over >= stay.start)
    }


def _picked_lines(host: Host, stay: NotedStay, picked: Path) -> list[str]:
    """The line of the header that says which other transcripts were
    written while the session picked ran, none for one that is the only
    one: by their ids, a few of them, and how many in all."""
    top = projects_dir(host)
    others = [
        flat(Path(named).stem)[:SHORT_ID]
        for named in stay.written or ()
        if copy_path(host, top / named) != picked
    ]
    many = max(stay.many - 1, len(others))
    if not many:
        return []
    shown = ", ".join(others[:MOST_NAMED])
    more = f", and {many - len(others[:MOST_NAMED])} more" if many > MOST_NAMED else ""
    which = "the other" if many == 1 else "the others"
    return [
        labelled(
            "picked",
            f"the first of {many + 1} transcripts the launcher saw written while"
            f" the session in {flat(stay.container)} ran, {which}: {shown}"
            f"{more}, see --trace list",
        )
    ]
