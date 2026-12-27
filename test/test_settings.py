#!/usr/bin/env python3
"""The one list of the CLAUDE_AIRLOCK_* settings, and what has to keep up
with it: the fields their values are read into, --help, the README and
what a session is told of them."""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest import mock

import pytest
from harness import AGENT_SDK_ARGS, LAUNCHER, ROOT, LauncherTest

from claude_airlock import __version__, errors, settings
from claude_airlock.sandbox import session
from claude_airlock.sandbox.net import socket_proxy

NAMED = re.compile(r"CLAUDE_AIRLOCK_[A-Z_]+")
# What a session is told that is not a setting: its container's name, the
# directories mounted next to its project, and the kernel it runs on when
# that is its own
TOLD_TO_A_SESSION = set(settings.SESSION_SAID)


class SettingsListTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def variables_listed(self, sandbox: None) -> None:
        self.variables = {setting.variable for setting in settings.SETTINGS}

    def test_every_setting_has_its_field_and_no_field_is_without_one(self):
        fields = [field.name for field in dataclasses.fields(settings.Settings)]
        assert [s.field for s in settings.SETTINGS] == fields

    def test_a_session_is_told_a_setting_by_its_variable_alone(self):
        assert settings.variable("net_filter") == "CLAUDE_AIRLOCK_NET_FILTER"
        with pytest.raises(KeyError):
            settings.variable("netfilter")

    def test_the_defaults_are_read_as_the_defaults(self):
        missing = str(self.work / "no-config")
        assert settings.load_settings({}, missing) == settings.Settings()

    def test_what_the_environment_loosens_of_the_config_file_is_said(self):
        # What a tool that loads the .env of a project into a terminal
        # sets, and a session writes that file: each restriction of the
        # config file it switches off or widens, a line each
        self.write_config(
            "CLAUDE_AIRLOCK_NET_FILTER=1",
            "CLAUDE_AIRLOCK_SSH_AGENT=0",
            "CLAUDE_AIRLOCK_DOCKER_SOCKET=1",
            "CLAUDE_AIRLOCK_MEMORY=8g",
            "CLAUDE_AIRLOCK_PIDS=256",
            "CLAUDE_AIRLOCK_CPUS=2",
            "CLAUDE_AIRLOCK_NET_LOG=1",
            "CLAUDE_AIRLOCK_LINE_MODE=1",
            "CLAUDE_AIRLOCK_PASS_ENV=GH_TOKEN:GITLAB_TOKEN",
            "CLAUDE_AIRLOCK_KEEP_DAYS=365",
            "CLAUDE_AIRLOCK_RUNTIME=runsc-hostnet",
        )
        config = str(self.home / ".config" / "claude-airlock" / "config")
        planted = {
            "CLAUDE_AIRLOCK_NET_FILTER": "0",
            "CLAUDE_AIRLOCK_SSH_AGENT": "1",
            "CLAUDE_AIRLOCK_DOCKER_SOCKET": "full",
            "CLAUDE_AIRLOCK_MEMORY": "0",
            "CLAUDE_AIRLOCK_PIDS": "-1",
            "CLAUDE_AIRLOCK_CPUS": "0",
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            # A secret the file does not pass, though it names fewer
            "CLAUDE_AIRLOCK_PASS_ENV": "AWS_SECRET_ACCESS_KEY",
            # The records of every project older than a day go at a launch
            "CLAUDE_AIRLOCK_KEEP_DAYS": "1",
            # The kernel of the host, where the file has one of its own
            "CLAUDE_AIRLOCK_RUNTIME": "runc",
        }
        settings.load_settings(planted, config)
        said = settings.loosened(planted, config)
        assert len(said) == len(planted)
        for name, value in planted.items():
            [line] = [line for line in said if line.startswith(f"{name}={value} ")]
            says = {
                "CLAUDE_AIRLOCK_KEEP_DAYS": "removes what sessions left sooner than",
                "CLAUDE_AIRLOCK_RUNTIME": "runs this session otherwise than",
            }.get(name, "restricts this session less than")
            assert f" of the environment {says} {name}=" in line
            assert f" of {config}, and wins" in line
        # Not what it tightens, or leaves as the file has it, nor a
        # variable set but empty, which says nothing, nor a setting that
        # restricts nothing, nor one the file does not set
        kept = {
            "CLAUDE_AIRLOCK_NET_FILTER": "1",
            "CLAUDE_AIRLOCK_SSH_AGENT": "",
            "CLAUDE_AIRLOCK_DOCKER_SOCKET": "0",
            "CLAUDE_AIRLOCK_MEMORY": "512m",
            "CLAUDE_AIRLOCK_PIDS": "256",
            "CLAUDE_AIRLOCK_CPUS": "1.5",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            "CLAUDE_AIRLOCK_RW_CONFIG": "1",
            "CLAUDE_AIRLOCK_PASS_ENV": "GITLAB_TOKEN::GH_TOKEN",
            "CLAUDE_AIRLOCK_KEEP_DAYS": "400",
            "CLAUDE_AIRLOCK_RUNTIME": "runsc-hostnet",
        }
        settings.load_settings(kept, config)
        assert settings.loosened(kept, config) == []
        # Without the file, what the environment passes beyond the default,
        # and fewer days than it, alone: what is passed is from the host,
        # and records removed are gone
        missing = str(self.work / "no-config")
        passed, days = settings.loosened(planted, missing)
        assert passed.startswith("CLAUDE_AIRLOCK_PASS_ENV=AWS_SECRET_ACCESS_KEY ")
        assert "=ANTHROPIC_API_KEY:GH_TOKEN by default, and wins" in passed
        assert days.startswith("CLAUDE_AIRLOCK_KEEP_DAYS=1 ")
        assert "=30 by default, and wins" in days
        for said in ({"PASS_ENV": "GH_TOKEN"}, {"KEEP_DAYS": "30"}):
            env = {f"CLAUDE_AIRLOCK_{name}": value for name, value in said.items()}
            assert settings.loosened(env, missing) == []

    def test_what_the_environment_tightens_of_the_config_file_is_told(self):
        self.write_config(
            "CLAUDE_AIRLOCK_SSH_AGENT=1",
            "CLAUDE_AIRLOCK_MEMORY=8g",
            "CLAUDE_AIRLOCK_RUNTIME=runsc",
            "CLAUDE_AIRLOCK_SHADOW=*.key",
        )
        config = str(self.home / ".config" / "claude-airlock" / "config")
        held_to = {
            "CLAUDE_AIRLOCK_NET_FILTER": "1",
            "CLAUDE_AIRLOCK_SSH_AGENT": "0",
            "CLAUDE_AIRLOCK_MEMORY": "4g",
            "CLAUDE_AIRLOCK_CPUS": "2",
            "CLAUDE_AIRLOCK_ASK": "rm",
            # None of what is passed by default, and besides what the file
            # hides
            "CLAUDE_AIRLOCK_PASS_ENV": "",
            "CLAUDE_AIRLOCK_SHADOW": "*.pem",
            "CLAUDE_AIRLOCK_PROTECT": "docs",
        }
        loosens = {
            "CLAUDE_AIRLOCK_DOCKER_SOCKET": "1",
            "CLAUDE_AIRLOCK_PIDS": "4096",
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_RUNTIME": "runc",
        }
        same = {"CLAUDE_AIRLOCK_TELEMETRY": "0", "CLAUDE_AIRLOCK_MODEL": "fable"}
        env = {**held_to, **loosens, **same}
        settings.load_settings(env, config)
        assert settings.tightened(env, config) == held_to
        # A list that names other than the file's, more and less than it,
        # and a runtime where the file names none
        missing = str(self.work / "no-config")
        for name, said, held in (
            ("PASS_ENV", "OTHER", False),
            ("PASS_ENV", "GH_TOKEN", True),
            ("RUNTIME", "runsc", True),
            ("KEEP_DAYS", "90", True),
            ("KEEP_DAYS", "7", False),
        ):
            env = {f"CLAUDE_AIRLOCK_{name}": said}
            assert settings.tightened(env, missing) == (env if held else {})

    def test_a_value_of_the_config_file_is_read_whoever_wins(
        self, subtests: pytest.Subtests
    ):
        # What the environment loosens is told against it: one that is none
        # of its setting's ended a launch in a traceback, or was not said
        config = self.work / "config"
        for name, in_file, said in (
            ("ASK", "yes", "1"),
            ("DOCKER_SOCKET", "on", "1"),
            ("PIDS", "many", "256"),
            ("NET_FILTER", "yes", "0"),
            ("KEEP_DAYS", "lots", "7"),
            ("PASS_ENV", "PATH", "GH_TOKEN"),
        ):
            config.write_text(f"CLAUDE_AIRLOCK_{name}={in_file}\n")
            env = {f"CLAUDE_AIRLOCK_{name}": said}
            with subtests.test(name=name):
                with pytest.raises(errors.Fatal, match=f"^{config}: .*got: {in_file}"):
                    settings.load_settings(env, str(config))
                # One that is empty says nothing, or none of a list
                config.write_text(f"CLAUDE_AIRLOCK_{name}=\n")
                settings.load_settings(env, str(config))
                settings.loosened(env, str(config))

    def test_a_launch_says_what_the_environment_loosens_of_the_config_file(self):
        self.write_config("CLAUDE_AIRLOCK_NET_FILTER=1")
        result = self.launch(
            CLAUDE_AIRLOCK_NET_FILTER="0", CLAUDE_AIRLOCK_DASHBOARD="0"
        )
        assert result.status == 0
        said = "CLAUDE_AIRLOCK_NET_FILTER=0 of the environment restricts this session"
        assert said in result.stderr
        # And nothing of what the environment leaves as the file has it
        quiet = self.launch(CLAUDE_AIRLOCK_NET_FILTER="1", CLAUDE_AIRLOCK_DASHBOARD="0")
        assert "of the environment restricts" not in quiet.stderr
        # A config file the environment moves away from is said: none is
        # read in its place, and what it restricts is not
        moved = self.launch(
            XDG_CONFIG_HOME="/nonexistent", CLAUDE_AIRLOCK_DASHBOARD="0"
        )
        assert moved.status == 0
        said = "XDG_CONFIG_HOME=/nonexistent of the environment has the launcher"
        assert said in moved.stderr

    def test_a_choice_is_read_as_what_it_names_and_no_other_is_taken(self):
        missing = str(self.work / "no-config")
        for said, access in (
            ("0", settings.SocketAccess.OFF),
            ("1", settings.SocketAccess.LIMITED),
            ("full", settings.SocketAccess.FULL),
        ):
            read = settings.load_settings(
                {"CLAUDE_AIRLOCK_DOCKER_SOCKET": said}, missing
            )
            assert read.docker_socket is access
        with pytest.raises(errors.Fatal):
            settings.load_settings({"CLAUDE_AIRLOCK_DOCKER_SOCKET": "all"}, missing)
        for said, runs in (
            ("0", settings.DashboardRuns.OFF),
            ("1", settings.DashboardRuns.WITH_SESSIONS),
            ("always", settings.DashboardRuns.ALWAYS),
        ):
            read = settings.load_settings({"CLAUDE_AIRLOCK_DASHBOARD": said}, missing)
            assert read.dashboard is runs
        for said, asked in (
            ("", settings.AskedAbout.NOTHING),
            ("0", settings.AskedAbout.NOTHING),
            ("rm", settings.AskedAbout.REMOVALS),
            ("1", settings.AskedAbout.TOOLS),
        ):
            read = settings.load_settings({"CLAUDE_AIRLOCK_ASK": said}, missing)
            assert read.ask is asked

    def test_asking_about_less_loosens_and_about_more_does_not(self):
        config = self.work / "config"
        for kept, said, loosens in (
            ("1", "rm", True),
            ("1", "0", True),
            ("rm", "0", True),
            ("rm", "1", False),
            ("0", "rm", False),
        ):
            config.write_text(f"CLAUDE_AIRLOCK_ASK={kept}\n")
            lines = settings.loosened({"CLAUDE_AIRLOCK_ASK": said}, str(config))
            assert bool(lines) is loosens, (kept, said)

    def test_days_are_read_as_a_number_within_their_bounds(
        self, subtests: pytest.Subtests
    ):
        config = self.work / "config"
        missing = str(self.work / "no-config")
        assert settings.load_settings({}, missing).keep_days == 30
        config.write_text("CLAUDE_AIRLOCK_KEEP_DAYS=90\n")
        assert settings.load_settings({}, str(config)).keep_days == 90
        for said, days in (("1", 1), ("7", 7), (" 14 ", 14), ("36500", 36500)):
            env = {"CLAUDE_AIRLOCK_KEEP_DAYS": said}
            assert settings.load_settings(env, str(config)).keep_days == days
        for said in ("0", "-1", "1.5", "36501", "lots", "٣", "9" * 5000):
            with (
                subtests.test(said=said[:10]),
                pytest.raises(errors.Fatal, match="a number of days"),
            ):
                settings.load_settings({"CLAUDE_AIRLOCK_KEEP_DAYS": said}, missing)

    def test_a_name_falls_back_to_its_default_and_empty_says_none(self):
        config = self.work / "config"
        missing = str(self.work / "no-config")
        assert settings.load_settings({}, missing).model == "opus"
        config.write_text("CLAUDE_AIRLOCK_MODEL=\nCLAUDE_AIRLOCK_EFFORT=max\n")
        read = settings.load_settings({}, str(config))
        assert (read.model, read.effort) == ("", "max")
        read = settings.load_settings(
            {"CLAUDE_AIRLOCK_MODEL": "fable", "CLAUDE_AIRLOCK_EFFORT": ""},
            str(config),
        )
        assert (read.model, read.effort) == ("fable", "")

    def test_an_item_of_a_list_written_as_a_shell_would_take_it_is_refused(
        self, subtests: pytest.Subtests
    ):
        # Taken as it is, it would name nothing, and hide or protect
        # nothing, without a word: from the environment as from the file
        missing = str(self.work / "no-config")
        config = self.work / "config"
        for name, said in (
            ("SHADOW", '"*.pem":.npmrc'),
            ("SHADOW", "*.pem: .npmrc"),
            ("PROTECT", "'~/kit'"),
            ("EXTRA_DIRS", "/a:/b "),
        ):
            variable = f"CLAUDE_AIRLOCK_{name}"
            with subtests.test(variable=variable, said=said):
                with pytest.raises(errors.Fatal, match="without quotes and without"):
                    settings.load_settings({variable: said}, missing)
                if name != "EXTRA_DIRS":
                    config.write_text(f"{variable}={said}\n")
                    with pytest.raises(errors.Fatal, match="without quotes and"):
                        settings.load_settings({}, str(config))
        # A quote or a blank that is part of a name is one
        read = settings.load_settings(
            {"CLAUDE_AIRLOCK_SHADOW": "*.pem:it's", "CLAUDE_AIRLOCK_PROTECT": "/a b"},
            missing,
        )
        assert (read.shadow, read.protect) == (("*.pem", "it's"), ("/a b",))

    def test_globs_of_names_separated_by_blanks_are_refused(self):
        # One glob that matches no name, where two were meant
        missing = str(self.work / "no-config")
        with pytest.raises(
            errors.Fatal, match=r"separated by colons.*: \*\.pem \.npmrc"
        ):
            settings.load_settings({"CLAUDE_AIRLOCK_SHADOW": "*.pem .npmrc"}, missing)
        config = self.work / "config"
        config.write_text("CLAUDE_AIRLOCK_SHADOW=*.pem\t.npmrc\n")
        with pytest.raises(errors.Fatal, match="separated by colons"):
            settings.load_settings({}, str(config))
        # A blank in a name is matched by ?
        read = settings.load_settings({"CLAUDE_AIRLOCK_SHADOW": "my?keys.txt"}, missing)
        assert read.shadow == ("my?keys.txt",)

    def test_the_config_file_takes_all_but_the_per_project_ones(self):
        left_out = {s.name for s in settings.SETTINGS} - settings.CONFIG_FILE_SETTINGS
        assert left_out == {"EXTRA_DIRS", "EXTRA_DIRS_RO"}

    def test_help_says_the_version_pyproject_has(self):
        with open(ROOT / "pyproject.toml", "rb") as pyproject:
            assert tomllib.load(pyproject)["project"]["version"] == __version__
        first = self.launch("--help").stdout.splitlines()[0]
        assert first.startswith(f"claude-airlock {__version__} - Run Claude Code")

    def test_help_names_every_setting(self):
        said = self.launch("--help").stdout
        assert set(NAMED.findall(said)) == self.variables

    def test_the_readme_names_every_setting_and_no_other(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert set(NAMED.findall(readme)) == self.variables

    def test_the_docs_name_no_setting_that_is_not_one(self):
        for page in sorted((ROOT / "docs").glob("*.md")):
            named = set(NAMED.findall(page.read_text(encoding="utf-8")))
            assert named <= self.variables, page.name

    def test_the_docs_name_all_that_is_read_only_of_claudes_configuration(self):
        # The one list a session is given read-only and the check
        # watches, and what the docs say of it
        page = (ROOT / "docs" / "sandbox.md").read_text(encoding="utf-8")
        said = page.split("- **Claude's configuration.**", 1)[1].split("\n- ", 1)[0]
        named = set(re.findall(r"`([^`]+)`", said)) - {"~/.claude"}
        protected = {*settings.CONFIG_FILES, *settings.CONFIG_TREES}
        assert named - {"CLAUDE_AIRLOCK_RW_CONFIG=1"} == protected

    def test_every_link_between_the_docs_leads_somewhere(self):
        def anchors(page: Path) -> set[str]:
            text = re.sub(
                r"^```.*?^```", "", page.read_text(), flags=re.MULTILINE | re.DOTALL
            )
            headings = re.findall(r"^#{1,6} (.+)$", text, flags=re.MULTILINE)
            return {
                re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
                for h in headings
            }

        pages = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
        for page in pages:
            for target, anchor in re.findall(
                r"\]\(([^)#\s]*)#([\w-]+)\)", page.read_text()
            ):
                linked = (page.parent / target).resolve() if target else page
                assert anchor in anchors(linked), f"{page.name}: {target}#{anchor}"
            for target in re.findall(
                r"\]\(((?:\.\./)?(?:docs/)?[\w.-]+\.(?:md|png))\)", page.read_text()
            ):
                assert (page.parent / target).exists(), f"{page.name}: {target}"

    def test_a_session_is_told_of_no_setting_that_is_not_one(self):
        told = (ROOT / "docker" / "CLAUDE-airlock.md").read_text(encoding="utf-8")
        named = set(NAMED.findall(told)) - TOLD_TO_A_SESSION
        assert named <= self.variables

    def test_a_session_is_told_of_every_setting_it_is_given(self):
        told = (ROOT / "docker" / "CLAUDE-airlock.md").read_text(encoding="utf-8")
        (self.project / "docs").mkdir()
        flags = self.launch(
            "--add-dir-ro",
            "~/ref",
            SSH_AUTH_SOCK="/tmp/agent.sock",
            CLAUDE_AIRLOCK_SSH_AGENT="1",
            CLAUDE_AIRLOCK_RW_CONFIG="1",
            CLAUDE_AIRLOCK_SHARED_HISTORY="1",
            CLAUDE_AIRLOCK_API_LOG="1",
            CLAUDE_AIRLOCK_PROTECT="docs",
            CLAUDE_AIRLOCK_CPUS="2",
        ).flags
        given = {
            NAMED.match(flag[len("--env=") :]).group()
            for flag in flags
            if flag.startswith("--env=CLAUDE_AIRLOCK_")
        }
        assert {"CLAUDE_AIRLOCK_PROTECT", "CLAUDE_AIRLOCK_DIRS"} <= given
        assert given - {"CLAUDE_AIRLOCK_SANDBOX"} <= set(NAMED.findall(told))


class DashboardUrlTest(LauncherTest):
    """CLAUDE_AIRLOCK_DASHBOARD_URL, the address the dashboard is reached at
    from other machines."""

    NAME = "CLAUDE_AIRLOCK_DASHBOARD_URL"

    @pytest.mark.parametrize(
        ("said", "read"),
        [
            ("https://machine.tailnet.ts.net", "https://machine.tailnet.ts.net"),
            # As a browser or tailscale serve shows it
            ("https://Machine.tailnet.ts.net/", "https://machine.tailnet.ts.net"),
            ("https://machine.tailnet.ts.net:8443", None),
            ("http://machine", None),
            ("http://100.64.0.1:8080", None),
            ("", ""),
        ],
    )
    def test_read_from_the_config_file(self, said: str, read: str | None):
        config = self.work / "config"
        config.write_text(f"{self.NAME}={said}\n")
        taken = settings.load_settings({}, str(config)).dashboard_url
        assert taken == (said if read is None else read)

    @pytest.mark.parametrize(
        "said",
        [
            "machine.tailnet.ts.net",
            "ftp://machine.tailnet.ts.net",
            "https://",
            "https://machine..net",
            "https://-machine.net",
            "https://machine.net:",
            "https://machine.net:https",
            "https://machine.net/airlock",
            "https://machine.net//",
            "https://machine.net/?code=1",
            "https://user@machine.net",
            "https://machine.net\\@evil.example",
            "https://machine net",
            "https://" + "a" * 64 + ".net",
        ],
    )
    def test_what_is_no_address_of_a_site_is_refused(self, said: str):
        config = self.work / "config"
        config.write_text(f"{self.NAME}={said}\n")
        with pytest.raises(errors.Fatal, match=f"{self.NAME} must be an address"):
            settings.load_settings({}, str(config))

    def test_not_taken_from_the_environment(self):
        # A .env a session wrote would have the codes that let a browser
        # in printed for a site of its choice
        self.write_config(f"{self.NAME}=https://machine.tailnet.ts.net")
        for action in ((), ("--dashboard",), ("--dashboard", "--url")):
            refused = self.launch(*action, **{self.NAME: "https://evil.example"})
            assert refused.status == 1
            assert f"{self.NAME} is taken from " in refused.stderr
            assert "evil.example" not in refused.stdout + refused.stderr
            assert refused.calls == []
        # Set but empty says nothing, as of any text
        config = str(self.home / ".config" / "claude-airlock" / "config")
        read = settings.load_settings({self.NAME: ""}, config)
        assert read.dashboard_url == "https://machine.tailnet.ts.net"


class DashboardTerminalTest(LauncherTest):
    """CLAUDE_AIRLOCK_DASHBOARD_TERMINAL, the sessions typed into from the
    dashboard: the user's to turn on, in the config file."""

    NAME = "CLAUDE_AIRLOCK_DASHBOARD_TERMINAL"
    URL = "CLAUDE_AIRLOCK_DASHBOARD_URL"

    def read(self, *lines: str, env: dict[str, str] | None = None) -> settings.Settings:
        config = self.work / "config"
        config.write_text("".join(f"{line}\n" for line in lines))
        return settings.load_settings(env or {}, str(config))

    def test_off_unless_turned_on_with_an_address_of_https(self):
        assert self.read().dashboard_terminal is False
        url = f"{self.URL}=https://machine.tailnet.ts.net"
        assert self.read(url).dashboard_terminal is False
        assert self.read(url, f"{self.NAME}=1").dashboard_terminal is True

    @pytest.mark.parametrize("url", [None, "", "http://machine"])
    def test_refused_without_one(self, url: str | None):
        # What is typed, and the key to it, would go over the network as
        # they are, or be asked for by nobody
        lines = [f"{self.NAME}=1", *([] if url is None else [f"{self.URL}={url}"])]
        with pytest.raises(errors.Fatal, match=f"{self.NAME}.*{self.URL}"):
            self.read(*lines)

    def test_not_taken_from_the_environment(self):
        # Which a directory's .envrc sets
        with pytest.raises(errors.Fatal, match=self.NAME):
            self.read(env={self.NAME: "1"})

    def test_the_code_is_shown_on_this_machine_too_by_the_config_file_alone(self):
        code = "CLAUDE_AIRLOCK_DASHBOARD_CODE"
        assert self.read().dashboard_code is False
        assert self.read(f"{code}=1").dashboard_code is True
        with pytest.raises(errors.Fatal, match=code):
            self.read(env={code: "1"})

    def test_sessions_are_started_from_it_where_that_is_turned_on_too(self):
        start = "CLAUDE_AIRLOCK_DASHBOARD_START"
        shown = [f"{self.URL}=https://machine.tailnet.ts.net", f"{self.NAME}=1"]
        assert self.read(*shown).dashboard_start is False
        assert self.read(*shown, f"{start}=1").dashboard_start is True
        # Asked for with the key to the terminals, and shown in one
        with pytest.raises(errors.Fatal, match=f"{start}=1 needs {self.NAME}=1"):
            self.read(shown[0], f"{start}=1")
        with pytest.raises(errors.Fatal, match=start):
            self.read(*shown, env={start: "1"})


class PassedEnvironmentTest(LauncherTest):
    """CLAUDE_AIRLOCK_PASS_ENV, the variables of the host's environment a
    session is passed: names of variables, none of the sandbox's own."""

    def test_the_api_key_and_gh_token_are_passed_unless_others_are_listed(self):
        missing = str(self.work / "no-config")
        config = self.work / "config"
        default = ("ANTHROPIC_API_KEY", "GH_TOKEN")
        assert settings.load_settings({}, missing).pass_env == default
        config.write_text("CLAUDE_AIRLOCK_PASS_ENV=GITLAB_TOKEN:UV_PUBLISH_TOKEN\n")
        listed = ("GITLAB_TOKEN", "UV_PUBLISH_TOKEN")
        assert settings.load_settings({}, str(config)).pass_env == listed
        # The environment wins, each name once, and empty passes none, as
        # it does in the file
        env = {"CLAUDE_AIRLOCK_PASS_ENV": "NPM_TOKEN::NPM_TOKEN"}
        assert settings.load_settings(env, str(config)).pass_env == ("NPM_TOKEN",)
        env = {"CLAUDE_AIRLOCK_PASS_ENV": ""}
        assert settings.load_settings(env, str(config)).pass_env == ()
        config.write_text("CLAUDE_AIRLOCK_PASS_ENV=\n")
        assert settings.load_settings({}, str(config)).pass_env == ()

    def test_what_is_no_variable_or_is_the_sandboxs_own_is_refused(
        self, subtests: pytest.Subtests
    ):
        missing = str(self.work / "no-config")
        config = self.work / "config"
        refused = (
            # What names no variable
            *("1TOKEN", "GITLAB-TOKEN", "A=B", "TOKÉN", "GITLAB TOKEN"),
            # What the launcher and the image set, in either case
            *("HOME", "PATH", "TERM", "http_proxy", "NO_PROXY", "DO_NOT_TRACK"),
            *("SHELL", "GOPATH", "NODE_PATH", "GH_TELEMETRY", "all_proxy"),
            *("ENABLE_CLAUDEAI_MCP_SERVERS", "DISABLE_TELEMETRY", "GIT_SSH_COMMAND"),
            *("SSH_AUTH_SOCK", "DOCKER_HOST", "OTEL_LOG_RAW_API_BODIES", "LD_PRELOAD"),
            # What Claude Code reads: how it runs and where it sends
            *("CLAUDE_CONFIG_DIR", "CLAUDE_AIRLOCK_NET_FILTER", "MCP_TIMEOUT"),
            *("anthropic_base_url", "ANTHROPIC_AUTH_TOKEN", "BASH_ENV"),
        )
        wanted = "must be names of variables of your own"
        for name in refused:
            with subtests.test(name=name):
                env = {"CLAUDE_AIRLOCK_PASS_ENV": f"GITLAB_TOKEN:{name}"}
                with pytest.raises(
                    errors.Fatal, match=f"{wanted}.*: {re.escape(name)}$"
                ):
                    settings.load_settings(env, missing)
                config.write_text(f"CLAUDE_AIRLOCK_PASS_ENV={name}\n", encoding="utf-8")
                with pytest.raises(errors.Fatal, match=wanted):
                    settings.load_settings({}, str(config))
        # Claude Code's logins change nothing of where it sends, and the
        # tokens of the image's tools are the user's own
        passed = (
            *("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "GITHUB_TOKEN"),
            *("GITLAB_TOKEN", "gitlab_token", "UV_PUBLISH_TOKEN", "NODE_AUTH_TOKEN"),
            *("CARGO_REGISTRY_TOKEN", "TWINE_PASSWORD", "_TOKEN"),
        )
        env = {"CLAUDE_AIRLOCK_PASS_ENV": ":".join(passed)}
        assert settings.load_settings(env, missing).pass_env == passed

    def test_nothing_the_image_sets_can_be_passed_in_its_place(self):
        # Every ENV of its parts, a continued one read on: docker run
        # would take the host's value over the image's
        parts = [
            *(ROOT / "docker").glob("*.Dockerfile"),
            *(ROOT / "docker" / "features").glob("*.Dockerfile"),
        ]
        set_by_image = set()
        for part in parts:
            text = part.read_text(encoding="utf-8").replace("\\\n", " ")
            for line in text.splitlines():
                words = line.split()
                if words[:1] == ["ENV"]:
                    set_by_image |= {w.split("=", 1)[0] for w in words[1:] if "=" in w}
        assert {"PATH", "GOPATH", "GH_TELEMETRY", "UV_PYTHON_BIN_DIR"} <= set_by_image
        assert sorted(n for n in set_by_image if n not in settings.SANDBOX_ENV) == []

    def test_a_launch_that_would_pass_one_of_the_sandboxs_own_is_refused(self):
        listed = {"CLAUDE_AIRLOCK_PASS_ENV": "GITLAB_TOKEN:HOME"}
        result = self.launch(**listed)
        self.assert_refused(
            result, "CLAUDE_AIRLOCK_PASS_ENV must be names of variables of your own"
        )

    def test_no_variable_a_session_is_given_could_be_passed_in_its_place(
        self, unix_socket: str
    ):
        # What the launcher sets with its doors open, a filtered network,
        # the requests to the model kept and a program driving claude: all
        # of the sandbox's own, but for what is passed
        driven = dict.fromkeys(session.DRIVER_PASSED, "1")
        passed = {
            "CLAUDE_AIRLOCK_PASS_ENV": "ANTHROPIC_API_KEY:GITLAB_TOKEN",
            "ANTHROPIC_API_KEY": "k",
            "GITLAB_TOKEN": "t",
        }
        result = self.launch(
            *AGENT_SDK_ARGS,
            SSH_AUTH_SOCK="/tmp/agent.sock",
            CLAUDE_AIRLOCK_SSH_AGENT="1",
            CLAUDE_AIRLOCK_NET_FILTER="1",
            CLAUDE_AIRLOCK_API_LOG="1",
            CLAUDE_AIRLOCK_RW_CONFIG="1",
            CLAUDE_AIRLOCK_SHARED_HISTORY="1",
            CLAUDE_AIRLOCK_CPUS="2",
            CLAUDE_BUFFER_NAME="*claude*",
            **driven,
            **passed,
        )
        assert result.status == 0, result.stderr
        # And the door of the Docker socket, which a launch opens where
        # the host has the socket, as a check run here does not
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", unix_socket):
            door = socket_proxy.socket_proxy_args(
                settings.Settings(docker_socket=settings.SocketAccess.LIMITED)
            )
        given = {
            flag.removeprefix("--env=").split("=", 1)[0]
            for flag in [*result.flags, *door]
            if flag.startswith("--env=")
        }
        doors = {"SSH_AUTH_SOCK", "HTTPS_PROXY", "GIT_SSH_COMMAND", "DOCKER_HOST"}
        assert {*doors, "OTEL_LOG_RAW_API_BODIES", *driven} <= given
        mine = sorted(name for name in given if name not in settings.SANDBOX_ENV)
        assert mine == ["ANTHROPIC_API_KEY", "GITLAB_TOKEN"]


class BaseDirectoryTest(LauncherTest):
    """The directories of the XDG spec the launcher reads its config from
    and keeps its records in: as the environment sets them when absolute,
    the defaults when not, as the spec has it. Taken as they are, relative
    ones would lead from the project, which a session can write. What an
    absolute one moves away from the home's is said at each launch."""

    @pytest.fixture(autouse=True)
    def in_the_project(self, sandbox: None, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(self.project)
        monkeypatch.delenv("PWD", raising=False)

    def test_absolute_ones_are_taken(self):
        elsewhere = self.work / "elsewhere"
        host = settings.detect_host(
            {
                "HOME": str(self.home),
                "XDG_CONFIG_HOME": str(elsewhere / "config"),
                "XDG_STATE_HOME": str(elsewhere / "state"),
            }
        )
        assert host.config_home == str(elsewhere / "config")
        assert host.state_home == str(elsewhere / "state")

    def test_relative_or_empty_ones_are_the_defaults(self, subtests: pytest.Subtests):
        for said in ("", ".config", "./state", "rel/dir"):
            with subtests.test(said=said):
                host = settings.detect_host(
                    {
                        "HOME": str(self.home),
                        "XDG_CONFIG_HOME": said,
                        "XDG_STATE_HOME": said,
                    }
                )
                assert host.config_home == str(self.home / ".config")
                assert host.state_home == str(self.home / ".local" / "state")

    def test_the_launcher_compiles_to_no_directory_they_name(self):
        # Not a relative one, nor an absolute one, which a project's .envrc
        # could point into the project (see CompiledApartTest)
        for said in ("state", str(self.project / "state")):
            environment = {
                "HOME": str(self.home),
                "PATH": os.environ["PATH"],
                "XDG_STATE_HOME": said,
            }
            result = subprocess.run(
                [sys.executable, str(LAUNCHER), "--help"],
                cwd=self.project,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            assert not (self.project / "state").exists()

    def test_what_they_move_of_the_launchers_own_is_said(self):
        # As a .env a session wrote could: the config read from elsewhere,
        # or from nowhere, and records that know nothing of the earlier
        # sessions'
        yours = self.home / ".config" / "claude-airlock"
        yours.mkdir(parents=True, exist_ok=True)
        self.state.mkdir(parents=True, exist_ok=True)
        elsewhere = self.work / "elsewhere"
        env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": "/nonexistent",
            "XDG_STATE_HOME": str(elsewhere),
        }
        config = (
            "XDG_CONFIG_HOME=/nonexistent of the environment has the launcher"
            " read its config from /nonexistent/claude-airlock, not"
            f" {yours}: unset it if it is not yours"
        )
        records = (
            f"XDG_STATE_HOME={elsewhere} of the environment has the launcher"
            f" keep its records in {elsewhere / 'claude-airlock'}, not"
            f" {self.state}: unset it if it is not yours"
        )
        assert settings.moved(env, settings.detect_host(env)) == [config, records]
        # Not where they lead where the home's are, by a link too
        linked = self.work / "linked"
        linked.symlink_to(self.home / ".config")
        same = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(linked),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
        }
        assert settings.moved(same, settings.detect_host(same)) == []
        # Nor where the home holds none of the launcher's: the user's own
        # are where they lead
        other = {**env, "HOME": str(self.work / "other")}
        assert settings.moved(other, settings.detect_host(other)) == []


class ConfigWrittenTest(LauncherTest):
    """The config file is read only where no session writes: kept as a
    link of its own into a repository of dotfiles a session is given (stow
    --no-folding, dotbot), a session would rewrite how the next one is
    sandboxed, the filter off and the SSH agent on."""

    @pytest.fixture(autouse=True)
    def dotfiles_made(self, sandbox: None) -> None:
        self.dotfiles = self.home / "dotfiles"
        self.dotfiles.mkdir()
        self.config = self.home / ".config" / "claude-airlock" / "config"
        self.config.parent.mkdir(parents=True)

    def kept_in(self, directory: Path) -> Path:
        """The config, kept in a directory as a link to it. The file."""
        kept = directory / "airlock-config"
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("CLAUDE_AIRLOCK_MEMORY=8g\n")
        self.config.symlink_to(kept)
        return kept

    def refused(self, kept: Path, directory: Path, through: str = "") -> str:
        """What is said of the config, kept where a session writes."""
        how = f" through {through}, a link" if through else ","
        return (
            f"refusing to read {self.config}: it leads to {kept}{how} in"
            f" {directory}, which a session can write, or could at an earlier"
            " launch. It decides how a session is sandboxed: keep it, and what"
            " it leads to, outside every directory a session is given"
        )

    def test_a_config_in_a_directory_a_session_was_given_is_refused(self):
        assert self.launch_anew("--add-dir", str(self.dotfiles)).status == 0
        kept = self.kept_in(self.dotfiles)
        said = self.refused(kept, self.dotfiles)
        self.assert_refused(self.launch_anew(), said)
        # With no session at all, as it is read for each
        for action in ("--dockerfile", "--rebuild", "--net-log"):
            result = self.launch_anew(action)
            assert result.status == 1
            assert said in result.stderr
            assert result.calls == []
        # Nor through a link there that leads out, which a session points
        self.config.unlink()
        elsewhere = self.home / "elsewhere" / "config"
        elsewhere.parent.mkdir()
        elsewhere.write_text("")
        (self.dotfiles / "config").symlink_to(elsewhere)
        self.config.symlink_to(self.dotfiles / "config")
        said = self.refused(elsewhere, self.dotfiles, str(self.dotfiles / "config"))
        self.assert_refused(self.launch_anew(), said)
        # Kept where no session writes, it is read
        self.config.unlink()
        self.config.symlink_to(elsewhere)
        assert self.launch_anew().status == 0

    def test_a_config_in_a_directory_this_session_is_given_is_refused(self):
        # Never given before: refused before the session starts, which
        # would write it for the next launch to read
        kept = self.kept_in(self.dotfiles)
        said = self.refused(kept, self.dotfiles)
        self.assert_refused(self.launch_anew("--add-dir", str(self.dotfiles)), said)
        self.assert_refused(self.launch_anew(cwd=self.dotfiles), said)
        # Nor remembered for it: no session was given it
        assert self.launch_anew().status == 0

    def test_a_config_where_a_session_writes_of_claude_is_refused(self):
        # The plugins, which every session writes, kept elsewhere
        plugins = self.home / "kit" / "plugins"
        plugins.mkdir(parents=True)
        (self.home / ".claude" / "plugins").symlink_to(plugins)
        kept = self.kept_in(plugins)
        said = self.refused(kept, self.home / ".claude" / "plugins")
        self.assert_refused(self.launch_anew(), said)

    def test_a_config_of_more_than_one_name_is_refused(self):
        # Where the other name is cannot be told
        kept = self.home / "kept-config"
        kept.write_text("")
        os.link(kept, self.config)
        result = self.launch_anew()
        self.assert_refused(
            result,
            f"refusing to read {self.config}: it is a file of 2 names (a hard"
            " link), and where the others are cannot be told",
        )


class WorkingDirectoryTest:
    """A working directory the launcher cannot name its records by is
    said in a line."""

    def test_one_that_was_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        gone = tmp_path / "gone"
        gone.mkdir()
        monkeypatch.chdir(gone)
        gone.rmdir()
        with pytest.raises(errors.Fatal, match="the working directory was removed"):
            settings.detect_host({"HOME": str(tmp_path)})

    def test_one_whose_path_is_no_utf8(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        odd = os.path.join(os.fsencode(tmp_path), b"caf\xe9")
        try:
            os.mkdir(odd)
        except OSError:
            pytest.skip("the filesystem takes no name that is not UTF-8")
        monkeypatch.chdir(os.fsdecode(odd))
        monkeypatch.delenv("PWD", raising=False)
        with pytest.raises(
            errors.Fatal, match=r"project is not UTF-8, rename it: .*caf\\xe9$"
        ):
            settings.detect_host({"HOME": str(tmp_path)})
