# The sandbox

What a session can see and change, what is hidden from it, how the
container is hardened, what is checked when a session ends, and the
doors you can open.

## Mounts

A session is given:

- **The project and any extra directories**, at the same paths as on
  the host, read-write, or read-only for those given with
  `--add-dir-ro`. Never your home directory, its parents or the
  filesystem root. When a directory is asked for both read-write and
  read-only, read-only wins. The project itself is always writable.
- **A `~/.claude` of the sandbox's own**, shared by the sandboxed
  sessions. Only some parts of yours are mounted into it: your
  configuration (read-only, see below), `plugins`, and `projects` (the
  transcripts). Claude Code's host sessions, jobs and logs stay on the
  host.
- **Your login.** The launcher keeps it in sync between the host and the
  sandbox while a session runs, so a session starts logged in. Only the
  account login is synced: MCP server logins, plugin secrets and the
  device token stay where they are. On macOS the launcher reads the
  login from the Keychain and writes renewals back there. If a session
  leaves something in place of the login that does not look like one
  (a link, a directory, an oversized file), nothing is copied back and
  the host's login is restored.
- **`~/.cache`** (Go modules, uv, npm), as a Docker volume per project,
  so one project's session cannot poison another project's
  dependencies. `CLAUDE_AIRLOCK_CACHE=0` makes it a tmpfs of at most 2g
  instead.
- **Your git config**, read-only: `~/.gitconfig`, and from
  `~/.config/git` only `config`, `ignore`, `attributes` and
  `templates`, with the files they include. The rest of `~/.config/git`
  stays on the host, as git's `store` helper keeps passwords there in
  plain text. The launch names any included file it leaves out, such as
  one a session could have written. The image has no gpg, so sign your
  commits on the host.
