"""What a chat does itself with a line the user types, any other line
being for claude: what each command is, what /help says of them and of
claude's own, and which part of the chat does one (local.py). Each part
that does one is a module of its own: /resume (resume.py), /show
(whole.py), /copy (copied.py), /btw (aside.py), /bg and /stop
(backgrounded.py), /rewind (rewind.py), /thinking (thinking.py),
/remote-control (remote.py), !COMMAND (shell.py), and /hosts with the
question the egress filter has the user asked about a host it does not
allow (hosts.py)."""
