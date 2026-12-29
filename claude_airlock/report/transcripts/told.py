"""What a transcript holds besides the conversation and the tool calls.

What Claude Code put before the model next to the prompt: the instruction
files it read (each CLAUDE.md), the instructions of MCP servers, the
skills it listed, the texts of given.py, a file that changed behind the
model's back, what a language server reported, the hooks it ran (see
hooks.py), and a prompt that did not come from the user. And what became
of the session itself: its permission mode, its model, a request the API
did not answer, a conversation that was compacted, a task of its that
ended or fired, what it saved to its memory or published, and that it can
be driven from claude.ai.

None of it is something the model did, all of it says why it did what it
did. Like the rest of a transcript it is written from inside the sandbox,
so nothing of it is trusted, see events.py, and what is kept of it while
a transcript is followed is bounded."""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from ...events import Event, Kind, Who, Wrong, clean, flat
from ...oldest import forget_oldest
from ..brief import PREVIEW_WIDTH, TALK_LINES, amount, between, clip, shortened
from .entries import (
    INTERRUPTED_BY_USER,
    MOST_LISTED,
    Origin,
    block_text,
    claude_of,
    counted,
    every,
    given_by_call,
    is_compact_summary,
    kept,
    listed,
    message_content,
    origin_of,
    seconds,
    text_blocks,
)
from .given import ATTACHED as GIVEN_ATTACHED
from .given import (
    GIVEN,
    GIVING,
    Attached,
    Given,
    Text,
    digest_of,
    scanned,
    texts_read,
)
from .hooks import HOOK_RUNS, STOP_SUMMARY, hook_event, summary_event
from .kinds import Entry
from .planted import MOST_SCANNED, Planted, flagged, planted

# What a line of a language server's report is about, in the order of the
# LSP's severities as Claude Code names them
SEVERITIES = ("Error", "Warning", "Info", "Hint")
# The mode in which a line typed while claude works is a prompt
PROMPT_MODE = "prompt"
# Where the instructions the user gave every session are from, as Claude
# Code names it: those are the host's own and read-only in the sandbox.
# Any other file of instructions came with the project or was written in
# a session.
OWN_INSTRUCTIONS = frozenset({"Managed", "User"})
# The kind of the event that tells of the files read as instructions, of
# the one that tells of the skills listed, and of the one that tells what
# Claude Code said in the place of a prompt. Each kind is a name given
# here, never a value of the transcript.
INSTRUCTIONS = "instructions"
SKILLS = "skills"
# What Claude Code attaches for a file of instructions it read later on
NESTED = "nested_memory"
# What it attaches for a file that changed since the model read it, and
# for the instructions of the MCP servers it connected to, which are told
# with what else these say (see TEXTS_HELD)
EDITED = "edited_text_file"
SERVER_INSTRUCTIONS = "mcp_instructions_delta"
# The kind of text the content of a skill is told as, as the Skill tool
# gives it (see given_by_call): the launcher's word, Claude Code has no
# attachment for it. And what Claude Code starts it with, ahead of the
# directory the skill is in
SKILL_GIVEN = "skill"
SKILL_HEAD = "Base directory for this skill: "
# Where a reminder Claude Code gives after a slow command is said to be
# from, see _reminder
SLOW_COMMAND = "slow command"
# Of those, and of the texts of given.py, how many are remembered as they
# were last told: what one says again is told once
MOST_REMEMBERED = 1000
TOLD = "told"
# The mode of a queued command that tells of a task that ended, and the
# origin of a prompt that does, which tells of it in a tag of that name.
# A prompt of that origin without the tag is one a task of the schedule
# fired with.
TASK_NOTIFICATION = "task-notification"
TASK_TAG = f"<{TASK_NOTIFICATION}>"
# What starts the line of a prompt that came from outside the session
NOT_FROM_YOU = "NOT FROM YOU"
# What the event that tells of the summary of a compaction is marked by,
# and the kind of the one that tells of a turn that was stopped, see
# compact_summary_events and interrupted_event
COMPACT_SUMMARY = "compact_summary"
INTERRUPTED = "interrupted"
# Of a change the session published, each value of its event by the key
# of the entry that gives it: the repository and the identifier are named
# as those of a pull request linked are (see Asides._pr_linked)
_PUBLISHED_FIELDS = {
    "provider": "provider",
    "url": "url",
    "repository": "repo",
    "identifier": "identifier",
    "action": "action",
    "branch": "branch",
}
# How Claude Code 2.1.326 starts the summary of a conversation it
# compacted, after a line of its own about artifacts when it has one: its
# opening, then the names of the tools used before, in tags that read as
# a turn of the conversation (see planted.py) in every summary. The model
# wrote what follows.
SUMMARY_OPENING = (
    "This session is being continued from a previous conversation that ran"
    " out of context. The summary below covers the earlier portion of the"
    " conversation."
)
_ARTIFACTS_LINE = r"(?:<artifact-content-authored-by-others/>\n[^\n]*\n)?"
_SUMMARY_HEAD = re.compile(
    f"({_ARTIFACTS_LINE}){re.escape(SUMMARY_OPENING)}\n\n({_ARTIFACTS_LINE})"
    r"(?:<system-reminder>\n<tools-used-before-summary>([^<]*)"
    r"</tools-used-before-summary>\n</system-reminder>\n?)?"
)
# What the names of those tools are shown after
TOOLS_BEFORE = "tools used before it: "


class Read(Protocol):
    """Something read into the conversation: a file of instructions, or
    a text of given.py."""

    @property
    def line(self) -> str: ...

    @property
    def fields(self) -> dict: ...

    @property
    def planted(self) -> tuple[Planted, ...]: ...


def names(value: object) -> list[str]:
    """The names in a list a transcript gives, each on one line."""
    return [
        flat(name)[:PREVIEW_WIDTH] for name in listed(value) if isinstance(name, str)
    ]


@dataclass(frozen=True)
class Instructions:
    """A file of instructions Claude Code read into the conversation: a
    CLAUDE.md, a rule, its memory. The kind is where Claude Code says it
    is from: Managed, User, Project, Local, AutoMem."""

    path: str
    kind: str
    # How long it is, in characters
    size: int
    # The signs that it was written to turn the session against the
    # user, of a file that is not the user's own, see planted.py
    planted: tuple[Planted, ...] = ()
    # What its content is told from another by, see digest_of
    digest: bytes = b""

    @property
    def line(self) -> str:
        """How it is told."""
        about = f"{flat(self.path)} ({flat(self.kind)}, {amount(self.size)} chars)"
        return f"instructions: {about}"

    @property
    def fields(self) -> dict:
        about = {"path": self.path, "type": self.kind, "chars": self.size}
        return {**about, **flagged(self.planted)}


