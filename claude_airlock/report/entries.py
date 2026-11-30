"""The entries of the transcript Claude Code keeps of each session in
~/.claude/projects: finding the transcripts, reading one, and what an
entry holds, each value taken with care.

The transcript is written from inside the sandbox, so nothing in it is
trusted here, see events.py: a value is what it should be or it is none,
a count is one a session could reach, a list and a text are bounded."""

from __future__ import annotations

import functools
import re
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from ..errors import Fatal
from ..events import Who, clean, flat
from ..files import (
    Unreadable,
    bounded_lines,
    held_object,
    line_read,
    open_plain,
)
from ..projects import listed_transcripts, transcript_dirs
from ..recording.recorder import copy_rank
from ..settings import Host

# The times an entry can say it was written at, as seconds since the
# epoch: any other is not one a session ran at, and not one every
# platform and time zone can show as a date
EARLIEST, LATEST = 86400.0, 2e11
# What a step of the model read, as the API counts it: not cached, newly
# put in the cache, and read from it
INPUT_TOKENS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
# Of one list a transcript gives (files, names, messages), how much is
# read and shown
MOST_LISTED = 50
# Of a path or a name that is kept to tell a change by
KEPT_WIDTH = 4096
# More than a session could count: a number above it is not a count
MOST_COUNTED = 10**15
# Of a transcript, as much as is read: what the launcher copies of one at
# most (see recorder.py). What is said in the place of the rest.
MOST_READ = 512 * 1024 * 1024
NOT_ALL_READ = f"(the rest of the transcript, past {MOST_READ >> 20} MB, was not read)"
# Nor more of it than takes this much once read, as held_size counts it:
# about what a transcript of MOST_READ takes that Claude Code wrote. A line that is
# not read takes none of it.
MOST_HELD = 2 << 30
NOT_ALL_HELD = "(the rest of the transcript was not read, it holds too much to keep)"
# Of a session id, as much as names it in a line
SHORT_ID = 8
# A session id as Claude Code makes them, which names its session alone
_WHOLE_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# Of the directories of transcripts that could not be listed, as many as
# are said when none of them could be
MOST_UNLISTED_SAID = 5
# Of the session ids a name clashes with, as many as are said, and as much
# of an id as is shown where it is to be told apart from others, see
# name_clash and ids_apart: a session can name its files as it likes
MOST_CLASHING = 3
ID_SHOWN = 40
# Where a prompt came from, as Claude Code names it in its origin: the
# user's own typing, and what Claude Code made itself, a task that ended
# or fired on its schedule, what the agent that started a subagent tells
# it, a turn it goes on with by itself, what an agent that watches the
# session says. Any other came from outside the session: another session
# (peer), an MCP server (channel), a caller over the network (remote), a
# plugin, a voice call, or what Claude Code could not place.
FROM_USER = "human"
FROM_CLAUDE_CODE = frozenset(
    {
        "task-notification",
        "coordinator",
        "auto-continuation",
        "observer",
        "observer-activity",
    }
)


def session_files(host: Host) -> list[Path]:
    """The project's transcripts, the latest session first, see
    copy_rank. Fatal for none, saying so of a directory of them that
    could not be listed: a session can close one to the launcher, or put
    a link in its place, and what is in it is not none."""
    ranked = functools.partial(copy_rank, host)
    listed = listed_transcripts(host)
    files = sorted(listed.transcripts, key=ranked, reverse=True)
    if not files:
        looked = ", ".join(map(str, transcript_dirs(host)))
        unlisted = [
            f"{flat(str(path))}, {why.value}"
            for path, why in list(listed.unlisted.items())[:MOST_UNLISTED_SAID]
        ]
        if unlisted:
            raise Fatal(
                "no session of this project could be listed, its transcripts"
                f" CANNOT BE READ: {'; '.join(unlisted)}"
            )
        raise Fatal(f"no session recorded for this project (looked in {looked})")
    return files


def sessions_named(files: list[Path], name: str) -> list[Path]:
    """The transcripts whose session id starts with name. A whole id as
    Claude Code makes them names its session alone: a session can leave
    a transcript whose name starts with its own, which could then no
    longer be named. Any other name names every one it is the start of,
    also where it is the whole name of one, for the caller to refuse: a
    session can leave a transcript named as the start of another's id,
    which is what the list and the digest name a session by, to be taken
    for that one."""
    if _WHOLE_ID.fullmatch(name):
        whole = [path for path in files if path.stem == name]
        if whole:
            return whole
    return [path for path in files if path.stem.startswith(name)]


