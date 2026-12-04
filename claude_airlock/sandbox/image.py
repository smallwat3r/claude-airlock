"""The sandbox image: which features go in, the Dockerfile and CLAUDE.md
assembled from them, and the build."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ..docker import docker, docker_answer
from ..errors import Fatal
from ..events import flat
from ..files import file_id
from ..paths import is_within
from ..settings import DOCKERFILE_DIR, Host, Settings
from .mounts.withheld import Identity, OwnFiles

IMAGE_NAME = "claude-airlock"
# The label of every image the launcher builds, the tag it was built as
# its value: what finds an image of the launcher's whatever became of its
# tag, one a rebuild moved the tag off among them
IMAGE_LABEL = "claude-airlock.image"
# How docker images names an image that has no tag
UNTAGGED = "<none>:<none>"
# What docker says of an image it does not have
NO_SUCH_IMAGE = "No such image"
# What the launcher lists of an image, its whole id and its reference
LISTED = "--format={{.ID}}\t{{.Repository}}:{{.Tag}}"
# The lines of a part that the launcher reads. One of the first kind is a
# bullet of the image's CLAUDE.md, one of the second names the features a
# fragment cannot do without.
CLAUDE_MD_MARKER = "# claude-feat-md: "
REQUIRES_MARKER = "# claude-feat-requires: "
# One of the third kind declares language servers the part installs, as the
# "lspServers" of a Claude Code plugin: a JSON object of them by name.
LSP_MARKER = "# claude-feat-lsp: "
# Where the plugin made of those is in the build context and in the image.
# With a dot, which a feature's name cannot have, a feature's directory goes
# into the context by that name.
PLUGIN_CONTEXT = "claude.plugin"
PLUGIN_DIR = "/opt/claude-airlock-plugin"
# What tail.Dockerfile installs Claude Code from, its package and the lock
# of it, a directory of the checkout's docker directory, and its name in the
# build context, with a dot as the plugin's has
CLAUDE_CODE_DIR = "claude-code"
CLAUDE_CODE_CONTEXT = "claude.code"
# What a directory of a feature can come to hold that is not the feature's:
# left by Finder on macOS, by Python and by an editor. Not copied into the
# build context and not in the tag, where one would have the image built
# again. By name, at any depth.
NOT_THE_FEATURES = (".DS_Store", "__pycache__", "*.pyc", "*~", "#*#", ".#*")
# What the first was called, in fragments written before. Refused, so that a
# tool does not drop out of what Claude is told without a word.
FORMER_CLAUDE_MD_MARKER = "# claude: "


@dataclass(frozen=True)
class Image:
    tag: str
    dockerfile: str
    claude_md: str
    # Directories copied into the build context, by their name there
    context_dirs: dict[str, Path]
    # The manifest of the plugin at PLUGIN_DIR, and the language servers it
    # has by name, without any claude is not given the plugin
    plugin: str
    language_servers: tuple[str, ...]

    @property
    def has_language_servers(self) -> bool:
        return bool(self.language_servers)


def _text_lines(text: str) -> list[str]:
    """Lines of a file, without an empty last one for the final newline."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _marked(text: str, marker: str) -> list[str]:
    """What follows the marker on each line of a part that starts with it."""
    return [
        line.removeprefix(marker)
        for line in _text_lines(text)
        if line.startswith(marker)
    ]


def _own(path: Path, host: Host, own: OwnFiles) -> Path:
    """A path of the features about to be looked at, asked of own first
    when it is the user's, in the config directory: none a session can
    write is read, see OwnFiles. Not one of the checkout: a session that
    can write the checkout is told so at launch, and what it changes
    there is named when it ends, see reaches_launcher of build_files.py."""
    if is_within(str(path), host.user_conf):
        own.reading(str(path))
    return path


def _feature_dirs(host: Host, own: OwnFiles) -> list[Path]:
    """Where the features are looked for, see Host.feature_dirs, each
    asked of own first, see _own: a file a session put in the user's
    would stand in for one of the checkout of the same name."""
    return [_own(Path(directory), host, own) for directory in host.feature_dirs]


def _available_features(host: Host, own: OwnFiles) -> list[str]:
    names = set()
    for directory in _feature_dirs(host, own):
        for file in directory.glob("*.Dockerfile"):
            if file.is_file():
                names.add(file.name[: -len(".Dockerfile")])
    return sorted(names)


