#!/usr/bin/env python3
"""The options of a session, from the environment and the config file."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from harness import (
    AGENT_SDK_ARGS,
    LAUNCHER,
    ROOT,
    LauncherTest,
    made_for,
    mounted_copy,
    mounts_host_sockets,
    networks_env,
)

from claude_airlock import settings
from claude_airlock.launcher import Launcher, process_started
from claude_airlock.recording import started
from claude_airlock.sandbox import session
from claude_airlock.sandbox.net import egress_proxy, networks

# What has docker keep the host off a network, see GATEWAY_MODES
ISOLATED = [
    f"--opt=com.docker.network.bridge.gateway_mode_ipv{version}=isolated"
    for version in (4, 6)
]


def made_networks(calls: list[list[str]], name: str) -> list[list[str]]:
    """The calls that made a network of a name."""
    return [c for c in calls if c[:2] == ["network", "create"] and c[-1] == name]


def labelled(made: list[str]) -> networks.SessionNetwork | None:
    """The network of the session a call made, as its label tells."""
    prefix = f"--label={networks.NETWORK_LABEL}="
    (label,) = [arg.removeprefix(prefix) for arg in made if arg.startswith(prefix)]
    return networks.SessionNetwork.from_label(made[-1], label)


def session_index(calls: list[list[str]]) -> int:
    """Where among the calls the session was started."""
    return next(i for i, c in enumerate(calls) if c[0] == "run" and "--detach" not in c)


class OptionsTest(LauncherTest):
    def test_a_python_that_is_too_old_is_said_to_be(self):
        # As an older Python would find it, before it reads the package
        older = (
            "import runpy, sys;"
            "sys.version_info = (3, 12, 9, 'final', 0);"
            "sys.argv = sys.argv[1:];"
            "runpy.run_path(sys.argv[0], run_name='__main__')"
        )
        ran = subprocess.run(
            [sys.executable, "-c", older, str(LAUNCHER), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ran.returncode == 1
        assert ran.stderr == (
            "claude-airlock: python3 is Python 3.12.9, it takes 3.13 or later\n"
        )
        assert ran.stdout == ""

    def test_opt_ins(self):
        flags = self.launch(
            SSH_AUTH_SOCK="/tmp/agent.sock",
            CLAUDE_AIRLOCK_SSH_AGENT="1",
            CLAUDE_AIRLOCK_SHADOW="*.pem",
            CLAUDE_AIRLOCK_RW_CONFIG="1",
            CLAUDE_AIRLOCK_CACHE="0",
            CLAUDE_AIRLOCK_RUNTIME="runsc",
        ).flags
        assert "--env=SSH_AUTH_SOCK=/tmp/ssh-agent.sock" in flags
        assert f"--volume=/dev/null:{self.project / 'key.pem'}:ro" in flags
        assert not [
            flag for flag in flags if "/.claude/" in flag and flag.endswith(":ro,z")
        ]
        # The host's all the same, not one a session makes for the sandbox
        claude = self.home / ".claude"
        for item in ("settings.json", "hooks", "rules"):
            assert f"--volume={claude / item}:/home/sandbox/.claude/{item}:z" in flags
        assert "--tmpfs=/home/sandbox/.cache:exec,size=2g" in flags
        assert "--runtime=runsc" in flags

    @mounts_host_sockets
    def test_the_agent_is_reached_through_the_launcher(self):
        flags = self.launch(
            SSH_AUTH_SOCK="/tmp/agent.sock", CLAUDE_AIRLOCK_SSH_AGENT="1"
        ).flags
        # Not the agent's own socket, one of the launcher's in front of it
        (agent,) = (flag for flag in flags if flag.endswith(":/tmp/ssh-agent.sock:z"))
        assert f"--volume={self.state / 'agents'}/" in agent

    def test_a_flag_must_be_0_or_1(self):
        result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="true")
        self.assert_refused(result, "CLAUDE_AIRLOCK_NET_FILTER must be 0 or 1")

    def test_shell_runs_bash_without_claude_arguments(self):
        result = self.launch("--shell", "--add-dir", str(self.home / "ref"), "-c", "ls")
        assert "--entrypoint=bash" in result.flags
        assert result.command == ["-c", "ls"]

    def test_what_follows_shell_is_for_bash_whatever_it_reads_as(self):
        result = self.launch("--shell", "run.sh", "--prune", "-h", "--trace")
        assert "--entrypoint=bash" in result.flags
        assert result.command == ["run.sh", "--prune", "-h", "--trace"]

    def test_what_follows_the_end_of_the_options_is_passed_as_it_is(self):
        ref = str(self.home / "ref")
        result = self.launch("--shell", "--", "run.sh", "--add-dir", ref, "--")
        assert result.command == ["run.sh", "--add-dir", ref, "--"]
        assert f"--volume={ref}:{ref}:z" not in result.flags

    def test_a_second_thing_to_do_is_refused(self):
        for first, second in (("--rebuild", "--shell"), ("--trace", "--prune")):
            result = self.launch(first, second)
            self.assert_refused(result, f"{second} cannot be given with {first}")

    def test_filtered_egress(self):
        result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1")
        assert "--network=claude-proj.net" in result.flags
        assert "--dns=127.0.0.1" in result.flags
        assert "--env=HTTPS_PROXY=http://claude-egress-proxy:3128" in result.flags
        # Its own, internal, without the host on it, which would be a way
        # around the filter, and labelled with what it is for
        (made,) = made_networks(result.calls, "claude-proj.net")
        assert made[-1 - len(ISOLATED) : -1] == ISOLATED
        assert made[-2 - len(ISOLATED)] == "--internal"
        network = labelled(made)
        assert network is not None
        assert (network.session, network.filtered) == ("claude-proj", True)
        assert network.socket is settings.SocketAccess.OFF
        # Waited for, a session must not start ahead of its proxy
        assert [c for c in result.calls if c[:2] == ["exec", "claude-egress-proxy"]]
        proxy = result.sidecar("claude-egress-proxy")
        # Made on a network of its own, which no session joins, then put on
        # the session's before the session starts
        assert "--network=claude-egress-proxy.net" in proxy
        joined = ["network", "connect", "claude-proj.net", "claude-egress-proxy"]
        assert result.calls.index(joined) < session_index(result.calls)
        # Copies of its files kept with the launcher's records, a session
        # that can write the checkout does not change them under it
        kept = self.state / "proxy-files" / "claude-egress-proxy"
        for name, target in egress_proxy.SQUID_FILES.items():
            copy = mounted_copy(proxy, target)
            assert copy.is_relative_to(kept)
            assert copy.read_bytes() == (ROOT / "docker" / name).read_bytes()

    def test_a_daemon_that_cannot_keep_the_host_off_is_said_and_noted(self):
        result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", FAKE_VERSION="27.5.1")
        assert result.status == 0, result.stderr
        # Docker 27 refuses the mode, an older one makes it and ignores it
        (made,) = made_networks(result.calls, "claude-proj.net")
        assert made[-2:] == ["--internal", "claude-proj.net"]
        assert "the session reaches what the host listens on" in result.stderr
        notes = Path(self.host.state.starts.path).read_text().splitlines()
        [start] = [json.loads(note) for note in notes if '"started"' in note]
        assert started.HOST_REACHED in start["open"]

    def test_the_secrets_of_the_host_a_session_is_passed_are_noted_open(self):
        secrets = {
            "ANTHROPIC_API_KEY": "secret-key",
            "GH_TOKEN": "secret-gh",
            "GITLAB_TOKEN": "secret-gitlab",
        }
        for listed, passed in (
            # The API key and GH_TOKEN unless others are listed, each when
            # it is set: NPM_TOKEN is not
            (None, ["ANTHROPIC_API_KEY", "GH_TOKEN"]),
            ("GITLAB_TOKEN:NPM_TOKEN", ["GITLAB_TOKEN"]),
            ("", []),
        ):
            (self.work / "log").unlink(missing_ok=True)
            said = {} if listed is None else {"CLAUDE_AIRLOCK_PASS_ENV": listed}
            result = self.launch(CLAUDE_BUFFER_NAME="*claude*", **secrets, **said)
            assert result.status == 0, result.stderr
            run = result.calls[session_index(result.calls)]
            # By name, no value is in the call
            given = [
                arg.removeprefix("--env=") for arg in run if arg.startswith("--env=")
            ]
            by_name = {name for name in given if "=" not in name}
            assert by_name & {*secrets, "CLAUDE_BUFFER_NAME"} == {
                *passed,
                "CLAUDE_BUFFER_NAME",
            }, listed
            assert not [arg for arg in run if "secret-" in arg]
            # Told what is listed, set or not
            told = [a for a in run if a.startswith("--env=CLAUDE_AIRLOCK_PASS_ENV=")]
            shown = "ANTHROPIC_API_KEY:GH_TOKEN" if listed is None else listed
            assert told == ([f"--env=CLAUDE_AIRLOCK_PASS_ENV={shown}"] if shown else [])
            notes = Path(self.host.state.starts.path).read_text().splitlines()
            *_, start = [json.loads(note) for note in notes if '"started"' in note]
            # The secrets alone, not the buffer's name. Besides what else
            # is open, case-folding on macOS, whose temporary directories
            # fold
            noted = [o for o in start["open"] if o.startswith(started.ENV_PREFIX)]
            assert noted == [started.ENV_PREFIX + name for name in passed], listed

    def test_a_program_that_drives_claude_has_what_it_tells_it_passed_on(self):
        told = dict.fromkeys(session.DRIVER_PASSED, "1")
        # Set by the Agent SDK too, never passed: the login, the
        # configuration directory and tracing stay the session's own
        kept = dict.fromkeys(
            ("CLAUDE_CODE_SDK_HAS_OAUTH_REFRESH", "CLAUDE_CONFIG_DIR", "TRACEPARENT"),
            "1",
        )
        # Passed by name, the value is not in the call
        for args in (AGENT_SDK_ARGS, ("-p", "--input-format=stream-json", "hi")):
            (self.work / "log").unlink(missing_ok=True)
            result = self.launch(*args, **told, **kept)
            assert result.status == 0, result.stderr
            run = set(result.calls[session_index(result.calls)])
            assert {f"--env={name}" for name in told} <= run, args
            assert not {f"--env={name}" for name in kept} & run, args
        # Not to a session of a person's: Claude Code on the host gives its
        # commands CLAUDE_CODE_ENTRYPOINT, a launcher started by one has it
        for args in ((), ("-p", "hi"), ("--input-format", "text")):
            (self.work / "log").unlink(missing_ok=True)
            result = self.launch(*args, **told)
            assert result.status == 0, result.stderr
            run = set(result.calls[session_index(result.calls)])
            assert not {f"--env={name}" for name in told} & run, args

    def test_a_network_without_the_host_is_never_made_with_it_instead(self):
        said = "Error response from daemon: invalid option"
        for version in ("28.1.1", ""):
            (self.work / "log").unlink(missing_ok=True)
            result = self.launch(
                CLAUDE_AIRLOCK_NET_FILTER="1",
                FAKE_VERSION=version,
                FAKE_NETWORK_REFUSED=said,
            )
            self.assert_refused(result, "It is made with the host kept off it")
            made = made_networks(result.calls, "claude-proj.net")
            assert made
            assert all(call[-1 - len(ISOLATED) : -1] == ISOLATED for call in made)

    def test_an_open_session_is_not_said_to_reach_the_host(self):
        result = self.launch(FAKE_VERSION="27.5.1")
        assert result.status == 0, result.stderr
        assert "reaches what the host listens on" not in result.stderr

    def test_the_filter_network_is_never_made_with_a_route_out(self):
        result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1")
        made = [call for call in result.calls if call[:2] == ["network", "create"]]
        assert made
        for call in made:
            assert "--internal" in call

    def test_each_session_has_a_network_of_its_own(self):
        first = self.launch()
        assert "--network=claude-proj.net" in first.flags
        assert [c[-1] for c in first.calls if c[:2] == ["network", "create"]] == [
            "claude-proj.net"
        ]
        (self.work / "log").unlink()
        # Another session of the project runs, with the name it took and
        # its network
        alive = Launcher(os.getpid(), process_started(os.getpid()))
        running = networks_env(
            (*made_for("claude-proj", launcher=alive), "claude-proj")
        )
        with open(self.state / "names" / "claude-proj", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            second = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", **running)
        assert "--network=claude-proj-2.net" in second.flags
        assert "--network=claude-proj.net" not in second.flags
        made = [c[-1] for c in second.calls if c[:2] == ["network", "create"]]
        # And the egress proxy's, which no session joins
        assert made == ["claude-proj-2.net", "claude-egress-proxy.net"]
        # Nothing of this session's goes near the other's network
        assert not [call for call in second.calls if "claude-proj.net" in call]

    def test_a_network_is_known_by_its_label(self):
        made = networks.SessionNetwork(
            "claude-proj", True, settings.SocketAccess.FULL, Launcher(12, "34")
        )
        assert networks.SessionNetwork.from_label(made.name, made.label) == made
        assert made.proxies == {"claude-egress-proxy", "claude-airlock-proxy"}
        about = json.loads(made.label)
        for name, label in (
            # Another's
            ("claude-other.net", made.label),
            # Not a session's
            (made.name, ""),
            (made.name, "[]"),
            (made.name, json.dumps({**about, "socket": "2"})),
            (made.name, json.dumps({**about, "filtered": "yes"})),
            (made.name, json.dumps({**about, "session": 1})),
            (made.name, json.dumps({"session": "claude-proj", "filtered": True})),
        ):
            assert networks.SessionNetwork.from_label(name, label) is None, label

    def test_the_networks_sessions_shared_are_known_with_their_proxies(self):
        egress, limited, full = (
            "claude-egress-proxy",
            "claude-airlock-ps-proxy",
            "claude-airlock-proxy",
        )
        assert networks.SHARED_NETWORKS == {
            "claude-airlock-open-net": set(),
            "claude-airlock-net": {egress},
            "claude-airlock-open-net-ps": {limited},
            "claude-airlock-net-ps": {egress, limited},
            "claude-airlock-open-net-full": {full},
            "claude-airlock-net-full": {egress, full},
        }

    def test_the_network_of_a_session_goes_once_it_is_over(self):
        # Its proxy is on it, and its capture until it is collected
        def ended(on: str) -> list[list[str]]:
            (self.work / "log").unlink(missing_ok=True)
            listed = networks_env(("claude-proj.net", "", on), made=["claude-proj.net"])
            result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", **listed)
            assert result.status == 0, result.stderr
            return result.calls

        calls = ended("claude-egress-proxy")
        gone = calls.index(["rm", "--force", "claude-proj"])
        off = ["network", "disconnect", "--force", "claude-proj.net"]
        left = calls.index([*off, "claude-egress-proxy"])
        removed = calls.index(["network", "rm", "claude-proj.net"])
        assert gone < left < removed
        # Not with anything but proxies on it, as when its capture is left
        calls = ended("claude-proj.capture claude-egress-proxy")
        assert ["network", "rm", "claude-proj.net"] not in calls
        assert [*off, "claude-egress-proxy"] not in calls

    def test_a_network_of_the_name_left_behind_is_made_anew(self):
        # By a session of the same name whose launcher was killed, with
        # its capture yet to be collected
        left = "claude-proj.capture claude-egress-proxy"
        result = self.launch(**networks_env((*made_for("claude-proj"), left)))
        assert result.status == 0, result.stderr
        calls = result.calls
        made = [
            index
            for index, call in enumerate(calls)
            if call[:2] == ["network", "create"] and call[-1] == "claude-proj.net"
        ]
        removed = calls.index(["network", "rm", "claude-proj.net"])
        assert len(made) == 2
        assert made[0] < removed < made[1]
        for container in left.split():
            off = ["network", "disconnect", "--force", "claude-proj.net", container]
            assert made[0] < calls.index(off) < removed
        assert "--network=claude-proj.net" in result.flags

    def test_a_network_of_the_name_no_launcher_left_is_not_emptied(self):
        # The user's, or one of a launcher of another state directory that
        # still runs
        alive = Launcher(os.getpid(), process_started(os.getpid()))
        for label in ("", made_for("claude-proj", launcher=alive)[1]):
            (self.work / "log").unlink(missing_ok=True)
            on = "theirs"
            result = self.launch(**networks_env(("claude-proj.net", label, on)))
            self.assert_refused(result, "which no launcher that is gone left")
            assert not [c for c in result.calls if c[:2] == ["network", "disconnect"]]
            assert ["network", "rm", "claude-proj.net"] not in result.calls

    def test_what_a_killed_launcher_left_is_removed_once_free(self):
        alive = Launcher(os.getpid(), process_started(os.getpid()))
        listed = networks_env(
            (*made_for("claude-gone", filtered=True), "claude-egress-proxy"),
            (*made_for("claude-busy"), "claude-busy.capture"),
            # Of a launcher that runs, its session yet to start
            (*made_for("claude-starting", launcher=alive), ""),
            # Of docker's and the user's
            ("bridge", "", ""),
            ("their-own", "", ""),
        )
        calls = self.launch(**listed).calls
        off = ["network", "disconnect", "--force", "claude-gone.net"]
        removed = calls.index(["network", "rm", "claude-gone.net"])
        assert calls.index([*off, "claude-egress-proxy"]) < removed
        # Before the session's own is made, which can take what it frees
        (made,) = made_networks(calls, "claude-proj.net")
        assert removed < calls.index(made)
        for kept in ("claude-busy.net", "claude-starting.net", "bridge", "their-own"):
            assert ["network", "rm", kept] not in calls

    def test_a_shared_network_of_before_is_served_until_nothing_is_on_it(self):
        # A launcher of before has sessions on two of them
        busy = networks_env(
            ("claude-airlock-net", "", "claude-egress-proxy claude-old"),
            ("claude-airlock-open-net-ps", "", "claude-old-2"),
            ("claude-airlock-open-net", "", ""),
        )
        result = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", **busy)
        # No session joins one, a proxy that is started joins those it
        # served, and one that nothing is on goes
        assert "--network=claude-proj.net" in result.flags
        egress = "claude-egress-proxy"
        assert ["network", "connect", "claude-airlock-net", egress] in result.calls
        joined = ["network", "connect", "claude-airlock-open-net-ps", egress]
        assert joined not in result.calls
        assert ["network", "rm", "claude-airlock-open-net"] in result.calls
        for kept in ("claude-airlock-net", "claude-airlock-open-net-ps"):
            assert ["network", "rm", kept] not in result.calls
        # Once its sessions are gone
        (self.work / "log").unlink()
        free = networks_env(("claude-airlock-net", "", egress))
        calls = self.launch(**free).calls
        off = ["network", "disconnect", "--force", "claude-airlock-net", egress]
        assert calls.index(off) < calls.index(["network", "rm", "claude-airlock-net"])

    def test_a_network_docker_does_not_make_is_fatal_with_its_word(self):
        said = "Error response from daemon: all predefined address pools have been"
        said += " fully subnetted"
        for filtered in ("0", "1"):
            (self.work / "log").unlink(missing_ok=True)
            result = self.launch(
                CLAUDE_AIRLOCK_NET_FILTER=filtered, FAKE_NETWORK_REFUSED=said
            )
            made = f"the docker network claude-proj.net was not made: {said}."
            self.assert_refused(result, made)
            assert "default-address-pools in its daemon.json" in result.stderr

    def test_a_proxy_started_anew_joins_the_sessions_it_serves(self):
        listed = networks_env(
            (*made_for("claude-a", filtered=True), "claude-a"),
            (*made_for("claude-b", socket=settings.SocketAccess.LIMITED), "claude-b"),
            (
                *made_for("claude-c", True, settings.SocketAccess.FULL),
                "claude-c.capture",
            ),
            ("claude-airlock-net-ps", "", "claude-old"),
            ("claude-airlock-open-net-ps", "", "claude-old-2"),
            ("their-own", "", ""),
        )
        with mock.patch.dict(os.environ, listed):
            egress_proxy.start_egress_proxy(self.host)
        calls = self.calls()
        proxy = next(call for call in calls if call[0] == "run")
        assert "--network=claude-egress-proxy.net" in proxy
        # Made as needed, as internal as the sessions' are
        (made,) = made_networks(calls, "claude-egress-proxy.net")
        assert made[-2 - len(ISOLATED) :] == ["--internal", *ISOLATED, made[-1]]
        # Its way out, then the networks of the filtered sessions there are
        joined = [
            call[2]
            for call in calls
            if call[:2] == ["network", "connect"] and call[3] == "claude-egress-proxy"
        ]
        assert joined == [
            "bridge",
            "claude-a.net",
            "claude-c.net",
            "claude-airlock-net-ps",
        ]

    def test_a_reloaded_egress_proxy_keeps_the_sessions_their_way_out(self):
        listed = networks_env((*made_for("claude-a", filtered=True), "claude-a"))
        result = self.launch("--net-reload", **listed)
        assert result.status == 0, result.stderr
        proxy = result.sidecar("claude-egress-proxy")
        assert proxy is not None
        joined = ["network", "connect", "claude-a.net", "claude-egress-proxy"]
        assert result.calls.index(proxy) < result.calls.index(joined)

    def test_the_egress_proxy_runs_with_what_it_needs_alone(self):
        proxy = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1").sidecar(
            "claude-egress-proxy"
        )
        assert proxy is not None
        image = proxy.index(egress_proxy.SQUID_IMAGE)
        memory = f"{egress_proxy.SQUID_MEMORY}m"
        for option in (
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--tmpfs=/run:size=1m",
            "--tmpfs=/var/spool/squid:size=1m",
            "--tmpfs=/tmp:size=1m",
            "--volume=claude-egress-log:/var/log/squid",
            f"--memory={memory}",
            f"--memory-swap={memory}",
            "--pids-limit=512",
        ):
            assert proxy.index(option) < image, option
        # Those it gives up root with, nothing more
        added = [arg for arg in proxy if arg.startswith("--cap-add=")]
        assert added == ["--cap-add=SETGID", "--cap-add=SETUID"]
        assert memory == "448m"

    def test_the_egress_proxy_is_bounded_by_what_its_config_lets_it_hold(self):
        conf = (ROOT / "docker" / "squid.conf").read_text().splitlines()
        assert "cache deny all" in conf
        assert f"max_filedescriptors {egress_proxy.SQUID_DESCRIPTORS}" in conf
        (buffer,) = [
            line.split()[1:]
            for line in conf
            if line.startswith("client_request_buffer_max_size ")
        ]
        assert buffer[1] == "KB"
        assert int(buffer[0]) < egress_proxy.DESCRIPTOR_KILOBYTES

    def test_a_proxy_is_removed_with_the_last_session_that_uses_it(self):
        proxies = "claude-airlock-ps-proxy\nclaude-egress-proxy\nclaude-other"

        def removed(**env: str) -> list[str]:
            (self.work / "log").unlink(missing_ok=True)
            calls = self.launch(FAKE_PS=proxies, **env).calls
            removed = [call[-1] for call in calls if call[:2] == ["rm", "--force"]]
            # After the container of the session itself
            assert removed[0].startswith("claude-proj")
            if "claude-egress-proxy" in removed:
                # With the network it is made on
                last = calls.index(["rm", "--force", "claude-egress-proxy"])
                rm = ["network", "rm", "claude-egress-proxy.net"]
                assert calls.index(rm) > last
            return removed[1:]

        # Whichever session started them, and nothing that is not a proxy
        assert removed() == ["claude-airlock-ps-proxy", "claude-egress-proxy"]
        # Not under a session on the network of one they serve, which
        # outlived its launcher
        socket = settings.SocketAccess.LIMITED
        other = made_for("claude-other", filtered=True, socket=socket)
        served = networks_env((*other, "claude-other.capture claude-egress-proxy"))
        assert removed(**served) == []
        # Nor while another launcher says it uses one, its session yet to start
        in_use = self.state / "proxies" / "claude-egress-proxy"
        with open(in_use, "w") as held:
            fcntl.flock(held, fcntl.LOCK_SH)
            assert removed() == ["claude-airlock-ps-proxy"]

    def test_a_session_never_takes_the_name_of_a_proxy(self, subtests: pytest.Subtests):
        # It would be taken for the proxy, and removed as an idle one
        for name, proxy in (
            ("egress-proxy", "claude-egress-proxy"),
            ("airlock-proxy", "claude-airlock-proxy"),
            ("airlock-ps-proxy", "claude-airlock-ps-proxy"),
        ):
            with subtests.test(name=name):
                project = self.home / name
                project.mkdir()
                (self.work / "log").unlink(missing_ok=True)
                flags = self.launch(cwd=project).flags
                assert f"--name={proxy}-2" in flags
                assert f"--name={proxy}" not in flags

    def test_a_session_never_takes_the_name_of_the_dashboard(
        self, subtests: pytest.Subtests
    ):
        # Its start would remove the session by force, and take the
        # session's network for its own. However the directory spells it
        for name in ("airlock-dashboard", "airlock.dashboard", "airlock dashboard"):
            with subtests.test(name=name):
                project = self.home / name
                project.mkdir()
                (self.work / "log").unlink(missing_ok=True)
                flags = self.launch(cwd=project).flags
                assert f"--name={networks.DASHBOARD}-2" in flags
                assert f"--name={networks.DASHBOARD}" not in flags
                assert f"--network={networks.DASHBOARD}-2.net" in flags

    def test_two_launchers_do_not_take_the_same_name(self):
        assert "--name=claude-proj" in self.launch().flags
        (self.work / "log").unlink()
        # Another launcher has the name, its container is yet to start
        with open(self.state / "names" / "claude-proj", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            assert "--name=claude-proj-2" in self.launch().flags

    def test_what_claude_follows_cannot_be_written_or_created(self):
        flags = self.launch().flags
        claude = self.home / ".claude"
        for name in ("settings.json", "CLAUDE.md", "hooks", "skills", "agents"):
            assert (
                f"--volume={claude / name}:/home/sandbox/.claude/{name}:ro,z" in flags
            )
        # Not there before: made empty, so that a session cannot make them
        for name in ("commands", "rules"):
            assert list((claude / name).iterdir()) == []
            assert (
                f"--volume={claude / name}:/home/sandbox/.claude/{name}:ro,z" in flags
            )

    def test_the_seeded_config_leaves_the_other_projects_out(self):
        config = {
            "theme": "dark",
            "projects": {"/home/me/other": {"mcpServers": {}}},
            # Every repository of the host, and where it is
            "githubRepoPaths": {"me/other": ["/home/me/other"]},
            # With what they are started with, a token as often as not
            "mcpServers": {"tracker": {"command": "x", "env": {"TOKEN": "secret"}}},
        }
        (self.home / ".claude.json").write_text(json.dumps(config))
        self.launch()
        seeded = self.base / ".claude.json"
        assert json.loads(seeded.read_text()) == {"theme": "dark"}
        assert seeded.stat().st_mode & 511 == 384
        assert seeded.stat().st_nlink == 1
        # And is not seeded again over what the sessions made of it
        seeded.write_text("{}")
        self.launch()
        assert seeded.read_text() == "{}"

    def test_the_config_the_sandbox_had_is_carried_over_whole(self):
        # From when the host's ~/.claude was mounted whole
        had = {"theme": "light", "projects": {str(self.project): {"trusted": True}}}
        (self.home / ".claude" / ".claude.json").write_text(json.dumps(had))
        (self.home / ".claude.json").write_text(json.dumps({"theme": "dark"}))
        self.launch()
        assert json.loads((self.base / ".claude.json").read_text()) == had


class ScratchTest(LauncherTest):
    def sizes(self, **env: str) -> dict[str, str]:
        """How large each tmpfs of the session is, by its place under
        the home of the container, or where it is."""
        found = {}
        for flag in self.launch(**env).flags:
            if not flag.startswith("--tmpfs="):
                continue
            target, _, options = flag[len("--tmpfs=") :].partition(":")
            (size,) = (o[5:] for o in options.split(",") if o.startswith("size="))
            found[target.replace("/home/sandbox/", "")] = size
        return found

    def test_it_is_as_large_as_it_is_meant_to_be_with_memory_to_spare(self):
        assert self.sizes() == {
            "/tmp": "4g",
            ".config": "64m",
            ".claude/shell-snapshots": "64m",
            ".claude/session-env": "64m",
            ".claude/sessions": "64m",
            ".claude/teams": "64m",
            ".local/state/claude": "64m",
        }

    def test_it_takes_no_more_than_half_of_a_small_memory_limit(self):
        sizes = self.sizes(CLAUDE_AIRLOCK_MEMORY="2g", CLAUDE_AIRLOCK_CACHE="0")
        assert len(sizes) == 8
        assert ".cache" in sizes
        # What Claude Code keeps for the session is of them
        assert ".claude/session-env" in sizes
        assert ".claude/sessions" in sizes
        assert ".claude/teams" in sizes
        assert ".local/state/claude" in sizes
        total = sum(int(size.rstrip("m")) for size in sizes.values())
        assert total <= 1024
        assert total > 1024 - len(sizes)

    def test_a_memory_limit_is_read_as_docker_reads_it(self):
        for said, megabytes in (
            ("2g", 2048),
            ("2048m", 2048),
            ("1.5GiB", 1536),
            ("512 MB", 512),
            ("1048576k", 1024),
            ("1073741824", 1024),
            ("1t", 1024 * 1024),
        ):
            assert session.memory_megabytes(said) == megabytes, said
        for said in ("", "lots", "-2g", "2x", "g"):
            assert session.memory_megabytes(said) is None, said

    def test_none_is_without_a_limit_however_little_memory_there_is(self):
        sizes = self.sizes(CLAUDE_AIRLOCK_MEMORY="6m")
        assert sizes[".config"] == "1m"

    def test_no_memory_limit_leaves_them_as_large_as_they_are(self):
        assert (
            "--tmpfs=/tmp:exec,size=4g" in self.launch(CLAUDE_AIRLOCK_MEMORY="0").flags
        )

    def test_a_limit_that_is_not_one_is_refused_before_anything_runs(self):
        memory_wanted = (
            "a size as docker writes it (16g, 512m), 6m at least, or 0 for none"
        )
        for name, value, wanted in (
            ("MEMORY", "lots", memory_wanted),
            ("MEMORY", "-2g", memory_wanted),
            # Less than docker gives a container
            ("MEMORY", "5m", memory_wanted),
            ("PIDS", "lots", "a number of processes, or -1 for none"),
            ("PIDS", "-2", "a number of processes, or -1 for none"),
            ("PIDS", "1e3", "a number of processes, or -1 for none"),
            ("CPUS", "-1", "a number of CPUs (4, 1.5), or 0 for all of them"),
            ("CPUS", "two", "a number of CPUs (4, 1.5), or 0 for all of them"),
        ):
            result = self.launch(**{f"CLAUDE_AIRLOCK_{name}": value})
            said = f"CLAUDE_AIRLOCK_{name} must be {wanted}"
            assert result.status == 1, (name, value)
            assert said in result.stderr, (name, value)
            assert f"got: {value}" in result.stderr
            assert result.calls == []
            (self.work / "log").unlink(missing_ok=True)

    def test_a_limit_set_to_none_is_given_docker_and_said(self):
        result = self.launch(
            CLAUDE_AIRLOCK_MEMORY="0", CLAUDE_AIRLOCK_PIDS="0", CLAUDE_AIRLOCK_CPUS="0"
        )
        assert result.status == 0, result.stderr
        # As docker takes none: 0 is -1 of processes, all CPUs no flag
        assert "--memory=0" in result.flags
        assert "--pids-limit=-1" in result.flags
        assert not [flag for flag in result.flags if flag.startswith("--cpus")]
        assert (
            "this session has no memory limit (CLAUDE_AIRLOCK_MEMORY=0) and no"
            " process limit (CLAUDE_AIRLOCK_PIDS=-1): what it runs can take all"
            " the machine has of it"
        ) in result.stderr
        # Nothing said of a session with its limits
        assert "no memory limit" not in self.launch().stderr


class ConfigFileTest(LauncherTest):
    def test_sets_a_default(self):
        self.write_config("# limits", "", "CLAUDE_AIRLOCK_MEMORY=8g")
        assert "--memory=8g" in self.launch().flags

    def test_environment_wins(self):
        self.write_config("CLAUDE_AIRLOCK_MEMORY=8g")
        assert "--memory=4g" in self.launch(CLAUDE_AIRLOCK_MEMORY="4g").flags

    def test_an_empty_switch_does_not_undo_the_file(self):
        self.write_config("CLAUDE_AIRLOCK_NET_FILTER=1")
        flags = self.launch(CLAUDE_AIRLOCK_NET_FILTER="").flags
        assert "--env=HTTPS_PROXY=http://claude-egress-proxy:3128" in flags

    def test_what_the_file_hides_the_environment_does_not_show(self):
        (self.project / "notes.secret").touch()
        self.write_config("CLAUDE_AIRLOCK_SHADOW=*.pem")
        flags = self.launch(CLAUDE_AIRLOCK_SHADOW="*.secret").flags
        for name in ("key.pem", "notes.secret"):
            assert f"--volume=/dev/null:{self.project / name}:ro" in flags

    def test_an_empty_list_does_not_undo_the_file(self):
        self.write_config("CLAUDE_AIRLOCK_SHADOW=*.pem")
        flags = self.launch(CLAUDE_AIRLOCK_SHADOW="").flags
        assert f"--volume=/dev/null:{self.project / 'key.pem'}:ro" in flags

    def test_rejects_an_unknown_setting(self):
        self.write_config("CLAUDE_AIRLOCK_NET_FILTR=1")
        self.assert_refused(self.launch(), "not a known setting")

    def test_rejects_an_unknown_setting_of_the_environment(self):
        refused = self.launch(CLAUDE_AIRLOCK_NET_FILTR="1")
        self.assert_refused(refused, "not a known setting: CLAUDE_AIRLOCK_NET_FILTR")

    def test_what_a_session_is_told_of_itself_is_no_unknown_setting(self):
        # A launcher run in a session finds them in its environment
        told = {
            "CLAUDE_AIRLOCK_SANDBOX": "claude-proj",
            "CLAUDE_AIRLOCK_DIRS": "/x",
            "CLAUDE_AIRLOCK_KERNEL": "gVisor",
        }
        assert self.launch(**told).status == 0

    def test_a_value_written_as_a_shell_would_take_it_is_refused(
        self, subtests: pytest.Subtests
    ):
        # Taken as it is, it would name nothing, and hide or protect
        # nothing, without a word
        for line in (
            'CLAUDE_AIRLOCK_SHADOW="*.pem:.npmrc"',
            "CLAUDE_AIRLOCK_SHADOW='*.pem'",
            'CLAUDE_AIRLOCK_PROTECT="~/kit"',
            "CLAUDE_AIRLOCK_SHADOW=*.pem ",
            "CLAUDE_AIRLOCK_MEMORY= 8g",
        ):
            with subtests.test(line=line):
                self.write_config(line)
                refused = self.launch()
                self.assert_refused(refused, "a value is taken as it is written")
                assert line in refused.stderr
        # A quote that is part of a value is one
        self.write_config("CLAUDE_AIRLOCK_SHADOW=*.pem:it's")
        assert self.launch().status == 0

    def test_a_value_with_a_comment_after_it_is_refused(
        self, subtests: pytest.Subtests
    ):
        # The comment would be a part of the last name, which then hides
        # or protects nothing
        for line in (
            "CLAUDE_AIRLOCK_SHADOW=*.pem:.npmrc # more secrets",
            "CLAUDE_AIRLOCK_PROTECT=~/kit\t# the skills",
        ):
            with subtests.test(line=line):
                self.write_config(line)
                refused = self.launch()
                self.assert_refused(refused, "a comment goes on a line of its own")
                assert line in refused.stderr
        # A # that is part of a name is one, and a comment on its own line
        self.write_config("# what is hidden", "CLAUDE_AIRLOCK_SHADOW=*.pem:c#.key")
        assert self.launch().status == 0

    def test_rejects_per_project_settings(self):
        self.write_config("CLAUDE_AIRLOCK_EXTRA_DIRS=/tmp")
        self.assert_refused(self.launch(), "not a known setting")

    def test_rejects_other_variables(self):
        self.write_config("PATH=/tmp/evil")
        self.assert_refused(self.launch(), "not a known setting")

    def test_values_are_not_evaluated(self):
        self.write_config("CLAUDE_AIRLOCK_RUNTIME=$(echo pwned)")
        assert "--runtime=$(echo pwned)" in self.launch().flags
