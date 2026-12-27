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
import time
from http.cookies import SimpleCookie
from pathlib import Path

import pytest

from claude_airlock.dashboard import (
    access,
)
from claude_airlock.dashboard.access import Access

GIVEN = "A" * 43
PORT = 29480
# Where a proxy of the user's serves it for other machines
ELSEWHERE = "https://machine.tailnet.ts.net"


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
        "header",
        [
            "localhost:29480",
            "127.0.0.1:29480",
            "[::1]:29480",
            "LOCALHOST",
            # Names under localhost, which browsers take to the loopback
            "airlock.localhost:29480",
            "Airlock.LocalHost",
            "claude.airlock.localhost",
            "a-1.localhost:80",
        ],
    )
    def test_a_name_of_the_loopback_is_answered(self, header: str):
        assert Access(GIVEN, PORT).allowed_host(header)

    @pytest.mark.parametrize(
        "header",
        [
            # A name an attacker has resolve to the loopback (DNS rebinding)
            "127.0.0.1.nip.io:29480",
            "localhost.evil.example",
            "airlock.localhost.evil.example",
            "evil.example",
            # What is not a name under localhost
            ".localhost",
            "airlock..localhost",
            "-airlock.localhost",
            "airlock-.localhost",
            "air_lock.localhost",
            "airlocklocalhost",
            "airlock.localhost.",
            "a" * 64 + ".localhost",
            # Docker Desktop's name of the host, which a session reaches
            "host.docker.internal:29480",
            "0.0.0.0:29480",
            "[::ffff:127.0.0.1]:29480",
            None,
        ],
    )
    def test_any_other_name_is_not(self, header: str | None):
        assert not Access(GIVEN, PORT).allowed_host(header)

    @pytest.mark.parametrize(
        ("url", "header", "answered"),
        [
            (ELSEWHERE, "machine.tailnet.ts.net", True),
            (ELSEWHERE, "Machine.tailnet.ts.net:443", True),
            (ELSEWHERE + ":8443", "machine.tailnet.ts.net:8443", True),
            ("http://machine", "machine", True),
            # The loopback as without it, and nothing else besides
            (ELSEWHERE, "airlock.localhost:29480", True),
            (ELSEWHERE, "tailnet.ts.net", False),
            (ELSEWHERE, "other.tailnet.ts.net", False),
            (ELSEWHERE, "machine.tailnet.ts.net.evil.example", False),
            (ELSEWHERE, "machine.tailnet.ts.net.", False),
            (ELSEWHERE, None, False),
            (ELSEWHERE, "", False),
            ("", "machine.tailnet.ts.net", False),
        ],
    )
    def test_the_name_of_the_address_from_elsewhere_is_answered(
        self, url: str, header: str | None, answered: bool
    ):
        assert Access(GIVEN, PORT, url).allowed_host(header) is answered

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
        set_cookie = Access(GIVEN, PORT).cookie(f"localhost:{PORT}")
        jar: SimpleCookie = SimpleCookie()
        jar.load(set_cookie)
        morsel = jar[f"airlock_dashboard_{PORT}"]
        assert morsel.value == GIVEN
        assert morsel["httponly"]
        assert morsel["samesite"] == "Strict"
        assert morsel["path"] == "/"
        assert morsel["max-age"] == str(access.COOKIE_SECONDS)
        assert "Domain" not in set_cookie
        # A browser would not keep it where it was asked for over HTTP
        assert not morsel["secure"]

    @pytest.mark.parametrize(
        ("url", "host", "secure"),
        [
            (ELSEWHERE, "machine.tailnet.ts.net", True),
            (ELSEWHERE + ":8443", "Machine.tailnet.ts.net:8443", True),
            (ELSEWHERE, f"airlock.localhost:{PORT}", False),
            ("http://machine.tailnet.ts.net", "machine.tailnet.ts.net", False),
        ],
    )
    def test_the_cookie_of_an_address_of_https_goes_over_it_alone(
        self, url: str, host: str, secure: bool
    ):
        given = Access(GIVEN, PORT, url).cookie(host)
        assert given.endswith("; Secure") is secure
        assert given.removesuffix("; Secure") == Access(GIVEN, PORT).cookie(host)

    def test_the_way_in_holds_a_code_and_never_the_token(self):
        assert (
            access.entry_url(f"http://airlock.localhost:{PORT}", GIVEN)
            == f"http://airlock.localhost:{PORT}/?code={GIVEN}"
        )
        assert access.entry_url(ELSEWHERE, GIVEN) == f"{ELSEWHERE}/?code={GIVEN}"
        assert not hasattr(Access(GIVEN, PORT), "entry_url")

    def test_every_answer_keeps_what_it_shows_to_this_page(self):
        # Every directive, written out: one widened or dropped opens a way
        # out for what a session wrote
        policy = access.SECURITY_HEADERS["Content-Security-Policy"]
        directives = dict(
            part.strip().partition(" ")[::2] for part in policy.split(";")
        )
        assert directives == {
            "default-src": "'none'",
            "script-src": f"'self' '{access.IMPORT_MAP_HASH}'",
            "style-src": "'self'",
            "img-src": "'self' data:",
            "font-src": "'self'",
            "connect-src": "'self'",
            "manifest-src": "'self'",
            "base-uri": "'none'",
            "form-action": "'none'",
            "frame-ancestors": "'none'",
            "require-trusted-types-for": "'script'",
            "trusted-types": "'none'",
        }
        assert len(directives) == policy.count(";") + 1
        assert "unsafe" not in policy

    def test_the_page_of_a_terminal_lets_styles_in_besides_and_nothing_else(self):
        name = "Content-Security-Policy"
        page, others = access.TERMINAL_PAGE_HEADERS, access.SECURITY_HEADERS
        assert {**page, name: ""} == {**others, name: ""}
        loose = " 'unsafe-inline'"
        assert page[name].count(loose) == 1
        assert f"style-src 'self'{loose};" in page[name]
        assert page[name].replace(loose, "") == others[name]

    @pytest.mark.parametrize("name", ["index.html", "terminal.html"])
    def test_the_one_script_of_a_page_runs_by_its_hash(self, name: str):
        page = (Path(access.__file__).parent / "static" / name).read_text()
        scripts = re.findall(r"<script([^>]*)>(.*?)</script>", page, re.DOTALL)
        inline = [(attributes, text) for attributes, text in scripts if text]
        assert [attributes for attributes, _ in inline] == [' type="importmap"']
        digest = hashlib.sha256(inline[0][1].encode()).digest()
        assert access.IMPORT_MAP_HASH == f"sha256-{base64.b64encode(digest).decode()}"


