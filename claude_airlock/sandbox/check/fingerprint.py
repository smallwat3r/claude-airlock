"""What is watched of what a session can write: the files that run
commands on the host once it is over, or that Claude follows there, and
how they are as a fingerprint, a hash or a stamp for each by its path.
Taken as a session starts and again when it is over, the two are compared
by tampered.py. Read within bounds, see bounded.py. A git config is read
as git_config.py has it, the config the sandboxed sessions share as
shared_config.py has it, and the build files and the launcher's own are
watched apart, in build_files.py."""

from __future__ import annotations

import os
import re
from array import array
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import chain, islice

from ...budget import Budget
from ...files import SETTINGS_BYTES, NotRead, expand_home, json_object, read_plain
from ...paths import is_within
from ...settings import CLAUDE_TREES, CONFIG_FILES, CONFIG_TREES
from ...words import shell_words
from ..mounts.withheld import Written
from ..plugins import INSTALLED
from .bounded import (
    LEFT_OUT,
    MOST_STAMPED_FILES,
    NOT_READ,
    SAID_OF,
    UNWATCHED,
    Bounded,
    Look,
    closed_entry,
    file_hash,
    file_stamp,
    hash_files,
    module_git_dirs,
    sha256_hex,
    tree_files,
    within_bytes,
)
from .git_config import ConfigRead
from .shared_config import shared_config_hashes

# What Claude follows or starts in a project, on the host as in a session:
# its settings, the servers it is told to run and its instructions. Relative
# to the project, single files then whole directories.
PROJECT_FILES = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".mcp.json",
    "CLAUDE.md",
    "CLAUDE.local.md",
    ".claude/CLAUDE.md",
    # Read as a CLAUDE.md is, by a project that has none
    "AGENTS.md",
    ".claude/AGENTS.md",
    # The prompts Claude Code runs at their times, and the one it runs
    # over and over
    ".claude/scheduled_tasks.json",
    ".claude/loop.md",
    # The commands the preview of Claude's desktop app starts the
    # project's servers with
    ".claude/launch.json",
)
PROJECT_TREES = tuple(f".claude/{name}" for name in CLAUDE_TREES)
# What Claude Code notes for itself of the routines it ran, in their
# directory, of a project and of ~/.claude alike: nothing follows it, and
# every session with one would be reported
ROUTINES = "routines"
ROUTINES_STATE = ".state"
# What the agents of a project remember from one session to the next, in
# the project itself. Said with what Claude remembers of the project, see
# agent_memory_dirs.
AGENT_MEMORY = (".claude/agent-memory", ".claude/agent-memory-local")
# The files of instructions, by their name wherever they are, and the tree
# whose Markdown files are instructions too. Each can name others to be
# read with it, see imported_files.
INSTRUCTION_NAMES = frozenset(("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"))
INSTRUCTION_TREE = "rules"
# How a file of instructions names another to be read with it: an @, then
# its path. A path ends at a space, unless a backslash is ahead of it, and
# at any other backslash but one ahead of a bracket, which the text of a
# link is read without ([@docs/\[id\].md](url)). These are the spaces of
# JavaScript, which Claude Code tells them by.
_SPACES = r"\t-\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WORD = re.compile(rf"(?:[^{_SPACES}\\]|\\[ \[\]])+")
_ESCAPED = re.compile(r"\\([ \[\]])")
# Claude Code looks for it in each piece of text Markdown tells apart, at
# its start and after a space. So the @ can follow what Markdown is written
# with (**@docs/style.md**, `tabs`@docs/style.md), any mark a backslash is
# ahead of and the end of the front matter (---), and no other: not the
# mark of a link (https://example.org/@ann/post) nor of a command
# (file=@notes.txt).
_IMPORT_AT = re.compile(
    rf"(?:\A|(?<=[{_SPACES}*_`\[\])>])|(?<=\\[!-/:-@\[-`{{-~])|(?<=---))"
    rf"@(?![{_SPACES}#\\])"
)
# The path can end at each of those marks too, at a picture, and outside
# of a link at the backslash ahead of a bracket. Ahead of the heading it
# names (@docs/style.md#tabs) it always does. An underscore between two
# letters is a part of it.
_HEADING = "#"
_IMPORT_END = re.compile(
    rf"[*`<\[\]{_HEADING}]|!(?=\[)|\\(?=[\[\]])|(?<![^\W_])_|_(?![^\W_])|\Z"
)
# A comment can be within a path, which Claude Code then reads without it
# (@docs/<!-- the new one -->style.md), all of it on one line
_COMMENT = ("<!--", "-->")
_LINE_END = re.compile(r"[\r\n]|\Z")
# What can follow such a path in a sentence and is no part of it
_AFTER_IMPORT = " .,;:!?)]}'\"`"
# No more files are followed from one file of instructions than this, and
# no further from it than Claude Code follows them: both are a session's
# to write
MOST_IMPORTED = 100
IMPORT_DEPTH = 5
# Nor from all the files of a tree of them together
MOST_IMPORTED_OF_TREE = 1000
# The names one file is read to give come to no more characters than so
# many for each of its own and this many for any, each counted as a few
# more than it has: a word can start a path at every other letter and end
# it at every later one, and a kilobyte of those would be all the work
# there is for the imports of a project.
NAMED_FOR_EACH = 4
NAMED_AT_LEAST = 256 * 1024
NAME_COST = 12
# The same of ~/.claude is CONFIG_FILES and CONFIG_TREES of settings.py.
# Most of it is mounted read-only and cannot differ, unless
# CLAUDE_AIRLOCK_RW_CONFIG=1 leaves it writable.
# What is watched there and cannot be protected: Claude Code updates its
# plugins itself, so they stay writable, and a plugin brings hooks, servers
# and instructions that the host's claude runs and follows too. The
# plugins as installed, where they are installed from, and the two files
# that say which those are. Not the rest of plugins, which is what Claude
# Code notes for itself and rewrites in every session.
PLUGIN_CACHE = "plugins/cache"
CONFIG_WATCHED_TREES = (PLUGIN_CACHE, "plugins/marketplaces")
CONFIG_WATCHED_FILES = (
    INSTALLED,
    "plugins/known_marketplaces.json",
)
# A plugin is many files, and an update changes most of them: the changed
# files under a watched tree are named by their directory this far down,
# with how many they are. That is the plugin: where it is from, then its
# name.
WATCHED_TREE_DEPTH = 2
# Where Claude Code notes the sessions that use a plugin, a file for each
# in this directory at the top of an installed version, written when a
# session starts and removed when it ends. Nothing runs or follows them,
# so they are not watched: every session with a plugin would be reported.
PLUGIN_USE_MARKERS = ".in_use"
PLUGIN_VERSION_DEPTH = 3
# No more of what Claude remembers of a project is watched than this many
# files, a session can write any number
MOST_MEMORY_FILES = 1000
# The files whose commands are followed to the scripts they name
COMMAND_FILES = (".claude/settings.json", ".claude/settings.local.json", ".mcp.json")
# What a git directory holds of a rebase, or a cherry-pick or a revert of
# several commits, still to be done: what it lists is done on --continue,
# an exec line runs its command on the host
GIT_TODOS = (
    os.path.join("rebase-merge", "git-rebase-todo"),
    os.path.join("sequencer", "todo"),
)
# What of a git directory git reads as it reads .gitattributes of the
# working tree, which is watched with the build files: an attribute names
# the filter or the diff driver a config of the repository or the user's
# has git run on a file
GIT_ATTRIBUTES = os.path.join("info", "attributes")
# Where a git directory keeps one of its own for each working tree made of
# it (git worktree add), and how many of those are looked into
GIT_WORKTREES = "worktrees"
MOST_WORKTREES = 200
# Where Claude Code keeps the transcripts and the memory of each project,
# in its directory, and how many of them are told apart at most
PROJECTS = "projects"
MOST_PROJECTS = 100_000
# The entries of a branch that say where it is pushed to and pulled
# from, as git lists them
BRANCH_TARGETS = (b"remote", b"pushremote")
# The file of a git directory that names another one, which git then takes
# the config and the hooks from in place of its own. No more of it is read
# than this, it is a session's to write.
COMMON_DIR = "commondir"
COMMON_DIR_BYTES = 4096
# Of a working tree a git directory keeps, the file that names the .git
# of the working tree, as a path no longer than COMMON_DIR_BYTES
GIT_DIR_FILE = "gitdir"
# What a .git that is a file starts with, ahead of the git directory it
# names, see linked_git_dir
GIT_FILE_PREFIX = b"gitdir: "
# The entry of a git config that has git take the hooks from another
# directory than the hooks of the git directory, as git lists it
HOOKS_PATH = b"core.hookspath"
# No more entries of the home are listed for its dotfiles than this, see
# _home_dotfiles: a home holds some hundreds
MOST_HOME_ENTRIES = 5000
# No more entries are listed of a directory of hooks or templates the
# user's git configs name out of a session's reach, see _files_reached: it
# holds some tens
MOST_HOOKS_ENTRIES = 1000
# Files below the top of the home that run code on the host as they say,
# by their paths from it, watched where a session could write them, see
# _home_run_files: kept as links into a repository of dotfiles, a file a
# link or a directory, as the dotfiles at the top of the home are (see
# _home_dotfiles). The shells', the editors' and tmux's at their start,
# direnv's and mise's in every project they load, and ssh's
# (ProxyCommand, LocalCommand, Match exec).
HOME_RUN_FILES = (
    ".config/fish/config.fish",
    *(".config/zsh/.zshenv", ".config/zsh/.zprofile", ".config/zsh/.zshrc"),
    *(".config/nvim/init.lua", ".config/nvim/init.vim", ".vim/vimrc"),
    *(".config/emacs/init.el", ".config/emacs/early-init.el"),
    *(".emacs.d/init.el", ".emacs.d/early-init.el"),
    *(".config/doom/init.el", ".config/doom/config.el", ".config/doom/packages.el"),
    *(".doom.d/init.el", ".doom.d/config.el", ".doom.d/packages.el"),
    ".config/tmux/tmux.conf",
    *(".config/direnv/direnvrc", ".config/direnv/direnv.toml"),
    ".config/mise/config.toml",
    ".ssh/config",
)
# The entry that names the directory git makes every repository from
# (git init, git clone), its hooks and its config with it, as git lists it
TEMPLATE_DIR = b"init.templatedir"
# The entries of a git config whose value git runs as a command, as git
# lists them, the name of a subsection as it is written: an alias, a
# pager, an editor, the command ssh is run by, what watches the working
# tree, a credential helper, a program that signs, and the commands of
# filters, of merge and diff drivers and of the tools of both. No such
# list is whole, it is those a config kept with dotfiles most often has.
RUN_BY_GIT = re.compile(
    rb"alias\..*|pager\..*|sequence\.editor|diff\.external|interactive\.difffilter"
    rb"|core\.(pager|editor|sshcommand|askpass|fsmonitor|gitproxy)"
    rb"|credential\.(.*\.)?helper|gpg\.(.*\.)?program"
    rb"|filter\..*\.(clean|smudge|process)|merge\..*\.driver"
    rb"|diff\..*\.(textconv|command)|(diff|merge)tool\..*\.(cmd|path)",
    re.DOTALL,
)
# The files git runs as hooks, by their names, as githooks(5) has them. Of
# a directory of hooks that is the top of a working tree or of a mounted
# directory, these alone are watched, see _hooks_files.
HOOK_NAMES = (
    *("applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit"),
    *("pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-commit"),
    *("pre-rebase", "post-checkout", "post-merge", "pre-push", "pre-receive"),
    *("update", "proc-receive", "post-receive", "post-update"),
    *("reference-transaction", "push-to-checkout", "pre-auto-gc"),
    *("post-rewrite", "sendemail-validate", "fsmonitor-watchman"),
    *("p4-changelist", "p4-prepare-changelist", "p4-post-changelist"),
    *("p4-pre-submit", "post-index-change"),
)
# The settings of Claude Code that it runs as a command, as it does a
# hook's: what gives it a key for the API, renews a login to a cloud and
# makes the headers of what it reports
HELPER_KEYS = (
    "apiKeyHelper",
    "awsAuthRefresh",
    "awsCredentialExport",
    "otelHeadersHelper",
)
COMMAND_KEYS = frozenset(("command", *HELPER_KEYS))
# How a command of the settings names the directory of the project Claude
# Code was started in, see _named_files
PROJECT_DIR_VARIABLES = ("${CLAUDE_PROJECT_DIR}", "$CLAUDE_PROJECT_DIR")


