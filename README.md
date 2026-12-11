# claude-airlock

![Line mode demo](docs/img/line-mode-demo.gif)

> [!NOTE]
> claude-airlock is still under development: settings and behaviour may
> change, sometimes in breaking ways. It is mostly developed on Linux,
> macOS should work but sees less use.

Run [Claude Code](https://claude.com/claude-code) in a hardened Docker
container that only has the current project mounted, and see everything
it does there. It works from any shell, and from editors that can launch
a custom `claude` program.

![The launcher on the host starts the session container with a capture
sidecar and a process sidecar, on a docker network of its own, and reads
their records and the transcript as the session runs. The egress proxy,
the Docker socket proxy, the SSH agent and gVisor are opt-in. The
dashboard runs in a container of its own, on networks no session is on,
reads the records read-only and answers your browser on the host's
loopback alone](docs/img/architecture.excalidraw.png)

What you get:

- **A contained session.** Only the project is mounted, as your user, on a
  read-only root filesystem with all capabilities dropped, on a network of
  its own. `.env` files read as empty, and Claude's own configuration is
  read-only. On Linux it can also run on [gVisor](docs/sandbox.md#gvisor),
  a kernel of its own.
- **A record of what it did.** Every connection, DNS lookup and process is
  recorded from outside the session, so the session cannot tamper with
  it. Tool calls come from the transcript, which the launcher copies as it
  is written, to flag any line changed or removed later. `--trace` shows
  it all.
- **A check when it ends.** The launcher warns when a session changed a
  file that runs commands on the host, such as a git hook or a Makefile.
- **Line mode.** Claude Code with a simpler UI that shows more than the
  native one, see [Line mode](#line-mode).
- **A dashboard.** Every session of the machine in a browser, those that
  run as they run, see [The dashboard](#the-dashboard).
- **Opt-in doors.** An egress filter, the SSH agent and the Docker socket,
  each off until you switch it on.

![The dashboard's overview: two sessions running, with their memory,
CPU, processes, calls, failures, cost and network, the sessions that
ended, one of them cut short, and the log of what the running sessions
do](docs/img/dashboard-overview.png)

Contents:

- [Requirements](#requirements)
- [Install](#install)
- [Usage](#usage)
  - [Login](#login)
  - [Settings](#settings)
  - [The config file](#the-config-file)
- [What the sandbox does](#what-the-sandbox-does)
- [Known limits](#known-limits)
- [Reviewing a session](#reviewing-a-session), with `--trace`
- [The dashboard](#the-dashboard), every session in a browser
- [Line mode](#line-mode), Claude Code without its native UI
- [The image](#the-image) and its features
- [Statusline](#statusline)
- [Editor integration](#editor-integration)
- [Reaching a session from elsewhere](#reaching-a-session-from-elsewhere),
  in tmux
- [Tests](#tests)

## Requirements

- Docker (Linux, or Docker Desktop on macOS)
- Python 3.13 or later for the launcher, standard library only

## Install

```
git clone https://github.com/smallwat3r/claude-airlock.git ~/code/claude-airlock
export PATH="$PATH:$HOME/code/claude-airlock/bin"
```

Or symlink the launcher into a directory already on your `PATH`. It
finds the rest of the checkout through the link:

```
ln -s ~/code/claude-airlock/bin/claude-airlock ~/.local/bin/claude-airlock
```

## Usage

```
cd ~/code/my-project
claude-airlock                       # builds the image on first use
claude-airlock -p "summarise this" < notes.txt   # piped, no TTY needed
```

Any other argument is passed on to `claude`.

- **Permissions.** The container is the sandbox, so `claude` runs with
  `--dangerously-skip-permissions` and uses tools without asking, see
  [Known limits](#known-limits). `CLAUDE_AIRLOCK_ASK=1` makes it ask, and
  your own `--permission-mode` is left alone.
- **Model.** Opus at high effort, unless `CLAUDE_AIRLOCK_MODEL` and
  `CLAUDE_AIRLOCK_EFFORT` say otherwise. Your own `--model` or `--effort`
  wins.
- **When it ends.** The launcher sums up what is worth a look and
  [checks what the session left behind](docs/sandbox.md#the-check-when-a-session-ends).
  Ctrl-C cuts the summary short, never the check.

The launcher's own options (`claude-airlock --help` lists them all, with
the settings):

```
# What a session gets
claude-airlock --add-dir ~/code/api  # mount a second project read-write
claude-airlock --add-dir-ro ~/code/lib   # mount reference code read-only
claude-airlock --worktree feature-x  # second session on its own git worktree
claude-airlock --shell               # bash in the same sandbox, to look around
claude-airlock --unlisted -p "commit this"    # kept off /resume, see "Editor integration"

# The image, see "The image"
claude-airlock --rebuild             # clean image rebuild, then exit
claude-airlock --prune               # delete all sandbox images but the current one
claude-airlock --dockerfile          # print the generated Dockerfile, then exit

# The egress filter, see docs/sandbox.md
claude-airlock --net-log             # domains the egress filter denied
claude-airlock --net-reload          # restart the egress filter

# What a session did, see "Reviewing a session"
claude-airlock --trace               # what the latest session here did
claude-airlock --trace list          # this project's sessions, latest first
claude-airlock --trace 3fa9 --verbose > trace.txt   # one session, in detail
claude-airlock --trace --failed      # just what went wrong
claude-airlock --trace --follow      # what the sessions here do, as they do it
claude-airlock --trace stats --since 7d   # this week's sessions here, summed up
claude-airlock --trace --json | jq 'select(.what == "net")'   # as JSON Lines
claude-airlock --dashboard           # every session of the machine, in a browser
claude-airlock --dashboard --url     # its address alone, while a session runs
claude-airlock --dashboard --new-key # a new key first, browsers that held the old one are locked out

# Claude Code's native UI instead of line mode, see "Line mode"
CLAUDE_AIRLOCK_LINE_MODE=0 claude-airlock  # or in the config file, for every session

# A session in tmux, see "Reaching a session from elsewhere"
CLAUDE_AIRLOCK_TMUX=1 claude-airlock # or in the config file, for every session
claude-airlock --attach              # from another terminal, over SSH say
```

### Login

A session uses the login of `claude` on the host. When either side renews
it, the other picks up the new one a moment later. On macOS the login is
in the Keychain, and the launcher reads and writes it there.

So log in with `claude` on the host. Or log in from a session with the
native UI, as [line mode](#line-mode) has no `/login`:

```
CLAUDE_AIRLOCK_LINE_MODE=0 claude-airlock   # then /login
```

### Settings

All optional, set in the environment or in [the config file](#the-config-file).
A switch takes `1` for on and `0` for off. Any other value, such as `true`,
stops the launcher, so a typo never leaves a restriction off.

What a session gets:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_EXTRA_DIRS=a:b` | none | Extra directories to mount, like repeated `--add-dir` |
| `CLAUDE_AIRLOCK_EXTRA_DIRS_RO=a:b` | none | The same read-only, like repeated `--add-dir-ro` |
| `CLAUDE_AIRLOCK_SHARED_DIR=~/scratch` | `~/claude-shared` if it exists | Scratch directory shared between sessions, empty for none |
| `CLAUDE_AIRLOCK_SHADOW="*.pem:.npmrc"` | none | More file names to hide, on top of the `.env` family |
| `CLAUDE_AIRLOCK_PROTECT="~/kit:docs"` | none | Paths that are read-only wherever they are mounted |
| `CLAUDE_AIRLOCK_CASE_FOLDING` | `0` | `1` launches even where a file to hide or protect is on a volume that folds case (macOS's default), though the session can reach it under another case of its name. `0` refuses the launch, see [docs/sandbox.md](docs/sandbox.md#known-limits) |
| `CLAUDE_AIRLOCK_RW_CONFIG` | `0` | `1` makes the protected parts of `~/.claude` (`settings.json`, `CLAUDE.md`, `hooks`...) writable |
| `CLAUDE_AIRLOCK_SHARED_HISTORY` | `0` | `1` lets a session see Claude Code's history of every project, not only its own |
| `CLAUDE_AIRLOCK_CACHE` | `1` | `~/.cache` persists per project. `0` makes it a tmpfs of at most 2g |
| `ANTHROPIC_API_KEY`, `GH_TOKEN` | unset | Passed through when set, and named among what is open when the session started (see [How the sandbox was started](docs/trace.md#how-the-sandbox-was-started)). `GH_TOKEN` is how `gh` logs in |

The doors, all closed by default:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_NET_FILTER` | `0` | `1` allows only the domains in `docker/allowed-domains.txt`, over HTTP, HTTPS and git over SSH |
| `CLAUDE_AIRLOCK_NET_ASK` | `0` | `1` makes line mode ask you before the filter refuses a host, see [What you type](docs/line-mode.md#what-you-type) |
| `CLAUDE_AIRLOCK_SSH_AGENT` | `0` | `1` forwards your SSH agent, so git over SSH and `ssh` work with your keys |
| `CLAUDE_AIRLOCK_CONNECTORS` | `0` | `1` loads the connectors of your claude.ai account (Gmail, Google Drive...), with their tools in every request |
| `CLAUDE_AIRLOCK_DOCKER_SOCKET` | `0` | `1` allows `docker ps` and `docker logs` against the host, `full` adds `inspect`, `stats` and `top` |

What is recorded, for `--trace`:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_NET_LOG` | `1` | Records the network: every connection in and out, every lookup, and how much each carried. `0` turns it off |
| `CLAUDE_AIRLOCK_PROC_LOG` | `1` | Records the processes that run, which one made each connection, the secret files they open, and the memory and CPU used. `0` turns it off |
| `CLAUDE_AIRLOCK_API_LOG` | `0` | `1` keeps every request Claude Code sends to the model and each answer, see [docs/trace.md](docs/trace.md#the-requests-to-the-model) |
| `CLAUDE_AIRLOCK_KEEP_DAYS=90` | `30` | Days what a session left is kept for `--trace`: its capture, the record of its processes, its requests to the model, what the launcher noted of it, and the launcher's copy of its transcript, counted from when the transcript is gone. Within them some records are bounded in size, see [docs/trace.md](docs/trace.md#what-is-kept). From 1 to 36500 |
| `CLAUDE_AIRLOCK_DASHBOARD` | `1` | A session that lasts ten seconds starts [the dashboard](#the-dashboard), the last removes it. `0` leaves it to `--dashboard` |

How Claude Code runs:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_LINE_MODE` | `1` | Sessions run in [line mode](#line-mode). `0` gives Claude Code's native UI |
| `CLAUDE_AIRLOCK_ASK` | `0` | `1` makes Claude Code ask before it uses a tool, as it does outside the sandbox |
| `CLAUDE_AIRLOCK_MODEL=fable` | `opus` | The starting model, as `--model` takes it. Empty leaves it to Claude Code |
| `CLAUDE_AIRLOCK_EFFORT=xhigh` | `high` | The starting effort, as `--effort` takes it. Empty leaves it to Claude Code |
| `CLAUDE_AIRLOCK_INJECTION_STOP` | `0` | `1` makes line mode stop a turn when what it read looks forged, see [docs/line-mode.md](docs/line-mode.md#stopping-a-turn-for-what-it-read). `0` only flags it |
| `CLAUDE_AIRLOCK_THINKING` | `live` | What line mode shows of Claude's thinking, as a summary. `live` shows its latest sentences above the prompt for a while, at a terminal, elsewhere only the notes Claude writes between its calls. `1` writes it whole among the lines, `0` shows only the notes. `/thinking` switches later |
| `CLAUDE_AIRLOCK_TELEMETRY` | `0` | `1` lets Claude Code send usage events and crash reports |
| `CLAUDE_AIRLOCK_TMUX` | `0` | `1` runs each session in a tmux of its own, for `--attach` to reach it from another terminal, see [Reaching a session from elsewhere](#reaching-a-session-from-elsewhere) |

The container and its image:

| Setting | Default | Effect |
| --- | --- | --- |
| `CLAUDE_AIRLOCK_FEATURES="go typst"` | `~/.config/claude-airlock/features.txt`, else every feature | Tools to build into the image, empty for none, see [The image](#the-image) |
| `CLAUDE_AIRLOCK_MEMORY=32g` | `16g` | Memory limit, as docker writes one (`512m`, `1.5g`), `0` for none. Below about 10g, `/tmp` and the other tmpfs shrink to fit in half of it |
| `CLAUDE_AIRLOCK_PIDS=1024` | `512` | Process limit, `-1` for none |
| `CLAUDE_AIRLOCK_CPUS=4` | every CPU | CPU limit, `1.5` works too, `0` for every CPU. At the limit a session slows down, nothing is killed |
| `CLAUDE_AIRLOCK_RUNTIME=runsc-hostnet` | Docker's own | Container runtime, as registered in Docker. For gVisor see [docs/sandbox.md](docs/sandbox.md#gvisor) |

Each setting is described in detail in [docs/sandbox.md](docs/sandbox.md),
and the records in [docs/trace.md](docs/trace.md).

### The config file

To change a default for every session, put the same variables in
`~/.config/claude-airlock/config`, one per line:

```
# ~/.config/claude-airlock/config
CLAUDE_AIRLOCK_MEMORY=8g
CLAUDE_AIRLOCK_NET_FILTER=1
CLAUDE_AIRLOCK_SHARED_DIR=/home/me/scratch
```

- **The environment wins**, so one session can override the file. An
  empty value counts as unset, except where the tables above say what
  empty means. A launch says each restriction of the file that the
  environment switched off or widened.
- **Values are taken literally**: no quotes, no blanks around them,
  comments on a line of their own. A leading `~` is your home in a path.
- **Mistakes stop the launcher**, rather than quietly hiding or limiting
  nothing: a quoted value, an unknown or repeated name, a list item in
  quotes or with blanks around it, a limit docker would misread
  (`CLAUDE_AIRLOCK_PIDS=lots`).
- **Only this file is read**, never one in the project, which a session
  can write to.
- **Keep it out of every directory a session is given.** It can be a link
  into a dotfiles repository, but once a session can write there the
  launch stops, as that session could rewrite the next one's settings.
  The same goes for `features.txt` and your features, see
  [docs/sandbox.md](docs/sandbox.md#mounts).
- `CLAUDE_AIRLOCK_EXTRA_DIRS` and `CLAUDE_AIRLOCK_EXTRA_DIRS_RO` belong
  to one project and are not accepted there. `CLAUDE_AIRLOCK_SHADOW` and
  `CLAUDE_AIRLOCK_PROTECT` add up, what the file and the environment
  name both count.

## What the sandbox does

What is mounted and how, what is read-only or hidden, how the container
is hardened, the check when a session ends, and the opt-in doors (the
egress filter, the SSH agent, the Docker socket) are all in
[docs/sandbox.md](docs/sandbox.md).

## Known limits

The sandbox limits what a session can reach. It does not make a
read-write project safe to trust blindly afterwards. With the defaults,
a session uses tools without asking, including when something it read
told it to. Most of what that leaves open, a setting closes or narrows:

| By default | Setting |
| --- | --- |
| A session uses a tool without asking you | `CLAUDE_AIRLOCK_ASK=1` asks first |
| Prompt injection is only flagged (see [What it read](docs/trace.md#what-it-read)) | `CLAUDE_AIRLOCK_INJECTION_STOP=1` stops the turn in line mode, for three of the signs |
| The network is open, so a session reaches what the host listens on and the rest of your network | `CLAUDE_AIRLOCK_NET_FILTER=1` |
| GitHub and npm are on the allowlist, so a session can upload there with a token planted in what it read | Take what you do not need out of `docker/allowed-domains.txt`, or allow hosts one at a time with `CLAUDE_AIRLOCK_NET_ASK=1` |
| With your SSH agent or a `GH_TOKEN`, it can push or publish as you | Leave `CLAUDE_AIRLOCK_SSH_AGENT` off and `GH_TOKEN` unset |
| Any file of the project can change, including those that later run code on the host | `CLAUDE_AIRLOCK_PROTECT` makes the paths you name read-only |
| Secrets in files outside the `.env` family are readable | `CLAUDE_AIRLOCK_SHADOW` hides more, by file name (`*.pem:.npmrc`) |

What no setting closes:

- **The login is in the sandbox.** A session can read it and use it
  elsewhere, or replace it: renewals are carried to the host, so a
  session can log the host's `claude` out, or into another account.
- **Anthropic's API is always on the allowlist**, and the filter limits
  where a session can send, not what.
- **The check when a session ends is not complete.** It warns about the
  files it knows by name (see
  [the check](docs/sandbox.md#the-check-when-a-session-ends)), but does
  not read them for you. A script a Makefile calls, `node_modules`, or a
  build file it does not know are yours to review in the diff.
- **The injection check knows only a few ways of writing it**, and the
  session has read the text either way. The native UI never stops a
  turn.
- **Secrets hard-coded or in git history** are readable.

Narrower limits, on plugins, MCP servers, the history of other projects
and the egress filter, are in [docs/sandbox.md](docs/sandbox.md#known-limits).

## Reviewing a session

`claude-airlock --trace` shows what the latest session of the project did,
in order: what it ran and why, what it wrote, and what it reached on the
network. `--trace --follow` shows it live, and `--trace stats` sums up
all the sessions of the project. See [docs/trace.md](docs/trace.md).

## The dashboard

Every session of the machine, of every project, in a browser: those that
run, with their memory, CPU and processes and what Claude does as it does
it, and those that are over. Each conversation opens on its trace as
`--trace` tells it, with its events, network, tools, files and health,
and the network page lists every place the sessions reached, with the
sessions that reached each.

```
claude-airlock --dashboard           # prints the address to open, Ctrl-C lets go of it
claude-airlock --dashboard --url     # prints it alone and ends, while a session runs
claude-airlock --dashboard --new-key # a new key first, browsers that held the old one are locked out
```

- **When it runs.** A session starts it once it has lasted ten seconds,
  and the last one to end removes it, unless `--dashboard` holds it up.
  `CLAUDE_AIRLOCK_DASHBOARD=0` leaves it to `--dashboard`.
- **Outside the sessions.** It runs beside them, never in one: in a
  container of its own, on networks no session is on. Its key is kept in
  the launcher's state directory, which no session mounts, so a session
  that reaches its port is refused like any other request without it.
  What a session wrote is shown as text and never run, so a transcript
  cannot run anything in your browser.
- **Where.** On the host's loopback alone, at `http://127.0.0.1:29480` or
  the next port that is free. The address `--dashboard` prints lets one
  browser in, once and within a minute. The browser then keeps the
  dashboard's key, and a request without it is refused.
- **What it reaches.** It reads the launcher's records, Claude Code's
  transcripts and the launcher's config directory, read-only, and none
  of what a session holds secret. It lists Docker's containers through a
  proxy that allows nothing else, and acts on nothing.
- **Ctrl-K** searches every project, session and conversation, `/`
  filters the page, and `?` lists the keys.

See [docs/dashboard.md](docs/dashboard.md) for the pages, the queries,
the keys and the API.

![A conversation on the dashboard, its commands and the connections
each made: a package install reaching pypi.org and
files.pythonhosted.org, each connection under the process that made it,
then a test run that fails, in red, with the three connections to a
database it was refused](docs/img/dashboard-conversation.png)

## Line mode

Sessions run in line mode by default: Claude Code with a simpler UI. You
type at a prompt, and above it the session's actions appear as they
happen, in the lines of `--trace`:

- Under each command, the connections it made, the process behind each
  and the files it changed, recorded from outside the sandbox.
- Refused connections, failed commands, writes outside the project and
  possible prompt injections in bold red.
- The tokens of each step, and the time, cost and network use of each
  turn.
- Claude's progress notes, and the latest of its thinking above the
  prompt while it thinks (`/thinking on` writes it whole),
  `/show 7` for a call whole, `/copy`
  for a reply without what frames it, `/btw` to ask aside, `/bg` and
  `/stop` for what runs, and `/rewind` to put the files back as they
  were before a prompt.
- Lines are only added, never redrawn, so it reads the same in a
  terminal, an Emacs shell buffer or a file.

`CLAUDE_AIRLOCK_LINE_MODE=0` gives the native UI back. See
[docs/line-mode.md](docs/line-mode.md).

![Two turns in line mode at a terminal: how the sandbox was started, then
under each command the connections it made, with the process behind
each, and the files it changed, an edit with its diff, and the memory
and CPU the sandbox uses](docs/img/line-mode.png)

## The image

The image is built from `docker/base.Dockerfile`, the features you pick
and `docker/tail.Dockerfile`. [docs/image.md](docs/image.md) covers the
features, adding your own, the language servers and how versions are
pinned.

## Statusline

With the native UI, the statusline of your `~/.claude/settings.json`
works as it does on the host, its script is mounted read-only. Line mode
does not run it and shows its own status. See
[docs/sandbox.md](docs/sandbox.md#statusline).

## Editor integration

Point your editor's Claude Code integration at `claude-airlock` instead of
`claude`. For Emacs with
[claude-code.el](https://github.com/stevemolitor/claude-code.el):

```elisp
(setq claude-code-program (executable-find "claude-airlock"))
```

- Each claude-code.el buffer gets its own container name (from
  `CLAUDE_BUFFER_NAME`), so parallel sessions on one project work.
- The buffer runs in [line mode](#line-mode).
- No terminal emulator is needed, `claude-airlock` works the same from
  `M-x shell`.

`--unlisted` is for a session nobody goes on with, such as an editor
command that commits. Line mode's `/resume` does not list it, and
`--continue` goes on with the latest session that is not unlisted (the
launcher gives claude `--resume` with its id). Everything else is kept as
for any session: its transcript, the launcher's copy and records, and
`--trace` shows it. `/resume ID` still resumes it, and Claude Code's own
picker in its native UI still lists it. It starts a new session, with
`--line-mode` or `-p` too, whose id the launcher chooses and notes: not
with an option that says which session to run (`--resume`, `--continue`,
`--session-id`).

## Reaching a session from elsewhere

With `CLAUDE_AIRLOCK_TMUX=1` each session runs in a tmux of its own on
the host, and `claude-airlock --attach` reaches it from another terminal,
one of your phone or laptop over SSH. The launcher opens no port, how you
reach the host is yours to choose. With [Tailscale](https://tailscale.com)
on the host and the device:

```
# On the host
tailscale up --ssh                   # or your own sshd, reached over the tailnet
CLAUDE_AIRLOCK_TMUX=1 claude-airlock

# From the device
ssh you@host                         # by its name on the tailnet
claude-airlock --attach              # the session of this project, or the only one
claude-airlock --attach proj-2       # one of several, by the name --attach lists
claude-airlock --attach --list       # the sessions that run, attached to none
```

- **Detaching.** Ctrl-a then d, or closing the terminal, the Emacs buffer
  or the SSH connection: the session goes on. `/exit` or Ctrl-C twice end
  it, as ever.
- **When it ends**, its window stays until you press Enter, with what the
  launcher said of the session and the check of what it left behind.
- **Several terminals** can be attached at once, the window takes the
  size of the one used last.
- **Little of tmux shows**: no status line, and Esc reaches the session
  at once. What scrolls off the screen is kept in tmux's history, 50,000
  lines of it, not in the terminal's own: Ctrl-a then [ scrolls back
  through it, q leaves it.
- **The prefix** is Ctrl-a, as in screen, and Ctrl-b is left to the
  session. Ctrl-a twice sends one on, to the start of the line mode
  prompt.
- **The tmux config** is `~/.config/claude-airlock/tmux.conf`, never your
  own `~/.tmux.conf`. What tmux reads runs commands on the host, so it is
  held to what [the config file](#the-config-file) is: out of every
  directory a session is given. tmux reads it after the launcher's own
  settings, so it can change any of them:

  ```
  # ~/.config/claude-airlock/tmux.conf
  set -g mouse on      # the wheel scrolls back, and a drag selects in tmux
  set -g prefix C-]
  bind C-] send-prefix
  ```

- **The socket.** Whoever reaches the socket of a tmux drives its session,
  and runs what they like on the host through tmux. It is in the
  launcher's records
  (`~/.local/state/claude-airlock/tmux`), which only you can open and no
  session is given.
- **Without tmux.** What Claude does at once (`claude-airlock -p`,
  `--version`, `mcp list`), bash given arguments (`--shell -c 'make test'`,
  a script, `--shell -l` too), a session without a terminal, or one at a
  terminal tmux cannot run at (`TERM=dumb`, as in `M-x shell`), runs as
  it would without the setting: the launcher ends with its exit status,
  where tmux ends with 0 whatever ran in it.

## Tests

```
make check          # ruff, shellcheck, mypy, the dashboard's scripts, the tests and the bare launcher, as CI runs them
make test K=trace   # the tests with trace in their name, K="trace and not follow" too
make js             # the dashboard's scripts: tsc, prettier, their tests, and its copy of Preact
make coverage       # the tests measured, what they leave unrun least covered first, htmlcov/index.html
make smoke          # the end-to-end test against a real Docker daemon
make upgrade        # refresh the pins, then rebuild the image
```

The unit tests run the launcher against a fake `docker` that records
every call. `make` runs the tools through [uv](https://docs.astral.sh/uv/)
at the versions pinned in `uv.lock`, from `~/.cache/claude-airlock-venv`
inside a sandbox, as the project's `.venv` is the host's. `make js` takes
Node and npm: it installs TypeScript, Prettier and Preact at the versions
of `package-lock.json` into `node_modules`, and checks that the copy of
Preact the dashboard serves is theirs. After Preact is upgraded in
`package.json`, `make vendor` copies it into the dashboard. Run
`make smoke` on the host after changing the launcher, the Dockerfile
parts or the sidecar configuration. CI runs it too, on Linux, and builds
the image for arm64 as well.

`make coverage` counts the launchers the tests start as well, where most
of the package runs. CI runs it in a job of its own that fails no run,
the report in the run's summary and the pages of each file in its
`coverage` artifact. No figure is required, it is there to see what the
tests leave out.
