"""Reading the transcript Claude Code keeps of each session in
~/.claude/projects (every prompt, reply, tool call and result) as events.
What an entry holds is read in entries.py, a tool call and how it ended
in calls.py, and what a transcript tells besides in told.py.

The transcript is written from inside the sandbox, so it is a convenience
for review and not an audit log, a session could rewrite its own. For the
same reason nothing in it is trusted here, see events.py, and no shape it
can be given stops the reading."""

from __future__ import annotations

import math
import re
import sys
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Hashable, Iterator
from dataclasses import dataclass, field
from datetime import datetime

from ...budget import Budget
from ...events import Event, Kind, Stage, Who, Wrong, clean, flat
from ...files import Unreadable
from ...recording.procwatch import Secrets
from ..brief import TALK_LINES, VERBOSE_OUTPUT, amount, clip, shortened
from ..shown import size
from ..unicode_known import known_lower
from .calls import (
    SERVER_CALLS,
    call_event,
    call_label,
    server_call_event,
    tell_result,
)
from .entries import (
    INPUT_TOKENS,
    KEPT_WIDTH,
    as_typed,
    calls_issued,
    claude_of,
    content_blocks,
    entry_times,
    given_by_call,
    interrupt_of,
    is_compact_summary,
    is_prompt,
    is_told,
    kept,
    local_time,
    message_content,
    model_of,
    origin_of,
    said_by_command,
    step_of,
    step_tokens,
    step_usage,
    text_blocks,
    tool_results,
)
from .given import digest_of
from .kinds import Block, Entry
from .outcomes import (
    FILE_TOOLS,
    NO_PATCH,
    SERVER_RESULTS,
    ChangedFile,
    Outcome,
    Patch,
    files_changed,
    outcome,
    patch_noted,
    said_source,
)
from .told import (
    ATTACHED,
    OF_THE_SESSION,
    OF_THE_SYSTEM,
    Asides,
    attachment,
    compact_summary_events,
    interrupted_event,
    told_events,
    typed_while_working,
)

# What the live walks of what is followed keep of the calls and steps of
# their transcripts, all of them together, in bytes as Python holds it
# (see Kept): the calls that wait for a result and those that had one,
# the steps whose use was shown, and the step each side of a conversation
# is at with the calls it issued in it. The busiest project here, 13 days
# of work in 348 transcripts walked live as one follow from their start,
# keeps 31 MB, its busiest session 5 MB with its subagents: so much is
# twice the first, and a follow lets go of nothing a session did not
# make it. Past it, what was kept earliest is let go of first.
MOST_KEPT = 64_000_000
# What a thing kept costs besides its texts: its place in the mapping it
# is in and in Kept, and the object it is, as Python holds a call kept
# with short texts, measured
KEPT_COST = 500
# What a call in the list of those of a step costs besides its id
CALL_IN_STEP_COST = 8
# What is said once the live walks of what is followed let go of what
# they kept, see Kept
NOT_ALL_REMEMBERED = "NOT ALL REMEMBERED"
# The live walks of what is followed compare the sides of Edits in no more
# steps than this (see Sides) in each while of so many seconds, all
# together, see Renewed: about a fifth of a second of comparing in each
# while, more than ten times what the Edits of the busiest session here
# took in all its hours
LIVE_SECONDS = 1.0
LIVE_STEPS = 2_000_000
# Of the call a result is named after, when other things came between
CALL_LABEL_WIDTH = 100
# What a result is named after when its call is nowhere to be found, and
# the tool it is then of, as a call without a name has it
NO_CALL = "a call the transcript does not have"
NO_TOOL = "?"
# What a live result is named after once its call may have been let go
# of, see Kept: which it was, or one of before the following began, is
# not known
NOT_KNOWN = (
    f"a call not known: let go of ({NOT_ALL_REMEMBERED}),"
    " or of before the following began"
)
# What is said, live, of a call the model went on without a result of
WENT_ON = "result: none recorded, the session went on without one"
# What is said of a call under the id of one that waits for its result
REUSED_ID = "THE ID OF A CALL BEFORE IT, whose result it is not told with"
# Of the entries that are no event of a trace, how many kinds are named
# when they are counted, and how much of the name of one
UNTOLD_KINDS = 8
KIND_WIDTH = 40
# How Claude Code records what a command the user gave it said (see
# as_typed for the command), in tags of their own
_COMMAND_SAID = re.compile(r"<local-command-(stdout|stderr)>")
# A step that reads less than one in so many of what the step before read
# from the cache has missed it
MISS_SHARE = 2
# What is said ahead of a prompt that was typed while claude worked
TYPED_MEANWHILE = "(typed while claude worked)"
# Of the id of a call or of a step, as much as a live walk keeps to know
# it by: Claude Code's are some tens of characters, and a longer one is
# kept as what it hashes to, see bounded_id
ID_WIDTH = 200
# The kinds of what a transcript holds that a walk reads, besides those
# told.py reads: the entries of the conversation and of a command of
# Claude Code's. And what the launcher could not read, which is told by
# the class of its entry and not by a kind, see Unreadable. The blocks of
# the conversation it reads are those of BLOCK_READERS.
READ_ENTRIES = frozenset({Entry.USER, Entry.ASSISTANT, Entry.ATTACHMENT, Entry.SYSTEM})
READ_SUBTYPES = frozenset({"local_command"})
# The kinds known to tell nothing worth a line, as Claude Code 2.1.326
# names them: those that keep the transcript's own books (its title and
# tags, what it is linked to, latches and snapshots, the shape of a
# request), those that put before the model what is Claude Code's own
# (its environment, the date, its model, the tools and agents it lists,
# its reminders, what it says of a path or a name the user typed), those
# it puts nothing before the model of, and what the model thought. Every
# kind of attachment its binary turns into what the model is given is
# one of these or read (see ATTACHED of told.py), and read where it holds
# a text Claude Code did not write itself. Any other kind is counted in
# the header of a trace, see untold_kinds: it is new, and a trace that
# said nothing of it would read as if it were not there.
SILENT_ENTRIES = frozenset(
    {
        "progress",
        "file-history-snapshot",
        "file-history-delta",
        Entry.LAST_PROMPT,
        "continued-in",
        "resume-head-vouch",
        "content-replacement",
        "data-flow-records",
        "data-flow-incomplete",
        "derived-from",
        "api-request-shape",
        "api-request-blob",
        "api-request-route",
        "call-started",
        "fork-context-ref",
        "frame-link",
        "summary",
        "custom-title",
        "ended-by-model",
        Entry.AI_TITLE,
        "tag",
        "relocated",
        "agent-name",
        "agent-color",
        "agent-setting",
        "artifact-comment-monitor",
        "artifact-autoreact-ledger",
        "history-suppression",
        "attribution-snapshot",
        "mode",
        "isolation-latch",
        "session-owner",
        "dev-mods",
        "memory-mode",
        "atis-latch",
        "tools-used",
        "worktree-state",
        Entry.COST_STATE,
        Entry.QUEUE_OPERATION,
        "observer-ref",
        "repl-mode",
    }
)
SILENT_ATTACHMENTS = frozenset(
    {
        "silent_turn_reminder",
        "prompt_snapshot",
        "environment",
        "deferred_tools_delta",
        "deferred_tools_record",
        "remote_session_change",
        "model",
        "date",
        "session_context",
        "credential_org",
        "agent_listing_delta",
        "auto_mode",
        "read_truncation_notice",
        "unknown_command_fallback",
        "command_permissions",
        "todo_reminder",
        "task_reminder",
        "tool_search_usage_reminder",
        "plan_mode",
        "plan_mode_reentry",
        "attention_budget",
        "context_efficiency",
        "mcp_dropped_tools_delta",
        # The decision of a hook on a call, which the result of the call
        # says (REFUSED by hook)
        "hook_permission_decision",
        # Of Claude Code's own words, with a path, a name or a count in
        # them, or what the user typed
        "advisor_tool",
        "agent_mention",
        "at_mention_reference",
        "auto_mode_exit",
        "bash_output_audience_note",
        "batching_reminder",
        "budget_usd",
        "claude_app_notice",
        "compact_file_reference",
        "coordinator_context",
        "date_change",
        "elapsed_time_reminder",
        "inlined_image_paths",
        "instruction_files_not_loaded",
        "linked_plugin_tools_note",
        "opened_file_in_ide",
        "output_limit_note",
        "output_token_usage",
        "pdf_reference",
        "peer_mention",
        "plan_mode_exit",
        "proactivity",
        "repl_mcp_needs_auth",
        "secondary_reminder",
        "skill_mention",
        "team_context",
        "thread_state",
        "token_usage",
        "tool_hosts_correction",
        "tool_hosts_notice",
        "total_tokens_reminder",
        "ultra_effort_enter",
        "ultra_effort_exit",
        "ultrathink_effort",
        "widget_context_hint",
        "workflow_keyword_request",
        "workflow_size_guideline_change",
        # Of which Claude Code puts nothing before the model
        "advisor_stripped",
        "already_read_file",
        "async_hook_response_batch",
        "audio_transcript",
        "autocheckpointing",
        "background_task_status",
        "batching_reminder_sent",
        "compaction_reminder",
        "companion_intro",
        "context_tip",
        "current_session_memory",
        "echo_activities",
        "edited_image_file",
        "fold_nudge",
        "goal_status",
        "goals",
        "max_turns_reached",
        "message_pdf_reads",
        "pen_mode_enter",
        "pen_mode_exit",
        "project_doc_reads",
        "projects_thread_ask",
        "prompt_as_file",
        "prompt_render_point",
        "secondary_reminder_sent",
        "session_cron_carry",
        "structured_output",
        "task_progress",
        "teammate_shutdown_batch",
        "thinking_reminder",
        "thinking_stripped",
        "todo",
        "tool_host_result_lines",
        "tool_results_cut",
        "ultramemory",
        "ultrawork_request",
        "verify_plan_reminder",
        "whole_texts_withdrawn",
        "withheld_memory",
    }
)
SILENT_SUBTYPES = frozenset({"turn_duration", "informational", "away_summary"})
SILENT_BLOCKS = frozenset(
    {Block.THINKING, Block.REDACTED_THINKING, Block.IMAGE, Block.DOCUMENT}
)


