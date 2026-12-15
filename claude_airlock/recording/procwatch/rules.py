"""Which files are taken to hold secrets, by the rules the launcher gives
the watcher (see secrets.py), and the files of them noted of each process,
once each. gVisor tells what is opened by the same rules, see gvisor.py,
and a trace holds the paths of Claude Code's own file tools against them.
The launcher hides files by the same names, see matched and hidden.py."""

from __future__ import annotations

import enum
import fnmatch
import functools
import json
import os
import re
import unicodedata
from collections.abc import Hashable, Iterable, Mapping, Sequence

# The files of secrets seen open that are noted of each kind, one for each
# process and file: a session can open them in as many processes as it
# likes, and must not fill the part of the record kept for its
# connections that way, nor have what opens files of one kind keep those
# of another from being noted (a test runner that reads the project's
# .env each time it runs, then gh's login). More than the runs of gh or
# ssh of a long session as a rule. The launcher names eight kinds (see
# secrets.py): 4000 lines at most, a few hundred kB, and less than 2.5 MB
# of the part of the record kept for connections (RESERVED of record.py)
# even where every path is as long as one that is kept (MOST_ARGUMENT of
# proc.py)
MOST_OPENED = 500
# What the kernel puts after the path of a file that was removed while
# it was open
DELETED = " (deleted)"
# The characters that are not ASCII and fold to ASCII, see folded: ß and
# ẞ to ss, ſ to s, İ to i with a dot above, ŉ to ʼn, ẚ to aʾ, the kelvin
# sign to k, the Latin ligatures (ﬀ to ﬆ), and the Greek question mark
# and varia, which Unicode's normal forms make ; and `. All there are,
# as Unicode 14 to 15.1 has them (Python 3.11 to 3.13), see
# test_secrets.py
FOLDED_TO_ASCII = (
    "\u00df\u0130\u0149\u017f\u037e\u1e9a\u1e9e\u1fef\u212a"
    "\ufb00\ufb01\ufb02\ufb03\ufb04\ufb05\ufb06"
)
# A run of ASCII
_ASCII = re.compile(r"[\x00-\x7f]+")


def folded(name: str) -> str:
    """A name in the one form every spelling of it has where a file
    system folds case and Unicode forms, as macOS's APFS does: .ENV and
    .env, an é composed and one decomposed. Unicode's own, the canonical
    caseless match, composed (NFC)."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


# The start of the name of the group of each glob, see _globs
_GLOB = "glob"


@functools.lru_cache(maxsize=64)
def _globs(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Some globs of fnmatch as two expressions that match a name whole,
    each glob an alternative of both in its place: of one folded (see
    folded, its special characters are ASCII, which stay as they are), of
    the other as written. An alternative is a group named for the place
    of its glob, and a match is of the first one that matches, which is
    the group it closes last (lastgroup). One match of each for a name, in
    place of two of fnmatch for each glob: the launcher asks it of every
    name in a project, see hidden.py. The same expression twice where
    the globs fold to themselves. Kept, the globs are few."""

    def either(globs: Iterable[str]) -> re.Pattern[str]:
        return re.compile(
            "|".join(
                f"(?P<{_GLOB}{place}>{fnmatch.translate(glob)})"
                for place, glob in enumerate(globs)
            )
        )

    folded_globs = tuple(map(folded, patterns))
    as_written = either(patterns)
    if folded_globs == patterns:
        return as_written, as_written
    return either(folded_globs), as_written


def matched(name: str, patterns: Iterable[str]) -> str | None:
    """The first of some globs of fnmatch a name matches, none when it
    matches none. In any case and Unicode form, see folded: where a file
    system folds them, .ENV is the file dotenv reads as .env, and where it
    does not, holding .ENV for one errs on the safe side. Or as both are
    written: a letter can fold to two (ß to ss), which a ? or a class of
    the glob as written matches. A glob of fnmatch takes no more than a
    pass over a name, which can be the session's to choose, and all of
    them no more than a pass each."""
    globs = tuple(patterns)
    if not globs:
        return None
    by_folded, as_written = _globs(globs)
    folded_name = folded(name)
    found = [by_folded.match(folded_name)]
    # Of the name as written, unless that is the same match
    if name != folded_name or as_written is not by_folded:
        found.append(as_written.match(name))
    places = [
        int(one.lastgroup.removeprefix(_GLOB))
        for one in found
        if one is not None and one.lastgroup is not None
    ]
    return globs[min(places)] if places else None


def _longest_ascii(texts: Iterable[str]) -> str:
    """The longest run of ASCII in what some texts fold to, see folded,
    empty when there is none."""
    runs = (run for text in texts for run in _ASCII.findall(folded(text)))
    return max(runs, key=len, default="")


