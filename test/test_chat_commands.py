#!/usr/bin/env python3
"""--line-mode: the commands of the chat, and those of the user run in
the session."""

from __future__ import annotations

import re
import signal
import subprocess
import sys
import threading
import time
import unittest.mock
from collections.abc import Callable, Iterator

import pytest
from chat_harness import (
    PATIENCE,
    SESSION,
    RecordedClaude,
    WaitingHosts,
    a_chat,
    before_the_user,
    lines_now,
    page,
    written,
)
from harness import LauncherTest, reads_proc

from claude_airlock.chat import asked as claude_asked
from claude_airlock.chat import asking, pipe, talk, turn
from claude_airlock.chat import listener as listening
from claude_airlock.chat import said as saying
from claude_airlock.chat.commands import local, shell
from claude_airlock.chat.commands import resume as resuming
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal.page import Page
from claude_airlock.events import labelled
from claude_airlock.files import HELD_BY_BYTE, HELD_BY_VALUE, HELD_BY_WIDE_BYTE
from claude_airlock.report import session_list
from claude_airlock.report.layout import Layout
from claude_airlock.sandbox.net.asked_hosts import Destination


class AnsweredClaude:
    """What stands for claude where it is given answers to what it asked,
    and keeps each: the id it asked under, and what it was told."""

    def __init__(self) -> None:
        self.said: list[tuple[object, str]] = []

    def respond(self, asked: object, decision: dict) -> bool:
        self.said.append((asked, decision["behavior"]))
        return True

    def refuse(self, asked: object, _why: str) -> bool:
        self.said.append((asked, "refused"))
        return True


# What claude asks to be allowed a call
ASKS = {"subtype": "can_use_tool", "tool_name": "Bash", "input": {}}


