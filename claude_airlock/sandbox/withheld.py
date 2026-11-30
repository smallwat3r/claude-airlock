"""What of the host is never a session's to have, the rules every path of
the host is asked by before it is mounted (see withheld), and the one way
a path of the host is mounted that is no directory a session is given
(see HostMounts)."""

from __future__ import annotations

import enum
import errno
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from ..docker import NO_COLON, Mount, Origin, bind, refuse_past_most, volume_takes
from ..errors import Fatal
from ..events import flat
from ..files import CLOSED, GONE
from ..notice import warn
from ..paths import (
    is_under,
    is_within,
    leads_under,
    overlap,
    resolved_overlap,
    resolved_within,
)
from ..settings import CONTAINER_CLAUDE, Host
from .hidden import (
    MOST_HELD,
    MOST_HIDDEN,
    NO_SECRETS,
    SHADOWED_NAMES,
    Hidden,
    hidden_files_in,
    names_secrets,
)


def _kept_out(host: Host) -> list[str]:
    """The directories of the home that are never a session's to have,
    nor anything in them or around them: the user's keys, and what
    decides how the next session is sandboxed and what it is told, the
    launcher's settings and records and Claude's own directory. What a
    session needs of the last is mounted by the launcher, see home.py."""
    return [
        os.path.join(host.home, ".ssh"),
        os.path.join(host.home, ".gnupg"),
        host.claude_dir,
        host.user_conf,
        host.state_dir,
    ]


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


def _through_link_in(links: Sequence[str], root: str) -> bool:
    """Whether a path goes through a link in a directory, by the links
    it was resolved through (see links_on_the_way) and where the
    directory leads (root): a session that can write the directory could
    have made the link, or put another in its place."""
    return any(is_under(link, root) for link in links)


@dataclass(frozen=True)
class Written:
    """The directories a session can write, or could at an earlier launch,
    each with where it leads: resolved once for all that a launch asks of
    them, the git config, each file it includes, the statusline, the
    parts of ~/.claude and each directory mounted next to the project."""

    places: tuple[tuple[str, str], ...] = ()

    @classmethod
    def of(cls, directories: Iterable[str]) -> Written:
        """The directories, each once, with where each leads."""
        unique = dict.fromkeys(directories)
        return cls(tuple((each, os.path.realpath(each)) for each in unique))

    def holds(self, path: str) -> bool:
        """Whether a path is in one of them as it is written, or by where
        it leads, as leads_under of paths.py has it with where each of
        them leads resolved once: what is there is a session's to
        write."""
        real = os.path.realpath(path)
        return any(
            is_under(path, directory) or is_under(real, root)
            for directory, root in self.places
        )


# What no session writes, for what is asked with nothing written
NOTHING_WRITTEN = Written()


def link_out(path: str, written: Written) -> str:
    """The directory a session can write, or could at an earlier launch
    (written), that a link on the way to a path is in, when the path
    leads out of all of them, empty when it does not: the session could
    have left that link, to be given what it points to the next time.
    Wherever the path is named from, ~/.gitconfig as a link into a
    repository of dotfiles that has a link of its own to a key. Not by
    the path itself, which is a directory a session writes once it is
    mounted next to the project, and leads where it leads. Unresolved
    for a path whose way cannot be told, see links_on_the_way."""
    others = [(each, root) for each, root in written.places if each != path]
    links, real = links_on_the_way(os.path.abspath(path))
    if any(is_within(real, root) for _, root in others):
        return ""
    for directory, root in others:
        if _through_link_in(links, root):
            return directory
    return ""


class Rule(enum.Enum):
    """What withheld keeps a path of the host back by."""

    UNRESOLVED = enum.auto()
    LINK_OUT = enum.auto()
    COLON = enum.auto()
    UNSAFE = enum.auto()
    SECRETS = enum.auto()
    KEPT_OUT = enum.auto()


@dataclass(frozen=True)
class Refusal:
    """Why withheld keeps a path back: the rule, and what is said of it."""

    rule: Rule
    said: str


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
    (written, see link_out), nor one docker cannot take. Nor a directory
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


