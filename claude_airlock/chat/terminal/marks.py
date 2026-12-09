"""The marks a terminal is given of the lines the user enters at the
prompt, as a shell gives them of its commands: where the prompt of a line
starts and where it ends, where what comes of the line starts, and once
that is over whether it went well. A terminal that knows them goes from
one prompt to the next, tmux in its copy mode (previous-prompt), and eat
shows in its margin how each went.

Two kinds are known. FinalTerm's, OSC 133, which tmux, kitty, WezTerm,
Ghostty, iTerm2, foot and Windows Terminal take, and other terminals pass
over. And eat's own, OSC 51 with an e, which it takes instead. The
console of Linux shows either as text, and so does a shell buffer of
Emacs, which no escape is written to (see Console). What the session
writes is cleaned of escapes (see clean), so it cannot mark a line
itself."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


def _osc(command: str) -> str:
    """An operating system command, ended as a string is."""
    return f"\x1b]{command}\x1b\\"


@dataclass(frozen=True)
class Marks:
    """What is written where a line entered starts its prompt, where
    that prompt ends and what was typed starts, and where what comes of
    the line starts. Nothing for a terminal given none."""

    prompt: str = ""
    typed: str = ""
    ran: str = ""
    # Where what came of it is over, with how it went, see over
    ended: str = ""

    def over(self, ok: bool) -> str:
        """What is written once what came of a line is over: the status
        a shell would give a command that went well or not."""
        return self.ended.format(status=0 if ok else 1)


NO_MARKS = Marks()
FINAL_TERM = Marks(_osc("133;A"), _osc("133;B"), _osc("133;C"), _osc("133;D;{status}"))
# Eat shows how a command went in the margin of its prompt once the
# prompt after it is marked. The prompt the user is back at is not marked,
# it is written again each time something comes above it: an empty one
# is, where the cursor is, and eat puts no mark in the margin for an
# empty prompt
EAT = Marks(
    _osc("51;e;B"),
    _osc("51;e;C"),
    _osc("51;e;G"),
    _osc("51;e;H;{status}") + _osc("51;e;B") + _osc("51;e;C"),
)


def marks_for(environ: Mapping[str, str]) -> Marks:
    """The marks the terminal a chat runs at takes, by what it says of
    itself. FinalTerm's in tmux, which takes them, in eat too: tmux
    passes no mark on to it. None at the console of Linux."""
    if environ.get("TMUX"):
        return FINAL_TERM
    if "eat" in environ.get("INSIDE_EMACS", "").split(","):
        return EAT
    if environ.get("TERM") == "linux":
        return NO_MARKS
    return FINAL_TERM
