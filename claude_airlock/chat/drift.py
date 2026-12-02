"""Whether what claude says still has the shape a chat reads.

A chat goes by a few fields of the messages of Claude Code's print mode,
and a new version of it may move or rename one. What a chat does not find
it leaves out without a word, so that a change shows only as a part of the
status that is no longer there.

So what reads a field a chat goes by asks for it here (see Drift.field),
and one that is not there, or not of its kind, is kept. Once the message
is taken in, what was missed of it is said, once in a chat, with the shape
of the message for the reading to be put right: its fields and the kind
of each, none of their values. A kind of message a chat does not know is
said the same way, and so is a kind of what claude says of the session
(the subtypes of system). The chat notes it for --trace too (see
changes.py), where nothing else tells that it showed less."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from ..events import flat

# How deep the shape of a message is said, and how long it may be
SHAPE_DEPTH = 3
SHAPE_WIDTH = 400
# How much of a name claude gives is said, and how many kinds of message
# a chat does not know are said in a chat: what a session writes is not to
# fill the screen or the memory with them, and it can make up any number
# of kinds. What is missed of the kinds a chat knows is said each time it
# is new, as many as the fields a chat reads of them: no kind the session
# makes up takes their room
NAME_WIDTH = 60
MOST_SAID = 20
# Said once, in the place of the kinds past MOST_SAID
MORE_KINDS = (
    f"more than {MOST_SAID} kinds of message line mode does not know, the rest"
    " not said: a session can make them up"
)
# How much is kept as missed of one message, and by a reader nobody asks
# what it missed
MOST_MISSED = 50
# The kind of what claude says of the session, whose subtypes are known
# one by one: a new one is said as a new kind of message is
SYSTEM = "system"


def _shape(value: object, depth: int = SHAPE_DEPTH) -> str:
    """The fields of a message and the kind of each, without what they
    hold: enough to see what moved, and nothing of the conversation."""
    if isinstance(value, dict) and depth:
        fields = (
            f"{flat(key)}: {_shape(held, depth - 1)}" for key, held in value.items()
        )
        return "{" + ", ".join(fields) + "}"
    return type(value).__name__


@dataclass(frozen=True)
class Change:
    """What differs in a message from what a chat reads of it, the
    version of Claude Code that said it, and its shape."""

    differs: tuple[str, ...]
    version: str
    shape: str

    @property
    def said(self) -> str:
        """The change in a line, as a chat and a trace say it."""
        by = f"Claude Code {self.version}" if self.version else "Claude Code"
        return (
            f"CHANGED in what {by} says: {', '.join(self.differs)}."
            f" Line mode may show less than it did. It has {self.shape}"
        )


class Drift:
    """What a chat did not find of what claude says where it reads it."""

    def __init__(self) -> None:
        # What was said in this chat: the kinds of message it does not
        # know, and what was missed of those it knows, each by the kind
        # it is of and what it is. And what was missed of the message
        # being taken in
        self._kinds: set[str] = set()
        self._fields: set[tuple[str, str]] = set()
        self._missed: list[str] = []
        # What a chat goes by that no message has, said as it is, see
        # lacks, and which of it was said
        self._lacking: list[str] = []
        self._lacked: set[str] = set()

    def field[Kind](self, holder: object, name: str, kind: type[Kind]) -> Kind | None:
        """A field a chat goes by: what it holds when it is there and of
        its kind, none when not, which is then kept as missed."""
        held = holder.get(name) if isinstance(holder, dict) else None
        if isinstance(held, kind):
            return held
        self.missed(name)
        return None

    def missed(self, what: str) -> None:
        """Keep that something a chat goes by was not in the message
        being taken in."""
        if len(self._missed) < MOST_MISSED:
            self._missed.append(what)

    def lacks(self, what: str) -> None:
        """Keep that something a chat goes by is in no message claude
        says, as is told by what came over many: said as it is, with the
        message being taken in (see told), once in a chat."""
        if len(self._lacking) < MOST_MISSED:
            self._lacking.append(what)

    def told(
        self,
        message: dict,
        known: Collection[str],
        version: str = "",
        system: Collection[str] = (),
    ) -> Change | None:
        """What to say of a message once it was taken in, given the
        kinds of message a chat knows, and the subtypes of what claude
        says of the session (system) it knows: nothing when it was all
        there, or when the same was said before. Of kinds it does not
        know no more than MOST_SAID, then that there are more, once."""
        missed, self._missed = self._missed, []
        lacking, self._lacking = self._lacking, []
        lacks = [what for what in dict.fromkeys(lacking) if what not in self._lacked]
        self._lacked.update(lacks)
        kind = message.get("type")
        subtype = message.get("subtype")
        if not isinstance(kind, str):
            new = self._new_kind("a message without a type")
        elif kind not in known:
            new = self._new_kind(
                f"a message line mode does not know, {flat(kind)[:NAME_WIDTH]}"
            )
        elif kind == SYSTEM and system and subtype not in system:
            unknown = flat(subtype)[:NAME_WIDTH] if isinstance(subtype, str) else "none"
            new = self._new_kind(f"a system message line mode does not know, {unknown}")
        else:
            subtype = flat(subtype or "")[:NAME_WIDTH]
            name = f"{kind} {subtype}".rstrip()
            fields = [
                what
                for what in dict.fromkeys(missed)
                if (kind, what) not in self._fields
            ]
            self._fields.update((kind, what) for what in fields)
            new = [f"no {what} in {name}" for what in fields]
        new = [*lacks, *new]
        if not new:
            return None
        said = flat(message.get("claude_code_version") or version)[:NAME_WIDTH]
        return Change(tuple(new), said, _shape(message)[:SHAPE_WIDTH])

    def _new_kind(self, differs: str) -> list[str]:
        """A kind of message a chat does not know, as what is new to say
        of it: nothing when it was said, or when MOST_SAID were, past
        which MORE_KINDS is said once."""
        if differs in self._kinds or MORE_KINDS in self._kinds:
            return []
        said = differs if len(self._kinds) < MOST_SAID else MORE_KINDS
        self._kinds.add(said)
        return [said]
