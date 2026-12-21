"""/rewind: the files claude changed put back as they were before a prompt
of this chat, as Claude Code's own /rewind does with the code.

Claude Code keeps what each file was before each prompt when it is told
to in print mode (see FILE_CHECKPOINTS of sandbox/session.py), by the id
the prompt was given under: the chat gives each prompt one, see
Chat._send. Asked (rewind_files), it says first which files would change
and how much, and puts them back once the user said yes. The
conversation goes on as it is: claude is not told, and what it said of
those files is still what it remembers.

Claude Code can leave some files as they are: it does not write through
a link, nor to a file it could not back up. It says how many and not
which, and so does the chat, before and after.

Claude answers at once, and the chat waits for each answer no longer
than ANSWER_WAIT. Asked to put the files back and given no answer in
that time, it does not know whether they were: the request was sent,
and that is what it says, and what claude answers later is said when it
does."""

from __future__ import annotations

import queue
import threading
from collections import deque
from collections.abc import Callable
from typing import NamedTuple

from ...events import flat, labelled
from ...report.transcripts.entries import counted
from ..pipe import ANSWER_DUE, Answer, Request
from ..said import given, picked
from ..terminal.page import Page
from ..terminal.screen import Prompt, as_prompt
from ..turn import Turns
from .local import Taken

# The prompts kept to rewind to, the latest, and of those how many are
# offered at once
MOST_PROMPTS = 100
OFFERED = 10
# Of a prompt as it is offered, and of the files said to change, the
# first so many
PROMPT_SHOWN = 100
MOST_FILES_SHOWN = 20
# Seconds claude is given to answer, which it does at once
ANSWER_WAIT = ANSWER_DUE
# What is said once the files were put back, and what of a request to put
# them back that claude has not answered: it was sent, so they may be
PUT_BACK = "files put back, the conversation goes on as it is"
# And when claude left some of them, so many, as they are
NOT_ALL_PUT_BACK = (
    "NOT ALL files put back, {:,} left as is (a link, or no good backup),"
    " the conversation goes on as it is"
)
NOT_KNOWN = (
    "claude did not answer: it is NOT KNOWN whether the files were put back,"
    " what it answers is said if it does"
)
REWIND_WHICH = as_prompt(
    "rewind the files to before which, by its number (none: Enter): "
)
REWIND_SURE = as_prompt("put these files back as they were? [y/N] ")


class Sent(NamedTuple):
    """A prompt as it was sent: the id it was given under, and its
    first line."""

    id: str
    line: str


class Prompts:
    """The prompts of this chat that claude was given, the latest
    MOST_PROMPTS: sent and asked for by the thread that reads the user,
    the one thread that touches them. The user's own, not what the chat
    sends claude itself (see Chat._send_own), which is nothing to put
    the files back to before."""

    def __init__(self, most: int = MOST_PROMPTS):
        self._sent: deque[Sent] = deque(maxlen=most)

    def sent(self, prompt_id: str, text: str) -> None:
        """Keep a prompt claude was given, under the id it was given."""
        first = text.strip().splitlines()[0] if text.strip() else ""
        self._sent.append(Sent(prompt_id, flat(first)[:PROMPT_SHOWN]))

    def latest(self, most: int = OFFERED) -> list[Sent]:
        """The latest of them, the latest first."""
        return list(reversed(self._sent))[:most]


class Waited:
    """The answer to one request, waited for by the thread that asked
    and told by the one that listens to claude: given to who waits while
    they do, and to late once they no longer do, whichever comes first.
    Under a lock: an answer that comes as the wait ends is given to one
    of the two, never to neither."""

    def __init__(self, late: Callable[[Answer], None]):
        self._late = late
        self._answers: queue.Queue[Answer] = queue.Queue(maxsize=1)
        self._waiting = True
        self._lock = threading.Lock()

    def told(self, answer: Answer) -> None:
        """Take in the answer."""
        with self._lock:
            if self._waiting:
                self._answers.put_nowait(answer)
                return
        self._late(answer)

    def within(self, seconds: float) -> Answer | None:
        """The answer once it came, none when it did not within so many
        seconds: it is then told to late if it comes."""
        try:
            return self._answers.get(timeout=seconds)
        except queue.Empty:
            with self._lock:
                self._waiting = self._answers.full()
            return self._answers.get_nowait() if self._waiting else None


def _no_backup_said(dry: dict) -> str:
    """How many files claude has no good backup of, and leaves as they
    are, as it says when it is asked what would be put back: empty for
    none."""
    left = counted(dry.get("skippedForFailedBackup"))
    return f"{left:,} left as is (no good backup)" if left else ""


def _put_back_said(result: dict) -> str:
    """What is said of the files claude put back, by what it gave: with
    how many it left as they are, those it had no good backup of counted
    among them (skippedLinks)."""
    left = counted(result.get("skippedLinks"))
    return NOT_ALL_PUT_BACK.format(left) if left else PUT_BACK


def _unsaid(_answer: Answer) -> None:
    """What claude answered late to what putting the files back would
    do: nothing was put back, and nothing is said of it."""


