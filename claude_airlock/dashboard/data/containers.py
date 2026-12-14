"""The containers of the sessions as docker lists them, of every project
at once: one listing, by the label the launcher gives each (see
session_label of sandbox/session.py), and the proxies the sessions share
(see PROXY_NAMES of sandbox/net/networks.py).

The label says the container's name and the launcher that started it,
by its process id and when that process started: a container another
launcher's state directory claimed, or the user's own, has none of it.
What docker does not say is said as why, never taken for a listing that
holds nothing: a daemon down for a while runs the containers it will
list again."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from ...docker import Answer, docker_asked, patient
from ...errors import Fatal
from ...launcher import Launcher
from ...sandbox.net.networks import PROXY_NAMES
from ...sandbox.session import SESSION_LABEL

# Seconds the listing is given: it runs while a page waits, every few
# seconds while one is open
LISTING_SECONDS = 10.0
# What docker is asked of each container, a field each, between tabs: no
# name of docker's has one, nor the label, which the launcher writes
FIELDS = (
    "{{.Names}}",
    "{{.State}}",
    "{{.Status}}",
    "{{.CreatedAt}}",
    f'{{{{.Label "{SESSION_LABEL}"}}}}',
)
LISTED_FORMAT = "--format=" + "\t".join(FIELDS)


type Asker = Callable[..., Answer]


@dataclass(frozen=True)
class Container:
    """A container docker lists: its name, its state as docker says it
    (running, exited...), the status docker writes for people (Up 2
    hours), when it was created as docker writes it, and of a session's,
    the launcher its label names, none for a proxy or a label that does
    not hold one."""

    name: str
    state: str
    status: str
    created: str
    launcher: Launcher | None = None

    @property
    def running(self) -> bool:
        return self.state == "running"


@dataclass(frozen=True)
class Listing:
    """What docker listed, when, and why it could not when it did not:
    the containers of the sessions, by name, and the proxies, by name,
    each empty where it could not list them, which proxies_known says of
    the second."""

    at: float
    sessions: dict[str, Container]
    proxies: dict[str, Container]
    why: str = ""
    proxies_known: bool = False

    @property
    def answered(self) -> bool:
        return not self.why


def launcher_of(label: str, name: str) -> Launcher | None:
    """The launcher a label of a session names, see session_label: the
    container's name, the launcher's process id and when that started,
    which on macOS is a date with blanks in it. None for one that does
    not hold them, or that names another container."""
    named, _, rest = label.partition(" ")
    pid, _, started = rest.partition(" ")
    if named != name or not pid.isdigit():
        return None
    return Launcher(int(pid), started)


def _container(line: str) -> Container | None:
    """The container of a line of the listing, none for one that is not
    one: as many fields as were asked for."""
    fields = line.split("\t")
    if len(fields) != len(FIELDS):
        return None
    name, state, status, created, label = fields
    if not name:
        return None
    return Container(name, state, status, created, launcher_of(label, name))


def _listed(asker: Asker, *filters: str) -> tuple[list[Container], str]:
    """The containers a listing with those filters gives, of every state,
    or why docker could not list them."""
    try:
        with patient(LISTING_SECONDS):
            answer = asker("ps", "--all", "--no-trunc", *filters, LISTED_FORMAT)
    except Fatal as problem:
        # docker is not there to be run
        return [], str(problem)
    if answer.said is None:
        return [], answer.why or "docker did not answer"
    found = [_container(line) for line in answer.said.splitlines() if line]
    return [container for container in found if container is not None], ""


def list_containers(asker: Asker = docker_asked) -> Listing:
    """The containers of the sessions and the proxies, by name, see
    Listing. Two listings: one by the label of a session, one by the
    names of the proxies, which docker filters as a part of a name, and
    which are kept only where they are the name whole."""
    now = time.time()
    sessions, why = _listed(asker, f"--filter=label={SESSION_LABEL}")
    if why:
        return Listing(now, {}, {}, why)
    names = [f"--filter=name={name}" for name in sorted(PROXY_NAMES)]
    proxies, unlisted = _listed(asker, *names)
    return Listing(
        now,
        {container.name: container for container in sessions},
        {
            container.name: container
            for container in proxies
            if container.name in PROXY_NAMES
        },
        proxies_known=not unlisted,
    )