class TerminalKeyTest:
    """The key to the sessions' terminals, besides the token."""

    KEY = "K" * 43
    HOST = "machine.tailnet.ts.net"
    ACCESS = Access(GIVEN, PORT, ELSEWHERE, KEY)

    def test_its_cookie_is_the_addresss_alone_over_https_and_no_scripts(self):
        given = self.ACCESS.terminal_cookie(self.HOST)
        assert given is not None
        # A browser takes one of this prefix over HTTPS alone, for every
        # path of this one name, and lets no page of another replace it
        assert given.split("; ") == [
            f"__Host-airlock_terminal={self.KEY}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
            f"Max-Age={access.COOKIE_SECONDS}",
            "Secure",
        ]
        assert self.ACCESS.types(given.partition(";")[0])

    @pytest.mark.parametrize(
        ("given", "host"),
        [
            # The browser sends a cookie of the loopback to every port of it
            (ACCESS, f"airlock.localhost:{PORT}"),
            (ACCESS, "127.0.0.1"),
            (ACCESS, None),
            (Access(GIVEN, PORT, ELSEWHERE), HOST),
            (Access(GIVEN, PORT, "http://machine.tailnet.ts.net", KEY), HOST),
        ],
    )
    def test_it_is_given_nowhere_else(self, given: Access, host: str | None):
        assert given.terminal_cookie(host) is None

    @pytest.mark.parametrize(
        "cookie",
        [
            None,
            "",
            "__Host-airlock_terminal=",
            f"__Host-airlock_terminal={GIVEN}",
            f"airlock_terminal={KEY}",
            f"airlock_dashboard_{PORT}={KEY}",
        ],
    )
    def test_nothing_else_is_taken_for_it(self, cookie: str | None):
        assert not self.ACCESS.types(cookie)
        # Nor anything where there is no key
        assert not Access(GIVEN, PORT, ELSEWHERE).types(cookie)

    def test_it_is_not_the_token(self):
        assert not self.ACCESS.authorised(f"Bearer {self.KEY}", None)
        cookie = f"airlock_dashboard_{PORT}={self.KEY}"
        assert not self.ACCESS.authorised(None, cookie)

    @pytest.mark.parametrize(
        ("url", "origin", "own"),
        [
            (ELSEWHERE, ELSEWHERE, True),
            (ELSEWHERE + ":443", ELSEWHERE, True),
            (ELSEWHERE + ":8443", ELSEWHERE + ":8443", True),
            # Every port of a name is the same site to a browser, which
            # sends the cookie along
            (ELSEWHERE, ELSEWHERE + ":8443", False),
            (ELSEWHERE, "http://machine.tailnet.ts.net", False),
            (ELSEWHERE, "https://other.tailnet.ts.net", False),
            (ELSEWHERE, "null", False),
            (ELSEWHERE, "", False),
            (ELSEWHERE, None, False),
            ("", "", False),
            ("", None, False),
        ],
    )
    def test_what_types_is_a_page_of_the_address_itself(
        self, url: str, origin: str | None, own: bool
    ):
        assert Access(GIVEN, PORT, url, self.KEY).from_own_page(origin) is own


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

    def test_made_anew_when_told(self, tmp_path: Path):
        path = tmp_path / "token"
        first = access.made_token(str(path))
        second = access.made_token(str(path), anew=True)
        assert access.TOKEN.fullmatch(second)
        assert second != first
        assert access.read_token(str(path)) == second
        assert access.made_token(str(path)) == second
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert sorted(os.listdir(tmp_path)) == LEFT

    def test_its_mark_tells_one_from_another_and_gives_none_back(self):
        other = "B" * 43
        mark = access.token_mark(GIVEN)
        assert mark == access.token_mark(GIVEN)
        assert mark != access.token_mark(other)
        assert GIVEN not in mark
        assert re.fullmatch(r"[0-9a-f]{64}", mark)
        # Not the plain hash of it, which another tool may have printed
        assert mark != hashlib.sha256(GIVEN.encode()).hexdigest()


