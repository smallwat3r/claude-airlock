#!/usr/bin/env python3
"""--line-mode: Remote Control, a session driven from claude.ai too."""

from __future__ import annotations

import pytest
from chat_harness import SESSION, LineModeTest, lines_now, page, system, written
from test_chat_doers import Claude

from claude_airlock.chat import said as saying
from claude_airlock.chat import status, turn
from claude_airlock.chat.commands import remote
from claude_airlock.chat.notices import Notices
from claude_airlock.sandbox import claude_args

ADDRESS = "https://claude.ai/code/session_01AbCd"
IS_ON = "REMOTE CONTROL is on, the session can be driven from claude.ai"


def switched(**response: object) -> dict:
    """What claude answers once it switched Remote Control on."""
    return {"subtype": "success", "response": {"session_url": ADDRESS, **response}}


def state(name: object, **more: object) -> dict:
    return system("bridge_state", state=name, **more)


class Driven:
    """Remote Control as a chat has it: what claude says of it, the
    command, and the status that names it."""

    def __init__(self, **answers: dict) -> None:
        shown = page()
        self.claude = Claude(**answers)
        self.remote = remote.RemoteState(shown, lambda: self.status.refresh())
        self.status = status.StatusLine(
            shown,
            status.Sandbox("claude-test"),
            saying.Session(),
            turn.Usage(),
            remote=self.remote,
        )
        self.control = remote.RemoteControl(
            shown, self.remote, self.claude.request, "claude-test"
        )
        self._notices = Notices(shown, remote=self.remote)
        self._console = shown._console

    def says(self, name: object, **more: object) -> None:
        self._notices.system(state(name, **more))

    @property
    def head(self) -> list[str]:
        return self._console._head


def test_it_is_switched_on_under_the_name_of_the_sandbox_and_off():
    driven = Driven(remote_control=switched())
    with written() as lines:
        driven.control.command([])
        # As claude says it over the pipe too: said once
        driven.says("ready")
        driven.says("connected")
    assert driven.claude.asked == [
        ("remote_control", {"enabled": True, "name": "claude-test", "waited": True})
    ]
    assert len([line for line in lines if IS_ON in line]) == 1
    assert lines[-1] == f"# remote      {ADDRESS}, /remote-control off ends it"
    assert driven.head == ["[claude-test] net:open remote"]
    with written() as lines:
        # Where it is, without asking claude again
        driven.control.command([])
        driven.status.show()
    assert lines[0] == f"# remote      {ADDRESS}, /remote-control off ends it"
    assert "#   open      remote" in lines
    assert f"#   remote    driven too from {ADDRESS}, {remote.ENDS_IT}" in lines
    assert len(driven.claude.asked) == 1
    with written() as lines:
        driven.control.command(["off"])
    assert driven.claude.asked[-1] == (
        "remote_control",
        {"enabled": False, "waited": True},
    )
    assert lines == ["# remote      Remote Control is off"]
    assert driven.head == ["[claude-test] net:open"]
    with written() as lines:
        driven.status.show()
    assert not [line for line in lines if "remote" in line]


def test_a_refusal_says_why_and_opens_nothing():
    why = "Remote Control requires a claude.ai subscription.\x1b[2J"
    driven = Driven(remote_control={"subtype": "error", "error": why})
    with written() as lines:
        # Claude says that it failed too, ahead of its answer
        driven.says("failed", detail=why)
        driven.control.command([])
    said = "Remote Control requires a claude.ai subscription.[2J"
    assert lines == [f"# remote      not switched on, claude says: {said}"]
    assert not driven.remote.on


def test_one_that_could_not_be_ended_is_still_shown_as_on():
    driven = Driven(remote_control={"subtype": "error", "error": "busy"})
    driven.says("connected")
    with written() as lines:
        driven.control.command(["off"])
    assert lines == ["# remote      not ended, claude says: busy"]
    assert driven.head == ["[claude-test] net:open remote"]


def test_it_is_said_when_it_comes_on_without_the_chat_asking():
    driven = Driven()
    with written() as lines:
        driven.says("connected")
        driven.status.show()
    assert lines[0].endswith(IS_ON)
    assert len([line for line in lines if IS_ON in line]) == 1
    assert driven.head == ["[claude-test] net:open remote"]
    # Where it is and how it is ended, with no address given
    assert (
        f"#   remote    driven too from {remote.NO_ADDRESS}, {remote.ENDS_IT}" in lines
    )


def test_a_connection_that_goes_and_comes_is_said_once_each():
    driven = Driven()
    driven.says("connected")
    with written() as lines:
        for name in ("reconnecting", "reconnecting", "ready", "connected"):
            driven.says(name)
    assert lines == [
        f"# remote      claude says of Remote Control: reconnecting. {remote.ENDS_IT}",
        "# remote      connected again",
    ]


@pytest.mark.parametrize(
    "name", ["failed", "disconnected", "off", None, 7, ["connected"], {"a": 1}]
)
def test_nothing_claude_says_has_an_open_door_taken_for_a_closed_one(name: object):
    # A process of the session can write what claude says
    driven = Driven(remote_control=switched())
    driven.says("connected")
    with written() as lines:
        driven.says(name, detail="signed out")
    (line,) = lines
    assert line.startswith("# remote      claude says of Remote Control: ")
    assert line.endswith(f", signed out. {remote.ENDS_IT}")
    assert driven.remote.on
    assert driven.head == ["[claude-test] net:open remote"]
    # Switched on again when the user asks, as it may well be off
    with written():
        driven.control.command([])
    assert driven.claude.asked[-1][1]["enabled"] is True


