"""What a session is configured from: the CLAUDE_AIRLOCK_* settings, the
user's config file, and where things are on the host."""

from __future__ import annotations

import dataclasses
import enum
import math
import operator
import os
import re
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import Fatal
from .files import expand_home
from .state import State

# The checkout's docker directory, found from where this package
# really is, so bin/claude-airlock can be symlinked from anywhere
CHECKOUT_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
DOCKERFILE_DIR = os.path.join(CHECKOUT_DIR, "docker")

# What more than one module has to agree on: the home of the image's user,
# where a session finds its ~/.claude, and the port the egress proxy
# listens on
CONTAINER_HOME = "/home/sandbox"
CONTAINER_CLAUDE = f"{CONTAINER_HOME}/.claude"
# Where Claude Code keeps what is not in ~/.claude, its locks: a session
# has a directory of its own there, see session_state of sandbox/mounts/home.py
CONTAINER_STATE = f"{CONTAINER_HOME}/.local/state/claude"
EGRESS_PORT = 3128
# What Claude follows or runs of ~/.claude, on the host as in a session:
# its settings and its instructions, single files then whole directories.
# With them the prompts Claude Code runs by itself: the task list of /loop
# when a project has none (loop.md), and the scheduled ones its daemon
# runs, with the workers it starts (daemon.json). Its output styles, which
# are its instructions too, the workflows and routines it runs, and the
# mods it loads as plugins and reloads as they change (dev-mods). A
# session is given them read-only (home.py) and the check of tamper.py
# watches them, here so that the two cannot come apart.
CONFIG_FILES = ("settings.json", "CLAUDE.md", "loop.md", "daemon.json")
# Of those trees, the ones a project has too, under the same names in its
# .claude, which the check watches there as well (PROJECT_TREES of
# fingerprint.py): all of them but the mods, which are of ~/.claude alone
CLAUDE_TREES = (
    *("hooks", "commands", "skills", "agents", "rules"),
    *("output-styles", "workflows", "routines"),
)
CONFIG_TREES = (*CLAUDE_TREES, "dev-mods")

SETTING_PREFIX = "CLAUDE_AIRLOCK_"
# What a value of the config file ends with when a comment was written
# after it, as a shell would take one: a blank, then a #
_COMMENT_AFTER = re.compile(r"\s#")
# What a session is told of itself under that prefix: its container, the
# directories mounted next to the project, and the kernel it runs on when
# that is not the host's. Not settings, and not taken for a misspelled
# one where a launcher runs in a session.
SESSION_SANDBOX = SETTING_PREFIX + "SANDBOX"
SESSION_DIRS = SETTING_PREFIX + "DIRS"
SESSION_KERNEL = SETTING_PREFIX + "KERNEL"
SESSION_SAID = frozenset((SESSION_SANDBOX, SESSION_DIRS, SESSION_KERNEL))
# The variables that hold a login of Claude Code's, when it logs in with
# one: an API key, or a token of claude setup-token
API_KEY = "ANTHROPIC_API_KEY"
CLAUDE_LOGINS = frozenset((API_KEY, "CLAUDE_CODE_OAUTH_TOKEN"))
# What the launcher is called, and says its own word under
NAME = "claude-airlock"


class SocketAccess(enum.Enum):
    """What of the host's Docker daemon a session reaches, each by what
    CLAUDE_AIRLOCK_DOCKER_SOCKET says for it, see socket_proxy_options of
    socket_proxy.py."""

    OFF = "0"
    # docker ps and docker logs
    LIMITED = "1"
    # Adds the real inspect, stats and top of a container
    FULL = "full"


class AskedAbout(enum.Enum):
    """What the user is asked about before claude does it, each by what
    CLAUDE_AIRLOCK_ASK says for it, the less first. What claude has to ask
    the user itself, and what a rule or a hook of their own asks about, is
    asked whatever it is."""

    NOTHING = "0"
    # The removals Claude Code takes for dangerous (rm -rf *), which it
    # asks about even where it asks about no tool. In line mode alone
    # NOTHING lets them run, see Asker of chat/asking.py
    REMOVALS = "rm"
    # Every use of a tool, as outside the sandbox
    TOOLS = "1"


class ThinkingShown(enum.Enum):
    """What line mode shows of claude's thinking, each by what
    CLAUDE_AIRLOCK_THINKING and /thinking say for it, see
    chat/commands/thinking.py. The notes claude writes between its calls
    are shown whatever it is."""

    # Nothing but those notes
    NOTES = "0"
    # A summary of it, its latest sentences above the prompt for a while,
    # see chat/glimpse.py
    LIVE = "live"
    # A summary of it, written whole among the lines
    WHOLE = "1"


class DashboardRuns(enum.Enum):
    """When the dashboard runs, each by what CLAUDE_AIRLOCK_DASHBOARD says
    for it, see dashboard/host/sidecar.py. --dashboard starts it whatever it
    is, and a launcher that lets go of it as it ends removes it once
    nothing else holds it up."""

    # Never started by a session, let go of as each ends
    OFF = "0"
    # Started by the first session, let go of as each ends
    WITH_SESSIONS = "1"
    # Started by the first session, never let go of
    ALWAYS = "always"

    @property
    def started(self) -> bool:
        """Whether a session starts it."""
        return self is not DashboardRuns.OFF

    @property
    def let_go(self) -> bool:
        """Whether a launcher lets go of it as it ends."""
        return self is not DashboardRuns.ALWAYS


