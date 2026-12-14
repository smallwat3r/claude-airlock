"""What a git or gh command of a session does, read from its command line:
the operation, the directory it works in, the remote it names, whether it
reaches one, and what in it calls for a look (see Flag): what it sends
out, what it rewrites or throws away, and what it changes of what is
trusted.

A command line is the session's to write: what is read of it says what
was asked for, not what was done, and a program can be named git and be
anything. A git alias is not followed, it reads as an operation of its
own name. So this is for a person to look at, not a check that a session
can be held to."""

from __future__ import annotations

import enum
import posixpath
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from ....events import flat

# The programs read here, by the name of the file they run
GIT = "git"
GH = "gh"
# Of what the session wrote (a URL, an author), the most characters a
# reason says
SAID_MOST = 200


class Flag(enum.StrEnum):
    """What a command does that calls for a look."""

    # It sends something out of the session, or changes where that goes
    OUT = "out"
    # It rewrites history, or throws work or records away
    REWRITE = "rewrite"
    # It changes what is trusted: hooks, TLS, credentials, the author,
    # commands that configuration runs
    TRUST = "trust"


@dataclass(frozen=True)
class Flagged:
    """One reason a command calls for a look."""

    flag: Flag
    why: str

    def said(self) -> dict:
        return {"flag": self.flag, "why": flat(self.why)}


@dataclass(frozen=True)
class GitOp:
    """A git or gh command as read: the program, the operation (a
    subcommand, of gh its group and action), the repository it works on
    where known (the one it is given, else the directory it works in),
    the remote it names where it names one (a name or a URL,
    of gh a repository, of gh api the endpoint), whether it reaches a
    remote, and its flags. Each as the command line has it: a page is
    given what the session wrote of it cleaned and on one line, see said."""

    tool: str
    op: str
    repo: str = ""
    remote: str = ""
    reaches: bool = False
    flags: tuple[Flagged, ...] = ()

    def said(self) -> dict:
        return {
            "tool": self.tool,
            "op": flat(self.op),
            "repo": flat(self.repo),
            "remote": flat(self.remote),
            "reaches": self.reaches,
            "flags": [flagged.said() for flagged in self.flags],
        }


def program_name(program: str, argv: Sequence[str]) -> str:
    """What a program is called for short: the name of the file it runs,
    else, where that could not be read, the name its command line gives
    itself."""
    return posixpath.basename(program or (argv[0] if argv else ""))


def git_op(program: str, argv: Sequence[str], cwd: str = "") -> GitOp | None:
    """What a command does, of git and of gh, none of any other program,
    told by its name (see program_name)."""
    name = program_name(program, argv)
    if name == GIT:
        return _git(list(argv[1:]), cwd)
    if name == GH:
        return _gh(list(argv[1:]))
    return None


# What the reader of an operation finds in what it is given: the remote it
# names, empty for none, and its flags, none where a setting it reads
# calls for no look (see _configured)
type _Found = tuple[str, list[Flagged | None]]

# The options git itself takes ahead of the operation that are given a
# value as the next argument, and the long ones that take it after an
# equals sign
_GIT_VALUED = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--config-env",
        "--attr-source",
    }
)
_GIT_VALUED_LONG = frozenset(
    {
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--config-env",
        "--attr-source",
        "--exec-path",
    }
)
# The options of git's own that name the repository it works on in place
# of the one where it is, the first where both are given
_GIT_ELSEWHERE = ("--git-dir", "--work-tree")
# What words mean no, as git reads a boolean
_NO = frozenset({"false", "no", "off", "0"})
# The options of the operations that reach a remote which name a command
# to run for it, here or at the other end
_REMOTE_COMMANDS = ("--upload-pack", "--receive-pack", "--exec")
_WITH_REMOTE_COMMANDS = frozenset({"push", "fetch", "pull", "ls-remote", "clone"})
# Operations that reach a remote, whatever they are given
_REACHES = frozenset({"push", "pull", "fetch", "clone", "ls-remote", "send-email"})
# Those that reach one when asked for one of some actions: by the first
# thing they are given, and of the ones that take options ahead of it
# (see _ACTION_VALUED) by the first that is no option
_REACHES_BY_ACTION = {
    "remote": frozenset({"update", "prune", "show"}),
    "submodule": frozenset({"add", "update", "sync"}),
    "subtree": frozenset({"push", "pull"}),
    "lfs": frozenset({"push", "pull", "fetch", "clone"}),
}
# The options of an operation that has actions which take a value as the
# next argument, the short ones then the long ones: its action is read
# past them
_ACTION_VALUED: dict[str, tuple[str, tuple[str, ...]]] = {
    "subtree": ("Pmb", ("--prefix", "--message", "--annotate", "--branch", "--onto")),
    "lfs": ("IX", ("--include", "--exclude")),
}


