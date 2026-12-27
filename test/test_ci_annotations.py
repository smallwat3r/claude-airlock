"""The checks that went wrong, said as annotations of a job of GitHub
Actions (ci_annotations.py): each at its file and line, as many as
GitHub shows, a run stopped before its end with why, and none of it
anywhere else. With the last words of a step that failed
(ci_commands.py)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from ci_annotations import MOST_NAMED, commands_of, summary_of
from ci_commands import MOST_LINES, MOST_OF_A_LINE, MOST_SAID, said_of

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
        if name not in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY", "PYTEST_ADDOPTS")
    }
    env["PYTHONPATH"] = str(HERE)
    if on_github:
        env["GITHUB_ACTIONS"] = "true"
        env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "summary.md")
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
    # And at the head of the run's summary, which a job that fails no run
    # is read by
    assert (tmp_path / "summary.md").read_text() == (
        "### 3 checks went wrong\n\n"
        "    test_some.py::test_fails\n"
        "    test_some.py::test_named_oddly[a,b:c%d\\nnext]\n"
        "    test_some.py::test_set_up_fails\n\n"
    )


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
    said = (tmp_path / "summary.md").read_text()
    assert said == "### The checks were stopped before their end\n\n"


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
    assert summary_of({"passed": [object()]}, None) == ""


def test_the_last_lines_of_a_step_that_failed_are_one_error(tmp_path: Path):
    def command_of(log: Path) -> str:
        script = [sys.executable, str(HERE / "ci_commands.py"), "make rebuild"]
        run = subprocess.run(
            [*script, str(log)], capture_output=True, text=True, check=True
        )
        return run.stdout

    log = tmp_path / "said.log"
    steps = [f"#{n} RUN step {n}" for n in range(MOST_LINES)]
    failed = "\x1b[31mERROR: 100% of it\x1b[0m"
    log.write_text("\n".join([*steps, "", failed, "make: *** Error 1\r", ""]))
    kept = "%0A".join(steps[2:])
    assert command_of(log) == (
        f"::error title=make rebuild::{kept}"
        "%0AERROR: 100%25 of it%0Amake: *** Error 1\n"
    )
    # Nor is a step that kept nothing passed over
    for nothing in (tmp_path / "none.log", tmp_path / "empty.log"):
        if nothing.name == "empty.log":
            nothing.touch()
        assert command_of(nothing) == "::error title=make rebuild::it said nothing\n"


def test_a_check_of_the_smoke_test_that_failed_early_is_said(tmp_path: Path):
    log = tmp_path / "said.log"
    after = [f"ok   check {number}" for number in range(MOST_LINES * 2)]
    last = [*after, "", "Some checks failed.", "make: *** [Makefile:133] Error 1"]
    lines = [
        "Preflight",
        "ok   docker daemon is reachable",
        "FAIL the session starts",
        "     curl: (22) 404",
        "     gave up",
        "ok   next",
        "FAIL session exited with an error, see below",
        "docker: Error response from daemon: no space left on device",
        "",
        "claude-airlock: the session did not start",
        *last,
    ]
    log.write_text("\n".join(lines))
    said = [line for line in last if line][-MOST_LINES:]
    assert said_of(log).split("\n") == [
        *lines[2:5],
        "...",
        *lines[6:8],
        lines[9],
        "...",
        *said,
    ]
    # Of more than are said, the last, which a program ends on
    notes = [f"claude-airlock: note {number}" for number in range(12)]
    log.write_text("\n".join([lines[6], *notes, "docker: no space left", *after]))
    assert "docker: no space left" in said_of(log)
    # What failed ahead of why, where there is no room for all of it
    many = [line for n in range(38) for line in (f"FAIL {n}", *["x" * 400] * 5)]
    log.write_text("\n".join(many))
    assert {f"FAIL {n}" for n in range(38)} <= set(said_of(log).split("\n"))


def test_why_a_step_of_an_image_failed_is_said_whatever_its_length(tmp_path: Path):
    # Docker prints the lines of the Dockerfile the step is after what the
    # step said: more of them than are said of the end of a log
    log = tmp_path / "said.log"
    source = [f" {number:3} | >>> RUN line {number}" for number in range(40)]
    command = "RUN set -eu; " + "x" * 2000
    step = [f" > [stage-0  7/20] {command}:", "12.9 404 Not Found"]
    ended = f"ERROR: failed to solve: {command}: exit code: 22"
    lines = [
        *(f"#11 {number}.0 fetched" for number in range(100)),
        "#12 ERROR: exit code: 22",
        # What another step said meanwhile, as long as all that is kept
        *(f"#13 {number}.0 " + "p" * 400 for number in range(12)),
        "------",
        *step,
        "------",
        "base.Dockerfile:12",
        "--------------------",
        *source,
        "--------------------",
        ended,
    ]
    log.write_text("\n".join(lines))
    said = said_of(log).split("\n")
    assert said[0] == "#12 ERROR: exit code: 22"
    at = said.index(step[1])
    assert said[at - 1].startswith(" > [stage-0  7/20] RUN set -eu; ")
    # A long line without its middle
    assert said[-1].startswith("ERROR: failed to solve: RUN set -eu; ")
    assert said[-1].endswith("xxx: exit code: 22")
    assert max(map(len, said)) == MOST_OF_A_LINE


def test_no_more_is_said_than_github_keeps(tmp_path: Path):
    log = tmp_path / "said.log"
    why = "FAIL the first of them"
    log.write_text("\n".join([why, *(f"{n} " + "x" * 400 for n in range(30)), "end"]))
    said = said_of(log)
    assert len(said) <= MOST_SAID
    # Neither end of it is what goes
    assert (said.split("\n")[0], said.split("\n")[-1]) == (why, "end")
    log.write_text("\n".join(f"FAIL {n} " + "x" * 400 for n in range(30)))
    assert len(said_of(log)) <= MOST_SAID
    assert said_of(log).startswith("FAIL 0 ")
