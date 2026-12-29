"""What a chat does itself with a line the user types, any other line
being for claude: the things of Claude Code's screen that are here in
their own way.

/mode changes the permission mode, which claude is asked for over the
pipe. /resume goes on with an earlier session of the project, which is
another launch (see resume.py and Handover). /mcp lists the MCP servers claude said it
has, with words it is claude's own. /hosts lists the hosts the egress
filter asked about, and takes an answer back (see hosts.py). !COMMAND
runs a command in the sandbox (see shell.py). /login and /logout say
where that is done, claude does neither over the pipe.

What other parts of a chat do is done by them, see Doers: /show (see
whole.py), /copy (copied.py), /btw (aside.py), /bg and /stop
(backgrounded.py), /rewind (rewind.py), /thinking (thinking.py) and
/remote-control (remote.py).

Each is one line of LOCALS: what completes at the prompt and what /help
says are made of that."""

from __future__ import annotations

import enum
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field

from ...events import labelled
from ...settings import variable
from ..pipe import Answer
from ..said import Session
from ..terminal.page import Page
from . import remote

LEAVE = ("/exit", "/quit")
MODE = "/mode"
# Claude Code's own two are not there in its print mode, these say the
# status of the chat
STATUS = ("/status", "/statusline")
# Claude Code's own two are not there in its print mode either, and
# these cannot stand in for them: a login is a page to open and a code to
# type back. The launcher carries the host's login to the session, see
# sandbox/login.py
LOGIN = ("/login", "/logout")
NATIVE_UI = f"{variable('line_mode')}=0 claude-airlock"
# What /hosts says where the egress filter asks about no host
NOT_ASKING = (
    f"the egress filter asks about no host in this session, it does with"
    f" {variable('net_filter')}=1 and {variable('net_ask')}=1"
)
# What a line starts with that is a command for the sandbox, not a word of
# its own: the command follows it
SHELL = "!"


@dataclass
class Handover:
    """What a chat leaves for the launcher to do once its session is over
    and checked: the session to go on with, when the user asked for one
    (/resume). A session is a container, another one is another launch."""

    session: str = ""


class Did(enum.Enum):
    """What came of a line the user typed."""

    # Not the chat's to do: for claude
    NOTHING = enum.auto()
    DONE = enum.auto()
    # Done, and the chat is to be left for it
    LEFT = enum.auto()


class Taken(enum.Enum):
    """What stands for a line the user typed that a question of claude's
    took for its answer (see Asker.take): no line for what it was read
    for, which reads one again."""

    ANSWER = enum.auto()


type Doer = Callable[[list[str]], None]


def _not_here(_words: list[str]) -> None:
    """What stands for a doer that was not given: nothing is done."""


@dataclass(frozen=True)
class Doers:
    """What does the commands that other parts of a chat do, each given
    the words after the name of its command, see the module."""

    show: Doer = field(default=_not_here)
    copy: Doer = field(default=_not_here)
    aside: Doer = field(default=_not_here)
    background: Doer = field(default=_not_here)
    stop: Doer = field(default=_not_here)
    rewind: Doer = field(default=_not_here)
    thinking: Doer = field(default=_not_here)
    remote: Doer = field(default=_not_here)