def name_clash(found: list[Path], name: str) -> str:
    """What is said of a name that is the whole id of one session and the
    start of another's, of the transcripts it names (found, see
    sessions_named), empty for one that is not: which they are, the first
    so many, and how to name one. A session can leave a transcript named
    as the start of another's id, as the list and the digest name a
    session, to be taken for that one."""
    ids = list(dict.fromkeys(path.stem for path in found))
    if name not in ids or len(ids) < 2:
        return ""
    shown = ", ".join(flat(one)[:ID_SHOWN] for one in ids[:MOST_CLASHING])
    more = f", and {len(ids) - MOST_CLASHING} more" if len(ids) > MOST_CLASHING else ""
    return (
        f"{flat(name)[:ID_SHOWN]} is the id of one session and the start of"
        f" another ({shown}{more}): name the one meant by more of its id, see"
        " claude-airlock --trace list"
    )


def ids_apart(files: list[Path]) -> dict[Path, str]:
    """As much of the session id of each transcript as tells it apart
    from those of the others, for a list of them: the first SHORT_ID
    characters, or more where another starts the same, up to ID_SHOWN. A
    session can name a transcript as the start of another's id, the two
    are then shown as far as they differ, the shorter whole. By their ids
    in order, each next to those it is most like."""
    ids = sorted({path.stem for path in files})
    needed: dict[str, int] = {}
    for at, one in enumerate(ids):
        alike = [
            _common(one, other) for other in (ids[at - 1 : at] + ids[at + 1 : at + 2])
        ]
        needed[one] = min(max([SHORT_ID - 1, *alike]) + 1, len(one), ID_SHOWN)
    return {path: flat(path.stem[: needed[path.stem]]) for path in files}


def _common(one: str, other: str) -> int:
    """How long the start the two have in common is."""
    length = 0
    for mine, theirs in zip(one, other, strict=False):
        if mine != theirs:
            break
        length += 1
    return length


def short_id(path: Path) -> str:
    """The start of the session id of a transcript, enough to name the
    session in a line and to --trace."""
    return flat(path.stem)[:SHORT_ID]


class TranscriptRead(NamedTuple):
    """The entries read of a transcript, and whether that is all of it:
    said by the reading, which no entry the session writes can say."""

    entries: list[dict]
    whole: bool


def read_transcript(path: Path, most: int | None = None) -> TranscriptRead:
    """The transcript's entries, none for one that cannot be read. Of one
    longer than MOST_READ, or that holds more than MOST_HELD once it is
    read, those of its start, then an entry that says the rest was not
    read, and it is not read whole: a session can make its transcript as
    long as the disk, and all of it is held here, a line of a few bytes
    as an entry of hundreds. With most, those of its first so many bytes
    and no word of the rest, for what only asks how it starts."""
    file = open_plain(path)
    if file is None:
        return TranscriptRead([], True)
    entries: list[dict] = []
    held = 0
    limit = MOST_READ if most is None else min(most, MOST_READ)
    with file:
        for line in bounded_lines(file):
            if line is not None and not line.endswith(b"\n"):
                # A last line may be half written by a running session,
                # and is none until it is whole
                entry, takes = held_object(line)
                takes = takes if entry else 0
            else:
                entry, takes = line_read(line)
            held += takes
            if held > MOST_HELD:
                entries.append(Unreadable(NOT_ALL_HELD))
                return TranscriptRead(entries, False)
            if entry:
                entries.append(entry)
            if file.tell() >= limit:
                if most is not None:
                    return TranscriptRead(entries, False)
                if file.read(1):
                    entries.append(Unreadable(NOT_ALL_READ))
                    return TranscriptRead(entries, False)
                break
    return TranscriptRead(entries, True)


def read_entries(path: Path, most: int | None = None) -> list[dict]:
    """The entries of a transcript, see read_transcript."""
    return read_transcript(path, most).entries


def counted(value: object) -> int | None:
    """A count a transcript gives, none for what is not one."""
    if type(value) is not int or not 0 <= value <= MOST_COUNTED:
        return None
    return value


