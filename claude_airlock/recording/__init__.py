"""What runs beside a session and what it writes down: the sidecars
(sidecar.py) that capture its network use (net) and watch its processes
(proc, with the watcher itself in procwatch), the launcher's own copies of
its transcripts (transcripts), the doors out of the sandbox, and the
launcher's own records of the sessions.

The doors are the SSH agent (ssh_agent.py) and the Docker socket
(socket_watch.py), each use of them noted (doors.py). The records are a
line for each session that left something to trace (records.py), and what
the launchers note as the sessions run (notes.py): how each sandbox was
started (started.py), what a chat found changed in what Claude Code says
(changes.py), and the requests to the model (api_log.py, api_calls.py). A
message of bytes is read with reader.py, a Unix socket waited on with
unix_socket.py."""
