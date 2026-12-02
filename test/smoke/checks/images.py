"""Checks, against the real daemon, that an image of the launcher's label
is found once a build moved its tag off it, as docker lists it then, and
that what a rebuild does with the image it replaced removes it by its id.
With two images of one small file each, under a tag of the check's own,
both removed at the end: none of the launcher's own images is touched.

A daemon can keep nothing of an image a build moved the tag off: there is
nothing to find then, and what a rebuild does with it is to say nothing.
Where one is kept and not found, what docker holds of it is said.

Usage: images.py"""

from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
from pathlib import Path

from records import require

from claude_airlock.sandbox.image import (
    IMAGE_LABEL,
    UNTAGGED,
    id_of,
    launcher_images,
    remove_replaced,
)

TAG = "claude-airlock-smoke:images"


def built(marker: str) -> str:
    """The id of an image of one file, labelled as the launcher labels
    what it builds, under the check's tag."""
    with tempfile.TemporaryDirectory() as context:
        Path(context, "marker").write_text(marker)
        Path(context, "Dockerfile").write_text("FROM scratch\nCOPY marker /marker\n")
        subprocess.run(
            [
                *("docker", "build", "--quiet", f"--tag={TAG}"),
                f"--label={IMAGE_LABEL}={TAG}",
                context,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    said = id_of(TAG)
    require(said, f"no image has the tag {TAG} once built")
    return str(said)


def docker_says(*args: str) -> str:
    """What docker writes, of its output and of its errors, on one line."""
    ran = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    return " ".join((ran.stdout + ran.stderr).split())


def kept(image: str) -> bool:
    """Whether docker has an image, by its id."""
    ran = subprocess.run(
        ["docker", "image", "inspect", image], capture_output=True, check=False
    )
    return ran.returncode == 0


def replaced_quietly() -> str:
    """What a rebuild says of the image it replaced, see remove_replaced."""
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
        remove_replaced(TAG, first)
    return said.getvalue()


first = built("first")
second = built("second")
try:
    require(first != second, "the second build did not make another image")
    if not kept(first):
        require(not replaced_quietly(), "a rebuild spoke of an image that is gone")
    else:
        listed = launcher_images()
        require(
            (first, UNTAGGED) in listed,
            "the image left untagged is not listed:"
            f" {sorted(listed)}\ndocker has it as: "
            + docker_says(
                "image",
                "inspect",
                "--format={{json .RepoTags}} {{json .Config.Labels}}",
                first,
            )
            + "\nlabelled, with --all: "
            + docker_says(
                "images",
                "--all",
                "--no-trunc",
                f"--filter=label={IMAGE_LABEL}",
                "--format={{.ID}} {{.Repository}}:{{.Tag}}",
            ),
        )
        # A tag of another repository than the launcher's is not its to remove
        require(
            (second, TAG) not in listed, f"a tag of the check's is listed: {listed}"
        )
        remove_replaced(TAG, first)
        require(
            (first, UNTAGGED) not in launcher_images(),
            "the image replaced is still there",
        )
    require(id_of(TAG) == second, "the image of the tag went too")
finally:
    for image in (second, first):
        subprocess.run(["docker", "rmi", image], check=False, capture_output=True)
