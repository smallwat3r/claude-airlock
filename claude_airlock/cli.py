"""The command line: the launcher's own options, then one session from
start to finish."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple

from . import __version__
from .action import Action
from .chat import CHAT_ARGS, Chosen, Handover, Sandbox, chat
from .chat.terminal.resizing import kept_from_threads
from .dashboard.host.maker_start import views_made
from .dashboard.host.sidecar import dashboard, dashboard_held
from .docker import RunArg, container_gone, docker_ok
from .errors import Fatal
from .events import flat
from .notice import UserLeft, warn
from .recording.api_log import api_logged
from .recording.net.address import session_address_recorded
from .recording.net.capture import CaptureSidecar, session_captured
from .recording.net.egress_log import net_log
from .recording.old_records import let_go_of_old_records
from .recording.proc.gvisor import session_monitored
from .recording.proc.host_health import collect_left_behind, health_recorded
from .recording.proc.processes import Watcher, processes_recorded
from .recording.proc.secrets import session_secrets
from .recording.socket_watch import socket_proxy_watched
from .recording.ssh_agent import (
    refuse_unreachable_agent,
    say_without_agent,
    ssh_agent_door,
)
from .recording.started import Start, note_end, note_start
from .recording.transcripts.copier import transcripts_copied
from .remote.door import terminal_door
from .report.digest import digest_budget, report_session
from .report.follow import follow
from .report.trace import trace
from .report.unlisted import continued_args, new_session_id, note_unlisted
from .sandbox.check.build_files import reaches_launcher
from .sandbox.check.tamper import Checked, PendingCheck
from .sandbox.claude_args import (
    has_a_conversation,
    makes_a_session,
    remote_control,
    resumed_args,
    says_session,
)
from .sandbox.ending import Ending, ending_passed_on, interrupts_held
from .sandbox.image import (
    PLUGIN_DIR,
    Image,
    build_image,
    prepare_image,
    prune_images,
    rebuild_image,
)
from .sandbox.limits import limits_watched, say_unlimited
from .sandbox.login import login_shared
from .sandbox.mounts.extra_dirs import (
    ExtraDir,
    add_extra_dir,
    claude_written,
    configured_extra_dirs,
    extra_dir_args,
    mounted_dirs,
    protect_args,
    protect_env_args,
    protected_dirs,
    read_only_paths,
    refuse_withheld_dirs,
    writable_dirs,
)
from .sandbox.mounts.folding import refuse_case_folding
from .sandbox.mounts.hidden import Hidden, hidden_files
from .sandbox.mounts.history import history_args
from .sandbox.mounts.home import (
    MOUNTED_FILES,
    MOUNTED_TREES,
    prepare_home,
    protect_config_args,
)
from .sandbox.mounts.placed import Placed
from .sandbox.mounts.remembered import Remembered, hidden_in, remember, say_hidden_again
from .sandbox.mounts.withheld import HostMounts, OwnFiles, Written, refuse_unsafe_dir
from .sandbox.net.asked_hosts import hosts_asked
from .sandbox.net.egress_proxy import start_egress_proxy
from .sandbox.net.network import network_args, session_network
from .sandbox.net.networks import Reach
from .sandbox.net.proxy_use import sidecars_locked
from .sandbox.net.socket_proxy import (
    say_without_socket,
    socket_decided,
    socket_proxy_args,
)
from .sandbox.plugins import enabled_plugins
from .sandbox.runtime import Runtime, say_runtime_notes, session_runtime
from .sandbox.session import (
    Through,
    base_args,
    container_name,
    model_args,
    mount_git_config,
    mount_imports,
    mount_own_statusline,
    noted_model_hosts,
    passed_secrets,
    permission_args,
    remove_session_container,
    run_session,
    session_args,
)
from .settings import (
    CHECKOUT_DIR,
    NAME,
    Host,
    Settings,
    detect_host,
    load_settings,
    loosened,
    moved,
    settings_help,
    tightened,
)
from .state import Lock
from .tmux import (
    DETACH,
    attach,
    detached_already,
    held_name,
    held_until_read,
    refuse_detached,
    run_in_tmux,
    start_detached,
    window_command,
)


class ParsedArgs(NamedTuple):
    """The command line taken apart: what to do, the arguments left for
    claude, the directories asked for with --add-dir and --add-dir-ro,
    each with whether it is read-only, whether /resume is not to offer
    the session (--unlisted), whether it is started in a tmux and left
    there (--detach), and the project it is started in, as it was named
    (--detach=DIR), empty for the working directory."""

    action: Action
    claude_args: list[str]
    added: list[tuple[str, bool]]
    unlisted: bool
    detached: bool
    project: str


# The launcher's own options that say what to do
ACTIONS = {action.option: action for action in Action if action is not Action.RUN}


# What ends the launcher's own options: all that follows is claude's, or
# bash's after --shell
OPTIONS_END = "--"
# What keeps a session off /resume and --continue, see unlisted.py
UNLISTED = "--unlisted"


def _parse_args(argv: list[str]) -> ParsedArgs:
    """Take the launcher's own options out of argv. Only up to where
    they end: what follows -- is for claude, or for bash, as it is
    written, an option of the launcher's name too. One thing to do at a
    time: a second one is refused, not left to be the one that counts
    without a word. But after --shell, where what reads as one is for
    bash or the script it runs: only the directories to mount are the
    launcher's there. --unlisted is no thing to do but how a new session
    of claude is run, with --line-mode or without, and --detach how any
    session is started, see _refuse_how."""
    action = Action.RUN
    asked = ""
    claude_args: list[str] = []
    added: list[tuple[str, bool]] = []
    # Each with what it is given after an equals sign, none without one
    how: dict[str, str | None] = {}
    args = iter(argv)
    for arg in args:
        option, has_value, value = arg.partition("=")
        if arg == OPTIONS_END:
            claude_args += args
        elif (arg == "-h" or arg in ACTIONS) and action is not Action.SHELL:
            if asked:
                raise Fatal(f"{arg} cannot be given with {asked}, one at a time")
            action, asked = ACTIONS.get(arg, Action.HELP), arg
        elif option in ("--add-dir", "--add-dir-ro"):
            if not has_value:
                following = next(args, None)
                if following is None:
                    raise Fatal(f"{option} requires a path")
                value = following
            added.append((value, option == "--add-dir-ro"))
        elif (arg == UNLISTED or option == DETACH) and action is not Action.SHELL:
            how[option] = value if has_value else None
        else:
            claude_args.append(arg)
    if action is not Action.HELP:
        _refuse_how(how, action, asked, claude_args)
    return ParsedArgs(
        action,
        claude_args,
        added,
        unlisted=UNLISTED in how,
        detached=DETACH in how,
        project=how.get(DETACH) or "",
    )


def _refuse_how(
    how: Mapping[str, str | None], action: Action, asked: str, claude_args: list[str]
) -> None:
    """Fatal for an option that says how a session is run, where none is
    that it is for."""
    if UNLISTED in how:
        _refuse_unlisted(action, asked, claude_args)
    if DETACH in how:
        refuse_detached(action, claude_args)
    if how.get(DETACH) == "":
        raise Fatal(f"{DETACH}= requires a path")


def _refuse_unlisted(action: Action, asked: str, claude_args: list[str]) -> None:
    """Fatal for --unlisted where no new session of claude is started:
    with another thing to do (asked), with one of claude's commands, or
    with an option that says which session to run. The id claude is given
    is that of a new one, see Plan.unlisted_id."""
    if action not in (Action.RUN, Action.LINE_MODE):
        raise Fatal(f"{UNLISTED} is for a session of claude, not with {asked}")
    if says_session(claude_args) or not makes_a_session(claude_args):
        raise Fatal(
            f"{UNLISTED} starts a new session of claude, not with one of its"
            " commands nor with an option that says which session to run"
            " (--resume, --continue, --session-id)"
        )


def _main(argv: list[str], usage: str, open_doors: contextlib.ExitStack) -> int:
    """Run the launcher on its arguments, see cli. What it opens for as
    long as it lasts goes on open_doors. Its exit status."""
    action, claude_args, added, unlisted, detached, named = _parse_args(argv)
    if action is Action.HELP:
        # Ahead of the settings: a config file that is refused is one of
        # the things the text is asked about. Its first line names the
        # launcher, with its version
        name, _, rest = usage.strip().partition(" - ")
        said = f"{name} {__version__} - {rest}" if rest else usage.strip()
        print(said + "\n\n" + settings_help())
        return 0
    env = os.environ
    host = _entered(named) if named else detect_host(env)
    remembered = Remembered.load(host)
    # Nothing of the launcher's own that a session can write, or could at
    # an earlier launch, is read or run: as early as that is known, by what
    # is remembered, and again once the directories of this launch are, see
    # OwnFiles. Ahead of whatever is done with what it says, and of the
    # first program it runs.
    own = OwnFiles(
        host, (*MOUNTED_TREES, *MOUNTED_FILES), Written.of((), remembered.written)
    )
    own.running(env.get("PATH", os.defpath))
    config = own.reading(host.config_file)
    settings = load_settings(env, config)

    done = _without_a_session(action, settings, host, claude_args)
    if done is not None:
        return done

    if action in (Action.RUN, Action.LINE_MODE):
        # --continue goes on with the latest session that is not unlisted
        claude_args = continued_args(host, claude_args)
    if action is Action.RUN and settings.line_mode and has_a_conversation(claude_args):
        # Line mode, Claude Code without its native UI, see chat/
        action = Action.LINE_MODE
    image = prepare_image(settings, host, own)
    if action is Action.DOCKERFILE:
        print(image.dockerfile)
        return 0
    if action is Action.REBUILD:
        return rebuild_image(image, host)
    if action is Action.PRUNE:
        return prune_images(image.tag)
    # What the environment switched off or widened of the config file, or
    # moved of it and of the records
    for line in (*loosened(env, config), *moved(env, host)):
        warn(line)

    # Before anything is remembered of it: a project that is refused is
    # no directory a session could write, and remembered as one it would
    # have every later launch hold back what leads into it. Nor one that
    # goes through a link a session could have made, see
    # refuse_withheld_dirs, which asks it of the project too.
    refuse_unsafe_dir(host.project_dir, host)
    dirs = configured_extra_dirs(settings, host)
    for raw, read_only in added:
        add_extra_dir(dirs, raw, host, read_only)
    # What the session writes of ~/.claude, as what one wrote there at an
    # earlier launch
    claude = claude_written(settings, host, dirs, remembered.written)
    written_before = [*remembered.written, *claude]
    refuse_withheld_dirs(dirs, host, written_before)
    dirs, protected = protected_dirs(dirs, settings, host)
    written = writable_dirs(dirs, host)
    # Before the session starts, which could write what the next launch
    # reads
    own.again(Written.of(written, written_before))
    # A link this session leaves in them is its doing at later launches
    remember(host, written=[*written, *(each.path for each in claude)])
    plan = Plan(
        settings,
        host,
        image,
        action,
        dirs,
        protected,
        claude_args,
        # The id claude is given for a session that is unlisted
        unlisted_id=new_session_id() if unlisted else "",
        tightened=tightened(env, config),
    )
    # In a tmux of its own, with --detach or CLAUDE_AIRLOCK_TMUX: once the
    # programs of the host it runs are known to be none a session can
    # write, tmux among them
    if detached and not detached_already(host, env):
        return start_detached(host, action, argv, own)
    run_in_tmux(settings, host, action, argv, claude_args, own)
    # The terminal of the launcher, from before its session is made to
    # the end of what is said after it, see remote/door.py
    open_doors.enter_context(terminal_door(settings, host, env))
    return _chats(plan) if plan.is_chat else session(plan)


def _entered(named: str) -> Host:
    """The host with the project that is named (--detach=DIR), and the
    launcher in its directory, as when it is started there. Fatal for one
    that is not there."""
    host = detect_host(os.environ, named)
    try:
        os.chdir(host.project_dir)
    except OSError as problem:
        raise Fatal(f"{flat(host.project_dir)}: {problem.strerror}") from None
    os.environ["PWD"] = host.project_dir
    return host


def _without_a_session(
    action: Action, settings: Settings, host: Host, args: list[str]
) -> int | None:
    """Do what needs neither the image nor the directories of a session,
    given the arguments that follow the option. Its exit status, none for
    an action that is not one of those."""
    if action is Action.NET_LOG:
        return net_log()
    if action is Action.TRACE:
        return (follow if "--follow" in args else trace)(host, args)
    if action is Action.NET_RELOAD:
        with sidecars_locked(host):
            start_egress_proxy(host)
        return 0
    if action is Action.ATTACH:
        return attach(host, args)
    if action is Action.DASHBOARD:
        return dashboard(settings, host, args)
    return None


@dataclass(frozen=True)
class Plan:
    """What one session is to be: claude, bash for the shell action, or
    claude behind the lines of a trace for the chat action (see chat/), in
    a container of the image, with the directories mounted next to the
    project, the paths in what is mounted that are read-only, and the
    arguments it is given."""

    settings: Settings
    host: Host
    image: Image
    action: Action
    dirs: list[ExtraDir]
    protected: list[str]
    claude_args: list[str]
    # The id claude is to give the session, when it is one /resume does
    # not offer (--unlisted), see unlisted.py
    unlisted_id: str = ""
    # What the environment holds it to that the config file does not, to
    # be noted as it starts, see tightened of settings.py
    tightened: Mapping[str, str] = dataclasses.field(default_factory=dict)
    # The name a chat has Remote Control switched on under as it starts,
    # empty for that of its container, none for not at all, see
    # chat/commands/remote.py
    driven_as: str | None = None
    # Where a chat leaves what is to be done after it, see _chats
    handover: Handover | None = None

    @property
    def runs_claude(self) -> bool:
        """Not for the shell action, which runs bash."""
        return self.action is not Action.SHELL

    @property
    def is_chat(self) -> bool:
        return self.action is Action.LINE_MODE


def _chats(plan: Plan) -> int:
    """A chat, and after it one with each session its user asked to go on
    with (/resume). Each is a session of its own from start to finish:
    the one before is over, recorded and checked before the next starts,
    in a container of its own. One gone on with is listed, whatever this
    one was: it keeps its own id, which claude is not given another for.
    Nor is Remote Control switched on for it: it was for the one before,
    where the user may have ended it since.
    The signal of a resize of the terminal is kept from every thread a
    session of a chat starts, the launcher's recorders among them, for
    the one that reads lines alone: editline's handler, run on two
    threads at once, ends the chat (see chat/terminal/resizing.py)."""
    # A chat asks claude for Remote Control itself
    claude_args, driven_as = remote_control(plan.claude_args)
    plan = dataclasses.replace(plan, claude_args=claude_args, driven_as=driven_as)
    with kept_from_threads():
        while True:
            handover = Handover()
            status = session(dataclasses.replace(plan, handover=handover))
            if not handover.session:
                return status
            resumed = resumed_args(plan.claude_args, handover.session)
            plan = dataclasses.replace(
                plan, claude_args=resumed, unlisted_id="", driven_as=None
            )


def session(plan: Plan) -> int:
    """One session from start to finish. Returns its exit status."""
    settings, host, image = plan.settings, plan.host, plan.image
    if not docker_ok("image", "inspect", image.tag):
        status = build_image(image, host)
        if status != 0:
            return status
    prepare_home(host)
    # Refuse or report what the runtime cannot provide before anything is
    # started for the session
    runtime = session_runtime(settings)
    refuse_unreachable_agent(settings, os.environ, runtime)
    say_runtime_notes(runtime, settings, host.state.pod_init_config)
    # Whether there is a Docker socket, decided once for all of the session
    with socket_decided():
        say_without_socket(settings)
        say_without_agent(settings, os.environ)
        say_unlimited(settings)
        # The name, then the network and the proxies a session leans on,
        # before the arguments that name them
        with (
            container_name(host, os.environ) as name,
            ending_passed_on(name) as ending,
        ):
            # The dashboard of every session, up while this one runs, and
            # let go of last, once what the session left behind is
            # checked: it may wait for a launcher that starts or removes
            # the dashboard meanwhile, which the check is not held up by,
            # and Ctrl-C is no longer held then
            with (
                dashboard_held(settings, host, name),
                session_network(settings, host, name) as reach,
            ):
                status = named_session(plan, name, ending, runtime, reach)
            return ending.status(status)


@contextmanager
def _session_watched(
    plan: Plan, name: str, owner: str, runtime: Runtime
) -> Iterator[bool]:
    """The recorder for CLAUDE_AIRLOCK_PROC_LOG while a session runs. It
    is normally a sidecar that records the session's processes and its
    memory and CPU use. Under a runtime where a sidecar cannot see into
    the session, the launcher records memory and CPU use from outside
    instead, and what runs in it as the runtime tells where it can (see
    gvisor.py). Yields whether the runtime is listened to for that.
    owner is the container whose network namespace the session is in."""
    settings, host = plan.settings, plan.host
    # The files of secrets whose opening either records
    secrets = session_secrets(settings, host, mounted_dirs(plan.dirs, host))
    if settings.proc_log and not runtime.JOINABLE:
        with (
            session_monitored(host, name, runtime, secrets) as monitor,
            health_recorded(host, name, runtime.shown, monitor),
        ):
            yield monitor is not None
        return
    with processes_recorded(settings, host, name, owner, plan.image.tag, secrets):
        yield False


def _hidden(plan: Plan, remembered: Remembered) -> Hidden:
    """What is hidden from the session of a plan, see hidden_files, with
    the files hidden through a link remembered, by the directory each was
    found in: hidden again at later launches, whatever becomes of the
    links."""
    host = plan.host
    roots = mounted_dirs(plan.dirs, host)
    linked_before = hidden_in(remembered.hidden_through_links, roots)
    hidden = hidden_files(
        plan.settings,
        roots,
        linked_before,
        host.state.remembered.path,
        needed=(host.project_dir,),
    )
    remember(host, hidden_through_links=hidden.linked, searched=roots)
    return hidden


class RunArgs(NamedTuple):
    """The options of docker run for a session, and what its mounts go
    from and to as it was when they were planned, see Placed, which
    checks them before docker run is given them (Placed.checked_args)."""

    args: list[RunArg]
    placed: Placed
    # The directories that fold case, with files hidden or protected in
    # them, which CLAUDE_AIRLOCK_CASE_FOLDING let the session start with
    folding: list[str]
    # Where the model's API is besides Anthropic's, see noted_model_hosts
    model_hosts: tuple[str, ...]


def session_run_args(plan: Plan, name: str, runtime: Runtime, capture: str) -> RunArgs:
    """The options of docker run for the session of a plan, but for what
    is only known once its recorders run. capture names the sidecar whose
    network namespace the session is in, if any."""
    settings, host, dirs, protected = (
        plan.settings,
        plan.host,
        plan.dirs,
        plan.protected,
    )
    remembered = Remembered.load(host)
    hidden = _hidden(plan, remembered)
    mounted = mounted_dirs(dirs, host)
    # What it writes of ~/.claude, as what one wrote there at an earlier
    # launch
    claude = claude_written(settings, host, dirs, remembered.written)
    written_before = [*remembered.written, *claude]
    # Every path of the host that is no directory the session is given
    # goes through this, and is looked at again before docker run, see
    # HostMounts. Resolved once, for every path of the host asked about.
    from_host = HostMounts(
        host,
        Written.of(writable_dirs(dirs, host), written_before),
        settings.shadow,
        roots=tuple(mounted),
        read_only=tuple(read_only_paths(dirs, settings, host, protected)),
        hidden=hidden,
        linked_before=remembered.hidden_through_links,
    )
    mount_git_config(host, mounted, from_host)
    mount_own_statusline(host, mounted, from_host)
    args: list[RunArg] = [
        *base_args(settings, host, name, from_host, runtime),
        *session_args(settings, plan.action, plan.claude_args, os.environ),
        *protect_config_args(settings, host, from_host),
        *mount_imports(host, mounted, from_host),
        *history_args(settings, host, from_host),
        *extra_dir_args(dirs, hidden),
        *protect_args(protected, host, dirs, hidden),
        *protect_env_args(protected),
        *network_args(settings, name, capture, plan.is_chat),
        *socket_proxy_args(settings),
        *from_host.args,
        *hidden.args(host),
    ]
    # Of the parts of ~/.claude too, as of the directories, see _hidden. A
    # link in one can lead into a directory, whose list the file goes to.
    searched = [*mounted, *from_host.searched]
    remember(host, hidden_through_links=from_host.linked, searched=searched)
    # Once for all, what a session may have had hidden by a link it removed
    say_hidden_again(host, [*hidden.again, *from_host.again])
    # A file hidden or protected is no longer so under another case of
    # its name, where its directory folds case. Of the parts of ~/.claude
    # too, which are searched for what to hide as the args are made.
    folding = refuse_case_folding(
        settings,
        [*hidden.files, *(below.path for below in from_host.placed_under)],
        protected,
    )
    placed = Placed.of(protected, host, dirs, hidden, written_before, from_host)
    return RunArgs(args, placed, folding, noted_model_hosts(host, from_host))


def _command_args(plan: Plan) -> list[str]:
    """What the session's program is given: the user's arguments, for
    claude after the launcher's own."""
    if not plan.runs_claude:
        # Bash takes none of claude's
        return plan.claude_args
    # --add-dir is variadic: written as two arguments it takes what follows
    # for more directories, a prompt that comes first among the user's
    # arguments included. With = it takes the one.
    add_dirs = [f"--add-dir={extra.path}" for extra in plan.dirs]
    # The language servers of the image, as a plugin for this session
    servers = plan.image.has_language_servers
    plugin = ["--plugin-dir", PLUGIN_DIR] if servers else []
    # A chat has claude speak JSON Lines, ahead of the user's arguments
    spoken = list(CHAT_ARGS) if plan.is_chat else []
    unasked = permission_args(plan.settings, plan.claude_args)
    chosen = model_args(plan.settings, plan.claude_args)
    # The id of an unlisted session, by which /resume knows it
    named = [f"--session-id={plan.unlisted_id}"] if plan.unlisted_id else []
    return plugin + add_dirs + spoken + unasked + chosen + named + plan.claude_args


