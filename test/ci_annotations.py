"""What a run of the checks on GitHub Actions says of how it went where
GitHub's public API shows it: each check that failed, or could not be
set up or collected, as an error of the job at its file and line, and a
run stopped before its end (CI's session timeout) with why. Without these
the annotations say only that make ended with 2, whichever way the checks
went (see ci_commands.py). The checks that failed head the summary of the
run too: the coverage job fails no run, whatever fails in it. Turned on by
conftest.py under GitHub Actions, by -p ci_annotations elsewhere."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from ci_commands import as_property, data

# The most errors GitHub shows of a step, and of them those that name a
# check: one is kept to say how many more went wrong, one for a run
# stopped before its end
MOST_ANNOTATIONS = 10
MOST_NAMED = MOST_ANNOTATIONS - 2
# The most characters of what went wrong an annotation says, after the
# check's name: its first line, the rest is in the log
MOST_SAID = 300
# How a check went wrong, by what the terminal's summary counts it as,
# and what its annotation is titled
WENT_WRONG = (("failed", "failed"), ("error", "error"))


def annotate(config: pytest.Config) -> None:
    """Have the run say its checks that went wrong as annotations, under
    GitHub Actions alone, and in the process that reports them: not in
    a worker of pytest-xdist, whose reports the controller says."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or hasattr(config, "workerinput"):
        return
    config.pluginmanager.register(Annotations(), "ci-annotations")


def pytest_configure(config: pytest.Config) -> None:
    annotate(config)


class Annotations:
    """What the run says at its end, see commands_of, with why it was
    stopped when it was."""

    def __init__(self) -> None:
        self.stopped = ""

    def pytest_keyboard_interrupt(
        self, excinfo: pytest.ExceptionInfo[BaseException]
    ) -> None:
        self.stopped = str(excinfo.value) or excinfo.typename

    def pytest_terminal_summary(
        self,
        terminalreporter: pytest.TerminalReporter,
        exitstatus: int,
        config: pytest.Config,
    ) -> None:
        stats = terminalreporter.stats
        stopped = self.stopped if exitstatus == pytest.ExitCode.INTERRUPTED else None
        for line in commands_of(stats, stopped, config.rootpath):
            terminalreporter.write_line(line)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as file:
                file.write(summary_of(stats, stopped))


def went_wrong(
    stats: Mapping[str, Sequence[object]],
) -> list[tuple[str, pytest.TestReport | pytest.CollectReport]]:
    """The checks that went wrong, each with what its annotation is
    titled."""
    return [
        (title, report)
        for kind, title in WENT_WRONG
        for report in stats.get(kind, ())
        if isinstance(report, (pytest.TestReport, pytest.CollectReport))
    ]


def summary_of(stats: Mapping[str, Sequence[object]], stopped: str | None) -> str:
    """What went wrong as the summary of a run has it, in Markdown: that
    it was stopped before its end (see commands_of), then how many checks
    went wrong and the first of them by name. Nothing for a run that went
    well."""
    said = "" if stopped is None else "### The checks were stopped before their end\n\n"
    wrong = went_wrong(stats)
    if wrong:
        count = f"{len(wrong)} check{'' if len(wrong) == 1 else 's'} went wrong"
        # A block of code, by its indent: a name can hold any mark of
        # Markdown
        names = "".join(f"    {report.nodeid}\n" for _, report in wrong[:MOST_NAMED])
        said += f"### {count}\n\n{names}\n"
    return said


def commands_of(
    stats: Mapping[str, Sequence[object]], stopped: str | None, root: Path
) -> list[str]:
    """The workflow commands of the checks that went wrong, each at the
    place it went wrong in, no more than MOST_NAMED of them and a line
    for the rest, then one for a run stopped before its end (stopped,
    none for one that was not)."""
    wrong = went_wrong(stats)
    lines = [_annotation(title, report, root) for title, report in wrong[:MOST_NAMED]]
    if len(wrong) > MOST_NAMED:
        more = len(wrong) - MOST_NAMED
        lines.append(f"::error title=more::{more} more went wrong, see the job's log")
    if stopped is not None:
        passed = len(stats.get("passed", ()))
        said = data(_cut(f"after {passed} passed: {stopped}"))
        lines.append(
            f"::error title=stopped::the checks were stopped before their end, {said}"
        )
    return lines


def _annotation(
    title: str, report: pytest.TestReport | pytest.CollectReport, root: Path
) -> str:
    """The workflow command of one check that went wrong."""
    path, line = _where(report, root)
    where = f"file={as_property(path)}" + (f",line={line}" if line else "")
    said = _cut(f"{report.nodeid} - {_why(report)}")
    return f"::error {where},title={as_property(title)}::{data(said)}"


def _where(
    report: pytest.TestReport | pytest.CollectReport, root: Path
) -> tuple[str, int | None]:
    """The file and line a check went wrong at, as the repository has
    them: where it raised when that is in the repository, else the check
    itself."""
    crash = getattr(report.longrepr, "reprcrash", None)
    if crash is not None:
        raised = Path(crash.path)
        if raised.is_absolute() and raised.is_relative_to(root):
            return raised.relative_to(root).as_posix(), crash.lineno
    path, line, _ = report.location or (report.fspath, None, "")
    return path, None if line is None else line + 1


def _why(report: pytest.TestReport | pytest.CollectReport) -> str:
    """The first line of what went wrong, its message where it has one."""
    crash = getattr(report.longrepr, "reprcrash", None)
    said = crash.message if crash is not None else report.longreprtext
    return next((line for line in said.splitlines() if line.strip()), "no word of why")


def _cut(text: str) -> str:
    return text if len(text) <= MOST_SAID else f"{text[: MOST_SAID - 3]}..."
