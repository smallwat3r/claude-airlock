"""The files of secrets in what a session is given, hidden from it: each
read as empty, and a directory that could not be looked into for them
covered whole. Which names say secrets, see names_secrets, is a rule of
withheld.py too, for what of the host is mounted on its own, and what is
hidden in a directory of the host mounted on its own is found here by the
same rules, see hidden_files_in."""

from __future__ import annotations

import errno
import os
import shlex
import stat
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from ...docker import Mount, covering, hiding, refuse_past_most
from ...errors import Fatal
from ...events import flat
from ...files import CLOSED, GONE, private_dir
from ...notice import warn
from ...paths import is_under, is_within, resolved_within
from ...recording.procwatch.rules import folded, matched
from ...settings import Host, Settings

# The files of secrets, by their names: dotenv's, with those it is given
# for an environment (.env.local, .env-production, .env_local), direnv's
# (.envrc, .envrc.local), and the logins of netrc and of uploads to PyPI.
# Each with what an editor leaves next to it with its content: a copy
# (.netrc.bak, Vim's swap file .netrc.swp, Emacs's numbered backup
# .netrc.~1~), Emacs's backup (.netrc~) and what it saves as it goes
# (#.netrc#), and Vim's undo file, which has a dot put ahead of the name
# where its swap file has none (..netrc.un~, ..env* takes direnv's too).
# No class of letters ([ab]): it leaves the watcher no marker to pass
# over the rest by, see Secrets.markers of procwatch. Those of dotenv and
# direnv apart, what a tool on the host loads into the environment of
# what it runs, which the check of a session watches too, see
# is_environment_file of build_files.py
ENVIRONMENT_NAMES = (
    *(".env", ".env.*", ".env-*", ".env_*", ".env~", "#.env*#", "..env*"),
    *(".envrc", ".envrc.*", ".envrc~"),
)
# What each of those has in what it folds to, see folded
ENVIRONMENT_MARK = ".env"
SHADOWED_NAMES = (
    *ENVIRONMENT_NAMES,
    *(".netrc", ".netrc.*", ".netrc~", "#.netrc*#", "..netrc*"),
    *(".pypirc", ".pypirc.*", ".pypirc~", "#.pypirc*#", "..pypirc*"),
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
# hide) or closed to the launcher (CLOSED, see to_cover), or round in a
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
    which is no longer once it is opened again. Of the files, those hidden
    only because an earlier launch found a link to them, the link gone
    (again), and of those found through a link at this launch the link to
    each (led_by)."""

    files: list[str] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    again: list[str] = field(default_factory=list)
    led_by: dict[str, str] = field(default_factory=dict)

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


def empty_dir(host: Host) -> str:
    """A directory of the launcher's with nothing in it, to mount
    read-only over one that a session is not to see into, made as
    needed."""
    return private_dir(host.state.empty_dir)


def to_cover(directory: str, root: str) -> str | None:
    """What to cover of a directory found closed to the launcher in a
    mounted directory (root), as it is now: the directory, when it is the
    user's own, whose mode a session can change as the user can. None for
    another user's, which stays closed to both. One that cannot be looked
    at any more is in a directory closed since, which a session that runs
    meanwhile can do for the one below to go uncovered: the nearest
    directory above it that can be looked at is taken instead, by the
    same rule, as long as it is in root. Fatal for the rest, see
    _closed_since: what is not as it was found, a session can have moved
    it aside with what it holds."""
    here = directory
    while True:
        try:
            about = os.lstat(here)
        except OSError as problem:
            if problem.errno in GONE:
                raise _closed_since(directory, f"{flat(here)} is gone") from None
            if problem.errno not in CLOSED:
                raise _not_looked_into(problem) from None
            if not is_under(here, root):
                said = f"nothing up to {flat(root)} can be looked at"
                raise _closed_since(directory, said) from None
            here = os.path.dirname(here)
            continue
        if not stat.S_ISDIR(about.st_mode):
            raise _closed_since(directory, f"{flat(here)} is no directory")
        return here if about.st_uid == os.getuid() else None


def _closed_since(directory: str, now: str) -> Fatal:
    """What is said of a directory found closed to the launcher that is
    not as it was found by the time it is covered (now): nothing would
    hide what it holds."""
    return Fatal(
        f"cannot tell what to hide in {flat(directory)}: it was closed to the"
        f" launcher, and {now} now, a session that runs meanwhile may have made"
        " it so. Launch again once it is as it was"
    )


def _closed_needed(root: str) -> Fatal:
    """What is said of a mounted directory a session cannot go without,
    the project, that cannot be looked into from its own root: hidden
    whole, the session would have nothing of it, and mounted as it is,
    nothing in it would be hidden."""
    return Fatal(
        f"cannot look into {flat(root)} for files of secrets to hide, a session"
        " may have made it so: make it yours to use again (chmod u+rwx"
        f" {shlex.quote(flat(root))}) for a session to start"
    )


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
    closed: dict[str, str],
    passed_over: Collection[str] = frozenset(),
) -> Iterator[tuple[str, str]]:
    """The files of secrets in a mounted directory (root), as hidden_files
    has them, one at a time, and those links named as one lead to in any
    of the roots, each with the link it was found through, empty for
    none. Not in the directories passed over, by their paths. What cannot
    be looked into is added to closed, with root. Fatal for a directory
    that cannot be listed for another reason than that it is closed or
    gone, see _not_looked_into."""

    def not_listed(problem: OSError) -> None:
        if problem.errno in GONE:
            return
        if problem.errno not in CLOSED or not isinstance(problem.filename, str):
            raise _not_looked_into(problem)
        closed[problem.filename] = root

    for directory, subdirs, files in os.walk(root, onerror=not_listed):
        if not os.access(directory, os.X_OK):
            # Listed, and not to be entered: neither what its files are
            # nor what is below it can be told
            closed[directory] = root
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
                closed[directory] = root
                subdirs[:] = []
                break
            link = path if through_a_link else ""
            yield from ((each, link) for each in found)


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


# What names the record of the files hidden through a link, see
# remembered.py, when whoever asks does not
RECORD = "the launcher's remembered.json"


@dataclass
class _Found:
    """What a search for files of secrets has found so far, each by its
    path in the order found: the files to hide, those of them found
    through a link with the link to each where it was found at this
    launch (linked), those hidden only because an earlier launch found
    them so (again, see hide_again), and the directories that cannot be
    looked into, each with the mounted directory it was found in. With
    how many were hidden before the search (before), which count with
    them towards MOST_HIDDEN, where the files hidden through a link are
    kept (record), see remembered.py, and the mounted directories a
    session cannot go without (needed), which are never hidden whole,
    see hidden."""

    before: int = 0
    record: str = RECORD
    needed: Collection[str] = ()
    files: dict[str, None] = field(default_factory=dict)
    linked: dict[str, str] = field(default_factory=dict)
    again: dict[str, None] = field(default_factory=dict)
    closed: dict[str, str] = field(default_factory=dict)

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
        for path, link in found:
            self.files[path] = None
            if link:
                self.linked.setdefault(path, link)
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
        remove the link, the file is no less one of secrets for it. Those
        that no search found are hidden only for that (again). Not those
        in the directories passed over, by their paths. Each is a mount
        too, with all found before it, see refuse_past_most."""
        for before in linked_before:
            if any(is_within(before, skipped) for skipped in passed_over):
                continue
            for each in _hidden_again(before, roots):
                if each not in self.files:
                    self.files[each] = None
                    self.again[each] = None
                self.linked.setdefault(each, "")
        self.refuse_past_most()

    def refuse_past_most(self, root: str = "") -> None:
        """Fatal for more files to hide, with the directories that cannot
        be looked into and those hidden before them (before), than
        MOST_HIDDEN (see refuse_past_most of docker.py), the last found
        named, and the mounted directory it was found in (root), when it
        was found in one. Of those hidden only because an earlier launch
        found them so, how many, and where to forget those that hold no
        secrets: a session can have left a link to each, for the files of
        the user's it chose to be read as empty, and the launch to end."""
        count = self.before + len(self.files) + len(self.closed)
        if count <= MOST_HIDDEN:
            return
        last = next(reversed(self.again or self.closed or self.files))
        where = f" in {flat(root)}," if root else ""
        what = (
            "files of secrets to hide and directories that cannot be looked"
            f" into,{where} {flat(last)} among them"
        )
        if self.again:
            what += (
                f", {len(self.again)} of them hidden only because"
                f" hidden_through_links in {flat(self.record)} names them, remove"
                " there the paths of files that hold no secrets"
            )
        refuse_past_most(count, MOST_HIDDEN, what)

    def hidden(self) -> Hidden:
        """What is hidden of it: the files, and the directories that
        cannot be looked into that a session could open, which are
        hidden whole, and said, see to_cover. Not the files in those, nor
        a directory in another, one mount at a place, see Hidden.hides.
        Fatal for one that is a directory a session cannot go without,
        see _closed_needed."""
        covering: dict[str, str] = {}
        for directory, root in self.closed.items():
            cover = to_cover(directory, root)
            if cover is None:
                continue
            if cover in self.needed:
                raise _closed_needed(cover)
            covering.setdefault(cover, directory)
        covered = [
            each
            for each in covering
            if not any(is_under(each, other) for other in covering)
        ]
        if covered:
            warn(
                "these directories cannot be looked into for files of secrets"
                " to hide, which a session can have made so: they hold nothing"
                " for this session",
                *(_covered_line(each, covering[each]) for each in covered),
                "Make them yours to read again (chmod u+rx) for a session to"
                " see into them.",
            )
        files = [path for path in self.files if not _in_covered(path, covered)]
        say_more_names(files, "hidden", "reads")
        return Hidden(
            files,
            covered,
            list(self.linked),
            [path for path in self.again if not _in_covered(path, covered)],
            {path: link for path, link in self.linked.items() if link},
        )


def say_more_names(paths: Iterable[str], kept: str, done: str) -> None:
    """Say which of some files have more than one name (hard links), a
    stat each: a mount holds a name, not a file, so what it keeps a
    session from (kept, hidden or read-only) holds under that name alone,
    and a session that is given another does there what it is kept from
    (done, reads or writes). Where the others are cannot be told, in what
    a session is given for all the launcher knows. Nothing when none has
    more, nor of what is no plain file."""
    more: dict[str, int] = {}
    for path in dict.fromkeys(paths):
        try:
            about = os.stat(path)
        except OSError:
            continue
        if stat.S_ISREG(about.st_mode) and about.st_nlink > 1:
            more[path] = about.st_nlink
    if not more:
        return
    one = len(more) == 1
    warn(
        f"{'this file is' if one else 'these files are'} {kept} in this session"
        f" under the {'name' if one else 'names'} below alone,"
        f" {'a file' if one else 'each a file'} of more than one name (a hard"
        f" link): a session given another name of {'it' if one else 'one'}"
        f" {done} it there",
        *(f"  {path}, {names} names" for path, names in more.items()),
        f"Copy {'it' if one else 'each'} and move the copy over it, for it to"
        " have a name of its own.",
    )


def _covered_line(directory: str, found: str) -> str:
    """The line that names a directory covered, with the one found closed
    in it when that is another, see to_cover."""
    if directory == found:
        return f"  {directory}"
    return f"  {directory}, closed since {found} was found closed in it"


def hidden_files(
    settings: Settings,
    roots: Sequence[str],
    linked_before: Sequence[str] = (),
    record: str = RECORD,
    needed: Collection[str] = (),
) -> Hidden:
    """What to shadow in the directories a session is given (roots, see
    mounted_dirs of extra_dirs.py): .env files (and direnv's .envrc, which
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
    is no less one of secrets for it. Those are kept in record, see
    remembered.py, which is named when they are too many.
    CLAUDE_AIRLOCK_SHADOW adds name globs, e.g. "*.pem:.npmrc". The
    whole tree is walked on purpose, pruning more directories would be
    faster but could leave a real secret visible.

    A directory that cannot be looked into is not passed over: a session
    can take the right to list one away, for the file in it to go
    unhidden at the next launch, and give it back then. One a session
    could open is hidden whole instead, and said, or the directory above
    it that a session closed since, see to_cover: one of the roots too,
    whose own mount is then left out, see extra_dir_args of
    extra_dirs.py. But for one of the roots a session cannot go without
    (needed, the project), which ends the launch, see _closed_needed.
    One that cannot be looked into for another reason ends the launch,
    a path deeper than the system takes for one, see _not_looked_into.

    Fatal past MOST_HIDDEN of them, files and directories together: they
    could not all be hidden, and a session started with them in reach
    would read them."""
    patterns = SHADOWED_NAMES + settings.shadow
    # By path, in the order found: a directory mounted next to the project
    # can be inside it, and docker refuses to mount twice at one place
    found = _Found(record=record, needed=needed)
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
    record: str = RECORD,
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
    (linked_before) that are in the directory, as hidden_files has them
    from record.
    Each where it is on the host, for whoever asks to hide where the
    directory is mounted. Fatal past MOST_HIDDEN, with those hidden
    before (before), and for what cannot be looked into otherwise, as
    hidden_files is."""
    found = _Found(before, record)
    patterns = (*SHADOWED_NAMES, *shadow)
    found.search(directory, (directory, *roots), patterns, passed_over)
    found.hide_again(linked_before, (directory,), passed_over)
    return found.hidden()
