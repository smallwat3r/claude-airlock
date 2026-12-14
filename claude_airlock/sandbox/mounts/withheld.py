"""What of the host is never a session's to have, the rules every path of
the host is asked by before it is mounted (see withheld), the one way a
path of the host is mounted that is no directory a session is given (see
HostMounts), and what of the launcher's own it reads only where no session
writes (see OwnFiles)."""

from __future__ import annotations

import enum
import errno
import os
import shutil
import stat
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from ...docker import (
    NO_COLON,
    Mount,
    Origin,
    bind,
    holding,
    not_there,
    not_there_said,
    refuse_past_most,
    volume_takes,
)
from ...errors import Fatal
from ...events import flat
from ...files import CLOSED, GONE, file_id
from ...notice import warn
from ...paths import (
    is_strictly_under,
    is_within,
    leads_under,
    nearest,
    overlap,
    resolved_overlap,
    resolved_within,
)
from ...programs import RUN, docker_reads, use
from ...settings import CONTAINER_CLAUDE, Host
from .hidden import (
    MOST_HELD,
    MOST_HIDDEN,
    NO_SECRETS,
    SHADOWED_NAMES,
    Hidden,
    hidden_files_in,
    names_secrets,
    say_more_names,
)
from .remembered import WrittenDir, hidden_in


def _kept_out(host: Host) -> list[str]:
    """The directories of the home that are never a session's to have,
    nor anything in them or around them: the user's keys, and what
    decides how the next session is sandboxed and what it is told, the
    launcher's settings and records and Claude's own directory. What a
    session needs of the last is mounted by the launcher, see home.py.
    And what the launcher's modules are compiled to, which it runs: in
    its records, unless XDG_STATE_HOME moves those (see compile_apart of
    bin/claude-airlock). Named on its own only then: in them, whoever is
    given the records as its own (the dashboard) is given it with them."""
    kept = [
        os.path.join(host.home, ".ssh"),
        os.path.join(host.home, ".gnupg"),
        host.claude_dir,
        host.user_conf,
        host.state.top,
    ]
    compiled = sys.pycache_prefix
    if compiled and not _in_records(compiled, host):
        kept.append(compiled)
    return kept


def _in_records(path: str, host: Host) -> bool:
    """Whether a path is in the launcher's records as it is written and
    by where it leads, so that what keeps them out keeps it out too."""
    top = host.state.top
    return is_within(path, top) and is_within(
        os.path.realpath(path), os.path.realpath(top)
    )


def kept_out(path: str, host: Host, but: Sequence[str] = ()) -> str:
    """The directory that is never a session's to have which a file is
    in, see _kept_out, empty when it is in none. By the path as it is
    written and by where it leads: a link to a key is the key. But for
    the directories given, which whoever asks handles itself."""
    for kept in _kept_out(host):
        if kept not in but and leads_under(path, kept):
            return kept
    return ""


def _unsafe_dir(path: str, host: Host, but: Sequence[str] = ()) -> str:
    """Why a directory is never to be mounted, empty when it may be: the
    filesystem root, the home directory or any of its parents, mounting
    one would expose the whole home and defeat the sandbox. And what is
    kept out of every session, see _kept_out, with the directories around
    it, but for the directories given, which whoever asks handles itself.
    By the path as it is written and by where it leads, a link to the
    home directory is the home directory."""
    real = os.path.realpath(path)
    for home, directory in ((host.home, path), (os.path.realpath(host.home), real)):
        if is_within(os.path.normpath(home), os.path.normpath(directory)):
            return "it would defeat the sandbox"
    for kept in _kept_out(host):
        if kept in but:
            continue
        # Mounting the one brings in the other, or a part of it
        if overlap(path, kept) or overlap(real, os.path.realpath(kept)):
            return f"{kept} is not a session's to have, it would defeat the sandbox"
    return ""


def refuse_unsafe_dir(path: str, host: Host) -> None:
    """Refuse a directory that is never to be mounted, see _unsafe_dir."""
    unsafe = _unsafe_dir(path, host)
    if unsafe:
        raise Fatal(f"refusing to mount {path}: {unsafe}")


# No more links are followed on the way to a path than this, as the
# system has it: past it the path leads nowhere, a loop
MOST_LINKS = 40
# What reading a part of a path as a link says when it is none (EINVAL),
# or when nothing is there (GONE of files.py): the path goes on as written
AS_WRITTEN = GONE | {errno.EINVAL}


class Unresolved(Exception):
    """A path whose way cannot be told to its end, see links_on_the_way,
    with what is said of it."""

    def __init__(self, said: str) -> None:
        super().__init__(said)
        self.said = said


def _unresolved(here: str, problem: OSError) -> Unresolved:
    """What is said of a path whose way cannot be told past a part of it
    (here). Most often the directory it is in is closed to the launcher:
    a link there is out of its sight and no less a session's doing, a
    session can close a directory it writes as the user can, and docker,
    which resolves the path as root, would follow it."""
    if problem.errno in CLOSED:
        return Unresolved(
            f"it goes through {flat(os.path.dirname(here))}, which the launcher"
            " cannot look into, a session may have made it so: make it yours"
            " to read again (chmod u+rx) for where it leads to be told"
        )
    return Unresolved(
        f"where it leads cannot be told past {flat(here)} ({problem.strerror})"
    )


