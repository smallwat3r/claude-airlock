"""What the launcher keeps of earlier launches that a session could have
turned to its use since, for later launches to go by:

- The files of secrets that were hidden through a link named as one (see
  hidden_files of hidden.py). A session can remove the link, and with it
  all that said the file holds secrets: they go on being hidden while
  they are there. Each by the directory it was searched in, the project,
  a directory mounted next to it or a part of ~/.claude, whichever
  project's session had it: a session can leave any number of such links
  in what it is given, and those of one directory push out none of
  another's. No more than MOST_REMEMBERED in each, and none forgotten
  while it is there, see remember. A session can as well have the link
  lead to a file of the user's that holds no secrets, for it to read as
  empty in every later session: each launch says which files are hidden
  for that alone, see say_hidden_again, and the user removes the entry
  of one to have it back.
- The directories that were a session's to write, each with where it led
  then (see WrittenDir). A link a session left in one is still its doing
  once the directory is mounted read-only, or not at all (see
  refuse_withheld_dirs of extra_dirs.py). Of every project at once, a
  directory is the same whichever project's session had it, the latest
  MOST_REMEMBERED of them.

What is gone is not forgotten for that alone: a volume can be away at one
launch, a directory moved aside for a while, and be back at the next, its
links with it. Past MOST_REMEMBERED the gone are let go of first, see
_within_most.

A record that cannot be read is set aside, and no launch starts while one
is: what it kept would not be gone by, and a session could have had a
directory it wrote, or a file hidden for a link it removed, forgotten
that way. The user puts it back once it is mended, or removes it to start
anew."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TypeIs

from ...errors import Fatal
from ...events import flat
from ...files import GONE
from ...notice import warn
from ...paths import is_within, nearest, overlap
from ...settings import Host
from ...state import REMEMBERED_BYTES, SET_ASIDE, Document, Unread

# Of the directories written, as many as are kept, and of the files hidden
# through a link, as many in each directory searched: as REMEMBERED_BYTES
# of state.py has them, the bytes of the record that are read
MOST_REMEMBERED = 1000
# Of the files hidden only because a link once led to them, as many as a
# launch names, see say_hidden_again
NAMED_AGAIN = 3


@dataclass(frozen=True)
class WrittenDir:
    """A directory that was a session's to write, by its path (path), and
    where it led when the session was given it (led): what the session
    wrote is there, whatever has become of the path since. A session that
    could write the directory above it can have made it a link, for the
    path to lead where the session chose, ~/.aws: so where it led is
    never asked again. None for one an earlier version of the launcher
    kept, by its path alone: see Written of withheld.py for how such a
    one is taken."""

    path: str
    led: str | None = None

    @classmethod
    def given(cls, path: str) -> WrittenDir:
        """A directory a session is given to write now, with where it
        leads now."""
        return cls(path, os.path.realpath(path))


def _absolute(value: object) -> TypeIs[str]:
    """Whether a value of the record is an absolute path."""
    return isinstance(value, str) and os.path.isabs(value)


def _paths(value: object) -> tuple[str, ...]:
    """The absolute paths of a field of the record, none of what is no
    such path."""
    if not isinstance(value, list):
        return ()
    return tuple(path for path in value if _absolute(path))


def _hidden_through_links(value: object) -> dict[str, tuple[str, ...]]:
    """The files of the record hidden through a link, by the directory
    each was searched in, none of what is no such entry. A list is what an
    earlier version kept, one for all directories: each of it is taken by
    the directory it is in, as _hidden_kept takes one found in none of
    those searched, until a launch searches it."""
    if isinstance(value, list):
        by_dir: dict[str, list[str]] = {}
        for path in _paths(value):
            by_dir.setdefault(os.path.dirname(path), []).append(path)
        return {directory: tuple(files) for directory, files in by_dir.items()}
    if not isinstance(value, dict):
        return {}
    listed = {
        directory: _paths(files)
        for directory, files in value.items()
        if _absolute(directory)
    }
    return {directory: files for directory, files in listed.items() if files}


def _written_dirs(value: object) -> tuple[WrittenDir, ...]:
    """The directories of the record that were a session's to write, none
    of what is no such entry: each by its absolute path, with where it led
    when that is an absolute path, and without it when it is not, as an
    earlier version kept it. A path alone is one of those."""
    if not isinstance(value, list):
        return ()
    found = []
    for entry in value:
        if _absolute(entry):
            found.append(WrittenDir(entry))
        elif isinstance(entry, dict) and _absolute(path := entry.get("path")):
            led = entry.get("led")
            found.append(WrittenDir(path, led if _absolute(led) else None))
    return tuple(found)


def _not_gone(path: str) -> bool:
    """Whether a file can be there: not when nothing is, but when what
    it is in is closed to the launcher, which a session can make it, for
    the file to be forgotten and readable once it is opened again."""
    try:
        os.lstat(path)
    except OSError as problem:
        return problem.errno not in GONE
    return True


def _led_there(written: WrittenDir) -> bool:
    """Whether what a session wrote in a directory can be there still:
    where it led when it was given, or, of one kept by its path alone, the
    path, see _not_gone. Not where either leads now: a link a session made
    in the place of the directory keeps it, as what it led to has to be
    gone for it to be forgotten."""
    return _not_gone(written.led or written.path)


def _latest[T](
    kept: Sequence[T], added: Iterable[T], there: Callable[[T], bool]
) -> tuple[T, ...]:
    """What was kept and what is added, the added last, each once, no
    more than MOST_REMEMBERED of them, see _within_most."""
    new = list(dict.fromkeys(added))
    again = set(new)
    latest = [each for each in kept if each not in again] + new
    return tuple(_within_most(latest, there))


def _within_most[T](latest: Sequence[T], there: Callable[[T], bool]) -> list[T]:
    """No more than MOST_REMEMBERED of what is kept, in the order kept,
    the latest last: past that, those not there any more (there) are let
    go of first, the oldest first, then the oldest. Only then is any
    looked at for being there."""
    surplus = len(latest) - MOST_REMEMBERED
    if surplus <= 0:
        return list(latest)
    gone: set[int] = set()
    for at, each in enumerate(latest):
        if len(gone) == surplus:
            break
        if not there(each):
            gone.add(at)
    left = [each for at, each in enumerate(latest) if at not in gone]
    return left[-MOST_REMEMBERED:]


def _hidden_kept(
    kept: Mapping[str, Sequence[str]], added: Iterable[str], searched: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """The files hidden through a link that are kept (see Remembered),
    with those found at this launch (added) each by the directory
    searched nearest above it (searched), or by the one it is in when it
    is in none: out of any other list it was in, and the latest of its
    own. Of each list a directory searched reaches, in it or holding it,
    and of each added to, none that is not there any more, see _not_gone.
    The rest as they were, those of a directory that is gone too: a
    launch spends no look on what it does not search. No more lists than
    MOST_REMEMBERED, see _within_most."""
    placed: dict[str, list[str]] = {}
    for path in dict.fromkeys(added):
        directory = nearest(path, searched, within=is_within) or os.path.dirname(path)
        placed.setdefault(directory, []).append(path)
    moved = {path for paths in placed.values() for path in paths}
    lists = {}
    for directory in dict.fromkeys([*kept, *placed]):
        files = [path for path in kept.get(directory, ()) if path not in moved]
        files += placed.get(directory, [])
        if directory in placed or any(overlap(directory, d) for d in searched):
            files = [path for path in files if _not_gone(path)]
        if files:
            lists[directory] = tuple(files)
    return {each: lists[each] for each in _within_most(list(lists), _not_gone)}


def hidden_in(
    kept: Mapping[str, Sequence[str]], directories: Sequence[str]
) -> tuple[str, ...]:
    """The files hidden through a link at earlier launches (kept, see
    Remembered) that can be in some directories: those of each directory
    searched that is one of them, in one or holds one, as written or by
    where they lead. Not those of another, which no search of these
    reaches, and which a launch spends no look on."""
    real = [os.path.realpath(each) for each in directories]
    found: dict[str, None] = {}
    for searched, files in kept.items():
        leads = os.path.realpath(searched)
        if any(overlap(searched, each) for each in directories) or any(
            overlap(leads, each) for each in real
        ):
            found.update(dict.fromkeys(files))
    return tuple(found)


@dataclass(frozen=True)
class Remembered:
    """What earlier launches left to go by, see the module."""

    # By the directory each was searched in
    hidden_through_links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    written: tuple[WrittenDir, ...] = ()

    @classmethod
    def load(cls, host: Host) -> Remembered:
        """What is kept, nothing when nothing is. Fatal while a record
        that could not be read is set aside, see _refuse_set_aside, and
        for one that cannot be read now, which is set aside first, see
        Document.set_aside: what it would have kept hidden or refused
        would not be, a session's doing for the next one to have."""
        record = host.state.remembered
        _refuse_set_aside(record)
        said = record.read()
        if isinstance(said, Unread):
            # By this launcher, or another that was first to
            record.set_aside()
            _refuse_set_aside(record, said.why)
            raise _unread(record, f"cannot be read ({said.why})")
        if said is None:
            return cls()
        return cls(
            _hidden_through_links(said.get("hidden_through_links")),
            _written_dirs(said.get("written")),
        )

    def save(self, host: Host) -> None:
        """Write it whole, in the place of what was kept, a path to a line
        for the user to find one and remove it, see say_hidden_again.
        Fatal for more than load reads back, REMEMBERED_BYTES: what it
        would have kept hidden or refused would no longer be."""
        text = json.dumps(dataclasses.asdict(self), indent=1)
        if len(text) > REMEMBERED_BYTES:
            raise Fatal(
                f"cannot keep what this launch hid in {flat(host.state.remembered.path)}:"
                f" it would be more than the {REMEMBERED_BYTES >> 20} MB a launch"
                " reads back, a session may have made it so. Remove there from"
                " hidden_through_links the paths of files that hold no secrets"
                " for a session to start"
            )
        host.state.remembered.write(text)

    def adding(
        self,
        hidden_through_links: Iterable[str],
        written: Iterable[WrittenDir],
        searched: Sequence[str] = (),
    ) -> Remembered:
        """What is kept with this added: the files hidden through a link
        by the directories searched for them (searched), see _hidden_kept,
        and of the directories the latest where what a session wrote can
        still be, see _latest and _led_there. A directory that led
        elsewhere when it was given again is another, and both are
        kept."""
        return Remembered(
            _hidden_kept(self.hidden_through_links, hidden_through_links, searched),
            _latest(self.written, written, _led_there),
        )