class Commands:
    """Does what a line asks of the chat itself, see LOCALS. What is not
    its own to do it is given: request asks claude for something of its
    own doing and has the answer told (see Agent.request), shell runs a
    command in the sandbox, resume leaves for an earlier session and says
    whether it does, status says the status, and changed is told that
    what the status says changed before a line says so: the line then
    has the status as it now is under it. With hosts, what lists and
    takes back the answers about the hosts the egress filter asks about,
    none when it asks about none. And doers, what does the commands of
    other parts of the chat."""

    def __init__(
        self,
        page: Page,
        session: Session,
        request: Callable[..., object],
        shell: Callable[[str], None],
        resume: Callable[[list[str]], bool],
        status: Callable[[], None] = lambda: None,
        changed: Callable[[], object] = lambda: None,
        hosts: Callable[[list[str]], None] | None = None,
        doers: Doers | None = None,
    ):
        self._page = page
        self._session = session
        self._request = request
        self._shell = shell
        self._resume = resume
        self._status = status
        self._changed = changed
        self._hosts = hosts
        self.doers = doers or Doers()

    def do(self, text: str) -> Did:
        """Do what a line asks of the chat itself."""
        if text.startswith(SHELL):
            name, words = SHELL, [text[len(SHELL) :].strip()]
        else:
            name, *words = text.split()
        local = BY_NAME.get(name)
        if local is None:
            return Did.NOTHING
        if local.whole:
            words = [text[len(name) :].strip()]
        return local.do(self, words)

    def _shelled(self, words: list[str]) -> Did:
        """!COMMAND: all that follows the mark is the command."""
        self._shell(words[0])
        return Did.DONE

    def _left(self, _words: list[str]) -> Did:
        return Did.LEFT

    def _said_status(self, _words: list[str]) -> Did:
        self._status()
        return Did.DONE

    def _login(self, _words: list[str]) -> Did:
        """/login and /logout: where to do it, which is not here."""
        self._page.say(
            [
                labelled(
                    "chat", "line mode cannot log in or out, do it one of two ways:"
                ),
                "  with claude on the host, the sessions are given its login",
                f"  in a session with Claude Code's own UI: {NATIVE_UI}",
            ]
        )
        return Did.DONE

    def _help(self, _words: list[str]) -> Did:
        """/help: what the chat does itself, the commands of claude's
        that answer here as it named them, and how a line is typed."""
        self._page.say([*HELP, *claudes_commands(self._session), *TYPING])
        return Did.DONE

    def _resumed(self, names: list[str]) -> Did:
        return Did.LEFT if self._resume(names) else Did.DONE

    def _mcp(self, words: list[str]) -> Did:
        """/mcp: the MCP servers claude said the session has, which it
        says at the start of a turn. With words it is claude's own, which
        reconnects, enables or disables one in its print mode."""
        if words:
            return Did.NOTHING
        servers = self._session.servers
        if not servers:
            known = "none" if self._session.id else "not known before the first turn"
            self._page.note("chat", f"the MCP servers of the session: {known}")
            return Did.DONE
        self._page.say(
            [labelled("chat", "the MCP servers of the session:")]
            + [f"  {name}  {status}" for name, status in servers]
        )
        return Did.DONE

    def _hosts_answered(self, words: list[str]) -> Did:
        """/hosts: the answers about the hosts the egress filter asked
        about, and /hosts forget HOST:PORT, see HostQuestions.command."""
        if self._hosts is None:
            self._page.note("net", NOT_ASKING)
        else:
            self._hosts(words)
        return Did.DONE

    def _mode(self, names: list[str]) -> Did:
        """/mode: ask claude for the permission mode of that name, which
        is its own to know, or say which one it is in. What claude answers
        is said when it comes, see _mode_answered."""
        if len(names) != 1:
            now = f"mode {self._session.mode}, " if self._session.mode else ""
            self._page.note("chat", f"{now}{MODE} NAME changes it, plan for one")
            return Did.DONE
        self._request("set_permission_mode", self._mode_answered, mode=names[0])
        return Did.DONE

    def _mode_answered(self, answer: Answer) -> None:
        """Take in what claude answers to a request for a mode: whether
        it changed. A mode as Session.mode_told takes one, a name it
        gives that the status shows."""
        if not answer.ok:
            self._page.note("chat", f"mode not changed: {answer.reason}")
            return
        self._session.mode_told(answer.result.get("mode"))
        self._changed()
        self._page.note("chat", f"mode {self._session.mode}")


@dataclass(frozen=True)
class Local:
    """Something a chat does itself with a line: what the line starts
    with for it, how /help says it is typed and what it does, nothing for
    what /help leaves out, and what does it, given the words after. Or
    given what follows its name whole, as one word, when whole."""

    names: tuple[str, ...]
    typed: str
    about: str
    do: Callable[[Commands, list[str]], Did]
    whole: bool = False


def _by(doer: Callable[[Doers], Doer]) -> Callable[[Commands, list[str]], Did]:
    """What does a command by the doer of another part of the chat, see
    Doers: which one, doer says."""

    def do(commands: Commands, words: list[str]) -> Did:
        doer(commands.doers)(words)
        return Did.DONE

    return do


