# The image

The image is built from three parts in `docker/`, in this order:
`base.Dockerfile` (what Claude Code needs, plus git, gh, Python with uv,
Node.js and a C toolchain), the features you select, then
`tail.Dockerfile`.

## Features

Each feature is one Dockerfile fragment in `docker/features/`. Some have
a directory of the same name, holding files the fragment copies in.

| Feature | Adds |
| --- | --- |
| `ble` | tshark and scapy, for offline analysis of BLE captures |
| `cad` | OpenSCAD, admesh |
| `cpp` | cmake, clangd |
| `docker` | Docker CLI, for `CLAUDE_AIRLOCK_DOCKER_SOCKET` |
| `docs` | pandoc, poppler-utils, qpdf, gnuplot |
| `docx` | Word documents: the `docx` npm package, headless LibreOffice Writer (`soffice`) with stand-ins for Word's fonts, and Python's lxml and defusedxml. What Claude Code's docx skill works with. Brings in `docs` |
| `excalidraw` | `excalidraw-export`, which renders an [Excalidraw](https://excalidraw.com) scene to PNG or SVG offline, and takes the scene back out of one. Brings in `playwright` |
| `font` | fontforge, fonttools, ttfautohint, woff2, fontconfig and common monospace fonts (DejaVu Sans Mono, JetBrains Mono, Fira Code and others) |
| `go` | Go, gopls |
| `kicad` | KiCad 9 with `kicad-cli`, the pcbnew Python module and the symbol and footprint libraries |
| `loadtest` | wrk, hey, for HTTP load testing |
| `media` | ffmpeg, ImageMagick, webp |
| `playwright` | Playwright (Python) with headless Chromium |
| `python` | mypy, ruff, black, pytest, ipython, pyright, pre-commit (Python 3 and uv are in the base) |
| `reverse` | gdb-multiarch, binutils-multiarch, strace, ltrace (not on arm64), binwalk, squashfs-tools, xxd, and Python's capstone, lief and pyelftools |
| `rosbag` | mcap CLI, sqlite3 CLI and the Python rosbag libraries |
| `shell` | shellcheck, shfmt |
| `terraform` | Terraform, terraform-ls |
| `typescript` | typescript-language-server, `tsc` 6 |
| `typst` | Typst |

With no selection every feature is built, which makes a large image.
Select a subset in either of two ways. The environment variable wins
over the file:

```
export CLAUDE_AIRLOCK_FEATURES="go typst"       # space or comma separated, empty for none

mkdir -p ~/.config/claude-airlock
printf 'go\ntypst\n' > ~/.config/claude-airlock/features.txt   # one per line, # for comments
```

## A feature of your own

Put a fragment in `~/.config/claude-airlock/features/NAME.Dockerfile`.
The name is lowercase letters, digits, `-` and `_`. A file with the name
of a bundled feature replaces it. The fragment runs as root after the
base, so `apt-get install` works. It goes into the one Dockerfile as it
is, so leave out `FROM`: it would start a new stage, and the features
after it and the hardening in `tail.Dockerfile` would build on that
stage instead of the base.

```dockerfile
# claude-feat: sqlite
# claude-feat-md: sqlite3 CLI
RUN apt-get update \
    && apt-get install -y --no-install-recommends sqlite3 \
    && rm -rf /var/lib/apt/lists/*
```

The launcher reads these comment lines:

| Line | Says |
| --- | --- |
| `# claude-feat: NAME` | The feature's name, for whoever reads the fragment. The launcher takes the name from the file |
| `# claude-feat-md: ...` | What it adds, one line per bullet. These go into the image's system-level CLAUDE.md, so Claude knows what is installed |
| `# claude-feat-requires: other ...` | Features it needs, space separated, built along with it |
| `# claude-feat-lsp: {...}` | The language servers it installs, as a JSON object like the `lspServers` of a Claude Code plugin (see `docker/features/go.Dockerfile`) |

A fragment can copy files from a `NAME` directory next to it, with
`COPY NAME/file ...`. List its Python packages in a `requirements.in`
there, and `update-pins.py` locks them into a `requirements.txt` beside
it, to install with `--require-hashes` (see
`docker/features/python.Dockerfile`). Its npm packages go in a
`package.json` there, locked into a `package-lock.json` and installed
with `npm ci --ignore-scripts` (see `docker/features/docx.Dockerfile`).

Keep your features out of every directory a session is given, see
[Links a session could have left](sandbox.md#links-a-session-could-have-left).

## Language servers

The launcher turns the `claude-feat-lsp` lines into one plugin, builds
it into the image and starts `claude` with it. So a session has
go-to-definition and find-references for the languages of its image,
with no plugin enabled on the host. The `python`, `go`, `cpp`,
`typescript` and `terraform` features have one.

## Rebuilds and pins

- The image tag is a hash of everything the image is built from: the
  generated Dockerfile, the CLAUDE.md, the files in the feature
  directories and in `docker/claude-code`, and your home path. Changing
  any of them rebuilds the image at the next start, and each set of
  features keeps an image of its own.
- Old images pile up, several GB each. `claude-airlock --prune` removes
  all of the launcher's images but the one your settings use now, and
  keeps any a container still uses. Every image the launcher builds
  carries the label `claude-airlock.image`, and a tag you gave one in a repository
  of your own is left alone. Docker's build cache is for
  `docker builder prune`.
- `claude-airlock --rebuild` builds the image again without the layer
  cache, and removes the previous one where no container uses it.

Images and downloads are pinned by digest or checksum, and Claude
Code's auto-updater is off. To upgrade, refresh the pins. This needs uv
and npm on the host, and covers your own features too, which it reads
as they are, without the launcher's checks on
[links a session could have left](sandbox.md#links-a-session-could-have-left):

```
docker/update-pins.py
```

- A run prints each pin it moves, with the old and new value.
- It writes nothing when a pin moves in a way it is there to catch: a
  checksum or digest that changed while the version stayed the same,
  the key of an apt repository, or a version that went down. It names
  each one. Check it where it is published, then accept it with
  `docker/update-pins.py --take NAME=VALUE`, or
  `make pins TAKE='NAME=VALUE ...'` (`make upgrade TAKE=...` works
  too).
- A download that fails, or an answer that is not what was asked for,
  ends the run with the URL named and nothing written.

What is pinned, and how:

- **Python packages** of a feature are locked in its
  `requirements.txt`, with everything they depend on, by version and
  file hash, for the image's Python (Debian's), and installed with
  `--require-hashes`.
- **npm packages** are locked the same way in a `package-lock.json`: a
  feature's in its directory, Claude Code's in `docker/claude-code`.
  They are installed with `npm ci` without running their scripts, except
  Claude Code's own, which puts its native program in place. TypeScript
  stays on 6, which the language server needs.
- **Go modules**, gopls among them, are checked against the Go checksum
  database.
- **Playwright's Chromium** is the build its pinned version names,
  downloaded over HTTPS and checked by size alone, as there is no
  checksum to check.
- **Debian packages** are not pinned: they follow the release of the
  pinned base image. Nor are `gh` and `docker-ce-cli`, which come from
  the apt repositories of GitHub and Docker, whose signing keys are
  pinned by checksum.