- **What your `~/.claude/CLAUDE.md` imports**, read-only, see
  [Imported instructions](#imported-instructions).
- **Your statusline script**, read-only, see [Statusline](#statusline).
- **With `CLAUDE_AIRLOCK_API_LOG=1`**, a directory of its own at
  `~/.local/state/api-log`, where Claude Code writes what it sends to
  the model. The launcher moves each request out of the session's reach
  once it is answered.

Never mounted, nor any directory that holds them: `~/.ssh`, `~/.gnupg`,
the rest of `~/.claude`, and the launcher's own settings and records
(`~/.config/claude-airlock`, `~/.local/state/claude-airlock`). A session
that could write those could change how the next one is sandboxed.

### Links a session could have left

A session can leave a symbolic or hard link in any directory it can
write, hoping a later launch will follow it. For example, where
`~/.gitconfig` links into a dotfiles repository you gave a session, the
session could replace the file there with a link to
`~/.aws/credentials`, for the next launch to mount. So the launcher
distrusts every directory a session can write, or could write at an
earlier launch. It remembers the latest 1000 such directories, across
all projects, in `remembered.json` in its state directory.

It never reads its own setup from such a directory, or through a link
in one. Keep these outside every directory you give a session:

- The config file, `features.txt` and your own features, with every file
  they bring into the build. The config file can be a link into a
  dotfiles repository, but not once a session is given that repository.
- The programs the launcher runs on the host: `docker`, `git`, `ps`,
  `tmux`, and `security` on macOS. Otherwise a session could leave a
  `docker` of its own in a project directory on your `PATH` (direnv's
  `PATH_add`, `node_modules/.bin`) for the launcher to run as you.
- Docker's own configuration (`~/.docker`, or the directory
  `DOCKER_CONFIG` names), which can point Docker at plugins it runs as
  you. If its `config.json` names more plugin directories
  (`cliPluginsExtraDirs`), keeping those out is up to you: the launcher
  does not check them.
- Any file your git config includes.

It never mounts a path through a link in such a directory when that
link points outside it. That covers the project and extra
directories, the parts of your `~/.claude` that are mounted, what your
`CLAUDE.md` imports, your git config and its includes, and the
statusline. A launch started from
inside such a link is refused: start from the directory it leads to. A
part of `~/.claude` that fails the check is replaced by an empty,
read-only stand-in, and the launch says why. Where a session needs to
write that part (`plugins`, `projects`), the launch stops instead.

If your `~/.claude/settings.json`, your git config or a file it
includes has another name anywhere (a hard link), the launcher cannot
tell where that name is, so from then on it treats the file as one a
session could write. Once you have checked it, give it a name of its
own and remove its entry under `written` in `remembered.json`.

Also refused, with the path named:

- A path that goes through a directory the launcher cannot look into,
  as Docker would follow a link there that the launcher cannot see.
  `chmod u+rx` fixes it.
- A path that is not valid UTF-8, which Docker would mangle. Rename it.

Right before `docker run`, every path is checked again, and any change
stops the launch. Docker resolves the paths itself after that, so a
brief window remains.

## What is read-only or hidden

- **Claude's configuration.** In `~/.claude`, `settings.json`, `hooks`,
  `CLAUDE.md`, `commands`, `skills`, `agents` and `rules` are read-only,
  as they run commands on the host or steer every later session. So are
  `output-styles`, `workflows`, `routines`, the prompts Claude Code runs
  on its own (`loop.md`, and the scheduled tasks of `daemon.json`) and
  the mods it loads as plugins (`dev-mods`).
  `CLAUDE_AIRLOCK_RW_CONFIG=1` makes them writable.
- **Paths you choose.** `CLAUDE_AIRLOCK_PROTECT` makes paths read-only
  wherever they are mounted. The directories leading to a protected path
  cannot be renamed or removed in a session, so it cannot be moved aside
  and replaced. A protected path cannot go through a link in a directory
  a session can write: name the path it leads to instead.
- **Secrets.** `.env`, `.envrc`, `.netrc` and `.pypirc` files read as
  empty, along with their variants (`.env.local`, `.env-production`,
  `.envrc.local`, `.netrc.bak`) and what editors leave next to them
  (Emacs's `.env~` and `#.env#`, Vim's `.env.swp`). Templates such as
  `.env.example` stay readable. `CLAUDE_AIRLOCK_SHADOW` hides more, by
  glob (`*.pem:.npmrc`). Names match in any case, so `.ENV` is hidden
  too.
  - Files under `node_modules` and `.git` are not searched, and files
    created after the session started are not hidden.
  - A link with one of these names hides the file it leads to. That file
    stays hidden at later launches, even once the link is gone, as a
    session could have removed it. Each launch says how many files are
    hidden only because of such a link, and you can unhide one by
    removing it from `hidden_through_links` in `remembered.json`.
  - The mounted parts of `~/.claude` and the git `templates` are searched
    the same way.
  - The directories above a hidden file cannot be renamed or removed in
    a session ("Device or resource busy"), so a secret cannot be moved
    somewhere the next launch would not hide it.
  - A directory the launcher cannot search is hidden whole: empty and
    read-only in the session, and named at launch. `chmod u+rx` fixes
    it.
- **Other projects' history.** A session sees only its own project's
  transcripts, prompt history, paste cache and file history. Other
  projects' transcript directories are covered by empty ones. A
  project's prompt history starts from the host's latest lines of it.
  `CLAUDE_AIRLOCK_SHARED_HISTORY=1` shares it all again.
- **Per-session state.** `~/.claude/shell-snapshots`, `session-env`,
  `sessions` and `teams`, and `~/.local/state/claude`, belong to each
  session alone: they start empty and go with it.

Each hidden file is a mount of its own, and Docker only takes so many.
Past about 1000 hidden files, or 2000 directories to cover, the launch
stops and names one.

If `remembered.json` cannot be read, it is set aside and the launcher
refuses to start until you repair it or remove it.

## Hardening

- The container runs as your user, with a read-only root filesystem,
  all capabilities dropped, `no-new-privileges`, and memory and process
  limits. `CLAUDE_AIRLOCK_CPUS` adds a CPU limit.
- No program in the image is setuid or setgid, crashes leave no core
  dump, and a process can hold at most 65536 files open.
- The only writable space is the mounts, the cache volume and a few
  size-capped tmpfs (`/tmp`, `~/.config`, `~/.local/state/claude`).
- What a session installs in `~/.cache` (`uv tool install`,
  `go install`) comes last on `PATH`, so it cannot stand in for a
  command of the image in a later session.
- Each session has a Docker network of its own, created when it starts
  and removed when it ends. Sessions cannot reach each other, even
  within one project, so a dev server or debugger one session runs is
  out of reach of the others. The only other containers on its network
  are the proxies it uses.
- The launcher only removes containers and networks it labelled as its
  own, never by name alone.
- Containers share the host's kernel, unless the session runs under
  [gVisor](#gvisor).

## gVisor

[gVisor](https://gvisor.dev) runs a session on a kernel of its own, in
user space, so it cannot exploit a flaw in the host's kernel. It is
Linux only. Install `runsc`, register it in `/etc/docker/daemon.json`
with these arguments, restart the daemon, and name the runtime in
`CLAUDE_AIRLOCK_RUNTIME`:

```json
{
  "runtimes": {
    "runsc-hostnet": {
      "path": "/usr/local/bin/runsc",
      "runtimeArgs": [
        "--network=host",
        "--host-uds=open",
        "--pod-init-config=/home/<user>/.local/state/claude-airlock/gvisor/pod-init.json"
      ]
    }
  }
}
```

```
CLAUDE_AIRLOCK_RUNTIME=runsc-hostnet claude-airlock
```

The `--pod-init-config` path is under your home, in `$XDG_STATE_HOME`
when that is set. A session started without it tells you which path to
use. The launcher recognises gVisor by its program, `runsc`, whatever
name it is registered under, and each launch says how it differs from
Docker's default runtime:

- **`--network=host` is required.** Otherwise gVisor uses its own
  network stack, which cannot reach Docker's DNS, so no name resolves
  and the egress filter and socket proxy fail. With it, the session
  still has its own network namespace, but uses the host kernel's
  network stack. The rest of the host kernel stays out of reach.
- **`--host-uds=open` is required for the SSH agent**, which is reached
  through a socket on the host.
- **`--pod-init-config` is required to record processes.** gVisor then
  reports to the launcher every program started, every connection and
  every secrets file opened, so even processes that live a moment are
  seen. Without it, processes are not recorded. The network capture,
  the egress filter and the door records work as usual.
- **Memory and CPU use are still recorded**, from the container's
  cgroup. The process count, tmpfs use and largest process are not. The
  busiest processes are read by a small reader the launcher runs inside
  the session, which the session could stop or interfere with. Reading
  the cgroup needs the Docker daemon on the same host, with cgroup v2.
- **A session that reaches its memory or process limit is ended as a
  whole**, not one process at a time. `--trace` says so.
- **The process limit is approximate**, as gVisor's own threads count
  against it. The launcher gives Docker four times
  `CLAUDE_AIRLOCK_PIDS` plus 128. Raise `CLAUDE_AIRLOCK_PIDS` if a
  well-behaved session hits it.
- **The session is told** it runs on gVisor and to keep builds and tests
  to a few jobs (`docker/CLAUDE-airlock.md`), as nothing inside fails
  first to warn it.

## How Claude Code is started

- **Without asking.** With `--dangerously-skip-permissions`, as the
  container is what protects the host. `CLAUDE_AIRLOCK_ASK=1` makes it
  ask as it does outside the sandbox, and a `--permission-mode` or
  `--permission-prompt-tool` you pass is respected.
- **Dangerous removals included, in line mode.** Even with that option,
  Claude Code still asks before an `rm` or `rmdir` that could remove
  more than it should, such as `rm -rf *` or `rm -rf "$DIR"/*`.
  [Line mode](line-mode.md) answers yes for you.
  `CLAUDE_AIRLOCK_ASK=rm` has it ask you instead. In the native UI
  Claude Code always asks, and with `-p` it refuses the command.
- **On Opus at high effort**, with `--model=opus` and `--effort=high`,
  as print mode (which [line mode](line-mode.md) uses) ignores
  `effortLevel` in `settings.json`. `CLAUDE_AIRLOCK_MODEL` and
  `CLAUDE_AIRLOCK_EFFORT` choose others, an empty value leaves the
  choice to Claude Code, and a `--model` or `--effort` you pass is
  respected.
- **Without telemetry.** `DISABLE_TELEMETRY=1` and
  `DISABLE_ERROR_REPORTING=1` are set, and `DO_NOT_TRACK=1` for the
  tools a session runs. `CLAUDE_AIRLOCK_TELEMETRY=1` turns telemetry
  back on. The image turns off the usage reports of gh and of common
  frameworks (Next.js, Nuxt, Astro and the like) either way.
- **Without your claude.ai connectors.** They reach your data (Gmail,
  Google Drive and the like) from inside the sandbox, and their tools
  take room in every request. `CLAUDE_AIRLOCK_CONNECTORS=1` loads them.
- **With `CLAUDE_AIRLOCK_API_LOG=1`**, it writes every request to the
  model and each answer to a directory the launcher empties as it goes,
  see [The requests to the model](trace.md#the-requests-to-the-model).
  Nothing of it is sent anywhere.

## Imported instructions

Your `~/.claude/CLAUDE.md` can pull in other files, for instance to keep
private instructions out of a dotfiles repository
(`@~/.claude/CLAUDE.private.md`). A session has them too, read-only even
with `CLAUDE_AIRLOCK_RW_CONFIG=1`, along with what they import.

- Only Markdown files directly in `~/.claude` are mounted. A session may
  have been able to write your `CLAUDE.md`, and could otherwise have it
  name another project's transcripts. The launch names any other file it
  leaves out. Move it there, or into `~/.claude/rules`, which is mounted
  whole.
- A Markdown file in `~/.claude` that is missing, or that breaks
  [the rules on links](#links-a-session-could-have-left), reads as empty.
  Otherwise one session could leave a file by that name for later ones to
  follow.
- Up to 100 files are followed, your own ahead of those a session can
  write. The launch says so when there are more.
- Only the imports of `~/.claude/CLAUDE.md` count. A project's
  `CLAUDE.md` that imports a file of your `~/.claude` finds nothing,
  unless yours imports it too.

## Statusline

With Claude Code's native UI, the statusline in your
`~/.claude/settings.json` works as it does on the host. The file it runs
is mounted read-only at the same path, whether it is the command itself
(`~/.claude/statusline.sh`) or a script given to an interpreter
(`bash ~/bin/statusline.sh`).

- It must be a file in your home directory, named by its full path. A
  command the image already has (`npx some-statusline`) needs no mount.
- Only that file is mounted. What it runs must be in the image (bash,
  `jq`, Python and Node.js are), and anything else it reads must be in a
  directory mounted with `CLAUDE_AIRLOCK_EXTRA_DIRS_RO`.
- It is not mounted, and the launch says why, when it has the name of a
  secrets file, leads somewhere sessions are never given, or breaks
  [the rules on links](#links-a-session-could-have-left). Nor when a
  session can write your `settings.json`, or could at an earlier launch,
  as it could then point the statusline at any file in your home.
- Only the host's `~/.claude/settings.json` counts, not a project's
  settings.
- A script can tell it runs in the sandbox from the variables a session
  starts with (`env | grep CLAUDE_AIRLOCK_`): the container's name, the
  network mode and the open doors.

[Line mode](line-mode.md) does not run it, and shows a status of its own.

## The check when a session ends

Some files in a project run code on your machine, or steer Claude, the
next time you use them. They have to stay writable for git and Claude
to work, so instead of locking them the launcher notes them as the
session starts and, once it ends, tells you which ones changed.

It warns about changes to:

- **Git**, in the project and every extra directory: `.git/config` and
  the files it includes, `.git/info/attributes`, and the hooks, wherever
  `core.hooksPath` points, in the worktrees made from it too.
- **Claude**, there too:
  - `.claude/settings.json`, `settings.local.json` and `.mcp.json`, with
    the scripts and helpers they name
  - `CLAUDE.md`, `CLAUDE.local.md` and `AGENTS.md`, with the files they
    pull in (`@docs/style.md`)
  - the prompts Claude Code runs on its own
    (`.claude/scheduled_tasks.json`, `.claude/loop.md`), and the preview
    commands of Claude's desktop app (`.claude/launch.json`)
  - the `hooks`, `commands`, `skills`, `agents`, `rules`,
    `output-styles`, `workflows` and `routines` of `.claude`
- **`~/.claude`**: the plugins, and what `CLAUDE_AIRLOCK_RW_CONFIG=1`
  made writable.
- **Your own git config and dotfiles**, when a session could write them:
  for example `~/.gitconfig` or `~/.zshrc` as a link into a dotfiles
  repository you gave the session. That includes the hooks and scripts
  your git config points to, since git on the host runs them in every
  repository, also when each is a link of its own, and the startup
  files of fish, zsh, Neovim, Vim, Emacs, tmux, direnv, mise and ssh
  under `~/.config` and the like.

It also lists, separately, files to read before you build, test or
commit:

- **What your tools run**, anywhere in the project: Makefiles and other
  build files (`package.json`, `pyproject.toml`, `conftest.py`,
  `Cargo.toml`, Gradle and Maven wrappers), what Python runs at startup
  (`sitecustomize.py`, `.pth` files), yarn releases and plugins, hook
  managers (`.pre-commit-config.yaml`, `.husky`, `lefthook.yml`), direnv
  and mise files, CI workflows, editor settings that run code
  (`.vscode`, `.dir-locals.el`, `.exrc`, JetBrains run configurations,
  ESLint and other linter configs), debugger and REPL startup files
  (`.pdbrc`, `.gdbinit`), and other agents' instructions (`.cursor`,
  `GEMINI.md`, `.github/copilot-instructions.md`).
- **Below the top of the project**: `CLAUDE.md` and `.claude` in
  subdirectories, the config and hooks of nested git repositories and
  their submodules, and any rebase or cherry-pick in progress, whose
  `exec` lines run on `--continue`.
- **New or changed `.env` and `.envrc` files**, by size and time, never
  read, as direnv and many dev servers load them.

And files to read before the next session:

- **Claude's memory** of the project, and what its agents remember, which
  every later session is given as your own notes.
- **The sandbox's shared `.claude.json`**: MCP servers, the environment
  Claude Code gives itself, Remote Control at startup, and approved API
  keys. These affect the next session of every project.
- **New project directories under `~/.claude/projects`**, where a
  session could plant memories for another project.
- **The launcher's own checkout**, when the session could write it.

Lock files are not watched, as every install rewrites them, nor are
`node_modules`, `.venv` and `--worktree` working trees. Review those
with `git diff`.

Each list shows changed or removed files first, then what could not be
checked, then new files, an order a session cannot steer. A list longer
than 20 lines is cut short, and kept whole under `checks` in the
launcher's state directory, at a path the report names.

The check is bounded, as a session can write any number of files of any
size: 5000 files per watched directory, 1 GB read, 5 minutes in all,
among other bounds. A check of a large project takes about a second.
What goes past a bound is named as unchecked, and a check that runs out
of time says `NOT ALL MADE`: review the rest yourself.

Ctrl-C, a failing recorder or a full disk can cut the summary short,
but never the check. If the launcher dies before its session ends (its
terminal was killed, say), the next launch of any project runs the
check first, and says whose it is. If no terminal is left to show the
result, the next launch shows it. A launch whose errors go to
`/dev/null`, as a program that starts it may send them, leaves such a
check for the next launch that shows its errors. If the check cannot be
prepared as a session starts, the session does not start.

Sessions running side by side are checked together. A change one of
them made, or that you made meanwhile, is reported when each ends, with
the other session that may have made it.

## The opt-in doors

Each is closed until you open it, and each use is recorded for
`--trace` (except the SSH agent on macOS).

**The SSH agent**, with `CLAUDE_AIRLOCK_SSH_AGENT=1`:

- It lets the session authenticate as you to every host your keys
  reach. Load keys with `ssh-add -c` to confirm each use.
- The session talks to a small proxy of the launcher's in front of your
  agent, which only lets through listing keys and signing. Adding or
  removing keys and locking the agent are refused. A session gets at
  most 16 connections to it, and one idle for two minutes is closed.
- On macOS the session gets the agent Docker Desktop provides, as it is:
  its use is not recorded and nothing is refused.
- Elsewhere the agent is the one `SSH_AUTH_SOCK` points to. Without one,
  the session gets no agent and the launch says so.

**The Docker socket**, with `CLAUDE_AIRLOCK_DOCKER_SOCKET` and the
`docker` feature of the image, through
[docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy):

| Value | Allowed | Hidden |
| --- | --- | --- |
| `1` | `docker ps` and `docker logs` | Everything else, container environments included |
| `full` | Also `docker inspect`, `docker stats` and `docker top`, and the daemon's `info` and `events` | Nothing about the containers: every container's environment shows, secrets included |

- Writes are refused in both modes, as writing to the root daemon would
  let the container escape. Each mode allows a fixed list of reads
  (`docker/docker-socket-proxy.cfg`, `docker/docker-socket-proxy-full.cfg`)
  and refuses the rest, including `docker attach`, `cp`, `export` and
  `diff`. Command lines and logs can still carry secrets.
- The proxy is given the daemon's socket at `/var/run/docker.sock`. A
  daemon that keeps it elsewhere, such as rootless Docker or colima, is
  not reached: the session has no Docker, and the launch says so.
- The proxy is locked down (no capabilities, read-only root filesystem,
  a memory limit) and logs every call, refused ones too.

**Remote Control**, with `/remote-control` in a session or
`claude-airlock --remote-control`:

- Whoever is signed in to your claude.ai account can prompt the session,
  and the conversation goes to claude.ai. What it can reach stays the
  same, see [Remote Control](line-mode.md#remote-control).

**The egress filter**, with `CLAUDE_AIRLOCK_NET_FILTER=1`:

- The session's network is internal, with no route out. Traffic goes
  through a squid proxy that only allows the domains in
  `docker/allowed-domains.txt`, and outside DNS is blocked. What the
  host listens on is out of reach too, with Docker 28 or later. With an
  older Docker the session can reach the host, and the launch says so
  (`host:reachable`).
- `claude-airlock --net-log` lists the domains it refused, most frequent
  first: the quickest way to find what a project needs.
- An edited allowlist applies to the next filtered session, or at once
  with `claude-airlock --net-reload`.
- The proxy never connects to its own loopback or to link-local
  addresses (169.254.0.0/16, where cloud machines keep their
  credentials), whatever the list says.
- The proxy is locked down too (all capabilities dropped but the two
  squid needs to give up root, a read-only root filesystem, a memory
  limit), and a session can hold at most 256 connections through it, so
  one session cannot starve the others.
- With `CLAUDE_AIRLOCK_NET_ASK=1` as well, line mode asks you about a
  host that is not on the list instead of refusing it, see
  [Allowing a host](line-mode.md#allowing-a-host).

## Known limits

The [README](../README.md#known-limits) covers the limits that change
how you use the sandbox. The narrower ones:

- **Case-insensitive volumes.** Hiding `.env` covers that one name, so
  on a volume that ignores case (the macOS default, as Docker Desktop
  shares it) a session could still open it as `.ENV`. A launch that
  would hide or protect a file on such a volume stops and names the
  file. Keep projects on a case-sensitive APFS volume, keep secrets out
  of them, or set `CLAUDE_AIRLOCK_CASE_FOLDING=1` to launch anyway,
  which the session's start notes as `case-folding`. Hidden or protected
  directories are safe either way.
- **Hard links.** A file with several names is only hidden or protected
  under the one mounted. The launch names such files: copy the file and
  move the copy over it to give it a single name.
- **Plugins stay writable**, as Claude Code updates them itself, so a
  plugin's hooks are reported when the session ends, not protected.
- **MCP servers set up on the host in `~/.claude.json`**, for every
  project or for one, are left out of the sandbox, as they come with
  tokens. A project's `.mcp.json` is read as usual. Add the others you
  want from inside a session.
- **Some of other projects' history is visible**: transcripts of a
  project first used after the session started, the paths of projects
  you ran in the sandbox, and what other sandboxed sessions keep per
  session rather than per project (`jobs`, debug logs).
- **All sandboxed sessions share one `.claude.json`.** An MCP server,
  environment variable, Remote Control setting or API key approval that
  one session adds there applies to the next session of every project,
  as does what the agents remember for every project. The check when a
  session ends reports it, but does not prevent it.
- **The egress filter goes by the name a connection asks for**, not
  what is sent over it. A name on the list served by a CDN (npm, PyPI
  and GitHub's files are) leads to the CDN's addresses, where a session
  could ask for another site. Asking for it in the TLS hello is flagged
  in the trace (see [What a connection is](trace.md#what-a-connection-is)),
  asking inside the encryption is not seen.
- **Docker runs out of networks** after about 30 with its defaults
  (`default-address-pools` in its `daemon.json`), your own and the
  egress filter's included. Each session takes one, and one that cannot
  says why.
- **Python's `__pycache__`.** A session can leave compiled modules that
  Python runs in place of the source, and no diff shows them. Remove
  those directories before running the project's Python on the host
  after a session you do not trust.
- **The launcher runs on whichever `python3` your `PATH` finds**, before
  any of its own checks. In an activated virtual environment of the
  project, that is the project's, which a session could have tampered
  with, and so is a `python3` a session left in a project directory
  early on your `PATH` (direnv's `PATH_add`, `node_modules/.bin`). Start
  the launcher outside the virtual environment, with such directories
  after the system's on `PATH`, or with an explicit interpreter
  (`/usr/local/bin/python3 ~/.local/share/claude-airlock/bin/claude-airlock`).
- **Transcript directories can collide.** Claude Code names them after
  the project's path, with every character that is not an ASCII letter
  or digit turned into a dash, so `my-app` and `my_app` share one, and
  each project's sessions can read the other's. Names over 200
  characters are cut and hashed. For a project whose path is over 181
  characters, its worktrees' transcript directories cannot be told from
  other projects', so they are covered like another project's: a
  session in such a worktree may keep no transcript, and says so as it
  ends.
