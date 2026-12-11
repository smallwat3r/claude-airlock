# The dashboard

Every session of the machine, of every project, in a browser. The
sessions that run show what Claude does as it does it, with the memory,
CPU and processes of their sandbox. The sessions that are over show each
conversation as `--trace` tells it: its events, network, tools, files
and health. And every place the sessions reached, with the sessions
that reached each.

![The overview: two sessions running, with their uptime, memory, CPU,
processes, calls, failures, cost and network, the sessions that ended,
one of them cut short, and the log of what the running sessions
do](img/dashboard-overview.png)

It reads what the launcher already records, and acts on nothing: it
starts, stops and changes no session.

## Opening it

```
claude-airlock --dashboard           # prints the address to open, Ctrl-C lets go of it
claude-airlock --dashboard --url     # prints it alone and ends, while a session runs
claude-airlock --dashboard --new-key # a new key first, browsers that held the old one are locked out
```

`--dashboard` prints an address such as
`http://127.0.0.1:29480/?code=...`. Open it within a minute: its code
lets one browser in, once, and the browser then keeps the dashboard's
key as a cookie. A bookmark of `http://127.0.0.1:29480` opens it again,
for 30 days. A page left open past that says it is locked, and goes
back to where it was once an address `--dashboard` printed is opened in
another tab.

`--dashboard --url` prints the address alone on the output, for a
script, and ends: `xdg-open "$(claude-airlock --dashboard --url)"`, or
`open` on macOS. It refuses when no session runs to hold the dashboard
up, which would then be removed as it ends.

`--dashboard --new-key` makes the key anew and starts the dashboard
again with it: every browser that held the key is locked out until it
opens a new address.

- **When it runs.** A session starts it once it has lasted ten seconds,
  in a container of its own, and the last one to end removes it, unless
  `--dashboard` holds it up, until Ctrl-C, a kill or a closed terminal.
  `CLAUDE_AIRLOCK_DASHBOARD=0` keeps the sessions from starting it, and
  leaves it to `--dashboard`: one that nothing holds is still removed by
  the next session that ends.
- **Its image** is built from your checkout the first time, which takes a
  minute or so: in the background of a session, whose start is not held
  up, and in the foreground with `--dashboard`. It is built again once
  the checkout changes, and the dashboard is started again from it,
  which cuts the pages that are open: after any edit of the launcher,
  and in turns where two checkouts are used on one machine. The image
  built before the current one is kept. What went wrong at a session's
  start, in docker's words, is in
  `~/.local/state/claude-airlock/dashboard/log`.
- **Where.** On the host's loopback alone, at `http://127.0.0.1:29480`,
  or the next port that is free up to 29499: ports IANA has not
  assigned, below those Linux and macOS give outgoing connections.
- **From another machine**, forward the port over SSH and open the
  address `--dashboard` printed:

  ```
  ssh -L 29480:127.0.0.1:29480 you@host
  ```

## The pages

Each page has an address of its own, its filter and the tab chosen on a
conversation included, so a link or a bookmark opens it again as it
was. The line at the bottom says whether the page is live, whether
Docker and the egress proxy answer, how many sessions run, and which
state directory the dashboard reads. A tab out of sight lets go of its
stream and takes it up again when shown: a note under the log says from
when to when it followed nothing.

### The overview

