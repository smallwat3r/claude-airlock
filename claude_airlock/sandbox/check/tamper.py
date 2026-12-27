"""Noticing what a session left behind that can run commands on the host,
or that Claude follows there: the check of a session, taken as it starts
and run once it is over, by this launcher or by the next one.

What is watched and how it is read is in fingerprint.py and build_files.py,
within the bounds of bounded.py, and what is said of a change in
tampered.py."""

from __future__ import annotations

import dataclasses
import enum
import json
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ...errors import Fatal
from ...files import file_id, private_dir, write_whole
from ...launcher import Launcher, session_alive
from ...notice import UserLeft, unheard, warn
from ...projects import memory_dirs
from ...settings import Host
from ...state import PENDING_CHECK
from ..mounts.history import own_names
from ..mounts.home import CONFIG, SHARED_AGENT_MEMORY
from .bounded import CHECK_SECONDS, NOT_ALL_LOOKED_AT, check_budget, entry_within
from .build_files import build_fingerprint, launcher_fingerprint
from .fingerprint import (
    HOME_RUN_FILES,
    agent_memory_dirs,
    host_exec_fingerprint,
    project_names,
)
from .git_config import home_git_configs
from .tampered import (
    LIST_SUFFIX,
    Whose,
    not_all_looked_at,
    planted_projects,
    report_build_changes,
    report_left_out,
    report_not_all_made,
    report_projects,
    report_tampering,
)

# How much is said of what stopped a check that could not be run
PROBLEM_WIDTH = 200
# What a pending check is named with between the name of its session and
# .json once it is set aside, followed by when: no session's name has it,
# see container_name of session.py
ASIDE = "."


def _texts(value: object) -> list[str]:
    """A list of a pending check as the texts it holds. Raises TypeError
    for what is no list."""
    if not isinstance(value, list):
        raise TypeError("not a list")
    return [str(text) for text in value]


def _fingerprint_of(value: object) -> dict[str, str]:
    """A fingerprint of a pending check. Raises TypeError for what is
    none."""
    if not isinstance(value, dict):
        raise TypeError("not a fingerprint")
    return {str(path): str(stamp) for path, stamp in value.items()}


class Checked(enum.Enum):
    """What came of the check of a session."""

    # It could not be run now: what the session left is not known yet
    NOT_RUN = enum.auto()
    RAN = enum.auto()
    # It ran, and its deadline cut a look of it: what that did not get to
    # is not known (see report_not_all_made), nor whether a file of the
    # launcher is new
    NOT_ALL_MADE = enum.auto()
    # It ran, and named files of the launcher itself that changed, which
    # start and sandbox the next session (see report_build_changes)
    LAUNCHER_CHANGED = enum.auto()


