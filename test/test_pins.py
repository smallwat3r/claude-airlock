#!/usr/bin/env python3
"""What docker/update-pins.py takes from a registry before it writes it
into the Dockerfiles and the launcher's own code."""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import re
import stat
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from harness import ROOT

SCRIPT = ROOT / "docker" / "update-pins.py"
spec = importlib.util.spec_from_file_location("pins", SCRIPT)
assert spec is not None
assert spec.loader is not None
pins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pins)


def test_a_version_or_a_checksum_is_taken_as_it_is():
    for said in ("go1.27.4", "v0.4.0", "2.1.326", "1.0.0+build-1", "ab" * 32):
        assert pins.plain(said, "x") == said


def test_a_redirect_is_followed_to_https_alone():
    handler = pins._HttpsOnly()
    asked = urllib.request.Request("https://github.com/a/releases/download/v1/x")
    headers = http.client.HTTPMessage()
    for elsewhere in ("http://objects.example/x", "ftp://objects.example/x"):
        with pytest.raises(ValueError, match="not HTTPS"):
            handler.redirect_request(
                asked, io.BytesIO(), 302, "Found", headers, elsewhere
            )
    followed = handler.redirect_request(
        asked, io.BytesIO(), 302, "Found", headers, "https://objects.example/x"
    )
    assert followed is not None
    assert followed.full_url == "https://objects.example/x"


def test_what_would_be_read_as_more_than_a_pin_ends_the_run():
    for said in ('1.0"; import os', "1.0\nRUN id", "1 2", "-rf", "", None, 1):
        with pytest.raises(SystemExit, match="failed to resolve x"):
            pins.plain(said, "x")


def test_only_a_digest_is_one():
    digest = "sha256:" + "a" * 64
    assert pins.DIGEST.fullmatch(digest)
    for said in (
        digest + '"; import os',
        digest + "\n",
        "sha256:abc",
        "md5:" + "a" * 64,
    ):
        assert not pins.DIGEST.fullmatch(said)


def test_a_pin_is_set_where_it_is_and_no_other_is_written(tmp_path):
    file = tmp_path / "x.Dockerfile"
    file.write_text("ARG GO_VERSION=go1.0\nRUN true\n")
    held = pins.Pins([file])
    held.set_arg("GO_VERSION", "go1.27.4")
    assert held.texts[file] == "ARG GO_VERSION=go1.27.4\nRUN true\n"
    with pytest.raises(SystemExit):
        held.set_arg("GO_VERSION", "go1\nRUN id")
    assert held.texts[file] == "ARG GO_VERSION=go1.27.4\nRUN true\n"


DOCKERFILES = sorted((ROOT / "docker").glob("**/*.Dockerfile"))
# A download, into a file, tried again on any error: GitHub's release
# assets answer with an odd status now and then (618), which --retry alone
# does not try again on
DOWNLOAD = re.compile(r"\bcurl -fsSL --retry 5 --retry-all-errors \S+\s+-o (\S+) ")


def instructions(path: Path) -> list[str]:
    """The instructions of a Dockerfile, each on a line of its own."""
    return path.read_text().replace("\\\n", " ").splitlines()


def test_every_download_of_the_image_is_checked_by_its_checksum():
    downloaded = []
    for path in DOCKERFILES:
        for instruction in instructions(path):
            # Nothing fetched any other way, a pipe into a shell among them
            assert instruction.count("curl -") == len(DOWNLOAD.findall(instruction))
            for download in DOWNLOAD.finditer(instruction):
                file = download[1]
                after = instruction[download.end() :]
                checked = rf"{re.escape(file)}[^|&]*\| sha256sum -c -"
                assert re.search(checked, after), f"{path.name}: {file} is not checked"
                downloaded.append(file)
    # The keyrings of the apt repositories among them
    assert len(downloaded) >= len(pins.KEYRINGS)


def test_the_checksum_of_each_keyring_is_refreshed():
    texts = "".join(path.read_text() for path in DOCKERFILES)
    markers = [marker for marker, _ in pins.PINNERS]
    for arg, url in pins.KEYRINGS.items():
        assert re.search(rf"(?m)^ARG {arg}=[0-9a-f]{{64}}$", texts)
        assert url in texts
        assert pins.arg_marker(arg) in markers


