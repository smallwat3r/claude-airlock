"""What the page's types say of the API's answers (types.d.ts), held to
what the dashboard gives: where a value is one of a few words, the words
are those of the enum it is of. The page is checked against its types
alone, so a word added here and not there would be one it knows nothing
of, and one taken away one it still waits for."""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable

import pytest
from harness import ROOT

from claude_airlock.dashboard import api
from claude_airlock.dashboard.data import catalogue, code, records
from claude_airlock.dashboard.trace import review
from claude_airlock.dashboard.trace.sections import git_ops, timeline, troubles
from claude_airlock.events import Kind, Who
from claude_airlock.remote import wire

TYPES = ROOT / "claude_airlock/dashboard/static/assets/js/types.d.ts"
COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
# A type or an interface, up to the next one
DECLARED = re.compile(
    r"^(?:export )?(?:interface|type) (\w+)(.*?)(?=^(?:export )?(?:interface|type) |\Z)",
    re.DOTALL | re.MULTILINE,
)
# What is one of a few words: a field of one, or the whole of a type
WORDS = re.compile(r'(?:(\w+)\??:|=)\s*\|?\s*("[^"]+"(?:\s*\|\s*"[^"]+")*)')

# The words of each, by its type and its field, as the dashboard has them
TIED: dict[str, Iterable[enum.Enum | str]] = {
    "RunStatus": catalogue.Status,
    "Who": Who,
    "Host.starts": api.Starts,
    "TerminalKey": wire.Key,
    "Found": records.Found,
    "CommandFlag.flag": git_ops.Flag,
    "GitOp.tool": (git_ops.GIT, git_ops.GH),
    "ToldSwitch.kind": (Kind.MODE, Kind.MODEL),
    "TimelineMark.kind": timeline.Mark,
    "ReviewFile.became": review.Became,
    "Trouble.kind": troubles.Trouble,
    "CodeAnswer.state": api.CodeShown,
    "CodeFile.why": code.NotShown,
}
# Those no enum has: written in the one place that makes them, or the
# page's own
ALONE = {
    "Started.network",
    "Traffic.by",
    "LiveAlert.kind",
    "TerminalAsked.type",
    "TerminalWork.place",
    "TerminalState.name",
}


def said() -> dict[str, set[str]]:
    """The words the types name, by the type and the field they are of:
    of a type that is one of several shapes, those of all of them."""
    found: dict[str, set[str]] = {}
    for name, body in DECLARED.findall(COMMENT.sub("", TYPES.read_text("utf-8"))):
        for field, words in WORDS.findall(body):
            at = f"{name}.{field}" if field else name
            found.setdefault(at, set()).update(re.findall(r'"([^"]+)"', words))
    return found


@pytest.mark.parametrize("name", TIED)
def test_the_page_knows_the_words_a_value_can_be(name: str):
    words = {one.value if isinstance(one, enum.Enum) else one for one in TIED[name]}
    assert said()[name] == words


def test_every_few_words_the_page_names_are_told_apart_here():
    assert said().keys() == TIED.keys() | ALONE
