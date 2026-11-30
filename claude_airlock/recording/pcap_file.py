"""A capture file (pcap, as tcpdump writes it) as the frames it holds,
read in one go or as it grows, and how it ended: read to its end, or
stopped where it is cut short, damaged or no capture at all. And the
files of a ring tcpdump writes, as one capture."""

from __future__ import annotations

import enum
import math
import struct
from collections.abc import Iterable, Iterator

# A pcap file starts with one of these, which gives its byte order and what
# its timestamps count in: microseconds or nanoseconds
PCAP_FORMATS = {
    b"\xd4\xc3\xb2\xa1": ("<", 1e6),
    b"\x4d\x3c\xb2\xa1": ("<", 1e9),
    b"\xa1\xb2\xc3\xd4": (">", 1e6),
    b"\xa1\xb2\x3c\x4d": (">", 1e9),
}
PCAP_HEADER = 24
PCAP_RECORD_HEADER = 16
PCAP_READ_SIZE = 1 << 16
# The longest frame tcpdump writes, a longer one means a damaged file
PCAP_LONGEST_FRAME = 262144


class Ended(enum.StrEnum):
    """How a capture file ended, as far as it was read."""

    # At the end of its last packet, as a file tcpdump closed
    WHOLE = ""
    # In the middle of a packet, or of its header: as a file still being
    # written, or one whose tcpdump was killed as it wrote
    CUT = "cut"
    # With nothing in it, not even the header tcpdump writes as it starts
    EMPTY = "empty"
    # With what no capture starts with
    NOT_PCAP = "no capture"
    # At a packet that cannot be what tcpdump wrote: longer than it keeps
    # of one, longer than the packet was, of no length, or at a time no
    # clock gives. Where the next one starts cannot be told, nothing
    # after it is read: a write that failed, on a full disk, leaves that
    DAMAGED = "damaged"
    # Not read as far as it goes: the file could not be opened or read
    UNREADABLE = "unreadable"


class PcapReader:
    """Reads a capture (pcap, as tcpdump writes it) piece by piece, as a
    file read in one go or one still being written. Ends at the first thing
    that is not as it should be, what is fed after that is dropped. Says
    how many frames it read, when the last was captured, and how the
    capture ended as far as it was fed (see ended)."""

    def __init__(self) -> None:
        self._pending = bytearray()
        # Byte order, timestamp units per second, link type and the most
        # of a packet that is kept, from the header of the file
        self._format: tuple[str, float, int, int] | None = None
        self._broken: Ended | None = None
        self._fed = 0
        self.frames = 0
        self.last: float | None = None

    @property
    def ended(self) -> Ended:
        """How the capture ended as far as it was fed: CUT while a frame
        or the header waits for the rest of it."""
        if self._broken is not None:
            return self._broken
        if not self._fed:
            return Ended.EMPTY
        return Ended.CUT if self._format is None or self._pending else Ended.WHOLE

    def feed(self, data: bytes) -> Iterator[tuple[float, int, bytes]]:
        """Take in the next bytes of the capture and give the frames they
        complete: when each was captured, the link type of the file and
        the frame. A frame cut off at the end waits for the rest of it."""
        if self._broken is not None:
            return
        self._fed += len(data)
        self._pending += data
        if self._format is None:
            if len(self._pending) < PCAP_HEADER:
                return
            start = bytes(self._pending[:PCAP_HEADER])
            del self._pending[:PCAP_HEADER]
            if start[:4] not in PCAP_FORMATS:
                self._end(Ended.NOT_PCAP)
                return
            byte_order, per_second = PCAP_FORMATS[start[:4]]
            kept, link_type = struct.unpack_from(byte_order + "II", start, 16)
            # A header that says none is kept, or more than tcpdump keeps,
            # is held to what tcpdump keeps at most
            kept = min(kept or PCAP_LONGEST_FRAME, PCAP_LONGEST_FRAME)
            self._format = (byte_order, per_second, link_type, kept)
        byte_order, per_second, link_type, kept = self._format
        at = 0
        while len(self._pending) - at >= PCAP_RECORD_HEADER:
            seconds, fraction, length, whole = struct.unpack_from(
                byte_order + "IIII", self._pending, at
            )
            if not 0 < length <= min(kept, whole) or fraction >= per_second:
                self._end(Ended.DAMAGED)
                return
            end = at + PCAP_RECORD_HEADER + length
            if len(self._pending) < end:
                break
            frame = bytes(self._pending[at + PCAP_RECORD_HEADER : end])
            at = end
            self.frames += 1
            self.last = seconds + fraction / per_second
            yield self.last, link_type, frame
        del self._pending[:at]

    def _end(self, why: Ended) -> None:
        self._broken = why
        self._pending.clear()


def _first_captured(data: bytes) -> float:
    """When the first packet of a capture file was captured, as its
    record says: never for one with none yet, nor for what is no
    capture."""
    if len(data) < PCAP_HEADER + PCAP_RECORD_HEADER or data[:4] not in PCAP_FORMATS:
        return math.inf
    byte_order, per_second = PCAP_FORMATS[data[:4]]
    seconds, fraction = struct.unpack_from(byte_order + "II", data, PCAP_HEADER)
    return seconds + fraction / per_second


def ring_joined(files: Iterable[bytes]) -> bytes:
    """The files of a ring tcpdump writes (-C with -W) as one capture, the
    oldest first. tcpdump writes to one file of the ring after another, so
    each goes on where the one before it ended, and starts with a header
    of its own, which is left out but for the first. They are put in turn
    by when the first packet of each was captured: the one with none yet
    is the one written last. An empty file, made by a tcpdump that was
    stopped before it wrote to it, has nothing to give. One whose header
    is not that of the first is kept as it is, for the reader to stop at
    as at any damage: where its packets start cannot be told."""
    held = sorted((data for data in files if data), key=_first_captured)
    if not held:
        return b""
    first = held[0][:PCAP_HEADER]
    joined = [held[0]]
    for data in held[1:]:
        same = len(first) == PCAP_HEADER and data[:PCAP_HEADER] == first
        joined.append(data[PCAP_HEADER:] if same else data)
    return b"".join(joined)