def links_on_the_way(path: str) -> tuple[list[str], str]:
    """The links an absolute path is resolved through, each where it is,
    with what is above it resolved, and where the path leads: as realpath
    has it, with the links it passed on the way. Past MOST_LINKS links,
    those found so far and where realpath says it leads. Unresolved for
    a path whose way cannot be told to its end, see _unresolved: realpath
    goes on as written there, as if no link could be. Here only a part
    that is no link, or where nothing is, goes on as written."""
    links: list[str] = []
    resolved = os.sep
    parts = path.split(os.sep)
    while parts:
        name = parts.pop(0)
        if name in ("", os.curdir):
            continue
        if name == os.pardir:
            resolved = os.path.dirname(resolved)
            continue
        here = os.path.join(resolved, name)
        try:
            target = os.readlink(here)
        except OSError as problem:
            if problem.errno not in AS_WRITTEN:
                raise _unresolved(here, problem) from None
            # No link, or nothing there: what is below it is as written
            resolved = here
            continue
        if len(links) >= MOST_LINKS:
            return links, os.path.realpath(path)
        links.append(here)
        if os.path.isabs(target):
            resolved = os.sep
        parts[:0] = target.split(os.sep)
    return links, resolved


def untold(path: str) -> str:
    """What is said of a path whose way cannot be told to its end, see
    links_on_the_way, empty when it can."""
    try:
        links_on_the_way(os.path.abspath(path))
    except Unresolved as unresolved:
        return unresolved.said
    return ""


# What a file is to the system, whatever it is named and whatever leads to
# it: the device it is on and its number there
type Identity = tuple[int, int]


def moved(path: str, said: str) -> Fatal:
    """What is said of a path a mount goes from or to that is not as it
    has to be to be mounted: gone, a link, or another than was planned."""
    return Fatal(
        f"cannot mount at {flat(path)}: {said}, a session that runs meanwhile"
        " may have made it so. Launch again once it is as it was"
    )


def _about(path: str, *, links: bool = False) -> os.stat_result | None:
    """What lstat says of a path, or stat through the links on the way
    when told. None for one in a directory closed to the launcher. Fatal
    for one that is not there, see moved."""
    try:
        return os.stat(path) if links else os.lstat(path)
    except OSError as problem:
        if problem.errno in CLOSED:
            return None
        raise moved(path, f"{problem.strerror}") from None


def _identity(about: os.stat_result | None) -> Identity:
    """What a path is by what lstat or stat says of it, and what no file
    is for one in a directory closed to the launcher, see _about."""
    return file_id(about) if about else (-1, -1)


def identity_of(path: str) -> Identity:
    """What a path leads to, through the links on the way, see _about."""
    return _identity(_about(path, links=True))


def _parts_below(root: str, path: str) -> tuple[tuple[Identity, ...], str]:
    """What each part of a path below a directory is, from the one under
    it down to the path, none for the directory itself. With the first
    that is a link, empty when none is, after which no part is looked at:
    a mount at the path would go where the link leads, which a session
    that can write there could have pointed anywhere. Nor any after one
    in a directory closed to the launcher, which cannot be told: a file
    hidden there as it was, see _hidden_again of hidden.py. That
    directory is held in place where a session can write, as every one
    above a hidden file, see _held_in_place of extra_dirs.py."""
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


class Below(NamedTuple):
    """A path below a directory a mount goes from or to, by what each
    part of it is from the one under the directory down, see
    _parts_below."""

    root: str
    path: str
    parts: tuple[Identity, ...]

    @classmethod
    def of(cls, root: str, path: str) -> Below:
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
            raise moved(self.path, f"it goes through {flat(link)}, a link now")
        if parts != self.parts:
            raise moved(self.path, "it is another than was planned")


class Place(NamedTuple):
    """A directory a session can write, or could at an earlier launch, by
    its path (path): where what a session wrote there is (reach), and
    where the directory is known to lead (led), within which a link in it
    gives a session nothing it did not have. Whether it is given to a
    session to write at this launch (given)."""

    path: str
    reach: tuple[str, ...]
    led: str
    given: bool


