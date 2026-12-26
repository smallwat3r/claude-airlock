"""What claude says over the pipe, read with care: it is the session's to
write, as its transcript is. What is taken from it is checked for being
what it should be, a number, a name, the id of a session, and so is what
the user types where a number is asked for."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..events import flat
from ..oldest import forget_oldest
from ..projects import own_transcript_dirs, transcript_dirs
from ..report.transcripts.entries import content_blocks
from ..report.transcripts.transcript import ID_WIDTH
from ..settings import Host
from .drift import Drift

# Of a list claude gives (its commands, its MCP servers), what is kept
MOST_LISTED = 1000
# No more of a name the session gives of itself is kept than this, its
# model, its mode, its version: they are shown above the prompt. Nor of
# the name of a tool it called
NAME_KEPT = 100
# The calls without a result yet that are kept, a session can make any
# number of them
MOST_OPEN = 1000
# Of what the session gave, as much as a line of the launcher's says (see
# given), and what ends what was cut there
GIVEN_WIDTH = 200
CUT = "..."
_COMMAND = re.compile(r"[\w:.-]{1,100}")
_SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# What /model says of the model it chose, by the name Claude Code shows
_CHOSEN = re.compile(r"(?:Set model to|Kept model as) `([^`\n]{1,100})`")
# The most digits of a number typed where a chat asks for one: more than
# any list it is picked from has, and far fewer than int reads, which
# raises past 4300 of them
MOST_DIGITS = 9
# A number typed where a quantity is asked for: digits of ASCII, with a
# sign, a decimal point and an exponent where it has them
_DECIMAL = re.compile(r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")


def is_number(typed: str) -> bool:
    """Whether what was typed is a number as int reads one: isdigit also
    takes digits of other scripts and a superscript, which int refuses.
    Of any length, see picked for the number it is."""
    return typed.isascii() and typed.isdigit()


def picked(typed: str, count: int) -> int | None:
    """The number typed where one of so many is picked by its number,
    the first being 1: none for what is no number (see is_number), for
    one that is of none of them, and for one of more digits than
    MOST_DIGITS, which is of none either. Not read at all: int raises on
    a number too long, and what is typed here can be pasted."""
    if not is_number(typed) or len(typed) > MOST_DIGITS:
        return None
    number = int(typed)
    return number if 1 <= number <= count else None


def decimal(typed: str) -> float | None:
    """The number typed where a quantity is asked for, none for what is
    no number. Of any length: float reads every digit, and a number too
    large for it is infinite, larger than any it is compared with."""
    return float(typed) if _DECIMAL.fullmatch(typed) else None


def kept_id(value: object) -> str | None:
    """An id claude gives, of a call or a task, as it is kept: none for
    what is no text, or is empty or longer than ID_WIDTH. An id longer
    than that is none: ids are kept, and a line of claude's can be as
    long as the session cares to make it. A trace keeps such an id as
    what it hashes to instead, see bounded_id of transcript.py."""
    return value if isinstance(value, str) and 0 < len(value) <= ID_WIDTH else None


def kept_name(value: object, width: int = NAME_KEPT) -> str:
    """A name or a text claude gives, as it is kept: on one line and no
    longer than a width, empty for what is no text."""
    return flat(value)[:width] if isinstance(value, str) else ""


def given(value: object, width: int = GIVEN_WIDTH) -> str:
    """What the session gave, as a line of the launcher's says it: a
    status, a reason, the name of a server, what claude asked for.
    Cleaned and on one line, as the JSON it was read from when it is no
    text, empty for none, and no longer than a width, with CUT where it
    was cut: a line of the launcher's is written in one piece, and what
    claude says can be as long as a line of the pipe. A text is cut
    before it is cleaned too, one of that length is not gone through
    whole."""
    if value is None:
        return ""
    if isinstance(value, str):
        value = value[: width + 1]
    said = flat(value)
    return said if len(said) <= width else said[:width] + CUT


def keep_open[T](calls: dict[str, T], call: str, kept: T) -> None:
    """Keep what a call without a result yet is remembered by, under its
    id, the oldest let go of past MOST_OPEN."""
    calls[call] = kept
    forget_oldest(calls, MOST_OPEN)


def is_session_id(value: object) -> bool:
    """Whether a value is the id of a session, and so safe as the name of
    its transcript."""
    return isinstance(value, str) and bool(_SESSION_ID.fullmatch(value))


def transcript_of(host: Host, session: object) -> Path | None:
    """The transcript of the session that has an id, there or not yet:
    in the project's directories or those of its worktrees, a session in
    one has Claude Code move it there. None for what is not an id: it
    comes from the session."""
    if not is_session_id(session):
        return None
    name = f"{session}.jsonl"
    for directory in transcript_dirs(host):
        path = directory / name
        if path.is_file() and not path.is_symlink():
            return path
    # Where a sandboxed session writes it, see project_roots
    return own_transcript_dirs(host)[-1] / name


def _command_names(given: object) -> list[str]:
    """The commands claude says it has, as they are typed: only what is
    a name."""
    names = given if isinstance(given, list) else []
    return [
        "/" + name.lstrip("/")
        for name in names[:MOST_LISTED]
        if isinstance(name, str) and _COMMAND.fullmatch(name.lstrip("/"))
    ]


def _servers_of(listed: object) -> list[tuple[str, str]]:
    """The MCP servers claude lists, each with how it is, no longer than
    a name is kept: what is said of them is the launcher's line."""
    servers = listed if isinstance(listed, list) else []
    return [
        (
            given(server.get("name", "?"), NAME_KEPT),
            given(server.get("status", "?"), NAME_KEPT),
        )
        for server in servers[:MOST_LISTED]
        if isinstance(server, dict)
    ]


