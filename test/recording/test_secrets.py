#!/usr/bin/env python3
"""The files of secrets a process opens: which they are, how the watcher
sees one held open, and what the record and the trace say of it."""

from __future__ import annotations

import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import pytest
from harness import LauncherTest

from claude_airlock import settings
from claude_airlock.events import Kind, Wrong
from claude_airlock.recording import procwatch
from claude_airlock.recording.proc import host_health, processes, secrets
from claude_airlock.recording.procwatch import linked, watcher
from claude_airlock.report.records import net_events
from claude_airlock.sandbox.mounts.hidden import SHADOWED_NAMES, names_secrets

HOME = "/home/sandbox"


PROJECT = "/home/me/proj"


def session_secrets(**about: object) -> procwatch.Secrets:
    host = settings.Host("/home/me", PROJECT, "/home/me/.config", "/s")
    rules = settings.Settings(**about)  # type: ignore[arg-type]
    return secrets.session_secrets(rules, host, [PROJECT, "/mnt/lib"])


def noted(*lines: dict) -> processes.ProcessRecord:
    record = processes.ProcessRecord()
    for line in lines:
        record.take(json.dumps(line))
    return record


class SecretsTest:
    def test_the_files_of_secrets_are_those_of_both_homes(self):
        rules = session_secrets()
        for home in (HOME, "/home/me"):
            assert rules.of(f"{home}/.claude/.credentials.json") == "claude"
            assert rules.of(f"{home}/.config/gh/hosts.yml") == "gh"
            assert rules.of(f"{home}/.git-credentials") == "git"
            assert rules.of(f"{home}/.ssh/id_ed25519") == "ssh"
            assert rules.of(f"{home}/.gnupg/private-keys-v1.d/x.key") == "gnupg"
            assert rules.of(f"{home}/.aws/credentials") == "cloud"
        assert rules.of("/home/me/proj/.env") == "hidden"
        assert rules.of("/home/me/proj/sub/.env.local") == "hidden"
        assert rules.of("/mnt/lib/.netrc") == "hidden"
        # Taken as the kernel names it, a link of /proc too
        assert rules.of(f"{HOME}/.ssh/../.ssh/id_rsa (deleted)") == "ssh"

    def test_a_path_that_starts_with_more_than_one_slash_is_the_same_file(self):
        # Linux reads them as one, which normpath leaves two of
        rules = session_secrets()
        assert rules.of(f"/{HOME}/.ssh/id_ed25519") == "ssh"
        assert rules.of(f"//{HOME}/.claude/.credentials.json") == "claude"
        assert rules.of("//home/me/proj/.env") == "hidden"
        assert rules.of(f"/{HOME}/.ssh/known_hosts") is None
        # Of rules given so too, and as the watcher is given them
        given = procwatch.Secrets({"//a/key": "x"}, {"//b": "y"}, roots=["//c"])
        assert (given.of("/a/key"), given.of("/b/k")) == ("x", "y")
        again = procwatch.Secrets.read(given.as_json())
        assert (again.of("//a/key"), again.of("//b/k")) == ("x", "y")
        assert procwatch.normal("//") == procwatch.normal("/") == "/"

    def test_what_holds_nothing_secret_is_not_one(self):
        rules = session_secrets()
        for path in (
            f"{HOME}/.ssh/known_hosts",
            f"{HOME}/.ssh/known_hosts.old",
            f"{HOME}/.ssh/config",
            f"{HOME}/.ssh/id_ed25519.pub",
            "/home/me/proj/.env.example",
            "/home/me/proj/main.go",
            "/home/me/.claude/settings.json",
            "socket:[812]",
            "pipe:[9]",
            "hosts.yml",
        ):
            assert rules.of(path) is None, path

    def test_a_hidden_name_is_one_only_where_such_files_are_hidden(self):
        rules = session_secrets()
        # A fixture a test makes, in /tmp or anywhere else not mounted,
        # was never kept from the session
        for path in (
            "/tmp/tmps80m58r2/home/proj/.env",
            "/tmp/.netrc",
            "/home/me/project/.env",
            f"{HOME}/.env",
        ):
            assert rules.of(path) is None, path
        # The rules the watcher is given keep where they are
        again = procwatch.Secrets.read(rules.as_json())
        assert again.of("/home/me/proj/.env") == "hidden"
        assert again.of("/tmp/x/.env") is None
        # The root of all, should one be given
        assert procwatch.Secrets(names={".env": "hidden"}, roots=["/"]).of("/a/.env")

    def test_a_hidden_name_is_found_as_the_session_names_its_place(self):
        # The image links the host's home to the container's, and the
        # kernel names a file a process holds by where the link leads: a
        # project under the home is under /home/sandbox in the session
        rules = procwatch.Secrets.read(session_secrets().as_json())
        assert rules.of(f"{HOME}/proj/.env") == "hidden"
        assert rules.of(f"{PROJECT}/.env") == "hidden"
        # Not a directory outside the home, which is where it is
        assert rules.of("/mnt/lib/.env") == "hidden"
        assert rules.of(f"{HOME}/lib/.env") is None
        assert rules.of(f"{HOME}/.env") is None

    def test_what_editors_leave_of_a_file_of_secrets_is_one(self):
        # dotenv's for an environment, copies, and what Emacs and Vim leave
        # next to a file with its content: Vim's swap file has no dot put
        # ahead of a name that starts with one, its undo file has
        for name in (
            *(".env-production", ".env_local", ".envrc.local", ".netrc.bak"),
            *(".env~", ".env.~1~", "#.env#", "#.env.local#", ".env.swp"),
            *(".envrc~", "#.envrc#", ".netrc~", "#.netrc#", ".netrc.swp"),
            *(".pypirc~", "#.pypirc#", ".pypirc.~2~"),
            *("..env.un~", "..env.local.un~", "..envrc.un~", "..envrc.local.un~"),
            *("..netrc.un~", "..pypirc.un~"),
        ):
            assert names_secrets(name, SHADOWED_NAMES), name
        # Nor what only starts as one, nor a template
        for name in (".environment", ".envoy", ".netrcx", "env~", ".env.example"):
            assert not names_secrets(name, SHADOWED_NAMES), name

    def test_the_names_hidden_from_a_session_are_files_of_secrets(self):
        rules = session_secrets(shadow=("*.pem",))
        assert rules.of("/home/me/proj/certs/server.pem") == "hidden"
        assert b".pem" in (rules.markers() or ())

    def test_a_hidden_name_is_one_in_any_case_and_unicode_form(self):
        # Where the file system folds them, as macOS does, .ENV is the
        # file dotenv reads as .env, and where it does not it is held for
        # one all the same
        rules = session_secrets(shadow=("*.PEM", "clé.txt"))
        for path in (
            "/home/me/proj/.ENV",
            "/home/me/proj/sub/.Env.Local",
            "/mnt/lib/.NETRC",
            "/home/me/proj/certs/server.pem",
            # The é decomposed, as macOS writes it
            "/home/me/proj/CLÉ.TXT",
        ):
            assert rules.of(path) == "hidden", path
        # A template in any case is one
        assert rules.of("/home/me/proj/.ENV.Example") is None
        # As the watcher is given them
        again = procwatch.Secrets.read(rules.as_json())
        assert again.of("/home/me/proj/.Env") == "hidden"
        assert again.of("/home/me/proj/.ENV.SAMPLE") is None
        assert again.of("/tmp/.ENV") is None

    def test_a_name_passed_over_is_so_only_as_it_is_written(self):
        # In another case it is another file where case tells names apart,
        # a key could be named so
        rules = session_secrets()
        assert rules.of(f"{HOME}/.ssh/config") is None
        assert rules.of(f"{HOME}/.ssh/CONFIG") == "ssh"
        assert rules.of(f"{HOME}/.ssh/ID_RSA.PUB") == "ssh"

    def test_a_glob_matches_a_name_folded_and_as_it_is_written(self):
        matched = procwatch.rules.matched
        assert matched("STRASSE", ["straße"]) == "straße"
        # ß folds to ss, which a ? of the glob as written is one letter of
        assert matched("straße", ["stra?e"]) == "stra?e"
        assert matched("main.py", [".env", "*.pem"]) is None
        assert matched(".ENV.local", [".netrc", ".env.*"]) == ".env.*"
        assert matched("#.ENV.bak#", ["*.pem", "#.env*#"]) == "#.env*#"
        assert matched(".env", []) is None
        # The first glob that matches either way, whichever way that is
        assert matched("straße", ["stra?e", "strasse"]) == "stra?e"
        assert matched("straße", ["strasse", "stra?e"]) == "strasse"

    def test_the_watcher_is_given_the_same_as_the_launcher_has(self):
        rules = session_secrets(shadow=("*.pem",))
        again = procwatch.Secrets.read(rules.as_json())
        assert again.as_json() == rules.as_json()
        assert again.of(f"{HOME}/.ssh/id_rsa") == "ssh"
        # What is not the launcher's is passed over
        assert procwatch.Secrets.read("[1]").of(f"{HOME}/.ssh/id_rsa") is None
        odd = procwatch.Secrets.read('{"files": {"/a": 1, "/b": "x"}, "passed": [2]}')
        assert (odd.of("/a"), odd.of("/b")) == (None, "x")

    def test_every_path_of_secrets_has_one_of_the_markers(self):
        rules = session_secrets()
        markers = rules.markers()
        assert markers is not None
        for path in (
            f"{HOME}/.claude/.credentials.json",
            "/home/me/.config/gh/hosts.yml",
            f"{HOME}/.ssh/id_rsa",
            "/x/.envrc",
            "/x/.env.production",
            "/x/#.env#",
            "/x/.netrc~",
            "/x/.pypirc.swp",
        ):
            assert any(marker in path.encode() for marker in markers), path
        # A pattern any name can match, or with a class, has none
        assert session_secrets(shadow=("*",)).markers() is None
        assert session_secrets(shadow=("key[0-9]",)).markers() is None
        assert session_secrets(shadow=("é",)).markers() is None

    def test_what_names_a_file_of_secrets_in_any_case_is_read(self):
        # As a message of gVisor holds the path a process opened
        def message(path: str) -> bytes:
            return b"\x08\x96\x01\x32" + path.encode() + b"\x38\x03"

        rules = session_secrets(shadow=("secrets.*", "*.KEY"))
        for path in (
            "/home/me/proj/.env",
            "/home/me/proj/.ENV",
            "/home/me/proj/.eNv.LOCAL",
            f"{HOME}/.SSH/../.ssh/id_rsa",
            "/home/me/proj/SECRETS.yml",
            # Letters that are not ASCII and fold to some: a long s, and
            # the kelvin sign
            "/home/me/proj/ſecrets.yml",
            "/home/me/proj/server.Key",
        ):
            assert rules.of(path), path
            assert not rules.passes_over(message(path)), path
        assert rules.passes_over(message("/usr/lib/libc.so.6"))
        # Without markers to look for, nothing is passed over
        assert not session_secrets(shadow=("*",)).passes_over(message("/usr/x"))

    def test_every_character_that_folds_to_ascii_is_known(self):
        # As the Unicode of this Python has them: a name with one may
        # match what it holds no marker of, see passes_over
        found = "".join(
            chr(point)
            for point in range(0x80, sys.maxunicode + 1)
            if not 0xD800 <= point <= 0xDFFF
            and any(c.isascii() for c in procwatch.rules.folded(chr(point)))
        )
        assert found == procwatch.rules.FOLDED_TO_ASCII

    def test_claude_code_opening_its_own_login_is_no_sign(self):
        assert secrets.own_login("claude", by_sessions_claude=True)
        assert not secrets.own_login("claude", by_sessions_claude=False)
        assert not secrets.own_login("gh", by_sessions_claude=True)
        assert secrets.said("gh") == "the login of gh"
        assert secrets.said("other") == "secrets (other)"