def _listing_hash(listing: bytes) -> str:
    """Hash of the entries of a git config that last, see
    _lasting_entries."""
    return sha256_hex(b"\0".join(_lasting_entries(listing)))


def hash_git_config(config: str, fingerprint: dict[str, str], look: Look) -> None:
    """Add a git config to a fingerprint without its branch tracking
    entries, they change on every push -u or checkout and cannot run
    anything, see _lasting_entries for those that are kept. One that
    cannot be read says so: the file is the session's, which can take
    the right to read it away, and the check must not be made to fail.
    Nor to wait, nor to hold more than a config takes, see git_listing
    of git_config.py: one git has no listing of is hashed as the file it
    is. With the files it includes, theirs too, each by its own path,
    see ConfigRead.
    Git reads them as part of the config, and one that is in the project
    is the session's to write with the config itself left as it was. One
    that is not there yet shows as a change once it is. Past
    MOST_INCLUDED the rest is said to be left out. What a config git was
    not run for includes, past the runs of the look, is not known, the
    look says so (see Look.into). An included file git has no listing
    of is not read, it is told from one written since as file_stamp
    does: a config can name any number of files of any size. Nothing
    once the work of the look is spent, which the look says too: a
    config git was not run for then would be hashed as a file where it
    was not when the look got further."""
    read = ConfigRead(config, look)
    for file, listing in read:
        if not look.going():
            return
        if listing is not None:
            fingerprint[file] = _listing_hash(listing)
        elif file == config:
            fingerprint[file] = file_hash(file)
        else:
            fingerprint[file] = NOT_READ + file_stamp(file)
    if read.more:
        rest = f"{config}: more than {read.most} configs included, the rest"
        fingerprint[rest] = UNWATCHED


