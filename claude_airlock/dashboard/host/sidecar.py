"""The dashboard's containers as the launchers keep them, and the
--dashboard command. The standard library alone, as the launcher: what
runs in the containers is web/, on the packages of their image.

The dashboard runs in a container of its own, from an image of its own
(docker/dashboard/Dockerfile) built here from the checkout. It is started
by the first session of the machine, unless one runs, and removed with
the last, as the proxies the sessions share are (see proxy_use.py): a
launcher holds a lock on USE_FILE for as long as it wants it up, and what
is done to it is done by one launcher at a time (Lock.DASHBOARD). A
session starts it in the background, once it has lasted START_AFTER: the
first build of its image takes a minute or more, and the session is
neither held up nor failed for it, nor is one that is over at once made
to start it. It lets go of it last, once what it left behind is checked.
What went wrong then is in LOG, which --dashboard points to. --dashboard
holds it up as a session does, builds its image in the foreground when
it has to, and prints the address to open it at, until Ctrl-C, a kill or
a terminal that is gone. --dashboard --url prints the address and ends,
for the dashboard the sessions hold up. --dashboard --new-key makes the
key anew first, and the dashboard is started again with it. An address
holds a code of one use, never the key, see access.py. Where the user
reaches it from elsewhere, through a proxy of theirs in front of its port
(CLAUDE_AIRLOCK_DASHBOARD_URL), --dashboard prints an address there too,
and --url that one alone. With CLAUDE_AIRLOCK_DASHBOARD_TERMINAL that
address also lets the browser type into the sessions, by a key of its
own, and with CLAUDE_AIRLOCK_DASHBOARD_START start one, which --dashboard
does for it for as long as it holds the dashboard up (see starter.py).

  DASHBOARD         the dashboard, on DASHBOARD_WEB, where its port is
                    published on the host's loopback, and on
                    DASHBOARD_NET, where it reaches its proxy
  DASHBOARD_DOCKER  the Docker socket proxy it lists the containers of
                    the sessions through, which lets nothing else
                    through (docker/dashboard-socket-proxy.cfg), on
                    DASHBOARD_NET alone: an internal network, with no
                    way out

It reads the launcher's state directory, Claude Code's transcripts and
the launcher's config, read-only, each at the path the host has it at:
what the records say of a path is then where it is. Each of the three
is asked of the rule for what a session is given of the host, and left
out when that keeps it back (see Read). And the egress proxy's log,
read-only, in the proxy's group, which the log is readable to: what the
filtered sessions ask of the proxy shows as they run. With
CLAUDE_AIRLOCK_DASHBOARD_CODE it reads the code of the projects too, with
the files of secrets in it hidden (see code.py). The one thing of
the state directory it can do more with than read is two kinds of
sockets, where the user has turned them on: those the launchers show the
terminals of their sessions at, each of which takes what is typed for its
session, and nothing for tmux or the host (see remote/door.py), and that
of --dashboard, which takes the name of a project to start a session in,
and nothing else of it (see starter.py). Not what the state directory
holds that a session's secrets would be reached through: the sockets of
the SSH agent, of tmux and of gVisor's record (a read-only mount keeps
none from being connected to), the login of the sandbox, what is sent to
the model before the launcher takes it, and what the sessions remember.
Nor what the dashboard has no need of: what the launchers claim and hold
while they run, what their sidecars are started from, the checks of what
a session left behind, and what the egress filter asks. Each is covered by an empty directory, and each place of
the state directory says which it is, where State names it (see Seen of
state.py): one that said nothing would be given unseen.

It runs as the user, with no capability, on a root filesystem it cannot
write, within bounds of memory and processes, as the proxies do (see
SharedProxy). Every request to it needs the token, see access.py."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import os
import signal
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import IO

from ...docker import (
    DROP_CAPABILITIES,
    NO_NEW_PRIVILEGES,
    SIDECAR_SEPARATOR,
    Tmpfs,
    container_label,
    container_running,
    docker,
    docker_answer,
    docker_must,
    docker_ok,
    docker_refused,
    env_arg,
    errors_in,
    mount_arg,
)
from ...errors import Fatal
from ...events import flat
from ...files import lock_file, open_plain, private_dir, try_lock_file
from ...notice import UserLeft, said, warn, warnings_to
from ...projects import projects_dir
from ...sandbox.ending import END_SIGNALS
from ...sandbox.image import id_of
from ...sandbox.mounts.remembered import Remembered
from ...sandbox.mounts.withheld import Written, withheld
from ...sandbox.net.asked_hosts import asked_hosts_root
from ...sandbox.net.egress_proxy import (
    EGRESS_ACCESS_LOG,
    EGRESS_LOG_DIR,
    EGRESS_LOG_VOLUME,
    SQUID_GROUP,
)
from ...sandbox.net.networks import (
    DASHBOARD,
    NETWORK_SUFFIX,
    internal_reach,
    network_containers,
)
from ...sandbox.net.shared_proxy import PROXY_LOG, SIDECAR_CONFIG_LABEL, SharedProxy
from ...sandbox.net.socket_proxy import (
    CONNECTION_KILOBYTES,
    DOCKER_SOCK,
    PROXY_BASE_MEGABYTES,
    PROXY_IMAGE,
    PROXY_PORT,
    PROXY_PROBE,
    RULES_TEMPLATE,
    is_socket,
    socket_proxy_options,
)
from ...sandbox.session import SESSION_LABEL
from ...settings import DOCKERFILE_DIR, NAME, DashboardRuns, Host, Settings, variable
from ...state import Lock
from ..access import CODE_SECONDS, entry_url, made_code, made_token, token_mark
from .code import CODE_DIR, NO_CODE_MOUNTS, CodeMounts, code_mounts
from .starter import sessions_started

# The containers and the networks, see the module: the dashboard's own
# name is kept with those no session is given (see RESERVED_NAMES of
# networks.py)
DASHBOARD_DOCKER = DASHBOARD + SIDECAR_SEPARATOR + "docker"
DASHBOARD_NET = DASHBOARD + NETWORK_SUFFIX
DASHBOARD_WEB = DASHBOARD + SIDECAR_SEPARATOR + "web"
# The image, by a tag of what it is built from, and the label every one
# of them has, for those of an earlier checkout to be removed
IMAGE = "claude-airlock-dashboard"
IMAGE_LABEL = "claude-airlock.dashboard"
# How many images built before the current one are kept, the latest:
# that of the other checkout, where two take turns, see
# _drop_earlier_images
IMAGES_KEPT_BEFORE = 1
# What the image is built from: the Dockerfile and the lock of its
# packages, and the package (two up from here), by where each is in the
# context
IMAGE_DIR = Path(DOCKERFILE_DIR, "dashboard")
IMAGE_FILES = ("Dockerfile", "requirements.txt")
PACKAGE = Path(__file__).resolve().parents[2]
# What the dashboard is labelled with besides the hash of what it is
# started from (SIDECAR_CONFIG_LABEL, as a proxy is): the port of the host
# it is published at, which is not in the hash, it is the first free one,
# and another launcher may find it taken by the dashboard
PORT_LABEL = "claude-airlock.dashboard-port"
# The setting that says when the dashboard runs, see DashboardRuns
SETTING = variable("dashboard")
# The port the dashboard listens on in its container, and the first of
# those of the host's loopback it is published at, with how many after it
# are tried: none that IANA has assigned, none of the ranges a system
# takes the port of an outgoing connection from (Linux from 32768, macOS
# from 49152), none a common tool of development takes by default
PORT = 29480
PORTS_TRIED = 20
LOOPBACK = "127.0.0.1"
# The name the address to open is printed with, one under localhost (see
# UNDER_LOCALHOST of access.py): the browser keeps the dashboard's cookie
# for that name alone, where one of 127.0.0.1 goes to every port of it,
# and still takes the page for a secure one, which copying to the
# clipboard needs
ADDRESS_NAME = "airlock.localhost"
# Of the dashboard's container: the megabytes of memory it may use, which
# what it holds at the worst of each of its parts fits (see MEMORY of
# data/memory.py, and test_dashboard_memory.py, which holds it to that),
# and the most processes and threads, those of the docker CLI it runs
# among them
DASHBOARD_MEMORY = 2048
DASHBOARD_PIDS = 256
# The most files the dashboard's process holds open at once, soft as well
# as hard. Docker leaves a container the daemon's own, 1024 soft on Docker
# Engine 25 and later, which its connections (MOST_CONNECTIONS of
# factory.py), the stored views it keeps open (MOST_TRACES_KEPT of
# conversations.py), the transcripts and records a route reads and the
# docker CLI it runs share: a route that finds none left fails, or says
# less than there is
DASHBOARD_FILES = 4096
# Where the docker CLI keeps what it would write, the one place the
# dashboard writes to
SCRATCH = Tmpfs("/tmp", 16)  # noqa: S108, in the container
# The docker proxy holds as many connections as its rules let HAProxy
# (maxconn), sized as the sessions' is
PROXY_RULES = "dashboard-socket-proxy.cfg"
PROXY_CONNECTIONS = 32
DOCKER_PROXY_MEMORY = (
    PROXY_BASE_MEGABYTES + PROXY_CONNECTIONS * CONNECTION_KILOBYTES // 1024
)
# What docker restarts a dashboard that failed so many times at the most:
# one built from a checkout where the package does not run fails at once
RESTARTS = 5
# In the dashboard's directory of the state directory: the token, the key
# to the terminals of the sessions, the codes of one use an address is
# printed with (see made_code of access.py), the file a launcher holds a
# lock on while it wants the dashboard up, what the last starts and builds
# said, the empty directory that covers what the dashboard is not given,
# and the tag of the build that failed last
TOKEN_FILE = "token"  # noqa: S105, the name of a file
TERMINAL_KEY_FILE = "terminal-key"
CODES = "codes"
USE_FILE = "in-use"
LOG = "log"
EMPTY = "empty"
FAILED = "build-failed"
# The log is begun anew once it is past this, at the next start
LOG_LIMIT = 1024 * 1024
# How long a session leaves a build that failed before it tries again:
# --dashboard tries at once, and says why it fails
RETRY_SECONDS = 3600.0
# The seconds a session lasts before it starts the dashboard: a run that
# is over at once (claude -p in a script, a loop of them) neither builds
# its image nor starts it to remove it at once, its networks taken out
# of docker's pools meanwhile
START_AFTER = 10.0
# The seconds a launcher that lets go of the dashboard waits for whoever
# starts or removes it meanwhile, its own thread or another launcher, and
# between two tries: a start may have an image fetched first, which the
# end of a session does not wait out
LET_GO_SECONDS = 20.0
LET_GO_EVERY = 0.1
# Seconds --dashboard waits for the dashboard to answer once it is
# started, and between two tries
ANSWER_SECONDS = 30.0
ANSWER_EVERY = 0.5
# What a session's environment says of where it runs, the name of its
# container: a launcher started in one finds it there, and its Docker,
# where it has one, starts no container
IN_SANDBOX = "CLAUDE_AIRLOCK_SANDBOX"
# The options of --dashboard, see dashboard: the one that prints the
# address of the dashboard the sessions hold up and ends, and the one
# that makes the key anew first
URL = "--url"
NEW_KEY = "--new-key"


@dataclass(frozen=True)
class Chosen:
    """What the user chose for the dashboard: the address of the proxy they
    run in front of it, to reach it from other machines, empty for none,
    whether the terminals of the sessions are shown and typed into there,
    whether a session is started from there, and whether the code of the
    projects is shown."""

    url: str = ""
    terminal: bool = False
    start: bool = False
    code: bool = False

    @classmethod
    def of(cls, settings: Settings) -> Chosen:
        return cls(
            settings.dashboard_url,
            settings.dashboard_terminal,
            settings.dashboard_start,
            settings.dashboard_code,
        )


# The dashboard reached on this machine alone, and showing the records
RECORDS_ALONE = Chosen()


def _place(host: Host, name: str) -> str:
    """A file of the dashboard's directory of the state directory."""
    return os.path.join(private_dir(host.state.dashboard_dir), name)


