"""What a transcript says of its session as a whole, for the header of a
trace: what ran it, when and at what cost, how many calls it made and how
many failed, how much of what it read shows signs of being written to
instruct it, the instructions it read, the files it wrote and the pages
it fetched.

Like the rest of a transcript, all of it is the session's own word, see
events.py."""

from __future__ import annotations

import enum
import operator
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass, field
from datetime import datetime
from typing import NamedTuple
from urllib.parse import urlsplit

from ...events import Event, Kind, flat, labelled
from ..brief import PREVIEW_WIDTH, amount, shortened
from .calls import read_paths, searches_made, written_paths
from .entries import (
    INPUT_TOKENS,
    block_text,
    call_input,
    content_blocks,
    entry_times,
    every,
    every_result,
    local_time,
    measured,
    model_of,
    prompts,
    step_tokens,
    step_usage,
    tool_calls,
)
from .entries import MOST_LISTED as MOST_NAMED
from .given import GIVEN, texts_read
from .hooks import STOP_SUMMARY, hook_planted, summary_planted
from .kinds import Entry
from .outcomes import (
    OUTSIDE_FLAG,
    OUTSIDE_SANDBOX_FLAG,
    SECRETS_FLAG,
    SERVER_RESULTS,
    is_read,
    outside,
    refused,
    server_output,
)
from .planted import INJECTION, planted, read_said
from .told import (
    INSTRUCTIONS,
    attachment,
    entry_told_planted,
    files_read,
    held_texts,
    instructions_read,
    scanned_file,
    told_from_outside,
)
from .transcript import kinds_counted, untold_kinds

# The values of a field of the entries the header names, no more than so
# many: the branches, versions and models a session ran under. Of the
# tools, the files and the hosts it names, as many as a list of the
# transcript is read to (MOST_NAMED), then how many more there are.
MOST_LISTED = 5


@dataclass
class ModelRun:
    """Steps of the model that ran one after another under one model:
    which, when the first and the last of them were written, none where
    no entry of them says, and how many steps they were."""

    model: str
    first: datetime | None = None
    last: datetime | None = None
    steps: set[str] = field(default_factory=set)

    def took(self, when: datetime | None, step: object) -> None:
        """A step of it, written then."""
        if when is not None:
            self.first = when if self.first is None else min(self.first, when)
            self.last = when if self.last is None else max(self.last, when)
        if isinstance(step, str):
            self.steps.add(step)


def model_runs(entries: list[dict]) -> list[ModelRun]:
    """Which model the steps of the entries ran under, and when: a run
    for each change of model, in the order the steps were written, each
    step counted once whatever number of entries it took."""
    runs: list[ModelRun] = []
    for entry in entries:
        model = model_of(entry)
        if model is None:
            continue
        model = flat(model[:PREVIEW_WIDTH])
        if not runs or runs[-1].model != model:
            runs.append(ModelRun(model))
        runs[-1].took(
            local_time(entry), entry["message"].get("id") or entry.get("requestId")
        )
    return runs


def models_said(runs: Sequence[ModelRun]) -> str:
    """Which models the steps ran under: the one, or each run of them in
    order, from when to when where that is known, with how many steps, no
    more than MOST_LISTED of those then how many more. The day with the
    time of a run of another day than the first."""
    if not runs:
        return "?"
    if len({run.model for run in runs}) == 1:
        return runs[0].model
    day = next((run.first.date() for run in runs if run.first is not None), None)

    def at(when: datetime) -> str:
        return f"{when:%H:%M}" if when.date() == day else f"{when:%Y-%m-%d %H:%M}"

    def said(run: ModelRun) -> str:
        when = f" {at(run.first)} to {at(run.last)}" if run.first and run.last else ""
        steps = f" ({len(run.steps)} steps)" if len(run.steps) > 1 else ""
        return f"{run.model}{when}{steps}"

    listed = ", then ".join(said(run) for run in runs[:MOST_LISTED])
    more = len(runs) - MOST_LISTED
    return listed + (f", and {more} more changes" if more > 0 else "")


