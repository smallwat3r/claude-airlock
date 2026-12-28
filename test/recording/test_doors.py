#!/usr/bin/env python3
"""The record of what a session did through the SSH agent and the Docker
socket, and what --trace shows of it."""

from __future__ import annotations

import errno
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
from contextlib import AbstractContextManager
from pathlib import Path
from unittest import mock

import pytest
from harness import (
    LauncherTest,
    group_telling,
    in_a_session_of_its_own,
    mounts_host_sockets,
    prompts_at,
)

from claude_airlock import docker, errors, settings, state
from claude_airlock.events import COUNT_COMES
from claude_airlock.recording import (
    doors,
    records,
    socket_watch,
    ssh_agent,
    started,
)
from claude_airlock.report import follow, rounds
from claude_airlock.report.records import door_events
from claude_airlock.sandbox.net import networks, socket_proxy
from claude_airlock.sandbox.runtime import DOCKERS_OWN

# How long a check waits for what a busy machine can be slow to do
PATIENCE = 30.0
KEY = b"\x00\x00\x00\x0bssh-ed25519" + b"\x00\x00\x00\x20" + bytes(range(32))
PROXY_LOG = (
    "172.20.0.5:51234 [16/Nov/2026:19:02:11.123] dockerfrontend"
    " dockerbackend/dockersocket 0/0/0/1/1 200 1234 - - ---- 1/1/0/0/0 0/0"
    ' "GET /v1.47/containers/json HTTP/1.1"\n'
    "172.20.0.5:51236 [16/Nov/2026:19:02:12.001] dockerfrontend"
    " dockerfrontend/<NOSRV> 0/-1/-1/-1/0 403 192 - - PR-- 1/1/0/0/0 0/0"
    ' "POST /v1.47/containers/create HTTP/1.1"\n'
    # Another session's
    "172.20.0.9:40000 [16/Nov/2026:19:02:13.000] dockerfrontend"
    " dockerbackend/dockersocket 0/0/0/1/1 200 99 - - ---- 1/1/0/0/0 0/0"
    ' "GET /v1.47/containers/json HTTP/1.1"\n'
    "[NOTICE]   (1) : New worker (12) forked\n"
)


def string(data: bytes) -> bytes:
    return struct.pack("!I", len(data)) + data


def login(user: str) -> bytes:
    """What ssh asks an agent to sign to log in as a user."""
    return (
        string(b"session id")
        + b"\x32"
        + string(user.encode())
        + string(b"ssh-connection")
        + string(b"publickey")
    )


def sign_request(data: bytes) -> bytes:
    return b"\x0d" + string(KEY) + string(data) + struct.pack("!I", 0)


class FakeAgent:
    """An agent that lists one key and signs, or refuses, what it is
    asked. Told to, it waits to be let answer, as one does whose key asks
    first or waits for a touch, or ends the connection instead."""

    def __init__(
        self,
        directory: str,
        refuse: bool = False,
        held: threading.Event | None = None,
        hang_up: bool = False,
    ):
        self.path = os.path.join(directory, "agent.sock")
        self.refuse = refuse
        self.held = held
        self.hang_up = hang_up
        # The kind of each request that reached it
        self.asked: list[bytes] = []
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(self.path)
        self._listener.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        self._listener.close()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            with client:
                while (request := ssh_agent.read_message(client)) is not None:
                    self.asked.append(request[:1])
                    if self.held is not None:
                        self.held.wait(PATIENCE)
                    if self.hang_up:
                        break
                    if request[:1] == b"\x0b":
                        answer = b"\x0c" + struct.pack("!I", 1)
                        answer += string(KEY) + string(b"me@laptop")
                    elif request[:1] == b"\x0d" and not self.refuse:
                        answer = b"\x0e" + string(b"a signature")
                    else:
                        answer = b"\x05"
                    client.sendall(string(answer))


class AgentDoorTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def agent_door(self, sandbox: None) -> None:
        # A short path, socket paths are limited to about 100 bytes
        self.directory = self.cleanup.enter_context(
            tempfile.TemporaryDirectory(dir="/tmp")
        )

    def opened(
        self,
        refuse: bool = False,
        held: threading.Event | None = None,
        hang_up: bool = False,
    ) -> ssh_agent.AgentDoor:
        """A door to an agent that answers so, see FakeAgent."""
        self.agent = FakeAgent(self.directory, refuse, held, hang_up)
        self.cleanup.callback(self.agent.close)
        short = settings.Host(
            self.host.home, self.host.project_dir, self.host.config_home, self.directory
        )
        door = self.door = ssh_agent.AgentDoor(short, "claude-proj", self.agent.path)
        self.cleanup.callback(door.close)
        self.host = short
        return door

    def through_the_door(
        self, *requests: bytes, refuse: bool = False
    ) -> list[bytes | None]:
        """What the agent answers to requests sent through a door, one
        connection for them all."""
        door = self.opened(refuse=refuse)
        answers: list[bytes | None] = []
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(door.path)
            for request in requests:
                client.sendall(string(request))
                answers.append(ssh_agent.read_message(client))
        return answers

    def uses(self) -> list[dict]:
        return doors.read_uses(self.host, 0, time.time() + 5)

    def test_a_session_cannot_hold_more_than_so_many_connections(self):
        answers = self.through_the_door(b"\x0b")
        assert len(answers) == 1
        path = self.door.path
        # /dev/fd is there on Linux and on macOS, /proc only on the first
        before = len(os.listdir("/dev/fd"))
        held = []
        self.cleanup.callback(lambda: [each.close() for each in held])
        for _ in range(ssh_agent.AGENT_CONNECTIONS * 4):
            client = socket.socket(socket.AF_UNIX)
            held.append(client)
            # As fast as the door takes them in
            for _ in range(200):
                try:
                    client.connect(path)
                    break
                except (BlockingIOError, ConnectionRefusedError):
                    # A door with too many waiting: Linux has the next
                    # one wait, macOS refuses it
                    time.sleep(0.01)
            client.settimeout(5)
        time.sleep(0.5)
        # Ours, and for each that was let in the door's two
        most = len(held) + 2 * ssh_agent.AGENT_CONNECTIONS
        assert len(os.listdir("/dev/fd")) - before <= most + 2
        # Those past the bound were closed at once, and the door still serves
        assert held[-1].recv(1) == b""
        for each in held:
            each.close()
        time.sleep(0.5)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)
            client.sendall(string(b"\x0b"))
            assert ssh_agent.read_message(client)[:1] == b"\x0c"

    def test_a_message_sent_a_byte_at_a_time_is_read_whole(self):
        class Trickle:
            """A connection that gives what was sent a byte at a time."""

            def __init__(self, sent: bytes) -> None:
                self.left, self.reads = sent, 0

            def recv_into(self, buffer: memoryview) -> int:
                self.reads += 1
                if not self.left:
                    return 0
                buffer[0], self.left = self.left[0], self.left[1:]
                return 1

        message = sign_request(login("git"))
        sent = len(message).to_bytes(4, "big") + message
        trickle = Trickle(sent)
        assert ssh_agent.read_message(trickle) == message
        assert trickle.reads == len(sent)
        # One that ends first is none
        cut = Trickle(sent[:7])
        assert ssh_agent.read_message(cut) is None

    def test_a_connection_that_asks_nothing_is_let_go(self):
        self.through_the_door(b"\x0b")
        path = self.door.path
        idle = mock.patch.object(ssh_agent, "AGENT_IDLE", 0.2)
        with idle, socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(path)
            assert client.recv(1) == b""

    def test_requests_reach_the_agent_and_are_noted(self):
        answers = self.through_the_door(b"\x0b", sign_request(login("git")))
        assert answers[1] == b"\x0e" + string(b"a signature")
        listed, signed = self.uses()
        assert (listed["did"], listed["keys"]) == ("list", 1)
        assert signed["did"] == "sign"
        assert signed["key"] == ssh_agent.fingerprint(KEY)
        assert signed["key"].startswith("SHA256:")
        assert signed["comment"] == "me@laptop"
        assert signed["what"] == "a login as git"
        assert (signed["project"], signed["session"]) == (
            str(self.project),
            "claude-proj",
        )

    def test_what_cannot_be_noted_is_not_given(self, capsys):
        # A full disk, which a session can make of the one the record is on
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(doors, "note_use", side_effect=full):
            answers = self.through_the_door(b"\x0b", sign_request(login("git")))
        assert answers == [b"\x05", b"\x05"]
        assert self.uses() == []
        # Said once the door is closed, ssh in the session only fails
        self.door.close()
        said = capsys.readouterr().err
        assert "the record of its use could not be written" in said
        assert "No space left on device" in said

    @mounts_host_sockets
    def test_a_door_that_cannot_be_made_is_not_the_agents_own_instead(self):
        asked = settings.Settings(ssh_agent=True)
        env = {"SSH_AUTH_SOCK": os.path.join(self.directory, "agent.sock")}
        failing = mock.patch.object(
            ssh_agent, "AgentDoor", side_effect=OSError("AF_UNIX path too long")
        )
        door = ssh_agent.ssh_agent_door(asked, self.host, "claude-proj", env)
        with failing, pytest.raises(errors.Fatal, match="could not listen"), door:
            pytest.fail("the session was given the agent")

    def test_a_signature_of_a_file_says_what_for(self):
        self.through_the_door(sign_request(b"SSHSIG" + string(b"git") + b"rest"))
        assert self.uses()[0]["what"] == "a signature for git"

    def test_what_the_agent_refuses_is_noted_as_refused(self):
        answers = self.through_the_door(sign_request(b"anything"), refuse=True)
        assert answers == [b"\x05"]
        (asked,) = self.uses()
        assert (asked["what"], asked["refused"]) == ("a signature", True)
        event = door_events.use_event(asked)
        assert "REFUSED by the agent" in event.details[0]
        assert event.fields["error"]

    def test_what_is_not_answered_when_the_door_closes_is_noted_then(self):
        # A key that waits for a touch: the session is over first
        held = threading.Event()
        door = self.opened(held=held)
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(PATIENCE)
            client.connect(door.path)
            client.sendall(string(sign_request(login("git"))))
            deadline = time.monotonic() + PATIENCE
            while not self.agent.asked:
                assert time.monotonic() < deadline, "the agent was not asked"
                time.sleep(0.01)
            door.close()
            closed = time.time()
            # Its end is noted next, nothing of the session after it
            (asked,) = self.uses()
            held.set()
            # The agent's answer comes, and is not given
            assert ssh_agent.read_message(client) is None
        assert self.uses() == [asked]
        assert asked["t"] <= closed
        assert (asked["did"], asked["refused"], asked["by"]) == ("sign", True, "ending")
        event = door_events.use_event(asked)
        assert event.details[0] == (
            f"asked for a login as git with {ssh_agent.fingerprint(KEY)}"
            "  NOT ANSWERED before the session ended"
        )
        assert event.fields["error"] == "not answered before the session ended"

    def test_what_the_agent_gives_nothing_for_is_noted_as_refused_by_it(self):
        door = self.opened(hang_up=True)
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(PATIENCE)
            client.connect(door.path)
            client.sendall(string(sign_request(login("git"))))
            assert ssh_agent.read_message(client) is None
        (asked,) = self.uses()
        assert (asked["did"], asked["refused"]) == ("sign", True)
        assert "by" not in asked

    def test_a_request_that_is_not_what_it_says_is_noted_as_that(self):
        self.through_the_door(b"\x0d\x00\x00")
        (use,) = self.uses()
        assert use["what"] == "sent a request that could not be read"

    def test_what_would_change_the_agent_is_refused_and_never_reaches_it(self):
        bind = b"\x1b" + string(b"session-bind@openssh.com") + b"rest"
        answers = self.through_the_door(
            b"\x11" + string(b"key"),  # add a key
            b"\x13",  # remove every key
            b"\x16" + string(b"passphrase"),  # lock the agent
            b"\x1b" + string(b"other@example.com"),
            b"\x1b",
            bind,
            b"\x0b",
        )
        # The agent of these tests answers a list alone with the keys
        assert [answer[:1] for answer in answers[:5]] == [b"\x05"] * 5
        assert answers[6][:1] == b"\x0c"
        assert self.agent.asked == [b"\x1b", b"\x0b"]
        uses = self.uses()
        assert [(use["what"], use["refused"], use["by"]) for use in uses[:5]] == [
            (what, True, "launcher")
            for what in (
                "asked to add a key",
                "asked to remove every key",
                "asked to lock the agent",
                "asked for an extension",
                "asked for an extension",
            )
        ]
        # The extension ssh signs with is passed on and not noted
        assert [use["did"] for use in uses[5:]] == ["list"]
        event = door_events.use_event(uses[0])
        assert "REFUSED by the launcher" in event.details[0]
        assert event.fields["error"] == "refused by the launcher"

    @mounts_host_sockets
    def test_the_door_is_the_users_alone_and_gone_with_the_session(self):
        flags = self.launch(
            session="true",
            CLAUDE_AIRLOCK_SSH_AGENT="1",
            SSH_AUTH_SOCK=os.path.join(self.directory, "agent.sock"),
        ).flags
        (mount,) = (flag for flag in flags if flag.endswith(":/tmp/ssh-agent.sock:z"))
        door = mount[len("--volume=") : -len(":/tmp/ssh-agent.sock:z")]
        assert not os.path.exists(door)
        assert (self.state / "agents").stat().st_mode & 511 == 448

    def test_on_macos_the_agent_is_the_one_inside_the_machine(self):
        # Whatever the host has: the path is the machine's, not the host's
        for env in ({}, {"SSH_AUTH_SOCK": "/private/tmp/agent.sock"}):
            assert ssh_agent.agent_socket(env, "darwin") == (
                "/run/host-services/ssh-auth.sock",
                False,
            )

    def test_elsewhere_the_agent_is_the_hosts_behind_the_launcher(self):
        assert ssh_agent.agent_socket(
            {"SSH_AUTH_SOCK": "/tmp/agent.sock"}, "linux"
        ) == ("/tmp/agent.sock", True)
        assert ssh_agent.agent_socket({}, "linux") is None

    @pytest.mark.skipif(
        sys.platform == "darwin", reason="the agent is the machine's there"
    )
    def test_without_an_agent_nothing_is_forwarded(self):
        flags = self.launch(CLAUDE_AIRLOCK_SSH_AGENT="1").flags
        assert not [flag for flag in flags if "ssh-agent" in flag]

    def test_an_agent_asked_for_and_not_there_is_said(self, capsys):
        asked = settings.Settings(ssh_agent=True)
        with mock.patch.object(ssh_agent, "agent_socket", return_value=None):
            ssh_agent.say_without_agent(asked, {})
        said = capsys.readouterr().err
        assert "CLAUDE_AIRLOCK_SSH_AGENT=1 gives this session no SSH agent" in said
        # Not of one there, nor of one not asked for
        with mock.patch.object(ssh_agent, "agent_socket", return_value=("/a", True)):
            ssh_agent.say_without_agent(asked, {})
        ssh_agent.say_without_agent(settings.Settings(), {})
        assert capsys.readouterr().err == ""
        # And at a launch, where SSH_AUTH_SOCK is not set
        if sys.platform != "darwin":
            launched = self.launch(CLAUDE_AIRLOCK_SSH_AGENT="1")
            assert "gives this session no SSH agent" in launched.stderr

    def test_only_the_latest_uses_stay_in_the_record(self):
        # Past a quarter more than are kept, the oldest go
        with mock.patch.object(state, "DOOR_USES", state.Kept(4)):
            for number in range(6):
                doors.note_use(self.host, "s", doors.Door.DOCKER, path=str(number))
        lines = Path(self.host.state.door_uses.path).read_text().splitlines()
        let_go, *kept = map(json.loads, lines)
        assert let_go["let_go"] == 2
        assert [said["path"] for said in kept] == ["2", "3", "4", "5"]
        assert doors.read_uses(self.host, 0, time.time())[0]["path"] == "2"

    def test_no_more_kinds_are_counted_than_a_few(self):
        # The method of a call to the Docker socket is the session's to name
        uses = doors.SessionUses(self.host, "s", doors.Door.DOCKER)
        with mock.patch.object(doors, "MOST_SESSION_USES", 0):
            for number in range(doors.MOST_KINDS + 30):
                uses.note(f"M{number}", method=f"M{number}", path="/x", status=403)
            uses.note("M0", method="M0", path="/x", status=403)
        uses.close()
        (counted,) = [
            use["unrecorded"]
            for use in doors.read_uses(self.host, 0, time.time() + 1)
            if isinstance(use.get("unrecorded"), dict)
        ]
        assert len(counted) == doors.MOST_KINDS + 1
        assert counted["M0"] == 2
        assert counted[doors.OTHER_KINDS] == 30

    def test_a_session_cannot_fill_the_record_with_uses_that_cost_nothing(self):
        uses = doors.SessionUses(self.host, "s", doors.Door.SSH_AGENT)
        uses.note("sign", did="sign", key="SHA256:abc", what="a login as git")
        with mock.patch.object(doors, "MOST_ALIKE", 3):
            for _ in range(50):
                uses.note("list", did="list", keys=2)
            uses.note("sign", did="sign", key="SHA256:abc", what="a signature for x")
        with mock.patch.object(doors, "MOST_SESSION_USES", 5):
            uses.note("sign", did="sign", key="SHA256:abc", what="a signature for y")
        uses.close()
        noted = doors.read_uses(self.host, 0, time.time() + 1)
        # The first of them one by one, then that those alike are counted,
        # and once the session has all its lines, that all of them are
        assert [use.get("did", use.get("past")) for use in noted] == [
            "sign",
            "list",
            "list",
            "list",
            "alike",
            "sign",
            "all",
            None,
        ]
        assert noted[-1]["unrecorded"] == {"list": 47, "sign": 1}
        rows, events = door_events.door_events(self.host, 0, time.time() + 1)
        assert rows == [
            ("ssh agent", "5 requests, 2 signatures, 48 more NOT RECORDED one by one")
        ]
        alike = "listed the keys, 2 of them past 3 alike, the next alike are only"
        assert [event.details for event in events if "error" in event.fields] == [
            [f"{alike} counted: {COUNT_COMES}"],
            [f"past 5 uses, the next ones are only counted: {COUNT_COMES}"],
            ["48 more uses NOT RECORDED one by one: 47 list, 1 sign"],
        ]

    def test_where_the_counting_began_says_what_is_counted(self):
        uses = doors.SessionUses(self.host, "s", doors.Door.DOCKER)
        with (
            mock.patch.object(doors, "MOST_ALIKE", 2),
            mock.patch.object(doors, "MOST_REFUSED", 3),
        ):
            for _ in range(4):
                uses.note("HEAD", method="HEAD", path="/_ping", status=200)
            for number in range(4):
                uses.note(
                    "POST", refused=True, method="POST", path=f"/d{number}", status=403
                )
        uses.close()
        # And of a record of before it said so
        doors.note_use(self.host, "s", doors.Door.DOCKER, unrecorded=True)
        _, events = door_events.door_events(self.host, 0, time.time() + 1)
        refused = "past 3 refused uses, the next refused ones are only counted"
        assert [event.details[0] for event in events if "error" in event.fields] == [
            f"HEAD /_ping 200 past 2 alike, the next alike are only counted: {COUNT_COMES}",
            f"{refused}: {COUNT_COMES}",
            "3 more uses NOT RECORDED one by one: 2 HEAD, 1 refused POST",
            f"from here some uses are only counted: {COUNT_COMES}",
        ]

    def test_what_was_refused_does_not_use_up_the_lines_of_what_was_let_through(self):
        uses = doors.SessionUses(self.host, "s", doors.Door.SSH_AGENT)
        # A signature asked with a key the agent does not have costs
        # nothing, and each is another line
        asked = doors.MOST_SESSION_USES + 50
        for number in range(asked):
            uses.note(
                "sign",
                refused=True,
                did="sign",
                key=f"SHA256:bogus{number}",
                what="a signature",
            )
        uses.note("sign", did="sign", key="SHA256:real", what="a login as root")
        uses.close()
        noted = doors.read_uses(self.host, 0, time.time() + 1)
        (signed,) = (use for use in noted if use.get("key") == "SHA256:real")
        assert (signed["what"], signed.get("refused")) == ("a login as root", None)
        refused = [use for use in noted if use.get("refused") and "did" in use]
        assert len(refused) == doors.MOST_REFUSED
        # That the refusals were no longer noted is said as it began, and
        # how many there were once the session is over, as refused ones
        counted = asked - doors.MOST_REFUSED
        assert noted[doors.MOST_REFUSED]["unrecorded"] is True
        assert noted[doors.MOST_REFUSED]["refused"] is True
        assert noted[-1]["unrecorded"] == {"refused sign": counted}
        rows, events = door_events.door_events(self.host, 0, time.time() + 1)
        requests = f"{doors.MOST_REFUSED + 1} requests, 1 signatures"
        assert rows == [
            ("ssh agent", f"{requests}, {counted} more NOT RECORDED one by one")
        ]
        assert events[-1].details == [
            f"{counted} more uses NOT RECORDED one by one: {counted} refused sign"
        ]

    def test_refusals_and_what_was_let_through_are_counted_apart(self):
        uses = doors.SessionUses(self.host, "s", doors.Door.DOCKER)
        with (
            mock.patch.object(doors, "MOST_SESSION_USES", 1),
            mock.patch.object(doors, "MOST_REFUSED", 1),
        ):
            for number in range(3):
                uses.note("GET", method="GET", path=f"/a{number}", status=200)
                uses.note(
                    "POST", refused=True, method="POST", path=f"/d{number}", status=403
                )
        uses.close()
        noted = doors.read_uses(self.host, 0, time.time() + 1)
        assert [use.get("path", use.get("refused", False)) for use in noted[:4]] == [
            "/a0",
            "/d0",
            # That each of the two is counted from here, as it began
            False,
            True,
        ]
        assert noted[-1]["unrecorded"] == {"GET": 2, "refused POST": 2}

    def test_what_the_launcher_refused_leaves_room_for_a_signature(self):
        # Requests no agent knows, each refused and each another line
        junk = [bytes([kind]) for kind in range(100, 110)]
        with (
            mock.patch.object(doors, "MOST_SESSION_USES", 1),
            mock.patch.object(doors, "MOST_REFUSED", 3),
        ):
            answers = self.through_the_door(*junk, sign_request(login("git")))
            self.door.close()
        assert answers[-1] == b"\x0e" + string(b"a signature")
        uses = self.uses()
        refused = [use["what"] for use in uses if use.get("refused") and "did" in use]
        assert refused == ["sent request 100", "sent request 101", "sent request 102"]
        (signed,) = (use for use in uses if use.get("did") == "sign")
        assert (signed["key"], signed["what"]) == (
            ssh_agent.fingerprint(KEY),
            "a login as git",
        )
        assert uses[-1]["unrecorded"] == {"refused other": 7}

    def test_signatures_past_the_lines_are_counted_by_their_key(self):
        with mock.patch.object(doors, "MOST_SESSION_USES", 1):
            self.through_the_door(
                sign_request(login("git")),
                sign_request(login("root")),
                sign_request(login("deploy")),
            )
            self.door.close()
        key = ssh_agent.fingerprint(KEY)
        assert self.uses()[-1]["unrecorded"] == {f"sign {key}": 2}

    def test_the_uses_of_one_session_can_be_told_from_another(self):
        for session in ("claude-proj", "claude-proj-2"):
            doors.note_use(self.host, session, doors.Door.DOCKER)
        mine = doors.read_uses(self.host, 0, time.time() + 1, "claude-proj-2")
        assert [use["session"] for use in mine] == ["claude-proj-2"]
        assert len(doors.read_uses(self.host, 0, time.time() + 1)) == 2

    def test_uses_noted_in_the_same_moment_are_all_followed(self):
        follower = follow.Follower(self.host, verbose=False)
        moment = time.time() + 5
        paths = ["/_ping", "/containers/json", "/version"]

        def note(path: str) -> None:
            with mock.patch.object(time, "time", return_value=moment):
                doors.note_use(self.host, "s", doors.Door.DOCKER, path=path)

        def followed() -> list[str]:
            found = rounds.Round()
            follower.network.poll_notes(found)
            return [event.fields["path"] for _, event in found.events]

        note(paths[0])
        note(paths[1])
        assert followed() == paths[:2]
        note(paths[2])
        assert followed() == paths[2:]
        assert followed() == []

    def test_a_use_followed_says_which_of_two_sessions_it_is_of(self):
        # Two sessions of the project side by side, with nothing recorded
        # of the network or the processes of either: a use of a door is
        # followed with its container on its line, as their trace has it
        follower = follow.Follower(self.host, verbose=False)
        later = time.time() + 5

        def used(by: str) -> tuple[str, object]:
            with mock.patch.object(time, "time", return_value=later):
                doors.note_use(self.host, by, doors.Door.DOCKER, path="/_ping")
            found = rounds.Round()
            follower.network.poll_notes(found)
            (use,) = (event for _, event in found.events if event.what == "docker")
            return use.tag, use.fields["container"]

        record = started.start_record(self.host)
        record.add(self.host.project_dir, "claude-proj", did=started.STARTED)
        assert used("claude-proj") == ("", "claude-proj")
        record.add(self.host.project_dir, "claude-proj-2", did=started.STARTED)
        assert used("claude-proj-2") == ("[claude-proj-2]", "claude-proj-2")
        assert used("claude-proj") == ("[claude-proj]", "claude-proj")


class SocketWatchTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def docker_socket(self, sandbox: None, unix_socket: str) -> None:
        self.docker_sock = unix_socket
        self.proxy_log = self.work / "proxy.log"
        self.proxy_log.write_text(PROXY_LOG)

    def test_a_line_of_the_proxys_log_is_read(self):
        calls = [socket_watch.parse_proxy_call(line) for line in PROXY_LOG.splitlines()]
        assert calls[:2] == [
            ("172.20.0.5", "GET", "/v1.47/containers/json", 200),
            ("172.20.0.5", "POST", "/v1.47/containers/create", 403),
        ]
        assert calls[3] is None

    def test_an_ipv4_caller_logged_as_ipv6_is_read_as_ipv4(self):
        # What the proxy logs when one socket listens on IPv4 and IPv6
        line = (
            "::ffff:172.21.0.5:51848 [18/Nov/2026:23:29:05.413] dockerfrontend "
            "dockerfrontend/<NOSRV> 0/-1/-1/-1/0 403 0 - - PR-- 1/1/0/0/0 0/0 "
            '"GET /v1.56/volumes HTTP/1.1"'
        )
        assert socket_watch.parse_proxy_call(line) == (
            "172.21.0.5",
            "GET",
            "/v1.56/volumes",
            403,
        )
        assert (
            socket_watch.parse_proxy_call(line.replace("::ffff:172.21.0.5", "fd00::5"))[
                0
            ]
            == "fd00::5"
        )

    def watched(
        self, addresses: str = "172.20.0.5", follows: int = 1, **env: str
    ) -> list[dict]:
        """The uses noted of a session whose proxy logged PROXY_LOG, with
        the fake's environment, that ends once its proxy's log was
        followed so many times. Called directly, the socket path is a
        constant of the socket_proxy module."""
        host = self.host
        environment = {
            **self.fake_docker_env(),
            "FAKE_IP": addresses,
            "FAKE_PROXY_LOG": str(self.proxy_log),
            **env,
        }
        with mock.patch.object(socket_proxy, "DOCKER_SOCK", self.docker_sock):  # noqa: SIM117
            with mock.patch.dict(os.environ, environment):
                asked = settings.Settings(docker_socket=settings.SocketAccess.LIMITED)
                with socket_watch.socket_proxy_watched(
                    asked, host, "claude-proj", "claude-proj"
                ):
                    self.followed(follows)
        return doors.read_uses(host, 0, time.time() + 5)

    def followed(self, times: int) -> None:
        """Wait until the fake docker was asked to follow the proxy's log so
        many times. Not for a set time: the address of the session is
        looked up first, which a busy machine can take longer over, and a
        session over before its log is followed has nothing noted."""
        deadline = time.monotonic() + PATIENCE
        while len([c for c in self.calls() if c[:2] == ["logs", "--follow"]]) < times:
            assert time.monotonic() < deadline, f"not followed {times} times"
            time.sleep(0.02)

    def later_calls(self) -> Path:
        """What the proxy logged once the first follow of it ended: a call
        of the session's, made after."""
        later = self.work / "later.log"
        first = PROXY_LOG.splitlines()[0]
        later.write_text(first.replace("/json", "/later") + "\n")
        return later

    def test_a_log_that_ends_before_the_session_is_read_again(self, capsys):
        # The fake's log ends at once, as that of a proxy that was replaced
        # by another launch: what it logged since is read once the watch
        # is closed, from just after the time of its last line
        uses = self.watched(FAKE_PROXY_LOG_AGAIN=str(self.later_calls()))
        paths = [use["path"].rpartition("/")[2] for use in uses]
        assert paths == ["json", "create", "later"]
        follow, again = (call for call in self.calls() if call[0] == "logs")
        assert follow[1:3] == ["--follow", "--timestamps"]
        assert again[1].startswith("--until=")
        # The fake's lines are a second apart from 1800000000, the last of
        # the four at 1800000003.000000001
        assert again[3] == "--since=1800000003.000000002"
        assert capsys.readouterr().err == ""

    def test_a_log_that_ends_is_followed_again(self, monkeypatch, capsys):
        monkeypatch.setattr(docker, "FOLLOW_AGAIN_AFTER", 0.1)
        uses = self.watched(follows=2, FAKE_PROXY_LOG_AGAIN=str(self.later_calls()))
        # Once by the follow again, and not again after
        assert [use["path"].rpartition("/")[2] for use in uses][-1:] == ["later"]
        assert len(uses) == 3
        follows = [call for call in self.calls() if call[:2] == ["logs", "--follow"]]
        assert len(follows) >= 2
        assert capsys.readouterr().err == ""

    def test_a_log_that_cannot_be_read_again_is_said(self, capsys):
        # The proxy is gone, and the daemon with it
        uses = self.watched(
            FAKE_PROXY_LOG_AGAIN=str(self.later_calls()), FAKE_FOLLOW_FAILS="1"
        )
        assert len(uses) == 2
        said = capsys.readouterr().err
        assert "the calls to the Docker socket were NOT ALL NOTED after" in said
        assert (
            "the log of its proxy ended before the session did and could not be"
            " read again (docker ended with status 1)"
        ) in said

    def test_the_log_is_out_of_reach_of_a_ctrl_c(self):
        # A Ctrl-C at the terminal is a SIGINT to the launcher's process
        # group, how a chat interrupts a turn: what follows the log is in
        # a session of its own, which it does not reach. Asked anything
        # else, docker says the address of a session
        told = self.work / "group"
        fake = group_telling(told, "logs", answer="172.20.0.5\n")
        (self.work / "bin" / "docker").write_text(fake)
        host = settings.Host(str(self.home), str(self.project), "", "")
        watch = socket_watch.SocketWatch(host, "claude-proj", "claude-proj", "p")
        try:
            assert in_a_session_of_its_own(told)
        finally:
            watch.close()

    def test_calls_that_cannot_be_noted_are_said(self, capsys):
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(doors, "note_use", side_effect=full):
            assert self.watched() == []
        said = capsys.readouterr().err
        assert "the record of them could not be written" in said
        assert "No space left on device" in said

    def test_nothing_is_noted_once_the_watch_is_closed(self):
        # The session's end is noted next: a call noted after would be
        # outside its stay. Its last calls are read as it closes, however
        # slowly
        read = socket_watch.parse_proxy_call

        def slowly(line: str) -> tuple[str, str, str, int] | None:
            time.sleep(0.3)
            return read(line)

        with mock.patch.object(socket_watch, "parse_proxy_call", slowly):
            noted = self.watched()
            closed = time.time()
            time.sleep(1.5)
        assert len(noted) == 2
        assert all(use["t"] <= closed for use in noted)
        assert doors.read_uses(self.host, 0, time.time() + 5) == noted

    def test_the_calls_of_the_session_are_noted_and_no_other(self):
        uses = self.watched()
        assert [(use["method"], use["path"], use["status"]) for use in uses] == [
            ("GET", "/v1.47/containers/json", 200),
            ("POST", "/v1.47/containers/create", 403),
        ]
        # The one the proxy denied as refused, which is counted apart
        assert [use.get("refused") for use in uses] == [None, True]
        followed = next(call for call in self.calls() if call[0] == "logs")
        assert (followed[1], followed[-1]) == ("--follow", "claude-airlock-ps-proxy")

    def test_calls_from_any_address_of_the_session_are_noted(self):
        # On a daemon that gives its networks IPv6 too a session has an
        # address of each kind, and calls from the one it likes
        first = PROXY_LOG.splitlines()[0]
        with open(self.proxy_log, "a") as log:
            for caller in ("fd00::5", "fd00::9"):
                log.write(first.replace("172.20.0.5", caller).replace("/json", "/six"))
                log.write("\n")
        uses = self.watched("172.20.0.5 FD00:0:0::5")
        assert [use["path"].rpartition("/")[2] for use in uses] == [
            "json",
            "create",
            "six",
        ]
        asked = mock.patch.dict(os.environ, {"FAKE_IP": "172.20.0.5 FD00:0:0::5 x"})
        with asked:
            assert networks.session_addresses("claude-proj") == (
                "172.20.0.5",
                "fd00::5",
            )
        assert networks.session_addresses("claude-proj") == ()

    def test_an_address_found_after_the_watch_closed_follows_no_log(self):
        """The proxy outlives the session: a log followed once nobody
        ends it would keep the launcher from ending."""
        closing = threading.Event()

        def slow_address(_owner):
            # Asked once, and answered after the watch stopped waiting
            closing.wait(5)
            time.sleep(1.3)
            return ("172.20.0.5",)

        host = settings.Host(str(self.home), str(self.project), "", "")
        with (
            mock.patch.object(socket_watch, "session_addresses", slow_address),
            mock.patch.object(docker, "docker_popen") as followed,
        ):
            watch = socket_watch.SocketWatch(host, "claude-proj", "claude-proj", "p")
            closing.set()
            watch.close()
        followed.assert_not_called()

    def test_without_the_socket_nothing_is_watched(self):
        self.launch()
        assert not [call for call in self.calls() if call[0] == "logs"]

    def test_a_door_used_after_the_last_line_of_the_transcript_is_shown(self):
        # A command left running asks the agent while the user reads the
        # reply: after all the transcript has, and while the session is there
        host = self.host
        record = started.start_record(host)
        record.add(host.project_dir, "claude-proj", did=started.STARTED)
        began = time.time()
        self.write_transcript("0a", prompts_at(began - 5, began + 0.001))
        time.sleep(0.05)
        doors.note_use(host, "claude-proj", doors.Door.SSH_AGENT, did="list", keys=2)
        started.note_end(host, "claude-proj")
        # And one of the session that took the name after it is not its own
        time.sleep(0.05)
        record.add(host.project_dir, "claude-proj", did=started.STARTED)
        doors.note_use(host, "claude-proj", doors.Door.DOCKER, method="GET", path="/z")
        stdout = self.launch("--trace").stdout
        assert "sandbox  ssh-agent   listed the keys, 2 of them" in stdout
        assert "/z" not in stdout
        assert started.stay_between(host, began - 5, began)[1] < time.time()

    def test_the_trace_shows_the_use_of_both_doors(self):
        now = time.time()
        host = self.host
        doors.note_use(
            host,
            "claude-proj",
            doors.Door.DOCKER,
            method="POST",
            path="/x",
            status=403,
        )
        doors.note_use(
            host,
            "claude-proj",
            doors.Door.SSH_AGENT,
            did="sign",
            key="SHA256:abc",
            comment="me@laptop\x1b[31m",
            what="a login as git",
        )
        doors.door_record(host).add(
            "/elsewhere",
            "claude-x",
            door=doors.Door.DOCKER.value,
            method="GET",
            path="/y",
        )
        self.write_transcript("0a", prompts_at(now - 5, now + 5))
        stdout = self.launch("--trace").stdout
        for expected in (
            "# ssh agent   1 requests, 1 signatures",
            "# docker      1 calls, 1 DENIED",
            "sandbox  docker      POST /x 403  DENIED",
            "sandbox  ssh-agent   signed a login as git with SHA256:abc (me@laptop[31m)",
        ):
            assert expected in stdout
        assert "/y" not in stdout
        assert "\x1b" not in stdout
        failed = self.launch("--trace", "--failed").stdout
        assert "POST /x" in failed
        assert "signed" not in failed

    # When the sessions of the two tests below were started, every time
    # of theirs counted from it: a while ago, by no clock read meanwhile
    THEN = time.time() - 1000

    def noted_at(self, after: float) -> AbstractContextManager[object]:
        """What a launcher notes within is noted so many seconds after
        THEN: a note is stamped by the clock as it is added."""
        return mock.patch.object(time, "time", return_value=self.THEN + after)

    def test_a_use_of_a_door_says_which_of_two_sessions_it_is_of(self):
        # Two sessions of the project side by side: a transcript does not
        # say which container wrote it, so the trace of either has the
        # uses of both, each named as the rest of what was recorded is
        host = self.host
        record = started.start_record(host)
        for after, container in enumerate(("claude-proj", "claude-proj-2")):
            with self.noted_at(after):
                record.add(host.project_dir, container, did=started.STARTED)
        docker = doors.Door.DOCKER
        with self.noted_at(12):
            doors.note_use(
                host, "claude-proj", docker, method="GET", path="/own", status=200
            )
        # What a door was asked is the session's to word, whose use it is
        # is the launcher's
        posing = "/theirs [claude-proj]\n1970-01-01 00:00:00  sandbox  docker  GET /own"
        with self.noted_at(13):
            doors.note_use(
                host, "claude-proj-2", docker, method="GET", path=posing, status=403
            )
        with self.noted_at(14):
            doors.note_use(
                host, "claude-proj-2", doors.Door.SSH_AGENT, did="list", keys=1
            )
        self.write_transcript("0a", prompts_at(self.THEN + 10, self.THEN + 20))
        shown = self.launch("--trace").stdout.splitlines()
        for expected in (
            "sandbox  docker      [claude-proj] GET /own 200",
            "sandbox  docker      [claude-proj-2] GET /theirs [claude-proj]\\n1970",
            "sandbox  ssh-agent   [claude-proj-2] listed the keys, 1 of them",
        ):
            assert len([line for line in shown if expected in line]) == 1, expected
        assert not [line for line in shown if line.startswith("1970")]
        said = map(json.loads, self.launch("--trace", "--json").stdout.splitlines())
        assert [
            (event["what"], event["container"])
            for event in said
            if event["what"] in ("docker", "ssh-agent")
        ] == [
            ("docker", "claude-proj"),
            ("docker", "claude-proj-2"),
            ("ssh-agent", "claude-proj-2"),
        ]
        # A start says which container it is of in its own words
        starts = [line.split() for line in shown if "  started  " in line]
        named = [said[4] for said in starts if "under" in said]
        assert named == ["claude-proj", "claude-proj-2"]
        # Of one session alone, named among its values and not on its line
        _, alone = door_events.door_events(host, 0, self.THEN + 20, "claude-proj-2")
        assert [(event.tag, event.fields["container"]) for event in alone] == [
            ("", "claude-proj-2")
        ] * 2

    def test_what_was_recorded_of_a_session_says_which_as_what_was_noted_does(self):
        # Two sessions side by side by the record of starts, one behind
        # the egress filter and the other with nothing recorded of it:
        # what the proxy logged of the first says which container it is
        # of as a use of a door does, by the one count of sessions
        host = self.host
        filtered = started.Start.of(
            settings.Settings(net_filter=True), DOCKERS_OWN, "", [], ssh_agent=False
        )
        # Its address is noted ahead of its start, as a launch notes them
        address = records.TracedSession(
            "claude-proj", host.project_dir, self.THEN - 0.5, ip="172.20.0.5"
        )
        records.record_traced_session(host, address)
        with self.noted_at(0):
            started.note_start(host, "claude-proj", filtered)
        with self.noted_at(1):
            started.start_record(host).add(
                host.project_dir, "claude-proj-2", did=started.STARTED
            )
        log = self.work / "access.log"
        asked = "TCP_TUNNEL/200 50 CONNECT good.test:443 - -"
        log.write_text(f"{self.THEN + 15:.3f} 0 172.20.0.5 {asked}\n")
        with self.noted_at(16):
            doors.note_use(host, "claude-proj-2", doors.Door.DOCKER, path="/_ping")
        self.write_transcript("0a", prompts_at(self.THEN + 10, self.THEN + 20))
        shown = self.launch("--trace", FAKE_ACCESS_LOG=str(log)).stdout
        assert "net         [claude-proj] proxy/https CONNECT good.test:443" in shown
        assert "docker      [claude-proj-2] None /_ping" in shown