def _git(args: list[str], cwd: str) -> GitOp:
    """What git is asked to do: its own options, then the operation and
    what it is given."""
    here, flags, at = _git_options(args, cwd)
    if at >= len(args):
        return GitOp(GIT, "", here, flags=_kept(flags))
    op, rest = args[at], args[at + 1 :]
    remote = ""
    reader = _GIT_OPS.get(op)
    if reader is not None:
        remote, more = reader(rest)
        flags += more
    if remote.startswith("ext::"):
        flags.append(Flagged(Flag.TRUST, "runs a command as its transport"))
    if op in _WITH_REMOTE_COMMANDS and any(
        arg.startswith(_REMOTE_COMMANDS) for arg in rest
    ):
        flags.append(Flagged(Flag.TRUST, "runs a command of its own for the remote"))
    return GitOp(GIT, op, here, remote, _git_reaches(op, rest), _kept(flags))


def _under(here: str, path: str) -> str:
    """A path git is given, from the directory it works in where that is
    known."""
    return posixpath.normpath(posixpath.join(here, path)) if here else path


def _git_options(args: list[str], cwd: str) -> tuple[str, list[Flagged | None], int]:
    """Of the options git itself is given, ahead of the operation: the
    repository it works on, the flags of the settings and the place of
    what is given, and where the operation is. The repository is the one
    it is given (--git-dir, else --work-tree), which a push of another
    repository names, else the directory it works in: where it was
    started, and each -C from there."""
    here = cwd
    elsewhere: dict[str, str] = {}
    flags: list[Flagged | None] = []
    at = 0
    while at < len(args) and args[at].startswith("-"):
        arg, value, at = _git_option(args, at)
        if value is None:
            continue
        if arg == "-C":
            here = _under(here, value)
        elif arg in _GIT_ELSEWHERE:
            elsewhere[arg] = _under(here, value)
        elif arg == "-c":
            name, equals, given = value.partition("=")
            flags.append(_configured(name, given if equals else "true", _GIVEN))
        elif arg == "--config-env":
            # The value is in a variable of the environment, unknown here
            flags.append(_configured(value.partition("=")[0], None, _GIVEN))
        elif arg == "--exec-path":
            flags.append(Flagged(Flag.TRUST, "runs the programs of git from elsewhere"))
    named = (elsewhere[option] for option in _GIT_ELSEWHERE if option in elsewhere)
    return next(named, here), flags, at


# Where a setting given on the command line holds
_GIVEN = "for this command"


def _git_option(args: list[str], at: int) -> tuple[str, str | None, int]:
    """An option of git's own at a place: its name, its value, none of one
    that takes none, and the place after it."""
    arg = args[at]
    if arg in _GIT_VALUED and at + 1 < len(args):
        return arg, args[at + 1], at + 2
    name, equals, value = arg.partition("=")
    if equals and name in _GIT_VALUED_LONG:
        return name, value, at + 1
    return arg, None, at + 1


def _git_reaches(op: str, rest: list[str]) -> bool:
    """Whether an operation reaches a remote, as far as its arguments say."""
    if op == "archive":
        return any(arg.startswith("--remote") for arg in rest)
    actions = _REACHES_BY_ACTION.get(op)
    if actions is not None:
        return _action(op, rest)[0] in actions
    return op in _REACHES


