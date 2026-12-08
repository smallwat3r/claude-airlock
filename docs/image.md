# The image

The image is built from three parts in `docker/`, in this order:
`base.Dockerfile` (what Claude Code needs, plus git, gh, Python with uv,
Node.js and a C toolchain), the features you select, then
`tail.Dockerfile`.

## Features

Each feature is one Dockerfile fragment in `docker/features/`. Some have a
directory of the same name, with files the fragment copies in.

| Feature | Adds |
| --- | --- |
| `ble` | tshark and scapy, for offline analysis of BLE captures |
| `cad` | OpenSCAD, admesh |
| `cpp` | cmake, clangd |
| `docker` | Docker CLI, for `CLAUDE_AIRLOCK_DOCKER_SOCKET` |
| `docs` | pandoc, poppler-utils, qpdf, gnuplot |
| `docx` | Word documents: the `docx` npm package, which a script anywhere can `require`, LibreOffice Writer without its GUI (`soffice`, to render a document to PDF or convert a `.doc`) with stand-ins for the fonts Word uses, and the Python lxml and defusedxml. What the docx skill of Claude Code works with. Brings in `docs` for pandoc and pdftoppm |
| `excalidraw` | `excalidraw-export`, which renders an [Excalidraw](https://excalidraw.com) scene to PNG or SVG offline, and takes the scene back out of one. Brings in `playwright` for its headless Chromium |
| `font` | fontforge, fonttools, ttfautohint, woff2, fontconfig and the common monospace fonts (DejaVu Sans Mono, Liberation Mono, Noto Mono, JetBrains Mono, Fira Code, Hack, Inconsolata, Anonymous Pro, Courier Prime, Mononoki, Go Mono) |
| `go` | Go, gopls |
| `kicad` | KiCad 9 with `kicad-cli`, the pcbnew Python module and the symbol and footprint libraries |
| `loadtest` | wrk, hey, for HTTP load testing |
| `media` | ffmpeg, ImageMagick, webp |
| `playwright` | Playwright (Python) with headless Chromium |
| `python` | mypy, ruff, black, pytest, ipython, pyright (Python 3 and uv are already in the base) |
| `reverse` | gdb-multiarch, binutils-multiarch, strace, ltrace (not on arm64), binwalk, squashfs-tools, xxd and the Python capstone, lief, pyelftools libraries |
| `rosbag` | mcap CLI, sqlite3 CLI and the Python rosbag libraries |
| `shell` | shellcheck, shfmt |
| `terraform` | Terraform, terraform-ls |
| `typescript` | typescript-language-server, `tsc` 6 |
| `typst` | Typst |

With no selection, every feature is built, which is large. Select a
subset in one of two ways. The environment variable wins over the file:

```
export CLAUDE_AIRLOCK_FEATURES="go typst"       # space or comma separated, empty for none

mkdir -p ~/.config/claude-airlock
printf 'go\ntypst\n' > ~/.config/claude-airlock/features.txt   # one per line, # for comments
```

## A feature of your own

Put a fragment in `~/.config/claude-airlock/features/NAME.Dockerfile`.
The name is lowercase letters, digits, `-` and `_`. The fragment runs as
root after the base, so `apt-get install` works. A file there with the
name of a bundled feature replaces it. It goes into the one Dockerfile as
it is, so it has no `FROM`: that would start a stage of its own, which
the features after it and the hardening of `tail.Dockerfile` would build
on in the place of the base.

```dockerfile
# claude-feat: sqlite
# claude-feat-md: sqlite3 CLI
RUN apt-get update \
    && apt-get install -y --no-install-recommends sqlite3 \
    && rm -rf /var/lib/apt/lists/*
```

The comment lines the launcher reads:

| Line | Says |
| --- | --- |
| `# claude-feat: NAME` | The feature's name, for whoever reads the fragment. The launcher takes the name from the file |
| `# claude-feat-md: ...` | What it adds, one line per bullet. These go into the image's system-level CLAUDE.md, so Claude knows exactly what is installed |
| `# claude-feat-requires: other ...` | Features it needs, space separated. Selecting this one builds them too |
| `# claude-feat-lsp: {...}` | The language servers it installs, as a JSON object like the `lspServers` of a Claude Code plugin (see `docker/features/go.Dockerfile`) |

A fragment can copy files from a `NAME` directory next to it, as
`COPY NAME/file ...`. Name its Python packages in a `requirements.in`
there, and `update-pins.py` locks them into a `requirements.txt` beside
it. Install that with `--require-hashes`, as the bundled features do (see
`docker/features/python.Dockerfile`). Its npm packages go in a
`package.json` there, locked into a `package-lock.json` beside it, and
installed with `npm ci --ignore-scripts` (see
`docker/features/docx.Dockerfile`).

## Language servers

The launcher turns the `claude-feat-lsp` lines into one plugin, builds it
into the image and starts `claude` with it. So a session has
go-to-definition and find-references for the languages of its image,
without a plugin enabled on the host. The `python`, `go`, `cpp`,
`typescript` and `terraform` features have one.

## Rebuilds and pins

- The image tag is a hash of what the image is built from: the generated
  Dockerfile, the CLAUDE.md, the files of the feature directories and of
  `docker/claude-code`, and your home path. Changing any of them rebuilds on the next start, and
  each feature set keeps its own image.
- Every image the launcher builds has the label `claude-airlock.image`,
  the tag it was built as its value.
- Old images pile up, several GB each. `claude-airlock --prune` removes
  all of the launcher's but the one your settings ask for now: those of
  its repository, and those with its label that have no tag left. A tag
  you gave one in a repository of your own is left alone. One a
  container still uses is kept, and docker's reason said. Docker's build
  cache, and untagged images without the label, are for
  `docker builder prune` and `docker image prune`.
- `claude-airlock --rebuild` builds the image again without the layer
  cache. The tag moves to the new image, and the one before it is
  removed where no container uses it, said either way.
- Images and downloads are pinned by digest or checksum. Claude Code's
  auto-updater is off, so to upgrade you refresh the pins. This needs uv
  and npm on the host, and covers your own features too, which it reads
  as they are, without the launcher's checks of [links a session could
  have left](sandbox.md#links-a-session-could-have-left):

```
docker/update-pins.py
```

- A run prints each pin it moves, with its old and new value. It writes
  nothing when one moved as a pin is there to catch: a checksum or a
  digest that moved while its version stayed, the key of an apt
  repository, a version that went down, a locked package whose checksums
  moved at the same version (a file added to a release among them). An
  image's digest counts under a tag of one release, such as `0.13.8`,
  not under one that moves with each release, such as `latest` or
  `26-bookworm-slim`. The run names each with its old and new value.
  Check it where it is published, then take it as the run says:
  `docker/update-pins.py --take NAME=VALUE`, or
  `make pins TAKE='NAME=VALUE ...'`, which `make upgrade` passes on too.
- A download that fails, or an answer that is not what was asked for,
  ends the run in one line naming the URL, with nothing written.
- The Python packages of a feature are locked in the `requirements.txt`
  of its directory, with everything they depend on, by version and file
  hash, for the image's Python (Debian's), and installed with
  `--require-hashes`. `update-pins.py` makes the lock anew with uv, only
  moving a package to a version that runs on that Python.
- Every npm package is locked the same way, with what it depends on, by
  version and checksum, in a `package-lock.json`: a feature's in its
  directory (`excalidraw`, `docx`, pyright in `python`, TypeScript and
  its language server in `typescript`), Claude Code's in
  `docker/claude-code`. They are installed with `npm ci` without running
  their scripts, and the lock is made anew with npm. The one script that
  runs is Claude Code's own, by name, which puts the native program for
  the machine, locked with it, in place of the stand-in the package
  ships: the build fails without it. TypeScript stays on 6, which the
  language server needs, so `update-pins.py` leaves it alone.
- Go modules, gopls among them, are checked against the Go checksum
  database.
- The Chromium of the `playwright` feature is the build its pinned version
  names, downloaded over HTTPS and checked by its size alone: there is no
  checksum to check.
- Debian packages are not pinned, they follow the release of the pinned
  base image. Nor are `gh` and `docker-ce-cli`, the latest of the apt
  repositories of GitHub and Docker, whose signing keys are pinned by
  checksum.