def _lasting_entries(listing: bytes) -> list[bytes]:
    """The entries of a git config, as git lists them with -z (a name,
    a line break, the value), without those of branch tracking. Still
    with where a branch is pushed to and pulled from when that is no
    remote the config names: git takes an address there as well as a
    name, and the next push would go to it. A remote it names has its
    address among the entries that are kept."""
    entries = [entry.partition(b"\n") for entry in listing.split(b"\0")]
    remotes = {
        name[len(b"remote.") : -len(b".url")]
        for name, _, _ in entries
        if name.startswith(b"remote.") and name.endswith(b".url")
    }
    # The repository itself, as a branch made from a local one has it
    remotes.add(b".")
    kept = []
    for name, line_break, value in entries:
        if name.startswith(b"branch."):
            key = name.rpartition(b".")[2]
            if key not in BRANCH_TARGETS or value in remotes:
                continue
        kept.append(name + line_break + value)
    return kept


def _is_plugin_use_marker(path: str, cache: str) -> bool:
    """Whether a file of the plugin cache is one of the notes of the
    sessions using a plugin (see PLUGIN_USE_MARKERS). Only inside that
    directory at the top of a version: one of that name further down is
    the plugin's own, and a link put in its place is listed as itself, not
    as what is inside, so both are still watched."""
    parts = os.path.relpath(path, cache).split(os.sep)
    return (
        len(parts) > PLUGIN_VERSION_DEPTH + 1
        and parts[PLUGIN_VERSION_DEPTH] == PLUGIN_USE_MARKERS
    )


def _git_configs(git_dir: str) -> list[str]:
    """The config files of a git directory: its own, and the one a
    working tree reads on top once extensions.worktreeConfig is set.
    Those of the working trees it keeps are read from their own
    directories, see _worktree_sources."""
    configs = [os.path.join(git_dir, name) for name in ("config", "config.worktree")]
    return [config for config in configs if os.path.isfile(config)]


def common_dir(git_dir: str) -> str | None:
    """The directory a git directory has git take its config and hooks
    from in place of its own, none when it names none: what its commondir
    file says, from the git directory. A linked worktree has one, and a
    session can write one into any git directory, to have git read a
    config and hooks the check would not look at."""
    # Its line break is not counted
    named = read_plain(
        os.path.join(git_dir, COMMON_DIR), COMMON_DIR_BYTES + 2, links=True
    )
    if isinstance(named, NotRead):
        return None
    named = named.rstrip(b"\r\n")
    if not named or len(named) > COMMON_DIR_BYTES or b"\0" in named:
        # What git cannot follow either. The file is hashed as it is.
        return None
    return os.path.normpath(os.path.join(git_dir, os.fsdecode(named)))


def git_sources(git_dir: str) -> list[str]:
    """The directories git reads the config and the hooks of a git
    directory from: itself, and the one its commondir names. Both, git
    keeps to the second, but what is left in the first is read again the
    moment the file is gone."""
    common = common_dir(git_dir)
    return [git_dir] if common in (None, git_dir) else [git_dir, common]


def _worktree_sources(
    git_dir: str, watched: list[str], fingerprint: dict[str, str], look: Look
) -> list[str]:
    """The directories git reads a config and hooks from in the working
    trees a git directory keeps (git worktree add), besides the git
    directory itself. Each working tree has a directory of its own in
    there, with a commondir that leads back to the git directory. That
    file is a session's to write: one that leads elsewhere has git take
    the config and the hooks from there in that working tree, and
    without one git takes them from the working tree's own directory. So
    both are directories to watch, and a commondir that leads elsewhere
    is added to what is hashed. One that leads back is not: a working
    tree made in a session (--worktree) is then nothing to report. What
    is there in the place of such a directory, a link, is hashed as it
    is. No more of them than MOST_WORKTREES, the rest is said to be left
    out, and each is one of what the look may still take."""
    worktrees = os.path.join(git_dir, GIT_WORKTREES)
    listing = look.listing(worktrees, MOST_WORKTREES)
    if listing is None:
        return []
    if listing.more:
        rest = f"{git_dir}: more than {MOST_WORKTREES} working trees, the rest"
        fingerprint[rest] = UNWATCHED
    if listing.closed:
        fingerprint[closed_entry(worktrees)] = UNWATCHED
    sources = []
    for entry in listing.entries[:MOST_WORKTREES]:
        if not look.take():
            break
        if not entry.is_dir(follow_symlinks=False):
            watched.append(entry.path)
            continue
        sources.append(entry.path)
        elsewhere = common_dir(entry.path)
        if elsewhere is not None and elsewhere not in (git_dir, entry.path):
            watched.append(os.path.join(entry.path, COMMON_DIR))
            sources.append(elsewhere)
    return sources


def git_files(
    git_dir: str,
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
) -> list[str]:
    """What is watched of one git directory: the files to hash, its
    configs hashed as those are, with the files they include. The file
    that has git read another directory, and the config, the hooks, the
    attributes (GIT_ATTRIBUTES) and what is still to be done of a rebase
    (see GIT_TODOS) of both, then those of the working trees it keeps. The hooks through a link that
    leads into a directory within, see tree_files. Nothing once the look
    can take no more, which it then says, see Look.into."""
    if not look.any_left():
        return []
    watched = [os.path.join(git_dir, COMMON_DIR)]
    sources = git_sources(git_dir)
    sources += _worktree_sources(git_dir, watched, fingerprint, look)
    for source in dict.fromkeys(sources):
        for config in _git_configs(source):
            hash_git_config(config, fingerprint, look)
        hooks = tree_files(os.path.join(source, "hooks"), within=within, look=look)
        watched += hooks.into(fingerprint)
        watched += [os.path.join(source, todo) for todo in GIT_TODOS]
        watched.append(os.path.join(source, GIT_ATTRIBUTES))
    return watched


def repository_files(
    directory: str,
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
    user_hooks: Sequence[str] = (),
) -> list[str]:
    """What is watched of the repository of a directory, its .git, at the
    top of a project or below it, see git_dir_files. A .git that is a
    file, in a working tree or a submodule, is where its directory is."""
    git_dir = os.path.join(directory, ".git")
    found = git_dir_files(git_dir, directory, fingerprint, within, look, user_hooks)
    return [git_dir, *found]