def collect_all_left_behind(host: Host, days: int) -> None:
    """What sessions that ended without their launcher left behind, then
    let go of what all sessions left that is older than so many days, see
    old_records.py. One launcher at a time, under Lock.LEFT_BEHIND: two
    started together (sessions restored after a killed editor) would each
    stop, copy and note the same sidecar, and a trace show every
    connection twice, or one remove what the other copies. The second
    finds nothing left."""

    def waiting() -> None:
        warn(
            "waiting for another launcher to collect what sessions that ended"
            " without their launcher left behind"
        )

    with host.state.locked(Lock.LEFT_BEHIND, waiting):
        CaptureSidecar.collect_left_behind(host)
        Watcher.collect_left_behind(host)
        collect_left_behind(host)
        let_go_of_old_records(host, days)


class Ran(NamedTuple):
    """How a session went, for what is said of it once it is over: its
    exit status, what is to be said of the limits it ran into, and how
    long each of the project's transcripts was when it started."""

    status: int
    limits: list[str]
    lengths: dict[Path, int]


@contextmanager
def recorded_session(
    plan: Plan,
    name: str,
    ending: Ending,
    runtime: Runtime,
    capture: str,
    reach: Reach,
) -> Iterator[Ran]:
    """Run the session of a plan with its recorders around it, and its
    doors open. capture names the sidecar whose network namespace the
    session is in, if any, reach what its network reaches. Gives how it
    went (see Ran) once its recorders are done, none when its run or a
    recorder failed, and notes its end and tells the maker of the views
    once the block is left: what is noted meanwhile is in the record the
    views made once the session is over are made of."""
    settings, host, image = plan.settings, plan.host, plan.image
    # The container whose network namespace the session is in
    owner = capture or name
    with contextlib.ExitStack() as noted:
        # The maker of the views of the project's conversations for the
        # dashboard, started before the session can change what it runs,
        # and told the session is over last: once its records are copied
        # out and its end is noted, what a view of it is made of
        maker = noted.enter_context(views_made(settings, host))
        # Its recorders, all done before how it went is given: its end is
        # noted after them on every way out (see where the start is noted)
        with contextlib.ExitStack() as running:
            # The capture first, a filtered session's address is its
            # sidecar's
            for recording in (
                session_captured(settings, host, name, image.tag),
                session_address_recorded(settings, host, name, owner),
                socket_proxy_watched(settings, host, name, owner),
            ):
                running.enter_context(recording)
            told = running.enter_context(_session_watched(plan, name, owner, runtime))
            copier = running.enter_context(transcripts_copied(host, settings.keep_days))
            running.enter_context(login_shared(host))
            hit = running.enter_context(limits_watched(settings, name))
            hosts = running.enter_context(
                hosts_asked(settings, host, name, owner, plan.is_chat)
            )
            agent = ssh_agent_door(settings, host, name, os.environ)
            agent_args = running.enter_context(agent)
            # Where Claude Code writes what it sends to the model, when that
            # is kept
            api_args = running.enter_context(api_logged(settings, host, name))
            # The mounts, as late as they can be planned: what they go from
            # and to is in directories a session that runs meanwhile can
            # write, and the longer it is to docker run, the longer it has to
            # move it. Checked again right before, see Placed.refuse_moved.
            planned = session_run_args(plan, name, runtime, capture)
            # How the sandbox is started, noted for a trace and what
            # follows the sessions, and for a chat to say first
            start = Start.of(
                settings,
                runtime,
                image.tag,
                plan.dirs,
                # The agent's door is open when the host has an agent
                ssh_agent=bool(agent_args),
                net_ask=hosts is not None,
                told=told,
                plugins=enabled_plugins(host.claude_dir, host.project_dir),
                # A --shell session runs bash, which is given no plugin
                servers=image.language_servers if plan.runs_claude else (),
            ).with_case_folding(planned.folding)
            start = start.with_host_reached(reach is Reach.INTERNAL)
            start = start.with_secrets_passed(passed_secrets(settings, os.environ))
            start = start.with_model_hosts(planned.model_hosts)
            start = start.with_tightened(plan.tightened)
            said = note_start(host, name, start)
            # Noted to be over once the recorders are done: what they note
            # of the session as they end, its last requests to the model and
            # the uses of a door that were only counted, is within its stay.
            # Each notes nothing once it is closed, what it is in the middle
            # of then is noted as it closes or not at all (see in_background,
            # the close of each door and Monitor.finish of gvisor.py). Its
            # name is not another session's to take before that. With
            # the transcripts the copier saw written, which it is done with
            # by then: a plain --trace picks the session's own by them.
            noted.callback(lambda: note_end(host, name, *copier.first_written()))
            through: Through | None = None
            if plan.is_chat:
                # With the session of a tmux of the launcher's it runs in,
                # which --attach reaches from elsewhere
                tmux = held_name(host, os.environ)
                sandbox = Sandbox.started(name, start, host.home, tmux)
                through = partial(
                    chat,
                    host,
                    sandbox,
                    handover=plan.handover,
                    start=said,
                    chosen=Chosen.of(settings, plan.driven_as),
                    hosts=hosts,
                )
            # Each mount of the session checked as one, those of its doors
            # with the rest
            run_args = planned.placed.checked_args(
                [*planned.args, *agent_args, *api_args]
            )
            # Once the maker of the views has read all it runs, which the
            # session could change (see dashboard/host/maker.py)
            maker.ready()
            try:
                planned.placed.refuse_moved()
                status = run_session(
                    run_args, image, _command_args(plan), ending, through
                )
            finally:
                # Gone before its recorders are, and before what it left
                # behind is checked: docker run can return and leave its
                # container running (a client that was killed, a daemon that
                # was restarted under it, a terminal that was detached), which
                # would go on writing with nothing looking any more
                remove_session_container(name)
        yield Ran(status, hit.lines(), copier.lengths)


