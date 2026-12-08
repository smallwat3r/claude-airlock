"""Where a path is, against a directory: as both are written, or by where
they lead. The name of each says which.

  is_strictly_under,       as the paths are written, nothing is resolved:
  is_within, overlap,      whoever asks resolves them first where a link
  nearest                  counts
  leads_under              as they are written, or by where they lead: a
                           link into a directory is in it
  resolved_within,         by where they lead alone
  resolved_overlap

And the name a project's places are given, in docker and in the state
directory, see project_slug."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Iterable

# Of the name of a project, as much as names its records: a file takes no
# more than 255 bytes for a name, and the launcher puts more after it
SLUG_WIDTH = 200


def is_strictly_under(path: str, directory: str) -> bool:
    """Whether a path is under a directory, not the directory itself (see
    is_within for either). By both as they are written, neither is
    resolved: who asks resolves them first where a link counts. The root
    holds every other path, and not itself."""
    top = directory.rstrip(os.sep)
    return path.startswith(top + os.sep) and path.rstrip(os.sep) != top


def is_within(path: str, directory: str) -> bool:
    """Whether a path is a directory or under it, see is_strictly_under.
    The directory with a separator at its end too."""
    return _trimmed(path) == _trimmed(directory) or is_strictly_under(path, directory)


def _trimmed(path: str) -> str:
    """A path without the separators at its end, but the root."""
    return path.rstrip(os.sep) or path[:1]


def overlap(one: str, other: str) -> bool:
    """Whether one of two directories is the other or is inside it,
    either way round, see is_within."""
    return is_within(one, other) or is_within(other, one)


def nearest(
    path: str,
    roots: Iterable[str],
    *,
    within: Callable[[str, str], bool],
) -> str | None:
    """Of some directories, the one nearest above a path, by within:
    is_strictly_under, or is_within for one that is a root itself too.
    None when the path is in none of them. As they are written, whoever
    asks resolves them first where a link counts."""
    return max((root for root in roots if within(path, root)), key=len, default=None)


def leads_under(path: str, directory: str) -> bool:
    """Whether a path is under a directory as both are written, or by
    where they lead: a link into it is in it."""
    if is_strictly_under(path, directory):
        return True
    return is_strictly_under(os.path.realpath(path), os.path.realpath(directory))


def resolved_within(path: str, root: str) -> str | None:
    """Where a path is within a directory as that directory is written,
    none when it is not within it. By where the two lead, either can be
    reached through a link."""
    real_path, real_root = os.path.realpath(path), os.path.realpath(root)
    if not is_within(real_path, real_root):
        return None
    return os.path.normpath(os.path.join(root, os.path.relpath(real_path, real_root)))


def resolved_overlap(one: str, other: str) -> bool:
    """Whether one of two directories is the other or is inside it,
    either way round, by where each leads: a link to a directory is the
    directory."""
    return overlap(os.path.realpath(one), os.path.realpath(other))


def docker_safe_name(name: str) -> str:
    """A name as docker and the file system take it, each other character
    a dash."""
    return re.sub(r"[^A-Za-z0-9_.-]", "-", name)


def project_slug(project_dir: str) -> str:
    """A name for a project that docker and the filesystem take, and that
    two projects of the same name do not share: its last part, no more
    of it than SLUG_WIDTH, and a hash of its whole path."""
    suffix = hashlib.sha256(project_dir.encode()).hexdigest()[:8]
    name = docker_safe_name(os.path.basename(project_dir))[:SLUG_WIDTH]
    return f"{name}-{suffix}"
