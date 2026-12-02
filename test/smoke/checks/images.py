"""Checks, against the real daemon, that an image of the launcher's label
is found once a build moved its tag off it, as docker lists it then, and
that what a rebuild does with the image it replaced removes it by its id.
With two images of one small file each, under a tag of the check's own,
both removed at the end: none of the launcher's own images is touched.

Usage: images.py"""

from __future__ import annotations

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


first = built("first")
second = built("second")
try:
    require(first != second, "the second build did not make another image")
    listed = launcher_images()
    require(
        (first, UNTAGGED) in listed, f"the image left untagged is not listed: {listed}"
    )
    # A tag of another repository than the launcher's is not its to remove
    require((second, TAG) not in listed, f"a tag of the check's is listed: {listed}")
    remove_replaced(TAG, first)
    require(
        (first, UNTAGGED) not in launcher_images(), "the image replaced is still there"
    )
    require(id_of(TAG) == second, "the image of the tag went too")
finally:
    for image in (second, first):
        subprocess.run(["docker", "rmi", image], check=False, capture_output=True)