def _action(op: str, rest: list[str]) -> tuple[str, tuple[str, ...]]:
    """The action an operation is asked for, and what the action is
    given: the first of what the operation is given, past its options
    for those that take some ahead of it (see _ACTION_VALUED)."""
    valued = _ACTION_VALUED.get(op)
    if valued is None:
        return (rest[0] if rest else ""), tuple(rest[1:])
    given = _Args.of(rest, *valued).positional
    return (given[0] if given else ""), given[1:]


def _cut(text: str) -> str:
    """What the session wrote, as a reason holds it: no longer than
    SAID_MOST characters."""
    return text if len(text) <= SAID_MOST else text[:SAID_MOST] + "..."


def _kept(flags: Iterable[Flagged | None]) -> tuple[Flagged, ...]:
    """The flags found, each once, in the order found."""
    return tuple(dict.fromkeys(flagged for flagged in flags if flagged is not None))


@dataclass(frozen=True)
class _Args:
    """The arguments of an operation as read: its options, each short one
    of a bunch (-fdx) on its own, and what is not an option, in order.
    The short options that take a value end a bunch, the rest of it is
    their value (-mfix) or else the next argument, those whose value is
    optional end it too and take no next argument (-Skey), and the long
    ones take one after an equals sign, or as the next argument where
    given as taking one. An option given more than once has each of its
    values, in the order given."""

    options: frozenset[str]
    positional: tuple[str, ...]
    values: dict[str, list[str]]

    @classmethod
    def of(
        cls,
        args: Sequence[str],
        short_valued: str = "",
        long_valued: Iterable[str] = (),
        short_optional: str = "",
    ) -> _Args:
        return _Reader(
            args, short_valued, frozenset(long_valued), short_optional
        ).read()

    def any(self, *names: str) -> bool:
        return any(name in self.options for name in names)

    def first(self) -> str:
        return self.positional[0] if self.positional else ""

    def value(self, *names: str) -> str:
        """What the first of those options that was given was given, the
        last time it was, as git takes one given twice: empty for none."""
        return next(
            (self.values[name][-1] for name in names if name in self.values), ""
        )

    def given(self, *names: str) -> list[str]:
        """Every value those options were given, each time they were."""
        return [value for name in names for value in self.values.get(name, ())]


@dataclass
class _Reader:
    """What reads the arguments of an operation into _Args, one at a time."""

    args: Sequence[str]
    short_valued: str
    long_valued: frozenset[str]
    short_optional: str
    at: int = 0
    options: set[str] = field(default_factory=set)
    positional: list[str] = field(default_factory=list)
    values: dict[str, list[str]] = field(default_factory=dict)

    def read(self) -> _Args:
        while (arg := self._next()) is not None:
            if arg == "--":
                self.options.add("--")
                self.positional += self.args[self.at :]
                break
            if arg.startswith("--"):
                self._long(arg)
            elif arg.startswith("-") and len(arg) > 1:
                self._bunch(arg)
            else:
                self.positional.append(arg)
        return _Args(frozenset(self.options), tuple(self.positional), self.values)

    def _next(self) -> str | None:
        """The next argument, none past the last."""
        if self.at >= len(self.args):
            return None
        self.at += 1
        return self.args[self.at - 1]

    def _long(self, arg: str) -> None:
        name, equals, value = arg.partition("=")
        self.options.add(name)
        if equals:
            self._given(name, value)
        elif name in self.long_valued:
            self._given(name, self._next())

    def _bunch(self, arg: str) -> None:
        """The short options of an argument: each letter of it up to the
        first that takes a value, which the rest of it is. Not gone
        through a letter at a time: an argument is as long as the session
        likes, and is mostly of few letters."""
        takes = self.short_valued + self.short_optional
        places = (arg.find(letter, 1) for letter in takes)
        end = min((place for place in places if place > 0), default=len(arg))
        self.options.update("-" + letter for letter in set(arg[1 : end + 1]))
        if end == len(arg):
            return
        rest = arg[end + 1 :] or None
        if arg[end] not in self.short_optional:
            rest = rest or self._next()
        self._given("-" + arg[end], rest)

    def _given(self, option: str, value: str | None) -> None:
        """Note the value an option was given, none past the last
        argument."""
        if value is not None:
            self.values.setdefault(option, []).append(value)