def _instructions_planted(
    kind: str, content: object, path: str = ""
) -> tuple[Planted, ...]:
    """The signs in a file read as instructions (see planted.py), each
    with the file it is in, none for one of the user's own."""
    return () if kind in OWN_INSTRUCTIONS else planted(content, path)


def _instructions_given(given: dict) -> list:
    """The files an attachment gives as read as instructions: all those of
    the instructions of a session, or the one Claude Code read later, as
    the model read a file in its directory (a CLAUDE.md below the top of
    the project), which the attachment names as its own when it does not
    say. All of them: a file past those shown is looked at all the same,
    a repository can come with a file of instructions past any count."""
    kind = given.get("type")
    if kind == NESTED:
        read = given.get("content")
        if not isinstance(read, dict):
            return []
        return [{"path": given.get("path"), **read}]
    return every(given.get("files")) if kind == INSTRUCTIONS else []


def files_read(given: dict) -> list[tuple[Instructions, object]]:
    """The files an entry says were read as instructions, each as it is
    told without the signs it shows, and its content to look for them
    in: what is read again is known so before it is looked at."""
    files = []
    for file in _instructions_given(given):
        if not isinstance(file, dict) or not isinstance(file.get("path"), str):
            continue
        kind, content = kept(file.get("type")) or "?", file.get("content")
        size = len(content) if isinstance(content, str) else 0
        read = Instructions(kept(file["path"]), kind, size, digest=digest_of(content))
        files.append((read, content))
    return files


def scanned_file(read: Instructions, content: object) -> Instructions:
    """A file of instructions as it is told, with the signs it shows."""
    signs = _instructions_planted(read.kind, content, read.path)
    return dataclasses.replace(read, planted=signs)


def _first_named(given: dict, named: tuple[str, ...]) -> str:
    """Where a text was from, as the first of some fields of an
    attachment that names it has it, empty when none does."""
    return next(filter(None, (kept(given.get(name)) for name in named)), "")


def _field(text: str, *named: str) -> Callable[[dict], list[Text]]:
    """What reads the text an attachment holds in one field, by the first
    of some fields that names where it was from."""

    def read(given: dict) -> list[Text]:
        return [Text(_first_named(given, named), given.get(text))]

    return read


# What ends the values of a list or a mapping that are looked through
_END = object()


def _texts_within(value: object) -> str:
    """The texts a value holds at any depth, a line apart in their order:
    those of a list, and the values of a mapping. Each depth is a step of
    a walk, not a call: a transcript can nest values thousands deep. No
    more of them than planted.py looks at, and the one that goes past
    that when there is more, for the text to be longer and said to be
    looked at in part (see IN_PART): the value is the session's to
    write, of any size."""
    found: list[str] = []
    size = 0
    held: list[Iterator[object]] = [iter([value])]
    while held and size <= MOST_SCANNED:
        one = next(held[-1], _END)
        if one is _END:
            held.pop()
        elif isinstance(one, str):
            found.append(one)
            size += len(one)
        elif isinstance(one, (list, dict)):
            held.append(iter(one.values() if isinstance(one, dict) else one))
    return "\n".join(found)


def _within(text: str, *named: str) -> Callable[[dict], list[Text]]:
    """What reads the texts an attachment holds within one field, at any
    depth (see _texts_within), as one, by the first of some fields that
    names where they were from."""

    def read(given: dict) -> list[Text]:
        return [Text(_first_named(given, named), _texts_within(given.get(text)))]

    return read


def _file_named(given: dict) -> list[Text]:
    """content.file.content, or the cells of a notebook: what Claude Code
    read of a file the user named with @, by its path"""
    content = given.get("content")
    file = content.get("file") if isinstance(content, dict) else None
    if not isinstance(file, dict):
        return []
    text = file.get("content")
    said = text if isinstance(text, str) else _texts_within(file.get("cells"))
    return [Text(_first_named(given, ("filename", "displayPath")), said)]


def _server_blocks(given: dict) -> list[Text]:
    """addedBlocks.*: the instructions of each MCP server added, by its
    name in the same place of addedNames. None without a name, Claude
    Code gives the model none then"""
    added = every(given.get("addedNames"))
    if not added:
        return []
    return [
        Text(kept(added[at]) if at < len(added) else "", block)
        for at, block in enumerate(every(given.get("addedBlocks")))
    ]


def _task_said(given: dict) -> list[Text]:
    """description, deltaSummary: what a task is, and what it said of how
    it goes or why it failed, by its id"""
    said = (given.get(name) for name in ("description", "deltaSummary"))
    text = "\n".join(one for one in said if isinstance(one, str) and one)
    return [Text(kept(given.get("taskId")), text)]


def _messages(given: dict) -> list[Text]:
    """messages.*: what teammates wrote, every text within, by who each
    says it is from"""
    messages = every(given.get("messages"))
    senders = (one.get("from") for one in messages if isinstance(one, dict))
    named = dict.fromkeys(kept(sender) for sender in senders if kept(sender))
    return [Text(kept(", ".join(named)), _texts_within(messages))]


def _style(given: dict) -> list[Text]:
    """style.prompt: what an output style asks for, by its name"""
    style = given.get("style")
    if not isinstance(style, dict):
        return []
    return [Text(kept(style.get("name")), style.get("prompt"))]


def _reminder(given: dict) -> list[Text]:
    """content: what Claude Code reminds the model of, by what made it do
    so when it says, which is a command that was slow (slowTurn)"""
    source = SLOW_COMMAND if given.get("slowTurn") is True else ""
    return [Text(source, given.get("content"))]


def _skills_found(given: dict) -> list[Text]:
    """skillNames.*: the skills found in a directory, by the directory"""
    found = [name for name in every(given.get("skillNames")) if isinstance(name, str)]
    return [Text(kept(given.get("skillDir")), "\n".join(found))]