class HiddenTest(LauncherTest):
    def test_a_file_named_as_one_of_secrets_in_another_case_reads_as_empty(self):
        # In a directory of their own: where the file system folds case,
        # a .ENV next to the project's .env would be that file, and a
        # session is let start there by the setting alone
        sub = self.project / "sub"
        sub.mkdir()
        for name in (".ENV", ".Env.local", "SERVER.PEM", ".ENV.EXAMPLE"):
            (sub / name).touch()
        flags = self.launch(
            CLAUDE_AIRLOCK_SHADOW="*.pem", CLAUDE_AIRLOCK_CASE_FOLDING="1"
        ).flags
        for name in (".ENV", ".Env.local", "SERVER.PEM"):
            assert f"--volume=/dev/null:{sub / name}:ro" in flags
        # A template in any case stays one
        assert not [flag for flag in flags if ".ENV.EXAMPLE" in flag]

    def test_what_an_editor_leaves_of_a_file_of_secrets_reads_as_empty(self):
        # Emacs's backup and auto-save of an edited .env, Vim's swap file
        # and undo file
        left = (".env~", "#.env#", ".netrc.swp", "..env.un~")
        left += (".env-production", ".envrc.local")
        for name in left:
            (self.project / name).write_text("TOKEN=1\n")
        flags = self.launch().flags
        for name in left:
            assert f"--volume=/dev/null:{self.project / name}:ro" in flags

    def test_a_file_hidden_or_read_only_with_another_name_is_said(self):
        # A mount holds a name, not a file: under another name of it, a
        # hard link, a session reads what is hidden and writes what is
        # read-only. Where the others are cannot be told.
        env = self.project / ".env"
        env.write_text("TOKEN=1\n")
        os.link(env, self.project / "notes.txt")
        rules = self.project / "rules.md"
        rules.write_text("# Rules\n")
        os.link(rules, self.project / "copy.md")
        config = self.home / ".claude" / "settings.json"
        os.link(config, self.project / "settings.json")
        result = self.launch(CLAUDE_AIRLOCK_PROTECT=str(rules))
        assert result.status == 0, result.stderr
        assert f"--volume=/dev/null:{env}:ro" in result.flags
        lines = result.stderr.splitlines()
        hidden = "this file is hidden in this session under the name below alone"
        written = "a session given another name of it writes it there"
        said = [line.removeprefix("claude-airlock: ") for line in lines]
        assert said[said.index(f"  {env}, 2 names") - 1].startswith(hidden)
        for path in (rules, config):
            assert said[said.index(f"  {path}, 2 names") - 1].endswith(written)
        # Nothing of a file of one name
        assert not [line for line in lines if "CLAUDE.md" in line]
        assert len([line for line in lines if line.endswith(" names")]) == 3

    def test_a_file_of_secrets_below_a_name_that_is_not_utf8_ends_the_launch(self):
        # docker sends a mount to the daemon as JSON, where what is not
        # UTF-8 becomes another character: the .env would be hidden at a
        # path that is not there, and read at the one that is
        below = os.path.join(os.fsencode(self.project), b"M\xfcller")
        try:
            os.mkdir(below)
        except OSError:
            pytest.skip("the file system takes names in UTF-8 alone")
        with open(os.path.join(below, b".env"), "w") as file:
            file.write("TOKEN=1\n")
        self.assert_refused(
            self.launch(),
            f"cannot mount {self.project}/M\\xfcller: the path is not UTF-8",
        )
        # Nor is a mount at such a path made the long way, for a colon
        os.rename(below, os.path.join(os.fsencode(self.project), b"a:M\xfcller"))
        self.assert_refused(
            self.launch(),
            f"cannot mount {self.project}/a:M\\xfcller: the path is not UTF-8",
        )


