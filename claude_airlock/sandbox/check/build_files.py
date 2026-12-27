"""What is watched of what a session can write that the tools of a
project run on the host, anywhere in the directories it is given, with
what git and Claude follow below the top of a project (see
build_fingerprint), and the launcher's own files when a session can
write its checkout. Compared apart from the rest, and said as something
to read before building, see report_build_changes of tampered.py."""

from __future__ import annotations

import contextlib
import functools
import importlib.machinery
import os
from collections.abc import Iterable, Mapping, Sequence

from ...budget import Budget
from ...paths import is_strictly_under, resolved_overlap
from ...settings import CHECKOUT_DIR
from ..mounts.hidden import ENVIRONMENT_MARK, ENVIRONMENT_NAMES, names_secrets
from .bounded import (
    LEFT_OUT,
    MOST_TREE_FILES,
    UNWATCHED,
    Listing,
    Look,
    closed_entry,
    hash_files,
    stamp_files,
    tree_files,
    within_bytes,
)
from .fingerprint import (
    COMMAND_FILES,
    PROJECT_FILES,
    PROJECT_TREES,
    claude_files,
    git_dir_files,
    repository_files,
    user_hooks_paths,
)


def _js_configs(*stems: str) -> tuple[str, ...]:
    """The names a config of a tool of JavaScript is run from, which it
    looks for by its stem with each ending of JavaScript and TypeScript."""
    endings = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")
    return tuple(stem + ending for stem in stems for ending in endings)


def _data_configs(*stems: str) -> tuple[str, ...]:
    """The names a config of a tool is read from as data, which it looks
    for by its stem with an ending of JSON, YAML or TOML: data that can
    name a plugin, a parser or a command, which the tool then runs."""
    endings = (".json", ".json5", ".jsonc", ".yaml", ".yml", ".toml")
    return tuple(stem + ending for stem in stems for ending in endings)


