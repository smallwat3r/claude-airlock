"""The sidecars of one session: containers the launcher runs next to it,
which hold what they record until the launcher copies it out and notes
where it is kept, for --trace to find. Each kind says what it is called,
which file it writes and where that goes, see capture.py and
processes.py."""

from __future__ import annotations

import dataclasses
import json
import math
import signal
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Self

from ..docker import (
    DROP_CAPABILITIES,
    NO_NEW_PRIVILEGES,
    SIDECAR_SEPARATOR,
    container_state,
    docker,
    docker_answer,
    docker_ok,
)
from ..files import json_object, private_dir, write_whole
from ..launcher import Launcher, session_alive
from ..notice import warn
from ..settings import Host
from .records import TracedSession, moment, record_traced_session

# The processes a sidecar can have at once, it runs one program
SIDECAR_PIDS = 16
# Of what a sidecar said, the last lines given with a word of what it did
# not record, see say
LAST_SAID = 5
# The status docker gives of a container whose program was ended by
# SIGKILL, 128 and its number: how the end of a session ends a sidecar in
# its process namespace, see ENDS_WITH_SESSION
KILLED = 128 + signal.SIGKILL
# What is said of a sidecar docker could not be asked about before it was
# stopped: whether it ran until then is not known
NOT_ASKED = "docker could not be asked how it ended"
# What the copy of a sidecar's file is named with until it is whole, after
# its name, see Sidecar.copy_out: no reader looks for it
COPYING = ".copying"
# What the note of a sidecar left for a later launcher to collect is named
# with, after its name and its start, next to its copies, see Sidecar.leave
LEFT = ".left"


class Unanswered(Exception):
    """Docker did not answer as what a sidecar recorded was copied out of
    it: a daemon that hangs, or is down for now, which may pass. See
    Sidecar.leave."""


@dataclass(frozen=True)
class Ending:
    """How a sidecar ended, as docker said before it was stopped, as the
    line of the record keeps it (see TracedSession): when it ended by
    itself before its session did and how, or that that is not known, and
    of one that ends with its session, when it did so. All empty for one
    that ran until it was stopped."""

    early: float | None = None
    how: str = ""
    with_session: float | None = None

    def told(self, line: TracedSession) -> TracedSession:
        """The line of the record, with how its sidecar ended."""
        return dataclasses.replace(
            line,
            ended_early=self.early,
            how_ended=self.how,
            ended_with_session=self.with_session,
        )


@dataclass(frozen=True)
class Left:
    """What the launcher of a sidecar it could not collect knew of it then
    (see Sidecar.leave), which docker cannot tell once it was stopped: how
    it ended, and when its session did, none where that was not known."""

    ending: Ending
    end: float | None

    def as_json(self) -> str:
        how = self.ending
        said = {"early": how.early, "how": how.how, "with_session": how.with_session}
        return json.dumps({**said, "end": self.end})

    @classmethod
    def read(cls, said: str) -> Left | None:
        """What as_json wrote, none for anything else."""
        about = json_object(said)
        if about is None or not isinstance(about.get("how", ""), str):
            return None
        ending = Ending(
            moment(about.get("early")),
            about.get("how", "")[:200],
            moment(about.get("with_session")),
        )
        return cls(ending, moment(about.get("end")))


