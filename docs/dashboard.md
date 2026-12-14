# The dashboard

Every session on the machine, for every project, in your browser.
Running sessions show what Claude does as it does it, with the memory,
CPU and processes of their sandbox. Finished sessions show each
conversation as `--trace` tells it: its events, network, tools, files
and health. A network page lists every host the sessions reached, and
which sessions reached each.

![The overview: four running sessions with their uptime, memory, CPU,
processes, calls, failures, subagents, cost and network, the sessions
that ended over the last days, one of them cut short, and a live log of
what the running sessions do, their failures in
red](img/dashboard-overview.png)

It only reads what the launcher already records. It never starts, stops
or changes a session.

## Opening it

```
claude-airlock --dashboard           # print the address to open, Ctrl-C to let it go
claude-airlock --dashboard --url     # print the address alone, while a session runs
claude-airlock --dashboard --new-key # a new key, locking out browsers that had the old one
```

`--dashboard` prints an address such as
`http://airlock.localhost:29480/?code=...`. Open it within a minute: the
code lets one browser in, once, and the browser then keeps the
dashboard's key as a cookie for 30 days, so a bookmark of
`http://airlock.localhost:29480` works. A page left open longer than that says it is locked, and
recovers once you open a fresh address from `--dashboard` in another
tab.

`--dashboard --url` prints only the address and exits, for scripts:
`xdg-open "$(claude-airlock --dashboard --url)"`, or `open` on macOS. It
needs a running session to keep the dashboard up, unless
`CLAUDE_AIRLOCK_DASHBOARD` is `always`.

`--dashboard --new-key` makes a new key and restarts the dashboard with
it, locking out every browser that held the old one.

- **When it runs.** A session starts it, in a container of its own,
  once the session has lasted ten seconds. The last session to end
  removes it, unless a `--dashboard` command holds it open, until you
  stop that command or close its terminal. `CLAUDE_AIRLOCK_DASHBOARD`
  changes this:
  - `1`, the default, runs it from the first session to the last.
  - `always` starts it with the first session and leaves it up after
    the last, and after `--dashboard` ends. A session or a
    `--dashboard` run with `1` or `0` removes it as it ends, when
    nothing else holds it open.
  - `0` stops sessions from starting it, though the next session to
    end still removes one that nothing holds open.
- **Its image** is built from your checkout the first time, which takes
  a minute or so: in the background of a session, or in the foreground
  with `--dashboard`. It is rebuilt when the checkout changes, which
  restarts the dashboard and cuts off the pages that are open. Errors
  at its start are in `~/.local/state/claude-airlock/dashboard/log`.
- **Where.** On the host's loopback only, at
  `http://airlock.localhost:29480`, or the next free port up to 29499.
  Any other name ending in `.localhost` works too, as do `localhost` and
  `127.0.0.1`, but the browser keeps the key for the name you opened.
  Chrome, Edge and Firefox find these names by themselves. If yours says
  it cannot find the server, add `127.0.0.1 airlock.localhost` to
  `/etc/hosts`.
- **From another machine**, forward the port over SSH and open the
  address `--dashboard` printed:

  ```
  ssh -L 29480:127.0.0.1:29480 you@host
  ```

### Without a port