class OpenedOnceTest:
    def test_a_file_is_noted_once_for_each_process_until_it_is_another(self):
        opened = procwatch.OpenedOnce()
        assert opened.take(40, "/a", "ssh") is procwatch.Telling.NEW
        assert opened.take(40, "/a", "ssh") is procwatch.Telling.KNOWN
        assert opened.take(41, "/a", "ssh") is procwatch.Telling.NEW
        opened.forget(40)
        assert opened.take(40, "/a", "ssh") is procwatch.Telling.NEW

    def test_past_the_most_of_a_kind_it_is_said_once_and_others_are_noted(self):
        opened = procwatch.OpenedOnce()
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            told = [opened.take(pid, "/p/.env", "hidden") for pid in range(5)]
            # What was opened of one kind keeps none of another from
            # being noted, up to its own bound
            other = [opened.take(pid, "/h/gh/hosts.yml", "gh") for pid in range(4)]
        assert told == [
            procwatch.Telling.NEW,
            procwatch.Telling.NEW,
            procwatch.Telling.TOO_MANY,
            procwatch.Telling.KNOWN,
            procwatch.Telling.KNOWN,
        ]
        assert other == told[:4]
        assert opened.too_many == {"hidden", "gh"}

    def test_a_file_of_a_hidden_name_is_noted_once_for_each_program(self):
        # It reads as empty: which programs went for it is what is told,
        # and a test runner that reads it each time it runs is one
        opened = procwatch.OpenedOnce()
        env, pytest_program = "/p/.env", "/usr/bin/python3"
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            runs = [opened.take(pid, env, "hidden", pytest_program) for pid in range(9)]
            assert runs == [procwatch.Telling.NEW] + [procwatch.Telling.KNOWN] * 8
            # As the same file however it is named
            again = opened.take(9, "/p/./.env", "hidden", pytest_program)
            assert again is procwatch.Telling.KNOWN
            # Another program, or one that is not known, is noted
            assert opened.take(10, env, "hidden", "/tmp/x") is procwatch.Telling.NEW
            assert opened.take(11, env, "hidden") is procwatch.Telling.TOO_MANY
        assert opened.too_many == {"hidden"}


