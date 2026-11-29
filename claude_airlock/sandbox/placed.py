"""What the mounts of a session go from and to, looked at again right
before docker run: a session that runs meanwhile can write the
directories they are in, and swap what is there for a link. With what
each mount goes from checked against what makes it the session's to
have, all of them at once, see Placed.checked_args."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import NamedTuple

from ..docker import (
    DESKTOP_AGENT,
    Mount,
    Origin,
    RunArg,
    cache_volume,
    rendered,
)
from ..errors import Fatal
from ..events import flat
from ..files import CLOSED, file_id
from ..paths import is_within, nearest
from ..settings import Host
from .hidden import NO_SECRETS, Hidden, empty_path
from .mounts import (
    ExtraDir,
    mount_points,
    mounted_dirs,
    refuse_withheld_dirs,
    writable_dirs,
)
from .withheld import HostMounts, Written, untold

# What a file is to the system, whatever it is named and whatever leads to
# it: the device it is on and its number there
type Identity = tuple[int, int]
# How an option of docker run that mounts something starts, which none of
# the session's spelt as it is may: each is a Mount, see
# Placed.checked_args. --volume holds --volumes-from.
MOUNT_OPTIONS = ("--volume", "--mount", "-v")
# What a mount that hides goes from, see hiding of docker.py
NOTHING = "/dev/null"


def _moved(path: str, said: str) -> Fatal:
    """What is said of a path a mount goes from or to that is not as it
    has to be to be mounted: gone, a link, or another than was planned."""
    return Fatal(
        f"cannot mount at {flat(path)}: {said}, a session that runs meanwhile"
        " may have made it so. Launch again once it is as it was"
    )


def _about(path: str, *, links: bool = False) -> os.stat_result | None:
    """What lstat says of a path, or stat through the links on the way
    when told. None for one in a directory closed to the launcher. Fatal
    for one that is not there, see _moved."""
    try:
        return os.stat(path) if links else os.lstat(path)
    except OSError as problem:
        if problem.errno in CLOSED:
            return None
        raise _moved(path, f"{problem.strerror}") from None


def _identity(about: os.stat_result | None) -> Identity:
    """What a path is by what lstat or stat says of it, and what no file
    is for one in a directory closed to the launcher, see _about."""
    return file_id(about) if about else (-1, -1)


def _root_identity(root: str) -> Identity:
    """What a mounted directory leads to, through the links on the way."""
    return _identity(_about(root, links=True))


def _parts_below(root: str, path: str) -> tuple[tuple[Identity, ...], str]:
    """What each part of a path below a mounted directory is, from the
    one under it down to the path, none for the directory itself. With
    the first that is a link, empty when none is, after which no part is
    looked at: a mount at the path would go where the link leads, which
    a session that can write there could have pointed anywhere. Nor any
    after one in a directory closed to the launcher, which cannot be
    told: a file hidden there as it was, see _hidden_again. That
    directory is held in place where a session can write, as every one
    above a hidden file, see _held_in_place of mounts.py."""
    if path == root:
        return (), ""
    parts: list[Identity] = []
    here = root
    for name in os.path.relpath(path, root).split(os.sep):
        here = os.path.join(here, name)
        about = _about(here)
        if about and stat.S_ISLNK(about.st_mode):
            return tuple(parts), here
        parts.append(_identity(about))
        if about is None:
            break
    return tuple(parts), ""


class _Below(NamedTuple):
    """A path below a directory a mount goes from or to, by what each
    part of it is from the one under the directory down, see
    _parts_below."""

    root: str
    path: str
    parts: tuple[Identity, ...]

    @classmethod
    def of(cls, root: str, path: str) -> _Below:
        """The path as it is now. Fatal for one that goes through a link:
        the walk for files to hide follows none, a session can have made
        one since, or the user named a directory to mount inside another
        through one."""
        parts, link = _parts_below(root, path)
        if link:
            raise Fatal(
                f"cannot mount at {flat(path)}: it goes through {flat(link)},"
                " a link, which a session that can write there could point"
                " anywhere. Name the path it leads to"
            )
        return cls(root, path, parts)

    def refuse_moved(self) -> None:
        """Fatal when a part of the path is a link now, or another than
        it was."""
        parts, link = _parts_below(self.root, self.path)
        if link:
            raise _moved(self.path, f"it goes through {flat(link)}, a link now")
        if parts != self.parts:
            raise _moved(self.path, "it is another than was planned")


class _Led(NamedTuple):
    """A path of the host mounted through HostMounts, by where it leads,
    which is below a directory a session can write, or could at an
    earlier launch (see _led_into)."""

    path: str
    below: _Below


def _led_into(files: Iterable[str], written: Written) -> list[_Led]:
    """Of the paths of the host mounted through HostMounts, those that
    lead into a directory a session can write, or could at an earlier
    launch (written), each by where it leads in the one nearest above
    that: ~/.gitconfig or ~/.claude/CLAUDE.md kept as a link into a
    repository of dotfiles that a session of its own has. Not those that
    lead elsewhere, which are out of a session's reach. Fatal for one
    that goes through a link below there, see _Below.of."""
    roots = [root for _, root in written.places]
    led = []
    for path in dict.fromkeys(files):
        real = os.path.realpath(path)
        root = nearest(real, roots)
        if root is not None:
            led.append(_Led(path, _Below.of(root, real)))
    return led


def _refuse_untold(path: str) -> None:
    """Fatal for a path of the host mounted through HostMounts whose way
    cannot be told to its end now, through a directory closed to the
    launcher for one, see untold: a session that runs meanwhile can close
    one it writes, for docker to follow a link it left there, which
    nothing below would see."""
    said = untold(path)
    if said:
        raise Fatal(f"refusing to mount {flat(path)}: {said}")


@dataclass(frozen=True)
class Placed:
    """What a session's mounts go from and to of the directories it is
    given, as it was when they were planned, for refuse_moved: each of
    those directories by what it leads to, and each path below one, the
    directories held in place, the paths protected, the files hidden and
    the directories covered (see _Below). The paths of the host mounted
    through HostMounts (sources), each with what is hidden or held in
    place below it, and of those the ones that lead into a directory a
    session can write by where they lead (see _led_into), and where
    each is mounted (mounted). With what refuse_withheld_dirs asks of the
    directories again."""

    host: Host
    dirs: tuple[ExtraDir, ...]
    written_before: tuple[str, ...]
    roots: tuple[tuple[str, Identity], ...]
    below: tuple[_Below, ...]
    led: tuple[_Led, ...]
    sources: tuple[str, ...] = ()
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
        written_before: Sequence[str] = (),
        from_host: HostMounts | None = None,
    ) -> Placed:
        """Where the mounts of protect_args and hidden.args go, and the
        directories they are in, as they are now, and where the paths of
        the host mounted through from_host lead, with what is hidden or
        held in place below each. Fatal for a path below one of those
        directories, or below a path mounted through from_host, that goes
        through a link, see _Below.of."""
        roots = mounted_dirs(dirs, host)
        points = mount_points(inside, host, dirs, hidden)
        paths = (*points.held, *points.protected, *hidden.files, *hidden.covered)
        below = [
            _Below.of(root, path)
            for path in dict.fromkeys(paths)
            if (root := nearest(path, roots, within=is_within)) is not None
        ]
        sources = from_host.sources if from_host else []
        mounted = from_host.mounted if from_host else []
        writable = [
            (mount.source, mount.target)
            for mount in (from_host.args if from_host else [])
            if mount.origin is Origin.HOST and not mount.read_only
        ]
        under = from_host.placed_under if from_host else []
        below += [_Below.of(source, path) for source, path in dict.fromkeys(under)]
        written = Written.of([*writable_dirs(dirs, host), *written_before])
        return cls(
            host,
            tuple(dirs),
            tuple(written_before),
            tuple((root, _root_identity(root)) for root in roots),
            tuple(below),
            tuple(_led_into(sources, written)),
            tuple(dict.fromkeys(sources)),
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
        withheld for one, is not given to a session."""
        for arg in args:
            if isinstance(arg, Mount):
                said = self._unplaced(arg)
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

    def _unplaced(self, mount: Mount) -> str:
        """Why a mount of the session does not go from what its origin
        says, empty when it does. A directory the session is given goes
        to its own path, read-only when it is given so. A path in one of
        those goes to its own path too, and one in a path of the host
        mounted through HostMounts to where it is under where that is
        mounted. A path of the host goes where HostMounts mounted it,
        which asked withheld of it. What hides is nothing or the
        launcher's empty directory, read-only. Of the launcher's own, a
        path in what a session is given of it, see _launchers_own. Of
        the daemon's, the SSH agent of Docker Desktop alone, and of the
        volumes, the project's cache. A path in another is compared once
        both are made normal: a .. in one is no way out of where it is
        checked to be."""
        checks: dict[Origin, Callable[[Mount], str]] = {
            Origin.GIVEN: self._given,
            Origin.INSIDE: self._inside,
            Origin.HOST: self._from_host,
            Origin.HIDES: partial(_hides, NOTHING),
            Origin.COVERS: partial(_hides, empty_path(self.host)),
            Origin.LAUNCHER: partial(_launchers, self.host),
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
        of mounts.py holds the directories in it."""
        dirs = list(self.dirs)
        read_only = [*(each.path for each in dirs if each.read_only), *self.protected]
        writable = writable_dirs(dirs, self.host)
        root = nearest(os.path.normpath(path), (*writable, *read_only))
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
        than it was. The same of a path of the host mounted through
        HostMounts, whose way has to be told to its end still, see
        _refuse_untold, and below which what is hidden or held in place
        has to be as it was. One that leads into such a directory has to
        lead where it did: a session can swap it there for a link to a
        key, or to the home, for docker to mount that in its place. For
        right before docker run: docker resolves each path itself once it
        has them, so a moment is left in which one can still be moved,
        this keeps it to that."""
        refuse_withheld_dirs(list(self.dirs), self.host, self.written_before)
        for root, was in self.roots:
            if _root_identity(root) != was:
                raise _moved(root, "it is another directory than was checked")
        for source in self.sources:
            _refuse_untold(source)
        for led in self.led:
            if os.path.realpath(led.path) != led.below.path:
                raise _moved(led.path, "it leads elsewhere than was planned")
        for below in (*self.below, *(led.below for led in self.led)):
            below.refuse_moved()


def _launchers_own(host: Host) -> tuple[str, ...]:
    """What a session is given of the launcher's own: the base of its
    ~/.claude, the history the launcher keeps (with the stand-ins and the
    empty directory), the passwd of a user who is not the image's, the
    drop of what is sent to the model and the socket of the SSH agent.
    None of the records the launcher keeps of the sessions, which a
    session could then edit."""
    return (
        host.sandbox_claude_dir,
        host.history_dir,
        host.users_file,
        host.api_drop_dir,
        host.agent_sockets_dir,
    )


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


def _launchers(host: Host, mount: Mount) -> str:
    """Why a mount of the launcher's own is in no part of it that a
    session is given, see _launchers_own."""
    if _within_any(mount.source, _launchers_own(host)):
        return ""
    return "and is in no part of it a session is given"


def _daemons(mount: Mount) -> str:
    """Why a path of the daemon's is not the SSH agent of Docker Desktop."""
    return "" if mount.source == DESKTOP_AGENT else f"and is not {DESKTOP_AGENT}"


def _volume(host: Host, mount: Mount) -> str:
    """Why a named volume is not the project's cache."""
    if mount.source == cache_volume(host.project_dir):
        return ""
    return "and is not that of the project"