def git_dir_files(
    git_dir: str,
    top: str,
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
    user_hooks: Sequence[str] = (),
) -> list[str]:
    """What is watched of a git directory: the files to hash, the git
    configs hashed as those are. Its config and hooks, those of its
    submodules, and those of the directory its core.hooksPath names, a
    relative one from top: of a .git that is a file, in a working tree or
    a submodule, the core.hooksPath of the git directory it names and of
    the one that shares its config with it, see linked_git_dir, which is
    seldom within what a session is given while the hooks it names from
    top are. With those that a relative core.hooksPath of
    the user's own git configs names from top (user_hooks, see
    user_hooks_paths): git takes such a one from the top of every
    repository. Top is the working tree of a .git, and the git directory
    itself for one git takes for its own by what it holds, as for a bare
    repository: where git runs the hooks. No more than the look can
    take, see Look: the bounds of each multiply, a session can make each
    submodule a repository of working trees with hooks."""
    modules = module_git_dirs(os.path.join(git_dir, "modules"), look)
    watched: list[str] = []
    for each in (git_dir, *modules.into(fingerprint)):
        watched += git_files(each, fingerprint, within, look)
    # Of a .git that is a file, in a working tree or a submodule, git
    # reads the configs of the git directory it names
    linked = linked_git_dir(git_dir)
    moved = [
        hooks
        for source in git_sources(linked or git_dir)
        for hooks in moved_hooks_dirs(top, source, within, look=look)
    ]
    moved += _worktree_hooks_dirs(git_dir, within, look)
    relative = [value for value in user_hooks if not os.path.isabs(value)]
    tops = (top, *within)
    moved += _hooks_dirs(top, relative, tops, look)
    for hooks in dict.fromkeys(moved):
        watched += _hooks_files(hooks, tops, within, fingerprint, look)
    return watched


def _hooks_files(
    hooks: str,
    tops: Sequence[str],
    within: Sequence[str],
    fingerprint: dict[str, str],
    look: Look,
) -> list[str]:
    """What is watched of a directory git takes the hooks from: all of
    it, through a link into a directory within (see tree_files), as a
    hook can run what is next to it (the helpers of husky). But of one
    that is one of the tops, of a working tree or of a mounted directory,
    the files git runs as hooks alone, by their names (see HOOK_NAMES),
    and the directory itself, should it be a link: the rest is the
    project, which every ordinary edit changes, and a check that names
    all of it is one nobody reads. By the names git looks for: where case
    does not tell names apart (macOS), what is found by one is the file
    git runs, whatever its case."""
    real = os.path.realpath(hooks)
    if not any(real == os.path.realpath(top) for top in tops):
        return tree_files(hooks, within=within, look=look).into(fingerprint)
    named = (os.path.join(hooks, name) for name in HOOK_NAMES)
    return [hooks, *(path for path in named if os.path.lexists(path))]


def _config_values(config: str, name: bytes, look: Look, home: str = "") -> list[str]:
    """The values a git config gives an entry, by its name as git lists
    it (in lower case, but for a subsection), with those of the files it
    includes, whatever their condition, see ConfigRead."""
    values = []
    for _, listing in ConfigRead(config, look, home):
        for entry in listing.split(b"\0") if listing else ():
            key, _, value = entry.partition(b"\n")
            if key == name and value:
                values.append(os.fsdecode(value))
    return values


def moved_hooks_dirs(
    directory: str,
    git_dir: str | None = None,
    within: Sequence[str] = (),
    *,
    look: Look,
) -> list[str]:
    """The directories core.hooksPath has git take its hooks from in place
    of .git/hooks (husky and the like), when they are in the project, or
    in a directory within, those a session was given, or are the top of
    one: one elsewhere is out of a session's reach. By the configs of the
    project's git directory, or of the one given, its config and the one
    of its working tree (config.worktree, which git reads once
    extensions.worktreeConfig is set, as git sparse-checkout sets it),
    and what they include, where a project keeps such a setting as often
    as in the config itself. Of what is included on a condition, whether
    it holds or not (see _config_values): it can hold in one place and
    not in another, and more is watched then, not less. What git lists of
    the configs is had from the look, see git_listing of git_config.py.
    Each as git takes it, see _hooks_dirs."""
    git_dir = git_dir or os.path.join(directory, ".git")
    values = [
        value
        for config in _git_configs(git_dir)
        for value in _config_values(config, HOOKS_PATH, look)
    ]
    return _hooks_dirs(directory, values, (directory, *within), look)


def _named_path(file: str, prefix: bytes = b"") -> str | None:
    """The path a file of git names after a prefix, from the directory
    of the file, none where it names none git could follow, or is no
    plain file: gitdir of a working tree a git directory keeps, and the
    .git of a working tree or a submodule, "gitdir: " and the path."""
    named = read_plain(file, COMMON_DIR_BYTES + len(prefix) + 2, links=True)
    if isinstance(named, NotRead) or not named.startswith(prefix):
        return None
    named = named.removeprefix(prefix).rstrip(b"\r\n")
    if not named or len(named) > COMMON_DIR_BYTES or b"\0" in named:
        return None
    return os.path.normpath(os.path.join(os.path.dirname(file), os.fsdecode(named)))


def linked_git_dir(git: str) -> str | None:
    """The git directory a .git that is a file names (gitdir: PATH), of a
    working tree made of a repository (git worktree add) or of a
    submodule, none for a .git that is none such. git reads the config
    there, and of the git directory its commondir names (see
    git_sources), which a working tree shares with the repository's own:
    a relative core.hooksPath of the repository has git run the hooks of
    each working tree from its top, and that of a submodule's git
    directory those of the submodule."""
    if not os.path.isfile(git):
        return None
    return _named_path(git, GIT_FILE_PREFIX)


def _worktree_top(directory: str) -> str:
    """Where git runs the hooks of a working tree a git directory keeps:
    its top, the directory of the .git its gitdir file names. The
    directory of the working tree itself when that cannot be read, from
    which a relative core.hooksPath leads nowhere a session was given."""
    named = _named_path(os.path.join(directory, GIT_DIR_FILE))
    return directory if named is None else os.path.dirname(named)


def _worktree_hooks_dirs(git_dir: str, within: Sequence[str], look: Look) -> list[str]:
    """The directories core.hooksPath has git take the hooks from in the
    working trees a git directory keeps (git worktree add), as its own
    config, which they share, and each one's config.worktree say it: a
    relative one from the top of that working tree, see _worktree_top.
    Only those that lead into a directory within, or to one, as for the
    git directory's own, see _hooks_dirs: a working tree is often
    elsewhere. No more of them than MOST_WORKTREES, as _worktree_sources
    has them."""
    listing = look.listing(os.path.join(git_dir, GIT_WORKTREES), MOST_WORKTREES)
    if not listing or not listing.entries:
        return []
    shared = [
        value
        for source in git_sources(git_dir)
        for value in _config_values(os.path.join(source, "config"), HOOKS_PATH, look)
    ]
    found: list[str] = []
    for entry in listing.entries[:MOST_WORKTREES]:
        if not entry.is_dir(follow_symlinks=False):
            continue
        config = os.path.join(entry.path, "config.worktree")
        values = [*shared, *_config_values(config, HOOKS_PATH, look)]
        if values:
            found += _hooks_dirs(_worktree_top(entry.path), values, within, look)
    return found


def _hooks_dirs(
    top: str, values: Iterable[str], within: Sequence[str], look: Look
) -> list[str]:
    """The directories some values of core.hooksPath name, as git takes
    them: a leading ~ as a home (see os.path.expanduser), and a relative
    one from top, where git runs the hooks. Each once, and only those
    that lead into one of the directories within, or to one: one
    elsewhere is out of a session's reach. Each value is one of what the
    look may still take, a session can write any number of them, in a
    config every repository reads."""
    roots = [os.path.realpath(root) for root in within]
    found: dict[str, None] = {}
    for value in dict.fromkeys(values):
        if not look.take():
            break
        path = os.path.normpath(os.path.join(top, os.path.expanduser(value)))
        if any(is_within(os.path.realpath(path), root) for root in roots):
            found[path] = None
    return list(found)