@dataclass(frozen=True)
class Settings:
    """The value of every CLAUDE_AIRLOCK_* setting, a field for each of
    SETTINGS. The defaults here are the launcher's defaults, the one place
    to change them."""

    # None falls back to features.txt, then to every feature, "" selects none
    features: str | None = None
    net_filter: bool = False
    # Whether line mode asks about a host the filter does not allow, see
    # sandbox/net/asked_hosts.py. Nothing without the filter.
    net_ask: bool = False
    net_log: bool = True
    proc_log: bool = True
    # Whether what Claude Code sends to the model, and what the model
    # answers, is kept, see recording/api_log.py. Off unless asked for:
    # it is everything a session read, again with every request
    api_log: bool = False
    telemetry: bool = False
    # Whether a session loads the connectors of the claude.ai account
    connectors: bool = False
    ssh_agent: bool = False
    docker_socket: SocketAccess = SocketAccess.OFF
    # The variables of the host's environment a session is passed when
    # they are set, see passed_secrets of sandbox/session.py: Claude
    # Code's API key, a login, and GH_TOKEN, how gh logs in there, its
    # config directory is a tmpfs
    pass_env: tuple[str, ...] = (API_KEY, "GH_TOKEN")
    rw_config: bool = False
    shared_history: bool = False
    shadow: tuple[str, ...] = ()
    # Paths that are read-only in every session that has them mounted
    protect: tuple[str, ...] = ()
    # Whether a session starts where a file to hide or protect is in a
    # directory that folds case, which a mount over the file does not
    # hold, see sandbox/mounts/folding.py
    case_folding: bool = False
    memory: str = "16g"
    pids: str = "512"
    # How many of the machine's CPUs a session can use at most, as docker
    # reads it (4, 1.5), "" for all of them
    cpus: str = ""
    cache: bool = True
    # How many days what a session left is kept: its capture, the record
    # of its processes and the lines noted of it, see
    # recording/old_records.py, its requests to the model, see
    # recording/api_log.py, and the launcher's copy of its transcript once
    # the transcript is gone, see old_copies.py of recording/transcripts.
    # As long as Claude Code keeps a transcript by default (its
    # cleanupPeriodDays): a session can remove its own, and its trace is
    # then the copy, with all else it left
    keep_days: int = 30
    runtime: str = ""
    # What the user is asked about before claude does it
    ask: AskedAbout = AskedAbout.NOTHING
    # The model and the effort claude is started with, "" for those of
    # Claude Code, see model_args of sandbox/session.py
    model: str = "opus"
    effort: str = "high"
    # Whether a session runs in line mode (chat/), not behind Claude
    # Code's own
    line_mode: bool = True
    # Whether line mode stops a turn for what claude was given to read,
    # see chat/guard.py. Off unless asked for: a sign can be a false
    # positive, the session is in a sandbox already, and what is flagged
    # is flagged and recorded either way
    injection_stop: bool = False
    # What line mode shows of claude's thinking from the start, besides
    # the notes it writes between its calls: live where it can be
    thinking: ThinkingShown = ThinkingShown.LIVE
    # Whether a session runs in a tmux of its own on the host, for
    # --attach to reach it from another terminal, see tmux.py
    tmux: bool = False
    # Whether a session starts the dashboard of every session, unless one
    # runs, and whether it is removed with the last of them
    dashboard: DashboardRuns = DashboardRuns.WITH_SESSIONS
    # The address the dashboard is reached at from other machines, that of
    # a proxy the user runs in front of it (tailscale serve), "" for none
    dashboard_url: str = ""
    # Whether the dashboard shows the terminal of a session in tmux and
    # types into it, at that address alone, see remote/door.py
    dashboard_terminal: bool = False
    # Whether --dashboard starts a session when the dashboard asks for one
    # there, see dashboard/host/starter.py
    dashboard_start: bool = False
    # Whether the dashboard is given the code of the projects to show, see
    # dashboard/host/code.py
    dashboard_code: bool = False
    # None is ~/claude-shared when it exists, "" no shared directory
    shared_dir: str | None = None
    extra_dirs: tuple[str, ...] = ()
    extra_dirs_ro: tuple[str, ...] = ()


@dataclass(frozen=True)
class Host:
    """The places on the host a session is built from."""

    home: str
    project_dir: str
    config_home: str  # XDG_CONFIG_HOME, ~/.config by default
    state_home: str  # XDG_STATE_HOME, ~/.local/state by default
    # Where the egress proxy's log is read as a file, its volume mounted
    # there: in the dashboard's container. None on the host, where it is
    # read through the proxy's container, see egress_log.py
    egress_log: str | None = None

    @property
    def user_conf(self) -> str:
        return os.path.join(self.config_home, NAME)

    @property
    def config_file(self) -> str:
        # The user's defaults for the settings, see load_settings
        return os.path.join(self.user_conf, "config")

    @property
    def claude_dir(self) -> str:
        return os.path.join(self.home, ".claude")

    @property
    def keychain_file(self) -> str:
        # The login Keychain of macOS, where Claude Code keeps its login
        # there, see login.py
        return os.path.join(self.home, "Library", "Keychains", "login.keychain-db")

    @property
    def state(self) -> State:
        # The launcher's own records, see state.py. Never mounted into a
        # session, which could otherwise edit what is kept about it, but
        # for its sandbox_claude_dir, history_dir, users_file, a session's
        # own directory of api_drop_dir and its socket in
        # agent_sockets_dir, see Placed.checked_args of
        # sandbox/mounts/placed.py.
        return State(os.path.join(self.state_home, NAME), self.project_dir)

    @property
    def feature_dirs(self) -> list[str]:
        # Searched in order, so a user feature overrides a bundled one of
        # the same name
        return [
            os.path.join(self.user_conf, "features"),
            os.path.join(DOCKERFILE_DIR, "features"),
        ]