def _results_planted(entries: list[dict]) -> int:
    """How many of the results of the calls show signs, see planted_reads:
    those Claude Code gave the model, and those Anthropic's side gave it
    of what it ran there."""
    tools: dict[str, set[str]] = {}
    for _, block in tool_calls(entries):
        tools.setdefault(str(block.get("id")), set()).add(str(block.get("name")))
    results = sum(
        any(map(is_read, tools.get(str(block.get("tool_use_id")), {""})))
        and bool(planted(block_text(block.get("content"))))
        for _, block in every_result(entries)
    )
    server = (
        block
        for entry in entries
        if entry.get("type") == Entry.ASSISTANT
        for block in content_blocks(entry)
        if isinstance(block.get("type"), str) and block["type"] in SERVER_RESULTS
    )
    return results + sum(bool(planted(server_output(block)[0])) for block in server)


def _given_planted(entries: list[dict]) -> int:
    """How many of the files read as instructions and of the texts of
    given.py and held_texts of told.py show signs, see planted_reads:
    each counts once by its path or by where it is from, as the header
    of a trace counts them (see planted_shown). One given again as it was
    is not looked at again, its signs are counted already."""
    looked: set[tuple[str, str, bytes]] = set()
    files: set[str] = set()
    texts: set[tuple[str, str]] = set()
    for entry in entries:
        given = attachment(entry)
        for file, content in files_read(given):
            if (INSTRUCTIONS, file.path, file.digest) not in looked:
                looked.add((INSTRUCTIONS, file.path, file.digest))
                if scanned_file(file, content).planted:
                    files.add(file.path)
        for text, said in [*texts_read(given), *held_texts(entry)]:
            key = (text.kind, text.source)
            if (*key, text.digest) not in looked:
                looked.add((*key, text.digest))
                if planted(said, text.source):
                    texts.add(key)
    return len(files) + len(texts)


def planted_reads(entries: list[dict]) -> int:
    """How many of the results of its calls, of the files it read as
    instructions, of the texts of given.py, of what its hooks gave the
    model and of the prompts that came from outside the session show
    signs of being written to instruct the session, see planted.py. A
    file of instructions is read again as the session goes, and counts
    once, as does a text by where it is from. Every result counts, and by
    every tool its call is named as: the transcript is the session's to
    add to, and a second result under the id of a call, or a second call
    under it named as a tool whose results are not read, takes no sign
    away. Each result is looked at once, whatever the number of tools:
    the signs do not depend on the tool, only whether any is read. So is
    each run of a hook, and each prompt."""
    told = sum(
        bool(
            hook_planted(attachment(entry))
            or entry_told_planted(entry)
            or (
                entry.get("type") == Entry.SYSTEM
                and entry.get("subtype") == STOP_SUMMARY
                and summary_planted(entry)
            )
        )
        for entry in entries
    )
    return _results_planted(entries) + _given_planted(entries) + told


class Flag(enum.StrEnum):
    """What an event of a trace is flagged for, as the header of the trace
    counts it, each by the name a page asks for the events so flagged by:
    what read as written to instruct the session (see Flagging), a call
    of Claude Code's own file tools on a file of secrets and one that
    acted outside the sandbox (see Flagged), and an entry of a transcript
    taken out or put in after the launcher copied it (see marked)."""

    PLANTED = "planted"
    SECRET = "secret"  # noqa: S105, a flag, not a secret
    OUTSIDE = "outside"
    REMOVED = "removed"
    PUT_IN = "put-in"


# What the events of an entry taken out of a transcript, or put in it,
# after the launcher copied it are marked by among their values, each
# True (see removed_events and put_in_events of session_trace.py)
REMOVED_FIELD = "removed"
PUT_IN_FIELD = "put_in"
_MARKED = {Flag.REMOVED: REMOVED_FIELD, Flag.PUT_IN: PUT_IN_FIELD}


def marked(event: Event) -> frozenset[Flag]:
    """Of an entry taken out of a transcript or put in it after the
    launcher copied it, which the event says it is, none of any other:
    what each of those is counted by, and its events found by."""
    return frozenset(
        flag for flag, name in _MARKED.items() if event.fields.get(name) is True
    )


@dataclass(frozen=True)
class Flagged:
    """How many calls of a session the header of its trace says were
    flagged, as the events of its transcripts count them (see
    flagged_shown): those that acted outside the sandbox, through
    Anthropic (see outside_sandbox of calls.py), and those of Claude
    Code's own file tools on a file of secrets (see on_secrets)."""

    outside: int = 0
    secrets: int = 0


