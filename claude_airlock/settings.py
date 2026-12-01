"""What a session is configured from: the CLAUDE_AIRLOCK_* settings, the
user's config file, and where things are on the host."""

from __future__ import annotations

import dataclasses
import enum
import os
import re
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import Fatal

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
# has a directory of its own there, see session_state of sandbox/home.py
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
# What the launcher is called, and says its own word under
NAME = "claude-airlock"


class SocketAccess(enum.Enum):
    """What of the host's Docker daemon a session reaches, each by what
    CLAUDE_AIRLOCK_DOCKER_SOCKET says for it, see _socket_proxy_options of
    socket_proxy.py."""

    OFF = "0"
    # docker ps and docker logs
    LIMITED = "1"
    # Adds the real inspect, stats and top of a container
    FULL = "full"


@dataclass(frozen=True)
class Settings:
    """The value of every CLAUDE_AIRLOCK_* setting, a field for each of
    SETTINGS. The defaults here are the launcher's defaults, the one place
    to change them."""

    # None falls back to features.txt, then to every feature, "" selects none
    features: str | None = None
    net_filter: bool = False
    # Whether line mode asks about a host the filter does not allow, see
    # sandbox/asked_hosts.py. Nothing without the filter.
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
    rw_config: bool = False
    shared_history: bool = False
    shadow: tuple[str, ...] = ()
    # Paths that are read-only in every session that has them mounted
    protect: tuple[str, ...] = ()
    # Whether a session starts where a file to hide or protect is in a
    # directory that folds case, which a mount over the file does not
    # hold, see sandbox/folding.py
    case_folding: bool = False
    memory: str = "16g"
    pids: str = "512"
    # How many of the machine's CPUs a session can use at most, as docker
    # reads it (4, 1.5), "" for all of them
    cpus: str = ""
    cache: bool = True
    runtime: str = ""
    # Whether Claude Code asks before it uses a tool, as outside the sandbox
    ask: bool = False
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

    @property
    def user_conf(self) -> str:
        return os.path.join(self.config_home, NAME)

    @property
    def claude_dir(self) -> str:
        return os.path.join(self.home, ".claude")

    @property
    def keychain_file(self) -> str:
        # The login Keychain of macOS, where Claude Code keeps its login
        # there, see login.py
        return os.path.join(self.home, "Library", "Keychains", "login.keychain-db")

    @property
    def state_dir(self) -> str:
        # The launcher's own records. Never mounted into a session, which
        # could otherwise edit what is kept about it, but for
        # sandbox_claude_dir, history_dir, users_file, a session's own
        # directory of api_drop_dir and its socket in agent_sockets_dir,
        # see Placed.checked_args of sandbox/placed.py.
        return os.path.join(self.state_home, NAME)

    @property
    def sandbox_claude_dir(self) -> str:
        # The ~/.claude of the sandboxed sessions, see home.py. Mounted
        # into every session, with the named parts of the host's on top.
        return os.path.join(self.state_dir, "home")

    @property
    def users_file(self) -> str:
        # The passwd of a session whose user is not the image's, see
        # user_args of session.py, mounted into it read-only
        return os.path.join(self.state_dir, "passwd")

    @property
    def history_dir(self) -> str:
        # What the sessions of each project remember, see history.py.
        # Mounted into a session too, a project's own store into its
        # sessions.
        return os.path.join(self.state_dir, "history")

    @property
    def login_synced_file(self) -> str:
        # The login the host and the sandbox last had in common, see
        # login.py
        return os.path.join(self.state_dir, "login-synced")

    @property
    def transcript_copies_dir(self) -> str:
        # The launcher's copy of each transcript, see recorder.py
        return os.path.join(self.state_dir, "transcripts")

    @property
    def process_records_dir(self) -> str:
        # What ran in each session, see processes.py
        return os.path.join(self.state_dir, "processes")

    @property
    def gvisor_dir(self) -> str:
        # What gVisor is told to send what runs in a session to, and where
        # the launcher listens for it, see gvisor.py
        return os.path.join(self.state_dir, "gvisor")

    @property
    def pod_init_config(self) -> str:
        # The file a runtime of gVisor is registered to read as a sandbox
        # starts (--pod-init-config), see gvisor.py
        return os.path.join(self.gvisor_dir, "pod-init.json")

    @property
    def doors_file(self) -> str:
        # Each use of the SSH agent and of the Docker socket, see doors.py
        return os.path.join(self.state_dir, "door-use.jsonl")

    @property
    def remembered_file(self) -> str:
        # What earlier launches left that a session could have turned to
        # its use since, see remembered.py
        return os.path.join(self.state_dir, "remembered.json")

    @property
    def changes_file(self) -> str:
        # What chats found changed in what Claude Code says, see changes.py
        return os.path.join(self.state_dir, "claude-code-changes.jsonl")

    @property
    def starts_file(self) -> str:
        # How each session's sandbox was started, see started.py
        return os.path.join(self.state_dir, "session-starts.jsonl")

    @property
    def agent_sockets_dir(self) -> str:
        # Where the sessions' way to the SSH agent listens, see ssh_agent.py
        return os.path.join(self.state_dir, "agents")

    @property
    def destinations_file(self) -> str:
        # What each project is known to reach, see digest.py
        return os.path.join(self.state_dir, "destinations.json")

    @property
    def pending_checks_dir(self) -> str:
        # A session's starting point for the check of tamper.py
        return os.path.join(self.state_dir, "pending-checks")

    @property
    def names_dir(self) -> str:
        # The names the running launchers have claimed for their sessions,
        # see container_name in session.py
        return os.path.join(self.state_dir, "names")

    @property
    def net_sessions_file(self) -> str:
        # A line per session with a network record, see records.py
        return os.path.join(self.state_dir, "net-sessions.jsonl")

    @property
    def asked_hosts_dir(self) -> str:
        # What the egress filter asks the user about, and what they said,
        # see asked_hosts.py. Mounted into the egress proxy, never into a
        # session.
        return os.path.join(self.state_dir, "asked-hosts")

    @property
    def proxy_files_dir(self) -> str:
        # What of the checkout each shared proxy was started from, see
        # shared_proxy.py. Mounted into that proxy, never into a session.
        return os.path.join(self.state_dir, "proxy-files")

    @property
    def watcher_files_dir(self) -> str:
        # The copy of the checkout's watcher each sidecar that records the
        # processes of a session runs, see processes.py. Mounted into that
        # sidecar, never into a session.
        return os.path.join(self.state_dir, "watcher-files")

    @property
    def captures_dir(self) -> str:
        return os.path.join(self.state_dir, "captures")

    @property
    def api_drop_dir(self) -> str:
        # Where Claude Code leaves what it sends to the model and what
        # is answered, see api_log.py: a directory for each session,
        # mounted into that session alone and gone with it
        return os.path.join(self.state_dir, "api-drop")

    @property
    def api_bodies_dir(self) -> str:
        # What the launcher took out of there, never mounted into a
        # session
        return os.path.join(self.state_dir, "api-log")

    @property
    def api_calls_file(self) -> str:
        # A line per request to the model, see api_log.py
        return os.path.join(self.state_dir, "api-calls.jsonl")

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