def _plain_bytes(path: Path) -> bytes | None:
    """What a file of the checkout holds, none for what is no plain file
    there: a link, wherever it leads, a pipe, a directory, nothing."""
    opened = open_plain(path)
    if opened is None:
        return None
    with opened:
        return opened.read()


@dataclass(frozen=True)
class DashboardImage:
    """The image as it is built from the checkout now: each file of its
    context, by where it is there."""

    files: Mapping[str, bytes]

    @classmethod
    def of_checkout(cls) -> DashboardImage:
        """The files of the context: the Dockerfile and the lock, and the
        package, but for what Python compiled and hidden files. Not
        through a link, the Dockerfile and the lock neither: one in the
        checkout, which a session can write, could lead to a file of the
        user's for it to be built into the image. Each is opened as the
        plain file it has to be (see open_plain), not looked at and then
        read. Fatal without the Dockerfile or the lock."""
        files = {}
        for name in IMAGE_FILES:
            content = _plain_bytes(IMAGE_DIR / name)
            if content is None:
                raise Fatal(
                    f"the dashboard's image is built from {IMAGE_DIR / name}, which"
                    " is not there as a plain file"
                )
            files[name] = content
        for path in sorted(PACKAGE.rglob("*")):
            parts = path.relative_to(PACKAGE).parts
            if any(part == "__pycache__" or part.startswith(".") for part in parts):
                continue
            content = None if path.is_dir() else _plain_bytes(path)
            if content is not None:
                files[Path(PACKAGE.name, *parts).as_posix()] = content
        return cls(files)

    @property
    def tag(self) -> str:
        """The tag of the image, by a hash of every file and where it is."""
        digest = hashlib.sha256()
        for name, content in sorted(self.files.items()):
            for part in (name.encode(), content):
                digest.update(len(part).to_bytes(8, "big") + part)
        return f"{IMAGE}:{digest.hexdigest()[:16]}"

    def there(self) -> bool:
        """Whether docker has it, false when docker did not say."""
        return bool(id_of(self.tag))

    def build(self, out: IO[str], foreground: bool) -> bool:
        """Build it, what docker says going to out. In the foreground,
        Ctrl-C ends the build as it ends a build of the sandbox's image.
        Whether it was built."""
        with tempfile.TemporaryDirectory() as context:
            for name, content in self.files.items():
                path = Path(context, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                # Read by the image's user, whatever the umask made of it
                path.chmod(0o644)
            for directory in Path(context).rglob("*"):
                if directory.is_dir():
                    directory.chmod(0o755)
            done = docker(
                "build",
                f"--tag={self.tag}",
                f"--label={IMAGE_LABEL}={self.tag}",
                context,
                stdout=out,
                stderr=out,
                timeout=None,
                foreground=foreground,
            )
        return done.returncode == 0


def _covered(host: Host) -> list[str]:
    """What the dashboard is not given of the state directory, see the
    module: the directories State says it is kept from (see Seen of
    state.py), none named here. Each is made as the launcher makes it,
    for the empty directory to be mounted over it. Docker cannot make a
    place to mount on in what is mounted read-only, and one made later
    would not be covered."""
    # The one that is not the user's alone: the egress proxy gets into it
    # as a user of its own
    asked = asked_hosts_root(host)
    covered = host.state.covered()
    return [path if path == asked else private_dir(path) for path in covered]


@dataclass(frozen=True)
class Read:
    """What the dashboard reads of the host: the state directory, Claude
    Code's transcripts and the launcher's config, where the hidden names
    a trace flags are set (see traced_secrets of session_trace.py), each
    that is there. One that is not there yet is mounted once a dashboard
    is started after it is: it is in what the dashboard is started from.

    Each is asked of the one rule for what is mounted of the host (see
    withheld of sandbox/mounts/withheld.py), as a session's mounts are,
    with every directory a session was given to write: ~/.claude/projects
    kept as a link into one, on a synced disk, leads wherever a session
    left it leading, to ~/.ssh for one, which the dashboard would then be
    given, in a container that has a way out. One kept back is left out,
    and said, see kept_back."""

    places: tuple[str, ...]
    kept_back: tuple[str, ...] = ()

    @classmethod
    def of(cls, host: Host) -> Read:
        """Fatal when the state directory itself is kept back: there is
        nothing for a dashboard to show without it."""
        # There from here on, whoever asks first
        host.state.made()
        written = Written.of(before=Remembered.load(host).written)
        # Those three are never a session's to have, and are what this
        # container is for
        ours = (host.state.top, host.claude_dir, host.user_conf)
        places, kept_back = [], []
        for place in (host.state.top, str(projects_dir(host)), host.user_conf):
            if not os.path.isdir(place):
                continue
            refusal = withheld(place, host, written, but=ours)
            if refusal is None:
                places.append(place)
                continue
            said = f"the dashboard is not given {flat(place)}: {refusal.said}"
            if place == host.state.top:
                raise Fatal(said)
            kept_back.append(said)
        return cls(tuple(places), tuple(kept_back))


def _proxy_log(logged: bool) -> tuple[str, ...]:
    """What has the dashboard read the egress proxy's log, when its volume
    is there: the volume read-only, and the proxy's group, which the log
    is readable to and no more. Nothing of the dashboard's image is copied
    into it. Not when it is not, docker would make the volume, which the
    proxy would then be started with as the dashboard left it."""
    if not logged:
        return ()
    volume = f"type=volume,src={EGRESS_LOG_VOLUME},dst={EGRESS_LOG_DIR}"
    return (f"--mount={volume},readonly,volume-nocopy", f"--group-add={SQUID_GROUP}")


def _options(
    host: Host, proxied: bool, logged: bool, read: Sequence[str]
) -> tuple[str, ...]:
    """What the dashboard is started with but for its port: who it runs
    as, what it reads (see Read) and what covers what it is not given,
    the egress proxy's log when it is there, where the places of the
    host are said to be, and its proxy, when it has one."""
    empty = private_dir(_place(host, EMPTY))
    return (
        f"--user={os.getuid()}:{os.getgid()}",
        *(mount_arg(place, place, "ro,z") for place in read),
        *(mount_arg(empty, place, "ro,z") for place in _covered(host)),
        *_proxy_log(logged),
        SCRATCH.arg(),
        env_arg("HOME", host.home),
        env_arg("XDG_STATE_HOME", host.state_home),
        env_arg("XDG_CONFIG_HOME", host.config_home),
        env_arg("DOCKER_CONFIG", f"{SCRATCH.target}/docker"),
        *(
            [env_arg("DOCKER_HOST", f"tcp://{DASHBOARD_DOCKER}:{PROXY_PORT}")]
            if proxied
            else []
        ),
    )


def _bounds() -> tuple[str, ...]:
    """What confines the dashboard, as SharedProxy.bounds confines a
    proxy, and no core of it once it crashed, as of a session (see
    base_args of sandbox/session.py): it would hold the token and what
    it read of the transcripts, in a file of the host's collector."""
    memory = f"{DASHBOARD_MEMORY}m"
    return (
        DROP_CAPABILITIES,
        NO_NEW_PRIVILEGES,
        "--read-only",
        "--ulimit=core=0",
        f"--ulimit=nofile={DASHBOARD_FILES}:{DASHBOARD_FILES}",
        f"--memory={memory}",
        f"--memory-swap={memory}",
        f"--pids-limit={DASHBOARD_PIDS}",
        *PROXY_LOG,
    )


def _docker_proxy() -> SharedProxy:
    """The dashboard's socket proxy, as it is to be started now, its
    rules as they are on disk."""
    rules = Path(DOCKERFILE_DIR, PROXY_RULES).read_bytes()
    return SharedProxy(
        DASHBOARD_DOCKER,
        DASHBOARD_NET,
        PROXY_IMAGE,
        {RULES_TEMPLATE: rules},
        DOCKER_PROXY_MEMORY,
        PROXY_PROBE,
        options=socket_proxy_options(),
    )


def _make_network(name: str, *options: str) -> None:
    """Make a network of the dashboard's unless it is there. Fatal when
    docker does not make it."""
    if network_containers(name) is not None:
        return
    why = docker_refused("network", "create", *options, name)
    if why is not None and network_containers(name) is None:
        raise Fatal(f"the docker network {name} was not made: {why}")


def _token(host: Host, name: str = TOKEN_FILE, *, anew: bool = False) -> str:
    """The dashboard's token, or its key to the terminals, by the name of
    its file, made as needed, or anew when told, see made_token. Fatal, by
    the file's name, when it cannot be kept there."""
    path = _place(host, name)
    try:
        return made_token(path, anew=anew)
    except OSError as problem:
        why = problem.strerror or type(problem).__name__
        raise Fatal(f"the dashboard's key cannot be kept in {path}: {why}") from None


def _way_in(host: Host, site: str) -> str:
    """The address to open the dashboard at a site it answers at, with a
    new code of one use, see made_code. Fatal when the code cannot be
    written down."""
    try:
        code = made_code(private_dir(_place(host, CODES)))
    except OSError as problem:
        why = problem.strerror or type(problem).__name__
        kept = _place(host, CODES)
        raise Fatal(
            f"the dashboard's address cannot be made, no code is kept in {kept}: {why}"
        ) from None
    return entry_url(site, code)


def _free_port() -> int:
    """The first port of PORTS_TRIED from PORT that nothing listens on
    at the host's loopback. Fatal when none is free."""
    for port in range(PORT, PORT + PORTS_TRIED):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            # One that a dashboard just removed left waiting is free
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((LOOPBACK, port))
            except OSError:
                continue
            return port
    last = PORT + PORTS_TRIED - 1
    raise Fatal(f"no port is free for the dashboard on {LOOPBACK}, {PORT} to {last}")


@dataclass(frozen=True)
class Started:
    """What the dashboard is started from: its image, whether it has its
    proxy (none where the host has no Docker socket to give it), what it
    is started with but for its port, what it is told besides it, the
    mark of the token it reads as it starts, and the hash of those. The
    egress proxy's log is in it once its volume is there, which the
    first filtered session makes: a dashboard started before is started
    again by the next session, see current. So is one that read another
    token than the one kept now, which it would refuse: the mark tells
    one from another and gives none back, see token_mark."""

    image: DashboardImage
    proxied: bool
    options: tuple[str, ...]
    command: tuple[str, ...] = ()
    key: str = ""
    # What it is not given of what it reads, and why, see Read
    kept_back: tuple[str, ...] = ()
    # The code of the projects, where it shows it
    code: CodeMounts = NO_CODE_MOUNTS

    @classmethod
    def now(
        cls, host: Host, image: DashboardImage, chosen: Chosen = RECORDS_ALONE
    ) -> Started:
        """As it would be started now, told what the user chose for it,
        the token made first when there is none, and the key
        to the terminals where they are shown."""
        proxied = is_socket(DOCKER_SOCK)
        logged = docker_ok("volume", "inspect", EGRESS_LOG_VOLUME)
        command = (
            *([f"--url={chosen.url}"] if chosen.url else []),
            *(["--terminal"] if chosen.terminal else []),
            *(["--start"] if chosen.start else []),
            *([f"--code={CODE_DIR}"] if chosen.code else []),
            *([f"--proxy-log={EGRESS_ACCESS_LOG}"] if logged else []),
        )
        read = Read.of(host)
        code = code_mounts(host) if chosen.code else NO_CODE_MOUNTS
        options = (*_options(host, proxied, logged, read.places), *code.args)
        key = token_mark(_token(host))
        if chosen.terminal:
            key += token_mark(_token(host, TERMINAL_KEY_FILE))
        kept_back = (*read.kept_back, *code.kept_back)
        return cls(image, proxied, options, command, key, kept_back, code)

    @property
    def config(self) -> str:
        """The hash of what the dashboard is started from, see
        SIDECAR_CONFIG_LABEL."""
        digest = hashlib.sha256()
        parts = (self.image.tag, *_bounds(), *self.options, *self.command, self.key)
        for part in parts:
            data = part.encode()
            digest.update(len(data).to_bytes(8, "big") + data)
        return digest.hexdigest()[:16]

    def current(self) -> int | None:
        """The port of the host the dashboard is published at, when it
        runs as it would be started now."""
        if not container_running(DASHBOARD):
            return None
        if container_label(DASHBOARD, SIDECAR_CONFIG_LABEL) != self.config:
            return None
        port = container_label(DASHBOARD, PORT_LABEL)
        return int(port) if port.isdigit() else None


def _start(host: Host, started: Started, say: Callable[[str], None] = warn) -> int:
    """(Re)create the dashboard's networks and containers, see Started.
    What there is to say of it goes to say, see _brought_up. Returns the
    port of the host it is published at."""
    docker_ok("rm", "--force", DASHBOARD)
    _make_network(DASHBOARD_NET, *internal_reach().options)
    _make_network(DASHBOARD_WEB)
    if started.proxied:
        proxy = _docker_proxy()
        if not proxy.current():
            proxy.start(host, say)
    else:
        docker_ok("rm", "--force", DASHBOARD_DOCKER)
    port = _free_port()
    started.code.refuse_moved()
    docker_must(
        "run",
        "--detach",
        # The image built here or none: one removed since it was looked
        # for is not asked of a registry by its name
        "--pull=never",
        f"--name={DASHBOARD}",
        f"--network={DASHBOARD_WEB}",
        f"--publish={LOOPBACK}:{port}:{PORT}",
        f"--restart=on-failure:{RESTARTS}",
        f"--label={SIDECAR_CONFIG_LABEL}={started.config}",
        f"--label={PORT_LABEL}={port}",
        *_bounds(),
        *started.options,
        started.image.tag,
        f"--port={port}",
        *started.command,
    )
    docker_must("network", "connect", DASHBOARD_NET, DASHBOARD)
    return port


def _in_use(host: Host, own: str = "") -> bool:
    """Whether the dashboard is wanted: a launcher says so (see USE_FILE),
    or a session runs, which one that outlived its launcher does, but
    for the session of the name own. Taken to be when docker does not
    say."""
    if _held(host):
        return True
    said = docker_answer(
        "ps",
        f"--filter=label={SESSION_LABEL}",
        "--filter=status=running",
        "--format={{.Names}}",
    )
    return said is None or bool(set(said.split()) - {own})


def _held(host: Host) -> bool:
    """Whether a launcher holds the dashboard up, see USE_FILE."""
    alone = try_lock_file(_place(host, USE_FILE))
    if alone is None:
        return True
    os.close(alone)
    return False


def _brought_up(
    host: Host,
    image: DashboardImage,
    say: Callable[[str], None] = warn,
    *,
    chosen: Chosen = RECORDS_ALONE,
) -> int | None:
    """Start the dashboard from the image, unless it runs as it would be
    started now, or it is no longer wanted: what started the build may
    be over. What it is not given of what it reads is said, and a proxy of
    its that is slow to start: to the user of --dashboard, or in the log
    behind a session (say).
    Returns the port of the host it is published at, none when it is not
    wanted."""
    with host.state.locked(Lock.DASHBOARD):
        if not _in_use(host):
            return None
        started = Started.now(host, image, chosen)
        for kept_back in started.kept_back:
            say(kept_back)
        port = started.current()
        if port is not None:
            return port
        port = _start(host, started, say)
    _drop_earlier_images(image)
    return port


def _drop_earlier_images(image: DashboardImage) -> None:
    """Remove the images earlier checkouts built, but for the one made
    last of them, and for those in use: a second checkout of the
    launcher on the machine has an image of its own, and each would
    remove the other's, to build it again at its next start. Best
    effort, without force: what is left goes at a later start."""
    said = docker_answer(
        "images",
        f"--filter=label={IMAGE_LABEL}",
        "--format={{.CreatedAt}}\t{{.Repository}}:{{.Tag}}",
    )
    listed = (line.rpartition("\t")[::2] for line in (said or "").splitlines())
    # When each was made is written so that the later one sorts last
    earlier = sorted(
        (made, tag)
        for made, tag in listed
        if tag != image.tag and tag.startswith(f"{IMAGE}:")
    )
    for _, tag in earlier[:-IMAGES_KEPT_BEFORE]:
        docker_ok("image", "rm", tag)


def _have_image(
    host: Host, image: DashboardImage, out: IO[str], *, foreground: bool
) -> bool:
    """Build the image unless docker has it, one launcher at a time.
    Not in the background when a build of the same failed within
    RETRY_SECONDS: --dashboard says why. Whether docker has it."""
    if image.there():
        return True
    failed = _place(host, FAILED)

    def waiting() -> None:
        if foreground:
            said(sys.stderr, f"{NAME}: waiting for another launcher's build\n")

    with host.state.locked(Lock.DASHBOARD_IMAGE, waiting):
        if image.there():
            return True
        with contextlib.suppress(OSError):
            recent = time.time() - os.stat(failed).st_mtime < RETRY_SECONDS
            if not foreground and recent and Path(failed).read_text() == image.tag:
                return False
        if foreground:
            said(sys.stderr, f"{NAME}: building the dashboard's image {image.tag}\n")
        if image.build(out, foreground):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(failed)
            return True
        Path(failed).write_text(image.tag)
        return False


@contextmanager
def _log(host: Host) -> Iterator[IO[str]]:
    """The dashboard's log, to append what a start in the background said
    to, begun anew once past LOG_LIMIT."""
    path = _place(host, LOG)
    with contextlib.suppress(OSError):
        if os.stat(path).st_size > LOG_LIMIT:
            os.truncate(path, 0)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8", errors="replace") as log:
        log.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()}\n")
        log.flush()
        yield log


