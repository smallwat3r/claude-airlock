"""Whether the session may reach a host its egress filter does not allow
(CLAUDE_AIRLOCK_NET_ASK): the question a chat puts for it.

The proxy holds the request and the launcher is told the host and port
(see sandbox/net/asked_hosts.py). The user is asked as for a tool claude
wants to use, one question at a time on the same thread (see Asked), and
the request goes through or is refused by what they say.

What opens the sandbox is not answered as the rest is: a y answers a
tool, and the session chooses when a host is asked about and what stands
above the question, claude asking in words as a turn ends whether it
should go on. A host is let through by the letter a alone (LET_THROUGH),
and a y refuses it as anything else does. The host and port are on the
rows above the question and in its prompt: what the session writes while
it waits can push those rows out of sight, or end with rows that read as
the same question about another host. A line that could have been typed
before the question came is not its answer, where typing is not seen
too (see Asker.ask).

An answer holds for that host at that port until the session ends, so
what is tried again is not asked about again, and another port of the
host is asked about apart: what lets its HTTPS through lets no SSH
through. /hosts lists the answers, and /hosts forget HOST:PORT takes one
back, for the next request to be asked about (see HostQuestions.command):
a refusal is otherwise the session's whole life. No answer, the user
interrupted the turn, pressed Ctrl-C at the question or is leaving,
refuses the request that waits and nothing more.
A request of a command of the user's is asked about while the command
runs, see shell.py. Where nobody is there to answer, lines that are not
typed, the host is refused."""

from __future__ import annotations

import functools
import math
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from ...events import labelled
from ...report.shown import PORT_USES
from ..asked import Asked
from ..asking import ASKED_STYLE, LET_THROUGH, Asker, let_through, said_yes
from ..terminal.page import Page

if TYPE_CHECKING:
    from ...sandbox.net.asked_hosts import Destination

# The label of what a chat says about a host that is asked about
LABEL = "net"
# What the rows above the question say: that a request waits, over the
# host and port it is for, then what answers it
WAITS = "a request waits for a host the egress filter does not allow:"
ANSWERED_BY = (
    f"{LET_THROUGH} lets it through until the session ends, anything else"
    " refuses it, y too"
)
# The question, with the host and port it is about (see question): a
# name the filter asks about is of letters, digits, dots and dashes, a
# port of digits (see HOST_PATTERN of sandbox/net/asked_hosts.py), so
# nothing in it reads as more than the name it is
QUESTION = f"let the session reach {{reached}}? [{LET_THROUGH}/N] "
# What is said with a host refused by a yes, which was the answer once
NOT_BY_YES = f", {LET_THROUGH} lets a host through and y does not"
# The command that lists the answers, the word that takes one back, and
# what is said of them
COMMAND = "/hosts"
FORGET = "forget"
TAKE_BACK = f"{COMMAND} {FORGET} HOST:PORT has the next request for one asked about"
# Seconds between two looks at the hosts that wait: each lists a directory,
# and a look is had after each thing claude says, thousands a second
LOOKS_APART = 0.1


def reached(asked: Destination) -> str:
    """A host at a port as the user is told of it, with what is at the
    port, so that they know what a yes opens."""
    use = PORT_USES.get(asked.port)
    return f"{asked.host} on port {asked.port}" + (f" ({use})" if use else "")


def question(asked: Destination) -> str:
    """The question about a host at a port, see QUESTION."""
    return QUESTION.format(reached=reached(asked))


class Hosts(Protocol):
    """The hosts at a port a request of the session waits for an answer
    about, and where the answer goes: see AskedHosts."""

    def waiting(self) -> list[Destination]: ...

    def answer(self, asked: Destination, allowed: bool | None) -> None: ...

    def answered(self) -> list[tuple[Destination, bool]]: ...

    def forget(self, name: str) -> bool: ...


class HostQuestions:
    """Puts each host that waits to the user, once, and gives their
    answer to what holds the request. With before, what is done ahead of
    a question that is new: what the session did up to it is written, so
    the question comes under the command it is of."""

    def __init__(
        self,
        hosts: Hosts,
        page: Page,
        asker: Asker,
        asked: Asked,
        interactive: bool,
        before: Callable[[], None],
    ):
        self._hosts = hosts
        self._page = page
        self._asker = asker
        self._asked = asked
        # Whether somebody is there to answer
        self._interactive = interactive
        self._before = before
        # The hosts that are being asked about, or will be. Taken from on
        # the thread of the questions once one is answered
        self._put: set[Destination] = set()
        self._putting = threading.Lock()
        # When the hosts that wait were last listed
        self._looked = -math.inf

    def look(self) -> None:
        """Have the user asked about each host that waits since the
        last look, no sooner than LOOKS_APART after it. New is not asked
        about as the list is made: one that is answered meanwhile is
        still on it, and is no new request."""
        now = time.monotonic()
        if now - self._looked < LOOKS_APART:
            return
        self._looked = now
        with self._putting:
            put = set(self._put)
        new = [host for host in self._hosts.waiting() if host not in put]
        if not new:
            return
        self._before()
        for host in new:
            if not self._interactive:
                self._hosts.answer(host, False)
                refused = f"REFUSED {reached(host)}: not allowed, nobody to ask"
                self._page.note(LABEL, refused)
                continue
            with self._putting:
                self._put.add(host)
            self._asked.then(functools.partial(self._ask, host))

    def _ask(self, host: Destination) -> None:
        """Ask whether the session may reach a host at a port, see the
        module. Anything but LET_THROUGH refuses it."""
        shown = reached(host)
        page = self._page
        try:
            page.put_about(LABEL, WAITS, page.said([shown]))
            page.note(LABEL, ANSWERED_BY)
            typed = self._asker.ask(question(host), ASKED_STYLE, typed_since=True)
            allowed = let_through(typed)
            self._hosts.answer(host, allowed)
            if allowed is None:
                said = f"not answered: the request for {shown} is refused"
            elif allowed:
                said = f"allowed {shown} until the session ends"
            else:
                said = f"REFUSED {shown} until the session ends"
                said += NOT_BY_YES if said_yes(typed) else ""
                said += f", {COMMAND} {FORGET} {host.file_name} takes it back"
            page.note(LABEL, said)
        finally:
            # Asked about again when a request waits for it again
            with self._putting:
                self._put.discard(host)

    def command(self, words: list[str]) -> None:
        """/hosts: the hosts the user answered about for the session, or
        with forget and a host at a port, the answer about it taken back:
        the next request for it is asked about again. The answers are the
        user's to give, and so to take back."""
        page = self._page
        if len(words) == 2 and words[0] == FORGET:
            name = words[1]
            if self._hosts.forget(name):
                said = f"forgot the answer about {name}, the next request for it is"
                page.note(LABEL, f"{said} asked about: what it opened stays open")
            else:
                page.note(LABEL, f"no answer about {name} to forget, see {COMMAND}")
            return
        if words:
            page.note(LABEL, TAKE_BACK)
            return
        answered = self._hosts.answered()
        if not answered:
            page.note(LABEL, "no host was allowed or refused in this session")
            return
        page.say(
            [
                labelled(LABEL, "the hosts answered about, until the session ends:"),
                *(
                    f"  {'allowed' if allowed else 'REFUSED'}  {asked.file_name}"
                    for asked, allowed in answered
                ),
                labelled(LABEL, TAKE_BACK),
            ]
        )