@dataclass(frozen=True)
class HostCheck:
    """What a session is checked against once it is over: the directories
    it could write, and how the files watched in them were as it started
    (see host_exec_fingerprint and build_fingerprint)."""

    watched: list[str]
    claude_dir: str
    memory: list[str]
    before: dict[str, str]
    # None in a check saved by a version that did not take it
    build: dict[str, str] | None
    # The config the sandboxed sessions share, empty in a check saved by
    # a version that did not watch it
    shared_config: str = ""
    # The names of what Claude Code kept for each project as the session
    # started (see project_names) and those that are the project's own.
    # Not looked at in a check saved by a version that did not take them.
    projects: list[str] | None = None
    own_projects: tuple[str, ...] = ()
    projects_taken: bool = False
    # The user's own git configs, none in a check saved by a version that
    # did not watch them
    git_configs: tuple[str, ...] = ()
    # The sessions whose start it goes back to for what both watch, by
    # their names, see since: those that ran next to this one, and those
    # that ended before it without a check that could be run
    next_to: tuple[str, ...] = ()
    ended_before: tuple[str, ...] = ()
    # The home whose dotfiles are watched, empty in a check saved by a
    # version that did not watch them
    home: str = ""

    @classmethod
    def take(
        cls,
        watched: list[str],
        claude_dir: str,
        memory: list[str],
        shared_config: str,
        own_projects: Sequence[str] = (),
        git_configs: Sequence[str] = (),
        home: str = "",
    ) -> HostCheck:
        """The check of a session about to start, its fingerprints within
        one budget of work, see check_budget, of the launcher's own files
        first, see launcher_fingerprint."""
        work = check_budget()
        launcher = launcher_fingerprint(watched, work=work)
        before = host_exec_fingerprint(
            watched, claude_dir, memory, shared_config, git_configs, home, work=work
        )
        build = build_fingerprint(watched, git_configs, launcher, work=work)
        return cls(
            watched,
            claude_dir,
            memory,
            before,
            build,
            shared_config,
            project_names(claude_dir),
            tuple(sorted(own_projects)),
            projects_taken=True,
            git_configs=tuple(git_configs),
            home=home,
        )

    def as_fields(self) -> dict[str, object]:
        return {
            "watched": self.watched,
            "claude_dir": self.claude_dir,
            "before": self.before,
            "build": self.build or {},
            "memory": self.memory,
            "shared_config": self.shared_config,
            "git_configs": list(self.git_configs),
            "home": self.home,
            "next_to": list(self.next_to),
            "ended_before": list(self.ended_before),
            **(
                {"projects": self.projects, "own_projects": list(self.own_projects)}
                if self.projects_taken
                else {}
            ),
        }

    @classmethod
    def from_fields(cls, pending: dict) -> HostCheck:
        """A check as it was saved. Raises KeyError or TypeError for
        what is none. The fields after the first two are not in a check
        saved by an earlier version."""
        return cls(
            _texts(pending["watched"]),
            str(pending.get("claude_dir", "")),
            _texts(pending.get("memory", [])),
            _fingerprint_of(pending["before"]),
            _fingerprint_of(pending["build"]) if "build" in pending else None,
            str(pending.get("shared_config", "")),
            None if pending.get("projects") is None else _texts(pending["projects"]),
            tuple(_texts(pending.get("own_projects", []))),
            projects_taken="projects" in pending,
            git_configs=tuple(_texts(pending.get("git_configs", []))),
            next_to=tuple(_texts(pending.get("next_to", []))),
            ended_before=tuple(_texts(pending.get("ended_before", []))),
            home=str(pending.get("home", "")),
        )

    def _dotfiles(self) -> list[str]:
        """The dotfiles of the home the check watches, see _home_dotfiles
        of fingerprint.py: what its fingerprint has directly in the home,
        and of HOME_RUN_FILES below it, none in a check that does not
        watch them."""
        if not self.home:
            return []
        below = {os.path.join(self.home, *name.split("/")) for name in HOME_RUN_FILES}
        return [
            path
            for path in self.before
            if os.path.dirname(path) == self.home or path in below
        ]

    def _roots(self) -> list[str]:
        """Where what the check watches is: the mounted directories,
        ~/.claude, the memory directories, the config the sandboxed
        sessions share, the user's git configs and the dotfiles of the
        home it watches."""
        own = [self.claude_dir, self.shared_config]
        files = [*self.git_configs, *self._dotfiles()]
        return [*self.watched, *self.memory, *files, *filter(None, own)]

    def since(self, earlier: Sequence[Earlier]) -> HostCheck:
        """This check, going back to the start of each earlier one for what
        both watch (see _carried), the oldest last: a change made while
        both sessions ran, and undone before the earlier one ended, is in
        no check otherwise. Session A plants a git hook, B starts with it
        there, A takes it out and ends, B puts it back and ends: as each
        found it as it started, neither changed it. The earlier ones are
        those of sessions still going, and those kept that were not run
        now, see report_unchecked_sessions. Taken earlier, what they say
        was there when that session started: what that session or the
        user changed since is said by this check too, and that it may be
        their doing, see Whose."""
        before, build = dict(self.before), self.build
        projects, own = self.projects, set(self.own_projects)
        mine = self._roots()
        named: dict[bool, list[str]] = {True: [], False: []}
        for one in sorted(earlier, key=lambda one: one.taken, reverse=True):
            theirs, roots = one.check, one.check._roots()
            shared = [root for root in mine if root in roots]
            apart = [root for root in [*mine, *roots] if root not in shared]
            if not shared:
                continue
            was = (before, build, projects)
            before = _carried(before, theirs.before, shared, apart)
            if build is not None and theirs.build is not None:
                build = _carried(build, theirs.build, shared, apart)
            same_home = theirs.claude_dir == self.claude_dir
            if same_home and theirs.projects_taken and projects is not None:
                projects = theirs.projects if theirs.projects is not None else projects
                own.update(theirs.own_projects)
            # Named where it goes back further than this one's own start
            if (before, build, projects) != was:
                named[one.going].insert(0, one.session)
        return dataclasses.replace(
            self,
            before=before,
            build=build,
            projects=projects,
            own_projects=tuple(sorted(own)),
            next_to=tuple(dict.fromkeys(named[True])),
            ended_before=tuple(dict.fromkeys(named[False])),
        )

    def report(self, unchecked: str = "", listed_in: str = "") -> Checked:
        """Compare with how the files are now and say what changed, the
        fingerprints of now within one budget of work, as they were as
        the session started, see check_budget. And say where a look of
        either time did not get to all it watches by the deadline of the
        check, see report_not_all_made. unchecked is the name of an
        earlier session that ended without this check, when the report
        is the late one for it. A list not named path by path is written
        whole to the file listed_in, see Whose. What came of it."""
        of = Whose(unchecked, self.next_to, self.ended_before, listed_in)
        work = check_budget()
        launcher = launcher_fingerprint(self.watched, work=work)
        after = host_exec_fingerprint(
            self.watched,
            self.claude_dir,
            self.memory,
            self.shared_config,
            self.git_configs,
            self.home,
            work=work,
        )
        report_tampering(
            self.before,
            after,
            of,
            self.claude_dir,
            self.memory,
            self.shared_config,
        )
        build: dict[str, str] = {}
        own = False
        if self.build is not None:
            build = build_fingerprint(
                self.watched, self.git_configs, launcher, work=work
            )
            own = report_build_changes(self.build, build, of)
        started = not_all_looked_at(self.before, self.build or {})
        ended = not_all_looked_at(after, build)
        report_not_all_made(started, ended, of)
        if self.projects_taken:
            planted = planted_projects(
                self.projects, self.own_projects, self.claude_dir
            )
            report_projects(planted, of)
        if own:
            return Checked.LAUNCHER_CHANGED
        return Checked.NOT_ALL_MADE if started or ended else Checked.RAN