def user_hooks_paths(configs: Sequence[str], look: Look) -> list[str]:
    """What core.hooksPath is in the user's own git configs, and in what
    they include, whatever the condition (see _config_values), each once
    and with a leading ~ as a home. Git takes such a one in every
    repository on the host, a relative one from the top of each (see
    git_dir_files), and the last of them it reads: ~/.gitconfig after
    the one of ~/.config/git, and a repository's own config after both.
    All of them are watched all the same, as those of a repository's own
    configs are: which is the last read depends on conditions that hold
    in one place and not in another, and more is watched then, not
    less."""
    values = (
        os.path.expanduser(value)
        for config in configs
        for value in _config_values(config, HOOKS_PATH, look)
    )
    return list(dict.fromkeys(values))


def commands_in(value: object) -> Iterator[str]:
    """Every "command" in a settings file, of a hook, a statusline or a
    server, at whatever depth, and each of the "args" it is given: a
    server is as often "node" given its script as the script itself.
    With the settings Claude Code runs as a command under a name of
    their own, see HELPER_KEYS. Without recursion: a file is read at a
    depth Python cannot call to, and the check must not be made to
    fail."""
    pending = [value]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            commanded = isinstance(value.get("command"), str)
            for key, inner in value.items():
                if key in COMMAND_KEYS and isinstance(inner, str):
                    yield inner
                elif key == "args" and commanded and isinstance(inner, list):
                    yield from (word for word in inner if isinstance(word, str))
                else:
                    pending.append(inner)
        elif isinstance(value, list):
            pending += value


def _named_files(
    settings_file: str, base: str, projects: Sequence[str], look: Look
) -> list[str]:
    """The files the commands of a settings file name, each once. A hook
    that runs a script is changed by changing the script, with the
    settings as they were. Found by taking each word of a command for a
    path, relative ones from base, which catches the usual "path/to/script
    arguments" and misses a path a shell would have to work out.
    $CLAUDE_PROJECT_DIR in one is each of the projects it can be: of a
    project's own settings that project, of the user's each directory a
    session is given, any of which Claude Code can be started in on the
    host. A file a session made too large or nested too deep to read
    names nothing, the check goes on without it: it is hashed like any
    other, so the change that made it so still shows. Read as Claude
    Code reads it, see settings_object of files.py. The file is that many
    bytes to parse of the work of the look, and each path tried a step of
    it (see Look): a megabyte of settings is half a million words, each
    a stat, and a session can link one file into any number of places.
    No more once that is spent, which the look says."""
    content = read_plain(settings_file, SETTINGS_BYTES, links=True)
    if isinstance(content, NotRead) or not look.parse(len(content)):
        return []
    commands = list(commands_in(json_object(content) or {}))
    home = os.path.expanduser("~")
    found: dict[str, None] = {}
    for command in commands:
        if not look.going():
            break
        try:
            words = shell_words(command)
        except ValueError:
            words = command.split()
        for word in words:
            for named in _in_each_project(word, projects):
                if not look.step():
                    return list(found)
                path = os.path.normpath(os.path.join(base, expand_home(named, home)))
                if os.path.isfile(path):
                    found[path] = None
    return list(found)


def _in_each_project(word: str, projects: Sequence[str]) -> list[str]:
    """A word of a command with $CLAUDE_PROJECT_DIR in it as it is in each
    of the projects it can be, see _named_files. As it is without."""
    if not any(variable in word for variable in PROJECT_DIR_VARIABLES):
        return [word]
    found = []
    for project in projects:
        named = word
        for variable in PROJECT_DIR_VARIABLES:
            named = named.replace(variable, project)
        found.append(named)
    return found


def _starts_by_word(text: str) -> Iterator[tuple[list[int], int]]:
    """Where the path of each import a text can be read to have begins,
    those of one word together, with where that word ends."""
    starts: list[int] = []
    end = 0
    for at in _IMPORT_AT.finditer(text):
        if at.end() >= end:
            if starts:
                yield starts, end
            word = _WORD.match(text, at.end())
            starts, end = [], word.end() if word else at.end()
        starts.append(at.end())
    if starts:
        yield starts, end


def _without_comments(line: str) -> str:
    """A line of instructions without the comments on it, see _COMMENT."""
    opens, closes = _COMMENT
    kept, at = [], 0
    while (start := line.find(opens, at)) >= 0:
        end = line.find(closes, start + len(opens))
        if end < 0:
            break
        kept.append(line[at:start])
        at = end + len(closes)
    return "".join((*kept, line[at:]))


def _imports_past_comments(text: str) -> tuple[str, bool]:
    """The imports of a text of instructions that have a comment within
    their path, without it, a line for each, and whether those are all:
    no more is read for them than the names of the text may come to. Read
    from each start to the end of its line, whatever is ahead of it: which
    of the marks there Claude Code takes for a comment depends on all of
    the Markdown above, and what follows a start it reads does not."""
    opens = _COMMENT[0]
    left = _named_by_length(text)
    imports: list[str] = []
    for starts, end in _starts_by_word(text):
        # A space after a comment can be one a backslash is ahead of
        if text.startswith("\\" + opens, end):
            end += len("\\" + opens)
        last = text.rfind(opens, starts[0], end)
        for start in starts:
            if start > last:
                break
            ended = _LINE_END.search(text, start)
            line = text[start : ended and ended.start()]
            left -= len(line)
            if left < 0:
                return "\n".join(imports), False
            path = _WORD.match(_without_comments(line))
            if path:
                imports.append(f"@{path[0]}")
    return "\n".join(imports), True


def _named_by_length(text: str) -> int:
    """How many characters the names a text is read to give may come to,
    see NAMED_FOR_EACH."""
    return NAMED_FOR_EACH * len(text) + NAMED_AT_LEAST


def _names_in(text: str) -> Iterator[str]:
    """The names of files a text of instructions can be read to import:
    from each place one can start up to each it can end, with and without
    what ends a sentence after it, but for a space, which Claude Code
    never takes for a part of it. The nearest end of each start first,
    then the next of each, and of the starts the first of each word, then
    the second: what Claude Code reads ends at one of the nearest, and is
    not to wait for all a long word can be read to name, as every end is
    tried with every start ahead of it there. Whoever asks is to stop, see
    NAMED_FOR_EACH."""
    ends = array("L")
    # Of each start, where its path begins, the end to try next, and the
    # one after its last. By its place among those of its word.
    placed: list[list[tuple[int, int, int]]] = []
    for starts, word_end in _starts_by_word(text):
        first = len(ends)
        found = _IMPORT_END.finditer(text, starts[0], word_end)
        ends.extend(end.start() for end in found)
        # The last start first, for the heading that ends each
        nearest = past = len(ends)
        of_word = []
        for start in reversed(starts):
            while nearest > first and ends[nearest - 1] >= start:
                nearest -= 1
                if text.startswith(_HEADING, ends[nearest]):
                    past = nearest + 1
            of_word.append((start, nearest, past))
        placed += ([] for _ in range(len(placed), len(of_word)))
        for place, tried in enumerate(reversed(of_word)):
            placed[place].append(tried)
    waiting = deque(chain.from_iterable(placed))
    while waiting:
        start, end, past = waiting.popleft()
        name = _ESCAPED.sub(r"\1", text[start : ends[end]]).rstrip(" ")
        yield from filter(None, dict.fromkeys((name, name.rstrip(_AFTER_IMPORT))))
        if end + 1 < past:
            waiting.append((start, end + 1, past))


