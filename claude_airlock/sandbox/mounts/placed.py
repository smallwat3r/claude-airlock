"""What the mounts of a session go from and to, looked at again right
before docker run: a session that runs meanwhile can write the
directories they are in, and swap what is there for a link. With what
each mount goes from checked against what makes it the session's to
have, all of them at once, see Placed.checked_args."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import NamedTuple

from ...docker import DESKTOP_AGENT, Mount, Origin, RunArg, cache_volume, rendered
from ...errors import Fatal
from ...events import flat
from ...paths import is_strictly_under, is_within, nearest
from ...settings import Host
from .extra_dirs import (
    ExtraDir,
    mount_points,
    mounted_dirs,
    refuse_withheld_dirs,
    writable_dirs,
)
from .hidden import NO_SECRETS, Hidden
from .home import STAND_INS
from .remembered import WrittenDir
from .withheld import Below, HostMounts, Identity, Seen, identity_of, moved

# How an option of docker run that mounts something starts, which none of
# the session's spelt as it is may: each is a Mount, see
# Placed.checked_args. --volume holds --volumes-from.
MOUNT_OPTIONS = ("--volume", "--mount", "-v")
# How the option of docker run that names the session's container starts,
# see _session_named
NAME_OPTION = "--name="
# What a mount that hides goes from, see hiding of docker.py
NOTHING = "/dev/null"


def _root_identity(root: str) -> Identity:
    """What a mounted directory leads to, through the links on the way."""
    return identity_of(root)


@dataclass(frozen=True)
class Placed:
    """What a session's mounts go from and to of the directories it is
    given, as it was when they were planned, for refuse_moved: each of
    those directories by what it leads to, and each path below one, the
    directories held in place, the paths protected, the files hidden and
    the directories covered (see Below). The paths of the host mounted
    through HostMounts, each as it was when withheld was asked of it
    (seen, see Seen), with what is hidden or held in place below it as
    it was when that was found, and where each is mounted (mounted).
    With what refuse_withheld_dirs asks of the directories again, by what
    a session writes of ~/.claude and could write at an earlier launch
    (written_before, see claude_written of extra_dirs.py)."""

    host: Host
    dirs: tuple[ExtraDir, ...]
    written_before: tuple[WrittenDir, ...]
    roots: tuple[tuple[str, Identity], ...]
    below: tuple[Below, ...]
    seen: tuple[Seen, ...] = ()
    mounted: tuple[tuple[str, str], ...] = ()
    # Of those, the ones mounted writable
    writable: tuple[tuple[str, str], ...] = ()
    # The paths protected, read-only in what the session is given
    protected: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        inside: list[str],
        host: Host,
        dirs: list[ExtraDir],
        hidden: Hidden = NO_SECRETS,
        written_before: Sequence[WrittenDir] = (),
        from_host: HostMounts | None = None,
    ) -> Placed:
        """Where the mounts of protect_args and hidden.args go, and the
        directories they are in, as they are now. Of the paths of the
        host mounted through from_host, what each was when withheld was
        asked of it, and what is hidden or held in place below it as it
        was when that was found, both kept by from_host then: taken now,
        what a session that runs meanwhile swapped since would be taken
        for what was planned. Fatal for a path below one of those
        directories that goes through a link, see Below.of."""
        roots = mounted_dirs(dirs, host)
        points = mount_points(inside, host, dirs, hidden)
        paths = (*points.held, *points.protected, *hidden.files, *hidden.covered)
        below = [
            Below.of(root, path)
            for path in dict.fromkeys(paths)
            if (root := nearest(path, roots, within=is_within)) is not None
        ]
        seen = from_host.seen if from_host else []
        mounted = from_host.mounted if from_host else []
        writable = [
            (mount.source, mount.target)
            for mount in (from_host.args if from_host else [])
            if mount.origin is Origin.HOST and not mount.read_only
        ]
        below += from_host.placed_under if from_host else []
        return cls(
            host,
            tuple(dirs),
            tuple(written_before),
            tuple((root, _root_identity(root)) for root in roots),
            tuple(below),
            tuple(seen),
            tuple(dict.fromkeys(mounted)),
            tuple(dict.fromkeys(writable)),
            tuple(inside),
        )

    def checked_args(self, args: Sequence[RunArg]) -> list[str]:
        """The options of docker run of the session as docker is given
        them, once each mount is found to go from what its origin says it
        does, see _unplaced. So every path of the host that a session is
        given is one that refuse_moved looks at again, or the launcher's
        own. Fatal for a mount that does not, and for one spelt as an
        option, which nothing checks: what the launcher would mount
        without accounting for it, a path of the user's that went past
        withheld for one, is not given to a session. The session is the
        container the options name, see _session_named: of the
        launcher's own, it is given what is that session's alone."""
        session = _session_named(args)
        for arg in args:
            if isinstance(arg, Mount):
                said = self._unplaced(arg, session)
                if said:
                    raise Fatal(
                        f"refusing to mount {flat(arg.source)} at"
                        f" {flat(arg.target)}: it is said to be"
                        f" {arg.origin.value}, {said}"
                    )
            elif arg.startswith(MOUNT_OPTIONS):
                raise Fatal(
                    f"refusing to start the session with {flat(arg)}: a mount"
                    " that was not checked"
                )
        return rendered(args)

    def _unplaced(self, mount: Mount, session: str) -> str:
        """Why a mount of the session does not go from what its origin
        says, empty when it does. A directory the session is given goes
        to its own path, read-only when it is given so. A path in one of
        those goes to its own path too, and one in a path of the host
        mounted through HostMounts to where it is under where that is
        mounted. A path of the host goes where HostMounts mounted it,
        which asked withheld of it. What hides is nothing or the
        launcher's empty directory, read-only. Of the launcher's own,
        what the session of that name is given of it, in the mode it is
        given in, see _launchers_own. Of the daemon's, the SSH agent of
        Docker Desktop alone, and of the volumes, the project's cache. A
        path in another is compared once both are made normal: a .. in
        one is no way out of where it is checked to be."""
        checks: dict[Origin, Callable[[Mount], str]] = {
            Origin.GIVEN: self._given,
            Origin.INSIDE: self._inside,
            Origin.HOST: self._from_host,
            Origin.HIDES: partial(_hides, NOTHING),
            Origin.COVERS: partial(_hides, self.host.state.empty_dir),
            Origin.LAUNCHER: partial(_launchers, self.host, session),
            Origin.DAEMON: _daemons,
            Origin.VOLUME: partial(_volume, self.host),
        }
        return checks[mount.origin](mount)

    def _roots(self) -> list[str]:
        """The directories the session is given."""
        return [root for root, _ in self.roots]

    def _given(self, mount: Mount) -> str:
        """Why a directory the session is given is not mounted at its
        own path, as it is given, read-only or not."""
        if mount.source != mount.target or mount.source not in self._roots():
            return "and is not one at its own path"
        read_only = any(
            each.read_only for each in self.dirs if each.path == mount.source
        )
        return "and is given read-only" if read_only and not mount.read_only else ""

    def _inside(self, mount: Mount) -> str:
        """Why a path is not mounted at its own place in a directory the
        session is given, or in a path of the host mounted through
        HostMounts, or is mounted writable in what is read-only there."""
        source, target = mount.source, mount.target
        if source == target and _within_any(source, self._roots()):
            if mount.read_only or self._writable_at(source):
                return ""
            return "and is in what is read-only in the session"
        found = [
            (path, at)
            for path, at in self.mounted
            if _within_any(source, (path,))
            and os.path.normpath(target)
            == os.path.normpath(os.path.join(at, os.path.relpath(source, path)))
        ]
        if not found:
            return "and is not one at its own place"
        if mount.read_only or any(each in self.writable for each in found):
            return ""
        return "and is in what is mounted read-only"

    def _writable_at(self, path: str) -> bool:
        """Whether a path in the directories the session is given is in
        what is writable there: the directory nearest above it, of those
        and the paths protected, is one given writable, as _held_in_place
        of extra_dirs.py holds the directories in it."""
        dirs = list(self.dirs)
        read_only = [*(each.path for each in dirs if each.read_only), *self.protected]
        writable = writable_dirs(dirs, self.host)
        root = nearest(
            os.path.normpath(path), (*writable, *read_only), within=is_strictly_under
        )
        return root is not None and root not in read_only

    def _from_host(self, mount: Mount) -> str:
        """Why a path of the host is not where HostMounts mounted it."""
        if (mount.source, mount.target) in self.mounted:
            return ""
        return "and HostMounts did not mount it there"

    def refuse_moved(self) -> None:
        """Fatal when what the mounts go from or to is not as it was
        planned. The directories they are in, and those mounted inside
        them, are what a session that runs meanwhile can write, and what
        was planned to be held in place there it can swap for a link to
        the home, for docker to mount that, writable, where the
        directory was. So each directory mounted is asked again what
        refuse_withheld_dirs asks of it, and has to lead to what it did,
        and no part of a path below one may be a link now, or another
        than it was. A path of the host mounted through HostMounts has to
        be what withheld was asked of, see Seen.refuse_moved: its way told
        to its end, through the same links to the same place, and where
        that is in such a directory the same as it was. A session can
        swap it there for a link to a key, or to the home, for docker to
        mount that in its place, at any time after the rules were asked.
        Below it, what is hidden or held in place has to be as it was. For
        right before docker run: docker resolves each path itself once it
        has them, so a moment is left in which one can still be moved,
        this keeps it to that."""
        refuse_withheld_dirs(list(self.dirs), self.host, self.written_before)
        for root, was in self.roots:
            if _root_identity(root) != was:
                raise moved(root, "it is another directory than was checked")
        for seen in self.seen:
            seen.refuse_moved()
        for below in self.below:
            below.refuse_moved()


class _Own(NamedTuple):
    """A part of the launcher's own that a session is given: its path,
    whether what is in it is given with it (within), and whether it may
    be given writable."""

    path: str
    within: bool
    writable: bool


def _launchers_own(host: Host, session: str) -> tuple[_Own, ...]:
    """What a session is given of the launcher's own, each held to the
    project, the session and the mode it is given in: the base of its
    ~/.claude, and the history the launcher keeps of the project, with
    what is in it, never another project's. The empty directory and the
    stand-ins, read-only: every session is given them, one that could
    write there would fill what covers what is kept from the next. The
    passwd of a user who is not the image's, read-only. And of the
    session named (session, see _session_named), its own drop of what is
    sent to the model and its own socket of the SSH agent, never another
    session's: none without a name. None of the records the launcher
    keeps of the sessions, which a session could then edit."""
    state = host.state
    own = [
        _Own(state.sandbox_claude_dir, within=False, writable=True),
        _Own(state.history_store, within=True, writable=True),
        _Own(state.empty_dir, within=False, writable=False),
        _Own(os.path.join(state.history_dir, STAND_INS), within=True, writable=False),
        _Own(state.users_file, within=False, writable=False),
    ]
    if session:
        drop = os.path.join(state.api_drop_dir, session)
        own += [
            _Own(drop, within=False, writable=True),
            _Own(_agent_socket(host, session), within=False, writable=True),
        ]
    return tuple(own)


def _agent_socket(host: Host, session: str) -> str:
    """Where the socket of the SSH agent of a session is, as PrivateSocket
    of unix_socket.py names it: by the session and the launcher's
    process, which runs one session at a time."""
    name = hashlib.sha256(session.encode()).hexdigest()[:12]
    return os.path.join(host.state.agent_sockets_dir, f"{name}-{os.getpid()}.sock")


def _session_named(args: Sequence[RunArg]) -> str:
    """The name docker run gives the session's container (NAME_OPTION),
    which its drop and its socket are named by. Empty for options that
    name none, or more than one, of which docker takes the last: the
    session's own cannot be told then, none is given."""
    named = [
        arg.removeprefix(NAME_OPTION)
        for arg in args
        if isinstance(arg, str) and arg.startswith(NAME_OPTION)
    ]
    return named[0] if len(named) == 1 else ""


