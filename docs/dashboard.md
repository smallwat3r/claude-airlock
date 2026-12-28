# The dashboard

Every session on the machine, for every project, in your browser. Watch
what Claude does while it works, or go back over a finished
conversation: what it ran, where it connected, the files it changed and
how hard its sandbox worked. The dashboard only reads what the launcher
records, unless you also turn on
[typing into a session](#prompting-a-session-from-the-dashboard) or
[starting one](#starting-a-session-from-the-dashboard).

![The overview: four running sessions with their uptime, memory, CPU,
processes, calls, failures, subagents, cost and network, the sessions
that ended over the last days, one of them cut short, and a live log of
what the running sessions do, their failures in
red](img/dashboard-overview.png)

## Opening it

```
claude-airlock --dashboard           # print the address to open, Ctrl-C to let it go
claude-airlock --dashboard --url     # print the address alone, while a session runs
claude-airlock --dashboard --new-key # a new key, locking out browsers that had the old one
```

Open the address `--dashboard` prints within a minute. It lets one
browser in, and that browser stays signed in for 30 days, so a bookmark
of `http://airlock.localhost:29480` keeps working. If a page says it is
locked, open a fresh address from `--dashboard`.

`--url` is for scripts: `xdg-open "$(claude-airlock --dashboard --url)"`,
or `open` on macOS. `--new-key` signs out every browser.

- **When it runs.** The first session starts it and the last one to end
  stops it, unless `--dashboard` is still running.
  `CLAUDE_AIRLOCK_DASHBOARD=always` keeps it up after the last session,
  and `0` stops sessions from starting it.
- **The first time**, its image is built from your checkout, which
  takes a minute or so. It is rebuilt and restarted when the checkout
  changes. If it does not start, look in
  `~/.local/state/claude-airlock/dashboard/log`.
- **Where.** On the host's loopback only, at
  `http://airlock.localhost:29480`, or the next free port. Chrome, Edge
  and Firefox find `.localhost` names on their own. If your browser
  cannot, add `127.0.0.1 airlock.localhost` to `/etc/hosts`.
  `localhost` and `127.0.0.1` work too, but you sign in to each name
  separately.

### From a tablet or another machine

With [Tailscale](https://tailscale.com) on both, your tailnet can reach
the dashboard over HTTPS:

1. Put the address the machine has on your tailnet in
   `~/.config/claude-airlock/config`:

   ```
   CLAUDE_AIRLOCK_DASHBOARD_URL=https://machine.tailnet.ts.net
   ```

2. Run `sudo tailscale serve --bg 29480`. It carries on after a reboot.
3. Sign the other device in. `claude-airlock --dashboard` now prints an
   address for it too, and `--url` prints that one alone, here as a QR
   code to scan:

   ```
   qrencode -t ansiutf8 "$(claude-airlock --dashboard --url)"
   ```

Set `CLAUDE_AIRLOCK_DASHBOARD=always` too if you want to look at it when
no session runs. Do not use `tailscale funnel`, which is for the internet:
the dashboard refuses what comes that way. Any other proxy that serves the
dashboard under a name of its own works too, but then it is the proxy that
decides who can reach it, so keep it off the internet.

Without Tailscale, forward the port over SSH and open the address
`--dashboard` prints:

```
ssh -L 29480:127.0.0.1:29480 you@host
```

### Prompting a session from the dashboard

The dashboard can show a running session's terminal, live, and type into
it, so you can prompt Claude, answer its questions or interrupt it from a
tablet. It is off by default. It needs a Linux host, tmux 3.2 or later,
and the HTTPS address set up above.

1. Add these to `~/.config/claude-airlock/config`:

   ```
   CLAUDE_AIRLOCK_TMUX=1
   CLAUDE_AIRLOCK_DASHBOARD_TERMINAL=1
   ```

2. Start a session, then sign the tablet in again with a new address
   from `claude-airlock --dashboard`.
3. Press `terminal`, on the session's page or in the overview.

It works from the host's own browser too, at the same HTTPS address:
`terminal` and `new session` on `airlock.localhost` take you there. Sign
that browser in once, with the address `claude-airlock --dashboard --url`
prints.

Write in the box at the bottom: Enter sends, Shift-Enter starts a new
line. While the box is empty, Enter, Escape, `ctrl-c` and the arrows go
to the session, to answer a question or interrupt Claude. The buttons
above it do the same on a tablet. To pick one of a question's choices,
send its number. Any longer text is only entered once the session shows
it, so it never accepts a choice for you: if Claude is asking something,
the box keeps your text and says so.

The terminal itself is only for reading: select its text to copy it, and
swipe to scroll back. `latest` takes you to the end again.

The terminal on the host stays open and shows the same thing. While you
look at the page, the session is as wide and as high as the tablet, on
the host too. It goes back to its own size when you leave the page, lock
the tablet or press `fit`. The tablet remembers if you turned `fit` off.

### Starting a session from the dashboard

Once you can type into a session from the dashboard, you can also let it
start new ones, in any project a session already ran in.

1. Add this to `~/.config/claude-airlock/config`:

   ```
   CLAUDE_AIRLOCK_DASHBOARD_START=1
   ```

2. Keep `claude-airlock --dashboard` running on the host. It is what
   starts the sessions, so while it is stopped the button is greyed out.
3. Press `new session`, in the overview or on a project's page.

The new session's terminal opens in the browser. It runs in tmux on the
host, so it carries on when you close the page, and
`claude-airlock --attach` reaches it too. To end it, type `/exit` or
press `ctrl-c` twice, as in any terminal.

What such a session gets:

- **Settings** come from the config file. If the project's last session
  had stricter ones from its environment, such as
  `CLAUDE_AIRLOCK_NET_FILTER=1` in an `.envrc`, they are kept.
- **Tokens** such as `GH_TOKEN` come from the terminal `--dashboard` runs
  in, and go to every project: `--dashboard` says which when it starts.
  Run it outside any project that loads its own with direnv, or it starts
  no session.

**If claude-airlock is one of your projects**, its sessions can change
the launcher, which runs on your host. The dashboard then starts no
session from that checkout. Work on it in a second clone, run
`--dashboard` from the [installed one](../README.md#install), which you
never open in a session, and `git pull` there once you have read what
changed.

Restart `--dashboard` after each pull, it runs the old code until then.
Keep both clones at the same version when you can: when they differ,
the dashboard restarts each time a session starts from the other one, and
the older one refuses to run once the config file has a setting it does
not know.

To have `--dashboard` always running, make it a systemd service. Put this
in `~/.config/systemd/user/airlock-dashboard.service`, with the path of
your clone if it is elsewhere:

```
[Unit]
Description=claude-airlock dashboard

[Service]
ExecStart=%h/.local/share/claude-airlock/bin/claude-airlock --dashboard
KillMode=process
SuccessExitStatus=143
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
```

```
systemctl --user enable --now airlock-dashboard
loginctl enable-linger               # start it at boot, before you log in
```

`KillMode=process` leaves the sessions running when the service stops. A
service does not read your shell's profile: if your sessions need
variables from it, such as `GH_TOKEN`, give them to the service with
`EnvironmentFile=`.

### Without a port

To open the dashboard at `http://airlock.localhost`, put a web server on
port 80 in front of it. With [Caddy](https://caddyserver.com) on Linux:

1. Install Caddy from your distribution's packages.
2. Put this in `/etc/caddy/Caddyfile`, in place of the example site:

   ```
   http://airlock.localhost {
       bind 127.0.0.1
       reverse_proxy 127.0.0.1:29480
   }
   ```

3. Run `sudo systemctl enable --now caddy`, or
   `sudo systemctl reload caddy` if it was already running.
4. Sign in once at the address `--dashboard` prints.

If port 29480 is taken when the dashboard starts, it moves to the next
free one, and the Caddyfile has to follow, as does `tailscale serve`.

## The pages

Every page has its own address, filter and tab included, so a link or
a bookmark opens it again as it was. The bar at the bottom says whether
the page is live, whether Docker and the egress proxy answer, and how
many sessions are running.

Alerts pop up in a corner when a running session has a request denied
by the egress proxy, opens a secrets file, or nearly runs out of memory
or processes. Each links to its session, and a denied request has a
button that copies its host for the allowlist. `a` mutes them.

### The overview

The running sessions, each with its uptime, memory, CPU, processes,
calls, failures, subagents, cost, network and the latest thing it did.
Below them, the sessions that ended, latest first. A session that was
killed without its launcher is marked cut short. Beside them, a live
log of everything the running sessions do, which `/` filters and
`pause` holds still.

### A session

![A running session: how its filtered sandbox was started, its memory,
processes and CPU now, and its conversation's figures, its tabs and the
overview they open on, with the two builds that failed and why, over
the timeline with a lane for each of its four
subagents](img/dashboard-session.png)

Its memory, processes and CPU right now, then its conversation, which
follows the session as it runs. Until Claude Code writes the
conversation, a live log of the session and its health stand in for it.
The `sandbox` line says how it was started: click it for the image,
limits, network, what was recorded, plugins and MCP servers.

`sessions` lists every session, latest first. Its filter covers them
all: `reached:pypi.org` lists the sessions that reached a host.

### A project, and a conversation

`projects` lists every directory a session ran in. A project's page has
its sessions and conversations, its network,
[its code](#reading-a-projects-code), and what its conversations did all
together, as `--trace stats` sums it: tool calls by tool, files written,
files read outside the project and pages fetched.

A conversation starts with its figures (prompts, calls, tokens, cost,
events, duration), each a link to what makes it up. Then come its tabs,
which `1` to `9` open from anywhere on the page. The first tab, the
overview, has a box for each of these, and a click on a box's title
folds it:

- **went wrong**, when something did: failed calls, refused or denied
  connections, failed hooks, errors of the API, and what `--trace`
  flagged, such as reads that look like planted instructions. Alike
  failures are one row with a count. A click shows the events around
  it.
- **timeline**: where the time went. Each turn is a band, from your
  prompt to Claude's last step. Under it, a lane for each tool, with a
  bar for each call, and a lane for each subagent. At the bottom, the
  connections and the sandbox's memory and CPU, so a spike sits under
  what caused it. Failures are red and long pauses fold into a narrow
  gap. Drag across it to zoom in, Escape zooms out, and a click on a
  bar shows it in the events.

  ![The timeline of a conversation of six turns, the pauses between them
  folded: under the turns and the model's steps, a lane for each tool
  with Agent calls running for minutes, failed Bash runs in red, a lane
  for each of eight subagents, the connections with the refused ones in
  red, and the sandbox's memory and CPU rising under the test
  runs](img/dashboard-timeline.png)

- **turns**: a row for each of your prompts, with how long Claude
  worked on it and where that time went, its calls, failures, tokens and
  cost. A row opens on Claude's last answer, its slowest calls and the
  files it changed. Claude Code only reports the cost of a whole
  session, so a turn's cost is its share by the tokens it used. Above
  the turns, a chart shows how large the context grew, and where it was
  compacted or the cache was missed.
- **agents**, when Claude used subagents: what each was asked, how long
  it ran, its calls and failures, and what it answered.
- **tools**: how long each tool's calls took, and the slowest calls with
  why Claude made them.

The other tabs:

- **events**: everything that happened, coloured by kind. The buttons
  above pick the chat, tool calls, network, processes, health, doors or
  what went wrong.
  - Calls carry the numbers the chat shows (`7`, a subagent's `a1.3`),
    and connections theirs (`n2`). Click a number to show everything
    that goes with it.
  - `f` follows a row: its call, the programs it started and their
    connections. `c` shows a row among the events around it.
  - `]` and `[` jump between what went wrong, and `d` adds the time
    since the previous event.

  ![A conversation's commands and their connections, under a button for
  each of its eight subagents: a call to an issue tracker's MCP server,
  a package install reaching pypi.org, each connection on an open line
  and a close line under the process that made it, then a test run that
  fails, in red, with the three connections to a database it was
  refused](img/dashboard-conversation.png)

- **commands**: every program the sandbox ran. It opens on a tree of
  them over time, each under the program that started it, failures in
  red. Point at one for its command line, click it to list it and what
  it started, drag across to zoom in. Below the tree, the list: each
  command with why Claude ran it, how it ended, how long it took and
  where it connected. Git and `gh` commands worth a look are flagged:
  those that send something out (`is:out`), rewrite history or throw
  work away (`is:rewrite`), or change what is trusted (`is:trust`). The
  flags go by the command line alone, so an alias is not followed.

  ![The tree of a conversation's 147 programs over an hour: Claude Code
  at the top, under it each shell and what it started, make, uv and
  Python, each as long as it ran, eight test workers side by side, the
  runs that failed in red, and the quiet stretches
  folded](img/dashboard-commands.png)

- **context**: what Claude was told. The instruction files it read
  (each `CLAUDE.md`, rules, memory) and what MCP servers and hooks
  added, with any signs of planted instructions in a red box at the
  top. Also the hooks that ran, the switches of model or permission
  mode, errors of the API, and what Claude wrote to its memory.
- **files**: what the conversation changed, to read through. The files
  are a tree on the left, and each has one diff of all that was done to
  it, whichever calls did it, commands included. Each change says which
  call made it and why. Pick a turn to see its changes alone, or **side
  by side** to see each file beside what it became. A map over the diffs
  draws the files by directory, each as large as the lines changed in
  it: green for lines added, red for lines removed, amber stripes
  outside the project. Click a box to see its diffs alone, and
  **map beside** to have the map next to the diffs. Below are the files
  Claude read and searched, and the pages it fetched.

  ![What a conversation changed: a map of its 14 files, each as large as
  the lines changed in it, and under it the files as a tree beside the
  diff of each, every change under the turn and the call that made
  it](img/dashboard-files.png)

  To ask about lines, click a line's number, or drag over several, and
  write a comment. The bar at the bottom takes your comments to a
  session: **ask aside** puts them as a `/btw` question, which leaves
  what Claude is working on alone, and **to a subagent** has the work
  done by one. Without a running session they go to a new one, or you
  can copy them. You see the prompt in the terminal page's box first,
  to edit and send yourself. On `airlock.localhost` they are copied, for
  you to paste in the terminal it links to. Comments stay in your
  browser until you remove them.

- **net**: every place the session connected to, with its traffic each
  way, failures in red and hosts no session reached before marked new,
  and its DNS lookups. When the egress proxy denied requests, a box
  lists their hosts with a button to copy them: add those you trust to
  `docker/allowed-domains.txt` and run `claude-airlock --net-reload`.
- **access**: what the sandbox reached beyond its work: secrets files
  opened, uses of the SSH agent or the Docker socket, the ports it
  listened on, and calls that acted outside the sandbox.
- **health**: memory, CPU and processes on one time line, the line
  turning amber past 75% of its limit and red past 90%. Point at a
  moment for its values and the commands that ran just before it, and
  drag across to zoom in. A fourth row shows when the sandbox had to
  wait for memory, a sign it is short of memory before anything gets
  killed.

  ![A conversation's health zoomed in on a quarter of an hour: memory
  rising to 91% of its 4 GB limit, red at the top, while the tests ran
  on eight workers, CPU peaks in amber, and the tooltip at the peak with
  each value against its limit and the commands that ran just before,
  the eight workers as one line](img/dashboard-health.png)

- **record**: everything the conversation left on the host
  (transcripts, network captures, process records, the proxy's log),
  each with its path and size, or why it is missing. Also the commands
  that show its trace in a terminal or export it as JSON Lines.

What went wrong is marked by colour: red for a failure or a command
that throws work away, orange for something flagged that stopped
nothing, and amber for a command that sends something out or a file
written outside the project.

When another session of the project ran in this conversation's time,
beside its own or between two of them, what it did is listed in this
conversation's events and commands too, and its programs are not put
under this conversation's calls. What a session beside it did starts
with its container (`[claude-api-2]`). The tabs that say what the
conversation did leave the other session out, and a line above them
names it, with when it ran for one between two of its own. Where the
dashboard cannot tell which session is this conversation's, as when two
were running as it began, that line says so instead, and the tabs count
both.

A conversation that is still being written follows its session: calls,
files and programs show a second or two after they happen, the timeline
runs on to now and the health tab is live. Untick `follow` to hold the
page still. The network shows once the session is over, see
[Security](#security).

Long conversations open quickly, as the launcher prepares them in the
background, the latest first and up to 2 GB for each project. Others are
read as they are opened. If that goes wrong, the reason is logged under
`~/.local/state/claude-airlock/views`.

### Reading a project's code

The dashboard can show the files of each project as they are on disk,
beside what the sessions did to them. It is off by default.

1. Add this to `~/.config/claude-airlock/config`:

   ```
   CLAUDE_AIRLOCK_DASHBOARD_CODE=1
   ```

2. Start `claude-airlock --dashboard` again, or a new session.
3. Open the **code** page of a project, or press `file` over a diff in a
   conversation's **files** tab.

The files are a tree on the left. Type part of a name to find one: `/`
puts you in the box, and Enter opens the first match. Click a line's
number to comment on it, as in a diff, and take that to a session. What
you see is the file as it is now, read again when you come back to the
tab.

Files of secrets, such as `.env` and those in `CLAUDE_AIRLOCK_SHADOW`,
are neither listed nor shown, and nor is anything in `.git`. Directories
such as `node_modules` are left out of the tree.

### The network

Every place the machine's sessions reached: how many sessions and which
projects reached it, its connections, failures, denials and traffic.
Above the list, a diagram shows which projects reached which hosts,
each band as thick as their connections, or bytes, and red where
something failed or was denied. A click on a project or a host filters
the list to it.

![Which projects reached which hosts: bands from four projects to the
hosts they connected to, as thick as their connections, most of them to
the model's API, and the refused connections to a database, to Redis
and to the cloud's metadata address in red](img/dashboard-network.png)

A session's capture is read once the session is over, in the
background, so the page fills in as captures are read. A capture too
large to read is left out and counted.

## Searching

Ctrl-K searches every project, session and conversation, and the
dashboard's own commands, such as switching the theme or opening a
conversation's tab. `/` filters the page you are on, and offers what
the word you type can become: Tab takes the first, the arrows choose.

A query is words, which must all match, and keys with values:

| Where | Keys | Example |
| --- | --- | --- |
| Ctrl-K | `is`, `project`, `status` | `is:conv project:api redis` |
| The sessions, and a project's | `status`, `net`, `project`, `reached`, `since` | `status:running since:2h` |
| The network | `project`, `port`, `proto`, `is` | `project:api port:5432 is:failed` |
| The log, of the overview or a session | `project`, `who`, `what`, `is` | `project:api what:bash` |
| The events | `who`, `what`, `is`, `link`, `turn`, `near` | `who:claude what:bash,read -is:call is:wrong` |
| The commands | `is`, `program`, `tree` | `program:node is:failed` |

- Commas give several values (`what:bash,read`), a minus the opposite
  (`-is:call`), and quotes keep words together (`"rate limit"`).
- The buttons above a list write their keys into the filter. Click a
  pressed one again to take them out.
- `since` takes `30m`, `2h`, `3d`, `1w`, `today` or a day such as
  `2026-12-01`.
- `status` takes `running`, `ended` or `cut`, and `net` takes `open` or
  `filtered`.
- `is` takes, in the events, `call`, `wrong`, `planted` (what looks like
  planted instructions), `secret` (calls on a secrets file), `outside`
  (calls that acted outside the sandbox), and `removed` and `put-in`
  (what was taken out of the transcript or added after it was copied).
  In the network, `failed`, `denied`, `flagged` or `inbound`. In the
  commands, `git`, `remote`, `failed`, `reached`, `flagged`, or one kind
  of flag: `out`, `rewrite` or `trust`. In Ctrl-K, `project`,
  `session`, `conversation` or `command`.
- A value a filter does not know, such as `is:worng`, is said under it
  with those it takes.
- `link`, `near` and `turn` are what `f`, `c` and a click on a turn put
  in the filter. `turn` also takes ranges: `turn:1-4,7`.

## Keys

| Keys | |
| --- | --- |
| Ctrl-K | search everything |
| `/` | filter this page |
| `j` or ↓, `k` or ↑ | next row, previous row |
| `]`, `[` | next row that went wrong, previous one |
| `n`, `p` | next page of the list, previous one |
| Enter | open the row |
| `o` | show everything the row holds, or less again |
| Tab | complete the word you type in a filter |
| Esc | leave the filter |
| `g o`, `g s`, `g p`, `g n` | go to the overview, the sessions, the projects, the network |
| `1` to `9` | open a conversation's tabs |
| `d` | show or hide the time since the previous event |
| ← and →, Enter, Esc | on the timeline: step through turns, calls and connections, zoom in, zoom out |
| `f` | follow the row to everything that goes with it, or back to all the events |
| `c` | show the row among the events around it |
| `t` | switch the theme: the system's, light or dark |
| `a` | mute the alerts, or show them again |
| `?` | list the keys |

## Security

- **Kept apart from the sessions.** The dashboard runs in its own
  container, on networks no session is on. Its key is stored where no
  session can read it, so a session that reaches its port is refused
  like anyone else. What sessions wrote is shown as plain text, never
  as markup, and the page runs only its own scripts, so a transcript
  cannot run anything in your browser.
- **The key** is in `~/.local/state/claude-airlock/dashboard/token`,
  which only you can read, and never appears in an address: the one
  `--dashboard` prints holds a code that works once, within a minute. A
  request without the key is refused, and so is one for a name other
  than the loopback's or the one in `CLAUDE_AIRLOCK_DASHBOARD_URL`. That
  setting is only read from the config file, as a session could write a
  `.env` that sets it. If a fresh address says locked, someone used its
  code first: run `claude-airlock --dashboard --new-key`.
- **Who can reach it.** Its port is open on 127.0.0.1 only, so nothing on
  your network gets to it, and with `tailscale serve` only the devices of
  your tailnet do. Being on the tailnet is not enough: a device sees
  a locked page until you sign it in with an address of `--dashboard`. It
  then stays signed in for 30 days, and `--new-key` signs every device out
  at once.
- **Where the cookie goes.** Browsers send a cookie to a host whatever
  the port, so anything else answering on 127.0.0.1 gets it too: a
  development server of your project, or whatever takes the dashboard's
  port once it stops. Close the dashboard's tabs when no session runs,
  and make a new key if something you do not trust answered there.
- **Typing into a session**, when you turn it on, takes a second key.
  Only a browser signed in at the HTTPS address gets it, never one on
  127.0.0.1, as other servers on your machine could read it there.
  Whoever has it can do what you can in a session's terminal: prompt
  Claude, run commands in the sandbox, allow a host. They cannot run
  anything on the host. Anything else served under the same tailnet name
  gets the key too, whatever its port, so do not serve what you do not
  trust there. `--new-key` replaces both keys.
- **Starting a session**, when you turn it on, takes that second key too.
  Whoever has it can then open any project a session already ran in. The
  browser only says which project: `--dashboard` on the host looks it up
  in its own records and starts the session after the launcher's usual
  checks. It starts nothing from a checkout a session could have written,
  since that code runs on your host, and stops at 16 sessions in tmux.
- **What it reads.** The launcher's records, Claude Code's transcripts,
  the launcher's configuration and the egress proxy's log, all
  read-only. With `CLAUDE_AIRLOCK_DASHBOARD_CODE=1` also your projects,
  read-only, their files of secrets hidden as they are from a session.
  Nothing a session keeps secret, such as the SSH agent or the sandbox's
  login.
- **How it runs.** As you, with no capabilities, on a filesystem it
  cannot write, with limits on its memory and processes. It sees
  Docker only through a proxy that lets it list containers and nothing
  else. A conversation
  too large to read in full says `NOT ALL READ`. A capture too large to
  read says `NOT READ`, and the session's network is then missing from
  the dashboard. `claude-airlock --trace` reads larger captures.
- **A running session's network** shows once the session is over, as
  its capture stays with the session until then. Its programs and
  health show live, and so do a filtered session's requests through the
  egress proxy. `claude-airlock --trace --follow` shows the network
  live.