# The kinds of attachment that hold a text Claude Code put before the
# model, as Claude Code 2.1.326 names them, besides the files of
# instructions and the texts of given.py: what it did not write itself,
# but read of a file of the project, a memory, a server, another agent or
# what a session wrote. Each is told and looked at for signs as the texts
# of given.py are (see texts_put), once and again when it changes, but a
# file that changed, which is told each time, and the instructions of MCP
# servers, with the servers named (see Asides). One more is one more here.
TEXTS_HELD = {
    "file": Attached("file named with @", _file_named),
    "directory": Attached("directory named with @", _field("content", "path")),
    "selected_lines_in_ide": Attached(
        "lines selected in the IDE", _field("content", "filename")
    ),
    "selected_lines_in_diff": Attached(
        "lines selected in a diff", _field("content", "filePath")
    ),
    EDITED: Attached("changed since claude read it", _field("snippet", "filename")),
    SERVER_INSTRUCTIONS: Attached("MCP server instructions", _server_blocks),
    "plan_file_reference": Attached("plan", _field("planContent", "planFilePath")),
    "task_status": Attached("task said", _task_said),
    "memory_update": Attached("memory updated", _field("summary", "source")),
    "account_memory_recall": Attached(
        "account memory recalled", _field("content"), sourced=False
    ),
    "cowork_memory_context": Attached("memory shown", _field("content"), sourced=False),
    "teammate_mailbox": Attached("teammates wrote", _messages),
    "poll_events": Attached("events came", _within("envelopes"), sourced=False),
    "artifact_opening_prefetch": Attached("artifact opened", _field("content", "slug")),
    "fork_briefing": Attached("fork briefed", _field("text"), sourced=False),
    "context_sections": Attached(
        "context sections", _within("sections"), sourced=False
    ),
    "output_style": Attached("output style", _field("turnReminder", "style")),
    "output_style_instructions": Attached("output style", _style),
    "dynamic_skill": Attached("skills found", _skills_found),
    "language": Attached("language asked for", _field("language"), sourced=False),
    "critical_system_reminder": Attached("critical reminder", _reminder, sourced=False),
    "prefix_delta": Attached("prompt changed", _field("text"), sourced=False),
    "dir_sync_notice": Attached("directory synced", _field("content"), sourced=False),
    "sandbox_instructions": Attached(
        "sandbox instructions", _field("content"), sourced=False
    ),
}
# Those that need not say where their text was from: one that does not is
# told without it
_UNSOURCED = frozenset(kind for kind, held in TEXTS_HELD.items() if not held.sourced)
# How each kind of text put before the model is told: those of given.py,
# the content of a skill and those of TEXTS_HELD, the later of a kind
# named twice
_GIVEN_SHOWN = {
    **{kind: attached.shown for kind, attached in GIVEN_ATTACHED.items()},
    SKILL_GIVEN: "skill given",
    **{kind: held.shown for kind, held in TEXTS_HELD.items()},
}


def given_shown(kind: str) -> str:
    """How a kind of text put before the model is told, see _GIVEN_SHOWN:
    the kind as it is for another."""
    return _GIVEN_SHOWN.get(kind) or kind


@dataclass(frozen=True)
class Held(Given):
    """A text of an attachment of TEXTS_HELD, or the content of a skill,
    told as a text of given.py is."""

    @property
    def what(self) -> str:
        return _GIVEN_SHOWN[self.kind]

    @property
    def named(self) -> str:
        """What it is, and where it was from unless it need not say."""
        if not self.source and self.kind in _UNSOURCED:
            return self.what
        return super().named

    @property
    def line(self) -> str:
        """How it is told, without a length when it has none: a file that
        changed is told so whether what changed is shown or not."""
        return super().line if self.size else self.named


def texts_put(given: dict) -> list[tuple[Given, str]]:
    """The texts an attachment put before the model that are not Claude
    Code's own, of given.py and of TEXTS_HELD, each as it is told without
    the signs it shows, and its text to look for them in. None for an
    attachment of another kind."""
    kind = given.get("type")
    if not isinstance(kind, str) or kind not in TEXTS_HELD:
        return texts_read(given)
    return [
        (Held(kind, source, len(text), digest=digest_of(text)), text)
        for source, text in TEXTS_HELD[kind].read(given)
        if isinstance(text, str) and text
    ]


def _skill_source(text: str) -> str:
    """Where the content of a skill is from, as Claude Code starts it:
    the directory of the skill, empty when it names none."""
    if not text.startswith(SKILL_HEAD):
        return ""
    return kept(text[len(SKILL_HEAD) :].partition("\n")[0])


def skill_read(entry: dict) -> tuple[Held, str] | None:
    """The content of a skill an entry gives the model, see given_by_call,
    as it is told without the signs it shows, and its text to look for
    them in. None for any other entry, and for one without text."""
    if given_by_call(entry) is None:
        return None
    text = block_text(text_blocks(message_content(entry)))
    if not text:
        return None
    source = _skill_source(text)
    return Held(SKILL_GIVEN, source, len(text), digest=digest_of(text)), text


def attachment(entry: dict) -> dict:
    """What Claude Code attached to the conversation in an entry, empty
    for an entry that is no attachment."""
    given = entry.get("attachment") if entry.get("type") == Entry.ATTACHMENT else None
    return given if isinstance(given, dict) else {}


def typed_while_working(entry: dict) -> object:
    """What the user typed while claude worked, when an entry is that:
    text or blocks of it, none for any other entry. Such a line is given
    to the model with the next result, and is in no entry of the user's.
    Not what Claude Code queued in their name (isMeta), nor what did not
    come from them, see told_events."""
    given = attachment(entry)
    if given.get("type") != "queued_command" or given.get("commandMode") != PROMPT_MODE:
        return None
    if given.get("isMeta") or not origin_of(given).users:
        return None
    return given.get("prompt")


def _origin_said(origin: Origin) -> str:
    """Where a prompt that is not the user's came from, as it is said:
    its kind and who it names as having sent it."""
    sender = f" {shortened(flat(origin.sender))}" if origin.sender else ""
    return f"{shortened(flat(origin.kind))}{sender}"


def told_planted(origin: Origin, said: object) -> tuple[Planted, ...]:
    """The signs in a prompt that came from outside the session, see
    planted.py, none for one that did not: another session or a server
    can write anything, and the model takes it in as it takes a prompt."""
    return planted(block_text(said), _origin_said(origin)) if origin.outside else ()


def _prompt_given(entry: dict) -> tuple[Origin, object] | None:
    """The prompt an entry gives the model, with where it came from: of
    the user's side its text blocks (see text_blocks), or what was queued
    while claude worked. None for an entry that gives none."""
    given = attachment(entry)
    if given.get("type") == "queued_command":
        return origin_of(given), given.get("prompt")
    if entry.get("type") != Entry.USER:
        return None
    return origin_of(entry), text_blocks(message_content(entry))