def _bring_up(host: Host, chosen: Chosen = RECORDS_ALONE) -> None:
    """Start the dashboard for a session, building its image as needed,
    told what the user chose for it, with what went wrong written to
    the log: on a thread of its own, it has no word to say on the session's
    terminal. Nor has docker, whose commands write their errors to the log
    too (an image it fetches first, a port taken meanwhile), one that does
    not end in its time among them."""
    try:
        with _log(host) as log, errors_in(log):
            try:
                image = DashboardImage.of_checkout()
                if _have_image(host, image, log, foreground=False):
                    # Written at once, ahead of what docker says after it
                    noted = partial(print, file=log, flush=True)
                    with warnings_to(noted):
                        _brought_up(host, image, noted, chosen=chosen)
            except Exception as problem:  # noqa: BLE001, kept for --dashboard
                log.write(f"the dashboard was not started: {problem}\n")
    except OSError:
        pass


def _there() -> bool:
    """Whether docker has anything of the dashboard's: a network of its
    own, which is made before its containers and removed after them.
    Taken to be when docker does not say."""
    said = docker_answer(
        "network", "ls", f"--filter=name={DASHBOARD}", "--format={{.Name}}"
    )
    return said is None or not {DASHBOARD_NET, DASHBOARD_WEB}.isdisjoint(said.split())


