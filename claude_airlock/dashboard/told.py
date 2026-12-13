"""What a conversation was told and how it was set, as its view says it
(see views.py), worked out of the events of its trace as they are gone
through once: the files of instructions Claude Code read (CLAUDE.md, its
rules, its memory), the texts put before the model (MCP server
instructions, skills, what hooks added), the skills listed, the hooks that
ran and how they ended, the switches of permission mode and of model, the
errors of the API, what was written to the memory, what was published
and whether the session could be driven from claude.ai.
And the signs of planted instructions, by where each was read, and the
entries of the transcript taken out or put in after the launcher copied
it. Each list holds no more than MOST_TOLD, the latest said of each."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from ..events import Event, Kind, flat
from ..report.transcripts.given import GIVEN, hook_named
from ..report.transcripts.planted import INJECTION
from ..report.transcripts.told import INSTRUCTIONS, given_shown

# The most of each list said: those past it are counted
MOST_TOLD = 100
# The most of a text said, as long as a path can be on Linux
TEXT_WIDTH = 4096
# What a hook's run ended as when it went as it should
HOOK_OK = "ok"
# What an event of the skills listed is, as told.py writes it
SKILLS = "skills"


def _text(value: object) -> str:
    """A text of an event as it is said: on one line, cut short, empty of
    what is no text."""
    return flat(value)[:TEXT_WIDTH] if isinstance(value, str) else ""


def _count(value: object) -> int:
    """A count of an event, 0 of what is no whole number."""
    return value if type(value) is int and value > 0 else 0


def _signs(fields: dict) -> list[dict]:
    """The signs of planted instructions a set of values tells of."""
    found = fields.get(INJECTION)
    return (
        [sign for sign in found if isinstance(sign, dict)]
        if isinstance(found, list)
        else []
    )


@dataclass
class _Hook:
    """A hook, by the event it ran on, its name and its command: how many
    times it ran, how each run ended, and how long they took in all."""

    event: str
    name: str
    command: str
    runs: int = 0
    ended: Counter[str] = field(default_factory=Counter)
    seconds: float = 0.0
    last: float = 0.0

    def said(self) -> dict:
        return {
            "event": self.event,
            "name": self.name,
            "named": hook_named(self.event, self.name),
            "command": self.command,
            "runs": self.runs,
            "ended": dict(self.ended),
            "seconds": round(self.seconds, 3),
            "last": self.last,
        }


@dataclass
class Told:
    """What a trace was told, see the module, made as its events are gone
    through once (see add)."""

    # Each file of instructions by its path, each text given by what
    # gave it and where it was from: the latest said of each
    instructions: dict[str, dict] = field(default_factory=dict)
    given: dict[tuple[str, str], dict] = field(default_factory=dict)
    skills: dict | None = None
    hooks: dict[tuple[str, str, str], _Hook] = field(default_factory=dict)
    switches: list[dict] = field(default_factory=list)
    switched: int = 0
    api_errors: list[dict] = field(default_factory=list)
    api_failed: int = 0
    memory: Counter[str] = field(default_factory=Counter)
    published: dict[str, dict] = field(default_factory=dict)
    remote: list[dict] = field(default_factory=list)
    # The signs of planted instructions by where each was read, and the
    # place of the first event that told of one there
    planted: Counter[str] = field(default_factory=Counter)
    planted_first: dict[str, int] = field(default_factory=dict)
    removed: int = 0
    put_in: int = 0

    def add(self, place: int, event: Event) -> None:
        fields = event.fields
        self.removed += fields.get("removed") is True
        self.put_in += fields.get("put_in") is True
        self._add_planted(place, event)
        kind = event.kind
        adding = _ADDING.get(kind) if kind is not None else None
        if adding is not None:
            adding(self, place, event)

    def _add_planted(self, place: int, event: Event) -> None:
        """The signs an event tells of, by where each was read: as the
        sign says, else as the file or the text it is in names it, else
        by what the event is. Those of its files and texts where it has
        any, which an event of them says again of itself."""
        fields = event.fields
        found = [
            (sign, _text(one.get("path") or one.get("source")) or event.what)
            for one in listed(fields.get("files")) + listed(fields.get("texts"))
            for sign in _signs(one)
        ] or [(sign, event.what) for sign in _signs(fields)]
        for sign, within in found:
            source = _text(sign.get("source")) or within
            self.planted[source] += 1
            self.planted_first.setdefault(source, place)

    def _add_context(self, _place: int, event: Event) -> None:
        fields = event.fields
        what = fields.get("kind")
        if what == INSTRUCTIONS:
            for one in listed(fields.get("files")):
                path = _text(one.get("path"))
                if path:
                    self.instructions.pop(path, None)
                    self.instructions[path] = {
                        "path": path,
                        "type": _text(one.get("type")),
                        "chars": _count(one.get("chars")),
                        "planted": len(_signs(one)),
                        "t": event.when,
                    }
        elif what == GIVEN:
            of = _text(fields.get("of"))
            for one in listed(fields.get("texts")):
                source = _text(one.get("source"))
                self.given.pop((of, source), None)
                self.given[(of, source)] = {
                    "of": of,
                    "what": given_shown(of),
                    "source": source,
                    "chars": _count(one.get("chars")),
                    "planted": len(_signs(one)),
                    "t": event.when,
                }
        elif what == SKILLS:
            given = fields.get("names")
            names = (
                [_text(name) for name in given if isinstance(name, str)]
                if isinstance(given, list)
                else []
            )
            self.skills = {
                "count": _count(fields.get("count")) or len(names),
                "names": names[:MOST_TOLD],
            }

    def _add_hook(self, _place: int, event: Event) -> None:
        fields = event.fields
        key = (
            _text(fields.get("hook_event")),
            _text(fields.get("hook_name")),
            _text(fields.get("command")),
        )
        hook = self.hooks.get(key)
        if hook is None:
            hook = self.hooks[key] = _Hook(*key)
        hook.runs += 1
        hook.ended[_text(fields.get("ended")) or HOOK_OK] += 1
        took = fields.get("seconds")
        if isinstance(took, (int, float)) and not isinstance(took, bool) and took > 0:
            hook.seconds += float(took)
        hook.last = event.when

    def _add_switch(self, place: int, event: Event) -> None:
        fields = event.fields
        self.switched += 1
        if event.kind is Kind.MODE:
            said = {"to": _text(fields.get("mode")), "was": _text(fields.get("was"))}
        else:
            said = {
                "to": " ".join(
                    filter(
                        None, (_text(fields.get("model")), _text(fields.get("effort")))
                    )
                ),
                "was": " ".join(
                    filter(
                        None,
                        (
                            _text(fields.get("was_model")),
                            _text(fields.get("was_effort")),
                        ),
                    )
                ),
            }
        self.switches.append({"i": place, "t": event.when, "kind": event.what, **said})
        del self.switches[:-MOST_TOLD]

    def _add_api(self, place: int, event: Event) -> None:
        fields = event.fields
        self.api_failed += 1
        self.api_errors.append(
            {
                "i": place,
                "t": event.when,
                "error": _text(fields.get("error")),
                "retry": _count(fields.get("retry")),
                "retries": _count(fields.get("retries")),
            }
        )
        del self.api_errors[:-MOST_TOLD]

    def _add_published(self, _place: int, event: Event) -> None:
        fields = event.fields
        url = _text(fields.get("url"))
        if not url:
            return
        self.published.pop(url, None)
        self.published[url] = {
            "url": url,
            "action": _text(fields.get("action")),
            "repository": _text(fields.get("repo") or fields.get("repository")),
            "identifier": _text(fields.get("identifier") or fields.get("number")),
            "t": event.when,
        }

    def _add_memory(self, _place: int, event: Event) -> None:
        for path in event.fields.get("paths") or []:
            if isinstance(path, str):
                self.memory[_text(path)] += 1

    def _add_remote(self, _place: int, event: Event) -> None:
        line = event.details[0] if event.details else ""
        self.remote.append({"t": event.when, "line": _text(line)})

    def tampered(self) -> dict:
        """What the trace's flags say of the transcript: how many of its
        entries were taken out, and put in, after the launcher copied it."""
        return {"removed": self.removed, "put_in": self.put_in}

    def said(self) -> dict:
        hooks = sorted(self.hooks.values(), key=lambda hook: hook.last, reverse=True)
        planted = self.planted.most_common(MOST_TOLD)
        return {
            "instructions": _latest(self.instructions),
            "given": _latest(self.given),
            "skills": self.skills,
            "hooks": [hook.said() for hook in hooks[:MOST_TOLD]],
            "switches": self.switches,
            "switched": self.switched,
            "api_errors": self.api_errors,
            "api_failed": self.api_failed,
            "memory": [
                {"name": path, "count": count}
                for path, count in self.memory.most_common(MOST_TOLD)
            ],
            "published": _latest(self.published),
            "remote": self.remote[-MOST_TOLD:],
            "planted": [
                {"source": source, "count": count, "i": self.planted_first[source]}
                for source, count in planted
            ],
            "counted": {
                "instructions": len(self.instructions),
                "given": len(self.given),
                "hooks": len(self.hooks),
                "memory": len(self.memory),
                "published": len(self.published),
                "planted": len(self.planted),
            },
        }


# What adds an event of each kind that says what the session was told
_ADDING: dict[Kind, Callable[[Told, int, Event], None]] = {
    Kind.CONTEXT: Told._add_context,
    Kind.HOOK: Told._add_hook,
    Kind.MODE: Told._add_switch,
    Kind.MODEL: Told._add_switch,
    Kind.API: Told._add_api,
    Kind.MEMORY: Told._add_memory,
    Kind.PUBLISHED: Told._add_published,
    Kind.REMOTE: Told._add_remote,
}


def listed(value: object) -> list[dict]:
    """The values of a list of an event that are each a set of values."""
    return (
        [one for one in value if isinstance(one, dict)]
        if isinstance(value, list)
        else []
    )


def _latest(found: dict) -> list[dict]:
    """The latest MOST_TOLD of what is kept by when it was last said, the
    latest last."""
    return list(found.values())[-MOST_TOLD:]
