"""What a job of GitHub Actions says where GitHub's public API shows it,
by workflow commands: an error of the job, which an annotation of it is
made of. The log of a job needs a login to be read, its annotations do
not. On the standard library alone, for the jobs that have nothing else.

Run after a step that failed and kept what it said, it says the last
lines of that as an error, which has why an image was not built:

  python3 test/ci_commands.py TITLE LOG"""

from __future__ import annotations

import re
import sys
from collections import deque
from pathlib import Path

# The most lines of a log that are said, and the most characters of each
MOST_LINES = 20
MOST_OF_A_LINE = 300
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


def last_lines(log: Path) -> str:
    """The last lines of a log that say something."""
    with log.open(encoding="utf-8", errors="replace") as lines:
        plain = (_ESCAPES.sub("", line).rstrip() for line in lines)
        last = deque((line for line in plain if line.strip()), MOST_LINES)
    return "\n".join(line[:MOST_OF_A_LINE] for line in last)


def main(title: str, log: str) -> None:
    said = last_lines(Path(log)) if Path(log).exists() else ""
    print(f"::error title={as_property(title)}::{data(said or 'it said nothing')}")


if __name__ == "__main__":
    main(*sys.argv[1:])
