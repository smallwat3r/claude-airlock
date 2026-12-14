"""The checks that went wrong, said as annotations of a job of GitHub
Actions (ci_annotations.py): each at its file and line, as many as
GitHub shows, a run stopped before its end with why, and none of it
anywhere else."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from ci_annotations import MOST_NAMED, commands_of

HERE = Path(__file__).resolve().parent

CHECKS = """
import pytest

def test_passes():
    assert True

def test_fails():
    assert 1 == 2, "one is not two"

@pytest.mark.parametrize("name", ["a,b:c%d\\nnext"])
def test_named_oddly(name):
    raise ValueError(name)

@pytest.fixture
def broken():
    raise RuntimeError("no fixture")

def test_set_up_fails(broken):
    pass
"""


def run_checks(
    tmp_path: Path, source: str, *, on_github: bool
) -> subprocess.CompletedProcess[str]:
    """A run of pytest on checks of a file of their own, with the plugin,
    under GitHub Actions or not."""
    (tmp_path / "test_some.py").write_text(textwrap.dedent(source))
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in ("GITHUB_ACTIONS", "PYTEST_ADDOPTS")
    }
    env["PYTHONPATH"] = str(HERE)
    if on_github:
        env["GITHUB_ACTIONS"] = "true"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "ci_annotations",
            "-p",
            "no:cacheprovider",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def errors(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("::")]


def test_each_check_that_went_wrong_is_said_at_where_it_did(tmp_path: Path):
    run = run_checks(tmp_path, CHECKS, on_github=True)
    assert run.returncode == pytest.ExitCode.TESTS_FAILED, run.stdout
    said = errors(run.stdout)
    assert said[0] == (
        "::error file=test_some.py,line=8,title=failed::"
        "test_some.py::test_fails - AssertionError: one is not two"
    )
    # A percent sign is written as GitHub reads one back, the line break
    # of an id pytest writes as \n itself, and only the first line of
    # what went wrong is said
    assert said[1] == (
        "::error file=test_some.py,line=12,title=failed::"
        "test_some.py::test_named_oddly[a,b:c%25d\\nnext] - ValueError: a,b:c%25d"
    )
    assert said[2] == (
        "::error file=test_some.py,line=16,title=error::"
        "test_some.py::test_set_up_fails - RuntimeError: no fixture"
    )
    assert len(said) == 3


def test_a_run_stopped_before_its_end_says_why(tmp_path: Path):
    stopped = """
    import pytest

    def test_first():
        assert True

    def test_stops():
        pytest.exit("session-timeout: 2520.0 sec exceeded")

    def test_never_run():
        assert True
    """
    run = run_checks(tmp_path, stopped, on_github=True)
    assert run.returncode == pytest.ExitCode.INTERRUPTED, run.stdout
    assert errors(run.stdout) == [
        (
            "::error title=stopped::the checks were stopped before their end,"
            " after 1 passed: session-timeout: 2520.0 sec exceeded"
        )
    ]


def test_nothing_is_said_away_from_github(tmp_path: Path):
    run = run_checks(tmp_path, CHECKS, on_github=False)
    assert run.returncode == pytest.ExitCode.TESTS_FAILED
    assert errors(run.stdout) == []


def test_no_more_are_named_than_github_shows(tmp_path: Path):
    many = "\n".join(
        f"def test_{n}():\n    assert False\n" for n in range(MOST_NAMED + 5)
    )
    run = run_checks(tmp_path, many, on_github=True)
    said = errors(run.stdout)
    assert len(said) == MOST_NAMED + 1
    assert said[-1] == "::error title=more::5 more went wrong, see the job's log"
    # And nothing for a run that went well
    assert commands_of({"passed": [object()]}, None, tmp_path) == []