def _carried(
    mine: dict[str, str],
    theirs: dict[str, str],
    shared: Sequence[str],
    apart: Sequence[str],
) -> dict[str, str]:
    """A fingerprint with what one taken earlier has of what both watch,
    in the place of its own: within the roots both have (shared), but for
    what is within one that only one of them has (apart), as the memory
    of one project is within the ~/.claude of both. What was there then,
    and not what was not: a file that came since is new to it. Of an
    earlier one whose look was cut (see NOT_ALL_LOOKED_AT), what it did
    not get to is not known to have been absent: only what it has is
    taken. What is said of a root by its path is within it, see
    entry_within: the environment of the config the sessions share
    among it."""

    def within(path: str) -> bool:
        return any(entry_within(path, root) for root in shared) and not any(
            entry_within(path, root) for root in apart
        )

    whole = NOT_ALL_LOOKED_AT not in theirs
    kept = {path: stamp for path, stamp in mine.items() if not (whole and within(path))}
    kept.update((path, stamp) for path, stamp in theirs.items() if within(path))
    return kept


class Earlier(NamedTuple):
    """A check still pending as another session starts: of a session that
    is still going, or one not run now, kept for a later launch (see
    report_unchecked_sessions). The name of its session, when it was
    taken, and whether its session was still going."""

    session: str
    taken: float
    check: HostCheck
    going: bool = True