# What the tools of a project run on the host, by the name of the file,
# wherever in the project it is: what make, a package manager, a test
# runner, a hook manager or direnv is told to do, and an editor, a
# debugger or another agent. Not what git and Claude run of their own
# accord, which is above: these run when their tool is used, so a change
# to one is said apart, as something to read before that. No such list is
# whole, it is the ones most projects have. Not the lock files of package
# managers: every install and update a session is asked for rewrites
# them, no one reads them, and what they name runs on an install typed,
# not as the project is worked in. Nor what a watched file runs by a name
# of the project's own, a file a Makefile includes or a module conftest.py
# imports: that is the project's code, read as such. The files of dotenv
# and direnv are watched too, by their stamp, see is_environment_file.
BUILD_FILES = frozenset(
    (
        *("Makefile", "makefile", "GNUmakefile", "justfile", "Justfile", ".justfile"),
        *("Taskfile.yml", "Taskfile.yaml", "Taskfile.dist.yml", "Taskfile.dist.yaml"),
        *("Rakefile", "Gemfile", "Procfile", "Podfile"),
        *("package.json", ".npmrc", ".yarnrc", ".yarnrc.yml", ".pnpmfile.cjs"),
        *("pnpm-workspace.yaml", "bunfig.toml", "deno.json", "deno.jsonc"),
        *("composer.json",),
        # What yarn has node load first, for every yarn command and the
        # editor's, where its packages are kept without node_modules
        *(".pnp.cjs", ".pnp.loader.mjs"),
        *("pyproject.toml", "setup.py", "setup.cfg", "conftest.py", "noxfile.py"),
        *("tox.ini", "pytest.ini", ".pytest.ini"),
        *("sitecustomize.py", "usercustomize.py"),
        *("build.gradle", "build.gradle.kts", "settings.gradle", "gradlew", "mvnw"),
        *("settings.gradle.kts", "gradle.properties", "pom.xml"),
        *("CMakeLists.txt", "meson.build", "configure", "configure.ac"),
        # What cargo builds by, its build scripts by any name among it,
        # and the compiler it is run with, which can be a path: the
        # editor's checker of Rust runs both as the project is opened, as
        # those of Elixir, Swift and Scala run theirs (see BUILD_ENDINGS)
        *("Cargo.toml", "build.rs", "rust-toolchain", "rust-toolchain.toml"),
        *("build.zig", "mix.exs", "Package.swift"),
        # What a hook manager runs, its local config too, which it takes
        # unasked and git is often told to leave out, and what lint-staged
        # and commitlint run when a hook that is there runs them
        *(".pre-commit-config.yaml",),
        *_data_configs("lefthook", ".lefthook", "lefthook-local", ".lefthook-local"),
        *(".lintstagedrc", ".commitlintrc"),
        *_data_configs(".lintstagedrc", ".commitlintrc"),
        *_js_configs("lint-staged.config", ".lintstagedrc"),
        *_js_configs("commitlint.config", ".commitlintrc"),
        *(".envrc", ".tool-versions", "mise.toml", ".mise.toml", "mise.local.toml"),
        *(".mise.local.toml", "devbox.json", "devenv.nix", "devenv.yaml"),
        # What git reads in a working tree, and git-lfs, which takes the
        # address it sends to and fetches from there, as git takes that of
        # a submodule from .gitmodules
        *(".gitattributes", ".gitmodules", ".lfsconfig"),
        *(".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml"),
        *("bitbucket-pipelines.yml",),
        # What Emacs sets for the files of a directory, eval forms too
        *(".dir-locals.el", ".dir-locals-2.el"),
        # What Vim and Neovim run from the directory they start in, when
        # told to (exrc)
        *(".exrc", ".vimrc", ".nvimrc", ".nvim.lua"),
        *("Dockerfile", "Vagrantfile", "Tiltfile", ".devcontainer.json"),
        *("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"),
        # And what compose takes with them unasked, often left out of git
        *("docker-compose.override.yml", "docker-compose.override.yaml"),
        *("compose.override.yml", "compose.override.yaml"),
        # What direnv evaluates for an .envrc that says use nix, use flake
        # or use devenv, and what the last two fetch by
        *("shell.nix", "default.nix", "flake.nix", "flake.lock", "devenv.lock"),
        # What the checkers an editor runs as a file is opened load and
        # run, with no command typed: ESLint, Prettier and Stylelint, their
        # code, or a plugin or a parser their data names by its path,
        # pylint's init-hook and plugins, mypy's plugins, flake8's local
        # plugins, RuboCop's require, golangci-lint's plugins
        *_js_configs("eslint.config", ".eslintrc"),
        *_js_configs("prettier.config", ".prettierrc"),
        *_js_configs("stylelint.config", ".stylelintrc"),
        *(".eslintrc", ".prettierrc", ".stylelintrc"),
        *_data_configs(".eslintrc", ".prettierrc", ".stylelintrc", ".golangci"),
        *(".pylintrc", "pylintrc", ".pylintrc.toml", "pylintrc.toml"),
        *("mypy.ini", ".mypy.ini", ".flake8", ".rubocop.yml"),
        # What a debugger or a REPL runs from the directory it is started
        # in: pdb, IRB, Pry, IEx, GHCi, R, and GDB and LLDB where they
        # are let
        *(".pdbrc", ".irbrc", ".pryrc", ".iex.exs", ".ghci", ".Rprofile"),
        *(".gdbinit", ".lldbinit"),
        # What other agents on the host follow and run: their instructions,
        # and the commands of their settings
        *("GEMINI.md", ".cursorrules", ".windsurfrules", ".clinerules"),
        *(".aider.conf.yml",),
    )
)
# The same by how the name ends: what Bundler runs of a Gemfile that says
# gemspec, a workspace of VS Code with its settings and tasks, the run
# configurations of a JetBrains IDE wherever they are kept, and what sbt
# builds by, which the editor's checker of Scala runs as the project is
# opened
BUILD_ENDINGS = (".gemspec", ".code-workspace", ".run.xml", ".sbt")
# What Python runs as it starts, as it does sitecustomize.py: the lines
# of a .pth file that start with import, of a directory it keeps packages
# in, a virtualenv's for one. In such a directory alone, by its name: a
# file that ends so elsewhere is as a rule the weights of a model,
# hundreds of megabytes that Python never runs
SITE_DIRS = frozenset(("site-packages", "dist-packages"))
SITE_ENDINGS = (".pth",)
# The directories all of which is such a file, by their name: the hooks of
# husky, the tasks and settings an editor runs, a dev container, the
# wrapper and options of Maven (what mvnw fetches and runs), CircleCI,
# and the settings and rules of other agents
BUILD_TREES = frozenset(
    (
        *(".husky", ".vscode", ".devcontainer", ".zed", ".helix", ".mvn"),
        *(".circleci", ".cursor", ".codex", ".gemini", ".windsurf", ".clinerules"),
    )
)
# And those that are by where they are, from the directory they are in:
# what GitHub runs, the actions of the project its workflows use, and what
# Copilot follows, the release of yarn that .yarnrc.yml has every yarn
# command run (yarnPath), its plugins and what an editor runs of it, the
# Gradle wrapper (what gradlew fetches and runs), and the run
# configurations of a JetBrains IDE
NESTED_TREES = (
    *(".github/workflows", ".github/actions", ".github/instructions"),
    *(".yarn/releases", ".yarn/plugins", ".yarn/sdks", "gradle/wrapper"),
    *(".idea/runConfigurations",),
    # The configs mise loads of a directory, every one in it
    *(".config/mise/conf.d",),
)
# The same of files: what cargo is set by, and the editor's checker of Rust
# runs cargo with (a rustc wrapper, a runner) as the project is opened,
# the Gemfile Bundler is told to take, the configs of mise in a directory,
# what JetBrains runs as a file is saved, what Copilot follows and what R
# runs as it starts in a project of renv. Not the workspace of JetBrains,
# which it writes all the time it is open.
NESTED_FILES = (
    *(".cargo/config.toml", ".cargo/config", ".bundle/config"),
    *(".mise/config.toml", "mise/config.toml", ".config/mise/config.toml"),
    *(".idea/watcherTasks.xml", ".github/copilot-instructions.md"),
    *("renv/activate.R",),
)
# What tells that a directory below the top of a project is one Claude
# follows instructions in, or one git runs hooks in: what the check above
# watches at the top
CLAUDE_MARKS = frozenset(
    (".claude", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".mcp.json")
)
# What git takes a directory for one of its own by, whatever its name
GIT_HEAD = "HEAD"
# The same and a .git as sets, for _named
_HEAD = frozenset((GIT_HEAD,))
_GIT = frozenset((".git",))
# The directories that are not looked into for those: what git keeps for
# itself, and what a package manager fills with thousands of other
# projects' build files. What is in them can still run on the host, it is
# not seen here.
NOT_LOOKED_INTO = frozenset((".git", "node_modules", ".venv", "__pycache__"))
# Nor are the working trees claude makes for a session of its own
# (--worktree): each is the whole project again, and all of it new
WORKTREES = os.path.join(".claude", "worktrees")
# No more of them than this are watched, a session can make any number
MOST_BUILD_FILES = 5000
# No more entries of one directory are listed than this as they are looked
# for, the rest of one with more is said to be left out. A directory of a
# project holds a few thousand at most, one of generated files or of data
# some tens of thousands, and a session can put any number in one, all of
# which a listing holds at once.
MOST_ENTRIES = 50_000
# What of its checkout the launcher runs and starts its sidecars from: its
# programs, its modules, and the parts of the image with the rules of the
# two proxies. Watched when a session can write them, see _launcher_files.
LAUNCHER_TREES = ("bin", "claude_airlock", "docker")
# What Python takes for a module in a directory it looks for them in, by
# how the name of the file ends, and for a package, by the file a
# directory has: the launcher looks for its package at the top of its
# checkout, see _modules_at_top
MODULE_ENDINGS = tuple(importlib.machinery.all_suffixes())
PACKAGE_FILES = tuple("__init__" + ending for ending in MODULE_ENDINGS)
# Where Python keeps what it compiled of the modules, written again
# whenever one changed or another Python runs them
COMPILED = "__pycache__"