def let_go(host: Host, own: str = "") -> None:
    """Remove the dashboard, its proxy and its networks once nothing
    wants them, see _in_use. Of docker no more is asked than whether
    anything of it is there, where no launcher holds it and nothing is:
    every session asks as it ends, unless it runs with the dashboard
    always up (see DashboardRuns). Whoever starts or removes it
    meanwhile is waited for, LET_GO_SECONDS at the most and with a line
    that says so. Best effort: what is left is removed with the next
    session that ends."""
    held = host.state.locked_within(
        Lock.DASHBOARD, LET_GO_SECONDS, LET_GO_EVERY, _say_let_go_waits
    )
    try:
        with held as alone:
            if not alone or _held(host) or not _there() or _in_use(host, own):
                return
            for container in (DASHBOARD, DASHBOARD_DOCKER):
                docker_ok("rm", "--force", container)
            for network in (DASHBOARD_WEB, DASHBOARD_NET):
                docker_ok("network", "rm", network)
    except (OSError, Fatal):
        pass


def _say_let_go_waits() -> None:
    """Say what a launcher that lets go of the dashboard waits for, and
    for how long at the most. To nobody when the terminal is gone, the
    dashboard is let go of all the same."""
    with contextlib.suppress(UserLeft):
        warn(
            "waiting for the dashboard, which is being started or removed, to"
            f" let go of it: {LET_GO_SECONDS:.0f} seconds at the most, then it is"
            " left for the next session that ends"
        )


