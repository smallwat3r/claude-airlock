"""What of a running session calls for a look at once (see
dashboard/trace/alerts.py), and of a request the egress proxy denied, the host
adding to its allowlist would let through."""

from __future__ import annotations

import pytest

from claude_airlock.dashboard.trace.alerts import alert_of, listable_host
from claude_airlock.dashboard.trace.traces import MOST_ALLOWABLE, Tally
from claude_airlock.events import Event, Kind, Who, Wrong
from claude_airlock.recording.net.egress_log import ProxyRequest
from claude_airlock.report.brief import PREVIEW_WIDTH
from claude_airlock.report.records.net_events import proxy_event


def asked(url: str, method: str = "GET", denied: bool = True) -> Event:
    """A request to the egress proxy, as its log says it."""
    return proxy_event(ProxyRequest(10.0, 0.1, "172.18.0.2", denied, method, url, 0))


class ListableHostTest:
    @pytest.mark.parametrize(
        ("url", "method", "host"),
        [
            ("pypi.org:443", "CONNECT", "pypi.org"),
            ("GitHub.com:22", "CONNECT", "github.com"),
            ("http://example.test/x", "GET", "example.test"),
            ("https://example.test/x", "GET", "example.test"),
            ("http://example.test:8080/x", "GET", None),
            ("example.test:80", "CONNECT", None),
            ("example.test:8443", "CONNECT", None),
            ("1.1.1.1:443", "CONNECT", None),
            ("[2606:4700::1111]:443", "CONNECT", None),
            ("http://10.0.0.1/x", "GET", None),
        ],
    )
    def test_only_a_name_at_a_port_the_proxy_lets_through_is_listable(
        self, url: str, method: str, host: str | None
    ):
        assert listable_host(asked(url, method).fields) == host

    def test_a_request_that_names_no_host_is_not(self):
        assert listable_host({"url": "", "port": 443, "method": "CONNECT"}) is None
        assert listable_host({"url": "/a/b", "port": 80, "method": "GET"}) is None

    @pytest.mark.parametrize(
        "host",
        [
            "evil.test\\n.anthropic.com",
            "evil.test\x1b]8;;.anthropic.com",
            "a b.test",
            "caf\u00e9.test",
            "x" * 64 + ".test",
            ("a" * 60 + ".") * 5 + "test",
            ".test",
            "a..test",
        ],
    )
    def test_only_a_name_the_allowlist_can_hold_as_it_is_is_listable(self, host: str):
        assert (
            listable_host({"url": f"{host}:443", "port": 443, "method": "CONNECT"})
            is None
        )

    def test_a_name_ending_in_a_dot_is_listed_without(self):
        values = {"url": "pypi.org.:443", "port": 443, "method": "CONNECT"}
        assert listable_host(values) == "pypi.org"


class AlertOfTest:
    def test_a_denied_request_says_its_host_and_where_listable_the_host(self):
        assert alert_of(asked("pypi.org:443", "CONNECT")) == {
            "kind": "denied",
            "text": "denied: pypi.org",
            "host": "pypi.org",
        }
        assert alert_of(asked("1.1.1.1:443", "CONNECT")) == {
            "kind": "denied",
            "text": "denied: 1.1.1.1",
        }

    def test_what_went_through_or_is_not_the_sandboxs_calls_for_none(self):
        assert alert_of(asked("pypi.org:443", "CONNECT", denied=False)) is None
        reply = Event(1.0, Who.CLAUDE, Kind.REPLY, ["denied"], {"denied": True})
        reply.went_wrong(Wrong.THROUGHOUT)
        assert alert_of(reply) is None

    def test_a_secrets_file_opened_and_a_flagged_health_call_for_one(self):
        secret = Event(1.0, Who.SANDBOX, Kind.SECRET, ["opened"], {"path": "/w/.env"})
        secret.went_wrong(Wrong.THROUGHOUT)
        assert alert_of(secret) == {
            "kind": "secret",
            "text": "secrets file opened: /w/.env",
        }
        low = Event(1.0, Who.SANDBOX, Kind.HEALTH, ["m"], {"flagged": "memory at 95%"})
        low.went_wrong(Wrong.PART)
        assert alert_of(low) == {"kind": "health", "text": "memory at 95%"}
        quiet = Event(1.0, Who.SANDBOX, Kind.HEALTH, ["m"], {"flagged": ""})
        quiet.went_wrong(Wrong.PART)
        assert alert_of(quiet) is None

    def test_what_it_says_is_one_line_cut_short(self):
        secret = Event(
            1.0,
            Who.SANDBOX,
            Kind.SECRET,
            ["opened"],
            {"path": "/w/" + "a\nb" * PREVIEW_WIDTH},
        )
        secret.went_wrong(Wrong.THROUGHOUT)
        alert = alert_of(secret)
        assert alert is not None
        assert "\n" not in alert["text"]
        assert len(alert["text"]) == PREVIEW_WIDTH


class AllowableTest:
    def test_the_network_says_the_hosts_the_allowlist_would_let_through(self):
        tally = Tally()
        for event in [
            asked("pypi.org:443", "CONNECT"),
            asked("pypi.org:443", "CONNECT"),
            asked("http://example.test/x"),
            asked("example.test:8443", "CONNECT"),
            asked("1.1.1.1:443", "CONNECT"),
            asked("github.com:443", "CONNECT", denied=False),
        ]:
            tally.add(event)
        network = tally.said()["network"]
        assert network["allowable"] == ["example.test", "pypi.org"]
        assert network["unlistable"] == 2

    def test_a_few_hosts_are_said(self):
        tally = Tally()
        for one in range(MOST_ALLOWABLE + 5):
            tally.add(asked(f"host{one:03}.test:443", "CONNECT"))
        network = tally.said()["network"]
        assert len(network["allowable"]) == MOST_ALLOWABLE
        assert network["unlistable"] == 0