def selected_features(settings: Settings, host: Host, own: OwnFiles) -> list[str]:
    """Names of the selected features. First match wins:
    CLAUDE_AIRLOCK_FEATURES (set but empty selects none), then
    ~/.config/claude-airlock/features.txt (one name per line, # comments),
    then everything available. Sorted, so the same set always generates the
    same Dockerfile whatever order it was written in. Toggling a feature
    rebuilds the ones sorted after it, name a heavy one early if that hurts.
    Each file of the user's asked of own before it is read, see _own."""
    if settings.features is not None:
        listing = settings.features
    elif (
        features_txt := _own(Path(host.user_conf, "features.txt"), host, own)
    ).is_file():
        lines = features_txt.read_text(encoding="utf-8").split("\n")
        listing = "\n".join(line.split("#", 1)[0] for line in lines)
    else:
        return _available_features(host, own)
    return sorted(set(re.split(r"[,\s]+", listing)) - {""})


def _feature_file(name: str, host: Host, own: OwnFiles) -> Path:
    """Path of the Dockerfile fragment for a feature. The name is validated,
    it ends up in a path and comes from the environment or a config file.
    Each place it is looked for asked of own first, see _own: one there or
    not, a session could make it where it can write."""
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise Fatal(f"invalid feature name: {name}")
    for directory in _feature_dirs(host, own):
        file = _own(directory / f"{name}.Dockerfile", host, own)
        if file.is_file():
            return file
    available = " ".join(_available_features(host, own))
    raise Fatal(f"unknown feature: {name} (available: {available})")


def _with_required(names: list[str], host: Host, own: OwnFiles) -> list[str]:
    """The features with those they require, and those these require in
    turn, sorted like the selection."""
    found: set[str] = set()
    pending = list(names)
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found.add(name)
        text = _feature_file(name, host, own).read_text(encoding="utf-8")
        for required in _marked(text, REQUIRES_MARKER):
            pending.extend(required.split())
    return sorted(found)


def language_servers(parts: list[Path], texts: list[str]) -> dict:
    """The language servers the parts declare, by name."""
    servers: dict = {}
    for part, text in zip(parts, texts, strict=True):
        for line in _marked(text, LSP_MARKER):
            try:
                declared = json.loads(line)
            except ValueError as error:
                raise Fatal(
                    f'{part}: a "{LSP_MARKER}" line is not JSON: {error}'
                ) from error
            if not isinstance(declared, dict):
                raise Fatal(f'{part}: a "{LSP_MARKER}" line is not a JSON object')
            servers.update(declared)
    return servers


def _lsp_plugin(servers: dict) -> str:
    """The manifest of the plugin that gives a session the language
    servers of its image."""
    manifest = {
        "name": "claude-airlock-lsp",
        "description": "The language servers built into this sandbox image",
        "version": "1.0.0",
        "lspServers": servers,
    }
    return json.dumps(manifest, indent=2)


def _sandbox_claude_md(parts: list[Path], texts: list[str]) -> str:
    """The CLAUDE.md of the image: the template, with the tools the parts
    say they bring in place of its placeholder bullet, which is there to
    be seen when the template is read on its own. The list is made of the
    "# claude-feat-md: " lines of the parts, so it always matches what is
    built."""
    for part, text in zip(parts, texts, strict=True):
        if _marked(text, FORMER_CLAUDE_MD_MARKER):
            raise Fatal(
                f'{part}: its "{FORMER_CLAUDE_MD_MARKER}" lines are now written'
                f' "{CLAUDE_MD_MARKER}", rename them'
            )
    template = Path(DOCKERFILE_DIR, "CLAUDE-airlock.md").read_text(encoding="utf-8")
    lines = [
        line for line in _text_lines(template) if not line.startswith("- _Placeholder:")
    ]
    lines += ["- " + tool for text in texts for tool in _marked(text, CLAUDE_MD_MARKER)]
    return "\n".join(lines).rstrip("\n")


def _copied(directory: Path) -> Iterator[Path]:
    """Each path in a feature's directory that the build copies, through
    the links to directories in it as copytree goes through them, each
    directory once by what it is: one that leads back up would have no
    end."""
    seen: set[Identity] = set()
    for top, directories, files in os.walk(directory, followlinks=True):
        try:
            this = file_id(os.stat(top))
        except OSError:
            directories.clear()
            continue
        if this in seen:
            directories.clear()
            continue
        seen.add(this)
        for name in (*directories, *files):
            yield Path(top, name)


def _context_dir(file: Path, host: Host, own: OwnFiles) -> Path | None:
    """The directory of a feature's files, next to its fragment, none
    when it has none. Of the user's, it and each path in it the build
    copies asked of own first, see _own."""
    directory = _own(file.with_suffix(""), host, own)
    if not directory.is_dir():
        return None
    if is_within(str(directory), host.user_conf):
        for path in _copied(directory):
            own.reading(str(path))
    return directory


