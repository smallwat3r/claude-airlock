"""Checks that what records the processes of a smoke session recorded
curl, a watcher sidecar or a runtime that tells the launcher (gVisor),
and that the HTTPS connection in the capture is tied to it. Of a
watcher's record, that its looks touched it once the watcher read as the
session's user: the time of the copy is then when it last looked. And
that it told curl, of the image's read-only root, for the image's. Of
gVisor's, that the launcher's reader of the CPU used is not among them,
and that a process made after the first thread of the one that made it
ended is told as the program it is. Of either, that a program that ran a
while and failed is noted as gone after it, and of gVisor's, how.

Usage: processes.py RECORD_PREFIX CAPTURE_PREFIX"""

from __future__ import annotations

import sys

from records import only_file, require

from claude_airlock.recording.net.pcap import read_capture
from claude_airlock.recording.proc.cpu_inside import ARGV
from claude_airlock.recording.proc.processes import read_record

record = read_record(only_file(sys.argv[1]))
require(not record.unreadable, "the watcher could not see who holds a socket")
if not record.outside:
    require(record.touches, "the watcher could not touch its record")
names = {process.name for process in record.processes}
require("curl" in names, names)
if record.outside:
    # The reader in the session is the launcher's, not the session's
    readers = [process for process in record.processes if process.argv == ARGV]
    require(not readers, readers)
    # A process whose first thread ended, and the one another thread of
    # it made then, as the program it is (inside/first-thread.sh)
    ended = [
        process
        for process in record.processes
        if process.argv[-1:] == ("first-thread-ends",)
    ]
    require(len(ended) >= 2 and all(process.program for process in ended), ended)
if not record.outside:
    # By the mounts of the session's init and the device of its root
    curls = [process for process in record.processes if process.name == "curl"]
    require(all(process.image for process in curls), curls)
# The program that fails (inside/capture.sh), as it was once it ran
failing = [
    process for process in record.processes if process.argv[-1:] == ("smoke-exits",)
]
require(failing, names)
gone = record.exit_of(failing[-1])
require(gone is not None and gone.when - failing[-1].when >= 1.0, gone)
if record.outside:
    require(gone is not None and gone.code == 3, gone)
holders = [
    record.holder(made.source_port, made.address, made.port, made.when)
    for made in read_capture(only_file(sys.argv[2], ".pcap")).connections
    if made.port == 443
]
require(any(line and line[0].name == "curl" for line in holders), holders)
