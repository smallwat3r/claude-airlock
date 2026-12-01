"""Checks that the launcher noted the use of a door (ssh-agent or docker)
by a project, read as a trace reads it, wherever the record of the
project is kept. For docker, one of the calls must have been denied.

Usage: door_uses.py PROJECT DOOR"""

from __future__ import annotations

import dataclasses
import math
import os
import sys

from records import require

from claude_airlock.recording.doors import read_uses
from claude_airlock.settings import detect_host

project, door = sys.argv[1:3]
host = dataclasses.replace(detect_host(os.environ), project_dir=project)
uses = read_uses(host, 0.0, math.inf)
ours = [use for use in uses if use.get("door") == door]
require(ours, f"no use of {door} was noted, the last entries are {uses[-5:]}")
if door == "docker":
    require(any(use.get("status") == 403 for use in ours), ours)