class NamedImports:
    """The paths some files of instructions name to be read with them, and
    those the files they name do: each @path in one once, ~ in it as home,
    with whether it is a file, and the file that names it, the first read
    that does. A relative one from where the file that names it is, and of
    a file that is a link, or is reached through one, from where it leads
    too: Claude Code takes it from there, and a session, which has the
    user's own mounted as a file, from the first. Taken by the word, which
    also takes what only looks like one, in a span of code or a block of
    it, for none Claude Code reads to be missed.

    As far from them as IMPORT_DEPTH, and no more than most of them files.
    The nearest first, for what one file names not to push out what is
    named next to it, and what writes says a session can write after all
    it cannot: a session that names a hundred files in one of its own does
    not have what the user's own name left out. Each file read and each
    path tried is that many bytes to parse of the work of the look, and
    each name read a step of it (see Look): no more once that is spent,
    which the look says. Nor more of one file than its length allows, see
    NAMED_FOR_EACH, for one to leave some of the work to the others. What
    else is left out, cut says once they were gone through."""

    def __init__(
        self,
        instructions: Sequence[str],
        home: str,
        look: Look,
        writes: Callable[[str], object] = lambda _path: False,
        *,
        most: int | None = None,
    ) -> None:
        self._instructions = instructions
        self._home = home
        self._look = look
        self._writes = writes
        self._most = MOST_IMPORTED if most is None else most
        # What is imported that not all of was followed, none while it was
        self.cut = ""

    def __iter__(self) -> Iterator[tuple[str, bool, str]]:
        named = set(self._instructions)
        files = 0
        own = deque((file, 0) for file in self._instructions)
        written: deque[tuple[str, int]] = deque()
        while waiting := own or written:
            file, depth = waiting.popleft()
            for path in self._named_by(file):
                if path in named:
                    continue
                named.add(path)
                is_file = os.path.isfile(path)
                if is_file and files == self._most:
                    self.cut = f"more than {self._most} files"
                    return
                yield path, is_file, file
                if not is_file:
                    continue
                files += 1
                if depth + 1 < IMPORT_DEPTH:
                    after = written if self._writes(path) else own
                    after.append((path, depth + 1))

    def _named_by(self, file: str) -> Iterator[str]:
        """The paths one file names, each once, a relative one from the
        file and from where it leads."""
        place = self._place(file)
        if place is None:
            return
        beside, leads = os.path.dirname(file), os.path.dirname(place)
        tried: set[tuple[str, str]] = set()
        for name in self._names_of(self._text(file)):
            named = expand_home(name, self._home)
            path = os.path.normpath(os.path.join(beside, named))
            led = os.path.normpath(os.path.join(leads, named))
            # Two names can be one path from here and two from there
            if (path, led) in tried:
                continue
            tried.add((path, led))
            if not self._look.parse(len(path)):
                return
            yield path
            if led != path and self._is_apart(led, path):
                yield led

    def _names_of(self, text: str) -> Iterator[str]:
        """The names a file is read to give, those with a comment within
        them last, no more of either than its length allows, see
        NAMED_FOR_EACH. Each a step of the work, one that is repeated
        too: a megabyte of one name takes as long to go through."""
        past_comments, whole = _imports_past_comments(text)
        for read in (text, past_comments):
            left = _named_by_length(read)
            for name in _names_in(read):
                left -= len(name) + NAME_COST
                if left < 0:
                    whole = False
                    break
                if not self._look.step():
                    return
                yield name
        if not whole:
            self.cut = "a file with more names in it than are tried"

    def _is_apart(self, led: str, path: str) -> bool:
        """Whether a path is no file yet, or one in a place of its own:
        not that of the other, which the path of a directory a link leads
        to can be. By where each is, as two names of one file (a hard
        link) have what it names looked for in two places. One that is
        not there is a session's to write, and is given its place."""
        if not (self._look.step() and self._look.parse(len(led))):
            return False
        if not os.path.isfile(led):
            return True
        places = self._place(led), self._place(path)
        return None not in places and places[0] != places[1]

    def _place(self, path: str) -> str | None:
        """Where a path leads, none once the work can take no more: each
        of its parts is looked at for a link, and is a step of it."""
        if not self._look.step(path.count(os.sep)):
            return None
        return os.path.realpath(path)

    def _text(self, file: str) -> str:
        """What a file says, nothing for one that is not there, is no plain
        file or is past what is read of one, as settings_object has it of a
        settings file: Claude Code reads that one, what it names is left
        out. Not read at all once the work of the look is spent."""
        if not self._look.going():
            return ""
        content = read_plain(file, SETTINGS_BYTES, links=True)
        if content is NotRead.TOO_LARGE:
            self.cut = f"a file of more than {SETTINGS_BYTES >> 20} MB"
        if isinstance(content, NotRead) or not self._look.parse(len(content)):
            return ""
        return content.decode("utf-8", "replace")


def imported_files(
    instructions: str, look: Look, of_tree: Sequence[str] | None = None
) -> Bounded:
    """The files a file of instructions has Claude read with it, theirs
    too, see NamedImports, and that there are more than are followed. Or
    those the files of a tree of them (of_tree) do, all as one: rules can
    name the same files, each of which is to be read once. Changing one of
    those changes what Claude is told, with the CLAUDE.md as it was."""
    home = os.path.expanduser("~")
    if of_tree is None:
        imports = NamedImports([instructions], home, look)
    else:
        imports = NamedImports(of_tree, home, look, most=MOST_IMPORTED_OF_TREE)
    files = [path for path, is_file, _ in imports if is_file]
    said = f"{instructions}{SAID_OF}imports {imports.cut}{LEFT_OUT}"
    return Bounded(files, said if imports.cut else "")


def _noted_in(tree: str) -> str:
    """What Claude Code notes for itself in a tree of a project or of
    ~/.claude, empty for one where it notes nothing: the state of the
    routines in theirs, see ROUTINES_STATE."""
    if os.path.basename(tree) != ROUTINES:
        return ""
    return os.path.join(tree, ROUTINES_STATE)