@dataclass
class Flagging:
    """What the events of a session's transcripts flag, as the header of
    its trace counts it, made of the events as they are gone through once
    (see add): what the walk looked through to make them is not looked
    through again. How many of what it read show signs of being planted,
    as planted_reads counts them, and its calls that were flagged (see
    Flagged). And of each count, the events it counts, each flagged for
    it once, for what a page lists of a count to be what it counts.

    An event is taken for what it is, not for what a value of it says,
    and its values for no more than they hold: most of them are the
    session's to give. A result, a run of a hook or a prompt from outside
    the session counts when it shows a sign, a file read as instructions
    or a text given by where it is from once, at the first event that
    read it showing signs, which can read several. A call that acted
    outside the sandbox counts once by its id, at its first event,
    however many of its events say so (a result told apart from its call
    says it too), and a call on a file of secrets once for each call."""

    results: int = 0
    read: set[tuple[object, str]] = field(default_factory=set)
    away: set[object] = field(default_factory=set)
    secrets: int = 0
    # The flags of each event flagged, by the event itself: those added
    # are those of the trace being made, see flags
    flagged: dict[int, set[Flag]] = field(default_factory=dict)

    def add(self, event: Event) -> None:
        fields = event.fields
        if event.call or event.kind in (Kind.HOOK, Kind.PROMPT):
            # A result, a run of a hook, a prompt from outside the session
            if fields.get(INJECTION):
                self.results += 1
                self._flag(event, Flag.PLANTED)
        elif event.kind is Kind.CONTEXT and fields.get("kind") == INSTRUCTIONS:
            files = fields.get("files")
            self._read(event, _planted_in(files, "path", INSTRUCTIONS))
        elif event.kind is Kind.CONTEXT and fields.get("kind") == GIVEN:
            texts = fields.get("texts")
            self._read(event, _planted_in(texts, "source", fields.get("of")))
        if event.call and fields.get("outside_sandbox"):
            called = fields.get("id")
            if called not in self.away:
                self.away.add(called)
                self._flag(event, Flag.OUTSIDE)
        if event.call and fields.get("secrets_file"):
            self.secrets += 1
            self._flag(event, Flag.SECRET)

    def _read(self, event: Event, planted: set[tuple[object, str]]) -> None:
        """What an event read that shows signs: what of it was not read
        before counts, at this event."""
        if not planted <= self.read:
            self.read |= planted
            self._flag(event, Flag.PLANTED)

    def _flag(self, event: Event, flag: Flag) -> None:
        self.flagged.setdefault(id(event), set()).add(flag)

    @property
    def planted(self) -> int:
        return self.results + len(self.read)

    @property
    def calls(self) -> Flagged:
        return Flagged(len(self.away), self.secrets)

    def flags(self, events: Iterable[Event]) -> dict[int, frozenset[Flag]]:
        """The places among events of those flagged, of those added, each
        with what for."""
        return {
            place: frozenset(self.flagged[id(event)])
            for place, event in enumerate(events)
            if id(event) in self.flagged
        }


def flagging(events: Iterable[Event]) -> Flagging:
    """What the events of a session's transcripts flag, see Flagging."""
    made = Flagging()
    for event in events:
        made.add(event)
    return made


def planted_shown(events: Iterable[Event]) -> int:
    """The same count as planted_reads, by the events of a transcript
    that tell of the signs, see Flagging."""
    return flagging(events).planted


def flagged_shown(events: Iterable[Event]) -> Flagged:
    """The calls the events of a transcript flag, see Flagged and
    Flagging."""
    return flagging(events).calls


def _planted_in(read: object, named: str, kind: object) -> set[tuple[object, str]]:
    """What of the things an event tells of shows a sign, each by its
    kind and by the field it is named in, as planted_reads counts them."""
    return {
        (kind, one[named])
        for one in every(read)
        if isinstance(one, dict) and isinstance(one.get(named), str)
        if one.get(INJECTION)
    }


def _listed(values: Iterable[object]) -> str:
    """The texts of some values, each once and sorted, as a line
    that stays one: no more than MOST_LISTED of them and each cut to the
    width of a preview, then how many more there are. Every entry can
    give a value of its own, of any length."""
    found = sorted(
        {flat(v[:PREVIEW_WIDTH]) for v in values if isinstance(v, str) and v}
    )
    if not found:
        return "?"
    more = len(found) - MOST_LISTED
    return ", ".join(found[:MOST_LISTED]) + (f", and {more} more" if more > 0 else "")