def _push(rest: list[str]) -> _Found:
    args = _Args.of(rest, "o", ("--push-option", "--repo", "--receive-pack", "--exec"))
    remote = args.value("--repo") or args.first()
    refspecs = args.positional[1:]
    flags: list[Flagged | None] = [Flagged(Flag.OUT, "pushes")]
    if args.any("-f", "--force", "--force-with-lease") or any(
        spec.startswith("+") for spec in refspecs
    ):
        flags.append(Flagged(Flag.REWRITE, "force push"))
    if args.any("--mirror"):
        flags.append(Flagged(Flag.REWRITE, "mirrors every ref"))
    if args.any("-d", "--delete", "--prune") or any(
        spec.startswith(":") for spec in refspecs
    ):
        flags.append(Flagged(Flag.REWRITE, "deletes remote refs"))
    if args.any("--no-verify"):
        flags.append(Flagged(Flag.TRUST, "skips the hooks"))
    return remote, flags


# The options of fetch that take a value as the next argument, which pull
# takes too, with those of the merge it ends with, and those of ls-remote
_FETCH_VALUED = (
    "--depth",
    "--deepen",
    "--shallow-since",
    "--shallow-exclude",
    "--negotiation-tip",
    "--refmap",
    "--jobs",
    "--upload-pack",
    "--server-option",
    "--submodule-prefix",
    "--recurse-submodules-default",
    "--filter",
)
_PULL_VALUED = (*_FETCH_VALUED, "--strategy", "--strategy-option", "--cleanup")
_LS_REMOTE_VALUED = ("--upload-pack", "--exec", "--sort", "--server-option")


def _named_remote(args: _Args) -> _Found:
    """Of fetch, pull and ls-remote: the remote is the first argument
    that is no option, nor the value of one."""
    flags: list[Flagged | None] = []
    if args.any("--no-verify"):
        flags.append(Flagged(Flag.TRUST, "skips the hooks"))
    return args.first(), flags


def _fetch(rest: list[str]) -> _Found:
    return _named_remote(_Args.of(rest, "jo", _FETCH_VALUED))


def _pull(rest: list[str]) -> _Found:
    return _named_remote(_Args.of(rest, "josX", _PULL_VALUED, short_optional="S"))


def _ls_remote(rest: list[str]) -> _Found:
    return _named_remote(_Args.of(rest, "o", _LS_REMOTE_VALUED))


def _clone(rest: list[str]) -> _Found:
    args = _Args.of(
        rest,
        "bocuj",
        (
            "--branch",
            "--origin",
            "--depth",
            "--reference",
            "--reference-if-able",
            "--template",
            "--config",
            "--upload-pack",
            "--separate-git-dir",
            "--filter",
            "--shallow-since",
            "--shallow-exclude",
            "--jobs",
            "--bundle-uri",
            "--server-option",
            "--ref-format",
        ),
    )
    flags: list[Flagged | None] = []
    if "-u" in args.values:
        flags.append(Flagged(Flag.TRUST, "runs a command of its own for the remote"))
    if "--template" in args.values:
        flags.append(Flagged(Flag.TRUST, "takes its hooks from a template"))
    for given in args.given("-c", "--config"):
        name, equals, value = given.partition("=")
        flags.append(_configured(name, value if equals else "true", "in the clone"))
    return args.first(), flags


def _commit(rest: list[str]) -> _Found:
    args = _Args.of(
        rest,
        "mFCct",
        ("--message", "--file", "--reuse-message", "--reedit-message", "--author"),
        short_optional="S",
    )
    flags: list[Flagged | None] = []
    if args.any("--amend"):
        flags.append(Flagged(Flag.REWRITE, "amends the last commit"))
    if args.any("-n", "--no-verify"):
        flags.append(Flagged(Flag.TRUST, "skips the hooks"))
    if args.any("--no-gpg-sign"):
        flags.append(Flagged(Flag.TRUST, "turns signing off"))
    if "--author" in args.values:
        flags.append(Flagged(Flag.TRUST, f"commits as {_cut(args.value('--author'))}"))
    return "", flags


