#!/usr/bin/env python3
"""The login of the host and of the sandboxed sessions is one: what either
side writes of it is carried to the other."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest.mock
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock import files, settings
from claude_airlock.sandbox import login

LOGIN = ".credentials.json"
ITEM = "Claude Code-credentials"

# The security of macOS, for the one item of a login: the Keychain it is
# given last is a file it keeps the items in and writes anew with each
# change, as the real one is. Prints what is more than a line of text as
# hex digits, ends with 44 for an item that is not there, with 36 for all
# when FAKE_LOCKED is set, and takes no login while FAKE_FULL is. Each
# call is a line of FAKE_SECURITY_LOG.
FAKE_SECURITY = f"""#!{sys.executable}
import json, os, shlex, sys, time
args = sys.argv[1:]
if args == ["-i"]:
    args = shlex.split(sys.stdin.read())
with open(os.environ["FAKE_SECURITY_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:2] + args[:1]) + "\\n")
if "FAKE_LOCKED" in os.environ:
    sys.exit(36)
keychain = args[-1]
with open(keychain) as kept:
    items = json.loads(kept.read() or "{{}}")
def option(name):
    return args[args.index(name) + 1]
def write():
    with open(keychain + ".new", "w") as kept:
        kept.write(json.dumps(items))
    os.replace(keychain + ".new", keychain)
key = option("-a") + " " + option("-s")
if args[0] == "add-generic-password":
    if "FAKE_FULL" in os.environ:
        sys.exit(1)
    items[key] = [option("-X"), time.strftime("%Y%m%d%H%M%S", time.gmtime())]
    write()
    sys.exit(0)
if key not in items:
    sys.exit(44)
if args[0] == "delete-generic-password":
    del items[key]
    write()
elif "-w" in args:
    held = bytes.fromhex(items[key][0])
    line = held.isascii() and held.decode().isprintable()
    print(held.decode() if line else held.hex())
else:
    print('    "mdat"<timedate>=0x00  "' + items[key][1] + 'Z\\\\000"')
"""


def logged_in(token: str) -> dict:
    """A login to the account as Claude Code keeps it, told from another
    by its token."""
    return {"accessToken": f"at-{token}", "refreshToken": f"rt-{token}", "expiresAt": 1}


def with_login(token: str, **own: object) -> str:
    """Claude Code's store of credentials with that login and what else
    it holds, as one line."""
    held = {"claudeAiOauth": logged_in(token), **own}
    return json.dumps(held, separators=(",", ":"))


def login_length(content: str) -> int:
    """How long the login of a store is, as the launcher measures it."""
    return len(login.Login(content.encode()).account or b"")


# What the host's store holds besides the login, under the names Claude
# Code gives it and one a later version could
OF_HOST = {
    "mcpOAuth": {"github": {"accessToken": "the host's"}},
    "mcpOAuthClientConfig": {"github": {"clientSecret": "the host's"}},
    "pluginSecrets": {"deploy@market": {"api_key": "the host's"}},
    "trustedDeviceToken": "the host's",
    "laterKey": "the host's",
}
OF_SESSION = {key: "a session's" for key in OF_HOST}

# A login as a session leaves one: only what reads as a login is carried
# from the sandbox to the host
RENEWED = with_login("renewed")
# One a session made far longer than a login is, see MOST_LOGIN
TOO_LONG = with_login("x" * 800)


def renewed(login: Path) -> str:
    """The command that renews a login as Claude Code does: written next
    to it, then renamed over it."""
    return f"printf %s '{RENEWED}' > '{login}.tmp' && mv '{login}.tmp' '{login}'"


class LoginSessionTest(LauncherTest):
    """With the launcher run as a command, a session played by a shell."""

    @pytest.fixture(autouse=True)
    def logins(self, sandbox: None) -> None:
        self.ours = self.home / ".claude" / LOGIN
        self.theirs = self.base / LOGIN

    def test_a_session_starts_with_the_hosts_login(self):
        self.ours.write_text(with_login("host"))
        result = self.launch(session=f"cat '{self.theirs}' > '{self.work}/seen'")
        assert result.status == 0, result.stderr
        assert (self.work / "seen").read_text() == with_login("host")
        assert self.theirs.stat().st_mode & 511 == 384
        # Carried, not mounted: a mount of the one file would not follow
        # the host's next renewal, which replaces the file
        assert not [flag for flag in result.flags if LOGIN in flag]

    def test_what_a_session_logs_in_with_is_the_hosts_while_it_runs(self):
        self.ours.write_text(with_login("before"))
        renew = renewed(self.theirs)
        seen = f"sleep 1; cat '{self.ours}' > '{self.work}/seen'"
        self.launch(session=f"{renew}; {seen}")
        assert (self.work / "seen").read_text() == RENEWED
        assert self.ours.stat().st_mode & 511 == 384

    def test_what_the_host_renews_reaches_a_running_session(self):
        self.ours.write_text(with_login("before"))
        renew = renewed(self.ours)
        seen = f"sleep 1; cat '{self.theirs}' > '{self.work}/seen'"
        self.launch(session=f"{renew}; {seen}")
        assert (self.work / "seen").read_text() == RENEWED

    def test_what_a_session_writes_as_it_ends_is_not_lost(self):
        self.ours.write_text(with_login("before"))
        self.launch(session=f"printf %s '{RENEWED}' > '{self.theirs}'")
        assert self.ours.read_text() == RENEWED

    def test_what_a_session_leaves_that_is_no_login_is_not_the_hosts(self):
        self.ours.write_text(with_login("before"))
        self.launch(session=f"printf %s 'not a login' > '{self.theirs}'")
        assert self.ours.read_text() == with_login("before")
        # The host's is put back, the next session starts logged in
        assert self.theirs.read_text() == with_login("before")

    def test_a_login_far_longer_than_one_is_not_the_hosts_and_said(self):
        # Its length is the session's to choose, and on macOS a store long
        # enough is given to security among its arguments, for any process
        # of the host to read
        self.ours.write_text(with_login("before"))
        result = self.launch(session=f"printf %s '{TOO_LONG}' > '{self.theirs}'")
        assert self.ours.read_text() == with_login("before")
        assert self.theirs.read_text() == with_login("before")
        said = f"a login of {login_length(TOO_LONG)} bytes a session left"
        assert said in result.stderr
        assert "NOT carried to the host" in result.stderr

    def test_a_logout_in_a_session_is_the_hosts_too(self):
        self.ours.write_text(with_login("login"))
        self.launch(session=f"rm '{self.theirs}'")
        assert not self.ours.exists()

    def test_a_logout_in_a_session_leaves_the_host_the_rest_of_its_store(self):
        self.ours.write_text(with_login("login", **OF_HOST))
        self.launch(session=f"rm '{self.theirs}'")
        assert json.loads(self.ours.read_text()) == OF_HOST

    def test_a_login_kept_in_the_sandbox_alone_is_carried_to_the_host(self):
        self.launch(session=f"printf %s '{RENEWED}' > '{self.theirs}'")
        assert self.ours.read_text() == RENEWED
        self.launch(session="true")
        assert self.theirs.read_text() == RENEWED


class LoginPairTest(LauncherTest):
    """Called directly, for what happens between two sessions."""

    @pytest.fixture(autouse=True)
    def login_pair(self, sandbox: None) -> None:
        self.host = settings.detect_host({"HOME": str(self.home)})
        self.ours = self.home / ".claude" / LOGIN
        self.theirs = self.base / LOGIN
        self.base.mkdir(parents=True)
        self.pair = login.LoginPair(self.host)

    def settled(self, ours: str | None, theirs: str | None) -> None:
        self.pair.settle()
        for file, content in ((self.ours, ours), (self.theirs, theirs)):
            assert (file.read_text() if file.exists() else None) == content

    def test_the_side_that_changed_is_the_one_kept(self):
        self.ours.write_text(with_login("one"))
        self.settled(with_login("one"), with_login("one"))
        # Whichever was written last: the host's is older here and newer below
        self.theirs.write_text(RENEWED)
        os.utime(self.ours, (2**31, 2**31))
        self.settled(RENEWED, RENEWED)
        self.ours.write_text(with_login("three"))
        os.utime(self.theirs, (2**31, 2**31))
        self.settled(with_login("three"), with_login("three"))

    def test_a_login_is_in_no_other_name_of_what_sessions_write(self):
        # A session could put something else by it, before the login has
        # its own. Nor in sight of the dashboard, see Seen of state.py
        self.ours.write_text(with_login("one"))
        made: list[str] = []
        real = tempfile.mkstemp

        def mkstemp(*args, **kwargs):
            descriptor, partial = real(*args, **kwargs)
            made.append(partial)
            return descriptor, partial

        with unittest.mock.patch.object(tempfile, "mkstemp", mkstemp):
            self.settled(with_login("one"), with_login("one"))
        partials = [path for path in made if LOGIN in os.path.basename(path)]
        assert [os.path.dirname(path) for path in partials] == [
            self.host.state.unnamed_dir
        ]
        assert any(
            os.path.commonpath([path, self.host.state.unnamed_dir]) == path
            for path in self.host.state.covered()
        )

    def test_two_launchers_that_look_at_once_keep_the_renewed_login(self):
        # The second launcher read both stores, the first looks before
        # it reads what was noted. Each in its turn: the host's renewed
        # login is carried, never the old one written over it.
        self.ours.write_text(with_login("old"))
        first, second = login.LoginPair(self.host), login.LoginPair(self.host)
        first.settle()
        second.settle()
        self.ours.write_text(RENEWED)
        noted = login._last_shared
        looked = threading.Thread(target=first.settle)
        waited: list[bool] = []

        def interleaved(host: settings.Host) -> str | None:
            if not looked.is_alive() and not waited:
                looked.start()
                looked.join(0.5)
                waited.append(looked.is_alive())
            return noted(host)

        with unittest.mock.patch.object(login, "_last_shared", interleaved):
            second.settle()
            looked.join(10)
        assert self.ours.read_text() == RENEWED
        assert self.theirs.read_text() == RENEWED
        assert waited == [True]
        renewed = login.LoginFile(str(self.ours)).read().noted
        assert login._last_shared(self.host) == renewed
        # Noted by what the file says, whichever launcher noted it: one
        # that had noted the old login notes it again once it is changed
        Path(self.host.state.login_synced_file).write_text("another\n")
        second.settle()
        assert login._last_shared(self.host) == renewed

    def test_a_logout_on_the_host_between_two_sessions_is_not_undone(self):
        self.ours.write_text(with_login("one"))
        self.settled(with_login("one"), with_login("one"))
        self.ours.unlink()
        login.LoginPair(self.host).settle()
        assert not self.theirs.exists()
        assert not self.ours.exists()

    def test_when_both_changed_the_one_written_last_is_kept(self):
        self.ours.write_text(with_login("one"))
        self.settled(with_login("one"), with_login("one"))
        self.ours.write_text(with_login("host"))
        self.theirs.write_text(RENEWED)
        os.utime(self.ours, (1, 1))
        self.settled(RENEWED, RENEWED)

    def test_only_what_reads_as_a_login_is_carried_to_the_host(
        self, subtests: pytest.Subtests
    ):
        self.ours.write_text(with_login("host"))
        self.settled(with_login("host"), with_login("host"))
        account = logged_in("renewed")
        unfit = (
            "not json",
            "[1, 2]",
            "",
            '{"claudeAiOauth": "text"}',
            '{"claudeAiOauth": {"accessToken": ""}}',
            json.dumps({"claudeAiOauth": {**account, "refreshToken": 7}}),
            "[" * 100_000,
            TOO_LONG,
        )
        for content in unfit:
            with subtests.test(content=content[:40]):
                self.theirs.write_text(content)
                # Whichever was written last
                os.utime(self.ours, (1, 1))
                self.settled(with_login("host"), with_login("host"))
        # The rest of the base's store stays in the base
        fit = json.dumps({"claudeAiOauth": account, "other": {}})
        self.theirs.write_text(fit)
        self.settled(RENEWED, fit)

    def test_a_login_far_longer_than_one_is_not_carried_to_the_host(self):
        # As long as a login could be, and longer
        fits = with_login("x" * 600)
        assert login_length(fits) <= login.MOST_LOGIN < login_length(TOO_LONG)
        self.ours.write_text(with_login("host"))
        self.settled(with_login("host"), with_login("host"))
        self.theirs.write_text(TOO_LONG)
        self.settled(with_login("host"), with_login("host"))
        assert self.pair.refused == login_length(TOO_LONG)
        self.theirs.write_text(fits)
        self.settled(fits, fits)
        # The host's own is the host's, whatever its length
        self.ours.write_text(TOO_LONG)
        self.settled(TOO_LONG, TOO_LONG)
        assert self.pair.refused == login_length(TOO_LONG)

    def test_only_the_login_is_carried_between_the_host_and_the_sandbox(self):
        def held(file: Path) -> dict:
            return json.loads(file.read_text())

        self.ours.write_text(with_login("host", **OF_HOST))
        self.pair.settle()
        # The session is logged in, and has nothing else of the host's
        assert held(self.theirs) == {"claudeAiOauth": logged_in("host")}
        assert "the host's" not in self.theirs.read_text()
        # What a session renews is the host's, what else it writes is not,
        # whatever it is called, and the host keeps its own
        self.theirs.write_text(with_login("renewed", **OF_SESSION))
        os.utime(self.ours, (1, 1))
        self.pair.settle()
        assert held(self.ours) == {"claudeAiOauth": logged_in("renewed"), **OF_HOST}
        assert held(self.theirs) == {
            "claudeAiOauth": logged_in("renewed"),
            **OF_SESSION,
        }
        # One that only writes the rest changes nothing on the host
        before = self.ours.stat().st_mtime_ns
        self.theirs.write_text(with_login("renewed", mcpOAuth={}))
        self.pair.settle()
        assert self.ours.stat().st_mtime_ns == before
        # A logout on the host leaves a session the rest of its own, and
        # the host its own
        self.theirs.write_text(with_login("renewed", **OF_SESSION))
        self.pair.settle()
        self.ours.write_text(json.dumps(OF_HOST))
        login.LoginPair(self.host).settle()
        assert held(self.theirs) == OF_SESSION
        assert held(self.ours) == OF_HOST
        # And a login on the host is the session's, nothing else of it
        self.ours.write_text(with_login("again", **OF_HOST))
        self.pair.settle()
        assert held(self.theirs) == {"claudeAiOauth": logged_in("again"), **OF_SESSION}
        # A logout in a session leaves the host the rest of its own
        self.theirs.unlink()
        self.pair.settle()
        assert held(self.ours) == OF_HOST

    def test_what_the_sandbox_holds_of_the_hosts_store_is_dropped_from_it(self):
        # As launchers left it that carried all of the store but the logins
        # to the MCP servers: what is the host's to the letter, a key or an
        # entry of one, came from the host. The host has added a plugin
        # since, a session logged into a server of its own.
        plugins = {"deploy@market": {"api_key": "the host's"}, "added": {"k": "s"}}
        of_host = {**OF_HOST, "pluginSecrets": plugins}
        self.ours.write_text(with_login("host", **of_host))
        of_session = {"jira": {"accessToken": "a session's"}}
        given = {**OF_HOST, "mcpOAuth": of_session}
        self.theirs.write_text(with_login("host", **given))
        self.pair.settle()
        kept = {"claudeAiOauth": logged_in("host"), "mcpOAuth": of_session}
        assert json.loads(self.theirs.read_text()) == kept
        assert "the host's" not in self.theirs.read_text()
        assert self.ours.read_text() == with_login("host", **of_host)
        # Once a launch: a launcher of before that still runs carries it
        # all again, and a later launch drops it again
        self.theirs.write_text(with_login("host", **given))
        self.pair.settle()
        assert self.theirs.read_text() == with_login("host", **given)
        login.LoginPair(self.host).settle()
        assert json.loads(self.theirs.read_text()) == kept
        # Until a launch finds nothing of the host's: from then on, what a
        # session writes is its own, the same as the host's or not
        login.LoginPair(self.host).settle()
        self.theirs.write_text(with_login("host", **given))
        login.LoginPair(self.host).settle()
        assert self.theirs.read_text() == with_login("host", **given)

    def test_a_hosts_store_that_is_no_json_object_is_left_alone(
        self, subtests: pytest.Subtests
    ):
        # Claude Code could not read it either, and there is no login in it
        # to tell from the rest: carried whole, all else in it would be
        self.ours.write_text(with_login("host"))
        self.settled(with_login("host"), with_login("host"))
        cut_off = with_login("host", **OF_HOST)[:-1]
        for content in ("not json", "[1, 2]", "", cut_off, "[" * 100_000):
            with subtests.test(content=content[:40]):
                self.ours.write_text(content)
                self.settled(content, with_login("host"))
                # Nor is the base's carried over it
                self.theirs.write_text(RENEWED)
                self.settled(content, RENEWED)
                self.theirs.write_text(with_login("host"))

    def test_a_login_is_read_again_only_once_its_file_changed(self):
        self.ours.write_text(RENEWED)
        self.settled(RENEWED, RENEWED)
        reads = unittest.mock.Mock(wraps=login.open_plain)
        # Long enough after both were written for what was read to stand
        later = time.time_ns() + 2 * files.STAMP_SETTLES_NS
        with (
            unittest.mock.patch.object(login, "open_plain", reads),
            unittest.mock.patch.object(login.time, "time_ns", return_value=later),
        ):
            self.pair.settle()
            assert reads.call_count == 2
            self.pair.settle()
            assert reads.call_count == 2
            # Written again in place as long as it was, and given back when
            # it was written: what the system sets of it tells it apart
            written = self.ours.stat()
            renewed = RENEWED.replace("renewed", "again!!")
            self.ours.write_text(renewed)
            os.utime(self.ours, ns=(written.st_atime_ns, written.st_mtime_ns))
            assert self.ours.stat().st_ino == written.st_ino
            self.settled(renewed, renewed)
            # And one put in its place
            replaced = self.work / "replaced"
            replaced.write_text(RENEWED)
            replaced.replace(self.theirs)
            self.settled(RENEWED, RENEWED)

    def test_a_login_written_again_with_its_old_stamp_is_not_written_over(self):
        # Renewed in place as long as it was, and given back when it was
        # written, as an inode reused by a rename can leave it: what the
        # system sets of it tells it from the one read, and the other
        # side's login does not go over it
        self.ours.write_text(RENEWED)
        store = login.LoginFile(str(self.ours))
        read = store.read()
        written = self.ours.stat()
        renewed = RENEWED.replace("renewed", "again!!")
        self.ours.write_text(renewed)
        os.utime(self.ours, ns=(written.st_atime_ns, written.st_mtime_ns))
        assert self.ours.stat().st_ino == written.st_ino
        assert not store.unchanged(read)
        other = login.Login(with_login("other").encode())
        assert not login.Held(store, read).take(other)
        assert self.ours.read_text() == renewed

    def test_a_login_read_as_it_was_written_is_read_again(self):
        # Within the time a file system keeps such times by, a file written
        # again can have all of its stamp the same: it is read at every look
        self.ours.write_text(RENEWED)
        reads = unittest.mock.Mock(wraps=login.open_plain)
        with unittest.mock.patch.object(login, "open_plain", reads):
            self.settled(RENEWED, RENEWED)
            self.pair.settle()
        # Both at each look, but for the sandbox's at the first, when it
        # was not there to be opened
        assert reads.call_count == 3

    def test_what_is_no_login_in_the_sandbox_alone_is_dropped(self):
        self.theirs.write_text("not a login")
        self.pair.settle()
        assert not self.ours.exists()
        assert not self.theirs.exists()

    def test_what_is_noted_is_not_the_login(self):
        self.ours.write_text(with_login("secret"))
        self.settled(with_login("secret"), with_login("secret"))
        noted = self.state / "login-synced"
        assert "secret" not in noted.read_text()
        assert noted.stat().st_mode & 511 == 384

    def test_a_link_left_in_the_sandbox_is_not_followed(self):
        elsewhere = self.home / "elsewhere"
        elsewhere.write_text("not a login")
        self.theirs.symlink_to(elsewhere)
        self.ours.write_text(with_login("login"))
        self.pair.settle()
        # Neither read as the sandbox's login, nor written through
        assert self.ours.read_text() == with_login("login")
        assert elsewhere.read_text() == "not a login"

    def test_what_is_no_plain_file_in_the_sandbox_is_no_logout(
        self, subtests: pytest.Subtests
    ):
        # Left by a session in the place of its login: carried, it would
        # log the host out. The host's login is put back instead, over all
        # that a rename goes over.
        held = with_login("host", **OF_HOST)
        self.ours.write_text(held)
        self.pair.settle()
        put_back = self.theirs.read_text()
        assert put_back == with_login("host")
        elsewhere = self.home / "elsewhere"
        elsewhere.write_text(put_back)

        def closed() -> None:
            self.theirs.write_text(put_back)
            self.theirs.chmod(0)

        left = {
            "a link": lambda: self.theirs.symlink_to(elsewhere),
            "a pipe": lambda: os.mkfifo(self.theirs),
            "too large": lambda: self.theirs.write_text(" " * (login.MOST_READ + 1)),
            **({"closed": closed} if os.getuid() != 0 else {}),
        }
        for what, leave in left.items():
            with subtests.test(left=what):
                self.theirs.unlink()
                leave()
                os.utime(self.ours, (1, 1))
                self.pair.settle()
                assert self.ours.read_text() == held
                assert not self.theirs.is_symlink()
                assert self.theirs.read_text() == put_back
        # Nothing goes over a directory, and the host keeps its login
        self.theirs.unlink()
        self.theirs.mkdir()
        self.pair.settle_quietly()
        assert self.ours.read_text() == held
        assert self.theirs.is_dir()
        # Nor does a base a session closed say there is no login
        if os.getuid() != 0:
            self.theirs.rmdir()
            self.theirs.write_text(put_back)
            self.base.chmod(0)
            self.cleanup.callback(self.base.chmod, 0o700)
            self.pair.settle_quietly()
            assert self.ours.read_text() == held

    def test_a_look_that_fails_does_not_end_the_session(self):
        self.ours.write_text(with_login("login"))
        self.base.chmod(0o500)
        self.cleanup.callback(self.base.chmod, 0o700)
        self.pair.settle_quietly()
        assert not self.theirs.exists()


class KeychainTest(LauncherTest):
    """On macOS the host's login is in the Keychain, here that of a
    security of our own (see FAKE_SECURITY)."""

    @pytest.fixture(autouse=True)
    def keychain_made(self, sandbox: None) -> None:
        self.keychain = self.home / "Library" / "Keychains" / "login.keychain-db"
        self.keychain.parent.mkdir(parents=True)
        self.keychain.touch()
        self.security = self.work / "bin" / "security"
        self.security.write_text(FAKE_SECURITY)
        self.security.chmod(0o755)
        self.asked = self.work / "security-log"
        self.env = {"USER": "me", "FAKE_SECURITY_LOG": str(self.asked)}
        self.cleanup.enter_context(unittest.mock.patch.dict(os.environ, self.env))
        self.host = settings.detect_host({"HOME": str(self.home)})
        self.ours = self.home / ".claude" / LOGIN
        self.theirs = self.base / LOGIN
        self.base.mkdir(parents=True)
        self.pair = login.LoginPair(self.host)

    def item(self) -> list[str]:
        return ["-a", "me", "-s", ITEM]

    def keep(self, content: str) -> None:
        """Have the Keychain hold a login, as Claude Code writes it."""
        add = ["add-generic-password", "-U", *self.item(), "-X"]
        hexed = content.encode().hex()
        subprocess.run(["security", *add, hexed, str(self.keychain)], check=True)

    def kept(self) -> str | None:
        """What the Keychain holds as the login, as Claude Code reads it."""
        find = ["security", "find-generic-password", *self.item(), "-w"]
        found = subprocess.run(
            [*find, str(self.keychain)], capture_output=True, text=True, check=False
        )
        return found.stdout.rstrip("\n") if found.returncode == 0 else None

    def times_asked(self) -> int:
        return len(self.asked.read_text().splitlines())

    def launch(self, *args, **env):
        return super().launch(*args, **self.env, **env)

    def test_a_session_starts_with_the_login_of_the_keychain(self):
        self.keep(with_login("host"))
        self.launch(session=f"cat '{self.theirs}' > '{self.work}/seen'")
        assert (self.work / "seen").read_text() == with_login("host")
        # The Keychain stays where the host's login is
        assert not self.ours.exists()

    def test_what_a_session_logs_in_with_is_in_the_keychain_while_it_runs(self):
        self.keep(with_login("before"))
        # On several lines, which security would print as hex digits and
        # Claude Code on the host could then not read
        lines = json.dumps({"claudeAiOauth": logged_in("renewed")}, indent=1)
        renew = f"printf '%s\\n' '{lines}' > '{self.theirs}'"
        seen = f"sleep 1; cat '{self.keychain}' > '{self.work}/seen'"
        self.launch(session=f"{renew}; {seen}")
        assert self.kept() == RENEWED
        held = json.loads((self.work / "seen").read_text())[f"me {ITEM}"][0]
        assert bytes.fromhex(held) == RENEWED.encode()
        # What says the same is the same: not carried back over the
        # session's own
        assert "\n" in self.theirs.read_text()
        assert not self.ours.exists()

    def test_what_the_host_renews_in_the_keychain_reaches_a_running_session(self):
        self.keep(with_login("before"))
        hexed = RENEWED.encode().hex()
        add = f"security add-generic-password -U -a me -s '{ITEM}' -X {hexed}"
        seen = f"sleep 1; cat '{self.theirs}' > '{self.work}/seen'"
        self.launch(session=f"{add} '{self.keychain}'; {seen}")
        assert (self.work / "seen").read_text() == RENEWED

    def test_a_login_security_prints_as_hex_digits_is_read_all_the_same(self):
        lines = json.dumps({"claudeAiOauth": logged_in("host")}, indent=1) + "\n"
        self.keep(lines)
        self.pair.settle()
        assert self.theirs.read_text() == lines

    def test_only_the_login_is_carried_to_and_from_the_keychain(self):
        self.keep(with_login("host", **OF_HOST))
        self.pair.settle()
        assert self.theirs.read_text() == with_login("host")
        self.theirs.write_text(with_login("renewed", **OF_SESSION))
        self.pair.settle()
        assert self.kept() == with_login("renewed", **OF_HOST)
        # A logout in a session leaves the host the rest of its store
        self.theirs.unlink()
        self.pair.settle()
        assert self.kept() == json.dumps(OF_HOST, separators=(",", ":"))

    def test_a_logout_in_a_session_is_of_the_keychain_too(self):
        self.keep(with_login("host"))
        self.launch(session=f"rm '{self.theirs}'")
        assert self.kept() is None

    def test_a_logout_on_the_host_is_the_sessions_too(self):
        self.keep(with_login("host"))
        self.pair.settle()
        assert self.theirs.exists()
        delete = ["security", "delete-generic-password", *self.item()]
        subprocess.run([*delete, str(self.keychain)], check=True)
        self.pair.settle()
        assert not self.theirs.exists()

    def test_a_first_login_in_the_sandbox_goes_to_the_keychain(self):
        self.theirs.write_text(with_login("mine"))
        self.pair.settle()
        assert self.kept() == with_login("mine")
        assert not self.ours.exists()

    def test_a_locked_keychain_is_not_a_logout(self):
        self.keep(with_login("host"))
        self.pair.settle()
        with unittest.mock.patch.dict(os.environ, {"FAKE_LOCKED": "1"}):
            # Another item was written, so the Keychain is asked again
            os.utime(self.keychain, (1, 1))
            self.pair.settle_quietly()
            assert self.theirs.read_text() == with_login("host")
            # Nor asked again at once: each time could ask the user
            asked = self.times_asked()
            self.pair.settle_quietly()
            assert self.times_asked() == asked

    def test_a_login_the_keychain_did_not_take_is_not_lost(self):
        self.keep(with_login("old"))
        self.pair.settle()
        self.theirs.write_text(with_login("renewed"))
        with unittest.mock.patch.dict(os.environ, {"FAKE_FULL": "1"}):
            self.pair.settle()
        # Not taken for carried: the old one would then be the host's
        # own change, and replace the session's
        login.LoginPair(self.host).settle()
        assert self.theirs.read_text() == with_login("renewed")
        assert self.kept() == with_login("renewed")

    def test_the_keychain_is_asked_once_for_as_long_as_it_is_the_same(self):
        self.keep(with_login("host"))
        self.pair.settle()
        asked = self.times_asked()
        self.pair.settle()
        self.pair.settle()
        assert self.times_asked() == asked

    def test_a_store_too_long_to_type_is_written_all_the_same(self):
        # Long for what the host keeps of its own, as Claude Code writes it
        of_host = {"mcpOAuth": {"s": {"accessToken": "t" * 4000}}}
        self.keep(with_login("host", **of_host))
        self.pair.settle()
        self.theirs.write_text(RENEWED)
        self.pair.settle()
        assert self.kept() == with_login("renewed", **of_host)

    def test_a_login_far_longer_than_one_is_not_given_to_security(self):
        # Neither typed to it nor, too long to be, among its arguments
        self.keep(with_login("host"))
        self.pair.settle()
        asked = self.asked.read_text()
        self.theirs.write_text(TOO_LONG)
        self.pair.settle()
        assert self.kept() == with_login("host")
        assert self.theirs.read_text() == with_login("host")
        assert "add-generic-password" not in self.asked.read_text()[len(asked) :]

    def test_the_login_is_typed_to_security_where_it_can_be(self):
        # Not among its arguments, which every process of the host reads
        self.theirs.write_text(with_login("mine"))
        self.pair.settle()
        calls = [json.loads(line) for line in self.asked.read_text().splitlines()]
        assert ["-i", "add-generic-password"] in calls

    def test_a_keychain_at_a_path_not_in_ascii_is_written_all_the_same(self):
        # security is typed to in ASCII, such a path is among its arguments
        elsewhere = self.work / "jos\u00e9" / "login.keychain-db"
        elsewhere.parent.mkdir()
        elsewhere.touch()
        kept = login.Keychain(str(elsewhere), "me")
        assert kept.write(b'{"token":"mine"}')
        assert kept.read().content == b'{"token":"mine"}'
        calls = [json.loads(line) for line in self.asked.read_text().splitlines()]
        assert ["-i", "add-generic-password"] not in calls

    def test_a_login_in_the_hosts_file_is_the_hosts_when_the_keychain_has_none(self):
        # Where Claude Code keeps it when the Keychain refused it
        self.ours.write_text(with_login("file"))
        self.pair.settle()
        assert self.theirs.read_text() == with_login("file")
        self.theirs.write_text(with_login("renewed"))
        self.pair.settle()
        assert self.ours.read_text() == with_login("renewed")
        assert self.kept() is None

    def test_when_both_changed_the_one_written_last_is_kept(self):
        self.keep(with_login("host"))
        self.theirs.write_text(with_login("sandbox"))
        os.utime(self.theirs, (1, 1))
        self.pair.settle()
        assert self.theirs.read_text() == with_login("host")

    def test_a_home_without_a_keychain_keeps_its_login_in_the_file(self):
        self.keychain.unlink()
        self.theirs.write_text(with_login("mine"))
        login.LoginPair(self.host).settle()
        assert self.ours.read_text() == with_login("mine")
        assert not self.asked.exists()