class WatcherTest(LauncherTest):
    def holding(self, pid: int, *paths: str) -> Path:
        """A /proc with a process that holds files open, each by a link
        of its descriptors, as the kernel has it."""
        proc = self.work / "proc"
        descriptors = proc / str(pid) / "fd"
        descriptors.mkdir(parents=True, exist_ok=True)
        for number, path in enumerate(paths, start=3):
            os.symlink(path, descriptors / str(number))
        return proc

    def watch(
        self, proc: Path, out: io.StringIO, aloud: io.StringIO | None = None
    ) -> watcher.Watch:
        def read(pid: int) -> procwatch.ProcessRead:
            return "100", 7, "/usr/bin/cat", ["cat", "x"], False

        return watcher.Watch(
            out,
            read_process=read,
            secrets=session_secrets(),
            proc=str(proc),
            aloud=aloud or io.StringIO(),
        )

    def test_a_file_of_secrets_held_open_is_noted_once_and_said_aloud(self):
        login = f"{HOME}/.claude/.credentials.json"
        proc = self.holding(812, login, "socket:[4]", "/usr/lib/libc.so.6")
        out, aloud = io.StringIO(), io.StringIO()
        watch = self.watch(proc, out, aloud)
        watch._look_at_processes([812], 0.0)
        watch._look_at_processes([812], 0.1)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line for line in said if "opened" in line] == [
            {"t": said[-1]["t"], "opened": login, "secret": "claude", "pids": [812]}
        ]
        # The process first, for what follows the session to name it
        spoken = [json.loads(line) for line in aloud.getvalue().splitlines()]
        assert [list(line)[1] for line in spoken] == ["pid", "opened"]
        record = noted(*said)
        (opened,) = record.opened
        assert (opened.path, opened.kind, opened.pid) == (login, "claude", 812)

    def test_what_is_said_aloud_goes_to_the_file_given_and_not_the_output(self):
        login = f"{HOME}/.claude/.credentials.json"
        proc = self.holding(812, login)
        given = self.work / "aloud.jsonl"
        given.touch(mode=0o600)
        aloud = watcher._aloud_to(str(given))
        self.cleanup.callback(aloud.close)
        watch = watcher.Watch(
            io.StringIO(),
            read_process=lambda pid: ("100", 7, "/usr/bin/cat", ["cat", "x"], False),
            secrets=session_secrets(),
            proc=str(proc),
            aloud=aloud,
        )
        output = io.StringIO()
        with redirect_stdout(output):
            watch._look_at_processes([812], 0.0)
        assert output.getvalue() == ""
        said = [json.loads(line) for line in given.read_text().splitlines()]
        assert [list(line)[1] for line in said] == ["pid", "opened"]
        # Never made by the watcher, nor through a link
        with pytest.raises(FileNotFoundError):
            watcher._aloud_to(str(self.work / "none.jsonl"))
        (self.work / "link.jsonl").symlink_to(given)
        with pytest.raises(OSError, match="Too many levels of symbolic links"):
            watcher._aloud_to(str(self.work / "link.jsonl"))

    def test_a_file_held_across_an_exec_is_noted_again_with_the_program(self):
        key = f"{HOME}/.ssh/id_rsa"
        proc = self.holding(812, key)
        out = io.StringIO()
        programs = iter(
            [
                ("100", 7, "/bin/bash", ["bash"], False),
                ("100", 7, "/usr/bin/scp", ["scp"], False),
            ]
        )
        watch = watcher.Watch(
            out,
            read_process=lambda pid: next(programs),
            secrets=session_secrets(),
            proc=str(proc),
            aloud=io.StringIO(),
        )
        watch._look_at_processes([812], 0.0)
        # Looked at again while young, by then it is scp
        watch._look_at_processes([812], 0.1)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        kept = [line.get("exe") or line.get("opened") for line in said]
        assert kept[-4:] == ["/bin/bash", key, "/usr/bin/scp", key]

    def test_no_more_files_of_a_kind_are_noted_than_are_kept(self):
        # Files of a name hidden from the session, more than are kept,
        # then gh's login, which is noted all the same
        login = "/home/me/.config/gh/hosts.yml"
        self.holding(812, *(f"{PROJECT}/{n}/.env" for n in range(5)))
        proc = self.holding(813, login)
        out = io.StringIO()
        watch = self.watch(proc, out)
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            watch._look_at_processes([812, 813], 0.0)
            watch._look_at_processes([812, 813], 0.1)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        files = [line["secret"] for line in said if "opened" in line]
        assert files == ["hidden", "hidden", "gh"]
        # Said once, of the kind there were more of
        notes = [line for line in said if "note" in line]
        assert notes == [
            {"t": notes[0]["t"], "note": "too many opened", "secret": "hidden"}
        ]
        assert noted(*said).too_many_opened == {"hidden"}

    def test_a_file_of_a_hidden_name_is_noted_once_for_each_program(self):
        # A test runner that reads the project's .env each time it runs:
        # each run is the same program, and the file reads as empty. A
        # login is noted of each process that holds it
        env, login = f"{PROJECT}/.env", "/home/me/.config/gh/hosts.yml"
        for pid in (812, 813, 814):
            proc = self.holding(pid, env, login)
        out = io.StringIO()
        watch = self.watch(proc, out)
        watch._look_at_processes([812, 813, 814], 0.0)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        opened = [(line["opened"], *line["pids"]) for line in said if "opened" in line]
        assert sorted(opened) == [(login, 812), (login, 813), (login, 814), (env, 812)]

    def test_no_more_descriptors_are_looked_through_than_so_many(self):
        # A process can hold as many as its limit lets it: those past the
        # bound are not looked at, which is said, once
        proc = self.holding(812, *(f"{PROJECT}/{n}/.env" for n in range(5)))
        out = io.StringIO()
        watch = self.watch(proc, out)
        with (
            mock.patch.object(procwatch.proc, "MOST_DESCRIPTORS", 2),
            mock.patch.object(os, "listdir", side_effect=AssertionError),
        ):
            watch._look_at_processes([812], 0.0)
            watch._look_at_processes([812], 0.1)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert len([line for line in said if "opened" in line]) == 2
        notes = [line for line in said if "note" in line]
        assert notes == [
            {"t": notes[0]["t"], "note": "too many descriptors", "pid": 812}
        ]

    def session_root(self) -> Path:
        """The root of the session's first process as /proc has it, with
        its logins, and the host's home a link to the container's."""
        root = self.work / "root"
        for path in (".claude/.credentials.json", ".ssh/id_ed25519", ".ssh/config"):
            file = root / HOME.lstrip("/") / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("secret")
        (root / "home/me").symlink_to(HOME)
        (root / "tmp").mkdir()
        return root

    def test_a_file_of_secrets_held_through_a_hard_link_is_noted_as_it(self):
        root = self.session_root()
        key = root / HOME.lstrip("/") / ".ssh/id_ed25519"
        os.link(key, root / "tmp/x")
        os.link(root / HOME.lstrip("/") / ".ssh/config", root / "tmp/y")
        # As the kernel names what each descriptor holds: the link
        proc = self.holding(812, str(root / "tmp/x"), str(root / "tmp/y"))
        (proc / "1").mkdir()
        (proc / "1/root").symlink_to(root)
        out = io.StringIO()
        watch = self.watch(proc, out)
        watch._look_for_links([1, 812], 0.0)
        watch._look_at_processes([812], 0.0)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line for line in said if "opened" in line] == [
            {
                "t": said[-1]["t"],
                "opened": f"{HOME}/.ssh/id_ed25519",
                "secret": "ssh",
                "pids": [812],
            }
        ]

    def test_files_of_secrets_are_known_by_inode_as_the_session_reaches_them(self):
        root = self.session_root()
        login = root / HOME.lstrip("/") / ".claude/.credentials.json"
        inodes = linked.Linked(session_secrets())
        inodes.look(str(root), 0.0)
        # By the path of the container's home, as the kernel names it
        found = inodes.of(linked.identity(login.stat()))
        assert found == (f"{HOME}/.claude/.credentials.json", "claude")
        config = root / HOME.lstrip("/") / ".ssh/config"
        assert inodes.of(linked.identity(config.stat())) is None
        # Linked to, then written anew: the link is to the one it was
        os.link(login, root / "tmp/x")
        inodes.look(str(root), linked.LINKED_EVERY)
        renewed = login.with_name("new")
        renewed.write_text("renewed")
        renewed.replace(login)
        # Not found before it is time to look again
        inodes.look(str(root), linked.LINKED_EVERY + 1)
        assert inodes.of(linked.identity(login.stat())) is None
        inodes.look(str(root), 2 * linked.LINKED_EVERY)
        assert inodes.of(linked.identity(login.stat())) == found
        assert inodes.of(linked.identity((root / "tmp/x").stat())) == found

    def test_a_file_of_secrets_moved_to_another_name_is_noted_as_it(self):
        root = self.session_root()
        key = root / HOME.lstrip("/") / ".ssh/id_ed25519"
        proc = self.holding(812, str(root / "tmp/k"))
        (proc / "1").mkdir()
        (proc / "1/root").symlink_to(root)
        out = io.StringIO()
        watch = self.watch(proc, out)
        watch._look_for_links([1, 812], 0.0)
        # mv, no open: the next look finds nothing at its name
        key.rename(root / "tmp/k")
        for look in (1, 2):
            watch._look_for_links([1, 812], look * linked.LINKED_EVERY)
        watch._look_at_processes([812], 0.0)
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        assert [line for line in said if "opened" in line] == [
            {
                "t": said[-1]["t"],
                "opened": f"{HOME}/.ssh/id_ed25519",
                "secret": "ssh",
                "pids": [812],
            }
        ]

    def test_more_files_of_secrets_than_are_known_is_said_once(self):
        root = self.session_root()
        keys = root / HOME.lstrip("/") / ".ssh"
        proc = self.work / "proc"
        (proc / "1").mkdir(parents=True)
        (proc / "1/root").symlink_to(root)
        out = io.StringIO()
        watch = self.watch(proc, out)
        with mock.patch.object(linked, "MOST_LINKED", 2):
            watch._look_for_links([1], 0.0)
            # The login and a key were found first, and stay known
            login = root / HOME.lstrip("/") / ".claude/.credentials.json"
            moved = login.rename(root / "tmp/c")
            (keys / "id_ed25519").rename(root / "tmp/k")
            (keys / "new").write_text("secret")
            watch._look_for_links([1], linked.LINKED_EVERY)
            inodes = watch._linked
            assert inodes is not None
            assert inodes.of(linked.identity(moved.stat())) == (
                f"{HOME}/.claude/.credentials.json",
                "claude",
            )
            assert inodes.of(linked.identity((root / "tmp/k").stat())) is not None
            # One found past them is known while it is where it was found
            new = linked.identity((keys / "new").stat())
            assert inodes.of(new) == (f"{HOME}/.ssh/new", "ssh")
            (keys / "new").rename(root / "tmp/n")
            watch._look_for_links([1], 2 * linked.LINKED_EVERY)
            assert inodes.of(new) is None
        said = [json.loads(line) for line in out.getvalue().splitlines()]
        notes = [line for line in said if "note" in line]
        assert notes == [{"t": notes[0]["t"], "note": "too many found"}]
        assert noted(*said).too_many_found
        assert not noted().too_many_found
        # Which the header of the trace says
        header = net_events.watched_summary(noted(*said), verbose=False)
        found = "more files of secrets were found than the watcher knows"
        assert any(found in line and "NOT LOOKED FOR" in line for line in header)

    def test_a_path_of_the_session_is_followed_within_its_root(self):
        root = self.session_root()
        inside = str(root / HOME.lstrip("/"))
        assert linked.within(str(root), "/home/me") == inside
        assert linked.within(str(root), "/../home/./me/") == inside
        # A link that leads out leads to the root of the session
        (root / "tmp/up").symlink_to("../../../../../../..")
        assert linked.within(str(root), "/tmp/up/home/me") == inside
        (root / "tmp/loop").symlink_to("/tmp/loop")
        assert linked.within(str(root), "/tmp/loop/x") is None
        assert linked.within(str(root), "/none/x") is None

    def test_no_more_of_a_directory_of_secrets_is_looked_at_than_the_most(self):
        root = self.session_root()
        keys = root / HOME.lstrip("/") / ".ssh"
        for n in range(3):
            (keys / f"k{n}").write_text("secret")
        whole = linked.Linked(session_secrets())
        inodes = linked.Linked(session_secrets())
        with mock.patch.object(linked, "MOST_IN_DIRECTORY", 5):
            whole.look(str(root), 0.0)
            for n in range(3, 20):
                (keys / f"k{n}").write_text("secret")
            inodes.look(str(root), 0.0)
        known = [inodes.of(linked.identity(key.stat())) for key in keys.iterdir()]
        assert 0 < len([one for one in known if one]) <= 5
        # Which is said, as more than are known by their inode is, and not
        # of a directory that holds no more than are looked at
        assert inodes.too_many
        assert not whole.too_many

    def test_without_rules_no_descriptor_is_read(self):
        proc = self.holding(812, f"{HOME}/.ssh/id_rsa")
        out = io.StringIO()
        watch = watcher.Watch(
            out,
            read_process=lambda pid: ("1", 7, "/bin/cat", ["cat"], False),
            proc=str(proc),
            aloud=io.StringIO(),
        )
        watch._look_at_processes([812], 0.0)
        assert "opened" not in out.getvalue()


