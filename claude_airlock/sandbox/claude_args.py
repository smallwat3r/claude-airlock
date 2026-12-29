"""The arguments of claude as the launcher reads them: whether they start
a session or run one of claude's commands, whether a program drives it,
whether they say how to go about permissions, whether they switch Remote
Control on, and how they are changed to resume another session."""

from __future__ import annotations

import itertools

# The commands of claude that are not a session (claude mcp list), by
# which they are told when one is its first argument
CLAUDE_COMMANDS = (
    *("agents", "attach", "auth", "auto-mode", "doctor", "gateway", "import"),
    *("install", "logs", "mcp", "plugin", "plugins", "purge", "respawn", "rm"),
    *("setup-token", "stop", "kill", "ultrareview", "update", "upgrade"),
)
# What says how claude is to go about permissions, when the user does or
# the program that drives it: a mode, or a tool claude asks through, as a
# program that shows claude's questions itself gives
PERMISSION_OPTIONS = (
    "--dangerously-skip-permissions",
    "--allow-dangerously-skip-permissions",
    "--permission-mode",
    "--permission-prompt-tool",
)
# What claude does without a conversation, and so without a screen to
# replace: with one of these among its arguments, or one of its commands
# as the first (claude mcp list), it is run as it is, as is claude that a
# program drives (see is_driven). A command that is not known yet shows
# as what it writes, see Agent of chat/pipe.py. Not --help, which is the
# launcher's own (see _parse_args of cli.py).
NO_CONVERSATION = ("-p", "--print", "-v", "--version", "--bg")
# What has claude read its input as JSON Lines, the messages of a program
# that drives it
DRIVEN = ("--input-format", "stream-json")


def _option_of(arg: str) -> str:
    """The option an argument gives, without the value it gives with =."""
    return arg.partition("=")[0]


def is_a_command(args: list[str]) -> bool:
    """Whether the arguments run a command of claude's rather than a
    session (claude mcp list): told by the first alone."""
    return bool(args) and args[0] in CLAUDE_COMMANDS


def says_permissions(args: list[str]) -> bool:
    """Whether the arguments say how claude is to go about permissions."""
    return any(_option_of(arg) in PERMISSION_OPTIONS for arg in args)


def says_option(args: list[str], option: str) -> bool:
    """Whether the arguments give an option, with its value apart or
    after =."""
    return any(_option_of(arg) == option for arg in args)


def is_driven(args: list[str]) -> bool:
    """Whether a program drives claude over its input and output rather
    than a person at a screen: its input is to be JSON Lines (DRIVEN), as
    the Agent SDK has it, which gives no --print. By the last value the
    option is given, the one claude takes."""
    option, value = DRIVEN
    given = None
    for arg, following in itertools.pairwise([*args, ""]):
        if arg == option:
            given = following
        elif _option_of(arg) == option:
            given = arg.partition("=")[2]
    return given == value


def has_a_conversation(args: list[str]) -> bool:
    """Whether claude, run with these arguments, has a conversation with
    its user, the one thing a chat can stand in for the screen of."""
    if any(_option_of(arg) in NO_CONVERSATION for arg in args) or is_driven(args):
        return False
    return not is_a_command(args)


# What has claude switch Remote Control on as a session starts, by its two
# names, with the name to give the session there or none
REMOTE_CONTROL = ("--remote-control", "--rc")
# What ends the options of claude: all that follows is a prompt
OPTIONS_END = "--"


def remote_control(args: list[str]) -> tuple[list[str], str | None]:
    """The arguments without what has claude switch Remote Control on,
    and the name that gives the session, empty when it gives none, None
    when they do not ask for it. For a chat, which asks claude for it
    itself (see chat/commands/remote.py): print mode passes over the
    option without a word. The name is read as claude reads it, after =
    or as the next argument unless that is an option."""
    kept: list[str] = []
    name: str | None = None
    at = 0
    while at < len(args):
        arg = args[at]
        at += 1
        if arg == OPTIONS_END:
            return [*kept, arg, *args[at:]], name
        option, has_value, value = arg.partition("=")
        if option not in REMOTE_CONTROL:
            kept.append(arg)
            continue
        if not has_value and at < len(args) and not args[at].startswith("-"):
            value = args[at]
            at += 1
        name = value
    return kept, name


# What has claude go on with the latest session of the project
CONTINUE_OPTIONS = ("--continue", "-c")
# What says which session claude runs: an earlier one, or one of this id
SESSION_OPTIONS = (
    *CONTINUE_OPTIONS,
    *("--resume", "-r", "--fork-session", "--session-id", "--from-pr"),
)


def says_session(args: list[str]) -> bool:
    """Whether the arguments say which session claude runs, see
    SESSION_OPTIONS."""
    return any(_option_of(arg) in SESSION_OPTIONS for arg in args)


def makes_a_session(args: list[str]) -> bool:
    """Whether claude, run with these arguments, starts a session and
    keeps its transcript: one with a conversation, or one in print mode.
    Not one of its commands (claude mcp list), nor --version."""
    versions = ("-v", "--version")
    return not is_a_command(args) and not any(
        _option_of(arg) in versions for arg in args
    )


def resumed_args(args: list[str], session: str) -> list[str]:
    """The arguments of claude for a session that is resumed, in place of
    what they said about which session to run."""
    kept: list[str] = []
    rest = iter(args)
    for arg in rest:
        option = _option_of(arg)
        if option in (*CONTINUE_OPTIONS, "--fork-session"):
            continue
        if option in ("--resume", "-r", "--session-id"):
            if "=" not in arg:
                value = next(rest, None)
                if value is not None and value.startswith("-"):
                    # --resume takes its value or none: this is the next option
                    kept.append(value)
            continue
        kept.append(arg)
    return [*kept, f"--resume={session}"]
