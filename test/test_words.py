"""The words of a shell command, see words.py."""

from __future__ import annotations

import shlex
import time

import pytest

from claude_airlock import words


@pytest.mark.parametrize(
    "command",
    [
        "make all",
        "git commit -m 'fix the build'",
        'echo "a b" c\\ d',
        "ls&&pwd # not a comment to shlex.split",
        "  ",
    ],
)
def test_a_command_is_split_as_shlex_splits_it(command: str):
    assert words.shell_words(command) == shlex.split(command)


def test_with_punctuation_the_words_are_those_the_shell_reads():
    said = words.shell_words("make&&ls|wc -l # how many", punctuation=True)
    assert said == ["make", "&&", "ls", "|", "wc", "-l"]


def test_a_quote_not_closed_is_said_as_shlex_says_it():
    for punctuation in (False, True):
        with pytest.raises(ValueError, match="No closing quotation"):
            words.shell_words('echo "not closed', punctuation)


def test_past_what_shlex_reads_the_words_are_split_on_blanks(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(words, "MOST_READ", 20)
    # Cut at the last blank within the bound, no word cut in two by it
    said = words.shell_words("echo 'a b' tools/run.sh 'c d'")
    assert said == ["echo", "a b", "tools/run.sh", "'c", "d'"]
    # A quote the cut leaves open is the cut's, not the command's
    said = words.shell_words("echo 'a b c d e f g h i'")
    assert said == ["echo", "'a", "b", "c", "d", "e", "f", "g", "h", "i'"]
    # Nor is a word with no blank in what is read
    assert words.shell_words("x" * 30) == ["x" * 20, "x" * 10]


def took(command: str) -> float:
    """The seconds the words of a command take to split."""
    began = time.monotonic()
    words.shell_words(command)
    return time.monotonic() - began


def test_a_quoted_word_takes_no_longer_than_as_many_short_words():
    # shlex builds a word a character at a time, and a quoted span is one
    # word with its blanks: one of 2 MB took it a minute. What it is still
    # given of one takes some times longer than short words on CI's macOS
    # runner, for each character it copies the word
    short = "a " * 1_000_000
    quoted, plain = f'echo "{short}"', f"echo {short}"
    assert any(took(quoted) < 10 * took(plain) for _ in range(3))