class Rewind:
    """/rewind, see the module: given the prompts sent, the turns, what
    asks claude (see Chat._request) and what reads a line from the user
    (see Chat._read_line)."""

    def __init__(
        self,
        page: Page,
        prompts: Prompts,
        turns: Turns,
        request: Request,
        read: Callable[[Prompt], str | Taken | None],
    ):
        self._page = page
        self._prompts = prompts
        self._turns = turns
        self._request = request
        self._read = read

    def rewind(self, words: list[str]) -> None:
        """Put the files back as they were before a prompt picked from
        the latest, once the user saw which would change and said yes.
        Not while a turn runs: claude would go on changing them. Asked
        again before they are put back, the user took their time to
        answer twice and claude starts a turn on its own when a subagent
        ends."""
        if words:
            self._page.note("chat", "/rewind takes no words, it asks which prompt")
            return
        if self._turns.running:
            self._page.note("chat", "not while a turn runs")
            return
        offered = self._prompts.latest()
        if not offered:
            self._page.note("chat", "no prompt of this chat to rewind the files to")
            return
        width = len(str(len(offered)))
        self._page.say(
            [
                labelled("chat", "the latest prompts of this chat:"),
                *(
                    f"  {number:>{width}}. {sent.line}"
                    for number, sent in enumerate(offered, 1)
                ),
            ]
        )
        number = picked(self._answer(REWIND_WHICH), len(offered))
        if number is None:
            return
        prompt = offered[number - 1]
        dry = self._asked(prompt.id, dry_run=True)
        if dry is None:
            return
        files = dry.get("filesChanged")
        listed = files if isinstance(files, list) else []
        changed = [path for path in listed if isinstance(path, str)]
        if not changed:
            left = _no_backup_said(dry)
            none = "no file claude changed since then to put back"
            self._page.note("chat", f"nothing to put back, {left}" if left else none)
            return
        self._page.say(self._changed_lines(changed, dry))
        if self._answer(REWIND_SURE).lower() not in ("y", "yes"):
            self._page.note("chat", "nothing put back")
            return
        if self._turns.running:
            self._page.note("chat", "nothing put back: a turn runs now")
            return
        done = self._asked(prompt.id)
        if done is not None:
            self._page.note("chat", _put_back_said(done))

    def _answer(self, prompt: Prompt) -> str:
        """A line typed for a question of /rewind's, empty for none. A
        question claude puts meanwhile takes the place of this one until
        it is answered, see Resume._picked."""
        try:
            typed = self._read(prompt)
            while typed is Taken.ANSWER:
                typed = self._read(prompt)
        except KeyboardInterrupt:
            return ""
        return (typed or "").strip()

    def _changed_lines(self, changed: list[str], dry: dict) -> list[str]:
        """What /rewind says of the files that would be put back: how
        many, the lines that would come back and go, the first of them,
        and how many claude has no good backup of, which it does not
        name."""
        sizes = [
            f"{sign}{count}"
            for sign, key in (("+", "insertions"), ("-", "deletions"))
            if (count := counted(dry.get(key))) is not None
        ]
        many = f"{len(changed)} file{'' if len(changed) == 1 else 's'}"
        heading = f"{many} would be put back" + (
            f" ({' '.join(sizes)})" if sizes else ""
        )
        shown = changed[:MOST_FILES_SHOWN]
        more = len(changed) - len(shown)
        left = _no_backup_said(dry)
        return [
            labelled("chat", f"{heading}:"),
            *(f"  {given(path)}" for path in shown),
            *([f"  and {more} more"] if more else []),
            *([f"  {left}"] if left else []),
        ]

    def _asked(self, prompt_id: str, dry_run: bool = False) -> dict | None:
        """Ask claude to put the files back, or what that would do, and
        wait for its answer: what it says, none when it could not, which
        is said. And none when it did not answer in time. Asked what
        that would do, nothing was put back. Asked to do it, whether it
        did is not known, which is said, and what it answers later is
        said then, see _said_late."""
        waited = Waited(_unsaid if dry_run else self._said_late)
        more = {"dry_run": True} if dry_run else {}
        asked = self._request(
            "rewind_files", waited.told, user_message_id=prompt_id, **more
        )
        if not asked:
            return None
        answer = waited.within(ANSWER_WAIT)
        if answer is None:
            unanswered = "claude did not answer, nothing put back"
            self._page.note("chat", unanswered if dry_run else NOT_KNOWN)
            return None
        return self._put_back(answer)

    def _put_back(self, answer: Answer) -> dict | None:
        """What claude gave with an answer that says the files can be
        put back, or were: none for one that says otherwise, which is
        said with its reason."""
        if not answer.ok or answer.result.get("canRewind") is not True:
            reason = answer.refused(answer.result.get("error"))
            self._page.note("chat", f"nothing put back: {reason}")
            return None
        return answer.result

    def _said_late(self, answer: Answer) -> None:
        """Say what claude answered to a request to put the files back
        once nobody waited for it any more: whether it did was said not
        to be known."""
        done = self._put_back(answer)
        if done is not None:
            said = _put_back_said(done)
            self._page.note("chat", f"claude answered /rewind late: {said}")