def command_said(content: str) -> list[str]:
    """What a command of Claude Code's said, each part it is recorded in:
    what it wrote to its output and to its errors, in their order."""
    parts: list[str] = []
    at = 0
    # The kinds that have no end from here on
    open_ended: set[str] = set()
    for opening in _COMMAND_SAID.finditer(content):
        kind = opening[1]
        if opening.start() < at or kind in open_ended:
            continue
        closing = f"</local-command-{kind}>"
        end = content.find(closing, opening.end())
        if end < 0:
            open_ended.add(kind)
            continue
        parts.append(content[opening.end() : end])
        at = end + len(closing)
    return parts


def _command_event(when: float, content: object, verbose: bool) -> Event | None:
    """What a command of Claude Code's said (/model, /context), which the
    model had no part in. None for a content that holds nothing said."""
    said = command_said(content) if isinstance(content, str) else []
    text = "\n".join(said).strip()
    lines = [line for line in clean(text).splitlines() if verbose or line.strip()]
    if not lines:
        return None
    details = clip(lines, verbose, TALK_LINES)
    return Event(when, Who.CLAUDE, Kind.COMMAND, details, {"text": text})


def _talk_event(when: float, who: Who, block: dict, verbose: bool) -> Event | None:
    """A prompt or a reply, none for one without text."""
    said = clean(block.get("text", ""))
    text = (as_typed(said) if who is Who.USER else said).strip().splitlines()
    if not verbose:
        # Paragraph breaks would use up the preview
        text = [line for line in text if line.strip()]
    if not text:
        return None
    what = Kind.PROMPT if who is Who.USER else Kind.REPLY
    return Event(
        when, who, what, clip(text, verbose, TALK_LINES), {"text": block["text"]}
    )


def _unreadable_event(when: float, entry: Unreadable) -> Event:
    """What the launcher could not read of the transcript, see Unreadable
    of files.py: what a session did there is not told, that it is so is.
    When is not known either, it is put where it was found."""
    text = entry["text"]
    details = [f"UNREADABLE line of the transcript: {shortened(flat(text))}"]
    fields = {"unreadable_line": True, "text": text}
    return Event(
        when, Who.SANDBOX, Kind.TRANSCRIPT, details, fields, wrong=Wrong.THROUGHOUT
    )