def test_the_versions_uv_takes_on_the_image_are_written_as_the_pins(
    monkeypatch: pytest.MonkeyPatch,
):
    asked: list[tuple[list[str], str]] = []

    def uv(command: list[str], cwd: str) -> None:
        asked.append((command, Path(cwd, "wanted.in").read_text()))
        # As uv writes them, with what they need and by their PEP 503 names
        Path(cwd, "wanted.txt").write_text(
            "mcap-ros1-support==0.9.0\nnumpy==2.4.6\nscapy==2.8.0\n"
        )

    monkeypatch.setattr(pins, "run_tool", uv)
    text = "# The packages\nScapy==1.0\nmcap_ros1_support==0.1 \\\n"
    refreshed = pins.refreshed_pins(text)
    assert refreshed == "# The packages\nScapy==2.8.0\nmcap_ros1_support==0.9.0 \\\n"
    # The bare names, so that uv takes the latest that runs on the image
    ((command, wanted),) = asked
    assert wanted == "Scapy\nmcap_ros1_support\n"
    assert f"--python-version={pins.image_python()}" in command
    assert "--universal" not in command
    # Nor a uv.toml of the host read, which would change what is taken
    assert "--no-config" in command
    # Nor any package built, which would run its code on the host
    assert "--no-build" in command
    # Nothing to resolve, nothing is run
    assert pins.refreshed_pins("RUN true\n") == "RUN true\n"
    assert len(asked) == 1
    # A package uv took no version for ends the run
    with pytest.raises(SystemExit, match="failed to resolve lief"):
        pins.refreshed_pins("lief==0.1\n")


def test_a_lock_builds_no_package(monkeypatch: pytest.MonkeyPatch):
    asked: list[list[str]] = []

    def uv(command: list[str], cwd: str) -> None:
        asked.append(command)
        Path(cwd, "requirements.txt").write_text("locked\n")

    monkeypatch.setattr(pins, "run_tool", uv)
    # A package by a URL, which uv would build to read what it needs
    assert pins.python_lock("x @ https://example.org/x-1.0.tar.gz\n") == "locked\n"
    ((command),) = asked
    assert "--no-build" in command
    assert "--no-config" in command


def test_the_pins_of_a_source_of_a_lock_are_refreshed_with_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mine = tmp_path / "mine.Dockerfile"
    mine.write_text("RUN uv pip install x==1\n")
    named = tmp_path / "requirements.in"
    named.write_text("x==1\n")
    monkeypatch.setattr(pins, "refreshed_pins", lambda text: text + "# seen\n")
    held = pins.Pins([mine, named])
    pins.pin_pypi(held)
    assert held.texts == {mine: "RUN uv pip install x==1\n# seen\n", named: "x==1\n"}


def test_the_python_of_the_image_is_the_one_its_python_code_is_written_for():
    python = pins.image_python()
    assert python == pins.DEBIAN_PYTHONS["bookworm"]
    pyproject = (ROOT / "pyproject.toml").read_text()
    target = "py" + "".join(python.split(".")[:2])
    script = "docker/features/excalidraw/excalidraw-export"
    assert f'"{script}" = "{target}"' in pyproject
    # The watcher of the processes, which its sidecar runs on that Python
    watcher = "claude_airlock/recording/procwatch/*.py"
    assert f'"{watcher}" = "{target}"' in pyproject


FEATURES = ROOT / "docker" / "features"
# A requirement of a lock with what follows it, its hashes
LOCKED = re.compile(r"(?m)^([a-z0-9][a-z0-9._-]*)==(\S+)((?:[^\n]*\\\n)+[^\n]*)")


def test_every_python_package_of_a_feature_is_installed_by_hash():
    locked = []
    for path in DOCKERFILES:
        for instruction in instructions(path):
            if "pip install" not in instruction:
                continue
            name = path.stem
            lock = f"/tmp/{name}-requirements.txt"
            assert f"--require-hashes -r {lock}" in instruction, path.name
            assert f"COPY {name}/requirements.txt {lock}" in instructions(path)
            locked.append(name)
    assert locked
    for name in locked:
        named = (FEATURES / name / "requirements.in").read_text()
        lock = (FEATURES / name / "requirements.txt").read_text()
        requirements = LOCKED.findall(lock)
        found = {package: version for package, version, _ in requirements}
        # What the feature names, at its version, with what it needs
        for package, version in re.findall(pins.PYPI_PIN, named):
            assert found[package.lower()] == version
        for package, _, hashes in requirements:
            assert "--hash=sha256:" in hashes, f"{name}: {package} has no hash"
        # Every one of the lock, none is left without its hashes
        assert len(requirements) == len(re.findall(r"(?m)^\S+==", lock))