def _logical_cwd() -> str:
    """The working directory as the shell shows it, symlinks unresolved, so
    the project is mounted at the path the user and their editor refer to.
    Fatal for one that is gone."""
    try:
        cwd = os.getcwd()
    except FileNotFoundError:
        raise Fatal(
            "the working directory was removed, start from one that is there"
        ) from None
    pwd = os.environ.get("PWD", "")
    try:
        if os.path.isabs(pwd) and os.path.samefile(pwd, cwd):
            return os.path.normpath(pwd)
    except OSError:
        pass
    return cwd


def _project_path(path: str) -> str:
    """The path of a project, Fatal for one that is no UTF-8: the launcher
    names its records by the path as text, and docker and Claude Code
    take it as such."""
    try:
        path.encode()
    except UnicodeEncodeError:
        # Its bytes, as they are: those that are no UTF-8 by their number
        shown = os.fsencode(path).decode(errors="backslashreplace")
        raise Fatal(
            f"the path of the project is not UTF-8, rename it: {shown}"
        ) from None
    return path


def _base_dir(env: Mapping[str, str], name: str, default: str) -> str:
    """A base directory of the XDG spec as the environment sets it, the
    default when it is not set or not absolute: the spec has a relative
    one ignored. Taken as it is, it would lead from the working directory,
    the project, which a session can write: the config file of the next
    launch, or the launcher's records."""
    said = env.get(name, "")
    return said if os.path.isabs(said) else default


def _named_project(named: str, home: str) -> str:
    """The path of a project that is named (--detach=DIR), as it is
    written, whatever is there by now: where a session could have put a
    link in its place, it is asked of the links on its way as any project
    is, see refuse_withheld_dirs. Fatal for one not written whole: the
    launcher runs again in tmux, given the same, from the project."""
    path = expand_home(named, home)
    if not os.path.isabs(path):
        raise Fatal(f"name the project by its whole path, or from ~, got: {named}")
    return os.path.normpath(path)


def detect_host(env: Mapping[str, str], named: str = "") -> Host:
    """The host as an environment has it, its project the one named, or
    the working directory when none is."""
    home = env.get("HOME") or str(Path.home())
    return Host(
        home=home,
        project_dir=_project_path(
            _named_project(named, home) if named else _logical_cwd()
        ),
        config_home=_base_dir(env, "XDG_CONFIG_HOME", os.path.join(home, ".config")),
        state_home=_base_dir(
            env, "XDG_STATE_HOME", os.path.join(home, ".local", "state")
        ),
    )


# A memory limit as docker reads it: a number, and what it counts in
_MEMORY = re.compile(r"(\d+(?:\.\d+)?) ?([kmgtp]?)i?b?", re.IGNORECASE)
_MEGABYTES = {"": 2**-20, "k": 2**-10, "m": 1, "g": 2**10, "t": 2**20, "p": 2**30}
# The least memory docker gives a container a limit of, in megabytes
LEAST_MEMORY = 6
# What docker takes for no limit, of memory and of processes, as the
# limits are read (see SETTINGS)
NO_MEMORY_LIMIT = "0"
NO_PROCESS_LIMIT = "-1"
_COUNT = re.compile(r"-1|\d+")
_CPUS = re.compile(r"\d+(?:\.\d+)?")
# The most days what a session left is kept for, a hundred years: what is
# kept that long is kept for good
MOST_DAYS = 36500


def memory_megabytes(limit: str) -> float | None:
    """A memory limit in megabytes, none for one that cannot be read."""
    said = _MEMORY.fullmatch(limit.strip())
    if said is None:
        return None
    return float(said.group(1)) * _MEGABYTES[said.group(2).lower()]


def _memory_limit(value: str) -> str | None:
    """A memory limit as docker takes it, NO_MEMORY_LIMIT for none (0 in
    any unit, which docker takes so), none for what is not one."""
    megabytes = memory_megabytes(value)
    if megabytes is None or 0 < megabytes < LEAST_MEMORY:
        return None
    return value.strip() if megabytes else NO_MEMORY_LIMIT


def _process_limit(value: str) -> str | None:
    """A process limit as docker takes it, NO_PROCESS_LIMIT for none (0
    too, which docker takes so), none for what is not one."""
    value = value.strip()
    if _COUNT.fullmatch(value) is None:
        return None
    count = int(value)
    return str(count) if count > 0 else NO_PROCESS_LIMIT


def _cpu_limit(value: str) -> str | None:
    """A CPU limit as docker takes it, empty for all of them (0 too,
    which docker takes so), none for what is not one."""
    value = value.strip()
    if not value:
        return ""
    if _CPUS.fullmatch(value) is None:
        return None
    return value if float(value) else ""


def _days(value: str) -> int | None:
    """A number of days, from 1 to MOST_DAYS, none for what is not one:
    no fewer, what a session left, and the copy of a transcript it
    removed, would go at the next launch, before it was looked at."""
    value = value.strip()
    # In ASCII digits, int takes those of every script
    if not value.isascii() or not value.isdigit():
        return None
    try:
        days = int(value)
    except ValueError:
        # More digits than int reads from a text
        return None
    return days if 1 <= days <= MOST_DAYS else None


# What a site is reached at: its scheme, its name and its port, with no
# more after them than the slash a browser shows
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SITE = re.compile(rf"(https?://(?:{_LABEL}\.)*{_LABEL}(?::[0-9]{{1,5}})?)/?")


def _site(value: str) -> str | None:
    """The address of a site in small letters and without a slash at its
    end, none for what is not one."""
    said = _SITE.fullmatch(value.strip().lower())
    return said.group(1) if said else None


