"""What a job of GitHub Actions says where GitHub's public API shows it,
by workflow commands: an error of the job, which an annotation of it is
made of. The log of a job needs a login to be read, its annotations do
not. On the standard library alone, for the jobs that have nothing else.

Run after a step that failed and kept what it said, it says what of that
is of the failure as an error, why an image was not built or which checks
of make smoke failed:

  python3 test/ci_commands.py TITLE LOG"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path

# The most of the last lines of a log that are said, the most characters
# of a line, and of all of them: GitHub keeps the first 4,096 of a message
MOST_LINES = 20
MOST_OF_A_LINE = 300
MOST_SAID = 4000
# How a line starts that says something failed, a check of make smoke or a
# step of an image. The lines after it, up to the next check that passed,
# can say why: what the check wrote, or the launcher and docker as a
# session ended (see check and session of smoke/run.sh). No more than so
# many of them, the last, as a program ends on why it does.
_FAILED = re.compile(r"(?:#\d+ )?(?:FAIL|ERROR)\b")
_PASSED = "ok "
MOST_WHY = 10
# What docker says again of the step that failed, once all of them ended:
# its last lines, from its name to a rule. The lines of the Dockerfile the
# step is come after it, a step of thirty lines as thirty.
_STEP = " > ["
_RULE = "------"
# In the place of what is left out, of a line or between two of them
_LEFT_OUT = "..."
# What a terminal is told in a log: colours, and where to write
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def data(text: str) -> str:
    """Text as a workflow command's message takes it: a line break would
    end the command, and the rest of the line would be one of its own."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def as_property(text: str) -> str:
    """Text as a workflow command's property takes it, see data: a colon
    or a comma would end the property."""
    return data(text).replace(":", "%3A").replace(",", "%2C")


def of_the_failure(lines: Sequence[str]) -> list[int]:
    """Which lines of a log say what failed, then those of the step of an
    image that did, then which others can say why, see _FAILED and
    _STEP."""
    failed: list[int] = []
    step: list[int] = []
    # Of each that failed, the lines after it
    after: list[list[int]] = []
    # Where a line goes that is neither
    into: list[int] | None = None
    for number, line in enumerate(lines):
        if _FAILED.match(line):
            failed.append(number)
            after.append([])
            into = after[-1]
        elif line == _RULE or line.startswith(_PASSED):
            into = None
        else:
            if line.startswith(_STEP):
                into = step
            if into is not None:
                into.append(number)
    return [*failed, *step, *(n for why in after for n in why[-MOST_WHY:])]


def _short(line: str) -> str:
    """A line in no more than MOST_OF_A_LINE characters, without its
    middle when it is longer: docker says how a step ended after the whole
    of its command."""
    if len(line) <= MOST_OF_A_LINE:
        return line
    ends = MOST_OF_A_LINE // 3
    return f"{line[: MOST_OF_A_LINE - ends - len(_LEFT_OUT)]}{_LEFT_OUT}{line[-ends:]}"


def said_of(log: Path) -> str:
    """What a log says of why it ended in a failure: what failed, then
    why, then as many of the last lines, no more than MOST_SAID characters
    together, in the order of the log."""
    text = _ESCAPES.sub("", log.read_text(encoding="utf-8", errors="replace"))
    lines = [_short(line.rstrip()) for line in text.split("\n") if line.strip()]
    last = range(len(lines) - 1, max(-1, len(lines) - 1 - MOST_LINES), -1)
    left = MOST_SAID
    chosen: set[int] = set()
    for number in dict.fromkeys((*of_the_failure(lines), *last)):
        # Each as if the one before it was left out
        left -= len(lines[number]) + len(f"\n{_LEFT_OUT}\n")
        if left < 0:
            break
        chosen.add(number)
    said: list[str] = []
    for number in sorted(chosen):
        if said and number - 1 not in chosen:
            said.append(_LEFT_OUT)
        said.append(lines[number])
    return "\n".join(said)


def main(title: str, log: str) -> None:
    said = said_of(Path(log)) if Path(log).exists() else ""
    print(f"::error title={as_property(title)}::{data(said or 'it said nothing')}")


if __name__ == "__main__":
    main(*sys.argv[1:])