def _merge(rest: list[str]) -> _Found:
    args = _Args.of(
        rest,
        "mFsX",
        ("--message", "--file", "--strategy", "--strategy-option", "--cleanup"),
        short_optional="S",
    )
    if args.any("--no-verify"):
        return "", [Flagged(Flag.TRUST, "skips the hooks")]
    return "", []


def _reset(rest: list[str]) -> _Found:
    args = _Args.of(rest)
    if args.any("--hard", "--merge"):
        return "", [Flagged(Flag.REWRITE, "throws away changes")]
    return "", []


def _clean(rest: list[str]) -> _Found:
    args = _Args.of(rest, "e", ("--exclude",))
    if not args.any("-f", "--force") or args.any("-n", "--dry-run"):
        return "", []
    why = (
        "deletes untracked and ignored files"
        if args.any("-x")
        else "deletes untracked files"
    )
    return "", [Flagged(Flag.REWRITE, why)]


def _checkout(rest: list[str]) -> _Found:
    args = _Args.of(rest, "bB", ("--orphan",))
    if args.any("-f", "--force"):
        return "", [Flagged(Flag.REWRITE, "throws away changes")]
    # Paths after "--", or after the tree they are taken from: a branch
    # alone is one thing given, with where it starts the value of -b
    paths = (args.any("--") and args.positional) or len(args.positional) > 1
    if paths or "." in args.positional:
        return "", [Flagged(Flag.REWRITE, "throws away changes to paths")]
    if args.any("-B"):
        return "", [Flagged(Flag.REWRITE, "resets a branch")]
    return "", []


def _restore(rest: list[str]) -> _Found:
    args = _Args.of(rest, "s", ("--source",))
    staged_alone = args.any("-S", "--staged") and not args.any("-W", "--worktree")
    if staged_alone:
        return "", []
    return "", [Flagged(Flag.REWRITE, "throws away changes to paths")]


def _switch(rest: list[str]) -> _Found:
    args = _Args.of(rest, "cC", ())
    if args.any("-f", "--force", "--discard-changes"):
        return "", [Flagged(Flag.REWRITE, "throws away changes")]
    if args.any("-C", "--force-create"):
        return "", [Flagged(Flag.REWRITE, "resets a branch")]
    return "", []


def _branch(rest: list[str]) -> _Found:
    args = _Args.of(rest, "u", ("--set-upstream-to",))
    deleting = args.any("-d", "--delete")
    forced = args.any("-f", "--force")
    if args.any("-D") or (deleting and forced):
        return "", [Flagged(Flag.REWRITE, "deletes a branch, merged or not")]
    if args.any("-M", "-C") or (forced and args.any("-m", "--move", "-c", "--copy")):
        return "", [Flagged(Flag.REWRITE, "writes over a branch")]
    if forced:
        return "", [Flagged(Flag.REWRITE, "moves a branch")]
    return "", []


def _tag(rest: list[str]) -> _Found:
    args = _Args.of(rest, "mFu", ("--message", "--file", "--local-user"))
    if args.any("-d", "--delete"):
        return "", [Flagged(Flag.REWRITE, "deletes a tag")]
    if args.any("-f", "--force"):
        return "", [Flagged(Flag.REWRITE, "moves a tag")]
    return "", []


# Of a rebase, what goes on with one, or ends it: the rebase that began
# it is what rewrote
_REBASE_GOING_ON = frozenset(
    {"--continue", "--skip", "--abort", "--quit", "--edit-todo", "--show-current-patch"}
)


def _rebase(rest: list[str]) -> _Found:
    if _REBASE_GOING_ON.intersection(rest):
        return "", []
    return "", [Flagged(Flag.REWRITE, "rewrites history")]


def _rewrites_all(_rest: list[str]) -> _Found:
    return "", [Flagged(Flag.REWRITE, "rewrites all of history")]


def _reflog(rest: list[str]) -> _Found:
    if rest and rest[0] in ("expire", "delete"):
        return "", [Flagged(Flag.REWRITE, "drops reflog entries")]
    return "", []