# What the dashboard's image is built from (see dashboard/host/sidecar.py),
# not a feature of the sandbox's: a Dockerfile of its own name, and its lock
DASHBOARD = ROOT / "docker" / "dashboard"


def test_every_python_package_of_the_dashboard_is_installed_by_hash():
    installs = [
        instruction
        for instruction in instructions(DASHBOARD / "Dockerfile")
        if "pip install" in instruction and not instruction.lstrip().startswith("#")
    ]
    assert len(installs) == 1
    (install,) = installs
    # Every file by its hash, none built from source, which would run a
    # package's own code, and nothing the lock does not name
    for option in (
        "--require-hashes",
        "--only-binary=:all:",
        "--no-deps",
        "--requirement /tmp/requirements.txt",
    ):
        assert option in install, option
    assert "COPY requirements.txt /tmp/requirements.txt" in instructions(
        DASHBOARD / "Dockerfile"
    )
    named = (DASHBOARD / "requirements.in").read_text()
    lock = (DASHBOARD / "requirements.txt").read_text()
    requirements = LOCKED.findall(lock)
    found = {package: version for package, version, _ in requirements}
    assert re.findall(pins.PYPI_PIN, named)
    for package, version in re.findall(pins.PYPI_PIN, named):
        assert found[package.lower()] == version
    for package, _, hashes in requirements:
        assert "--hash=sha256:" in hashes, f"{package} has no hash"
    assert len(requirements) == len(re.findall(r"(?m)^\S+==", lock))


def test_the_dashboards_image_fetches_nothing_but_by_digest_or_hash():
    dockerfile = instructions(DASHBOARD / "Dockerfile")
    bases = [line for line in dockerfile if line.startswith("FROM ")]
    assert len(bases) == 1
    assert re.fullmatch(r"FROM \S+@sha256:[0-9a-f]{64}", bases[0])
    for instruction in dockerfile:
        if instruction.lstrip().startswith("#"):
            continue
        # No download of its own, and no package of npm
        assert not re.search(r"\b(curl|wget|npm|git clone|ADD)\b", instruction)


def test_the_dashboards_lock_and_the_checks_lock_agree_on_what_both_pin():
    # The checks import the FastAPI of uv.lock, the image installs that
    # of its own lock: one refreshed without the other, and what the
    # checks hold is not what runs
    locked = LOCKED.findall((DASHBOARD / "requirements.txt").read_text())
    of_the_image = {package: version for package, version, _ in locked}
    of_the_checks: dict[str, set[str]] = {}
    for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]:
        of_the_checks.setdefault(package["name"], set()).add(package["version"])
    both = sorted(set(of_the_image) & set(of_the_checks))
    assert {"fastapi", "uvicorn", "starlette", "h11", "anyio", "pydantic"} <= set(both)
    differ = {
        name: (of_the_image[name], sorted(of_the_checks[name]))
        for name in both
        if of_the_checks[name] != {of_the_image[name]}
    }
    assert differ == {}
    # And all the image installs is among what the checks run on
    assert sorted(set(of_the_image) - set(of_the_checks)) == []


def test_every_npm_package_is_locked_and_runs_no_script_but_claude_codes():
    manifests = sorted(
        [
            *FEATURES.glob("*/package.json"),
            ROOT / "docker" / "claude-code" / "package.json",
            # Preact as the dashboard's page loads it, and the tools its
            # scripts are checked with
            ROOT / "package.json",
        ]
    )
    assert {path.parent.name for path in manifests} >= {
        "claude-code",
        "docx",
        "excalidraw",
        "python",
        "typescript",
        ROOT.name,
    }
    for path in manifests:
        manifest = json.loads(path.read_text())
        lock = json.loads(path.with_name("package-lock.json").read_text())
        top = lock["packages"][""]
        assert top["dependencies"] == manifest["dependencies"]
        assert top.get("devDependencies") == manifest.get("devDependencies")
        for place, package in lock["packages"].items():
            if place:
                assert package["integrity"].startswith("sha512-"), place
                assert package["resolved"].startswith("https://registry.npmjs.org/")
        # Exact versions, as update-pins.py writes them, never a range
        versions = {**manifest["dependencies"], **manifest.get("devDependencies", {})}
        for version in versions.values():
            assert pins.PLAIN.fullmatch(version)
            assert version[0].isdigit()
    for path in DOCKERFILES:
        for instruction in instructions(path):
            if instruction.lstrip().startswith("#"):
                continue
            # What a lock names, never a package of its own: npm install -g
            # takes no lock, and runs every script
            assert not re.search(r"npm (?:install|i|add)\b", instruction), path
            for npm in re.findall(r"npm ci\b[^&]*", instruction):
                assert "--ignore-scripts" in npm, path
            # The one script run, by name, Claude Code's own: it puts the
            # program of the machine in place of the stand-in it ships
            for npm in re.findall(r"npm (?:rebuild|run|exec)\b[^&]*", instruction):
                assert npm.split() == ["npm", "rebuild", "@anthropic-ai/claude-code"]