@dataclass(frozen=True)
class Written:
    """The directories a session can write, or could at an earlier launch,
    each with where it leads, see Place: asked once for all that a launch
    asks of them, the git config, each file it includes, the statusline,
    the parts of ~/.claude and each directory mounted next to the
    project. Of those of an earlier launch, where each led then, as
    remembered.py keeps it, never where it leads now: a session that
    could write the directory above one can have made it a link since,
    to ~/.aws, for that to count as what it writes. One kept by an
    earlier version of the launcher by its path alone, where it led
    unknown, is taken the way that holds a path back: what is in it by
    its path or by where it leads now is a session's, and it is known to
    lead to its path alone."""

    places: tuple[Place, ...] = ()

    @classmethod
    def of(
        cls, given: Iterable[str] = (), before: Iterable[WrittenDir] = ()
    ) -> Written:
        """The directories a session is given to write at this launch,
        each with where it leads now, and those of an earlier launch
        (before), each with where it led then. Each once."""
        places = []
        for path in dict.fromkeys(given):
            real = os.path.realpath(path)
            places.append(Place(path, (real,), real, True))
        for each in dict.fromkeys(before):
            if each.led is not None:
                places.append(Place(each.path, (each.led,), each.led, False))
                continue
            reach = dict.fromkeys((each.path, os.path.realpath(each.path)))
            places.append(Place(each.path, tuple(reach), each.path, False))
        return cls(tuple(places))

    @property
    def roots(self) -> list[str]:
        """Where what a session wrote is, of every one of them."""
        return list(dict.fromkeys(root for each in self.places for root in each.reach))

    def reaches(self, path: str, *, names: bool = True) -> str:
        """What is said of a file or a directory a session can write, or
        could at an earlier launch, empty when it is none: the one answer
        to that, for the launcher's own files and the programs it runs
        (see OwnFiles), the settings that name a statusline, a git config
        that includes another, and the git configs the check watches. One
        that is one of them or in one, as it is named or by where it leads,
        with where what a session wrote is (see Place), or whose way goes
        through a link in one, which the session could point elsewhere, or
        round in a loop. One whose way cannot be told to its end, see
        links_on_the_way. And a file of more than one name, unless names
        is false: where the others are cannot be told, in one of them for
        all the launcher knows, where a session writes the file in place.
        One of them can be a file, a part of ~/.claude written with
        CLAUDE_AIRLOCK_RW_CONFIG, see claude_written of extra_dirs.py, or
        one that had more than one name as a session started, see
        more_names: said by its names while it has them, which is what
        the user can put right, and as written once it has one again."""
        path = os.path.abspath(path)
        try:
            links, leads = links_on_the_way(path)
        except Unresolved as unresolved:
            return unresolved.said
        writes = "which a session can write, or could at an earlier launch"
        for place in self.places:
            if is_within(path, place.path) or _within_any(leads, place.reach):
                before = names and not place.given and leads in place.reach
                where = "" if leads in place.reach else f", in {flat(place.path)}"
                said = f"it leads to {flat(leads)}{where}, {writes}"
                return (_more_names(leads) if before else "") or said
            through = [link for link in links if _under_any(link, place.reach)]
            if through:
                return (
                    f"it leads to {flat(leads)} through {flat(through[0])}, a link in"
                    f" {flat(place.path)}, {writes}"
                )
        return _more_names(leads) if names else ""


# What no session writes, for what is asked with nothing written
NOTHING_WRITTEN = Written()


def _under_any(path: str, directories: Iterable[str]) -> bool:
    """Whether a path is under one of some directories."""
    return any(is_strictly_under(path, directory) for directory in directories)


def link_out(path: str, written: Written) -> str:
    """The directory a session can write, or could at an earlier launch
    (written), that a link on the way to a path is in, when the path
    leads out of it, empty when it does not: the session could have left
    that link, to be given what it points to the next time. Wherever the
    path is named from, ~/.gitconfig as a link into a repository of
    dotfiles that has a link of its own to a key. Out of it is out of
    where it is known to lead (see Place), and out of every directory a
    session is given to write at this launch: into another that a
    session could write at an earlier launch is out all the same,
    another project, which is not given now. Not by the path itself,
    which is a directory a session writes once it is mounted next to the
    project, and leads where it leads. Unresolved for a path whose way
    cannot be told, see links_on_the_way."""
    others = [place for place in written.places if place.path != path]
    links, real = links_on_the_way(os.path.abspath(path))
    if any(is_within(real, place.led) for place in others if place.given):
        return ""
    for link in links:
        holding = [place for place in others if _under_any(link, place.reach)]
        if holding and not any(is_within(real, place.led) for place in holding):
            return holding[0].path
    return ""


class Rule(enum.Enum):
    """What withheld keeps a path of the host back by."""

    UNRESOLVED = enum.auto()
    LINK_OUT = enum.auto()
    COLON = enum.auto()
    NOT_THERE = enum.auto()
    UNSAFE = enum.auto()
    SECRETS = enum.auto()
    KEPT_OUT = enum.auto()
    KIND = enum.auto()


@dataclass(frozen=True)
class Refusal:
    """Why withheld keeps a path back: the rule, and what is said of it."""

    rule: Rule
    said: str


class Kind(enum.Enum):
    """What the place a path of the host is mounted over takes, by what
    is said of it: docker mounts a directory over a directory and a file
    over a file, and refuses the one over the other."""

    DIRECTORY = "a directory"
    FILE = "a file"