To open the dashboard at `http://airlock.localhost`, put a web server on
port 80 in front of it. With [Caddy](https://caddyserver.com) on Linux:

1. Install Caddy from your distribution's packages.
2. Put this in `/etc/caddy/Caddyfile`, in place of the example site it
   comes with:

   ```
   http://airlock.localhost {
       bind 127.0.0.1
       reverse_proxy 127.0.0.1:29480
   }
   ```

3. Start it, now and at every boot, with `sudo systemctl enable --now
   caddy`. If it was already running, `sudo systemctl reload caddy`
   picks up the change instead.
4. Log in once at the address `--dashboard` prints. The browser then
   sends the key to `http://airlock.localhost` too.

If 29480 is taken when the dashboard starts, it moves to the next free
port, and the Caddyfile has to follow.

## The pages

Every page has an address of its own, its filter and the chosen tab
included, so a link or a bookmark opens it again as it was. The bar at
the bottom says whether the page is live, whether Docker and the egress
proxy answer, how many sessions run, and which state directory the
dashboard reads. A tab in the background stops following, and when
shown again it picks the log up from then, with a note of the gap it
missed.

Whatever the page, a few things a running session does pop up in a
corner as they happen: a request the egress proxy denied, a secrets
file opened, and a session almost out of memory or processes. Each links
to its session, and a denial has a button that copies its host, for the
allowlist. At most three show in ten seconds, then a note says how
many more came, and the same one shows again only after a minute.
`alerts on` in the bottom bar, or `a`, mutes them, and the choice is
kept.

### The overview

The running sessions, with their uptime, memory, CPU, processes, tool
calls, failed calls, subagents, cost, network (open or filtered, and the
doors opened) and the latest thing they did. Below them, the sessions that
ended, latest first. A session that ended without its launcher, killed,
is marked cut short.

Then a live log of every event of the running sessions, coloured as in
a conversation, which `/` filters and `pause` holds still. It starts
when the dashboard picks a session up, so for a session already running
it shows only its last 10 events, and a note says so. The figures at
the top cover the last 24 hours, except the running sessions and their
problems, which are as of now.

### A session

![A running session: how its filtered sandbox was started, its memory,
processes and CPU now and over time, and its conversation's figures,
its tabs and the overview they open on, with the two builds that failed
and why, over the timeline with a lane for each of its four
subagents](img/dashboard-session.png)

One sandbox, from start to end: how it was started (runtime, image,
limits, network, what was recorded, doors opened, and how many plugins
and MCP servers it had, with a button that lists them), its memory,
processes and CPU, live while it runs, and its conversation, whose
events follow the session as it runs. Until Claude Code writes the
conversation, a live log of what the session does stands in for it,
filtered with `-what:health` as the health samples are drawn just below
it. Clear the filter to see them.

What the session left on the host is in its conversation's **record**
tab. A session with no conversation to show has its own **record**
instead, folded to one line until you open it.

`sessions` lists them all, latest first, 50 to a page, with the pages
under the list. A link or a reload opens the page you were on.
A row of a session or of a conversation opens on more of it, with links
to each box and tab of its conversation's page, and to what went wrong
where calls failed.
Its filter and sort cover every session, not only those on the page:
`reached:pypi.org` lists the sessions that reached a host.

### A project, and a conversation

`projects` lists every directory a session ran in. A project's page
lists its sessions and conversations, with their branch, calls,
failures, subagents and cost, and its network. It lists the latest 2,000
conversations, and says how many more there are. Under them, what its
conversations did, summed as `--trace stats` sums them: the tool calls
by tool, the files written, those outside the project first, the files
read outside it, and the pages fetched, by host. Of each conversation,
its 40 most of each list count.

A conversation shows its figures (prompts, calls, tokens, cost, events,
duration), each a link to what makes it up (the calls that failed, the
events that went wrong, its turns), then its tabs in a bar, each with
its count and a line on what it holds, in three groups: what happened (overview, events, commands),
what Claude was told and what it touched (context, files, net, access),
and its sandbox (health, record). The page opens on the overview: what
went wrong and where its time went, one box above another, the
timeline, the turns, the agents when it used subagents, and the tools. A click on a box's title
folds it, and the page remembers that for the next conversation. Long
lists show their first 5 rows, with a button for the rest, 50 to a
page with the pages under them, as every list of more than 50 is. A click in
the overview that shows events, such as a call on the timeline or a
turn, opens the events tab with the filter that finds them, in place.

On a wide screen the tabs and a tab's contents are a box as high as the
window: with the pointer over the contents they scroll on their own,
each tab keeping its place, and over the tabs, or past the top of the
contents, the page scrolls. The
events' filter stays at the top as they scroll, so what it shows is
always in view. On a
narrow screen the tabs wrap onto more lines and the page scrolls. The
keys `1` to `9`, each shown on its tab, open the tabs in order, from
anywhere on the page, and
`Ctrl-K` offers the tabs and the overview's boxes alike. While a long
conversation is read, which takes a few seconds, the page already shows
its title, figures, tools and files, and the tabs to come. Here, the
events filtered with `what:bash,net`: each command, then the
connections it made, each as it opened and as it closed, with the
process behind it.

![A conversation's commands and their connections, under a button for
each of its eight subagents: a call to an issue tracker's MCP server, a
subagent's git log, a page fetched, a package install reaching pypi.org
and files.pythonhosted.org, each connection on an open line and a close
line under the process that made it, then a test run that fails, in
red, with the three connections to a database it was
refused](img/dashboard-conversation.png)

The overview's boxes:

- **went wrong**: only when something did, first. At its top what
  `--trace` flagged, such as reads that look like planted instructions,
  each with how many and a link to those events. Then one row for each
  failed call, refused or denied connection, failed hook, error of the
  API and anything else flagged, with what it was and the line that
  says what went wrong: the last line of the output that names an
  error, past the exit code and the count of tests that passed. Those
  alike are one row, with how many times: three refused connections to
  the same database, or the retries of an overloaded API. A click shows
  the latest among the events around it, the link at its end what is
  tied to it.
- **timeline**: where the time went, as a chart. Time runs left to
  right: each turn is a band from your prompt to what Claude did last,
  the model's steps are ticks over the model that took them, named
  where it starts and marked where another took over, and each tool
  call is a bar for as long as it ran. Claude's calls get a lane per tool, the slowest tools
  first, and each subagent gets a lane of its own. Under them are the
  connections and the sandbox's memory and CPU, so a spike sits under
  what caused it. Failed calls and refused connections are red, calls
  still running are dashed. A pause of over a minute, such as Claude
  waiting for your next prompt, is folded to a narrow grey gap that
  says how long it was where there is room. Drag across the chart, or click a turn, to zoom
  in, then a link shows the events of the turns in view, and `zoom out`
  or `Escape` shows it all again. Pointing at a bar
  says what it was, and a click shows it in the events. With the chart
  focused, the arrow keys step from one turn, call or connection to the
  next, and `Enter` does what a click does.

  ![The timeline of a conversation of six turns, the pauses between them
  folded: under the turns and the model's steps, a lane for each tool
  with Agent calls running for minutes, failed Bash runs in red, a lane
  for each of eight subagents, some side by side, the connections with
  the refused ones in red, and the sandbox's memory and CPU rising under
  the test runs](img/dashboard-timeline.png)

- **turns**: one row for each of your prompts, from it to the next. How
  long Claude worked on it, and a bar of where that time went: the
  model's thinking and writing, then its tool calls (calls that ran side
  by side count once). Also its calls and failures, its tokens out, its
  cost, the largest its context got and how long the next prompt was
  waited for. Claude Code says what a session cost, not what each step
  did, so a turn's cost is its share, by the tokens its steps used at
  the API's prices for each kind.
  A row opens on Claude's last answer in the turn, its first lines and
  its last, where it most often says what it left undone, the time each
  tool took, its slowest calls with why they were made, what
  its steps used, the files it changed and the hosts its calls reached.
  A click shows its events, as a `turn:` term.
  Above the turns, a chart of the context: how much each of Claude's
  steps read, which is the whole conversation so far, and how much of
  that came from the cache. Lines mark where each turn started, where
  the conversation was compacted, where the cache was missed, where the
  permission mode or the model was switched and where the API failed,
  and pointing at a step says which of those came just before it.
