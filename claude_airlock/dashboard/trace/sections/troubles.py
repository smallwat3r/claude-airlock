"""What went wrong in a conversation, as its view says it (see views.py),
worked out of the events of its trace as they are gone through once:
each event that tells of something wrong (see Wrong), those alike said
once, with how many there were. Alike are:

  - the calls of a tool on the same thing that went wrong the same way,
    by the line that says how (see cause_of)
  - the connections and lookups that went wrong the same way, as the
    launcher recorded them
  - the runs of a hook that ended alike
  - the errors of the API of one kind, whatever retry each led to
  - what else was flagged, by its first line

Each by what it was and the line that says what went wrong, with the
place and the link of its latest event: a page shows that event among
those around it, and follows its link to what is tied to it. The first
MOST_TROUBLES are said, in the order each first happened, the events of
the others counted."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field

from ....events import Event, Kind, Stage, Who, Wrong, clean
from ....report.brief import shortened

# The most troubles said, the first: the events of the others are counted
MOST_TROUBLES = 50
# Of what a program put out, how many of its last lines are looked
# through for the one that says what went wrong: where a program says
# it, and the output of a call can be of any length
LOOKED_AT = 200
# A line that names what went wrong, as programs write it: an error or an
# exception by its name, a compiler's error, git's fatal, what failed, a
# place refused or not found. A name is taken whole from where it begins,
# not from each dot in it: a line of a session's output can be a name of
# any length, and a look from each dot would take as long as its square
_CAUSE = re.compile(
    r"(?<![A-Za-z_.])[A-Za-z_.]*(?:Error|Exception)\b"
    r"|\b(?:error|ERROR|fatal|FAIL(?:ED)?|failed|denied|refused"
    r"|not found|No such file)\b"
)
# The lines that say a command failed and no more: Claude Code's exit
# code, make's own line after the command it ran, and a count of what
# passed and what did not, as test runners end with
_SAYS_NO_MORE = re.compile(
    r"Exit code [0-9]+|make(?:\[[0-9]+\])?: \*\*\* .*"
    r"|=*\s*[0-9]+ [a-z]+(?:, [0-9]+ [a-z]+)*(?: in [0-9.]+m?s)?\s*=*"
)


# The values of a call's result that say it was stopped: it failed or
# was refused. A call gone wrong with neither was flagged and no more
STOPPED = ("failed", "refused")


class Trouble(enum.StrEnum):
    """What went wrong is of: a call, the network, a hook, the API, or
    anything else flagged."""

    CALL = "call"
    NETWORK = "network"
    HOOK = "hook"
    API = "api"
    OTHER = "other"


def _line(value: object) -> str:
    """A line as it is said: cleaned, its spaces one, cut to the width of
    a preview and marked where it was, empty of what is no text. Not
    one_line of values.py: troubles alike but for their spacing are
    said once."""
    return shortened(" ".join(clean(value).split())) if isinstance(value, str) else ""


def cause_of(output: object) -> str:
    """Of what a program put out, the line that says what went wrong: the
    last that names an error, or the line after it where it ends with a
    colon, which says it there, else the last that says something. Empty
    where none does."""
    if not isinstance(output, str):
        return ""
    lines = [
        line.strip()
        for line in output.rsplit("\n", LOOKED_AT)[-LOOKED_AT:]
        if line.strip() and not _SAYS_NO_MORE.fullmatch(line.strip())
    ]
    named = [at for at, line in enumerate(lines) if _CAUSE.search(line)]
    if not named:
        return _line(lines[-1] if lines else "")
    at = named[-1]
    heading = lines[at].endswith(":") and at + 1 < len(lines)
    return _line(lines[at + 1] if heading else lines[at])


def _alert(event: Event, head: str) -> str:
    """The first line of an event that says what went wrong, as its
    alerts say, other than what it was."""
    for at in sorted(event.alerts):
        line = _line(event.lines[at]) if at < len(event.lines) else ""
        if line and line != head:
            return line
    return ""


def _kind(event: Event) -> Trouble:
    if event.call:
        return Trouble.CALL
    if event.who is Who.SANDBOX and event.kind in (Kind.NET, Kind.DNS):
        return Trouble.NETWORK
    if event.kind is Kind.HOOK:
        return Trouble.HOOK
    if event.kind is Kind.API:
        return Trouble.API
    return Trouble.OTHER


def _flagged(kind: Trouble, values: dict) -> bool:
    """Whether a trouble was flagged and no more, nothing it is of
    stopped: a call that neither failed nor was refused, gone wrong by
    what its lines were flagged for alone (a read that looks like planted
    instructions, a file of secrets), and anything else flagged."""
    if kind is Trouble.OTHER:
        return True
    return kind is Trouble.CALL and not any(values.get(key) is True for key in STOPPED)


@dataclass
class _Said:
    """Troubles alike, by what they are and the lines that say what went
    wrong (see key): how many, and the latest of them."""

    kind: Trouble
    who: str
    what: str
    head: str
    cause: str
    flagged: bool = False
    count: int = 0
    first: float = 0.0
    last: float = 0.0
    place: int = 0
    link: str = ""

    @property
    def key(self) -> tuple[str, ...]:
        return (self.kind.value, self.who, self.what, self.head, self.cause)

    def add(self, place: int, event: Event) -> None:
        if not self.count:
            self.first = event.when
        self.count += 1
        self.last, self.place, self.link = event.when, place, event.link

    def said(self) -> dict:
        return {
            "kind": self.kind.value,
            "who": self.who,
            "what": self.what,
            "head": self.head,
            "cause": self.cause,
            "flagged": self.flagged,
            "count": self.count,
            "first": self.first,
            "t": self.last,
            "i": self.place,
            "link": self.link,
        }


@dataclass
class Troubles:
    """What went wrong in a trace, as its events are gone through in the
    order they happened, see add."""

    alike: dict[tuple[str, ...], _Said] = field(default_factory=dict)
    more: int = 0
    # The first line of each call whose result, told apart from it, has
    # not come: the result says how it ended, the line what it was
    called: dict[str, str] = field(default_factory=dict)

    def add(self, place: int, event: Event) -> None:
        """An event at its place in the trace: of those that tell of
        something wrong, one more trouble, see the module. A call whose
        result is told apart is said with its result, by its own line."""
        line = event.lines[0] if event.lines else ""
        stage = event.fields.get("stage") if event.call else None
        if stage == Stage.CALL:
            self.called[event.link] = line
            return
        if stage == Stage.RESULT:
            line = self.called.pop(event.link, "") or line
        if event.wrong <= Wrong.NO:
            return
        kind = _kind(event)
        head, cause = self._told(kind, event, _line(line))
        said = _Said(
            kind=kind,
            who=event.who.value,
            what=event.what,
            head=head,
            cause=cause,
            flagged=_flagged(kind, event.fields),
        )
        found = self.alike.get(said.key)
        if found is None:
            if len(self.alike) >= MOST_TROUBLES:
                self.more += 1
                return
            found = self.alike[said.key] = said
        found.add(place, event)

    @staticmethod
    def _told(kind: Trouble, event: Event, head: str) -> tuple[str, str]:
        """What a trouble was, and the line that says what went wrong."""
        values = event.fields
        if kind is Trouble.CALL and values.get("failed") is True:
            return head, cause_of(values.get("output")) or _alert(event, head)
        if kind is Trouble.HOOK:
            ran = (values.get(key) for key in ("stderr", "stdout", "reason"))
            return head, next(filter(None, map(cause_of, ran)), "")
        if kind is Trouble.API and isinstance(values.get("error"), str):
            return f"API error: {_line(values['error'])}", ""
        return head, _alert(event, head)

    def said(self) -> dict:
        """The troubles, in the order each first happened, and how many
        events of others there were."""
        return {
            "troubles": [one.said() for one in self.alike.values()],
            "more": self.more,
        }