def is_environment_file(path: str) -> bool:
    """Whether a file is one a tool on the host loads into the environment
    of what it runs, by its name in any case, see names_secrets: of dotenv
    (.env, .env.local), which direnv's dotenv_if_exists, docker compose
    and the dev servers of frameworks load, or of direnv (.envrc, and an
    .envrc.local that one sources). A session is kept from those that are
    there as it starts, see hidden.py, and can make one where there was
    none, which an .envrc or a compose file that did not change then
    loads. Git is often told to leave them out, so no git status shows
    one. Watched where build files are, by their stamp: the check has no
    need to read them, see stamp_files."""
    name = os.path.basename(path)
    # A name of ASCII alone folds to its lower case: one without the mark
    # every glob has is none, as most names of a project are, told so
    # without the globs, which would take the walk of a large project
    # four times as long
    if name.isascii() and ENVIRONMENT_MARK not in name.lower():
        return False
    return names_secrets(name, ENVIRONMENT_NAMES)


def launcher_fingerprint(directories: list[str], *, work: Budget) -> dict[str, str]:
    """Hashes, by path, of the files of the launcher itself, where a
    session can write them, see _launcher_files: a part of
    build_fingerprint, taken ahead of all the check looks at, out of the
    same work. How much of it the rest takes is a session's to decide, or
    that of whoever wrote the project, by what is in its files, and what
    sandboxes the next session is not to go unlooked at for it."""
    fingerprint: dict[str, str] = {}
    look = Look.of_a_fingerprint(work)
    hash_files(_launcher_files(directories, fingerprint, look), fingerprint, look)
    look.into(fingerprint)
    return fingerprint