@dataclass(frozen=True)
class Tokens:
    """What the steps of the model used, as the API counted it: the
    tokens written, those read, of them those read from the cache, and
    over how many steps."""

    out: int = 0
    read: int = 0
    cached: int = 0
    steps: int = 0

    def __add__(self, other: Tokens) -> Tokens:
        return Tokens(*map(operator.add, astuple(self), astuple(other)))


def tokens_said(used: Tokens) -> str:
    """What the steps of the model used, as the header says it."""
    total = (
        f"{amount(used.out)} out, {amount(used.read)} in"
        f" ({amount(used.cached)} from the cache)"
    )
    return f"{total}, over {used.steps} steps of the model"


def tokens_used(entries: list[dict]) -> Tokens:
    """What the steps of the model the entries are of used, each step
    once: each entry of a step repeats the usage of the whole step."""
    steps = [
        step_tokens(u) for u in dict(filter(None, map(step_usage, entries))).values()
    ]
    return Tokens(
        sum(used["output_tokens"] for used in steps),
        sum(used[kind] for used in steps for kind in INPUT_TOKENS),
        sum(used["cache_read_input_tokens"] for used in steps),
        len(steps),
    )


def _cost_state(entries: list[dict]) -> dict:
    """The last of the entries in which Claude Code says what the session
    cost, empty when none does. Of the session's own, not of a subagent's
    (see claude_of of entries.py): a trace has the entries of its
    subagents after the session's, and one of theirs would stand for what
    the whole session cost."""
    return next(
        (
            entry
            for entry in reversed(entries)
            if entry.get("type") == Entry.COST_STATE and not entry.get("isSidechain")
        ),
        {},
    )


def session_cost(entries: list[dict]) -> float | None:
    """What Claude Code says the session cost, in dollars, none when it
    does not, see _cost_state."""
    return measured(_cost_state(entries).get("totalCostUSD"))


def calls_by_tool(entries: list[dict]) -> Counter[str]:
    """How many calls the entries make of each tool, by its cleaned name."""
    return Counter(
        shortened(flat(block.get("name", "?"))) for _, block in tool_calls(entries)
    )


class CallOutcomes(NamedTuple):
    """How many results say their call failed, and how many that it was
    not let run."""

    failed: int
    refused: int


def call_outcomes(entries: list[dict]) -> CallOutcomes:
    """What the results of the entries say of their calls. Each of them: a
    result added under the id of a call that failed does not make it one
    that did not."""
    results = every_result(entries)
    return CallOutcomes(
        sum(bool(block.get("is_error")) for _, block in results),
        sum(refused(entry) for entry, _ in results),
    )


@dataclass(frozen=True)
class Figures:
    """What the transcripts of a session come to, worked out once from
    their entries: when the first and the last of them were written, how
    many prompts the user gave, those that came from outside the session
    by where from (see told_from_outside), the calls of each tool and how
    they ended, what the steps of the model used, what Claude Code says
    the session cost, the files it wrote and the hosts it fetched pages
    from, and how many subagents did something. What the header of its
    trace says of it (see summary) and what --trace stats sums of it (see
    Stats.add), which then agree. And the files it read and the searches
    it made with Claude Code's tools, which the dashboard shows."""

    first: datetime | None
    last: datetime | None
    prompts: int
    from_outside: Counter[str]
    calls: Counter[str]
    outcomes: CallOutcomes
    tokens: Tokens
    cost: float | None
    written: Counted
    pages: Counter[str]
    subagents: int
    read: Counted
    searched: Counted


def subagents_counted(entries: list[dict]) -> int:
    """How many subagents wrote among the entries of a session's
    transcripts, by the id Claude Code names each of their entries by (see
    subagent_id)."""
    return len(
        {
            said
            for entry in entries
            if entry.get("isSidechain")
            and isinstance(said := entry.get("agentId"), str)
            and said
        }
    )


def session_figures(entries: list[dict], project_dir: str) -> Figures:
    """The figures of the entries of a session's transcripts, see Figures,
    the files it wrote outside its project among them."""
    # Not the first and the last: the order of the entries is the
    # session's to choose
    times = entry_times(entries)
    return Figures(
        first=min(times, default=None),
        last=max(times, default=None),
        prompts=len(prompts(entries)),
        from_outside=told_from_outside(entries),
        calls=calls_by_tool(entries),
        outcomes=call_outcomes(entries),
        tokens=tokens_used(entries),
        cost=session_cost(entries),
        written=files_written(entries, project_dir),
        pages=pages_fetched(entries),
        subagents=subagents_counted(entries),
        read=files_read_of(entries, project_dir),
        searched=searches_of(entries, project_dir),
    )