class CommandsTest(LauncherTest):
    def commands(
        self,
        handover: local.Handover | None = None,
        status=lambda: None,
        changed=lambda: None,
    ) -> local.Commands:
        shown = page()
        self.session, self.turns = saying.Session(), turn.Turns()
        self.shell = shell.Shell(shown, "claude-test")
        # What claude was asked for, each with what is told its answer
        self.requests: list[tuple] = []
        resume = resuming.Resume(
            shown, self.host, self.session, self.turns, lambda _: "1", handover
        )
        return local.Commands(
            shown,
            self.session,
            lambda *asked, **more: self.requests.append((*asked, more)),
            self.shell.run,
            resume.resume,
            status,
            changed,
        )

    def test_status_and_statusline_say_what_the_statusline_writes(self):
        asked: list[str] = []
        ours = self.commands(status=lambda: asked.append("status"))
        for line in ("/status", "/statusline"):
            assert ours.do(line) is local.Did.DONE
        assert asked == ["status", "status"]

    def test_what_a_command_of_the_users_writes_is_cleaned(self):
        ours = self.commands()
        script = "import sys; print('one\\x1b[2J', flush=True); print('two', file=sys.stderr)"
        ran = [sys.executable, "-c", script + "; sys.exit(3)"]
        seen: list[bool] = []

        def run(*_args: str, **options):
            seen.append(self.shell.running)
            return subprocess.Popen(ran, **options)

        with (
            unittest.mock.patch.object(shell, "docker_popen", run),
            written() as lines,
        ):
            assert ours.do("!make test") is local.Did.DONE
        # The session's word, under the gutter
        assert lines[1:3] == ["| one[2J", "| two"]
        assert "ended with 3" in lines[3]
        # Ctrl-C is for the command while it runs, and only then
        assert seen == [True]
        assert not self.shell.running

    def test_how_a_command_of_the_users_went_is_told_once_it_is_over(self):
        told: list[bool] = []
        ran = shell.Shell(page(), "claude-test")

        def run(code: int) -> Callable[..., subprocess.Popen]:
            command = [sys.executable, "-c", f"import sys; sys.exit({code})"]
            return lambda *_args, **options: subprocess.Popen(command, **options)

        for code in (3, 0):
            with (
                unittest.mock.patch.object(shell, "docker_popen", run(code)),
                written(),
            ):
                ran.run("make test", told.append)
        assert told == [False, True]

    def test_a_command_of_the_users_that_is_not_run_is_told_as_not_well(self):
        told: list[bool] = []
        ran = shell.Shell(page(), "claude-test")

        def failed(*_args: str, **_options: object) -> subprocess.Popen:
            raise OSError("no docker")

        with (
            unittest.mock.patch.object(shell, "docker_popen", failed),
            written() as lines,
        ):
            ran.run("make test", told.append)
        assert "docker could not be run" in lines[-1]
        # Nothing to run went well, as at a shell
        ran.run("", told.append)
        assert told == [False, True]

    def test_ctrl_c_while_a_command_of_the_users_starts_ends_it(self):
        # It comes before there is a process to end: not lost, the
        # command is ended once there is one
        ours = self.commands()
        ran = [sys.executable, "-c", "import time; time.sleep(60)"]

        def run(*_args: str, **options):
            self.shell.interrupt()
            return subprocess.Popen(ran, **options)

        started = time.monotonic()
        with (
            unittest.mock.patch.object(shell, "docker_popen", run),
            written() as lines,
        ):
            assert ours.do("!sleep 60") is local.Did.DONE
        assert time.monotonic() - started < 30
        assert "interrupted" in lines[-1]

    # And runs setsid, which macOS does not have
    @reads_proc
    def test_ctrl_c_ends_what_a_command_of_the_users_runs_in_the_container(self):
        ours = self.commands()
        # docker's end of it: it passes on what the command writes, and
        # what it started outlives it, as in a container
        client = (
            "import subprocess, sys\n"
            "out = {'stdout': subprocess.PIPE, 'stderr': subprocess.STDOUT}\n"
            "ran = subprocess.Popen(sys.argv[1:], **out)\n"
            "for line in ran.stdout:\n"
            "    sys.stdout.buffer.write(line)\n"
            "    sys.stdout.buffer.flush()\n"
        )
        killed: list[str] = []

        def run(*args: str, **options):
            assert args[:2] == ("exec", "claude-test")
            return subprocess.Popen(
                [sys.executable, "-c", client, *args[2:]], **options
            )

        def in_container(*args: str) -> bool:
            killed.append(args[-1])
            return subprocess.run(["bash", "-c", args[-1]], check=False).returncode == 0

        threading.Timer(1.0, self.shell.interrupt).start()
        started = time.monotonic()
        with (
            unittest.mock.patch.object(shell, "docker_popen", run),
            unittest.mock.patch.object(shell, "docker_ok", in_container),
            written() as lines,
        ):
            assert ours.do("!echo up; sleep 60") is local.Did.DONE
        assert time.monotonic() - started < 30
        # Its group is not shown, what it wrote is
        assert lines[1] == "| up"
        assert "interrupted" in lines[-1]
        assert "may still be running" not in lines[-1]
        (kill,) = killed
        group = int(kill.rsplit("-", 1)[1])
        for _ in range(50):
            try:
                with open(f"/proc/{group}/stat") as stat:
                    if stat.read().rsplit(")", 1)[1].split()[0] == "Z":
                        break
            except OSError:
                break
            time.sleep(0.1)
        else:
            pytest.fail("what the command ran was left running")

    def test_a_command_of_the_users_is_not_waited_for_while_they_are_asked(self):
        # What the command waits for is the answer: a request of its
        # for a host the egress filter does not allow
        answer = self.work / "answer"
        waits = (
            "import os, sys, time\n"
            "print('asking', flush=True)\n"
            "patience = time.monotonic() + 20\n"
            "while not os.path.exists(sys.argv[1]) and time.monotonic() < patience:\n"
            "    time.sleep(0.05)\n"
            "print('went on' if os.path.exists(sys.argv[1]) else 'gave up')\n"
        )

        def run(*_args: str, **options):
            return subprocess.Popen(
                [sys.executable, "-c", waits, str(answer)], **options
            )

        # The user is asked once the command has said so, however long
        # its Python takes to start
        asked = threading.Event()
        shown = page()
        put_said = shown.put_said

        def said(texts: list[str]) -> None:
            put_said(texts)
            if texts == ["asking"]:
                asked.set()

        ours = shell.Shell(shown, "claude-test", asked.is_set)
        with (
            unittest.mock.patch.object(shell, "docker_popen", run),
            unittest.mock.patch.object(shown, "put_said", said),
            written() as lines,
        ):
            ours.run("curl https://example.com")
            # Back for the line that answers, the command not over, and
            # Ctrl-C still for it. No other is run meanwhile
            assert ours.running
            ours.run("ls")
            asked.clear()
            answer.touch()
            ours.wait()
            assert not ours.running
        still = "# shell       not run: a command of yours still runs, Ctrl-C ends it"
        assert lines[1:] == ["| asking", still, "| went on"]

    def test_ctrl_c_is_for_a_command_of_the_users_while_it_runs(self):
        chat = a_chat(self.host)
        chat._parts.turns.begin()
        chat._shell.running = True
        chat._on_interrupt(signal.SIGINT, None)
        assert not chat._interrupt
        chat._shell.running = False
        chat._on_interrupt(signal.SIGINT, None)
        assert chat._interrupt
        # A line is read while a command runs when the user is asked
        # something: once claude has ended the wait for it is ended, the
        # end is told as Ctrl-C is
        ended = a_chat(self.host)
        ended._shell.running = ended._reading = True
        ended._becomes(talk.Life.ended)
        ended._on_interrupt(signal.SIGINT, None)
        assert ended._parts.console._interrupted
        assert not ended._shell._interrupted

    def test_claude_is_listened_to_while_a_question_waits(self):
        chat = a_chat(self.host)
        claude = AnsweredClaude()
        said = claude.said
        asking = {"type": "control_request", "request_id": "r1", "request": ASKS}
        with written():
            chat._parts.asked.start(claude)
            # Whoever listens is not kept by the question
            chat._listener.heard(asking)
            chat._listener.heard({**asking, "request_id": "r2"})
            deadline = time.monotonic() + PATIENCE
            while not chat._parts.asker.asking and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (said, chat._parts.asked._count) == ([], 2)
            # One question at a time, each answered by a line
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            while len(said) < 1 or not chat._parts.asker.asking:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            # Not by one entered before it was on the screen
            assert not chat._parts.asker.take("y")
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("n")
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert said == [("r1", "allow"), ("r2", "deny")]
        assert chat._parts.asked._count == 0

    def test_what_waits_to_be_asked_is_refused_with_an_interrupted_turn(self):
        chat = a_chat(self.host)
        claude = AnsweredClaude()
        said = claude.said
        asking = {"type": "control_request", "request_id": "r1", "request": ASKS}
        with written() as lines:
            chat._parts.asked.start(claude)
            chat._listener.heard(asking)
            chat._listener.heard({**asking, "request_id": "r2"})
            deadline = time.monotonic() + PATIENCE
            while not chat._parts.asker.asking and time.monotonic() < deadline:
                time.sleep(0.01)
            # The one on the screen and the one behind it, neither put again
            chat._parts.asker.give_up()
            assert chat._parts.asked.answered_within(PATIENCE)
            assert not chat._parts.asker.asking
            # What is asked after it is put as before
            chat._listener.heard({**asking, "request_id": "r3"})
            while not chat._parts.asker.asking:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert said == [("r1", "deny"), ("r2", "deny"), ("r3", "allow")]
        assert "".join(lines).count("the call whole:") == 2

    def test_what_claude_withdraws_is_neither_put_nor_answered(self):
        chat = a_chat(self.host)
        claude = AnsweredClaude()
        said = claude.said
        asks = {"type": "control_request", "request_id": "r1", "request": ASKS}
        withdrawn = {"type": "control_cancel_request", "request_id": "r1"}
        with written() as lines:
            chat._parts.asked.start(claude)
            chat._listener.heard(asks)
            chat._listener.heard({**asks, "request_id": "r2"})
            chat._listener.heard({**asks, "request_id": "r3"})
            self.asked(chat)
            first = chat._parts.asker._question
            # The one waiting for its turn is never put, the one on the
            # screen is put no longer
            chat._listener.heard({**withdrawn, "request_id": "r2"})
            chat._listener.heard(withdrawn)
            deadline = time.monotonic() + PATIENCE
            while chat._parts.asker._question in (None, first):
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert list(chat._parts.asked._unanswered) == ["r3"]
            # The one after them is put as before
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            assert chat._parts.asked.answered_within(PATIENCE)
            # Nothing of what claude did not ask, or asks no longer
            chat._listener.heard(withdrawn)
            chat._listener.heard({**withdrawn, "request_id": ["not", "an", "id"]})
            chat._parts.asked.close()
        assert said == [("r3", "allow")]
        assert "".join(lines).count(claude_asked.WITHDRAWN) == 1
        # A message the chat knows
        assert not any("CHANGED" in line for line in lines)

    def test_what_claude_asks_is_put_when_what_it_did_cannot_be_shown(self):
        # Claude waits for an answer, and its turn with it
        chat = a_chat(self.host)
        claude = AnsweredClaude()
        asks = {"type": "control_request", "request_id": "r1", "request": ASKS}
        unshown = unittest.mock.patch.object(
            chat._parts.followed, "settle", side_effect=OSError("no records")
        )
        with written(), unshown:
            chat._parts.asked.start(claude)
            with pytest.raises(OSError, match="no records"):
                chat._listener.heard(asks)
            self.asked(chat)
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert claude.said == [("r1", "allow")]

    def test_no_more_of_what_claude_asks_waits_than_may(self):
        # Each with an input as large as a line may be, while the first
        # waits for the user: what is past the bound is refused at once
        claude = AnsweredClaude()
        chat = a_chat(self.host, claude)
        small = claude_asked.waiting_size(ASKS)
        large = {**ASKS, "input": {"content": "x" * 4 * small}}
        asks = {"type": "control_request", "request": ASKS}
        with (
            written() as lines,
            unittest.mock.patch.object(claude_asked, "MOST_WAITING", 2),
            unittest.mock.patch.object(claude_asked, "MOST_WAITING_BYTES", 3 * small),
        ):
            # One alone is kept whatever its size, it is bounded as a line
            chat._listener.heard({**asks, "request_id": "r1", "request": large})
            # Past the bytes with it
            chat._listener.heard({**asks, "request_id": "r2"})
            # Refused unseen, the turn was interrupted
            chat._parts.asker.give_up()
            chat._parts.asked.start(claude)
            assert chat._parts.asked.answered_within(PATIENCE)
            # Past how many with two, the one being put among them
            chat._listener.heard({**asks, "request_id": "r3"})
            chat._listener.heard({**asks, "request_id": "r4"})
            self.asked(chat)
            chat._listener.heard({**asks, "request_id": "r5"})
            chat._parts.asker.give_up()
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert claude.said == [
            ("r2", "refused"),
            ("r1", "deny"),
            ("r5", "refused"),
            ("r3", "deny"),
            ("r4", "deny"),
        ]
        refused = (
            f"# {labelled('chat', f'REFUSED bash unasked: {listening.TOO_MUCH_ASKED}')}"
        )
        assert lines.count(refused) == 2
        assert (chat._parts.asked._kept, chat._parts.asked._kept_bytes) == (0, 0)
        # Counted no further than past the bound, a value at a time
        many = {"input": {"values": [0] * 1_000_000}}
        assert claude_asked.waiting_size(many, 1000) < 1000 + 2 * HELD_BY_VALUE
        # A text past ASCII as Python can keep it, at four bytes a character
        narrow = claude_asked.waiting_size({"text": "x" * 1000})
        wide = claude_asked.waiting_size({"text": "\U0001f600" + "x" * 999})
        assert wide - narrow == (HELD_BY_WIDE_BYTE - HELD_BY_BYTE) * 1000

    def test_what_is_asked_under_an_id_that_is_none_is_not_answered(self):
        # No answer could name it: an id that is no string, nested as deep
        # as could just be read among them, which json may not write back,
        # and the answer would be for nothing
        claude = AnsweredClaude()
        chat = a_chat(self.host, claude)
        deep: list = []
        for _ in range(100_000):
            deep = [deep]
        with written() as lines:
            chat._parts.asked.start(claude)
            for asked in (deep, ["r1"], 7, "", "r" * 1000):
                for request in (ASKS, {"subtype": "initialize"}):
                    chat._listener.heard(
                        {
                            "type": "control_request",
                            "request_id": asked,
                            "request": request,
                        }
                    )
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert claude.said == []
        assert lines == [f"# {labelled('chat', listening.NO_ID)}"] * 10

    def test_what_cannot_be_answered_leaves_the_next_question_put(self):
        # Neither the answer nor the refusal could be said to claude:
        # what is asked next is put all the same, by the same thread
        class Unanswerable(AnsweredClaude):
            def respond(self, asked: object, decision: dict) -> bool:
                if asked == "r1":
                    raise RecursionError("nested too deep")
                return super().respond(asked, decision)

            def refuse(self, asked: object, why: str) -> bool:
                if asked == "r1":
                    raise RecursionError("nested too deep")
                return super().refuse(asked, why)

        claude = Unanswerable()
        chat = a_chat(self.host, claude)
        asks = {"type": "control_request", "request": ASKS}
        with written() as lines:
            chat._parts.asked.start(claude)
            chat._listener.heard({**asks, "request_id": "r1"})
            chat._parts.asker.give_up()
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._listener.heard({**asks, "request_id": "r2"})
            self.asked(chat)
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert claude.said == [("r2", "allow")]
        assert any("FAILED to answer: RecursionError" in line for line in lines)

    def test_an_answer_that_could_not_be_said_to_claude_is_said_not_to_be(self):
        # Claude has long read nothing it is told, and waits for the
        # answer: the user is not left to think it was given
        class Unread(AnsweredClaude):
            def respond(self, asked: object, decision: dict) -> bool:
                super().respond(asked, decision)
                return False

            def refuse(self, asked: object, why: str) -> bool:
                super().refuse(asked, why)
                return False

        claude = Unread()
        chat = a_chat(self.host, claude)
        asks = {"type": "control_request", "request": ASKS}
        with written() as lines:
            chat._parts.asked.start(claude)
            chat._listener.heard({**asks, "request_id": "r1"})
            self.asked(chat)
            before_the_user(chat._parts.asker)
            assert chat._parts.asker.take("y")
            assert chat._parts.asked.answered_within(PATIENCE)
            # Nor what the chat refuses at once
            chat._listener.heard(
                {**asks, "request_id": "r2", "request": {"subtype": "x"}}
            )
            chat._parts.asked.close()
        assert claude.said == [("r1", "allow"), ("r2", "refused")]
        assert lines.count(f"# {labelled('chat', claude_asked.NOT_ANSWERED)}") == 2

    def typing(self, chat: talk.Chat, typed: Iterator[str | None]) -> list[str]:
        """Have a chat read the lines someone types, each when the one
        before is done with, and do what they ask. What it wrote."""
        chat._read = lambda prompt, headed=False: next(typed)  # type: ignore[method-assign]
        with written() as lines:
            chat._converse()
        return lines

    def asked(self, chat: talk.Chat) -> None:
        """Wait for a chat to ask its user something."""
        deadline = time.monotonic() + PATIENCE
        while not chat._parts.asker.asking:
            assert time.monotonic() < deadline
            time.sleep(0.01)

    def test_a_line_that_was_no_answer_is_not_sent_to_claude(self):
        claude, answered = RecordedClaude(), AnsweredClaude()
        chat = a_chat(self.host, claude, typed=True)
        asks = {"type": "control_request", "request_id": "r1", "request": ASKS}

        def typed() -> Iterator[str | None]:
            # A yes entered before the question was on the screen, then
            # as it came, sooner than it could be read
            yield "y"
            before_the_user(chat._parts.asker)
            yield "y"
            assert (claude.prompts, answered.said) == ([], [])
            assert chat._parts.asker.asking
            # And one entered as the question is given up on, a turn
            # was stopped for what claude read
            chat._parts.asker.give_up()
            assert chat._parts.asked.answered_within(PATIENCE)
            yield "y"
            assert claude.prompts == []
            # The line after it is a prompt as any other
            yield "go on"
            yield None

        with written():
            chat._parts.asked.start(answered)
            chat._listener.heard(asks)
            self.asked(chat)
        lines = self.typing(chat, typed())
        chat._parts.asked.close()
        assert claude.prompts == ["go on"]
        assert answered.said == [("r1", "deny")]
        said = [line for line in lines if "that line" in line]
        early, late = (
            f"# {labelled('chat', why)}" for why in (asking.EARLY, asking.LATE)
        )
        assert said == [early, early, late]

    def test_ctrl_c_at_a_question_leaves_it_without_an_answer(self):
        com, org = Destination("example.com", 443), Destination("example.org", 22)
        hosts = WaitingHosts(com, org)
        chat = a_chat(self.host, RecordedClaude(), hosts=hosts, typed=True)

        def typed() -> Iterator[str | None]:
            # Ctrl-C at the question, no turn runs: the request that
            # waits is refused, and the next one is asked about
            raised = KeyboardInterrupt()
            yield raised  # type: ignore[misc]
            deadline = time.monotonic() + PATIENCE
            while not hosts.answers or not chat._parts.asker.asking:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            yield None

        def read(_prompt: str, headed: bool = False) -> str | None:
            line = next(lines_typed)
            if isinstance(line, KeyboardInterrupt):
                raise line
            return line

        lines_typed = typed()
        with written() as lines:
            chat._parts.asked.start(AnsweredClaude())
            chat._hosts.look()
            self.asked(chat)
            chat._read = read
            chat._converse()
            chat._parts.asker.give_up()
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert hosts.answers == [(com, None), (org, None)]
        refused = (
            "# net         not answered: the request for example.com on port 443"
            " (https) is refused"
        )
        assert refused in lines
        assert "# chat        Ctrl-C again leaves" in lines

    def test_a_host_is_not_let_through_by_a_line_entered_before_it_is_asked_about(
        self,
    ):
        hosts = WaitingHosts(Destination("example.com", 443))
        chat = a_chat(self.host, RecordedClaude(), hosts=hosts, typed=True)
        with written() as lines:
            chat._parts.asked.start(AnsweredClaude())
            chat._hosts.look()
            self.asked(chat)
            # As the question came, typed before it could be read
            asker = chat._parts.asker
            with asker._putting:
                before_the_user(asker)
            assert asker.take(asking.LET_THROUGH)
            assert (hosts.answers, asker.asking) == ([], True)
            with unittest.mock.patch.object(asking, "TOO_SOON", 0.0):
                # Where typing is not seen, a line typed before it came
                # cannot be told from its answer: one is entered first
                first = asker._question
                assert asker.take(asking.LET_THROUGH)
                deadline = time.monotonic() + PATIENCE
                while asker._question in (None, first):
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
                # Put whole, its prompt given to the console too
                with asker._putting:
                    before_the_user(asker)
                assert asker.take(asking.LET_THROUGH)
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert hosts.answers == [(Destination("example.com", 443), True)]
        assert f"# {labelled('chat', asking.EARLY)}" in lines
        assert f"# {labelled('chat', asking.NOT_SINCE)}" in lines

    def test_a_line_that_is_not_the_chats_is_for_claude(self):
        ours = self.commands()
        with written() as lines:
            assert ours.do("fix the build") is local.Did.NOTHING
            assert ours.do("/model sonnet") is local.Did.NOTHING
            # Not /mcp, before claude has listed its servers either
            assert ours.do("/mcp") is local.Did.DONE
            assert "not known before the first turn" in lines_now(lines)
            self.session.servers = [("docs", "connected")]
            assert ours.do("/mcp") is local.Did.DONE
            assert ours.do("/help") is local.Did.DONE
            assert ours.do("/quit") is local.Did.LEFT
        assert "#   docs  connected" in lines
        shell = f"{'!COMMAND':<{local.TYPED_WIDTH}}"
        assert f"#   {shell}run a command in the sandbox, claude is not told" in lines

    def test_a_login_is_not_asked_of_claude_which_has_none_over_the_pipe(self):
        ours = self.commands()
        for line in ("/login", "/logout"):
            with written() as lines:
                assert ours.do(line) is local.Did.DONE
            assert (
                lines[0]
                == "# chat        line mode cannot log in or out, do it one of two ways:"
            )
            assert "CLAUDE_AIRLOCK_LINE_MODE=0 claude-airlock" in lines[2]
        assert self.requests == []

    def test_the_mode_is_asked_of_claude_and_said_when_it_answers(self):
        # What was written by the time the status is told to have changed
        told: list[str] = []
        ours = self.commands(changed=lambda: told.append(sys.stdout.getvalue()))
        with written() as lines:
            assert ours.do("/mode") is local.Did.DONE
            assert self.requests == []
            assert ours.do("/mode plan") is local.Did.DONE
            ((asked, take, more),) = self.requests
            assert (asked, more) == ("set_permission_mode", {"mode": "plan"})

            def answered(response: dict) -> None:
                take(pipe.Answer.read(response, time.monotonic()))

            answered({"subtype": "error", "error": "no such\x1b[2J mode"})
            assert self.session.mode == ""
            assert told == []
            answered({"subtype": "success", "response": {"mode": "plan"}})
        assert self.session.mode == "plan"
        assert lines == [
            "# chat        /mode NAME changes it, plan for one",
            "# chat        mode not changed: no such[2J mode",
            "# chat        mode plan",
        ]
        # Once, before the line that says so: the status is under it
        assert len(told) == 1
        assert "mode not changed" in told[0]
        assert "mode plan" not in told[0]
        # A reason is cut as what else claude gives is, a line of the
        # chat is written in one piece
        with written() as lines:
            answered({"subtype": "error", "error": "x" * 5_000_000})
            answered({"subtype": "error", "error": None})
        assert lines == [
            "# chat        mode not changed: " + "x" * saying.GIVEN_WIDTH + saying.CUT,
            "# chat        mode not changed: claude refused",
        ]
        # A mode is a name, no longer than one is kept: the status is made
        # of it whenever claude says anything
        with written():
            for mode in (["plan"], {"x": 1}, 7, "", "m" * 100_000):
                answered({"subtype": "success", "response": {"mode": mode}})
        assert self.session.mode == "m" * saying.NAME_KEPT

    def test_what_completes_and_what_help_says_are_the_same_commands(self):
        said = "\n".join(local.HELP)
        for row in local.LOCALS:
            for name in row.names:
                assert local.BY_NAME[name] is row
            if row.typed:
                assert f"  {row.typed}" in said
        assert sorted(local.LOCAL) == [
            "/bg",
            "/btw",
            "/copy",
            "/exit",
            "/help",
            "/hosts",
            "/login",
            "/logout",
            "/mcp",
            "/mode",
            "/quit",
            "/resume",
            "/rewind",
            "/show",
            "/status",
            "/statusline",
            "/stop",
            "/thinking",
        ]

    def test_hosts_says_where_the_egress_filter_asks_about_none(self):
        with written() as lines:
            assert self.commands().do("/hosts") is local.Did.DONE
        assert lines == [f"# net         {local.NOT_ASKING}"]

    def test_a_session_to_resume_is_left_for_the_launcher(self):
        self.write_transcript(SESSION, [{"type": "user", "message": {"content": "hi"}}])
        handover = local.Handover()
        ours = self.commands(handover)
        with written() as lines:
            assert ours.do("/resume nope") is local.Did.DONE
            assert handover.session == ""
            self.turns.begin()
            ours.do(f"/resume {SESSION[:6]}")
            assert "# chat        not while a turn runs" in (
                lines or ["# chat        not while a turn runs"]
            )
            self.turns.end()
            assert ours.do(f"/resume {SESSION[:6]}") is local.Did.LEFT
        assert handover.session == SESSION
        # Nothing to leave it with: said, and not left
        with written() as lines:
            assert self.commands().do("/resume") is local.Did.DONE
        assert lines == ["# chat        nothing here to resume a session with"]

    def test_resume_lists_the_other_sessions_by_branch_and_prompts(self):
        other = "0b1c2d3e-1111-4222-8333-444455556666"
        self.write_transcript(SESSION, [{"type": "user", "message": {"content": "hi"}}])
        said = [("fix the build", "main"), ("now\x1b[2J the docs", "docs")]
        self.write_transcript(
            other,
            [
                {"type": "user", "message": {"content": text}, "gitBranch": branch}
                for text, branch in said
            ],
        )
        handover = local.Handover()
        ours = self.commands(handover)
        # Not the one it is in, once claude said which that is
        self.session.id = SESSION
        with written() as lines:
            assert ours.do("/resume") is local.Did.LEFT
        assert handover.session == other
        heading, head, *under, resuming = lines
        assert heading == "# chat        the latest sessions of this project:"
        assert re.fullmatch(rf"#   1\. +{other[:8]} +\d+ B  docs", head)
        assert under == ["#      fix the build", "#      ... now[2J the docs"]
        assert resuming == f"# chat        resuming {other}, once this session is over"
        # None left to list but this one
        handover = local.Handover()
        ours = self.commands(handover)
        self.session.id = other
        (self.transcripts / f"{SESSION}.jsonl").unlink()
        with written() as lines:
            assert ours.do("/resume") is local.Did.DONE
        assert lines == ["# chat        no other session of this project to resume"]
        assert handover.session == ""

    def test_resume_lists_each_session_in_colour(self):
        other = "0b1c2d3e-1111-4222-8333-444455556666"
        said = [("fix the build", "main"), ("now\x1b[2J the docs", "docs")]
        self.write_transcript(
            other,
            [
                {
                    "type": "user",
                    "message": {"content": text},
                    "gitBranch": branch,
                    "timestamp": "2026-12-09T18:42:00Z",
                }
                for text, branch in said
            ],
        )
        styles = session_list.ROW_STYLES
        resume = resuming.Resume(
            page(Layout(colour=True)),
            self.host,
            saying.Session(),
            turn.Turns(),
            lambda _: "",
            local.Handover(),
        )
        with written() as lines:
            assert not resume.resume([])
        heading, head, title, latest = lines
        assert heading.startswith("\x1b[2m# ")
        # The number to type, when, the branch and what the session is
        # about each in its own style, what the session said cleaned
        assert head.startswith(f"\x1b[2m# \x1b[0m  \x1b[{styles.number}m1.\x1b[0m ")
        assert f"\x1b[{styles.when}m20" in head
        assert f"\x1b[{styles.shown_id}m{other[:8]}\x1b[0m" in head
        assert head.endswith(f"\x1b[{styles.branch}mdocs\x1b[0m")
        assert title.endswith(f"\x1b[{styles.title}mfix the build\x1b[0m")
        assert latest.endswith(f"\x1b[{styles.latest}m... now[2J the docs\x1b[0m")

    def test_resume_lists_no_more_sessions_than_the_terminal_has_rows_for(self):
        said = [("fix the build", "main"), ("now the docs", "docs")]
        sessions = [f"{n}b1c2d3e-1111-4222-8333-444455556666" for n in range(6)]
        for session in sessions:
            self.write_transcript(
                session,
                [
                    {"type": "user", "message": {"content": text}, "gitBranch": branch}
                    for text, branch in said
                ],
            )
        screen = console.Console("/nowhere", columns=lambda: 80)
        shown = Page(screen, Layout(compact=True))
        typed = iter(["3", "4", ""])
        handover = local.Handover()
        resume = resuming.Resume(
            shown,
            self.host,
            saying.Session(),
            turn.Turns(),
            lambda _: next(typed),
            handover,
        )
        # Three rows each, one for the heading and one for the question:
        # three sessions of the six in twelve rows
        screen.height = lambda: 12
        with written() as lines:
            assert resume.resume([])
        heading, *listing = lines[:10]
        assert heading == f"# chat        {resuming.LISTED_FITTED}"
        assert [line[:7] for line in listing[::3]] == ["#   1. ", "#   2. ", "#   3. "]
        assert handover.session[:8] in listing[6]
        assert lines[10].startswith(f"# chat        resuming {handover.session}")
        # A number past those listed is none of them
        handover.session = ""
        with written() as lines:
            assert not resume.resume([])
        assert len(lines) == 10
        assert handover.session == ""
        # All of them where the terminal has the rows
        screen.height = lambda: 20
        with written() as lines:
            assert not resume.resume([])
        assert lines[0] == f"# chat        {resuming.LISTED_ALL}"
        assert len(lines) == 19

    def test_a_name_that_is_one_id_and_the_start_of_another_resumes_none(self):
        said = [{"type": "user", "message": {"content": "hi"}}]
        self.write_transcript(SESSION, said)
        # A session leaves one named as the start of another's id
        self.write_transcript(SESSION[:8], said)
        handover = local.Handover()
        ours = self.commands(handover)
        with written() as lines:
            assert ours.do(f"/resume {SESSION[:8]}") is local.Did.DONE
        assert handover.session == ""
        [line] = lines
        assert line.startswith(
            f"# chat        {SESSION[:8]} is the id of one session and the start"
            " of another ("
        )
        assert SESSION in line
        assert line.endswith(", none resumed")
        # More of it names the one meant
        assert ours.do(f"/resume {SESSION[:9]}") is local.Did.LEFT
        assert handover.session == SESSION

    def test_a_question_put_while_a_session_is_picked_is_answered_first(self):
        # A subagent of claude's asks while no turn runs: its question has
        # the place of the one for a number until it is answered
        self.write_transcript(SESSION, [{"type": "user", "message": {"content": "hi"}}])
        chat = a_chat(self.host)
        claude = AnsweredClaude()
        asks = {"type": "control_request", "request_id": "r1", "request": ASKS}
        handover = local.Handover()
        picks = resuming.Resume(
            chat._parts.page,
            self.host,
            chat._parts.session,
            chat._parts.turns,
            chat._read_line,
            handover,
        )
        typed = iter(["y", "1"])

        def interrupted(_prompt: object, headed: bool = False) -> str:
            raise KeyboardInterrupt

        with written():
            chat._parts.asked.start(claude)
            chat._listener.heard(asks)
            self.asked(chat)
            before_the_user(chat._parts.asker)
            chat._read = lambda prompt, headed=False: next(typed)
            assert picks.resume([])
            assert chat._parts.asked.answered_within(PATIENCE)
            # Ctrl-C at it leaves the question without an answer too
            chat._listener.heard({**asks, "request_id": "r2"})
            self.asked(chat)
            chat._read = interrupted
            assert not picks.resume([])
            assert chat._parts.asked.answered_within(PATIENCE)
            chat._parts.asked.close()
        assert handover.session == SESSION
        assert claude.said == [("r1", "allow"), ("r2", "deny")]