def remember(
    host: Host,
    *,
    hidden_through_links: Iterable[str] = (),
    searched: Sequence[str] = (),
    written: Iterable[str] = (),
) -> None:
    """Add to what is kept: files hidden through a link, by the
    directories searched for them (searched, see _hidden_kept), and
    directories a session is given to write now, each with where it leads
    now (see WrittenDir). Under a lock, other launchers add to it too.
    Fatal past MOST_REMEMBERED files in a directory, see
    _refuse_past_most_remembered, and for a record that cannot be read,
    see Remembered.load: written anew, it would hold none of what it
    kept."""
    given = [WrittenDir.given(path) for path in written]
    with host.state.remembered.locked():
        before = Remembered.load(host)
        kept = before.adding(hidden_through_links, given, searched)
        _refuse_past_most_remembered(before, kept, host)
        kept.save(host)


def _set_aside(record: Document) -> list[str]:
    """The records that could not be read, set aside next to it, see
    Document.set_aside, the oldest first. Fatal when that cannot be told:
    none would be taken for none."""
    directory, name = os.path.split(record.path)
    try:
        names = os.listdir(directory)
    except OSError as problem:
        if problem.errno in GONE:
            return []
        could_not = f"cannot be told to be set aside or not ({problem.strerror})"
        raise _unread(record, could_not) from None
    return [
        os.path.join(directory, each)
        for each in sorted(names)
        if each.startswith(name + SET_ASIDE)
    ]


