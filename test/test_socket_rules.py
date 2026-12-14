"""What the rules of the Docker socket proxy let through, in each mode,
and those of the dashboard's own proxy: the paths of the Docker API that
match what the rules allow. HAProxy is not run here, its regular
expressions are read out of the rules."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_airlock import settings
from claude_airlock.dashboard.host import sidecar
from claude_airlock.sandbox.net.socket_proxy import PROXY_RULES

DOCKERFILE_DIR = settings.DOCKERFILE_DIR
SocketAccess = settings.SocketAccess

ACL = re.compile(r"^\s*acl\s+(\w+)\s+path -m reg (\S+)$", re.MULTILINE)
ALLOW = re.compile(r"^\s*http-request allow if (.+)$", re.MULTILINE)

# Reads that a mode may answer from the daemon, by the first mode that does
LIMITED_READS = (
    "/_ping",
    "/v1.47/version",
    "/containers/json",
    "/v1.47/containers/json",
    "/v1.47/containers/web_1/logs",
)
FULL_READS = (
    "/v1.47/info",
    "/v1.47/events",
    "/v1.47/containers/web_1/json",
    "/v1.47/containers/0123abcd/stats",
    "/containers/web.1/top",
)
# What no mode answers: GETs that write to a container or hand out its
# files, what is not a container's, and paths made to pass for an allowed one
NEVER = (
    "/v1.47/containers/web_1/attach/ws",
    "/v1.47/containers/web_1/archive",
    "/v1.47/containers/web_1/export",
    "/v1.47/containers/web_1/changes",
    "/v1.47/containers/web_1/json/../attach/ws",
    "/v1.47/containers/web_1/attach/ws/json",
    "/v1.47/containers/web_1%2Fattach%2Fws/json",
    "/v1.47/containers/web_1/logs/",
    "/v1.47/containers/a/b/logs",
    # Not a container's id nor its name, which starts with a letter or a
    # digit: what the daemon takes for a step up the path
    "/v1.47/containers/../logs",
    "/v1.47/containers/./json",
    "/containers/..json/json",
    "/containers/-x/logs",
    "/v1.47/images/json",
    "/v1.47/volumes",
    "/v1.47/networks",
    "/v1.47/exec/0123abcd/json",
    "/v1.47/containers",
    "//containers/json",
    "/v1.47/v1.47/containers/json",
    # A version of the API padded out, which docker reads as 1.47: the
    # container would fall off the line the proxy logs
    "/v1." + "0" * 950 + "47/containers/web_1/logs",
)


def allowed_by(file: str) -> list[re.Pattern[str]]:
    """The patterns of the paths the rules of a file pass on to the
    daemon."""
    rules = Path(DOCKERFILE_DIR, file).read_text()
    patterns = dict(ACL.findall(rules))
    (allow,) = ALLOW.findall(rules)
    return [re.compile(patterns[name]) for name in allow.split(" or ")]


def allowed_paths(mode: SocketAccess) -> list[re.Pattern[str]]:
    """The patterns of the paths the rules of a mode pass on to the
    daemon."""
    return allowed_by(PROXY_RULES[mode])


def passes(mode: SocketAccess, path: str) -> bool:
    # HAProxy's reg is a search, as the rules are anchored for
    return any(pattern.search(path) for pattern in allowed_paths(mode))


@pytest.mark.parametrize("mode", list(PROXY_RULES))
class SocketRulesTest:
    def test_what_every_mode_reads_passes(self, mode: SocketAccess):
        for path in LIMITED_READS:
            assert passes(mode, path), path

    def test_what_writes_or_reads_files_never_passes(self, mode: SocketAccess):
        for path in NEVER:
            assert not passes(mode, path), path

    def test_every_pattern_is_anchored_at_both_ends(self, mode: SocketAccess):
        for pattern in allowed_paths(mode):
            assert pattern.pattern.startswith("^"), pattern.pattern
            assert pattern.pattern.endswith("$"), pattern.pattern

    def test_only_reads_are_let_through(self, mode: SocketAccess):
        rules = Path(DOCKERFILE_DIR, PROXY_RULES[mode]).read_text()
        refusal = rules.index("http-request deny unless METH_GET")
        assert refusal < rules.index("http-request allow")
        # Whatever no rule allowed is denied, not passed on
        assert re.search(r"http-request allow .*\n\s*http-request deny\n", rules)


class ModesTest:
    def test_the_real_inspect_stats_and_top_are_of_full_alone(self):
        for path in FULL_READS:
            assert passes(SocketAccess.FULL, path), path
            assert not passes(SocketAccess.LIMITED, path), path

    def test_no_mode_passes_what_asks_for_another_protocol(self):
        for mode in SocketAccess:
            if mode not in PROXY_RULES:
                continue
            rules = Path(DOCKERFILE_DIR, PROXY_RULES[mode]).read_text()
            refusal = rules.index("http-request deny if { req.hdr(Upgrade) -m found }")
            assert refusal < rules.index("http-request allow"), mode


# What the dashboard asks of docker: which containers there are, and what
# the docker CLI asks before it
LISTING = ("/_ping", "/v1.47/version", "/containers/json", "/v1.47/containers/json")
# What it is never answered, on top of NEVER: what a session with the
# socket is given to read, and paths made to pass for the listing
NOT_THE_DASHBOARDS = (
    "/v1.47/containers/web_1/logs",
    "/v1.47/containers/claude-proj/json",
    "/v1.47/containers/json/",
    "/v1.47/containers/json/x",
    "/v1.47/containers/json%2F..%2Fweb_1%2Flogs",
    "/v1.470000/containers/json",
    "/v1.47/version/",
    "/_ping/x",
)


class DashboardRulesTest:
    """The rules of the proxy the dashboard lists the containers through
    (docker/dashboard-socket-proxy.cfg): it holds the host's Docker
    socket, and what reads every transcript is on its network."""

    def passes(self, path: str) -> bool:
        return any(pattern.search(path) for pattern in allowed_by(sidecar.PROXY_RULES))

    def test_listing_the_containers_passes(self):
        for path in LISTING:
            assert self.passes(path), path

    def test_nothing_else_passes(self):
        # No logs, no inspect, no stats, nothing of an image or a volume
        for path in (*NOT_THE_DASHBOARDS, *FULL_READS, *NEVER):
            assert not self.passes(path), path

    def test_every_pattern_is_anchored_at_both_ends(self):
        patterns = allowed_by(sidecar.PROXY_RULES)
        assert len(patterns) == 2
        for pattern in patterns:
            assert pattern.pattern.startswith("^"), pattern.pattern
            assert pattern.pattern.endswith("$"), pattern.pattern

    def test_only_reads_are_let_through_and_no_other_protocol(self):
        rules = Path(DOCKERFILE_DIR, sidecar.PROXY_RULES).read_text()
        allow = rules.index("http-request allow")
        assert rules.index("http-request deny unless METH_GET") < allow
        assert rules.index("http-request deny if { req.hdr(Upgrade) -m found }") < allow
        # Whatever no rule allowed is denied, not passed on
        assert re.search(r"http-request allow .*\n\s*http-request deny\n", rules)
        assert rules.count("http-request allow") == 1

    def test_it_holds_no_more_connections_than_the_launcher_sizes_it_for(self):
        rules = Path(DOCKERFILE_DIR, sidecar.PROXY_RULES).read_text().splitlines()
        assert f"    maxconn {sidecar.PROXY_CONNECTIONS}" in rules