- **agents**: only when the conversation used subagents, one row for
  each: its number, its type, what it was asked to do, when it started,
  how long it ran, its calls, how many failed and its tokens out. A row
  opens on the call that started it, what it answered and what its
  steps used, and a click shows everything it did in the
  events.
- **tools**: the time each tool's calls took: how many there were, how
  many failed, their total, the average and the longest, each row
  showing that tool's calls in the events. Beside it, the three slowest
  calls of the conversation, with why they were made and a button for
  the rest.

The other tabs:

- **events**: the trace's events, oldest or newest first, each opening
  in full on a click (its first 200 lines, `--trace --verbose` has the
  rest). The buttons above pick the chat, the tool calls, the network,
  the processes, the health, the doors, or what went wrong. Each event
  is coloured by its kind, matching the mark on its button, so the
  buttons double as the legend.
  - `delta`, or `d`, adds the time since the previous event. Gaps of 10
    seconds or more are brighter.
  - Tool calls carry the same numbers as in the chat (`7`), and a
    subagent's lines its own (`a1`, its calls `a1.3`), in a colour for
    each subagent. The call that started a subagent says which one.
    Click a number to show everything that goes with it, and again to
    show all the events.
  - A connection's lines are tagged with what they are: `open`, then
    `close` or `left open`, and `upload` or `answer` for what went to
    the model and came back over it. They share its number (`n2`, and
    `n2.3` for an upload and its answer).
  - When the conversation used subagents, a button for each sits above
    the events, with its type and how many calls it made. It shows
    everything that subagent did. Past 6, `+N more` shows the rest.
  - `f`, or a row's follow button, narrows the list to what goes with
    an event: its tool call, the programs started while it ran and
    everything they started, and their connections. On a subagent's
    row, or the call that started it, it shows everything that subagent
    did. The filter shows it as a `link:` term, so more words narrow it
    further. `f` again shows all the events. A row tied to nothing
    else, such as a file read that ran no program, has no follow button.
  - `c`, or a row's "in context" button in a filtered list, shows that
    event among the 50 before and the 50 after it, all of them, marked
    and in the middle of the view: what led to a failure and what came
    of it. The filter shows it as a `near:` term.
  - After `f` or `c`, the browser's Back returns to the list as it was.
  - `]` and `[` move to the next and the previous row that went wrong.
