"""The files of secrets in what a session is given, hidden from it: each
read as empty, and a directory that could not be looked into for them
covered whole. Which names say secrets, see names_secrets, is a rule of
withheld.py too, for what of the host is mounted on its own, and what is
hidden in a directory of the host mounted on its own is found here by the
same rules, see hidden_files_in."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field

from ..docker import Mount, covering, hiding, refuse_past_most
from ..errors import Fatal
from ..events import flat
from ..files import CLOSED, GONE, private_dir
from ..notice import warn
from ..paths import is_within, resolved_within
from ..recording.procwatch.rules import folded, matched
from ..settings import Host, Settings

# The files of secrets, by their names: dotenv's, with those it is given
# for an environment (.env.local, .env-production, .env_local), direnv's
# (.envrc, .envrc.local), and the logins of netrc and of uploads to PyPI.
# Each with what an editor leaves next to it with its content: a copy
# (.netrc.bak, Vim's swap file .netrc.swp, Emacs's numbered backup
# .netrc.~1~), Emacs's backup (.netrc~) and what it saves as it goes
# (#.netrc#). No class of letters ([ab]): it leaves the watcher no marker
# to pass over the rest by, see Secrets.markers of procwatch
SHADOWED_NAMES = (
    *(".env", ".env.*", ".env-*", ".env_*", ".env~", "#.env*#"),
    *(".envrc", ".envrc.*", ".envrc~"),
    *(".netrc", ".netrc.*", ".netrc~", "#.netrc*#"),
    *(".pypirc", ".pypirc.*", ".pypirc~", "#.pypirc*#"),
)

SHADOW_EXEMPT = (".env.example", ".env.sample", ".env.template")
# As a name is held against them, see names_secrets
_EXEMPT_FOLDED = frozenset(folded(name) for name in SHADOW_EXEMPT)

SHADOW_PRUNED_DIRS = ("node_modules", ".git")
# No more files are hidden than this, with the directories covered,
# see refuse_past_most: a session can make any number of files of
# secrets
MOST_HIDDEN = 1000
# No more directories are held in place above them than this, in what a
# session is given, and again below what is mounted on its own, see
# refuse_past_most: a session can make a file of secrets as deep as a
# path goes
MOST_HELD = 2000
# The errors of where a link named as a file of secrets leads, when it
# leads nowhere: to what is gone (GONE of files.py, nothing is there to
# hide) or closed to the launcher (CLOSED, see openable), or round in a
# loop
LEADS_NOWHERE = GONE | CLOSED | {errno.ELOOP}


@dataclass(frozen=True)
class Hidden:
    """What a session is kept from of what it has mounted: the files of
    secrets, which read as empty, and the directories that could not be
    looked into for any, which hold nothing for it. With the files of
    secrets found through a link that leads to them, see _led_to, which a
    session can remove: hidden_files is told them again at the next
    launch, see remembered.py. Those in a directory that is covered too,
    which is no longer once it is opened again."""

    files: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)

    def hides(self, path: str) -> bool:
        """Whether a path is hidden, or in a directory that is covered:
        nothing else can be mounted there, docker takes one mount at a
        place, and none in what is covered, which is read-only."""
        return path in self.files or _in_covered(path, self.covered)

    def args(self, host: Host) -> list[Mount]:
        """The mounts that hide them."""
        hidden = [hiding(path) for path in self.files]
        if not self.covered:
            return hidden
        empty = empty_dir(host)
        return hidden + [covering(empty, path) for path in self.covered]


# What hides nothing, for what is asked with nothing hidden
NO_SECRETS = Hidden()


def _in_covered(path: str, covered: Sequence[str]) -> bool:
    """Whether a path is one of the directories covered, or in one."""
    return any(is_within(path, directory) for directory in covered)


def empty_path(host: Host) -> str:
    """Where empty_dir is."""
    return os.path.join(host.history_dir, "empty")


def empty_dir(host: Host) -> str:
    """A directory of the launcher's with nothing in it, to mount
    read-only over one that a session is not to see into."""
    return private_dir(empty_path(host))


def openable(directory: str) -> bool:
    """Whether a directory the launcher cannot look into is one a session
    could: the user's own, whose mode a session can change as the user
    can. Not another user's, which stays closed to both."""
    try:
        about = os.lstat(directory)
    except OSError:
        return False
    return stat.S_ISDIR(about.st_mode) and about.st_uid == os.getuid()


