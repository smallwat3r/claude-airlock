"""How what a session reached is shown, in a trace and in the digest of a
session: an amount of bytes, a protocol and a destination."""

from __future__ import annotations

import functools
import socket
from datetime import datetime

from ..events import flat
from ..recording.net.pcap import Capture
from ..recording.net.pcap_file import Ended
from ..recording.proc.processes import LOOKED_WITHIN, ProcessRecord
from ..recording.records import TracedSession

PORT_USES = {
    22: "ssh",
    53: "dns",
    80: "http",
    443: "https",
    1883: "mqtt",
    2375: "docker",
    3128: "proxy",
    3306: "mysql",
    5432: "postgres",
    6379: "redis",
    27017: "mongodb",
}


def size(count: int) -> str:
    """A number of bytes as shown: 950 B, 1 kB, 2.3 GB, in the unit its
    figure is under 1000 in once rounded (999,600 B is 1 MB)."""
    left = float(count)
    for unit, digits in (("B", 0), ("kB", 0), ("MB", 0), ("GB", 1)):
        text = f"{left:.{digits}f}"
        if float(text) < 1000:
            return f"{text} {unit}"
        left /= 1000
    return f"{left:.1f} TB"


@functools.cache
def over(transport: str, port: int) -> str:
    """How a connection was made and, going by its port, what for:
    tcp/https, proxy/ssh, plain tcp for a port without a known use. The
    usual ones are named here, a host need not have a services file."""
    if port in PORT_USES:
        return f"{transport}/{PORT_USES[port]}"
    try:
        named_for = "udp" if transport == "udp" else "tcp"
        return f"{transport}/{socket.getservbyport(port, named_for)}"
    except (OSError, OverflowError):
        return transport


# What is said of a capture that stopped before its session did, see
# CaptureSidecar.stopped_early
STOPPED = "its capture is INCOMPLETE, a recorder ended before the session did: {}"
# What is said of a capture some of whose packets were not taken, see
# dropped_packets of capture.py
DROPPED = (
    "its capture is INCOMPLETE, {} packets came faster than they were"
    " taken: what they told of is missing"
)
# What is said of the egress proxy's log when it begins after a session
# that asked it did, see Recorded.log_begins
LOG_SHORT = (
    "the egress proxy's log is INCOMPLETE, it goes back to {:%H:%M:%S}"
    " only: what was asked before is missing"
)
# What is said of a record of processes whose watcher was slowed, with
# the most its looks came apart and for how long in all, see Slowed of
# processes.py. From a second on: under load a look comes a little late
# all the time, and what is missed then lived for an instant.
SLOWED = (
    "the record of its processes has GAPS, its watcher was slowed: its"
    " looks came up to {:.1f}s apart, for {:.0f}s in all, what ran for"
    " less then may be missing"
)
SLOWED_FROM = 1.0
# What is said of a record of processes whose watcher, or the launcher
# that wrote it, ended or hung before its session did, with which and
# when it was last heard, see ProcessRecord.silent_from
SILENT = (
    "the record of its processes is INCOMPLETE, its {} said nothing"
    " after {:%H:%M:%S}: what ran later is missing"
)
# What is said of a capture whose first part stopped at its packet limit
# and whose latest part had gone round its ring since, see Capture.gap
GAP = (
    "{} has a GAP from {:%H:%M:%S} to {:%H:%M:%S}: connections made or ended"
    " then are missing, the first and the latest are kept"
)
# What is said of a part of a capture that was not read to its end, by how
# it ended (see Capture.unread): what it is, and what that leaves out. The
# first is given the name of the part, and, where it was read some way,
# after how many packets and when it stopped where it did
UNREAD = {
    Ended.CUT: (
        "INCOMPLETE, its part {} ends in the middle of a packet{}",
        "that packet is missing",
    ),
    Ended.EMPTY: (
        "INCOMPLETE, its part {} is EMPTY",
        "it could not be copied out of its sidecar, or was never written",
    ),
    Ended.NOT_PCAP: ("INCOMPLETE, its part {} is no capture", "none of it is read"),
    Ended.DAMAGED: (
        "DAMAGED, its part {}{}",
        "what came later of it is missing",
    ),
    Ended.UNREADABLE: (
        "INCOMPLETE, its part {} could NOT BE READ{}",
        "what came later of it is missing",
    ),
}
# What is said of what a sidecar recorded when it ended by itself before
# its session did, and when docker could not be asked whether it had, see
# TracedSession.ended_early: of what, from when, and how it ended
ENDED_EARLY = (
    "{} is INCOMPLETE from {:%H:%M:%S}, its sidecar ended before the session did: {}"
)
ENDING_NOT_KNOWN = (
    "{} may be INCOMPLETE, whether its sidecar ran until the session ended is"
    " NOT KNOWN: {}"
)


def unread_parts(capture: Capture) -> list[str]:
    """What is said of the parts of a capture that were not read to their
    end: how each ended, after how many packets and when the last of them
    was captured, and what is missing for it."""
    lines = []
    for part, (ended, packets, last) in capture.unread.items():
        what, missing = UNREAD[ended]
        after = f" after {packets} packets" if packets else " at its start"
        if last is not None:
            after += f", at {datetime.fromtimestamp(last):%H:%M:%S}"
        lines.append(f"its capture is {what.format(part, after)}: {missing}")
    return lines


def sidecar_ended(what: str, session: TracedSession) -> list[str]:
    """What is said of what a sidecar recorded (what, as said: its
    capture, the record of its processes) by the line of the record of
    it, when the sidecar ended before its session did or docker could not
    tell. Nothing when it ran until it was stopped."""
    how = flat(session.how_ended)
    if session.ended_early is not None:
        when = datetime.fromtimestamp(session.ended_early)
        return [ENDED_EARLY.format(what, when, how or "how is not known")]
    if how:
        return [ENDING_NOT_KNOWN.format(what, how)]
    return []


def silence(record: ProcessRecord, until: float, end_said: bool) -> str | None:
    """What is said of a record of processes whose watcher was last heard
    of before its session ended, see ProcessRecord.silent_from. None for
    one heard of to the last, and, where what sidecar_ended says of its
    sidecar is said too (end_said), for one heard of until that ended
    before the session did, within the moments its looks are apart (see
    LOOKED_WITHIN): one that went quiet before that is said, it stopped
    looking first."""
    silent = record.silent_from(until)
    if silent is None:
        return None
    ended = record.ended_early
    if end_said and ended is not None and silent >= ended - LOOKED_WITHIN:
        return None
    # One written from outside the session is its launcher's
    who = "launcher" if record.outside else "watcher"
    return SILENT.format(who, datetime.fromtimestamp(silent))


def verdict(denied: bool) -> str:
    return "DENIED" if denied else "allowed"


def reached(
    capture: Capture,
    address: str,
    port: int,
    transport: str = "tcp",
    when: float | None = None,
) -> str:
    """A destination as shown: tcp/https name (address):port, the name
    left out when the capture has none for the address, the port for a
    protocol without ports. An IPv6 address is in brackets ahead of one.
    The name is the one the address had when the destination was reached,
    see Capture.name_of."""
    known = capture.name_of(address, when)
    if port:
        literal = f"[{address}]" if ":" in address else address
        where = f"{known} ({address}):{port}" if known else f"{literal}:{port}"
    else:
        where = f"{known} ({address})" if known else address
    # On one line: a name is the session's to choose, a line break in one
    # would start a line of its own
    return flat(f"{over(transport, port)} {where}")
