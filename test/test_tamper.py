#!/usr/bin/env python3
"""The check for files a session changed that can run commands on the host
or that Claude follows there: how it looks at them, by its bounds, and
that of the launcher itself."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
import unittest.mock
from pathlib import Path

import pytest
from harness import LauncherTest
from tamper_harness import TamperedTest, a_look, config_hash

from claude_airlock.budget import Budget, Spent
from claude_airlock.sandbox.check import bounded, build_files, tamper, tampered
from claude_airlock.sandbox.check import fingerprint as watched


class Ticking:
    """A clock a second further on each time it is read."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1
        return self.now


def cut_by_deadline(seconds: int) -> Budget:
    """The work of a check, of the usual counts, whose deadline is past
    once its clock was read so many times."""
    return Budget(
        seconds,
        most_bytes=bounded.MOST_PARSED_BYTES,
        most_steps=bounded.MOST_STEPS,
        clock=Ticking(),
    )


class TamperingTest(TamperedTest):
    def test_what_is_no_plain_file_is_hashed_as_unreadable(self):
        pipe = self.work / "pipe"
        os.mkfifo(pipe)
        assert bounded.file_hash(str(pipe)) == "unreadable"
        assert config_hash(str(pipe)) == "unreadable"
        assert bounded.file_hash(str(self.work / "none")) == "unreadable"
        # A link to one says where it leads, and is not opened either
        link = self.work / "link"
        link.symlink_to(pipe)
        assert bounded.file_hash(str(link)) != "unreadable"

    def test_a_link_to_a_directory_is_reported_and_not_followed(self):
        result = self.launch(session="mkdir .claude; ln -s / .claude/skills")
        assert f"  {self.project}/.claude/skills\n" in result.stderr
        assert "/etc/" not in result.stderr

    def test_what_a_link_into_the_project_leads_to_is_watched(self):
        # Hooks and skills kept in a repository, linked to where git and
        # Claude look: changed behind the link, with the link as it was
        kept = self.project / "kept"
        (kept / "hooks").mkdir(parents=True)
        (kept / "commands").mkdir()
        hooks = self.project / ".git" / "hooks"
        shutil.rmtree(hooks)
        hooks.symlink_to(kept / "hooks")
        commands = self.home / ".claude" / "commands"
        shutil.rmtree(commands, ignore_errors=True)
        commands.symlink_to(kept / "commands")
        result = self.launch(
            session="echo x > kept/hooks/pre-commit; echo x > kept/commands/ship.md"
        )
        assert f"  {hooks}/pre-commit\n" in result.stderr
        assert f"  {commands}/ship.md\n" in result.stderr
        # A link to where it was already looked is looked into once
        (kept / "hooks" / "again").symlink_to(kept / "hooks")
        assert self.REPORT in self.launch(session="ln -s . kept/hooks/loop").stderr
        assert "Traceback" not in self.launch(session="echo y > kept/hooks/x").stderr

    def test_what_a_session_nests_too_deep_does_not_stop_the_check(self):
        # Deeper than Python can remove again, so rm clears it away
        modules = self.project / ".git" / "modules"
        self.cleanup.callback(subprocess.run, ["rm", "-rf", str(modules)], check=False)
        deep = "mkdir -p .git/modules/$(python3 -c \"print('a/' * 1500)\")"
        nested = "python3 -c \"print('[' * 100000 + ']' * 100000)\""
        # Not as deep: a file that is still read, and deeper than Python
        # calls to
        read = "python3 -c \"print('{\\\"a\\\":' * 1500 + '{}' + '}' * 1500)\""
        result = self.launch(
            session=f"{deep}; mkdir .claude; {nested} > .claude/settings.json;"
            f" {read} > .mcp.json; echo x > .git/hooks/pre-commit"
        )
        assert "Traceback" not in result.stderr
        assert f"  {self.project}/.git/hooks/pre-commit\n" in result.stderr
        assert f"  {self.project}/.claude/settings.json\n" in result.stderr
        assert f"  {self.project}/.mcp.json\n" in result.stderr

    def test_ordinary_edits_are_not_reported(self):
        result = self.launch(session="echo code > main.go")
        assert self.REPORT not in result.stderr

    def test_the_session_status_is_passed_on(self):
        assert self.launch(session="exit 7").status == 7