def _refuse_set_aside(record: Document, why: str = "") -> None:
    """Fatal while a record that could not be read is set aside, named,
    with why it could not be when that is known."""
    aside = _set_aside(record)
    if aside:
        could_not = f"could not be read ({why})" if why else "could not be read"
        raise _unread(record, could_not, *aside)


def _unread(record: Document, why: str, *aside: str) -> Fatal:
    """What is said of a record that is not gone by (why), and where it
    is set aside (aside), when it is: what earlier launches found a
    session could write and the files they hid through a link would not
    be, without it, which a session can have made it for."""
    if aside:
        where = ", ".join(flat(each) for each in aside)
        put_right = (
            f"is set aside as {where}. Put it back as {flat(record.path)} once"
            " it is mended, or remove it to start anew,"
        )
    else:
        put_right = "is not gone by. Mend it, or remove it to start anew,"
    return Fatal(
        f"{flat(record.path)} {why}, and {put_right} for a session to start:"
        " what earlier launches found a session could write, and the files"
        " they hid through a link, would be forgotten without it"
    )


def _refuse_past_most_remembered(
    before: Remembered, kept: Remembered, host: Host
) -> None:
    """Fatal for more files hidden through a link in a directory than
    MOST_REMEMBERED, of those a launch changes the list of (from before
    to kept), the latest named: none is forgotten while it is there, as
    it would be read the next time, and a session can leave any number
    of links, to its own files or to the user's. Said with what to
    remove of the record to make room."""
    for directory, files in kept.hidden_through_links.items():
        changed = files != before.hidden_through_links.get(directory)
        if changed and len(files) > MOST_REMEMBERED:
            raise Fatal(
                f"more than {MOST_REMEMBERED} files hidden through a link in"
                f" {flat(directory)} to remember, {flat(files[-1])} among them,"
                " a session may have made them: remove from hidden_through_links"
                f" in {flat(host.state.remembered.path)} the paths of those that hold no"
                " secrets, or those files, for a session to start"
            )


def say_hidden_again(host: Host, files: Iterable[str]) -> None:
    """Say which files are hidden only because a link named as a file of
    secrets led to them at an earlier launch, the link gone since: a
    session can have left the link to a file of the user's that holds no
    secrets, for it to read as empty in every later session. On one line,
    how many, the first few (NAMED_AGAIN), and what to remove of the
    record to have one read again. Nothing when there is none."""
    again = list(dict.fromkeys(files))
    if not again:
        return
    one = len(again) == 1
    named = ", ".join(flat(path) for path in again[:NAMED_AGAIN])
    more = len(again) - NAMED_AGAIN
    listed = f"{named} and {more} more" if more > 0 else named
    warn(
        f"{len(again)} {'file is' if one else 'files are'} hidden only because a"
        f" link named as a file of secrets led to {'it' if one else 'each'} at an"
        f" earlier launch, though the link is gone: {listed}. To have"
        f" {'it' if one else 'one'} read again, remove its path from"
        f" hidden_through_links in {flat(host.state.remembered.path)}"
    )