def named_session(
    plan: Plan, name: str, ending: Ending, runtime: Runtime, reach: Reach
) -> int:
    """The session of a plan in the container of a name, with its network
    there, which reaches so far, under the given runtime. It is ended when
    the launcher is told to end, see ending_passed_on."""
    settings, host = plan.settings, plan.host
    # With a capture, the session's network namespace is its sidecar's
    capture = CaptureSidecar.name_for(name) if settings.net_log else ""
    watched = mounted_dirs(plan.dirs, host)
    written = writable_dirs(plan.dirs, host)
    if reaches_launcher(written):
        warn(
            f"this session can write {NAME} itself ({CHECKOUT_DIR}): what"
            " it changes there starts and sandboxes the next session, and is"
            " named when this one ends"
        )
    collect_all_left_behind(host, settings.keep_days)
    if plan.unlisted_id:
        note_unlisted(host, plan.unlisted_id)
    # Kept on disk from here: nothing that Ctrl-C can end comes between
    # this and interrupts_held, a check left for a session that never ran
    # would be reported as one that ended without it
    check = PendingCheck.begin(host, name, watched)
    started = time.time()
    # From here to the end of the checks, see interrupts_held: once the
    # session is over, Ctrl-C skips the digest, never the check
    with interrupts_held(ending):
        try:
            # Said before its end is noted: what the digest notes with the
            # session's capture, the destinations it reached new, is then
            # in the views made once it is over. Not of one whose run or
            # recorders failed, see recorded_session.
            with recorded_session(plan, name, ending, runtime, capture, reach) as ran:
                # Of the session's own files of secrets, as the recorder
                # has them, see session_secrets
                secrets = session_secrets(settings, host, watched)
                # Its deadline counts from here, see Ending.skippable for
                # Ctrl-C
                budget = ending.skippable(digest_budget())
                report_session(
                    host,
                    name,
                    started,
                    secrets,
                    ran.limits,
                    ran.lengths,
                    budget=budget,
                )
        finally:
            # Whatever became of the recorders on their way out and of the
            # digest, of a session that was run: this check matters more.
            # Of one that never started there is nothing to check,
            # whatever ended the launch first.
            if ending.session_was_run:
                checked = _checked(check, name, ending)
                if reaches_launcher(written):
                    _hold_resumed(plan.handover, checked)
            else:
                check.drop()
    return ran.status


