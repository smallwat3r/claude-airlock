"""The words of a shell command as shlex splits them, in a time that grows
with the length of the command and not with its square.

shlex adds to a word a character at a time, which takes the square of
the word's length, and a quoted span is one word with its blanks. A
command is the session's to write, a Bash call of its transcript or a
hook of the project's settings, and one quoted word of two megabytes took
a minute. So shlex reads no more than MOST_READ characters of a command,
and the rest is split on blanks."""

from __future__ import annotations

import shlex

# How much of a command shlex reads: up to there a quoted word takes no
# longer than as many short words, and it is far longer than a command a
# hook or a statusline runs, or most of those a session does
MOST_READ = 16 * 1024
_BLANKS = " \t\r\n"


def shell_words(command: str, punctuation: bool = False) -> list[str]:
    """The words of a command, as shlex.split gives them, or with
    punctuation as the shell reads them: &&, | and ; words of their own,
    and a # comment left out. Of no more than MOST_READ characters, cut
    at the last blank there, the rest split on blanks. Raises ValueError
    as shlex does where a quote is not closed, which the shell would not
    read, but where the cut left it open."""
    head, rest = _cut(command)
    lexer = shlex.shlex(head, posix=True, punctuation_chars=punctuation)
    lexer.whitespace_split = True
    if not punctuation:
        lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        if rest is None:
            raise
        words = head.split()
    return words if rest is None else words + rest.split()


def _cut(command: str) -> tuple[str, str | None]:
    """A command as what shlex reads of it and the rest, none for no rest:
    no more than MOST_READ characters, up to the last blank there where
    there is one, so that no word is cut in two by it."""
    if len(command) <= MOST_READ:
        return command, None
    head = command[:MOST_READ]
    at = max(map(head.rfind, _BLANKS))
    if at <= 0:
        at = MOST_READ
    return command[:at], command[at:]
