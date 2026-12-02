#!/usr/bin/env python3
"""A launch that would hide or protect a file in a directory that folds
case, refused: a mount over the file covers one name, and the session
reads or writes it under another case of it."""

from __future__ import annotations

import json
import os
import unittest.mock
from collections.abc import Callable
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock import errors, settings
from claude_airlock.sandbox.mounts import folding

LET_BE = settings.Settings(case_folding=True)


def folding_in(*directories: str) -> Callable[[str], bool]:
    """A probe that has those directories fold case and no other, for
    what is done of what it says: Linux cannot make one that folds."""
    return lambda path: os.path.dirname(path) in directories


class RefusedTest:
    def test_a_file_to_hide_where_case_folds_ends_the_launch(self, tmp_path: Path):
        secrets = tmp_path / ".env"
        secrets.touch()
        with pytest.raises(errors.Fatal) as refused:
            folding.refuse_case_folding(
                settings.Settings(),
                [str(secrets)],
                [],
                folding_in(str(tmp_path)),
            )
        said = str(refused.value)
        # The file, why, and the three ways on
        assert said.startswith(f"{secrets} is to be hidden from a session")
        assert "read it under another case of its name (.ENV)" in said
        assert '"APFS (Case-sensitive)" volume made with Disk Utility' in said
        assert "keep files of secrets out of it" in said
        assert said.endswith("set CLAUDE_AIRLOCK_CASE_FOLDING=1 to launch anyway")

    def test_a_file_to_protect_where_case_folds_ends_the_launch(self, tmp_path: Path):
        makefile = tmp_path / "Makefile"
        makefile.touch()
        with pytest.raises(errors.Fatal) as refused:
            folding.refuse_case_folding(
                settings.Settings(),
                [],
                [str(makefile)],
                folding_in(str(tmp_path)),
            )
        said = str(refused.value)
        assert said.startswith(f"{makefile} is protected by CLAUDE_AIRLOCK_PROTECT")
        assert "write it under another case of its name (mAKEFILE)" in said
        assert "protect a directory instead" in said

    def test_a_name_with_no_case_of_ascii_is_said_without_one(self, tmp_path: Path):
        key = tmp_path / "1234"
        key.touch()
        with pytest.raises(errors.Fatal, match=r"of its name, which nothing hides"):
            folding.refuse_case_folding(
                settings.Settings(), [str(key)], [], folding_in(str(tmp_path))
            )

    def test_a_directory_stands_in_any_case_and_is_not_asked_about(
        self, tmp_path: Path
    ):
        # Covered, or protected whole: Linux keeps one name for a directory
        covered = tmp_path / "closed"
        covered.mkdir()
        (tmp_path / "to-it").symlink_to(covered)
        asked: list[str] = []

        def folds(path: str) -> bool:
            asked.append(path)
            return True

        found = folding.refuse_case_folding(
            settings.Settings(),
            [str(covered)],
            [str(tmp_path / "to-it")],
            folds,
        )
        assert (found, asked) == ([], [])

    def test_where_case_tells_names_apart_nothing_is_refused(self, tmp_path: Path):
        secrets = tmp_path / ".env"
        secrets.touch()
        found = folding.refuse_case_folding(
            settings.Settings(), [str(secrets)], [str(secrets)], folding_in()
        )
        assert found == []


class LetBeTest:
    def test_the_setting_launches_and_says_where_case_folds(self, tmp_path: Path):
        mac, linux = tmp_path / "mac", tmp_path / "linux"
        for directory in (mac, linux):
            directory.mkdir()
            for name in (".env", ".netrc", "Makefile"):
                (directory / name).touch()
        asked: list[str] = []

        def folds(path: str) -> bool:
            asked.append(path)
            return os.path.dirname(path) == str(mac)

        found = folding.refuse_case_folding(
            LET_BE,
            [str(mac / ".env"), str(linux / ".env"), str(mac / ".netrc")],
            [str(mac / "Makefile"), str(linux / "Makefile")],
            folds,
        )
        # Each directory once, asked once
        assert found == [str(mac)]
        assert asked == [str(mac / ".env"), str(linux / ".env")]

    def test_a_directory_is_asked_by_where_it_leads(self, tmp_path: Path):
        real = tmp_path / "real"
        real.mkdir()
        (real / ".env").touch()
        (tmp_path / "link").symlink_to(real)
        found = folding.refuse_case_folding(
            LET_BE, [str(tmp_path / "link" / ".env")], [], folding_in(str(real))
        )
        assert found == [str(real)]