def names_secrets(name: str, patterns: Sequence[str]) -> bool:
    """Whether a file of that name is taken to hold secrets, by the name
    globs that are hidden, in any case and Unicode form (see matched):
    where the file system folds them, as macOS does, .ENV is the file
    dotenv reads as .env, and where it does not, a .ENV is hidden all the
    same. Not a template (see SHADOW_EXEMPT), in any case either."""
    if folded(name) in _EXEMPT_FOLDED:
        return False
    return matched(name, patterns) is not None


def _led_to(link: str, roots: Sequence[str]) -> list[str]:
    """Where a link that is named as a file of secrets leads, as a
    session has it: the secrets are in the file it points to, which is
    readable under a name of its own that says nothing, and is hidden in
    its place. By each mounted directory it is in. None for what is no
    plain file, and for what is in no mounted directory, which a session
    does not have. Fatal for what cannot be told to be either, see
    _not_looked_into."""
    real = os.path.realpath(link)
    found = [each for root in roots if (each := resolved_within(real, root))]
    if not found:
        return []
    try:
        plain = stat.S_ISREG(os.lstat(real).st_mode)
    except OSError as problem:
        if problem.errno in LEADS_NOWHERE:
            return []
        raise _not_looked_into(problem) from None
    return found if plain else []


def _not_looked_into(problem: OSError) -> Fatal:
    """What is said of a path that cannot be looked at for files of
    secrets, for another reason than that it is gone or closed: a path
    deeper than the system takes, for one, which a session can make, and
    which docker could not mount anything at either. Neither hidden nor
    covered, it would be the session's to read."""
    return Fatal(
        f"cannot tell what to hide in {flat(problem.filename)}"
        f" ({problem.strerror}), a session may have made it so: move or remove"
        " it for a session to start"
    )


def _secrets_in(
    root: str,
    roots: Sequence[str],
    patterns: Sequence[str],
    closed: dict[str, None],
    passed_over: Collection[str] = frozenset(),
) -> Iterator[tuple[str, bool]]:
    """The files of secrets in a mounted directory, as hidden_files has
    them, one at a time, and those links named as one lead to in any of
    the roots, each with whether it was found through a link. Not in the
    directories passed over, by their paths. What cannot be looked into
    is added to closed. Fatal for a directory that cannot be listed for
    another reason than that it is closed or gone, see
    _not_looked_into."""

    def not_listed(problem: OSError) -> None:
        if problem.errno in GONE:
            return
        if problem.errno not in CLOSED or not isinstance(problem.filename, str):
            raise _not_looked_into(problem)
        closed[problem.filename] = None

    for directory, subdirs, files in os.walk(root, onerror=not_listed):
        if not os.access(directory, os.X_OK):
            # Listed, and not to be entered: neither what its files are
            # nor what is below it can be told
            closed[directory] = None
            subdirs[:] = []
            continue
        subdirs[:] = sorted(
            d
            for d in subdirs
            if d not in SHADOW_PRUNED_DIRS
            and os.path.join(directory, d) not in passed_over
        )
        for name in sorted(files):
            if not names_secrets(name, patterns):
                continue
            path = os.path.join(directory, name)
            try:
                found, through_a_link = _to_hide(path, roots)
            except OSError as problem:
                if problem.errno not in CLOSED:
                    raise _not_looked_into(problem) from None
                # Closed since it was listed, as above
                closed[directory] = None
                subdirs[:] = []
                break
            yield from ((each, through_a_link) for each in found)


