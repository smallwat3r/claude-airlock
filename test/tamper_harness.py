"""What the checks of the files a session changed share: what is said of
them, and one look at them."""

from __future__ import annotations

from pathlib import Path

from harness import LauncherTest

from claude_airlock.sandbox.check import bounded
from claude_airlock.sandbox.check import fingerprint as watched


def a_look() -> bounded.Look:
    """A look of a fingerprint, within the work of a check of its own."""
    return bounded.Look.of_a_fingerprint(bounded.check_budget())


def config_hash(config: str) -> str:
    """What the fingerprint of a session has of a git config."""
    fingerprint: dict[str, str] = {}
    watched.hash_git_config(config, fingerprint, a_look())
    return fingerprint[config]


# What is said before the build files a session changed
BUILD_FILES_REPORT = "these files that your tools run on the host"


class TamperedTest(LauncherTest):
    """Sessions that change what runs commands on the host."""

    REPORT = "changed files that can run commands on the host"

    def worktree(self, name: str = "side") -> Path:
        """The directory git keeps for a working tree made of the
        project's (git worktree add), as git leaves it."""
        kept = self.project / ".git" / "worktrees" / name
        kept.mkdir(parents=True)
        (kept / "HEAD").write_text("ref: refs/heads/side\n")
        (kept / "commondir").write_text("../..\n")
        return kept