class ProbeTest:
    def test_it_agrees_with_the_file_system_it_runs_on(self, tmp_path: Path):
        # Holds everywhere: on Linux A is no file, on the APFS of macOS
        # as it comes it is a
        (tmp_path / "a").touch()
        assert folding.folds_case(str(tmp_path / "a")) == (tmp_path / "A").exists()

    def test_a_name_with_no_case_is_told_by_another_in_its_directory(
        self, tmp_path: Path
    ):
        (tmp_path / "1234").touch()
        (tmp_path / "b").touch()
        folds = folding.folds_case(str(tmp_path / "1234"))
        assert folds == (tmp_path / "B").exists()
        # And a file that is gone, by those that are there
        assert folding.folds_case(str(tmp_path / ".env")) == folds

    def test_a_directory_that_cannot_tell_is_told_by_the_one_above(
        self, tmp_path: Path
    ):
        # Nothing in the directory has a letter to swap the case of
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "1234").touch()
        above = (tmp_path / "PLAIN").exists()
        assert folding.folds_case(str(plain / "1234")) == above
        # A directory that cannot be looked into, as a session can close
        # one to the launcher
        for mode in (0o300, 0):
            closed = tmp_path / "closed"
            closed.mkdir()
            (closed / "5678").touch()
            (closed / "b").touch()
            closed.chmod(mode)
            try:
                if os.access(closed, os.R_OK):
                    pytest.skip("run as root, whom a mode does not close it to")
                folds = folding.folds_case(str(closed / "5678"))
                assert folds == (tmp_path / "CLOSED").exists()
            finally:
                closed.chmod(0o700)
                for name in ("5678", "b"):
                    (closed / name).unlink()
                closed.rmdir()

    def test_where_nothing_on_its_file_system_can_tell_it_folds(self, tmp_path: Path):
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "1234").touch()
        # The way up leaves the file system at once
        with unittest.mock.patch.object(
            folding, "_one_file_system", return_value=False
        ):
            assert folding.folds_case(str(plain / "1234"))

    def test_another_case_that_is_the_same_file_folds(self, tmp_path: Path):
        secrets = tmp_path / ".env"
        secrets.touch()
        other = tmp_path / ".ENV"
        if other.exists():
            pytest.skip("this file system folds case itself, see the check above")
        # Linux makes one name another's as a file system that folds would
        os.link(secrets, other)
        assert folding.folds_case(str(secrets))
        # Not two files that differ by case alone, which only one that
        # tells case apart has
        other.unlink()
        other.touch()
        assert not folding.folds_case(str(secrets))


class LaunchTest(LauncherTest):
    """The launcher holds what it hides and protects to where case folds,
    with a second name of a file standing in for another case of it, as a
    file system that folds case has: Linux cannot make one."""

    @pytest.fixture(autouse=True)
    def folded(self, sandbox: None) -> None:
        if (self.project / ".ENV").exists():
            pytest.skip("this file system folds case itself")
        os.link(self.project / ".env", self.project / ".ENV")

    def test_a_launch_that_would_hide_a_file_where_case_folds_is_refused(self):
        result = self.launch(CLAUDE_AIRLOCK_CASE_FOLDING="0")
        self.assert_refused(result, "is to be hidden from a session")
        assert "CLAUDE_AIRLOCK_CASE_FOLDING=1" in result.stderr

    def test_the_setting_starts_it_and_its_start_says_so(self):
        result = self.launch(CLAUDE_AIRLOCK_CASE_FOLDING="1")
        assert result.status == 0, result.stderr
        assert result.flags
        notes = Path(self.host.state.starts.path).read_text().splitlines()
        [start] = [json.loads(note) for note in notes if '"started"' in note]
        assert "case-folding" in start["open"]