- **commands**: every program the sandbox started, with its command
  line, directory, parent, and where it connected. Above them, how many
  times each program ran: click one to list its commands alone, which
  puts `program:NAME` in the filter, and again to list all of them. For a git or `gh`
  command, the `git` column says what it does (`push`, `pr create`) and
  marks those that reach a remote, which `is:remote` lists. Git and `gh`
  commands worth a look are flagged: those that send something out (a
  push, a new remote, a write on GitHub), rewrite history or throw work
  away (a force push, `reset --hard`, `clean -f`, `branch -D`), or
  change what is trusted (skipped hooks, a credential helper, another
  author). Filter on them with `is:out`, `is:rewrite`, `is:trust` or
  `is:reached`, and use a minus for the opposite (`-is:git`). This goes
  by the command line, so a program named `git` could be anything, and
  aliases are not followed. Each command shows why Claude ran its tool
  call, in its own words, how that call ended (`ok`, `failed`, `exit 2`,
  `running`), how long it took and the call's output, with a link to the
  call in the events. The words you type also look through the why.
  The `ran` column says how long the program itself ran, and under
  gVisor, in red, how it ended when that was not `exit 0`. `failed`, or
  `is:failed`, lists the commands that went wrong: those that did not
  end with `exit 0` and, where how a program ended is not known, those
  whose call failed.
- **context**: what Claude was told and how it was set. The files of
  instructions Claude Code read (each `CLAUDE.md`, its rules, its
  memory), and the texts it put before the model, such as an MCP
  server's instructions or what a hook added, each with its size and
  the signs of planted instructions found in it. Then the hooks that
  ran, with their command and how their runs ended, the switches of
  permission mode and model, the errors of the API, the skills listed
  and what Claude wrote to its memory, what it published and whether it
  could be driven from claude.ai. Where planted instructions were read,
  a red box comes first, by where they were read. Each box links to its
  events.