def test_the_packages_of_a_manifest_are_refreshed_but_those_held(
    monkeypatch: pytest.MonkeyPatch,
):
    said = {"dependencies": {"esbuild": "0.1.0", "react": "18.3.1"}}
    monkeypatch.setattr(pins, "npm_latest", lambda package: "0.28.9")
    refreshed = json.loads(pins.refreshed_manifest(json.dumps(said)))
    assert refreshed == {"dependencies": {"esbuild": "0.28.9", "react": "18.3.1"}}
    monkeypatch.setattr(pins, "npm_latest", lambda package: '1"; rm')
    with pytest.raises(SystemExit):
        pins.refreshed_manifest(json.dumps(said))


def test_the_scripts_of_the_dashboard_are_refreshed_with_what_checks_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    # Preact, and the tools of make js, which pinned nothing moved
    manifest = tmp_path / "package.json"
    said = {
        "name": "claude-airlock-dashboard",
        "dependencies": {"preact": "11.3.0"},
        "devDependencies": {"prettier": "3.10.2", "typescript": "6.0.3"},
    }
    manifest.write_text(json.dumps(said, indent=2) + "\n")
    latest = {"preact": "11.4.0", "prettier": "3.11.0"}
    # TypeScript is held, and never asked about
    monkeypatch.setattr(pins, "npm_latest", latest.__getitem__)

    def npm(command: list[str], cwd: str) -> None:
        asked = json.loads(Path(cwd, "package.json").read_text())
        locked = {
            f"node_modules/{name}": {"version": version, "integrity": "sha512-x"}
            for kind in ("dependencies", "devDependencies")
            for name, version in asked[kind].items()
        }
        Path(cwd, "package-lock.json").write_text(json.dumps({"packages": locked}))

    monkeypatch.setattr(pins, "run_tool", npm)
    monkeypatch.setattr(pins, "SCRIPTS_MANIFEST", manifest)
    pins.main([str(manifest)])
    assert json.loads(manifest.read_text()) == {
        "name": "claude-airlock-dashboard",
        "dependencies": {"preact": "11.4.0"},
        "devDependencies": {"prettier": "3.11.0", "typescript": "6.0.3"},
    }
    # Written as prettier holds it to, see make js
    assert (
        manifest.read_text()
        == json.dumps(json.loads(manifest.read_text()), indent=2) + "\n"
    )
    lock = json.loads((tmp_path / "package-lock.json").read_text())
    assert lock["packages"]["node_modules/prettier"]["version"] == "3.11.0"
    out = capsys.readouterr().out
    # What the dashboard serves of Preact is a copy, to be made anew
    assert "make vendor copies the one of package.json" in out


def test_no_word_of_the_copy_of_preact_when_the_scripts_did_not_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    file = tmp_path / "x.Dockerfile"
    file.write_text("RUN true\n")
    pins.main([str(file)])
    out = capsys.readouterr().out
    assert "Done, 0 file(s) changed." in out
    assert "make vendor" not in out


def test_a_lock_is_made_of_its_source_refreshed_and_written_with_the_pins(
    tmp_path: Path,
):
    feature = tmp_path / "mine"
    feature.mkdir()
    named = feature / "requirements.in"
    named.write_text("scapy==2.0\n")
    manifest = feature / "package.json"
    manifest.write_text("{}\n")
    (feature / "package-lock.json").write_text("old\n")
    held = pins.Pins([named, manifest])
    locks = (
        pins.Lock(
            "requirements.in",
            "requirements.txt",
            lambda text: text.replace("2.0", "2.8.0"),
            lambda text: f"locked {text}",
            pins.python_locked,
        ),
        pins.Lock(
            "package.json",
            "package-lock.json",
            str,
            lambda text: f"npm {text}",
            pins.npm_locked,
        ),
    )
    for lock in locks:
        lock.lock(held)
    # Nothing is written before the run is through
    assert not (feature / "requirements.txt").exists()
    assert (feature / "package-lock.json").read_text() == "old\n"
    written = held.write()
    assert sorted(path.name for path in written) == [
        "package-lock.json",
        "requirements.in",
        "requirements.txt",
    ]
    lock = feature / "requirements.txt"
    assert named.read_text() == "scapy==2.8.0\n"
    assert lock.read_text() == "locked scapy==2.8.0\n"
    assert stat.S_IMODE(lock.stat().st_mode) == 0o644
    assert (feature / "package-lock.json").read_text() == "npm {}\n"
    # The kinds the run makes
    assert [(lock.source, lock.name) for lock in pins.LOCKS] == [
        ("requirements.in", "requirements.txt"),
        ("package.json", "package-lock.json"),
    ]