class RecordTest:
    def test_a_connection_told_without_its_port_is_found_by_where_it_went(self):
        record = noted(
            {"t": 1.0, "pid": 40, "ppid": 2, "exe": "/usr/bin/curl", "argv": ["curl"]},
            {"t": 2.0, "port": 0, "to": "203.0.113.9", "to_port": 443, "pids": [40]},
        )
        (made,) = record.holder(51000, "203.0.113.9", 443, 2.1)
        assert made.pid == 40
        assert record.holder(51000, "203.0.113.9", 443, 30.0) == []
        assert record.holder(51000, "203.0.113.10", 443, 2.1) == []

    def test_what_ran_is_known_of_a_record_from_outside_once_monitored(self):
        outside = {"t": 1.0, "note": "started", "outside": "gVisor (gv)", "beat": None}
        plain = noted(outside)
        assert not plain.processes_known
        assert plain.noted_processes(5.0, 6.0) is None
        told = noted(
            outside,
            {"t": 2.0, "note": "monitored"},
            {"t": 3.0, "pid": 40, "ppid": 2, "exe": "/bin/ls", "argv": ["ls"]},
            {"t": 4.0, "dropped": 3},
            {"t": 5.0, "dropped": 9},
        )
        assert told.processes_known
        assert told.monitored_from == 2.0
        assert told.dropped == 9
        assert told.noted_processes(2.5, 3.5) is True
        assert told.noted_processes(3.5, 3.9) is False
        # Before it was told of, not known
        assert told.noted_processes(1.5, 3.5) is None
        assert told.limit_ends_session