- **files**: the files changed, one row each with how many calls
  changed it, the lines they added and removed, how many failed and
  when it was last changed, files outside the project marked. A row
  opens on its calls, each with its time, its turn and why it was made
  when Claude said, and the diff of an edit or what a write put in the
  file. Below, the files written outside the project, the files Claude
  read and the searches it made with Grep and Glob, those outside the
  project first and marked, and the pages fetched, by host. In the
  events too, the lines a diff adds and removes are in green and red.
- **net**: where the session connected. Each destination with its port,
  protocol, connections and bytes each way, in red those denied,
  refused or unanswered, and hosts no earlier session reached marked
  new. Also its DNS lookups, and a small chart of its traffic over the
  conversation. When the egress proxy denied requests, a box lists the
  hosts it would let through once allowed, with a button that copies
  them one per line, for those you trust to go in
  `docker/allowed-domains.txt` of your checkout before
  `claude-airlock --net-reload`. Requests to another port or to an
  address are counted apart: the allowlist cannot let them through.
- **access**: what the sandbox reached past its work, a row for each
  thing looked for, saying what it means: the files of secrets its
  processes opened and the calls of Claude's file tools on them, each
  use of the SSH agent or the Docker socket and those refused, where it
  listened, a line for each address with its ports and those past its
  loopback marked, and the calls that acted outside the sandbox. A row
  that found something says it in the colour of its gravity, with a link
  to its events.
- **health**: memory, CPU and processes over the conversation's own
  span, as charts or a table. Once the sandbox had to wait for memory,
  a fourth chart says for how much of the time it did, which shows a
  sandbox short of memory before anything is killed. Processes killed
  for want of memory cover the session's whole run, as a command the
  conversation left running may be what was killed.
- **record**: the sessions the conversation was written in, the
  commands that show its trace in a terminal (with `--follow` while it
  runs) and give it whole as JSON Lines, and all it left on the host:
  its transcripts, the launcher's copies and the view, then for each
  session it was written in, the latest first, its capture, its process
  record, its requests to the model, the egress proxy's log and the
  launcher's lines of it. Each comes with its path, size, last write
  and, when it is missing, why: not recorded, not written yet, expired
  (`CLAUDE_AIRLOCK_KEEP_DAYS`), or out of the dashboard's reach. Names a
  session chose are shown as plain text, on one line. Each list shows
  its first 3 lines, and `+N more` shows the rest. Then the trace's
  header.

What went wrong has a bar at the left of its row and a tint, in the
colour of its severity. Red for a failed event, a connection denied,
refused or unanswered, or a command that rewrites history or throws work
away. Orange for what was flagged and stopped nothing, such as a call
that read what looks like planted instructions, a flagged connection,
or a command that changes what is trusted. Amber for a command that
sends something out, or a file written outside the project.

The page of a conversation that a running session still writes to
follows it: its calls, files written, pages fetched and programs run
show a second or two after the session writes them, and the events stay
at their newest end while you are there. Untick `follow` to hold the
page still, `refresh` reads it once more. Its health tab follows the
sandbox live, and for a filtered session the net tab shows its requests
through the egress proxy. Its other connections show once the session is
over, see [The key, and what it reaches](#the-key-and-what-it-reaches).

Long conversations open at once: a session that starts the dashboard
has the launcher prepare, in the background and at low priority, a
view of each conversation of its project whose transcripts hold 5 MB or
more. A view is only used while its transcripts are unchanged, and is
made again after they change. Shorter conversations are read as they
are opened, in a fraction of a second. Problems making views are logged
under `~/.local/state/claude-airlock/views`, and a view that could not
be made is not tried again until its transcripts change.

### The network

`network` lists every place the machine's sessions reached, as their
captures saw it, and for a filtered session as the egress proxy's log
has it: host, port and protocol, how many sessions reached it and from
which projects, connections, failures and denials, bytes each way, a
chart of traffic over time, and when it was last reached. Its count of
sessions links to them. A project's page has its own network list.

A session's capture is read once the session is over, in the background,
and the page fills in as captures are read, a row of cells beside its
note showing how many are done. The latest 2,000 sessions are covered.
A capture too large to read within the dashboard's bounds (about 98,000
packets) is left out, and the page counts those.