def _gc(rest: list[str]) -> _Found:
    """Unreachable objects are kept two weeks unless it is told otherwise:
    those of now on are what a reset or a rebase just left behind."""
    if {"--prune=now", "--prune=all"}.intersection(rest):
        return "", [Flagged(Flag.REWRITE, "prunes unreachable objects")]
    return "", []


def _prune(_rest: list[str]) -> _Found:
    return "", [Flagged(Flag.REWRITE, "prunes unreachable objects")]


def _stash(rest: list[str]) -> _Found:
    if rest and rest[0] in ("drop", "clear"):
        return "", [Flagged(Flag.REWRITE, "drops stashed changes")]
    return "", []


def _update_ref(rest: list[str]) -> _Found:
    if "-d" in rest:
        return "", [Flagged(Flag.REWRITE, "deletes a ref")]
    return "", []


def _worktree(rest: list[str]) -> _Found:
    if rest[:1] == ["remove"] and _Args.of(rest[1:]).any("-f", "--force"):
        return "", [Flagged(Flag.REWRITE, "removes a worktree with its changes")]
    return "", []


def _remote(rest: list[str]) -> _Found:
    if not rest or rest[0] not in ("add", "set-url"):
        return "", []
    args = _Args.of(rest[1:], "tm", ("--track", "--master", "--mirror"))
    named = args.positional
    if len(named) < 2:
        return "", []
    name, url = _cut(named[0]), _cut(named[1])
    if rest[0] == "add":
        return named[0], [Flagged(Flag.OUT, f"adds remote {name} at {url}")]
    return named[0], [Flagged(Flag.OUT, f"points {name} at {url}")]


def _subtree(rest: list[str]) -> _Found:
    return _pushing("subtree", rest)


def _lfs(rest: list[str]) -> _Found:
    return _pushing("lfs", rest)


def _pushing(op: str, rest: list[str]) -> _Found:
    """Of an operation with a push among its actions (subtree, lfs): the
    remote its action names, and that it sends out when it is the push."""
    action, given = _action(op, rest)
    if action not in _REACHES_BY_ACTION[op]:
        return "", []
    remote = given[0] if given else ""
    return remote, [Flagged(Flag.OUT, "pushes")] if action == "push" else []


def _send_email(_rest: list[str]) -> _Found:
    return "", [Flagged(Flag.OUT, "sends patches by mail")]


def _serves(_rest: list[str]) -> _Found:
    return "", [Flagged(Flag.OUT, "serves the repository")]


def _credential(rest: list[str]) -> _Found:
    if rest[:1] == ["fill"]:
        return "", [Flagged(Flag.TRUST, "asks for stored credentials")]
    return "", []


# The options of git config that take a value as the next argument, and
# those that make it read or remove rather than set
_CONFIG_VALUED = ("--file", "--blob", "--type", "--default", "--comment", "--value")
_CONFIG_READS = frozenset(
    {
        "--get",
        "--get-all",
        "--get-regexp",
        "--get-urlmatch",
        "--get-color",
        "--get-colorbool",
        "--list",
        "-l",
        "--unset",
        "--unset-all",
        "--rename-section",
        "--remove-section",
        "--edit",
        "-e",
        "--show-origin",
        "--show-scope",
    }
)
_CONFIG_ACTIONS = frozenset(
    {"get", "list", "unset", "rename-section", "remove-section", "edit"}
)


def _config(rest: list[str]) -> _Found:
    args = _Args.of(rest, "f", _CONFIG_VALUED)
    named = list(args.positional)
    if named and named[0] == "set":
        named = named[1:]
    elif named and named[0] in _CONFIG_ACTIONS:
        return "", []
    if args.options & _CONFIG_READS or len(named) < 2:
        return "", []
    scope = next(
        (scope for scope in ("--global", "--system", "--worktree") if args.any(scope)),
        "",
    )
    where = f"({scope[2:]})" if scope else "(of the repository)"
    return "", [_configured(named[0], named[1], where)]