def test_what_the_locks_are_made_from_is_among_the_files_of_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mine = tmp_path / "claude-airlock" / "features" / "mine"
    mine.mkdir(parents=True)
    (mine / "requirements.in").write_text("x==1\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    paths = pins.default_paths()
    assert mine / "requirements.in" in paths
    assert FEATURES / "python" / "requirements.in" in paths
    assert FEATURES / "excalidraw" / "package.json" in paths
    # Claude Code's own, refreshed and locked as those of a feature
    assert ROOT / "docker" / "claude-code" / "package.json" in paths
    # And the dashboard's: its image, and the scripts of its page, which
    # run in the browser with every value a session wrote
    assert ROOT / "docker" / "dashboard" / "Dockerfile" in paths
    assert ROOT / "docker" / "dashboard" / "requirements.in" in paths
    assert ROOT / "package.json" in paths
    assert not [path for path in paths if path.name.endswith((".txt", "lock.json"))]


def test_a_relative_config_home_is_ignored_as_the_launcher_ignores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mine = tmp_path / "config" / "claude-airlock" / "features" / "mine"
    mine.mkdir(parents=True)
    (mine / "requirements.in").write_text("x==1\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", "config")
    assert not [path for path in pins.default_paths() if "mine" in path.parts]
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert mine / "requirements.in" in pins.default_paths()


def test_ci_runs_the_uv_of_the_image_and_the_two_are_refreshed_together():
    image = (ROOT / "docker" / "base.Dockerfile").read_text()
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    (of_image,) = re.findall(r"astral-sh/uv:([0-9.]+)", image)
    (of_ci,) = re.findall(r"UV_VERSION: ([0-9.]+)", ci)
    assert of_ci == of_image
    # Every setup of uv is given it
    setups = ci.count("astral-sh/setup-uv@")
    assert setups == ci.count("version: ${{ env.UV_VERSION }}") > 0
    marker = {pin: marker for marker, pin in pins.PINNERS}[pins.pin_uv]
    assert re.search(marker, image)
    assert re.search(marker, ci)


def test_uv_is_refreshed_wherever_it_is_pinned(tmp_path, monkeypatch):
    monkeypatch.setattr(pins, "github_latest_tag", lambda _repo: "0.99.0")
    image = tmp_path / "base.Dockerfile"
    image.write_text("FROM ghcr.io/astral-sh/uv:0.1.0 AS uv\n")
    ci = tmp_path / "ci.yml"
    ci.write_text("env:\n  UV_VERSION: 0.1.0\n")
    both = pins.Pins([image, ci])
    pins.pin_uv(both)
    assert both.texts[image] == "FROM ghcr.io/astral-sh/uv:0.99.0 AS uv\n"
    assert both.texts[ci] == "env:\n  UV_VERSION: 0.99.0\n"
    # A run given one of them alone does not end for the other
    alone = pins.Pins([image])
    pins.pin_uv(alone)
    assert alone.texts[image] == "FROM ghcr.io/astral-sh/uv:0.99.0 AS uv\n"


class Answer(io.BytesIO):
    """What a server answers, as fetch gives it."""

    def __init__(self, body: bytes = b"", headers: dict | None = None) -> None:
        super().__init__(body)
        self.headers = headers or {}


def serving(monkeypatch: pytest.MonkeyPatch, answers: dict[str, object]) -> None:
    """The network stood in for: each URL answered from answers, with
    bytes, JSON, an Answer, or an exception raised as it is opened."""

    def fetch(url: str, headers: dict | None = None, method: str = "GET") -> Answer:
        said = answers[url]
        if isinstance(said, BaseException):
            raise said
        if isinstance(said, Answer):
            return said
        return Answer(said if isinstance(said, bytes) else json.dumps(said).encode())

    monkeypatch.setattr(pins, "fetch", fetch)


GO = "https://go.dev/dl/?mode=json"
A, B, C, D = ("a" * 64, "b" * 64, "c" * 64, "d" * 64)
GO_PINS = f"ARG GO_VERSION=go1.27.4\nARG GO_SHA256_AMD64={A}\nARG GO_SHA256_ARM64={B}\n"


def go_release(version: str, amd64: str, arm64: str) -> list[dict]:
    """The answer of go.dev for its latest release."""
    files = [
        {"filename": f"{version}.linux-{arch}.tar.gz", "sha256": sha}
        for arch, sha in (("amd64", amd64), ("arm64", arm64))
    ]
    return [{"version": version, "files": files}]


def held_back(argv: list[str]) -> str:
    """What a run that holds a pin back ends with."""
    with pytest.raises(SystemExit) as ended:
        pins.main(argv)
    assert isinstance(ended.value.code, str)
    return ended.value.code


def test_a_checksum_that_moved_while_its_version_stayed_is_written_once_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    file = tmp_path / "go.Dockerfile"
    file.write_text(GO_PINS)
    serving(monkeypatch, {GO: go_release("go1.27.4", C, B)})
    said = held_back([str(file)])
    assert file.read_text() == GO_PINS
    assert said.startswith("nothing was written")
    assert "GO_SHA256_AMD64 moved while GO_VERSION stayed at go1.27.4" in said
    assert f"was {A}\n" in said
    assert f"now {C}\n" in said
    # How to take it, by its name and new value, the other as it was
    assert f"docker/update-pins.py --take GO_SHA256_AMD64={C}\n" in said
    assert f"make pins TAKE='GO_SHA256_AMD64={C}'" in said
    assert "ARM64" not in said
    # Old and new, as for every change
    assert f"GO_SHA256_AMD64 {A} -> {C}" in capsys.readouterr().out
    # A take of another value is not that one
    said = held_back(["--take", f"GO_SHA256_AMD64={D}", str(file)])
    assert file.read_text() == GO_PINS
    assert f"docker/update-pins.py --take GO_SHA256_AMD64={C}\n" in said
    assert f"GO_SHA256_AMD64={D} is none of what this run moved" in (
        capsys.readouterr().err
    )
    pins.main(["--take", f"GO_SHA256_AMD64={C}", str(file)])
    assert file.read_text() == GO_PINS.replace(A, C)
    assert f"GO_SHA256_AMD64 {A} -> {C} (taken)" in capsys.readouterr().out


def test_the_takes_said_again_are_those_a_run_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    file = tmp_path / "go.Dockerfile"
    file.write_text(GO_PINS)
    serving(monkeypatch, {GO: go_release("go1.27.4", C, D)})
    said = held_back(["--take", f"GO_SHA256_AMD64={C}", "--take", "X=1", str(file)])
    assert "GO_SHA256_AMD64 moved" not in said
    assert "GO_SHA256_ARM64 moved" in said
    both = f"--take GO_SHA256_AMD64={C} --take GO_SHA256_ARM64={D}\n"
    assert f"docker/update-pins.py {both}" in said
    assert f"make pins TAKE='GO_SHA256_AMD64={C} GO_SHA256_ARM64={D}'" in said
    assert file.read_text() == GO_PINS


def test_a_key_that_moved_is_held_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    url = pins.KEYRINGS["GH_KEYRING_SHA256"]
    key = hashlib.sha256(b"the key").hexdigest()
    file = tmp_path / "base.Dockerfile"
    file.write_text(f"ARG GH_KEYRING_SHA256={key}\n")
    serving(monkeypatch, {url: b"the key"})
    pins.main([str(file)])
    serving(monkeypatch, {url: b"another key"})
    said = held_back([str(file)])
    assert "GH_KEYRING_SHA256 moved, the key the packages of its apt" in said
    assert file.read_text() == f"ARG GH_KEYRING_SHA256={key}\n"


def test_a_version_that_went_down_is_held_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    file = tmp_path / "go.Dockerfile"
    file.write_text(GO_PINS)
    serving(monkeypatch, {GO: go_release("go1.27.3", C, D)})
    said = held_back([str(file)])
    assert "GO_VERSION went down\n    was go1.27.4\n    now go1.27.3\n" in said
    # Its checksums are of another release, written with it once it is taken
    assert "SHA256" not in said
    assert file.read_text() == GO_PINS
    serving(monkeypatch, {GO: go_release("go1.28.0", C, D)})
    pins.main([str(file)])
    out = capsys.readouterr().out
    for change in ("GO_VERSION go1.27.4 -> go1.28.0", f"{A} -> {C}", f"{B} -> {D}"):
        assert change in out
    assert "\nDone, 1 file(s) changed." in out


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("go1.27.4", "go1.27.5", ""),
        ("v0.4.0", "v0.10.0", ""),
        ("26-bookworm-slim", "28-bookworm-slim", ""),
        ("2.0", "2.0.0", ""),
        ("go1.27.4", "go1.27.3", "went down"),
        ("26-bookworm-slim", "24-bookworm-slim", "went down"),
        ("1.0rc1", "1.0", "cannot be told later than 1.0rc1"),
        ("latest", "stable", "cannot be told later than latest"),
    ],
)
def test_a_version_is_written_over_another_when_it_is_later(old, new, why):
    assert pins.not_later(old, new) == why