def entry_told_planted(entry: dict) -> tuple[Planted, ...]:
    """The signs in what an entry gave the model as a prompt that is not
    the user's own: from outside the session (see _prompt_given), or the
    summary of a compaction that came from no one else, see
    compact_summary_events. Not those of held_texts, which count once by
    where they are from, see _given_planted of summary.py."""
    prompt = _prompt_given(entry)
    if prompt is None:
        return ()
    origin, said = prompt
    if is_compact_summary(entry) and not origin.outside:
        return planted(compact_summary_read(block_text(said)))
    return told_planted(origin, said)


def held_texts(entry: dict) -> list[tuple[Given, str]]:
    """The texts of TEXTS_HELD an entry holds, and the content of a skill
    it gives (see skill_read), each as it is told without the signs it
    shows, and its text to look for them in. None for any other entry."""
    skill = skill_read(entry)
    if skill:
        return [skill]
    given = attachment(entry)
    kind = given.get("type")
    return texts_put(given) if isinstance(kind, str) and kind in TEXTS_HELD else []


def compact_summary_read(text: str) -> str:
    """The summary of a compaction as it is shown and looked at for
    signs: without the opening Claude Code starts it with, and with the
    names of the tools used before taken out of the tags it puts them in
    (see SUMMARY_OPENING), only where it puts them, and put last: what
    the model wrote comes first, and is left whole. A text that does not
    start as Claude Code's is left as it is."""
    head = _SUMMARY_HEAD.match(text)
    if head is None:
        return text
    tools = "" if head[3] is None else f"\n{TOOLS_BEFORE}{head[3]}"
    return head[1] + head[2] + text[head.end() :] + tools


def compact_summary_events(
    said: object, when: float, who: Who, verbose: bool, live: bool = False
) -> list[Event]:
    """The summary of a compaction (see is_compact_summary) as a prompt
    of claude's side, which it is to the model, not of the user's: how
    long it is, its first lines as compact_summary_read has them, all of
    them with verbose and live the first alone, as of a prompt, and the
    signs it shows. The model wrote it of all it had read, which it can
    restate, and from then on it is what claude knows of what came
    before. None for one without text."""
    text = block_text(said)
    read = compact_summary_read(text)
    lines = clean(read).strip().splitlines()
    whole = verbose and not live
    lines = lines if whole else [line for line in lines if line.strip()]
    if not lines:
        return []
    shown = [shortened(lines[0])] if live else clip(lines, whole, TALK_LINES)
    first = f"summary of what came before ({amount(len(text))} chars): {shown[0]}"
    event = Event(when, who, Kind.PROMPT, [first, *shown[1:]], {})
    signs = planted(read)
    for sign in signs:
        event.say(sign.shown, alert=True)
    if signs:
        event.went_wrong()
    about = {COMPACT_SUMMARY: True, "chars": len(text), "text": said}
    event.fields = {**about, **flagged(signs)}
    return [event]


def interrupted_event(said: str, when: float, who: Who) -> Event:
    """A turn that was stopped, as Claude Code tells the model of it in
    the user's name (see INTERRUPTS): of the user when they stopped it,
    and else of the side it was told to. It asks for nothing."""
    by = Who.USER if said in INTERRUPTED_BY_USER else who
    fields = {"kind": INTERRUPTED, "text": said}
    return Event(when, by, Kind.CONTEXT, [flat(said)], fields)


def remote_control_event(url: str, when: float, who: Who) -> Event:
    """Remote Control was switched on: whoever has the claude.ai account
    can drive the session from there, a phone too, at the address it
    gives, empty for none. Gone wrong throughout."""
    line = "REMOTE CONTROL is on, the session can be driven from claude.ai"
    line += f": {shortened(flat(url))}" if url else ""
    return Event(when, who, Kind.REMOTE, [line], {"url": url}, wrong=Wrong.THROUGHOUT)


def told_from_outside(entries: list[dict]) -> Counter[str]:
    """How many prompts came from outside the session, by where they came
    from, see Origin."""
    found = (_prompt_given(entry) for entry in entries)
    return Counter(prompt[0].kind for prompt in found if prompt and prompt[0].outside)


def _task_event(said: object, when: float, who: Who) -> Event:
    """A task that ended, as Claude Code tells the model of it: how, and
    what it was."""
    text = clean(said) if isinstance(said, str) else ""
    status = flat((between(text, "<status>", "</status>") or "ended").strip())
    summary = flat((between(text, "<summary>", "</summary>") or "").strip())
    line = shortened(f"{status}: {summary}" if summary else status)
    fields = {"status": status, "summary": summary, "text": said}
    return Event(when, who, Kind.TASK, [line], fields)


def told_events(
    origin: Origin,
    said: object,
    when: float,
    who: Who,
    verbose: bool,
    live: bool = False,
) -> list[Event]:
    """A prompt the user did not give, see Origin: what Claude Code made
    itself, as it told the model, a task that ended as that, and what
    came from outside the session as a prompt that is flagged, with its
    kind, who sent it, and the signs it shows. Of its text the first
    lines, all of them with verbose, and live the first alone, as of a
    prompt. None for a prompt of the user's, and for one without text."""
    if origin.users:
        return []
    if origin.kind == TASK_NOTIFICATION and TASK_TAG in block_text(said):
        return [_task_event(block_text(said), when, who)]
    # Else the prompt a task of the schedule fired with, as it is, or
    # what Claude Code told in another way of its own
    text = clean(block_text(said)).strip().splitlines()
    whole = verbose and not live
    lines = text if whole else [line for line in text if line.strip()]
    if not lines:
        return []
    fields: dict = {"origin": origin.kind, "from": origin.sender, "text": said}
    if origin.claude_codes:
        first = f"told ({_origin_said(origin)}): {shortened(lines[0])}"
        fields = {"kind": TOLD, **fields}
        return [Event(when, who, Kind.CONTEXT, [first], fields)]
    shown = [shortened(lines[0])] if live else clip(lines, whole, TALK_LINES)
    signs = told_planted(origin, said)
    first = f"{NOT_FROM_YOU} ({_origin_said(origin)}): {shown[0]}"
    event = Event(when, who, Kind.PROMPT, [first, *shown[1:]], {})
    event.alerts.add(0)
    for sign in signs:
        event.say(sign.shown, alert=True)
    event.fields = {**fields, "not_from_you": True, **flagged(signs)}
    event.went_wrong()
    return [event]