The sessions that run, with their uptime, memory, CPU, processes, tool
calls, failed calls, cost, network (open or filtered, and the doors
opened, such as the SSH agent) and the latest thing they did. Under
them, the sessions that ended, latest first, and a log of every event
of the running sessions as it comes, which `/` filters and `pause`
holds still, coloured and marked as the events of a conversation are
(see [A project, and a conversation](#a-project-and-a-conversation)).
The log starts when the dashboard picks a session up, as
it opens or as the session starts, so the notes under it say what it
leaves out: of a session already running, all but its last 10 events
(see [Following a session](trace.md#following-a-session)), and what
was read late or could not be read. The figures at the top count the
last 24 hours, but for the sessions running and what went wrong in
them, which are those of now.

A session that ended without its launcher, killed, is marked cut short.

### A session

![A running session: the command that follows it in a terminal, the
session, how its filtered sandbox was started and its memory, processes
and CPU now side by side, the log of what it does as it comes, with the
request for a page of the Vite docs it made through the egress proxy,
its health as the dashboard followed it, with the peaks of a build and
of end-to-end tests, where each of its records is on the host, and the
start of its conversation, whose net tab has the two places it asked
the proxy for](img/dashboard-session.png)

One sandbox, from its start to its end: how it was started (runtime,
image, limits, network, what was recorded, the doors opened), its
memory, processes and CPU, live while it runs, with the log of what it
does as it comes, and its conversation, as on the page of a
conversation. At the top, the `--trace` command
that shows it in a terminal, to copy.

Its records say what the session left on the host and where: its
capture, its record of processes, the bodies of its requests to the
model and the egress proxy's log, the lines the launcher's records hold
of it, then of each conversation it wrote (the first 10) the transcript,
the launcher's copy and the view. Each has its path, to copy, its size,
when it was last written and whether it is there, and if not why: not
recorded, not made yet while the session runs, let go of with its age
(`CLAUDE_AIRLOCK_KEEP_DAYS`), or kept from the dashboard, whose
container covers the directories it is not given. A record opens on a
click with its path whole. A link is said as a link, never followed. A
name a session chose is shown as text, on one line, a line break in it
as `\n`, and cut at 1,024 characters: one shown other than it is has no
button to copy it.

`sessions` lists them all, the latest first, a hundred at a time and
more as the list is scrolled. Its filter and its sort are of all of
them, not of those shown: `reached:pypi.org` lists the sessions that
reached a host.

### A project, and a conversation

`projects` lists every directory a session ran in, and the page of one
its sessions and conversations, with their branch, calls, failures and
cost, 25 of each at a time and more on a click, and its network. Of a
project the latest 2,000 conversations are listed, in the order
`--trace list` has them, and the page says how many more there are. A
conversation whose transcript is not named as Claude Code names one is
listed without a page, marked `--trace alone`.

A conversation shows its figures (prompts, calls, tokens, cost, events,
how long it took), what `--trace` flagged in it, and its tabs, each
saying what it holds: the events that went wrong, the
destinations and the connections that failed, the tools called most,
the files written outside the project, the peak of memory. Here its
events, filtered with `what:bash,net`: each command, then the
connections it made, with the process behind each.

![A conversation's commands and their connections: a package install
reaching pypi.org and files.pythonhosted.org, each connection under the
process that made it, then a test run that fails, in red, with the
three connections to a database it was refused](img/dashboard-conversation.png)

- **events**, as `--trace` lists them, the oldest or the newest first as
  you last chose, each opening whole on a click. An event of more than
  200 lines opens with its first 200 and says how many more it has,
  which `--trace --verbose` shows. The search looks through every line
  of an event, as far as its first 819,200 characters. The buttons
  above choose the chat alone, the tool calls, the network, the
  processes, the health, the doors or what went wrong. Each event says
  what it is in the colour of its kind, the colour of the mark on the
  button that chooses it, so the buttons are the legend, and its row is
  tinted faintly in that colour: among a page of commands run, a
  connection or a reply shows before a word of it is read. A tool call
  is of the tools whatever the session named its tool, and what the
  launcher noted, such as how the sandbox started, is of none and has
  no tint. An event that went wrong takes the stronger tint of its
  gravity in place of its kind's, with its bar (see below), and the row
  under the cursor the cursor's colour alone. The log of the overview
  and of a session colours its lines the same way.
  `delta`, or `d`, adds the time since the event before each, of those
  shown: in milliseconds below a second, in seconds to a tenth below a
  minute, then in minutes and seconds. One of 10 seconds or more, a
  wait or a stall, is brighter than the others. The first event has
  none, and newest first the last one shown has none until the next
  page is read. The choice is kept for the pages opened after, as the
  order is.
  `f`, or the follow button of a row, shows what goes with its event:
  the tool call, the programs started while it ran and every program
  those started, however long after, and the connections they made,
  with all that is told of each. The filter says it as `link:` and the
  call's or the connection's value, so a word more narrows it, and the
  row keeps the focus. A program started while several calls ran is of
  each, and followed to the one started last.
- **net**, where the session connected: each destination with its port,
  protocol, connections and bytes sent and received, in red those the
  egress filter denied and those refused or never answered, hosts not
  seen in earlier sessions marked new, and its DNS lookups. Over time
  is what it carried there across the conversation, from its first
  event to its last, in 24 buckets of the same length, each a block as
  high as its bytes, by when each connection began: a bucket where a
  connection was made is never drawn empty. Its title says how long a
  bucket is and the most carried in one.
- **tools**, the tool calls by tool, the programs run, files of secrets
  opened, what listened, and each use of the SSH agent or the Docker
  socket.
- **commands**, each program the sandbox started, with its command line,
  the directory it started in, the program that started it, and where
  it and the programs it started connected, with the bytes sent. Of git
  and `gh`, what calls for a look is flagged: what sends something out
  (a push, a new remote, a write on GitHub), what rewrites history or
  throws work away (a force push, `reset --hard`, `clean -f`, `branch
  -D`), and what changes what is trusted (hooks skipped, a credential
  helper, another author). The buttons above choose the commands of git
  and `gh`, or those flagged. The filter takes one kind of flag too
  (`is:out`, `is:rewrite`, `is:trust`), `is:reached` for those that
  connected, and a minus for the opposite (`-is:git`). What a command
  line says is what was asked for: a program named git can be anything,
  and an alias is not followed. The flags column says how many a
  command has, and a click on its row opens it on its whole command
  line, each flag with why, and every place it reached.
  The outcome is how the tool call it ran under ended, `ok`, `failed`,
  or `exit 2` where the call's result says the code, and took how long
  that call took. A command started while no call ran, by a hook or by
  claude itself, ran under none, and says so. Open, a command shows the
  call's output, read from the call's event as the events show it: it
  is the call's, shared by every program the call ran, and the row says
  how many. The outcome is a link to the call in the events, which `f`
  follows from the row. A call whose result has not come is `running`.
- **files**, the files written, by their whole paths, those outside the
  project apart, and the pages fetched, by host.
- **health**, the readings of the memory, CPU and processes of the
  sandbox over the conversation's own time, as charts or as a table:
  from when the launcher first copied its transcript to when it last
  did, 30 seconds each side, and up to now while its session runs. A
  session that went on for hours after it has none of those hours here.
  The processes ended for want of memory are of every session's whole
  stay, as its network, the programs it ran and its doors are: a command
  the conversation left running may be what was ended.
- **record**, the sessions it was written in, where it is kept on the
  host, as on the page of a session: its transcript and those of its
  subagents, the launcher's copies of them and its view, the first 100
  of each with how many more, then the header of the trace as `--trace`
  writes it.

What went wrong has a bar at the left of its row and a tint under it,
in the colour of its gravity, in the events, net, commands and files of
a conversation and on `network`: red for an event that went wrong, a
connection the egress filter denied, refused or never answered, and a
command that rewrites history or throws work away, orange for a place
flagged and a command that changes what is trusted, amber for a command
that sends something out and a file written outside the project. Each
says it in words too, and every text on a tint, of a kind or of
gravity, reads at 4.5:1 or more in both themes.

A conversation that a running session still writes to reads its trace
again on `refresh`, or every 15 seconds once that is ticked: its calls,
the files it wrote and the pages it fetched as they come, and the
programs and commands it runs, as the sandbox's watcher says them or
gVisor tells them (see [What ran](trace.md#what-ran)). Its health tab
draws the sandbox as the dashboard follows it, and the net tab of a
filtered session its requests through the egress proxy. Its other
connections show once the session is over, see
[what it reaches](#the-key-and-what-it-reaches). Reading it again, and
its figures, works through what the session wrote since alone: the
dashboard keeps what it made of the rest of each conversation it reads,
within 512 MB in all, for a minute after it last read it, and a
conversation of 72 MB is read again in under a second, where reading it
whole takes over two.

A long conversation of a session that is over opens at once: each
session that starts the dashboard makes the view of every conversation
of its project whose transcripts hold 5 MB or more and that has none, in
the background and at the lowest priority, the latest first, then once
it is over those it wrote. The dashboard reads a shorter one as it is
opened, which takes a fraction of a second, as it reads one that no
session made a view of yet and one a running session writes to. A view
is made again once any transcript it was made of changes, its own, its
subagents' or the launcher's copies of them, and once the code that
makes it does: the dashboard gives a view only while those transcripts
hold what they held as it was made. One of a session that still ran as
it was made is made again once its transcripts change or the session is
over. One made by a Python whose Unicode is newer than 17.0 is not
given, and the dashboard reads its conversation as it is opened. What
went wrong as views were
made is in `~/.local/state/claude-airlock/views`, in the log of the
project.

### The network

`network` lists every place the sessions of the machine reached, as
their captures saw, and of a filtered session as the egress proxy's log
has it, by where each request asked to go: its host, port and protocol,
how many sessions reached it and of which projects, its connections,
those refused or never answered, those the egress filter denied, the
bytes sent and received, when over time, and when it was last reached.
Over time runs from when the first of the places listed was reached to
when the last was, in 24 buckets of the same length, each a block as
high as the bytes of the sessions that first reached the place in it: a
bucket where a connection was made is never drawn empty, and one where
none was is a blank on the line. Its title says how long a bucket is
and the most carried in one, in connections where no byte was. On a
narrow screen it shows as a row opens. Its count of sessions
leads to them, as `reached:` on the list of sessions. The page of a
project has its own, under `network`.

A session's capture is read once it is over, in the background, and
kept: the page says how many are still being read, and fills in as they
are. It is read within 384 MB, 2 kB for each packet, about 196,000 of
them: the page says how many captures were too large to read, and what
they saw is not in the list. It sums up the latest 2,000 sessions.

## Searching

Ctrl-K searches every project, session and conversation, and the
dashboard's commands, such as switching the theme. `/` filters the page
you are on, or searches where it has nothing to filter.

A query takes words, each of which must be found, and keys with their
values:

| Where | Keys | Example |
| --- | --- | --- |
| Ctrl-K | `is`, `project`, `status` | `is:conv project:api redis` |
| The sessions, and a project's | `status`, `net`, `project`, `reached` | `status:running reached:pypi.org` |
| The network | `project`, `port`, `proto`, `is` | `project:api port:5432 is:failed` |
| The log, of the overview or a session | `project`, `who`, `what`, `is` | `project:api what:bash` |
| The events | `who`, `what`, `is`, `link` | `who:claude what:bash,read -is:call is:wrong` |

- A comma between values for any of them: `what:bash,read`.
- A minus before a key for its opposite: `-is:call`.
- Quotes keep words together, `"rate limit"`, and a value with its
  commas: `what:"a,b"`.
- `status` takes `running`, `ended` or `cut`, `net` takes `open` or
  `filtered`, `is` takes `call` and `wrong` in the events, `failed`,
  `denied`, `flagged` or `inbound` in the network, and in Ctrl-K
  `project`, `session`, `conversation` or `command`.
- `project`, `reached` and `proto` take a part of the name: `proto:https`
  is `tcp/https`.
- `link` takes what ties events, as `f` puts it: a call, `c` and twelve
  hexadecimal digits, or a connection, `n` and its number,
  `link:n2`. A value that is neither takes nothing.

## Keys

| Keys | |
| --- | --- |
| Ctrl-K | search every project, session and conversation |
| `/` | filter this page, or search |
| `j` or ↓, `k` or ↑ | next row, previous row: the arrows scroll a page that has none |
| Enter | open the row |
| `o` | show all the row holds, under it, as its chevron does, or less again |
| Esc | leave the filter |
| `g o`, `g s`, `g p`, `g n` | go to the overview, the sessions, the projects, the network |
| `d` | say the time since the event before each, or not, as `delta` does |
| `f` | follow the row to what goes with it: of an event, its call, what ran under it and their connections, of a command, its call in the events |
| `t` | switch the theme: the system's, light or dark |
| `?` | list the keys |

## The key, and what it reaches

- **Outside the sessions.** The dashboard runs beside the sessions,
  never in one: in a container of its own, on two networks of its own,
  one its port is published from, on the host's loopback alone, and an
  internal one with no way out, to the proxy it lists the containers
  through. No session is on either. Its key is in the launcher's state
  directory, which no session mounts, so a session that reaches its
  port, as one on Docker Desktop reaches the host's loopback, is refused
  like any other request without it. What a session wrote is put in the
  page as text, never as markup, and the page runs no script but the
  dashboard's own: a transcript cannot run anything in your browser.
- **The key** is made once and kept in
  `~/.local/state/claude-airlock/dashboard/token`, which only you can
  read. It is never in an address: the one `--dashboard` prints holds a
  code the dashboard takes once, within a minute, for a cookie that no
  other site's page sends and no script reads. A request without the
  key is refused, and so is one made to a name other than the
  loopback's, as a site that has its name lead to 127.0.0.1 makes them.
  If the page says locked right after you opened a new address, someone
  took its code first: `claude-airlock --dashboard --new-key` makes a
  new key.
- **Where the cookie goes.** A browser keeps a cookie for a host
  whatever the port: it sends the dashboard's to anything else that
  answers on 127.0.0.1, a service your project publishes there, a web
  app a session has you preview, and whatever listens on the
  dashboard's port once the last session ended, which a tab left open
  asks every few seconds. Close its tabs when no session runs, and make
  a new key once something you do not trust answered there.
- **What it reads.** The launcher's records, Claude Code's transcripts
  and the launcher's config directory, read-only, each only where the
  rule for a session's mounts allows it: one that leads through a link
  a session could have left is left out, and the log says so. None of
  what a session holds secret: the sockets of the SSH agent, of tmux and
  of gVisor's record, the sandbox's login, the requests to the model
  before the launcher takes them, what the sessions remember, what is
  typed and copied in line mode, and the checks of what a session left
  behind. Once a filtered session has run, the egress proxy's log too,
  read-only, in the proxy's group, which the log is readable to.
- **How it runs.** As you, with no capability, on a filesystem it cannot
  write, within bounds of memory and processes, and it leaves no core
  file. It reads a conversation within 768 MB of what it holds and a
  minute, its figures within the same, and the launcher makes the view
  of one within 768 MB and five minutes, within 2 GB of memory on Linux
  (macOS holds a process to none): past that the header of its trace
  says NOT ALL READ, and its figures say they were cut. The captures of
  the sessions that ran with it are read after its transcripts, within
  what those left, 2 kB for each packet, a capture at a time. One past
  that is NOT READ, as the header says on the record tab: what the
  session did on the network then is not in the events, the net tab or
  the places the commands reached. `claude-airlock --trace` reads
  captures within its own 4 GB. It asks Docker which sessions run
  through a proxy of its own, which lets it list the containers and
  nothing else.
- **The network of a session that runs** shows once the session is
  over: its capture stays in the session's sidecar until the launcher
  copies it out as it ends, and reading it before that takes
  `docker exec`, which the dashboard is not given. What runs in the
  session and its health show as they come: its watcher says them to a
  file of the launcher's as it notes them, and under gVisor the launcher
  writes what gVisor tells on the host. What a filtered session asks of
  the egress proxy shows as it happens, read from the proxy's log: in
  the log of its page, and in the net tab of its conversation, counted
  by where it asked to go. Its memory, CPU and processes show as the
  dashboard follows them, on the page of the session and on the health
  tab of its conversation, and `--trace --follow` shows its network as
  it happens.

## The API

What the pages show is JSON under `/api/v1`, with the same key, sent as
a bearer token:

```
TOKEN=$(cat ~/.local/state/claude-airlock/dashboard/token)
curl -sH "Authorization: Bearer $TOKEN" http://127.0.0.1:29480/api/v1/overview |
  jq '.runs[] | select(.status == "running") | .project.name'
```

| Route | What it gives |
| --- | --- |
| `GET /api/v1/meta` | the version of the API and of the dashboard, and when it started |
| `GET /api/v1/overview` | the host, the totals, the sessions and the projects |
| `GET /api/v1/runs[?slug=&status=&net=&project=&reached=&q=...]` | the sessions a query takes, the latest first |
| `GET /api/v1/runs/RUN` | one session, its conversations and its records |
| `GET /api/v1/projects` | every project |
| `GET /api/v1/projects/SLUG` | one project, and what its conversations come to |
| `GET /api/v1/projects/SLUG/conversations[?q=...]` | its conversations a query takes, the latest first |
| `GET /api/v1/network[?slug=&project=&port=&protocol=&is=&q=...]` | the places the sessions reached |
| `GET /api/v1/index` | what Ctrl-K searches, in brief |
| `GET /api/v1/projects/SLUG/conversations/ID` | a conversation's trace: its header, figures, what its events come to, its records and the sessions it was written in |
| `GET .../ID/events[?who=&what=&not_who=&not_what=&call=&wrong=&link=&q=&order=&offset=&limit=]` | its events, those chosen, a page at a time, each with the value `link` follows it by (`follow`) |
| `GET .../ID/events/N[?made=]` | one event, whole: with `made`, as its list said it, a 409 once the trace was read again |
| `GET .../ID/commands[?is=&not_is=&q=&sort=&order=&offset=&limit=]` | the programs it started, those of git and `gh` (`is=git`), flagged (`is=flagged`, or `out`, `rewrite`, `trust`) or that connected (`is=reached`), a page at a time, each with the call it ran under and the place of its event |
| `GET /api/v1/stream` | server-sent events of what the running sessions do |

Every route reads, none changes anything. A value says what `--trace`
says. Times are seconds since the epoch, lengths of time seconds, and
sizes bytes.

A list is given a page at a time: `offset` and `limit`, 100 at a time
and 500 at the most, of the events 200 and 1,000, `sort` by a column's
name, and `order` of `asc` or `desc`. Its answer says how many the query
took (`total`), how many there are (`all`) and where the page starts
(`offset`). Each key of a query takes a list, `status=running,ended`,
and its opposite is `not_KEY`: `not_status=ended`. A parameter a route
does not take, a `sort` its list has not or a value past its bounds is
refused with a 400, a name a key does not know (`status=nothing`) takes
nothing. Of a project the latest 2,000 conversations are listed, and
`left_out` says how many are not: each is still opened by its id. A
conversation says whether it `opens`, which one whose transcript is not
named as an id does not. While a conversation is read, its routes answer
503 with `reading` and `Retry-After`.

A conversation's trace gives the 200 largest of each list of what it
comes to, such as the tools it called, the programs it ran or the files
it wrote, and under `counted` how many there are (`all`) and what their
counts come to (`count`).