def own(message: dict) -> bool:
    """Whether a message is of claude itself, not of a subagent of its."""
    return not message.get("parent_tool_use_id")


# The permission mode in which claude uses its tools without asking
UNASKED = "bypassPermissions"


@dataclass
class Session:
    """What claude says of the session at the start of each turn, as far
    as a chat goes by it."""

    # Its id once it is seen to be one, which /clear changes
    id: str = ""
    mode: str = ""
    # The mode it was first said to be in, the one it was started with
    first_mode: str = ""
    model: str = ""
    # The name of the model /model chose, until claude names it by its id
    chosen: str = ""
    # How hard the model is asked to think, as Claude Code names it
    # (high), empty for a model that is not told and until claude said
    effort: str = ""
    # Whether the replies are made in fast mode
    fast: bool = False
    # Of Claude Code
    version: str = ""
    servers: list[tuple[str, str]] = field(default_factory=list)
    # The commands claude says it has, its skills among them, and which
    # of them are skills
    commands: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    # Told what claude does not say of the session any more, see heard
    drift: Drift = field(default_factory=Drift, repr=False, compare=False)

    def heard(self, message: dict) -> bool:
        """Take in something claude says of the session. Whether it is
        the start of a turn, which says all of it: what is not there then
        is missed."""
        starts = message.get("subtype") == "init"
        read = self.drift.field
        # Said in between too, when it changes
        mode = (
            read(message, "permissionMode", str)
            if starts
            else message.get("permissionMode")
        )
        self.mode_told(mode)
        self.first_mode = self.first_mode or self.mode
        if not starts:
            return False
        session = read(message, "session_id", str)
        self.id = session if session and is_session_id(session) else ""
        self.model = flat(read(message, "model", str) or self.model)[:NAME_KEPT]
        self.chosen = ""
        version = read(message, "claude_code_version", str) or self.version
        self.version = flat(version)[:NAME_KEPT]
        self.commands = _command_names(read(message, "slash_commands", list))
        # Not said by every version, and not missed: /help then names
        # them among the commands
        self.skills = _command_names(message.get("skills"))
        self.servers = _servers_of(read(message, "mcp_servers", list))
        # Not said by every version, and not missed
        self.fast = message.get("fast_mode_state") == "on"
        return True

    @property
    def unasked(self) -> bool:
        """Whether claude uses its tools without asking, by the mode it
        is in now: not once it plans."""
        return self.mode == UNASKED

    def mode_told(self, mode: object) -> None:
        """Take in the permission mode claude says the session is in, as
        a name the status shows: the one before stays for what is none,
        see kept_name."""
        self.mode = kept_name(mode) or self.mode

    def settled(self, applied: dict) -> None:
        """Take in the settings claude says it goes by, as it answers
        when asked for them (get_settings): the effort, which the start
        of a turn does not say, none for a model that is not told one.
        And the model, while none is known: the status then says which
        one a first prompt is for. From the first turn on it is the one
        claude says it started the turn with, and replied with."""
        effort = applied.get("effort")
        self.effort = flat(effort)[:NAME_KEPT] if isinstance(effort, str) else ""
        model = applied.get("model")
        if not self.model and isinstance(model, str):
            self.model = flat(model)[:NAME_KEPT]

    def replied(self, message: dict) -> None:
        """Take in a reply of claude's own: the model that wrote it is the
        session's. The start of a turn says the one it started with. What
        /model says names the one it chose, by its name alone, which stands
        for it until the next turn or reply names its id. Not the stand-in
        Claude Code names for what it wrote itself (<synthetic>)."""
        command = message.get("local_command_run")
        if isinstance(command, dict) and command.get("command") == "model":
            for block in content_blocks(message):
                said = _CHOSEN.search(str(block.get("text", "")))
                if said:
                    self.chosen = flat(said[1])
            return
        reply = message.get("message")
        model = reply.get("model") if isinstance(reply, dict) else None
        if isinstance(model, str) and model and not model.startswith("<"):
            self.model = flat(model)[:NAME_KEPT]
            self.chosen = ""
