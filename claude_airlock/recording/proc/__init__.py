"""What runs in a session (CLAUDE_AIRLOCK_PROC_LOG): the sidecar that
runs the watcher of procwatch, and the record it writes, read
(processes.py), with how the session was doing (health.py) and which of
its files are taken to hold secrets (secrets.py). Under a runtime where
no sidecar sees into a session, gVisor: what gVisor itself tells of what
runs (gvisor.py), the memory and CPU use read from outside
(host_health.py), and the CPU of each process read inside (cpu_inside.py,
and cpu_reader.py of procwatch)."""
