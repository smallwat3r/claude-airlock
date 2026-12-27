"""The dashboard's containers as the launchers keep them (sidecar.py):
its image built from the checkout, started by the first launcher that
wants it, confined and published on the loopback alone, and removed with
the last, against the fake docker."""

from __future__ import annotations

import json
import os
import queue
import signal
import socket
import stat
import threading
import time
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from dashboard_harness import noted_start
from harness import LauncherTest, networks_env

from claude_airlock import docker
from claude_airlock.dashboard.access import (
    CODE,
    TOKEN,
    Access,
    Codes,
    made_token,
    read_token,
    token_mark,
)
from claude_airlock.dashboard.host import sidecar, starter
from claude_airlock.dashboard.host.sidecar import Chosen
from claude_airlock.errors import Fatal
from claude_airlock.files import lock_file, private_dir
from claude_airlock.notice import UserLeft, warnings_to
from claude_airlock.paths import project_slug
from claude_airlock.recording.unix_socket import launcher_sockets
from claude_airlock.sandbox.ending import END_SIGNALS
from claude_airlock.sandbox.mounts.remembered import Remembered, WrittenDir
from claude_airlock.sandbox.net import shared_proxy, socket_proxy
from claude_airlock.sandbox.net.egress_proxy import (
    EGRESS_ACCESS_LOG,
    EGRESS_LOG_DIR,
    EGRESS_LOG_VOLUME,
    SQUID_GROUP,
)
from claude_airlock.sandbox.net.shared_proxy import SIDECAR_CONFIG_LABEL
from claude_airlock.settings import DashboardRuns, Host, Settings
from claude_airlock.state import Lock

# An image as small as a context can be, its tag that of what it holds
IMAGE = sidecar.DashboardImage(
    {
        "Dockerfile": b"FROM scratch\n",
        "requirements.txt": b"",
        "claude_airlock/__init__.py": b'"""The package."""\n',
    }
)
DASHBOARD = sidecar.DASHBOARD
DOCKER = sidecar.DASHBOARD_DOCKER
# What docker run says as it fetches an image it has not, and of a port
# taken since it was found free
FETCHED = (
    "Unable to find image 'proxy@sha256:be1a' locally\n"
    "docker.io/proxy@sha256:be1a: Pulling from proxy\n"
    "Status: Downloaded newer image for proxy@sha256:be1a\n"
)
TAKEN = (
    "docker: Error response from daemon: driver failed programming external"
    " connectivity on endpoint claude-airlock-dashboard: port is already"
    " allocated.\n"
)
# Where a proxy of the user's serves the dashboard for other machines
ELSEWHERE = "https://machine.tailnet.ts.net"
REMOVED = [
    ["rm", "--force", DASHBOARD],
    ["rm", "--force", DOCKER],
    ["network", "rm", sidecar.DASHBOARD_WEB],
    ["network", "rm", sidecar.DASHBOARD_NET],
]


# Whether anything of the dashboard's is there, as a launcher asks docker
# when it lets go of it
THERE = ["network", "ls", f"--filter=name={DASHBOARD}", "--format={{.Name}}"]
NETWORKS = (sidecar.DASHBOARD_NET, sidecar.DASHBOARD_WEB)


def is_removal(call: list[str]) -> bool:
    return call in REMOVED


def networks(*, left: bool) -> dict[str, str]:
    """What has the fake docker keep the dashboard's networks as a launcher
    makes and removes them: left by an earlier launcher and there from
    the start, or there once made."""
    listed = [(name, "", "") for name in NETWORKS]
    return networks_env(*listed, made=() if left else NETWORKS)