def moved(tmp_path: Path, old: str, new: str, name: str = "x.Dockerfile") -> list:
    """The changes of a run that turned a file's text from old to new."""
    file = tmp_path / name
    file.write_text(old)
    held = pins.Pins([file])
    held.texts[file] = new
    return [
        (change.name, change.old, change.new, change.why)
        for change in pins.changes(held)
    ]


def test_a_package_of_a_manifest_that_went_down_is_told_of_either_kind(
    tmp_path: Path,
):
    for kind in pins.MANIFEST_KINDS:
        old, new = (
            json.dumps({kind: {"prettier": version, "new": "1.0.0"}})
            for version in ("3.10.3", "3.2.0")
        )
        old = old.replace(', "new": "1.0.0"', "")
        assert moved(tmp_path, old, new, "package.json") == [
            ("prettier", "3.10.3", "3.2.0", "went down")
        ]


def test_a_digest_is_held_back_under_a_tag_of_one_release_alone(tmp_path: Path):
    uv, node = "ghcr.io/astral-sh/uv", "node"
    old = (
        f"FROM {uv}:0.13.8@sha256:{A} AS uv\nFROM {node}:26-bookworm-slim@sha256:{A}\n"
    )
    # The digest of a release that moved, and of a line that moves with its releases
    new = old.replace(f"0.13.8@sha256:{A}", f"0.13.8@sha256:{B}").replace(
        f"slim@sha256:{A}", f"slim@sha256:{B}"
    )
    assert moved(tmp_path, old, new) == [
        (
            f"{uv}:0.13.8",
            f"sha256:{A}",
            f"sha256:{B}",
            "moved while its tag, one release, stayed",
        ),
        (f"{node}:26-bookworm-slim", f"sha256:{A}", f"sha256:{B}", ""),
    ]
    # A tag that moved up brings its own digest
    new = old.replace(f"0.13.8@sha256:{A}", f"0.14.0@sha256:{B}")
    assert moved(tmp_path, old, new) == [
        (uv, "0.13.8", "0.14.0", ""),
        (f"{uv}:0.14.0", f"sha256:{A}", f"sha256:{B}", ""),
    ]
    new = old.replace("26-bookworm", "24-bookworm")
    assert moved(tmp_path, old, new)[0] == (
        node,
        "26-bookworm-slim",
        "24-bookworm-slim",
        "went down",
    )