def _feature_files(directory: Path) -> list[Path]:
    """The files of a feature's directory that go into the build, in the
    order of their names."""
    return sorted(
        path
        for path in directory.rglob("*")
        if path.is_file()
        and not any(
            fnmatch.fnmatch(part, pattern)
            for part in path.relative_to(directory).parts
            for pattern in NOT_THE_FEATURES
        )
    )


def _image_tag(
    host: Host, dockerfile: str, claude_md: str, context_dirs: dict[str, Path]
) -> str:
    """The tag of the image: a hash of everything it is built from, the
    files of the build context and the host home included."""
    # The plugin is made of lines of the Dockerfile, so it is in the tag too
    content = f"{host.home}\n{dockerfile}\n{claude_md}\n"
    digest = hashlib.sha256(content.encode())
    for name, directory in context_dirs.items():
        for file in _feature_files(directory):
            digest.update(f"{name}/{file.relative_to(directory)}\n".encode())
            digest.update(file.read_bytes())
    return f"{IMAGE_NAME}:{digest.hexdigest()[:12]}"


def prepare_image(settings: Settings, host: Host, own: OwnFiles) -> Image:
    """Assemble the Dockerfile and the CLAUDE.md baked into the image from
    the base, the selected features and the tail. A feature can come with
    files for its fragment to COPY, in a directory of its name next to the
    fragment, which goes into the build context under that name. The image
    tag is a hash of all of it plus the host home (the image symlinks it to
    /home/sandbox), so editing a part, changing the selection or moving home
    rebuilds, with the layer cache, and each feature set keeps its own
    image. The language servers the parts declare become a plugin in the
    image, which claude is started with (see cli.py), so that a session has
    the servers of its image and no other, whatever the host has enabled.
    Of the user's own, nothing a session can write is read, see own and
    OwnFiles: what is read is kept there to be asked of again."""
    features = {
        name: _feature_file(name, host, own)
        for name in _with_required(selected_features(settings, host, own), host, own)
    }
    parts = [
        Path(DOCKERFILE_DIR, "base.Dockerfile"),
        *features.values(),
        Path(DOCKERFILE_DIR, "tail.Dockerfile"),
    ]
    context_dirs = {
        CLAUDE_CODE_CONTEXT: Path(DOCKERFILE_DIR, CLAUDE_CODE_DIR),
        **{
            name: directory
            for name, file in features.items()
            if (directory := _context_dir(file, host, own)) is not None
        },
    }
    texts = [part.read_text(encoding="utf-8") for part in parts]
    dockerfile = "".join(text.rstrip("\n") + "\n\n" for text in texts)
    claude_md = _sandbox_claude_md(parts, texts)
    servers = language_servers(parts, texts)
    tag = _image_tag(host, dockerfile, claude_md, context_dirs)
    plugin = _lsp_plugin(servers)
    return Image(
        tag, dockerfile, claude_md, context_dirs, plugin, tuple(sorted(servers))
    )


def build_image(image: Image, host: Host, *build_options: str) -> int:
    print(f"Building Claude sandbox image {image.tag}...", file=sys.stderr)
    with tempfile.TemporaryDirectory() as context:
        for name, content in (
            ("Dockerfile", image.dockerfile),
            ("CLAUDE.md", image.claude_md),
        ):
            Path(context, name).write_text(content + "\n", encoding="utf-8")
        for name, directory in image.context_dirs.items():
            shutil.copytree(
                directory,
                Path(context, name),
                ignore=shutil.ignore_patterns(*NOT_THE_FEATURES),
            )
        manifest = Path(context, PLUGIN_CONTEXT, ".claude-plugin", "plugin.json")
        manifest.parent.mkdir(parents=True)
        manifest.write_text(image.plugin + "\n", encoding="utf-8")
        # COPY keeps the modes of the context and the files are root's in
        # the image. Set here, a strict umask on the host would otherwise
        # leave them unreadable to the session's user.
        for directory in (manifest.parent.parent, manifest.parent):
            directory.chmod(0o755)
        for file in (manifest, Path(context, "CLAUDE.md")):
            file.chmod(0o644)
        # Build output goes to stderr, stdout stays clean for the session
        return docker(
            "build",
            *build_options,
            f"--tag={image.tag}",
            f"--label={IMAGE_LABEL}={image.tag}",
            f"--build-arg=HOST_HOME={host.home}",
            context,
            stdout=sys.stderr,
            # For as long as it takes: every feature, without a cache. In
            # the foreground, Ctrl-C ends it as docker ends a build
            timeout=None,
            foreground=True,
        ).returncode


