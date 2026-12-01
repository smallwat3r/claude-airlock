# What the sandbox does

What a session is given and what it is kept from.

## Mounts

- The project and any extra directories, read-write at their host paths.
  Never the home directory, its parents or the filesystem root.
- Some directories are kept out of every session: `~/.ssh`, `~/.gnupg`,
  `~/.claude`, and the launcher's own settings and records
  (`~/.config/claude-airlock`, `~/.local/state/claude-airlock`). Nothing
  in them is mounted, nor a directory that holds them. A session that
  could write those would decide how the next one is sandboxed.
- The launcher's settings are read only where no session writes: the
  config file, `features.txt`, the directory of your features and each
  file of it that is read (a fragment selected, or required by one, and
  what is copied with it into the build). Each can be a link of yours,
  into a dotfiles repository say, but not one that leads into, or
  through a link in, a directory a session can write or could at an
  earlier launch (that repository, once you run a session in it), nor
  into the parts of `~/.claude` a session is given or the launcher's
  records, nor a file with another name elsewhere (a hard link), which
  could be in such a directory. The launch ends instead, `--dockerfile`
  and `--rebuild` too, with the file and where it leads named: keep it
  outside every directory a session is given. It is checked as it is
  read, against the directories remembered from earlier launches, and
  again against those of this launch before the session starts. A
  feature that is not selected is not read, and not checked.