def test_an_action_whose_tag_moved_to_another_commit_is_held_back(tmp_path: Path):
    old = f"    - uses: actions/checkout@{'1' * 40} # v6.0.1\n"
    new = old.replace("1" * 40, "2" * 40)
    assert moved(tmp_path, old, new, "ci.yml") == [
        (
            "actions/checkout@v6.0.1",
            "1" * 40,
            "2" * 40,
            "moved to another commit while its tag stayed",
        )
    ]
    new = new.replace("v6.0.1", "v6.0.0")
    assert moved(tmp_path, old, new, "ci.yml")[0] == (
        "actions/checkout",
        "v6.0.1",
        "v6.0.0",
        "went down",
    )


def test_the_version_of_a_package_that_went_down_is_held_back(tmp_path: Path):
    assert moved(tmp_path, "scapy==2.6.1\n", "scapy==2.5.0\n", "requirements.in") == [
        ("scapy", "2.6.1", "2.5.0", "went down")
    ]
    old = json.dumps({"dependencies": {"docx": "9.1.0", "react": "19.0.0"}})
    new = json.dumps({"dependencies": {"docx": "9.0.0", "react": "19.0.0"}})
    assert moved(tmp_path, old, new, "package.json") == [
        ("docx", "9.1.0", "9.0.0", "went down")
    ]


