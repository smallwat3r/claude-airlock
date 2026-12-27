"""What the checks of a session's home share: what is swapped, closed or put
back in it as the launcher looks, and where its parts are mounted."""

from __future__ import annotations

import contextlib
import os
import stat
import sys
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from unittest import mock

import pytest
from harness import LauncherTest

from claude_airlock import settings

# Where the temporary directories tell one case of a name from another, as
# those of macOS do not (see FOLDS_CASE of harness.py)
tells_case_apart = pytest.mark.skipif(
    sys.platform == "darwin", reason="the temporary directories fold case"
)


def theirs_in(home_dir: Path) -> Path:
    """A directory of the user's out of the base, for a link in the base
    to lead to: a file and a directory by the names a launch makes or
    removes in the base, neither to be written."""
    theirs = home_dir / "theirs"
    (theirs / "x.md").mkdir(parents=True)
    for file in (theirs / "precious", theirs / "x.md" / "kept"):
        file.write_text("the user's own\n")
        file.chmod(0o400)
    (theirs / "x.md").chmod(0o500)
    return theirs


def kept_in(directory: Path) -> dict[str, tuple[int, bytes | None]]:
    """What a directory holds, itself among it, each by its name there:
    its mode, and what a file says."""
    held = {}
    for path in (directory, *sorted(directory.rglob("*"))):
        mode = path.lstat().st_mode
        said = path.read_bytes() if stat.S_ISREG(mode) else None
        held[str(path.relative_to(directory))] = (stat.S_IMODE(mode), said)
    return held


@contextlib.contextmanager
def swapped_once_seen(
    seen: Path,
    into: Path,
    swapped: Path | None = None,
    kind: Callable[[int], bool] = stat.S_ISDIR,
) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: the moment
    the launcher finds a directory by a name of the base (seen), looked
    at or opened, or what is of another kind when told, another name
    there (swapped, the same one unless told) is moved aside and a link
    to what is the user's (into) put in its place. A real one exchanges
    the two names in a loop, the look is made to stand in for the
    timing."""
    swapped = swapped or seen
    real = {call: getattr(os, call) for call in ("lstat", "stat", "open")}
    done: list[str] = []

    def looked(call: str, target, *args, **kwargs):
        found = real[call](target, *args, **kwargs)
        by_name = target == seen.name and kwargs.get("dir_fd") is not None
        if not done and (by_name or str(target) == str(seen)):
            about = real["stat"](found) if call == "open" else found
            if kind(about.st_mode):
                done.append(call)
                swapped.rename(swapped.with_name(f"{swapped.name}.aside"))
                swapped.symlink_to(into)
        return found

    with contextlib.ExitStack() as patched:
        for call in real:
            patched.enter_context(mock.patch.object(os, call, partial(looked, call)))
        yield
    assert done, f"the launcher never came by {seen}"


@contextlib.contextmanager
def closed_once_called(call: str, name: str, directory: Path) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: right before
    the launcher makes a call of os by a name in an open directory, it
    takes every right to a directory of the base away."""
    real = getattr(os, call)

    def called(what, *args, **kwargs):
        if what == name:
            directory.chmod(0)
        return real(what, *args, **kwargs)

    with mock.patch.object(os, call, called):
        yield


class MountedHomeTest(LauncherTest):
    """Sessions launched with a ~/.claude of the host's."""

    CLAUDE = "/home/sandbox/.claude"

    def mounted_at(self, flags: list[str], target: str) -> list[str]:
        return [
            flag
            for flag in flags
            if flag.startswith("--volume=") and flag.split(":")[1] == target
        ]

    def dotfiles_given(self, *names: str) -> Path:
        """Parts of ~/.claude kept in a repository of dotfiles, linked to
        from there, that a session was given: mounted while they lead
        where the user had them, and the repository remembered as one a
        session could write. The repository."""
        claude = self.home / ".claude"
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        for name in names:
            if name in settings.CONFIG_FILES:
                (dotfiles / name).write_text("{}\n")
                (claude / name).unlink()
            else:
                (dotfiles / name).mkdir()
                if (claude / name).exists():
                    (claude / name).rmdir()
            (claude / name).symlink_to(dotfiles / name)
        result = self.launch("--add-dir", str(dotfiles))
        assert result.status == 0, result.stderr
        for name in names:
            mode = "z" if name in ("plugins", "projects") else "ro,z"
            assert f"--volume={claude / name}:{self.CLAUDE}/{name}:{mode}" in (
                result.flags
            )
        (self.work / "log").unlink()
        return dotfiles