@contextmanager
def _wanted(host: Host, chosen: Chosen) -> Iterator[None]:
    """The dashboard wanted for as long as the block lasts (see USE_FILE),
    and started in the background, unless it runs, once the block has
    lasted START_AFTER. Nothing where the file cannot be held."""
    try:
        use = lock_file(_place(host, USE_FILE), shared=True)
    except OSError:
        yield
        return
    # Not waited for: what it does once the session is over is let go
    # of, and a build it started goes on for the next session
    start = threading.Timer(START_AFTER, _bring_up, (host, chosen))
    start.daemon = True
    start.start()
    try:
        yield
    finally:
        start.cancel()
        os.close(use)


@contextmanager
def dashboard_held(settings: Settings, host: Host, name: str) -> Iterator[None]:
    """For as long as the session of a name lasts, the dashboard up: as
    it is wanted, started in the background once the session has lasted
    a while, unless it runs, and removed once the session is over,
    unless something else wants it. With CLAUDE_AIRLOCK_DASHBOARD=0 the
    session neither wants nor starts it, and still removes one nothing
    wants as it ends: what a --dashboard that was killed left, its proxy
    with the Docker socket, is not left for good where the sessions run
    without it. With always it is left up as the session ends."""
    runs, chosen = settings.dashboard, Chosen.of(settings)
    try:
        with _wanted(host, chosen) if runs.started else contextlib.nullcontext():
            yield
    finally:
        if runs.let_go:
            let_go(host, name)