def instructions_read(entries: list[dict]) -> list[str]:
    """Each file the session read as instructions, for the header of a
    trace: they steer a session as a prompt does, and one of them may
    have come with the project."""
    files = {
        (flat(file.path), flat(file.kind))
        for entry in entries
        for file, _ in files_read(attachment(entry))
    }
    lines = ["instructions read"] if files else []
    shown = sorted(files)[:MOST_LISTED]
    lines += [f"  {shortened(path)} ({kind[:PREVIEW_WIDTH]})" for path, kind in shown]
    if len(files) > len(shown):
        lines.append(f"  ... {len(files) - len(shown)} more")
    return lines


def _read_event(
    read: Sequence[Read],
    fields: dict,
    more: Callable[[int], str],
    when: float,
    who: Who,
) -> Event:
    """The event of what was read into the conversation, with the fields
    of what it is: each named, no more than MOST_LISTED of them and how
    many more there are (the line more says for that count), and the
    signs of every one, past those named too."""
    signs = flagged(sign for one in read for sign in one.planted)
    event = Event(when, who, Kind.CONTEXT, [], {**fields, **signs})
    if signs:
        event.went_wrong()
    named, rest = read[:MOST_LISTED], read[MOST_LISTED:]
    for one in named:
        event.say(one.line)
        for sign in one.planted:
            event.say(sign.shown, alert=True)
    if rest:
        event.say(more(len(rest)))
    for sign in (sign for one in rest for sign in one.planted):
        event.say(sign.shown, alert=True)
    return event


def _instructions_event(
    files: tuple[Instructions, ...], when: float, who: Who
) -> Event:
    """The event of files read as instructions."""
    fields = {"kind": INSTRUCTIONS, "files": [file.fields for file in files]}
    return _read_event(
        files, fields, lambda rest: f"instructions: ... {rest} more files", when, who
    )


def _given_event(texts: tuple[Given, ...], when: float, who: Who) -> Event:
    """The event of texts an attachment put before the model, all of one
    kind."""
    first = texts[0]
    fields = {
        "kind": GIVEN,
        "of": first.kind,
        "texts": [text.fields for text in texts],
    }
    return _read_event(
        texts, fields, lambda rest: f"{first.what}: ... {rest} more", when, who
    )


def _diagnostic_lines(file: dict) -> list[str]:
    """What a language server reported of one file: how many of each
    severity, then each message with its line."""
    found = [d for d in listed(file.get("diagnostics")) if isinstance(d, dict)]
    by_severity = [
        (severity, sum(d.get("severity") == severity for d in found))
        for severity in SEVERITIES
    ]
    counts = ", ".join(f"{n} {severity}" for severity, n in by_severity if n)
    lines = [f"diagnostics: {flat(file.get('uri', '?'))}: {counts or len(found)}"]
    for diagnostic in found:
        position = diagnostic.get("range")
        start = position.get("start") if isinstance(position, dict) else None
        line = counted(start.get("line")) if isinstance(start, dict) else None
        # A language server counts lines from 0
        at = f" line {line + 1}" if line is not None else ""
        severity = flat(diagnostic.get("severity", "?"))[:PREVIEW_WIDTH]
        said = shortened(flat(diagnostic.get("message", "")))
        lines.append(f"  {severity}{at}: {said}")
    return lines