def _kinds(said: object) -> dict[str, str]:
    """Paths or names, each with a kind of secrets, as the launcher
    wrote them: none of what is not."""
    if not isinstance(said, dict):
        return {}
    return {
        str(key): str(kind)
        for key, kind in said.items()
        if isinstance(key, str) and isinstance(kind, str)
    }


def _names(said: object) -> tuple[str, ...]:
    if not isinstance(said, list):
        return ()
    return tuple(name for name in said if isinstance(name, str))


def _under(directories: Sequence[str]) -> tuple[str, ...]:
    """Directories, each as a path in it starts: with a / at its end,
    one alone for the root."""
    return tuple(os.path.join(normal(directory), "") for directory in directories)


def normal(path: str) -> str:
    """A path as the rules hold it, the way Linux takes it: its . and ..
    worked out, and the slashes it starts with as one. normpath keeps
    two of those, as POSIX lets a system read // as it likes, and Linux
    reads them as one: a session that names //home/me/.ssh/id_ed25519
    opens the key all the same."""
    found = os.path.normpath(path)
    return "/" + found.lstrip("/") if found.startswith("/") else found


class Secrets:
    """Which files are taken to hold secrets, by the path a process holds
    one under, each with the kind of secrets it holds: a file by its
    path, a file in a directory but for the names passed over there (a
    public key, the hosts ssh knows), and a file of a name in one of the
    roots, but for the templates of those names, both in any case (see
    matched). The roots are where files of those names are hidden from a
    session (the project and the directories mounted next to it, see
    hidden_files of hidden.py): one made elsewhere, in /tmp say, is no
    secret kept from it. The launcher says which they are (see
    secrets.py), the watcher is given them as JSON."""

    def __init__(
        self,
        files: Mapping[str, str] | None = None,
        dirs: Mapping[str, str] | None = None,
        passed: Sequence[str] = (),
        names: Mapping[str, str] | None = None,
        exempt: Sequence[str] = (),
        roots: Sequence[str] = (),
    ) -> None:
        self._files = {normal(path): kind for path, kind in (files or {}).items()}
        self._dirs = {
            normal(directory) + "/": kind for directory, kind in (dirs or {}).items()
        }
        self._passed = tuple(passed)
        self._names = dict(names or {})
        # Those globs, as matched is given them for each name
        self._globs = tuple(self._names)
        self._exempt = frozenset(exempt)
        # As a name is held against them, see folded
        self._exempt_folded = frozenset(folded(name) for name in self._exempt)
        self._roots = _under(roots)

    @classmethod
    def read(cls, said: str) -> Secrets:
        """The rules as as_json wrote them. Raises ValueError for what is
        not JSON, and passes over what is not one of them."""
        rules = json.loads(said)
        if not isinstance(rules, dict):
            rules = {}
        return cls(
            _kinds(rules.get("files")),
            _kinds(rules.get("dirs")),
            _names(rules.get("passed")),
            _kinds(rules.get("names")),
            _names(rules.get("exempt")),
            _names(rules.get("roots")),
        )

    def as_json(self) -> str:
        """The rules, for the watcher to be given on its command line."""
        return json.dumps(
            {
                "files": self._files,
                "dirs": {
                    directory.rstrip("/"): kind
                    for directory, kind in self._dirs.items()
                },
                "passed": list(self._passed),
                "names": self._names,
                "exempt": sorted(self._exempt),
                "roots": [normal(root) for root in self._roots],
            },
            separators=(",", ":"),
        )

    def places(self) -> tuple[Mapping[str, str], Mapping[str, str]]:
        """The files of secrets by their paths, and the directories every
        file below which is one but for the names passed over, each with
        its kind: those of the rules that are not names."""
        dirs = {directory.rstrip("/"): kind for directory, kind in self._dirs.items()}
        return self._files, dirs

    def markers(self) -> tuple[bytes, ...] | None:
        """Bytes of which a path taken to hold secrets has one at least,
        in some case, see passes_over: of the name of each file and
        directory, and of each pattern, the longest run of ASCII in what
        it folds to (see folded), which is in lower case. None when one
        has no run that has to be there, or a pattern has a class of
        letters ([ab]), whose letters need not be."""
        found = [[os.path.basename(path)] for path in self._files]
        found += [[os.path.basename(d.rstrip("/"))] for d in self._dirs]
        for pattern in self._names:
            if "[" in pattern:
                return None
            found.append(pattern.replace("?", "*").split("*"))
        markers = [_longest_ascii(texts) for texts in found]
        if not all(markers):
            return None
        return tuple(dict.fromkeys(marker.encode() for marker in markers))

    @functools.cached_property
    def _marks(self) -> re.Pattern[bytes] | None:
        """What passes_over looks for, any one of: the markers, and the
        characters of FOLDED_TO_ASCII that fold to one of their letters,
        each as UTF-8, which a name can have in place of that letter. One
        search, which is many times quicker than one for each. None
        without markers, see markers."""
        markers = self.markers()
        if markers is None:
            return None
        letters = set(b"".join(markers).decode())
        odd = [
            character.encode()
            for character in FOLDED_TO_ASCII
            if letters & set(folded(character))
        ]
        return re.compile(b"|".join(re.escape(each) for each in (*markers, *odd)))

    def passes_over(self, payload: bytes) -> bool:
        """Whether bytes that tell of a path, a message of gVisor (see
        gvisor.py), may be passed over unread, as most of what is opened
        is: they hold none of the markers in any case of their ASCII
        letters, nor a character that folds to one of those, which a path
        taken to hold secrets would. Lowered, which leaves what is not
        ASCII as it is. Never without markers to look for."""
        marks = self._marks
        return marks is not None and marks.search(payload.lower()) is None

    def of(self, path: str) -> str | None:
        """The kind of secrets a file holds, none for one that is not
        taken to hold any, see found."""
        found = self.found(path)
        return None if found is None else found[0]

    def found(self, path: str) -> tuple[str, bool] | None:
        """The kind of secrets a file holds, and whether it is taken to
        by its name alone, as one of a name hidden from a session in one
        of the roots: none for one that is not taken to hold any. Of an
        absolute path only: what a descriptor links to otherwise (a
        socket, a pipe) is no file. A name in a root in any case, see
        matched. A name passed over in a directory only as it is written:
        in another case it is another file where case tells names apart,
        and held for one, a key named CONFIG in ~/.ssh would go unsaid.
        The names are the session's to choose, each pattern is the
        launcher's."""
        if not path.startswith("/"):
            return None
        path = normal(path.removesuffix(DELETED))
        kind = self._files.get(path)
        if kind:
            return kind, False
        name = os.path.basename(path)
        for directory, kind in self._dirs.items():
            if path.startswith(directory):
                passed = any(fnmatch.fnmatchcase(name, one) for one in self._passed)
                return None if passed else (kind, False)
        if not path.startswith(self._roots):
            return None
        pattern = matched(name, self._globs)
        if pattern is None or folded(name) in self._exempt_folded:
            return None
        return self._names[pattern], True