def build_fingerprint(
    directories: list[str],
    git_configs: Sequence[str] = (),
    launcher: Mapping[str, str] | None = None,
    *,
    work: Budget,
) -> dict[str, str]:
    """Hashes, by path, of what a session can write that the tools of a
    project run on the host, see BUILD_FILES, anywhere in the mounted
    directories, and the stamps of the files of dotenv and direnv there,
    see is_environment_file. With what the check of host_exec_fingerprint
    watches at the top of each, found below it: the instructions and
    settings Claude follows in a directory it works in, and the config
    and hooks of a repository that is there, or that a session planted
    there, those a relative core.hooksPath of the user's own git configs
    (git_configs) names in it too, see user_hooks_paths. Those trees and
    git directories within one Look, see _build_files, all of it within
    the work of the check it is a part of, see check_budget of
    bounded.py. With the launcher's own files, those of
    launcher_fingerprint where the check took it already (launcher)."""
    if launcher is None:
        launcher = launcher_fingerprint(directories, work=work)
    fingerprint = dict(launcher)
    look = Look.of_a_fingerprint(work)
    watched: list[str] = []
    user_hooks = user_hooks_paths(git_configs, look)
    for root in directories:
        watched += _build_files(root, fingerprint, directories, look, user_hooks)
    # Each once, the instructions of many directories can import the same
    watched = list(dict.fromkeys(watched))
    stamped: list[str] = []
    hashed: list[str] = []
    for path in watched[:MOST_BUILD_FILES]:
        (stamped if is_environment_file(path) else hashed).append(path)
    # First, as they are not read: the deadline of the look is less likely
    # to come before them
    stamp_files(stamped, fingerprint, look)
    hash_files(hashed, fingerprint, look)
    if len(watched) > MOST_BUILD_FILES:
        fingerprint[f"more than {MOST_BUILD_FILES} such files, the rest"] = UNWATCHED
    look.into(fingerprint)
    return within_bytes(fingerprint)


def _build_files(
    root: str,
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
    user_hooks: Sequence[str],
) -> list[str]:
    """The files of one mounted directory that build_fingerprint hashes,
    the git configs it finds on the way hashed as those are, and in each
    repository the hooks of the user's own core.hooksPath (user_hooks),
    see git_dir_files. Through a link into a directory within, see
    tree_files, the trees and the git directories no more than the look
    can take. Each directory as the look lists it, no more of it than
    MOST_ENTRIES, the rest of one with more said to be left out, and
    none once the work of the look is spent, which the look says: a
    session can make any number of entries and directories for the walk
    to list. Without recursion, as tree_files."""
    watched: list[str] = []
    closed: list[str] = []
    pending = [root]
    while pending:
        # A directory closed counts as a file: a session can close any
        # number of them, each a part of the fingerprint
        if len(watched) + len(closed) > MOST_BUILD_FILES:
            past = f"{root}: more than {MOST_BUILD_FILES} such files"
            fingerprint[past + LEFT_OUT] = UNWATCHED
            break
        directory = pending.pop()
        listing = look.listing(directory, MOST_ENTRIES)
        if listing is None:
            break
        if listing.closed:
            closed.append(directory)
            continue
        if listing.more:
            past = f"{directory}: more than {MOST_ENTRIES} entries"
            fingerprint[past + LEFT_OUT] = UNWATCHED
        subdirs, files, links = _kinds(listing)
        names = {*subdirs, *files}
        if directory != root:
            watched += _below_the_top(
                directory, names, fingerprint, within, look, user_hooks
            )
        if _named(files, _HEAD):
            # A git directory by what it holds, without a .git to say so:
            # git takes it for one from there on down, with what a session
            # left in it (core.fsmonitor runs a command on git status). At
            # the top too, where only the .git of the project is looked for.
            watched += git_dir_files(
                directory, directory, fingerprint, within, look, user_hooks
            )
        watched += _build_files_in(directory, names, subdirs, fingerprint, within, look)
        # In the order of their names: where there are more files than
        # are watched, the same ones fall past the count at the start and
        # at the end of a session, whatever order the directory keeps.
        # What is not looked into by its exact name alone: a session could
        # hide build files in a NODE_MODULES, which is none where case
        # tells names apart.
        trees = set(_named(subdirs, BUILD_TREES))
        below = [
            os.path.join(directory, name)
            for name in subdirs
            if name not in NOT_LOOKED_INTO
            and name not in trees
            and name not in links
            and os.path.join(directory, name) != os.path.join(root, WORKTREES)
        ]
        # The first by its name is the next looked into
        pending += reversed(below)
    for directory in closed[:MOST_BUILD_FILES]:
        fingerprint[closed_entry(directory)] = UNWATCHED
    return watched


