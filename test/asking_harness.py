"""What the checks of the questions of --line-mode share: one who asks, at a
terminal or answered at once, and what claude asks about."""

from __future__ import annotations

import io
import time
from collections.abc import Callable

from chat_harness import PATIENCE, page

from claude_airlock.chat import asking
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal.page import Page
from claude_airlock.report.layout import PLAIN, Layout, Style


def an_asker(
    shown: Page | None = None,
    screen: console.Console | None = None,
    gone: bool = False,
    removals: bool = False,
) -> asking.Asker:
    """An asker for the project /p, writing to a page and reading at a
    console that are nowhere unless given, with someone to ask unless
    they are gone, who lets removals run unasked or not."""
    screen = screen or console.Console("/nowhere")
    return asking.Asker(
        shown or page(),
        screen,
        "/p",
        lambda: gone,
        lambda: None,
        lambda: removals,
    )


# A question claude asks as Claude Code has it, with a header and options
AUTH = {
    "question": "Which auth method should the API use?",
    "header": "Auth method",
    "options": [
        {"label": "OAuth", "description": "Delegated login through a provider"},
        {"label": "API keys", "description": "Static keys in the environment"},
    ],
}
# A question claude asks for a quantity, as Claude Code 2.1.335 has it
SLIDES = {
    "question": "How many slides should the deck have?",
    "header": "Slides",
    "kind": "number",
    "description": "Count the title slide too.",
    "min": 3,
    "max": 20,
    "step": 1,
    "defaultValue": 8,
    "unit": "slides",
}


def waited(until: Callable[[], bool]) -> None:
    """Wait for something to be so, no longer than PATIENCE."""
    patience = time.perf_counter() + PATIENCE
    while not until() and time.perf_counter() < patience:
        time.sleep(0.01)
    assert until()


class AskerTest:
    """One who asks the user what claude asks."""

    def asker(self, answers: list[str | None]) -> asking.Asker:
        """One whose questions are answered at once, with what is given.
        What each asked, with the rows written with it as they are with
        so many more waiting to be asked as waiting says, and whether its
        answer is a line typed since, see Asker.ask."""
        asker = an_asker()
        self.asked: list[str] = []
        self.about: list[list[str]] = []
        self.typed_since: list[bool] = []
        self.stays: list[bool] = []
        self.waiting = 0

        def ask(
            prompt: str,
            style: Style = PLAIN,
            typed_since: bool = False,
            about: asking.About | None = None,
            stays: asking.Stays = asking.stay,
            over: asking.Over | None = None,
        ) -> str | None:
            self.asked.append(prompt)
            # Its rows first, as Asker.ask has them: laying them out can
            # write it into the scroll
            self.about.append(list(about(self.waiting)) if about else [])
            self.typed_since.append(typed_since)
            self.stays.append(stays())
            answer = answers.pop(0)
            if over:
                # Let go of once it has its answer, as Asker.ask has it
                question = asking.Question()
                question.answer(answer)
                over(question)
            return answer

        asker.ask = ask  # type: ignore[method-assign]
        return asker

    def at_a_terminal(self) -> tuple[asking.Asker, console.Console, io.StringIO]:
        """An asker at a terminal where what is typed is seen, a line
        being read there at the usual prompt, and what is written."""
        out = io.StringIO()
        screen = console.Console("/nowhere", out=out, columns=lambda: 80)
        screen.interactive = screen._redrawn = True
        screen._usual = screen._reading = "> "
        shown = Page(screen, Layout())
        asker = an_asker(shown, screen)
        return asker, screen, out

    def request(self, **more) -> dict:
        return {"tool_name": "Bash", "input": {"command": "git status"}, **more}