def _short(image_id: str) -> str:
    """An image's id as docker shows it."""
    return image_id.removeprefix("sha256:")[:12]


def id_of(tag: str) -> str | None:
    """The id of the image a tag names, empty when none has it, None when
    docker could not say."""
    said = docker_answer("images", "--no-trunc", "--format={{.ID}}", tag)
    return None if said is None else next(iter(said.split()), "")


def _removed(target: str) -> str | None:
    """Remove an image by its id, or a tag of one, never by force: docker
    refuses one a container uses, stopped too. None once it is gone, else
    why not, in docker's words."""
    ran = docker("rmi", target, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if ran.returncode == 0:
        return None
    said = ran.stderr.strip().splitlines()
    return flat(said[0]) if said else f"docker rmi failed ({ran.returncode})"


def rebuild_image(image: Image, host: Host) -> int:
    """Build the image of the settings again, without the layer cache. The
    tag moves to the new image and leaves the one before it untagged,
    several GB: that one is removed where no container uses it, said
    either way."""
    before = id_of(image.tag)
    status = build_image(image, host, "--no-cache")
    if status == 0 and before != "":
        remove_replaced(image.tag, before)
    return status


def remove_replaced(tag: str, before: str | None) -> None:
    """Remove the image tag named before a rebuild moved it, before its
    id, and say so, or why it is kept. Nothing of one docker no longer
    has."""
    after = id_of(tag)
    if before is not None and after == before:
        return
    if before is None or after is None:
        # Not removed by a guess: an id that is still the tag's is the
        # image the settings ask for
        print(
            f"Whether the rebuild left the image {tag} was before could not be"
            " asked of docker, claude-airlock --prune removes it if it did",
            file=sys.stderr,
        )
        return
    reason = _removed(before)
    if reason is None:
        print(f"Removed {_short(before)}, the image {tag} was before", file=sys.stderr)
    elif NO_SUCH_IMAGE not in reason:
        # Not of one that is gone: a daemon can keep nothing of an image a
        # build moved the tag off
        print(
            f"Kept {_short(before)}, the image {tag} was before: {reason}."
            " claude-airlock --prune removes it once no container uses it",
            file=sys.stderr,
        )


def _listed(*which: str) -> set[tuple[str, str]]:
    """The images docker lists for which, each by its id and its reference,
    UNTAGGED for one without a tag. Fatal when docker cannot list them:
    nothing is removed on a listing that may be short."""
    said = docker_answer("images", "--no-trunc", LISTED, *which)
    if said is None:
        raise Fatal("docker could not list the images, none was removed")
    return {
        (image_id, reference)
        for image_id, _, reference in (
            line.partition("\t") for line in said.split("\n")
        )
        if image_id and reference
    }


def launcher_images() -> set[tuple[str, str]]:
    """The images of the launcher's, by their id and reference: those of
    its repository, built before it labelled them too, and those it
    labelled that have no tag left. A tag of another repository on one of
    them is someone's own, left alone. Those without a tag are asked for
    as dangling: docker images leaves them out otherwise, since Docker 29."""
    labelled = _listed(f"--filter=label={IMAGE_LABEL}", "--filter=dangling=true")
    untagged = {listed for listed in labelled if listed[1] == UNTAGGED}
    return untagged | _listed(IMAGE_NAME)


def prune_images(current: str) -> int:
    """Remove the sandbox images that are not the one the settings ask for
    now, current being its tag. Every edit of a part, change of the
    selection or refreshed pin makes a new image and leaves the one
    before, several GB each. An image without a tag is removed by its id.
    One that a container still uses is kept, docker refuses to remove it,
    and why it is kept is said in docker's words. Another project's
    image, of other features, goes too: it is built again from the layers
    the build cache has, the next time it is asked for."""
    removed = 0
    # Those with a tag first, by it, then those without, by their id
    for image_id, reference in sorted(
        launcher_images(), key=lambda listed: (listed[1] == UNTAGGED, listed[1], listed)
    ):
        if reference == current:
            continue
        untagged = reference == UNTAGGED
        shown = f"{_short(image_id)}, untagged" if untagged else reference
        reason = _removed(image_id if untagged else reference)
        if reason is None:
            removed += 1
            print(f"removed  {shown}")
        else:
            print(f"kept     {shown}: {reason}")
    print(f"{removed} images removed, kept as current: {current}")
    print(
        "Docker's build cache, and untagged images without the launcher's"
        " label, are not the launcher's alone to remove: docker builder prune,"
        " docker image prune"
    )
    return 0
