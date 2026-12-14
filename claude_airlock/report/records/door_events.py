"""The uses of the SSH agent and of the Docker socket that doors.py
noted, as --trace and the lines said when a session ends show them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from ...events import COUNT_COMES, Event, Who, Wrong, flat
from ...recording.api_calls import count
from ...recording.doors import (
    BY_ENDING,
    BY_LAUNCHER,
    MOST,
    PAST,
    REFUSED,
    UNRECORDED,
    USE,
    AgentUse,
    Door,
    Past,
    read_uses,
)
from ...settings import Host


def unrecorded(said: dict) -> dict[str, int] | None:
    """How many uses of each kind a line of the record says were counted
    and not noted one by one, none for a line that is a use. Without a
    count yet in the line that says it began, see SessionUses."""
    counted = said.get(UNRECORDED)
    if not counted:
        return None
    if not isinstance(counted, dict):
        return {}
    return {
        str(kind): number
        for kind, number in counted.items()
        if isinstance(number, int) and number > 0
    }


def unnoted_uses(event: Event) -> int:
    """How many uses of a door an event says were counted and not noted
    one by one: none of an event of a use, nor yet of the one that says
    this began."""
    return sum(event.fields.get(UNRECORDED, {}).values())


def uses_of(event: Event) -> int:
    """How many uses of a door an event stands for: one of a use, those
    it counts of one that says they were not noted one by one."""
    return unnoted_uses(event) if UNRECORDED in event.fields else 1


def refused(event: Event) -> int:
    """How many uses of a door an event stands for that the session was
    refused, which the record keeps apart from what it was let do (see
    SessionUses): one of a use the launcher, the agent or the session's
    end refused, or the socket proxy denied, which is told as wrong, and
    of one that says uses were not noted one by one, those it counts as
    refused."""
    if UNRECORDED not in event.fields:
        return int(event.wrong is not Wrong.NO)
    return sum(
        number
        for kind, number in event.fields[UNRECORDED].items()
        if kind.partition(" ")[0] == REFUSED
    )


def _past(said: dict) -> Past | None:
    """The bound a line says uses went past, none of one that names
    none it knows."""
    named = said.get(PAST)
    if not isinstance(named, str):
        return None
    try:
        return Past(named)
    except ValueError:
        return None


def _counted_from(when: float, door: str, said: dict) -> str:
    """What the line that says uses began to be counted says of them:
    past how many, and of those alike to a use, which, as its own line
    shows it. Of a line of before it named them, that some are."""
    most = count(said.get(MOST))
    refused = " refused" if said.get(REFUSED) is True else ""
    past = _past(said)
    if not most or past is None:
        return "from here some uses are only counted"
    if past is Past.ALL:
        return f"past {most}{refused} uses, the next{refused} ones are only counted"
    use = said.get(USE)
    shown = DOOR_EVENTS.get(door)
    alike = (
        shown(when, use).details[0]
        if shown and isinstance(use, dict)
        else f"a{refused} use"
    )
    return f"{alike} past {most} alike, the next alike are only counted"


def _unrecorded_event(
    when: float, door: str, said: dict, counted: dict[str, int]
) -> Event:
    """That a session used a door more than is noted use by use, which
    is how one would be rid of the record of what it did before: as it
    began, or how many there were once the session was over."""
    if counted:
        each = ", ".join(f"{number} {kind}" for kind, number in sorted(counted.items()))
        detail = f"{sum(counted.values())} more uses NOT RECORDED one by one: {each}"
    else:
        detail = f"{_counted_from(when, door, said)}: {COUNT_COMES}"
    fields = {UNRECORDED: counted, "error": "not recorded one by one"}
    return Event(
        when, Who.SANDBOX, door, [flat(detail)], fields, wrong=Wrong.THROUGHOUT
    )


def _ssh_agent_event(when: float, said: dict) -> Event:
    """A request to the SSH agent: a signature, the list of the keys, or
    another the launcher refused."""
    refused = bool(said.get("refused"))
    did = said.get("did")
    if did == AgentUse.SIGN.value:
        comment = f" ({said['comment']})" if said.get("comment") else ""
        detail = (
            f"signed {said.get('what', 'something')} with {said.get('key')}{comment}"
        )
        if refused:
            detail = "asked for " + detail[len("signed ") :]
    elif did == AgentUse.LIST.value:
        detail = f"listed the keys, {said.get('keys', 0)} of them"
    else:
        detail = str(said.get("what", "sent a request"))
    fields = {
        key: said[key] for key in ("did", "key", "comment", "keys") if key in said
    }
    if "what" in said:
        # What was signed or asked for, which the record names what: an
        # event has that name for what it is, the use of a door
        fields["request"] = said["what"]
    if refused and said.get("by") == BY_ENDING:
        # Asked, and the session was over before the agent answered
        detail += "  NOT ANSWERED before the session ended"
        fields["error"] = "not answered before the session ended"
    elif refused:
        by = "launcher" if said.get("by") == BY_LAUNCHER else "agent"
        detail += f"  REFUSED by the {by}"
        fields["error"] = f"refused by the {by}"
    wrong = Wrong.THROUGHOUT if refused else Wrong.NO
    return Event(
        when, Who.SANDBOX, Door.SSH_AGENT.value, [flat(detail)], fields, wrong=wrong
    )


def _docker_event(when: float, said: dict) -> Event:
    """A call to the Docker socket, through the socket proxy."""
    status = said.get("status")
    denied = status == 403
    detail = f"{said.get('method')} {said.get('path')} {status}"
    fields = {
        "method": said.get("method"),
        "path": said.get("path"),
        "status": status,
        "denied": denied,
    }
    if denied:
        detail += "  DENIED"
    wrong = Wrong.THROUGHOUT if denied else Wrong.NO
    return Event(
        when, Who.SANDBOX, Door.DOCKER.value, [flat(detail)], fields, wrong=wrong
    )


# How the use of each door is shown, by the door
DOOR_EVENTS: dict[str, Callable[[float, dict], Event]] = {
    Door.SSH_AGENT.value: _ssh_agent_event,
    Door.DOCKER.value: _docker_event,
}


def use_event(said: dict) -> Event | None:
    """A use of a door as an event, none for a line that is not one. The
    record is the launcher's own, what it holds was still chosen by a
    session: it is cleaned like the rest."""
    door = str(said.get("door"))
    shown = DOOR_EVENTS.get(door)
    if shown is None:
        return None
    when = float(said["t"])
    counted = unrecorded(said)
    if counted is not None:
        return _unrecorded_event(when, door, said, counted)
    return shown(when, said)


def door_events(
    host: Host, start: float, end: float, session: str | None = None
) -> tuple[list[tuple[str, str]], list[Event]]:
    """What this project's sessions did through the doors between two
    times, as summary rows (each door with what it was used for) and as
    events. Of one session when it is named: a transcript does not say
    which container wrote it, the launcher of a session knows."""
    uses = read_uses(host, start, end, session)
    events = [event for event in map(use_event, uses) if event]
    one_by_one = [event for event in events if UNRECORDED not in event.fields]
    by_door = Counter(event.what for event in one_by_one)
    # What was counted and not noted, by the door
    more: Counter[str] = Counter()
    for event in events:
        more[event.what] += unnoted_uses(event)
    rows = []
    agent, docker = by_door[Door.SSH_AGENT.value], by_door[Door.DOCKER.value]
    if agent:
        signed = sum(
            event.fields.get("did") == AgentUse.SIGN.value
            and "error" not in event.fields
            for event in one_by_one
        )
        said = f"{agent} requests, {signed} signatures"
        rows.append(("ssh agent", said + _not_recorded(more[Door.SSH_AGENT.value])))
    if docker:
        denied = sum(bool(event.fields.get("denied")) for event in one_by_one)
        denials = f", {denied} DENIED" if denied else ""
        said = f"{docker} calls{denials}"
        rows.append(("docker", said + _not_recorded(more[Door.DOCKER.value])))
    return rows, events


def _not_recorded(more: int) -> str:
    """What a summary row says of the uses that were only counted."""
    return f", {more} more NOT RECORDED one by one" if more else ""