## Searching

Ctrl-K searches every project, session and conversation, and the
dashboard's own commands, such as switching the theme, or on a
conversation, opening one of its tabs. `/` filters the
page you are on, or searches where there is nothing to filter.

A query takes words, all of which must match, and keys with values:

| Where | Keys | Example |
| --- | --- | --- |
| Ctrl-K | `is`, `project`, `status` | `is:conv project:api redis` |
| The sessions, and a project's | `status`, `net`, `project`, `reached`, `since` | `status:running since:2h` |
| The network | `project`, `port`, `proto`, `is` | `project:api port:5432 is:failed` |
| The log, of the overview or a session | `project`, `who`, `what`, `is` | `project:api what:bash` |
| The events | `who`, `what`, `is`, `link`, `turn`, `near` | `who:claude what:bash,read -is:call is:wrong` |

- Commas separate several values: `what:bash,read`.
- A minus before a key gives the opposite: `-is:call`.
- Quotes keep words together, `"rate limit"`, and a value with commas:
  `what:"a,b"`.
- The buttons above a list, such as a subagent's over the events, write
  their keys into the filter and show pressed while it holds them. Click
  a pressed one again to take its keys out, the words typed stay.
- `since` takes a span back from now (`30m`, `2h`, `3d`, `1w`), `today`
  or a day (`2026-12-01`), and keeps the sessions that ran since then.
  `-since:3d` keeps those that did not.
- `status` takes `running`, `ended` or `cut`, and `net` takes `open` or
  `filtered`. `is` takes `call`, `wrong`, `planted`, `secret`, `outside`,
  `removed` and `put-in` in the events, `failed`, `denied`, `flagged` or
  `inbound` in the network, and `project`, `session`, `conversation` or
  `command` in Ctrl-K.
- In the events, `is:planted` finds what read as written to instruct
  the session, `is:secret` the calls on a file of secrets, `is:outside`
  the calls that acted outside the sandbox, and `is:removed` and
  `is:put-in` what was taken out of the transcript or put in after it
  was copied. These are the events the conversation's flags count,
  whatever their words say. The counts link there.
- `project`, `reached` and `proto` match part of a name: `proto:https`
  finds `tcp/https`.
- `link` takes what `f` puts there: a call by its number (`link:7`,
  `link:a1.3`), a subagent (`link:a1`) or a connection (`link:n2`).
- `turn` takes the number of a turn, `turn:3`, or a range of them, both
  ends included: `turn:1-4,7`.
- `near` takes what `c` puts there, the place of an event in the
  conversation: `near:120`.

## Keys

| Keys | |
| --- | --- |
| Ctrl-K | search every project, session and conversation |
| `/` | filter this page, or search |
| `j` or ↓, `k` or ↑ | next row, previous row. On a page without rows, the arrows scroll |
| `]`, `[` | next row that went wrong, previous one |
| `n`, `p` | next page of the list, previous one |
| Enter | open the row |
| `o` | show everything the row holds, under it, or less again |
| Esc | leave the filter |
| `g o`, `g s`, `g p`, `g n` | go to the overview, the sessions, the projects, the network |
| `1` to `9` | open a conversation's tabs, in order, the overview first |
| `d` | show or hide the time since the previous event |
| ← and →, Enter, Esc | on the timeline: step from one turn, call or connection to the next, zoom in on it or show it in the events, zoom out again |
| `f` | follow the row: from an event, to its call, what ran under it and their connections, or back to all the events, from a command, to its call in the events |
| `c` | in a filtered list of events, show the row among the events around it |
| `t` | switch the theme: the system's, light or dark |
| `a` | mute the alerts of the running sessions, or show them again |
| `?` | list the keys |