def _let_go_event(when: float, most: int) -> Event:
    """That the live walks of what is followed let go of some of what
    they kept, past most bytes of it, see Kept: what that changes of what
    they tell from then on."""
    said = (
        f"{NOT_ALL_REMEMBERED}: the calls and steps of the transcripts"
        f" followed hold more than {size(most)}, the earliest are let go of:"
        " a later result of one is shown as of a call not known, and one"
        " the session went on without is not said to be"
    )
    fields = {"not_all_remembered": True, "most_kept": most}
    return Event(
        when, Who.SANDBOX, Kind.TRANSCRIPT, [said], fields, wrong=Wrong.THROUGHOUT
    )


def kind_named(kind: object) -> str:
    """A kind of what a transcript holds as it is named in a count: on
    one line and no longer than KIND_WIDTH, the session's to choose, as
    the JSON it was read from when it is no text, ? when there is none."""
    return flat("?" if kind is None else kind)[:KIND_WIDTH]


def kinds_counted(kinds: Counter[str]) -> str:
    """Kinds as they are counted on a line, the most first: no more than
    UNTOLD_KINDS of them, then that there are more."""
    named = [f"{count} {kind}" for kind, count in kinds.most_common(UNTOLD_KINDS)]
    if len(kinds) > UNTOLD_KINDS:
        named.append("...")
    return ", ".join(named)


def _untold_event(when: float, entries: list[dict]) -> Event:
    """Entries of a transcript that add to no event, as one that counts
    them by their kind: a step in which the model only thought, a title,
    a mode or a model with nothing before it to have changed from. Said
    of those that were taken out of a transcript (see taken_out_events),
    where nothing is to go without a word. Each is whole in --json."""
    kinds = Counter(kind_named(entry.get("type", "?")) for entry in entries)
    count = "1 line that is" if len(entries) == 1 else f"{len(entries)} lines that are"
    detail = f"{count} no event of a trace ({kinds_counted(kinds)}), see --json"
    return Event(when, Who.SANDBOX, Kind.TRANSCRIPT, [detail], {"entries": entries})


def _untold_kind(entry: dict) -> list[str]:
    """What of an entry is of a kind the trace neither reads nor knows to
    tell nothing worth a line (see SILENT_ENTRIES), each by what it is
    and its kind: the entry itself, the attachment or the subtype of the
    system it is, or each block of its content. Nothing of what the
    launcher could not read, which is told on its own."""
    if isinstance(entry, Unreadable):
        return []
    kind = entry.get("type")
    if not isinstance(kind, str):
        return [f"entry {kind_named(kind)}"]
    if kind not in READ_ENTRIES and kind not in OF_THE_SESSION:
        return [] if kind in SILENT_ENTRIES else [f"entry {kind_named(kind)}"]
    if kind == Entry.ATTACHMENT:
        given = attachment(entry).get("type")
        known = isinstance(given, str) and (
            given in ATTACHED or given in SILENT_ATTACHMENTS
        )
        return [] if known else [f"attachment {kind_named(given)}"]
    if kind == Entry.SYSTEM:
        subtype = entry.get("subtype")
        known = isinstance(subtype, str) and (
            subtype in OF_THE_SYSTEM
            or subtype in READ_SUBTYPES
            or subtype in SILENT_SUBTYPES
        )
        return [] if known else [f"system {kind_named(subtype)}"]
    if kind not in (Entry.USER, Entry.ASSISTANT):
        return []
    parts = (block.get("type") for block in content_blocks(entry))
    return [
        f"block {kind_named(part)}"
        for part in parts
        if not isinstance(part, str)
        or (part not in READ_BLOCKS and part not in SILENT_BLOCKS)
    ]


def untold_kinds(entries: list[dict]) -> Counter[str]:
    """How many of each kind of what the entries hold the trace neither
    reads nor knows to tell nothing worth a line: of the entries, the
    attachments, the subtypes of the system and the blocks of content.
    Empty for the attachments of every kind Claude Code 2.1.326 turns
    into what the model is given, and for the rest it was seen to write:
    a kind it writes later is counted, not let go without a word."""
    return Counter(kind for entry in entries for kind in _untold_kind(entry))


def _read_anew(used: dict[str, int], before: int) -> int:
    """How much of the conversation a step read at full price that the
    step before had left in the cache, 0 when the cache held: a step
    reads again what the one before read, and less than half of that
    from the cache is a miss. The conversation then changed near its
    start (another model, thinking that was dropped), or the cache was
    let go of over a pause. Before is what the step before read."""
    if used["cache_read_input_tokens"] * MISS_SHARE >= before:
        return 0
    return sum(used[kind] for kind in INPUT_TOKENS) - used["cache_read_input_tokens"]


def _step_event(
    when: float, who: Who, usage: dict, model: str | None = None
) -> Event | None:
    """What a step of the model used, none when that is nothing: the
    tokens it wrote, and the ones it read with how many of them are new
    since the step before, which is what the results it was given and the
    prompt took. With the model that took it, where its entry names one."""
    used = step_tokens(usage)
    read = sum(used[kind] for kind in INPUT_TOKENS)
    if not read and not used["output_tokens"]:
        return None
    thinking = used["thinking_tokens"]
    new = read - used["cache_read_input_tokens"]
    detail = (
        f"{amount(used['output_tokens'])} tokens out"
        + (f" ({amount(thinking)} thinking)" if thinking else "")
        + f", {amount(read)} in ({amount(new)} new)"
    )
    fields: dict = {**used, "model": model} if model is not None else dict(used)
    return Event(when, who, Kind.STEP, [detail], fields)


@dataclass
class OpenCall:
    """A tool call that has no result yet, as much of it as its result
    needs: a live walk keeps thousands, each as long as the session
    likes, and keeps none of them longer than KEPT_WIDTH."""

    who: Who
    # The cleaned name of the tool
    name: str
    # When the call was issued, none when its entry does not say
    started: datetime | None
    # What the call is shown by, to name it next to its result
    label: str
    # Its event, to add the result to. None in a live walk, where the
    # result is an event of its own.
    event: Event | None
    # What it and its result are tied by in a live walk, see Event.link
    link: str = ""
    # Where what it reads is said to be from, see said_source
    source: str = ""


