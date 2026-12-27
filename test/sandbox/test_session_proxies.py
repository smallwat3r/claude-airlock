#!/usr/bin/env python3
"""The egress proxy and the socket proxy of a session."""

from __future__ import annotations

import dataclasses
import os
import socket
import stat
import threading
import time
from pathlib import Path
from unittest import mock

import pytest
from harness import ROOT, LauncherTest, made_for, mounted_copy, networks_env

from claude_airlock import settings
from claude_airlock.sandbox.net import (
    egress_proxy,
    proxy_use,
    shared_proxy,
    socket_proxy,
)


class SharedProxyTest(LauncherTest):
    NAME = "claude-airlock-test-proxy"

    def proxy(self, files: dict[str, bytes]) -> shared_proxy.SharedProxy:
        return shared_proxy.SharedProxy(
            self.NAME, "a-net", "an-image", files, 64, ("true",)
        )

    def start(self, files: dict[str, bytes]) -> list[str]:
        proxy = self.proxy(files)
        proxy.start(self.host)
        sidecar = [call for call in self.calls() if call[0] == "run"][-1]
        assert f"--label=claude-airlock.config={proxy.config}" in sidecar
        return sidecar

    def test_what_a_proxy_is_started_from_is_told_by_its_config(self):
        proxy = self.proxy({"/etc/one.conf": b"one"})
        others = [
            dataclasses.replace(proxy, image="another-image"),
            dataclasses.replace(proxy, files={"/etc/one.conf": b"edited"}),
            # The same rules, read from another place
            dataclasses.replace(proxy, files={"/etc/two.conf": b"one"}),
            dataclasses.replace(proxy, options=("--env=A=1",)),
            # Confined otherwise, as a proxy of an earlier launcher was
            dataclasses.replace(proxy, memory=128),
            dataclasses.replace(proxy, capabilities=("SETUID",)),
        ]
        configs = {proxy.config, *(other.config for other in others)}
        assert len(configs) == len(others) + 1
        # Not its network, it joins those of other sessions as it runs
        assert dataclasses.replace(proxy, network="b-net").config == proxy.config

    def test_a_proxy_is_confined_whatever_it_is(self):
        proxy = dataclasses.replace(self.proxy({}), capabilities=("SETUID",))
        proxy.start(self.host)
        sidecar = [call for call in self.calls() if call[0] == "run"][-1]
        image = sidecar.index("an-image")
        for option in (
            "--network=a-net",
            "--cap-drop=ALL",
            "--cap-add=SETUID",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--memory=64m",
            "--memory-swap=64m",
            "--pids-limit=512",
            "--ulimit=core=0",
            # What docker keeps of what it writes out, whatever the daemon's
            # default driver: a session has the socket proxy write a line
            # for each call it makes
            "--log-driver=json-file",
            "--log-opt=max-size=10m",
            "--log-opt=max-file=3",
        ):
            assert sidecar.index(option) < image, option
        assert sidecar.index("--cap-drop=ALL") < sidecar.index("--cap-add=SETUID")

    def test_a_proxy_started_is_waited_for_until_it_takes_connections(self):
        # Its container runs a moment before what it runs listens: a
        # session started sooner would have its first requests refused
        answers = iter(["connection refused", "connection refused", None])
        with (
            mock.patch.object(shared_proxy, "LISTEN_EVERY", 0),
            mock.patch.object(
                shared_proxy, "docker_refused", side_effect=lambda *_: next(answers)
            ) as probed,
        ):
            self.proxy({}).start(self.host)
        assert probed.call_args_list == 3 * [mock.call("exec", self.NAME, "true")]

    def test_a_proxy_that_does_not_take_connections_is_said_and_not_waited_on(
        self, capsys
    ):
        with (
            mock.patch.object(shared_proxy, "LISTEN_TIMEOUT", 0),
            mock.patch.object(
                shared_proxy, "docker_refused", return_value="connection refused"
            ),
        ):
            self.proxy({}).start(self.host)
        said = capsys.readouterr().err
        assert f"{self.NAME} is slow to start" in said
        assert "connection refused" in said

    def test_a_launcher_says_that_it_waits_for_another_at_the_proxies(self, capsys):
        # The other can fetch an image, and waits for a proxy: sessions
        # restored together sat silent behind the first
        def at_the_proxies() -> None:
            with proxy_use.sidecars_locked(self.host):
                pass

        other = threading.Thread(target=at_the_proxies)
        with proxy_use.sidecars_locked(self.host):
            assert capsys.readouterr().err == ""
            other.start()
            said, patience = "", time.monotonic() + 10
            while not said and time.monotonic() < patience:
                time.sleep(0.01)
                said = capsys.readouterr().err
        other.join(10)
        assert not other.is_alive()
        assert "waiting for another launcher to see to the proxies" in said

    def test_a_proxy_reads_copies_of_its_files_as_they_were_when_it_started(self):
        sidecar = self.start({"/etc/one.conf": b"one\n", "/etc/two": b"two\n"})
        one = mounted_copy(sidecar, "/etc/one.conf")
        two = mounted_copy(sidecar, "/etc/two")
        assert (one.read_bytes(), two.read_bytes()) == (b"one\n", b"two\n")
        assert one.parent == two.parent
        assert one.parent.parent == self.state / "proxy-files" / self.NAME
        # Read as the proxy's user, written to by nobody
        assert stat.S_IMODE(one.stat().st_mode) == 0o444
        # Before the image, each where the proxy reads it
        assert sidecar.index(f"--volume={one}:/etc/one.conf:ro,z") < sidecar.index(
            "an-image"
        )

    def test_a_proxy_started_anew_has_copies_of_its_own(self):
        first = mounted_copy(self.start({"/etc/one.conf": b"before"}), "/etc/one.conf")
        again = mounted_copy(self.start({"/etc/one.conf": b"after"}), "/etc/one.conf")
        assert again.parent != first.parent
        assert again.read_bytes() == b"after"
        # Those of the container it replaced go with it
        assert not first.parent.exists()
        assert list((self.state / "proxy-files" / self.NAME).iterdir()) == [
            again.parent
        ]


