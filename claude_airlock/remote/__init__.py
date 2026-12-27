"""The terminal of a session in tmux, shown and typed into from the
dashboard (CLAUDE_AIRLOCK_DASHBOARD_TERMINAL).

The launcher of such a session listens on a socket of its own, which the
dashboard's container connects to for each page that shows the terminal.
The container is not given the socket of the tmux: whoever has that one
runs commands on the host. Through the launcher's it gets what the pane
shows, and can ask for four things alone: text typed, a key pressed, text
pasted, and the size of the window.

  wire.py      what the two say to each other, a line of JSON each, and
               what is said of a session to be started, which is asked of
               --dashboard (see dashboard/host/starter.py)
  control.py   what tmux tells a client in its control mode, and the
               commands such a client gives it
  door.py      the launcher's end: its socket, and a view of the terminal
               for each page

The container's end is dashboard/web/terminals.py."""