def _other_kind(path: str, takes: Kind) -> Refusal | None:
    """Why a path of the host is not mounted over a place that takes one
    kind, none when it is of that kind: a directory where a file goes, a
    file where a directory goes, which docker refuses in its own words at
    every launch, or a pipe where a file goes, which docker mounts, for
    Claude Code to open and wait on. A session leaves one where a link of
    ~/.claude leads, in dotfiles it is given. None for what cannot be
    looked at, which the other rules say."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return None
    if (stat.S_ISDIR if takes is Kind.DIRECTORY else stat.S_ISREG)(mode):
        return None
    if stat.S_ISDIR(mode):
        found = Kind.DIRECTORY.value
    else:
        found = Kind.FILE.value if stat.S_ISREG(mode) else "no plain file"
    return Refusal(
        Rule.KIND,
        f"it is, or leads to, {found}, where a session has {takes.value}, and"
        " nothing of another kind is mounted there: a session may have left it",
    )


def withheld(
    path: str,
    host: Host,
    written: Written,
    shadow: Sequence[str] = (),
    but: Sequence[str] = (),
) -> Refusal | None:
    """Why a file or a directory of the host is not to be mounted into a
    session, none when it may be: the one rule for what the launcher
    mounts of the host besides the project, the directories mounted next
    to it and what goes through HostMounts, the git config and the files
    it includes, the statusline and the parts of ~/.claude. Not one whose
    way cannot be told to its end, through a directory closed to the
    launcher for one (see links_on_the_way), nor one that is, or goes
    through, a link out of a directory a session can write or could
    (written, see link_out), nor one docker cannot take, nor one that
    leads nowhere (see not_there), to what does not exist, which docker
    would make as root, or round in a loop of links. Nor a directory
    that is never to be mounted, see _unsafe_dir. Nor a file whose name
    says it holds secrets, by its own name and the name of what it leads
    to, see names_secrets, with the globs of shadow, nor one in a
    directory that is never a session's to have, see kept_out. Of those
    two, but for the directories given, which whoever asks handles
    itself. Each rule asked once, the first that refuses says why."""
    try:
        out = link_out(path, written)
    except Unresolved as unresolved:
        return Refusal(Rule.UNRESOLVED, unresolved.said)
    if out:
        said = f"it is, or goes through, a link out of {out}, which a session"
        return Refusal(Rule.LINK_OUT, said + " could have made")
    if not volume_takes(path):
        return Refusal(Rule.COLON, NO_COLON)
    if not_there(path):
        return Refusal(Rule.NOT_THERE, not_there_said(path))
    if os.path.isdir(path):
        unsafe = _unsafe_dir(path, host, but)
        return Refusal(Rule.UNSAFE, unsafe) if unsafe else None
    patterns = (*SHADOWED_NAMES, *shadow)
    names = {os.path.basename(path), os.path.basename(os.path.realpath(path))}
    if any(names_secrets(name, patterns) for name in names):
        return Refusal(Rule.SECRETS, "its name is one of secrets")
    kept = kept_out(path, host, but)
    return (
        Refusal(Rule.KEPT_OUT, f"{kept} is not a session's to have") if kept else None
    )


def _sessions_own(host: Host, parts: Iterable[str], written: Written) -> list[Place]:
    """What a session can write of the home besides the directories it
    is given (written): Claude's own directory and the launcher's
    records, by their paths, where it writes the plugins, the
    transcripts, the base of the sandboxed sessions' ~/.claude and the
    history kept of its project. And each part of ~/.claude mounted into
    a session (parts, by their names there) by where it leads now, as
    docker mounts that: but one withheld keeps back, which is mounted
    nowhere, and where it leads may be a session's own doing, a link to
    the home in a repository of dotfiles it writes."""
    places = [
        Place(path, (path,), path, False) for path in (host.claude_dir, host.state.top)
    ]
    for name in parts:
        path = os.path.join(host.claude_dir, name)
        if withheld(path, host, written, but=(host.claude_dir,)) is None:
            places += Written.of([path]).places
    return places


def _more_names(leads: str) -> str:
    """What is said of a file of more than one name, where a path leads,
    empty for any other: where the others are cannot be told."""
    try:
        about = os.stat(leads)
    except OSError:
        return ""
    if stat.S_ISREG(about.st_mode) and about.st_nlink > 1:
        return (
            f"it is a file of {about.st_nlink} names (a hard link), and where"
            " the others are cannot be told"
        )
    return ""


def more_names(path: str) -> str:
    """The file a path leads to when that has more than one name, see
    _more_names, empty for any other, and for a path whose way cannot be
    told. For whoever goes by what the file says to keep it as written by
    a session from then on, see remember of remembered.py: the session
    that starts can write it under another name, then remove that name,
    and the file would be the user's own again at the next launch, with
    what the session had it say."""
    try:
        _, leads = links_on_the_way(os.path.abspath(path))
    except Unresolved:
        return ""
    return leads if _more_names(leads) else ""


@dataclass
class OwnFiles:
    """The launcher's own files that decide how a session is sandboxed,
    as it reads them: its config file, and what it builds the image from
    of the user's own, features.txt, the directory of features and each
    file of it that is read (see image.py). None may be a file a session
    can write, or could at an earlier launch (written, see
    Written.reaches): it would decide how the next session is
    sandboxed, with the filter off and the SSH agent and the Docker
    socket on, and have a fragment of its own built into the image, run
    as root, and its words in the image's CLAUDE.md. A link of dotfiles
    to a repository a session is given is one. So each is refused as it
    is read, see reading, by what is remembered of earlier launches,
    and asked again once the directories of the session are known, see
    again. What a session writes of ~/.claude (parts, the names of what
    is mounted of it) and of the launcher's records counts at either,
    see _sessions_own.

    And the programs of the host it runs, as it finds them, see running:
    one a session can write would run on the host as the user. With what
    docker reads by itself each time it is run, its own config, which
    says what docker runs in its turn, see _refuse_read_by_docker."""

    host: Host
    parts: tuple[str, ...] = ()
    written: Written = NOTHING_WRITTEN
    # Each path asked about, in the order it was
    read: list[str] = field(default_factory=list)
    # Where a session writes: what it is given (written), and what it
    # writes of the home, see _sessions_own
    _sessions: Written = field(default=NOTHING_WRITTEN, init=False, repr=False)
    # The PATH the programs are found on, once they are, see running
    _path: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._sessions = self._with_own(self.written)

    def running(self, path: str) -> None:
        """Find each program of the host the launcher runs (RUN of
        programs.py) where path, its PATH, leads first, as a shell would,
        and run it from there, see use: Fatal for one a session can write,
        or could, see Written.reaches. Whatever number of names it has:
        programs are often installed under several, and a session can
        only give another name to a file it is given.
        A directory of PATH a session writes (direnv's PATH_add,
        node_modules/.bin) can hold a docker of its own, which the user's
        shell finds too: refused, not passed over for the next one on
        PATH, for the user to know. What the programs start by name,
        docker's credential helpers, is looked for in the directories of
        path that are neither such a directory nor relative alone, which
        would be looked for from the project. docker's plugins are looked
        for where its own config says, never on PATH: Fatal for that
        config where a session can write it, see _refuse_read_by_docker.
        Found again by again."""
        self._path = path
        self._run_found()

    def _run_found(self) -> None:
        """Find the programs on the PATH given running, see there."""
        self._refuse_read_by_docker()
        path = self._path or ""
        found = {}
        for name in RUN:
            where = shutil.which(name, path=path)
            if where is None:
                continue
            where = os.path.abspath(where)
            said = self._sessions.reaches(where, names=False)
            if said:
                raise Fatal(
                    f"refusing to run {flat(where)}, the {name} your PATH finds"
                    f" first: {said}. It would run on the host as you: keep it,"
                    " and what it leads to, outside every directory a session is"
                    " given, or that directory off PATH. Your shell finds it too:"
                    " remove it if you did not put it there"
                )
            found[name] = where
        kept = [
            directory
            for directory in path.split(os.pathsep)
            if os.path.isabs(directory)
            and not self._sessions.reaches(directory, names=False)
        ]
        use(found, os.pathsep.join(kept))

    def _refuse_read_by_docker(self) -> None:
        """Fatal for what docker reads by itself each time it is run
        (docker_reads of programs.py) where a session can write it, or
        could, see Written.reaches: its config in a repository of
        dotfiles a session is given, by a link or under another name.
        The session names a directory of plugins there, and the next
        docker build of the launcher runs the docker-buildx in it, on the
        host as the user. Before the first docker command, and again by
        again, as the launcher's own config is."""
        for path in docker_reads(self.host.home):
            said = self._sessions.reaches(path)
            if said:
                raise Fatal(
                    f"refusing to run docker, which reads {flat(path)}: {said}."
                    " It decides which plugins docker runs on the host as you,"
                    " and which daemon it talks to: keep it, and what it leads"
                    " to, outside every directory a session is given"
                )

    def reading(self, path: str) -> str:
        """A file about to be read, or a directory about to be looked
        into, once it is found to be none a session can write: whether it
        is there or not, a session could make it where it can write. The
        path. Fatal for one it can, see _refuse."""
        if path not in self.read:
            self._refuse(path)
            self.read.append(path)
        return path

    def again(self, written: Written) -> None:
        """Ask again of each file read with what a session can write
        now known, the directories of this session among it (written).
        Before the session starts: a file it would write is one the next
        launch reads. And the programs it runs: one it would write is one
        the launcher runs as it ends."""
        self.written = written
        self._sessions = self._with_own(written)
        for path in self.read:
            self._refuse(path)
        if self._path is not None:
            self._run_found()

    def _with_own(self, written: Written) -> Written:
        """Where a session writes, what it is given (written) with what it
        writes of the home, see _sessions_own."""
        return Written(
            (*written.places, *_sessions_own(self.host, self.parts, written))
        )

    def _refuse(self, path: str) -> None:
        """Fatal for a file a session can write, or could, see
        Written.reaches."""
        said = self._sessions.reaches(path)
        if said:
            raise Fatal(
                f"refusing to read {flat(path)}: {said}. It decides how a session"
                " is sandboxed: keep it, and what it leads to, outside every"
                " directory a session is given"
            )