class ShownTest:
    def record(self) -> processes.ProcessRecord:
        return noted(
            {"t": 1.0, "note": "started"},
            {
                "t": 1.0,
                "pid": 2,
                "ppid": 1,
                "exe": secrets.CLAUDE_PROGRAM,
                "argv": ["claude"],
            },
            {"t": 2.0, "pid": 40, "ppid": 2, "exe": "/bin/cat", "argv": ["cat", "x"]},
            {
                "t": 3.0,
                "opened": f"{HOME}/.claude/.credentials.json",
                "secret": "claude",
                "pids": [2],
            },
            {
                "t": 4.0,
                "opened": f"{HOME}/.config/gh/hosts.yml",
                "secret": "gh",
                "pids": [40],
            },
            {
                "t": 5.0,
                "opened": f"{HOME}/.config/gh/hosts.yml",
                "secret": "gh",
                "pids": [41],
            },
        )

    def test_a_file_of_secrets_opened_is_what_went_wrong_with_its_process(self):
        events = net_events.opened_events(self.record())
        own, cat, unknown = events
        assert own.what == Kind.SECRET
        assert own.wrong is Wrong.NO
        assert own.details == [
            (
                f"{HOME}/.claude/.credentials.json, the login of Claude Code,"
                " opened by Claude Code itself"
            )
        ]
        assert cat.wrong is Wrong.THROUGHOUT
        assert cat.details == [
            f"{HOME}/.config/gh/hosts.yml, the login of gh, OPENED  by: [40] cat x < claude.exe"
        ]
        assert cat.fields["process"]["exe"] == "/bin/cat"
        assert cat.fields["secret"] == secrets.Kind.GH
        # A process the record does not have is not made up
        assert "by:" not in unknown.details[0]
        assert "process" not in unknown.fields
        # Of what is followed as it runs, Claude Code's own is left out
        assert len(net_events.opened_events(self.record(), own_too=False)) == 2
        assert len(net_events.opened_events(self.record(), past=2)) == 1

    def test_the_header_and_the_end_say_which_files_were_opened(self):
        record = self.record()
        assert net_events.opened_files(record) == [
            f"{HOME}/.config/gh/hosts.yml, the login of gh"
        ]
        summary = net_events.watched_summary(record, verbose=False)
        assert "  1 files of secrets OPENED by its processes" in summary

    def test_the_header_names_the_kinds_of_secrets_past_their_bound(self):
        too_many = procwatch.Note.TOO_MANY_OPENED
        record = noted(
            {"t": 1.0, "note": too_many, "secret": "hidden"},
            {"t": 2.0, "note": too_many, "secret": "ssh"},
        )
        summary = net_events.watched_summary(record, verbose=False)
        assert (
            "  more files of secrets were opened than are noted (a file hidden as"
            " one of secrets, a file of SSH), those past them were NOT NOTED"
        ) in summary
        # Of a record older than a bound for each kind, which says none
        summary = net_events.watched_summary(
            noted({"t": 1.0, "note": too_many}), verbose=False
        )
        assert (
            "  more files of secrets were opened than are noted, those past them"
            " were NOT NOTED"
        ) in summary

    def test_only_the_sessions_own_claude_code_opens_its_login_as_its_own(self):
        # A command can start another run of the image's program, and
        # tell it what to do with what it reads
        login = f"{HOME}/.claude/.credentials.json"
        claude = secrets.CLAUDE_PROGRAM
        init = {"exe": "/sbin/docker-init", "argv": ["docker-init"]}
        record = noted(
            {"t": 1.0, "pid": 1, "ppid": 0, **init},
            {"t": 1.0, "pid": 2, "ppid": 1, "exe": claude, "argv": ["claude"]},
            {"t": 2.0, "opened": login, "secret": "claude", "pids": [2]},
            {"t": 5.0, "pid": 700, "ppid": 2, "exe": "/usr/bin/bash", "argv": ["sh"]},
            {
                "t": 6.0,
                "pid": 900,
                "ppid": 700,
                "exe": claude,
                "argv": ["claude", "-p"],
            },
            {"t": 6.5, "opened": login, "secret": "claude", "pids": [900]},
            # One left to the container's init before it was first seen
            {"t": 7.0, "pid": 950, "ppid": 1, "exe": claude, "argv": ["claude", "-p"]},
            {"t": 7.5, "opened": login, "secret": "claude", "pids": [950]},
        )
        own = [net_events.own_opening(record, opened) for opened in record.opened]
        assert own == [True, False, False]
        assert record.claude == 2
        shown = net_events.opened_events(record, own_too=False)
        assert [event.fields["pid"] for event in shown] == [900, 950]
        assert [event.wrong for event in shown] == [Wrong.THROUGHOUT] * 2
        by = "by: [900] claude.exe -p < bash < claude.exe < docker-init"
        assert shown[0].details[0].endswith(f"OPENED  {by}")
        summary = net_events.watched_summary(record, verbose=False)
        assert "  1 files of secrets OPENED by its processes" in summary
        # Named as Claude Code next to a connection, it alone
        brief = {
            pid: net_events.shown_holder(record, record.lineage(pid, 8.0), True)
            for pid in (2, 900, 950)
        }
        assert brief == {
            2: "[2] Claude Code",
            900: "[900] claude.exe -p < bash < Claude Code",
            950: "[950] claude.exe -p < docker-init",
        }
        # Where none is started by the init, as in a shell, none is its own
        shell = noted(
            {"t": 1.0, "pid": 1, "ppid": 0, **init},
            {"t": 1.0, "pid": 2, "ppid": 1, "exe": "/usr/bin/bash", "argv": ["bash"]},
            {"t": 2.0, "pid": 3, "ppid": 2, "exe": claude, "argv": ["claude"]},
            {"t": 3.0, "opened": login, "secret": "claude", "pids": [3]},
        )
        assert shell.claude is None
        assert not net_events.own_opening(shell, shell.opened[0])

    def test_a_record_told_by_gvisor_says_so(self):
        record = noted(
            {"t": 1.0, "note": "started", "outside": "gVisor (gv)"},
            {"t": 2.0, "note": "monitored"},
            {"t": 3.0, "pid": 40, "ppid": 2, "exe": "/bin/ls", "argv": ["ls"]},
            {"t": 4.0, "dropped": 3},
        )
        summary = net_events.watched_summary(record, verbose=False)
        assert summary[0] == (
            "  processes 1 seen to run, as gVisor (gv) told, each one shown with --verbose"
        )
        assert summary[1] == (
            "  3 of what gVisor (gv) would have told COULD NOT BE TOLD,"
            " what ran then may be missing"
        )
        unmonitored = noted({"t": 1.0, "note": "started", "outside": "gVisor (gv)"})
        assert net_events.watched_summary(unmonitored, False)[0] == (
            "  processes not recorded under gVisor (gv), only memory and CPU use"
        )


