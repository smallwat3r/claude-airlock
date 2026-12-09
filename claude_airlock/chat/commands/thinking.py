"""What claude thinks, shown as a summary of it: /thinking on and off.

In print mode claude tells its thinking with no text, unless it is asked
for a summary (set_max_thinking_tokens with a thinking_display, which
leaves the budget of thinking as it is). A chat asks for one as it
starts, and writes it as a reply is written, dimmed under a line of its
own, see THOUGHT of reply.py. /thinking off asks for none, and none is
shown from then on."""

from __future__ import annotations

from ..pipe import Answer, Request
from ..reply import ReplyStream
from ..said import given
from ..terminal.page import Page

REQUEST = "set_max_thinking_tokens"
SUMMARIZED = "summarized"
OMITTED = "omitted"
# What /thinking takes, and whether each shows the thinking
WORDS = {"on": True, "off": False}


class Thinking:
    """Whether claude's thinking is shown, which the replies write while
    it is (see ReplyStream.thinking), and what asks claude for it."""

    def __init__(self, page: Page, replies: ReplyStream, request: Request):
        self._page = page
        self._replies = replies
        self._request = request

    def start(self) -> None:
        """Ask for the summary as the chat starts, not waited for: the
        thinking is shown unless claude refuses it, which is said."""
        self._replies.thinking = True
        self._ask(True, self._refused, waited=False)

    def command(self, words: list[str]) -> None:
        """/thinking: say whether it is shown, or show it or not."""
        if len(words) != 1 or words[0] not in WORDS:
            shown = "shown" if self._replies.thinking else "not shown"
            self._page.note(
                "chat", f"claude's thinking is {shown}, /thinking on or off"
            )
            return
        if not WORDS[words[0]]:
            # At once, whatever claude answers: what it still sends is
            # not shown
            self._replies.thinking = False
            self._ask(False, self._refused)
            self._page.note("chat", "claude's thinking is not shown")
            return
        self._ask(True, self._shown)

    def _ask(self, show: bool, on_answer: Answer, waited: bool = True) -> None:
        display = SUMMARIZED if show else OMITTED
        self._request(REQUEST, on_answer, waited=waited, thinking_display=display)

    def _shown(self, response: dict) -> None:
        """Take in claude's answer to /thinking on."""
        if response.get("subtype") != "success":
            self._refused(response)
            return
        self._replies.thinking = True
        self._page.note("chat", "claude's thinking is shown, as a summary")

    def _refused(self, response: dict) -> None:
        """Say that claude did not take what it was asked for, if it did
        not: the thinking is then not shown."""
        if response.get("subtype") == "success":
            return
        self._replies.thinking = False
        reason = given(response.get("error")) or "claude refused"
        self._page.note("chat", f"claude's thinking is not shown: {reason}")