def _kinds(listing: Listing) -> tuple[list[str], list[str], set[str]]:
    """The names of a listing, in its order, told apart as os.walk does:
    those of the directories in it, a link to one among them, then those
    of the rest, and which of the directories are links, which are not
    walked into, a session can point one at the whole disk. One that
    cannot be told is no directory, and one that cannot be told a link is
    walked into, where what cannot be listed is said, see closed_entry."""
    subdirs: list[str] = []
    files: list[str] = []
    links: set[str] = set()
    for entry in listing.entries:
        try:
            directory = entry.is_dir()
        except OSError:
            directory = False
        if not directory:
            files.append(entry.name)
            continue
        subdirs.append(entry.name)
        with contextlib.suppress(OSError):
            if entry.is_symlink():
                links.add(entry.name)
    return subdirs, files, links


def _below_the_top(
    directory: str,
    names: set[str],
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
    user_hooks: Sequence[str],
) -> list[str]:
    """What is watched of a directory below the top of a project for
    git's and Claude's sake, as host_exec_fingerprint does of the top:
    the files to hash, the git configs hashed as those are. Of its
    repository as much as of the one at the top, see repository_files: a
    project can be a directory of clones, each with its submodules and
    the hooks of a hook manager, or of the user's own core.hooksPath
    (user_hooks)."""
    watched: list[str] = []
    if _named(names, CLAUDE_MARKS):
        watched += claude_files(
            directory,
            PROJECT_FILES,
            PROJECT_TREES,
            COMMAND_FILES,
            fingerprint,
            within,
            look,
        )
    if _named(names, _GIT):
        watched += repository_files(directory, fingerprint, within, look, user_hooks)
    return watched


@functools.cache
def _folded(names: frozenset[str]) -> frozenset[str]:
    return frozenset(name.casefold() for name in names)


def _named(names: Iterable[str], wanted: frozenset[str]) -> list[str]:
    """The names among those that are one of those wanted, whatever their
    case, in their own case and the order of their names: where files
    are told apart by case alone (Linux) another case is another file,
    and watching it too is no harm. Where they are not (macOS), a tool
    that looks for GNUmakefile is given GNUMAKEFILE, git takes .GIT for
    .git and Claude reads claude.md."""
    folded = _folded(wanted)
    return sorted(name for name in names if name.casefold() in folded)


def _ending(names: Iterable[str], endings: tuple[str, ...]) -> list[str]:
    """The names among those that end in one of the endings, whatever
    their case, see _named."""
    folded = tuple(ending.casefold() for ending in endings)
    return sorted(name for name in names if name.casefold().endswith(folded))


def _nested(directory: str, subdirs: Sequence[str], paths: Sequence[str]) -> list[str]:
    """Where in a directory the paths given are, each by its first part
    in any case among the directories in it (see _named): every one that
    is, a case where case tells names apart being another directory."""
    found: list[str] = []
    for path in paths:
        top, _, inner = path.partition("/")
        for name in _named(subdirs, frozenset((top,))):
            found.append(os.path.join(directory, name, inner))
    return found