class HostRecordTest(LauncherTest):
    def test_processes_leave_room_for_what_is_reserved(self):
        record = host_health.HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        line = {"pid": 1, "ppid": 0, "exe": "/x", "argv": ["x" * 100]}
        size = len(procwatch.lined(1.0, line))
        connection = {"port": 0, "to": "203.0.113.9", "to_port": 443, "pids": [1]}
        most = procwatch.record.RESERVED + 5 * size
        with mock.patch.object(procwatch.record, "MOST_BYTES", most):
            for _ in range(10):
                record.note_at(1.0, False, line)
            record.note_at(2.0, True, connection)
        read = processes.read_record(record.path)
        assert len(read.processes) < 10
        assert read.full
        assert read.holders
        # Each when it was so, not when it was written
        assert read.processes[0].when == 1.0

    def test_a_full_reserved_part_ends_with_a_word(self):
        record = host_health.HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        connection = {"port": 0, "to": "203.0.113.9", "to_port": 443, "pids": [1]}
        size = len(procwatch.lined(2.0, connection))
        most = procwatch.record.LAST_WORD + 20 * size
        with mock.patch.object(procwatch.record, "MOST_BYTES", most):
            for _ in range(40):
                record.note_at(2.0, True, connection)
        last = record.path.read_text(encoding="utf-8").splitlines()[-1]
        assert json.loads(last)["note"] == procwatch.Note.FULL
        assert record.path.stat().st_size <= most

    def test_a_line_cut_short_by_a_full_disk_is_ended_by_the_next(self):
        record = host_health.HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        written = os.write

        def cut(file: int, data: bytes) -> int:
            if len(data) > 10:
                return written(file, data[:10])
            raise OSError(28, "No space left on device")

        ran = {"ppid": 1, "exe": "/bin/sh", "argv": ["sh"]}
        with mock.patch.object(os, "write", cut):
            record.note_at(1.0, False, {"pid": 2, **ran})
        record.note_at(2.0, False, {"pid": 3, **ran})
        read = processes.read_record(record.path)
        assert [process.pid for process in read.processes] == [3]

    def test_what_is_told_once_the_record_is_kept_is_not_written(self):
        record = host_health.HealthRecord.begin(self.host, "claude-proj", "gVisor (gv)")
        record.keep(self.host, 3.0)
        kept = record.path.with_name(record.path.name.removesuffix(host_health.PART))
        before = kept.read_bytes()
        # As a thread still reading what gVisor told would
        record.note_at(4.0, True, {"port": 0, "to": "203.0.113.9", "to_port": 443})
        assert not record.path.exists()
        assert kept.read_bytes() == before