class Seen(NamedTuple):
    """What a path of the host mounted through HostMounts was as withheld
    was asked of it, the evidence it decided on: the links on its way and
    where it leads (see links_on_the_way), and, where that is below a
    directory a session can write or could at an earlier launch, what
    each part of it is from there down (below, see Below). For Placed of
    placed.py to hold the path to right before docker run, see
    refuse_moved: a session that runs meanwhile and writes that
    directory can swap what is there for a link to a key, to the home,
    or for another directory with what is not hidden in it, after the
    rules were asked and before docker resolves the path."""

    path: str
    links: tuple[str, ...]
    leads: str
    below: Below | None

    @classmethod
    def of(cls, path: str, written: Written) -> Seen:
        """The path as it is now. Unresolved for one whose way cannot be
        told to its end, see links_on_the_way. Fatal for one whose way
        goes through a link below the directory it leads into, which is
        then another than links_on_the_way found, see Below.of."""
        links, leads = links_on_the_way(os.path.abspath(path))
        root = nearest(leads, written.roots, within=is_strictly_under)
        below = Below.of(root, leads) if root is not None else None
        return cls(path, tuple(links), leads, below)

    def refuse_moved(self) -> None:
        """Fatal when the path is not as withheld was asked of it: its way
        cannot be told to its end now, through a directory closed to the
        launcher for one (see untold), which a session can close for
        docker to follow a link it left there, or it goes through other
        links, or leads elsewhere, or where it leads below a directory a
        session can write is another than it was, see Below.refuse_moved.
        What the rules said of it was said of what it was."""
        try:
            links, leads = links_on_the_way(os.path.abspath(self.path))
        except Unresolved as unresolved:
            raise Fatal(
                f"refusing to mount {flat(self.path)}: {unresolved.said}"
            ) from None
        if (tuple(links), leads) != (self.links, self.leads):
            raise moved(self.path, "it leads elsewhere than was planned")
        if self.below is not None:
            self.below.refuse_moved()


