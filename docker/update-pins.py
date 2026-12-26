#!/usr/bin/env python3
"""Refresh every pinned version, sha256 and image digest of the sandbox.

Covers the Dockerfile parts (base, tail, features, plus your own features in
~/.config/claude-airlock/features), the sidecar images in
claude_airlock/sandbox/net/egress_proxy.py and socket_proxy.py, and the actions
of the CI workflow, each pinned to the commit of its latest release.
A pin that appears in none of the files is skipped, so removing a feature
needs no change here.

Versions come from the upstream release feeds, checksums are computed on the
freshly downloaded artifacts. All edits happen on in-memory copies written
out only once everything has resolved, so a failed run never leaves the files
with mixed pins.

The Python packages of a feature are named in a requirements.in in the
directory of the feature, and locked with all they need into the
requirements.txt next to it, by version and with the hashes of their
files, for the Python of the image (uv). A package.json there is locked
into its package-lock.json (npm). Both locks are made anew on every run,
so what the packages need is refreshed with them. The versions a
requirements.in names are those uv takes for its packages on the Python
of the image, so a package is only moved to one that runs there.

Every pin the run moves is printed with its old and its new value. Some
moves are what a pin is there to catch: a checksum or a digest that moved
while the version it is of stayed, the key an apt repository is signed
with, a version that went down. A run that finds one writes nothing and
names each. Once you have checked one where it is published, run again
with --take NAME=VALUE as the run names it, and it is written.

A download that fails, or an answer that is not what was asked for, ends
the run in one line naming what was fetched, with nothing written.

Usage: update-pins.py [--take NAME=VALUE]... [file]...
       (the files default to all of the above)
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from functools import cache, partial
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, NamedTuple

REGISTRY_ACCEPT = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json"
)
# name:tag@sha256:digest, the name optionally prefixed by a registry host
IMAGE_REF = r"(?<![\w./-])([a-z0-9][a-z0-9._/-]*):([\w.-]+)@sha256:[0-9a-f]{64}"
# name==version, as written in the uv pip install lines
PYPI_PIN = r"(?<![\w.-])([A-Za-z0-9][A-Za-z0-9._-]*)==(\d[\w.]*)"
# An action of a workflow, pinned to a commit and named by its tag after it
ACTION_PIN = r"uses: ([\w.-]+/[\w.-]+)@[0-9a-f]{40} # [\w.+-]+"
COMMIT = re.compile(r"[0-9a-f]{40}")
# What a pin is written as: the digest of an image, and a version or a
# checksum, see plain
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")

HERE = Path(__file__).resolve().parent
# The Python the packages of the features are installed into, Debian's,
# by the release of Debian the base image is of
DEBIAN_PYTHONS = {"bookworm": "3.11.2", "trixie": "3.13.5"}
BASE_RELEASE = re.compile(r"\bnode:\d+-([a-z]+)-slim@")
# What a lock says it was made by, the same wherever it was made
COMPILE_COMMAND = "docker/update-pins.py"
# uv never builds a package to learn what it needs, which runs the
# package's own code on the host: a requirements.in can name one by a URL
# or a repository, and one of your features can be a link into a
# directory a session writes. A package with no wheel then ends the run.
NO_BUILD = "--no-build"
# Nor does it read a uv.toml of the host, the one a distribution ships in
# /etc/uv included: an index, a cut-off date or a prerelease setting there
# would change the locks by the machine they are made on, and a setting a
# uv older than the distribution's does not know would end the run.
NO_CONFIG = "--no-config"
# The packages of a package.json that are not refreshed. React is a peer
# dependency of Excalidraw that the export never renders with, it follows
# the major Excalidraw was built for. TypeScript stays on 6, the last that
# ships the tsserver typescript-language-server drives, see
# features/typescript.Dockerfile.
NPM_HELD = frozenset(("react", "react-dom", "typescript"))
# Where a package.json names the packages it pins
MANIFEST_KINDS = ("dependencies", "devDependencies")
# The package.json of the dashboard's scripts, at the top of the
# checkout: Preact and its signals, which run in the browser with every
# value a session wrote, and the tools the scripts are checked with. What
# the dashboard serves of Preact is a copy, see VENDORED_SAID
SCRIPTS_MANIFEST = HERE.parent / "package.json"
VENDORED_SAID = (
    "The dashboard serves a copy of Preact: make vendor copies the one of"
    " package.json there, and make js holds the two to each other."
)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Redirects followed to HTTPS alone. A download of a release is a
    redirect as a rule, and the bytes whose checksum is pinned are those
    at its end: urllib would follow one to plain HTTP or FTP."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.startswith("https://"):
            raise ValueError(f"redirected to what is not HTTPS: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnly)

# What fetching a URL and reading its answer fail with: urllib's errors
# and a timeout, while connecting or reading, are OSErrors, a redirect away
# from HTTPS and an answer that is not JSON are ValueErrors, a connection
# cut mid-answer is an HTTPException
FETCH_FAILURES = (OSError, ValueError, http.client.HTTPException)
# What a pinner fails with when an answer is not of the shape it reads: a
# key or an item it lacks, a value of another type, a list of nothing
READ_FAILURES = (
    KeyError,
    IndexError,
    TypeError,
    AttributeError,
    StopIteration,
    ValueError,
)
# How much of what an error or upstream said a message of the run quotes,
# enough for a URL and the reason
QUOTED = 300


class _Fetched:
    """The URL fetched last. A pinner reads the answer of the URL it
    fetched last, so that is the one named when the answer is not what
    the pinner reads."""

    url = "nothing yet"


def one_line(said: object) -> str:
    """What an error or upstream said, as one line that puts nothing on
    the terminal but itself, cut to QUOTED."""
    text = "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(said))
    return text if len(text) <= QUOTED else text[:QUOTED] + "..."


@contextmanager
def fetching(url: str) -> Iterator[None]:
    """Fetch and read url, or end the run in one line that names it. The
    run writes nothing before every pin is resolved, so nothing is
    written then."""
    _Fetched.url = url
    try:
        yield
    except FETCH_FAILURES as err:
        reason = one_line(err) or type(err).__name__
        sys.exit(f"failed to fetch {one_line(url)}: {reason}")


@contextmanager
def reading(label: str) -> Iterator[None]:
    """Run what reads the answers fetched for label, or end the run in one
    line that names the answer it could not read."""
    try:
        yield
    except READ_FAILURES as err:
        sys.exit(
            f"failed to read what {label} fetched, the answer of"
            f" {one_line(_Fetched.url)}: {type(err).__name__} {one_line(err)}"
        )


def fetch(url: str, headers: dict | None = None, method: str = "GET"):
    # Pins are only as good as where they are from: nothing but HTTPS,
    # never a file or another scheme a built URL could turn out to be,
    # nor one it is redirected to
    if not url.startswith("https://"):
        raise ValueError(f"not an HTTPS URL: {url}")
    req = urllib.request.Request(url, headers=headers or {}, method=method)  # noqa: S310
    return _OPENER.open(req, timeout=60)


def fetch_json(url: str, headers: dict | None = None):
    with fetching(url), fetch(url, headers) as resp:
        return json.load(resp)


def fetch_sha256(url: str) -> str:
    with fetching(url), fetch(url) as resp:
        return hashlib.sha256(resp.read()).hexdigest()


def github_latest_tag(repo: str) -> str:
    tag = fetch_json(f"https://api.github.com/repos/{repo}/releases/latest")["tag_name"]
    if not tag:
        sys.exit(f"failed to resolve latest release of {repo}")
    return tag


def tag_commit(repo: str, tag: str) -> str:
    """The commit a tag of a repository on GitHub points to, through the
    tag object of one that is annotated."""
    target = fetch_json(f"https://api.github.com/repos/{repo}/git/ref/tags/{tag}")
    found = target["object"]
    # A tag of a tag is followed, not for ever
    for _ in range(3):
        if found["type"] != "tag":
            break
        found = fetch_json(found["url"])["object"]
    commit = found["sha"]
    if found["type"] != "commit" or not COMMIT.fullmatch(commit):
        sys.exit(f"failed to resolve the commit of {repo} {tag}, got {found!r}")
    return commit


def image_digest(image: str, tag: str) -> str:
    """Current digest of image:tag, on Docker Hub or a host-prefixed registry
    that hands out anonymous pull tokens the way ghcr.io does."""
    first, _, rest = image.partition("/")
    if "." in first:
        host, repo = first, rest
        token_url = f"https://{host}/token?scope=repository:{repo}:pull"
    else:
        host = "registry-1.docker.io"
        repo = image if rest else f"library/{image}"
        token_url = (
            "https://auth.docker.io/token"
            f"?service=registry.docker.io&scope=repository:{repo}:pull"
        )
    token = fetch_json(token_url)["token"]
    manifest = f"https://{host}/v2/{repo}/manifests/{tag}"
    headers = {"Authorization": f"Bearer {token}", "Accept": REGISTRY_ACCEPT}
    with fetching(manifest), fetch(manifest, headers, method="HEAD") as resp:
        digest = resp.headers["Docker-Content-Digest"]
    if not digest or not DIGEST.fullmatch(digest):
        sys.exit(f"failed to resolve digest of {image}:{tag}, got {digest!r}")
    return digest


def plain(value: object, label: str) -> str:
    """A version or a checksum as a registry gave it, or the end of the
    run: it is written into the Dockerfiles and the launcher's own code
    as it is, where a quote, a blank or a line break would be read as
    more than the pin."""
    if not isinstance(value, str) or not PLAIN.fullmatch(value):
        sys.exit(f"failed to resolve {label}, got {value!r}")
    return value


class Pins:
    """The files holding pins, edited in memory and written out together."""

    def __init__(self, paths: list[Path]) -> None:
        self.original: dict[Path, str | None] = {
            path: path.read_text() for path in paths
        }
        self.texts: dict[Path, str] = {path: path.read_text() for path in paths}

    def put(self, path: Path, text: str) -> None:
        """Have a file written with this text, one that is not among the
        files read too: the lock made of one of them."""
        if path not in self.original:
            self.original[path] = path.read_text() if path.exists() else None
        self.texts[path] = text

    def has(self, pattern: str) -> bool:
        return any(re.search(pattern, text) for text in self.texts.values())

    def findall(self, pattern: str) -> set:
        return {m for text in self.texts.values() for m in re.findall(pattern, text)}

    def substitute(self, pattern: str, replacement: str, label: str) -> None:
        total = 0
        for path, text in self.texts.items():
            # A callable, so backslashes in the replacement stay literal
            self.texts[path], count = re.subn(pattern, lambda _: replacement, text)
            total += count
        if total == 0:
            sys.exit(f"nothing matched for {label}")

    def set_arg(self, name: str, value: str | None) -> None:
        self.substitute(
            rf"(?m)^ARG {name}=.*$", f"ARG {name}={plain(value, name)}", name
        )

    def write(self) -> list[Path]:
        changed = [p for p, text in self.texts.items() if text != self.original[p]]
        for path in changed:
            staged = path.with_name(path.name + ".new")
            staged.write_text(self.texts[path])
            # write_text creates a plain file, keep the launcher executable
            staged.chmod(path.stat().st_mode if path.exists() else 0o644)
            staged.replace(path)
        return changed


def pin_node(pins: Pins) -> None:
    # node tracks the current LTS line, its digest is refreshed by pin_digests
    lts = next(r for r in fetch_json("https://nodejs.org/dist/index.json") if r["lts"])
    major = plain(lts["version"].removeprefix("v").split(".")[0], "node")
    pins.substitute(r"node:\d+-(?=[a-z]+-slim)", f"node:{major}-", "node tag")
    print("node", major)


def pin_go(pins: Pins) -> None:
    go = fetch_json("https://go.dev/dl/?mode=json")[0]
    pins.set_arg("GO_VERSION", go["version"])
    for arch in ("amd64", "arm64"):
        tarball = f"{go['version']}.linux-{arch}.tar.gz"
        sha = next((f["sha256"] for f in go["files"] if f["filename"] == tarball), None)
        pins.set_arg(f"GO_SHA256_{arch.upper()}", sha)
    print("go", go["version"])


def pin_typst(pins: Pins) -> None:
    typst = github_latest_tag("typst/typst")
    url = f"https://github.com/typst/typst/releases/download/{typst}"
    pins.set_arg("TYPST_VERSION", typst)
    for arg_arch, typst_arch in [("AMD64", "x86_64"), ("ARM64", "aarch64")]:
        sha = fetch_sha256(f"{url}/typst-{typst_arch}-unknown-linux-musl.tar.xz")
        pins.set_arg(f"TYPST_SHA256_{arg_arch}", sha)
    print("typst", typst)


def pin_ast_grep(pins: Pins) -> None:
    ast_grep = github_latest_tag("ast-grep/ast-grep")
    url = f"https://github.com/ast-grep/ast-grep/releases/download/{ast_grep}"
    pins.set_arg("AST_GREP_VERSION", ast_grep)
    for arg_arch, zip_arch in [("AMD64", "x86_64"), ("ARM64", "aarch64")]:
        sha = fetch_sha256(f"{url}/app-{zip_arch}-unknown-linux-gnu.zip")
        pins.set_arg(f"AST_GREP_SHA256_{arg_arch}", sha)
    print("ast-grep", ast_grep)


def pin_mcap(pins: Pins) -> None:
    # mcap releases share a repo with the language libraries, so filter for
    # the CLI's release train rather than taking the repo's latest release
    releases = fetch_json(
        "https://api.github.com/repos/foxglove/mcap/releases?per_page=100"
    )
    prefix = "releases/mcap-cli/"
    # A release made public, not one still being tried out
    tags = (
        r["tag_name"]
        for r in releases
        if not r.get("prerelease") and not r.get("draft")
    )
    mcap = next((t.removeprefix(prefix) for t in tags if t.startswith(prefix)), None)
    pins.set_arg("MCAP_VERSION", mcap)
    url = f"https://github.com/foxglove/mcap/releases/download/{prefix}{mcap}"
    for arch in ("amd64", "arm64"):
        pins.set_arg(
            f"MCAP_SHA256_{arch.upper()}", fetch_sha256(f"{url}/mcap-linux-{arch}")
        )
    print("mcap", mcap)


def pin_hashicorp(pins: Pins, product: str, arg: str) -> None:
    # The release API names the version, the shas are computed on the zips
    # rather than taken from the SHA256SUMS on the same server
    version = fetch_json(
        f"https://api.releases.hashicorp.com/v1/releases/{product}/latest"
    )["version"]
    pins.set_arg(f"{arg}_VERSION", version)
    url = f"https://releases.hashicorp.com/{product}/{version}"
    for arch in ("amd64", "arm64"):
        sha = fetch_sha256(f"{url}/{product}_{version}_linux_{arch}.zip")
        pins.set_arg(f"{arg}_SHA256_{arch.upper()}", sha)
    print(product, version)


def pin_terraform(pins: Pins) -> None:
    pin_hashicorp(pins, "terraform", "TERRAFORM")


def pin_terraform_ls(pins: Pins) -> None:
    pin_hashicorp(pins, "terraform-ls", "TERRAFORM_LS")


# The keys of the apt repositories of their vendors, by the ARG that pins
# each: the packages are not pinned, the key they are signed with is
KEYRINGS = {
    "GH_KEYRING_SHA256": "https://cli.github.com/packages/githubcli-archive-keyring.gpg",
    "DOCKER_KEYRING_SHA256": "https://download.docker.com/linux/debian/gpg",
}


def pin_keyring(arg: str) -> Callable[[Pins], None]:
    """A pinner that sets the ARG to the checksum of its keyring as it is
    now."""

    def pin(pins: Pins) -> None:
        sha = fetch_sha256(KEYRINGS[arg])
        pins.set_arg(arg, sha)
        print(arg, sha)

    # By the ARG, which a message of the run names it by
    pin.__name__ = f"pin_{arg}"
    return pin


# Where uv is pinned, with how it is written there: the image of the uv the
# Dockerfiles copy it from, and the uv CI runs (.github/workflows/ci.yml),
# the same version
UV_PINS = (
    (r"astral-sh/uv:[0-9.]+", "astral-sh/uv:{}"),
    (r"UV_VERSION: [0-9.]+", "UV_VERSION: {}"),
)


def pin_uv(pins: Pins) -> None:
    uv = plain(github_latest_tag("astral-sh/uv"), "uv")
    for pattern, pinned in UV_PINS:
        if pins.has(pattern):
            pins.substitute(pattern, pinned.format(uv), "uv")
    print("uv", uv)


def npm_latest(package: str) -> str:
    return fetch_json(f"https://registry.npmjs.org/{package}/latest")["version"]


def refreshed_manifest(text: str) -> str:
    """A package.json with each package it depends on at its latest
    version, and each it is developed with (the tools the dashboard's
    scripts are checked with), but those held (see NPM_HELD)."""
    manifest = json.loads(text)
    for kind in MANIFEST_KINDS:
        packages = manifest.get(kind, {})
        for package in sorted(set(packages) - NPM_HELD):
            packages[package] = plain(npm_latest(package), package)
            print(package, packages[package])
    return json.dumps(manifest, indent=2) + "\n"


def run_tool(command: list[str], cwd: str) -> None:
    """Run what resolves or makes a lock, or end the run with what it
    said."""
    try:
        done = subprocess.run(command, cwd=cwd, check=False)
    except FileNotFoundError:
        sys.exit(f"{command[0]} is needed to make the locks of the features")
    if done.returncode != 0:
        sys.exit(f"failed to make a lock: {' '.join(command)}")


def resolved(names: list[str]) -> dict[str, str]:
    """The versions uv takes for packages, together, on the Python of the
    image: the latest that run there. By their names as PEP 503 writes
    them."""
    with tempfile.TemporaryDirectory() as work:
        Path(work, "wanted.in").write_text("".join(f"{name}\n" for name in names))
        run_tool(
            [
                *("uv", "pip", "compile", "wanted.in", NO_BUILD, NO_CONFIG),
                f"--python-version={image_python()}",
                "--python-platform=linux",
                *("--no-header", "--no-annotate", "--quiet"),
                "--output-file=wanted.txt",
            ],
            work,
        )
        said = Path(work, "wanted.txt").read_text()
    return {
        normalised(name): version
        for name, version in re.findall(r"(?m)^([\w.-]+)==(\S+)", said)
    }


def normalised(name: str) -> str:
    """The name of a Python package as PEP 503 compares them."""
    return re.sub(r"[-_.]+", "-", name).lower()


def refreshed_pins(text: str) -> str:
    """A text with each Python package it pins (name==version) at the
    version uv takes for it, see resolved."""
    names = sorted({name for name, _ in re.findall(PYPI_PIN, text)})
    if not names:
        return text
    versions = resolved(names)
    for name in names:
        version = plain(versions.get(normalised(name)), name)
        # Both plain, so nothing in the replacement is read as more
        pin = rf"(?<![\w.-]){re.escape(name)}==\d[\w.]*"
        text = re.sub(pin, f"{name}=={version}", text)
        print(name, version)
    return text


def python_lock(requirements: str) -> str:
    """The lock of the Python packages of a feature: every package they
    need, for the Python of the image on any machine, by version and with
    the hashes of its files."""
    with tempfile.TemporaryDirectory() as work:
        Path(work, "requirements.in").write_text(requirements)
        run_tool(
            [
                *("uv", "pip", "compile", "requirements.in", "--universal"),
                *(NO_BUILD, NO_CONFIG),
                f"--python-version={image_python()}",
                "--generate-hashes",
                f"--custom-compile-command={COMPILE_COMMAND}",
                "--output-file=requirements.txt",
                "--quiet",
            ],
            work,
        )
        return Path(work, "requirements.txt").read_text()


def npm_lock(manifest: str) -> str:
    """The lock of a package.json, made without running a script of any
    package it names."""
    with tempfile.TemporaryDirectory() as work:
        Path(work, "package.json").write_text(manifest)
        run_tool(
            [
                *("npm", "install", "--package-lock-only", "--ignore-scripts"),
                *("--no-audit", "--no-fund"),
            ],
            work,
        )
        return Path(work, "package-lock.json").read_text()


# The checksums of what a lock names, by package and version
type Locked = dict[tuple[str, str], frozenset[str]]
# A package of a requirements.txt with what follows it, its markers and
# its hashes, one for each file of the version
LOCKED_PYTHON = re.compile(
    r"(?m)^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)((?:[^\n]*\\\n)+[^\n]*)"
)
LOCKED_HASH = re.compile(r"--hash=(\S+)")


def python_locked(text: str) -> Locked:
    """The hashes of the files of each package and version a
    requirements.txt locks, by its name as PEP 503 writes it."""
    locked: Locked = {}
    for name, version, rest in LOCKED_PYTHON.findall(text):
        key = (normalised(name), version)
        locked[key] = locked.get(key, frozenset()) | set(LOCKED_HASH.findall(rest))
    return locked


def npm_locked(text: str) -> Locked:
    """The integrity of each package and version a package-lock.json
    locks, by the name it is installed under."""
    locked: Locked = {}
    for place, package in json.loads(text).get("packages", {}).items():
        version, integrity = package.get("version"), package.get("integrity")
        if place and isinstance(version, str) and isinstance(integrity, str):
            key = (place.rpartition("node_modules/")[2], version)
            locked[key] = locked.get(key, frozenset()) | {integrity}
    return locked


class Lock(NamedTuple):
    """A kind of lock of the features: the file it is made from, in the
    directory of a feature, the one it is written to next to it, what
    moves the packages the first names to their latest versions, what
    locks them with all they need, and what reads the checksums of each
    package and version back out of a lock."""

    source: str
    name: str
    refresh: Callable[[str], str]
    make: Callable[[str], str]
    locked: Callable[[str], Locked]

    def lock(self, pins: Pins) -> None:
        """Refresh each file of this kind among the pins, and make its
        lock anew from what it says then."""
        for path in sorted(path for path in pins.texts if path.name == self.source):
            pins.texts[path] = self.refresh(pins.texts[path])
            pins.put(path.with_name(self.name), self.make(pins.texts[path]))
            print("locked", path.parent.name, self.name)


LOCKS = (
    Lock(
        "requirements.in",
        "requirements.txt",
        refreshed_pins,
        python_lock,
        python_locked,
    ),
    Lock("package.json", "package-lock.json", refreshed_manifest, npm_lock, npm_locked),
)


def pin_gopls(pins: Pins) -> None:
    latest = fetch_json("https://proxy.golang.org/golang.org/x/tools/gopls/@latest")
    pins.set_arg("GOPLS_VERSION", latest["Version"])
    print("gopls", latest["Version"])


@cache
def image_python() -> str:
    """The version of the Python of the image, by the Debian release of
    the base image."""
    found = BASE_RELEASE.search((HERE / "base.Dockerfile").read_text())
    python = DEBIAN_PYTHONS.get(found[1]) if found else None
    if python is None:
        sys.exit(
            "the Debian release of the base image has no Python known here,"
            " add the version of its python3 to DEBIAN_PYTHONS"
        )
    return python


def pin_pypi(pins: Pins) -> None:
    """The Python packages pinned in a file that is no source of a lock,
    a Dockerfile of your own: those are refreshed with their locks."""
    sources = {lock.source for lock in LOCKS}
    for path, text in pins.texts.items():
        if path.name not in sources:
            pins.texts[path] = refreshed_pins(text)


def pin_digests(pins: Pins) -> None:
    # Runs last, so it resolves the tags the functions above just moved
    for image, tag in sorted(pins.findall(IMAGE_REF)):
        digest = image_digest(image, tag)
        pins.substitute(
            rf"(?<![\w./-]){re.escape(image)}:{re.escape(tag)}@sha256:[0-9a-f]{{64}}",
            f"{image}:{tag}@{digest}",
            image,
        )
        print(f"{image}:{tag} {digest}")


def pin_actions(pins: Pins) -> None:
    for repo in sorted(pins.findall(ACTION_PIN)):
        tag = plain(github_latest_tag(repo), repo)
        commit = tag_commit(repo, tag)
        pins.substitute(
            rf"uses: {re.escape(repo)}@[0-9a-f]{{40}} # [\w.+-]+",
            f"uses: {repo}@{commit} # {tag}",
            repo,
        )
        print(repo, tag, commit)


def arg_marker(arg: str) -> str:
    """The marker of a pin that is an ARG of a Dockerfile."""
    return rf"(?m)^ARG {arg}="


# Each pin runs only when its marker appears in one of the files
PINNERS: list[tuple[str, Callable[[Pins], None]]] = [
    (r"node:\d+-[a-z]+-slim", pin_node),
    (arg_marker("GO_VERSION"), pin_go),
    (arg_marker("TYPST_VERSION"), pin_typst),
    (arg_marker("AST_GREP_VERSION"), pin_ast_grep),
    (arg_marker("MCAP_VERSION"), pin_mcap),
    (arg_marker("TERRAFORM_VERSION"), pin_terraform),
    (arg_marker("TERRAFORM_LS_VERSION"), pin_terraform_ls),
    ("|".join(pattern for pattern, _ in UV_PINS), pin_uv),
    (arg_marker("GOPLS_VERSION"), pin_gopls),
    *((arg_marker(arg), pin_keyring(arg)) for arg in KEYRINGS),
    (PYPI_PIN, pin_pypi),
    (IMAGE_REF, pin_digests),
    (ACTION_PIN, pin_actions),
]


# A version as releases are numbered: letters before it (go1.27.4,
# v0.4.0), dotted numbers, and what may follow them (a pre-release, a
# build, the rest of an image tag such as -bookworm-slim)
RELEASE = re.compile(r"[A-Za-z]*(\d+(?:\.\d+)*)(.*)", re.DOTALL)
# An image tag that names one release (0.13.8, v1.2.3), where a digest
# that moves is what was published as that release changing. Any other
# tag names a line that moves as it gets new releases (latest,
# 26-bookworm-slim, 1.22), its digest with it.
RELEASE_TAG = re.compile(r"v?\d+(?:\.\d+){2,}")
# The pins the review reads back out of the files, old and new, with what
# they are pinned by: an ARG of a Dockerfile, an image by its tag and
# digest, an action by its commit and the tag named after it, and a
# version alone, of a Python package or of the uv CI runs
ARG_PIN = re.compile(r"(?m)^ARG ([A-Za-z0-9_]+)=(.*)$")
IMAGE_PIN = re.compile(
    r"(?<![\w./-])([a-z0-9][a-z0-9._/-]*):([\w.-]+)@(sha256:[0-9a-f]{64})"
)
ACTION_USE = re.compile(r"uses: ([\w.-]+/[\w.-]+)@([0-9a-f]{40}) # ([\w.+-]+)")
VERSION_PINS = (re.compile(PYPI_PIN), re.compile(r"(UV_VERSION): ([0-9.]+)"))


def release(version: str) -> tuple[tuple[int, ...], str] | None:
    """The numbers of a version, with no zero at the end (2.0 is 2), and
    what follows them."""
    found = RELEASE.fullmatch(version)
    if found is None:
        return None
    numbers = [int(number) for number in found[1].split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), found[2]


def not_later(old: str, new: str) -> str:
    """Why a version is not to be written over old without a word: it is
    lower, or its order cannot be told here (the same numbers with
    another ending, 1.0rc1 and 1.0). Empty for a later one."""
    was, now = release(old), release(new)
    if was is None or now is None or (now[0] == was[0] and now[1] != was[1]):
        return f"cannot be told later than {old}"
    if now[0] < was[0]:
        return "went down"
    return ""


class Change(NamedTuple):
    """A pin the run moves: its name, the file it is in, its value there
    and the one fetched. why says what makes it one to check before it is
    written, empty for one that is not."""

    name: str
    path: Path
    old: str
    new: str
    why: str = ""

    def taken_as(self) -> tuple[str, str]:
        """What --take names it by once checked: its name and new value."""
        return self.name, self.new


def paired(
    pattern: re.Pattern[str], old: str, new: str, path: Path
) -> Iterator[tuple[tuple[str, ...], tuple[str, ...]]]:
    """The pins of a kind in a file before and after the run, side by
    side. The run moves pins, it never adds or removes one, so a file
    whose count changed is not one the review can read: the run ends."""
    was, now = pattern.findall(old), pattern.findall(new)
    if len(was) != len(now):
        sys.exit(f"{path}: the run changed how many pins it has, nothing was written")
    return zip(was, now, strict=True)


def arg_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    was, now = dict(ARG_PIN.findall(old)), dict(ARG_PIN.findall(new))
    for name, value in now.items():
        before = was.get(name)
        if before is not None and before != value:
            yield Change(name, path, before, value, arg_why(name, was, now))


def arg_why(name: str, was: dict[str, str], now: dict[str, str]) -> str:
    """Why an ARG that moved is one to check: a version that is not
    later, a checksum whose version stayed, a key."""
    if name.endswith("_VERSION"):
        return not_later(was[name], now[name])
    if "_SHA256" not in name:
        return ""
    if name in KEYRINGS:
        return "moved, the key the packages of its apt repository are signed with"
    # GO_SHA256_AMD64 is of the release GO_VERSION names
    version = name.partition("_SHA256")[0] + "_VERSION"
    if version not in now:
        return "moved, a checksum of no version"
    if was.get(version) == now[version]:
        return f"moved while {version} stayed at {now[version]}"
    return ""


def image_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    for (image, was_tag, was_digest), (_, tag, digest) in paired(
        IMAGE_PIN, old, new, path
    ):
        if tag != was_tag:
            yield Change(image, path, was_tag, tag, not_later(was_tag, tag))
            yield Change(f"{image}:{tag}", path, was_digest, digest)
        elif digest != was_digest:
            why = "moved while its tag, one release, stayed"
            fixed = RELEASE_TAG.fullmatch(tag)
            yield Change(
                f"{image}:{tag}", path, was_digest, digest, why if fixed else ""
            )


def action_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    for (repo, was_commit, was_tag), (_, commit, tag) in paired(
        ACTION_USE, old, new, path
    ):
        if tag != was_tag:
            yield Change(repo, path, was_tag, tag, not_later(was_tag, tag))
            yield Change(f"{repo}@{tag}", path, was_commit, commit)
        elif commit != was_commit:
            why = "moved to another commit while its tag stayed"
            yield Change(f"{repo}@{tag}", path, was_commit, commit, why)


def version_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    for pattern in VERSION_PINS:
        for (name, was), (_, now) in paired(pattern, old, new, path):
            if now != was:
                yield Change(name, path, was, now, not_later(was, now))


def text_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    """The pins a Dockerfile, a requirements.in or the launcher's own
    code moved."""
    for kind in (arg_changes, image_changes, action_changes, version_changes):
        yield from kind(path, old, new)


def manifest_changes(path: Path, old: str, new: str) -> Iterator[Change]:
    were, are = json.loads(old), json.loads(new)
    for kind in MANIFEST_KINDS:
        was = were.get(kind, {})
        for name, version in are.get(kind, {}).items():
            before = was.get(name)
            if before is not None and before != version:
                yield Change(name, path, before, version, not_later(before, version))


def checksums(said: frozenset[str]) -> str:
    """The checksums of a package and version as one value: the one an npm
    package has, or a digest of the hashes of the files of a Python one."""
    if len(said) == 1:
        return next(iter(said))
    joined = "\n".join(sorted(said)).encode()
    return "files-" + hashlib.sha256(joined).hexdigest()[:32]


def lock_changes(
    path: Path, old: str, new: str, locked: Callable[[str], Locked]
) -> Iterator[Change]:
    """The packages a lock made anew moved: a version moved is said, the
    checksums of a version that stayed moving are to be checked. A file
    added to a release is held too, as one a package manager may prefer
    to those that were locked."""
    was, now = locked(old), locked(new)
    for key in sorted(was.keys() & now.keys()):
        if was[key] != now[key]:
            gone, come = len(was[key] - now[key]), len(now[key] - was[key])
            why = f"moved while its version stayed, {gone} checksums gone, {come} new"
            name, version = key
            yield Change(
                f"{name}@{version}", path, checksums(was[key]), checksums(now[key]), why
            )
    versions_was, versions_now = versions_by_name(was), versions_by_name(now)
    for name in sorted(versions_was.keys() | versions_now.keys()):
        before, after = versions_was.get(name, "none"), versions_now.get(name, "none")
        if before != after:
            yield Change(name, path, before, after)


def versions_by_name(locked: Locked) -> dict[str, str]:
    versions: dict[str, list[str]] = {}
    for name, version in sorted(locked):
        versions.setdefault(name, []).append(version)
    return {name: ", ".join(said) for name, said in versions.items()}


# How the pins of a file are read back, by its name: a lock and the
# package.json it is made from, any other as text
CHANGES_BY_NAME: dict[str, Callable[[Path, str, str], Iterable[Change]]] = {
    "package.json": manifest_changes,
    **{lock.name: partial(lock_changes, locked=lock.locked) for lock in LOCKS},
}


def changes(pins: Pins) -> list[Change]:
    """Every pin the run moved, in the order of the files, once each."""
    found: list[Change] = []
    for path, new in pins.texts.items():
        old = pins.original[path]
        if old is not None and old != new:
            found.extend(CHANGES_BY_NAME.get(path.name, text_changes)(path, old, new))
    return list(dict.fromkeys(found))


def shown(path: Path) -> str:
    """A path as a message of the run names it, from the checkout or the
    home directory where it is in one."""
    for top, said in ((HERE.parent, ""), (Path.home(), "~/")):
        if path.is_relative_to(top):
            return said + str(path.relative_to(top))
    return str(path)


def review(
    pins: Pins, taken: set[tuple[str, str]]
) -> tuple[list[Change], set[tuple[str, str]]]:
    """Print every pin the run moved, old and new, and return those to be
    checked before they are written but those taken, with the takes that
    were of one."""
    moved = changes(pins)
    held = [change for change in moved if change.why and change.taken_as() not in taken]
    if moved:
        print()
    for change in moved:
        mark = " (taken)" if change.why and change not in held else ""
        print(
            f"{shown(change.path)}: {change.name}"
            f" {one_line(change.old)} -> {one_line(change.new)}{mark}"
        )
    used = taken & {change.taken_as() for change in moved if change.why}
    for name, value in sorted(taken - used):
        print(
            f"--take {one_line(name)}={one_line(value)} is none of what this"
            " run moved, nothing was taken by it",
            file=sys.stderr,
        )
    return held, used


def held_back(held: list[Change], taken: set[tuple[str, str]]) -> str:
    """The message that ends a run that moved pins to check, with how to
    take them once checked, along with those taken already."""
    lines = ["nothing was written, these moved as a pin is there to catch:"]
    for change in held:
        lines += [
            f"  {shown(change.path)}: {change.name} {change.why}",
            f"    was {one_line(change.old)}",
            f"    now {one_line(change.new)}",
        ]
    # Quoted for the shell they are pasted into, as what upstream said
    takes = [
        one_line(f"{name}={value}")
        for name, value in sorted(taken | {change.taken_as() for change in held})
    ]
    # In single quotes for make's command line, each of its own closed
    joined = " ".join(takes).replace("'", "'\\''")
    lines += [
        (
            "Check each where it is published (its release, the vendor's word"
            " on a new key), then run again taking them:"
        ),
        "  docker/update-pins.py"
        + "".join(f" --take {shlex.quote(said)}" for said in takes),
        f"  or make pins TAKE='{joined}'",
    ]
    return "\n".join(lines)


def take(said: str) -> tuple[str, str]:
    """A pin to take, NAME=VALUE as the run names it."""
    name, sep, value = said.partition("=")
    if not (name and sep and value) or any(c.isspace() for c in said):
        raise argparse.ArgumentTypeError(f"not NAME=VALUE: {said!r}")
    return name, value


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="update-pins.py",
        description="Refresh every pinned version, checksum and image digest.",
    )
    parser.add_argument(
        "--take",
        type=take,
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="write a pin the run holds back, once you checked it, as the run names it",
    )
    parser.add_argument(
        "files", type=Path, nargs="*", help="the files to refresh, all by default"
    )
    return parser.parse_args(argv)


def default_paths() -> list[Path]:
    # Not from a relative XDG_CONFIG_HOME, which the spec has ignored, as
    # the launcher does: it would lead from wherever the run is started
    said = os.environ.get("XDG_CONFIG_HOME", "")
    config = Path(said) if os.path.isabs(said) else Path.home() / ".config"
    features = (HERE / "features", config / "claude-airlock" / "features")
    # Claude Code's own, a directory of its own next to the features
    places = (*features, HERE)
    return [
        HERE / "base.Dockerfile",
        HERE / "tail.Dockerfile",
        *(path for place in features for path in sorted(place.glob("*.Dockerfile"))),
        # What the locks of the features are made from
        *(
            path
            for place in places
            for lock in LOCKS
            for path in sorted(place.glob(f"*/{lock.source}"))
        ),
        # The dashboard's image, its packages among the locks above, and
        # the packages of its scripts, locked as those of a feature
        HERE / "dashboard" / "Dockerfile",
        SCRIPTS_MANIFEST,
        HERE.parent / "claude_airlock" / "sandbox" / "net" / "egress_proxy.py",
        HERE.parent / "claude_airlock" / "sandbox" / "net" / "socket_proxy.py",
        HERE.parent / ".github" / "workflows" / "ci.yml",
    ]


def main(argv: list[str] | None = None) -> None:
    args = arguments(argv)
    taken = set(args.take)
    pins = Pins(args.files or default_paths())
    for marker, pin in PINNERS:
        if pins.has(marker):
            with reading(pin.__name__.removeprefix("pin_")):
                pin(pins)
    # Each lock with what it is made from
    for lock in LOCKS:
        with reading(f"the packages of each {lock.source}"):
            lock.lock(pins)
    held, used = review(pins, taken)
    if held:
        sys.exit(held_back(held, used))
    changed = pins.write()
    print(f"\nDone, {len(changed)} file(s) changed. Review with git diff, then")
    print("start claude-airlock, the image rebuilds itself when its parts change.")
    if SCRIPTS_MANIFEST in changed:
        print(VENDORED_SAID)


if __name__ == "__main__":
    main()