# In the order /help says them
LOCALS = (
    Local(
        (MODE,),
        f"{MODE} [NAME]",
        "the permission mode, or change it (default, acceptEdits, plan)",
        Commands._mode,
    ),
    Local(
        ("/resume",),
        "/resume [ID]",
        "leave this session for an earlier one of the project",
        Commands._resumed,
    ),
    Local(
        ("/show",),
        "/show [N]",
        "a call whole, by its number (7, a2.3), or the latest",
        _by(lambda doers: doers.show),
    ),
    Local(
        ("/copy",),
        "/copy [N]",
        "copy claude's latest reply, or one before, /copy code its code",
        _by(lambda doers: doers.copy),
    ),
    Local(
        ("/btw",),
        "/btw QUESTION",
        "ask claude aside, the conversation is left as it is",
        _by(lambda doers: doers.aside),
        whole=True,
    ),
    Local(
        ("/bg",),
        "/bg",
        "send the command or subagent claude waits on to the background",
        _by(lambda doers: doers.background),
    ),
    Local(
        ("/stop",),
        "/stop [aN]",
        "stop a task of claude's, picked from those that run",
        _by(lambda doers: doers.stop),
    ),
    Local(
        ("/rewind",),
        "/rewind",
        "put the files claude changed back as they were before a prompt",
        _by(lambda doers: doers.rewind),
    ),
    Local(
        ("/thinking",),
        "/thinking off|live|on",
        "claude's progress notes alone, its thinking live above the prompt, or whole",
        _by(lambda doers: doers.thinking),
    ),
    Local(
        remote.NAMES,
        f"{remote.COMMAND} [{remote.OFF}]",
        "drive this session from claude.ai or the Claude app too, or no more",
        _by(lambda doers: doers.remote),
    ),
    Local(
        ("/mcp",),
        "/mcp",
        "the MCP servers of the session, with words it is claude's /mcp",
        Commands._mcp,
    ),
    Local(
        ("/hosts",),
        "/hosts",
        "the hosts allowed or refused, /hosts forget HOST:PORT takes one back",
        Commands._hosts_answered,
    ),
    Local(
        STATUS,
        "/status",
        "the status in full, with how far each subagent is, or /statusline",
        Commands._said_status,
    ),
    Local(
        (SHELL,),
        "!COMMAND",
        "run a command in the sandbox, claude is not told",
        Commands._shelled,
    ),
    Local(
        LOGIN,
        "/login",
        "where to log in or out, which line mode cannot do",
        Commands._login,
    ),
    Local(LEAVE, "/exit, /quit", "leave, as Ctrl-D does", Commands._left),
    Local(("/help",), "", "", Commands._help),
)
BY_NAME = {name: local for local in LOCALS for name in local.names}
# The words a line can start with that the chat does itself
LOCAL = tuple(name for name in BY_NAME if name != SHELL)
# How wide /help has what is typed, before what it does: two columns more
# than the longest of them, none runs into what it does
TYPED_WIDTH = max(len(local.typed) for local in LOCALS) + 2
HELP = [
    labelled("chat", "what the chat does itself, any other line is for claude:"),
    *(
        f"  {local.typed:<{TYPED_WIDTH}}{local.about}"
        for local in LOCALS
        if local.typed
    ),
]
TYPING = [
    labelled(
        "chat", "a line can be typed while a turn runs, claude takes it up when it can"
    ),
    "  a line that ends with a backslash takes the next one too, as Alt+Enter",
    "  does, and Shift+Enter in a terminal set to tell it from Enter",
    "  Tab completes commands and @files, Ctrl-C interrupts the turn that",
    "  runs and a second one stops the session, at the prompt it drops the line",
    "  and a second one leaves, at a question it refuses what is asked too",
]
# What /help says of claude's commands before claude named them, which it
# does as the first turn starts
NOT_NAMED_YET = [
    "  /model [NAME], /context, /usage, /compact, /clear and more,",
    "  which claude names as the first turn starts",
]
# How wide /help has the rows that name claude's commands
NAMED_WIDTH = 72


def claudes_commands(session: Session) -> list[str]:
    """What /help says of claude's own commands, those that answer in its
    print mode, as claude named them: not those the chat does itself in
    their place, nor one whose name starts as an inner one does (_), and
    of the skills how many there are. They are listed by name alone,
    claude says no more of them."""
    heading = labelled(
        "chat", "claude's own commands that answer in text work as typed:"
    )
    if not session.commands:
        return [heading, *NOT_NAMED_YET]
    skills = set(session.skills)
    named = sorted(
        name
        for name in set(session.commands) - skills
        if name not in BY_NAME and not name.startswith("/_")
    )
    rows = textwrap.wrap(
        " ".join(named),
        NAMED_WIDTH,
        initial_indent="  ",
        subsequent_indent="  ",
        break_on_hyphens=False,
    )
    if skills:
        count = len(skills)
        rows.append(
            f"  and {count} skill{'' if count == 1 else 's'}, Tab completes them"
        )
    return [heading, *rows]
