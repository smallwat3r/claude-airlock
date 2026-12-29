"""Remote Control: a session driven from claude.ai or the Claude app, as
well as from its chat.

/remote-control has claude switch it on, over the pipe: the print mode a
chat runs claude in passes over the option of Claude Code's that does
(see remote_control of sandbox/claude_args.py), which the chat asks for
as it starts instead. Claude then reaches out to Anthropic, no port is
opened, and /remote-control off ends it, as the end of the session does.

It is a door, and closed until the user opens it: whoever is signed in
to their claude.ai account then prompts a session that may use its tools
without asking, and what is said in it goes there. So no setting of
claude-airlock's opens it for every session, it is said when it opens
whoever opened it, and the status names it from when claude says so
until the user ends it. Not until claude says that it ended: a process
of the session can write what claude says, and is not to have the user
take an open door for a closed one."""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from ...events import Who
from ...report.transcripts.told import remote_control_event
from ..pipe import Answer, Request
from ..said import given
from ..terminal.page import Page

NAMES = ("/remote-control", "/rc")
COMMAND = NAMES[0]
OFF = "off"
REQUEST = "remote_control"
# What the status names a session by that is driven from claude.ai too, and
# what a line about it starts with
REMOTE = "remote"
ENDS_IT = f"{COMMAND} {OFF} ends it"
# How claude says it is with Remote Control (bridge_state) once it is
# connected. Any other is said as claude says it, but for one that failed
# before it was on (see RemoteState.heard)
UP = frozenset({"ready", "connected"})
FAILED = "failed"
# Where claude.ai has its sessions. Claude gives the address, which a
# process of the session can write: one elsewhere is not shown for the
# user to open. That it is the address of this session is claude's word
_ADDRESS = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]{1,100}")
NO_ADDRESS = "https://claude.ai/code, by its name"


def address_of(said: object) -> str:
    """The address claude gives of a session it can be driven at, empty
    for what is none on claude.ai."""
    return said if isinstance(said, str) and _ADDRESS.fullmatch(said) else ""


class RemoteState:
    """Whether the session can be driven from claude.ai, and where: from
    when claude first says so until the user ended it. Changed is told
    when that changes, for the status to say so."""

    def __init__(self, page: Page, changed: Callable[[], object] = lambda: None):
        self._page = page
        self._changed = changed
        self.on = False
        self._address = ""
        # How claude last said it is with it
        self._state = ""

    @property
    def connected(self) -> bool:
        """Whether it is on and claude last said that it is connected."""
        return self.on and self._state in UP

    @property
    def where(self) -> str:
        """Where the session is driven from, and how that is ended."""
        return f"{self._address or NO_ADDRESS}, {ENDS_IT}"

    def heard(self, message: dict) -> None:
        """Take in how claude says it is with Remote Control, said when
        it is another than before."""
        state = given(message.get("state")) or "?"
        was, self._state = self._state, state
        if state in UP:
            if self.on and was and was not in UP:
                self._page.note_told(REMOTE, "connected again")
            self.opened()
        elif state != was and (self.on or state != FAILED):
            # One that failed before it was on is why claude refuses it,
            # which its answer says
            why = given(message.get("detail"))
            said = f"claude says of Remote Control: {state}"
            said += f", {why}" if why else ""
            self._page.note_told(REMOTE, f"{said}. {ENDS_IT}" if self.on else said)

    def opened(self, address: str | None = None) -> None:
        """It is on, at the address claude answered with, empty for none
        that is shown, None when this is not from its answer: said as a
        trace says it, once. Not through the window for what claude says (see
        Page.put_told), which a session can fill for the line to be left
        out: there is no more than one until the user ends it."""
        if address is not None:
            self._address = address
        if self.on:
            return
        self.on = True
        self._changed()
        event = remote_control_event("", time.time(), Who.CLAUDE)
        self._page.put(self._page.events([event]))

    def closed(self) -> None:
        """The user ended it."""
        self.on = False
        self._address = self._state = ""
        self._changed()


class RemoteControl:
    """/remote-control: has claude switch it on under the name of the
    sandbox, by which the user tells the session from others at
    claude.ai, or off, and says where the session is driven from."""

    def __init__(self, page: Page, state: RemoteState, request: Request, name: str):
        self._page = page
        self._state = state
        self._request = request
        self._name = name

    def command(self, words: list[str]) -> None:
        """/remote-control: switch it on or say where it is, or off."""
        if words == [OFF]:
            # Asked for whatever the chat takes it for
            self._request(REQUEST, self._ended, enabled=False)
        elif words:
            self._page.note(REMOTE, f"{COMMAND} switches it on, {ENDS_IT}")
        elif self._state.connected:
            self._page.note(REMOTE, self._state.where)
        else:
            self.start()

    def start(self, name: str = "") -> None:
        """Have claude switch it on, under a name when one is given."""
        self._request(REQUEST, self._started, enabled=True, name=name or self._name)

    def _started(self, answer: Answer) -> None:
        if not answer.ok:
            self._page.note(REMOTE, f"not switched on, claude says: {answer.reason}")
            return
        self._state.opened(address_of(answer.result.get("session_url")))
        self._page.note(REMOTE, self._state.where)

    def _ended(self, answer: Answer) -> None:
        if not answer.ok:
            self._page.note(REMOTE, f"not ended, claude says: {answer.reason}")
            return
        self._state.closed()
        self._page.note(REMOTE, "Remote Control is off")