@dataclass
class HostMounts:
    """The one way a path of the host is mounted into a session, but for
    the directories it is given (roots): the git config and the files it
    includes, the statusline, and the parts of ~/.claude. Each is asked
    of withheld right before it is mounted, by what a session can write
    or could (written) and the globs of secrets (shadow), and kept with
    those mounted before it, with its source in sources for Placed of
    placed.py to look at again right before docker run: one that leads
    into a directory a session can write is the session's to swap for a
    link meanwhile.

    One that leads into a directory a session is given is that
    directory again, under another name. So what is read-only there
    (read_only, the paths protected and the directories mounted
    read-only) is read-only through it too, and what is hidden there
    (hidden) is hidden through it too, see mount. The same for one that
    holds such a directory, under where that is in it. A directory that
    leads into none is searched for files of secrets as those are, and
    what is found is hidden under where it is mounted, see _hidden_below,
    with the directories above it held in place where a session can
    write, see _held. Each with where it is on the host in placed_under,
    for Placed to look at again too.

    What is mounted of the launcher's own (the base, the history it keeps
    of a project, an empty directory) is no session's to point anywhere,
    and does not go through here."""

    host: Host
    written: Written = NOTHING_WRITTEN
    shadow: tuple[str, ...] = ()
    roots: tuple[str, ...] = ()
    read_only: tuple[str, ...] = ()
    hidden: Hidden = NO_SECRETS
    # The files hidden through a link at earlier launches, see remembered.py,
    # and those that are now, in what is searched here: a session can
    # remove the link, they are hidden again at the next launch
    linked_before: tuple[str, ...] = ()
    linked: list[str] = field(default_factory=list)
    args: list[Mount] = field(default_factory=list)
    mounted: list[tuple[str, str]] = field(default_factory=list)
    # Of each path mounted, what is hidden or held in place below it,
    # where it is on the host: a file of secrets, a directory covered, a
    # directory above either
    placed_under: list[tuple[str, str]] = field(default_factory=list)
    # How many mounts hide what is hidden under another name, see
    # _hidden_below, and how many hold the directories above it, see _held
    _hiding: int = field(default=0, init=False, repr=False)
    _holding: int = field(default=0, init=False, repr=False)

    @property
    def sources(self) -> list[str]:
        """The paths of the host mounted through here."""
        return [path for path, _ in self.mounted]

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
        when it is mounted. Read-only where it leads to what is read-only
        in the session, read-only wins as it does for a directory asked
        for both ways, and said. With what is hidden in it, see
        _hidden_below, but in the directories passed over, by their names
        in it, which whoever asks covers itself."""
        refused = self.refused(path, but)
        if refused is not None:
            return refused
        hidden = self._hidden_below(path, target, passed_over)
        if isinstance(hidden, Refusal):
            return hidden
        if "ro" not in options.split(","):
            options = self._read_only_wins(path, options)
        writable = "ro" not in options.split(",")
        self.args.append(bind(path, target, Origin.HOST, options))
        self.args += self._hide(path, target, hidden, writable=writable)
        self.mounted.append((path, target))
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
    ) -> Refusal | None:
        """Mount a part of the host's ~/.claude, by its name there, over
        its place in the session's. One that is a link is the user's,
        ~/.claude is no session's to write, and may lead anywhere a
        session may be given, elsewhere in ~/.claude too. Not through a
        link a session could have made, out of a directory it can write
        or could, nor to what no session is to have, the user's keys or
        the home: see withheld, which asks the rest as of any path of the
        host. With what is hidden in it, but in the directories passed
        over, see mount. What a session cannot go without (needed) ends
        the launch when it is kept back, see must_mount. Why another is,
        none when it is mounted."""
        path = os.path.join(self.host.claude_dir, name)
        target = f"{CONTAINER_CLAUDE}/{name}"
        but = (self.host.claude_dir,)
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
        return hidden_files_in(
            path,
            self.roots,
            self.shadow,
            frozenset(passed_over),
            self._hidden_count(),
            self.linked_before,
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
        not hidden there: the session would read it by its own name."""
        found = self._searched(path, [os.path.join(path, n) for n in passed_over])
        unhidden = [each for each in found.linked if self._unhidden(each)]
        if unhidden:
            said = (
                "a link in it named as a file of secrets leads to"
                f" {flat(unhidden[0])}, which is not hidden from a session"
            )
            return Refusal(Rule.SECRETS, said)
        if path in found.covered:
            return Refusal(Rule.UNRESOLVED, CANNOT_BE_LOOKED_INTO)
        self.linked += [each for each in found.linked if each not in self.linked]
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
        in placed_under by where it is on the host. Fatal past
        MOST_HIDDEN of them with those hidden already, see
        refuse_past_most: each is a mount."""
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
        self.placed_under += [
            (path, os.path.join(path, os.path.relpath(each, target)))
            for each in (*held, *below)
        ]
        holding = [
            bind(
                os.path.join(path, os.path.relpath(each, target)),
                each,
                Origin.INSIDE,
                "z",
            )
            for each in held
        ]
        return holding + hidden.args(self.host)

    def _held(self, path: str, target: str, hidden: Hidden) -> list[str]:
        """The directories between target and what is hidden under it of
        a path of the host mounted writable, each to be mounted on itself
        from the host, as _held_in_place of mounts.py holds those in a
        directory a session is given: a session cannot read what is
        hidden, but it could move a directory above it to where the next
        search does not go (see SHADOW_PRUNED_DIRS), and read it then.
        Not what is covered, or in it: one mount at a place, see
        Hidden.hides. Fatal past MOST_HELD of them with those held under
        what was mounted before, see refuse_past_most."""
        held: dict[str, None] = {}
        for each in (*hidden.files, *hidden.covered):
            directory = os.path.dirname(each)
            while is_under(directory, target):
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
    outer = [each for each in kept if not any(is_under(each, other) for other in kept)]
    shut = [*outer, *passed_over]
    return Hidden([f for f in dict.fromkeys(files) if not _within_any(f, shut)], outer)