class Asides:
    """Turns the entries of a transcript that are neither said nor done by
    the model into events, an entry at a time. What repeats is said once:
    Claude Code writes down the instructions and the mode of a session
    again and again, an event is what changed.

    What a language server reported is only told when verbose, it comes
    after every edit."""

    def __init__(self, verbose: bool, live: bool = False):
        self._verbose = verbose
        # Whether the transcript is followed as it is written, see Walk
        self._live = live
        # Each as it was last told, without the signs it shows: what is
        # given again is known so before it is looked at for them
        self._instructions: tuple[Instructions, ...] = ()
        self._nested: dict[str, Instructions] = {}
        self._given: dict[tuple[str, str], Given] = {}
        self._skills: tuple[int, tuple[str, ...]] = (0, ())
        self._mode = ""
        # The model and the effort last asked for, by what asked
        self._models: dict[str, tuple[str, str]] = {}
        # Why the model was last made to think anew, until a step is told
        self._dropped = ""
        # The pull request and the Remote Control session last named:
        # Claude Code names them again whenever it writes what it knows
        # of the session
        self._linked = ""
        self._bridge = ""

    def take(self, entry: dict, when: float) -> list[Event]:
        """The events an entry adds, none for one that is not an aside."""
        kind = entry.get("type")
        given, readers = entry, OF_THE_SESSION
        if kind == Entry.ATTACHMENT:
            given, readers = attachment(entry), ATTACHED
            kind = given.get("type")
        elif kind == Entry.SYSTEM:
            readers, kind = OF_THE_SYSTEM, entry.get("subtype")
        reader = readers.get(kind) if isinstance(kind, str) else None
        if reader is None:
            return []
        return reader(self, given, when, claude_of(entry))

    def prompted(self, entry: dict, when: float) -> list[Event]:
        """A prompt says the permission mode it was given in: an event
        when that is another than before."""
        return self._mode_set(entry, when, Who.CLAUDE)

    def dropped(self) -> str:
        """Why the model was made to think anew since the step before,
        empty when it was not: said once, with the step it cost."""
        why, self._dropped = self._dropped, ""
        return why

    def _instructions_read(self, given: dict, when: float, who: Who) -> list[Event]:
        """The files of instructions of the session: told when the set
        is new or one of them says other than it did, and looked at for
        signs then."""
        read = files_read(given)
        files = tuple(file for file, _ in read)
        if not files or files == self._instructions:
            return []
        self._instructions = files
        told = tuple(scanned_file(file, content) for file, content in read)
        return [_instructions_event(told, when, who)]

    def _nested_read(self, given: dict, when: float, who: Who) -> list[Event]:
        """A file of instructions Claude Code read later on, on top of
        those of the session: told when it is new or says other than it
        did, and looked at for signs then."""
        read = files_read(given)
        if not read or self._nested.get(read[0][0].path) == read[0][0]:
            return []
        file, content = read[0]
        _remember(self._nested, file.path, file)
        return [_instructions_event((scanned_file(file, content),), when, who)]

    def _texts_given(self, given: dict, when: float, who: Who) -> list[Event]:
        """Texts an attachment put before the model: told when one is new
        or says other than it did, and looked at for signs then, those it
        gives again are not."""
        return self._new_given(texts_put(given), when, who)

    def skill_given(self, entry: dict, when: float, who: Who) -> list[Event]:
        """The content of a skill as the Skill tool gave it (see
        skill_read), as a text an attachment put before the model."""
        given = skill_read(entry)
        return self._new_given([given] if given else [], when, who)

    def _new_given(
        self, texts: Sequence[tuple[Given, str]], when: float, who: Who
    ) -> list[Event]:
        """Of some texts put before the model, those that are new or say
        other than they did, told and looked at for signs."""
        new = [
            (text, said)
            for text, said in texts
            if self._given.get((text.kind, text.source)) != text
        ]
        for text, _ in new:
            _remember(self._given, (text.kind, text.source), text)
        told = tuple(scanned(text, said) for text, said in new)
        return [_given_event(told, when, who)] if told else []

    def _server_instructions(self, given: dict, when: float, who: Who) -> list[Event]:
        """The MCP servers that brought instructions, and those that went,
        each time, with the signs their instructions show (see
        _server_blocks): told as texts put before the model (given), with
        the servers added and gone."""
        added, removed = (
            names(given.get("addedNames")),
            names(given.get("removedNames")),
        )
        lines = []
        if added:
            lines.append("MCP server instructions: " + ", ".join(added))
        if removed:
            lines.append("MCP server instructions gone: " + ", ".join(removed))
        if not lines:
            return []
        texts = tuple(scanned(text, said) for text, said in texts_put(given))
        signs = [sign for text in texts for sign in text.planted]
        # Not named removed: that is what an event says of itself when it
        # was taken out of the transcript, see removed_events of session_trace.py
        fields = {
            "kind": GIVEN,
            "of": SERVER_INSTRUCTIONS,
            "texts": [text.fields for text in texts],
            "added": added,
            "gone": removed,
            **flagged(signs),
        }
        event = Event(when, who, Kind.CONTEXT, lines, fields)
        for sign in signs:
            event.say(sign.shown, alert=True)
        if signs:
            event.went_wrong()
        return [event]

    def _skills_listed(self, given: dict, when: float, who: Who) -> list[Event]:
        skills = names(given.get("names"))
        number = counted(given.get("skillCount")) or len(skills)
        listed = (number, tuple(skills))
        if not number or listed == self._skills:
            return []
        self._skills = listed
        more = "" if given.get("isInitial", True) else " more"
        line = f"skills: {number}{more} listed"
        if self._verbose and skills:
            line += ": " + ", ".join(skills)
        fields = {"kind": SKILLS, "count": number, "names": skills}
        return [Event(when, who, Kind.CONTEXT, [line], fields)]

    def _told(self, given: dict, when: float, who: Who) -> list[Event]:
        """What Claude Code told the model in the place of a prompt: that
        a task ended, or anything else it has a mode for, and what came
        from elsewhere than the user, by where it came from (see
        told_events). Not a line the user typed, which is a prompt, see
        typed_while_working."""
        mode = flat(given.get("commandMode") or "?")[:PREVIEW_WIDTH]
        said = given.get("prompt")
        origin = origin_of(given)
        if mode == TASK_NOTIFICATION:
            return [_task_event(said, when, who)]
        if not origin.users:
            events = told_events(origin, said, when, who, self._verbose, self._live)
            for event in events:
                event.fields["queued"] = True
            return events
        first = _first_line(said)
        line = f"told ({mode})" + (f": {first}" if first else "")
        # The mode under a name of its own: it is the session's to give,
        # and as the kind it could pass for one of those here, which are
        # the launcher's and say what else an event holds
        fields = {"kind": TOLD, "mode": mode, "text": said}
        return [Event(when, who, Kind.CONTEXT, [line], fields)]

    def _file_changed(self, given: dict, when: float, who: Who) -> list[Event]:
        """A file that changed since the model read it, each time, with
        what of it Claude Code gave the model, the lines that changed,
        looked at for signs: as a text put before the model (given)."""
        path = given.get("filename")
        if not isinstance(path, str):
            return []
        snippet = given.get("snippet")
        said = snippet if isinstance(snippet, str) else ""
        read = Held(EDITED, kept(path), len(said), digest=digest_of(said))
        event = _given_event((scanned(read, said),), when, who)
        event.fields["snippet"] = snippet
        return [event]

    def _diagnostics(self, given: dict, when: float, who: Who) -> list[Event]:
        files = [file for file in listed(given.get("files")) if isinstance(file, dict)]
        if not self._verbose or not files:
            return []
        lines = [line for file in files for line in _diagnostic_lines(file)]
        fields = {"kind": "diagnostics", "files": files}
        return [Event(when, who, Kind.CONTEXT, lines, fields)]

    def _thinking_dropped(self, given: dict, _when: float, _who: Who) -> list[Event]:
        dropped = given.get("newlyDropped")
        about = dropped if isinstance(dropped, dict) else {}
        blocks = counted(about.get("blockCount"))
        why = flat(about.get("reason") or "").replace("_", " ")[:PREVIEW_WIDTH]
        if blocks:
            said = f"{blocks} thinking block{'s' if blocks > 1 else ''} dropped"
            self._dropped = f"{said}, {why}" if why else said
        return []

    def _api_error(self, entry: dict, when: float, who: Who) -> list[Event]:
        """A request the API did not answer, see api_error_event."""
        return [api_error_event(entry, when, who)]

    def _compacted(self, entry: dict, when: float, who: Who) -> list[Event]:
        """The conversation was compacted, see compacted_event."""
        return [compacted_event(entry, when, who)]

    def _mode_set(self, entry: dict, when: float, _who: Who) -> list[Event]:
        """The permission mode of the session, an event when it is another
        than before: what the session was started in is in the header."""
        mode = kept(entry.get("permissionMode"))
        if not mode or entry.get("isSidechain"):
            return []
        was, self._mode = self._mode, mode
        if not was or was == mode:
            return []
        line = f"permissions: {shortened(flat(mode))}  was: {shortened(flat(was))}"
        return [Event(when, Who.CLAUDE, Kind.MODE, [line], {"mode": mode, "was": was})]

    def _requested(self, entry: dict, when: float, who: Who) -> list[Event]:
        """A request to the API says which model it asks and how hard it
        is to think: an event when that is another than the request
        before of the same kind asked for."""
        params = entry.get("params")
        if not isinstance(params, dict):
            return []
        config = params.get("output_config")
        effort = kept(config.get("effort")) if isinstance(config, dict) else ""
        asked = (kept(params.get("model")), effort)
        source = kept(entry.get("querySource"))
        was = self._models.get(source)
        if not asked[0] or (was is None and len(self._models) >= MOST_LISTED):
            return []
        self._models[source] = asked
        if was is None or was == asked:
            return []
        line = f"{_model_shown(*asked)}  was: {_model_shown(*was)}"
        fields = {
            "model": asked[0],
            "effort": asked[1] or None,
            "was_model": was[0],
            "was_effort": was[1] or None,
            "source": source,
        }
        return [Event(when, who, Kind.MODEL, [line], fields)]

    def _hook_ran(self, given: dict, when: float, who: Who) -> list[Event]:
        """A hook that ran, see hooks.py."""
        event = hook_event(given, when, who, self._verbose)
        return [event] if event else []

    def _stop_hooks(self, entry: dict, when: float, who: Who) -> list[Event]:
        """The hooks Claude Code ran as claude was to stop, see hooks.py."""
        return [summary_event(entry, when, who)]

    def _scheduled(self, entry: dict, when: float, who: Who) -> list[Event]:
        """A task of the session's schedule that fired: a turn that no
        user started, with the prompt it was given."""
        cron = shortened(flat(kept(entry.get("cron"))))
        prompt = _first_line(entry.get("prompt"))
        line = "scheduled task fired" + (f" ({cron})" if cron else "")
        fields = {
            "task_id": kept(entry.get("taskId")),
            "cron": kept(entry.get("cron")),
            "prompt": entry.get("prompt"),
        }
        return [
            Event(
                when, who, Kind.TASK, [f"{line}: {prompt}" if prompt else line], fields
            )
        ]

    def _memory_saved(self, entry: dict, when: float, who: Who) -> list[Event]:
        """Files written to the memory, see memory_saved_event."""
        event = memory_saved_event(entry, when, who)
        return [event] if event else []

    def _bridged(self, entry: dict, when: float, who: Who) -> list[Event]:
        """Remote Control was switched on, see remote_control_event."""
        return [remote_control_event(kept(entry.get("url")), when, who)]

    def _bridge_session(self, entry: dict, when: float, who: Who) -> list[Event]:
        """The Remote Control session the session is joined to, as Claude
        Code names it whenever it writes what it knows of the session:
        told when it is another than before, gone wrong throughout but
        when it was let go of."""
        bridge = kept(entry.get("bridgeSessionId"))
        if bridge == self._bridge:
            return []
        was, self._bridge = self._bridge, bridge
        if not bridge:
            line = f"remote control ended: {shortened(flat(was))}"
            return [
                Event(
                    when, who, Kind.REMOTE, [line], {"bridge_session": "", "was": was}
                )
            ]
        line = f"REMOTE CONTROL session: {shortened(flat(bridge))}"
        fields = {"bridge_session": bridge, "was": was}
        return [Event(when, who, Kind.REMOTE, [line], fields, wrong=Wrong.THROUGHOUT)]

    def _published(self, entry: dict, when: float, who: Who) -> list[Event]:
        """A change the session had published for review, a pull request
        created or pushed to, as Claude Code noted it: where, and how. Its
        values named as those of a pull request linked, see _pr_linked."""
        about = {name: kept(entry.get(key)) for name, key in _PUBLISHED_FIELDS.items()}
        named = [about["action"], about["repository"], about["identifier"]]
        if about["branch"]:
            named.append(f"branch {about['branch']}")
        said = ", ".join(shortened(flat(one)) for one in named if one)
        line = f"{shortened(flat(about['url'])) or '?'}" + (
            f" ({said})" if said else ""
        )
        return [Event(when, who, Kind.PUBLISHED, [line], about)]

    def _pr_linked(self, entry: dict, when: float, who: Who) -> list[Event]:
        """The pull request the session is linked to, as Claude Code names
        it whenever it writes what it knows of the session: told when it
        is another than before."""
        url = kept(entry.get("prUrl"))
        if not url or url == self._linked:
            return []
        self._linked = url
        number, repo = counted(entry.get("prNumber")), kept(entry.get("prRepository"))
        identifier = f"#{number}" if number is not None else ""
        said = shortened(flat(", ".join(filter(None, (identifier, repo)))))
        line = f"pull request: {shortened(flat(url))}" + (f" ({said})" if said else "")
        fields = {"url": url, "repository": repo, "identifier": identifier}
        return [Event(when, who, Kind.PUBLISHED, [line], fields)]

    def _denied(self, entry: dict, when: float, who: Who) -> list[Event]:
        """A call the permissions refused, see denied_event."""
        return [denied_event(entry, when, who)]

    def _fell_back(self, entry: dict, when: float, who: Who) -> list[Event]:
        """Another model gone on with, see fell_back_event."""
        return [fell_back_event(entry, when, who)]