def _open_call(event: Event, entry: dict, block: dict, whole: bool) -> OpenCall:
    """A call as its result needs it, by its event, the entry it is in
    and the call itself. Its result is added to the event when the two
    are told as a whole, and is an event of its own when not."""
    name = event.fields["tool"]
    # Before the event has what it is tied by: a result shows that itself
    label = (call_label(event) or name)[:CALL_LABEL_WIDTH]
    source = said_source(block.get("input"))[:KEPT_WIDTH]
    added_to = event if whole else None
    return OpenCall(
        event.who, name[:KEPT_WIDTH], local_time(entry), label, added_to, source=source
    )


def _first_of_entry(told: dict[int, int], entry: dict, block: dict) -> bool:
    """Whether a result is the first of its entry to be told, by what the
    first of each entry is, in told: the files a command changed go with
    it, Claude Code notes them once for the entry, see outcome. Each
    entry and result by what it is, not by what it holds: the session
    can write many alike."""
    return told.setdefault(id(entry), id(block)) == id(block)


def bounded_id(said: str) -> str:
    """The id of a call or of a step as a live walk keeps it: as it is,
    or what it hashes to when it is longer than ID_WIDTH, which a session
    can make it, for each of thousands, see digest_of."""
    if len(said) <= ID_WIDTH:
        return said
    return f"blake2b:{digest_of(said).hex()}"


def _side_of(who: Who, entry: dict) -> tuple[Who, str]:
    """Whose side of a conversation an entry is of: claude's, or that of
    one subagent, which Claude Code names in each entry of its, kept as
    the id of a call is, see bounded_id."""
    return who, bounded_id(kept(entry.get("agentId")))