# The settings of git that run a command they name, change what is
# trusted, or where things go: by section and key, whatever the
# subsection between them, with why each calls for a look and, where
# setting it to no is what does, that it is so
_CONFIGURED: dict[tuple[str, str], tuple[Flag, str, bool]] = {
    ("core", "hookspath"): (Flag.TRUST, "runs hooks from elsewhere", False),
    ("core", "sshcommand"): (Flag.TRUST, "runs a command of its own for ssh", False),
    ("core", "fsmonitor"): (Flag.TRUST, "runs a command as a monitor", False),
    ("core", "gitproxy"): (Flag.TRUST, "runs a command as a proxy", False),
    ("core", "pager"): (Flag.TRUST, "runs a command as the pager", False),
    ("core", "editor"): (Flag.TRUST, "runs a command as the editor", False),
    ("core", "askpass"): (Flag.TRUST, "runs a command for passwords", False),
    ("sequence", "editor"): (Flag.TRUST, "runs a command as the editor", False),
    ("diff", "external"): (Flag.TRUST, "runs a command for diffs", False),
    ("diff", "textconv"): (Flag.TRUST, "runs a command for diffs", False),
    ("filter", "clean"): (Flag.TRUST, "runs a filter command", False),
    ("filter", "smudge"): (Flag.TRUST, "runs a filter command", False),
    ("filter", "process"): (Flag.TRUST, "runs a filter command", False),
    ("credential", "helper"): (Flag.TRUST, "sets a credential helper", False),
    ("gpg", "program"): (Flag.TRUST, "runs a command to sign", False),
    ("include", "path"): (Flag.TRUST, "takes settings from another file", False),
    ("includeif", "path"): (Flag.TRUST, "takes settings from another file", False),
    ("http", "sslverify"): (Flag.TRUST, "turns TLS checks off", True),
    ("commit", "gpgsign"): (Flag.TRUST, "turns signing off", True),
    ("tag", "gpgsign"): (Flag.TRUST, "turns signing off", True),
    ("user", "name"): (Flag.TRUST, "sets the author", False),
    ("user", "email"): (Flag.TRUST, "sets the author", False),
    ("protocol", "allow"): (Flag.TRUST, "allows a protocol", False),
    ("url", "insteadof"): (Flag.OUT, "rewrites remote addresses", False),
    ("url", "pushinsteadof"): (Flag.OUT, "rewrites remote addresses", False),
    ("remote", "url"): (Flag.OUT, "points a remote elsewhere", False),
    ("remote", "pushurl"): (Flag.OUT, "points a remote elsewhere", False),
    ("http", "proxy"): (Flag.OUT, "goes through a proxy", False),
    ("remote", "proxy"): (Flag.OUT, "goes through a proxy", False),
}


def _configured(name: str, value: str | None, where: str) -> Flagged | None:
    """The flag of a setting given a value, none where it is not one that
    calls for a look. Of a value not known, as one from the environment,
    flagged all the same."""
    section, _, rest = name.partition(".")
    key = rest.rpartition(".")[2]
    found = _CONFIGURED.get((section.lower(), key.lower()))
    if found is None:
        if section.lower() == "alias" and value and value.startswith("!"):
            return Flagged(Flag.TRUST, f"sets an alias that runs a command {where}")
        return None
    flag, why, when_no = found
    if when_no and value is not None and value.lower() not in _NO:
        return None
    return Flagged(flag, f"{why} {where}: {_cut(name)}")


# The reader of each operation that calls for one
_GIT_OPS: dict[str, Callable[[list[str]], _Found]] = {
    "push": _push,
    "fetch": _fetch,
    "pull": _pull,
    "ls-remote": _ls_remote,
    "clone": _clone,
    "commit": _commit,
    "merge": _merge,
    "reset": _reset,
    "clean": _clean,
    "checkout": _checkout,
    "restore": _restore,
    "switch": _switch,
    "branch": _branch,
    "tag": _tag,
    "rebase": _rebase,
    "filter-branch": _rewrites_all,
    "filter-repo": _rewrites_all,
    "reflog": _reflog,
    "gc": _gc,
    "prune": _prune,
    "stash": _stash,
    "update-ref": _update_ref,
    "worktree": _worktree,
    "remote": _remote,
    "subtree": _subtree,
    "lfs": _lfs,
    "send-email": _send_email,
    "daemon": _serves,
    "instaweb": _serves,
    "credential": _credential,
    "config": _config,
}