@dataclass(frozen=True)
class Loosens:
    """When a value of a setting takes back what another restricts or
    keeps, given the two, and what is then said of the first against the
    second. By default also where the config file does not set it, against
    its default: for what no user needs to have set to rely on."""

    when: Callable[[str, str], bool]
    says: str = "restricts this session less than"
    by_default: bool = False


def _ranked(strictness: Callable[[str], float]) -> Loosens:
    """Whether a value restricts a session less than another, by how much
    each does, the more the higher."""
    return Loosens(lambda said, kept: strictness(said) < strictness(kept))


def _names_more(said: str, kept: str) -> bool:
    """Whether a list of what a session is given names what another does
    not."""
    return bool({item for item in said.split(":") if item} - set(kept.split(":")))


def _strict_on(value: str) -> float:
    """How much a switch restricts a session that does when it is on,
    for _ranked."""
    return float(value == "1")


def _strict_off(value: str) -> float:
    """The same of a switch that restricts a session when it is off."""
    return float(value != "1")


def _strict_socket(value: str) -> float:
    """The same of what a session reaches of the Docker daemon: the
    less the more, in the order of SocketAccess."""
    return -float([access.value for access in SocketAccess].index(value))


def _strict_ask(value: str) -> float:
    """The same of what the user is asked about: the more the more, in
    the order of AskedAbout."""
    return float([asked.value for asked in AskedAbout].index(value))


def _strict_memory(value: str) -> float:
    """The same of a memory limit: the lower the more, none the least."""
    megabytes = memory_megabytes(value)
    return -megabytes if megabytes else -math.inf


def _fewer_days(said: str, kept: str) -> bool:
    """Whether a number of days is lower than another, as _days reads
    them."""
    return int(said) < int(kept)


def _strict_count(value: str) -> float:
    """The same of a limit that is a number, of processes or of CPUs:
    the lower the more, and none the least, as each is written for it
    (0, -1, nothing)."""
    count = float(value.strip() or 0)
    return -count if count > 0 else -math.inf


@dataclass(frozen=True)
class Names:
    """Names of variables of an environment, whole or by how they begin,
    but for some, in any case: a tool takes some in either (http_proxy,
    HTTP_PROXY)."""

    whole: frozenset[str]
    prefixes: tuple[str, ...]
    but: frozenset[str] = frozenset()

    def __contains__(self, name: str) -> bool:
        said = name.upper()
        if said in self.but:
            return False
        return said in self.whole or said.startswith(self.prefixes)