def measured(value: object) -> float | None:
    """A count, a cost or a length of time Claude Code gives, in a
    transcript or to a chat, none for what is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    # Not a number and the infinities are not within it either
    return float(value) if 0 <= value <= MOST_COUNTED else None


def seconds(value: object) -> float | None:
    """Milliseconds a transcript gives as seconds, none for what is not
    a length of time."""
    spent = measured(value)
    return None if spent is None else spent / 1000


def kept(value: object) -> str:
    """A text as it is kept to tell a change by, empty for what is none."""
    return value[:KEPT_WIDTH] if isinstance(value, str) else ""


def every(value: object) -> list:
    """A list a transcript gives, empty for what is none."""
    return value if isinstance(value, list) else []


def listed(value: object) -> list:
    """The start of a list a transcript gives, empty for what is none."""
    return every(value)[:MOST_LISTED]


def claude_of(entry: dict) -> Who:
    """Which of the two an entry of the model's side is of: a subagent,
    whose entries Claude Code marks, or claude itself."""
    return Who.AGENT if entry.get("isSidechain") else Who.CLAUDE


def local_time(entry: dict) -> datetime | None:
    stamp = entry.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        when = datetime.fromisoformat(stamp)
        # Both can fail on a date too far from now for the platform
        if not EARLIEST <= when.timestamp() <= LATEST:
            return None
        return when.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def entry_times(entries: list[dict]) -> list[datetime]:
    """When each entry that says so was written, in order."""
    return [when for when in map(local_time, entries) if when]


def message_content(entry: dict) -> object:
    """The content of the message of a user or assistant entry as it is
    written: a string, a list of blocks, or what the session put there
    instead. None for an entry without a message."""
    message = entry.get("message")
    return message.get("content") if isinstance(message, dict) else None


def text_blocks(content: object) -> object:
    """Of the content of a prompt, which is a string or a list of blocks,
    what is its text: a string as it is, of a list its text blocks alone
    and none of a result of a call. Anything else as it is, it holds no
    text, see block_text."""
    if not isinstance(content, list):
        return content
    return [
        block
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]


def content_blocks(entry: dict) -> list[dict]:
    """The content of a user or assistant entry as blocks, a prompt typed
    as plain text becoming one text block."""
    content = message_content(entry)
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def block_text(content: object) -> str:
    """The text of a tool result, which is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = (b.get("text", "") for b in content if isinstance(b, dict))
        return "\n".join(part for part in parts if isinstance(part, str) and part)
    return ""


def call_input(block: dict) -> dict:
    tool_input = block.get("input")
    return tool_input if isinstance(tool_input, dict) else {}


# Of what an origin names as having sent a prompt, the first there is
SENDERS = ("from", "server", "name", "hostName", "callerSessionId")
# The kind of an origin that is not one
NO_KIND = "?"


class Origin(NamedTuple):
    """Where a prompt came from, as the origin Claude Code gives it says
    (see FROM_USER): its kind, and who it names as having sent it, empty
    when it names none. An entry without an origin is the user's."""

    kind: str = FROM_USER
    sender: str = ""

    @property
    def users(self) -> bool:
        return self.kind == FROM_USER

    @property
    def claude_codes(self) -> bool:
        """Whether Claude Code made it itself."""
        return self.kind in FROM_CLAUDE_CODE

    @property
    def outside(self) -> bool:
        """Whether it came from outside the session, neither the user's
        nor Claude Code's own: what Claude Code does not name is that."""
        return not self.users and not self.claude_codes


def origin_of(given: dict) -> Origin:
    """Where the prompt of an entry or of a queued command came from.
    One whose origin is no object with a kind is of no kind there is,
    and so from outside: Claude Code writes none such."""
    origin = given.get("origin")
    if origin is None:
        return Origin()
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if not isinstance(kind, str) or not kind:
        return Origin(NO_KIND)
    named = (origin.get(key) for key in SENDERS)
    sender = next((name for name in named if isinstance(name, str) and name), "")
    return Origin(kept(kind), kept(sender))


# What Claude Code writes in the user's name when a turn was stopped, each
# as a text of its own, as Claude Code 2.1.326 has them: the user stopped
# it (Esc), while a tool ran or not, or the session or what ran it ended,
# which no one asked for. None of them is something the user asked.
INTERRUPTED_BY_USER = frozenset(
    {"[Request interrupted by user]", "[Request interrupted by user for tool use]"}
)
INTERRUPTS = INTERRUPTED_BY_USER | {
    (
        "[Request interrupted: the session ended before this agent finished."
        " Nobody asked it to stop.]"
    ),
    (
        "[Request interrupted: the system running this conversation stopped"
        " before this turn finished. Nobody asked to stop this turn.]"
    ),
}


def is_compact_summary(entry: dict) -> bool:
    """Whether an entry is the summary Claude Code puts before the model
    of a conversation it compacted: in the user's name and without
    isMeta, though the model wrote it, of all it had read."""
    return entry.get("type") == "user" and bool(entry.get("isCompactSummary"))


def is_prompt(entry: dict) -> bool:
    """Whether an entry is something the user asked. Not what Claude Code
    puts in their name or made itself, the summary of a compaction among
    it, not what came from outside the session (see origin_of), and not
    what a subagent is asked, which is in the call that started it. Of
    its text blocks, not one that says a turn was stopped, see
    interrupt_of."""
    return (
        entry.get("type") == "user"
        and not entry.get("isMeta")
        and not entry.get("isSidechain")
        and not is_compact_summary(entry)
        and origin_of(entry).users
    )