def _checked(check: PendingCheck, name: str, ending: Ending) -> Checked:
    """Run the check of a session that is over. Not of one whose container
    is still there, which could change what was just checked: its check
    is left for the next launch, which runs it once it is gone. What came
    of it."""
    ending.checking()
    if container_gone(name):
        return check.run()
    warn(
        f"the container of the session {name} is not known to be"
        " gone, it may still run: what it left behind is checked by the"
        f" next launch, once docker rm --force {name} has ended it"
    )
    return Checked.NOT_RUN


def _hold_resumed(handover: Handover | None, checked: Checked) -> None:
    """Start no session the user asked a chat to go on with (/resume)
    once one that could write the launcher's checkout is over, when its
    check named files of the launcher that changed, could not be run or
    was cut before it got to all of them: the next session is started and
    sandboxed by them, and its maker of views runs them on the host as it
    starts (see dashboard/host). Said, with how to go on once they are
    read."""
    if handover is None or not handover.session or checked is Checked.RAN:
        return
    warn(
        f"the session to go on with is not started: files of {NAME} itself"
        " changed while this one ran, or could not be checked, see above.",
        f"Read them (git diff in {CHECKOUT_DIR}), then go on with"
        f" {NAME} --resume {handover.session}",
    )
    handover.session = ""