class DashboardTest(LauncherTest):
    """A check of the dashboard's containers, in-process, the fake docker
    answering, with a Docker socket to give its proxy unless told."""

    @pytest.fixture(autouse=True)
    def docker_socket(
        self, sandbox: None, unix_socket: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Any socket will do, its proxy is started by the fake
        monkeypatch.setattr(socket_proxy, "DOCKER_SOCK", unix_socket)
        monkeypatch.setattr(sidecar, "DOCKER_SOCK", unix_socket)
        for name, value in networks(left=False).items():
            monkeypatch.setenv(name, value)
        # The checks may run in a sandbox themselves, where --dashboard
        # refuses to go on
        monkeypatch.delenv(sidecar.IN_SANDBOX, raising=False)

    def left_behind(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A dashboard is there that an earlier launcher left."""
        for name, value in networks(left=True).items():
            monkeypatch.setenv(name, value)

    def place(self, name: str) -> Path:
        return Path(private_dir(self.host.state.dashboard_dir), name)

    def wanted(self) -> None:
        """A launcher that wants the dashboard up, as dashboard_held is."""
        use = lock_file(str(self.place(sidecar.USE_FILE)), shared=True)
        self.cleanup.callback(os.close, use)

    def runs_of(self, name: str) -> list[list[str]]:
        return [c for c in self.calls() if c[0] == "run" and f"--name={name}" in c]

    def run_of(self, name: str) -> list[str]:
        runs = self.runs_of(name)
        assert len(runs) == 1, runs
        return runs[0]

    def builds(self) -> list[list[str]]:
        return [call for call in self.calls() if call[0] == "build"]

    def token(self) -> str:
        return read_token(str(self.place(sidecar.TOKEN_FILE)))

    def runs_as_started(self, monkeypatch: pytest.MonkeyPatch, port: int) -> None:
        """The dashboard runs, as it would be started now, published on a
        port."""
        config = sidecar.Started.now(self.host, IMAGE).config
        labels = {SIDECAR_CONFIG_LABEL: config, sidecar.PORT_LABEL: str(port)}
        monkeypatch.setenv("FAKE_RUNNING", DASHBOARD)
        monkeypatch.setenv("FAKE_LABELS", json.dumps({DASHBOARD: labels}))

    def way_in(self, said: str, port: str) -> str:
        """The code of the one address something said, of the port."""
        return self.code_at(f"http://{sidecar.ADDRESS_NAME}:{port}", said)

    def code_at(self, site: str, said: str) -> str:
        """The code of the one address of a site something said."""
        head = f"{site}/?code="
        assert said.count(head) == 1, said
        code = said.split(head)[1][:43]
        assert CODE.fullmatch(code)
        return code

    def have(self, image: sidecar.DashboardImage, *, foreground: bool) -> bool:
        with open(self.work / "build.log", "a") as out:
            return sidecar._have_image(self.host, image, out, foreground=foreground)

    def images_env(self, monkeypatch: pytest.MonkeyPatch, *tags: str) -> None:
        """Docker has images of these tags, each labelled as the
        dashboard's are."""
        images = [
            {
                "id": f"sha256:{number:064x}",
                "tags": [tag],
                "labels": {sidecar.IMAGE_LABEL: tag},
            }
            for number, tag in enumerate(tags, 1)
        ]
        monkeypatch.setenv("FAKE_IMAGES", json.dumps(images))


class ImageTest(DashboardTest):
    def test_the_context_is_the_dockerfile_its_lock_and_the_package(self):
        files = sidecar.DashboardImage.of_checkout().files
        assert {"Dockerfile", "requirements.txt"} <= set(files)
        assert "claude_airlock/dashboard/web/factory.py" in files
        assert "claude_airlock/dashboard/static/index.html" in files
        assert all(
            name.startswith("claude_airlock/")
            for name in set(files)
            - {
                "Dockerfile",
                "requirements.txt",
            }
        )

    def test_nothing_compiled_hidden_or_linked_is_built_in(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A link a session planted in the checkout would bake a file of
        # the user's into the image
        package = self.work / "checkout" / "claude_airlock"
        (package / "__pycache__").mkdir(parents=True)
        (package / "__pycache__" / "kept.cpython-313.pyc").write_bytes(b"\0")
        (package / "kept.py").write_text("ANSWER = 42\n")
        (package / ".hidden").write_text("")
        (package / "secret.py").symlink_to(self.home / ".claude" / "CLAUDE.md")
        (package / "linked").symlink_to(self.home / ".claude", target_is_directory=True)
        monkeypatch.setattr(sidecar, "PACKAGE", package)
        files = sidecar.DashboardImage.of_checkout().files
        kept = f"{package.name}/kept.py"
        assert sorted(files) == ["Dockerfile", kept, "requirements.txt"]

    @pytest.mark.parametrize("linked", sidecar.IMAGE_FILES)
    def test_the_dockerfile_and_the_lock_are_read_through_no_link(
        self, linked: str, monkeypatch: pytest.MonkeyPatch
    ):
        # A session that writes the checkout leaves a link to a file of
        # the user's, for it to be built into the image
        directory = self.work / "docker" / "dashboard"
        directory.mkdir(parents=True)
        key = self.home / "key"
        key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
        for name in sidecar.IMAGE_FILES:
            if name == linked:
                (directory / name).symlink_to(key)
            else:
                (directory / name).write_text("FROM scratch\n")
        monkeypatch.setattr(sidecar, "IMAGE_DIR", directory)
        with pytest.raises(Fatal, match=f"{linked}, which is not there as a plain"):
            sidecar.DashboardImage.of_checkout()

    def test_no_pipe_left_in_the_package_holds_the_build_up(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        package = self.work / "checkout" / "claude_airlock"
        package.mkdir(parents=True)
        (package / "kept.py").write_text("ANSWER = 42\n")
        os.mkfifo(package / "pipe.py")
        monkeypatch.setattr(sidecar, "PACKAGE", package)
        files = sidecar.DashboardImage.of_checkout().files
        assert f"{package.name}/kept.py" in files
        assert f"{package.name}/pipe.py" not in files

    def test_the_tag_is_of_every_file_and_where_it_is(self):
        tags = {
            sidecar.DashboardImage(files).tag
            for files in (
                {"a": b"bc"},
                {"ab": b"c"},
                {"a": b"bd"},
                {"b": b"bc"},
                {"a": b"bc", "b": b""},
            )
        }
        assert len(tags) == 5
        assert all(tag.startswith(f"{sidecar.IMAGE}:") for tag in tags)
        assert sidecar.DashboardImage({"a": b"bc"}).tag in tags

    def test_built_when_docker_has_it_not(self):
        assert self.have(IMAGE, foreground=False)
        (build,) = self.builds()
        assert f"--tag={IMAGE.tag}" in build
        assert f"--label={sidecar.IMAGE_LABEL}={IMAGE.tag}" in build
        built = self.work / "out" / "claude_airlock" / "__init__.py"
        assert built.read_bytes() == IMAGE.files["claude_airlock/__init__.py"]
        # Read by the image's user, whatever the umask made of it
        assert stat.S_IMODE(built.stat().st_mode) == 0o644
        assert stat.S_IMODE(built.parent.stat().st_mode) == 0o755

    def test_not_built_when_docker_has_it(self, monkeypatch: pytest.MonkeyPatch):
        self.images_env(monkeypatch, IMAGE.tag)
        assert self.have(IMAGE, foreground=False)
        assert self.builds() == []

    def test_a_failed_build_waits_an_hour_in_the_background(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("FAKE_BUILD_FAILS", "1")
        assert not self.have(IMAGE, foreground=False)
        assert not self.have(IMAGE, foreground=False)
        assert len(self.builds()) == 1
        # Another checkout is tried at once
        other = sidecar.DashboardImage({**IMAGE.files, "Dockerfile": b"FROM other\n"})
        assert not self.have(other, foreground=False)
        assert len(self.builds()) == 2
        # And so is the same an hour on
        failed = self.place(sidecar.FAILED)
        long_ago = time.time() - sidecar.RETRY_SECONDS - 1
        os.utime(failed, (long_ago, long_ago))
        assert not self.have(other, foreground=False)
        assert len(self.builds()) == 3

    def test_dashboard_builds_at_once_and_says_so(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        monkeypatch.setenv("FAKE_BUILD_FAILS", "1")
        assert not self.have(IMAGE, foreground=False)
        assert not self.have(IMAGE, foreground=True)
        assert len(self.builds()) == 2
        assert f"building the dashboard's image {IMAGE.tag}" in capsys.readouterr().err
        # Its failure holds the background off too, until it builds
        monkeypatch.delenv("FAKE_BUILD_FAILS")
        assert not self.have(IMAGE, foreground=False)
        assert self.have(IMAGE, foreground=True)
        assert not self.place(sidecar.FAILED).exists()


class StartTest(DashboardTest):
    def test_started_for_a_launcher_that_wants_it(self):
        self.wanted()
        port = sidecar._brought_up(self.host, IMAGE)
        assert port is not None
        assert sidecar.PORT <= port < sidecar.PORT + sidecar.PORTS_TRIED
        run = self.run_of(DASHBOARD)
        assert run[-2:] == [IMAGE.tag, f"--port={port}"]
        assert f"--label={sidecar.PORT_LABEL}={port}" in run
        calls = self.calls()
        connect = ["network", "connect", sidecar.DASHBOARD_NET, DASHBOARD]
        assert calls.index(connect) > calls.index(run)

    def test_published_on_the_loopback_alone(self):
        self.wanted()
        port = sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        published = [arg for arg in run if arg.startswith(("--publish", "-p"))]
        assert published == [f"--publish=127.0.0.1:{port}:{sidecar.PORT}"]
        assert f"--network={sidecar.DASHBOARD_WEB}" in run

    def test_the_name_it_is_printed_with_is_one_it_answers(self):
        assert Access("A" * 43, sidecar.PORT).allowed_host(
            f"{sidecar.ADDRESS_NAME}:{sidecar.PORT}"
        )

    def test_told_the_address_it_is_reached_at_from_elsewhere(self):
        self.wanted()
        without = sidecar.Started.now(self.host, IMAGE)
        assert not [arg for arg in without.command if arg.startswith("--url")]
        sidecar._brought_up(self.host, IMAGE, chosen=Chosen(ELSEWHERE))
        run = self.run_of(DASHBOARD)
        assert run[run.index(IMAGE.tag) + 2 :] == [f"--url={ELSEWHERE}"]
        # One started without it, or with another, is started again
        now, other = (
            sidecar.Started.now(self.host, IMAGE, Chosen(url))
            for url in (ELSEWHERE, "https://other.tailnet.ts.net")
        )
        assert f"--label={SIDECAR_CONFIG_LABEL}={now.config}" in run
        assert len({without.config, now.config, other.config}) == 3
        # And has no key to the terminals, which it does not show
        assert not self.place(sidecar.TERMINAL_KEY_FILE).exists()

    def test_told_to_show_the_terminals_with_a_key_of_their_own(self):
        self.wanted()
        shown = Chosen(ELSEWHERE, terminal=True)
        sidecar._brought_up(self.host, IMAGE, chosen=shown)
        run = self.run_of(DASHBOARD)
        assert run[run.index(IMAGE.tag) + 2 :] == [f"--url={ELSEWHERE}", "--terminal"]
        kept = self.place(sidecar.TERMINAL_KEY_FILE)
        assert stat.S_IMODE(kept.stat().st_mode) == 0o600
        key = read_token(str(kept))
        assert key != self.token()
        # In no argument of the container, which docker inspect shows
        assert key not in str(run)
        # One started without them, or with another key, is started again
        now = sidecar.Started.now(self.host, IMAGE, shown)
        without = sidecar.Started.now(self.host, IMAGE, Chosen(ELSEWHERE))
        assert f"--label={SIDECAR_CONFIG_LABEL}={now.config}" in run
        kept.unlink()
        other = sidecar.Started.now(self.host, IMAGE, shown)
        assert len({without.config, now.config, other.config}) == 3

    def test_given_the_code_of_the_projects_where_the_user_has_it_shown(self):
        noted_start(self, "claude-proj")
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        assert not [arg for arg in self.run_of(DASHBOARD) if "/code" in arg]
        sidecar._brought_up(self.host, IMAGE, chosen=Chosen(code=True))
        run = self.runs_of(DASHBOARD)[-1]
        assert "--code=/code" in run[run.index(IMAGE.tag) :]
        mounted = f"--volume={self.project}:/code/{project_slug(str(self.project))}"
        assert f"{mounted}:ro,z" in run

    def test_what_is_said_of_the_code_behind_a_session_goes_to_the_log(
        self, capfd: pytest.CaptureFixture[str]
    ):
        # A file of secrets under a second name, which is warned of as it
        # is hidden: not into the session's terminal
        noted_start(self, "claude-proj")
        (self.project / ".env.hard").write_text("KEY=1\n")
        os.link(self.project / ".env.hard", self.project / "other")
        self.wanted()
        said: list[str] = []
        with warnings_to(said.append):
            sidecar._brought_up(self.host, IMAGE, chosen=Chosen(code=True))
        assert any("a hard link" in line for line in said)
        assert capfd.readouterr().err == ""

    def test_confined(self):
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        for option in (
            f"--user={os.getuid()}:{os.getgid()}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            # No core of what holds the token and read the transcripts
            "--ulimit=core=0",
            # Not the daemon's 1024 soft, which a session's records can
            # take up with the connections
            f"--ulimit=nofile={sidecar.DASHBOARD_FILES}:{sidecar.DASHBOARD_FILES}",
            f"--memory={sidecar.DASHBOARD_MEMORY}m",
            f"--memory-swap={sidecar.DASHBOARD_MEMORY}m",
            f"--pids-limit={sidecar.DASHBOARD_PIDS}",
            f"--restart=on-failure:{sidecar.RESTARTS}",
            "--log-opt=max-size=10m",
        ):
            assert option in run
        assert not [arg for arg in run if arg.startswith(("--cap-add", "--privileged"))]
        # Its image is built here: never asked of a registry by its name,
        # should it be removed since it was looked for. Its proxy's is
        # one of a registry, fetched by its digest
        assert [arg for arg in run if arg.startswith("--pull")] == ["--pull=never"]
        assert run.index("--pull=never") < run.index(IMAGE.tag)
        proxy = self.run_of(DOCKER)
        assert not [arg for arg in proxy if arg.startswith("--pull")]
        tmpfs = [arg for arg in run if arg.startswith("--tmpfs")]
        assert len(tmpfs) == 1
        assert tmpfs[0].startswith("--tmpfs=/tmp:")

    def test_reads_the_state_the_transcripts_and_the_config_read_only(self):
        self.transcripts.mkdir(parents=True)
        self.write_config("CLAUDE_AIRLOCK_NET_LOG=1")
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        volumes = [arg for arg in run if arg.startswith("--volume=")]
        assert volumes
        assert all(volume.endswith(":ro,z") for volume in volumes)
        for place in (
            self.state,
            self.home / ".claude" / "projects",
            self.home / ".config" / "claude-airlock",
        ):
            assert f"--volume={place}:{place}:ro,z" in volumes
        assert f"--env=HOME={self.home}" in run
        assert f"--env=XDG_STATE_HOME={self.home / '.local' / 'state'}" in run

    def synced_transcripts(self) -> Path:
        """~/.claude/projects kept as a link into a directory a session
        was given, on a synced disk: where the link leads."""
        synced = self.home / "sync"
        kept = synced / "claude-projects"
        kept.mkdir(parents=True)
        (self.home / ".claude" / "projects").symlink_to(kept)
        Remembered(written=(WrittenDir.given(str(synced)),)).save(self.host)
        return kept

    def volumes(self) -> list[str]:
        run = self.runs_of(DASHBOARD)[-1]
        return [arg for arg in run if arg.startswith("--volume=")]

    def test_transcripts_kept_as_a_link_into_a_synced_directory_are_read(self):
        self.synced_transcripts()
        said: list[str] = []
        self.wanted()
        with warnings_to(said.append):
            sidecar._brought_up(self.host, IMAGE)
        projects = self.home / ".claude" / "projects"
        assert f"--volume={projects}:{projects}:ro,z" in self.volumes()
        assert said == []

    def test_a_place_a_session_led_elsewhere_is_left_out_and_said(self):
        # The session given the synced directory moved the transcripts
        # aside and left a link to the user's keys in their place: its
        # own launch refuses that, and so does the dashboard's
        kept = self.synced_transcripts()
        keys = self.home / ".ssh"
        keys.mkdir()
        (keys / "id_ed25519").write_text("a key\n")
        kept.rename(kept.with_name("moved"))
        kept.symlink_to(keys)
        said: list[str] = []
        self.wanted()
        with warnings_to(said.append):
            assert sidecar._brought_up(self.host, IMAGE) is not None
        projects = self.home / ".claude" / "projects"
        assert not [arg for arg in self.volumes() if ".claude" in arg or ".ssh" in arg]
        assert f"--volume={self.state}:{self.state}:ro,z" in self.volumes()
        (line,) = said
        assert line.startswith(f"the dashboard is not given {projects}: it is, or")
        assert f"a link out of {self.home / 'sync'}" in line

    def test_a_state_directory_that_is_kept_back_starts_no_dashboard(self):
        keys = self.home / ".ssh"
        keys.mkdir()
        self.state.parent.mkdir(parents=True)
        self.state.symlink_to(keys)
        self.wanted()
        with pytest.raises(Fatal, match=f"the dashboard is not given {self.state}: "):
            sidecar._brought_up(self.host, IMAGE)
        assert self.runs_of(DASHBOARD) == []

    def test_reads_the_proxys_log_read_only_once_its_volume_is_there(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.wanted()
        before = sidecar.Started.now(self.host, IMAGE)
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        # Not made by the dashboard: the proxy would be started with it
        assert not [arg for arg in run if arg.startswith(("--mount", "--group-add"))]
        assert not [arg for arg in run if arg.startswith("--proxy-log")]
        assert not [c for c in self.calls() if c[:2] == ["volume", "create"]]
        monkeypatch.setenv("FAKE_VOLUMES", EGRESS_LOG_VOLUME)
        after = sidecar.Started.now(self.host, IMAGE)
        # One started before is started again by the next session
        assert after.config != before.config
        sidecar._start(self.host, after)
        run = self.runs_of(DASHBOARD)[-1]
        image = run.index(IMAGE.tag)
        mount = f"type=volume,src={EGRESS_LOG_VOLUME},dst={EGRESS_LOG_DIR}"
        assert f"--mount={mount},readonly,volume-nocopy" in run[:image]
        assert f"--group-add={SQUID_GROUP}" in run[:image]
        assert run[image + 2 :] == [f"--proxy-log={EGRESS_ACCESS_LOG}"]
        # In its group, as no one else: its user is the user still
        assert f"--user={os.getuid()}:{os.getgid()}" in run[:image]

    # The directories of the state directory it is kept from, by name
    COVERED = (
        "agents",
        "api-drop",
        "asked-hosts",
        "checks",
        "gvisor",
        "history",
        "home",
        "line-mode-copy",
        "line-mode-history",
        "names",
        "pending-checks",
        "proxies",
        "proxy-files",
        "tmux",
        "watcher-files",
    )

    def test_what_it_is_kept_from_is_covered(self):
        # What a session's secrets would be reached through (sockets, the
        # sandbox's login, what is typed and copied in line mode), and
        # what it has no need of
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        empty = self.place(sidecar.EMPTY)
        over = f"--volume={empty}:"
        covered = [arg.removeprefix(over) for arg in run if arg.startswith(over)]
        assert covered == [f"{self.state / name}:ro,z" for name in self.COVERED]
        for name in self.COVERED:
            # Made for docker to mount on, as the launcher makes it: for
            # the user alone, but for the one the egress proxy gets into
            mode = stat.S_IMODE(os.stat(self.state / name).st_mode)
            assert mode == (0o755 if name == "asked-hosts" else 0o700), name
        assert list(empty.iterdir()) == []

    def test_what_is_covered_is_what_the_state_directory_says(self):
        assert sidecar._covered(self.host) == self.host.state.covered()
        assert [os.path.basename(path) for path in self.host.state.covered()] == list(
            self.COVERED
        )

    def test_reaches_docker_through_its_own_proxy_alone(self):
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        assert f"--env=DOCKER_HOST=tcp://{DOCKER}:2375" in run
        assert not [arg for arg in run if "docker.sock" in arg]
        proxy = self.run_of(DOCKER)
        assert f"--network={sidecar.DASHBOARD_NET}" in proxy
        assert not [arg for arg in proxy if arg.startswith("--publish")]
        rules = (Path(sidecar.DOCKERFILE_DIR) / sidecar.PROXY_RULES).read_bytes()
        copies = [
            Path(arg.removeprefix("--volume=").split(":")[0])
            for arg in proxy
            if arg.startswith(f"--volume={self.state}/")
        ]
        assert [copy.read_bytes() for copy in copies] == [rules]
        created = [c for c in self.calls() if c[:2] == ["network", "create"]]
        internal = next(c for c in created if c[-1] == sidecar.DASHBOARD_NET)
        assert "--internal" in internal
        web = next(c for c in created if c[-1] == sidecar.DASHBOARD_WEB)
        assert "--internal" not in web

    def test_without_a_docker_socket_it_has_no_proxy(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(sidecar, "DOCKER_SOCK", str(self.home / "none"))
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        run = self.run_of(DASHBOARD)
        assert not [arg for arg in run if arg.startswith("--env=DOCKER_HOST")]
        assert self.runs_of(DOCKER) == []
        assert ["rm", "--force", DOCKER] in self.calls()

    def test_its_token_is_made_once_for_the_user_alone(self):
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        token = self.place(sidecar.TOKEN_FILE)
        assert TOKEN.fullmatch(read_token(str(token)))
        assert stat.S_IMODE(token.stat().st_mode) == 0o600
        kept = token.read_text()
        sidecar._start(self.host, sidecar.Started.now(self.host, IMAGE))
        assert token.read_text() == kept
        assert [p.name for p in token.parent.iterdir() if p.name.startswith(".")] == []

    def test_not_started_again_when_it_runs_as_it_would_be(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Also by the launcher that is first to ask, with no state
        # directory yet: what it reads does not depend on who made it
        assert not self.state.exists()
        self.runs_as_started(monkeypatch, 29483)
        self.wanted()
        assert sidecar._brought_up(self.host, IMAGE) == 29483
        assert [c for c in self.calls() if c[0] in ("run", "rm")] == []

    def test_started_again_when_it_read_another_key_than_the_one_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # It would refuse the key every address then leads to: one whose
        # file was removed, or emptied, is made anew by the next start
        self.runs_as_started(monkeypatch, 29483)
        before = self.token()
        self.place(sidecar.TOKEN_FILE).unlink()
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        assert self.token() != before
        calls = self.calls()
        assert calls.index(["rm", "--force", DASHBOARD]) < calls.index(
            self.run_of(DASHBOARD)
        )

    def test_the_key_is_in_nothing_docker_is_given(self):
        # Not in a label, an argument or a variable, which docker inspect
        # shows, to a session with the Docker socket too
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        token = self.token()
        given = [arg for call in self.calls() for arg in call]
        assert not [arg for arg in given if token in arg]
        assert not [arg for arg in given if token_mark(token) in arg]
        started = sidecar.Started.now(self.host, IMAGE)
        assert token not in repr(started)
        assert f"--label={SIDECAR_CONFIG_LABEL}={started.config}" in given

    def test_started_again_from_another_checkout(self, monkeypatch: pytest.MonkeyPatch):
        labels = {SIDECAR_CONFIG_LABEL: "0" * 16, sidecar.PORT_LABEL: "29483"}
        monkeypatch.setenv("FAKE_RUNNING", DASHBOARD)
        monkeypatch.setenv("FAKE_LABELS", json.dumps({DASHBOARD: labels}))
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        calls = self.calls()
        run = self.run_of(DASHBOARD)
        assert calls.index(["rm", "--force", DASHBOARD]) < calls.index(run)

    def test_the_images_of_earlier_checkouts_go_but_for_the_latest(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Whatever order docker lists them in
        old, older, oldest = (f"{sidecar.IMAGE}:{n:016x}" for n in (3, 2, 1))
        images = [
            {
                "id": f"sha256:{number:064x}",
                "tags": [tag],
                "created": created,
                "labels": {sidecar.IMAGE_LABEL: tag},
            }
            for number, (tag, created) in enumerate(
                (
                    (older, "2026-12-08 09:00:00 +0000 UTC"),
                    (IMAGE.tag, "2026-12-10 09:00:00 +0000 UTC"),
                    (old, "2026-12-09 09:00:00 +0000 UTC"),
                    ("elsewhere:1", "2026-12-01 09:00:00 +0000 UTC"),
                    (oldest, "2026-12-07 09:00:00 +0000 UTC"),
                ),
                1,
            )
        ]
        monkeypatch.setenv("FAKE_IMAGES", json.dumps(images))
        self.wanted()
        sidecar._brought_up(self.host, IMAGE)
        removed = [call[2] for call in self.calls() if call[:2] == ["image", "rm"]]
        assert removed == [oldest, older]

    def test_two_checkouts_that_take_turns_keep_each_others_image(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Each removed the other's, to be built again at its next start
        other = sidecar.DashboardImage({**IMAGE.files, "Dockerfile": b"FROM other\n"})
        self.images_env(monkeypatch, IMAGE.tag, other.tag)
        self.wanted()
        for image in (IMAGE, other, IMAGE):
            sidecar._brought_up(self.host, image)
            assert self.runs_of(DASHBOARD)[-1][-2] == image.tag
        assert not [call for call in self.calls() if call[:2] == ["image", "rm"]]

    def test_not_started_when_nothing_wants_it(self):
        assert sidecar._brought_up(self.host, IMAGE) is None
        assert self.runs_of(DASHBOARD) == []

    def test_started_for_a_session_that_outlived_its_launcher(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("FAKE_SESSIONS", "claude-proj")
        assert sidecar._brought_up(self.host, IMAGE) is not None
        assert len(self.runs_of(DASHBOARD)) == 1


class PortTest(DashboardTest):
    def listening(self) -> int:
        """A port something listens on, held for the check."""
        taken = socket.socket()
        self.cleanup.callback(taken.close)
        taken.bind((sidecar.LOOPBACK, 0))
        taken.listen()
        return taken.getsockname()[1]

    def test_none_a_system_gives_out(self):
        # Below where Linux (32768) and macOS (49152) take the ports of
        # outgoing connections from, and none that takes root
        assert sidecar.PORT >= 1024
        assert sidecar.PORT + sidecar.PORTS_TRIED <= 32768

    def test_a_port_taken_is_passed_over(self, monkeypatch: pytest.MonkeyPatch):
        # For one after it, whichever: the next one may be taken too, by
        # a connection another check just closed
        taken = self.listening()
        monkeypatch.setattr(sidecar, "PORT", taken)
        assert taken < sidecar._free_port() < taken + sidecar.PORTS_TRIED

    def test_fatal_when_none_is_free(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(sidecar, "PORT", self.listening())
        monkeypatch.setattr(sidecar, "PORTS_TRIED", 1)
        with pytest.raises(Fatal, match="no port is free for the dashboard"):
            sidecar._free_port()


class LetGoTest(DashboardTest):
    def test_removed_with_the_last_session(self, monkeypatch: pytest.MonkeyPatch):
        # Its own container may still be listed as it ends
        self.left_behind(monkeypatch)
        monkeypatch.setenv("FAKE_SESSIONS", "claude-proj")
        sidecar.let_go(self.host, "claude-proj")
        assert [call for call in self.calls() if is_removal(call)] == REMOVED

    def test_no_more_is_asked_than_whether_it_is_there(self):
        # Every session asks as it ends, the short ones too
        sidecar.let_go(self.host, "claude-proj")
        assert self.calls() == [THERE]

    def test_nothing_is_asked_while_a_launcher_wants_it(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.left_behind(monkeypatch)
        self.wanted()
        sidecar.let_go(self.host)
        assert self.calls() == []

    def test_kept_while_another_session_runs(self, monkeypatch: pytest.MonkeyPatch):
        self.left_behind(monkeypatch)
        monkeypatch.setenv("FAKE_SESSIONS", "claude-proj claude-other")
        sidecar.let_go(self.host, "claude-proj")
        assert not [call for call in self.calls() if is_removal(call)]

    def test_kept_when_docker_does_not_say(self, monkeypatch: pytest.MonkeyPatch):
        self.left_behind(monkeypatch)
        monkeypatch.setenv("FAKE_SESSIONS_FAIL", "1")
        sidecar.let_go(self.host)
        assert not [call for call in self.calls() if is_removal(call)]

    def held_elsewhere(self) -> int:
        """Another launcher starts or removes the dashboard meanwhile."""
        return lock_file(os.path.join(self.host.state.made(), Lock.DASHBOARD.value))

    def test_one_being_started_is_waited_for_with_a_line_that_says_so(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        self.left_behind(monkeypatch)
        elsewhere = self.held_elsewhere()
        say = sidecar._say_let_go_waits

        def said_then_done() -> None:
            say()
            os.close(elsewhere)

        monkeypatch.setattr(sidecar, "_say_let_go_waits", said_then_done)
        sidecar.let_go(self.host)
        assert [call for call in self.calls() if is_removal(call)] == REMOVED
        said = capsys.readouterr().err
        assert said.startswith("claude-airlock: waiting for the dashboard, which is")
        assert f"{sidecar.LET_GO_SECONDS:.0f} seconds at the most" in said
        assert said.count("\n") == 1

    def test_one_being_started_for_long_holds_no_end_up(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        # A start can take minutes, an image fetched first
        self.left_behind(monkeypatch)
        self.cleanup.callback(os.close, self.held_elsewhere())
        monkeypatch.setattr(sidecar, "LET_GO_SECONDS", 0.3)
        sidecar.let_go(self.host)
        assert self.calls() == []
        assert "waiting for the dashboard" in capsys.readouterr().err

    def test_a_terminal_that_is_gone_does_not_keep_it_from_being_let_go(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.left_behind(monkeypatch)
        elsewhere = self.held_elsewhere()

        def gone(message: str) -> None:
            os.close(elsewhere)
            raise UserLeft(message)

        monkeypatch.setattr(sidecar, "warn", gone)
        sidecar.let_go(self.host)
        assert [call for call in self.calls() if is_removal(call)] == REMOVED

    @pytest.mark.parametrize("left", NETWORKS)
    def test_a_network_left_alone_is_removed_too(
        self, left: str, monkeypatch: pytest.MonkeyPatch
    ):
        # Of a start that failed before a container was there
        monkeypatch.setenv(
            "FAKE_NETWORKS", networks_env((left, "", ""))["FAKE_NETWORKS"]
        )
        sidecar.let_go(self.host)
        assert [call for call in self.calls() if is_removal(call)] == REMOVED


class HeldTest(DashboardTest):
    def test_neither_wanted_nor_started_when_switched_off(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(sidecar, "_bring_up", pytest.fail)
        with sidecar.dashboard_held(
            Settings(dashboard=DashboardRuns.OFF), self.host, "claude-p"
        ):
            assert not sidecar._held(self.host)
            assert self.calls() == []
        assert self.calls() == [THERE]

    def test_one_nobody_holds_is_removed_as_a_session_without_it_ends(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # What a --dashboard that was killed left, its proxy with the
        # Docker socket: where the sessions run without the dashboard,
        # nothing else removes it
        self.left_behind(monkeypatch)
        monkeypatch.setattr(sidecar, "_bring_up", pytest.fail)
        with sidecar.dashboard_held(
            Settings(dashboard=DashboardRuns.OFF), self.host, "claude-p"
        ):
            assert self.calls() == []
        assert [call for call in self.calls() if is_removal(call)] == REMOVED

    def test_one_a_launcher_holds_is_kept_by_a_session_without_it(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.left_behind(monkeypatch)
        self.wanted()
        with sidecar.dashboard_held(
            Settings(dashboard=DashboardRuns.OFF), self.host, "claude-p"
        ):
            pass
        assert self.calls() == []

    def test_wanted_while_held_and_let_go_after(self, monkeypatch: pytest.MonkeyPatch):
        self.left_behind(monkeypatch)
        brought: queue.Queue[tuple[Host, Chosen]] = queue.Queue()
        monkeypatch.setattr(sidecar, "_bring_up", lambda *given: brought.put(given))
        monkeypatch.setattr(sidecar, "START_AFTER", 0.0)
        reached = Settings(dashboard_url=ELSEWHERE)
        with sidecar.dashboard_held(reached, self.host, "claude-p"):
            assert brought.get(timeout=10) == (self.host, Chosen(ELSEWHERE))
            assert sidecar._in_use(self.host)
            assert not [call for call in self.calls() if is_removal(call)]
        assert [call for call in self.calls() if is_removal(call)] == REMOVED

    def test_wanted_while_held_and_left_up_after_when_always(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.left_behind(monkeypatch)
        brought = threading.Event()
        monkeypatch.setattr(sidecar, "_bring_up", lambda *_: brought.set())
        monkeypatch.setattr(sidecar, "START_AFTER", 0.0)
        always = Settings(dashboard=DashboardRuns.ALWAYS)
        with sidecar.dashboard_held(always, self.host, "claude-p"):
            assert brought.wait(10)
            assert sidecar._held(self.host)
        # Not even asked whether it is there: nothing is removed
        assert self.calls() == []

    def test_a_session_over_at_once_starts_none(self, monkeypatch: pytest.MonkeyPatch):
        # A one-shot run would build it, start it and remove it at once
        brought: list[tuple[Host, str]] = []
        monkeypatch.setattr(sidecar, "_bring_up", lambda *given: brought.append(given))
        before = set(threading.enumerate())
        with sidecar.dashboard_held(Settings(), self.host, "claude-p"):
            assert sidecar._held(self.host)
            (waiting,) = set(threading.enumerate()) - before
        waiting.join(10)
        assert not waiting.is_alive()
        assert brought == []
        assert self.calls() == [THERE]

    def test_a_start_that_fails_is_logged(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("FAKE_BUILD_FAILS", "1")
        monkeypatch.setattr(sidecar.DashboardImage, "of_checkout", lambda: IMAGE)
        self.wanted()
        sidecar._bring_up(self.host)
        assert "failed to solve" in self.place(sidecar.LOG).read_text()
        monkeypatch.delenv("FAKE_BUILD_FAILS")
        monkeypatch.setattr(sidecar, "_free_port", self.no_port)
        os.unlink(self.place(sidecar.FAILED))
        sidecar._bring_up(self.host)
        logged = self.place(sidecar.LOG).read_text()
        assert "the dashboard was not started: no port" in logged
        assert stat.S_IMODE(self.place(sidecar.LOG).stat().st_mode) == 0o600

    @staticmethod
    def no_port() -> int:
        raise Fatal("no port is free for the dashboard")

    def bring_up(self, monkeypatch: pytest.MonkeyPatch) -> str:
        """Start it as a session does, the image there: what the log
        says of it."""
        monkeypatch.setattr(sidecar.DashboardImage, "of_checkout", lambda: IMAGE)
        self.images_env(monkeypatch, IMAGE.tag)
        self.wanted()
        sidecar._bring_up(self.host)
        return self.place(sidecar.LOG).read_text()

    def test_what_docker_says_of_a_start_goes_to_the_log_alone(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        # The session's terminal is the launcher's error output: docker's
        # progress written there would land in Claude's screen
        says = {DOCKER: {"says": FETCHED}, DASHBOARD: {"says": TAKEN, "status": 125}}
        monkeypatch.setenv("FAKE_DETACHED", json.dumps(says))
        logged = self.bring_up(monkeypatch)
        assert capfd.readouterr() == ("", "")
        assert len(self.runs_of(DOCKER)) == len(self.runs_of(DASHBOARD)) == 1
        # Why it failed, in docker's own words, before what came of it
        assert logged.index(FETCHED) < logged.index(TAKEN)
        assert logged.index(TAKEN) < logged.index("the dashboard was not started:")

    def test_a_proxy_that_is_slow_to_start_is_said_in_the_log_alone(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        monkeypatch.setattr(shared_proxy, "LISTEN_TIMEOUT", 0)
        monkeypatch.setattr(shared_proxy, "docker_refused", lambda *_: "refused")
        logged = self.bring_up(monkeypatch)
        assert f"{DOCKER} is slow to start" in logged
        assert capfd.readouterr() == ("", "")

    def test_what_a_start_is_not_given_is_said_in_the_log_alone(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        projects = self.home / ".claude" / "projects"
        projects.symlink_to(self.home / ".ssh")
        (self.home / ".ssh").mkdir()
        logged = self.bring_up(monkeypatch)
        assert capfd.readouterr() == ("", "")
        assert f"the dashboard is not given {projects}: " in logged
        assert len(self.runs_of(DASHBOARD)) == 1

    def test_a_docker_that_does_not_answer_a_start_is_said_in_the_log_alone(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        its_kind = docker.patience

        def short_for_the_one(args: tuple[str, ...]) -> float:
            return 0.3 if args[:2] == ("network", "create") else its_kind(args)

        monkeypatch.setattr(docker, "patience", short_for_the_one)
        monkeypatch.setenv("FAKE_HANGS", "network create")
        # No network is there once asked for: the fake would take the
        # call that hung for one that made it
        monkeypatch.delenv("FAKE_NETWORKS")
        logged = self.bring_up(monkeypatch)
        assert capfd.readouterr() == ("", "")
        assert "docker network create did not end within 0 seconds" in logged
        assert f"{sidecar.DASHBOARD_NET} was not made" in logged
        assert self.runs_of(DASHBOARD) == []


class Interrupted:
    """What --dashboard waits on, interrupted at once as by Ctrl-C."""

    def wait(self) -> None:
        raise KeyboardInterrupt


def handled_signal(number: int) -> None:
    """Send this process a signal, as a kill or a terminal that is gone
    does, once it is handled: unhandled it would end the tests."""
    assert signal.getsignal(number) not in (signal.SIG_DFL, signal.SIG_IGN)
    signal.raise_signal(number)


class Signalled:
    """What --dashboard waits on, ended at once by a signal to it."""

    def __init__(self, number: int) -> None:
        self.number = number

    def wait(self) -> None:
        handled_signal(self.number)
        pytest.fail("the signal did not end the wait")


def never() -> None:
    pytest.fail("--dashboard --url waited")


class CommandTest(DashboardTest):
    @pytest.fixture(autouse=True)
    def interrupted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sidecar.DashboardImage, "of_checkout", lambda: IMAGE)
        monkeypatch.setattr(sidecar, "_answering", lambda port: True)
        monkeypatch.setattr(
            sidecar, "threading", SimpleNamespace(Event=Interrupted, Thread=None)
        )

    def test_prints_the_way_in_and_lets_go_on_ctrl_c(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        assert sidecar.dashboard(Settings(), self.host, []) == 0
        port = self.run_of(DASHBOARD)[-1].removeprefix("--port=")
        out, said = capfd.readouterr()
        # A code of one use, as the dashboard takes it, never the key:
        # the arguments of a browser are every user's to read
        codes = Codes(str(self.place(sidecar.CODES)))
        code = self.way_in(said, port)
        assert codes.take(code)
        assert not codes.take(code)
        assert self.token() not in out + said
        assert stat.S_IMODE(self.place(sidecar.CODES).stat().st_mode) == 0o700
        calls = self.calls()
        removals = [n for n, call in enumerate(calls) if is_removal(call)]
        assert [calls[n] for n in removals[-4:]] == REMOVED
        assert removals[-4] > calls.index(self.run_of(DASHBOARD))

    def test_left_up_on_ctrl_c_when_always(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        always = Settings(dashboard=DashboardRuns.ALWAYS)
        assert sidecar.dashboard(always, self.host, []) == 0
        assert self.runs_of(DASHBOARD)
        said = capfd.readouterr().err
        assert "It stays up after the last session, as CLAUDE_AIRLOCK_DASHBOARD" in said
        assert "letting go" not in said
        calls = self.calls()
        started = calls.index(self.run_of(DASHBOARD))
        assert THERE not in calls[started:]
        assert not [call for call in calls[started:] if is_removal(call)]

    def test_what_it_is_not_given_is_said_to_whoever_asked_for_it(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        projects = self.home / ".claude" / "projects"
        projects.symlink_to(self.home / ".ssh")
        (self.home / ".ssh").mkdir()
        assert sidecar.dashboard(Settings(), self.host, []) == 0
        said = capfd.readouterr().err
        assert f"claude-airlock: the dashboard is not given {projects}: " in said
        assert not [arg for arg in self.run_of(DASHBOARD) if ".ssh" in arg]

    def test_a_build_that_fails_is_fatal_and_lets_go(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("FAKE_BUILD_FAILS", "1")
        with pytest.raises(Fatal, match="image was not built"):
            sidecar.dashboard(Settings(), self.host, [])
        assert self.runs_of(DASHBOARD) == []
        # Nothing of it is there to remove
        assert self.calls()[-1] == THERE
        assert not [call for call in self.calls() if is_removal(call)]

    @pytest.mark.parametrize("kept", [b"", b"short\n", b"\xff" * 43])
    def test_a_key_that_does_not_read_is_made_anew(
        self, kept: bytes, monkeypatch: pytest.MonkeyPatch
    ):
        # A file the power left empty kept every dashboard from starting
        self.images_env(monkeypatch, IMAGE.tag)
        token = self.place(sidecar.TOKEN_FILE)
        token.write_bytes(kept)
        assert sidecar.dashboard(Settings(), self.host, []) == 0
        assert TOKEN.fullmatch(read_token(str(token)))
        assert len(self.runs_of(DASHBOARD)) == 1

    def test_a_key_that_cannot_be_kept_is_fatal_by_its_file(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        token = self.place(sidecar.TOKEN_FILE)
        token.mkdir()
        with pytest.raises(Fatal, match=f"key cannot be kept in {token}: "):
            sidecar.dashboard(Settings(), self.host, [])
        # Before anything of it is started
        assert [call for call in self.calls() if call[0] in ("run", "network")] == [
            THERE
        ]

    @pytest.mark.parametrize("number", END_SIGNALS, ids=lambda number: number.name)
    def test_a_kill_or_a_terminal_gone_lets_go_as_ctrl_c_does(
        self, number: int, monkeypatch: pytest.MonkeyPatch
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        monkeypatch.setattr(
            sidecar, "threading", SimpleNamespace(Event=lambda: Signalled(number))
        )
        before = signal.getsignal(number)
        assert sidecar.dashboard(Settings(), self.host, []) == 128 + number
        assert signal.getsignal(number) == before
        calls = self.calls()
        removals = [n for n, call in enumerate(calls) if is_removal(call)]
        assert [calls[n] for n in removals[-4:]] == REMOVED
        assert removals[-4] > calls.index(self.run_of(DASHBOARD))

    def test_a_kill_as_it_lets_go_does_not_cut_that_short(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        let_go = sidecar.let_go

        def killed_first(host: Host, own: str = "") -> None:
            handled_signal(signal.SIGTERM)
            let_go(host, own)

        monkeypatch.setattr(sidecar, "let_go", killed_first)
        assert sidecar.dashboard(Settings(), self.host, []) == 128 + signal.SIGTERM
        assert [call for call in self.calls() if is_removal(call)][-4:] == REMOVED

    def test_a_second_ctrl_c_as_it_lets_go_does_not_cut_that_short(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        # It would leave the proxy, with the Docker socket, and the networks
        self.images_env(monkeypatch, IMAGE.tag)
        let_go = sidecar.let_go
        before = signal.getsignal(signal.SIGINT)

        def pressed_again_first(host: Host, own: str = "") -> None:
            try:
                signal.raise_signal(signal.SIGINT)
            except KeyboardInterrupt:
                pytest.fail("Ctrl-C was not held as --dashboard let go")
            let_go(host, own)

        monkeypatch.setattr(sidecar, "let_go", pressed_again_first)
        assert sidecar.dashboard(Settings(), self.host, []) == 0
        assert signal.getsignal(signal.SIGINT) == before
        assert [call for call in self.calls() if is_removal(call)][-4:] == REMOVED
        # Said, for the removals not to be taken for a hang
        said = capfd.readouterr().err
        assert said.endswith("claude-airlock: letting go of the dashboard\n")

    def test_the_first_ctrl_c_ends_what_it_does_and_the_next_is_held(self):
        ending = sidecar._Ending()
        before = signal.getsignal(signal.SIGINT)
        with ending.handled():
            with pytest.raises(KeyboardInterrupt):
                signal.raise_signal(signal.SIGINT)
            signal.raise_signal(signal.SIGINT)
        assert signal.getsignal(signal.SIGINT) == before
        assert ending.status == 0

    def test_url_prints_the_way_in_alone_and_leaves_it_to_the_sessions(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        monkeypatch.setattr(sidecar, "threading", SimpleNamespace(Event=never))
        self.wanted()
        assert sidecar.dashboard(Settings(), self.host, ["--url"]) == 0
        port = self.run_of(DASHBOARD)[-1].removeprefix("--port=")
        out, err = capfd.readouterr()
        code = self.way_in(out, port)
        assert out == f"http://{sidecar.ADDRESS_NAME}:{port}/?code={code}\n"
        assert Codes(str(self.place(sidecar.CODES))).take(code)
        assert self.token() not in out + err
        assert "lets one browser in, once and within 60 seconds" in err
        assert "letting go" not in err
        calls = self.calls()
        started = calls.index(self.run_of(DASHBOARD))
        assert not [call for call in calls[started:] if is_removal(call)]

    def test_an_address_from_elsewhere_is_printed_besides_the_one_here(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        reached = Settings(dashboard_url=ELSEWHERE)
        assert sidecar.dashboard(reached, self.host, []) == 0
        run = self.run_of(DASHBOARD)
        assert run[-1] == f"--url={ELSEWHERE}"
        port = run[-2].removeprefix("--port=")
        said = capfd.readouterr().err
        # Each with a code of its own: both browsers get in
        codes = Codes(str(self.place(sidecar.CODES)))
        assert codes.take(self.way_in(said, port))
        assert codes.take(self.code_at(ELSEWHERE, said))
        assert "Each address lets one browser in, once and within" in said
        assert "type into the sessions" not in said

    def test_an_address_that_lets_a_browser_type_is_printed_as_one(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        shown = Settings(dashboard_url=ELSEWHERE, dashboard_terminal=True)
        assert sidecar.dashboard(shown, self.host, []) == 0
        assert self.run_of(DASHBOARD)[-1] == "--terminal"
        said = capfd.readouterr().err
        assert "or elsewhere, to type into the sessions too:" in said
        assert read_token(str(self.place(sidecar.TERMINAL_KEY_FILE))) not in said

    def test_sessions_are_started_for_as_long_as_it_holds_the_dashboard_up(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        listened: list[list[str]] = []

        class Waited(Interrupted):
            def wait(waited) -> None:
                listened.append(launcher_sockets(self.host.state.starters_dir))
                super().wait()

        waiting = SimpleNamespace(Event=Waited, Thread=None)
        monkeypatch.setattr(sidecar, "threading", waiting)
        monkeypatch.setattr(starter, "found", "/usr/bin/{}".format)
        # On a Mac none is, whatever is asked for, see SessionsStartedTest
        on_linux = partial(starter.sessions_started, platform="linux")
        monkeypatch.setattr(sidecar, "sessions_started", on_linux)
        told = Settings(
            dashboard_url=ELSEWHERE, dashboard_terminal=True, dashboard_start=True
        )
        assert sidecar.dashboard(told, self.host, []) == 0
        assert self.run_of(DASHBOARD)[-2:] == ["--terminal", "--start"]
        assert "to start sessions and type into them too" in capfd.readouterr().err
        ((path,),) = listened
        assert not os.path.exists(path)

    def test_url_prints_the_address_from_elsewhere_alone(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        monkeypatch.setattr(sidecar, "threading", SimpleNamespace(Event=never))
        self.wanted()
        reached = Settings(dashboard_url=ELSEWHERE)
        assert sidecar.dashboard(reached, self.host, ["--url"]) == 0
        out = capfd.readouterr().out
        code = self.code_at(ELSEWHERE, out)
        assert out == f"{ELSEWHERE}/?code={code}\n"
        assert Codes(str(self.place(sidecar.CODES))).take(code)

    def test_url_is_refused_when_no_session_holds_it_up(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        # One that outlived its launcher has no launcher to let go of it
        monkeypatch.setenv("FAKE_SESSIONS", "claude-proj")
        with pytest.raises(Fatal, match="no session runs with the dashboard"):
            sidecar.dashboard(Settings(), self.host, ["--url"])
        assert self.calls() == []

    def test_url_starts_it_and_leaves_it_up_with_no_session_when_always(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        monkeypatch.setattr(sidecar, "threading", SimpleNamespace(Event=never))
        always = Settings(dashboard=DashboardRuns.ALWAYS)
        assert sidecar.dashboard(always, self.host, ["--url"]) == 0
        port = self.run_of(DASHBOARD)[-1].removeprefix("--port=")
        out, err = capfd.readouterr()
        assert (
            out
            == f"http://{sidecar.ADDRESS_NAME}:{port}/?code={self.way_in(out, port)}\n"
        )
        assert "It stays up after the last session" in err
        calls = self.calls()
        started = calls.index(self.run_of(DASHBOARD))
        assert not [call for call in calls[started:] if is_removal(call)]

    @pytest.mark.parametrize("args", [[], ["--url"], ["--new-key"]])
    def test_refused_in_a_sandbox_before_anything_is_tried(
        self, args: list[str], monkeypatch: pytest.MonkeyPatch
    ):
        # Its Docker starts no container: docker's own errors would follow
        self.images_env(monkeypatch, IMAGE.tag)
        self.wanted()
        monkeypatch.setenv(sidecar.IN_SANDBOX, "claude-proj")
        with pytest.raises(Fatal, match="this runs in a sandbox, .* on the host"):
            sidecar.dashboard(Settings(), self.host, args)
        assert self.calls() == []
        assert not self.place(sidecar.TOKEN_FILE).exists()

    def test_takes_no_argument_but_url_or_new_key(self):
        usage = r"usage: .* --dashboard \[--url \| --new-key\]"
        for args in (
            ["--port=1"],
            ["--url", "--url"],
            ["url"],
            ["--url", "--new-key"],
            ["--new-key", "--url"],
            ["--new-key=x"],
        ):
            with pytest.raises(Fatal, match=usage):
                sidecar.dashboard(Settings(), self.host, args)
        assert self.calls() == []
        assert not self.place(sidecar.TOKEN_FILE).exists()

    def test_new_key_makes_one_and_starts_the_dashboard_again_with_it(
        self, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
    ):
        # Under a dashboard that runs, held by a session: it read the key
        # before as it started, and would refuse the new one
        self.images_env(monkeypatch, IMAGE.tag)
        self.runs_as_started(monkeypatch, 29483)
        before = self.token()
        typed = made_token(str(self.place(sidecar.TERMINAL_KEY_FILE)))
        self.wanted()
        assert sidecar.dashboard(Settings(), self.host, ["--new-key"]) == 0
        after = self.token()
        assert TOKEN.fullmatch(after)
        assert after != before
        calls = self.calls()
        run = self.run_of(DASHBOARD)
        assert calls.index(["rm", "--force", DASHBOARD]) < calls.index(run)
        started = sidecar.Started.now(self.host, IMAGE)
        assert f"--label={SIDECAR_CONFIG_LABEL}={started.config}" in run
        out, said = capfd.readouterr()
        assert "the dashboard has a new key" in said
        code = self.way_in(said, run[-1].removeprefix("--port="))
        assert Codes(str(self.place(sidecar.CODES))).take(code)
        assert before not in out + said
        assert after not in out + said
        # The key to the terminals with it: what was signed in types no more
        assert read_token(str(self.place(sidecar.TERMINAL_KEY_FILE))) != typed
        # Held up as --dashboard holds it, and left to the session after
        assert not [call for call in calls if call[:2] == ["network", "rm"]]

    def test_an_address_that_cannot_be_made_is_fatal_by_where_its_code_is_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        self.images_env(monkeypatch, IMAGE.tag)
        codes = self.place(sidecar.CODES)
        codes.write_text("")
        with pytest.raises(Fatal, match=f"no code is kept in {codes}: "):
            sidecar.dashboard(Settings(), self.host, [])
        assert [call for call in self.calls() if is_removal(call)][-4:] == REMOVED


class LaunchTest(LauncherTest):
    """The dashboard as a session has it, through the launcher."""

    def images_env(self) -> dict[str, str]:
        tag = sidecar.DashboardImage.of_checkout().tag
        image = {"id": "sha256:" + "1" * 64, "tags": [tag], "labels": {}}
        return {"FAKE_IMAGES": json.dumps([image])}

    def test_none_with_it_switched_off(self):
        # But for the one question of whether one is there to remove
        calls = self.launch(**self.images_env()).calls
        named = [call for call in calls if any(DASHBOARD in arg for arg in call)]
        assert named == [THERE]

    def test_url_is_refused_with_no_session_to_hold_it_up(self):
        result = self.launch("--dashboard", "--url", **self.images_env())
        assert result.status == 1
        assert "no session runs with the dashboard to hold it up" in result.stderr
        assert result.calls == []

    def test_refused_in_a_sandbox(self):
        result = self.launch("--dashboard", CLAUDE_AIRLOCK_SANDBOX="claude-proj")
        assert result.status == 1
        assert "this runs in a sandbox, whose Docker starts no dashboard" in (
            result.stderr
        )
        assert result.calls == []

    def test_its_options_are_one_at_a_time(self):
        result = self.launch("--dashboard", "--new-key", "--url")
        assert result.status == 1
        assert "usage: claude-airlock --dashboard [--url | --new-key]" in result.stderr
        assert result.calls == []
        assert not (self.state / "dashboard" / sidecar.TOKEN_FILE).exists()

    def test_a_session_over_at_once_asks_no_more_than_whether_one_is_there(self):
        # A one-shot run neither builds, starts nor removes one
        result = self.launch("-p", "hi", CLAUDE_AIRLOCK_DASHBOARD="1")
        assert result.status == 0, result.stderr
        named = [c for c in result.calls if any(DASHBOARD in arg for arg in c)]
        assert named == [THERE]

    @pytest.mark.parametrize("setting", ["0", "1"])
    def test_one_nobody_holds_is_removed_once_a_session_is_over(self, setting: str):
        # Whatever the session's own setting: one left by a --dashboard
        # that was killed is not left for good
        result = self.launch(
            CLAUDE_AIRLOCK_DASHBOARD=setting, **self.images_env(), **networks(left=True)
        )
        assert result.status == 0, result.stderr
        calls = result.calls
        assert [call for call in calls if is_removal(call)] == REMOVED
        assert not [call for call in calls if call[0] == "run" and DASHBOARD in call[2]]

    def test_one_left_up_is_not_removed_once_a_session_is_over_when_always(self):
        result = self.launch(
            CLAUDE_AIRLOCK_DASHBOARD="always",
            **self.images_env(),
            **networks(left=True),
        )
        assert result.status == 0, result.stderr
        assert not [call for call in result.calls if is_removal(call)]
        assert THERE not in result.calls

    def test_let_go_of_last_once_what_the_session_left_is_checked(self):
        # It may wait for a launcher that starts the dashboard, which
        # the check must not wait for
        result = self.launch(**networks(left=True))
        assert result.status == 0, result.stderr
        calls = result.calls
        gone = ["ps", "--all", "--filter=name=claude-proj", "--format={{.Names}}"]
        checked = max(n for n, call in enumerate(calls) if call == gone)
        assert calls.index(THERE) > checked
        assert [call for call in calls[checked:] if is_removal(call)] == REMOVED