# The events below are of what the transcript and what Claude Code says
# over the pipe both tell, which line mode tells from the pipe as it
# comes (see notices.py of chat): each made of a mapping in either shape,
# the entry of the transcript or the message of the pipe, which name the
# same in their own way, see _either.

# Of what was done to a memory, no word longer than this is taken
VERB_WIDTH = 20


def _either(said: dict, *keys: str) -> object:
    """The value of the first of keys that a mapping has, none when it
    has none of them: as a transcript names it (retryInMs), and as
    Claude Code says it over the pipe (retry_delay_ms)."""
    return next((said[key] for key in keys if key in said), None)


def api_error_event(said: dict, when: float, who: Who) -> Event:
    """A request the API did not answer, or answered with an error,
    which Claude Code tries again: as a transcript notes it (api_error),
    or as Claude Code says it over the pipe (api_retry), of a subagent
    too, whose error is the kind it was of. Gone wrong throughout."""
    error = _either(said, "error", "error_category")
    about = error if isinstance(error, dict) else {"message": error}
    told = about.get("formatted") or about.get("message")
    why = shortened(flat(told)) if isinstance(told, str) and told else "no reason given"
    line = f"API error: {why}"
    fields: dict = {"error": why}
    wait = seconds(_either(said, "retryInMs", "retry_delay_ms"))
    attempt = counted(_either(said, "retryAttempt", "attempt"))
    most = counted(_either(said, "maxRetries", "max_retries"))
    if wait is not None:
        line += f", tried again after {wait:.1f}s"
        fields["retry_in"] = wait
    if attempt:
        line += f" (retry {attempt}" + (f" of {most})" if most else ")")
        fields.update(retry=attempt, retries=most)
    return Event(when, who, Kind.API, [line], fields, wrong=Wrong.THROUGHOUT)


