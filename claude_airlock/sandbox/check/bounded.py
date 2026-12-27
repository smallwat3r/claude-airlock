"""Looking at what a session can write without being made to look
forever: hashing files, listing trees and finding the git directories of
submodules, each within a bound. Any number of files, of any size and at
any depth, is a session's to make, and the check of what it left behind
(see tamper.py) must end.

What a bound leaves out is never left unsaid. A look that was cut says so
in what it gives back (see Bounded), or in the Look of all the looks of a
fingerprint (see Look.into), for whoever asked to pass on: into a
fingerprint, where it shows as a change when a session made it so.

A bound on each look does not bound them all: a few megabytes written the
right way, the same files linked into a thousand directories, can be
looked at for hours. So all the looks of a check at one time, as a
session starts or once it is over, take from one budget of work (see
check_budget), counted the same both times, but for what follows the
imports of instructions, which has counts of its own (see
MOST_IMPORT_BYTES), and a deadline is the backstop for what no count
foresaw. What the deadline cut is said as such, see NOT_ALL_LOOKED_AT."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import islice
from operator import attrgetter
from typing import NamedTuple

from ...budget import Budget, Spent
from ...files import GONE, open_plain
from ...paths import is_strictly_under, is_within

# No more of a file than this is read. Which files are hashed is partly up
# to the session, and one could be made as large as the disk.
HASHED_BYTES = 64 * 1024 * 1024
# Nor more than this of all the files of one fingerprint: past it a file
# is told from one written since as file_stamp does, without reading it
MOST_HASHED_BYTES = 1024 * 1024 * 1024
# No more files of one tree are watched than this, of a tree whose files
# are hashed and of one whose files are only told apart (the plugins,
# thousands of files as they come): a session can write any number
MOST_TREE_FILES = 5000
MOST_STAMPED_FILES = 100_000
# Nor the submodules of more than this many git directories
MOST_MODULES = 1000
# No more than this is looked at for one fingerprint, of all of its trees
# and git directories together: the files found, the directories looked
# into for them and the git directories whose config and hooks are read.
# Each of those has a bound of its own, and the bounds multiply: a session
# can make a thousand submodules with two hundred working trees each, all
# with hooks, for the check to list for days. See Look.
MOST_WATCHED = 20_000
# Nor is git run more than this many times for one fingerprint, to list a
# config: each run is a process, and a session can have every git
# directory it makes include a hundred configs
MOST_GIT_RUNS = 1000
# The work of all the looks of the check at one time, see check_budget.
# The bytes read to be parsed, of the settings files whose commands are
# split into words and of what git lists of a config: those of a project
# come to a megabyte or two at most, and 32 MB of commands take shlex some
# 15 seconds here, in short words or quoted ones (see words.py).
MOST_PARSED_BYTES = 32 * 1024 * 1024
# And its steps: each directory listed and each entry of it, each word of
# a command tried for a path, each a stat or two. A large repository with
# what its builds leave lists a few hundred thousand entries, and two
# million steps take no more than 15 seconds here. What is found within
# them is then hashed within the bounds of hash_files, which a count of
# the work does not cut.
MOST_STEPS = 2_000_000
# What each fingerprint may take to follow what files of instructions
# import, apart from the work of the rest (see Look): the bytes of those
# files with those of the paths they are read to name, and the paths tried.
# What is in such a file is whoever wrote the project's to choose, or a
# session's, and it can spell any number of paths, for none of the hooks
# and the build files to be looked at. All the CLAUDE.md files of a
# project with what they import come to a few megabytes at most, and
# either count takes no more than some 15 seconds here, or 30 where each
# path goes down as many directories as one can.
MOST_IMPORT_BYTES = 16 * 1024 * 1024
MOST_IMPORT_STEPS = 500_000
# And its deadline, a backstop for what no count foresaw (a slow file
# system, git made to wait), well above the minute the counts above and
# those of the looks (MOST_GIT_RUNS, MOST_HASHED_BYTES) allow at most, and
# the second a check of a large project takes. The check is not given up
# for it: what it did not get to by then is said, see NOT_ALL_LOOKED_AT.
CHECK_SECONDS = 300
# What a fingerprint has in the place of a hash for what it does not
# watch, by a name that says what that is
UNWATCHED = "unwatched"
# What a fingerprint has ahead of the stamp of a file, see file_stamp, in
# the place of its hash, for a file it tells from one written since
# without reading it
NOT_READ = "not read: "
# What a fingerprint has by this name, with why, when its look was cut
# by the deadline of the check: what it did not get to is not in it, and
# a clock cuts the look at the start of a session and the one at its end
# at different places, so that is neither a change nor the absence of
# one. Two fingerprints are then compared on what both have, and the
# check is said to be not all made, see differing of tampered.py.
NOT_ALL_LOOKED_AT = "not all looked at"


def check_budget() -> Budget:
    """The budget of the work of the check at one time, as a session
    starts or once it is over, taken from by all of its looks, of every
    fingerprint (see Look): one budget for the whole, as the bound is on
    the whole. Made as that work begins, its deadline counts from there."""
    return Budget(CHECK_SECONDS, most_bytes=MOST_PARSED_BYTES, most_steps=MOST_STEPS)


# How the entry of what a count left out ends, see Bounded
LEFT_OUT = ", the rest"
# No more of a fingerprint is kept than this, its paths and what it has
# of each as a pending check writes them: a session can make every path
# that is watched 4 kB long, and the check of a session that runs is read
# whole by every launch of every project. All the counts at their most,
# with paths of a usual length, come to some 20 MB.
MOST_FINGERPRINT_BYTES = 32 * 1024 * 1024
# What comes between a path and what is said of it, in the entry of a
# fingerprint for what of the path is no file of its own: a part of the
# config the sandboxed sessions share (see shared_part of
# shared_config.py), a directory that cannot be looked into (see
# closed_entry), what of a tree is past a count
SAID_OF = ": "


def entry_within(entry: str, root: str) -> bool:
    """Whether an entry of a fingerprint is of what is within a root: a
    path within it, or what is said of the root itself by its path, see
    SAID_OF."""
    return is_within(entry, root) or entry.startswith(root + SAID_OF)


def within_bytes(fingerprint: dict[str, str]) -> dict[str, str]:
    """A fingerprint in no more than MOST_FINGERPRINT_BYTES as a pending
    check writes it, see PendingCheck of tamper.py: its entries in their
    order up to that, and the rest said to be left out, as what is past
    a count is, see left_out. The counts bound how many paths it has,
    not how long each is. With why its look was cut, when it was, see
    NOT_ALL_LOOKED_AT, whatever its place: what the fingerprints are
    compared by. The fingerprint itself when it is within the bound."""
    size = 0
    kept: dict[str, str] = {}
    for path, stamp in fingerprint.items():
        size += len(json.dumps(path)) + len(json.dumps(stamp))
        if size > MOST_FINGERPRINT_BYTES:
            break
        kept[path] = stamp
    else:
        return fingerprint
    past = f"more than {MOST_FINGERPRINT_BYTES >> 20} MB of paths to watch"
    kept[past + LEFT_OUT] = UNWATCHED
    if NOT_ALL_LOOKED_AT in fingerprint:
        kept[NOT_ALL_LOOKED_AT] = fingerprint[NOT_ALL_LOOKED_AT]
    return kept


def left_out(fingerprint: dict[str, str]) -> list[str]:
    """What a fingerprint says it left out past a count, in the order of
    the names: a tree, a list or a chain larger than is watched. Not a
    directory that could not be looked into, see closed_entry."""
    return sorted(
        path
        for path, stamp in fingerprint.items()
        if stamp == UNWATCHED and path.endswith(LEFT_OUT)
    )


def closed_entry(directory: str) -> str:
    """What a fingerprint has, as unwatched, for a directory that is there
    and cannot be looked into: a session can take the right to list one
    away, and what it left there is found by its name all the same, by
    make, git and Claude. Said where it is, so one it closed shows as a
    change, and one that was so already does not."""
    return f"{directory}{SAID_OF}cannot be looked into, what is in it"


@dataclass(frozen=True)
class Bounded:
    """What a look within a bound found, and what it left out: the
    paths, and how the rest is said when there was more than the bound
    takes, empty when that is all there is. The two go together: the
    paths are had through into, which says the rest where a change to it
    will show."""

    found: list[str]
    rest: str = ""
    # The directories that could not be looked into, see closed_entry
    closed: tuple[str, ...] = ()

    @property
    def cut(self) -> bool:
        """Whether there was more than was looked at."""
        return bool(self.rest)

    def into(self, fingerprint: dict[str, str]) -> list[str]:
        """What was found, with what was left out said in a fingerprint
        as unwatched: a session that made a tree larger than is watched,
        for a file to be lost in, has that show as a change, and so does
        one that closed a directory of it."""
        if self.rest:
            fingerprint[self.rest] = UNWATCHED
        for directory in self.closed:
            fingerprint[closed_entry(directory)] = UNWATCHED
        return self.found


class _Budget:
    """How many more of one kind a fingerprint may take, none for no
    bound, and whether it refused one: what is past the bound is then
    said, see Look.into."""

    def __init__(self, most: int | None) -> None:
        self.most = most
        self._left = most
        self.refused = False

    @property
    def spent(self) -> bool:
        """Whether nothing more may be taken."""
        return self._left is not None and self._left <= 0

    def any_left(self) -> bool:
        """Whether more may be taken, without taking any: when not, it is
        refused as take refuses it."""
        if self.spent:
            self.refused = True
        return not self.spent

    def take(self) -> bool:
        """Whether one more may be taken, which then it is."""
        if not self.any_left():
            return False
        if self._left is not None:
            self._left -= 1
        return True


class Look:
    """What one fingerprint may still look at, and what it looked at
    already: no more than most of what is watched (see MOST_WATCHED) and
    runs of git (see MOST_GIT_RUNS), none for no such bound, and what is
    past either is said at the end, see into. All of it within the work
    of the check it is a part of (see check_budget), which it shares with
    the other looks of that check, none for a look that is no part of
    one: no more steps (a directory listed and its entries, a word tried
    for a path) and bytes parsed than that has, and no later than its
    deadline. Once that is spent nothing more is looked for, so that a
    count cuts the look at the same place at the start and at the end of
    a session, and what was found is hashed but past the deadline, see
    in_time. What follows the imports of instructions takes from counts of
    its own (imports), with the same deadline. The directories listed, by
    where each is, so that one reached by several paths, the hooks of
    every working tree of a repository through a link say, is listed once.
    And what git said of each config, by its path, so that one is listed
    once however often it is asked about, but for one that says too much
    to be kept (see git_listing of git_config.py). Taken anew for each
    fingerprint, in the same order at the start and at the end of a
    session: the same are past a bound both times, unless a session
    changed what comes before them."""

    def __init__(
        self, work: Budget | None, most: int | None = None, runs: int | None = None
    ) -> None:
        self._work = work
        self._watched = _Budget(most)
        self._runs = _Budget(runs)
        self.listed: set[str] = set()
        # What follows the imports of instructions, see MOST_IMPORT_BYTES:
        # this look, but for a fingerprint's
        self.imports: Look = self
        self.said: dict[str, bytes | None] = {}

    @classmethod
    def of_a_fingerprint(cls, work: Budget) -> Look:
        look = cls(work, MOST_WATCHED, MOST_GIT_RUNS)
        look.imports = cls(work.apart(MOST_IMPORT_BYTES, MOST_IMPORT_STEPS))
        return look

    def apart(self) -> Look:
        """A look of its own, for a tree bounded by a count of its own
        (the memory, the plugins), within the same work."""
        return Look(self._work)

    def going(self) -> bool:
        """Whether the work may go on, without taking any of it."""
        return self._work is None or self._work.take()

    def take(self) -> bool:
        """Whether one more may be looked at, which then it is."""
        return self.going() and self._watched.take()

    def any_left(self) -> bool:
        """Whether more may be looked at, without taking any, see
        _Budget.any_left."""
        return self.going() and self._watched.any_left()

    def run(self) -> bool:
        """Whether git may be run once more, which then it is."""
        return self.going() and self._runs.take()

    def step(self, steps: int = 1) -> bool:
        """Whether one more step of the work may be done, a word tried
        for a path, or so many at once, which then they are."""
        return self._work is None or self._work.take(steps=steps)

    def in_time(self) -> bool:
        """Whether what was found may still be hashed or stamped: not
        once the deadline of the work cut it, after which what is read
        would be no part of the same look taken again. Past a count of
        the work it may: what was found before it is the same each time,
        and is read within bounds of its own, see hash_files."""
        if self._work is None:
            return True
        # Takes nothing, and has the deadline noticed while it is not spent
        self._work.take()
        return self._work.spent in (None, Spent.BYTES, Spent.STEPS)

    def parse(self, size: int) -> bool:
        """Whether so many more bytes may be parsed, of a settings file,
        a file of instructions or what git lists of a config, which then
        they are. Asked before they are: a piece past what is left is not
        parsed at all."""
        return self._work is None or self._work.take(size=size)

    def listing(self, directory: str, most: int) -> Listing | None:
        """What a directory holds, as listed has it, the directory and
        each of its entries a step of the work. None once the work can
        take no more, when nothing of it is to be looked at."""
        if not self.going():
            return None
        found = listed(directory, most)
        if self._work is not None and not self._work.take(steps=1 + len(found.entries)):
            return None
        return found

    def into(self, fingerprint: dict[str, str]) -> None:
        """Say in a fingerprint, as unwatched, what is past the bounds:
        one entry for what was not looked at, however many trees and git
        directories that cut, and one for the configs git was not run
        for, whose includes and the hooks they name are not watched. Each
        once the look refused one of its kind. Of the work, the count it
        went past, or the deadline it was cut by, see NOT_ALL_LOOKED_AT,
        and of that of the imports, which has the same deadline, the
        count."""
        if self._watched.refused:
            past = f"more than {self._watched.most} files and git directories"
            fingerprint[past + LEFT_OUT] = UNWATCHED
        if self._runs.refused:
            past = f"more than {self._runs.most} git configs, what they include"
            fingerprint[past + LEFT_OUT] = UNWATCHED
        if self._work is not None:
            _work_into(self._work, fingerprint)
        followed = None if self.imports is self else self.imports._work
        if followed is not None and followed.spent in (Spent.BYTES, Spent.STEPS):
            past = f"what instructions import, {followed.said()}"
            fingerprint[past + LEFT_OUT] = UNWATCHED


def _work_into(work: Budget, fingerprint: dict[str, str]) -> None:
    """Say in a fingerprint what the work of the check left out, once it
    is spent: past a count, what is after it as unwatched, as the bounds
    of a look are said. Past the deadline, or stopped, why, by the name
    of NOT_ALL_LOOKED_AT: what no count cut is not in a fingerprint taken
    the same way again."""
    spent = work.spent
    if spent is Spent.BYTES:
        past = f"settings and git configs to read, {work.said()}"
        fingerprint[past + LEFT_OUT] = UNWATCHED
    elif spent is Spent.STEPS:
        past = f"directories, entries and words to look at, {work.said()}"
        fingerprint[past + LEFT_OUT] = UNWATCHED
    elif spent is not None:
        fingerprint[NOT_ALL_LOOKED_AT] = work.said()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_hash(path: str) -> str:
    """Hash of a file, of a link where it points and what is there. Of a
    file past HASHED_BYTES, its start and what tells it from one written
    since, as file_stamp does of a file that is not read: its size alone
    would not tell of what was written over past the start. What is no
    plain file is unreadable, and is not opened to find out: a pipe would
    have the check wait for whoever writes to it."""
    digest = hashlib.sha256()
    try:
        if os.path.islink(path):
            digest.update(b"link:" + os.fsencode(os.readlink(path)) + b"\n")
            if not os.path.isfile(path):
                return digest.hexdigest()
        file = open_plain(path, links=True)
        if file is None:
            return "unreadable"
        with file:
            left = HASHED_BYTES
            while left > 0 and (chunk := file.read(min(left, 1024 * 1024))):
                digest.update(chunk)
                left -= len(chunk)
            if left == 0:
                # Of the file that was read, not of a link that led to it
                digest.update(_stamp(os.fstat(file.fileno())).encode())
    except OSError:
        return "unreadable"
    return digest.hexdigest()


def hash_files(paths: list[str], fingerprint: dict[str, str], look: Look) -> None:
    """Add the hash of each file or link among the paths to a
    fingerprint, while no more than MOST_HASHED_BYTES were read for it.
    A file that would go past that is told apart as file_stamp does: any
    number of files of any size is a session's to make, and the check
    must end. The paths are in the same order at the start and the end
    of a session, so the same files are read both times unless one of
    them changed, each once however often it is among them. As many as were found within the work of the look, and
    none once its deadline is past, see Look.in_time."""
    left = MOST_HASHED_BYTES
    for path in dict.fromkeys(paths):
        if not look.in_time():
            return
        if not (os.path.isfile(path) or os.path.islink(path)):
            continue
        try:
            size = min(os.path.getsize(path), HASHED_BYTES)
        except OSError:
            # A link to nothing, hashed as where it points
            size = 0
        if size > left:
            fingerprint[path] = NOT_READ + file_stamp(path)
            continue
        left -= size
        fingerprint[path] = file_hash(path)


def stamp_files(paths: list[str], fingerprint: dict[str, str], look: Look) -> None:
    """Add what tells each file or link among the paths from one written
    since to a fingerprint, without reading it, see file_stamp: for files
    of secrets, which the check need not read to see that one was made or
    written. What is neither is passed over, as hash_files passes it
    over. As many as were found within the work of the look, and none
    once its deadline is past, see Look.in_time."""
    for path in paths:
        if not look.in_time():
            return
        try:
            about = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(about.st_mode) or stat.S_ISLNK(about.st_mode):
            fingerprint[path] = NOT_READ + _stamp(about)


def file_stamp(path: str) -> str:
    """What tells a file from one written since, without reading it: where
    it is, how long, and when it and what is known of it last changed. The
    last of those is the system's to set, a session cannot put it back. For
    the trees with too much in them to hash at every start and end of a
    session."""
    try:
        return _stamp(os.lstat(path))
    except OSError:
        return "unreadable"


def _stamp(about: os.stat_result) -> str:
    return f"{about.st_ino}:{about.st_size}:{about.st_mtime_ns}:{about.st_ctime_ns}"


def _leads_within(link: str, within: Sequence[str]) -> str:
    """Where a link to a directory leads, when that is in one of the
    directories given, empty when it leads elsewhere or to no directory."""
    real = os.path.realpath(link)
    if not os.path.isdir(real):
        return ""
    return real if any(is_strictly_under(real, root) for root in within) else ""


def tree_files(
    root: str,
    most: int = MOST_TREE_FILES,
    within: Sequence[str] = (),
    *,
    look: Look,
    passed_over: Sequence[str] = (),
) -> Bounded:
    """The files under a directory, no more than most of them: of a tree
    with more the rest is said to be left out, see Bounded. A link to a
    directory is listed, and entered only when it leads into one of the
    directories within, those a session was given: a session can point
    one at the whole disk, and the link itself is what changed then, but
    what a link that was there leads to in the project it can change
    with the link as it was (hooks or skills kept in a repository of
    dotfiles). Each directory once, by where it is, however many links
    lead to it, in this tree and in the others of the same look. In the
    order of their names, the files of a directory ahead of what is below
    it: the same ones at the start and the end of a session, where there
    are more than are watched. Without recursion, as module_git_dirs and
    for the same reason. No more directories are looked into than files
    are watched, and one that holds more than that is not listed whole:
    both leave files unseen that are no part of the count, a session can
    make any number of directories for one file to be lost among, so
    both have the rest said to be left out as well. And each file and
    directory is one of what the look may still take, past which the
    rest is said by the look, see Look.into, as is the end of its work,
    when no more of the tree is listed. Nothing of the paths of
    passed_over, as they are named in the tree, neither listed nor
    looked into: what is left out once found would have had where it
    leads taken for listed, and left out of the other trees of the look
    with it, a link there leading to the hooks of a repository given to
    the session among them."""
    roots = [os.path.realpath(directory) for directory in within]
    passed = frozenset(passed_over)
    found: list[str] = []
    closed: list[str] = []
    if os.path.islink(root):
        if not look.take():
            return Bounded(found)
        found.append(root)
        if not _leads_within(root, roots):
            return Bounded(found)
    pending = [root]
    looked = 0
    cut = False
    while pending and len(found) <= most and looked <= most:
        looked += 1
        directory = pending.pop()
        real = os.path.realpath(directory)
        if real in look.listed:
            continue
        if not look.take():
            return Bounded(found[:most], closed=tuple(closed))
        look.listed.add(real)
        listing = look.listing(directory, most)
        if listing is None:
            return Bounded(found[:most], closed=tuple(closed))
        cut |= listing.more
        if listing.closed:
            closed.append(directory)
        below = _entries_below(listing, roots, look, found, passed)
        if below is None:
            return Bounded(found[:most], closed=tuple(closed))
        # The first by its name is the next looked into
        pending += reversed(below)
    if cut or pending or len(found) > most:
        rest = f"{root}: more than {most} files, the rest"
        return Bounded(found[:most], rest, tuple(closed))
    return Bounded(found, closed=tuple(closed))


def _entries_below(
    listing: Listing,
    roots: Sequence[str],
    look: Look,
    found: list[str],
    passed: frozenset[str],
) -> list[str] | None:
    """What of the listing of a directory of tree_files is looked into
    next, in the order of the names: the directories in it, and the links
    that lead into one of the roots. Its files and links are added to
    found, each one of what the look may still take. Not what is passed
    over, by its path. None once the look takes no more."""
    below = []
    for entry in listing.entries:
        if entry.path in passed:
            continue
        if entry.is_dir(follow_symlinks=False):
            below.append(entry.path)
            continue
        if not look.take():
            return None
        found.append(entry.path)
        if entry.is_symlink() and _leads_within(entry.path, roots):
            below.append(entry.path)
    return below


class Listing(NamedTuple):
    """What listed found in a directory: its entries, whether it holds
    more than those, and whether it is there and could not be read."""

    entries: list[os.DirEntry[str]]
    more: bool = False
    closed: bool = False


def listed(directory: str, most: int) -> Listing:
    """What a directory holds, in the order of the names, nothing for
    one that cannot be read, and whether it holds more than that. No
    more than could be watched and one: a session can put any number there, and
    which of them are left out is then the directory's own order, not
    that of the names. So whoever lists says when it was cut, and when
    it could not be read, see closed_entry. Not for one that is not
    there, or is no directory."""
    try:
        with os.scandir(directory) as entries:
            taken = list(islice(entries, most + 1))
    except OSError as problem:
        return Listing([], closed=problem.errno not in GONE)
    return Listing(sorted(taken, key=attrgetter("name")), len(taken) > most)


def module_git_dirs(directory: str, look: Look) -> Bounded:
    """The git directories of the submodules kept under a directory, and of
    theirs, no more than MOST_MODULES of them and of the directories
    looked into for them: the rest is said to be left out, see Bounded.
    Each directory looked into is one of what the look may still take,
    past which the rest is said by the look, see Look.into, as is the
    end of its work, when no more is listed. A submodule's name can hold
    slashes, so they sit at any depth. Without recursion: a session can
    nest directories deeper than Python calls, and the check must not be
    made to fail."""
    found: list[str] = []
    closed: list[str] = []
    pending = [directory]
    looked = 0
    cut = False
    while pending and looked <= MOST_MODULES:
        looked += 1
        if not look.take():
            return Bounded(found[:MOST_MODULES], closed=tuple(closed))
        looked_into = pending.pop()
        listing = look.listing(looked_into, MOST_MODULES)
        if listing is None:
            return Bounded(found[:MOST_MODULES], closed=tuple(closed))
        cut |= listing.more
        if listing.closed:
            closed.append(looked_into)
        for entry in listing.entries:
            if not entry.is_dir(follow_symlinks=False):
                continue
            if os.path.isfile(os.path.join(entry.path, "HEAD")):
                found.append(entry.path)
                pending.append(os.path.join(entry.path, "modules"))
            else:
                pending.append(entry.path)
    if cut or pending or len(found) > MOST_MODULES:
        said = f"{directory}: more than {MOST_MODULES} submodules, the rest"
        return Bounded(found[:MOST_MODULES], said, tuple(closed))
    return Bounded(found, closed=tuple(closed))