@dataclass
class HostMounts:
    """The one way a path of the host is mounted into a session, but for
    the directories it is given (roots): the git config and the files it
    includes, the statusline, and the parts of ~/.claude. Each is asked
    of withheld right before it is mounted, by what a session can write
    or could (written) and the globs of secrets (shadow), and kept with
    those mounted before it, with what it was found to be as it was
    asked (seen, see Seen) for Placed of placed.py to hold it to right
    before docker run: one that leads into a directory a session can
    write is the session's to swap for a link meanwhile.

    One that leads into a directory a session is given is that
    directory again, under another name. So what is read-only there
    (read_only, the paths protected and the directories mounted
    read-only) is read-only through it too, and what is hidden there
    (hidden) is hidden through it too, see mount. The same for one that
    holds such a directory, under where that is in it. A directory that
    leads into none is searched for files of secrets as those are, and
    what is found is hidden under where it is mounted, see _hidden_below,
    with the directories above it held in place where a session can
    write, see _held. Each in placed_under by where it is on the host, as
    it was when it was found (see Below), for Placed to hold it to too.

    What is mounted of the launcher's own (the base, the history it keeps
    of a project, an empty directory) is no session's to point anywhere,
    and does not go through here."""

    host: Host
    written: Written = NOTHING_WRITTEN
    shadow: tuple[str, ...] = ()
    roots: tuple[str, ...] = ()
    read_only: tuple[str, ...] = ()
    hidden: Hidden = NO_SECRETS
    # The files hidden through a link at earlier launches, by the directory
    # each was searched in (see remembered.py), and of what is searched
    # here (searched) those that are now, and those hidden only because
    # they were then (again): a session can remove the link, they are
    # hidden again at the next launch
    linked_before: Mapping[str, Sequence[str]] = field(default_factory=dict)
    linked: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    again: list[str] = field(default_factory=list)
    args: list[Mount] = field(default_factory=list)
    mounted: list[tuple[str, str]] = field(default_factory=list)
    # Each path mounted as it was when withheld was asked of it
    seen: list[Seen] = field(default_factory=list)
    # Of each path mounted, what is hidden or held in place below it,
    # where it is on the host, as it was when it was found: a file of
    # secrets, a directory covered, a directory above either
    placed_under: list[Below] = field(default_factory=list)
    # How many mounts hide what is hidden under another name, see
    # _hidden_below, and how many hold the directories above it, see _held
    _hiding: int = field(default=0, init=False, repr=False)
    _holding: int = field(default=0, init=False, repr=False)

    def refused(self, path: str, but: Sequence[str] = ()) -> Refusal | None:
        """Why a path of the host would not be mounted, see withheld,
        without mounting it. Nor one that leads to what is hidden in a
        directory a session is given, a file of secrets hidden there or
        a directory covered there: under another name it would not be."""
        refused = withheld(path, self.host, self.written, self.shadow, but)
        if refused is not None:
            return refused
        hidden = self._hidden_at(path)
        if hidden:
            said = f"it leads to {hidden}, which is hidden from a session"
            return Refusal(Rule.SECRETS, said)
        return None

    def mount(
        self,
        path: str,
        target: str,
        options: str,
        but: Sequence[str] = (),
        passed_over: Sequence[str] = (),
    ) -> Refusal | None:
        """Mount a path of the host at target, unless withheld keeps it
        back, asked here whatever was asked before: why it does, none
        when it is mounted. What the path is found to be first, as it is
        kept for Placed (see Seen): what the rules are asked of is what
        docker is to be given, or the launch ends. Read-only where it
        leads to what is read-only in the session, read-only wins as it
        does for a directory asked for both ways, and said. With what is
        hidden in it, see _hidden_below, but in the directories passed
        over, by their names in it, which whoever asks covers itself.
        Each of those kept in placed_under as it is now, as what is
        hidden is: a session that writes the path can swap one for a
        link, which docker follows from where the path is mounted, for
        the cover to go anywhere in the session, or remove it, for docker
        to make it as root. A file mounted read-only that has more than
        one name is said, see say_more_names: under another, a session
        writes it. One that is not there is only asked of the rules, which
        keep it back (see not_there): nothing is there to be found, and
        that is no sign of a session that runs meanwhile, but most often
        of one before it, which removed what a link leads to in what it
        was given, or left a loop of links in its place."""
        if not_there(path):
            refused = self.refused(path, but)
            return refused or Refusal(Rule.NOT_THERE, not_there_said(path))
        try:
            seen = Seen.of(path, self.written)
        except Unresolved as unresolved:
            return Refusal(Rule.UNRESOLVED, unresolved.said)
        refused = self.refused(path, but)
        if refused is not None:
            return refused
        hidden = self._hidden_below(path, target, passed_over)
        if isinstance(hidden, Refusal):
            return hidden
        if "ro" not in options.split(","):
            options = self._read_only_wins(path, options)
        writable = "ro" not in options.split(",")
        if not writable:
            say_more_names([path], "read-only", "writes")
        self.args.append(bind(path, target, Origin.HOST, options))
        self.args += self._hide(path, target, hidden, writable=writable)
        self.placed_under += [
            Below.of(path, os.path.join(path, name)) for name in passed_over
        ]
        self.mounted.append((path, target))
        self.seen.append(seen)
        return None

    def must_mount(
        self,
        path: str,
        target: str,
        options: str,
        but: Sequence[str] = (),
        passed_over: Sequence[str] = (),
    ) -> None:
        """Mount a path of the host a session cannot go without, see
        mount. Fatal when withheld keeps it back: what the session
        writes there would go nowhere the host has it, and no stand-in
        would be what it is asked for."""
        refused = self.mount(path, target, options, but, passed_over)
        if refused is not None:
            raise Fatal(f"refusing to mount {flat(path)}: {refused.said}")

    def claude_part(
        self,
        name: str,
        options: str,
        *,
        needed: bool = False,
        passed_over: Sequence[str] = (),
        takes: Kind | None = None,
    ) -> Refusal | None:
        """Mount a part of the host's ~/.claude, by its name there, over
        its place in the session's. One that is a link is the user's,
        ~/.claude is no session's to write, and may lead anywhere a
        session may be given, elsewhere in ~/.claude too. Not through a
        link a session could have made, out of a directory it can write
        or could, nor to what no session is to have, the user's keys or
        the home: see withheld, which asks the rest as of any path of the
        host. Nor one that is not of the kind its place takes (takes,
        when it is told), see _other_kind, said where the rules of
        withheld keep nothing back, which say more of what a session
        did. With what is hidden
        in it, but in the directories passed over, see mount. What a
        session cannot go without (needed) ends the launch when it is
        kept back, see must_mount. Why another is, none when it is
        mounted."""
        path = os.path.join(self.host.claude_dir, name)
        target = f"{CONTAINER_CLAUDE}/{name}"
        but = (self.host.claude_dir,)
        other = None
        if takes is not None and self.refused(path, but) is None:
            other = _other_kind(path, takes)
        if other is not None and needed:
            raise Fatal(f"refusing to mount {flat(path)}: {other.said}")
        if other is not None:
            return other
        if needed:
            self.must_mount(path, target, options, but, passed_over)
            return None
        return self.mount(path, target, options, but, passed_over)

    def _read_only_wins(self, path: str, options: str) -> str:
        """The options of a mount that would be writable, read-only when
        the path is, holds or is in what is read-only in the session, as
        written or by where they lead: writable, it would be written to
        there. Said when it is made so."""
        for kept in self.read_only:
            if overlap(path, kept) or resolved_overlap(path, kept):
                holds = is_within(kept, path) or is_within(
                    os.path.realpath(kept), os.path.realpath(path)
                )
                how = "it holds" if holds else "it leads into"
                warn(
                    f"{path} is mounted read-only: {how} {kept}, which is"
                    " read-only in this session"
                )
                return "ro," + options
        return options

    def _in_roots(self, path: str) -> list[str]:
        """Where a path of the host leads in each directory a session is
        given that it leads into, as the path is there."""
        found = (resolved_within(path, root) for root in self.roots)
        return list(dict.fromkeys(inside for inside in found if inside))

    def _hidden_at(self, path: str) -> str:
        """What is hidden in a directory a session is given that a path
        of the host leads to, or into: a file of secrets, a directory
        covered. Empty when it leads to nothing of that."""
        for inside in self._in_roots(path):
            if inside in self.hidden.files:
                return inside
            for directory in self.hidden.covered:
                if is_within(inside, directory):
                    return directory
        return ""

    def _roots_through(self, path: str, target: str) -> list[tuple[str, str]]:
        """The directories a session is given that a path of the host
        leads into, or holds, each by a directory in it with where that
        is under target: where the path leads in each it leads into, as
        the path is there, at target itself, and each it holds, by where
        the two lead, where that is in the path."""
        through = [(inside, target) for inside in self._in_roots(path)]
        for root in self.roots:
            where = resolved_within(root, path)
            if where is not None:
                below = os.path.join(target, os.path.relpath(where, path))
                through.append((root, os.path.normpath(below)))
        return through

    def _searched(self, path: str, passed_over: Sequence[str]) -> Hidden:
        """What a search of a directory of the host for files of secrets
        finds in it, see hidden_files_in, with what is hidden already
        counted, but in the directories passed over, by their paths.
        Nothing for what is no directory, nor for one that leads into a
        directory a session is given: what is hidden there is hidden
        through it, see _roots_through, and what is not is the session's
        to read there all the same."""
        if not os.path.isdir(path) or self._in_roots(path):
            return NO_SECRETS
        self.searched.append(path)
        return hidden_files_in(
            path,
            self.roots,
            self.shadow,
            frozenset(passed_over),
            self._hidden_count(),
            hidden_in(self.linked_before, (path,)),
            self.host.state.remembered.path,
        )

    def _unhidden(self, path: str) -> bool:
        """Whether a file is in a directory a session is given, and not
        hidden there."""
        in_roots = any(is_within(path, root) for root in self.roots)
        return in_roots and not self.hidden.hides(path)

    def _hidden_below(
        self, path: str, target: str, passed_over: Sequence[str]
    ) -> Hidden | Refusal:
        """What is hidden under target of what a path of the host holds,
        each where it is under target: what is hidden in each directory a
        session is given that the path leads into or holds, see
        _roots_through, and what a search of a directory that leads into
        none of those finds in it, see _searched. Not in the directories
        passed over, by their names in the path, nor in what is covered,
        see _settled. Why the path is kept back instead when it cannot be
        looked into itself, or when a link in it named as a file of
        secrets leads to a file in a directory a session is given that is
        not hidden there: the session would read it by its own name, see
        _unhidden_link."""
        found = self._searched(path, [os.path.join(path, n) for n in passed_over])
        unhidden = [each for each in found.linked if self._unhidden(each)]
        if unhidden:
            return Refusal(Rule.SECRETS, _unhidden_link(found, unhidden[0]))
        if path in found.covered:
            return Refusal(Rule.UNRESOLVED, CANNOT_BE_LOOKED_INTO)
        self.linked += [each for each in found.linked if each not in self.linked]
        self.again += [each for each in found.again if each not in self.again]
        files = _moved_under(found.files, path, target)
        covered = _moved_under(found.covered, path, target)
        for inside, under in self._roots_through(path, target):
            files += _moved_under(self.hidden.files, inside, under)
            covered += _moved_under(self.hidden.covered, inside, under)
        skipped = [os.path.join(target, name) for name in passed_over]
        return _settled(files, covered, skipped)

    def _hidden_count(self) -> int:
        """How many mounts hide what is hidden, in the directories a
        session is given and below what is mounted through here."""
        return len(self.hidden.files) + len(self.hidden.covered) + self._hiding

    def _hide(
        self, path: str, target: str, hidden: Hidden, *, writable: bool
    ) -> list[Mount]:
        """The mounts that hide what is hidden under target of a path of
        the host, see _hidden_below, and in one mounted writable those
        that hold the directories above it in place, see _held. Each kept
        in placed_under by where it is on the host, as it is now, right
        after it was found (see Below). Fatal past MOST_HIDDEN of them
        with those hidden already, see refuse_past_most: each is a
        mount."""
        below = [*hidden.files, *hidden.covered]
        if not below:
            return []
        self._hiding += len(below)
        refuse_past_most(
            self._hidden_count(),
            MOST_HIDDEN,
            "files of secrets to hide and directories covered, with those under"
            f" {flat(path)}",
        )
        held = self._held(path, target, hidden) if writable else []
        on_the_host = (
            os.path.join(path, os.path.relpath(each, target))
            for each in (*held, *below)
        )
        self.placed_under += [
            Below.of(path, each) for each in dict.fromkeys(on_the_host)
        ]
        # From where each is on the host, the long way for a name with a
        # colon, which a session that writes the part can give one
        holds = [
            holding(each, os.path.join(path, os.path.relpath(each, target)))
            for each in held
        ]
        return holds + hidden.args(self.host)

    def _held(self, path: str, target: str, hidden: Hidden) -> list[str]:
        """The directories between target and what is hidden under it of
        a path of the host mounted writable, each to be mounted on itself
        from the host, as _held_in_place of extra_dirs.py holds those in a
        directory a session is given: a session cannot read what is
        hidden, but it could move a directory above it to where the next
        search does not go (see SHADOW_PRUNED_DIRS), and read it then.
        Not what is covered, or in it: one mount at a place, see
        Hidden.hides. Fatal past MOST_HELD of them with those held under
        what was mounted before, see refuse_past_most."""
        held: dict[str, None] = {}
        for each in (*hidden.files, *hidden.covered):
            directory = os.path.dirname(each)
            while is_strictly_under(directory, target):
                held[directory] = None
                directory = os.path.dirname(directory)
            refuse_past_most(
                self._holding + len(held),
                MOST_HELD,
                "directories to hold in place above the files hidden, with those"
                f" under {flat(path)}",
            )
        self._holding += len(held)
        return sorted(directory for directory in held if not hidden.hides(directory))


