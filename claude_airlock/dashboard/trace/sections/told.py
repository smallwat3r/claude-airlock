"""What a conversation was told and how it was set, as its view says it
(see views.py), worked out of the events of its trace as they are gone
through once: the files of instructions Claude Code read (CLAUDE.md, its
rules, its memory), the texts put before the model (MCP server
instructions, skills, what hooks added), the skills listed, the hooks that
ran and how they ended, the switches of permission mode and of model, the
errors of the API, what was written to the memory, what was published
and whether the session could be driven from claude.ai.
And the signs of planted instructions, by where each was read. Each list
holds no more than MOST_TOLD, the latest said of each, with how many
there were in all (counted)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from ....events import Event, Kind
from ....report.transcripts.given import GIVEN, hook_named
from ....report.transcripts.hooks import HOOK_OK
from ....report.transcripts.planted import INJECTION
from ....report.transcripts.told import INSTRUCTIONS, SKILLS, given_shown
from ..lists import Latest
from ..values import count_of, one_line, took_of

# The most of each list said: those past it are counted
MOST_TOLD = 100
# The most of a text said, as long as a path can be on Linux
TEXT_WIDTH = 4096


def _text(value: object) -> str:
    """A text of an event as it is said, see TEXT_WIDTH."""
    return one_line(value, TEXT_WIDTH)


def _joined(fields: dict, *names: str) -> str:
    """The texts of an event under some names, those it has, between
    spaces."""
    return " ".join(filter(None, (_text(fields.get(name)) for name in names)))


def listed[Item](value: object, of: type[Item]) -> list[Item]:
    """The values of a list of an event that are of a type."""
    return (
        [one for one in value if isinstance(one, of)] if isinstance(value, list) else []
    )


def _renew[Key](found: dict[Key, dict], key: Key, said: dict) -> None:
    """Keep what is said of a key as the latest said, last of all."""
    found.pop(key, None)
    found[key] = said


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


def _latest_told() -> Latest[dict]:
    return Latest(MOST_TOLD)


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
    switches: Latest[dict] = field(default_factory=_latest_told)
    api_errors: Latest[dict] = field(default_factory=_latest_told)
    memory: Counter[str] = field(default_factory=Counter)
    published: dict[str, dict] = field(default_factory=dict)
    remote: Latest[dict] = field(default_factory=_latest_told)
    # The signs of planted instructions by where each was read, and the
    # place of the first event that told of one there
    planted: Counter[str] = field(default_factory=Counter)
    planted_first: dict[str, int] = field(default_factory=dict)

    def add(self, place: int, event: Event) -> None:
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
            for one in listed(fields.get("files"), dict)
            + listed(fields.get("texts"), dict)
            for sign in listed(one.get(INJECTION), dict)
        ] or [(sign, event.what) for sign in listed(fields.get(INJECTION), dict)]
        for sign, within in found:
            source = _text(sign.get("source")) or within
            self.planted[source] += 1
            self.planted_first.setdefault(source, place)

    def _add_context(self, _place: int, event: Event) -> None:
        fields = event.fields
        what = fields.get("kind")
        if what == INSTRUCTIONS:
            for one in listed(fields.get("files"), dict):
                path = _text(one.get("path"))
                if path:
                    _renew(
                        self.instructions,
                        path,
                        {
                            "path": path,
                            "type": _text(one.get("type")),
                            "chars": count_of(one.get("chars")),
                            "planted": len(listed(one.get(INJECTION), dict)),
                            "t": event.when,
                        },
                    )
        elif what == GIVEN:
            of = _text(fields.get("of"))
            for one in listed(fields.get("texts"), dict):
                source = _text(one.get("source"))
                _renew(
                    self.given,
                    (of, source),
                    {
                        "of": of,
                        "what": given_shown(of),
                        "source": source,
                        "chars": count_of(one.get("chars")),
                        "planted": len(listed(one.get(INJECTION), dict)),
                        "t": event.when,
                    },
                )
        elif what == SKILLS:
            names = [_text(name) for name in listed(fields.get("names"), str)]
            self.skills = {
                "count": count_of(fields.get("count")) or len(names),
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
        hook.seconds += took_of(fields.get("seconds"))
        hook.last = event.when

    def _add_switch(self, place: int, event: Event) -> None:
        """A switch of the permission mode, or of the model and its
        effort, from what it was to what it became."""
        fields = event.fields
        if event.kind is Kind.MODE:
            said = {"to": _joined(fields, "mode"), "was": _joined(fields, "was")}
        else:
            said = {
                "to": _joined(fields, "model", "effort"),
                "was": _joined(fields, "was_model", "was_effort"),
            }
        self.switches.add({"i": place, "t": event.when, "kind": event.what, **said})

    def _add_api(self, place: int, event: Event) -> None:
        fields = event.fields
        self.api_errors.add(
            {
                "i": place,
                "t": event.when,
                "error": _text(fields.get("error")),
                "retry": count_of(fields.get("retry")),
                "retries": count_of(fields.get("retries")),
            }
        )

    def _add_published(self, _place: int, event: Event) -> None:
        fields = event.fields
        url = _text(fields.get("url"))
        if url:
            _renew(
                self.published,
                url,
                {
                    "url": url,
                    "action": _text(fields.get("action")),
                    "repository": _text(fields.get("repository")),
                    "identifier": _text(fields.get("identifier")),
                    "t": event.when,
                },
            )

    def _add_memory(self, _place: int, event: Event) -> None:
        for path in listed(event.fields.get("paths"), str):
            self.memory[_text(path)] += 1

    def _add_remote(self, _place: int, event: Event) -> None:
        line = event.details[0] if event.details else ""
        self.remote.add({"t": event.when, "line": _text(line)})

    def said(self) -> dict:
        hooks = sorted(self.hooks.values(), key=lambda hook: hook.last, reverse=True)
        planted = self.planted.most_common(MOST_TOLD)
        return {
            "instructions": _latest(self.instructions),
            "given": _latest(self.given),
            "skills": self.skills,
            "hooks": [hook.said() for hook in hooks[:MOST_TOLD]],
            "switches": self.switches.said(),
            "api_errors": self.api_errors.said(),
            "memory": [
                {"name": path, "count": count}
                for path, count in self.memory.most_common(MOST_TOLD)
            ],
            "published": _latest(self.published),
            "remote": self.remote.said(),
            "planted": [
                {"source": source, "count": count, "i": self.planted_first[source]}
                for source, count in planted
            ],
            "counted": {
                "instructions": len(self.instructions),
                "given": len(self.given),
                "hooks": len(self.hooks),
                "switches": self.switches.count,
                "api_errors": self.api_errors.count,
                "memory": len(self.memory),
                "published": len(self.published),
                "remote": self.remote.count,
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


def _latest(found: dict) -> list[dict]:
    """The latest MOST_TOLD of what is kept by when it was last said, the
    latest last."""
    return list(found.values())[-MOST_TOLD:]