def interrupt_of(block: dict) -> str | None:
    """What a text block of the user's side says of a turn that was
    stopped, when it is one of INTERRUPTS, none for any other: one that
    only starts as those do is a prompt like any."""
    text = block.get("text")
    if block.get("type") != "text" or not isinstance(text, str):
        return None
    return text if text in INTERRUPTS else None


def is_told(entry: dict) -> bool:
    """Whether an entry of the user's side is a prompt that did not come
    from the user, of the session or of a subagent: one with an origin
    that is not theirs. Not what Claude Code puts in their name without
    one, which is no prompt (a caveat, what a skill holds)."""
    return entry.get("type") == "user" and not origin_of(entry).users


def tool_calls(entries: list[dict]) -> list[tuple[dict, dict]]:
    """Every tool call with the entry it is in, in order."""
    return [
        (entry, block)
        for entry in entries
        if entry.get("type") == "assistant"
        for block in content_blocks(entry)
        if block.get("type") == "tool_use"
    ]


def calls_issued(entries: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Each tool call and the entry it is in, by its id."""
    return {
        str(block.get("id")): (entry, block) for entry, block in tool_calls(entries)
    }


def every_result(entries: list[dict]) -> list[tuple[dict, dict]]:
    """Every tool result with the entry it is in, in order. All of
    them, a call can be given any number: what is counted of results is
    counted here, where a line added to a transcript takes nothing from
    it."""
    return [
        (entry, block)
        for entry in entries
        if entry.get("type") == "user"
        for block in content_blocks(entry)
        if block.get("type") == "tool_result"
    ]


def tool_results(entries: list[dict]) -> dict[str, tuple[dict, dict]]:
    """Each tool result and the entry it is in, by the id of its call:
    the last of them when a call has several, see every_result for what
    is to count each."""
    return {
        str(block.get("tool_use_id")): (entry, block)
        for entry, block in every_result(entries)
    }


def prompts(entries: list[dict]) -> list[str]:
    """The text of each prompt the user gave, see is_prompt."""
    return [
        block.get("text", "")
        for entry in entries
        if is_prompt(entry)
        for block in content_blocks(entry)
        if block.get("type") == "text" and interrupt_of(block) is None
    ]


def title(entries: list[dict]) -> str:
    """Claude's own title for the session, else the start of its first
    prompt."""
    titles = [e.get("aiTitle") for e in entries if e.get("type") == "ai-title"]
    asked = prompts(entries)
    text = titles[-1] if titles else asked[0] if asked else "(no prompt)"
    lines = clean(text).strip().splitlines() or [""]
    return lines[0][:70]


def step_of(entry: dict) -> str | None:
    """The step of the model an entry of Claude's is part of, by its id,
    none for an entry that names none. A step is one answer of the
    model: what it thought, said and called before it was given results.
    Each of those is an entry of its own."""
    message = entry.get("message")
    if entry.get("type") != "assistant" or not isinstance(message, dict):
        return None
    step = message.get("id") or entry.get("requestId")
    return step if isinstance(step, str) else None


def step_usage(entry: dict) -> tuple[str, dict] | None:
    """The step an entry of Claude's is part of (see step_of) and what
    the API said that step used, none for an entry without: each entry
    of a step repeats the usage of the whole step."""
    step = step_of(entry)
    usage = entry["message"].get("usage") if step else None
    return (step, usage) if step and isinstance(usage, dict) else None


def tokens(usage: object, kind: str) -> int:
    """A count of tokens in what the API said was used, 0 without one."""
    count = usage.get(kind) if isinstance(usage, dict) else None
    return counted(count) or 0


def step_tokens(usage: dict) -> dict[str, int]:
    """What a step used, under the names the API has for it: the tokens
    it wrote, how many of those thinking, and the ones it read, which is
    the whole conversation so far, as those not cached, those newly put
    in the cache and those read from it."""
    return {
        "output_tokens": tokens(usage, "output_tokens"),
        "thinking_tokens": tokens(
            usage.get("output_tokens_details"), "thinking_tokens"
        ),
        **{kind: tokens(usage, kind) for kind in INPUT_TOKENS},
    }


def unreadable_lines(entries: list[dict]) -> int:
    """How many of the lines entries were read from cannot be read, see
    Unreadable of files.py: not an entry a session wrote to say so."""
    return sum(isinstance(entry, Unreadable) for entry in entries)
