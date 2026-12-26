"""The launcher's own files, and reading what a session can write.

Two kinds of care, each in one place. What the launcher keeps is for the
user alone, written whole or not at all, and locked where several
launchers work on it at once. What a session can write (a transcript, the
login of the sandbox, a line of a record that tells of it) is read without
trusting it: never through a link, never from a pipe, and a line that is
not what it should be is no line."""

from __future__ import annotations

import contextlib
import enum
import errno
import fcntl
import hashlib
import json
import os
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, BinaryIO

# Where a file goes on from a hole of a sparse file, and where the next
# hole starts, where the system can tell: none with it, a file is then
# read through its holes
SEEK_DATA = getattr(os, "SEEK_DATA", -1)
SEEK_HOLE = getattr(os, "SEEK_HOLE", -1)
# What a line is taken in as, for what stands for it, in the place of each
# hole that is in it, with how long the hole is, see digested_lines
HOLE_TAKEN_AS = b"\0a hole of %d bytes\0"
# What a session can write is read a line at a time, and no line longer
# than this is held in memory
LINE_LIMIT = 32 << 20
# Of a file a session writes, read as it grows (see LineTail), what is read
# at a time, and how much of the end of what was read is kept to find it
# there again: one emptied and written to past where it was read to has a
# size that says nothing, what is before that place does
READ_SIZE = 1 << 20
KEPT_END = 64
# A file that changed less long ago than this may not be told by its stamp
# from what is written next, see stat_stamp: a clock that ticks coarsely
# gives two writes the same time
STAMP_SETTLES_NS = 2 * 10**9
# How many seconds open_locked waits for a file another launcher holds
# locked, at the most, and how often it asks again meanwhile: one holds it
# as long as it adds to it, the whole of a copy of a transcript at the most
LOCK_WAIT = 30.0
LOCK_ASKED_EVERY = 0.05
# The errors of what is gone since it was listed, by a build or a session,
# and of what is in a directory closed to the launcher
GONE = frozenset((errno.ENOENT, errno.ENOTDIR))
CLOSED = frozenset((errno.EACCES, errno.EPERM))
# The errors of a path that leads nowhere: to what is gone, or round in a
# loop of links
NOWHERE = GONE | {errno.ELOOP}
# Of a line longer than that, what is read at a time by what takes it in
# without holding it, see digested_lines
PIECE = 1 << 20
# What a line of JSON takes once read, see held_size: twice its bytes,
# for a text of characters that take several, and four times for a line
# with a byte past ASCII: a single character past the first 65536 has
# Python keep the whole text at four bytes for each character. Then so
# much for the line and for each value in it (an empty object in a list
# takes less, one nested in another about this). And how much one line
# may take: past it a line is not read, as one that is too long is not.
HELD_BY_BYTE = 2
HELD_BY_WIDE_BYTE = 4
HELD_BY_LINE = 200
HELD_BY_VALUE = 80
# Of a line of JSON, what held_size looks at: the quotes of its strings and
# what sets its values apart, all else is dropped before it is counted
_NOT_COUNTED = bytes(set(range(256)) - set(b'"{[,:'))
# And how much of what is left of it is taken apart at a time
HELD_PIECE = 64 * 1024
MOST_LINE_HELD = 256 << 20
# A settings file of Claude Code past this is not read, the project's
# ones are a session's to write
SETTINGS_BYTES = 1024 * 1024
# The kind of the entry that stands for what of a transcript could not be
# read (see Unreadable), and how much of a line that holds no entry is
# kept to be shown
UNREADABLE = "unreadable-line"
UNREADABLE_SHOWN = 2000
# What such an entry says of a line that was too long to read
TOO_LONG = "(a line too long to read)"


def private_dir(path: str) -> str:
    """Create a directory for the launcher's own records, with its parents,
    for the user alone: what is kept there says which hosts a session
    reached. One that is there is made the user's alone too, see
    _tightened. Returns the path. Raises NotADirectoryError where
    something else is in its place, as os.mkdir does of one above it:
    taken for a directory, what is written there would fail later, or
    land elsewhere."""
    # One level at a time, makedirs gives its mode to the last one alone
    missing = []
    directory = path
    while directory and not os.path.isdir(directory):
        missing.append(directory)
        directory = os.path.dirname(directory)
    for directory in reversed(missing):
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            # Another launcher was first, or it is no directory, see below
            continue
    if not os.path.isdir(path):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), path)
    if not missing:
        _tightened(path)
    return path


def _tightened(directory: str) -> None:
    """Have a directory of the launcher's that was there be the user's
    alone: made by an earlier version, under a looser umask, or by hand.
    Opened as itself, never through a link, which is left as it is: what
    a link in its place leads to is not the launcher's to change. Nor is
    one of another user's. Nothing when it cannot be."""
    try:
        opened = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        found = os.fstat(opened)
        if found.st_uid == os.getuid() and found.st_mode & 0o077:
            os.fchmod(opened, stat.S_IMODE(found.st_mode) & 0o700)
    except OSError:
        pass
    finally:
        os.close(opened)


def write_whole(
    path: str,
    content: str | bytes,
    *,
    durable: bool = False,
    replace: bool = True,
    first_in: str | None = None,
) -> bool:
    """Write a file whole or not at all, for the user alone: under another
    name of its directory first, then given its own. Whoever reads there
    meanwhile, another launcher or a session, never finds half a file. The
    other name ends in what no reader looks for.

    durable has it on the disk before it has its name, for what must not
    be lost with the power. Without replace a file that is already there
    is left as it is, another launcher was first: returns whether this
    one was written. first_in is a directory of the launcher's, made as
    needed, for the other name to be in: for a file of a directory a
    session writes, which could put something else by that name. Not
    where it is on another file system, as when the user moved one of the
    two: a name cannot be given across."""
    data = content.encode("utf-8") if isinstance(content, str) else content
    directory, name = os.path.split(path)
    if first_in is None or not _on_one_file_system(private_dir(first_in), directory):
        first_in = directory
    descriptor, partial = tempfile.mkstemp(dir=first_in, prefix=name + ".")
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            if durable:
                file.flush()
                os.fsync(file.fileno())
        if replace:
            os.replace(partial, path)
            return True
        try:
            # A link fails where a rename would write over. To the file
            # that was written, by its other name itself: where that is in
            # a directory a session writes it may be a link by now, and
            # what it leads to is not to be given this one
            os.link(partial, path, follow_symlinks=False)
        except FileExistsError:
            return False
        finally:
            os.unlink(partial)
        return True
    except BaseException:
        Path(partial).unlink(missing_ok=True)
        raise