def _answers(port: int) -> bool:
    """Whether the dashboard answers its first page."""
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=2.0)
    try:
        connection.request("GET", "/", headers={"Host": f"{LOOPBACK}:{port}"})
        return connection.getresponse().status == 200
    except OSError:
        return False
    finally:
        connection.close()


def _answering(port: int) -> bool:
    """Wait for the dashboard to answer, ANSWER_SECONDS at the most."""
    deadline = time.monotonic() + ANSWER_SECONDS
    while not _answers(port):
        if time.monotonic() >= deadline:
            return False
        time.sleep(ANSWER_EVERY)
    return True


class _Told(BaseException):
    """What a signal of END_SIGNALS raises in --dashboard, see _Ending.
    Not an Exception, which what handles a failure would take."""


class _Ending:
    """--dashboard told to end by a kill or a terminal that is gone
    (END_SIGNALS): it ends as on Ctrl-C, and lets go of the dashboard.
    Ended on the spot it would leave the dashboard and its proxy, the
    host's Docker socket with it, until the next session ends. The first
    one alone, and none once it lets go: that is not cut short. Nor by
    Ctrl-C, which ends what --dashboard does once: pressed again as it
    lets go, it would leave the same, see interrupts_held of
    sandbox/ending.py for a session's end."""

    def __init__(self) -> None:
        # The signal that told it, none while none did
        self.signal: int | None = None
        self._letting_go = False
        # Whether a Ctrl-C ended what it did
        self._interrupted = False

    def told(self, number: int, _frame: object) -> None:
        """The handler of the signals."""
        if self.signal is None:
            self.signal = number
            if not self._letting_go:
                raise _Told

    def interrupted(self, _number: int, _frame: object) -> None:
        """The handler of Ctrl-C: the first ends what is being done, as
        it does unhandled, any after it is held."""
        if not self._interrupted and not self._letting_go:
            self._interrupted = True
            raise KeyboardInterrupt

    def letting_go(self, *, aloud: bool) -> None:
        """Nothing cuts it short from here on. Said aloud, for whoever
        pressed Ctrl-C not to press it again: the removals take a
        while. To nobody when the terminal is gone."""
        self._letting_go = True
        if aloud:
            with contextlib.suppress(UserLeft):
                said(sys.stderr, f"{NAME}: letting go of the dashboard\n")

    @contextmanager
    def handled(self) -> Iterator[None]:
        """The signals handled by told, and Ctrl-C by interrupted, for as
        long as the block lasts."""
        handlers = {
            **dict.fromkeys(END_SIGNALS, self.told),
            signal.SIGINT: self.interrupted,
        }
        previous = {
            number: signal.signal(number, handler)
            for number, handler in handlers.items()
        }
        try:
            yield
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)

    @property
    def status(self) -> int:
        """What --dashboard ends with: 0, or the way a shell reports the
        signal that ended it."""
        return 0 if self.signal is None else 128 + self.signal


