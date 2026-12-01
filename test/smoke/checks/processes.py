"""Checks that what records the processes of a smoke session recorded
curl, a watcher sidecar or a runtime that tells the launcher (gVisor),
and that the HTTPS connection in the capture is tied to it. Of a
watcher's record, that its looks touched it once the watcher read as the
session's user: the time of the copy is then when it last looked. And
that it told curl, of the image's read-only root, for the image's.

Usage: processes.py RECORD_PREFIX CAPTURE_PREFIX"""

from __future__ import annotations

import sys

from records import only_file, require

from claude_airlock.recording.pcap import read_capture
from claude_airlock.recording.processes import read_record

record = read_record(only_file(sys.argv[1]))
require(not record.unreadable, "the watcher could not see who holds a socket")
if not record.outside:
    require(record.touches, "the watcher could not touch its record")
names = {process.name for process in record.processes}
require("curl" in names, names)
if not record.outside:
    # By the mounts of the session's init and the device of its root
    curls = [process for process in record.processes if process.name == "curl"]
    require(all(process.image for process in curls), curls)
holders = [
    record.holder(made.source_port, made.address, made.port, made.when)
    for made in read_capture(only_file(sys.argv[2], ".pcap")).connections
    if made.port == 443
]
require(any(line and line[0].name == "curl" for line in holders), holders)
