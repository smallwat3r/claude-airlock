# What the sandbox does

What a session is given and what it is kept from.

## Mounts

What a session is given:

- The project and any extra directories, read-write at their host paths.
  Never the home directory, its parents or the filesystem root.
- Read-only wins. A directory asked for both ways (`--add-dir` and
  `--add-dir-ro` or their settings, the shared directory too) is mounted
  read-only. The project itself is always writable, asking for it
  read-only is refused. A directory asked for read-only that leads into
  one mounted writable (`~/vendored` as a link to a directory of the
  project) is read-only there too, and so is a part of `~/.claude` a
  session writes that leads into or holds a read-only directory or a
  path `CLAUDE_AIRLOCK_PROTECT` protects. The launch says so: the same
  files would be writable under their other name.
- A directory mounted inside another stays where it is, the project too:
  in a session, the directories between the two cannot be renamed or
  removed.
- `~/.claude`, a directory of the launcher's shared by the sandboxed
  sessions. Only parts of your own are mounted into it: the
  configuration (read-only, see below), `plugins` and `projects` (the
  transcripts). The rest (Claude Code's host sessions, jobs, logs) stays
  on the host. A link or a file of another kind that a session left
  there in the place of something mounted is removed and made anew, and
  the launch says so: a mount over a link would go where the link leads.
- The login. The launcher carries it between the host and the sandbox
  while a session runs, so a session starts logged in. Only the login to
  the account is carried: the rest of what Claude Code keeps in the same
  place (logins to MCP servers and the secrets of their clients, plugin
  secrets, the device's token) stays on its own side, and a logout takes
  the login alone. On macOS the launcher reads the login from the
  Keychain and writes back what a session renews, with `security` as
  Claude Code does, and leaves a locked Keychain alone. What a session
  leaves in the place of its login that does not read as one (a link, a
  pipe, a directory, a file too large to be one, a login of more than
  1536 bytes) is never carried to the host, not as a logout either: the
  host's login is put back instead. A login refused for its length is
  said when the session ends.
- With `CLAUDE_AIRLOCK_API_LOG=1`, a directory for this session alone at
  `~/.local/state/api-log`, where Claude Code writes what it sends to the
  model. The copy the launcher keeps is in no session.
- `~/.cache` (Go modules, uv, npm), a Docker volume per project, so one
  session cannot poison another project's dependencies.
  `CLAUDE_AIRLOCK_CACHE=0` makes it a tmpfs of at most 2g instead.
- The git config, read-only: `~/.gitconfig`, and of `~/.config/git` only
  `config`, `ignore`, `attributes` and `templates`, with the files the
  config includes. The rest of `~/.config/git` stays on the host, as
  git's `store` helper keeps passwords there in clear text. The image has
  no gpg, so sign commits on the host before pushing. The launch names
  what it leaves out: an included file that is kept out of every session
  or named as a secrets file (and what that one includes), any file
  named by a config a session could have written, one that is in, leads
  into or goes through a link in a directory a session can write, or
  could at an earlier launch, or that has another name elsewhere, a hard
  link (a config kept in a repository a session was given could name
  `~/.aws/credentials`, for the next launch to mount), and a config or
  an included file that breaks
  [the rules on links](#links-a-session-could-have-left).
- The file your `~/.claude/settings.json` runs as its statusline,
  read-only, see [Statusline](#statusline).

Never mounted, nor a directory that holds them: `~/.ssh`, `~/.gnupg`,
`~/.claude` (but for the parts above), and the launcher's own settings
and records (`~/.config/claude-airlock`, `~/.local/state/claude-airlock`).
A session that could write those would decide how the next one is
sandboxed.

### Links a session could have left

A session can leave a link in any directory it writes, or change a file
there, for a later launch to follow. So two rules hold for the
directories a session can write, or could at an earlier launch. Those
include the parts of `~/.claude` it writes (`plugins`, `projects`, the
history with `CLAUDE_AIRLOCK_SHARED_HISTORY=1`, the configuration with
`CLAUDE_AIRLOCK_RW_CONFIG=1`), and the launcher remembers the latest 1000
of them, across all projects, with where each led then. Your
`~/.claude/settings.json`, your git config or a file it includes is
remembered with them once a session starts while it has another name
elsewhere (a hard link): the session may write it under that name and
remove the name, so it stays a file a session could write. The record is
`remembered.json` of the launcher's state directory, under `written`:
once you have read such a file, and it has a name of its own, remove its
entry there for it to be taken as yours again. A path that
breaks a rule ends the launch, with the path and where it leads named,
wherever the path is named from.

**What the launcher reads to set up a session is never in such a
directory**, nor leads into one or goes through a link in one. The
config file can be a link into your dotfiles repository, but not once a
session is given that repository: it could rewrite the settings of the
next session. Keep these outside every directory a session is given:

- The config file, `features.txt`, the directory of your features and
  each file of it that is read (a fragment selected or required by one,
  and what it copies into the build). Nor may they lead into the parts
  of `~/.claude` a session is given or the launcher's records, nor be a
  file with another name elsewhere (a hard link). `--dockerfile` and
  `--rebuild` stop on them too. A feature that is not selected is not
  read.
- The programs the launcher runs on the host, `docker`, `git`, `ps`,
  `tmux` and on macOS `security`, found once where your `PATH` finds
  each first: a session could leave a `docker` of its own in a directory
  of the project on `PATH` (direnv's `PATH_add`, `node_modules/.bin`),
  for the launcher to run as you. The launch ends, rather than run the
  next one on `PATH`, which your shell finds too. What those programs
  start by name, docker's credential helpers, is looked for only in the
  directories of `PATH` that no session can write, never in a relative
  one.
- What docker reads by itself each time it is run: `config.json`,
  `cli-plugins` and `contexts` of its own config directory, `~/.docker`
  or the one `DOCKER_CONFIG` names. docker looks for its plugins in the
  directories its `config.json` names (`cliPluginsExtraDirs`), then in
  `cli-plugins`, then in the system's, never on `PATH`, and `docker
  build` runs the `docker-buildx` it finds, as you. The same file names
  the daemon docker talks to. Nor may `config.json` be a file with
  another name elsewhere. A directory of plugins your `config.json`
  names is yours to keep out of what a session is given: the launcher
  does not read that file.
- Any file a git config names, see the git config above.

**What is mounted is never a link in such a directory that leads out of
it**, nor goes through one. `~/.gitconfig` as a link into your dotfiles
repository is mounted while it leads to the file there, not once a
session given that repository has made the file a link to a key. That
holds for:

- An extra directory, `~/kit` as a link into the project too, and the
  project itself: a launch started in such a link (`cd ~/code/app/docs`,
  where a session of `app` made `docs` a link to `~/.aws`) is refused.
  Start from the directory it leads to.
- Each part of your `~/.claude` that is mounted, which can be a link of
  yours. One that breaks the rule, or leads to a directory no session is
  given or to your home, or to nothing (in dotfiles a session removed it
  from, or left a loop of links in its place), or to what is of another
  kind (a directory or a pipe where `CLAUDE.md` was, a file where
  `skills` was), or has the name of a secrets file, or is hidden
  in a directory a session is given, or cannot be searched for secrets
  files, has an empty stand-in in its place, read-only, and the launch
  says why. Where a session writes that part (`plugins`, `projects`, the
  shared history, the configuration with `CLAUDE_AIRLOCK_RW_CONFIG=1`),
  the launch ends instead: what it wrote to a stand-in would be lost.
- The git config and the files it includes, and the statusline.

Also refused, with the path named:

- A path to mount whose way goes through a directory the launcher cannot
  look into: a link there is out of its sight, and docker, which resolves
  the path as root, would follow it. A session can take away your right
  to look into a directory it writes. `chmod u+rx` gives it back.
- A path that is not UTF-8, each such byte named by its number
  (`M\xfcller`): docker sends the mounts as JSON, which changes such a
  name, and a `.env` below it would be hidden at a path that is not
  there. Rename or remove it.

Right before `docker run`, each path is checked again against what it
was when the mounts were planned, and each mount against what makes it
the session's to have: a change ends the launch, with the path named.
Docker resolves the paths itself after that, so a moment remains in
which one can still be moved.

## What is read-only or hidden

- **Claude's configuration.** `settings.json`, `hooks`, `CLAUDE.md`,
  `commands`, `skills`, `agents` and `rules` of `~/.claude` are
  read-only: they run commands on the host or are followed by every
  later session. So are `output-styles`, `workflows` and `routines`, the
  prompts Claude Code runs by itself (`loop.md`, and the scheduled ones
  of `daemon.json`, with the workers its daemon starts) and the mods it
  loads as plugins (`dev-mods`). `CLAUDE_AIRLOCK_RW_CONFIG=1` makes them
  writable.
- **What you name.** `CLAUDE_AIRLOCK_PROTECT` makes a path read-only in
  whatever mounts it. The directories between the mount and the path
  cannot be renamed or removed in a session, though their content can
  change, so a session cannot move the path aside and make it again with
  other content. A directory mounted from inside a protected path is
  read-only too, and the launch says so. A path that is, or goes
  through, a link in a directory a session can write is refused, as a
  session could put another link in its place: name the path it leads
  to instead. A path both protected and hidden is hidden.
- **Secrets.** `.env`, `.envrc`, `.netrc` and `.pypirc` files read as
  empty, with the names they take for an environment or as a copy
  (`.env.local`, `.env-production`, `.env_local`, `.envrc.local`,
  `.netrc.bak`), and what editors leave next to them with their
  content: the backups and auto-saves of Emacs (`.env~`, `.env.~1~`,
  `#.env#`) and the swap and undo files of Vim (`.env.swp`,
  `..env.un~`). Templates such as `.env.example` stay readable.
  `CLAUDE_AIRLOCK_SHADOW` hides more, by file name globs
  (`*.pem:.npmrc`). Names match in any case, and an accented letter
  composed or not, as macOS takes them for one: `.ENV` and `.Env.local`
  read as empty too, `.ENV.EXAMPLE` stays readable. A file to hide in a
  directory that folds case ends the launch, see
  [Known limits](#known-limits).
  - Not hidden: files under `node_modules` or `.git`, which are not
    searched, and files made after the session started.
  - A link with such a name hides the file it leads to, if that file is
    in a mounted directory, and the file stays hidden at later launches
    while it is there, link or no link, since a session can remove the
    link. The launcher keeps those files in `remembered.json` of its
    state directory (`~/.local/state/claude-airlock`), under
    `hidden_through_links`. A session could do that to a file of yours
    with no secrets, so each launch says how many files are hidden only
    because a link that is gone led to them, with the first three. Remove
    the path of one from `hidden_through_links` to have it read again,
    with no launch starting meanwhile. Keep the file JSON: one that
    cannot be read is set aside as `remembered.json.unreadable-` and the
    time, and the launcher refuses to run until you put it back mended,
    or remove it to start anew with nothing of what it kept.
  - Each part of your `~/.claude` that is mounted (`skills`, `plugins`,
    the transcripts of the project and the rest) is searched the same
    way, and so are the git `templates`: `~/.claude/skills/deploy/.env`
    reads as empty. Where a part leads into a mounted directory, or a
    mounted directory is in a part, what is hidden in the one is hidden
    in the other: with `~/.claude/skills` as a link to `~/dotfiles/skills`
    and the project in `~/dotfiles/skills/app`, the project's `.env`
    files read as empty under `~/.claude/skills/app` too. The transcripts
    of other projects are covered, and not searched.
  - The directories above a hidden file cannot be renamed or removed in
    a session (`Device or resource busy`). A session cannot read the
    file, but could otherwise move it under `node_modules`, where the
    next launch would not hide it.
  - A directory the launcher cannot look into for such files, and that a
    session could open, is hidden whole: it is empty and read-only in the
    session, and the launch names it. `chmod u+rx` gives it back. A
    directory mounted next to the project is too, when that is so at its
    own root, the project itself ends the launch, naming the `chmod u+rwx`
    that gives it back. Only another user's directory, which neither you
    nor a session can open, is left as it is.
- **The history of other projects.** Their transcripts are covered by
  empty directories, not those of the project's git worktrees, which are
  its own. Read-only, a cover is no place for a transcript: a session
  that `/cd` moves into one before it wrote keeps none, which its end and
  `--trace` say (see [The transcript](trace.md#the-transcript)). The
  prompt history, the paste cache and the file history are
  kept per project, so `claude` on the host cannot rewind the files of a
  session run in the sandbox. A project's prompt history starts from the
  host's latest lines of it, those in its last 64 MB.
  `CLAUDE_AIRLOCK_SHARED_HISTORY=1` shares it all again. A session can
  make `~/.claude/projects`, or the project's own directory of
  transcripts there or one of its worktrees', unusable to the next one, which would then cover
  nothing or keep no transcript: the launch ends, naming the directory
  and the `chmod u+rwx` that gives it back, or what to move out of its
  place.
- **What Claude Code keeps of other sessions.** `~/.claude/shell-snapshots`,
  `session-env`, `sessions` (the sessions that run, each with the token
  another reaches it by) and `teams` (the mailboxes of the agents of a
  team, which a team of another project would share by its name) are
  each session's own, empty and gone with it.
- **What Claude Code keeps in `~/.local/state/claude`.** A session has
  its own directory there, empty and gone with it. The host's is shared
  by every project, and nothing in it is a session's to read.

Each file or directory hidden is a mount of its own, and docker takes
only so many. Past these, the launch ends with one of them named:

| What | At most |
| --- | --- |
| Files hidden through a link, remembered for each directory they were found in | 1000 |
| Files and directories hidden, those in or through `~/.claude` among them | 1000, the launch says how many `remembered.json` alone accounts for |
| Directories held above them | 2000 in the mounted directories, 2000 more in the parts of `~/.claude` |
| Directories of other projects to cover | 2000 |

## Hardening

- Runs as your user, with a read-only root filesystem, all capabilities
  dropped, `no-new-privileges`, and PID and memory limits. A CPU limit with
  `CLAUDE_AIRLOCK_CPUS`. The image has one user, numbered 1000. With
  another number (501 on macOS, a second account), the session is given
  its own `/etc/passwd` where that number is the image's user, as `ssh`
  refuses to run for a user it has no entry for.
- No program of the image is setuid or setgid, and a process that crashes
  leaves no core dump.
- A process holds no more than 65536 files open at once, sockets and
  pipes included, as many as the record of what ran looks through (see
  [What ran](trace.md#what-ran)). Far more than a build or a server under
  load needs.
- What a session installs in `~/.cache` (`uv tool install`,
  `uv python install`, `go install`) comes last in `PATH`: the cache
  outlives the session, and a command left there cannot stand in for one
  of the image.
- Writable space is the mounts, the cache volume and a few size-capped
  tmpfs (`/tmp`, `~/.config`, `~/.local/state/claude`).
- Each session has a docker network of its own, made when it starts and
  removed when it is over. No session reaches another, of another
  project or of the same one, by name or by address: a dev server, a
  debugger or a notebook one runs is out of reach of the others. The
  only other containers on its network are the proxies it is given.
- The launcher removes only the containers and networks it labelled as
  its own, never by name alone. A container or a network of yours with
  the same name is left as it is, and a launch that would need that
  network is refused.
- Containers still share the host kernel, unless the session runs under
  [gVisor](#gvisor).

## gVisor

[gVisor](https://gvisor.dev) runs a session on its own kernel, in user
space, so a session cannot exploit a flaw in the host's kernel. It is
Linux only. To use it, install `runsc`, register it in
`/etc/docker/daemon.json` with the arguments below, restart the daemon,
and name the runtime in `CLAUDE_AIRLOCK_RUNTIME`:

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

The path of `--pod-init-config` is under your own home, in
`$XDG_STATE_HOME` when that is set. A session started without it says
which path to use.

```
CLAUDE_AIRLOCK_RUNTIME=runsc-hostnet claude-airlock
```

The launcher asks Docker which runtime a session will use, and
recognises gVisor by its program, `runsc`, whatever name it is
registered under, the daemon's default runtime too. When Docker does not
answer, the runtime is taken for Docker's own and the launch says so.
Each launch prints what differs from Docker's own runtime:

- **`--network=host` is required.** By default gVisor uses its own network
  stack, which cannot reach Docker's resolver: no name resolves, so the
  egress filter and the socket proxy fail. With `--network=host` gVisor
  uses the host's network stack instead. The session still has its own
  network namespace, but the network stack of the host's kernel is
  exposed to it again. The rest of the kernel is not.
- **`--host-uds=open` is required for the SSH agent**, which is reached
  through a socket of the host. Without it, a session that asks for the
  agent is refused.
- **`--pod-init-config` is required to record processes.** A sidecar
  that joins the session sees only gVisor's kernel process. Instead
  gVisor reports to the launcher what runs: each program started, each
  connection with the process that made it, and each secrets file
  opened. As it is reported, not looked for, a process that lives a
  moment is seen too. gVisor reads the file when a sandbox is made, so
  other launchers wait while one writes its session's socket into it.
  What gVisor cannot send in time is retried, which slows the session a
  little, then dropped and counted. Without the argument, processes are
  not recorded. The capture, the egress filter and the records of the
  doors work as under Docker's own runtime.
- **Memory and CPU use are still recorded**, from the cgroup of the
  container, with the time the session waited for memory, CPU or disk.
  The process count, the use of each tmpfs and the largest process are
  not. Those that used the most CPU are read inside the session, by a
  reader the launcher runs there with `docker exec` while gVisor tells
  it what runs (`--pod-init-config`): the session can end it or sway
  what it says, the CPU of the session in all stays the cgroup's. This
  needs the daemon on the same host, with cgroup version 2.
- **A session that reaches its memory limit is ended as a whole.** The
  host's kernel sees a single program, gVisor itself, where under
  Docker's own runtime it ends one process. `--trace` says `OUT OF
  MEMORY`.
- **The process limit is an estimate.** The host counts gVisor's own
  threads: a few dozen, plus two to three for each process of the
  session, kept once a process has ended, so the count grows to what the
  busiest moment of the session took. The launcher gives Docker four
  times `CLAUDE_AIRLOCK_PIDS` plus 128, so a session has room for at
  least as many processes as the setting says. A session that reaches
  that limit is also ended as a whole, with an exit status of 2, and the
  launcher and `--trace` say so. Raise `CLAUDE_AIRLOCK_PIDS` if that
  happens to a session that was not running away.
- **The session is told.** Nothing in it fails first at a limit, so it
  cannot find out by itself. It is told that it runs on gVisor, and to
  keep its builds and tests to a few jobs (`docker/CLAUDE-airlock.md`).

## How Claude Code is started

- **Without asking.** Claude Code is started with
  `--dangerously-skip-permissions`: the container is what keeps a session
  from the host. `CLAUDE_AIRLOCK_ASK=1` has it ask as it does outside the
  sandbox, and a `--permission-mode` of your own is left alone.
- **On Opus at high effort.** Claude Code is started with `--model=opus`
  and `--effort=high`, as `claude --print`, which
  [line mode](line-mode.md) runs, takes no `effortLevel` from
  `settings.json`. `CLAUDE_AIRLOCK_MODEL` and `CLAUDE_AIRLOCK_EFFORT`
  choose others, an empty value leaves the choice to Claude Code, and a
  `--model` or `--effort` of your own is left alone.
- **Without telemetry.** `DISABLE_TELEMETRY=1` and
  `DISABLE_ERROR_REPORTING=1` are set, so it sends no usage events and no
  crash reports, and `DO_NOT_TRACK=1` for the tools a session runs that
  respect it. `CLAUDE_AIRLOCK_TELEMETRY=1` sends both. The image turns off
  the usage reports of gh and of common frameworks (Next.js, Nuxt, Astro
  and the like) whatever the setting.
- **Without a copy of what it sends.** With `CLAUDE_AIRLOCK_API_LOG=1`
  it is told to write every request to the model and each answer to a
  directory (`OTEL_LOG_RAW_API_BODIES`), which the launcher mounts for
  that session alone and empties as it goes, see
  [The requests to the model](trace.md#the-requests-to-the-model).
  Nothing of it is sent anywhere, and telemetry stays off.
- **Without the connectors of claude.ai.** `ENABLE_CLAUDEAI_MCP_SERVERS=false`
  is set, so the connectors of your account (Gmail, Google Drive and the
  like) are not loaded: they reach your data from inside the sandbox, and
  their tools and instructions take room in every request.
  `CLAUDE_AIRLOCK_CONNECTORS=1` loads them.

## Statusline

For Claude Code's native UI. The statusline of your
`~/.claude/settings.json` works in the sandbox as on the host: the file
its command runs is mounted read-only where the settings name it,
whether it is the program (`~/.claude/statusline.sh`) or the script given
to an interpreter (`bash ~/bin/statusline.sh`).

- It has to be a file in your home directory, named by its full path. A
  command the image has (`npx some-statusline`) needs no mount.
- Only that file is mounted. What it runs has to be in the image (bash,
  `jq`, Python and Node.js are), and anything else it reads in a
  directory mounted with `CLAUDE_AIRLOCK_EXTRA_DIRS_RO`.
- It is not mounted, and the launch says so, when it has the name of a
  secrets file, leads into a directory no session is given, or breaks
  [the rules on links](#links-a-session-could-have-left). A script kept
  in a project and linked to from `~/bin` is mounted while it is there,
  not once a session has made it a link to `~/.aws/credentials`.
- Nor when a session can write your `settings.json`, or could at an
  earlier launch: kept as a link into a directory a session is given,
  or as another name of a file elsewhere (a hard link), now or when an
  earlier session started, or after a session with
  `CLAUDE_AIRLOCK_RW_CONFIG=1`. A session could name any file of your
  home there.
- Only the statusline of `~/.claude/settings.json` on the host is
  mounted, not one a project's settings name.
- It can show the sandbox from the variables a session is started with
  (`env | grep CLAUDE_AIRLOCK_` in a session lists them): the name of the
  container (not set outside the sandbox), the network mode and the
  doors that are open.

[Line mode](line-mode.md) does not run it. It shows its own status above
its prompt, with the effort, and the weekly limit of Fable while that is
the model.

## The check when a session ends

Some files run commands on the host, or are followed by Claude there. They
have to stay writable for git and claude to work, so they are checked
rather than locked: the launcher warns when a session changed one.

- In the project and every extra directory, for git: `.git/config` with
  the files it includes, `.git/info/attributes`, and the git hooks, in
  `.git/hooks` and where a `core.hooksPath` takes them from, set in
  `.git/config`, in `.git/config.worktree` (which `git sparse-checkout`
  has git read), in that of a working tree made from it, or in yours.
  Where that is the top of the working tree (`core.hooksPath = .`) or of
  an extra directory, the files there named as git's hooks are watched
  (`pre-commit` and the others of githooks(5)), not the rest of the
  project. The same for the directory `.git/commondir` points git to,
  and for each working tree made from it (`git worktree add`).
- There too, for Claude: `.claude/settings.json`, `settings.local.json`
  and `.mcp.json` with the scripts they name (a server's `args` among
  them), and the helpers Claude Code runs (`apiKeyHelper`,
  `awsAuthRefresh`, `awsCredentialExport`, `otelHeadersHelper`).
  `CLAUDE.md`, `CLAUDE.local.md` and `AGENTS.md`, with the files they
  have Claude read (`@docs/style.md`). The prompts Claude Code runs by
  itself (`.claude/scheduled_tasks.json`, `.claude/loop.md`), and the
  commands the preview of Claude's desktop app starts the project with
  (`.claude/launch.json`). And the `hooks`, `commands`, `skills`,
  `agents`, `rules`, `output-styles`, `workflows` and `routines` of
  `.claude`.
- In `~/.claude`: the plugins, and what `CLAUDE_AIRLOCK_RW_CONFIG=1` made
  writable.
- Your own git config, `~/.gitconfig` and `~/.config/git/config` with
  the files they include, where a session could write one: it is, or
  leads to, a file of the project or of an extra directory, as dotfiles
  kept in a repository often are, or it has another name elsewhere (a
  hard link). Git on the host runs what it says
  (`core.fsmonitor`, an alias) wherever it is run. And the hooks its
  `core.hooksPath` names, where that is in the project or an extra
  directory: git on the host runs them on a commit in every repository.
  Where several configs set one, git takes the last it reads, a
  repository's own over yours, and all of them are watched. The same
  for the hooks and the config of the directory its `init.templateDir`
  names, which git copies into every repository it makes, and for a
  script one of its commands names by its whole path (`core.pager`,
  `core.editor`, an alias, a credential helper, a filter or a diff
  driver).
- The dotfiles of your home that a session could write the same way:
  `~/.zshrc`, `~/.profile`, `~/.vimrc` or `~/.tmux.conf` as a link to a
  file of the project or of an extra directory, or as another name of
  one. A line added there runs in the next shell, editor or tmux. The
  files directly in your home whose name starts with a dot, not a
  directory that is such a link (`~/.vim`, `~/.config`), nor what is
  below one.

Listed apart, to read before you build, test or commit there:

- What your tools run, anywhere in the project or an extra directory:
  - Makefiles and other build files, `package.json`, `pyproject.toml`,
    `conftest.py`, `Cargo.toml` and `rust-toolchain.toml`,
    `composer.json`, `*.gemspec`, `gradle.properties`, and what `gradlew`
    and `mvnw` fetch and run (`gradle/wrapper`, `.mvn`)
  - what Python runs as it starts: `sitecustomize.py`, and the `.pth`
    files of a `site-packages`
  - what yarn runs for every command: the release `.yarnrc.yml` names
    (`.yarn/releases`), its plugins and `.pnp.cjs`
  - the configuration of a hook manager (`.pre-commit-config.yaml`,
    `.husky`, `lefthook.yml`), and what its hooks have lint-staged and
    commitlint run
  - the Nix files direnv can evaluate for an `.envrc` (`flake.nix`,
    `shell.nix`, `devenv.nix`), and those of mise (`mise.toml`,
    `.mise/config.toml`, `.config/mise/conf.d`)
  - the files a tool takes unasked with one it is given, often kept out of
    git so that no diff shows them: `compose.override.yaml`,
    `lefthook-local.yml`, `mise.local.toml`
  - CI: the workflows of GitHub and the actions of the project they use,
    GitLab's, CircleCI's, a `Jenkinsfile`
  - what runs when an editor opens a file, with no command typed:
    `.vscode` and `*.code-workspace`, `.devcontainer`, `.dir-locals.el`,
    `.zed`, `.helix`, the `.exrc` and `.nvim.lua` of Vim and Neovim, the
    file watchers and run configurations of a JetBrains IDE, and the
    configs of the checkers an editor runs that load code: ESLint,
    Prettier and Stylelint (`eslint.config.js` and its kin, and
    `.eslintrc.json` and its kin, which can name a plugin by its path),
    `.pylintrc`, `mypy.ini`, `.flake8`, `.rubocop.yml`, `.golangci.yml`,
    and `.cargo/config.toml`
  - what a debugger or a REPL runs from the directory it starts in:
    `.pdbrc`, `.irbrc`, `.pryrc`, `.iex.exs`, `.ghci`, `.Rprofile`, and
    `.gdbinit` and `.lldbinit` where they are let
  - what other agents on the host follow and run: `.cursor`, `.codex`,
    `.gemini` and `GEMINI.md`, `.github/copilot-instructions.md`,
    `.windsurf`, `.clinerules`, `.aider.conf.yml`

  Names are matched in any case: on macOS make reads `GNUMAKEFILE` as
  `GNUmakefile`. Not watched: the lock files of package managers, which
  every install a session is asked for rewrites, and what a Makefile
  includes by another name. Review those with `git diff` before you
  install or build.
- Below the top of a project: `CLAUDE.md` and `.claude` of a
  subdirectory, and the config and hooks of a repository there (or one a
  session planted there), with its submodules, as at the top. Also what
  is left to do of a rebase or a cherry-pick: an `exec` line of it runs
  on `git rebase --continue`.

Listed apart, to read before direnv loads them or you run the project:
the files of dotenv and direnv anywhere in the project or an extra
directory, by the names hidden as theirs (`.env`, `.env.local`, `.envrc`,
`.envrc.local`). A session cannot read those there as it starts, and can
make one where there was none: an `.envrc` that did not change loads it
(`dotenv_if_exists .env.local`, `source_env_if_exists .envrc.local`), as
docker compose and the dev servers of frameworks do, and git often
ignores it, so `git status` does not show it. The check never reads
them, it tells one written since by its size and times.

Listed apart too, to read before the next session here:

- What Claude remembers of the project: the `memory` directory next to
  its transcripts in `~/.claude/projects`, and what its agents remember,
  in `.claude/agent-memory` of the project. Every later session is given
  it as your own notes, so something a session read could have it leave
  instructions there for the next ones.
- What the agents remember for every project, in the `agent-memory` of
  the `~/.claude` the sandboxed sessions share: the same, for the
  sessions of every project. Said as a change since the session started,
  as another sandboxed session running meanwhile writes there too.
- What steers the sessions in the config the sandboxed sessions share
  (the `.claude.json` of their `~/.claude`): the MCP servers, for every
  project and for each one, the environment Claude Code gives itself
  (`env`, by the names of the variables that changed), whether Remote
  Control starts with a session (`remoteControlAtStartup`), and the API
  keys it takes without asking (`customApiKeyResponses`,
  `primaryApiKey`). A server is a command, and the environment can name
  another (`BASH_ENV`) or send all that Claude Code says elsewhere
  (`ANTHROPIC_BASE_URL`, `HTTPS_PROXY`): what a session left there
  steers the next session of another project too. Every session rewrites
  the rest of that file, so only these are compared.
- A directory of `~/.claude/projects` that is not the project's own and
  was not there when the session started. A session can make one for a
  project that has none yet, and what it puts there as that project's
  memory is given to that project's next session, and to `claude` on the
  host too. A project first used while the session ran gets one as well,
  so the line says who may have made it.
- The launcher itself, when the session could write its checkout (the
  project is the checkout, holds it, or is mounted next to it): what
  changed in its `bin`, `claude_airlock` and `docker`, which start and
  sandbox the next session, the egress filter's allowlist and the socket
  proxy's rules among them, and anything at the top of the checkout that
  Python would take for a module or a package. The launch says so too.
  Python's compiled modules (`__pycache__`) are not watched, as they
  change without a session's doing: the launcher keeps what it compiles
  with its own records, where no session writes. It runs isolated
  (`python3 -I`), reading none of the `PYTHON` variables an `.envrc` can
  set, so a directory of a project on `PYTHONPATH` is not read.

Each of these names a file however it was changed, and only when its
content is no longer what it was. Not looked into: `node_modules`,
`.venv`, and the working trees of `--worktree`, each the whole project
again. A link to a directory is followed when it leads into the project
or an extra directory, so hooks or skills kept elsewhere there are
watched where git and Claude find them. A link that leads anywhere else
is watched as a link. A directory a session made the check unable to
list is named as one it cannot look into: make, git and Claude still
find a file in it by its name.

Each list names first the files that were there when the session
started, changed or removed, then what the check could not see, then the
new files: an order a session cannot steer. Each part takes no more than
20 lines, the rest counted (`and 5 more new files`), and where files do
not fit, a directory with several is named with how many
(`.claude/commands/ (4000 new files)`), as is one with files in many
directories below it, however deep (`.claude/skills/ (20 new files)`), so
that what a session made any number of in one place leaves a change
elsewhere named. Not where no directory holds some of the new files and
not all: with one new file in each of 21 directories next to a new hook,
the part is cut after 20 lines in the order of the paths, and the hook
can be in the count. So a list not named file by file is kept whole in
`checks` of the launcher's state directory, the last 100 of them, and
the report names its file (`all of them are in`): read that file when a
part ends in a count.

The check is bounded, as a session can write any number of files of any
size. A check of a large project takes a second:

| What | At most |
| --- | --- |
| Files of each watched directory | 5000 |
| Files of what Claude remembers of a project | 1000 |
| Build files | 5000, with 50 000 entries listed of one directory |
| Git directories whose submodules are looked at | 1000, with 200 working trees each |
| Files a git config includes, and files a `CLAUDE.md` has Claude read | 100 each |
| Files and directories of the git directories and watched directories together | 20 000 |
| Runs of git to list a config | 1000 for what git and Claude follow, 1000 for the build files |
| Read | 1 GB for what git and Claude follow, 1 GB for the build files |
| All of the check at one time: directories and entries listed, words of commands and instructions tried as paths | 2 000 000 |
| Settings, instructions and configs as git lists them, read to be parsed | 32 MB |
| Paths kept for the check, with the hash of each | 32 MB of what git and Claude follow, 32 MB of the build files |
| Time | 5 minutes |

Past a bound:

- A git config over 1 MB, or one git lists as more than 4 MB, or one
  past the runs of git, is compared as a file, without the files it
  includes.
- The plugins are not read: up to 100 000 of their files are compared by
  when they changed.
- A file over 64 MB is read that far, and one past what is read in all
  is not read at all. Both are still compared by when they changed.
- What is past a count shows as `the rest`, unwatched, when a session
  made it so. A launch says which are past a count already as the
  session starts. A change there goes unseen, review it yourself.
- Past its 5 minutes the check says it is NOT ALL MADE. Only what both
  looks, as the session started and once it was over, got to is
  compared. Review the rest yourself.

Once a session is over, the launcher collects what was recorded, says
what is worth a look (see
[When a session ends](trace.md#when-a-session-ends)) and makes the
check. Ctrl-C cuts short what it says, never the check, and so does an
error of a recorder or a disk the session filled. Should no terminal be
left to say it to (a window closed, a killed Emacs), a check with
something to say is kept for the next launch to say.

A session that ends without its launcher, a killed terminal say, is
checked by the next launch, of whatever project. That launch first says
whose check it is and which file to remove to be rid of it, and Ctrl-C
there leaves the check for the launch after. If the check fails to run,
the launch says so and goes on, and the next one tries again. A check
that cannot be taken as a session starts ends the launch: no session
starts without one.

Sessions that run side by side, of one project or of several, are
checked together for what both watch: one session could plant a git
hook, a second start with it there, the first take it out and end, and
the second put it back and end, neither having changed it from where it
started. So a change one of them made, or you made meanwhile, is named
when each of them ends, with which other session it may be from (`this
session, or the session claude-api-2 that ran next to it, changed ...`).

## The opt-in doors

Each is off until you switch it on, and each use is noted for `--trace`.

**The SSH agent**, with `CLAUDE_AIRLOCK_SSH_AGENT=1`:

- Opt-in because the agent lets the container authenticate as you to every
  host your keys reach. Loading keys with `ssh-add -c` makes each use ask
  first.
- The session gets a socket of the launcher's in front of the agent. It
  passes on listing the keys and signing with one. Adding or removing
  keys and locking the agent are refused. A session has 16 connections to
  it at most, and one that asks nothing for two minutes is closed.
- On macOS the session gets the agent Docker Desktop exposes, with no
  socket of the launcher's in front of it: its use is not noted, and
  nothing is refused.
- Elsewhere the agent is the one `SSH_AUTH_SOCK` names where the
  launcher runs. Without one, the launch says the session gets no agent.

**The Docker socket**, with `CLAUDE_AIRLOCK_DOCKER_SOCKET` (and the `docker`
feature for the CLI), through
[docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy):

| Value | Allowed | Hidden |
| --- | --- | --- |
| `1` | `docker ps` and `docker logs` | Everything else, container environments included |
| `full` | The same, and the real `docker inspect`, `docker stats` and `docker top`, with the daemon's `info` and `events` | Nothing of the containers: the environment of every one on the host shows, secrets included |

- Writes are blocked in both modes, as a write to the root daemon would
  let the container escape. Each mode has its own rules
  (`docker/docker-socket-proxy.cfg` and
  `docker/docker-socket-proxy-full.cfg`) naming the reads it allows, and
  whatever they do not name is refused: `docker attach`, `cp`, `export`
  and `diff` among them, in `full` too. Command lines and logs can still
  carry secrets.
- The proxy is given the daemon's socket at `/var/run/docker.sock`. A
  daemon that keeps its socket elsewhere, rootless or colima, is not
  reached: the session has no Docker, and the launch says so.
- The proxy runs with all capabilities dropped, `no-new-privileges`, a
  read-only root filesystem, a small tmpfs at `/tmp` and a memory limit,
  on the networks of the sessions of its mode alone. It logs each call,
  a refused one too, and Docker keeps 30 MB of that log at most.

**The egress filter**, with `CLAUDE_AIRLOCK_NET_FILTER=1`:

- The session's network is internal, with no route out. Egress goes
  through a squid sidecar that only allows the domains in
  `docker/allowed-domains.txt`, and external DNS is blackholed. What the
  host listens on is out of reach too, with Docker 28 or later: with an
  older daemon the session reaches the host through its network's
  gateway, and the launch and the start of the session say so
  (`host:reachable`).
- `claude-airlock --net-log` lists the domains it refused, most frequent
  first, the quickest way to find what a project needs.
- An edited allowlist is picked up by the next filtered session, or at once
  with `claude-airlock --net-reload`.
- Nothing gets through the proxy to its own loopback (and 0.0.0.0/8,
  which leads there) or its link (169.254.0.0/16, where a cloud keeps a
  machine's credentials), on the list or not.
- The proxy runs with all capabilities dropped but `SETUID` and
  `SETGID`, which squid gives up root with, `no-new-privileges`, a
  read-only root filesystem and a memory limit. A session holds 256 of
  its connections at once at most, so that the other sessions keep the
  rest, and a connection to a server is closed with the session's it
  was for.
- With `CLAUDE_AIRLOCK_NET_ASK=1` as well, you can allow a host that is
  not on the list, in [line mode](line-mode.md#what-you-type). The proxy
  holds the request, you are asked, and `a` lets it through. Anything
  else refuses it, `y` too: it answers a tool, and what claude asks in
  words, and the session chooses when a host is asked about. Nothing is
  looked up or sent for the host before that.
  - The question names the port (`example.com on port 443 (https)`). An
    answer holds until the session ends, for that host at that port
    alone, not another port of it nor the names under it: what lets its
    HTTPS through lets no SSH through to it. `/hosts forget HOST:PORT`
    takes it back, for the next request to be asked about. The list is
    not changed.
  - Only a public DNS name is asked about. An address, the name of a
    container, a name of `.internal` (where Docker Desktop names the
    host) or one that ends as a session's network does
    (`www.claude-app.net`) is refused at once: put it on the list.
    Letting a name through does not reach a private address it leads to:
    put a host of your own network on the list.
  - No more than 8 hosts of a session wait for an answer at a time:
    one past them is refused at once. A session that has requests wait
    for you holds up no other session's.
  - A session not in line mode has nowhere to ask: its filter refuses as
    without this, and says so when it starts. A request made in the
    first moment of a session, before the launcher knows its address, is
    refused too.

## Known limits

The [README](../README.md#known-limits) has the limits that change how
you use the sandbox. The narrower ones:

- A mount over a file covers one name. Where a directory folds case, as
  the volumes macOS makes do by default and Docker Desktop shares them,
  `.ENV` is the file `.env` under a name with nothing over it. So a
  launch that would hide or protect a file there ends with the file
  named. A directory hidden or protected holds in any case. Keep what a
  session is given on a case-sensitive volume (an "APFS (Case-sensitive)"
  volume, made with Disk Utility), keep files of secrets out of it, or
  set `CLAUDE_AIRLOCK_CASE_FOLDING=1` to launch all the same, which the
  start of the session names among what is open (`case-folding`). A
  directory is taken to fold when that cannot be told.
- Nor does it cover the other names of a file that has more than one (a
  hard link): under another a session is given, it reads a file hidden
  under the one, or writes a file read-only under the one. So the launch
  names each file it hides, protects or mounts read-only of the host
  that has more than one name, with how many: copy it and move the copy
  over it, for it to have a name of its own.
- `~/.claude/plugins` stays writable, as Claude updates plugins itself,
  so a plugin's hook scripts are not protected the way `settings.json`
  is. A change to them is reported when the session ends, not prevented.
- The MCP servers you set up for every project on the host are not in
  the sandbox: they come with tokens, so the config it starts from leaves
  them out. Add the ones you want from inside a session.
- Some of the history of other projects is still there to read: the
  transcripts of a project first used after the session started, the
  paths of the projects you ran in the sandbox (in its `.claude.json`),
  and what Claude Code keeps per session rather than per project (`jobs`,
  its debug log) of the other sandboxed sessions. Those of the host are
  not there.
- The sandboxed sessions of every project share one `.claude.json`. An
  MCP server a session adds there is started by the next session of
  another project, which also starts with the environment a session put
  there, with Remote Control if a session turned it on, and with an API
  key a session approved. The same goes for what the agents remember for
  every project. The launcher says so when the session ends, it does not
  prevent it.
- The filter goes by the name a connection asks the proxy for, and does
  not look into what is then sent over it. A name on the list that is
  served by a network of many sites (npm, PyPI and GitHub's files are)
  leads to that network's addresses, and a session can ask there for
  another site of the same network. Asking for it in the TLS hello is
  flagged in the trace (see
  [What a connection is](trace.md#what-a-connection-is)), asking for it
  inside the encryption is not seen.
- Each session takes a docker network, and docker has addresses for only
  so many (`default-address-pools` in its `daemon.json`, about 30 with
  its defaults, your own networks and the egress filter's among them).
  With all of them taken, a session does not start, and says why.
- Python runs a project's compiled modules (`__pycache__`) in place of a
  module whose time and size they carry, and no diff shows them. A
  session can leave such a file. Remove those directories before you run
  a project's Python on the host after a session you do not trust.
- The launcher runs on the `python3` your `PATH` finds, before a line of
  it can look at where that is. With a project's virtual environment
  activated, that is the project's, which runs what a session left in it
  (a `.pth` file, the program itself) before the launcher's first line,
  and so does a `python3` a session left in a directory of the project
  that comes first on `PATH`. Start the launcher where none is
  activated, with such directories after the system's on `PATH`, or run
  it with a `python3` named by its path
  (`/usr/local/bin/python3 ~/code/claude-airlock/bin/claude-airlock`).
- Claude Code names the directory of a project's transcripts after its
  path, with every character that is not an ASCII letter or digit turned
  into a dash. Two projects whose paths differ only in such characters
  (`my-app` and `my_app`) share one, and a session of either reads what
  the other's sessions said and remember. A name longer than 200
  characters is cut to 200, with a 32-bit hash of the path after it, which a
  session can have a path of its choosing share. For a project whose
  path, as a session knows it, comes to more than 181 characters, the
  directories of its worktrees cannot be told from those of other
  projects whose paths start as its own: they are covered as another
  project's, so a session that enters a worktree that had one before it
  started cannot write its transcript there, and each session says so
  as it ends.