def dashboard(settings: Settings, host: Host, args: list[str]) -> int:
    """--dashboard: hold the dashboard up, start it as needed, and print
    the address to open it at, until Ctrl-C, a kill or a terminal that
    is gone, then let go of it unless CLAUDE_AIRLOCK_DASHBOARD is always.
    With --url, print the address and end, for the dashboard a session
    holds up: none would hold it once this ends, unless the setting is
    always, which leaves it up whatever holds it. With --new-key,
    make its key anew first, and start it again with it: every browser
    that held the key before is locked out. Fatal in a sandbox, before
    anything is tried there."""
    if args not in ([], [URL], [NEW_KEY]):
        raise Fatal(f"usage: {NAME} --dashboard [{URL} | {NEW_KEY}]")
    if os.environ.get(IN_SANDBOX):
        raise Fatal(
            f"this runs in a sandbox, whose Docker starts no dashboard: run {NAME}"
            " --dashboard on the host"
        )
    runs = settings.dashboard
    if args == [URL] and runs.let_go and not _held(host):
        raise Fatal(
            f"no session runs with the dashboard to hold it up: {NAME}"
            " --dashboard does, until Ctrl-C"
        )
    ending = _Ending()
    try:
        with ending.handled():
            _shown(
                host, ending, settings, holding=args != [URL], anew=args == [NEW_KEY]
            )
    except _Told:
        pass
    return ending.status