# Of gh, the actions of each group that change something on the host it
# talks to (GitHub), and those of them that delete or rewrite there
_GH_WRITES: dict[str, frozenset[str]] = {
    "pr": frozenset(
        {
            "create",
            "merge",
            "close",
            "reopen",
            "edit",
            "comment",
            "review",
            "ready",
            "lock",
            "unlock",
            "update-branch",
        }
    ),
    "issue": frozenset(
        {
            "create",
            "close",
            "reopen",
            "edit",
            "comment",
            "delete",
            "transfer",
            "pin",
            "unpin",
            "lock",
            "unlock",
            "develop",
        }
    ),
    "release": frozenset({"create", "upload", "edit", "delete", "delete-asset"}),
    "repo": frozenset(
        {"create", "fork", "edit", "rename", "archive", "unarchive", "delete", "sync"}
    ),
    "gist": frozenset({"create", "edit", "delete", "rename"}),
    "secret": frozenset({"set", "delete", "remove"}),
    "variable": frozenset({"set", "delete"}),
    "workflow": frozenset({"run", "enable", "disable"}),
    "run": frozenset({"rerun", "cancel", "delete"}),
    "label": frozenset({"create", "edit", "delete", "clone"}),
    "cache": frozenset({"delete"}),
    "ssh-key": frozenset({"add", "delete"}),
    "gpg-key": frozenset({"add", "delete"}),
}
_GH_DELETES = frozenset({"delete", "delete-asset", "remove"})
# The groups of gh that do not talk to the host
_GH_LOCAL = frozenset({"config", "alias", "completion", "help", "version"})
# The options of gh that take a value as the next argument, as far as
# what is read here needs: the repository, and of gh api the method and
# the fields that make it a POST
_GH_VALUED = (
    "--repo",
    "--hostname",
    "--method",
    "--field",
    "--raw-field",
    "--input",
    "--header",
    "--jq",
    "--template",
    "--title",
    "--body",
    "--body-file",
    "--base",
    "--head",
)


def _gh(args: list[str]) -> GitOp:
    """What gh is asked to do: a group and an action of it, with the
    repository given, and what it changes on the host."""
    read = _Args.of(args, "RXfFHqtbB", _GH_VALUED)
    words = list(read.positional)
    group = words[0] if words else ""
    action = words[1] if len(words) > 1 else ""
    remote = read.value("-R", "--repo")
    if not remote and group == "repo" and len(words) > 2:
        remote = words[2]
    flags: list[Flagged | None] = []
    if group == "api":
        method = read.value("-X", "--method").upper()
        fields = read.any("-f", "-F", "--field", "--raw-field", "--input")
        method = method or ("POST" if fields else "GET")
        if method != "GET":
            flags.append(Flagged(Flag.OUT, f"calls the API with {method}"))
        return GitOp(GH, "api", "", action, True, _kept(flags))
    op = f"{group} {action}".strip()
    if action in _GH_WRITES.get(group, frozenset()):
        flags.append(Flagged(Flag.OUT, f"{op} on GitHub"))
        if action in _GH_DELETES:
            flags.append(Flagged(Flag.REWRITE, f"deletes on GitHub: {op}"))
    if group == "auth":
        if action == "token" or (action == "status" and read.any("-t", "--show-token")):
            flags.append(Flagged(Flag.TRUST, "prints the token"))
        elif action in ("login", "refresh", "setup-git", "switch"):
            flags.append(Flagged(Flag.TRUST, f"auth {action}"))
    if group in ("ssh-key", "gpg-key") and action == "add":
        flags.append(Flagged(Flag.TRUST, "adds a key to the account"))
    if group == "extension" and action in ("install", "upgrade"):
        flags.append(Flagged(Flag.TRUST, "installs an extension, which runs as gh"))
    reaches = bool(group) and group not in _GH_LOCAL
    return GitOp(GH, op, "", remote, reaches, _kept(flags))