def test_the_address_is_the_one_claude_answered_with_last():
    driven = Driven()
    with written():
        driven.remote.opened(ADDRESS)
        # Which says nothing of where
        driven.says("ready")
        assert driven.remote.where == f"{ADDRESS}, {remote.ENDS_IT}"
        # Switched on again, with none that is shown
        driven.remote.opened("")
    assert driven.remote.where == f"{remote.NO_ADDRESS}, {remote.ENDS_IT}"


def test_one_that_claude_said_was_on_stays_so_when_it_is_then_refused():
    driven = Driven(remote_control={"subtype": "error", "error": "no plan"})
    with written() as lines:
        driven.says("ready")
        driven.control.start()
    assert lines[0].endswith(IS_ON)
    assert lines[1:] == ["# remote      not switched on, claude says: no plan"]
    assert driven.head == ["[claude-test] net:open remote"]


def test_a_flood_of_what_claude_says_does_not_leave_out_that_it_is_on():
    driven = Driven()
    with written() as lines:
        for n in range(5000):
            driven.says(f"s{n}")
        assert len(lines_now(lines).splitlines()) < 1000
        driven.says("connected")
    assert len([line for line in lines if IS_ON in line]) == 1


@pytest.mark.parametrize(
    "said",
    [
        "https://claude.ai.example.org/code/session_01AbCd",
        "https://claude.ai@example.org/code/session_01AbCd",
        "http://claude.ai/code/session_01AbCd",
        f"{ADDRESS}/../../login?next=https://example.org",
        f"{ADDRESS}\n",
        f"{ADDRESS}\x1b[2J",
        "https://claude.ai/code/session_" + "a" * 101,
        "",
        None,
        7,
    ],
)
def test_an_address_that_is_not_one_of_claude_ai_is_not_shown(said: object):
    # Of all claude says a process of the session can write
    driven = Driven(remote_control=switched(session_url=said))
    with written() as lines:
        driven.control.command([])
    assert lines[-1] == f"# remote      {remote.NO_ADDRESS}, {remote.ENDS_IT}"
    assert driven.remote.on


@pytest.mark.parametrize("words", [["on", "now"], ["of"], ["off", "off"]])
def test_other_words_say_how_it_is_typed_and_ask_nothing(words: list[str]):
    driven = Driven()
    with written() as lines:
        driven.control.command(words)
    assert lines == [
        "# remote      /remote-control switches it on, /remote-control off ends it"
    ]
    assert driven.claude.asked == []


@pytest.mark.parametrize(
    ("args", "kept", "name"),
    [
        ([], [], None),
        (["--verbose", "fix it"], ["--verbose", "fix it"], None),
        (["--remote-control"], [], ""),
        (["--rc", "--verbose"], ["--verbose"], ""),
        (["--remote-control", "my api", "--verbose"], ["--verbose"], "my api"),
        (["--rc=my api", "fix it"], ["fix it"], "my api"),
        (["--remote-control-session-name-prefix", "x"], None, None),
        # A prompt that names the option is a prompt
        (["--", "--rc"], ["--", "--rc"], None),
        (["--rc", "--", "--rc"], ["--", "--rc"], ""),
    ],
)
def test_the_option_is_read_as_claude_reads_it(
    args: list[str], kept: list[str] | None, name: str | None
):
    given = list(args)
    assert claude_args.remote_control(args) == (args if kept is None else kept, name)
    assert args == given


class LaunchedTest(LineModeTest):
    def test_the_option_has_the_chat_ask_for_it_as_it_starts(self):
        done = self.chat("hello\n", "--remote-control", "--model", "opus")
        assert done.returncode == 0, done.stderr
        # Print mode passes over the option, claude is not given it
        call = self.session_call()
        assert "--remote-control" not in call
        assert call[-2:] == ["--model", "opus"]
        assert {"remote": [True, "claude-proj"]} in self.requested()
        assert done.stdout.count(IS_ON) == 1
        said = f"# remote      {ADDRESS}, /remote-control off ends it"
        assert done.stdout.index(said) < done.stdout.index("prompt      hello")

    def test_a_chat_asks_for_it_when_told_to_alone(self):
        done = self.chat("hello\n")
        assert done.returncode == 0, done.stderr
        assert not [asked for asked in self.requested() if "remote" in asked]
        done = self.chat("/rc\n/rc off\n")
        assert done.returncode == 0, done.stderr
        asked = [asked["remote"] for asked in self.requested() if "remote" in asked]
        assert asked == [[True, "claude-proj"], [False, None]]
        assert "# remote      Remote Control is off\n" in done.stdout

    def test_a_session_gone_on_with_is_not_opened_with_the_one_before(self):
        self.write_transcript(SESSION, [{"type": "user", "message": {"content": "hi"}}])
        done = self.chat(f"/resume {SESSION[:8]}\n", "--remote-control", "mine")
        assert done.returncode == 0, done.stderr
        first, second = self.session_calls()
        assert "mine" not in [*first, *second]
        assert second[-1] == f"--resume={SESSION}"
        asked = [asked["remote"] for asked in self.requested() if "remote" in asked]
        assert asked == [[True, "mine"]]

    def test_what_the_transcript_alone_has_of_it_is_said(self):
        # Where claude says nothing of it over the pipe, and not again
        # where it did
        for args, said in (((), 1), (("--remote-control",), 0)):
            done = self.chat("hello\n", *args, FAKE_BRIDGED="cse_01AbCd")
            assert done.returncode == 0, done.stderr
            assert done.stdout.count("REMOTE CONTROL session: cse_01AbCd") == said

    def test_claudes_own_ui_is_given_the_option_as_it_is(self):
        self.launched("--remote-control=mine", CLAUDE_AIRLOCK_LINE_MODE="0")
        assert self.session_call()[-1] == "--remote-control=mine"
