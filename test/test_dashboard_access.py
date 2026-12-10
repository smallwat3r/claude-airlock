"""Who may reach the dashboard (access.py): the names a request may be
made to, the token and the file it is kept in, and what every answer
says about itself."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import threading
from http.cookies import SimpleCookie
from pathlib import Path

import pytest

from claude_airlock.dashboard import (
    access,
)
from claude_airlock.dashboard.access import Access

GIVEN = "A" * 43
PORT = 29480


class AccessTest:
    @pytest.mark.parametrize(
        ("header", "name"),
        [
            ("127.0.0.1:29480", "127.0.0.1"),
            ("LocalHost", "localhost"),
            ("[::1]:29480", "[::1]"),
            ("[::1]", "[::1]"),
            ("evil.example:29480", "evil.example"),
            ("[::1]x", None),
            ("[::1", None),
            ("localhost:http", None),
            ("", None),
            (None, None),
        ],
    )
    def test_the_name_of_a_host_header(self, header: str | None, name: str | None):
        assert access.host_name(header) == name

    @pytest.mark.parametrize(
        "header", ["localhost:29480", "127.0.0.1:29480", "[::1]:29480", "LOCALHOST"]
    )
    def test_a_name_of_the_loopback_is_answered(self, header: str):
        assert Access(GIVEN, PORT).allowed_host(header)

    @pytest.mark.parametrize(
        "header",
        [
            # A name an attacker has resolve to the loopback (DNS rebinding)
            "127.0.0.1.nip.io:29480",
            "localhost.evil.example",
            "evil.example",
            # Docker Desktop's name of the host, which a session reaches
            "host.docker.internal:29480",
            "0.0.0.0:29480",
            "[::ffff:127.0.0.1]:29480",
            None,
        ],
    )
    def test_any_other_name_is_not(self, header: str | None):
        assert not Access(GIVEN, PORT).allowed_host(header)

    def test_the_token_as_a_bearer_or_in_the_cookie_of_its_port(self):
        given = Access(GIVEN, PORT)
        assert given.authorised(f"Bearer {GIVEN}", None)
        assert given.authorised(f"bearer  {GIVEN} ", None)
        assert given.authorised(None, f"other=1; airlock_dashboard_{PORT}={GIVEN}")

    @pytest.mark.parametrize(
        "other",
        [
            "sessionid=abc123",
            'username-127-0-0-1-8888="2|1:0|10:1700000000|23:username|44:abc=|def"',
            'prefs={"theme":"dark","lang":"en"}',
            "cart[items]=3",
            "greeting=hello world",
            "last=Mon, 01 Jan 2026",
            "name=Jos\u00e9",
            "seen",
            "=orphan",
            'title=say "hi"',
            "path=C:\\Users",
            "\x1b[2J=\x00",
        ],
    )
    def test_the_cookie_of_another_application_locks_nobody_out(self, other: str):
        # The browser sends every cookie of the host, whatever its port,
        # the oldest first
        given = Access(GIVEN, PORT)
        ours = f"airlock_dashboard_{PORT}={GIVEN}"
        assert given.authorised(None, f"{other}; {ours}")
        assert given.authorised(None, f"{ours}; {other}")
        assert given.authorised(None, f"{other};{ours};{other}")
        assert not given.authorised(None, other)

    def test_a_cookie_of_its_name_set_by_another_locks_nobody_out(self):
        # One set on a longer path is sent ahead of the dashboard's own
        given = Access(GIVEN, PORT)
        name = f"airlock_dashboard_{PORT}"
        assert given.authorised(None, f"{name}=planted; {name}={GIVEN}")
        assert given.authorised(None, f"{name}; {name}=; {name}={GIVEN}")
        assert not given.authorised(None, f"{name}=planted; x{name}={GIVEN}")
        assert not given.authorised(None, f"{name}=planted; {name}x={GIVEN}")
        assert not given.authorised(None, f"other={name}={GIVEN}")

    @pytest.mark.parametrize(
        ("authorization", "cookie"),
        [
            (None, None),
            ("", ""),
            (f"Basic {GIVEN}", None),
            (f"Bearer {GIVEN[:-1]}", None),
            (f"Bearer {GIVEN}x", None),
            ("Bearer", None),
            # The cookie of a dashboard of another port
            (None, f"airlock_dashboard_{PORT + 1}={GIVEN}"),
            (None, f"airlock_dashboard_{PORT}="),
            (None, 'airlock_dashboard_29480="; broken'),
        ],
    )
    def test_without_the_token_none_gets_in(
        self, authorization: str | None, cookie: str | None
    ):
        assert not Access(GIVEN, PORT).authorised(authorization, cookie)

    def test_the_cookie_is_for_this_site_alone_and_no_script(self):
        set_cookie = Access(GIVEN, PORT).cookie()
        jar: SimpleCookie = SimpleCookie()
        jar.load(set_cookie)
        morsel = jar[f"airlock_dashboard_{PORT}"]
        assert morsel.value == GIVEN
        assert morsel["httponly"]
        assert morsel["samesite"] == "Strict"
        assert morsel["path"] == "/"
        assert morsel["max-age"] == str(access.COOKIE_SECONDS)
        assert "Domain" not in set_cookie

    def test_the_way_in(self):
        assert (
            Access(GIVEN, PORT).entry_url("127.0.0.1")
            == f"http://127.0.0.1:{PORT}/?token={GIVEN}"
        )
        assert Access(GIVEN, PORT).entry_url("::1").startswith(f"http://[::1]:{PORT}/")

    def test_every_answer_keeps_what_it_shows_to_this_page(self):
        policy = access.SECURITY_HEADERS["Content-Security-Policy"]
        directives = dict(
            part.strip().split(" ", 1) for part in policy.split(";") if part.strip()
        )
        assert directives["default-src"] == "'none'"
        assert directives["script-src"] == f"'self' '{access.IMPORT_MAP_HASH}'"
        assert directives["frame-ancestors"] == "'none'"
        assert directives["require-trusted-types-for"] == "'script'"
        assert directives["trusted-types"] == "'none'"
        assert "unsafe" not in policy

    def test_the_one_script_of_the_page_runs_by_its_hash(self):
        page = (Path(access.__file__).parent / "static" / "index.html").read_text()
        scripts = re.findall(r"<script([^>]*)>(.*?)</script>", page, re.DOTALL)
        inline = [(attributes, text) for attributes, text in scripts if text]
        assert [attributes for attributes, _ in inline] == [' type="importmap"']
        digest = hashlib.sha256(inline[0][1].encode()).digest()
        assert access.IMPORT_MAP_HASH == f"sha256-{base64.b64encode(digest).decode()}"


# What is left in the token's directory besides it: the file a launcher
# that makes it holds a lock on
LEFT = ["token", "token.lock"]


class TokenTest:
    def test_made_once_for_the_user_alone(self, tmp_path: Path):
        path = str(tmp_path / "token")
        made = access.made_token(path)
        assert access.TOKEN.fullmatch(made)
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert access.made_token(path) == made
        assert sorted(os.listdir(tmp_path)) == LEFT

    @pytest.mark.parametrize("kept", [None, b"", b"short\n"])
    def test_launchers_that_make_it_at_once_keep_one(
        self, tmp_path: Path, kept: bytes | None
    ):
        # Where there is none, and where what is there holds none
        path = tmp_path / "token"
        if kept is not None:
            path.write_bytes(kept)
        made: list[str] = []
        ready = threading.Barrier(8)

        def make() -> None:
            ready.wait()
            made.append(access.made_token(str(path)))

        threads = [threading.Thread(target=make) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(made) == 8
        assert len(set(made)) == 1
        assert access.read_token(str(path)) == made[0]
        assert sorted(os.listdir(tmp_path)) == LEFT

    @pytest.mark.parametrize(
        "kept",
        [
            b"",
            b"short",
            GIVEN.encode() + b"x",
            GIVEN.encode() + b" " + GIVEN.encode(),
            b"A" * 42 + b"!",
            b"A" * 42 + b"\xff",
            b"\0" * 43,
            b"A" * 100_000,
        ],
    )
    def test_a_file_that_holds_no_token_is_refused_and_made_anew(
        self, tmp_path: Path, kept: bytes
    ):
        # Left empty by a power cut, or emptied by hand: it would keep
        # every dashboard from starting until the user removed it
        path = tmp_path / "token"
        path.write_bytes(kept)
        with pytest.raises(ValueError, match="holds no token"):
            access.read_token(str(path))
        made = access.made_token(str(path))
        assert access.TOKEN.fullmatch(made)
        assert path.read_text() == made + "\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert access.made_token(str(path)) == made
        assert sorted(os.listdir(tmp_path)) == LEFT

    def test_one_made_is_on_the_disk_before_it_has_its_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        path = tmp_path / "token"
        path.write_text("")
        named: list[str] = []
        monkeypatch.setattr(os, "fsync", lambda _file: named.append(path.read_text()))
        made = access.made_token(str(path))
        # Synced once, while the name still led to the file without one
        assert named == [""]
        assert path.read_text() == made + "\n"

    def test_one_that_cannot_be_kept_raises_and_leaves_nothing(self, tmp_path: Path):
        path = tmp_path / "token"
        path.mkdir()
        with pytest.raises(OSError, match="token"):
            access.made_token(str(path))
        assert sorted(os.listdir(tmp_path)) == LEFT

    def test_read_with_its_line_end(self, tmp_path: Path):
        path = tmp_path / "token"
        path.write_text(GIVEN + "\n")
        assert access.read_token(str(path)) == GIVEN