class PendingCheck:
    """The check of a session, kept on disk until it has run. A launcher
    that dies with its terminal (a killed Emacs buffer, a closed window,
    a crash) never gets to compare, the next launch finds the file and
    does it instead (see report_unchecked_sessions). The file is named
    after the container, and holds the name too: one set aside is named
    otherwise, see _set_aside."""

    def __init__(self, file: Path, check: HostCheck, lists: str = "") -> None:
        self._file = file
        self._check = check
        # Where a list of its report goes whole, see _run_kept
        self._lists = lists

    @classmethod
    def begin(cls, host: Host, session: str, watched: list[str]) -> PendingCheck:
        """Take the check of a session about to start and keep it, once
        the checks earlier sessions left have run, going back to the
        start of those still pending for what it shares with them, see
        HostCheck.since. Written whole: a launcher that starts meanwhile
        reads the checks that are there, and drops one it cannot read.
        Never over one kept that could not be run, which is set aside
        (see _set_aside). What is remembered is of the project, and of
        its agents, in it and for every project in the ~/.claude of the
        sandboxed sessions (see _report_memory). Fatal when the check
        cannot be taken: no session is started without one."""
        directory = Path(host.state.pending_checks_dir)
        lists = host.state.checks_dir
        earlier = report_unchecked_sessions(directory, lists)
        shared_config = os.path.join(host.state.sandbox_claude_dir, CONFIG)
        shared_memory = os.path.join(host.state.sandbox_claude_dir, SHARED_AGENT_MEMORY)
        taken = time.time()
        try:
            check = HostCheck.take(
                watched,
                host.claude_dir,
                [*memory_dirs(host), *agent_memory_dirs(watched), shared_memory],
                shared_config,
                sorted(own_names(host)),
                home_git_configs(host),
                host.home,
            )
        except Exception as problem:  # noqa: BLE001
            # Unforeseen, as for a check that is run: a traceback would end
            # every later launch of the project the same way
            said = repr(problem)[:PROBLEM_WIDTH]
            raise Fatal(
                "the check of what this session leaves behind cannot be taken,"
                f" so it is not started: {said}"
            ) from None
        report_left_out(check.before, check.build or {})
        check = check.since(earlier)
        file = Path(private_dir(str(directory)), session + PENDING_CHECK)
        _set_aside(file)
        launcher = Launcher.current().as_fields()
        pending = {**launcher, "session": session, "taken": taken, **check.as_fields()}
        write_whole(str(file), json.dumps(pending))
        return cls(file, check, lists)

    def drop(self) -> None:
        """For a session that did not start: there is nothing of it to
        check."""
        self._file.unlink(missing_ok=True)

    def run(self) -> Checked:
        """Run the check of the session, now over, see _run_kept."""
        return _run_kept(self._check, self._file, lists=self._lists)


def _set_aside(file: Path) -> None:
    """Move a pending check out of the way of a new one of the same name,
    one kept that could not be run: under its session's name with ASIDE
    and when. It is tried again by a later launch, and the new check
    goes back to its start for what both watch (see HostCheck.since), as
    it would to the start of a session still going."""
    try:
        file.rename(
            file.with_name(f"{file.stem}{ASIDE}{time.time_ns()}{PENDING_CHECK}")
        )
    except FileNotFoundError:
        return