def _within_any(path: str, directories: Iterable[str]) -> bool:
    """Whether a path is one of some directories, or in one, each made
    normal first."""
    normal = os.path.normpath(path)
    return any(is_within(normal, os.path.normpath(each)) for each in directories)


def _hides(hides: str, mount: Mount) -> str:
    """Why a mount that hides is not what hides, read-only."""
    if mount.source == hides and mount.read_only:
        return ""
    return f"and is not {flat(hides)}, read-only"


def _launchers(host: Host, session: str, mount: Mount) -> str:
    """Why a mount of the launcher's own is in no part of it that the
    session named is given, or is writable where it is given read-only,
    see _launchers_own."""
    source = os.path.normpath(mount.source)
    for own in _launchers_own(host, session):
        path = os.path.normpath(own.path)
        if source == path or (own.within and is_within(source, path)):
            if own.writable or mount.read_only:
                return ""
            return "and is given read-only"
    return "and is in no part of it this session is given"


def _daemons(mount: Mount) -> str:
    """Why a path of the daemon's is not the SSH agent of Docker Desktop."""
    return "" if mount.source == DESKTOP_AGENT else f"and is not {DESKTOP_AGENT}"


def _volume(host: Host, mount: Mount) -> str:
    """Why a named volume is not the project's cache."""
    if mount.source == cache_volume(host.project_dir):
        return ""
    return "and is not that of the project"