def claude_files(
    root: str,
    files: tuple[str, ...],
    trees: tuple[str, ...],
    command_files: tuple[str, ...],
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
    projects: Sequence[str] | None = None,
) -> list[str]:
    """What is watched of a project or of ~/.claude for Claude's sake,
    what is not said in the fingerprint, see tree_files, which follows a
    link into a directory within, no more than the look can take. With
    the files its instructions name to be read with them, the files the
    commands of its settings name, $CLAUDE_PROJECT_DIR in them each of
    the projects (see _named_files), root when none are given, and
    without what Claude Code notes for itself of its routines, see
    _noted_in, which is not looked into at all: a link there is the
    session's to point at a directory of another tree."""
    watched = [os.path.join(root, name) for name in files]
    instructions = [
        file for file in watched if os.path.basename(file) in INSTRUCTION_NAMES
    ]
    rules: dict[str, list[str]] = {}
    for name in trees:
        tree = os.path.join(root, name)
        noted = _noted_in(tree)
        found = tree_files(
            tree, within=within, look=look, passed_over=[noted] if noted else []
        )
        files_of_tree = found.into(fingerprint)
        watched += files_of_tree
        if os.path.basename(name) == INSTRUCTION_TREE:
            rules[tree] = [file for file in files_of_tree if file.endswith(".md")]
    for name in command_files:
        settings = os.path.join(root, name)
        watched += _named_files(settings, root, projects or (root,), look)
    for file in instructions:
        watched += imported_files(file, look.imports).into(fingerprint)
    for tree, files_of_tree in rules.items():
        found = imported_files(tree, look.imports, files_of_tree)
        watched += found.into(fingerprint)
    return watched


def agent_memory_dirs(directories: Sequence[str]) -> list[str]:
    """Where the agents of a project keep what they remember, in each
    mounted directory. A session writes there in the ordinary way of
    things and every later one is told what is there, as with what
    Claude remembers of the project: said with that, see
    _report_memory."""
    return [
        os.path.join(directory, name)
        for directory in directories
        for name in AGENT_MEMORY
    ]


def _home_git_configs(
    configs: Sequence[str],
    directories: Sequence[str],
    fingerprint: dict[str, str],
    look: Look,
) -> None:
    """Add the user's own git configs, as those of a repository are, by
    what of them a session could have written: each that is, or that they
    include, which a session given the directories can write, see
    Written.reaches of withheld.py. Dotfiles are often kept in a
    repository, with ~/.gitconfig a link into it, or another name of a
    file there, and git on the host runs what a config says
    (core.fsmonitor, core.pager, an alias) wherever it is run. Not what
    the user changed on the host meanwhile, which is no session's
    doing."""
    written = Written.of(directories)
    for config in configs:
        found: dict[str, str] = {}
        hash_git_config(config, found, look)
        for path, stamp in found.items():
            if written.reaches(path):
                fingerprint[path] = stamp


def _user_hooks_files(
    user_hooks: Sequence[str],
    directories: Sequence[str],
    fingerprint: dict[str, str],
    look: Look,
) -> list[str]:
    """What is watched of the hooks the user's own git configs name by a
    whole path (see user_hooks_paths), where a session could write them:
    the directory leads into one it was given, or to one, as hooks kept
    with dotfiles in a repository do. Git on the host takes its hooks
    from there in every repository, of the project or not. As of a
    repository, see _hooks_files. A relative one is of each repository,
    see git_dir_files."""
    whole = [value for value in user_hooks if os.path.isabs(value)]
    watched: list[str] = []
    # Git takes a whole path from no top, the root will do
    reached = _hooks_dirs(os.sep, whole, directories, look)
    for hooks in reached:
        watched += _hooks_files(hooks, directories, directories, fingerprint, look)
    written = Written.of(directories)
    for hooks in _out_of_reach(whole, reached):
        watched += _files_reached(hooks, written, fingerprint, look, MOST_HOOKS_ENTRIES)
    return watched


def _out_of_reach(whole: Iterable[str], reached: Sequence[str]) -> list[str]:
    """Of some whole paths of directories the user's git configs name,
    those out of a session's reach (not of reached), each once: their
    files can still lead into it, a link each, see _files_reached."""
    named = dict.fromkeys(os.path.normpath(value) for value in whole)
    return [path for path in named if path not in reached]


def _could_be_written(entry: os.DirEntry[str]) -> bool:
    """Whether an entry of the home can be a file a session writes
    elsewhere: a link, or a plain file of more than one name. Not one
    that cannot be told."""
    try:
        if entry.is_symlink():
            return True
        plain = entry.is_file(follow_symlinks=False)
        return plain and entry.stat(follow_symlinks=False).st_nlink > 1
    except OSError:
        return False


def _files_reached(
    directory: str,
    written: Written,
    fingerprint: dict[str, str],
    look: Look,
    most: int,
    dotfiles: bool = False,
) -> list[str]:
    """The files directly in a directory out of a session's reach that a
    session could have written all the same, by their paths there: each
    that is a link, or has more than one name, and leads to a plain file
    a session can write, see Written.reaches of withheld.py, as a
    repository of dotfiles kept by rcm or stow --no-folding has them, a
    link a file. Of those whose name starts with a dot alone, of
    dotfiles. One listing, no more of it than most, the rest said to be
    left out, and each entry asked about a step of the work of the look.
    No directory, nor what the fingerprint has already."""
    listing = look.listing(directory, most)
    if listing is None:
        return []
    if listing.more:
        past = f"{directory}: more than {most} entries"
        fingerprint[past + LEFT_OUT] = UNWATCHED
    found = []
    for entry in listing.entries:
        if dotfiles and not entry.name.startswith("."):
            continue
        if not _could_be_written(entry) or entry.path in fingerprint:
            continue
        if not look.step():
            break
        if os.path.isfile(entry.path) and written.reaches(entry.path):
            found.append(entry.path)
    return found


def _home_dotfiles(
    home: str, directories: Sequence[str], fingerprint: dict[str, str], look: Look
) -> list[str]:
    """The dotfiles of the home a session could have written, by their
    paths there, see _files_reached: ~/.zshrc, ~/.profile, ~/.vimrc or
    ~/.tmux.conf kept as links into a repository of dotfiles, as the git
    config often is: a line a session adds there runs in the next shell,
    editor or tmux on the host. No directory: a link to one is as often
    the project itself, which every ordinary edit changes, and a check
    that names all of it is one nobody reads. Nor what the fingerprint
    has already, the git config, which is compared as git lists it. And
    those of HOME_RUN_FILES, below the top of the home, see
    _home_run_files."""
    written = Written.of(directories)
    found = _files_reached(
        home, written, fingerprint, look, MOST_HOME_ENTRIES, dotfiles=True
    )
    return found + _home_run_files(home, written, fingerprint, look)


def _home_run_files(
    home: str, written: Written, fingerprint: dict[str, str], look: Look
) -> list[str]:
    """The files of HOME_RUN_FILES a session could have written, see
    Written.reaches: a link of their own, or in a directory that is one,
    ~/.config/nvim kept whole in a repository of dotfiles. Each asked
    about a step of the work of the look, none once that is spent."""
    found = []
    for name in HOME_RUN_FILES:
        path = os.path.join(home, *name.split("/"))
        if path in fingerprint:
            continue
        if not look.step():
            break
        if os.path.isfile(path) and written.reaches(path):
            found.append(path)
    return found