def _run_kept(
    check: HostCheck,
    file: Path,
    unchecked: str = "",
    read_as: tuple[int, int] | None = None,
    lists: str = "",
) -> Checked:
    """Run the check kept in a file, of the session over now or of one
    that ended without it (unchecked), with a list of its report not
    named path by path written whole to a file of the directory lists,
    by the session's name and when, and remove the file of the check
    once it has run: of a check read from it, only while it is the file it was read
    from (read_as, see file_id), another launcher that ran it as well
    may have removed it, and a new session of that name have its own
    there. Whatever a session left that the check does not get through
    is said, and the file kept for the next launch to try again. Passed
    on, it would end this launch and every one after it, of any project,
    and a session could have meant it to. What came of it."""
    session = unchecked or file.stem
    listed_in = (
        os.path.join(lists, f"{session}-{time.time_ns()}{LIST_SUFFIX}") if lists else ""
    )
    try:
        checked = check.report(unchecked, listed_in)
    except UserLeft:
        # Said to nobody, it is kept for the next launch to say
        return Checked.NOT_RUN
    except Exception as problem:  # noqa: BLE001
        said = repr(problem)[:PROBLEM_WIDTH]
        warn(
            f"the session {unchecked} ended without its check, and the check"
            f" cannot be run now: {said}"
            if unchecked
            else f"the check of what the session left behind cannot be run: {said}",
            f"What it left behind is not known. The check is kept in {file}"
            " and tried again by the next launch, remove the file to be"
            " rid of it.",
        )
        return Checked.NOT_RUN
    try:
        if read_as is None or file_id(file.stat()) == read_as:
            file.unlink()
    except FileNotFoundError:
        pass
    return checked


def _pending_in(
    file: Path, heard: bool
) -> tuple[Launcher, Earlier, tuple[int, int]] | None:
    """The check kept in a file, with its session's launcher and the file
    as it was read (see file_id). None when there is none: said, and the
    file kept when it cannot be read now (a passing error, too many
    files open, a disk that failed), dropped when it holds no check. Not
    dropped by a launch whose errors are not heard (see unheard), which
    would drop it without a word anyone reads."""
    try:
        with open(file, "rb") as opened:
            about = os.fstat(opened.fileno())
            content = opened.read()
    except OSError as problem:
        warn(
            f"a pending check cannot be read now ({problem.strerror}), it is"
            f" kept for the next launch: {file}",
        )
        return None
    try:
        saved = json.loads(content)
        launcher = Launcher.from_fields(saved)
        check = HostCheck.from_fields(saved)
        session = saved.get("session", file.stem.partition(ASIDE)[0])
        taken = saved.get("taken", about.st_mtime)
        if not isinstance(session, str) or isinstance(taken, bool):
            raise TypeError("not a session")
        earlier = Earlier(session, float(taken), check)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        if not heard:
            return None
        # Said out loud, a check must not vanish without a word
        warn(
            f"dropping an unreadable pending check: {file}",
        )
        file.unlink(missing_ok=True)
        return None
    return launcher, earlier, file_id(about)


def report_unchecked_sessions(directory: Path, lists: str = "") -> list[Earlier]:
    """Run the check for every session that ended without it, see
    _run_kept for lists. Returns the checks still pending, the oldest
    first: of a session still going, left alone, and of one that could
    not be run now or would be said to nobody (see unheard), kept for a
    later launch."""
    heard = not unheard(sys.stderr)
    pending: list[Earlier] = []
    for file in sorted(directory.glob(f"*{PENDING_CHECK}")):
        found = _pending_in(file, heard)
        if found is None:
            continue
        launcher, earlier, read_as = found
        session, check = earlier.session, earlier.check
        if session_alive(launcher, session):
            pending.append(earlier)
            continue
        if not heard:
            # Its report would be said to nobody and the check then let go
            # of: kept for a launch whose errors someone reads, as one
            # whose terminal is gone keeps it (see _run_kept)
            pending.append(earlier._replace(going=False))
            continue
        # Said first: this launch waits for it, of whatever project, and
        # it is the earlier session's to make long
        warn(
            f"checking what the session {session} left behind in"
            f" {', '.join(check.watched)}, which its launcher did not: for no"
            f" more than {CHECK_SECONDS // 60} minutes.",
            "Should a session have made that long, Ctrl-C leaves the check for"
            f" the next launch, and removing {file} drops it: what changed there"
            " is then yours to review (git status).",
        )
        if _run_kept(check, file, session, read_as, lists) is Checked.NOT_RUN:
            pending.append(earlier._replace(going=False))
    return sorted(pending, key=lambda one: one.taken)
