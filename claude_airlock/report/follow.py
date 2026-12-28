"""Watching sessions as they run (--trace --follow): the lines of --trace,
written as things happen and until interrupted.

Four records are read as they grow. The transcripts Claude Code keeps of
the project's sessions, every one that is written to, so a session started,
resumed or cleared while following is picked up, and those of the subagents
of each: one that is quiet for some minutes is let go of until it grows
again, for a follow of days to read what runs. The capture of each of the
project's running sessions, read out of its sidecar. For a filtered
session the egress proxy's log. And what the launcher notes of the use of
the SSH agent and the Docker socket (see doors.py). Not the record of the
processes, which stays in its sidecar until the session is over: of what
the watcher of the processes notes, what it says aloud, how the session
is doing (see health.py) and which process holds each connection and
each socket that waits for them (see procwatch/tables.py).

Three things differ from the trace of a session that is over. A tool call
is shown when it is issued and its result when that comes, as an event of
its own, the two having the same number, those of a subagent after the
number of the subagent (see Walk). Of a prompt or a reply only the
first line is shown, whoever follows is after what the session does, what
it says is on its own screen. And a connection is shown half a second
after it was made, with what is known of it by then: the process that
made it, what it asked a proxy for, the name its hello gives an address
that was not looked up. What comes later than that is on the line of what
became of it. A tunnel through the egress proxy is logged when it closes,
so the proxy's line shows then, at the time it began.

Some things are only said of a session that runs. A destination no
session of the project was noted to reach before is NEW, by the record
the digest of a session keeps (see digest.py): behind the egress filter
what a connection asked the proxy for, as it is made, or the proxy's log
where no capture is read. A connection that is still open says how much
it has carried each time that is 16 MB more, no more often than every
ten seconds. And what the sessions did on the network since it was last
asked is summed, for a chat to say after each turn (see Traffic of
tails.py, where each record has the tail that reads it).

Of what the latest transcript held before the following began, the last
few events are shown, and no more than its end is read for them (see
TranscriptTail.latest of tails.py): a transcript is the session's to make as long as
the disk.

The transcripts are followed by a TranscriptFollower (see
follow_transcripts.py), the other records by a NetworkFollower (see
follow_network.py), and a Follower puts what the two give together. What
reaches docker through a proxy that lets it list containers alone, as the
dashboard does, follows without reading into the sidecars: neither the
captures nor the proxy's log, which the trace of a session has once it is
over.

What is said in transcript.py of whom to trust holds here too: the transcript is
the session's own word, the capture and the proxy's log are the launcher's."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from ..errors import Fatal
from ..events import Event, flat, labelled
from ..settings import Host
from .follow_network import NetworkFollower
from .follow_transcripts import TranscriptFollower
from .layout import Layout, event_json
from .rounds import LOOK_EVERY, Round
from .session_trace import traced_secrets
from .stream import (
    EVERYTHING,
    Filter,
    Timeline,
    ordered,
    record_event,
    wants_record,
)
from .tails import (
    LAST_OF_HISTORY,
    Traffic,
)
from .trace_args import ALL, LIST, STATS, USAGE, picked_session, trace_options
from .transcripts.entries import name_clash, session_files, sessions_named
from .transcripts.transcript import Renewed, WalkOptions

# Seconds between two looks at what is followed
INTERVAL = 1.0
# The events from before the start that are shown, as tail -f would
HISTORY = 10


class Follower:
    """Follows the sessions of a project, or just the one of a transcript
    when only names it, and gives of what they do the events chosen: of
    their transcripts (see TranscriptFollower) and of the network (see
    NetworkFollower), together in the order they happened. With
    container, of the network and the doors only what the session in the
    container of that name does, as a chat wants of its own. With steps,
    what each step of the model used is told without verbose too. Without
    lines, the events are for their values alone, see WalkOptions.
    Without into_sidecars, docker is asked to list containers alone, see
    NetworkFollower."""

    def __init__(
        self,
        host: Host,
        verbose: bool,
        only: Path | None = None,
        chosen: Filter = EVERYTHING,
        container: str | None = None,
        steps: bool = False,
        lines: bool = True,
        into_sidecars: bool = True,
    ):
        self._chosen = chosen
        # The calls running, of the transcripts, and when each session
        # began, of the network
        self._timeline = Timeline()
        self._rounds = 0
        # Whether the launchers noted something at the last look
        self._noted = False
        # How the transcripts are walked. With events left out a result
        # may come without its call, so it names it. The files of secrets
        # are made once for every transcript followed, those of the
        # project alone: which directories a session has next to it is
        # not known when its transcript is first read. And so is what
        # comparing the sides of their Edits may take, all of them
        # together, renewed every while, see Renewed.
        walked = WalkOptions(
            verbose,
            live=True,
            name_results=bool(chosen),
            steps=steps,
            lines=lines,
            secrets=traced_secrets(host),
            budget=Renewed(),
        )
        # What is followed, in two parts that each are read on their own
        self.transcripts = TranscriptFollower(host, walked, only)
        self.network = NetworkFollower(
            host, verbose, self._timeline, container, into_sidecars
        )

    def title(self, path: Path) -> str:
        return self.transcripts.title(path)

    @property
    def agents(self) -> dict[str, str]:
        """What the events of each subagent are tied by, by its id, see
        TranscriptFollower.agents."""
        return self.transcripts.agents

    @property
    def agent_transcripts(self) -> dict[str, Path]:
        """The transcript of each subagent, by what its events are tied
        by, see TranscriptFollower.agent_transcripts."""
        return self.transcripts.agent_transcripts

    def follow_only(self, path: Path) -> None:
        """Follow the session of another transcript from here on, and no
        longer the one before, see TranscriptFollower.follow_only."""
        if self.transcripts.follow_only(path):
            # The calls of the one before are not running in this one
            self._timeline.let_go()

    def poll(self) -> Round:
        """What was done since the last look, of the transcripts first:
        what they gave at this look, and what the launchers noted at the
        one before, has the network read now, see NetworkFollower.paced."""
        found = Round()
        first = self._rounds == 0
        if self._rounds % LOOK_EVERY == 0:
            self.transcripts.look(found, first)
        self.transcripts.poll(found, first)
        self.network.paced(found, first, bool(found.events) or self._noted)
        before = len(found.events)
        self.network.poll_notes(found)
        self._noted = len(found.events) > before
        found.events = ordered(
            found.events, lambda shown: shown[1], self._timeline, self._chosen
        )
        if first:
            self._keep_latest(found)
        self._rounds += 1
        return found

    def traffic(self) -> Traffic:
        """What the followed sessions did on the network since this was
        last asked, see NetworkFollower.traffic."""
        return self.network.traffic()

    def _keep_latest(self, found: Round) -> None:
        """Of what happened before the following began, the last few, and
        a note of what that leaves out: the events before them, and what
        a transcript holds before the end that was looked at for them.
        The note says when they happened, for it is read away from them
        too, in the notes of a dashboard."""
        earlier = len(found.events) - HISTORY
        unread = f"what the transcript holds before {LAST_OF_HISTORY}"
        if earlier > 0:
            del found.events[:earlier]
            events, are = (
                ("1 event", "is") if earlier == 1 else (f"{earlier} events", "are")
            )
            said = (
                f"{events} from before following began {are} not shown,"
                f" only the last {HISTORY}"
            )
            if self.transcripts.cut:
                said += f", nor {unread}"
        elif self.transcripts.cut:
            said = f"{unread} is not shown"
        else:
            return
        found.notes.append(f"{said}, see claude-airlock --trace")


class Output:
    """Writes what is found, as the lines of --trace or as JSON Lines."""

    def __init__(self, follower: Follower, layout: Layout | None):
        self._follower = follower
        # None for JSON Lines
        self._layout = layout
        # The transcript of the event written last
        self._session: Path | None = None
        self._chosen = EVERYTHING

    def start(self, project_dir: str, chosen: Filter) -> None:
        """Say what is followed and what of it is shown, which a stream
        that is filtered must say: in JSON Lines in the record it starts
        with, as a trace does (see render_json). Not with --only unless
        it names the record, see wants_record: a stream that does not
        start with one was narrowed by it."""
        self._chosen = chosen
        about = labelled("following", f"{flat(project_dir)}, until interrupted")
        header = [about, *chosen.header()]
        self._say([*header, self._layout.columns] if self._layout else header)

    def write(self, found: Round) -> None:
        self._say(found.notes)
        lines: list[str] = []
        # The events since the last line about their session
        together: list[Event] = []
        for path, event in found.events:
            # By its id: a transcript Claude Code moved is the session's
            if path and (self._session is None or path.stem != self._session.stem):
                # Those of the session before, while it is still the one
                lines += self._shown(together)
                together = []
                self._session = path
                about = labelled(
                    "session", f"{flat(path.stem)}  {self._follower.title(path)}"
                )
                lines += self._layout.header([about]) if self._layout else []
            together.append(event)
        self._put(lines + self._shown(together))

    def _shown(self, events: list[Event]) -> list[str]:
        if self._layout:
            return [*self._layout.events(events)]
        # An event of the network is put with the session that wrote
        # last, as good a guess as the trace makes
        session = self._session.stem if self._session else ""
        return [event_json(session, event) for event in events]

    def _say(self, notes: list[str]) -> None:
        """Lines about the following itself and about the records it
        reads, in JSON Lines as an event of their own: among them is
        what says that a record is LATE, INCOMPLETE or STOPPED."""
        if self._layout:
            self._put(self._layout.header(notes))
        elif notes and wants_record(self._chosen):
            session = self._session.stem if self._session else ""
            self._put([event_json(session, record_event(time.time(), notes))])

    @staticmethod
    def _put(lines: Sequence[str]) -> None:
        if lines:
            sys.stdout.write("\n".join(lines) + "\n")
            sys.stdout.flush()


def follow(host: Host, args: list[str]) -> int:
    """Show what the sessions of this project do, as they do it and until
    interrupted. With the start of a session id only that session, with
    --json as JSON Lines, with --only and --failed the events they
    choose."""
    options, name, chosen, _ = trace_options(args, ("--follow", "--verbose", "--json"))
    if name in (LIST, ALL, STATS):
        raise Fatal(USAGE)
    as_json = "--json" in options
    only = _named(session_files(host), name) if name else None
    verbose = as_json or "--verbose" in options
    follower = Follower(host, verbose, only, chosen, lines=not as_json)
    layout = Layout.for_output(os.environ, cut=not verbose)
    output = Output(follower, None if as_json else layout)
    try:
        output.start(host.project_dir, chosen)
        while True:
            output.write(follower.poll())
            time.sleep(INTERVAL)
    except KeyboardInterrupt:
        # How following ends, or with the reader leaving, see cli.py
        return 0


def _named(files: list[Path], name: str) -> Path:
    """The one transcript whose session id starts with name, see
    picked_session, the latest of those of one session in two of the
    project's directories at once. A name that is the whole id of one
    and the start of another is refused saying which, as --trace says,
    see name_clash."""
    found = sessions_named(files, name)
    if found and all(path.stem == found[0].stem for path in found):
        return found[0]
    clash = name_clash(found, name)
    if clash:
        raise Fatal(clash)
    return picked_session(files, name)