def _user_template_files(
    configs: Sequence[str],
    directories: Sequence[str],
    fingerprint: dict[str, str],
    look: Look,
) -> list[str]:
    """What is watched of the directory the user's own git configs have
    git make every repository from (init.templateDir, see TEMPLATE_DIR),
    where a session could write it: it leads into a directory it was
    given, or to one, as one kept with dotfiles does. Its hooks, as of a
    repository, see _hooks_files, and its config: git copies both into
    every repository it makes on the host from then on, and runs
    post-checkout at the end of a clone."""
    values = (
        os.path.expanduser(value)
        for config in configs
        for value in _config_values(config, TEMPLATE_DIR, look)
    )
    whole = [value for value in dict.fromkeys(values) if os.path.isabs(value)]
    watched: list[str] = []
    reached = _hooks_dirs(os.sep, whole, directories, look)
    for template in reached:
        hooks = os.path.join(template, "hooks")
        watched += _hooks_files(hooks, directories, directories, fingerprint, look)
        config = os.path.join(template, "config")
        if os.path.lexists(config):
            watched.append(config)
    # One out of reach, with its hooks or its config a link into a
    # directory a session was given, or its hooks a directory that is one
    written = Written.of(directories)
    for template in _out_of_reach(whole, reached):
        hooks = os.path.join(template, "hooks")
        if _hooks_dirs(os.sep, [hooks], directories, look):
            watched += _hooks_files(hooks, directories, directories, fingerprint, look)
        else:
            watched += _files_reached(
                hooks, written, fingerprint, look, MOST_HOOKS_ENTRIES
            )
        config = os.path.join(template, "config")
        if os.path.isfile(config) and written.reaches(config):
            watched.append(config)
    return watched


def _run_by_git(configs: Sequence[str], look: Look) -> Iterator[str]:
    """What the user's own git configs, and what they include, give the
    entries git runs as a command, see RUN_BY_GIT."""
    for config in configs:
        for _, listing in ConfigRead(config, look):
            for entry in listing.split(b"\0") if listing else ():
                key, _, value = entry.partition(b"\n")
                if value and RUN_BY_GIT.fullmatch(key):
                    yield os.fsdecode(value)


def _user_programs(
    configs: Sequence[str], directories: Sequence[str], look: Look
) -> list[str]:
    """The files the commands of the user's own git configs name (see
    _run_by_git) that a session could write, each once: a pager, an
    editor, a credential helper or an alias kept as a script with
    dotfiles in a repository, which git on the host runs wherever it is
    run, changed with the config as it was. Each word of a command taken
    for a path, as _named_files takes those of a settings file, a leading
    ~ as the home and without the ! an alias starts a command with: the
    whole paths alone, and of those the files that lead into a directory
    the session was given. Each path tried a step of the work of the
    look, none once that is spent, which the look says."""
    roots = [os.path.realpath(root) for root in directories]
    home = os.path.expanduser("~")
    found: dict[str, None] = {}
    for command in _run_by_git(configs, look):
        try:
            words = shell_words(command)
        except ValueError:
            words = command.split()
        for word in words:
            path = os.path.normpath(expand_home(word.removeprefix("!"), home))
            if not os.path.isabs(path):
                continue
            if not look.step():
                return list(found)
            real = os.path.realpath(path)
            if os.path.isfile(path) and any(is_within(real, root) for root in roots):
                found[path] = None
    return list(found)


def host_exec_fingerprint(
    directories: list[str],
    claude_dir: str = "",
    memory: Sequence[str] = (),
    shared_config: str = "",
    git_configs: Sequence[str] = (),
    home: str = "",
    *,
    work: Budget,
) -> dict[str, str]:
    """Hashes, by path, of the files a session can write that run commands
    on the host once it is over, or that Claude follows there. In each
    mounted directory: the git config and hooks, of its submodules too,
    Claude's settings and the scripts they name, and its instructions
    (CLAUDE.md, skills, agents, commands, rules). In ~/.claude the same,
    most of which is read-only in a session, and the plugins, which are
    not and are told apart by file_stamp. They have to stay writable for
    git and claude to work, so instead of locking them the launcher compares
    this before and after a session (see report_tampering). With them
    what Claude remembers of the project, the files of the memory
    directories, which is said apart (see _report_memory), and what
    steers the sessions of the config the sandboxed sessions share,
    which is too (see _report_shared_config). And the user's own git
    configs, see _home_git_configs, with the hooks their core.hooksPath
    names, see _user_hooks_files, and a relative one in each mounted
    directory, see git_dir_files, the directory their init.templateDir
    names, see _user_template_files, and the programs their commands
    name, see _user_programs. And the dotfiles of the home (home, none
    looked for when it is empty) that lead where a session writes, see
    _home_dotfiles. Not seen: a CLAUDE.md below the top
    of a project, and what a script goes on to run. The git directories
    and the trees of all of it together are looked at within one Look:
    the plugins and the memory directories, bounded on their own, apart.
    All of it within the work of the check it is a part of, see
    check_budget of bounded.py."""
    fingerprint: dict[str, str] = {}
    look = Look.of_a_fingerprint(work)
    _home_git_configs(git_configs, directories, fingerprint, look)
    user_hooks = user_hooks_paths(git_configs, look)
    watched = _user_hooks_files(user_hooks, directories, fingerprint, look)
    watched += _user_template_files(git_configs, directories, fingerprint, look)
    watched += _user_programs(git_configs, directories, look)
    if home:
        watched += _home_dotfiles(home, directories, fingerprint, look)
    for directory in directories:
        watched += repository_files(
            directory, fingerprint, directories, look, user_hooks
        )
        watched += claude_files(
            directory,
            PROJECT_FILES,
            PROJECT_TREES,
            COMMAND_FILES,
            fingerprint,
            directories,
            look,
        )
    if claude_dir:
        files = (*CONFIG_FILES, *CONFIG_WATCHED_FILES)
        watched += claude_files(
            claude_dir,
            files,
            CONFIG_TREES,
            ("settings.json",),
            fingerprint,
            directories,
            look,
            projects=directories,
        )
    for directory in memory:
        remembered = tree_files(directory, MOST_MEMORY_FILES, look=look.apart())
        watched += remembered.into(fingerprint)
    hash_files(watched, fingerprint, look)
    for name in CONFIG_WATCHED_TREES if claude_dir else ():
        root = os.path.join(claude_dir, name)
        installed = tree_files(root, MOST_STAMPED_FILES, look=look.apart())
        for path in installed.into(fingerprint):
            if name == PLUGIN_CACHE and _is_plugin_use_marker(path, root):
                continue
            if not look.in_time():
                break
            fingerprint[path] = file_stamp(path)
    if shared_config:
        fingerprint.update(shared_config_hashes(shared_config))
    look.into(fingerprint)
    return within_bytes(fingerprint)


def project_names(claude_dir: str) -> list[str] | None:
    """The names of what is where Claude Code keeps the transcripts and
    the memory of each project, whatever each is, none where there is no
    such place. None when they cannot be told apart, more of them than
    MOST_PROJECTS, a session can make any number, or where they cannot be
    listed, which a session can make so too."""
    try:
        with os.scandir(os.path.join(claude_dir, PROJECTS)) as entries:
            names = [entry.name for entry in islice(entries, MOST_PROJECTS + 1)]
    except FileNotFoundError:
        return []
    except OSError:
        return None
    return sorted(names) if len(names) <= MOST_PROJECTS else None