def _to_hide(path: str, roots: Sequence[str]) -> tuple[list[str], bool]:
    """What hiding the secrets at a path takes, and whether they are
    reached through a link: the file itself, or what a link there leads
    to, see _led_to. Nothing for what is neither, or gone since it was
    listed, by a build or another session. OSError for what cannot be
    told, whoever asks says what that makes of it."""
    try:
        mode = os.lstat(path).st_mode
    except OSError as problem:
        if problem.errno in GONE:
            return [], False
        raise
    if stat.S_ISREG(mode):
        return [path], False
    if stat.S_ISLNK(mode):
        return _led_to(path, roots), True
    return [], False


def _hidden_again(path: str, roots: Sequence[str]) -> list[str]:
    """Where a file that was hidden through a link at an earlier launch
    is in the roots, as long as it is there, see _to_hide: it can be in
    none of them at this launch. One in a directory closed to the
    launcher is hidden where it was, it cannot be told to be gone. Fatal
    for one in reach that cannot be looked at otherwise, see
    _not_looked_into."""
    if not any(resolved_within(path, root) for root in roots):
        return []
    try:
        found, _ = _to_hide(path, roots)
    except OSError as problem:
        if problem.errno not in CLOSED:
            raise _not_looked_into(problem) from None
        found = [path]
    return [
        inside
        for each in found
        for root in roots
        if (inside := resolved_within(each, root))
    ]


def _refuse_past_most_hidden(
    hidden: dict[str, None], closed: dict[str, None], root: str = "", before: int = 0
) -> None:
    """Fatal for more files to hide, with the directories that cannot be
    looked into and those hidden before them (before), than MOST_HIDDEN,
    the last found named, and the mounted directory they were found in,
    when they were found in one."""
    if not hidden and not closed:
        return
    last = next(reversed(closed or hidden))
    where = f" in {flat(root)}," if root else ""
    refuse_past_most(
        before + len(hidden) + len(closed),
        MOST_HIDDEN,
        "files of secrets to hide and directories that cannot be looked into,"
        f"{where} {flat(last)} among them",
    )


@dataclass
class _Found:
    """What a search for files of secrets has found so far, each by its
    path in the order found: the files to hide, those of them found
    through a link, and the directories that cannot be looked into. With
    how many were hidden before the search (before), which count with
    them towards MOST_HIDDEN."""

    before: int = 0
    files: dict[str, None] = field(default_factory=dict)
    linked: dict[str, None] = field(default_factory=dict)
    closed: dict[str, None] = field(default_factory=dict)

    def search(
        self,
        root: str,
        roots: Sequence[str],
        patterns: Sequence[str],
        passed_over: Collection[str] = frozenset(),
    ) -> None:
        """Add what is found in a mounted directory, see _secrets_in.
        Fatal past MOST_HIDDEN, as soon as it is."""
        found = _secrets_in(root, roots, patterns, self.closed, passed_over)
        for path, through_a_link in found:
            self.files[path] = None
            if through_a_link:
                self.linked[path] = None
            self.refuse_past_most(root)
        self.refuse_past_most(root)

    def hide_again(
        self,
        linked_before: Sequence[str],
        roots: Sequence[str],
        passed_over: Collection[str] = frozenset(),
    ) -> None:
        """Add the files hidden through a link at an earlier launch that
        are in the roots and still there, see _hidden_again: a session can
        remove the link, the file is no less one of secrets for it. Not
        those in the directories passed over, by their paths. Each is a
        mount too, with all found before it, see refuse_past_most."""
        for before in linked_before:
            if any(is_within(before, skipped) for skipped in passed_over):
                continue
            again = dict.fromkeys(_hidden_again(before, roots))
            self.files.update(again)
            self.linked.update(again)
        self.refuse_past_most()

    def refuse_past_most(self, root: str = "") -> None:
        """Fatal past MOST_HIDDEN, see _refuse_past_most_hidden."""
        _refuse_past_most_hidden(self.files, self.closed, root, self.before)

    def hidden(self) -> Hidden:
        """What is hidden of it: the files, and the directories that
        cannot be looked into that a session could open, which are
        hidden whole, and said. Not the files in those, one mount at a
        place, see Hidden.hides."""
        covered = [directory for directory in self.closed if openable(directory)]
        if covered:
            warn(
                "these directories cannot be looked into for files of secrets"
                " to hide, which a session can have made so: they hold nothing"
                " for this session",
                *(f"  {directory}" for directory in covered),
                "Make them yours to read again (chmod u+rx) for a session to"
                " see into them.",
            )
        files = [path for path in self.files if not _in_covered(path, covered)]
        return Hidden(files, covered, list(self.linked))