def npm_lock(*packages: tuple[str, str, str]) -> str:
    """A package-lock.json of packages by name, version and integrity."""
    locked = {
        f"node_modules/{name}": {"version": version, "integrity": integrity}
        for name, version, integrity in packages
    }
    return json.dumps({"packages": {"": {}, **locked}})


def test_a_locked_package_whose_checksums_moved_at_its_version_is_held_back(
    tmp_path: Path,
):
    old = npm_lock(("docx", "9.1.0", "sha512-old"), ("jszip", "3.10.1", "sha512-j"))
    new = npm_lock(("docx", "9.1.0", "sha512-new"), ("jszip", "3.10.2", "sha512-k"))
    assert moved(tmp_path, old, new, "package-lock.json") == [
        (
            "docx@9.1.0",
            "sha512-old",
            "sha512-new",
            "moved while its version stayed, 1 checksums gone, 1 new",
        ),
        ("jszip", "3.10.1", "3.10.2", ""),
    ]
    # A file added to a Python release is one more it may be installed from
    old = f"scapy==2.6.1 \\\n    --hash=sha256:{A}\n"
    new = f"scapy==2.6.1 \\\n    --hash=sha256:{A} \\\n    --hash=sha256:{B}\n"
    ((name, was, now, why),) = moved(tmp_path, old, new, "requirements.txt")
    assert (name, was, why) == (
        "scapy@2.6.1",
        f"sha256:{A}",
        "moved while its version stayed, 0 checksums gone, 1 new",
    )
    assert re.fullmatch(r"files-[0-9a-f]{32}", now)
    # Packages that moved, came or went are said, and none held
    new = f"scapy==2.7.0 \\\n    --hash=sha256:{B}\nlxml==6.0.0 \\\n    --hash=sha256:{C}\n"
    assert moved(tmp_path, old, new, "requirements.txt") == [
        ("lxml", "none", "6.0.0", ""),
        ("scapy", "2.6.1", "2.7.0", ""),
    ]


class Slow(Answer):
    """An answer that times out as it is read."""

    def read(self, *_args: object) -> bytes:
        raise TimeoutError("The read operation timed out")


class Cut(Answer):
    """An answer whose connection is cut as it is read."""

    def read(self, *_args: object) -> bytes:
        raise http.client.IncompleteRead(b"par", 100)


TYPST = "https://api.github.com/repos/typst/typst/releases/latest"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (
            ValueError("redirected to what is not HTTPS: http://objects.example/x"),
            f"failed to fetch {TYPST}: redirected to what is not HTTPS",
        ),
        (urllib.error.URLError("refused"), f"failed to fetch {TYPST}: <urlopen error"),
        (Slow(), f"failed to fetch {TYPST}: The read operation timed out"),
        (Cut(), f"failed to fetch {TYPST}: IncompleteRead"),
        (b"<html>", f"failed to fetch {TYPST}: Expecting value"),
        ({}, f"failed to read what typst fetched, the answer of {TYPST}: KeyError"),
        ([], f"failed to read what typst fetched, the answer of {TYPST}: TypeError"),
        (
            OSError("\x1b[2Jcleared"),
            f"failed to fetch {TYPST}: \\x1b[2Jcleared",
        ),
    ],
)
def test_a_failed_fetch_ends_the_run_in_one_line_naming_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: object,
    reason: str,
):
    text = f"ARG TYPST_VERSION=v0.15.1\nARG TYPST_SHA256_AMD64={A}\n"
    file = tmp_path / "typst.Dockerfile"
    file.write_text(text)
    serving(monkeypatch, {TYPST: answer})
    said = held_back([str(file)])
    assert said.startswith(reason)
    assert "\n" not in said
    assert "\x1b" not in said
    assert file.read_text() == text


def test_a_take_is_a_name_and_a_value(capsys: pytest.CaptureFixture):
    assert pins.take("node:26-bookworm-slim=sha256:ab") == (
        "node:26-bookworm-slim",
        "sha256:ab",
    )
    # An integrity is base64, with its = kept
    assert pins.take("docx@9.1.0=sha512-x+y/z==") == ("docx@9.1.0", "sha512-x+y/z==")
    for said in ("GO_VERSION", "=x", "GO_VERSION=", "GO_VERSION=go1 2"):
        with pytest.raises(SystemExit):
            pins.main(["--take", said, "nothing.Dockerfile"])
    assert "NAME=VALUE" in capsys.readouterr().err