class CodesTest:
    """The codes of one use an address holds in place of the token: made
    by the launcher, taken by the dashboard."""

    def test_made_for_the_user_alone_under_a_name_that_is_not_the_code(
        self, tmp_path: Path
    ):
        code = access.made_code(str(tmp_path))
        assert access.CODE.fullmatch(code)
        (written,) = tmp_path.iterdir()
        assert code not in written.name
        assert stat.S_IMODE(written.stat().st_mode) == 0o600
        lasts = float(written.read_text()) - time.time()
        assert 0 < lasts <= access.CODE_SECONDS

    def test_taken_once(self, tmp_path: Path):
        codes = access.Codes(str(tmp_path))
        first, second = (access.made_code(str(tmp_path)) for _ in range(2))
        assert codes.take(first)
        assert not codes.take(first)
        assert codes.take(second)
        assert not codes.take(second)
        assert not codes.take(first)

    def test_taken_by_one_of_many_that_ask_at_once(self, tmp_path: Path):
        codes = access.Codes(str(tmp_path))
        code = access.made_code(str(tmp_path))
        ready = threading.Barrier(16)
        took: list[bool] = []

        def take() -> None:
            ready.wait()
            took.append(codes.take(code))

        threads = [threading.Thread(target=take) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(took) == [False] * 15 + [True]

    def test_not_taken_past_its_time(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        codes = access.Codes(str(tmp_path))
        code = access.made_code(str(tmp_path))
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + access.CODE_SECONDS + 1)
        assert not codes.take(code)
        monkeypatch.setattr(time, "time", lambda: now + access.CODE_SECONDS - 1)
        assert codes.take(code)

    def test_those_past_their_time_are_removed_as_one_is_made(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        old = access.made_code(str(tmp_path))
        (tmp_path / "left").write_text("not a time\n")
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + access.CODE_SECONDS / 2)
        kept = access.made_code(str(tmp_path))
        assert len(list(tmp_path.iterdir())) == 2
        monkeypatch.setattr(time, "time", lambda: now + access.CODE_SECONDS + 1)
        new = access.made_code(str(tmp_path))
        assert len(list(tmp_path.iterdir())) == 2
        codes = access.Codes(str(tmp_path))
        assert not codes.take(old)
        assert codes.take(kept)
        assert codes.take(new)

    @pytest.mark.parametrize(
        "given",
        [
            "",
            "short",
            GIVEN,
            GIVEN + "x",
            "../token",
            "/etc/passwd",
            "A" * 42 + "/",
            "A" * 42 + "\0",
            "A" * 42 + "\n",
            "\x1b[2J" + "A" * 39,
            "A" * 100_000,
        ],
    )
    def test_one_nobody_made_is_not_taken(self, tmp_path: Path, given: str):
        kept = tmp_path / "codes"
        kept.mkdir()
        access.made_code(str(kept))
        # What is next to the codes is no code, whatever it says
        (tmp_path / "token").write_text(f"{time.time() + 30}\n")
        codes = access.Codes(str(kept))
        assert not codes.take(given)

    @pytest.mark.parametrize(
        "written", ["", "soon", "nan", "inf", "-inf", "1e999", "\xff", "0", "-1"]
    )
    def test_a_file_that_says_no_time_ahead_gives_no_code(
        self, tmp_path: Path, written: str
    ):
        code = access.made_code(str(tmp_path))
        (file,) = tmp_path.iterdir()
        file.write_text(written, encoding="latin-1")
        assert not access.Codes(str(tmp_path)).take(code)

    def test_none_is_taken_without_a_directory(self, tmp_path: Path):
        code = access.made_code(str(tmp_path))
        assert not access.Codes().take(code)
        assert not access.Codes(str(tmp_path / "none")).take(code)