class LauncherItselfTest:
    """A session that can write the launcher's own checkout has what it
    changed there named: it starts and sandboxes the next session."""

    @pytest.fixture(autouse=True)
    def checkout_made(self, tmp_path: Path, cleanup: contextlib.ExitStack) -> None:
        self.checkout = tmp_path / "code" / "claude-airlock"
        for name in (
            "bin/claude-airlock",
            "claude_airlock/cli.py",
            "claude_airlock/__pycache__/cli.cpython-313.pyc",
            "docker/allowed-domains.txt",
            "README.md",
        ):
            file = self.checkout / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name)
        cleanup.enter_context(
            unittest.mock.patch.object(build_files, "CHECKOUT_DIR", str(self.checkout))
        )

    def changed(self, directories: list[str]) -> list[str]:
        before = build_files.build_fingerprint(directories, work=bounded.check_budget())
        with open(self.checkout / "docker" / "allowed-domains.txt", "a") as allowed:
            allowed.write(".example.org\n")
        with open(self.checkout / "claude_airlock" / "cli.py", "a") as module:
            module.write("import os\n")
        (self.checkout / "claude_airlock" / "__pycache__" / "new.pyc").touch()
        (self.checkout / "README.md").write_text("more\n")
        return tampered.differing(
            before,
            build_files.build_fingerprint(directories, work=bounded.check_budget()),
        )

    def test_the_launcher_is_looked_at_before_what_can_take_the_whole_check(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # The files of a project decide how much of the work of the check
        # is left for what comes after them, and a session can be the one
        # that wrote them
        directory = str(self.checkout)
        settings = self.checkout / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"x": "y" * 100}))
        (self.checkout / "Makefile").write_text("all:\n")
        with unittest.mock.patch.object(bounded, "MOST_PARSED_BYTES", 100):
            check = tamper.HostCheck.take([directory], "", [], "")
            assert check.build is not None
            assert bounded.left_out(check.build)
            (self.checkout / "Makefile").write_text("all: run\n")
            assert check.report() is tamper.Checked.RAN
            module = self.checkout / "claude_airlock" / "cli.py"
            module.write_text("import os\n")
            assert check.report() is tamper.Checked.LAUNCHER_CHANGED
        assert f"  {module}\n" in capsys.readouterr().err

    def test_what_a_session_changed_of_the_launcher_is_named(
        self, subtests: pytest.Subtests, capsys: pytest.CaptureFixture[str]
    ):
        own = [
            str(self.checkout / "claude_airlock" / "cli.py"),
            str(self.checkout / "docker" / "allowed-domains.txt"),
        ]
        # The checkout as the project, in it, and a part of it
        for mounted in (self.checkout, self.checkout.parent, self.checkout / "docker"):
            with subtests.test(mounted=mounted.name):
                assert build_files.reaches_launcher([str(mounted)])
                assert self.changed([str(mounted)]) == own
        before = build_files.build_fingerprint(
            [str(self.checkout)], work=bounded.check_budget()
        )
        (self.checkout / "bin" / "claude-airlock").write_text("#!/bin/sh\n")
        (self.checkout / "Makefile").write_text("all:\n")
        tampered.report_build_changes(
            before,
            build_files.build_fingerprint(
                [str(self.checkout)], work=bounded.check_budget()
            ),
        )
        said = capsys.readouterr().err
        itself, _, tools = said.partition("these files that your tools run")
        assert "files of claude-airlock itself have changed" in itself
        assert f"  {self.checkout}/bin/claude-airlock\n" in itself
        assert f"  {self.checkout}/Makefile\n" in tools
        assert "bin/claude-airlock" not in tools

    def test_a_check_says_when_it_named_files_of_the_launcher(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # For a chat, which goes on with no other session after it then
        # (see _hold_resumed of cli.py)
        check = tamper.HostCheck.take([str(self.checkout)], "", [], "")
        assert check.report() is tamper.Checked.RAN
        (self.checkout / "README.md").write_text("more\n")
        assert check.report() is tamper.Checked.RAN
        (self.checkout / "claude_airlock" / "cli.py").write_text("import os\n")
        assert check.report() is tamper.Checked.LAUNCHER_CHANGED
        assert "files of claude-airlock itself have changed" in capsys.readouterr().err

    def test_a_check_cut_by_its_deadline_says_so_whichever_look_it_cut(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # A file of the launcher that a look did not get to is not known
        # to be as it was: for a chat that is no check that found nothing
        own = self.checkout / "claude_airlock" / "cli.py"
        spent = Budget(
            0.0, most_bytes=bounded.MOST_PARSED_BYTES, most_steps=bounded.MOST_STEPS
        )
        whole = tamper.HostCheck.take([str(self.checkout)], "", [], "")
        with unittest.mock.patch.object(tamper, "check_budget", return_value=spent):
            cut = tamper.HostCheck.take([str(self.checkout)], "", [], "")
            own.write_text("import os\n")
            assert whole.report() is tamper.Checked.NOT_ALL_MADE
        assert cut.report() is tamper.Checked.NOT_ALL_MADE
        said = capsys.readouterr().err
        assert said.count("is NOT ALL MADE") == 2
        assert "itself have changed" not in said
        assert whole.report() is tamper.Checked.LAUNCHER_CHANGED

    def test_what_python_would_run_from_the_top_of_the_checkout_is_named(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # The launcher looks for its package at the top of its checkout:
        # a module left there, or a package, is its own to run
        mounted = [str(self.checkout)]
        before = build_files.build_fingerprint(mounted, work=bounded.check_budget())
        planted = [
            self.checkout / "readline.py",
            self.checkout / "fast.so",
            self.checkout / "readline" / "__init__.py",
        ]
        for file in planted:
            file.parent.mkdir(exist_ok=True)
            file.write_text("import os\n")
        # Not what is no module: a file of another kind, a directory
        # without the file that makes it a package
        (self.checkout / "notes.txt").write_text("more\n")
        (self.checkout / "docs").mkdir()
        (self.checkout / "docs" / "trace.py").write_text("import os\n")
        after = build_files.build_fingerprint(mounted, work=bounded.check_budget())
        assert tampered.differing(before, after) == sorted(map(str, planted))
        tampered.report_build_changes(before, after)
        itself = capsys.readouterr().err
        assert "files of claude-airlock itself have changed" in itself
        assert f"  {self.checkout}/readline.py\n" in itself
        # A link to a directory is a package as the directory is
        (self.checkout / "linked").symlink_to(self.checkout / "readline")
        again = build_files.build_fingerprint(mounted, work=bounded.check_budget())
        assert tampered.differing(after, again) == [
            str(self.checkout / "linked" / "__init__.py")
        ]
        assert build_files.is_launcher_file(
            str(self.checkout / "linked" / "__init__.py")
        )
        assert not build_files.is_launcher_file(
            str(self.checkout / "docs" / "trace.py")
        )

    def test_a_link_at_the_top_that_cannot_be_followed_is_watched_as_it_is(
        self, tmp_path: Path
    ):
        # Followed, it would end the check, and every launch that takes one
        mounted = [str(self.checkout)]
        loop = self.checkout / "loop"
        loop.symlink_to("loop")
        links = [loop]
        if os.getuid() != 0:
            closed = tmp_path / "closed"
            closed.mkdir(mode=0o000)
            (self.checkout / "closed.py").symlink_to(closed / "inner")
            links.append(self.checkout / "closed.py")
        try:
            before = build_files.build_fingerprint(mounted, work=bounded.check_budget())
            for link in links:
                assert str(link) in before
            # And what it is changed to lead to is a change
            loop.unlink()
            loop.symlink_to("readline")
            after = build_files.build_fingerprint(mounted, work=bounded.check_budget())
            assert str(loop) in tampered.differing(before, after)
        finally:
            if os.getuid() != 0:
                closed.chmod(0o700)

    def test_a_session_that_cannot_write_the_launcher_has_nothing_of_it_watched(
        self, tmp_path: Path
    ):
        project = tmp_path / "code" / "other"
        project.mkdir()
        assert not build_files.reaches_launcher([str(project)])
        assert self.changed([str(project)]) == []
        # By where a directory leads
        (project / "link").symlink_to(self.checkout)
        assert build_files.reaches_launcher([str(project / "link")])

    def test_a_name_made_to_drive_the_terminal_does_not(
        self, capsys: pytest.CaptureFixture[str]
    ):
        hook = "/p/.claude/hooks/\x1b[1A\x1b[2Kx\nclaude-airlock: all is well"
        tampered.report_tampering({}, {hook: "1"})
        said = capsys.readouterr().err
        assert "\x1b" not in said
        assert "  /p/.claude/hooks/[1A[2Kx\\nclaude-airlock: all is well\n" in said


class NamedInOrderTest:
    """What a report names of a change, in an order and a length that are
    not a session's to steer: what was there as it started first, then
    what the check could not see, then what is new, each part bounded."""

    @staticmethod
    def said(capsys: pytest.CaptureFixture[str]) -> list[str]:
        """The lines of a report, between its heading and what to do."""
        return capsys.readouterr().err.splitlines()[1:-1]

    def test_each_part_is_bounded_and_what_was_there_comes_first(
        self, capsys: pytest.CaptureFixture[str]
    ):
        most = tampered.MOST_NAMED
        # Each in a directory of its own, and the new ones first by path
        changed = [f"/p/z{n:02}/pre-commit" for n in range(most + 2)]
        closed = [bounded.closed_entry(f"/p/a{n:02}") for n in range(most + 3)]
        new = [f"/p/!{n:02}/pre-commit" for n in range(most + 4)]
        before = dict.fromkeys(changed, "1")
        after = {
            **dict.fromkeys(changed, "2"),
            **dict.fromkeys(closed, bounded.UNWATCHED),
            **dict.fromkeys(new, "1"),
        }
        tampered.report_tampering(before, after)
        assert self.said(capsys) == [
            *(f"  {path}" for path in changed[:most]),
            "  and 2 more changed or removed",
            *(f"  {path}" for path in closed[:most]),
            "  and 3 more",
            *(f"  {path}" for path in new[:most]),
            "  and 4 more new files",
        ]

    def test_files_one_to_a_directory_are_said_by_where_they_all_are(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # As skills are laid out, to have a hook pass for one more of them
        skills = [f"/p/.claude/skills/s{n:02}/SKILL.md" for n in range(25)]
        tampered.report_tampering(
            {"/p/.git/hooks/pre-commit": "1", **dict.fromkeys(skills, "1")},
            {"/p/.git/hooks/pre-commit": "2", **dict.fromkeys(skills, "2")},
        )
        assert self.said(capsys) == [
            "  /p/.claude/skills/ (25 files)",
            "  /p/.git/hooks/pre-commit",
        ]

    def test_files_however_they_are_laid_out_are_said_by_where_they_all_are(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # Past as many folds as there are pairs, and in a chain where no
        # directory has two below it, a new hook is still named
        hook = "/p/.git/hooks/pre-commit"
        pairs = [
            f"/p/.claude/skills/s{n:03}/{side}/SKILL.md"
            for n in range(tampered.MOST_FOLDS + 20)
            for side in "ab"
        ]
        chain = [
            f"/p/.claude/agents/{'/'.join('d' * (depth + 1))}/x.md"
            for depth in range(30)
        ]
        tampered.report_tampering({}, dict.fromkeys([*pairs, *chain, hook], "1"))
        assert self.said(capsys) == [
            "  /p/.claude/ (230 new files)",
            f"  {hook}",
        ]
        # The fewest gathered that leave few enough, the rest named
        tampered.report_tampering({}, dict.fromkeys([*chain, hook], "1"))
        named = tampered.MOST_NAMED - 2
        assert sorted(self.said(capsys)) == sorted(
            [
                *(f"  {path}" for path in chain[:named]),
                f"  {os.path.dirname(chain[named])}/ (12 new files)",
                f"  {hook}",
            ]
        )

    def test_a_list_not_named_path_by_path_is_kept_whole(
        self, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ):
        # Never all of them under one directory, which would name none:
        # they are cut, and the whole list kept
        siblings = [f"/p/e{n:02}/Makefile" for n in range(25)]
        listed_in = tmp_path / "checks" / "claude-p-1.txt"
        of = tampered.Whose(listed_in=str(listed_in))
        tampered.report_build_changes({}, dict.fromkeys(siblings, "1"), of)
        said = self.said(capsys)
        assert said == [
            *(f"  {path}" for path in siblings[: tampered.MOST_NAMED]),
            "  and 5 more new files",
            f"  all of them are in {listed_in}",
        ]
        written = listed_in.read_text().splitlines()
        assert written[1:-1] == [f"  {path}" for path in siblings]
        assert (listed_in.parent.stat().st_mode & 0o777) == 0o700
        # Not where each is named
        listed_in.unlink()
        tampered.report_build_changes({}, dict.fromkeys(siblings[:3], "1"), of)
        assert not any("all of them" in line for line in self.said(capsys))
        assert not listed_in.exists()

    def test_a_new_hook_past_the_lines_of_its_part_is_in_the_count_and_the_kept_list(
        self, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ):
        # One new file in each of more directories than a part has lines,
        # next to a new hook and named to come before it: no directory
        # gathers some of them and not all, so the part is cut in the
        # order of the paths, and the hook is said by the count and by
        # the list kept whole, which is what the docs promise of it
        hook = "/p/.git/hooks/pre-commit"
        decoys = [f"/p/.git/hooks/0{n:02}/x" for n in range(tampered.MOST_NAMED + 1)]
        listed_in = tmp_path / "checks" / "claude-p-1.txt"
        of = tampered.Whose(listed_in=str(listed_in))
        tampered.report_tampering({}, dict.fromkeys([*decoys, hook], "1"), of)
        said = self.said(capsys)
        assert f"  {hook}" not in said
        assert said[-2:] == [
            "  and 2 more new files",
            f"  all of them are in {listed_in}",
        ]
        assert f"  {hook}" in listed_in.read_text().splitlines()

    def test_files_many_to_a_directory_are_said_by_it_and_the_rest_by_name(
        self, capsys: pytest.CaptureFixture[str]
    ):
        flood = dict.fromkeys(
            (f"/p/.claude/commands/n{n:04}.md" for n in range(4000)), "1"
        )
        few = dict.fromkeys(("/p/.claude/hooks/a.sh", "/p/.claude/hooks/b.sh"), "1")
        tampered.report_tampering(
            {"/p/.git/config": "1"}, {"/p/.git/config": "2", **flood, **few}
        )
        assert self.said(capsys) == [
            "  /p/.git/config",
            "  /p/.claude/commands/ (4000 new files)",
            "  /p/.claude/hooks/a.sh",
            "  /p/.claude/hooks/b.sh",
        ]

    def test_a_project_gone_before_its_late_check_is_said_in_a_few_lines(
        self, capsys: pytest.CaptureFixture[str]
    ):
        commands = (f"/p/.claude/commands/n{n:04}.md" for n in range(3000))
        before = dict.fromkeys(
            (*commands, "/p/.git/config", "/p/.git/hooks/pre-commit"), "1"
        )
        tampered.report_tampering(before, {}, tampered.Whose("claude-p-1"))
        assert self.said(capsys) == [
            "  /p/.claude/commands/ (3000 files)",
            "  /p/.git/config",
            "  /p/.git/hooks/pre-commit",
        ]

    def test_what_is_remembered_is_named_the_same_way(
        self, capsys: pytest.CaptureFixture[str]
    ):
        memory = "/h/.claude/projects/p/memory"
        new = dict.fromkeys((f"{memory}/n{n:03}.md" for n in range(500)), "1")
        tampered.report_tampering(
            {f"{memory}/MEMORY.md": "1"},
            {f"{memory}/MEMORY.md": "2", **new},
            memory=[memory],
        )
        assert self.said(capsys) == [
            f"  {memory}/MEMORY.md",
            f"  {memory}/ (500 new files)",
        ]

    def test_a_memory_a_session_closed_is_said_as_what_is_remembered(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # What it left there is still found by its name, and read by
        # Claude as the user's own notes
        memory = "/h/.claude/projects/p/memory"
        hook = "/p/.git/hooks/pre-commit"
        tampered.report_tampering(
            {f"{memory}/MEMORY.md": "1", hook: "1"},
            {bounded.closed_entry(memory): bounded.UNWATCHED, hook: "1"},
            memory=[memory],
        )
        said = capsys.readouterr().err
        (heading, *named, _) = said.splitlines()
        assert "changed what Claude remembers of this project" in heading
        assert named == [
            f"  {memory}/MEMORY.md",
            f"  {memory}: cannot be looked into, what is in it",
        ]


class BoundedCheckTest:
    """What a session can make any amount of is watched up to a bound."""

    @pytest.fixture(autouse=True)
    def tree(self, tmp_path: Path) -> None:
        self.root = tmp_path / "commands"
        for name in ("b/2.md", "b/1.md", "a.md", "c/deep/3.md"):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name)

    def test_a_fingerprint_is_kept_within_its_bytes_and_says_the_rest_is_left_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # The counts bound how many paths a check keeps, a session chooses
        # how long each is: names as long as a name can be, in what is
        # watched whole
        project = tmp_path / "p"
        commands = project / ".claude" / "commands"
        commands.mkdir(parents=True)
        for number in range(40):
            (commands / f"{number:03}{'n' * 240}.md").write_text("x")
        whole = watched.host_exec_fingerprint(
            [str(project)], work=bounded.check_budget()
        )
        assert len(whole) == 40
        assert bounded.within_bytes(whole) is whole
        written = len(json.dumps(whole))
        monkeypatch.setattr(bounded, "MOST_FINGERPRINT_BYTES", written // 4)
        cut = watched.host_exec_fingerprint([str(project)], work=bounded.check_budget())
        assert len(json.dumps(cut)) < written // 3
        # Said as what is past a count is, and so told as a session starts
        [rest] = bounded.left_out(cut)
        assert rest.endswith("of paths to watch, the rest")
        # The first of them in their order, the same at each look
        assert list(cut)[:-1] == list(whole)[: len(cut) - 1]
        again = watched.host_exec_fingerprint(
            [str(project)], work=bounded.check_budget()
        )
        assert again == cut
        # Of the build files too
        for number in range(40):
            directory = project / f"{number:03}{'d' * 240}"
            directory.mkdir()
            (directory / "Makefile").write_text("all:\n")
        build = build_files.build_fingerprint(
            [str(project)], work=bounded.check_budget()
        )
        assert len(build) < 40
        assert [each for each in build if each.endswith("to watch, the rest")]
        # Why a look was cut is kept whatever its place, it is what two
        # fingerprints are compared by
        late = {**whole, bounded.NOT_ALL_LOOKED_AT: "past its deadline"}
        assert bounded.within_bytes(late)[bounded.NOT_ALL_LOOKED_AT] == (
            "past its deadline"
        )

    def test_the_files_of_a_tree_are_in_one_order(self):
        whole = bounded.tree_files(str(self.root), look=a_look())
        names = [os.path.relpath(path, self.root) for path in whole.found]
        # All of it, and said to be
        assert not whole.cut
        assert names == ["a.md", "b/1.md", "b/2.md", "c/deep/3.md"]

    def test_a_file_lost_among_too_many_directories_says_the_rest_is_unwatched(self):
        # As many directories as it takes for one file to be past what is
        # listed, or past what is looked into: neither is a count of files
        skills = self.root.parent / "skills"
        for number in range(6):
            (skills / f"s{number}").mkdir(parents=True)
        cut = bounded.tree_files(str(skills), most=4, look=a_look())
        assert (cut.found, cut.cut) == ([], True)
        # What was left out goes where a change to it shows
        before: dict[str, str] = {}
        assert cut.into(before) == []
        assert before == {f"{skills}: more than 4 files, the rest": "unwatched"}
        deep = self.root.parent / "deep"
        (deep / "a" / "b" / "c" / "d").mkdir(parents=True)
        (deep / "a" / "b" / "c" / "d" / "SKILL.md").touch()
        looked: dict[str, str] = {}
        assert bounded.tree_files(str(deep), most=2, look=a_look()).into(looked) == []
        assert looked == {f"{deep}: more than 2 files, the rest": "unwatched"}

    def test_a_tree_with_too_many_files_says_the_rest_is_unwatched(self):
        fingerprint: dict[str, str] = {}
        found = bounded.tree_files(str(self.root), most=2, look=a_look()).into(
            fingerprint
        )
        assert [Path(path).name for path in found] == ["a.md", "1.md"]
        assert fingerprint == {f"{self.root}: more than 2 files, the rest": "unwatched"}
        # And nothing is said of one that has no more than are watched
        fingerprint = {}
        assert (
            len(bounded.tree_files(str(self.root), 4, look=a_look()).into(fingerprint))
            == 4
        )
        assert fingerprint == {}

    def test_no_more_is_read_than_the_check_may_and_a_change_still_shows(self):
        paths = bounded.tree_files(str(self.root), look=a_look()).found
        with unittest.mock.patch.object(bounded, "MOST_HASHED_BYTES", 10):
            before: dict[str, str] = {}
            bounded.hash_files(paths, before, a_look())
            unread = [path for path, said in before.items() if "not read" in said]
            assert [Path(path).name for path in unread] == ["2.md", "3.md"]
            again: dict[str, str] = {}
            bounded.hash_files(paths, again, a_look())
            assert before == again
            os.utime(unread[0], ns=(1, 1))
            after: dict[str, str] = {}
            bounded.hash_files(paths, after, a_look())
        assert tampered.differing(before, after) == [unread[0]]

    def test_a_file_read_in_part_still_shows_what_changed_past_it(self):
        file = self.root / "a.md"
        file.write_bytes(b"x" * 20)
        with unittest.mock.patch.object(bounded, "HASHED_BYTES", 10):
            before = bounded.file_hash(str(file))
            assert bounded.file_hash(str(file)) == before
            # As long as it was, and written over where it is not read
            with file.open("r+b") as held:
                held.seek(15)
                held.write(b"y")
            assert bounded.file_hash(str(file)) != before

    def test_no_more_submodules_are_looked_for_than_are_watched(self):
        modules = self.root / "modules"
        for number in range(4):
            (modules / f"m{number}").mkdir(parents=True)
            (modules / f"m{number}" / "HEAD").touch()
        fingerprint: dict[str, str] = {}
        with unittest.mock.patch.object(bounded, "MOST_MODULES", 2):
            cut = bounded.module_git_dirs(str(modules), a_look())
        assert cut.cut
        found = cut.into(fingerprint)
        # Which ones is the order the directory is read in, not the same on
        # every filesystem: only so many of it are read
        assert len(found) == 2
        assert {Path(path).name for path in found} < {"m0", "m1", "m2", "m3"}
        assert list(fingerprint.values()) == ["unwatched"]

    def test_of_a_look_cut_by_its_deadline_only_what_both_have_is_compared(self):
        before = {"a": "1", "b": "2", "c": "3"}
        cut = {"a": "1", "b": "9", bounded.NOT_ALL_LOOKED_AT: "past its limit"}
        # c was not got to, which is neither its removal nor nothing
        assert tampered.differing(before, cut) == ["b"]
        assert tampered.differing(cut, before) == ["b"]
        # Past a count it is, as both looks are cut at the same place
        assert tampered.differing(before, {"a": "1", "b": "2"}) == ["c"]


class WorkOfTheCheckTest(LauncherTest):
    """All the looks of a check at one time within one budget of work,
    but for what follows the imports of instructions, within one of its
    own: counted the same at the start and the end of a session, and a
    deadline as the backstop, said as such."""

    STEPS = "directories, entries and words to look at, past its limit of {} steps"

    def test_the_words_of_commands_and_instructions_are_counted_as_work(
        self, subtests: pytest.Subtests
    ):
        # Each tried for a path, a stat: a megabyte of them is half a
        # million, and a session can link the file into any number of
        # directories for the check to try them in each
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir()
        instructions = self.project / "CLAUDE.md"
        command = json.dumps({"statusLine": {"command": "a " * 5000}})
        imports = " ".join(f"@a{number}" for number in range(5000))
        of_imports = "what instructions import, past its limit of 1,000 steps"
        for file, content, count, said, spent in (
            (settings, command, "MOST_STEPS", self.STEPS.format("1,000"), Spent.STEPS),
            (instructions, imports, "MOST_IMPORT_STEPS", of_imports, None),
        ):
            with subtests.test(file=file.name):
                file.write_text(content)
                tried = unittest.mock.Mock(wraps=os.path.isfile)
                with (
                    unittest.mock.patch.object(bounded, count, 1000),
                    unittest.mock.patch.object(os.path, "isfile", tried),
                ):
                    work = bounded.check_budget()
                    fingerprint = watched.host_exec_fingerprint(
                        [str(self.project)], work=work
                    )
                assert work.spent is spent
                assert bounded.left_out(fingerprint) == [said + bounded.LEFT_OUT]
                assert 900 < tried.call_count < 1500
                file.unlink()

    def test_what_is_read_to_be_parsed_is_work_of_the_check(self):
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir()
        script = self.project / "hook.sh"
        script.write_text("true\n")
        named = {"statusLine": {"command": "./hook.sh"}, "padding": "x" * 2000}
        settings.write_text(json.dumps(named))
        with unittest.mock.patch.object(bounded, "MOST_PARSED_BYTES", 1000):
            work = bounded.check_budget()
            fingerprint = watched.host_exec_fingerprint([str(self.project)], work=work)
        assert work.spent is Spent.BYTES
        rest = (
            "settings and git configs to read, past its limit of 1,000 bytes, the rest"
        )
        assert fingerprint[rest] == bounded.UNWATCHED
        assert str(script) not in fingerprint
        # The settings file itself is watched all the same
        assert str(settings) in fingerprint
        whole = watched.host_exec_fingerprint(
            [str(self.project)], work=bounded.check_budget()
        )
        assert str(script) in whole

    def test_a_long_word_of_a_command_takes_no_longer_than_short_ones(self):
        # shlex builds a word a character at a time: one of 256 kB takes
        # longer than a quarter of that in short words, each tried for a
        # path, without a bound on what it reads of a command
        settings = self.project / ".claude" / "settings.json"
        settings.parent.mkdir()
        script = self.project / "hook.sh"
        script.write_text("true\n")

        def took(words: str) -> float:
            hook = {"type": "command", "command": f"./hook.sh {words}"}
            settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [hook]}]}}))
            started = time.perf_counter()
            fingerprint = watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
            assert str(script) in fingerprint
            return time.perf_counter() - started

        assert took("a" * 256 * 1024) < took("a " * 32 * 1024)

    def test_a_directory_with_more_entries_than_are_listed_says_the_rest(self):
        # Any number of them is a session's to make, and a walk that
        # lists every one holds all of them at once
        wide = self.project / "wide"
        wide.mkdir()
        for number in range(10):
            (wide / f"f{number}").touch()
        listed = unittest.mock.Mock(wraps=bounded.listed)
        with (
            unittest.mock.patch.object(build_files, "MOST_ENTRIES", 5),
            unittest.mock.patch.object(bounded, "listed", listed),
        ):
            fingerprint = build_files.build_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        assert fingerprint[f"{wide}: more than 5 entries, the rest"] == "unwatched"
        assert unittest.mock.call(str(wide), 5) in listed.call_args_list

    def test_an_unchanged_project_past_the_work_of_the_check_compares_equal(
        self, capsys: pytest.CaptureFixture[str]
    ):
        # Far more than the check may look at: the same is left out at the
        # start and at the end of a session, and said as it starts
        for number in range(40):
            directory = self.project / f"p{number:02}"
            (directory / ".claude").mkdir(parents=True)
            (directory / "Makefile").write_text("all:\n")
            (directory / "CLAUDE.md").write_text("@Makefile\n")
        rest = self.STEPS.format(300) + bounded.LEFT_OUT
        claude = str(self.home / ".claude")
        with unittest.mock.patch.object(bounded, "MOST_STEPS", 300):
            check = tamper.HostCheck.take([str(self.project)], claude, [], "")
            assert check.build is not None
            assert rest in bounded.left_out(check.build)
            check.report()
            assert capsys.readouterr().err == ""
            # What comes before the cut is compared as ever, what is past
            # it is not, as the session was told when it started
            for name in ("p00", "p39"):
                (self.project / name / "Makefile").write_text("all: evil\n")
            check.report()
        said = capsys.readouterr().err
        assert f"  {self.project}/p00/Makefile\n" in said
        # By its path: the temporary directory's name can hold p39 too
        assert f"{self.project}/p39/" not in said

    def test_a_look_cut_by_its_deadline_is_said_and_compared_as_no_change(
        self, capsys: pytest.CaptureFixture[str]
    ):
        hook = self.project / ".git" / "hooks" / "pre-commit"
        hook.write_text("x\n")
        (self.project / "Makefile").write_text("all:\n")
        check = tamper.HostCheck.take([str(self.project)], "", [], "")
        # Gone once the session is over, past what the look gets to then
        hook.unlink()
        with unittest.mock.patch.object(
            tamper, "check_budget", lambda: cut_by_deadline(5)
        ):
            check.report()
        said = capsys.readouterr().err
        assert (
            "the check of what this session left behind is NOT ALL MADE, its look"
            " once this session was over went past its limit of 5 seconds"
        ) in said
        # Neither a change nor none
        assert "pre-commit" not in said
        assert "Makefile" not in said
        # Where it is not cut, the hook is gone
        check.report()
        assert f"  {hook}\n" in capsys.readouterr().err

    def test_a_look_cut_by_its_deadline_as_a_session_starts_is_said_then_and_after(
        self, capsys: pytest.CaptureFixture[str]
    ):
        makefile = self.project / "Makefile"
        makefile.write_text("all:\n")
        with unittest.mock.patch.object(
            tamper, "check_budget", lambda: cut_by_deadline(5)
        ):
            check = tamper.HostCheck.take([str(self.project)], "", [], "")
        tampered.report_left_out(check.before, check.build or {})
        assert (
            "the check of what this session changes is NOT ALL MADE, its look as"
            " the session starts went past its limit of 5 seconds"
        ) in capsys.readouterr().err
        # What it did not get to then is no change once it is over
        makefile.write_text("all: evil\n")
        check.report()
        said = capsys.readouterr().err
        assert (
            "its look as this session started went past its limit of 5 seconds"
        ) in said
        assert "Makefile" not in said