def overview(
    entries: list[dict], planted: int, figures: Figures
) -> list[tuple[str, str]]:
    """The session at a glance, as labelled values: what ran it, when, at
    what cost, how many calls and how many of them failed, by the figures
    of its entries. With how many of what it read show signs of being
    planted, as its events count them (see planted_shown)."""
    cost = _cost_state(entries)

    def seen(key: str) -> str:
        return _listed(e.get(key) for e in entries)

    rows = [
        ("branch", seen("gitBranch")),
        ("claude", seen("version")),
        ("model", models_said(model_runs(entries))),
        ("permissions", seen("permissionMode")),
    ]
    first, last_time = figures.first, figures.last
    if first is not None and last_time is not None:
        minutes = int((last_time - first).total_seconds() // 60)
        span = f"{first:%Y-%m-%d %H:%M} to {last_time:%H:%M} ({minutes} min)"
        rows.append(("when", f"{span}, times are {first:%Z}"))
    if figures.cost is not None:
        rows.append(("cost", f"${figures.cost:.2f}"))
    if "totalLinesAdded" in cost:
        added, removed = cost.get("totalLinesAdded"), cost.get("totalLinesRemoved")
        rows.append(("lines", flat(f"+{added} -{removed}")[:PREVIEW_WIDTH]))
    rows.append(("prompts", _prompts_said(figures)))
    if figures.tokens.steps:
        rows.append(("tokens", tokens_said(figures.tokens)))
    rows.append(("tool calls", tools_said(figures.calls)))
    failed, not_run = figures.outcomes
    rows.append(("failed", str(failed)))
    if not_run:
        rows.append(("refused", f"{not_run} calls were not allowed to run"))
    if planted:
        rows.append((INJECTION, f"{read_said(planted)}, see --failed"))
    return rows


def tools_said(by_tool: Counter[str]) -> str:
    """How many calls there are, then of the tools called most how many
    of each, the most first."""
    return calls_said(by_tool.total(), by_tool.most_common())


def calls_said(total: int, ranked: Sequence[tuple[str, int]], past: str = "") -> str:
    """How many calls there are, total, then of the tools ranked (each
    with its calls, the most first) how many of each of those called
    most, how many more tools there are, and past, what is to be said of
    the calls of tools not ranked at all."""
    named = ranked[:MOST_NAMED]
    counts = [f"{name} {count}" for name, count in named]
    if len(ranked) > len(named):
        counts.append(f"and {len(ranked) - len(named)} more")
    counts += [past] if past else []
    return f"{total} ({', '.join(counts)})" if counts else "0"


def _prompts_said(figures: Figures) -> str:
    """How many prompts the user gave, and how many came from outside
    the session, by where they came from, see told_from_outside."""
    said = str(figures.prompts)
    away = figures.from_outside
    if not away:
        return said
    # The most first, then by name
    most = sorted(away.items(), key=lambda item: (-item[1], item[0]))[:MOST_LISTED]
    kinds = ", ".join(f"{shortened(flat(kind))} {count}" for kind, count in most)
    more = ", ..." if len(away) > MOST_LISTED else ""
    return f"{said}, and {away.total()} NOT FROM YOU ({kinds}{more}), see --failed"


def _more(count: int, flag: str = "") -> list[str]:
    """The line that says how many more there are than are named."""
    return [f"  ... {count} more{flag}"] if count > 0 else []


class Counted(NamedTuple):
    """Each name a session gave something by, with how often it did, and
    of those the ones outside the project: the files it wrote or read by
    their paths, its searches by where they looked."""

    counts: Counter[str]
    outside: set[str]

    def outside_counts(self) -> Counter[str]:
        """Each name outside the project, with how often."""
        return Counter({name: self.counts[name] for name in self.outside})


def files_read_of(entries: list[dict], project_dir: str) -> Counted:
    """The files the session read with Claude Code's Read, see Counted:
    outside the project as a file written is, see files_written."""
    files = list(read_paths(entries))
    return Counted(
        Counter(path for path, _ in files),
        {path for path, cwd in files if outside(path, project_dir, cwd)},
    )


def searches_of(entries: list[dict], project_dir: str) -> Counted:
    """The searches the session made with Claude Code's tools, see
    Counted: each by where it looked, see searches_made, outside the
    project as a file written is."""
    searches = list(searches_made(entries))
    return Counted(
        Counter(said for said, _, _ in searches),
        {said for said, where, cwd in searches if outside(where, project_dir, cwd)},
    )


def files_written(entries: list[dict], project_dir: str) -> Counted:
    """The files the session wrote, see Counted: outside the project by a
    path that is not absolute, when it was from a directory outside, see
    outside."""
    found = list(written_paths(entries))
    return Counted(
        Counter(path for path, _ in found),
        {path for path, cwd in found if outside(path, project_dir, cwd)},
    )


def _files_written(written: Counted) -> list[str]:
    """Each file the session wrote and how often, flagged when it is
    outside the project, see files_written. No more than MOST_NAMED, then
    how many more, those outside first: a session can write any number."""
    counts, away = written
    lines = ["files written"] if counts else []
    paths = sorted(counts.items(), key=lambda item: (item[0] not in away, item[0]))
    for path, count in paths[:MOST_NAMED]:
        flag = OUTSIDE_FLAG if path in away else ""
        lines.append(f"  {shortened(flat(path))} x{count}{flag}")
    beyond = any(path in away for path, _ in paths[MOST_NAMED:])
    return lines + _more(len(paths) - MOST_NAMED, OUTSIDE_FLAG if beyond else "")


def _url_host(url: str) -> str:
    """The host a URL names, the URL as it is when it names none or is
    not one: it is the session's to write."""
    try:
        return urlsplit(url).hostname or url
    except ValueError:
        return url


def pages_fetched(entries: list[dict]) -> Counter[str]:
    """Each host the session fetched a page from with its tools, and how
    often."""
    urls = [call_input(block).get("url") for _, block in tool_calls(entries)]
    return Counter(_url_host(url) for url in urls if isinstance(url, str))


def _pages_fetched(hosts: Counter[str]) -> list[str]:
    """Each host the session fetched a page from with its tools, no more
    than MOST_NAMED, then how many more."""
    lines = ["pages fetched"] if hosts else []
    named = sorted(hosts.items())[:MOST_NAMED]
    lines += [f"  {shortened(flat(host))} x{count}" for host, count in named]
    return lines + _more(len(hosts) - len(named))


def _flagged_rows(flagged: Flagged) -> list[tuple[str, str]]:
    """How many calls acted outside the sandbox, through Anthropic, and
    how many of Claude Code's own file tools were on a file of secrets,
    none when none did, see Flagged."""
    rows = []
    if flagged.outside:
        said = f"{flagged.outside} calls {OUTSIDE_SANDBOX_FLAG}, through Anthropic"
        rows.append(("outside", f"{said}, see --failed"))
    if flagged.secrets:
        said = f"{flagged.secrets} calls of Claude Code's own tools on a {SECRETS_FLAG}"
        rows.append(("secrets", f"{said}, see --failed"))
    return rows


def _untold_rows(entries: list[dict]) -> list[tuple[str, str]]:
    """The line that counts what the transcript holds of kinds the trace
    neither reads nor knows to tell nothing (see untold_kinds), none when
    there is none: a kind Claude Code writes that is new to the trace."""
    kinds = untold_kinds(entries)
    if not kinds:
        return []
    said = f"{kinds.total()} of kinds the trace does not read ({kinds_counted(kinds)})"
    return [("untold", said)]


def summary(
    entries: list[dict],
    project_dir: str,
    planted: int,
    flagged: Flagged = Flagged(),
    figures: Figures | None = None,
) -> list[str]:
    """What to know before reading on. planted as for overview, flagged
    as the events count the calls that were, see flagged_shown, and the
    figures of the entries as the trace worked them out, from the entries
    when they are not given."""
    if figures is None:
        figures = session_figures(entries, project_dir)
    rows = [
        ("project", flat(project_dir)),
        *overview(entries, planted, figures),
        *_flagged_rows(flagged),
        *_untold_rows(entries),
    ]
    return [
        *(labelled(name, value) for name, value in rows),
        *instructions_read(entries),
        *_files_written(figures.written),
        *_pages_fetched(figures.pages),
    ]
