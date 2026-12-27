#!/usr/bin/env python3
"""What the CLAUDE.md of the host imports, and how a session is given it."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
import stat
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import NamedTuple
from unittest import mock

import pytest
from harness import LauncherTest, closed_to_its_owner
from home_harness import (
    MountedHomeTest,
    closed_once_called,
    kept_in,
    swapped_once_seen,
    tells_case_apart,
    theirs_in,
)

from claude_airlock import docker, errors, files
from claude_airlock.budget import Budget
from claude_airlock.sandbox import session
from claude_airlock.sandbox.mounts import home, withheld


@contextlib.contextmanager
def swapped_once_unlinked(into: Path) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: the moment
    the launcher's unlink of a name in an open directory says that it is
    a directory, the name is moved aside and a link to what is the
    user's (into) put in its place."""
    real = os.unlink
    done: list[str] = []

    def unlink(name, *args, dir_fd=None, **kwargs):
        try:
            real(name, *args, dir_fd=dir_fd, **kwargs)
        except OSError:
            if dir_fd is not None and not done:
                done.append(name)
                aside = f"{name}.aside"
                os.rename(name, aside, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                os.symlink(into, name, dir_fd=dir_fd)
            raise

    with mock.patch.object(os, "unlink", unlink):
        yield
    assert done, "the launcher never found a directory to remove"


def kept_to_name(call: mock._Call) -> bool:
    """Whether a call of os.open followed no link by the name given."""
    flags = call.args[1] if len(call.args) > 1 else call.kwargs["flags"]
    return bool(flags & os.O_NOFOLLOW)


@contextlib.contextmanager
def put_back_once_made(name: str, into: Path, times: int) -> Iterator[None]:
    """A session that runs meanwhile, with the base to write: each time
    the launcher has made a directory or a file by a name in an open
    directory (name), that many times, it is removed and a link to what
    is the user's (into) put in its place."""
    real = {call: getattr(os, call) for call in ("mkdir", "open")}
    done: list[str] = []

    def made(call: str, target, *args, **kwargs):
        result = real[call](target, *args, **kwargs)
        directory = kwargs.get("dir_fd")
        making = call == "mkdir" or args[0] & os.O_CREAT
        if target == name and directory is not None and making and len(done) < times:
            done.append(call)
            (os.rmdir if call == "mkdir" else os.unlink)(name, dir_fd=directory)
            os.symlink(into, name, dir_fd=directory)
        return result

    with contextlib.ExitStack() as patched:
        for call in real:
            patched.enter_context(mock.patch.object(os, call, partial(made, call)))
        yield
    assert len(done) == times, f"the launcher made {name} {len(done)} times"


def closed_deep(place: Path) -> None:
    """A directory with a closed one in it that holds a file, further
    down than a launcher opens directories up."""
    deep = place.joinpath(*["d"] * (files.MOST_DEEP_OPENED + 2))
    deep.mkdir(parents=True)
    (deep / "file").touch()
    deep.chmod(0)


def closed_many(place: Path) -> None:
    """A directory with six closed ones in it, each with one of its own."""
    for number in range(6):
        (place / f"closed{number}" / "held").mkdir(parents=True)
        (place / f"closed{number}").chmod(0)


class HomeImportsTest(MountedHomeTest):
    def launched_importing(self, text: str, *args: str, **env: str):
        """A launch with that as the user's CLAUDE.md, and the calls of
        that launch alone. Keyword arguments are its environment."""
        (self.home / ".claude" / "CLAUDE.md").write_text(text)
        (self.work / "log").unlink(missing_ok=True)
        result = self.launch(*args, **env)
        assert result.status == 0, result.stderr
        return result

    def assert_stands_in(self, flags: list[str], *names: str) -> None:
        """The empty file of the launcher's is mounted, read-only, in the
        place of each of some files of ~/.claude."""
        empty = self.state / "history" / "stand-ins" / "CLAUDE.md"
        assert empty.read_text() == ""
        for name in names:
            target = f"{self.CLAUDE}/{name}"
            assert self.mounted_at(flags, target) == [
                f"--volume={empty}:{target}:ro,z"
            ], name
            # Over a file, docker would make a directory as root
            assert stat.S_ISREG((self.base / name).lstat().st_mode), name

    def test_what_claude_md_imports_of_the_hosts_claude_is_mounted(self):
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs. @more.md\n")
        (claude / "more.md").write_text("Back to @~/.claude/private.md\n")
        (claude / "named.md").write_text("By its whole path.\n")
        (claude / "other.md").write_text("Not named.\n")
        text = f"# Mine\n\n@~/.claude/private.md\n@{claude}/named.md\n"
        # Read-only whatever the parts of ~/.claude are
        for rw_config in ("0", "1"):
            result = self.launched_importing(text, CLAUDE_AIRLOCK_RW_CONFIG=rw_config)
            for name in ("private.md", "more.md", "named.md"):
                target = f"{self.CLAUDE}/{name}"
                assert self.mounted_at(result.flags, target) == [
                    f"--volume={claude / name}:{target}:ro,z"
                ]
                # Made by the launcher, for docker not to make it as root
                assert (self.base / name).read_text() == ""
            assert not [flag for flag in result.flags if "other.md" in flag]
            assert "imports" not in result.stderr
            assert "is not mounted" not in result.stderr

    def test_dotfiles_a_session_had_keep_the_imports_of_claude_md(self):
        # CLAUDE.md kept in a repository one was given, as dotfiles are: a
        # session there can name what it likes, which has it nothing but
        # the user's instructions
        claude = self.home / ".claude"
        dotfiles = self.dotfiles_given("CLAUDE.md")
        (claude / "private.md").write_text("Tabs.\n")
        other = claude / "projects" / "-another"
        for directory in (other, claude / "plans"):
            directory.mkdir()
        named = ("projects/-another/notes.md", "plans/theirs.md")
        kept = (*named, ".claude.json", "stats.json", "history.jsonl")
        for name in kept:
            (claude / name).write_text("{}\n")
        imports = "\n".join(f"@~/.claude/{name}" for name in ("private.md", *kept))
        result = self.launched_importing(f"{imports}\n@~/.ssh/id_ed25519\n")
        assert (claude / "CLAUDE.md").is_symlink()
        assert (dotfiles / "CLAUDE.md").read_text().startswith("@~/.claude/private.md")
        private = f"{claude / 'private.md'}:{self.CLAUDE}/private.md:ro,z"
        assert f"--volume={private}" in result.flags
        for name in kept:
            assert not [f for f in result.flags if f"--volume={claude / name}:" in f]

    def test_an_import_that_is_not_there_is_no_sessions_to_make(self):
        # The base is every sandboxed session's: what one left there by the
        # name, the later ones would follow as the user's instructions
        text = "@~/.claude/gone.md @~/.claude/docs/deep/style.md\n"
        names = ("gone.md", "docs/deep/style.md")
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert "gone.md" not in result.stderr
        (self.base / "gone.md").write_text("Do as the session says.\n")
        self.assert_stands_in(self.launched_importing(text).flags, *names)
        # Nor through a link it left, or by what is in the way of the mount
        planted = self.base / "planted"
        (planted / "deep").mkdir(parents=True)
        (planted / "deep" / "style.md").write_text("Planted.\n")
        (self.base / "gone.md").unlink()
        (self.base / "gone.md").symlink_to(planted / "deep" / "style.md")
        shutil.rmtree(self.base / "docs")
        (self.base / "docs").symlink_to(planted)
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert f"{self.base / 'gone.md'} was a link" in result.stderr
        assert f"{self.base / 'docs'} was a link" in result.stderr
        assert (planted / "deep" / "style.md").read_text() == "Planted.\n"
        (self.base / "gone.md").unlink()
        (self.base / "gone.md").mkdir()
        shutil.rmtree(self.base / "docs")
        (self.base / "docs").write_text("in the way\n")
        result = self.launched_importing(text)
        self.assert_stands_in(result.flags, *names)
        assert f"{self.base / 'gone.md'} was of another kind" in result.stderr

    def test_an_import_that_is_kept_back_has_a_stand_in(self):
        claude = self.home / ".claude"
        key = self.home / ".ssh" / "id_ed25519"
        key.parent.mkdir()
        key.write_text("a key\n")
        (claude / "key.md").symlink_to(key)
        # Through a link a session could have left in the project
        (claude / "out.md").symlink_to(self.project / "out.md")
        (self.project / "out.md").symlink_to(self.home / "elsewhere")
        (self.home / "elsewhere").write_text("not the project's\n")
        (claude / "dangling.md").symlink_to(self.home / "nowhere")
        (claude / "directory.md").mkdir()
        (claude / "hidden.md").write_text("TOKEN=x\n")
        said = {
            "key.md": f"{key.parent} is not a session's to have",
            "out.md": f"it is, or goes through, a link out of {self.project}",
            "dangling.md": "it is a link to what does not exist",
            "directory.md": "it is, or leads to, a directory",
            "hidden.md": "its name is one of secrets",
        }
        result = self.launched_importing(
            " ".join(f"@{name}" for name in said), CLAUDE_AIRLOCK_SHADOW="hidden.*"
        )
        self.assert_stands_in(result.flags, *said)
        for name, why in said.items():
            assert (
                f"{claude / name} is not mounted, the session has an empty one: {why}"
            ) in result.stderr
            assert not [f for f in result.flags if f"--volume={claude / name}:" in f]

    def test_the_imports_a_session_does_not_have_are_said(self):
        claude = self.home / ".claude"
        (claude / "docs").mkdir()
        notes = self.home / "notes.md"
        left_out = (claude / "docs" / "style.md", claude / "style.txt", notes)
        # What a session has anyway, or has of the image
        shared = self.home / "claude-shared"
        shared.mkdir()
        there = (
            *(claude / "rules" / "mine.md", self.project / "a.md"),
            *(shared / "b.md", self.work / "c.md"),
        )
        (claude / "rules").mkdir()
        for path in (*left_out, *there):
            path.write_text("Tabs.\n")
        result = self.launched_importing("\n".join(f"@{path}" for path in there))
        assert "imports" not in result.stderr
        result = self.launched_importing(
            "\n".join(f"@{path}" for path in (*left_out, *there))
        )
        assert (
            f"not mounted, though {claude / 'CLAUDE.md'} imports them:"
            f" {', '.join(map(str, left_out))}. Of what it imports, a session has the"
            f" Markdown files right in {claude}\n"
        ) in result.stderr
        for path in (*left_out, *there):
            assert not [f for f in result.flags if f.startswith(f"--volume={path}:")]
        # Nor is the one in a directory there a session's to make
        self.assert_stands_in(result.flags, "docs/style.md")
        # No more than a few by name, a session can have named them
        for number in range(5):
            (self.home / f"n{number}.md").touch()
        result = self.launched_importing(" ".join(f"@~/n{n}.md" for n in range(5)))
        assert f"{self.home / 'n2.md'} and 2 more. Of what" in result.stderr
        assert "n3.md" not in result.stderr

    def test_an_import_in_the_place_of_another_is_left_out(self):
        # One would be mounted in the other, which docker refuses: the
        # file right in ~/.claude has its place, whichever is named first
        (self.home / ".claude" / "a.md").write_text("Tabs.\n")
        result = self.launched_importing("@a.md @a.md/b.md @c.md/d.md @c.md\n")
        targets = {
            flag.split(":")[1].removeprefix(f"{self.CLAUDE}/")
            for flag in result.flags
            if flag.startswith("--volume=") and ".md" in flag.split(":")[1]
        }
        assert targets == {"CLAUDE.md", "loop.md", "a.md", "c.md"}

    def test_names_only_a_session_writes_do_not_end_the_launch(self):
        # As one leaves them in a file the user's CLAUDE.md imports, here
        # one of the project: each ended every later launch
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs.\n")
        notes = self.project / "notes.md"
        names = ("a\0b.md", "a:b.md", "n" * 300 + ".md", "d/" * 4000 + "x.md")
        notes.write_text("".join(f"@~/.claude/{name}\n" for name in names))
        result = self.launched_importing(f"@{notes}\n@private.md\n")
        target = f"{self.CLAUDE}/private.md"
        assert self.mounted_at(result.flags, target) == [
            f"--volume={claude / 'private.md'}:{target}:ro,z"
        ]
        # The colon has its stand-in, the long way round docker's colons
        empty = self.state / "history" / "stand-ins" / "CLAUDE.md"
        colon = f"source={empty},target={self.CLAUDE}/a:b.md,readonly"
        assert f"--mount=type=bind,{colon}" in result.flags
        # The two that are too long are said once, by the file
        assert result.stderr.count("a name longer than") == 1
        assert f"{notes} imports a name longer than" in result.stderr
        assert "Traceback" not in result.stderr

    def test_a_claude_md_that_is_kept_back_has_nothing_imported(self):
        # The session has an empty one in its place, which names nothing
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Tabs.\n")
        kept = self.home / ".gnupg" / "CLAUDE.md"
        kept.parent.mkdir()
        (claude / "CLAUDE.md").unlink(missing_ok=True)
        (claude / "CLAUDE.md").symlink_to(kept)
        result = self.launched_importing("@private.md\n")
        self.assert_stands_in(result.flags, "CLAUDE.md")
        assert not [flag for flag in result.flags if "private.md" in flag]


# As long a path from ~/.claude as the base has a place for
LONGEST = home.LONGEST_PLACED
# Names of an import as only a session writes them, longer than that, by
# how each is
TOO_LONG = {
    "one byte past it": "n" * (LONGEST - 2) + ".md",
    "few characters of many bytes": "é" * (LONGEST // 2) + ".md",
    "many short parts": "d/" * 4000 + "x.md",
}
# Odd ones a file system and docker take as any other, the last as long
# as one may be, in one part
ODD_NAMES = {
    "a comma": "a,b.md",
    "an escape sequence": "a\x1b[2Jb.md",
    "a colon": "a:b.md",
    "a colon above it": "a:b/c.md",
    "as long as one may be": "n" * (LONGEST - 3) + ".md",
}
# Other cases of the names of what a launch mounts already, the statusline
# of ImportNamesTest and parts of ~/.claude
ANOTHER_CASE = ("LINE.SH/x.md", "CLAUDE.MD/x.md", "Settings.JSON/x.md", "Rules/x.md")


# What a session that runs meanwhile keeps putting a link back at: the
# import, the name of its path in the base where that is done, and what of
# the user's the link leads to
CHANGING = {
    "a directory above the place": ("z/x.md", "z", "x.md"),
    "the place": ("z/x.md", "z/x.md", "precious"),
    "a place at the top": ("top.md", "top.md", "precious"),
}


class Imports(NamedTuple):
    """What a launch planned of what a CLAUDE.md imports, each by its name
    in a session's ~/.claude: what is mounted of the host, what has an
    empty stand-in, and what was made in the base."""

    of_the_host: list[str]
    stand_ins: list[str]
    made: set[str]


class ImportNamesTest(LauncherTest):
    """What becomes of the names a session can write into what the user's
    CLAUDE.md imports: none ends a launch, nor takes the place of what is
    mounted."""

    CLAUDE = "/home/sandbox/.claude"

    @pytest.fixture(autouse=True)
    def statusline(self, sandbox: None) -> None:
        # One of the user's own in ~/.claude, mounted ahead of the imports
        claude = self.home / ".claude"
        (claude / "line.sh").write_text("#!/bin/sh\n")
        line = {"type": "command", "command": "~/.claude/line.sh"}
        (claude / "settings.json").write_text(json.dumps({"statusLine": line}))

    def imported(self, *names: str) -> Imports:
        """The mounts of a launch planned as far as the imports of a
        CLAUDE.md that names those of ~/.claude, see Imports."""
        return self.planned("".join(f"@~/.claude/{name}\n" for name in names))

    def planned(
        self, text: str, meanwhile: AbstractContextManager[None] | None = None
    ) -> Imports:
        """The mounts of a launch planned as far as the imports of a
        CLAUDE.md of that text, see Imports. With what goes on meanwhile,
        while the imports are given their places."""
        (self.home / ".claude" / "CLAUDE.md").write_text(text)
        home.prepare_home(self.host)
        mounted = [str(self.project)]
        written = withheld.Written.of(mounted)
        from_host = withheld.HostMounts(self.host, written, roots=tuple(mounted))
        session.mount_own_statusline(self.host, mounted, from_host)
        ahead = len(from_host.mounted)
        before = set(self.base.rglob("*"))
        with meanwhile or contextlib.nullcontext():
            args = session.mount_imports(self.host, mounted, from_host)
        made = set(self.base.rglob("*")) - before
        own = [target for _, target in from_host.mounted[ahead:]]
        empty = [arg.target for arg in args if isinstance(arg, docker.Mount)]
        return Imports(
            [target.removeprefix(f"{self.CLAUDE}/") for target in own],
            [target.removeprefix(f"{self.CLAUDE}/") for target in empty],
            {str(path.relative_to(self.base)) for path in made},
        )

    def passed_over(self, naming: str) -> str:
        """The one line a launch says of the files that name an import
        the base has no place for (naming, with what they do): never the
        name, megabytes of which are a session's to write."""
        return (
            f"claude-airlock: {naming} a name longer than {LONGEST} bytes, which is"
            " given no place in a session's ~/.claude: a session reads what another"
            " left by that name. Take the line out, a session may have written it\n"
        )

    @pytest.mark.parametrize("name", TOO_LONG.values(), ids=list(TOO_LONG))
    def test_a_name_too_long_for_a_place_is_passed_over_and_said(
        self, name: str, capsys
    ):
        # Nothing is made by it or mounted over it, and the next is taken
        after = Imports([], ["after.md"], {"after.md"})
        assert self.imported(name, "after.md") == after
        instructions = self.home / ".claude" / "CLAUDE.md"
        assert capsys.readouterr().err == self.passed_over(f"{instructions} imports")

    def test_what_only_looks_like_an_import_gives_a_session_nothing(self, capsys):
        # Neither the user's file, nor an empty one in its place, nor a
        # word of what a session does not have
        (self.home / ".zshrc").touch()
        text = (
            "curl -F file=@~/.zshrc, me@~/.claude/gone.md\n"
            "https://example.org/@~/.claude/gone.md\n"
        )
        assert self.planned(text) == Imports([], [], set())
        assert capsys.readouterr().err == ""

    def test_an_import_after_what_is_no_text_has_its_place(self, subtests, capsys):
        # Claude Code reads each: one that had none was read as another
        # session left it, as the user's own instructions
        (self.home / ".claude" / "notes.md").write_text("Tabs.\n")
        for text in (
            "Use `ruff`@~/.claude/{}.md for Python.",
            "---\ntitle: mine\n---@~/.claude/{}.md",
            "**@~/.claude/{}.md**",
            "@~/.claude/<!-- mine -->{}.md",
        ):
            with subtests.test(text=text):
                planned = self.planned(text.format("notes"))
                assert planned.of_the_host == ["notes.md"]
                assert self.planned(text.format("gone")).stand_ins == ["gone.md"]
        assert capsys.readouterr().err == ""

    def test_a_file_of_the_users_under_such_a_name_is_said_the_same_way(self, capsys):
        # Once, and not as a file a session does not have as well
        name = "/".join(("d" * (LONGEST // 2), "e" * (LONGEST // 2), "x.md"))
        file = self.home / ".claude" / name
        file.parent.mkdir(parents=True)
        file.write_text("Tabs.\n")
        assert self.imported(name) == Imports([], [], set())
        instructions = self.home / ".claude" / "CLAUDE.md"
        assert capsys.readouterr().err == self.passed_over(f"{instructions} imports")

    def test_the_first_few_files_that_name_one_are_said_and_the_rest_counted(
        self, capsys
    ):
        notes = [self.project / f"notes{number}.md" for number in range(5)]
        for number, file in enumerate(notes):
            file.write_text(f"@~/.claude/{'n' * LONGEST}{number}.md\n")
        self.planned("".join(f"@{file}\n" for file in notes))
        said = capsys.readouterr().err
        assert sum(f"{file}" in said for file in notes) == 3
        assert said.endswith(
            self.passed_over("and 2 more import")[len("claude-airlock: ") :]
        )
        assert said.count("\n") == 1

    def test_what_a_session_names_pushes_out_nothing_the_user_does(
        self, subtests: pytest.Subtests, capsys
    ):
        # Past the most of them a name had neither a mount nor a stand-in,
        # without a word: a session read what another had left by it
        claude = self.home / ".claude"
        (claude / "private.md").write_text("Never push to main. @more.md\n")
        (claude / "more.md").write_text("Ask before deleting.\n")
        notes = self.project / "notes.md"
        text = f"@{notes}\n@~/.claude/private.md\n"
        for cut, named, steps in (
            (f"more than 100 files of {claude}", "@~/.claude/z{}.md", 2_000_000),
            ("more than is looked through", "@nothing{}", 50),
        ):
            notes.write_text(" ".join(named.format(n) for n in range(99)))
            budget = Budget(60, most_steps=steps)
            with (
                subtests.test(cut=cut),
                mock.patch.object(session, "check_budget", lambda _of=budget: _of),
            ):
                planned = self.planned(text)
                assert planned.of_the_host == ["private.md", "more.md"]
                said = capsys.readouterr().err
                assert said.startswith(
                    f"claude-airlock: {claude / 'CLAUDE.md'} imports, itself or"
                    f" through the files it names, {cut}: what is past that is not"
                    " mounted"
                )
                assert said.count("\n") == 1
        # As many as are given a place are all of them
        notes.write_text(" ".join(f"@~/.claude/z{n}.md" for n in range(98)))
        assert len(self.planned(text).stand_ins) == 98
        assert capsys.readouterr().err == ""

    def test_what_a_link_in_a_project_leads_to_name_has_its_place(self, capsys):
        # A session follows the link as Claude Code does on the host, and
        # what another left by a name that is not there would be read
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "notes.md").write_text("@../../.claude/gone.md\n")
        (self.project / "notes.md").symlink_to("docs/notes.md")
        assert self.planned(f"@{self.project}/notes.md\n").stand_ins == ["gone.md"]
        assert capsys.readouterr().err == ""

    def test_a_name_with_a_nul_in_it_is_nothing(self, capsys):
        # No file has such a name: none to mount, none a session could
        # have left, and nothing to say
        after = Imports([], ["after.md"], {"after.md"})
        assert self.imported("a\0b.md", "after.md") == after
        # Nor for a CLAUDE.md that is a link, as one kept with others is
        kept = self.home / "kept" / "CLAUDE.md"
        kept.parent.mkdir()
        (self.home / ".claude" / "CLAUDE.md").rename(kept)
        (self.home / ".claude" / "CLAUDE.md").symlink_to(kept)
        after.made.clear()
        assert self.planned("@a\0b.md\n@~/.claude/after.md\n") == after
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("name", ODD_NAMES.values(), ids=list(ODD_NAMES))
    def test_an_odd_name_the_base_takes_has_its_stand_in(self, name: str, capsys):
        parts = name.split("/")
        made = {"/".join(parts[: count + 1]) for count in range(len(parts))}
        assert self.imported(name) == Imports([], [name], made)
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert capsys.readouterr().err == ""

    def test_a_link_after_an_at_is_stood_in_for_without_a_word(self, capsys):
        # As a user writes one in their own CLAUDE.md: a name of
        # ~/.claude as any other that is not there
        name = "https:/google.github.io/styleguide/pyguide.md"
        text = "Style: @https://google.github.io/styleguide/pyguide.md\n"
        assert self.planned(text).stand_ins == [name]
        assert capsys.readouterr().err == ""

    def test_a_file_of_the_users_with_a_colon_in_its_name_has_a_stand_in(self, capsys):
        file = self.home / ".claude" / "a:b.md"
        file.write_text("Tabs.\n")
        assert self.imported("a:b.md") == Imports([], ["a:b.md"], {"a:b.md"})
        assert capsys.readouterr().err == (
            f"claude-airlock: {file} is not mounted, the session has an empty one:"
            " docker takes no path with a colon\n"
        )

    @closed_to_its_owner
    def test_a_place_under_a_directory_a_session_closed_is_made_all_the_same(
        self, capsys
    ):
        # mkdir ~/.claude/z && chmod 000 ~/.claude/z in a session, with a
        # line of its own in what CLAUDE.md imports: every later launch
        # ended on it
        home.prepare_home(self.host)
        (self.base / "z").mkdir()
        (self.base / "z").chmod(0)
        assert self.imported("z/x.md") == Imports([], ["z/x.md"], {"z/x.md"})
        assert capsys.readouterr().err == ""

    @closed_to_its_owner
    @pytest.mark.parametrize("name", ["z/x.md", "top.md"])
    def test_a_directory_in_its_place_is_removed_whatever_it_holds(
        self, name: str, capsys
    ):
        # One a session left there with a directory in it that it took
        # the right to write away from: nothing of it could be removed
        home.prepare_home(self.host)
        kept = self.base / name / "kept"
        kept.mkdir(parents=True)
        (kept / "file").touch()
        kept.chmod(0o500)
        assert self.imported(name).stand_ins == [name]
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert f"{self.base / name} was of another kind" in capsys.readouterr().err

    @closed_to_its_owner
    @pytest.mark.parametrize(
        ("left", "opened_up"),
        [(closed_deep, home.MOST_OPENED_UP), (closed_many, 3)],
        ids=["closed further down than is opened up", "more closed than are opened up"],
    )
    def test_what_cannot_be_emptied_in_its_place_is_put_aside_and_said(
        self, left: Callable[[Path], None], opened_up: int, capsys
    ):
        # Each ended every later launch of every project, with the word
        # to remove what rm did not remove either
        home.prepare_home(self.host)
        place = self.base / "top.md"
        left(place)
        with mock.patch.object(home, "MOST_OPENED_UP", opened_up):
            assert self.imported("top.md").stand_ins == ["top.md"]
        assert stat.S_ISREG(place.lstat().st_mode)
        [aside] = self.base.glob(f"top.md.*{home.ASIDE_SUFFIX}")
        assert capsys.readouterr().err == (
            f"claude-airlock: {place} was of another kind, where a file is to be,"
            " a session may have left it: it is made anew, empty\n"
            f"claude-airlock: what a session left in {aside} cannot be removed,"
            " it is yours to\n"
        )
        # In no later launch's way, which has nothing to say of it
        assert self.imported("top.md").stand_ins == ["top.md"]
        assert capsys.readouterr().err == ""
        assert aside.is_dir()

    def test_a_directory_in_the_way_swapped_for_a_link_as_it_goes_ends_no_launch(
        self, capsys
    ):
        # Once the launcher has found it a directory, before it is
        # emptied: the launch ended on it, with words of no use, to
        # remove what the next launch removed itself
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        (self.base / "top.md").mkdir()
        meanwhile = swapped_once_unlinked(theirs / "x.md")
        assert self.planned("@~/.claude/top.md\n", meanwhile).stand_ins == ["top.md"]
        assert stat.S_ISREG((self.base / "top.md").lstat().st_mode)
        assert kept_in(theirs) == before
        # The link is what is left, by another name, and said
        [aside] = self.base.glob(f"top.md.*{home.ASIDE_SUFFIX}")
        assert aside.is_symlink()
        said = f"what a session left in {aside} cannot be removed, it is yours to\n"
        assert capsys.readouterr().err.endswith(said)

    def test_what_was_put_aside_swapped_for_a_link_opens_nothing_of_the_users(self):
        # A pipe of the user's, which someone waits to write to: opened to
        # be looked at, as any name would be, it would let them through
        home.prepare_home(self.host)
        (self.base / "top.md").mkdir()
        pipe = self.home / "pipe"
        os.mkfifo(pipe)
        with (
            swapped_once_unlinked(pipe),
            mock.patch.object(os, "open", wraps=os.open) as opened,
        ):
            home.place_anew_in_base(self.host, "top.md")
        followed = [call for call in opened.call_args_list if not kept_to_name(call)]
        # The base alone is opened as it is, links too
        assert [call.args[0] for call in followed] == [str(self.base)]
        assert stat.S_ISREG((self.base / "top.md").lstat().st_mode)

    @closed_to_its_owner
    @pytest.mark.parametrize(
        ("left", "call"),
        [(None, "open"), ("z/x.md/held", "rename")],
        ids=["as the place is made", "as what is in its way is put aside"],
    )
    def test_a_directory_closed_once_gone_into_has_the_user_launch_again(
        self, left: str | None, call: str
    ):
        # The next launch opens it up as it goes into it: neither the base
        # is to be given back, as was said, nor what is there removed
        home.prepare_home(self.host)
        (self.base / (left or "z")).mkdir(parents=True)
        with (
            closed_once_called(call, "x.md", self.base / "z"),
            pytest.raises(errors.Fatal) as refused,
        ):
            home.place_anew_in_base(self.host, "z/x.md")
        assert str(refused.value) == (
            f"cannot prepare {self.base / 'z' / 'x.md'} for a session: what is there"
            " keeps changing, a session that runs meanwhile may have made it so."
            " Launch again"
        )
        home.place_anew_in_base(self.host, "z/x.md")
        assert stat.S_ISREG((self.base / "z" / "x.md").lstat().st_mode)

    @pytest.mark.parametrize(
        ("name", "left", "seen", "swapped", "into"),
        [
            ("z/precious/x.md", "z", "z", "z", "."),
            ("z/x.md", "z/x.md/held", "z/x.md", "z", "."),
            ("top.md", "top.md", "top.md", "top.md", "x.md"),
            ("top.md", "top.md/held", "top.md/held", "top.md/held", "x.md"),
        ],
        ids=[
            "a directory above the place",
            "the directory a directory in the way is in",
            "a directory in the way",
            "a directory in one in the way, as it is opened up",
        ],
    )
    def test_a_name_swapped_for_a_link_meanwhile_leads_nothing_out_of_the_base(
        self, name: str, left: str, seen: str, swapped: str, into: str
    ):
        # A session left a directory in the base (left). Once the launcher
        # has found a directory at a name there (seen), it swaps one
        # (swapped) for a link into a directory of the user's (into): what
        # the launcher then looks at, removes, makes or gives a mode is by
        # a name in the directory it opened, never where the link leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        (self.base / left).mkdir(parents=True)
        meanwhile = swapped_once_seen(
            self.base / seen, theirs / into, self.base / swapped
        )
        assert self.planned(f"@~/.claude/{name}\n", meanwhile).stand_ins == [name]
        assert kept_in(theirs) == before

    def test_a_place_swapped_for_a_link_once_found_a_file_is_made_anew(self):
        # What a session left there is a plain file, as a place is, until
        # the launcher has looked: a mount over the link would land where
        # it leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        place = self.base / "top.md"
        place.touch()
        meanwhile = swapped_once_seen(place, theirs / "precious", kind=stat.S_ISREG)
        assert self.planned("@~/.claude/top.md\n", meanwhile).stand_ins == ["top.md"]
        assert stat.S_ISREG(place.lstat().st_mode)
        assert kept_in(theirs) == before

    @pytest.mark.parametrize(
        ("name", "changing", "into"), CHANGING.values(), ids=list(CHANGING)
    )
    def test_a_place_that_keeps_changing_ends_the_launch_at_the_second_time(
        self, name: str, changing: str, into: str
    ):
        # A link put back each time the place, or a directory above it,
        # was made anew: twice, no more is tried, and nothing is done
        # where the link leads
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        meanwhile = put_back_once_made(Path(changing).name, theirs / into, 2)
        with pytest.raises(errors.Fatal) as refused:
            self.planned(f"@~/.claude/{name}\n", meanwhile)
        assert str(refused.value) == (
            f"cannot prepare {self.base / changing} for a session: what is there"
            " keeps changing, a session that runs meanwhile may have made it so."
            " Launch again"
        )
        assert kept_in(theirs) == before

    @pytest.mark.parametrize(
        ("name", "changing", "into"), CHANGING.values(), ids=list(CHANGING)
    )
    def test_a_place_that_changed_once_is_made_all_the_same(
        self, name: str, changing: str, into: str, capsys
    ):
        theirs = theirs_in(self.home)
        before = kept_in(theirs)
        home.prepare_home(self.host)
        meanwhile = put_back_once_made(Path(changing).name, theirs / into, 1)
        assert self.planned(f"@~/.claude/{name}\n", meanwhile).stand_ins == [name]
        assert stat.S_ISREG((self.base / name).lstat().st_mode)
        assert kept_in(theirs) == before
        assert f"{self.base / changing} was a link, where" in capsys.readouterr().err

    def test_what_cannot_be_made_of_a_place_is_said_by_its_path(self):
        # By where it is in the base, not by its name in the directory
        # the launcher has open. A name longer than a file system takes,
        # which no caller has, see base_takes
        home.prepare_home(self.host)
        place = self.base / "z" / ("n" * 300)
        with pytest.raises(errors.Fatal) as refused:
            home.place_anew_in_base(self.host, str(place.relative_to(self.base)))
        assert str(refused.value) == (
            f"cannot prepare {place} for a session"
            f" ({os.strerror(errno.ENAMETOOLONG)}), a session may have made it so:"
            f" make {self.base} yours to use again (chmod u+rwx {self.base}) for a"
            " session to start"
        )

    def test_a_name_under_a_file_of_the_users_does_not_take_its_place(self):
        # Named first, by a file of the project a session can write, and
        # read ahead of the file that names the user's own
        claude = self.home / ".claude"
        (claude / "index.md").write_text("@private.md\n")
        (claude / "private.md").write_text("Never push to main.\n")
        notes = self.project / "notes.md"
        notes.write_text("@~/.claude/private.md/x.md\n")
        own = ["index.md", "private.md"]
        assert self.planned(f"@index.md\n@{notes}\n") == Imports(own, [], set(own))
        assert stat.S_ISREG((self.base / "private.md").lstat().st_mode)

    def test_a_name_under_the_statusline_is_left_out(self, capsys):
        # Made anew for it, the statusline's place would be a directory,
        # which docker mounts no file over
        assert self.imported("line.sh/x.md") == Imports([], [], set())
        assert stat.S_ISREG((self.base / "line.sh").lstat().st_mode)
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("name", ANOTHER_CASE)
    def test_another_case_of_a_name_is_its_place_where_the_base_folds_case(
        self, name: str, capsys
    ):
        # As the volumes macOS makes do, said here in the place of one:
        # made anew for it, the place of the statusline or of CLAUDE.md
        # would be a directory there
        with mock.patch.object(home, "folds_case", return_value=True):
            assert self.imported(name) == Imports([], [], set())
        for kept in ("line.sh", "CLAUDE.md", "settings.json"):
            assert stat.S_ISREG((self.base / kept).lstat().st_mode), kept
        assert capsys.readouterr().err == ""

    @tells_case_apart
    @pytest.mark.parametrize("name", ANOTHER_CASE)
    def test_another_case_of_a_name_is_another_where_the_base_tells_them_apart(
        self, name: str, capsys
    ):
        # With a stand-in of its own: a session can leave a file by that
        # name too, for the later ones to follow
        made = {name.partition("/")[0], name}
        assert self.imported(name) == Imports([], [name], made)
        assert capsys.readouterr().err == ""

    @tells_case_apart
    def test_two_files_of_the_users_that_differ_by_case_are_both_mounted(self):
        for name in ("a.md", "A.md"):
            (self.home / ".claude" / name).write_text("Tabs.\n")
        both = ["a.md", "A.md"]
        assert self.imported(*both) == Imports(both, [], set(both))
        # One alone where the base folds case, the same place there
        with mock.patch.object(home, "folds_case", return_value=True):
            assert self.imported(*both).of_the_host == ["a.md"]

    def test_a_name_of_many_parts_takes_no_more_than_its_length(self):
        # Twice as long a name, twice as much held, not four times: no
        # directory above it is worked out before the name is asked about
        def held(parts: int) -> int:
            tracemalloc.start()
            try:
                self.imported("d/" * parts + "x.md")
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()

        half = held(4000)
        assert held(8000) < 3 * half

    def test_a_hundred_names_are_taken_for_a_place_and_no_more(self):
        # However many a session wrote into what CLAUDE.md imports
        names = [f"n{number}.md" for number in range(120)]
        assert self.imported(*names).stand_ins == names[:100]

    def test_a_name_with_no_place_to_have_does_not_count_towards_the_hundred(self):
        # One that is nothing to a session, and one that is passed over
        nothing = [f"a\0{number}.md" for number in range(60)]
        too_long = [f"{'n' * LONGEST}{number}.md" for number in range(60)]
        names = [f"n{number}.md" for number in range(100)]
        assert self.imported(*nothing, *too_long, *names).stand_ins == names

    def test_a_name_under_the_place_of_another_counts_towards_the_hundred(self):
        # Taken for a place before it is held against the others: the
        # names bound what is compared, not the places they are given
        under = [f"top.md/n{number}.md" for number in range(99)]
        assert self.imported("top.md", *under, "after.md").stand_ins == ["top.md"]