def cli(usage: str = "") -> int:
    """Run the launcher on the arguments of the command line. usage is
    the text --help prints ahead of the settings, the docstring of
    bin/claude-airlock. In the window of a tmux, which closes as the
    launcher ends, what it said last is left there to be read, from the
    dashboard too."""
    with contextlib.ExitStack() as open_doors:
        status = _launched(usage, open_doors)
        if window_command(os.environ):
            held_until_read(status)
    return status


def _launched(usage: str, open_doors: contextlib.ExitStack) -> int:
    """Run the launcher, see _main. Its exit status, whatever became of
    it."""
    try:
        # Whatever a session wrote, showing it must not be what fails: a
        # character the terminal's encoding has none for is written as
        # its number
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, io.TextIOWrapper):
                stream.reconfigure(errors="backslashreplace")
        status = _main(sys.argv[1:], usage, open_doors)
        # Here, where a reader that left can still be told from a failure
        sys.stdout.flush()
        return status
    except Fatal as err:
        warn(str(err))
        return 1
    except KeyboardInterrupt:
        return 130
    except UserLeft:
        # Whoever read what the launcher says is gone: nothing more to say,
        # at exit either
        for stream in (sys.stdout, sys.stderr):
            os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        return 1
    except BrokenPipeError:
        # The reader left (a trace piped into head): nothing more to
        # write, at exit either
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
