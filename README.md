# claude-airlock

![The dashboard's overview: four running sessions with their memory,
CPU, processes, calls, failures, subagents, cost and network, the
sessions that ended, and a live log of what the running sessions
do](docs/img/dashboard-overview.png)

> [!NOTE]
> claude-airlock is under active development: settings and behaviour can
> change, sometimes in breaking ways. It is developed mostly on Linux.
> macOS works but gets less use.

Run [Claude Code](https://claude.com/claude-code) in a locked-down Docker
container that can only see your project, and keep a record of
everything it does there.

Claude Code is at its most useful when it can run commands without
asking each time. claude-airlock lets it do that with the container as
the safety net. Every connection, DNS lookup and process is recorded
from outside the container, where the session cannot tamper with it,
and Claude Code's transcript is copied as it is written, so you can
always check afterwards what really happened.

It works from any shell, and from any editor that can launch a custom
`claude` program.

![The launcher on the host starts the session container next to two
recording sidecars, on a Docker network of its own, and reads their
records and the transcript as the session runs. The egress proxy, the
Docker socket proxy, the SSH agent and gVisor are opt-in. The dashboard
runs in a separate container, reads the records read-only and is only
reachable from the host. Also opt-in: a remote device reaches it through
your own HTTPS proxy, and it can type into sessions, start them and show
your projects' code](docs/img/architecture.excalidraw.png)

## What you get

- **Isolation.** Only the project is mounted. The root filesystem is
  read-only, all capabilities are dropped, and each session has its own
  network. `.env` files read as empty, and Claude's own configuration is
  read-only. On Linux a session can also run under
  [gVisor](docs/sandbox.md#gvisor), on a kernel of its own.
- **A record of everything.** Connections, DNS lookups and processes are
  recorded from outside the container. Tool calls come from Claude
  Code's transcript, which the launcher copies as it is written, so any
  later edit to it is caught. `claude-airlock --trace` shows it all.
- **A dashboard.** Every session on the machine in your browser, live
  or after the fact: what Claude ran and why, every connection, every
  file it changed, and how close its sandbox came to its limits.
- **A check at the end.** When a session ends, the launcher warns you if
  it changed a file that can run code on your machine, such as a git
  hook or a Makefile.
- **Line mode.** A simpler interface for Claude Code that shows what
  each command actually did, network traffic included.
- **Opt-in doors.** A domain allowlist, your SSH agent and the Docker
  socket, each closed until you open it.

Documentation:

- [The sandbox](docs/sandbox.md): what is mounted, hidden and hardened,
  the check when a session ends, and the opt-in doors
- [Line mode](docs/line-mode.md): the default interface
- [The dashboard](docs/dashboard.md): every session in a browser
- [Reviewing a session](docs/trace.md): `--trace` and the records behind
  it
- [The image](docs/image.md): its features, and adding your own

## Requirements

- Docker (on Linux, or Docker Desktop on macOS)
- Python 3.13 or later for the launcher, standard library only

## Install

```
git clone https://github.com/smallwat3r/claude-airlock.git ~/.local/share/claude-airlock
export PATH="$PATH:$HOME/.local/share/claude-airlock/bin"
```

Or symlink the launcher into a directory already on your `PATH`. It
finds the rest of the checkout through the link:

```
ln -s ~/.local/share/claude-airlock/bin/claude-airlock ~/.local/bin/claude-airlock
```

Never start a session in this clone or in a directory above it. The
launcher runs on your host, so a session that can write it could change
what runs there. To work on claude-airlock itself, use a second clone.

To update, pull, then restart `claude-airlock --dashboard` if you keep it
running:

```
git -C ~/.local/share/claude-airlock pull
```

## Usage

```
cd ~/code/my-project
claude-airlock                                   # builds the image on first use
claude-airlock -p "summarise this" < notes.txt   # non-interactive, no TTY needed
```

Any argument the launcher does not know is passed on to `claude`.

- **Permissions.** The container is the sandbox, so `claude` runs with
  `--dangerously-skip-permissions` and uses tools without asking (see
  [Known limits](#known-limits)). `CLAUDE_AIRLOCK_ASK=1` makes it ask,
  `CLAUDE_AIRLOCK_ASK=rm` only before a dangerous `rm`, and a
  `--permission-mode` or `--permission-prompt-tool` you pass is
  respected.
- **Model.** Sessions start on Opus at high effort. Change that with
  `CLAUDE_AIRLOCK_MODEL` and `CLAUDE_AIRLOCK_EFFORT`, or pass `--model`
  or `--effort`.
- **When it ends**, the launcher sums up anything worth a look and
  [checks what the session left behind](docs/sandbox.md#the-check-when-a-session-ends).
  Ctrl-C skips the summary, never the check.

The launcher's own options (`claude-airlock --help` lists them all):

```
# What a session gets
claude-airlock --add-dir ~/code/api            # mount a second project read-write
claude-airlock --add-dir-ro ~/code/lib         # mount reference code read-only
claude-airlock --worktree feature-x            # a second session on its own git worktree
claude-airlock --shell                         # bash in the same sandbox, to look around
claude-airlock --unlisted -p "commit this"     # keep it off /resume and --continue

# The image
claude-airlock --rebuild                       # rebuild from scratch, then exit
claude-airlock --prune                         # delete every sandbox image but the current one
claude-airlock --dockerfile                    # print the generated Dockerfile

# The egress filter
claude-airlock --net-log                       # domains the filter refused
claude-airlock --net-reload                    # restart it after editing the allowlist

# What sessions did
claude-airlock --trace                         # the latest session here
claude-airlock --trace list                    # this project's sessions, latest first
claude-airlock --trace 3fa9 --verbose          # one session, in full
claude-airlock --trace --failed                # only what went wrong
claude-airlock --trace --follow                # live, as the sessions run
claude-airlock --trace stats --since 7d        # this week's sessions, summed up
claude-airlock --trace --json | jq 'select(.what == "net")'
claude-airlock --dashboard                     # every session on the machine, in a browser

# Remote access, see "Reaching a session from elsewhere"
CLAUDE_AIRLOCK_TMUX=1 claude-airlock           # run the session in tmux
claude-airlock --attach                        # attach from another terminal
claude-airlock --detach                        # start one in tmux and leave it there
claude-airlock --remote-control                # drive it from claude.ai or the Claude app too
```

### Login

A session uses the login of `claude` on the host. When either side
renews it, the other picks up the new one. On macOS the login lives in
the Keychain, and the launcher reads and writes it there.

So log in with `claude` on the host. Line mode has no `/login`, but the
native UI does:

```
CLAUDE_AIRLOCK_LINE_MODE=0 claude-airlock   # then /login
```

## Line mode

![Line mode demo](docs/img/line-mode-demo.gif)

Sessions run in line mode by default: Claude Code with a simpler
interface. You type at a prompt, and above it the session's actions
appear as they happen:

- each command with the connections it made and the process behind
  each, recorded from outside the sandbox, and the files it changed
- refused connections, failed commands, writes outside the project and
  possible prompt injection, in bold red
- the tokens of each step, and the time, cost and network use of each
  turn
- Claude's progress notes, and the latest of its thinking while it
  thinks

It only ever adds lines and never redraws them, so it works the same in
a terminal, an Emacs shell buffer or a file. `/show 7` shows a call in
full, `/copy` copies a reply, `/btw` asks a side question, `/bg` and
`/stop` deal with what is running, and `/rewind` puts files back. `CLAUDE_AIRLOCK_LINE_MODE=0` brings back the native UI.
See [docs/line-mode.md](docs/line-mode.md).

## The dashboard

Every session on the machine, for every project, in one browser tab.
Watch Claude work as it happens, or go back over anything a session
did, down to a single command or connection. It shows what the launcher
recorded from outside the sandbox, so you see what really happened, not
only what Claude said it did.

![The timeline of a conversation of six turns, the pauses between them
folded: under the turns and the model's steps, a lane for each tool
with Agent calls running for minutes, failed Bash runs in red, a lane
for each of eight subagents, the connections with the refused ones in
red, and the sandbox's memory and CPU rising under the test
runs](docs/img/dashboard-timeline.png)

- **Live.** The running sessions with their memory, CPU, processes,
  calls, failures, subagents, cost and network, and a log of what they
  all do. An alert pops up when the egress proxy denies a request, a
  secrets file is opened or a sandbox nearly runs out of memory.
- **Where the time went.** Each conversation on a timeline: your
  prompts, the model's steps, every tool call and subagent, the
  connections, and the sandbox's memory and CPU underneath, so a spike
  sits under what caused it.
- **What went wrong.** Failed calls, refused connections and risky git
  commands, such as a force push or a skipped hook, listed first, each
  linked to what led to it.
- **Every command.** The programs the sandbox ran as a tree over time,
  each under the one that started it, with its command line, why Claude
  ran it, how it ended and where it connected.
- **Every change.** Each file a session changed as one diff, for the
  whole session or one turn, with the call that made each change and
  why, and a map of them sized by the lines changed. Comment on lines
  to ask a session about them.
- **Every connection.** Each host reached, with its traffic each way
  and what was refused or denied, and a diagram of which projects
  reached which hosts.
- **Health.** Memory, CPU and processes over time, in amber and red as
  they near their limits, with the commands that were running at each
  moment.
- **What Claude was told.** The instruction files it read, the hooks
  that ran and anything that looks like planted instructions.

![The tree of a conversation's 147 programs over an hour: Claude Code
at the top, under it each shell and what it started, make, uv and
Python, each as long as it ran, eight test workers side by side, the
runs that failed in red, and the quiet stretches
folded](docs/img/dashboard-commands.png)

![What a conversation changed: a map of its 14 files, each as large as
the lines changed in it, and under it the files as a tree beside the
diff of each, every change under the turn and the call that made
it](docs/img/dashboard-files.png)

![Which projects reached which hosts: bands from four projects to the
hosts they connected to, as thick as their connections, most of them to
the model's API, and the refused connections in
red](docs/img/dashboard-network.png)

Start it, or find its address:

```
claude-airlock --dashboard           # print the address to open, Ctrl-C to let it go
claude-airlock --dashboard --url     # print the address alone, while a session runs
claude-airlock --dashboard --new-key # a new key, locking out browsers that had the old one
```

- **When it runs.** A session starts it once the session has lasted ten
  seconds, and the last session to end removes it, unless `--dashboard`
  is holding it open. `CLAUDE_AIRLOCK_DASHBOARD=always` leaves it up
  after the last session, `0` keeps sessions from starting it.
- **Where.** On the host's loopback only, at
  `http://airlock.localhost:29480` or the next free port. The address
  `--dashboard` prints lets one browser in, once, within a minute. Your
  tablet can reach it [over Tailscale](docs/dashboard.md#from-a-tablet-or-another-machine),
  and [prompt a running session](docs/dashboard.md#prompting-a-session-from-the-dashboard)
  or [start one](docs/dashboard.md#starting-a-session-from-the-dashboard)
  from there if you turn that on.
- **Kept apart from the sessions.** It runs in its own container, on
  networks no session is on, and its key is stored where no session can
  read it. It only reads unless you turn on typing into sessions or
  starting them, and shows what they wrote as text, so a transcript
  cannot run anything in your browser.
- **Ctrl-K** searches everything, `/` filters the page and `?` lists the
  keys.

See [docs/dashboard.md](docs/dashboard.md) for the pages, searching and
the keys.

## Reviewing a session

`claude-airlock --trace` shows what the latest session in the project
did, in order: what it ran and why, what it wrote, and what it reached
on the network.

```
2026-01-02 10:02:41  claude   bash        [1] $ npm ci
2026-01-02 10:02:41  claude   bash        why: Install the dependencies
2026-01-02 10:02:41  claude   bash        result: ok, 8.2s, 14 lines out
2026-01-02 10:02:42  sandbox  net         [n1..n4] tcp/https registry.npmjs.org (104.16.3.35):443  opened  x4
```

Lines marked `claude` come from the transcript. Lines marked `sandbox`
were recorded from outside the container. `--trace --follow` shows the
same lines live, and `--trace stats` sums up every session of the
project. See [docs/trace.md](docs/trace.md).

## Reaching a session from elsewhere

With `CLAUDE_AIRLOCK_TMUX=1` each session runs in its own tmux on the
host, and `claude-airlock --attach` reaches it from another terminal,
such as your phone or laptop over SSH. The launcher opens no port: how
you reach the host is up to you. A tablet without SSH can use
[the dashboard](docs/dashboard.md#prompting-a-session-from-the-dashboard)
instead, or claude.ai and the Claude app with
[`claude-airlock --remote-control`](docs/line-mode.md#remote-control),
which goes through Anthropic. With [Tailscale](https://tailscale.com) on
the host and the device:

```
# On the host
tailscale up --ssh                   # or your own sshd, over the tailnet
CLAUDE_AIRLOCK_TMUX=1 claude-airlock

# From the device
ssh you@host                         # by its name on the tailnet
claude-airlock --attach              # this project's session, or the only one
claude-airlock --attach proj-2       # one of several, by the name --attach lists
claude-airlock --attach --list       # list them without attaching
```

- **Detach** with Ctrl-a then d, or close the terminal or the SSH
  connection: the session carries on. `/exit` or Ctrl-C twice end it as
  usual.
- **When the session ends**, its window stays until you press Enter, so
  you can read the summary and the check.
- **Without a terminal**, `claude-airlock --detach` starts the session in
  tmux and prints its name, for `--attach` to reach it later.
  `--detach=~/code/api` starts it in that project, from anywhere. It takes
  the same arguments as any session, and does not need
  `CLAUDE_AIRLOCK_TMUX=1`.
- **Several terminals** can attach at once. The window takes the size of
  the one used last.
- **tmux stays out of the way**: no status bar, and Esc reaches the
  session at once. Scrollback lives in tmux's history (50,000 lines):
  Ctrl-a then [ scrolls back, q leaves.
- **The prefix is Ctrl-a**, leaving Ctrl-b to the session. Ctrl-a twice
  sends one Ctrl-a through.
- **The tmux config** is `~/.config/claude-airlock/tmux.conf`, never your
  own `~/.tmux.conf`. tmux config can run commands on the host, so like
  [the config file](#the-config-file) it must stay out of every directory
  a session is given. It is read after the launcher's own settings, so
  it can change any of them:

  ```
  # ~/.config/claude-airlock/tmux.conf
  set -g mouse on      # the wheel scrolls back, a drag selects in tmux
  set -g prefix C-]
  bind C-] send-prefix
  ```

- **The socket** is in `~/.local/state/claude-airlock/tmux`, which only
  you can open and no session is given. Whoever can reach it can drive
  the session and run commands on the host.
- **Some runs skip tmux** and behave as without the setting: one-off
  commands (`-p`, `--version`, `mcp list`), `--shell` with arguments, a
  session without a terminal, or a terminal tmux cannot run in
  (`TERM=dumb`, as in `M-x shell`).

## Settings

All optional, set in the environment or in
[the config file](#the-config-file). Switches take `1` for on and `0`
for off. Any other value, such as `true`, stops the launcher, so a typo
never leaves a restriction off.

What a session gets:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_EXTRA_DIRS=a:b` | none | More directories to mount read-write, like repeated `--add-dir` |
| `CLAUDE_AIRLOCK_EXTRA_DIRS_RO=a:b` | none | More directories to mount read-only, like repeated `--add-dir-ro` |
| `CLAUDE_AIRLOCK_SHARED_DIR=~/scratch` | `~/claude-shared` if it exists | A scratch directory shared by every session, empty for none |
| `CLAUDE_AIRLOCK_SHADOW="*.pem:.npmrc"` | none | More file names to hide, on top of the `.env` family |
| `CLAUDE_AIRLOCK_PROTECT="~/kit:docs"` | none | Paths to make read-only wherever they are mounted |
| `CLAUDE_AIRLOCK_CASE_FOLDING` | `0` | `1` launches even when a file to hide or protect is on a case-insensitive volume (the macOS default), where a session could reach it under another case. See [known limits](docs/sandbox.md#known-limits) |
| `CLAUDE_AIRLOCK_RW_CONFIG` | `0` | `1` makes Claude's configuration in `~/.claude` writable (`settings.json`, `CLAUDE.md`, `hooks`...) |
| `CLAUDE_AIRLOCK_SHARED_HISTORY` | `0` | `1` lets a session see Claude Code's history for every project, not just its own |
| `CLAUDE_AIRLOCK_CACHE` | `1` | `~/.cache` persists per project. `0` makes it a tmpfs of at most 2g |
| `CLAUDE_AIRLOCK_PASS_ENV` | `ANTHROPIC_API_KEY`, `GH_TOKEN` | Variables of your environment to pass in when they are set, such as `GH_TOKEN:GITLAB_TOKEN`. A list replaces the default, empty passes none. Each one passed is listed as open when the session starts. Names of the sandbox and of Claude Code are refused, but for its logins. See [tokens per project](#the-config-file) |

The doors, all closed by default:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_NET_FILTER` | `0` | `1` only allows the domains in `docker/allowed-domains.txt`, over HTTP, HTTPS and git over SSH |
| `CLAUDE_AIRLOCK_NET_ASK` | `0` | `1` has line mode ask you about a host that is not on the list, instead of refusing it. See [allowing a host](docs/line-mode.md#allowing-a-host) |
| `CLAUDE_AIRLOCK_SSH_AGENT` | `0` | `1` forwards your SSH agent, so git over SSH and `ssh` work with your keys |
| `CLAUDE_AIRLOCK_CONNECTORS` | `0` | `1` loads your claude.ai connectors (Gmail, Google Drive...) |
| `CLAUDE_AIRLOCK_DOCKER_SOCKET` | `0` | `1` allows `docker ps` and `docker logs` against the host, `full` adds `inspect`, `stats` and `top` |

What is recorded:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_NET_LOG` | `1` | Records every connection and DNS lookup, and how much each carried. `0` turns it off |
| `CLAUDE_AIRLOCK_PROC_LOG` | `1` | Records the processes, which one made each connection, the secret files they open, and memory and CPU use. `0` turns it off |
| `CLAUDE_AIRLOCK_API_LOG` | `0` | `1` keeps every request Claude Code sends to the model, and each response. See [the requests to the model](docs/trace.md#the-requests-to-the-model) |
| `CLAUDE_AIRLOCK_KEEP_DAYS=90` | `30` | Days to keep a session's records, from 1 to 36500. See [what is kept](docs/trace.md#what-is-kept) |
| `CLAUDE_AIRLOCK_DASHBOARD` | `1` | When [the dashboard](#the-dashboard) runs: `1` from the first session to the last, `always` from the first session on, `0` only with `--dashboard` |
| `CLAUDE_AIRLOCK_DASHBOARD_URL` | none | The address other machines reach the dashboard at, such as `https://machine.tailnet.ts.net`. Only read from the [config file](#the-config-file). See [from a tablet or another machine](docs/dashboard.md#from-a-tablet-or-another-machine) |
| `CLAUDE_AIRLOCK_DASHBOARD_TERMINAL` | `0` | `1` lets you see and type into a session's terminal from the dashboard, at the address above. Needs `CLAUDE_AIRLOCK_TMUX=1` and a Linux host. Only read from the [config file](#the-config-file). See [prompting a session](docs/dashboard.md#prompting-a-session-from-the-dashboard) |
| `CLAUDE_AIRLOCK_DASHBOARD_START` | `0` | `1` lets you start sessions from the dashboard, while `claude-airlock --dashboard` runs on the host. Needs `CLAUDE_AIRLOCK_DASHBOARD_TERMINAL=1`. Only read from the [config file](#the-config-file). See [starting a session](docs/dashboard.md#starting-a-session-from-the-dashboard) |
| `CLAUDE_AIRLOCK_DASHBOARD_CODE` | `0` | `1` lets you browse the code of your projects in the dashboard, read-only and without the files of secrets. Only read from the [config file](#the-config-file). See [reading a project's code](docs/dashboard.md#reading-a-projects-code) |

How Claude Code runs:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_LINE_MODE` | `1` | Sessions run in [line mode](#line-mode). `0` gives Claude Code's native UI |
| `CLAUDE_AIRLOCK_ASK` | `0` | `1` makes Claude Code ask before it uses a tool, as it does outside the sandbox. `rm` makes it ask only before an `rm` it finds dangerous. See [how Claude Code is started](docs/sandbox.md#how-claude-code-is-started) |
| `CLAUDE_AIRLOCK_MODEL=fable` | `opus` | The starting model, as `--model` takes it. Empty leaves it to Claude Code |
| `CLAUDE_AIRLOCK_EFFORT=xhigh` | `high` | The starting effort, as `--effort` takes it. Empty leaves it to Claude Code |
| `CLAUDE_AIRLOCK_INJECTION_STOP` | `0` | `1` makes line mode stop a turn when something Claude read looks like prompt injection. See [stopping a turn](docs/line-mode.md#stopping-a-turn-for-what-it-read) |
| `CLAUDE_AIRLOCK_THINKING` | `live` | How line mode shows Claude's thinking: `live` shows its latest lines above the prompt, `1` prints all of it, `0` only its progress notes. `/thinking` switches later |
| `CLAUDE_AIRLOCK_TELEMETRY` | `0` | `1` lets Claude Code send usage events and crash reports |
| `CLAUDE_AIRLOCK_TMUX` | `0` | `1` runs each session in its own tmux, for `--attach`. See [Reaching a session from elsewhere](#reaching-a-session-from-elsewhere) |

The container and its image:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_FEATURES="go typst"` | `~/.config/claude-airlock/features.txt`, else every feature | Tools to build into the image, empty for none. See [the image](docs/image.md) |
| `CLAUDE_AIRLOCK_MEMORY=32g` | `16g` | Memory limit (`512m`, `1.5g`), `0` for none. Below about 10g, `/tmp` and the other tmpfs shrink to fit in half of it |
| `CLAUDE_AIRLOCK_PIDS=1024` | `512` | Process limit, `-1` for none |
| `CLAUDE_AIRLOCK_CPUS=4` | every CPU | CPU limit (`1.5` works too), `0` for none. A session at the limit slows down, nothing is killed |
| `CLAUDE_AIRLOCK_RUNTIME=runsc-hostnet` | Docker's default | Container runtime, as registered in Docker. See [gVisor](docs/sandbox.md#gvisor) |

### The config file

To change a default for every session, put the same variables in
`~/.config/claude-airlock/config`, one per line:

```
# ~/.config/claude-airlock/config
CLAUDE_AIRLOCK_MEMORY=8g
CLAUDE_AIRLOCK_NET_FILTER=1
CLAUDE_AIRLOCK_SHARED_DIR=/home/me/scratch
```

- **The environment wins**, so you can override the file for one
  session. An empty value counts as unset, unless the tables above say
  what empty means. The launch tells you when the environment loosens a
  restriction the file sets, names another runtime, keeps records for
  fewer days, or moves this file or the launcher's records away from your
  home (`XDG_CONFIG_HOME`, `XDG_STATE_HOME`).
- **Values are taken literally**: no quotes, no spaces around `=`, and
  comments on their own line. A leading `~` means your home directory.
- **Mistakes stop the launcher** rather than silently leave something
  unprotected: a quoted value, an unknown or repeated name, a limit
  Docker would misread (`CLAUDE_AIRLOCK_PIDS=lots`).
- **Only this file is read**, never one in the project.
- **Keep it out of every directory a session is given.** It can be a
  link into a dotfiles repository, but the launch stops once a session
  can write there, since that session could rewrite the next one's
  settings. The same goes for `features.txt` and your own features.
- **Tokens per project**: name them here in `CLAUDE_AIRLOCK_PASS_ENV`,
  and set the tokens themselves in each project, with direnv say. Only
  those set are passed, and the launch tells you when the environment
  names more than this file.
- `CLAUDE_AIRLOCK_EXTRA_DIRS` and `CLAUDE_AIRLOCK_EXTRA_DIRS_RO` belong
  to one project, so the file does not take them. For
  `CLAUDE_AIRLOCK_SHADOW` and `CLAUDE_AIRLOCK_PROTECT`, the file and the
  environment add up.

## Known limits

The sandbox limits what a session can reach. It does not make a project
it could write to safe to trust blindly afterwards. By default a
session uses tools without asking, even when something it read told it
to. A setting closes or narrows most of the gaps:

| By default | Setting |
| --- | --- |
| A session uses tools without asking you | `CLAUDE_AIRLOCK_ASK=1` asks first |
| In line mode, a mistaken `rm -rf` can delete the project, its git history and the other directories you mounted, without asking you | `CLAUDE_AIRLOCK_ASK=rm` asks before a removal Claude Code finds dangerous |
| Possible prompt injection is only flagged (see [What it read](docs/trace.md#what-it-read)) | `CLAUDE_AIRLOCK_INJECTION_STOP=1` stops the turn in line mode |
| The network is open: a session can reach what the host listens on, and the rest of your network | `CLAUDE_AIRLOCK_NET_FILTER=1` |
| GitHub and npm are on the allowlist, so a session could upload there with a token planted in something it read | Remove what you do not need from `docker/allowed-domains.txt`, or allow hosts one at a time with `CLAUDE_AIRLOCK_NET_ASK=1` |
| With your SSH agent or a token passed in (`GH_TOKEN` by default), a session can push or publish as you, and one with `CLAUDE_AIRLOCK_DOCKER_SOCKET=full` can read the tokens of every other session | Leave `CLAUDE_AIRLOCK_SSH_AGENT` off, and pass only tokens scoped to the project with `CLAUDE_AIRLOCK_PASS_ENV` |
| Any file in the project can change, including ones that later run code on the host | `CLAUDE_AIRLOCK_PROTECT` makes the paths you name read-only |
| Secrets in files outside the `.env` family are readable | `CLAUDE_AIRLOCK_SHADOW` hides more by name (`*.pem:.npmrc`) |

What no setting closes:

- **Your login is inside the sandbox.** A session can read it and use it
  elsewhere, or replace it. As renewals are copied back to the host, a
  session could log your host's `claude` out, or into another account.
- **Anthropic's API is always reachable**, and the filter controls where
  a session can send data, not what it sends.
- **The end-of-session check is not complete.** It warns about the files
  it knows by name, but does not read them for you. A script a Makefile
  calls, `node_modules` and build files it does not know are yours to
  review in the diff.
- **The injection check knows only a few patterns**, and the session has
  read the text either way. The native UI never stops a turn.
- **Secrets hard-coded in the project or in its git history** are
  readable.

Narrower limits, on plugins, MCP servers, other projects' history and
the egress filter, are in [docs/sandbox.md](docs/sandbox.md#known-limits).

## Development

```
make check          # everything CI runs: ruff, shellcheck, mypy, the dashboard's scripts and the tests
make quick          # what of it takes no tests, in under a minute
make hooks          # have git run make quick before each push
make test K=trace   # only the tests with "trace" in their name
make js             # the dashboard's scripts: tsc, prettier, their tests, the vendored Preact and xterm.js
make coverage       # the tests with coverage, report in htmlcov/index.html
make smoke          # end-to-end test against a real Docker daemon
make upgrade        # refresh the pins, then rebuild the image
```

The unit tests run the launcher against a fake `docker` that records
every call. `make` runs the tools through [uv](https://docs.astral.sh/uv/)
at the versions in `uv.lock`. Inside a sandbox it uses
`~/.cache/claude-airlock-venv`, as the project's `.venv` belongs to the
host. `make js` needs Node and npm, and after upgrading Preact or
xterm.js in `package.json`, `make vendor` copies them into the dashboard.

Run `make smoke` on the host after changing the launcher, the Dockerfile
parts or the sidecar configuration. CI runs it too, on Linux, and builds
the image for arm64 as well. `make coverage` also counts the launcher
processes the tests start. CI runs it in a job of its own that never
fails the build.