def hidden_files(
    settings: Settings,
    roots: Sequence[str],
    linked_before: Sequence[str] = (),
) -> Hidden:
    """What to shadow in the directories a session is given (roots, see
    mounted_dirs of mounts.py): .env files (and direnv's .envrc, which
    commonly exports secrets, plus .netrc and .pypirc, which hold nothing
    but credentials), and what editors leave of them, see SHADOWED_NAMES,
    so they are never visible inside the container, by their names in
    any case, see names_secrets. Template
    files (.env.example and friends) stay readable, they exist to be read
    and hold no secrets. Regular files only: a .env directory (some
    virtualenvs) cannot take a /dev/null bind mount and would abort the
    run. Of a link under such a name, the file it leads to, see _led_to,
    and of those hidden through a link at an earlier launch (linked_before)
    those that are still there: a session can remove the link, the file
    is no less one of secrets for it.
    CLAUDE_AIRLOCK_SHADOW adds name globs, e.g. "*.pem:.npmrc". The
    whole tree is walked on purpose, pruning more directories would be
    faster but could leave a real secret visible.

    A directory that cannot be looked into is not passed over: a session
    can take the right to list one away, for the file in it to go
    unhidden at the next launch, and give it back then. One a session
    could open is hidden whole instead, and said. One that cannot be
    looked into for another reason ends the launch, a path deeper than
    the system takes for one, see _not_looked_into.

    Fatal past MOST_HIDDEN of them, files and directories together: they
    could not all be hidden, and a session started with them in reach
    would read them."""
    patterns = SHADOWED_NAMES + settings.shadow
    # By path, in the order found: a directory mounted next to the project
    # can be inside it, and docker refuses to mount twice at one place
    found = _Found()
    for root in roots:
        found.search(root, roots, patterns)
    found.hide_again(linked_before, roots)
    return found.hidden()


def hidden_files_in(
    directory: str,
    roots: Sequence[str],
    shadow: Sequence[str] = (),
    passed_over: Collection[str] = frozenset(),
    before: int = 0,
    linked_before: Sequence[str] = (),
) -> Hidden:
    """What hidden_files hides, by its rules, in a directory of the host
    mounted on its own that is none of the directories a session is
    given (roots), nor in one: a part of ~/.claude, through HostMounts
    of withheld.py. The files of secrets in it, by the names of
    SHADOWED_NAMES and the globs of shadow, and of a link under such a
    name the file it leads to, in the directory or in the roots, which a
    session has too. The directories in it that cannot be looked into,
    those a session could open hidden whole, and said. But not in the
    directories passed over, by their paths, which whoever asks covers
    itself. With those hidden through a link at an earlier launch
    (linked_before) that are in the directory, as hidden_files has them.
    Each where it is on the host, for whoever asks to hide where the
    directory is mounted. Fatal past MOST_HIDDEN, with those hidden
    before (before), and for what cannot be looked into otherwise, as
    hidden_files is."""
    found = _Found(before)
    patterns = (*SHADOWED_NAMES, *shadow)
    found.search(directory, (directory, *roots), patterns, passed_over)
    found.hide_again(linked_before, (directory,), passed_over)
    return found.hidden()