def _new_key(host: Host) -> None:
    """Make the dashboard's key anew, and the one to the terminals, under
    the lock of what is done to the dashboard: one that runs is then
    started again, see Started, by whoever brings it up next."""
    with host.state.locked(Lock.DASHBOARD):
        for name in (TOKEN_FILE, TERMINAL_KEY_FILE):
            _token(host, name, anew=True)
    said(
        sys.stderr,
        f"{NAME}: the dashboard has a new key: a browser that held the one"
        " before is locked out until it opens a new address\n",
    )


def _shown(
    host: Host,
    ending: _Ending,
    settings: Settings,
    *,
    holding: bool,
    anew: bool = False,
) -> None:
    """Bring the dashboard up, its key made anew first when told, and
    print the address to open it at, then, holding, hold it up until
    Ctrl-C. Let go of it however that ends (see let_go), unless the
    setting leaves it up. Where the user reaches it from elsewhere too,
    holding prints an address for each, and otherwise the one from
    elsewhere alone, which opens on this machine as well."""
    runs, chosen = settings.dashboard, Chosen.of(settings)
    use = lock_file(_place(host, USE_FILE), shared=True)
    try:
        image = DashboardImage.of_checkout()
        if not _have_image(host, image, sys.stderr, foreground=True):
            raise Fatal("the dashboard's image was not built, docker says why above")
        if anew:
            _new_key(host)
        port = _brought_up(host, image, chosen=chosen)
        if port is None:
            raise Fatal("the dashboard was not started")
        if not _answering(port):
            raise Fatal(
                f"the dashboard does not answer on {LOOPBACK}:{port}, docker logs"
                f" {DASHBOARD} says why"
            )
        here = f"http://{ADDRESS_NAME}:{port}"
        if not holding:
            # Alone on the output, for a script to open
            said(sys.stdout, f"{_way_in(host, chosen.url or here)}\n")
            said(
                sys.stderr,
                f"{NAME}: the dashboard's address lets one browser in, once and"
                f" within {CODE_SECONDS:.0f} seconds. {_how_long(runs)}\n",
            )
            return
        there = ""
        if chosen.url:
            typed = ", to type into the sessions too" if chosen.terminal else ""
            if chosen.start:
                typed = ", to start sessions and type into them too"
            there = f"or elsewhere{typed}:\n  {_way_in(host, chosen.url)}\n"
        said(
            sys.stderr,
            f"{NAME}: the dashboard of every session on this machine, open in a"
            f" browser here:\n  {_way_in(host, here)}\n{there}"
            f"{'Each' if there else 'The'} address lets one browser in, once and"
            f" within {CODE_SECONDS:.0f} seconds, {NAME} --dashboard {URL} prints"
            f" another. {_how_long(runs, holding=True)}\n",
        )
        with sessions_started(settings, host), contextlib.suppress(KeyboardInterrupt):
            threading.Event().wait()
    finally:
        ending.letting_go(aloud=holding and runs.let_go)
        os.close(use)
        if runs.let_go:
            let_go(host)


def _how_long(runs: DashboardRuns, *, holding: bool = False) -> str:
    """What --dashboard says of how long the dashboard runs, holding it
    up or printing its address alone."""
    if not runs.let_go:
        return (
            f"It stays up after the last session, as {SETTING} is"
            f" {DashboardRuns.ALWAYS.value}."
        )
    if holding:
        return "It runs while this does and while a session does, Ctrl-C lets go of it."
    return (
        f"It runs while a session does, {NAME} --dashboard holds it up after the last."
    )