def _on_one_file_system(one: str, other: str) -> bool:
    """Whether two directories are on the same file system."""
    return os.stat(one).st_dev == os.stat(other).st_dev


def lock_file(path: str, *, shared: bool = False) -> int:
    """Open a file of the launcher's, made as needed, and lock it, once
    whoever holds it has let go: alone, or shared with the others that
    ask for it so. Returns its descriptor, the lock is held until that is
    closed, and let go of with the launcher however it ends. The file
    stays: one that is removed could be locked by two."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def locked(path: str, waiting: Callable[[], None] | None = None) -> Iterator[None]:
    """Hold the lock of lock_file on a file, alone, for as long as the
    block lasts. waiting is called first when another holds it, for the
    launcher to say why it waits."""
    lock = try_lock_file(path) if waiting else None
    if lock is None:
        if waiting:
            waiting()
        lock = lock_file(path)
    try:
        yield
    finally:
        os.close(lock)


@contextmanager
def open_locked(path: str | Path, most: float | None = None) -> Iterator[BinaryIO]:
    """Open a file of the launcher's to add to, made for the user alone as
    needed, and lock it alone until it is closed: launchers of other
    sessions write there too. The file locked is the one of that name:
    one that was given another's place while this waited (see
    write_whole) is let go of, and the one there now is asked for. Waits
    for it no longer than most seconds, LOCK_WAIT unless told: a
    launcher that holds it can be stopped there, and one that waits for
    it at a session's end does so with Ctrl-C held. Raises TimeoutError
    past that, an OSError as any other that keeps it from being
    written."""
    until = time.monotonic() + (LOCK_WAIT if most is None else most)
    while True:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC
        file = os.fdopen(os.open(path, flags, 0o600), "ab")
        try:
            _locked_until(file, until, path)
            if _still_named(file, path):
                break
        except BaseException:
            file.close()
            raise
        file.close()
    with file:
        yield file


def _locked_until(file: IO[Any], until: float, path: str | Path) -> None:
    """Lock an open file alone, asking again every LOCK_ASKED_EVERY
    seconds until a time of the monotonic clock. Raises TimeoutError when
    another held it all that time."""
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= until:
                raise TimeoutError(
                    f"{path} was held locked by another launcher for longer than"
                    " the launcher waits"
                ) from None
            time.sleep(LOCK_ASKED_EVERY)


def _still_named(file: IO[Any], path: str | Path) -> bool:
    """Whether an open file is the one its name leads to now."""
    try:
        named = os.stat(path)
    except OSError:
        return False
    opened = os.fstat(file.fileno())
    return (opened.st_dev, opened.st_ino) == (named.st_dev, named.st_ino)


def append_line(descriptor: int, line: str) -> None:
    """Add a line to the end of a file, by its descriptor, open to be
    read and added to and held under the lock of whoever else writes
    there. On a line of its own: a file that ends in half of one, as a
    launcher killed while it wrote leaves it, is given an end of line
    first, the two glued together would spoil both. And whole or not at
    all: what went in of a line that could not all be written (a full
    disk, a launcher stopped) is taken out again before the error is
    raised, nothing of it is left for the next line to be glued to."""
    end = os.fstat(descriptor).st_size
    data = line.encode("utf-8", "replace") + b"\n"
    if end and os.pread(descriptor, 1, end - 1) != b"\n":
        data = b"\n" + data
    try:
        while data:
            written = os.write(descriptor, data)
            if not written:
                raise OSError(errno.EIO, "nothing could be written")
            data = data[written:]
    except BaseException:
        with contextlib.suppress(OSError):
            os.ftruncate(descriptor, end)
        raise


def try_lock_file(path: str) -> int | None:
    """As lock_file, alone and without the wait: none when another holds
    a lock on it, shared or not."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    except OSError:
        # Not held by another: a directory that takes no lock, which
        # must not read as a name that is taken
        os.close(descriptor)
        raise
    return descriptor


