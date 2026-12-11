"""What claude thinks, shown as a summary of it: /thinking off, live and on.

In print mode claude tells its thinking with no text, unless it is asked
for a summary (set_max_thinking_tokens with a thinking_display, which
leaves the budget of thinking as it is). Asked for none, Claude Code asks
for the notes claude writes between its calls instead, which are short
where a summary is long. The notes come with a summary too, and are
shown either way (see NOTE of reply.py).

/thinking live asks for a summary, its latest sentences shown above the
prompt for a while alone (see glimpse.py): at a terminal, where those
rows are written again in their place, nowhere else. A chat starts so
there, unless CLAUDE_AIRLOCK_THINKING says otherwise, and with the notes
alone anywhere else. /thinking on asks for the same summary, written as
a reply is, dimmed under a line of its own (see THOUGHT of reply.py).
/thinking off asks for none. A switch to a
summary or from one changes what the model is asked, which has the next
request read the conversation anew rather than from the cache: not one
between live and on, which ask for the same."""

from __future__ import annotations

from ...settings import ThinkingShown
from ..pipe import Answer, OnAnswer, Request
from ..reply import ReplyStream
from ..terminal.page import Page

REQUEST = "set_max_thinking_tokens"
SUMMARIZED = "summarized"
OMITTED = "omitted"
# What /thinking takes, and what each shows
WORDS = {
    "off": ThinkingShown.NOTES,
    "live": ThinkingShown.LIVE,
    "on": ThinkingShown.WHOLE,
}
# What is said of each
SAID = {
    ThinkingShown.NOTES: "claude's thinking is not shown, its progress notes are",
    ThinkingShown.LIVE: (
        "claude's thinking is shown live, its latest above the prompt for a while"
    ),
    ThinkingShown.WHOLE: "claude's thinking is shown, as a summary",
}
LIVE_NOWHERE = (
    "claude's thinking is shown live at a terminal only, /thinking on writes it"
)


class Thinking:
    """What of claude's thinking is shown, which the replies show while
    it is (see ReplyStream.thinking), and what asks claude for it: as
    chosen from the start."""

    def __init__(
        self,
        page: Page,
        replies: ReplyStream,
        request: Request,
        chosen: ThinkingShown = ThinkingShown.LIVE,
    ):
        self._page = page
        self._replies = replies
        self._request = request
        self._chosen = chosen
        # How many times claude was asked what to tell of its thinking:
        # the answer to the latest alone is acted on, see _ask
        self._asked = 0

    def start(self) -> None:
        """Ask for the summary or the notes as the chat starts, not waited
        for: what was asked for is shown unless claude refuses it, which
        is said. Live where it cannot be, the notes alone: the default,
        which is so everywhere but at a terminal, nothing to say of it."""
        chosen = self._chosen
        if chosen is ThinkingShown.LIVE and not self._page.redrawn:
            chosen = ThinkingShown.NOTES
        self._replies.thinking = chosen
        if chosen is ThinkingShown.NOTES:
            self._ask(False, self._notes_refused, waited=False)
        else:
            self._ask(True, self._refused, waited=False)

    def command(self, words: list[str]) -> None:
        """/thinking: say what of it is shown, or show it otherwise."""
        shown = self._replies.thinking
        if len(words) != 1 or words[0] not in WORDS:
            self._page.note("chat", f"{SAID[shown]}, /thinking off, live or on")
            return
        wanted = WORDS[words[0]]
        if wanted is ThinkingShown.LIVE and not self._page.redrawn:
            self._page.note("chat", LIVE_NOWHERE)
            return
        if wanted is ThinkingShown.NOTES:
            # At once, whatever claude answers: what it still sends is
            # not shown
            self._replies.thinking = wanted
            self._page.note("chat", SAID[wanted])
            self._ask(False, self._notes_refused)
        elif shown is not ThinkingShown.NOTES:
            # A summary is asked for already
            self._replies.thinking = wanted
            self._page.note("chat", SAID[wanted])
        else:
            self._ask(True, lambda response: self._shown(response, wanted))

    def _ask(self, show: bool, on_answer: OnAnswer, waited: bool = True) -> None:
        """Ask claude for a summary of its thinking, or for none, and
        have its answer told. Not once it was asked again since: /thinking
        on then off, entered before the first answer comes, would else
        have that answer show a summary claude was last asked not to
        make."""
        self._asked += 1
        asked = self._asked

        def latest(answer: Answer) -> None:
            if asked == self._asked:
                on_answer(answer)

        display = SUMMARIZED if show else OMITTED
        self._request(REQUEST, latest, waited=waited, thinking_display=display)

    def _shown(self, answer: Answer, wanted: ThinkingShown) -> None:
        """Take in claude's answer to /thinking live or on."""
        if not answer.ok:
            self._refused(answer)
            return
        self._replies.thinking = wanted
        self._page.note("chat", SAID[wanted])

    def _refused(self, answer: Answer) -> None:
        """Say that claude did not take the summary it was asked for, if
        it did not: the thinking is then not shown."""
        if answer.ok:
            return
        self._replies.thinking = ThinkingShown.NOTES
        self._page.note("chat", f"claude's thinking is not shown: {answer.reason}")

    def _notes_refused(self, answer: Answer) -> None:
        """Say that claude did not take being asked for no summary, if it
        did not: the notes may not come, the thinking is not shown."""
        if answer.ok:
            return
        self._page.note(
            "chat", f"claude's progress notes not asked for: {answer.reason}"
        )
