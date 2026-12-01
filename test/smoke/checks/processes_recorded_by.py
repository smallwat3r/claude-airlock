"""Prints what records the processes of the sessions the launcher would
start now: watcher, a sidecar that sees into the session; runtime, a
runtime that tells the launcher what runs in it (gVisor registered to
read the launcher's file, see gvisor.py); none, where only memory and CPU
use are recorded, from outside. This depends on the runtime: the one set
in CLAUDE_AIRLOCK_RUNTIME or the config file, otherwise the daemon's
default, and on how it is registered."""

from __future__ import annotations

import os

from claude_airlock.sandbox.runtime import session_runtime
from claude_airlock.settings import detect_host, load_settings

host = detect_host(os.environ)
runtime = session_runtime(
    load_settings(os.environ, os.path.join(host.user_conf, "config"))
)
if runtime.JOINABLE:
    print("watcher")
elif runtime.monitored(host.state.pod_init_config):
    print("runtime")
else:
    print("none")