def lock_within(
    path: str, seconds: float, every: float, waiting: Callable[[], None]
) -> int | None:
    """As lock_file, alone, waiting no longer than so many seconds and
    asking again every so often: none when another held it all that
    time, or it could not be locked. waiting is called once, when the
    lock is first found held, for the launcher to say why it waits.
    Raises OSError when the file cannot be opened."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    until = time.monotonic() + seconds
    said = False
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return descriptor
        except BlockingIOError:
            pass
        except OSError:
            break
        if time.monotonic() >= until:
            break
        if not said:
            said = True
            waiting()
        time.sleep(every)
    os.close(descriptor)
    return None


# How deep in a tree the directories are opened up, see open_up: each one
# further down holds a descriptor until it is done with
MOST_DEEP_OPENED = 64
# A directory as it is opened to be gone into: never through a link
_GONE_INTO = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def open_up(top: str, most: int, parent: int | None = None) -> None:
    """Give a directory a session can write, and those in it, the mode of
    the user's alone (0700), for the launcher to read and empty them: a
    session owns them as the launcher does, and can take that away. Each
    by its name in the directory above it, opened as it is gone into: a
    session can put a link in the place of a directory between the two,
    and the mode of what a link leads to is never changed. The top by
    its name in an open parent too, where one is given: none for a path
    of the launcher's own. No more directories than most, none deeper
    than MOST_DEEP_OPENED."""
    opened = _opened_up(top, parent)
    if opened is None:
        return
    # The directories gone into, each with those in it still to go into
    seen = 1
    path = [(opened, _subdirectories(opened, most))]
    try:
        while path:
            directory, left = path[-1]
            if not left or seen >= most or len(path) > MOST_DEEP_OPENED:
                os.close(directory)
                path.pop()
                continue
            child = _opened_up(left.pop(), directory)
            if child is not None:
                seen += 1
                path.append((child, _subdirectories(child, most)))
    finally:
        for directory, _ in path:
            os.close(directory)


def remove_in(name: str, parent: int, most: int) -> None:
    """Remove a directory a session can write, by its name in an open
    parent, with all that is in it, as far as that goes: opened up first,
    see open_up, no more of its directories than most. Each is opened by
    its name as it is gone into, and what is in it removed by its name
    there: of what a session puts by one meanwhile the name goes, and
    where it is a link, what that leads to is not so much as opened. As
    shutil.rmtree would, to look at it: a pipe of the user's lets whoever
    waits to write to it through then. None deeper than MOST_DEEP_OPENED."""
    open_up(name, most, parent)
    _removed_in(name, parent, MOST_DEEP_OPENED)


def _removed_in(name: str, parent: int, deep: int) -> None:
    """Remove a directory by its name in an open parent, and what is in
    it, so many directories further down at the most, see remove_in."""
    opened = opened_in(name, parent)
    if isinstance(opened, Unopened):
        return
    try:
        with contextlib.suppress(OSError):
            for entry in _entries(opened):
                with contextlib.suppress(OSError):
                    if not entry.is_dir(follow_symlinks=False):
                        os.unlink(entry.name, dir_fd=opened)
                    elif deep:
                        _removed_in(entry.name, opened, deep - 1)
    finally:
        os.close(opened)
    with contextlib.suppress(OSError):
        os.rmdir(name, dir_fd=parent)


def _entries(directory: int) -> list[os.DirEntry[str]]:
    """What is in an open directory as it is listed, before any of it is
    removed."""
    with os.scandir(directory) as entries:
        return list(entries)


def _subdirectories(directory: int, most: int) -> list[str]:
    """The names of the directories in an open one, no more than most,
    none when it cannot be listed."""
    found: list[str] = []
    with contextlib.suppress(OSError), os.scandir(directory) as entries:
        for entry in entries:
            if len(found) >= most:
                break
            if entry.is_dir(follow_symlinks=False):
                found.append(entry.name)
    return found


def _opened_up(name: str, parent: int | None) -> int | None:
    """Give a directory the mode of the user's alone (see _made_own) and
    open it, by its name in an open parent (none for a path of the
    launcher's own), none when it cannot be opened. Its mode first: one
    of none cannot be opened."""
    _made_own(name, parent)
    try:
        return os.open(name, _GONE_INTO, dir_fd=parent)
    except OSError:
        return None


def _made_own(name: str, parent: int | None) -> None:
    """Give a directory the mode of the user's alone, by its name in an
    open parent (none for a path of the launcher's own). Never what a
    link leads to, see _moded."""
    _moded(name, parent, lambda mode: 0o700 if stat.S_ISDIR(mode) else None)


def _moded(
    name: str, parent: int | None, mode_for: Callable[[int], int | None]
) -> bool:
    """Give what a name in an open parent is (none for a path of the
    launcher's own) the mode mode_for has for its present one, left as
    it is where that is none. Never what a link leads to: where the
    system cannot be told not to follow one (Linux), the name is opened
    as it is, a link too, and the mode of what was opened changed
    through the place the system gives each open file (/proc/self/fd),
    which is that file and no other, as the C library itself does it.
    Nothing where neither can be had. Whether a mode was given."""
    if os.chmod in os.supports_follow_symlinks:
        try:
            about = os.stat(name, dir_fd=parent, follow_symlinks=False)
            mode = mode_for(about.st_mode)
            if mode is None:
                return False
            os.chmod(name, mode, dir_fd=parent, follow_symlinks=False)
        except OSError:
            return False
        return True
    as_it_is = getattr(os, "O_PATH", 0)
    if not as_it_is:
        return False
    try:
        opened = os.open(name, as_it_is | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except OSError:
        return False
    try:
        mode = mode_for(os.fstat(opened).st_mode)
        if mode is None:
            return False
        os.chmod(f"/proc/self/fd/{opened}", mode)
    except OSError:
        return False
    finally:
        os.close(opened)
    return True


# What a directory and a file a session can write are to let the user do
# for the launcher to read them, see given_back
READ_DIRECTORY = stat.S_IRUSR | stat.S_IXUSR
READ_FILE = stat.S_IRUSR


class Unopened(enum.Enum):
    """Why a file or a directory a session can write was not opened, in
    the words a trace says it in, see opened_below. Only the first is
    nothing there: a session owns what it writes as the launcher does,
    and can close it to the launcher, or move it and leave a link, and
    then go on writing where the launcher does not see."""

    GONE = "gone"
    # Its mode keeps the launcher out, or that of a directory on the way
    CLOSED = "closed to the launcher"
    # A link in its place, or in that of a directory on the way
    LINK = "a link in its place"
    # A directory, a pipe or a device where a file is to be, or a file
    # where a directory is
    OTHER = "something else in its place"
    # Any other error: of the disk, of a name too long, of too many open
    FAILED = "could not be opened"


def unopened(problem: OSError, name: str | Path, parent: int | None = None) -> Unopened:
    """Why a name in an open parent (none for a path) could not be opened,
    by the error. A link opened not to be followed is an error of its own
    (ELOOP) as a file, and of a file where a directory is to be (ENOTDIR)
    as a directory, under some systems: told apart by a look at it."""
    if problem.errno in CLOSED:
        return Unopened.CLOSED
    if problem.errno == errno.ELOOP:
        return Unopened.LINK
    if problem.errno == errno.ENOENT:
        return Unopened.GONE
    if problem.errno != errno.ENOTDIR:
        return Unopened.FAILED
    try:
        about = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except OSError as again:
        return Unopened.GONE if again.errno in GONE else Unopened.FAILED
    return Unopened.LINK if stat.S_ISLNK(about.st_mode) else Unopened.OTHER


def given_back(name: str, parent: int | None, bits: int) -> bool:
    """Give a directory or a plain file a session can write, by its name
    in an open parent (none for a path of the launcher's own), the rights
    of the user's of bits on top of those it has: READ_DIRECTORY or
    READ_FILE, for the launcher to read it again. A session runs as the
    launcher's user and can take them away. Never what a link leads to,
    see _moded. Whether it has them now."""

    def with_bits(mode: int) -> int | None:
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            return None
        return stat.S_IMODE(mode) | bits

    return _moded(name, parent, with_bits)


# A file a session can write, as it is opened to be read: never through a
# link, nor held up by a pipe that has no writer
_READ_PLAIN = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW


def opened_below(
    top: str | Path, path: str | Path, *, give_back: bool = False
) -> int | Unopened:
    """A directory a session can write, below one of the user's own
    (top), opened to be listed or gone into, a descriptor for the caller
    to close. Or why it was not. Each directory from top on by its name
    in the one above it, as it is gone into, never through a link: a
    session can put one in the place of any of them, also after it was
    listed. top itself as it is, links too, it is the user's. With
    give_back, a directory below top the session closed to the launcher
    is given back the rights to read it and go into it (see given_back),
    not top: what the launcher does of one closed to it is its own to
    say, see _other_projects of history.py."""
    try:
        current = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as problem:
        return unopened(problem, top)
    for name in Path(path).relative_to(top).parts:
        child = opened_in(name, current, give_back=give_back)
        os.close(current)
        if isinstance(child, Unopened):
            return child
        current = child
    return current


def opened_in(name: str, parent: int, *, give_back: bool = False) -> int | Unopened:
    """A directory a session can write, by its name in an open one,
    opened to be listed or gone into, a descriptor for the caller to
    close. Or why it was not. As it is gone into, never through a link:
    a session can put one in its place, also after it was looked at, and
    what is then done by a name in the descriptor is done in the
    directory that was opened, wherever its own name leads by then. With
    give_back, one the session closed to the launcher is given back the
    rights to read it and go into it, see given_back."""
    child = _opened_or_why(name, parent, _GONE_INTO, give_back, READ_DIRECTORY)
    if give_back and not isinstance(child, Unopened):
        _searchable(child)
    return child


def plain_below(
    top: str | Path, path: str | Path, *, give_back: bool = False
) -> BinaryIO | Unopened:
    """A file a session can write, below one of the user's own
    directories (top), opened to be read as open_plain has it, each
    directory on the way as opened_below has them. Or why it was not.
    With give_back, the file and each directory on the way that the
    session closed to the launcher are given back the rights to read
    them, see given_back."""
    where = Path(path)
    parent = opened_below(top, where.parent, give_back=give_back)
    if isinstance(parent, Unopened):
        return parent
    try:
        opened = _opened_or_why(where.name, parent, _READ_PLAIN, give_back, READ_FILE)
    finally:
        os.close(parent)
    if isinstance(opened, Unopened):
        return opened
    return _plain(opened)


def plain_or_why(path: str | Path, *, links: bool = False) -> BinaryIO | Unopened:
    """A file a session can write, opened to be read as open_plain has
    it, or why it was not."""
    flags = _READ_PLAIN if not links else _READ_PLAIN & ~os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as problem:
        return unopened(problem, path)
    return _plain(descriptor)


def _plain(descriptor: int) -> BinaryIO | Unopened:
    """An open file to be read when it is a plain file, closed and why
    not when it is not."""
    try:
        plain = stat.S_ISREG(os.fstat(descriptor).st_mode)
    except OSError:
        os.close(descriptor)
        return Unopened.FAILED
    if not plain:
        os.close(descriptor)
        return Unopened.OTHER
    return os.fdopen(descriptor, "rb")


def _opened_or_why(
    name: str, parent: int, flags: int, give_back: bool, bits: int
) -> int | Unopened:
    """A name opened in an open parent, or why it was not. With
    give_back, once more after the rights of bits are given back to one
    that is closed to the launcher, see given_back."""
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as problem:
        why = unopened(problem, name, parent)
    if (
        why is not Unopened.CLOSED
        or not give_back
        or not given_back(name, parent, bits)
    ):
        return why
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as problem:
        return unopened(problem, name, parent)


def _searchable(directory: int) -> None:
    """Give an open directory the user's rights to read it and go into
    it, where a session took them away: one that could be opened can be
    read, what is in it cannot be opened without the other. By the open
    directory, which is that one and no link."""
    with contextlib.suppress(OSError):
        mode = stat.S_IMODE(os.fstat(directory).st_mode)
        if mode & READ_DIRECTORY != READ_DIRECTORY:
            os.fchmod(directory, mode | READ_DIRECTORY)


def open_plain(path: str | Path, *, links: bool = False) -> BinaryIO | None:
    """A file a session can write, opened to be read, none when it is not
    there or is not a plain file. A session can put something else in its
    place, also after it was listed: never a link to something else on the
    host, nor a pipe that never ends, nor a directory. With links a link
    is followed, for what the user may keep as one, and what it leads to
    is still a plain file or none. Where it matters why it was not
    opened, see plain_or_why: none is also a file closed to the
    launcher."""
    opened = plain_or_why(path, links=links)
    return None if isinstance(opened, Unopened) else opened


class NotRead(enum.Enum):
    """Why a file a session can write was not read, see read_plain."""

    # Not there, or no plain file
    ABSENT = enum.auto()
    UNREADABLE = enum.auto()
    TOO_LARGE = enum.auto()


def read_plain(path: str | Path, most: int, *, links: bool = False) -> bytes | NotRead:
    """All of a file a session can write, opened as open_plain has it, or
    why it was not read: it can be made as large as the disk, past most
    bytes it is not."""
    file = open_plain(path, links=links)
    if file is None:
        return NotRead.ABSENT
    try:
        with file:
            content = file.read(most + 1)
    except OSError:
        return NotRead.UNREADABLE
    return NotRead.TOO_LARGE if len(content) > most else content


def keep_latest(directory: Path, pattern: str, kept: int) -> None:
    """Let go of the oldest files of a directory once there are more than
    kept, by when each came there: the time of its last change, which no
    one sets. Not by the time it says it was written, which docker cp
    keeps: a capture whose main part stopped at its limit an hour into a
    session of days would be the oldest the moment it is copied out, and
    go then. Launchers of other sessions do the same, a file that has
    gone in the meantime is passed over."""

    def came(file: Path) -> float:
        try:
            return file.stat().st_ctime
        except OSError:
            return 0.0

    files = sorted(directory.glob(pattern), key=came)
    for old in files[: max(len(files) - kept, 0)]:
        old.unlink(missing_ok=True)


def file_id(about: os.stat_result) -> tuple[int, int]:
    """Which file it is, whatever its name and however it changed: its
    device and its inode."""
    return (about.st_dev, about.st_ino)


def replaced(known: tuple[int, int] | None, found: tuple[int, int] | None) -> bool:
    """Whether the file found at a path is another than the one known
    there, by its device and inode (see file_id): none is known of one
    that was not there, and whichever is found is then the one."""
    return known not in (None, found)


def stat_stamp(about: os.stat_result) -> tuple[int, ...]:
    """What tells a file from the same written since, without reading
    it: which file it is, how long, when it was written, and when what is
    known of it last changed, which the system sets and no session can
    put back, as it can the time it was written. Two writes within a tick
    of a coarse clock can leave the same stamp, see stamp_settled."""
    return (*file_id(about), about.st_size, about.st_mtime_ns, about.st_ctime_ns)


def stamp_of(path: str | os.PathLike[str]) -> tuple[int, ...] | None:
    """The stamp of a file (see stat_stamp), none where it is not there or
    cannot be looked at. Not through a link."""
    try:
        return stat_stamp(os.stat(path, follow_symlinks=False))
    except OSError:
        return None


def stamp_settled(about: os.stat_result) -> bool:
    """Whether the stamp of a file tells it from what may be written next:
    it last changed longer ago than STAMP_SETTLES_NS. One that did not is
    read again at the next look, whatever its stamp, see stat_stamp."""
    changed = max(about.st_mtime_ns, about.st_ctime_ns)
    return time.time_ns() - changed > STAMP_SETTLES_NS


def whole_lines(read: bytes, most: int) -> tuple[list[bytes], int]:
    """The lines a read of at most most bytes holds whole, each without
    its line feed, and how much of the read they take, to go on from
    there: what follows the last line feed is a line still being written,
    read again with what comes after it. Split at line feeds alone, as a
    record of lines of JSON is written: what else reads as the end of a
    line is the session's to put within one. A read of most bytes with no
    line feed is passed over whole: a line longer than is read at a time
    would be read again without end."""
    whole = read.rfind(b"\n") + 1
    if not whole:
        return [], len(read) if len(read) >= most else 0
    return read[: whole - 1].split(b"\n"), whole


class Held:
    """What the tails of one whole (see LineTail) hold together of the
    starts of lines whose end has not come, no more than most bytes: of
    every transcript one follower reads. A session can write as many
    files as are followed, each one line that never ends, and a bound on
    each line is none on all of them: a thousand files of a line each,
    holes that cost no disk, would have gigabytes held until the
    launcher is killed. Past it, the line that would take more is let go
    of to its end, as one too long is. What a tail holds is given back as
    its lines end, or once it is let go of itself (see
    LineTail.let_go)."""

    def __init__(self, most: int) -> None:
        self.most = most
        self.held = 0

    def take(self, size: int) -> bool:
        """Hold so many bytes more, whether they are within most: none
        are held when they are not."""
        if self.held + size > self.most:
            return False
        self.held += size
        return True

    def give_back(self, size: int) -> None:
        """No longer hold so many bytes."""
        self.held = max(self.held - size, 0)


class Dropped(enum.Enum):
    """Why a LineTail let go of a line to its end, see LineTail.dropped."""

    # Longer than the tail holds a line
    TOO_LONG = enum.auto()
    # With a hole of a sparse file in it, which is not read, see
    # _UpToAHole: Claude Code writes no such line
    HOLE = enum.auto()
    # The tails it holds lines with hold all they may together, see Held
    NO_ROOM = enum.auto()


class LineTail:
    """A file a session writes, read as it grows, a line at a time, from
    a place in it onward. Never through a link nor from what is no plain
    file (see open_plain), and no more of it at a look than asked for,
    READ_SIZE at a time. The start of a line is not held past longest
    before its end comes, nor past what the tails it is held with may
    hold together, with held (see Held): the line is let go of to its
    end, and None stands in its place, dropped says why. A line read
    whole at once is taken as it is. A hole of a sparse file is not read
    through as zeros, where the system says where one is (see
    _UpToAHole): the line it is in is let go of, as one too long is.

    A session can empty its file, cut it short, put another in its place
    or write it over where it was read, to have what it wrote taken out:
    what comes next would be read on from where the one before was read
    to. The file is then found written anew (see _written_anew), and
    where it is read from then is for whatever reads it to say, by anew,
    given how long it is now. So is what to make of a line too long, and
    of how each look went: readable, behind, taken.

    Without held, what it holds is bounded by longest alone: for one
    tail of its own, of a file no more of which is followed.

    With top, one of the user's own directories the file is below, it is
    opened from there through no link on the way (see plain_below): a
    session can put a link in the place of a directory of the path once
    it is listed, to have another file of that name read for it."""

    def __init__(
        self,
        path: str | Path,
        longest: int,
        anew: Callable[[int], int],
        offset: int = 0,
        file: tuple[int, int] | None = None,
        *,
        held: Held | None = None,
        top: str | Path | None = None,
    ) -> None:
        self._path = path
        self._top = top
        self._longest = longest
        self._anew = anew
        self._held = held
        # What of held this one holds, the start of a line
        self._holding = 0
        # The file it is, by its device and inode: with file, the one it
        # was when offset was taken, else the one first opened
        self._file = file
        self.read_from(offset)
        # Of the last look: whether it found a plain file to read there,
        # whether it left some of it unread, and how many bytes it took in
        self.readable = False
        self.behind = False
        self.taken = 0
        # Why the last line that is None was let go of
        self.dropped = Dropped.TOO_LONG

    def read_from(self, offset: int) -> None:
        """Read it from a place on. From the byte before: what is read
        first is let go of up to the end of its line, as the rest of one
        too long to hold is, and a line that starts right there is whole.
        A length taken while a line was being written ends within it."""
        self._offset = max(offset - 1, 0)
        # The start of a line whose end is not written yet
        self._partial = b""
        self._hold(0)
        # Whether what is read is the rest of a line that is not taken
        # in: one too long, or one it is read from within
        self._dropping = offset > 0
        # The last bytes read of it, up to where it was read to
        self._read_end = b""

    def let_go(self) -> None:
        """Hold nothing more of it, it is no longer read: what it held is
        given back to held."""
        self._partial = b""
        self._hold(0)

    def _hold(self, size: int) -> bool:
        """Hold so much of the start of a line, more or less than before,
        whether held has room for it. Nothing more is held when it has
        not."""
        more = size - self._holding
        if more > 0 and self._held is not None and not self._held.take(more):
            return False
        if more < 0 and self._held is not None:
            self._held.give_back(-more)
        self._holding = size
        return True

    def _drop(self, why: Dropped) -> bool:
        """Let go of the line being read to its end, why it is, and
        whether that is to be said: not of one let go of already."""
        said = not self._dropping
        self._partial, self._dropping, self.dropped = b"", True, why
        self._hold(0)
        return said

    def moved(self, path: str | Path, top: str | Path | None = None) -> None:
        """Read it on at another path, below top as for __init__, from
        where it was read to: the same file moved there. Whether it is the
        same one is told as ever, by which file it is and what it holds
        where it was read last, see _written_anew."""
        self._path = path
        self._top = top

    def new_lines(self, most: int | None) -> Iterator[bytes | None]:
        """The lines completed since the last look, each without its end,
        none while it is not a plain file that can be read. From where
        anew says of one found written anew. None in the place of a line
        that was let go of, see dropped. No further than the file went
        when it was opened, and than most bytes when there is a most:
        what is written meanwhile does not keep the look going. A hole
        passed over is not counted in that. Raises OSError for one that
        cannot be read."""
        self.taken = 0
        self.behind = False
        if self._top is None:
            file = open_plain(self._path)
        else:
            below = plain_below(self._top, self._path)
            file = None if isinstance(below, Unopened) else below
        self.readable = file is not None
        if file is None:
            return
        with file:
            about = os.fstat(file.fileno())
            size, this = about.st_size, file_id(about)
            if self._written_anew(file, size, this):
                self.read_from(self._anew(size))
            self._file = this
            end = size if most is None else min(size, self._offset + most)
            self.behind = end < size
            while self._offset < end:
                hole = _hole_from(file, self._offset)
                if hole == self._offset:
                    if self._over_a_hole(file, size):
                        yield None
                    end = max(end, self._offset)
                    self.behind = end < size
                    continue
                upto = end if hole is None else min(end, hole)
                file.seek(self._offset)
                data = file.read(min(READ_SIZE, upto - self._offset))
                if not data:
                    return
                lines, said = self._took(data)
                yield from lines
                if said:
                    yield None

    def _took(self, data: bytes) -> tuple[list[bytes], bool]:
        """Take in what was read next: the lines it completes, and
        whether the one it goes on with was let go of and that is to be
        said, see _drop."""
        self._offset += len(data)
        self.taken += len(data)
        self._read_end = (self._read_end + data)[-KEPT_END:]
        if self._dropping:
            # The rest of a line that is not taken in, to its end: one too
            # long is said once, and none of it is kept
            _, ended, data = data.partition(b"\n")
            self._dropping = not ended
        *lines, partial = (self._partial + data).split(b"\n")
        if len(partial) > self._longest:
            return lines, self._drop(Dropped.TOO_LONG)
        if self._hold(len(partial)):
            self._partial = partial
            return lines, False
        return lines, self._drop(Dropped.NO_ROOM)

    def _over_a_hole(self, file: BinaryIO, size: int) -> bool:
        """Move on from a hole the file is read at to where it has data
        again, or to its end, see _past_a_hole: the line it is in is let
        go of, see Dropped.HOLE. Whether that is to be said. What is
        known of what was read last is the zeros the hole reads as, see
        _written_anew."""
        here = self._offset
        file.seek(here)
        _past_a_hole(file)
        self._offset = max(min(file.tell(), size), here + 1)
        zeros = bytes(min(self._offset - here, KEPT_END))
        self._read_end = (self._read_end + zeros)[-KEPT_END:]
        return self._drop(Dropped.HOLE)

    def _written_anew(self, file: BinaryIO, size: int, this: tuple[int, int]) -> bool:
        """Whether the file at its path is not the one read so far: another
        one, one shorter than what was read of it, or one that no longer
        has what was read last where it was read."""
        if size < self._offset or replaced(self._file, this):
            return True
        if not self._read_end:
            return False
        file.seek(self._offset - len(self._read_end))
        return file.read(len(self._read_end)) != self._read_end


def bounded_lines(file: IO[bytes], longest: int = LINE_LIMIT) -> Iterator[bytes | None]:
    """The lines of a file a session can write, each with its end, a last
    one without when that is how the file ends. None in the place of a
    line longer than longest, which is passed over and not held in
    memory: a file can be made one line as large as the disk. And of a
    line with a hole of a sparse file in it, which is not read (see
    _UpToAHole), as digested_lines has it: Claude Code writes no such
    line."""
    data = _UpToAHole(file)
    while True:
        line, _, found = _next_line(data, longest, _not_taken)
        if not found:
            return
        yield line


def last_lines(
    file: IO[bytes], most: int, longest: int = LINE_LIMIT
) -> Iterator[bytes | None]:
    """The lines of the end of a file a session can write, as bounded_lines
    has them: those that start in its last so many bytes, for what wants
    the latest of a file that can be made as long as the disk. Raises
    OSError for one that cannot be read or moved in."""
    size = os.fstat(file.fileno()).st_size
    file.seek(max(0, size - most))
    lines = bounded_lines(file, longest)
    if file.tell() > 0:
        # The end of a line whose start is not read
        next(lines, None)
    return lines


def _hole_from(file: IO[bytes], offset: int) -> int | None:
    """Where the next hole of a file that is read starts from an offset
    on, that offset when it is in one, the end of the file when none is
    on the way. None where that cannot be told, a pipe, gVisor or a file
    that was cut short meanwhile, which is then read as it is. Where the
    file is read from is left to be set again."""
    if SEEK_HOLE < 0:
        return None
    try:
        return file.seek(offset, SEEK_HOLE)
    except (OSError, ValueError):
        return None


def data_from(file: IO[bytes], offset: int) -> int:
    """Where a file that is read has data from an offset on: that offset
    where it has data there, or where the system cannot tell (a pipe,
    gVisor), the end of the hole it is in where it is in one, the end of
    the file for one that is a hole to its end. Where the file is read
    from is left to be set again."""
    if SEEK_DATA < 0:
        return offset
    try:
        return file.seek(offset, SEEK_DATA)
    except OSError as error:
        if error.errno != errno.ENXIO:
            return offset
    except ValueError:
        return offset
    # No data from there on: a hole to the end, or at the end already
    try:
        return max(offset, file.seek(0, os.SEEK_END))
    except (OSError, ValueError):
        return offset


def add_from(target: BinaryIO, source: BinaryIO, start: int, most: int) -> int:
    """Add to the end of a file of the launcher's, open to be added to,
    what a file a session can write holds from a place on (start), no
    more than most bytes, and return how many that was. A hole of a
    sparse file as a hole, which takes no room on the disk, where the
    system tells where one is (see data_from): a session can make one as
    large as the disk takes at no cost of its own, written out it would
    take all of its length on the launcher's. As it reads where the
    system does not tell, zeros that take the room."""
    added = 0
    while added < most:
        at = start + added
        data = data_from(source, at)
        if data > at:
            hole = min(data - at, most - added)
            target.flush()
            end = os.fstat(target.fileno()).st_size
            os.ftruncate(target.fileno(), end + hole)
            added += hole
            continue
        want = min(READ_SIZE, most - added)
        hole_at = _hole_from(source, at)
        if hole_at is not None and hole_at > at:
            want = min(want, hole_at - at)
        source.seek(at)
        piece = source.read(want)
        if not piece:
            break
        target.write(piece)
        added += len(piece)
    return added


def _past_a_hole(file: IO[bytes]) -> None:
    """Move a file that is read past the hole of a sparse file it is in,
    if any, see _UpToAHole: a hole holds no line break, and a session can
    make one as large as the disk takes at no cost of its own, for
    whoever reads it to read through. Nothing where the file or the
    system has no such thing to tell, a pipe or gVisor."""
    try:
        file.seek(file.tell(), SEEK_DATA)
    except OSError as error:
        if error.errno == errno.ENXIO:
            # Nothing but a hole from here to the end
            file.seek(0, os.SEEK_END)
    except ValueError:
        # No such whence for this file, or no such file any more
        pass


class _UpToAHole:
    """A file a session can write, read no further at a time than the
    next hole of it, and moved past a hole with how long it was. A hole
    holds no line break, and a session can make one as large as the disk
    takes, and any number of them, at no cost of its own, for whoever
    reads the file to read through as zeros. Read as it is where the
    system cannot tell where a hole is, of a pipe or on gVisor."""

    def __init__(self, file: IO[bytes]) -> None:
        self._file = file
        self._hole = self._next_hole()

    def _next_hole(self) -> int | None:
        """Where the next hole starts, the end of the file when no hole is
        on the way, none when that cannot be told."""
        if SEEK_HOLE < 0:
            return None
        try:
            here = self._file.tell()
        except OSError:
            # A pipe, which is read as it comes
            return None
        try:
            hole = self._file.seek(here, SEEK_HOLE)
        except OSError as error:
            if error.errno != errno.ENXIO:
                return None
            # At the end, or past it
            hole = here
        except ValueError:
            return None
        self._file.seek(here)
        return hole

    def past(self) -> int:
        """Move past the hole the file is at: how long that was, nothing
        when it is at none. Where the system tells where a hole starts
        but not where it ends, the file is read as it is from there."""
        if self._hole is None:
            return 0
        here = self._file.tell()
        if here < self._hole:
            return 0
        _past_a_hole(self._file)
        gone = self._file.tell() - here
        self._hole = self._next_hole()
        if not gone and self._hole == here:
            self._hole = None
        return gone

    def readline(self, most: int) -> bytes:
        """A line, or as much of it as comes before the next hole, of no
        more than most bytes."""
        if self._hole is not None:
            most = min(most, max(self._hole - self._file.tell(), 0))
        return self._file.readline(most)


def digested_lines(
    file: BinaryIO, longest: int = LINE_LIMIT, *, last: bool = False
) -> Iterator[tuple[bytes, bytes | None]]:
    """The whole lines of a file a session can write, each as what stands
    for it, its SHA-256, and the line itself. None in the place of a line
    longer than longest, as bounded_lines has it: that one is taken in a
    piece at a time for what stands for it and never held, so what
    compares two files line by line still tells it from any other. A last
    line without its end only when told so (last), standing for what it
    would with its end: what reads a transcript takes it for an entry,
    and of a file no longer written to it is a line like the others. A
    hole of a sparse file is not read (see _UpToAHole): a line with one
    is none Claude Code writes, it is taken in as how long each hole is
    (HOLE_TAKEN_AS) and passed on as None, as a line too long is. What
    stands for it is then not what would for the same line written out
    in zeros, which only a session makes."""
    data = _UpToAHole(file)
    while True:
        digest = hashlib.sha256()
        line, whole, found = _next_line(data, longest, digest.update)
        if not whole:
            if last and found:
                digest.update(b"\n")
                yield digest.digest(), line
            return
        yield digest.digest(), line


def _not_taken(_piece: bytes) -> None:
    """What takes in nothing of a line, see _next_line."""


def _next_line(
    data: _UpToAHole, longest: int, taken: Callable[[bytes], object]
) -> tuple[bytes | None, bool, bool]:
    """The next line of a file read up to its holes, see _UpToAHole: the
    line, none for one longer than longest or with a hole in it, which
    is not held, then whether it ends with a line feed, and whether there
    was any more of the file at all. What is read of it is given to
    taken a piece at a time, a hole as how long it is (HOLE_TAKEN_AS), no
    more of a line that is not held than PIECE at a time."""
    held: list[bytes] | None = []
    length = 0
    whole = found = False
    while not whole:
        if gone := data.past():
            taken(HOLE_TAKEN_AS % gone)
            held = None
            found = True
        piece = data.readline(longest + 1 - length if held is not None else PIECE)
        if not piece:
            break
        taken(piece)
        found = True
        length += len(piece)
        whole = piece.endswith(b"\n")
        if held is not None:
            held.append(piece)
            if length > longest and not whole:
                held = None
    return (None if held is None else b"".join(held)), whole, found


def held_size(line: bytes) -> int:
    """About how many bytes a line of JSON takes once it is read, and no
    fewer: its own, and so many for each value it holds, counted by what
    sets them apart. A line of nothing but small values takes dozens of
    times its length, which is the session's to write: what is bounded
    by the bytes read alone is not bounded in what it holds. Not what is
    within its strings: a comma or a brace there is a character of a
    text, and sets no value apart. A string a half written line leaves
    open is not one, what is in it counts as if it were outside. An
    escaped quote or backslash is taken out before the quotes are
    paired, then all but the quotes and what sets values apart, which
    leaves the strings in every other piece between quotes. Those are
    taken HELD_PIECE at a time, with whether one starts within a string:
    a line of nothing but small strings is as many pieces as it has
    quotes, which held at once take dozens of times its length. Its bytes
    count for more where one of them is past ASCII, see
    HELD_BY_WIDE_BYTE."""
    bare = line.replace(b"\\\\", b"").replace(b'\\"', b"")
    marks = bare.translate(None, _NOT_COUNTED)
    del bare
    values = 0
    within = False
    # The marks since the last quote, of a string a half written line
    # leaves open
    since_quote = 0
    for start in range(0, len(marks), HELD_PIECE):
        pieces = marks[start : start + HELD_PIECE].split(b'"')
        values += sum(map(len, pieces[1 if within else 0 :: 2]))
        quotes = len(pieces) - 1
        since_quote = len(pieces[-1]) + (since_quote if not quotes else 0)
        within ^= quotes % 2 == 1
    if within:
        values += since_quote
    return held_by(line) * len(line) + HELD_BY_LINE + HELD_BY_VALUE * values


def held_by(text: str | bytes) -> int:
    """How many bytes each character or byte of a text takes once it is
    held as a string, at the most: Python keeps a string at the width of
    its widest character, and one past ASCII is counted as wide as any
    can be."""
    return HELD_BY_BYTE if text.isascii() else HELD_BY_WIDE_BYTE


def held_object(line: bytes) -> tuple[dict | None, int]:
    """The JSON object a line holds, with about how much it takes once
    read (see held_size). None for a line that holds none, and for one
    that would take more than MOST_LINE_HELD, which is not taken apart:
    the size says which. The one rule for what a session wrote, in a
    transcript, a body or what claude says to a chat."""
    held = held_size(line)
    return (json_object(line) if held <= MOST_LINE_HELD else None), held


class Unreadable(dict[str, str]):
    """The entry the launcher puts in the place of what it could not read
    of a transcript, of the kind UNREADABLE, with what it says of it as
    its text: a line that holds no entry (see line_read), or the rest of
    the transcript. Told apart by its class, which no line of JSON is
    read as: a session that writes the same object into its transcript
    writes an entry of a kind nothing reads, not the launcher's word."""

    def __init__(self, text: str) -> None:
        super().__init__(type=UNREADABLE, text=text)


def line_read(line: bytes | None) -> tuple[dict | None, int]:
    """A whole line of a transcript as the entry it holds, none for an
    empty one, with about how much that takes once read (see held_size).
    A line that holds none, or was not read, too long or with a hole in
    it (see bounded_lines), is an entry that says so (see Unreadable),
    which takes no more than an empty line: Claude Code writes no such
    line, a session that writes half a line ahead of an entry does, and
    what it did there must not go without a word."""
    if line is None:
        return Unreadable(TOO_LONG), HELD_BY_LINE
    entry, held = held_object(line)
    if entry is not None:
        return entry, held
    if held > MOST_LINE_HELD:
        return Unreadable(TOO_LONG), HELD_BY_LINE
    if not line.strip():
        return None, 0
    shown = line[:UNREADABLE_SHOWN].decode("utf-8", "replace").rstrip("\n")
    return Unreadable(shown), HELD_BY_LINE


def line_entry(line: bytes | None) -> dict | None:
    """A whole line of a transcript as the entry it holds, see line_read."""
    return line_read(line)[0]


# How deep the objects and arrays of a JSON object may be nested, it
# among them, for json_object to take it. Claude Code's own go 15 deep.
# Python reads one some ten thousand deep, and what is then done with a
# value, str(), ==, json.dumps, runs into the limit of its recursion
# near as deep: a session could have the line read, then the trace end
# in a traceback where its value is first written out.
MOST_NESTED = 256


def json_object(text: str | bytes) -> dict | None:
    """The JSON object a text holds, none for anything else: a line cut
    off by a launcher that was killed or half written by a running
    session, one that holds another kind of value, and one nested deeper
    than MOST_NESTED, which is a session's doing."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict):
        return None
    # Not walked where it cannot be so deep, a text with fewer brackets
    if text.count("{") + text.count("[") > MOST_NESTED and _nested_past(
        found, MOST_NESTED
    ):
        return None
    return found


def _nested_past(value: dict | list, most: int) -> bool:
    """Whether objects and arrays are nested in a value deeper than most,
    it among them. Without recursion, and by its objects and arrays
    alone."""
    pending: list[tuple[dict | list, int]] = [(value, 1)]
    while pending:
        held, depth = pending.pop()
        if depth > most:
            return True
        within = held.values() if isinstance(held, dict) else held
        pending += [
            (each, depth + 1) for each in within if isinstance(each, (dict, list))
        ]
    return False


def settings_object(path: str | Path) -> dict:
    """What a settings file of Claude Code holds, nothing for one that is
    not there, not to be read, or that a session made too large or nested
    too deep to read. Through a link, as Claude Code reads it and as a
    user keeps the one of ~/.claude, but never from a pipe or a device a
    session put there, which would not end."""
    content = read_plain(path, SETTINGS_BYTES, links=True)
    return {} if isinstance(content, NotRead) else json_object(content) or {}


def expand_home(path: str, home: str) -> str:
    """A path with a leading ~ as the home directory it stands for. The
    shell does not expand it everywhere (--add-dir=~/x), and nothing else
    does in a config file or in what git and Claude Code keep."""
    if path == "~":
        return home
    return home + path[1:] if path.startswith("~/") else path