class Telling(enum.Enum):
    """What to do of a file of secrets a process was seen to open, see
    OpenedOnce."""

    # Note it
    NEW = enum.auto()
    # Nothing: it was noted already, or there were too many of its kind
    KNOWN = enum.auto()
    # Note that there were more of its kind than are noted, this once
    TOO_MANY = enum.auto()


class OpenedOnce:
    """The files of secrets noted of each process, for one to be noted
    once for each process and file, and no more than MOST_OPENED of each
    kind: a session can open them in as many processes as it likes, and
    what it opens of one kind is not to keep another from being noted. A
    process is known by what the caller gives, its id and when it started
    say.

    A file taken to hold secrets by its name alone (see Secrets.found) is
    noted once for each program and file instead, of a process whose
    program is known: it is hidden from the session and reads as empty,
    what is told by it is which programs went for it, and a test runner
    that reads the project's .env each time it runs is one program."""

    def __init__(self) -> None:
        self._noted: dict[Hashable, set[str]] = {}
        # Of the files of a name hidden from the session, each noted with
        # the program that opened it
        self._named: set[tuple[str, str]] = set()
        # How many were noted of each kind, and the kinds there were more
        # of than are noted
        self._counts: dict[str, int] = {}
        self._too_many: set[str] = set()

    @property
    def too_many(self) -> frozenset[str]:
        """The kinds of secrets more files of which were opened than are
        noted, none while there were not."""
        return frozenset(self._too_many)

    def take(
        self, process: Hashable, path: str, kind: str, program: str = ""
    ) -> Telling:
        """What to do of a file of a kind of secrets a process holds:
        program is what the process runs where the file is taken to hold
        them by its name alone, empty for any other file, or where that
        is not known. The kinds are those the launcher's rules name."""
        if kind in self._too_many or path in self._noted.get(process, ()):
            return Telling.KNOWN
        named = (program, normal(path))
        if program and named in self._named:
            return Telling.KNOWN
        if self._counts.get(kind, 0) >= MOST_OPENED:
            self._too_many.add(kind)
            return Telling.TOO_MANY
        self._counts[kind] = self._counts.get(kind, 0) + 1
        self._noted.setdefault(process, set()).add(path)
        if program:
            self._named.add(named)
        return Telling.NEW

    def forget(self, process: Hashable) -> None:
        """A process that is another now: its files are noted again, and
        counted again."""
        self._noted.pop(process, None)
