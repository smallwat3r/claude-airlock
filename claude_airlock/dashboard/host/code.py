"""The code of the projects as the dashboard's container is given it, with
CLAUDE_AIRLOCK_DASHBOARD_CODE: every project a session ran in that is
still there, read-only, under CODE_DIR by the name of its records, for
data/code.py to read.

Each is asked of the rule for what is mounted of the host, and has the
files of secrets in it hidden, as a session's mounts are (see HostMounts of
sandbox/mounts/withheld.py), by the names the project's own sessions have
hidden. The dashboard has a way out, and shows what it reads in a
browser. One that is kept back, or whose secrets cannot all be hidden, is
left out and said, and the others are shown."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from ...docker import rendered
from ...errors import Fatal
from ...events import flat
from ...sandbox.mounts.remembered import Remembered
from ...sandbox.mounts.withheld import Below, HostMounts, Seen, Written
from ...settings import Host
from ..data.catalogue import Project, known_projects
from ..data.code import hidden_names

# Where the projects are in the dashboard's container
CODE_DIR = "/code"
# The most projects it is given, each a mount and more
MOST_PROJECTS = 200


@dataclass(frozen=True)
class CodeMounts:
    """The projects as the dashboard is given them: the options of docker
    run that mount them, what it is not given and why, and what each path
    was as it was asked about, see refuse_moved."""

    args: tuple[str, ...] = ()
    kept_back: tuple[str, ...] = ()
    seen: tuple[Seen | Below, ...] = field(default=(), repr=False)

    def refuse_moved(self) -> None:
        """Fatal when a path is another than it was as the rules were asked
        of it: a session that runs can have put a link in its place. Asked
        right before docker run, as Placed asks for a session's mounts."""
        for each in self.seen:
            each.refuse_moved()


# Those of a dashboard that shows no code
NO_CODE_MOUNTS = CodeMounts()


def _mounted(project: Project, host: Host, before: Remembered) -> HostMounts:
    """The mounts of a project, with those that hide what holds secrets in
    it. Fatal when it is kept back."""
    mounts = HostMounts(
        host,
        Written.of(before=before.written),
        hidden_names(project.host(host)),
        linked_before=before.hidden_through_links,
    )
    mounts.must_mount(project.path, f"{CODE_DIR}/{project.slug}", "ro,z")
    return mounts


def code_mounts(host: Host) -> CodeMounts:
    """Every project the dashboard is given the code of, see the module."""
    there = [one for one in known_projects(host.state.top) if os.path.isdir(one.path)]
    before = Remembered.load(host)
    args: list[str] = []
    seen: list[Seen | Below] = []
    kept_back = [
        f"the dashboard is not given the code of {flat(one.path)}: it is given"
        f" {MOST_PROJECTS} projects at the most"
        for one in there[MOST_PROJECTS:]
    ]
    for project in there[:MOST_PROJECTS]:
        try:
            mounts = _mounted(project, host, before)
        except Fatal as problem:
            kept_back.append(
                f"the dashboard is not given the code of {flat(project.path)}: {problem}"
            )
            continue
        # In an order of their own, not that of the directories on disk: the
        # dashboard is started again when what it is started with changes.
        # Docker mounts what is above another first, whatever their order
        args += sorted(rendered(mounts.args))
        seen += [*mounts.seen, *mounts.placed_under]
    return CodeMounts(tuple(args), tuple(kept_back), tuple(seen))