- The programs the launcher runs on the host, `docker`, `git`, `ps` and
  on macOS `security`, are found once, where your `PATH` finds each
  first, and run from there. One that is in, leads into, or goes through
  a link in a directory a session can write or could at an earlier
  launch is refused as the settings are, checked at the same two
  moments: a session could leave a `docker` of its own in a directory of
  the project on `PATH` (direnv's `PATH_add`, `node_modules/.bin`), for
  the launcher to run as you. The launch ends with the program named,
  whatever it was asked but `--help`, rather than the next one on `PATH`
  being run: your shell finds that program too. What those programs
  start by name, docker's credential helpers and plugins, is looked for
  only in the directories of `PATH` that no session can write, and not
  in a relative one, which would be looked for in the project.
- A path to an extra directory that is, or goes through, a link in the
  project (or in another directory a session can write) and leads out of
  it is refused, wherever the path is named from (`~/kit` as a link into
  the project too). A session could have left that link there, to be
  given what it points to next time. The same goes for a directory a
  session could write at an earlier launch but cannot now: the launcher
  remembers the latest 1000 such directories, across all projects, each
  with where it led then. Where one leads now is never asked: a session
  that wrote the directory above it could have made it a link since, to
  `~/.aws`, for that to pass as written. Out of it is out of that
  directory and of every directory given to write at this launch, so a
  link in one project to another, written at an earlier launch but not
  given now, is refused too. And for the project: a launch started in
  such a link (`cd ~/code/app/docs`, where a session of `app` made
  `docs` a link to `~/.aws`) is refused. Start from the directory it
  leads to.
- What a session writes of your `~/.claude` is such a directory too,
  remembered as the others: `plugins`, `projects`, the history with
  `CLAUDE_AIRLOCK_SHARED_HISTORY=1` and the configuration with
  `CLAUDE_AIRLOCK_RW_CONFIG=1`. A link a session left in `plugins`, or in
  `hooks` at a launch with `CLAUDE_AIRLOCK_RW_CONFIG=1`, that leads out
  of it is refused as one in the project is, wherever the path is named
  from: `~/.claude/skills` as your link into a plugin's skills has an
  empty stand-in in its place then. A part that leads where it should
  not is mounted nowhere, see below, and not remembered.
- A path to mount whose way goes through a directory the launcher
  cannot look into is refused, with that directory named: the project,
  an extra directory, a path `CLAUDE_AIRLOCK_PROTECT` protects, and each
  path of the host mounted on its own (see below). A link there is out
  of the launcher's sight, and docker, which resolves the path as root,
  would follow it. A session can take the right to look into a
  directory it writes away, after it left a link there to your home or
  to a key. Make the directory yours to read again (`chmod u+rx`) to
  have the path mounted.
- What the mounts go from and to is checked again right before
  `docker run`: each directory mounted against the rules above and
  against what it was when the mounts were planned, and each directory
  held in place, protected path, hidden file and hidden directory below
  one, a part at a time, for a link or another directory in its place.
  So is each path of the host mounted on its own (the git config, the
  files it includes, a statusline, the parts of your `~/.claude`),
  against what it was when the rules above were asked of it, as it was
  planned: its way has to go through no directory the launcher cannot
  look into, and through the same links to the same place, and what is
  hidden or held in place below it has to be as it was when it was
  found, as each directory of another project's transcripts covered in
  `~/.claude/projects` has to be: swapped for a link, the cover would go
  where the link leads in the session. One that leads into a directory
  a session can write, or could at an earlier launch, has to be the
  same file or directory there as well. A session that runs meanwhile
  and can write there could otherwise swap a directory to be held in
  place for a link to your home, for docker to mount that writable, or
  `~/.gitconfig` or `~/.claude/CLAUDE.md` kept in a dotfiles repository
  for a link to a key, at any time after the rules were asked. Such a
  change ends the launch, with the path named. Docker resolves the
  paths itself after that, so a moment remains in which one can still
  be moved.
- Every mount of the session is checked as one at that moment against
  what makes it the session's to have: a directory it is given, at its
  own path and read-only when given so, a path in one of those or in a
  path of the host mounted on its own, never writable in what is
  read-only there, a path of the host that went through the checks
  above, nothing over a hidden file, or what the launcher gives of its
  own, each of the project or of the session and in its mode: the base
  of `~/.claude`, the history it keeps of the project, never another
  project's, the empty directory that covers and the stand-ins of the
  configuration, read-only, and the session's own drop of
  `CLAUDE_AIRLOCK_API_LOG` and door of the SSH agent, never another
  session's. A mount that is none of these ends the launch before
  `docker run`, with the path named.
- A mount from or to a path that is not UTF-8 ends the launch, with the
  path named, each byte that is not UTF-8 by its number (`M\xfcller`).
  The docker CLI sends the mounts to the daemon as JSON, which changes
  such a name: a `.env` below one would be hidden at a path that is not
  there, and read at its own. A session can make such a name in what it
  is given. Rename or remove it for a session to start.
- Read-only wins. A directory asked for both ways, by `--add-dir` and
  `--add-dir-ro` or their settings, the shared directory too, is mounted
  read-only, whichever came first. The project itself is always
  writable: asking for it read-only is refused. A directory asked for
  read-only that leads into one mounted writable, `~/vendored` as a link
  to a directory of the project or of the shared directory, is
  read-only where it is too, as a path `CLAUDE_AIRLOCK_PROTECT` protects
  is, and the launch says so: the same files would be writable there
  under their own name. A part of your
  `~/.claude` a session would write (`plugins`, `projects`, the shared
  history, the configuration with `CLAUDE_AIRLOCK_RW_CONFIG=1`) that
  leads into, or holds, a directory mounted read-only or a path
  `CLAUDE_AIRLOCK_PROTECT` protects is mounted read-only too, and the
  launch says so.
- A directory mounted inside another stays where it is, the project
  too: in a session, the directories between the two cannot be renamed
  or removed, as with a protected path below.
- `~/.claude` is a directory of the launcher's, shared by the sandboxed
  sessions, not yours. Only parts of your own `~/.claude` are mounted
  into it: the configuration listed below, `plugins` and `projects` (the
  transcripts). The rest (Claude Code's host sessions, jobs, logs) stays
  on the host. Where a session left a link in that directory in the
  place of something mounted there, or a file of another kind, it is
  removed and made anew before the mounts, and the launch says so: a
  mount over a link would go where the link leads. A session can take
  away your right to read, write or enter that directory: the next
  launch ends, naming it and the `chmod u+rwx` that gives it back.
- Each part of your `~/.claude` that is mounted can be a link of yours,
  into a dotfiles repository say, and is mounted while it leads where
  it should. Not one that goes through a link in a directory a session
  can write, or could at an earlier launch, and leads out of it, as with
  the git config below, nor one whose way goes through a directory the
  launcher cannot look into (see above), nor one that leads to a
  directory no session is given (`~/.ssh`, the launcher's settings and
  records) or to your home, nor a file with the name of a secrets file,
  nor what is hidden in a directory a session is given, nor a directory
  that cannot be searched for secrets files or that has a link named as
  one to a file a session would read unhidden (see below). The
  configuration has an empty stand-in in its place then, read-only, and
  the launch says why. What a session writes there (`plugins`,
  `projects`, the shared history, the configuration with
  `CLAUDE_AIRLOCK_RW_CONFIG=1`) ends the launch instead, with it named:
  what the session wrote to a stand-in would be lost.
- The login is shared all the same. The launcher carries it between the
  host and the sandbox while a session runs, so a session starts logged
  in. The login to the account alone is carried. All else Claude Code
  keeps in the same place stays on its own side whatever it is, logins to
  MCP servers and the secrets of their clients, plugin secrets and the
  device's token among them: the host's on the host, a session's in the
  sandbox, and a logout takes the login alone. On macOS, where Claude
  Code keeps the login in the Keychain, the launcher reads it there and
  writes back what a session renews, with `security` as Claude Code does.
  A locked Keychain is left alone, and the session keeps the login it was
  last given. If a session leaves something in place of its login that
  does not read as one, a link, a pipe, a directory, a file too large to
  be one or a login of more than 1536 bytes among them, it is never
  carried to the host, not as a logout either. The host's login is put
  back instead, but over a directory, which the session has to remove
  first. A login refused for its length is said when the session ends.
  While the host's own store is no JSON object, which Claude Code cannot
  read either, nothing is carried either way.
- With `CLAUDE_AIRLOCK_API_LOG=1`, a directory for this session alone at
  `~/.local/state/api-log`, where Claude Code writes what it sends to
  the model. The copy the launcher keeps is in no session.
- `~/.cache` (Go modules, uv, npm) is a Docker volume per project, so one
  session cannot poison another project's dependencies.
  `CLAUDE_AIRLOCK_CACHE=0` makes it a tmpfs of at most 2g instead.
- The git config, read-only: `~/.gitconfig`, and of `~/.config/git` only
  `config`, `ignore`, `attributes` and `templates`, with the files the
  config includes. The rest of `~/.config/git` stays on the host, as
  git's `store` helper keeps passwords in clear text there. The image has
  no gpg, so sign commits on the host before pushing.
- Some git config files are left out, and the launcher says which:
  - An included file that is kept out of every session or named as a
    secrets file, and what that one includes.
  - Any file a config names that is in, or leads into, a directory a
    session can write, or could at an earlier launch. A config kept in a
    repository a session was given can name any file, `~/.aws/credentials`
    too, for the next launch to mount.
  - The config itself, or a file it includes, when it goes through a link
    in such a directory and leads out of it, as with an extra directory.
    `~/.gitconfig` as a link into a dotfiles repository is mounted while
    it leads to the file there, not once a session has made that file a
    link to a key.
- The file your `~/.claude/settings.json` runs as its statusline,
  read-only, when it is in your home directory, see
  [Statusline](#statusline).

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
  change: otherwise a session could move the path aside and make it again
  with other content, for the host to read. A directory mounted from
  inside a protected path is read-only too, however it was asked for, and
  the launch says so. A path that is, or goes through, a link in a
  directory a session can write is refused, as a mount does not hold a
  link and a session could put another in its place. That goes wherever
  the path is named from, `~/kit` as a link into the shared directory
  too. Name the path it leads to instead. A path both protected and
  hidden is hidden.
- **Secrets.** `.env`, `.envrc`, `.netrc` and `.pypirc` files read as
  empty, with the names they take for an environment or as a copy
  (`.env.local`, `.env-production`, `.env_local`, `.envrc.local`,
  `.netrc.bak`), and what editors leave next to them with the same
  content: the backups and auto-saves of Emacs (`.env~`, `.env.~1~`,
  `#.env#`) and the swap files of Vim (`.env.swp`). Templates such as
  `.env.example` stay readable.
  `CLAUDE_AIRLOCK_SHADOW` hides more, by file name globs (`*.pem:.npmrc`).
  Names match in any case, and an accented letter composed or not, as
  macOS takes them for one: `.ENV` and `.Env.local` read as empty too,
  `.ENV.EXAMPLE` stays readable. A file to hide in a directory that
  folds case ends the launch, see [Known limits](#known-limits).
  Not hidden: files under `node_modules` or `.git`, which are not
  searched, and files made after the session started. For a link with
  such a name, the file it leads to is hidden, if it is in a mounted
  directory. That file stays hidden at later launches while it is there,
  link or no link, since a session can remove the link.
  - The launcher keeps such files in `remembered.json` of its state
    directory (`~/.local/state/claude-airlock`), under
    `hidden_through_links`, by the directory each was found in: the
    project, a directory mounted next to it or a part of `~/.claude`.
    Up to 1000 in each, and none is forgotten while it is there: past
    that the launch ends, naming the file and what to remove there.
  - A session can as well leave such a link to a file of yours that
    holds no secrets, and remove it, for the file to read as empty in
    every later session. So each launch says, on one line, how many
    files are hidden only because a link that is gone led to them, with
    the first three. Remove the path of one from `hidden_through_links`
    in `remembered.json` to have it read again, with no launch starting
    meanwhile. Keep the file JSON: one that cannot be read is set aside
    as `remembered.json.unreadable-` and the time, and the launcher ends
    while it is there, naming it, whatever it is asked but `--help`, as
    it reads its settings by what the record keeps. Started anew, it would
    forget the directories a session could write and the files hidden
    for a link it removed. Put it back as `remembered.json` once it is
    mended, or remove it to start anew, with nothing of what it kept.
  - Each directory of your `~/.claude` that is mounted (`skills`,
    `plugins`, the transcripts of the project and the rest) is searched
    the same way, and so are the git `templates`: what is found is
    hidden at its place in the session, `~/.claude/skills/deploy/.env`
    reads as empty. For a link there with such a name, the file it leads
    to is hidden, if it is in that directory, and stays hidden at later
    launches as in a mounted directory. One that leads to a file
    in a mounted directory that is not hidden there keeps the part from
    being mounted, and the launch names the link and the file: the file
    would be read there by its own name. The transcripts of other
    projects are covered, and not searched.
  - Where a part of your `~/.claude` leads into a mounted directory, what
    is hidden there is hidden through it too, as the same files are
    there under another name: through `~/.claude/skills` as a link into
    the shared directory, its `.env` files read as empty, and a
    directory hidden whole there is empty. A file there that is hidden,
    or in a directory hidden whole, is not mounted as a part of
    `~/.claude`. The same where a mounted directory is in a part: with
    `~/.claude/skills` as a link to `~/dotfiles/skills` and the project
    in `~/dotfiles/skills/app`, the project's `.env` files read as empty
    under `~/.claude/skills/app` too.
  - The directories above a hidden file cannot be renamed or removed in a
    session (`Device or resource busy`), in a part of `~/.claude` a
    session writes as in a mounted directory. A session cannot read the
    file, but could otherwise move it under `node_modules`, where the
    next launch would not hide it.
  - A directory the launcher cannot look into for such files, and that a
    session could open, is hidden whole: it is empty and read-only in the
    session, and the launch names it. A session can take away the right
    to list a directory and give it back later. Make it yours to read
    again (`chmod u+rx`) to have it back. Where the directory above it
    is closed by the time it would be hidden, which a running session
    can do, that one is hidden whole instead, and named with it. One
    that is gone or no longer a directory by then ends the launch. Only
    another user's directory, which neither you nor a session can open,
    is left as it is. The project's own directory of transcripts ends
    the launch instead, see below. A part of `~/.claude` that
    cannot be looked into itself is not mounted, see
    [Mounts](#mounts). One it cannot look into for another reason, a
    path deeper than the system takes for one, ends the launch, with it
    named: docker could not mount anything there either.
  - More than 1000 such files and directories, those hidden in or
    through `~/.claude` among them, or more than 2000 directories held
    above them in the mounted directories, or 2000 more in the parts of
    `~/.claude`, end the launch, with one of them named, and with how
    many of them are hidden only because `remembered.json` names them.
    Each is a mount of its own, and docker takes only so many.
- **The history of other projects.** Their transcripts are covered by
  empty directories, not those of the project's git worktrees, which are
  its own. The prompt history, the paste cache and the file
  history are kept per project, so `claude` on the host cannot rewind the
  files of a session run in the sandbox. A project's prompt history
  starts from the host's latest lines of it, those in its last 64 MB.
  `CLAUDE_AIRLOCK_SHARED_HISTORY=1` shares it all again. The launch ends
  when there are more than 2000 directories of other projects to cover,
  or when it cannot list `~/.claude/projects`. A session can make that
  directory unlistable, so the next one would start with none covered.
  Make it yours to list again (`chmod u+rwx`) to have it back. The
  launch ends too when `~/.claude/projects`, or the project's own
  directory of transcripts there or one of its worktrees', is not a
  directory you can list, write and go into, or a link or a file is in
  the place of the project's own, with it named: a session can make it
  so, and the next one would keep no transcript, for the launcher to
  copy and `--trace` to read. Make it yours to use again
  (`chmod u+rwx`), or move what is in its place aside.
- **What Claude Code keeps of other sessions.** `~/.claude/shell-snapshots`,
  `session-env`, `sessions` (the sessions that run, each with the token
  another reaches it by) and `teams` (the mailboxes of the agents of a
  team, which a team of another project would share by its name) are
  each session's own, empty and gone with it.
- **What Claude Code keeps in `~/.local/state/claude`.** A session has
  its own directory there, empty and gone with it. The host's is shared
  by every project, and nothing in it is a session's to read.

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
  pipes included, as many as the record of what ran looks through to find
  which process holds a connection (see
  [What ran](trace.md#what-ran)). Far more than Claude Code and the tools
  of a session need, a build or a server under load that keeps thousands
  open included.
- What a session installs in `~/.cache` (`uv tool install`,
  `uv python install`, `go install`)
  comes last in `PATH`. The cache outlives the session, and a command left
  there cannot stand in for one of the image.
- Writable space is the mounts, the cache volume and a few size-capped
  tmpfs (`/tmp`, `~/.config`, `~/.local/state/claude`).
- Each session has a docker network of its own, made when it starts and
  removed when it is over. No session reaches another by name or by
  address, whether of another project or of the same one: a dev server,
  a debugger or a notebook one runs is out of reach of the others. The
  only other containers on its network are the proxies it is given, the
  egress filter and the Docker socket proxy.
- What the launcher removes is its own by a label, never by a name alone:
  the session's container by a label with the launch's name and process,
  a network of the session's name only when a launcher that is gone left
  it. A container or a network of yours that has the name is left as it
  is, and a launch that would need the network refused.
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
registered under. This also works when gVisor is the daemon's default
runtime. When Docker does not answer, the runtime is taken for Docker's
own and the launch says so: under gVisor what follows is then wrong. At
each launch it prints what differs from Docker's own runtime:

- **`--network=host` is required.** By default gVisor uses its own network
  stack, which cannot reach Docker's resolver. No name resolves, so access
  by name, the egress filter and the socket proxy all fail. With
  `--network=host` gVisor uses the host's network stack instead. The
  session still has its own network namespace. The cost is that the
  network stack of the host's kernel is exposed to the session again. The
  rest of the kernel is not.
- **`--host-uds=open` is required for the SSH agent**, as the agent is
  reached through a socket of the host. Without it, a session that asks
  for the agent is refused.
- **`--pod-init-config` is required to record processes.** A sidecar
  that joins the session sees only gVisor's kernel process, and the
  launcher runs no watcher inside the session. Instead gVisor reports
  what runs (its runtime monitoring) to a socket the launcher listens on
  for the session: each program started, each connection with the
  process that made it, and each secrets file opened. As it is reported,
  not looked for, a process that lives a moment and a file opened and
  closed at once are seen too. gVisor reads the file when a sandbox is
  made, so the launcher writes its session's socket into it and holds it
  until the session runs, other launchers wait meanwhile. What gVisor
  cannot send in time is retried, which slows the session a little, then
  dropped and counted. Without the argument, processes are not recorded.
  The capture, the egress filter and the records of the SSH agent and
  Docker socket work as under Docker's own runtime.
- **Memory and CPU use are still recorded.** The launcher reads them from
  the cgroup of the container, with the time the session waited for
  memory, CPU or disk. The process count, the use of each tmpfs, the
  largest process and those that used the most CPU are not available:
  nothing is run inside the session to read them. This needs the daemon
  to run on the same host and to use cgroup version 2.
- **A session that reaches its memory limit is ended as a whole.** Under
  Docker's own runtime the kernel ends one process. Under gVisor the
  host's kernel sees a single program, gVisor itself.
- **The process limit is an estimate.** The host counts gVisor's own
  threads: a few dozen, plus two to three for each process of the
  session, more for processes that start and end fast. gVisor keeps them
  once a process has ended, so the count only grows, up to what the
  busiest moment of the session took. The launcher gives Docker four
  times `CLAUDE_AIRLOCK_PIDS` plus 128, so a session has room for at
  least as many processes as the setting says. A session that reaches
  that limit is also ended as a whole, with an exit status of 2. The
  launcher says so when the session is over, and `--trace` shows it.
  Raise `CLAUDE_AIRLOCK_PIDS` if that happens to a session that was not
  running away.
- **The session is told.** Nothing in it fails first at a limit, so it
  cannot find out by itself. It is told that it runs on gVisor, and to
  keep its builds and tests to a few jobs (`docker/CLAUDE-airlock.md`).

## How Claude Code is started

- **Without asking.** Claude Code is started with
  `--dangerously-skip-permissions`: the container is what keeps a session
  from the host. `CLAUDE_AIRLOCK_ASK=1` has it ask as it does outside the
  sandbox, and a `--permission-mode` of your own is left alone.
- **On Opus at high effort.** Claude Code is started with `--model=opus`
  and `--effort=high`. `CLAUDE_AIRLOCK_MODEL` and `CLAUDE_AIRLOCK_EFFORT`
  choose others, and an empty value leaves the choice to Claude Code.
  They are passed as arguments because `claude --print`, which
  [line mode](line-mode.md) runs, takes no `effortLevel` from
  `settings.json`. A `--model` or `--effort` of your own is left alone.
- **Without telemetry.** `DISABLE_TELEMETRY=1` and
  `DISABLE_ERROR_REPORTING=1` are set, so it sends no usage events and no
  crash reports. `CLAUDE_AIRLOCK_TELEMETRY=1` sends both. `DO_NOT_TRACK=1`
  is set with them, for the tools a session runs that respect it. The
  image turns off the usage reports of gh and of common frameworks
  (Next.js, Nuxt, Astro and the like) whatever the setting.
- **Without a copy of what it sends.** With `CLAUDE_AIRLOCK_API_LOG=1`
  it is told to write every request to the model and each answer to a
  directory (`OTEL_LOG_RAW_API_BODIES`). The launcher mounts it for that
  session alone and empties it as it goes, see
  [The requests to the model](trace.md#the-requests-to-the-model).
  Nothing of it is sent anywhere, and telemetry stays off.
- **Without the connectors of claude.ai.** `ENABLE_CLAUDEAI_MCP_SERVERS=false`
  is set, so the connectors of your account (Gmail, Google Drive and the
  like) are not loaded. They reach your data from inside the sandbox, and
  their tools and instructions take room in every request.
  `CLAUDE_AIRLOCK_CONNECTORS=1` loads them.

## Statusline

For Claude Code's native UI. The launcher has no statusline of its own
and adds none: the one in your `~/.claude/settings.json` works in the
sandbox as on the host. The file its command runs is mounted read-only
where the settings name it, whether it is the program
(`~/.claude/statusline.sh`) or the script given to an interpreter
(`bash ~/bin/statusline.sh`):

- It has to be a file in your home directory, named by its full path.
  A command the image has (`npx some-statusline`) needs no mount.
- Only that file is mounted. What it runs has to be in the image (bash,
  `jq`, Python and Node.js are), and anything else it reads in a
  directory mounted with `CLAUDE_AIRLOCK_EXTRA_DIRS_RO`.
- It is not mounted, and the launch says so, when:
  - it has the name of a secrets file (`.env`, `.netrc`)
  - it leads into a directory no session is given: `~/.ssh`, `~/.gnupg`,
    the launcher's settings or its records
  - it goes through a link in a directory a session can write, or could
    at an earlier launch, and leads out of it. A script kept in a project
    and linked to from `~/bin` is mounted while it is there, not once a
    session has made it a link to `~/.aws/credentials`.
- Only the statusline of `~/.claude/settings.json` on the host is
  mounted, not one a project's settings name.
- It can show the sandbox from the variables a session is started with,
  `env | grep CLAUDE_AIRLOCK_` in a session lists them: the name of the
  container (not set outside the sandbox), the network mode and the
  doors that are open.

[Line mode](line-mode.md) does not run it. It shows its own status above
its prompt, from what it knows of the session, with the effort, and the
weekly limit of Fable while that is the model.

## The check when a session ends

Some files run commands on the host, or are followed by Claude there. They
have to stay writable for git and claude to work, so they are checked
rather than locked: the launcher warns when a session changed one.

- In the project and every extra directory, for git: `.git/config` with
  the files it includes, `.git/info/attributes`, and the git hooks, in `.git/hooks` and where
  its `core.hooksPath` or yours has git take them from, set in
  `.git/config`, in `.git/config.worktree` (which `git sparse-checkout`
  has git read) or in that of a working tree made from it. When that is the
  top of the working tree (`core.hooksPath = .`) or of an extra
  directory, the files there named as git's hooks are watched
  (`pre-commit` and the others of githooks(5)), not the rest of the
  project. Also those of the directory
  that `.git/commondir` points git to instead of its own, and of each
  working tree made from it (`git worktree add`), whose own `commondir`
  can point elsewhere too.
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
- Your own git config, `~/.gitconfig` and `~/.config/git/config`, with
  the files they include, where a session could write one: it is, or
  leads to, a file of the project or of an extra directory, as dotfiles
  kept in a repository often are. Git on the host runs what it says
  (`core.fsmonitor`, an alias) wherever it is run. And the hooks its
  `core.hooksPath` names, of it or of the files it includes, where that
  is in the project or an extra directory, or is one: git on the host
  runs them on a commit in every repository. A path that starts with
  `~/` is in your home, and a relative one is that directory of each
  repository the check finds, at the top and below it, as git takes it
  from the top of the working tree it commits in. Where several configs
  set one, git takes the last it reads, a repository's own over yours,
  and all of them are watched.

Listed apart, to read before you build, test or commit there:

- What your tools run, anywhere in the project or an extra directory:
  - Makefiles and other build files, `package.json`, `pyproject.toml`,
    `conftest.py`, `Cargo.toml` and `rust-toolchain.toml`,
    `composer.json`, `*.gemspec`, `gradle.properties`, and what `gradlew`
    and `mvnw` fetch and run (`gradle/wrapper`, `.mvn`)
  - what yarn runs for every command: the release `.yarnrc.yml` names
    (`.yarn/releases`), its plugins and `.pnp.cjs`
  - the configuration of a hook manager (`.pre-commit-config.yaml`,
    `.husky`, `lefthook.yml`), and what its hooks have lint-staged and
    commitlint run
  - `.envrc` and the Nix files direnv can evaluate for it (`flake.nix`,
    `shell.nix`, `devenv.nix`), and those of mise (`mise.toml`,
    `.mise/config.toml`)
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
  every install and update a session is asked for rewrites, and whose
  packages run on an install you type, nor what a Makefile includes by
  another name. Review those with `git diff` before you install or build.
- Below the top of a project: `CLAUDE.md` and `.claude` of a
  subdirectory, and the config and hooks of a repository there (or one a
  session planted there), with its submodules and the hooks its
  `core.hooksPath` names, as at the top. Also what is left to do of a
  rebase or a cherry-pick: an `exec` line of it runs on
  `git rebase --continue`.

Listed apart too, to read before the next session here:

- What Claude remembers of the project: the `memory` directory next to
  its transcripts in `~/.claude/projects`, and what its agents remember,
  in `.claude/agent-memory` of the project. A session writes there when
  you tell it something to keep, and every later session is given it as
  your own notes. Something a session read could have it leave
  instructions there for the next ones.
- What the agents remember for every project, in the `agent-memory` of
  the `~/.claude` the sandboxed sessions share. The same as above, for
  the sessions of every project: said as a change since the session
  started, as another sandboxed session running meanwhile writes there
  too.
- What steers the sessions in the config the sandboxed sessions share
  (the `.claude.json` of their `~/.claude`): the MCP servers, both those
  for every project and those for each one, the environment Claude Code
  gives itself (`env`, by the names of the variables that changed),
  whether Remote Control starts with a session
  (`remoteControlAtStartup`), and the API keys it takes without asking
  (`customApiKeyResponses`, `primaryApiKey`). A server is a command, and
  the environment can name another (`BASH_ENV`) or send all that Claude
  Code says elsewhere (`ANTHROPIC_BASE_URL`, `HTTPS_PROXY`): what a
  session left there steers the next session of another project too, in
  that project's sandbox. Only these are compared, every session
  rewrites the rest of that file.
- A directory of `~/.claude/projects` that is not the project's own and
  was not there when the session started. A session is kept out of the
  other projects' directories that exist, but can make one for a project
  that has none yet. What it puts there as that project's memory is given
  to that project's next session, and to `claude` on the host too. A
  project first used while the session ran gets one made for it as well,
  so the line says who may have made it.
- The launcher itself, when the session could write its checkout: the
  project is the checkout, holds it, or is mounted next to it. What
  changed in its `bin`, `claude_airlock` and `docker` starts and
  sandboxes the next session, including the egress filter's allowlist and
  the socket proxy's rules. The launch says so too. Not watched: Python's
  compiled modules (`__pycache__`), which change without a session's
  doing. The launcher does not run those either, it keeps what it
  compiles with its own records, where no session writes. Watched too:
  anything at the top of the checkout that Python would take for a module
  or a package, where the launcher finds its own. One with the name of a
  standard library module is not run, as the launcher looks there last.
  Nor is one a directory of a project on `PYTHONPATH` holds, as an
  `.envrc` can set it: Python runs the launcher isolated
  (`python3 -I`), reading none of the `PYTHON` variables of the
  environment.

All of these name a file however it was changed, by a command or an
edit, and only when its content is no longer what it was. Not looked
into: `node_modules`, `.venv`, and the working trees of `--worktree`, each
the whole project again. A directory the check cannot list is named as
one it cannot look into, when a session made it so: make, git and Claude
still find a file in it by its name. A link to a directory is followed
when it leads into the project or an extra directory, so hooks or skills
kept elsewhere in the project, or in a dotfiles repository that is the
project, are watched where git and Claude find them. A link that leads
anywhere else is watched as a link.

Each list names what changed in an order a session cannot steer: first
the files that were there when it started, changed or removed, then what
the check could not see (a directory past a count, or one it cannot look
into), then the new files. Each of those parts takes no more than 20
lines, the rest counted (`and 5 more new files`), and where the files do
not fit, a directory with several is named with how many
(`.claude/commands/ (4000 new files)`): a session can make any number of
files, and the one change that matters is still named.

The check is bounded, as a session can write any number of files of any
size. It watches at most 5000 files of each watched directory, 1000 of
what Claude remembers of a project, 5000 build files, the submodules of
1000 git directories, 200 working trees of each, 100 files a git config
includes and as many a `CLAUDE.md` has Claude read. Those counts
multiply, a session can give each submodule working trees with hooks, so
of the git directories and the watched directories together it looks at
no more than 20 000 files and directories, and runs git no more than
1000 times to list a config, for what git and Claude follow and again
for the build files. A directory reached by several paths is listed
once, and git lists a config once. It reads at most 1 GB for what git and
Claude follow, and as much again for the build files.

Those counts bound each kind of look, not all of them together: the same
two files linked into a thousand directories are a thousand settings
files whose commands are split into words, each word tried as a path. So
all of the check at one time, as a session starts or once it is over, is
one budget of work, counted the same both times: no more than 2 000 000
directories and entries listed and words of commands and instructions
tried, and no more than 32 MB of settings, instructions and what git
lists of configs read to be parsed. Looking for build files it lists no
more than 50 000 entries of one directory. What it found within that is
compared as ever. And it takes no more than 5 minutes, a backstop no
project comes near: the check of a large one takes a second. Beyond
that:

- A git config over 1 MB, or one git lists as more than 4 MB, is compared
  by its content as a file, and so is one past the runs of git, without
  the files it includes.
- The plugins, thousands of files as they come, are not read: up to
  100 000 of them are compared by when they changed.
- What is past a count shows as `the rest`, unwatched, when a session
  made it so, and so does a watched directory with more entries, or more
  directories below it, than the count, and what is past the work of the
  check. A launch says which are past a count already as the session
  starts. A change there goes unseen, review it yourself.
- A file over 64 MB is read that far, and one past the total that is read
  is not read at all. Both are still compared by when they changed.
- Past its 5 minutes the check says it is NOT ALL MADE, as the session
  starts or once it is over. A clock does not stop the two looks at the
  same place, so what one of them did not get to is taken neither for a
  change nor for none: only what both looked at is compared. Review the
  rest yourself.

Once a session is over, the launcher collects what was recorded, says
what is worth a look of the session (see
[When a session ends](trace.md#when-a-session-ends)) and makes the check.
Ctrl-C then cuts short what it says, `--trace` has all of it, and never
the check, which it says is always made. So does an error of a recorder
on its way out, or a disk the session filled: what is said of the
session goes, the check is made. And should what the launcher says find
no terminal any more (a window closed, a killed Emacs that sent no
hangup), a check with something to say is kept, for the next launch to
say it.

A session that ends without its launcher, a killed terminal say, is
checked by the next `claude-airlock` launch instead, of whatever project.
That launch first says whose check it is, what it looks at, and which
file to remove to be rid of it: Ctrl-C there leaves the check for the
launch after. If that check fails to run, the launch says so and goes on,
and the launch after it tries again. A check that cannot be taken as a
session starts ends the launch, saying why: no session starts without
one.

Sessions that run side by side, of one project or of several, are checked
together for what both watch. A session's check goes back to where the
check of each still running when it started began, and of each kept that
could not be run: one session could plant a git hook, the second start
with it there, the first take it out and end, and the second put it back
and end, with neither having changed it from where it started. So a
change one of them made, or you made meanwhile, is named when each of
them ends, and the line says which other session it may be from (`this
session, or the session claude-api-2 that ran next to it, changed ...`).
What only one of them watches, the memory of its own project, is its
own.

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

**The Docker socket**, with `CLAUDE_AIRLOCK_DOCKER_SOCKET` (and the `docker`
feature for the CLI), through
[docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy):

| Value | Allowed | Hidden |
| --- | --- | --- |
| `1` | `docker ps` and `docker logs` | Everything else, container environments included |
| `full` | The same, and the real `docker inspect`, `docker stats` and `docker top`, with the daemon's `info` and `events` | Nothing of the containers: the environment of every one on the host shows, secrets included |

Writes are blocked in both modes, as a write to the root daemon would let
the container escape. Each mode has its own rules
(`docker/docker-socket-proxy.cfg` and `docker/docker-socket-proxy-full.cfg`)
naming the reads it allows, and whatever they do not name is refused:
`docker attach`, `cp`, `export` and `diff` among them, in `full` too.
Command lines and logs can still carry secrets.

The proxy is given the daemon's socket at `/var/run/docker.sock`. A
daemon that keeps its socket elsewhere, rootless or colima, is not
reached: the session has no Docker, and the launch says so. It runs with
all capabilities dropped, `no-new-privileges`, a read-only root
filesystem, with a small tmpfs at `/tmp` for the config its image
renders from the rules, and a memory limit sized from the connections
its rules let it take. It logs each call, a refused one too, and Docker
keeps 30 MB of that log at most, the oldest let go of, as it does of the
egress filter's output. It is on the networks of the sessions of its mode
alone.

**The egress filter**, with `CLAUDE_AIRLOCK_NET_FILTER=1`:

- The session's network is internal, with no route out. Egress goes
  through a squid sidecar that only allows the domains in
  `docker/allowed-domains.txt`, and external DNS is blackholed. What the
  host listens on is out of reach too. That takes Docker 28 or later:
  with an older daemon the session reaches the host through its network's
  gateway, the launch says so and the start of the session names it
  among what is open (`host:reachable`). A daemon that does not give its
  version is asked for a network without the host, and the launch is
  refused when it does not make one.
- The proxy is on the network of each filtered session, and on the
  default bridge for its way out. It runs with all capabilities dropped
  but `SETUID` and `SETGID`, which squid gives up root with,
  `no-new-privileges`, a read-only root filesystem with small tmpfs for
  its pid file, its state and temporary files, and a memory limit sized
  from the connections its config lets it hold.
- Of those, a session holds 256 at once at most, with the connection to
  a server each one has a quarter of what the proxy can hold: a
  connection past them is closed as it is made, and the other sessions
  keep the rest. A
  connection to a server is closed with the session's it was for, none
  is kept for later.
- `claude-airlock --net-log` lists the domains it refused, most frequent
  first, the quickest way to find what a project needs.
- An edited allowlist is picked up by the next filtered session, or at once
  with `claude-airlock --net-reload`.
- Nothing gets through the proxy to its own loopback (and 0.0.0.0/8,
  which leads there) or its link (169.254.0.0/16, where a cloud keeps a
  machine's credentials), on the list or not.
- With `CLAUDE_AIRLOCK_NET_ASK=1` as well, you can allow a host that is
  not on the list, in [line mode](line-mode.md#what-you-type). The proxy
  holds the request, you are asked, and `a` lets it through. A `y`
  refuses it, as anything else does: it answers a tool, and what claude
  asks in words, and the session chooses when a host is asked about.
  Nothing is looked up or sent for the host before that.
  - The question names the port (`example.com on port 443 (https)`). What
    lets it through is for that host at that port alone, not another port
    of it nor the names under it: what lets its HTTPS through lets no SSH
    through to it.
  - An answer holds until the session ends, the list is not changed.
  - No more than 8 hosts of a session wait for an answer at a time, nor
    more than 8 of its requests in each of the proxy's two helpers, which
    hold 64 requests of all sessions: one past them is refused at once.
    A session that has requests wait for you holds up no other session's.
  - Only a public DNS name is asked about, never an address or the name
    of a container, which Docker's resolver answers for each on the
    proxy's networks: bare, as a session's capture
    (`claude-app.capture`), or with its network after it
    (`claude-app.claude-app.net`). Nor a name of `.internal`, where
    Docker Desktop names the host (`host.docker.internal`). Those are
    refused at once, and so is a public name that ends as a network's
    does (`www.claude-app.net`): put it on the list. Letting a name
    through does not reach a private address it leads to: put a host of
    your own network on the list.
  - A session not in line mode has nowhere to ask: its filter refuses as
    without this, and says so when it starts. A request made in the first
    moment of a session, before the launcher knows its address, is
    refused too.

## Known limits

The [README](../README.md#known-limits) has the limits that change how
you use the sandbox. The narrower ones:

- A mount over a file covers one name. Where a directory folds case, as
  the volumes macOS makes do by default and Docker Desktop shares them,
  `.ENV` is the file `.env` under a name with nothing over it. So a
  launch that would hide a file there, or protect one with
  `CLAUDE_AIRLOCK_PROTECT`, ends with the file named: a session would
  read the one, or write the other, under another case of its name. A
  directory hidden or protected holds in any case. Keep what a session
  is given on a case-sensitive volume (an "APFS (Case-sensitive)"
  volume, made with Disk Utility), keep files of secrets out of it, or
  set `CLAUDE_AIRLOCK_CASE_FOLDING=1` to launch all the same, which the
  start of the session then names among what is open (`case-folding`).
  Each directory is asked whether it folds by another case of a name in
  it, not by the system it is on, and is taken to fold when that cannot
  be told.
- Nor does it cover the other names of a file that has more than one
  (a hard link). Under another a session is given, it reads a file
  hidden under the one, and writes a file read-only under the one,
  wherever that other is, which cannot be told. So the launch names each
  file it hides, protects with `CLAUDE_AIRLOCK_PROTECT` or mounts
  read-only of the host (the configuration of `~/.claude`, the git
  config) that has more than one name, with how many: copy it and move
  the copy over it, for it to have a name of its own.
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
  session can leave such a file. The launcher does not run its own from
  there, but your tools still do: remove those directories before you run
  a project's Python on the host after a session you do not trust.
- The launcher runs on the `python3` your `PATH` finds, before a line of
  it can look at where that is. With a project's virtual environment
  activated, that is the project's, which runs what a session left in it
  (a `.pth` file, the program itself) before the launcher's first line.
  So does a `python3` a session left in a directory of the project that
  comes before your own `python3` on `PATH`. Start the launcher where
  none is activated, with such directories after the system's on `PATH`,
  or run it with a `python3` named by its path
  (`/usr/local/bin/python3 ~/code/claude-airlock/bin/claude-airlock`).
- Claude Code names the directory of a project's transcripts after its
  path, with every character that is not an ASCII letter or digit turned
  into a dash (two for one past the Basic Multilingual Plane). Two
  projects whose paths differ only in such characters (`my-app` and
  `my_app`) share one, and a session of either reads what the other's
  sessions said and remember. A name longer than 200 characters is cut to
  200 with a 32-bit hash of the path after it, which a session can have a
  path of its choosing share. For a project whose path, as a session knows
  it, comes to more than 181 characters, the directories of its worktrees
  cannot be told from those of other projects whose paths start as its
  own: they are covered in its sessions as another project's, so a
  session that enters a worktree that had one before it started cannot
  write its transcript there, and each session says so as it ends.