## The key, and what it reaches

- **Kept apart from the sessions.** The dashboard runs in a container of
  its own, on two networks of its own: one its port is published from,
  on the host's loopback only, and an internal one with no way out,
  leading to the proxy it lists containers through. No session is on
  either. Its key is in the launcher's state directory, which no session
  mounts, so a session that reaches its port (as one on Docker Desktop
  can reach the host's loopback) is refused like any other request
  without the key. What sessions wrote is put in the page as text,
  never as markup, and the page runs no script but its own: a
  transcript cannot run anything in your browser.
- **The key** is made once and kept in
  `~/.local/state/claude-airlock/dashboard/token`, which only you can
  read. It never appears in an address. The one `--dashboard` prints
  holds a one-time code, valid for a minute, exchanged for a cookie that
  no other site's page sends and no script reads. A request without the
  key is refused, and so is a request to any name other than the
  loopback's, which stops a site from reaching the dashboard by pointing
  its own name at 127.0.0.1. If a page says locked right after you
  opened a fresh address, someone used its code first: make a new key
  with `claude-airlock --dashboard --new-key`.
- **Where the cookie goes.** Browsers send a cookie to a host whatever
  the port, so the dashboard's also goes to anything else that answers
  on 127.0.0.1: a service your project publishes there, an app a
  session has you preview, and whatever listens on the dashboard's port
  after the last session ended, which an open tab keeps asking every few
  seconds. Close its tabs when no session runs, and make a new key if
  something you do not trust answered there.
- **What it reads.** The launcher's records, Claude Code's transcripts
  and the launcher's config directory, read-only, and under the same
  rules on links as a session's mounts. Once a filtered session has run,
  the egress proxy's log too. Nothing a session holds secret: not the
  sockets of the SSH agent, tmux or gVisor, the sandbox's login, the
  requests to the model before the launcher takes them, what the
  sessions remember, what is typed and copied in line mode, or the
  checks of what a session left behind.
- **How it runs.** As you, with no capabilities, on a filesystem it
  cannot write, with memory, process and open file limits, and no core
  dumps. It
  reads a conversation within 768 MB and a minute, of which its
  transcripts take 576 MB at most: past that, the trace's header says
  `NOT ALL READ` and the figures say they were cut short. A session's
  captures are read after its transcripts, within what is left. A
  capture past that is `NOT READ`, and what the session did on the
  network is then missing from the events, the net tab and the
  commands. `claude-airlock --trace` reads captures within
  its own, larger bound. The dashboard lists Docker's containers
  through a proxy that allows nothing else.
- **A running session's network** shows once the session is over: its
  capture stays in the session's sidecar until then, and reading it
  there would need `docker exec`, which the dashboard is not given. What
  runs in the session and its health show live, and so do a filtered
  session's requests through the egress proxy. `--trace --follow` shows
  a running session's network live.

## The API

What the pages show is JSON under `/api/v1`, with the same key sent as
a bearer token:

```
TOKEN=$(cat ~/.local/state/claude-airlock/dashboard/token)
curl -sH "Authorization: Bearer $TOKEN" http://127.0.0.1:29480/api/v1/overview |
  jq '.runs[] | select(.status == "running") | .project.name'
```

| Route | What it gives |
| --- | --- |
| `GET /api/v1/meta` | the versions of the API and the dashboard, and when it started |
| `GET /api/v1/overview` | the host, the totals, the sessions and the projects |
| `GET /api/v1/runs[?slug=&status=&net=&project=&reached=&since=&q=...]` | the sessions a query matches, latest first. `since` and `not_since` take seconds since the epoch |
| `GET /api/v1/runs/RUN` | one session and its conversations |
| `GET /api/v1/runs/RUN/records` | where what was recorded of a session is on the host |
| `GET /api/v1/projects` | every project |
| `GET /api/v1/projects/SLUG` | one project, and its conversations' totals |
| `GET /api/v1/projects/SLUG/stats` | what its conversations did, summed: tools, files written, files read outside it, pages fetched |
| `GET /api/v1/projects/SLUG/conversations[?q=...]` | its conversations a query matches, latest first |
| `GET /api/v1/network[?slug=&project=&port=&protocol=&is=&q=...]` | the places the sessions reached |
| `GET /api/v1/index` | what Ctrl-K searches, in brief |
| `GET /api/v1/projects/SLUG/conversations/ID` | a conversation's trace: its header, figures, totals, what it was told, its project and the sessions it was written in |
| `GET .../ID/records` | all it left on the host: its transcripts, the launcher's copies and its view, then what was recorded of each session it was written in |
| `GET .../ID/brief` | what is known of it before its trace is read: its title, figures, the tools it called most and the files it wrote and read. Never waits for the trace |
| `GET .../ID/events[?who=&what=&not_who=&not_what=&call=&wrong=&link=&turn=&near=&flag=&not_flag=&q=&order=&offset=&limit=]` | its events, a page at a time, each with the value `link` follows it by (`follow`), and `alone` where its own link ties it to no other event. `flag` takes `planted`, `secret`, `outside`, `removed` or `put-in`, `not_flag` the same for the events without them |
| `GET .../ID/events/N[?made=]` | one event, in full. With `made`, a 409 once the trace was read again |
| `GET .../ID/troubles` | what went wrong, those alike once with how many times: what each was, the line that says what went wrong, whether it was flagged and no more, and the place and link of the latest |
| `GET .../ID/turns` | its turns, each from a prompt to the next: where its time went, its slowest calls, what it used, changed and reached, and the first lines and the last of what Claude answered last. Also its context over them: what each step read, its compactions and the misses of the cache |
| `GET .../ID/timeline` | when each call ran and for how long, Claude's own and each subagent's, its steps and the model of each, the runs of each model, the connections it opened, its prompts, compactions and errors of the API, and the span of each turn. The first 4,000 calls and steps are drawn, all counted |
| `GET .../ID/changes` | the files it changed, each with the calls that changed it and the lines they added and removed. What each changed is in its event |
| `GET .../ID/commands[?is=&not_is=&program=&not_program=&q=&sort=&order=&offset=&limit=]` | the programs it started, a page at a time, each with the call it ran under. `is` takes `git`, `remote`, `flagged`, `out`, `rewrite`, `trust`, `reached` or `failed`, `program` the name of a program |
| `GET /api/v1/stream` | server-sent events of what the running sessions do |

- Every route only reads. Values mean what `--trace` means by them.
  Times are seconds since the epoch, durations are seconds, and sizes
  are bytes.
- Lists come a page at a time: `offset` and `limit` (100 by default and
  500 at most, 200 and 1,000 for events), `sort` by a column's name, and
  `order` as `asc` or `desc`. The answer says how many matched
  (`total`), how many there are (`all`) and where the page starts
  (`offset`).
- Each key of a query takes a list, `status=running,ended`, and its
  opposite is `not_KEY`: `not_status=ended`. An unknown parameter or
  sort, or a value out of bounds, is a 400. So are more than 50 values
  of `link`, `turn`, `near`, `flag` or `not_flag` once split on commas,
  a range of turns counting as one. A value a key does not know
  (`status=nothing`) matches nothing.
- A project lists its latest 2,000 conversations, and `left_out` says
  how many it does not. Each can still be opened by its id. Each
  conversation has an `opens` field, false when the dashboard cannot
  open its page.
- While a conversation is being read, its routes answer 503 with
  `reading` and `Retry-After`.
- A conversation's trace gives the 200 largest entries of each total,
  such as the tools called, the programs run or the files written, and
  under `counted` how many there are (`all`) and what their counts add
  up to (`count`). Each list of what it was told, under `told`, holds the latest
  100.