def _build_files_in(
    directory: str,
    names: set[str],
    subdirs: list[str],
    fingerprint: dict[str, str],
    within: Sequence[str],
    look: Look,
) -> list[str]:
    """What is watched of one directory for its tools, whatever the case
    of the names (see _named): its build files, by their names and how
    they end, its files of dotenv and direnv (see is_environment_file),
    the trees that are all such files, and those of NESTED_TREES and
    NESTED_FILES. Through a link into a directory within, see
    tree_files. Of dotenv and direnv no directory: a virtualenv is often
    named .env, and none is hidden as their files are. With what Python
    runs as it starts of a directory it keeps packages in, see
    SITE_DIRS."""
    environment = filter(is_environment_file, names.difference(subdirs))
    site = _named([os.path.basename(directory)], SITE_DIRS)
    found = sorted(
        {
            *_named(names, BUILD_FILES),
            *_ending(names, BUILD_ENDINGS),
            *(_ending(names, SITE_ENDINGS) if site else ()),
            *environment,
        }
    )
    watched = [os.path.join(directory, name) for name in found]
    trees = [os.path.join(directory, name) for name in _named(subdirs, BUILD_TREES)]
    for tree in trees + _nested(directory, subdirs, NESTED_TREES):
        watched += tree_files(tree, within=within, look=look).into(fingerprint)
    return watched + _nested(directory, subdirs, NESTED_FILES)


def reaches_launcher(directories: Sequence[str]) -> bool:
    """Whether one of the directories a session is given holds the
    launcher's own checkout, or a part of it: by where each leads, a
    link to the checkout is the checkout."""
    return any(resolved_overlap(d, CHECKOUT_DIR) for d in directories)


def _modules_at_top(
    checkout: str, fingerprint: dict[str, str], look: Look
) -> list[str]:
    """What Python would take for a module or a package at the top of
    the launcher's checkout, besides the launcher's own: the launcher
    looks for its package there (see bin/claude-airlock), after
    everywhere else, so a module left there under a name the standard
    library has is not run. One under a name it does not have on the
    Python at hand is: readline is tried, and missing from some. So what
    could be one is watched, a file by how its name ends, a directory or
    a link to one by the file that makes it a package. No more entries
    are looked at than files of a tree are watched, the rest is said, and
    none once the work of the look is spent, which the look says."""
    listing = look.listing(checkout, MOST_TREE_FILES)
    if listing is None:
        return []
    if listing.more:
        fingerprint[f"{checkout}: more than {MOST_TREE_FILES} entries, the rest"] = (
            UNWATCHED
        )
    if listing.closed:
        fingerprint[closed_entry(checkout)] = UNWATCHED
    found = []
    for entry in listing.entries:
        if entry.name in LAUNCHER_TREES:
            continue
        try:
            directory = entry.is_dir()
        except OSError:
            # A link that leads round in a loop, or through what cannot
            # be looked into: watched as the link it is, which a session
            # can point elsewhere
            found.append(entry.path)
            continue
        if entry.name.endswith(MODULE_ENDINGS) and not directory:
            found.append(entry.path)
        elif directory:
            found += [
                path
                for name in PACKAGE_FILES
                if os.path.lexists(path := os.path.join(entry.path, name))
            ]
    return found


def _launcher_files(
    directories: Sequence[str], fingerprint: dict[str, str], look: Look
) -> list[str]:
    """The files of the launcher itself, when a session can write them:
    its checkout is the project, or in it, or mounted next to it. They
    decide how the next session is sandboxed, its mounts, what its
    filter lets through, the rules of the socket proxy, and run on the
    host with the next launch. And what Python would run in their place
    from the top of the checkout, see _modules_at_top. Not what Python
    compiled of them, which changes without a session's doing. Each tree
    bounded on its own, within the work of the look."""
    if not reaches_launcher(directories):
        return []
    compiled = os.sep + COMPILED + os.sep
    found = []
    for tree in LAUNCHER_TREES:
        files = tree_files(os.path.join(CHECKOUT_DIR, tree), look=look.apart())
        found += [path for path in files.into(fingerprint) if compiled not in path]
    return found + _modules_at_top(CHECKOUT_DIR, fingerprint, look)


def is_launcher_file(path: str) -> bool:
    """Whether a path of a fingerprint is of the launcher itself, see
    _launcher_files: in one of its trees, or what Python would take for
    a module or a package at the top of its checkout."""
    checkout = CHECKOUT_DIR
    if any(
        is_strictly_under(path, os.path.join(checkout, tree)) for tree in LAUNCHER_TREES
    ):
        return True
    above, name = os.path.split(path)
    if above == checkout:
        return name.endswith(MODULE_ENDINGS)
    return name in PACKAGE_FILES and os.path.dirname(above) == checkout
