"""/copy: a reply of claude's as the chat showed it, for the user to
paste.

A reply is written under the gutter, and at a terminal a line of it that
is longer than a row is cut into rows (see Page.said): what is copied
from the screen has the gutter on every row and a break in every long
line. /copy puts the reply on the clipboard instead, with the escape
that asks the terminal to (OSC 52, see Console.copy): kitty, iTerm2,
WezTerm, Ghostty, foot, Windows Terminal and eat take it, tmux in a
session the launcher started (see tmux.py). Whether a terminal took it is
not known, it says nothing back, and a shell buffer of Emacs or a file is
written no escape at all: so the text is written to a file of the user's
too, outside the project, whose path is said.

What is copied is cleaned of control characters and escapes first (see
clean): a reply is the session's to write, and a text pasted into a
shell could end its bracketed paste and run what follows. And bounded,
terminals take no more than about 100 kB of such an escape.

And it is what was shown: the text a reply was written from (see
ReplyStream), never one the screen did not have. Where the window left
some of a reply out (see Window of plain.py), what is copied is still
all of it, and the line that says where it went says so: it is pasted
by someone who read less than that. A reply the window left all of out
is not kept to copy."""

from __future__ import annotations

import os
import threading
from collections import deque
from collections.abc import Callable
from typing import NamedTuple, Protocol

from ...events import clean, flat
from ...files import private_dir, write_whole
from ..reply import MOST_TOLD, code_blocks
from ..said import is_number, picked
from ..terminal.page import Page

# The replies kept to copy, the latest, and of each as many characters,
# as many as are kept of one written from its pieces
MOST_REPLIES = 20
MOST_KEPT = MOST_TOLD
# Of what is copied, as many bytes as go on the clipboard through the
# escape: as base64 a third more, under the 100 kB terminals take
MOST_ESCAPED = 74_000
CODE = "code"
# What is said of a reply that is copied and was not shown whole
NOT_ALL_SHOWN = "NOT all of that reply was shown, it came faster than could be read"
# What is said of what is copied while a reply is being written: that one
# is kept once it is over, and the latest there is to copy is another
STILL_WRITTEN = "NOT the reply being written, that one can be copied once it is whole"


class Reply(NamedTuple):
    """A reply as kept to copy, with whether that is all of it, and
    whether the window left some of it out of what was shown."""

    text: str
    whole: bool
    cut: bool = False


class Replies:
    """The latest replies of claude's own as they were written, see
    ReplyStream: taken in by the thread that listens to claude, copied
    by the one that reads what the user types."""

    def __init__(self, most: int = MOST_REPLIES):
        self._kept: deque[Reply] = deque(maxlen=most)
        self._lock = threading.Lock()

    def take(self, text: str, whole: bool = True, cut: bool = False) -> None:
        """Keep a reply, no more of it than MOST_KEPT: with whether the
        text is all of it, and whether the window left some of it out of
        what was shown."""
        whole = whole and len(text) <= MOST_KEPT
        with self._lock:
            self._kept.append(Reply(text[:MOST_KEPT], whole, cut))

    def latest(self, back: int = 1) -> Reply | None:
        """The latest reply, or the one so many back from it (2 is the one
        before), none for one not kept."""
        with self._lock:
            return self._kept[-back] if 0 < back <= len(self._kept) else None


class Clipboard(Protocol):
    """What asks the terminal to put a text on its clipboard, see
    Console.copy."""

    def copy(self, text: str) -> bool: ...


class Copier:
    """/copy, see the module: the latest reply, /copy 2 the one before,
    /copy code the last block of code of the latest reply. Written to
    path too, none to write nowhere. Writing says whether a reply of
    claude's is being written, which is said: the latest is then not
    the one on the screen."""

    def __init__(
        self,
        page: Page,
        clipboard: Clipboard,
        replies: Replies,
        path: str | None,
        writing: Callable[[], bool] = lambda: False,
    ):
        self._page = page
        self._clipboard = clipboard
        self._replies = replies
        self._path = path
        self._writing = writing

    def copy(self, words: list[str]) -> None:
        """Copy what the words name, see the class."""
        code = words[:1] == [CODE]
        back = words[1:] if code else words
        if len(back) > 1 or (back and not is_number(back[0])):
            self._page.note("chat", "/copy [N] copies a reply, /copy code its code")
            return
        number = picked(back[0], MOST_REPLIES) if back else 1
        reply = None if number is None else self._replies.latest(number)
        if reply is None:
            none = "no such reply of claude's in this chat to copy"
            still = f", {STILL_WRITTEN}" if self._writing() else ""
            self._page.note("chat", none + still)
            return
        # Cleaned first, as it was before it was shown: the blocks of
        # code are then those the screen had
        text = clean(reply.text)
        if code:
            blocks = code_blocks(text)
            if not blocks:
                self._page.note("chat", "that reply has no block of code to copy")
                return
            text = blocks[-1]
        self._copied(text, "its code" if code else "the reply", reply)

    def _copied(self, text: str, what: str, reply: Reply) -> None:
        """Put a text on the clipboard and in the file, and say where it
        went, and what of the reply it is of was not kept or not shown."""
        lines = text.count("\n") + 1
        said = [f"{what}, {lines} line{'' if lines == 1 else 's'}"]
        if not reply.whole:
            said[0] += f" (its first {MOST_KEPT >> 20} MB)"
        if reply.cut:
            said.append(NOT_ALL_SHOWN)
        if self._writing():
            said.append(STILL_WRITTEN)
        fits = len(text.encode()) <= MOST_ESCAPED
        if fits and self._clipboard.copy(text):
            said.append("the terminal was asked to put it on the clipboard")
        elif not fits:
            said.append("too long for the terminal's clipboard")
        written = self._written(text)
        if written:
            said.append(f"written to {flat(written)}")
        elif len(said) == 1:
            said.append("not copied, there is no terminal to ask nor a file")
        self._page.note("chat", ", ".join(said))

    def _written(self, text: str) -> str | None:
        """The file the text was written to, none where it could not be."""
        if self._path is None:
            return None
        try:
            private_dir(os.path.dirname(self._path))
            write_whole(self._path, text)
        except OSError:
            return None
        return self._path
