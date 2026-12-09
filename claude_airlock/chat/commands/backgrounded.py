"""What claude runs besides its turn, as the user has a say in it: /bg
sends what claude waits on to the background, as Ctrl+B does in Claude
Code's own UI, and /stop stops a task of claude's.

Both are claude's to do, asked over the pipe (background_tasks and
stop_task). Claude answers that it stopped a task of any id, one it does
not know too: so only a task claude said it started is offered, by its
number in a list or, of a subagent, by what its lines are tied by (a2),
and only its id is asked about, see Tasks.listed."""

from __future__ import annotations

import re
from collections.abc import Callable

from ...events import flat, labelled
from ..pipe import Request
from ..said import given, is_number
from ..tasks import Task, Tasks
from ..terminal.page import Page
from ..terminal.screen import Prompt, as_prompt
from .local import Taken

STOP_WHICH = as_prompt("stop which, by its number (none: Enter): ")
# What a subagent is named by at /stop, as its lines are tied by it
_AGENT = re.compile(r"\[?(a\d{1,9})\]?")


def _listed(task: Task) -> str:
    """A task as /stop lists it: what its lines are tied by when it is a
    subagent, what it is to do, and whether claude waits on it."""
    named = task.named or "a task claude did not name"
    link = f"[{task.link}] " if task.link else ""
    waits = ", claude waits on it" if task.waited else ""
    return f"{link}{named}{waits}"


class Background:
    """/bg and /stop, see the module: given what asks claude (see
    Chat._request) and what reads a line from the user (see
    Chat._read_line)."""

    def __init__(
        self,
        page: Page,
        tasks: Tasks,
        request: Request,
        read: Callable[[Prompt], str | Taken | None],
    ):
        self._page = page
        self._tasks = tasks
        self._request = request
        self._read = read

    def background(self, words: list[str]) -> None:
        """/bg: send what claude waits on to the background, a command
        or a subagent, for claude to go on meanwhile."""
        if words:
            self._page.note("chat", "/bg takes no words")
            return
        if not any(task.waited for _, task in self._tasks.listed()):
            self._page.note(
                "chat", "claude waits on no command or subagent that /bg can move"
            )
            return
        self._request("background_tasks", self._backgrounded)

    def _backgrounded(self, response: dict) -> None:
        if response.get("subtype") != "success":
            reason = given(response.get("error")) or "claude refused"
            self._page.note("chat", f"nothing sent to the background: {reason}")

    def stop(self, words: list[str]) -> None:
        """/stop: stop a task of claude's, picked from those that run or,
        of a subagent, named by what its lines are tied by."""
        listed = self._tasks.listed()
        if not listed:
            self._page.note("chat", "no task of claude's runs to stop")
            return
        if len(words) > 1:
            self._page.note("chat", "/stop stops one task, /stop a2 a subagent")
            return
        if words:
            named = _AGENT.fullmatch(words[0])
            link = named[1] if named else ""
            found = [(task_id, task) for task_id, task in listed if task.link == link]
            if not link or not found:
                said = flat(words[0])[:20]
                self._page.note("chat", f"no subagent {said} runs, /stop lists them")
                return
            self._stopped(*found[0])
            return
        picked = self._picked(listed)
        if picked is not None:
            self._stopped(*picked)

    def _picked(self, listed: list[tuple[str, Task]]) -> tuple[str, Task] | None:
        """Ask which of the tasks that run is to be stopped, by a
        number. A question claude puts meanwhile takes the place of this
        one until it is answered, see Resume._picked."""
        width = len(str(len(listed)))
        self._page.say(
            [
                labelled("chat", "the tasks of claude's that run:"),
                *(
                    f"  {number:>{width}}. {_listed(task)}"
                    for number, (_, task) in enumerate(listed, 1)
                ),
            ]
        )
        try:
            typed = self._read(STOP_WHICH)
            while typed is Taken.ANSWER:
                typed = self._read(STOP_WHICH)
        except KeyboardInterrupt:
            return None
        number = (typed or "").strip()
        if not is_number(number) or not 1 <= int(number) <= len(listed):
            return None
        return listed[int(number) - 1]

    def _stopped(self, task_id: str, task: Task) -> None:
        """Ask claude to stop a task, said once it answered: how it
        ended is said as claude tells it, see Notices."""

        def answered(response: dict) -> None:
            if response.get("subtype") == "success":
                self._page.note("chat", f"claude was asked to stop: {_listed(task)}")
            else:
                reason = given(response.get("error")) or "claude refused"
                self._page.note("chat", f"not stopped: {reason}")

        self._request("stop_task", answered, task_id=task_id)