def detect_host(env: Mapping[str, str]) -> Host:
    home = env.get("HOME") or str(Path.home())
    return Host(
        home=home,
        project_dir=_project_path(_logical_cwd()),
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
    # For a list of globs of file names: none holds a blank, see _items
    globs: bool = False
    # For a text, what it is read as, none for one it is not, and what it
    # is to be, said when it is not: a value docker does not read as it
    # was meant would lift a limit without a word, or fail a launch late
    reads: Callable[[str], str | None] | None = None
    wanted: str = ""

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
    Setting("FEATURES", Kind.NAME, "features to build in, space or comma separated"),
    Setting("NET_FILTER", Kind.SWITCH, "1 restricts egress to allowed-domains.txt"),
    Setting(
        "NET_ASK",
        Kind.SWITCH,
        "1 has line mode ask before the filter refuses a host",
    ),
    Setting("NET_LOG", Kind.SWITCH, "0 stops recording what a session connects to"),
    Setting("PROC_LOG", Kind.SWITCH, "0 stops recording the processes of a session"),
    Setting(
        "API_LOG",
        Kind.SWITCH,
        "1 keeps what Claude Code sends to the model, and the answers",
    ),
    Setting(
        "TELEMETRY", Kind.SWITCH, "1 lets Claude Code send usage and crash reports"
    ),
    Setting(
        "CONNECTORS", Kind.SWITCH, "1 loads the connectors of the claude.ai account"
    ),
    Setting("SSH_AGENT", Kind.SWITCH, "1 forwards the SSH agent"),
    Setting(
        "DOCKER_SOCKET",
        Kind.CHOICE,
        "1 allows docker ps and logs, full adds inspect",
        choices=tuple(access.value for access in SocketAccess),
        of=SocketAccess,
    ),
    Setting(
        "RW_CONFIG", Kind.SWITCH, "1 leaves the protected ~/.claude config writable"
    ),
    Setting(
        "SHARED_HISTORY",
        Kind.SWITCH,
        "1 lets a session see what Claude Code remembers of other projects",
    ),
    Setting(
        "SHADOW",
        Kind.MERGED,
        "extra file name globs to hide, colon separated",
        globs=True,
    ),
    Setting(
        "PROTECT",
        Kind.MERGED,
        "paths that are read-only wherever they are mounted, colon separated",
    ),
    Setting(
        "CASE_FOLDING",
        Kind.SWITCH,
        "1 starts a session where a file to hide or protect is in a directory"
        " that folds case, as macOS has them by default",
    ),
    Setting(
        "MEMORY",
        Kind.TEXT,
        "memory limit, 0 for none",
        reads=_memory_limit,
        wanted=f"a size as docker writes it (16g, 512m), {LEAST_MEMORY}m at least,"
        " or 0 for none",
    ),
    Setting(
        "PIDS",
        Kind.TEXT,
        "process limit, -1 for none",
        reads=_process_limit,
        wanted="a number of processes, or -1 for none",
    ),
    Setting(
        "CPUS",
        Kind.TEXT,
        "CPU limit, e.g. 4 or 1.5, all of them when not set",
        reads=_cpu_limit,
        wanted="a number of CPUs (4, 1.5), or 0 for all of them",
    ),
    Setting("CACHE", Kind.SWITCH, "0 keeps ~/.cache on a tmpfs, nothing persists"),
    Setting("RUNTIME", Kind.TEXT, "container runtime, e.g. runsc-hostnet for gVisor"),
    Setting("ASK", Kind.SWITCH, "1 has Claude Code ask before it uses a tool"),
    Setting(
        "MODEL",
        Kind.NAME,
        "model Claude Code starts with, empty for its own",
    ),
    Setting(
        "EFFORT",
        Kind.NAME,
        "effort Claude Code starts with, empty for its own",
    ),
    Setting("LINE_MODE", Kind.SWITCH, "0 runs Claude Code with its native UI"),
    Setting(
        "INJECTION_STOP",
        Kind.SWITCH,
        "1 stops a turn in line mode once it read what looks forged",
    ),
    Setting(
        "SHARED_DIR",
        Kind.NAME,
        "scratch directory shared between sessions, empty for none",
    ),
    Setting(
        "EXTRA_DIRS",
        Kind.LIST,
        "directories to mount next to the project, colon separated",
        config_file=False,
    ),
    Setting(
        "EXTRA_DIRS_RO",
        Kind.LIST,
        "the same, mounted read-only",
        config_file=False,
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
        if setting.kind in (Kind.TEXT, Kind.NAME) and default:
            says += f" (default {default})"
        if not setting.config_file:
            says += ", not taken from the config file"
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
    match a blank in a name has ? for it."""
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


def _text(setting: Setting, value: str) -> str:
    """A text as its setting reads it (see Setting.reads), as it is when
    it says nothing of how. Fatal for one it is not."""
    if setting.reads is None:
        return value
    taken = setting.reads(value)
    if taken is None:
        raise Fatal(f"{setting.variable} must be {setting.wanted}, got: {value}")
    return taken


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
    is none aborts, as it does in the config file."""
    file_values = _read_config_file(config_file)
    defaults = Settings()
    known = {setting.variable for setting in SETTINGS} | SESSION_SAID
    named = sorted(name for name in env if name.startswith(SETTING_PREFIX))
    unknown = [name for name in named if name not in known]
    if unknown:
        # As in the config file: CLAUDE_AIRLOCK_NETFILTER=1 would
        # otherwise start a session without its filter, and say nothing
        raise Fatal(f"not a known setting: {', '.join(unknown)}, see {NAME} --help")

    def read(setting: Setting) -> Any:
        key, kind = setting.variable, setting.kind
        in_file = file_values.get(key)
        default = getattr(defaults, setting.field)
        if kind is Kind.NAME:
            return env.get(key, default if in_file is None else in_file)
        if kind is Kind.LIST:
            return _items(setting, env.get(key, in_file or ""))
        if kind is Kind.MERGED:
            return _items(setting, f"{in_file or ''}:{env.get(key, '')}")
        if kind is Kind.SWITCH:
            default = "1" if default else "0"
        elif isinstance(default, enum.Enum):
            default = default.value
        value = env.get(key) or in_file or default
        if kind is Kind.TEXT:
            return _text(setting, value)
        # Not just ignored: "true" for a restriction would otherwise leave
        # it off without a word
        if value not in setting.choices:
            raise Fatal(f"{key} must be {' or '.join(setting.choices)}, got: {value}")
        if kind is Kind.SWITCH:
            return value == "1"
        return setting.of(value) if setting.of else value

    # Each as its kind gives it, which the fields of Settings are typed for
    values = {setting.field: read(setting) for setting in SETTINGS}
    return dataclasses.replace(defaults, **values)
