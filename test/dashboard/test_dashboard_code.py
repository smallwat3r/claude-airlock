"""The code of the projects in the dashboard: what of a project is listed
and read (data/code.py), what the routes say of it, and how the launcher
gives it to the dashboard's container (host/code.py)."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import pytest
from dashboard_harness import ServedTest, noted_start
from harness import LauncherTest

from claude_airlock.dashboard.data import code
from claude_airlock.dashboard.data.code import Code, NotShown, ProjectCode, below
from claude_airlock.dashboard.host import code as mounted
from claude_airlock.dashboard.host.code import CODE_DIR, code_mounts
from claude_airlock.errors import Fatal
from claude_airlock.paths import project_slug
from claude_airlock.sandbox.mounts.hidden import SHADOWED_NAMES

SLUG = "proj-1"


class ReadTest:
    """What is read of a project a session writes, see ProjectCode."""

    @pytest.fixture(autouse=True)
    def project(self, tmp_path: Path) -> None:
        self.outside = tmp_path / "outside"
        self.outside.mkdir()
        (self.outside / "key").write_text("a key\n")
        self.root = tmp_path / "code" / SLUG
        (self.root / "src" / "app").mkdir(parents=True)
        (self.root / "README.md").write_text("# It\n")
        (self.root / "src" / "app" / "main.py").write_text("print(1)\n")
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("url = https://token@host\n")
        self.code = ProjectCode(self.root, SHADOWED_NAMES)

    def listed(self) -> code.Listed:
        return self.code.listed()

    def read(self, path: str) -> code.FileRead:
        return self.code.read(PurePosixPath(path))

    def test_the_files_by_the_directory_they_are_in(self):
        found = self.listed()
        assert found.dirs == {"": ["README.md"], "src/app": ["main.py"]}
        assert (found.passed_over, found.hidden, found.cut) == (set(), 0, False)

    def test_what_was_installed_is_passed_over_and_named(self):
        installed = self.root / "node_modules" / "left-pad"
        installed.mkdir(parents=True)
        (installed / "index.js").write_text("pad\n")
        found = self.listed()
        assert "node_modules/left-pad" not in found.dirs
        assert found.passed_over == {"node_modules"}
        # Read all the same, by who has its path from a diff
        assert self.read("node_modules/left-pad/index.js").text == "pad\n"

    def test_a_file_of_secrets_is_neither_listed_nor_read(self):
        for name in (".env", ".ENV.local", ".netrc"):
            (self.root / "src" / name).write_text("KEY=1\n")
        (self.root / "src" / ".env.example").write_text("KEY=\n")
        found = self.listed()
        assert found.dirs["src"] == [".env.example"]
        assert found.hidden == 3
        read = self.read("src/.env")
        assert (read.text, read.why) == (None, NotShown.SECRET)
        # By the names a project adds too
        named = replace(self.code, secrets=(*SHADOWED_NAMES, "*.md"))
        read = named.read(PurePosixPath("README.md"))
        assert read.why is NotShown.SECRET

    def test_nothing_of_gits_own_is_read_in_any_case(self):
        for path in (".git/config", ".GIT/config", "src/.git"):
            assert self.read(path).why is NotShown.GIT
        (self.root / "src" / ".Git").mkdir()
        (self.root / "src" / ".Git" / "config").touch()
        assert "src/.Git" not in self.listed().dirs

    def test_nothing_is_read_or_listed_through_a_link(self):
        (self.root / "key").symlink_to(self.outside / "key")
        (self.root / "way").symlink_to(self.outside)
        found = self.listed()
        assert "way" not in found.dirs
        assert found.dirs[""] == ["README.md"]
        for path in ("key", "way/key"):
            assert (self.read(path).text, self.read(path).why) == (
                None,
                NotShown.NOT_PLAIN,
            )

    def test_a_pipe_a_directory_and_nothing_are_not_read(self):
        os.mkfifo(self.root / "pipe")
        assert self.read("pipe").why is NotShown.NOT_PLAIN
        assert self.read("src").why is NotShown.NOT_PLAIN
        assert self.read("nowhere/at.all").why is NotShown.GONE
        assert "pipe" not in self.listed().dirs[""]

    def test_what_is_no_text_is_said_and_what_is_no_utf8_shown(self):
        (self.root / "picture").write_bytes(b"\x89PNG\0\0")
        read = self.read("picture")
        assert (read.why, read.size) == (NotShown.BINARY, 6)
        (self.root / "latin").write_bytes(b"caf\xe9\n")
        assert self.read("latin").text == "caf\ufffd\n"

    def test_the_start_of_a_long_file_ends_with_a_line(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(code, "MOST_BYTES", 10)
        (self.root / "long").write_text("one\ntwo\nthree\n")
        read = self.read("long")
        assert (read.text, read.cut, read.size) == ("one\ntwo\n", True, 14)
        (self.root / "line").write_text("x" * 20)
        assert self.read("line").text == "x" * 10
        (self.root / "whole").write_text("0123456789")
        assert not self.read("whole").cut

    def test_too_many_files_are_cut_the_nearest_to_the_top_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(code, "MOST_FILES", 1)
        found = self.listed()
        assert (found.dirs, found.cut) == ({"": ["README.md"]}, True)
        monkeypatch.setattr(code, "MOST_FILES", 2)
        assert not self.listed().cut
        monkeypatch.setattr(code, "MOST_DIRS", 2)
        assert self.listed().cut

    def test_what_is_too_deep_is_left_out(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(code, "MOST_DEEP", 1)
        assert not self.listed().cut
        (self.root / "src" / "app" / "a" / "b").mkdir(parents=True)
        (self.root / "src" / "app" / "a" / "deep").touch()
        found = self.listed()
        assert (set(found.dirs), found.cut) == ({"", "src/app"}, True)

    def test_no_more_is_looked_at_than_the_most_whatever_it_is(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Neither files nor directories to look into
        for name in range(20):
            (self.root / f"link{name}").symlink_to(self.outside)
        assert not self.listed().cut
        monkeypatch.setattr(code, "MOST_ENTRIES", 10)
        found = self.listed()
        assert (found.looked, found.cut) == (10, True)

    def test_a_name_that_is_no_utf8_is_left_out(self):
        name = os.fsdecode(b"caf\xe9")
        try:
            (self.root / name).touch()
        except OSError:
            pytest.skip("the file system takes no such name")
        assert self.listed().dirs[""] == ["README.md"]

    def test_only_a_path_below_the_project_is_one(self):
        assert below("src/app/main.py") == PurePosixPath("src/app/main.py")
        for asked in ("/etc/passwd", "../x", "a/../b", "a//b", "a/", "", ".", "a\0b"):
            assert below(asked) is None, asked


class CodeRoutesTest(ServedTest):
    @pytest.fixture(autouse=True)
    def project_known(self, served: None) -> None:
        noted_start(self, "claude-proj")
        self.slug = project_slug(str(self.project))
        self.top = self.work / "code"
        self.of_code = f"/projects/{self.slug}/code"

    def given(self) -> None:
        """The dashboard given the code of the project."""
        self.top.mkdir()
        self.project.rename(self.top / self.slug)
        self.wired.dashboard.code = Code(str(self.top))

    def test_off_until_the_user_has_it_shown(self):
        assert self.said(self.of_code)["state"] == "off"
        answer = self.with_token(f"/api/v1{self.of_code}/file?path=a.py")
        assert answer.status == 404

    def test_a_project_the_dashboard_was_not_given_is_said(self):
        self.top.mkdir()
        self.wired.dashboard.code = Code(str(self.top))
        said = self.said(self.of_code)
        assert (said["state"], said["project"]["slug"]) == ("missing", self.slug)

    def test_the_files_and_one_of_them(self):
        self.given()
        (self.top / self.slug / "a b&c.py").write_text("print(1)\n")
        said = self.said(self.of_code)
        assert said["state"] == "on"
        assert "a b&c.py" in {each["path"]: each["files"] for each in said["dirs"]}[""]
        assert said["hidden"] > 0
        file = self.said(f"{self.of_code}/file?path={quote('a b&c.py')}")
        assert (file["text"], file["size"], file["why"]) == ("print(1)\n", 9, None)
        assert self.said(f"{self.of_code}/file?path=.env")["why"] == "secret"

    def test_the_names_the_config_file_hides_are_hidden(self):
        self.given()
        (self.top / self.slug / "site.pem").write_text("a key\n")
        asked = f"{self.of_code}/file?path=site.pem"
        assert self.said(asked)["text"] == "a key\n"
        self.write_config("CLAUDE_AIRLOCK_SHADOW=*.pem")
        assert self.said(asked)["why"] == "secret"

    def test_none_is_shown_where_the_names_of_secrets_cannot_be_told(self):
        self.given()
        self.write_config("CLAUDE_AIRLOCK_NO_SUCH=1")
        assert self.said(self.of_code)["state"] == "missing"
        answer = self.with_token(f"/api/v1{self.of_code}/file?path=.env")
        assert answer.status == 404

    def test_a_path_out_of_the_project_is_none_there_is(self):
        self.given()
        for path in ("../x", "/etc/passwd", "a//b"):
            answer = self.with_token(f"/api/v1{self.of_code}/file?path={quote(path)}")
            assert answer.status == 404, path
        for query in ("", "?path=", "?path=a&other=1"):
            answer = self.with_token(f"/api/v1{self.of_code}/file{query}")
            assert answer.status == 400, query

    def test_nobody_without_the_token_reads_any(self):
        self.given()
        for route in ("", "/file?path=.env.example"):
            assert self.ask(f"/api/v1{self.of_code}{route}").status == 401


class MountsTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def project_known(self, sandbox: None) -> None:
        noted_start(self, "claude-proj")
        self.target = f"{CODE_DIR}/{project_slug(str(self.project))}"

    def test_each_project_is_read_only_with_its_secrets_hidden(self):
        (self.project / "src").mkdir()
        (self.project / "src" / ".env.local").write_text("KEY=1\n")
        mounts = code_mounts(self.host)
        assert f"--volume={self.project}:{self.target}:ro,z" in mounts.args
        assert f"--volume=/dev/null:{self.target}/src/.env.local:ro" in mounts.args
        assert all(":ro" in each for each in mounts.args)
        assert mounts.kept_back == ()
        mounts.refuse_moved()

    def test_the_file_a_link_named_as_secrets_leads_to_is_hidden(self):
        (self.project / "prod").write_text("KEY=1\n")
        (self.project / ".env.prod").symlink_to("prod")
        args = code_mounts(self.host).args
        assert f"--volume=/dev/null:{self.target}/prod:ro" in args

    def test_a_project_no_session_is_to_have_is_left_out_and_said(self):
        host, self.host = self.host, replace(self.host, project_dir=str(self.home))
        noted_start(self, "claude-home")
        mounts = code_mounts(host)
        assert any(self.target in each for each in mounts.args)
        (line,) = mounts.kept_back
        assert line.startswith(f"the dashboard is not given the code of {self.home}:")
        assert "it would defeat the sandbox" in line

    def test_a_project_that_is_gone_is_left_out(self):
        self.project.rename(self.home / "moved")
        assert code_mounts(self.host).args == ()

    def test_no_more_than_so_many_are_given(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(mounted, "MOST_PROJECTS", 0)
        mounts = code_mounts(self.host)
        assert mounts.args == ()
        assert "0 projects at the most" in mounts.kept_back[0]

    def test_one_swapped_for_a_link_since_is_refused(self):
        mounts = code_mounts(self.host)
        self.project.rename(self.home / "moved")
        self.project.symlink_to(self.home / ".claude")
        with pytest.raises(Fatal, match=r"another|elsewhere|link"):
            mounts.refuse_moved()