# What is said of a directory of the host to mount on its own that cannot
# be looked into for files of secrets: nothing would hide them
CANNOT_BE_LOOKED_INTO = (
    "it cannot be looked into for files of secrets, a session may have made it"
    " so: make it yours to read again (chmod u+rx) to have it mounted"
)


def _unhidden_link(found: Hidden, file: str) -> str:
    """What is said of a part of ~/.claude kept back for a link in it
    named as a file of secrets that leads to a file a session reads
    unhidden: the link, where the user finds it, and the file. A session
    that writes the part can have left it, for every later launch to
    end, or to go without the part."""
    link = found.led_by.get(file)
    named = f", {flat(link)}," if link else ""
    return (
        f"a link in it named as a file of secrets{named} leads to {flat(file)},"
        " which is not hidden from a session: remove the link, a session may"
        " have made it, to have it mounted"
    )


def _within_any(path: str, directories: Iterable[str]) -> bool:
    """Whether a path is one of some directories, or in one."""
    return any(is_within(path, directory) for directory in directories)


def _moved_under(paths: Iterable[str], inside: str, target: str) -> list[str]:
    """Of some paths, those in a directory (inside), or that directory,
    each where it is under target instead."""
    return [
        os.path.normpath(os.path.join(target, os.path.relpath(path, inside)))
        for path in paths
        if is_within(path, inside)
    ]


def _settled(
    files: Iterable[str], covered: Iterable[str], passed_over: Sequence[str]
) -> Hidden:
    """What is hidden of some files of secrets and some directories to
    cover, each once: none in a directory passed over, which whoever asks
    covers itself, nor in a directory that is covered. One mount at a
    place, and nothing in what is covered, see Hidden.hides."""
    kept = [
        each for each in dict.fromkeys(covered) if not _within_any(each, passed_over)
    ]
    outer = [
        each
        for each in kept
        if not any(is_strictly_under(each, other) for other in kept)
    ]
    shut = [*outer, *passed_over]
    return Hidden([f for f in dict.fromkeys(files) if not _within_any(f, shut)], outer)