class EgressProxyTest:
    def test_a_session_holds_no_more_than_its_share_of_the_egress_proxy(self):
        # Every filtered session's way out: one that opens all it can
        # leaves the others three quarters of what the proxy can hold,
        # counting the other end of each connection, which lasts no
        # longer than it
        conf = (ROOT / "docker" / "squid.conf").read_text().splitlines()
        (most,) = (
            int(line.split()[1])
            for line in conf
            if line.startswith("client_ip_max_connections ")
        )
        # Squid takes one past the number, counted by client_db
        assert 0 < 2 * (most + 1) <= egress_proxy.SQUID_DESCRIPTORS // 4
        assert "client_db on" in conf
        assert "server_persistent_connections off" in conf


class SocketProxyTest(LauncherTest):
    """Called directly, the socket path is a constant of the socket_proxy module."""

    @pytest.fixture(autouse=True)
    def docker_socket(self, sandbox: None, unix_socket: str) -> None:
        # The checks need a socket file to exist, any will do
        self.cleanup.enter_context(
            mock.patch.object(socket_proxy, "DOCKER_SOCK", unix_socket)
        )

    def sidecar_for(self, mode: settings.SocketAccess) -> tuple[list[str], list[str]]:
        asked = settings.Settings(docker_socket=mode)
        socket_proxy.start_socket_proxy(asked, self.host, "claude-proj.net")
        args = socket_proxy.socket_proxy_args(asked)
        sidecars = [call for call in self.calls() if call[0] == "run"]
        assert len(sidecars) == 1
        return args, sidecars[0]

    @staticmethod
    def assert_no_allow_switch(sidecar: list[str]) -> None:
        """The rules are ours in both modes. The image's own CONTAINERS
        allows every GET under /containers, attach/ws among them, which
        writes to a container."""
        assert not [arg for arg in sidecar if arg.startswith("--env=")][1:]
        assert "--env=EVENTS=0" in sidecar

    def assert_rules(self, sidecar: list[str], name: str) -> None:
        """The sidecar reads a copy of the rules of the checkout, kept
        with the launcher's records: a session that can write the
        checkout does not change them under it."""
        rules = mounted_copy(sidecar, socket_proxy.RULES_TEMPLATE)
        assert rules.is_relative_to(self.state / "proxy-files")
        assert rules.read_bytes() == Path(settings.DOCKERFILE_DIR, name).read_bytes()

    def test_mode_1_uses_the_limited_sidecar(self):
        args, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert "--name=claude-airlock-ps-proxy" in sidecar
        self.assert_rules(sidecar, "docker-socket-proxy.cfg")
        self.assert_no_allow_switch(sidecar)
        assert "--env=DOCKER_HOST=tcp://claude-airlock-ps-proxy:2375" in args

    def test_mode_full_uses_its_own_sidecar_and_rules(self):
        args, sidecar = self.sidecar_for(settings.SocketAccess.FULL)
        assert "--name=claude-airlock-proxy" in sidecar
        self.assert_rules(sidecar, "docker-socket-proxy-full.cfg")
        self.assert_no_allow_switch(sidecar)
        assert "--env=DOCKER_HOST=tcp://claude-airlock-proxy:2375" in args

    def test_a_proxy_just_started_is_waited_for_until_it_takes_connections(self):
        # By what its image has, before the session makes its first call
        for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
            (self.work / "log").unlink(missing_ok=True)
            self.sidecar_for(mode)
            calls = self.calls()
            name = socket_proxy.SOCKET_PROXIES[mode].name
            started = next(i for i, call in enumerate(calls) if call[0] == "run")
            assert calls.index(["exec", name, *socket_proxy.PROXY_PROBE]) > started

    def test_the_socket_is_mounted_read_only(self):
        _, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert f"--volume={socket_proxy.DOCKER_SOCK}:/var/run/docker.sock:ro" in sidecar

    def test_the_proxy_holding_the_socket_has_no_capabilities_and_writes_little(
        self,
    ):
        # Root in its container, as its image runs it, with no capability
        # and a root filesystem it cannot write, but for where the config
        # is rendered from the rules
        for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
            (self.work / "log").unlink(missing_ok=True)
            _, sidecar = self.sidecar_for(mode)
            image = sidecar.index(socket_proxy.PROXY_IMAGE)
            for option in (
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--read-only",
                "--tmpfs=/tmp:size=1m",
                # Within what its rules let it hold
                "--memory=196m",
                "--memory-swap=196m",
            ):
                assert sidecar.index(option) < image, option
            assert not [arg for arg in sidecar if arg.startswith("--cap-add")]

    def test_the_proxy_is_bounded_by_what_its_rules_let_it_hold(self):
        for name in socket_proxy.PROXY_RULES.values():
            rules = Path(settings.DOCKERFILE_DIR, name).read_text().splitlines()
            assert f"    maxconn {socket_proxy.PROXY_CONNECTIONS}" in rules, name
            # Buffers of HAProxy's own size
            assert not [line for line in rules if "bufsize" in line], name

    def test_off_by_default(self):
        assert socket_proxy.socket_proxy_args(settings.Settings()) == []
        assert self.calls() == []

    def test_a_host_without_the_socket_is_said_to_give_no_docker(self, capsys):
        # Nothing there, then a file that is not a socket
        plain = self.work / "plain"
        plain.write_text("not a socket\n")
        for path in (self.work / "none", plain):
            with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(path)):
                for mode in (settings.SocketAccess.LIMITED, settings.SocketAccess.FULL):
                    asked = settings.Settings(docker_socket=mode)
                    socket_proxy.say_without_socket(asked)
                    said = capsys.readouterr().err
                    setting = f"CLAUDE_AIRLOCK_DOCKER_SOCKET={mode.value}"
                    assert f"{setting} gives this session no Docker" in said
                    # What the setting would need
                    assert f"the daemon's socket at {path}" in said
                    assert socket_proxy.socket_proxy_args(asked) == []

    def test_the_socket_is_looked_for_once_for_a_session(self):
        # A daemon restarted during a launch takes its socket away for a
        # moment: what asks meanwhile is told as what asked first was
        sock = self.work / "docker.sock"
        server = socket.socket(socket.AF_UNIX)
        self.cleanup.callback(server.close)
        server.bind(str(sock))
        asked = settings.Settings(docker_socket=settings.SocketAccess.LIMITED)
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(sock)):
            with socket_proxy.socket_decided():
                sock.unlink()
                assert socket_proxy.has_socket_proxy(asked)
                # Not asked for, it is none whatever was found
                assert not socket_proxy.has_socket_proxy(settings.Settings())
            # Outside a session, as it is now
            assert not socket_proxy.has_socket_proxy(asked)

    def test_nothing_is_said_of_a_socket_that_is_there_or_not_asked_for(self, capsys):
        for mode in settings.SocketAccess:
            socket_proxy.say_without_socket(settings.Settings(docker_socket=mode))
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", str(self.home / "none")):
            socket_proxy.say_without_socket(settings.Settings())
        assert capsys.readouterr().err == ""

    def test_a_proxy_is_on_the_networks_of_the_sessions_of_its_mode_alone(self):
        limited, full = settings.SocketAccess.LIMITED, settings.SocketAccess.FULL
        listed = networks_env(
            (*made_for("claude-a", socket=limited), "claude-a"),
            (*made_for("claude-b", filtered=True, socket=limited), "claude-b"),
            (*made_for("claude-c", filtered=True, socket=full), "claude-c"),
            (*made_for("claude-d", filtered=True), "claude-d"),
            ("claude-airlock-net-ps", "", "claude-old"),
            ("claude-airlock-open-net-full", "", "claude-old-2"),
            ("claude-airlock-open-net", "", "claude-old-3"),
        )
        with mock.patch.dict(os.environ, listed):
            _, sidecar = self.sidecar_for(limited)
        # Started on the network of the session that starts it, and put on
        # those of the other sessions of its mode, which keep their way to it
        assert "--network=claude-proj.net" in sidecar
        joined = [c[2] for c in self.calls() if c[:2] == ["network", "connect"]]
        assert joined == ["claude-a.net", "claude-b.net", "claude-airlock-net-ps"]
        # Started already, it joins the network of the session alone
        (self.work / "log").unlink()
        with (
            mock.patch.dict(os.environ, listed),
            mock.patch.object(shared_proxy.SharedProxy, "current", return_value=True),
        ):
            asked = settings.Settings(docker_socket=full)
            socket_proxy.start_socket_proxy(asked, self.host, "claude-proj.net")
        assert self.calls() == [
            ["network", "connect", "claude-proj.net", "claude-airlock-proxy"]
        ]

    def test_a_proxy_is_labelled_with_what_it_was_started_from(self):
        _, sidecar = self.sidecar_for(settings.SocketAccess.LIMITED)
        assert [
            arg for arg in sidecar if arg.startswith("--label=claude-airlock.config=")
        ]