@dataclass(frozen=True)
class Sidecar:
    """A sidecar of one session as its label tells of it: the project and
    the start of its session, and the launcher that started it. The label
    is the launcher's, a session cannot set its own."""

    # What the sidecar's name adds to its session's, after the separator
    # no session's name has (SIDECAR_SEPARATOR, see container_name), and
    # its label
    SUFFIX: ClassVar[str]
    LABEL: ClassVar[str]
    # What it records, as it is called when that was not kept, and the
    # file it is written to in the sidecar
    RECORD: ClassVar[str]
    FILE: ClassVar[str]
    # What the copies of that file are named with, and how many of them
    # are kept: the oldest go once there are more
    EXTENSION: ClassVar[str]
    KEPT: ClassVar[int]
    # The seconds it is given to stop, docker's own without
    STOP_SECONDS: ClassVar[int | None] = None
    # The memory it runs with, and the capabilities it is given, of none
    MEMORY: ClassVar[str]
    CAPABILITIES: ClassVar[tuple[str, ...]]
    # The processes it can have at once
    PIDS: ClassVar[int] = SIDECAR_PIDS
    # Whether it ends with its session, as one in the session's process
    # namespace does: killed with the rest of it when its first process
    # ends. One that does not (the capture's, which owns the network
    # namespace) runs until it is stopped, any end before that is its own
    ENDS_WITH_SESSION: ClassVar[bool] = False

    name: str
    project: str
    start: float
    launcher: Launcher

    @classmethod
    def name_for(cls, session: str) -> str:
        return session + SIDECAR_SEPARATOR + cls.SUFFIX

    @classmethod
    def session_of(cls, name: str) -> str:
        """The session a sidecar of this name belongs to."""
        return name[: -len(SIDECAR_SEPARATOR + cls.SUFFIX)]

    @classmethod
    def for_session(cls, session: str, project: str) -> Self:
        """The sidecar this launcher is about to start for a session."""
        return cls(cls.name_for(session), project, time.time(), Launcher.current())

    @property
    def session(self) -> str:
        return self.session_of(self.name)

    @property
    def label(self) -> str:
        about = {"project": self.project, "start": self.start}
        return json.dumps({**about, **self.launcher.as_fields()})

    @property
    def label_arg(self) -> str:
        return f"--label={self.LABEL}={self.label}"

    def run_args(self) -> list[str]:
        """The options of docker run every sidecar starts with: its name
        and label, as root with CAPABILITIES alone, never more, within its
        bounds."""
        return [
            f"--name={self.name}",
            self.label_arg,
            "--user=0:0",
            DROP_CAPABILITIES,
            *(f"--cap-add={capability}" for capability in self.CAPABILITIES),
            NO_NEW_PRIVILEGES,
            f"--memory={self.MEMORY}",
            f"--pids-limit={self.PIDS}",
        ]

    def last_said(self, lines: int | None = None) -> str:
        """What the sidecar wrote to its output and its errors, the last
        lines of it when told how many."""
        tail = [] if lines is None else [f"--tail={lines}"]
        said = docker(
            "logs", *tail, self.name, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        return said.stdout.strip()

    def say(self, message: str) -> None:
        """Say something of the sidecar, with the last lines it wrote to
        its output and its errors, each on a line of its own: of one that
        is gone, what docker said of that. Once its session is over, while
        that runs the terminal is the session's."""
        said = self.last_said(LAST_SAID).splitlines()
        warn(f"{message}:" if said else message, *said)

    @classmethod
    def from_label(cls, name: str, label: str) -> Self | None:
        """The sidecar of a name and a label, none for a container that
        is not one."""
        try:
            about = json_object(label) or {}
            project, start = str(about["project"]), float(about["start"])
            launcher = Launcher.from_fields(about)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return None
        ending = SIDECAR_SEPARATOR + cls.SUFFIX
        if not name.endswith(ending) or not math.isfinite(start):
            return None
        return cls(name, project, start, launcher)

    @classmethod
    def listed(cls, ended_too: bool = False) -> list[Self] | None:
        """The sidecars of this kind that are running, of every project,
        with those that have stopped when asked for. None when docker
        did not answer."""
        listed = docker_answer(
            "ps",
            *(["--all"] if ended_too else []),
            f"--filter=label={cls.LABEL}",
            f'--format={{{{.Names}}}}\t{{{{.Label "{cls.LABEL}"}}}}',
        )
        if listed is None:
            return None
        found = []
        for line in listed.splitlines():
            name, _, label = line.partition("\t")
            sidecar = cls.from_label(name, label)
            if sidecar:
                found.append(sidecar)
        return found

    @classmethod
    def running(cls, project_dir: str) -> list[tuple[str, float]] | None:
        """Those of the sessions of a project that are running now, as
        the name of each and when it started. None when docker did not
        say: that is not that none runs."""
        listed = cls.listed()
        if listed is None:
            return None
        return [
            (sidecar.name, sidecar.start)
            for sidecar in listed
            if sidecar.project == project_dir
        ]

    @classmethod
    def left_behind(cls) -> list[Self]:
        """The sidecars of sessions that ended without their launcher (a
        killed Emacs buffer, a closed terminal): still there, with what
        they recorded."""
        return [
            sidecar
            for sidecar in cls.listed(ended_too=True) or []
            if not session_alive(sidecar.launcher, sidecar.session)
        ]

    @classmethod
    def collect_left_behind(cls, host: Host) -> None:
        """Collect what sessions that ended without their launcher left
        behind: their sidecar is still there, with what it recorded."""
        for sidecar in cls.left_behind():
            sidecar.collect(host, left_behind=True)

    def directory(self, host: Host) -> str:
        """Where the launcher keeps what sidecars of this kind recorded."""
        raise NotImplementedError

    def noted(self, file: str, end: float) -> TracedSession:
        """The line of the record that says where what this sidecar
        recorded is kept, and which project and time it covers."""
        raise NotImplementedError

    def recorded(self, copied: Path) -> bool:
        """Whether a file copied out of the sidecar holds a record."""
        return True

    def pruned(self, directory: Path) -> None:
        """Called once the oldest copies have gone, for a kind that keeps
        more than one file of each."""

    def nothing_recorded(self, left_behind: bool = False) -> None:
        """Called when what was copied out of the sidecar holds no record,
        see recorded, while the sidecar is still there to say why.
        left_behind as for collect: said of a session that is not this
        launcher's."""

    def not_copied(self, host: Host, left_behind: bool) -> TracedSession | None:
        """Called when nothing could be copied out of the sidecar, while
        it is still there to say why: as when what was copied holds no
        record, but for a kind that tells the two apart. Gives the line to
        note of that, with how the sidecar ended added to it, none for
        none. left_behind as for collect."""
        self.nothing_recorded(left_behind)
        return None

    def ending(self) -> Ending:
        """How the sidecar ended, as docker says, asked before it is
        stopped: docker stop has it end, and docker rm takes how along.
        One that runs ran until then. One that ends with its session (see
        ENDS_WITH_SESSION) and was killed as its end kills it ended so,
        when docker says. Any other end is its own, before its session's:
        its status, or that it ran out of memory, and when, not before it
        started nor later than now, whatever docker says. When docker
        cannot be asked, or gives no time it ended, that is said, and
        whether it ran to the end is not known."""
        state = container_state(self.name)
        if state is None:
            return Ending(how=NOT_ASKED)
        if state.running:
            return Ending()
        if state.finished is None:
            return Ending(how=f"{state.how}, docker did not say when it ended")
        killed = state.status == KILLED and not state.out_of_memory
        if self.ENDS_WITH_SESSION and killed:
            return Ending(with_session=state.finished)
        early = min(max(state.finished, self.start), time.time())
        return Ending(early=early, how=state.how)

    def copy_out(self, directory: str) -> Path | None:
        """Copy the sidecar's file into a directory of the launcher's
        records, named after the sidecar and its start. Under another
        name first (COPYING), then given its own: a copy that fails part
        way is never one that was made, and removing what is left of it
        removes nothing else. None when there was nothing to copy.
        Raises OSError when the directory cannot be made, and Unanswered
        when docker did not answer: the copy failed, and docker could not
        say then whether the sidecar is there. A copy that failed while
        docker answers is made once more, one that failed for want of an
        answer (it did not end in its time) is made then."""
        target = Path(
            private_dir(directory), f"{self.name}-{int(self.start)}.{self.EXTENSION}"
        )
        copying = target.with_name(target.name + COPYING)
        if self._copied_to(copying):
            copying.replace(target)
            return target
        if not self._answered():
            raise Unanswered
        if self._copied_to(copying):
            copying.replace(target)
            return target
        return None

    def _copied_to(self, copying: Path) -> bool:
        """Copy the sidecar's file to a path, whether it could be: what is
        left of one that failed is removed."""
        if docker_ok("cp", f"{self.name}:{self.FILE}", str(copying)):
            return True
        copying.unlink(missing_ok=True)
        return False

    def _answered(self) -> bool:
        """Whether docker answers whether the sidecar is there, whichever
        way: a daemon that does not answer that does not answer a copy
        either."""
        listed = docker_answer(
            "ps", "--all", f"--filter=name={self.name}", "--format={{.Names}}"
        )
        return listed is not None

    def last_wrote(self, copied: Path) -> float:
        """When the sidecar last wrote to a file that was copied out of
        it: docker cp keeps the time of a file. Not before the sidecar
        started nor later than now, whatever the file says. Raises
        OSError for a file that is not there."""
        return min(max(copied.stat().st_mtime, self.start), time.time())

    def collect(self, host: Host, left_behind: bool = False) -> None:
        """Stop the sidecar, copy what it recorded to the host, note
        which project and time that covers for --trace to find it by, let
        go of the oldest copies and remove the sidecar. The time ends
        now, with the session. Not that of a sidecar that was left
        behind, which is collected when a launcher next runs, hours or a
        reboot later: its time ends when it last wrote, there is nothing
        of its session after that, but where its launcher noted when as
        it left it, see leave. Each line noted says how the sidecar
        ended, see ending: a sidecar that ended before its session reads
        as one that recorded all there was otherwise. One docker did not
        answer for as it was copied out is left, see leave."""
        left = self.left(host) if left_behind else None
        ending = left.ending if left else self.ending()
        patience = [] if self.STOP_SECONDS is None else [f"--time={self.STOP_SECONDS}"]
        docker_ok("stop", *patience, self.name)
        kept = True
        try:
            directory = self.directory(host)
            copied = self.copy_out(directory)
            if copied is None:
                lost = self.not_copied(host, left_behind)
                if lost is not None:
                    record_traced_session(host, ending.told(lost))
            elif self.recorded(copied):
                end = self._ended(copied, left_behind, left)
                line = self.noted(copied.name, end)
                record_traced_session(host, ending.told(line))
            else:
                copied.unlink(missing_ok=True)
                self.nothing_recorded(left_behind)
            keep_latest(Path(directory), f"*.{self.EXTENSION}", self.KEPT)
            self.pruned(Path(directory))
        except Unanswered:
            kept = False
            self.leave(host, left or Left(ending, None if left_behind else time.time()))
        except OSError as problem:
            # Said and passed over: this runs as a session ends, and what
            # is left to do then (the check of tamper.py) matters more
            warn(
                f"the {self.RECORD} was not kept: {problem}",
            )
        finally:
            if kept:
                self.remove()
                with suppress(OSError):
                    self._left_note(host).unlink()

    def _ended(self, copied: Path, left_behind: bool, left: Left | None) -> float:
        """When the session ended whose record was copied out: now, else
        when its launcher noted it did as it left the sidecar (see leave),
        else when the sidecar last wrote."""
        if not left_behind:
            return time.time()
        if left is not None and left.end is not None:
            return left.end
        return self.last_wrote(copied)

    def remove(self) -> None:
        docker_ok("rm", "--force", self.name)

    def leave(self, host: Host, left: Left) -> None:
        """Leave the sidecar for a later launcher to collect as one left
        behind (see collect_left_behind), docker not answering as what it
        recorded was copied out: removed, it would take that along. With
        a note of what this launcher knew of it, which docker cannot tell
        once it was stopped (see Left), unless an earlier launcher left
        one. No more of those notes are kept than of the copies, one of a
        sidecar removed by hand is collected by no launcher. Said, and
        that the note could not be written where it could not."""
        try:
            note = self._left_note(host)
            write_whole(str(note), left.as_json(), replace=False)
            keep_latest(note.parent, f"*{LEFT}", self.KEPT)
            unnoted = ""
        except OSError as problem:
            unnoted = f", and how it ended could not be noted: {problem}"
        warn(
            f"the {self.RECORD} of {self.session} was not copied out of its"
            f" sidecar, docker did not answer: {self.name} is left for the"
            f" next launch to collect{unnoted}"
        )

    def left(self, host: Host) -> Left | None:
        """What the launcher of the sidecar noted as it left it, see leave,
        none where it noted nothing that holds up."""
        try:
            said = self._left_note(host).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return Left.read(said)

    def _left_note(self, host: Host) -> Path:
        """Where the note of the sidecar left is, see leave: next to the
        copies of its kind, after its name and its start. Raises OSError
        when the directory cannot be made."""
        directory = private_dir(self.directory(host))
        return Path(directory, f"{self.name}-{int(self.start)}{LEFT}")


def keep_latest(directory: Path, pattern: str, kept: int) -> None:
    """Let go of the oldest files of a directory once there are more than
    kept. Launchers of other sessions do the same, a file that has gone
    in the meantime is passed over."""

    def written(file: Path) -> float:
        try:
            return file.stat().st_mtime
        except OSError:
            return 0.0

    files = sorted(directory.glob(pattern), key=written)
    for old in files[: max(len(files) - kept, 0)]:
        old.unlink(missing_ok=True)