class Renewed:
    """A budget made anew every so many seconds, for the live walks of
    what is followed, which run as long as their sessions do: a budget
    of all of that would be spent for good within hours, and every Edit
    after it shown as not compared. Renewed by the clock, not by a look
    or a turn, which are the follower's and the chat's to have, and
    which a walk knows nothing of: comparing then takes no more than its
    share of each while, however often what is followed is looked at and
    however the session writes its Edits, and a session can have no more
    than those of one while go uncompared."""

    def __init__(
        self,
        seconds: float = LIVE_SECONDS,
        most_steps: int = LIVE_STEPS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._seconds = seconds
        self._most_steps = most_steps
        self._clock = clock
        self._began = clock()
        self._budget = self._made()

    def _made(self) -> Budget:
        """The budget of a while, of so many steps. Its time is the
        while's, which is kept here: a deadline of its own could pass
        between the budget being given and the comparing it is for."""
        return Budget(math.inf, most_steps=self._most_steps, clock=self._clock)

    def now(self) -> Budget:
        """The budget of the while it is now, made when the last is
        over."""
        now = self._clock()
        if now - self._began >= self._seconds:
            self._began = now
            self._budget = self._made()
        return self._budget


class Kept:
    """What the live walks of what is followed keep of what their
    transcripts say, by one count over all of it: a session writes as
    many calls, steps and sides of a conversation as it likes, in as many
    transcripts, and a bound on each of those is none on all of them. In
    bytes, as Python holds them (see KEPT_COST): the texts of a call are
    as long as the session makes them. Past most, what was kept earliest
    is let go of first, whichever walk it is of, until there is room, and
    that is said once, see newly_let_go. What a walk no longer used kept
    stays until then, kept earliest.

    Each thing is kept under a key of a mapping of a walk, and every
    change of that mapping goes through put and drop: the mapping is held
    here with what it keeps, so that what is known by its id is not that
    of another made later."""

    def __init__(self, most: int = MOST_KEPT) -> None:
        self.most = most
        # What all that is kept costs together
        self.size = 0
        # Each thing kept, by its mapping and its key there, in the order
        # it was kept in, with the mapping and what it costs
        self._kept: OrderedDict[tuple[int, Hashable], tuple[dict, int]] = OrderedDict()
        # How many things were let go of, and whether that was said
        self.let_go = 0
        self._said = False

    def put(self, mapping: dict, key: Hashable, value: object, cost: int) -> None:
        """Keep a value under a key of a mapping, as the latest kept and
        at so many bytes, in the place of what it held there. What was
        kept earliest is let go of past most, this too when it costs more
        on its own."""
        self.drop(mapping, key)
        mapping[key] = value
        self._kept[(id(mapping), key)] = (mapping, cost)
        self.size += cost
        while self.size > self.most:
            (_, gone), (held, cost) = self._kept.popitem(last=False)
            self.size -= cost
            held.pop(gone, None)
            self.let_go += 1

    def drop(self, mapping: dict, key: Hashable) -> object:
        """No longer keep what a mapping holds under a key, which is
        given, none when it holds nothing there."""
        found = self._kept.pop((id(mapping), key), None)
        if found is not None:
            self.size -= found[1]
        return mapping.pop(key, None)

    def newly_let_go(self) -> bool:
        """Whether anything was let go of, said once: from then on the
        count is full, and what a walk knows of a call is not all it
        made."""
        if self._said or not self.let_go:
            return False
        self._said = True
        return True


def _cost(*texts: str) -> int:
    """What a thing a live walk keeps costs, see Kept: its texts as
    Python holds them, and the rest of it."""
    return KEPT_COST + sum(map(sys.getsizeof, texts))


def _call_cost(key: str, call: OpenCall) -> int:
    """What a call a live walk keeps costs, by the key it is kept under,
    see Kept."""
    return _cost(key, call.name, call.label, call.link, call.source)


@dataclass
class AtStep:
    """Of one side of a conversation, live, the step it is at, by its id,
    with the calls it issued in it, by theirs, and what that costs to
    keep, see Kept."""

    step: str
    calls: list[str]
    cost: int


@dataclass(frozen=True)
class WalkOptions:
    """How a transcript is walked, see Walk."""

    verbose: bool = False
    # Over a transcript as it is written, not one that is all there
    live: bool = False
    # Whether a live result always names its call, for when not every
    # event is shown
    name_results: bool = False
    # Whether what each step of the model used is told without verbose too
    steps: bool = False
    # With verbose, how many lines of the start and of the end of a
    # call's output are told, see output_shown
    output_ends: tuple[int, int] = VERBOSE_OUTPUT
    # Whether the lines of the events are for anyone to read. They are not
    # as JSON Lines, which has the values alone: what takes long to lay
    # out and is no value, the diff of an Edit, is then left out.
    lines: bool = True
    # The files of secrets of the session, which a call of Claude Code's
    # own file tools is flagged on (see secrets_of): made once by what
    # walks, from the settings and the directories the session had. None
    # flags no call.
    secrets: Secrets | None = None
    # What comparing the sides of an Edit takes from (see Sides): the one
    # budget of a trace, or live that of the while it is, see Renewed.
    # Made once by what walks, for all it walks.
    budget: Budget | Renewed = field(kw_only=True)
    # What live walks keep, all of them made with these options together,
    # see Kept
    kept: Kept = field(default_factory=Kept, kw_only=True)


@dataclass(frozen=True)
class OtherPart:
    """Of a transcript that lines were taken out of, the part a walk is
    not over: what is left of it for a walk over what was taken out, and
    the other way round. A call can be in one part and its result in the
    other, and neither is to go untold for it."""

    # Each call there by its id, with the entry it is in: a result that
    # has no call where it is walked is named after the one found here
    calls: dict[str, tuple[dict, dict]] = field(default_factory=dict)
    # Each result there the same way, for a walk over what was taken
    # out: a call left without a result ended as the one found here says.
    # None for a walk over what is left, which is told as it is.
    results: dict[str, tuple[dict, dict]] = field(default_factory=dict)


class Walk:
    """Turns the entries of a transcript into events, an entry at a time
    and in their order: each prompt, reply and tool call, what a command
    of Claude Code's said, ahead of what a step of the model did, what
    the step used, and what the session was told or became besides, see
    told.py.

    There are two ways to walk. Over a transcript that is all there, a call
    and its result are one event: the result is added to the event of its
    call when it is found, and end marks the calls left without one. Live,
    over a transcript as it is written, events are shown as they come and
    cannot change later: a result is an event of its own, named after its
    call when something else came between the two (always with
    name_results, for when not every event is shown), and both carry the
    id of the call and its number. Of what is said only the first line is
    shown. What a live walk remembers is bounded, the transcript is the
    session's to write, and so is what comparing the sides of its Edits
    takes, by the budget of the whole it is part of, see WalkOptions. So
    is what it keeps of calls and steps, by one count with the other live
    walks of the whole (see Kept): once that let go of anything, a result
    whose call is not known is told as one of a call not known, which may
    be of before the following began, where before it is not told.

    Live, the walk of a subagent's transcript is given agents, where it
    takes the number of its subagent from when it has its first event:
    every event of it then says which subagent it is of (a3), and its
    calls are numbered after that (a3.1). Several subagents run side by
    side, each in a transcript of its own that counts its calls from 1,
    as that of their session does.

    Live, a call is taken to run until its result comes. One whose
    result never does is told as that when the model takes its next
    step, which it does once it has the results of the last: the session
    was ended while the call ran, and went on later. Told by the ids of
    the steps, since several calls of one step run side by side: an entry
    that names no step tells nothing of the kind.

    No result goes untold where a transcript is all there. One whose call
    is not ahead of it is an event of its own as a live one is, named
    after its call: a second result of a call that had one, the result of
    a call in the other part of a transcript that lines were taken out of
    (see OtherPart), and one whose call is nowhere, which says so.

    What a step used is only told when verbose: it is the cost of the
    session, not what it did, and the header of a trace sums it up."""

    def __init__(
        self,
        project_dir: str,
        options: WalkOptions,
        usage: dict[str, dict] | None = None,
        other: OtherPart | None = None,
        agents: Iterator[int] | None = None,
    ):
        self._project_dir = project_dir
        self._verbose = options.verbose
        self._output_ends = options.output_ends
        # Whether what each step of the model used is told
        self._tell_steps = options.verbose or options.steps
        self._live = options.live
        self._name_results = options.name_results
        # What the sides of an Edit are compared within, none where its
        # lines are for no one to read
        self._diffs = options.budget if options.lines else None
        self._other = other or OtherPart()
        # How many results were added to the event of their call: an
        # entry that gives no event may have told of something all the
        # same, see taken_out_events
        self.added = 0
        # How many calls a live walk has seen
        self._calls = 0
        # Where the walk of a subagent's transcript takes the number of
        # its subagent from, and that number once it has one
        self._agents = agents
        self._agent: int | None = None
        # What each step used when that is known ahead, else the entry
        # that starts a step is taken at its word
        self._usage = usage or {}
        # An entry without a time of its own happened with the one before
        self._when = 0.0
        # Live, what the calls, the steps and the sides below are kept
        # within, by every change of them, see Kept
        self._kept = options.kept
        self._open: dict[str, OpenCall] = {}
        # Live, the calls that had a result, by their ids: what else comes
        # as the result of one is told as a result of its own
        self._answered: dict[str, OpenCall] = {}
        # How many calls came under the id of one that waits for its result
        self._reused = 0
        # The call shown last, when nothing of the session came after it
        self._last_call: str | None = None
        # The steps of the model whose usage was shown
        self._steps: dict[str, None] = {}
        # Live, the step each side of the conversation is at, claude and
        # each subagent, with the calls it issued in that step
        self._at: dict[tuple[Who, str], AtStep] = {}
        # How much the last step of each read, which the next one of
        # theirs finds in the cache or has missed
        self._read: dict[Who, int] = {}
        # The model of the last step of each, the next step's said where
        # it is another
        self._models: dict[Who, str] = {}
        self._asides = Asides(options.verbose, options.live)
        self._secrets = options.secrets
        # Of the entry walked last, the result told first, which the
        # files a command changed are told with, see _first_of_entry
        self._first_results: dict[int, int] = {}

    def take(self, entry: dict) -> list[Event]:
        """The events an entry adds, each of a subagent's transcript
        that is followed said to be of that subagent, see Walk. Live,
        and once, after them that what is kept of the calls of all that
        is followed was let go of, of whichever transcript, see Kept."""
        events = self._taken(entry)
        if self._agents is not None and events:
            of_agent = self._of_agent()
            for event in events:
                event.link = event.link or of_agent
        if self._live and self._kept.newly_let_go():
            events.append(_let_go_event(self._when, self._kept.most))
        return events

    @property
    def agent(self) -> str:
        """What the events of a subagent's transcript are tied by (a3)
        once its first event came, see _of_agent: empty before that, and
        for a walk of no subagent."""
        return "" if self._agent is None else f"a{self._agent}"

    def _of_agent(self) -> str:
        """What the events of a subagent's transcript are tied by: the
        number of the subagent, taken when its first event comes."""
        if self._agents is None:
            return ""
        if self._agent is None:
            self._agent = next(self._agents)
        return self.agent

    def _link(self) -> str:
        """What the call a live walk saw last and its result are tied
        by: how many calls it has seen, of a subagent after the number
        of the subagent."""
        of_agent = self._of_agent()
        return f"{of_agent}.{self._calls}" if of_agent else str(self._calls)

    def _taken(self, entry: dict) -> list[Event]:
        if isinstance(entry, Unreadable):
            return [_unreadable_event(self._when, entry)]
        kind = entry.get("type")
        stamp = local_time(entry)
        self._when = stamp.timestamp() if stamp else self._when
        if kind == Entry.SYSTEM and entry.get("subtype") == "local_command":
            return self._command(entry.get("content"))
        if kind not in (Entry.USER, Entry.ASSISTANT):
            return self._aside(entry)
        claude = claude_of(entry)
        events = self._went_on(claude, entry) + self._step(claude, entry)
        # Of this entry no result is told yet, see _first_of_entry
        self._first_results.clear()
        events += self._prompted(claude, entry)
        for block in content_blocks(entry):
            # By its kind, which is the session's to give: what is no text
            # is of no kind that is read, see kept
            reader = BLOCK_READERS.get((kind, kept(block.get("type"))))
            if reader is not None:
                events += reader(self, claude, entry, block)
        return events

    def _prompted(self, who: Who, entry: dict) -> list[Event]:
        """What an entry of the user's side says besides its blocks: the
        permission mode it was given in, a prompt the user did not give,
        the summary of a compaction among them, what a command they gave
        said, and what a call gave the model in their name, the content
        of a skill. Nothing for an entry of the model's."""
        if entry.get("type") != Entry.USER:
            return []
        events = self._beside(self._asides.prompted(entry, self._when))
        if is_compact_summary(entry) and not origin_of(entry).outside:
            return events + self._summed(who, entry)
        said = said_by_command(entry)
        if said is not None:
            return events + self._command(said)
        if given_by_call(entry) is not None:
            return events + self._beside(
                self._asides.skill_given(entry, self._when, who)
            )
        return events + self._told(who, entry) if is_told(entry) else events

    def _told(self, who: Who, entry: dict) -> list[Event]:
        """A prompt the user did not give, see told_events: its text
        blocks as one."""
        content = text_blocks(message_content(entry))
        told = told_events(
            origin_of(entry), content, self._when, who, self._verbose, self._live
        )
        return self._beside(told)

    def _summed(self, who: Who, entry: dict) -> list[Event]:
        """The summary of a compaction, see compact_summary_events: its
        text blocks as one, the model's though it is in the user's
        name."""
        content = text_blocks(message_content(entry))
        summed = compact_summary_events(
            content, self._when, who, self._verbose, self._live
        )
        return self._beside(summed)

    def _reply(self, who: Who, _entry: dict, block: dict) -> list[Event]:
        """A text the model wrote."""
        return self._talk(who, block)

    def _prompt(self, who: Who, entry: dict, block: dict) -> list[Event]:
        """A text of the user's side, when it is something the user
        asked, see is_prompt, or that a turn was stopped, which is told
        as that."""
        if not is_prompt(entry):
            return []
        stopped = interrupt_of(block)
        if stopped is not None:
            return self._said(interrupted_event(stopped, self._when, who))
        return self._talk(Who.USER, block)

    def _uploaded(self, who: Who, entry: dict, block: dict) -> list[Event]:
        """A file handed to a container of Anthropic's with a prompt: a
        call of its own, which has no result, see server_call_event."""
        event = server_call_event(self._when, who, entry, block, self._verbose)
        self._last_call = None
        return [event]

    def _changed_with(
        self, told: dict[int, int], entry: dict, block: dict
    ) -> tuple[ChangedFile, ...]:
        """The files a command changed that a result is told with: those
        the entry of the result says, with its first result that is told
        (see _first_of_entry), none with another."""
        if not _first_of_entry(told, entry, block):
            return ()
        return tuple(files_changed(entry, self._project_dir))

    @staticmethod
    def _patched_with(
        told: dict[int, int], entry: dict, block: dict, tool: str
    ) -> Patch:
        """What a tool that writes a file changed in it that a result is
        told with, as the files a command changed, see _changed_with."""
        if tool not in FILE_TOOLS or not _first_of_entry(told, entry, block):
            return NO_PATCH
        return patch_noted(entry)

    def end(self) -> None:
        """Mark the calls that were left without a result. Not one whose
        result the other part of the transcript has (see OtherPart): it
        ended as that says, with the files the entry of the result says
        a command changed, read once for it, see outcome."""
        # The entries are held by the other part: what each is known by
        # stays its own
        told: dict[int, int] = {}
        for call, issued in self._open.items():
            if not issued.event:
                continue
            found = self._other.results.get(call)
            if found is None:
                tell_result(issued.event, None, self._verbose, self._output_ends)
                continue
            entry, block = found
            ended = outcome(
                issued.started,
                entry,
                block,
                issued.name,
                issued.source,
                self._changed_with(told, entry, block),
                self._patched_with(told, entry, block, issued.name),
            )
            self._ended(issued.event, ended)
        self._open.clear()

    def _keep(self, mapping: dict, key: str, value: object, cost: int) -> None:
        """Keep a value under a key of a mapping: live as the latest of
        what the live walks of the whole keep, at so much, see Kept. Else
        as it is, the transcript being held whole anyway."""
        if self._live:
            self._kept.put(mapping, key, value, cost)
        else:
            mapping[key] = value

    def _went_on(self, who: Who, entry: dict) -> list[Event]:
        """Live, the calls the model went on without: those it issued in
        the step before the one an entry starts that have no result yet,
        each as an event in the place of its result, see Walk. Nothing
        for a later entry of the same step, and for one that names none.
        A call stays known all the same, should a result of it come."""
        said = step_of(entry)
        if not self._live or not said:
            return []
        step = bounded_id(said)
        side = _side_of(who, entry)
        before = self._at.get(side)
        if before is not None and before.step == step:
            return []
        at = AtStep(step, [], _cost(side[1], step))
        self._kept.put(self._at, side, at, at.cost)
        # Those still without a result, each by its id
        issued = before.calls if before is not None else []
        left = ((name, self._open.get(name)) for name in issued)
        return [
            Event(
                self._when,
                call.who,
                known_lower(call.name),
                ["of: " + call.label, WENT_ON],
                {"stage": Stage.RESULT, "tool": call.name, "id": name},
                call.link,
                call=True,
            )
            for name, call in left
            if call
        ]

    def _step(self, who: Who, entry: dict) -> list[Event]:
        """What the step an entry starts used, nothing for a later entry
        of the same step."""
        step = step_usage(entry) if self._tell_steps else None
        said = bounded_id(step[0]) if step else ""
        if not step or said in self._steps:
            return []
        self._keep(self._steps, said, None, _cost(said))
        model = model_of(entry)
        used = _step_event(self._when, who, self._usage.get(*step), model)
        # Said with the step it is about, or not at all
        why = self._asides.dropped()
        if not used:
            return []
        anew = _read_anew(used.fields, self._read.get(who, 0))
        self._read[who] = sum(used.fields[kind] for kind in INPUT_TOKENS)
        if model is not None and self._models.get(who) != model:
            self._models[who] = model
            used.details[0] = f"{shortened(flat(model))}: {used.details[0]}"
        if anew:
            said = f"cache MISSED, {amount(anew)} read anew"
            used.notes.append(said + (f": {why}" if why else ""))
            used.fields = {**used.fields, "cache_missed": anew, "cache_missed_why": why}
        return [used]

    def _aside(self, entry: dict) -> list[Event]:
        """What an entry that is neither said nor done by the model adds:
        a line the user typed while claude worked, which is a prompt, and
        what told.py reads."""
        typed = typed_while_working(entry)
        if typed is None:
            events = self._asides.take(entry, self._when)
            if any(event.kind is Kind.COMPACT for event in events):
                # What is read from here on is another conversation
                self._read.clear()
            return self._beside(events)
        blocks = content_blocks({"message": {"content": typed}})
        events = []
        for block in blocks:
            if block.get("type") != Block.TEXT or not isinstance(
                block.get("text"), str
            ):
                continue
            for said in self._talk(Who.USER, block):
                said.tag = TYPED_MEANWHILE
                said.fields["queued"] = True
                events.append(said)
        return events

    def _beside(self, events: list[Event]) -> list[Event]:
        """Events that came between a call and its result: the result is
        then named after its call."""
        if events:
            self._last_call = None
        return events

    def _talk(self, who: Who, block: dict) -> list[Event]:
        return self._said(_talk_event(self._when, who, block, self._whole))

    def _command(self, content: object) -> list[Event]:
        """What a command of Claude Code's said, as of anything said."""
        return self._said(_command_event(self._when, content, self._whole))

    @property
    def _whole(self) -> bool:
        """Whether what is said is shown whole. Live just its first line,
        when verbose too: whoever follows is after what the session does,
        what it says is on its own screen."""
        return self._verbose and not self._live

    def _said(self, said: Event | None) -> list[Event]:
        """Something said, which ends the call before it, live its first
        line alone."""
        if not said:
            return []
        if self._live:
            del said.details[1:]
        self._last_call = None
        return [said]

    def _key(self, said: str) -> str:
        """What a call is known by, by its id: live as bounded_id keeps it,
        else as it is, the transcript being held whole anyway."""
        return bounded_id(said) if self._live else said

    def _call(self, who: Who, entry: dict, block: dict) -> list[Event]:
        """A call of a tool of Claude Code's, see call_event."""
        event = call_event(
            self._when,
            who,
            entry,
            block,
            self._project_dir,
            self._verbose,
            self._diffs.now() if isinstance(self._diffs, Renewed) else self._diffs,
            self._secrets,
        )
        return [self._opened(event, who, entry, block)]

    def _server_call(self, who: Who, entry: dict, block: dict) -> list[Event]:
        """A call that ran on Anthropic's side, whose result is in the
        reply of the model next to it, see server_call_event."""
        event = server_call_event(self._when, who, entry, block, self._verbose)
        return [self._opened(event, who, entry, block)]

    def _opened(self, event: Event, who: Who, entry: dict, block: dict) -> Event:
        """The event of a call as it was issued, kept until its result
        comes: live tied to it and numbered, and said to be under the id
        of a call that waits for its result when it is."""
        call = self._key(str(block.get("id")))
        issued = _open_call(event, entry, block, whole=not self._live)
        key = call
        if self._waits(call):
            # A transcript is the session's to add to: a call it wrote
            # under the id of one that runs would take its result, and
            # the call before would be told with none. Kept apart, it is
            # told with none itself, and said to be so.
            self._reused += 1
            key = f"{call}\0{self._reused}"
            event.say(REUSED_ID, alert=True)
            event.went_wrong()
        if self._live:
            self._calls += 1
            event.link = issued.link = self._link()
            event.fields = {"stage": Stage.CALL, **event.fields}
            self._in_step(who, entry, key)
        self._keep(self._open, key, issued, _call_cost(key, issued))
        # A result that comes is not this call's, and is named
        self._last_call = call if key == call else None
        return event

    def _in_step(self, who: Who, entry: dict, key: str) -> None:
        """Live, a call among those of the step its side is at, when its
        entry names a step and the side is still kept, see Kept."""
        side = _side_of(who, entry)
        at = self._at.get(side)
        if at is None or not step_of(entry):
            return
        at.calls.append(key)
        at.cost += sys.getsizeof(key) + CALL_IN_STEP_COST
        self._kept.put(self._at, side, at, at.cost)

    def _waits(self, call: str) -> bool:
        """Whether a call of that id waits for its result."""
        issued = self._open.get(call)
        return issued is not None and (self._live or issued.event is not None)

    def _issued(self, call: str, entry: dict) -> OpenCall | None:
        """The call a result is of, by its id and the entry of the
        result. Live it is let go of with its result, and kept among
        those answered, for what else comes as its result: a session can
        write one ahead of the real one, which says the call failed.
        There is none for a result whose call was not seen: that is of
        before the following began, until what is kept was let go of
        (see Kept), and from then on it is one not known, which is said.
        Else it is kept, for what else comes as its result, and a call
        that was not seen is known all the same, see _elsewhere."""
        if self._live:
            found = self._kept.drop(self._open, call) or self._answered.get(call)
            if isinstance(found, OpenCall):
                self._kept.put(self._answered, call, found, _call_cost(call, found))
                return found
            if not self._kept.let_go:
                return None
            # Named as such, whatever came between: the call shown last,
            # of the same id, may be the one let go of
            self._last_call = None
            return OpenCall(claude_of(entry), NO_TOOL, None, NOT_KNOWN, None)
        issued = self._open.get(call)
        if issued is None:
            # Kept as the others are: found once, however many results
            # are given as its own
            issued = self._open[call] = self._elsewhere(call, entry)
        return issued

    def _elsewhere(self, call: str, entry: dict) -> OpenCall:
        """A call that is not ahead of its result in what is walked, as
        far as the result needs it: the one of that id in the other part
        of the transcript (see OtherPart), named as its event names it,
        or one that is nowhere, of which the result alone says by whom
        it is."""
        found = self._other.calls.get(call)
        if found is None:
            return OpenCall(claude_of(entry), NO_TOOL, None, NO_CALL, None)
        issued, block = found
        # For what it is named by, not for its lines
        event = call_event(
            self._when,
            claude_of(issued),
            issued,
            block,
            self._project_dir,
            verbose=False,
            diffs=None,
        )
        return _open_call(event, issued, block, whole=False)

    def _result(self, _who: Who, entry: dict, block: dict) -> list[Event]:
        """How a call ended: added to its event, or an event of its own
        where there is none to add it to, which is so live, of a call
        that had a result before, and of one this walk has not seen (see
        _issued). Live nothing for the result of a call that was not
        seen. Of a call that ran on Anthropic's side, the result is in
        the reply of the model, next to its call."""
        said = str(block.get("tool_use_id"))
        call = self._key(said)
        issued = self._issued(call, entry)
        if issued is None:
            return []
        ended = outcome(
            issued.started,
            entry,
            block,
            issued.name,
            issued.source,
            self._changed_with(self._first_results, entry, block),
            self._patched_with(self._first_results, entry, block, issued.name),
        )
        if issued.event:
            self._ended(issued.event, ended)
            # Once: what else comes as its result is told apart
            issued.event = None
            return []
        # Always where a transcript is all there: such a result is far
        # from its call, or has none
        named = not self._live or self._name_results or self._last_call != call
        self._last_call = None
        fields = {
            "stage": Stage.RESULT,
            "tool": issued.name,
            "id": said,
            **ended.fields(),
        }
        details = ["of: " + issued.label] if named else []
        event = Event(
            self._when,
            issued.who,
            known_lower(issued.name),
            details,
            fields,
            issued.link,
            call=True,
        )
        tell_result(event, ended, self._verbose, self._output_ends)
        return [event]

    def _ended(self, event: Event, ended: Outcome) -> None:
        """Add how a call ended to its event."""
        self.added += 1
        tell_result(event, ended, self._verbose, self._output_ends)
        # Whether it wrote outside the project stays the last value,
        # and is so when the call or what it ran did
        fields, found = event.fields, ended.fields()
        key = "outside_project"
        flags = [of.pop(key) for of in (fields, found) if key in of]
        fields.update(found)
        if flags:
            fields[key] = any(flags)


# What reads each block of the conversation a walk tells of, by the side
# of the entry it is in and its kind as the API names it: Anthropic's side
# gives the result of what it ran in the reply of the model, next to its
# call. One more is one more here.
type BlockReader = Callable[[Walk, Who, dict, dict], list[Event]]
BLOCK_READERS: dict[tuple[str, str], BlockReader] = {
    (Entry.ASSISTANT, Block.TEXT): Walk._reply,
    (Entry.USER, Block.TEXT): Walk._prompt,
    (Entry.ASSISTANT, Block.TOOL_USE): Walk._call,
    **{(Entry.ASSISTANT, kind): Walk._server_call for kind in SERVER_CALLS},
    **{(Entry.ASSISTANT, kind): Walk._result for kind in SERVER_RESULTS},
    (Entry.USER, Block.TOOL_RESULT): Walk._result,
    (Entry.USER, Block.CONTAINER_UPLOAD): Walk._uploaded,
}
READ_BLOCKS = frozenset(kind for _, kind in BLOCK_READERS)


def _steps_used(entries: list[dict]) -> dict[str, dict]:
    """What each step of the model used, by its id: as the last entry of
    a step has it, should an earlier one be short."""
    return dict(found for found in map(step_usage, entries) if found)


def entry_events(
    entries: list[dict], others: list[dict], project_dir: str, options: WalkOptions
) -> list[list[Event]]:
    """The events of each entry of a transcript, walked an entry at a
    time, next to the entries of its other parts, what was taken out of
    it and what was put in: a result whose call is among those is named
    after it."""
    other = OtherPart(calls_issued(others))
    walk = Walk(project_dir, options, _steps_used(entries), other)
    events = [walk.take(entry) for entry in entries]
    walk.end()
    return events


def taken_out_events(
    gone: list[dict], left: list[dict], project_dir: str, options: WalkOptions
) -> list[Event]:
    """The events of the entries that were taken out of a transcript,
    next to what is left of it. A result that was taken out or altered
    is named after its call, which may be left, and a call that was is
    told with its result, which may be left too. Then one event for the
    entries that add to none (see _untold_event), at the time of the
    first: nothing that was taken out goes without a word."""
    if not gone:
        return []
    other = OtherPart(calls_issued(left), tool_results(left))
    walk = Walk(project_dir, options, _steps_used(gone), other)
    events: list[Event] = []
    untold: list[dict] = []
    for entry in gone:
        added = walk.added
        found = walk.take(entry)
        events += found
        if not found and walk.added == added:
            untold.append(entry)
    walk.end()
    if untold:
        times = entry_times(untold) or entry_times(gone)
        when = times[0].timestamp() if times else 0.0
        events.append(_untold_event(when, untold))
    return events