# What of a session's environment is the sandbox's own, which no variable
# of the host's is passed in the place of (CLAUDE_AIRLOCK_PASS_ENV), each
# group by where it is set or read. test/test_settings.py holds it to what
# a session is given and to what the image's parts set.
SANDBOX_ENV = Names(
    whole=frozenset(
        (
            # What the launcher sets for the session's settings, its doors
            # and its records: sandbox/session.py, sandbox/net,
            # recording/ssh_agent.py and recording/api_log.py
            *("HOME", "TERM", "INSIDE_EMACS", "DO_NOT_TRACK"),
            *("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"),
            "ENABLE_CLAUDEAI_MCP_SERVERS",
            # What the image's parts set with ENV, docker/*.Dockerfile:
            # where its tools are and keep their caches, and the reports
            # of those it keeps from being sent
            *("PATH", "SHELL", "GOPATH", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH"),
            *("UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_PYTHON_INSTALL_DIR"),
            *("UV_PYTHON_BIN_DIR", "NPM_CONFIG_CACHE", "QT_QPA_PLATFORM"),
            *("NPM_CONFIG_FUND", "NPM_CONFIG_UPDATE_NOTIFIER"),
            *("PIP_DISABLE_PIP_VERSION_CHECK", "GH_NO_UPDATE_NOTIFIER"),
            *("GH_TELEMETRY", "NEXT_TELEMETRY_DISABLED", "NUXT_TELEMETRY_DISABLED"),
            *("ASTRO_TELEMETRY_DISABLED", "GATSBY_TELEMETRY_DISABLED"),
            *("STORYBOOK_DISABLE_TELEMETRY", "TURBO_TELEMETRY_DISABLED"),
            *("NG_CLI_ANALYTICS", "SCARF_ANALYTICS", "HF_HUB_DISABLE_TELEMETRY"),
            "CHECKPOINT_DISABLE",
            # What Claude Code reads that has none of its prefixes
            *("NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "API_TIMEOUT_MS"),
            *("MAX_THINKING_TOKENS", "MAX_MCP_OUTPUT_TOKENS", "USE_BUILTIN_RIPGREP"),
        )
    ),
    prefixes=(
        # Claude Code's own: how it runs, where it sends the conversation
        # and what it reports
        *("CLAUDE_", "ANTHROPIC_", "OTEL_", "DISABLE_", "BASH_", "MCP_"),
        # What git, ssh, docker and the loader of programs go by, which
        # the launcher sets some of for its doors
        *("GIT_", "SSH_", "DOCKER_", "LD_"),
    ),
    # Claude Code's logins, the user's own, which send nothing elsewhere
    but=CLAUDE_LOGINS,
)
# What a variable is named, as a shell takes it
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _passable(name: str) -> str | None:
    """The name of a variable of the host's environment that a session can
    be passed, none for one it cannot: what names no variable, and what
    is the sandbox's own (SANDBOX_ENV)."""
    if _VARIABLE.fullmatch(name) is None or name in SANDBOX_ENV:
        return None
    return name


class Kind(enum.Enum):
    """How a setting is read, see load_settings."""

    # On with 1, off with 0
    SWITCH = enum.auto()
    # One of the values it names
    CHOICE = enum.auto()
    # Anything, taken as it is
    TEXT = enum.auto()
    # Anything, and set but empty says none: not the same as not set
    NAME = enum.auto()
    # Several, colon separated
    LIST = enum.auto()
    # Several, those of the config file and of the environment together
    MERGED = enum.auto()


@dataclass(frozen=True)
class Setting:
    """One CLAUDE_AIRLOCK_* setting: its name without the prefix, how it is
    read and what --help says of it. Its value is the field of Settings
    of the same name in lower case, its default is the one there."""

    name: str
    kind: Kind
    says: str
    choices: tuple[str, ...] = ("0", "1")
    # For a choice, what its values are read as: one of these, by value
    of: type[enum.Enum] | None = None
    # What to mount next to a project is a per-project choice, not a
    # default for every session: not taken from the config file
    config_file: bool = True
    # What gives a way into what the user alone sees is not taken from the
    # environment, which a .env a session wrote can set: from the config
    # file alone
    environment: bool = True
    # For a list of globs of file names: none holds a blank, see _items
    globs: bool = False
    # For a text, what it is read as, and for a list, what each item is
    # checked by, none for one it is not, and what it is to be, said when
    # it is not: a value docker does not read as it was meant would lift
    # a limit without a word, or fail a launch late
    reads: Callable[[str], object | None] | None = None
    wanted: str = ""
    # When a value of it takes back what another restricts or keeps, None
    # for a setting that does neither: what the environment loosens is
    # said, see loosened. No default, for a setting added here to say
    # which it is
    loosens: Loosens | None = dataclasses.field(kw_only=True)

    @property
    def variable(self) -> str:
        return SETTING_PREFIX + self.name

    @property
    def field(self) -> str:
        return self.name.lower()


# Every setting, the one list of them: load_settings reads these, the
# config file takes these and --help names these. The README has a
# row for each and docker/CLAUDE-airlock.md tells a session of those
# it can run into, test/test_settings.py holds both to this list.
SETTINGS = (
    Setting(
        "FEATURES",
        Kind.NAME,
        "features to build in, space or comma separated",
        loosens=None,
    ),
    Setting(
        "NET_FILTER",
        Kind.SWITCH,
        "1 restricts egress to allowed-domains.txt",
        loosens=_ranked(_strict_on),
    ),
    Setting(
        "NET_ASK",
        Kind.SWITCH,
        "1 has line mode ask before the filter refuses a host",
        loosens=None,
    ),
    Setting(
        "NET_LOG",
        Kind.SWITCH,
        "0 stops recording what a session connects to",
        loosens=_ranked(_strict_on),
    ),
    Setting(
        "PROC_LOG",
        Kind.SWITCH,
        "0 stops recording the processes of a session",
        loosens=_ranked(_strict_on),
    ),
    Setting(
        "API_LOG",
        Kind.SWITCH,
        "1 keeps what Claude Code sends to the model, and the answers",
        loosens=_ranked(_strict_on),
    ),
    Setting(
        "TELEMETRY",
        Kind.SWITCH,
        "1 lets Claude Code send usage and crash reports",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "CONNECTORS",
        Kind.SWITCH,
        "1 loads the connectors of the claude.ai account",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "SSH_AGENT",
        Kind.SWITCH,
        "1 forwards the SSH agent",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "DOCKER_SOCKET",
        Kind.CHOICE,
        "1 allows docker ps and logs, full adds inspect",
        choices=tuple(access.value for access in SocketAccess),
        of=SocketAccess,
        loosens=_ranked(_strict_socket),
    ),
    Setting(
        "PASS_ENV",
        Kind.LIST,
        "variables of the host's environment a session is passed when they"
        " are set, colon separated",
        reads=_passable,
        wanted="names of variables of your own, not of the sandbox or of Claude Code",
        loosens=Loosens(_names_more, by_default=True),
    ),
    Setting(
        "RW_CONFIG",
        Kind.SWITCH,
        "1 leaves the protected ~/.claude config writable",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "SHARED_HISTORY",
        Kind.SWITCH,
        "1 lets a session see what Claude Code remembers of other projects",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "SHADOW",
        Kind.MERGED,
        "extra file name globs to hide, colon separated",
        globs=True,
        loosens=None,
    ),
    Setting(
        "PROTECT",
        Kind.MERGED,
        "paths that are read-only wherever they are mounted, colon separated",
        loosens=None,
    ),
    Setting(
        "CASE_FOLDING",
        Kind.SWITCH,
        "1 starts a session where a file to hide or protect is in a directory"
        " that folds case, as macOS has them by default",
        loosens=_ranked(_strict_off),
    ),
    Setting(
        "MEMORY",
        Kind.TEXT,
        "memory limit, 0 for none",
        reads=_memory_limit,
        wanted=f"a size as docker writes it (16g, 512m), {LEAST_MEMORY}m at least,"
        " or 0 for none",
        loosens=_ranked(_strict_memory),
    ),
    Setting(
        "PIDS",
        Kind.TEXT,
        "process limit, -1 for none",
        reads=_process_limit,
        wanted="a number of processes, or -1 for none",
        loosens=_ranked(_strict_count),
    ),
    Setting(
        "CPUS",
        Kind.TEXT,
        "CPU limit, e.g. 4 or 1.5, all of them when not set",
        reads=_cpu_limit,
        wanted="a number of CPUs (4, 1.5), or 0 for all of them",
        loosens=_ranked(_strict_count),
    ),
    Setting(
        "CACHE",
        Kind.SWITCH,
        "0 keeps ~/.cache on a tmpfs, nothing persists",
        loosens=None,
    ),
    Setting(
        "KEEP_DAYS",
        Kind.TEXT,
        "days what a session left is kept, a copy of a transcript from when"
        " the transcript is gone",
        reads=_days,
        wanted=f"a number of days, from 1 to {MOST_DAYS}",
        # The records of every project past them go at the launch, for good
        loosens=Loosens(
            _fewer_days,
            "removes what sessions left sooner than",
            by_default=True,
        ),
    ),
    Setting(
        "RUNTIME",
        Kind.TEXT,
        "container runtime, e.g. runsc-hostnet for gVisor",
        # Which of two isolates a session better is not known by their
        # names: any other than the one of the file is said
        loosens=Loosens(operator.ne, "runs this session otherwise than"),
    ),
    Setting(
        "ASK",
        Kind.CHOICE,
        "1 has Claude Code ask before it uses a tool, rm only before a removal"
        " it takes for dangerous",
        choices=tuple(asked.value for asked in AskedAbout),
        of=AskedAbout,
        loosens=_ranked(_strict_ask),
    ),
    Setting(
        "MODEL",
        Kind.NAME,
        "model Claude Code starts with, empty for its own",
        loosens=None,
    ),
    Setting(
        "EFFORT",
        Kind.NAME,
        "effort Claude Code starts with, empty for its own",
        loosens=None,
    ),
    Setting(
        "LINE_MODE", Kind.SWITCH, "0 runs Claude Code with its native UI", loosens=None
    ),
    Setting(
        "INJECTION_STOP",
        Kind.SWITCH,
        "1 stops a turn in line mode once it read what looks forged",
        loosens=_ranked(_strict_on),
    ),
    Setting(
        "THINKING",
        Kind.CHOICE,
        "0 shows claude's progress notes alone in line mode, 1 its thinking whole",
        choices=tuple(shown.value for shown in ThinkingShown),
        of=ThinkingShown,
        loosens=None,
    ),
    Setting(
        "TMUX",
        Kind.SWITCH,
        "1 runs a session in tmux, for --attach to reach it from another terminal",
        loosens=None,
    ),
    Setting(
        "DASHBOARD",
        Kind.CHOICE,
        "0 keeps the sessions from starting the dashboard, --dashboard still does,"
        " always leaves it up after the last session",
        choices=tuple(runs.value for runs in DashboardRuns),
        of=DashboardRuns,
        loosens=None,
    ),
    Setting(
        "DASHBOARD_URL",
        Kind.TEXT,
        "address other machines reach the dashboard at, of tailscale serve or"
        " another proxy in front of it",
        reads=_site,
        wanted="an address with nothing after its name and port"
        " (https://machine.tailnet.ts.net)",
        # The codes that let a browser in are printed for it, and the
        # dashboard answers to its name
        environment=False,
        loosens=None,
    ),
    Setting(
        "DASHBOARD_TERMINAL",
        Kind.SWITCH,
        "1 has the dashboard show the terminal of a session in tmux and type into"
        " it, at the address of DASHBOARD_URL",
        # Whoever types there is the user to the session
        environment=False,
        loosens=None,
    ),
    Setting(
        "DASHBOARD_START",
        Kind.SWITCH,
        "1 has --dashboard start the sessions the dashboard asks for, with"
        " DASHBOARD_TERMINAL",
        # Whoever may type there may start sessions too, in every project
        environment=False,
        loosens=None,
    ),
    Setting(
        "DASHBOARD_CODE",
        Kind.SWITCH,
        "1 has the dashboard show the code of the projects, read-only",
        # The code of every project, not of the one whose environment
        # would say so
        environment=False,
        loosens=None,
    ),
    Setting(
        "SHARED_DIR",
        Kind.NAME,
        "scratch directory shared between sessions, empty for none",
        loosens=None,
    ),
    Setting(
        "EXTRA_DIRS",
        Kind.LIST,
        "directories to mount next to the project, colon separated",
        config_file=False,
        loosens=None,
    ),
    Setting(
        "EXTRA_DIRS_RO",
        Kind.LIST,
        "the same, mounted read-only",
        config_file=False,
        loosens=None,
    ),
)
# The settings a config file may hold, without their prefix
CONFIG_FILE_SETTINGS = frozenset(
    setting.name for setting in SETTINGS if setting.config_file
)
_VARIABLES = {setting.field: setting.variable for setting in SETTINGS}


def variable(field: str) -> str:
    """The variable of the setting a field of Settings holds, as a session
    is told it. Raises KeyError for a field that is no setting's."""
    return _VARIABLES[field]


def settings_help() -> str:
    """The part of --help about the settings: each with what it does and
    the default of a limit, then how to set one for every session."""
    defaults = Settings()
    width = max(len(setting.variable) for setting in SETTINGS) + 2
    lines = ["Environment, all optional:"]
    for setting in SETTINGS:
        says = setting.says
        default = getattr(defaults, setting.field)
        if setting.kind is Kind.LIST:
            default = ":".join(default)
        if setting.kind in (Kind.TEXT, Kind.NAME, Kind.LIST) and default:
            says += f" (default {default})"
        if not setting.config_file:
            says += ", not taken from the config file"
        if not setting.environment:
            says += ", taken from the config file alone"
        lines += textwrap.wrap(
            says,
            width=78,
            initial_indent=f"  {setting.variable:<{width}}",
            subsequent_indent=" " * (width + 2),
        )
    merged = " and ".join(s.name for s in SETTINGS if s.kind is Kind.MERGED)
    lines += [
        "",
        "To override a default for every session, put NAME=value lines in",
        "~/.config/claude-airlock/config, the environment still wins. Of",
        f"{merged} the lists of both count.",
    ]
    return "\n".join(lines)


def _quoted(value: str) -> bool:
    """Whether a value is in quotes, as a shell would take them off."""
    return len(value) > 1 and value[0] == value[-1] and value[0] in "\"'"


def _items(setting: Setting, said: str) -> tuple[str, ...]:
    """The items of a list, colon separated, each once and in order. Fatal
    for one written as a shell would take it, in quotes or with blanks
    around it, wherever it was set, and for a blank in a glob of names
    (see Setting.globs): taken as it is, it would name nothing, and what
    it was to hide would be left open without a word. A glob that is to
    match a blank in a name has ? for it. And for one that what checks
    the items of the list refuses, see Setting.reads."""
    found = [item for item in said.split(":") if item]
    for item in found:
        if _quoted(item) or item != item.strip():
            raise Fatal(
                f"{setting.variable}: each of its items is taken as it is written,"
                f" without quotes and without blanks around it: {item}"
            )
        if setting.globs and any(character.isspace() for character in item):
            raise Fatal(
                f"{setting.variable}: the globs are separated by colons, a blank"
                f" in a name is matched by ?: {item}"
            )
        if setting.reads is not None and setting.reads(item) is None:
            raise Fatal(f"{setting.variable} must be {setting.wanted}, got: {item}")
    return tuple(dict.fromkeys(found))


def _read_config_file(path: str) -> dict[str, str]:
    """Defaults for the CLAUDE_AIRLOCK_* settings from the user's config
    file: one NAME=value per line, # comments, the value taken literally
    (no quotes, no variable expansion, a leading ~ is for the settings
    that take a path to expand). A line that is not a known setting
    aborts, and so does a name given twice: a typo must not silently
    leave a restriction off, nor a later line undo an earlier one. So
    does a value in quotes or with blanks around it, written as a shell
    would take it: taken as it is, it names nothing, and what it was to
    hide or protect would be left open without a word. And so does a
    value with a comment after it, for the same reason: a comment is a
    line of its own. So does a file that cannot be read, which would say
    nothing.
    Deliberately not read from the project, the session can write there
    and could switch its own sandboxing off for the next run."""
    values: dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return values
    except (OSError, UnicodeDecodeError) as err:
        raise Fatal(f"{path}: cannot be read: {err}") from err
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, value = line.partition("=")
        known = (
            name.startswith(SETTING_PREFIX)
            and name[len(SETTING_PREFIX) :] in CONFIG_FILE_SETTINGS
        )
        if not separator or not known:
            raise Fatal(f"{path}: not a known setting: {line}")
        if name in values:
            raise Fatal(f"{path}: set twice: {name}")
        if _quoted(value) or value != value.strip():
            raise Fatal(
                f"{path}: a value is taken as it is written, without quotes"
                f" and without blanks around it: {line}"
            )
        if _COMMENT_AFTER.search(value):
            raise Fatal(
                f"{path}: a value is taken as it is written, to the end of its"
                f" line: a comment goes on a line of its own: {line}"
            )
        values[name] = value
    return values


def _text(setting: Setting, value: str) -> object:
    """A text as its setting reads it (see Setting.reads), as it is when
    it says nothing of how. Fatal for one it is not."""
    if setting.reads is None:
        return value
    taken = setting.reads(value)
    if taken is None:
        raise Fatal(f"{setting.variable} must be {setting.wanted}, got: {value}")
    return taken


def _said(setting: Setting, values: Mapping[str, str]) -> str | None:
    """What an environment or the config file says of a setting, None where
    that is nothing: also for one that is set but empty, unless it is a
    list or a name, of which that says none."""
    value = values.get(setting.variable)
    says_none = setting.kind in (Kind.LIST, Kind.NAME)
    return value if value or says_none else None


def _taken(setting: Setting, value: str) -> Any:
    """A value as its setting takes it, see Kind. Fatal for one it does
    not."""
    if setting.kind is Kind.NAME:
        return value
    if setting.kind in (Kind.LIST, Kind.MERGED):
        return _items(setting, value)
    if setting.kind is Kind.TEXT:
        return _text(setting, value)
    # Not just ignored: "true" for a restriction would otherwise leave
    # it off without a word
    if value not in setting.choices:
        wanted = " or ".join(setting.choices)
        raise Fatal(f"{setting.variable} must be {wanted}, got: {value}")
    if setting.kind is Kind.SWITCH:
        return value == "1"
    return setting.of(value) if setting.of else value


def load_settings(env: Mapping[str, str], config_file: str) -> Settings:
    """Settings from the environment, then the config file, then the
    defaults, each read as its kind says (see Kind). A list or a name in
    the environment wins also when set but empty, which says none (no
    features, no shared directory, Claude Code's own model and effort).
    A switch, a choice or a text that is set but empty says nothing, and
    the config file is asked next: an
    empty variable must not switch off a restriction the file switched on.
    What is hidden and what is protected are the lists of both, for the
    same reason: what one hides or protects, the other does not take
    back. A name of the environment that starts as a setting does and
    is none aborts, as it does in the config file. So does a value of the
    file its setting does not take, also where the environment wins: it
    is as wrong at the next launch, and what the environment loosens is
    told against it, see loosened. And so does a setting the environment
    is not to say, see Setting.environment, the terminal of the dashboard
    without an address of HTTPS to show it at, and the sessions it starts
    without their terminal."""
    file_values = _read_config_file(config_file)
    defaults = Settings()
    known = {setting.variable for setting in SETTINGS} | SESSION_SAID
    named = sorted(name for name in env if name.startswith(SETTING_PREFIX))
    unknown = [name for name in named if name not in known]
    if unknown:
        # As in the config file: CLAUDE_AIRLOCK_NETFILTER=1 would
        # otherwise start a session without its filter, and say nothing
        raise Fatal(f"not a known setting: {', '.join(unknown)}, see {NAME} --help")
    for setting in SETTINGS:
        if not setting.environment and _said(setting, env) is not None:
            raise Fatal(
                f"{setting.variable} is taken from {config_file} alone, unset it in"
                " the environment"
            )

    def read(setting: Setting) -> Any:
        said, in_file = _said(setting, env), _said(setting, file_values)
        if setting.kind is Kind.MERGED:
            return _taken(setting, f"{in_file or ''}:{said or ''}")
        default = getattr(defaults, setting.field)
        try:
            kept = default if in_file is None else _taken(setting, in_file)
        except Fatal as problem:
            # The environment may say another of the same setting
            raise Fatal(f"{config_file}: {problem}") from None
        return kept if said is None else _taken(setting, said)

    # Each as its kind gives it, which the fields of Settings are typed for
    values = {setting.field: read(setting) for setting in SETTINGS}
    settings = dataclasses.replace(defaults, **values)
    if settings.dashboard_terminal and not settings.dashboard_url.startswith("https:"):
        # Over HTTP the key to type with would go to anything else that
        # answers under the same name
        raise Fatal(
            f"{config_file}: {variable('dashboard_terminal')}=1 needs an https"
            f" address in {variable('dashboard_url')}"
        )
    if settings.dashboard_start and not settings.dashboard_terminal:
        # Asked for with the key to the terminals, and shown in one
        raise Fatal(
            f"{config_file}: {variable('dashboard_start')}=1 needs"
            f" {variable('dashboard_terminal')}=1"
        )
    return settings


def _default_said(setting: Setting) -> str:
    """The default of a setting as the config file would say it."""
    default = getattr(Settings(), setting.field)
    if isinstance(default, bool):
        return str(int(default))
    if isinstance(default, enum.Enum):
        return str(default.value)
    return ":".join(default) if isinstance(default, tuple) else str(default)


def loosened(env: Mapping[str, str], config_file: str) -> list[str]:
    """What is said of each setting the environment loosens against the
    user's config file, a line each, none where it loosens none: a
    restriction the file sets, the filter on, the SSH agent off or a
    limit, which a variable of the environment switches off or widens, a
    list of what a session is given, which it names more of, the days the
    records are kept, which it shortens, and another runtime (see
    Setting.loosens). Some also where the file does not set them, against
    their default (see Loosens): what a list names is passed from the
    host, its secrets, and records removed are gone. The environment
    wins, see load_settings, and it is not always the user's own word: a
    tool that loads the .env of a project into a terminal sets what that
    file says, and a session writes that file. Of values load_settings has
    read: one it refuses never gets here."""
    file_values = _read_config_file(config_file)
    lines = []
    for setting in SETTINGS:
        loosens = setting.loosens
        if loosens is None:
            continue
        said, kept = _said(setting, env), _said(setting, file_values)
        of = f"of {config_file}"
        if kept is None and loosens.by_default:
            kept, of = _default_said(setting), "by default"
        if said and kept is not None and loosens.when(said, kept):
            lines.append(
                f"{setting.variable}={said} of the environment {loosens.says}"
                f" {setting.variable}={kept} {of}, and wins: unset it if it is"
                " not yours"
            )
    return lines


def tightened(env: Mapping[str, str], config_file: str) -> dict[str, str]:
    """What the environment holds a session to that the user's config
    file does not, or its default where the file says nothing: each such
    variable with its value. A restriction it sets, the filter on or a
    lower limit, a shorter list of what a session is given, and what it
    hides and protects besides the file, which add up. The other way
    round from loosened: what is said there is not here, a list that
    names both more and less than another among it. Of values
    load_settings has read, as there."""
    file_values = _read_config_file(config_file)
    found = {}
    for setting in SETTINGS:
        said, in_file = _said(setting, env), _said(setting, file_values)
        if said is None:
            continue
        if setting.kind is Kind.MERGED:
            found[setting.variable] = said
        loosens = setting.loosens
        if loosens is None:
            continue
        kept = _default_said(setting) if in_file is None else in_file
        told = in_file is not None or loosens.by_default
        if loosens.when(kept, said) and not (told and loosens.when(said, kept)):
            found[setting.variable] = said
    return found


def moved(env: Mapping[str, str], host: Host) -> list[str]:
    """What is said of each of the launcher's own directories that the
    environment moves away from the one of the home where the user's
    are, a line each, none where it moves none: XDG_CONFIG_HOME, of the
    config file, and XDG_STATE_HOME, of the records. As loosened, for a
    .env a session wrote and a terminal loaded: a config elsewhere, or
    none, restricts the session as it says, and records elsewhere know
    nothing of what earlier sessions were given or of what their checks
    left to name. Not for one of the user's own that holds them, the
    home's then holds none."""
    lines = []
    for variable, used, base, what in (
        (
            "XDG_CONFIG_HOME",
            host.user_conf,
            os.path.join(host.home, ".config"),
            "read its config from",
        ),
        (
            "XDG_STATE_HOME",
            host.state.top,
            os.path.join(host.home, ".local", "state"),
            "keep its records in",
        ),
    ):
        yours = os.path.join(base, NAME)
        if os.path.isdir(yours) and os.path.realpath(used) != os.path.realpath(yours):
            lines.append(
                f"{variable}={env.get(variable, '')} of the environment has the"
                f" launcher {what} {used}, not {yours}: unset it if it is not"
                " yours"
            )
    return lines