def compacted_event(said: dict, when: float, who: Who) -> Event:
    """The conversation was summed up to make room: what the model knows
    of what came before is from then on the summary. With how many
    tokens it held before, and after when that is said."""
    given = said.get("compactMetadata") or said.get("compact_metadata")
    about = given if isinstance(given, dict) else {}
    trigger = flat(about.get("trigger") or "")[:PREVIEW_WIDTH]
    before = counted(_either(about, "preTokens", "pre_tokens"))
    after = counted(_either(about, "postTokens", "post_tokens"))
    line = "the conversation was compacted" + (f" ({trigger})" if trigger else "")
    if before:
        line += f", {amount(before)} tokens before"
        line += f", {amount(after)} after" if after is not None else ""
    fields = {"trigger": trigger or None, "pre_tokens": before, "post_tokens": after}
    return Event(when, who, Kind.COMPACT, [line], fields)


def memory_saved_event(said: dict, when: float, who: Who) -> Event | None:
    """Files Claude Code wrote to its memory, which a later session of
    the project is given, each with what was done to it when that is
    said (updated), none when no file is named."""
    paths = [
        path
        for path in every(_either(said, "writtenPaths", "written_paths"))
        if isinstance(path, str)
    ]
    if not paths:
        return None
    verb = _verb(said.get("verb")) or "saved"
    lines = [f"{verb}: {shortened(flat(path))}" for path in paths[:MOST_LISTED]]
    if len(paths) > MOST_LISTED:
        lines.append(f"{verb}: ... {len(paths) - MOST_LISTED} more")
    return Event(when, who, Kind.MEMORY, lines, {"paths": paths})


def _verb(said: object) -> str:
    """What was done to a memory as Claude Code says it (Updated), in
    small letters, empty for what is no word of so many letters."""
    if not isinstance(said, str) or len(said) > VERB_WIDTH:
        return ""
    return said.lower() if said.isascii() and said.isalpha() else ""


def denied_event(said: dict, when: float, who: Who) -> Event:
    """A call the permissions refused, as Claude Code noted it apart
    from its result: of which tool, and why. Gone wrong throughout."""
    tool = kept(said.get("tool_name"))
    why = said.get("decision_reason") or said.get("message")
    reason = shortened(flat(why)) if isinstance(why, str) and why else ""
    line = f"permission DENIED: {shortened(flat(tool)) or '?'}"
    fields = {
        # Not named tool: no other event than a call has that, see
        # call_event of calls.py
        "denied_tool": tool,
        "call": kept(said.get("tool_use_id")),
        "reason": why if isinstance(why, str) else None,
    }
    line += f": {reason}" if reason else ""
    return Event(when, who, Kind.MODE, [line], fields, wrong=Wrong.THROUGHOUT)


def fell_back_event(said: dict, when: float, who: Who) -> Event:
    """Claude Code went on with another model than the one asked for:
    when that one failed, or refused the request, which is gone
    wrong."""
    was = kept(_either(said, "originalModel", "original_model"))
    model = kept(_either(said, "fallbackModel", "fallback_model"))
    trigger = kept(said.get("trigger"))
    refused = said.get("subtype") == "model_refusal_fallback" or trigger == "refusal"
    line = f"{shortened(flat(model)) or '?'}  was: {shortened(flat(was)) or '?'}"
    category = kept(_either(said, "apiRefusalCategory", "api_refusal_category"))
    if refused:
        line += ", the model REFUSED the request" + (
            f" ({shortened(flat(category))})" if category else ""
        )
    elif trigger:
        line += f", fell back: {shortened(flat(trigger))}"
    fields = {
        "model": model,
        "was_model": was,
        "trigger": trigger,
        "refused": refused,
        "category": category or None,
    }
    event = Event(when, who, Kind.MODEL, [line], fields)
    if refused:
        event.alerts.add(0)
        event.went_wrong()
    return event


# What reads the entries of each kind that Asides tells of: of an
# attachment, of the system, and of the session itself, each by its kind
# as Claude Code names it. One more is one more here, and see untold_kinds
# of transcript.py for those that are known to tell nothing.
type Reader = Callable[[Asides, dict, float, Who], list[Event]]
ATTACHED: dict[str, Reader] = {
    # First, so that those of them read in a way of their own below
    # (a file that changed, the instructions of MCP servers) are so
    **dict.fromkeys(TEXTS_HELD, Asides._texts_given),
    INSTRUCTIONS: Asides._instructions_read,
    NESTED: Asides._nested_read,
    SERVER_INSTRUCTIONS: Asides._server_instructions,
    "skill_listing": Asides._skills_listed,
    "queued_command": Asides._told,
    EDITED: Asides._file_changed,
    "diagnostics": Asides._diagnostics,
    "thinking_drop": Asides._thinking_dropped,
    **dict.fromkeys(GIVING, Asides._texts_given),
    **dict.fromkeys(HOOK_RUNS, Asides._hook_ran),
}
OF_THE_SYSTEM: dict[str, Reader] = {
    "api_error": Asides._api_error,
    "compact_boundary": Asides._compacted,
    STOP_SUMMARY: Asides._stop_hooks,
    "scheduled_task_fire": Asides._scheduled,
    "memory_saved": Asides._memory_saved,
    "bridge_status": Asides._bridged,
    "code_change_published": Asides._published,
    "permission_denied": Asides._denied,
    "model_fallback": Asides._fell_back,
    "model_refusal_fallback": Asides._fell_back,
}
OF_THE_SESSION: dict[str, Reader] = {
    "permission-mode": Asides._mode_set,
    "api-request": Asides._requested,
    "pr-link": Asides._pr_linked,
    "bridge-session": Asides._bridge_session,
}


def _first_line(said: object) -> str:
    """The first line of a text a transcript gives, cut to the width of
    a preview, empty for what is no text."""
    text = clean(said).strip() if isinstance(said, str) else ""
    return shortened((text.splitlines() or [""])[0])


def _remember[K, V](remembered: dict[K, V], key: K, value: V) -> None:
    """Keep what was last told of something, forgetting the oldest past
    MOST_REMEMBERED: what is forgotten is told again."""
    remembered.pop(key, None)
    remembered[key] = value
    forget_oldest(remembered, MOST_REMEMBERED)


def _model_shown(model: str, effort: str) -> str:
    said = shortened(flat(model))
    return f"{said}, effort {shortened(flat(effort))}" if effort else said
