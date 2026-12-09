"""/btw: a question claude answers aside, from what the conversation
holds, without adding either to it: while a turn runs too, which goes on
meanwhile. Claude's own /btw is not there in its print mode, the request
is (side_question). The answer is claude's word, written as a reply is,
under a line of its own that says it is aside, see ASIDE of reply.py."""

from __future__ import annotations

import time
from collections.abc import Callable

from ...events import Event, Who
from ..pipe import Request
from ..reply import ASIDE, said_whole
from ..said import given
from ..terminal.page import Page


class Asides:
    """Asks claude the questions of /btw and writes the answers: given
    what asks claude (see Chat._request), and what has a reply that is
    being written make way for what else is written, see
    ReplyStream.make_way."""

    def __init__(self, page: Page, request: Request, make_way: Callable[[], None]):
        self._page = page
        self._request = request
        self._make_way = make_way

    def ask(self, words: list[str]) -> None:
        """Ask what follows /btw, given whole as one word."""
        question = words[0] if words else ""
        if not question:
            self._page.note("chat", "/btw QUESTION asks claude aside, kept out of it")
            return
        # Before it is asked, the answer may come at once
        self._page.note("chat", "asked aside, the answer comes when claude has it")
        self._request("side_question", self._answered, question=question)

    def _answered(self, response: dict) -> None:
        """Write what claude answered aside, or why it did not. One that
        Claude Code wrote in the model's place (synthetic) is said to be
        so."""
        if response.get("subtype") != "success":
            reason = given(response.get("error")) or "claude refused"
            self._page.note("chat", f"no answer aside: {reason}")
            return
        told = response.get("response")
        answer = told.get("response") if isinstance(told, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            self._page.note("chat", "claude gave no answer aside")
            return
        self._make_way()
        if isinstance(told, dict) and told.get("synthetic") is True:
            self._page.note("chat", "said by Claude Code, not by the model:")
        said = Event(time.time(), Who.CLAUDE, ASIDE.what, [], {"text": answer})
        self._page.put(said_whole(self._page, said, ASIDE))
