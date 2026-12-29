#!/usr/bin/env python3
"""--line-mode: a chat made in the test and not run, told what claude
says, and what it makes of the session it follows."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import unittest.mock
from pathlib import Path

import pytest
from chat_harness import (
    PATIENCE,
    SESSION,
    USED,
    RecordedClaude,
    WaitingHosts,
    a_chat,
    agent_started,
    got_on,
    lines_now,
    page,
    system,
    task_over,
    untimed,
    written,
)
from harness import ROOT, LauncherTest

from claude_airlock import cli
from claude_airlock.action import Action
from claude_airlock.chat import asking, pipe, talk
from claude_airlock.chat import followed as following
from claude_airlock.chat import reply as replying
from claude_airlock.chat import said as saying
from claude_airlock.chat import tasks as tasking
from claude_airlock.chat.commands import local, whole
from claude_airlock.chat.terminal import plain
from claude_airlock.chat.turn import Turns
from claude_airlock.events import Event, Who, labelled
from claude_airlock.recording.changes import change_events
from claude_airlock.report.follow import Follower
from claude_airlock.report.layout import HEADER_INDENT, MOST_DETAIL, Layout
from claude_airlock.report.rounds import Round
from claude_airlock.report.transcripts import told as telling
from claude_airlock.settings import Host


class TalkTest(LauncherTest):
    def test_a_chat_keeps_the_signal_of_a_resize_from_the_threads_it_starts(self):
        # Editline's handler of it lays the line out on the thread it comes
        # to, two at once crashed the chat: the thread that reads alone
        # takes it, while it reads, of a readline that can, see resizing.py
        chat = a_chat(self.host)
        masks: list[set[int | signal.Signals]] = []

        def mask() -> None:
            masks.append(signal.pthread_sigmask(signal.SIG_BLOCK, ()))

        def connect(*_told: object) -> pipe.Agent:
            # As claude is reached, before the chat starts its threads
            started = threading.Thread(target=mask)
            started.start()
            started.join(PATIENCE)
            raise OSError("docker could not be run")

        chat._connect = connect
        with written(), pytest.raises(OSError, match="docker could not be run"):
            chat.run()
        assert signal.SIGWINCH in masks[0]
        # As it was once the chat is over
        assert signal.SIGWINCH not in signal.pthread_sigmask(signal.SIG_BLOCK, ())

    def test_the_launcher_keeps_it_from_its_threads_for_every_chat_it_runs(self):
        # Its recorders start before the chat does: one that took the
        # signal while the chat read ended the chat all the same
        image = unittest.mock.Mock(tag="img", language_servers=())
        settings = unittest.mock.Mock()
        plan = cli.Plan(settings, self.host, image, Action.LINE_MODE, [], [], [])
        masks: list[set[int | signal.Signals]] = []

        def mask() -> None:
            masks.append(signal.pthread_sigmask(signal.SIG_BLOCK, ()))

        def session(each: cli.Plan) -> int:
            started = threading.Thread(target=mask)
            started.start()
            started.join(PATIENCE)
            # The first goes on with another (/resume), a session of its own
            assert each.handover is not None
            if len(masks) == 1:
                each.handover.session = SESSION
            return 0

        with unittest.mock.patch.object(cli, "session", session):
            assert cli._chats(plan) == 0
        assert len(masks) == 2
        assert all(signal.SIGWINCH in each for each in masks)
        # As it was once the last chat is over
        assert signal.SIGWINCH not in signal.pthread_sigmask(signal.SIG_BLOCK, ())

    def test_a_crash_of_the_interpreter_in_a_chat_is_said_on_its_errors(self):
        # Rather than a chat gone without a word, with where it was
        crashed = (
            f"import ctypes, sys; sys.path.insert(0, {str(ROOT)!r})\n"
            "from claude_airlock.chat import talk\n"
            "with talk.crashes_said():\n"
            "    ctypes.string_at(0)\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-c", crashed],
            capture_output=True,
            text=True,
            timeout=PATIENCE,
            check=False,
        )
        assert done.returncode == -signal.SIGSEGV
        assert "Fatal Python error: Segmentation fault" in done.stderr
        assert 'File "<string>", line 4 in <module>' in done.stderr

    def test_the_status_follows_what_claude_says_while_a_turn_runs(self):
        chat = a_chat(self.host)
        with written():
            chat._parts.status.refresh()
            assert chat._parts.console._head == ["[claude-test] net:open"]
            # Between the start of a turn and its end: the mode claude
            # goes into, the model that replied, a limit of the account
            chat._listener.heard(
                {"type": "system", "subtype": "status", "permissionMode": "plan"}
            )
            chat._listener.heard(
                {"type": "assistant", "message": {"model": "claude-fable-5-2"}}
            )
            limit = {"rateLimitType": "seven_day", "utilization": 0.95}
            chat._listener.heard({"type": "rate_limit_event", "rate_limit_info": limit})
            # Made again with each look at what the session did
            chat._look()
        assert chat._parts.console._head == [
            "[claude-test] net:open  Fable 5.2 mode:plan  7d:95% used"
        ]

    def test_what_the_session_gave_is_cut_in_a_line_of_the_chats_own(self):
        # A line of the chat's own is written whole, and what claude says
        # can be as long as a line of the pipe: at a terminal one longer
        # than a row goes on under its text, never in the first column
        claude = RecordedClaude()
        # What claude asks that a chat cannot answer is refused
        claude.refuse = lambda _asked, _why: True
        chat = a_chat(self.host, claude)
        page = chat._parts.page
        # At a terminal, as wide as most
        page.layout = dataclasses.replace(page.layout, compact=True)
        chat._parts.console.columns = lambda: 80
        limit = {"status": "x" * 3_000_000, "rateLimitType": "five_hour"}
        servers = [{"name": "n" * 2_000_000, "status": "s" * 1_000_000}]
        with written() as lines:
            chat._listener.heard({"type": "rate_limit_event", "rate_limit_info": limit})
            asks = {"subtype": "y" * 3_000_000}
            chat._listener.heard(
                {"type": "control_request", "request_id": "r9", "request": asks}
            )
            chat._parts.turns.begin()
            ended = {"subtype": "z" * 10**6, "is_error": True, "result": "w" * 10**6}
            chat._listener.heard({"type": "result", **ended})
            chat._listener.heard(
                {
                    "type": "system",
                    "subtype": "init",
                    "session_id": SESSION,
                    "mcp_servers": servers,
                }
            )
            chat._commands.do("/mcp")
        assert max(map(len, lines)) < 80
        # Each said, cut where it is long, and said to be
        for start, given in (
            ("# chat        usage limit: x", "x"),
            ("# chat        claude asked for y", "y"),
            ("# turn ", "z"),
            ("# chat        MCP servers: NOT connected:", "n"),
        ):
            at = next(at for at, line in enumerate(lines) if line.startswith(start))
            held = [lines[at]]
            for line in lines[at + 1 :]:
                if not line.startswith(HEADER_INDENT):
                    break
                held.append(line)
            text = "".join(line.strip() for line in held)
            assert 0 < text.count(given) <= saying.GIVEN_WIDTH, start
            assert saying.CUT in text, start
        # No row starts with what the session gave
        assert not [line for line in lines if line[:1] not in "#| "]

    def test_no_more_lines_are_made_of_what_claude_says_than_can_be_read(self):
        # A process of the session can write claude's output: a line of
        # the chat's own for each message is as many rows as it likes,
        # with none of the session's words on them for a window to count
        forged = "\x1b[2Jdone\n# chat        allowed evil.example"
        over = {"type": "result", "subtype": "success"}
        kinds = {
            "a task that starts": lambda n: [
                system("task_started", task_id=f"t{n}", description=forged)
            ],
            "a task nothing is known of that ends": lambda n: [
                task_over(f"u{n}", forged)
            ],
            "a plugin installed": lambda n: [
                system("plugin_install", status=forged, name=forged)
            ],
            "a message held": lambda n: [system("peer_message_hold", state=forged)],
            "how it is with Remote Control": lambda n: [
                system("bridge_state", state=f"s{n}", detail=forged)
            ],
            "a conversation compacted": lambda n: [
                system("status", status="compacting")
            ],
            "a request tried again": lambda n: [
                system("api_retry", error={"message": forged})
            ],
            "a request under no id": lambda n: [
                {"type": "control_request", "request": {"subtype": forged}}
            ],
            "a request no chat answers": lambda n: [
                {
                    "type": "control_request",
                    "request_id": f"r{n}",
                    "request": {"subtype": forged},
                }
            ],
            "a conversation cleared": lambda n: [{"type": "conversation_reset"}],
            "a limit": lambda n: [
                {"type": "rate_limit_event", "rate_limit_info": {"status": f"s{n}"}}
            ],
            "a turn": lambda n: [system("init", session_id=SESSION), over],
        }
        left_out = re.compile(
            r"# chat        left out [\d,]+ more lines? about what claude says"
        )
        # Said once in a chat, whatever comes: what is new in what claude
        # says, and what of the session cannot be followed here
        once = ("# chat        CHANGED in what", "# network ", "# transcript ")
        clock = [1000.0]
        with unittest.mock.patch.object(plain.time, "monotonic", lambda: clock[0]):
            for kind, said in kinds.items():
                claude = RecordedClaude()
                claude.refuse = lambda _asked, _why: True
                chat = a_chat(self.host, claude)
                heard = chat._listener.heard
                with written() as lines:
                    for n in range(plain.MOST + 50):
                        for message in said(n):
                            heard(message)
                    first = len(lines_now(lines).splitlines())
                    # The window is over: what it left out is said, and a
                    # few are written of each window while they come so fast
                    clock[0] += plain.WINDOW
                    for n in range(plain.MOST + 50, plain.MOST + 100):
                        for message in said(n):
                            heard(message)
                made = [line for line in lines[:first] if not line.startswith(once)]
                assert plain.MOST - 2 <= len(made) <= plain.MOST, kind
                then = lines[first:]
                assert left_out.match(then[0]), kind
                assert 1 <= len(then) - 1 <= plain.FEW, kind
                # Every line the launcher's own, whatever the message held
                assert all(line[0] == "#" or line[:2] == "20" for line in lines), kind

    def test_what_claude_has_not_answered_is_said_once_it_is_late(self):
        # A command says what came of it when claude answers: without an
        # answer nothing was said at all, of the mode, of a task to stop
        claude = RecordedClaude()
        asked = ["set_permission_mode", "get_settings", "rewind_files", "stop_task"]
        claude.late = lambda: [asked.pop(0)] if asked else []
        chat = a_chat(self.host, claude)
        with written() as lines:
            for _ in range(6):
                chat._look()
        said = "within 10s, what it answers is said if it does"
        assert lines == [
            f"# chat        claude has not answered /mode {said}",
            f"# chat        claude has not answered /stop {said}",
        ]
        # Each command that asks claude and says its answer has a name
        assert sorted(talk.ASKED_BY.values()) == [
            "/bg",
            "/btw",
            "/mode",
            "/remote-control",
            "/stop",
            "/thinking",
        ]

    def test_what_the_chat_sends_itself_is_no_prompt_to_rewind_to(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude)
        with written():
            chat._send("fix the build")
            # The /clear of a turn that was stopped, see Brake
            chat._send_own("/clear")
        assert claude.prompts == ["fix the build", "/clear"]
        assert [sent.line for sent in chat._prompts.latest()] == ["fix the build"]

    def test_a_prompt_waits_once_for_what_the_chat_asked_of_claude(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude, typed=True)
        claude.pending = True

        def waited() -> float:
            began = time.monotonic()
            chat._wait_for_answer()
            return time.monotonic() - began

        with written(), unittest.mock.patch.object(talk, "ANSWER_WAIT", 0.5):
            # Nothing was asked for by a line: what waits is not waited for
            assert waited() < 0.2
            assert chat._commands.do("/mode plan") is local.Did.DONE
            assert claude.asked == ["set_permission_mode"]
            # A moment, for the answer to be above the prompt. No longer,
            # and once: a claude that does not answer holds up no
            # prompt after the first
            assert waited() > 0.4
            assert waited() < 0.2
            # Not where lines are all there, which wait for the turn,
            # nor once the answer came
            chat._commands.do("/mode plan")
            chat._parts.console.interactive = False
            assert waited() < 0.2
            chat._parts.console.interactive = True
            claude.pending = False
            assert waited() < 0.2

    def test_lines_that_are_all_there_wait_a_while_for_an_answer_and_no_more(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude, typed=True)
        chat._parts.console.interactive = False
        claude.pending = True

        def waited() -> float:
            began = time.monotonic()
            chat._wait_for_turn()
            return time.monotonic() - began

        with written(), unittest.mock.patch.object(talk, "ANSWER_PATIENCE", 0.5):
            chat._commands.do("/mode plan")
            # For what a line asked of claude, which may change what the
            # next one does. A claude that does not answer holds up no
            # line after it
            assert 0.4 < waited() < 2.0
            assert waited() < 0.2

    def test_a_chat_counts_the_subagents_and_says_how_far_they_are(self):
        chat = a_chat(self.host)
        heard = (
            agent_started("a1", "Map the code"),
            agent_started("a2", "Read the docs"),
            got_on("a1", 2, 1500, "Reading main.py"),
        )
        with written() as lines:
            for said in heard:
                chat._listener.heard(said)
            chat._look()
            assert chat._parts.status.refresh() == ["[claude-test] net:open  agents:2"]
            # Where lines stay, how far they are is said after a while.
            # Not into a reply of claude's that is being written
            assert chat._progress.since is not None
            chat._progress.since -= tasking.SAID_EVERY
            writing = {"type": "content_block_start", "content_block": {"type": "text"}}
            chat._listener.heard({"type": "stream_event", "event": writing})
            chat._look()
            assert "# agents " not in lines_now(lines)
            chat._listener.heard(
                {"type": "stream_event", "event": {"type": "content_block_stop"}}
            )
            chat._look()
            assert "# agents " in lines_now(lines)
            chat._listener.heard(task_over("a2", usage=USED))
            # A turn that ends while one still runs says so
            chat._parts.turns.begin()
            chat._listener.heard(
                {"type": "result", "subtype": "success", "is_error": False}
            )
            chat._parts.status.show()
        used = "2 calls, 1.5k tokens"
        ended = "completed: Read the docs, 2 calls, 20.5k tokens, 3s"
        paused = "claude has paused, 1 agent still runs, it goes on when one ends"
        assert lines[:7] == [
            "# agent       started: Map the code (Explore)",
            "# agent       started: Read the docs (Explore)  2 running",
            f"# agents      2 running: {used}",
            lines[3],
            lines[4],
            f"# agent       {ended}  1 running, 1 ended",
            f"# ready       {paused}",
        ]
        assert re.fullmatch(
            rf"#   Map the code: {used}, \ds, Reading main\.py", lines[3]
        )
        assert re.fullmatch(r"#   Read the docs: \ds", lines[4])
        assert lines[9] == (
            "#   agents    1 still runs, 1 ended, claude goes on when one ends"
        )
        whole = (
            rf"#             Map the code \(Explore\): {used}, \ds, Reading main\.py"
        )
        assert re.fullmatch(whole, lines[10])

    def test_a_result_ends_only_a_turn_that_runs_and_is_claudes(self):
        chat = a_chat(self.host)
        over = {"type": "result", "subtype": "success", "is_error": False}
        chat._parts.turns.begin()
        with written() as lines:
            # Of a subagent: the turn goes on
            chat._listener.heard({**over, "parent_tool_use_id": "t1"})
        assert chat._parts.turns.running
        assert lines == []
        with written() as lines:
            chat._listener.heard(over)
        assert not chat._parts.turns.running
        assert lines
        # Once more: no turn runs to end, nothing is said again
        with written() as lines:
            chat._listener.heard(over)
        assert lines == []

    def test_a_chat_is_over_or_left_by_who_ended_first(self):
        life = talk.Life
        # The user leaves, then claude ends for it
        left = life.RUNNING.leave()
        assert (left.leaving, left.over, left.left) == (True, False, True)
        assert (left.ended().over, left.ended().left) == (True, True)
        # Claude ends on its own, and the chat is left after it
        ended = life.RUNNING.ended()
        assert (ended.leaving, ended.over, ended.left) == (False, True, False)
        assert (ended.leave().leaving, ended.leave().left) == (True, False)
        # Neither is undone, nor counted twice
        for last in (left.ended(), ended.leave()):
            assert last.ended() is last
            assert last.leave() is last

    def test_ctrl_c_at_the_prompt_leaves_only_right_after_another(self):
        chat = a_chat(self.host)
        # Each read, with when it is: Ctrl-C, a line, Ctrl-C twice too far
        # apart, then twice in a row
        reads = iter(
            [
                (0.0, KeyboardInterrupt),
                (1.0, "   "),
                (2.0, KeyboardInterrupt),
                (2.0 + talk.LEAVE_WITHIN + 1, KeyboardInterrupt),
                (2.0 + talk.LEAVE_WITHIN + 2, KeyboardInterrupt),
                (99.0, "never read"),
            ]
        )
        clock = [0.0]

        def read(_prompt: str, headed: bool = False) -> str:
            clock[0], line = next(reads)
            if line is KeyboardInterrupt:
                raise KeyboardInterrupt
            return line

        chat._read = read
        chat._parts.console.interactive = True
        with (
            written() as lines,
            unittest.mock.patch.object(talk.time, "monotonic", lambda: clock[0]),
        ):
            chat._converse()
        assert sum("Ctrl-C again leaves" in line for line in lines) == 3
        assert next(reads) == (99.0, "never read")

    def test_ctrl_c_is_for_the_turn_that_runs_else_for_the_line(self):
        chat = a_chat(self.host)
        chat._reading = True
        # Raised where the line is waited for, see Console.interrupt
        chat._on_interrupt(2, None)
        with written(), pytest.raises(KeyboardInterrupt):
            chat._parts.console.read("> ")
        chat._parts.turns.begin()
        chat._on_interrupt(2, None)
        assert chat._interrupt

    def test_a_prompt_that_was_not_given_starts_no_turn(self):
        # A session that does not read what it is told: nothing comes of
        # the prompt, no turn is to run, nor the prompt be held back
        claude = RecordedClaude()
        claude.prompt = lambda _text, _given_as="": False
        chat = a_chat(self.host, claude)
        with written() as lines:
            chat._send("hello")
        assert not chat._parts.turns.running
        assert not chat._parts.console._held
        unsent = "not sent, the session does not read what it is told"
        assert lines == [f"# chat        {unsent}: /exit, then Ctrl-C stops it"]
        # The turn that ran goes on, and Ctrl-C stops it
        chat._parts.turns.begin()
        with written() as lines:
            chat._send("hello")
        assert chat._parts.turns.running
        assert lines[0].endswith("what it is told: Ctrl-C stops it")

    def test_a_session_docker_does_not_stop_has_its_command_ended(self):
        # A daemon that does not answer: Ctrl-C stops the session as
        # docker does, and again ends the docker command that runs it
        agent = unittest.mock.Mock()
        agent.over_within.return_value = False
        chat = a_chat(self.host, agent)
        chat._becomes(talk.Life.leave)
        with (
            unittest.mock.patch.object(talk, "docker_ok") as docker,
            written() as lines,
        ):
            chat._stop()
            assert docker.call_args_list == [unittest.mock.call("stop", chat._name)]
            agent.end_command.assert_not_called()
            chat._stop()
            agent.end_command.assert_called_once_with()
            assert docker.call_count == 1
            # Not for a session that is over by then
            agent.over_within.return_value = True
            chat._stop()
            agent.end_command.assert_called_once_with()
        assert lines == [
            "# chat        stopping the session",
            "# chat        docker did not stop the session, ending its command",
        ]
        # And when the chat ends any other way
        agent = unittest.mock.Mock()
        agent.over_within.return_value = False
        chat = a_chat(self.host, agent)
        with unittest.mock.patch.object(talk, "docker_ok") as docker:
            chat._abandon()
        agent.close.assert_called_once_with()
        docker.assert_called_once_with("stop", chat._name)
        agent.end_command.assert_called_once_with()

    def test_ctrl_c_is_acted_on_however_fast_the_session_writes(self):
        claude, hosts = RecordedClaude(), WaitingHosts()
        chat = a_chat(self.host, claude, hosts=hosts)
        chat._parts.turns.begin()
        stop = threading.Event()

        def flood() -> None:
            # A process of the session that writes to the errors of the
            # first: there is no moment in which nothing is said
            while not stop.is_set():
                with contextlib.suppress(queue.Full):
                    claude.messages.put("y\n", 2, timeout=0.1)

        with written() as lines:
            flooding = threading.Thread(target=flood, daemon=True)
            listener = threading.Thread(target=chat._listen, daemon=True)
            flooding.start()
            listener.start()
            time.sleep(0.2)
            chat._on_interrupt(signal.SIGINT, None)
            # While it writes on: the turn is interrupted, and the hosts
            # that wait are looked for as often as when it is quiet
            deadline = time.monotonic() + 5.0
            while not (claude.asked and hosts.looks > 2):
                if time.monotonic() > deadline:
                    break
                time.sleep(0.01)
            asked, looks = list(claude.asked), hosts.looks
            stop.set()
            flooding.join(PATIENCE)
            claude.messages.put(None)
            listener.join(PATIENCE)
        assert asked == ["interrupt"]
        assert looks > 2
        assert "# chat        interrupting, Ctrl-C again stops the session" in lines
        # And no more of what it wrote is on the screen than can be read,
        # in the window it started in and in the one after if it got there
        assert 0 < lines.count("| y") <= plain.MOST + plain.FEW
        assert 1 <= sum("left out" in line for line in lines) <= 2

    def test_a_line_of_the_session_that_could_not_be_read_is_said(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude)
        claude.messages.put(pipe.Unread.LINE)
        claude.messages.put(None)
        with written() as lines:
            chat._listen()
        assert lines == [
            f"# {labelled('chat', plain.UNREAD)}",
            "# chat        the session ended",
        ]

    def test_a_message_that_cannot_be_shown_is_said_and_the_next_one_is(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude)
        shown: list[dict] = []

        def heard(message: dict) -> None:
            if message.get("type") == "odd":
                raise ValueError("odd")
            shown.append(message)

        for message in ({"type": "odd"}, {"type": "fine"}, None):
            claude.messages.put(message)
        with (
            written() as lines,
            unittest.mock.patch.object(chat._listener, "heard", heard),
        ):
            chat._listen()
        assert lines == [
            "# chat        FAILED to show a message: ValueError('odd')",
            "# chat        the session ended",
        ]
        assert shown == [{"type": "fine"}]

    def test_messages_that_cannot_be_shown_in_a_row_end_what_is_shown(self):
        claude = RecordedClaude()
        chat = a_chat(self.host, claude)
        for _ in range(talk.MOST_FAILED + 2):
            claude.messages.put({"type": "odd"})
        failing = unittest.mock.Mock(side_effect=ValueError("odd"))
        with (
            written() as lines,
            unittest.mock.patch.object(chat._listener, "heard", failing),
        ):
            chat._listen()
        # The user is told, and can leave: the chat holds the session as
        # ended, it is not waited for
        assert (
            lines[-1]
            == "# chat        FAILED, nothing more is shown: ValueError('odd')"
        )
        assert len(lines) == talk.MOST_FAILED
        assert failing.call_count == talk.MOST_FAILED
        with written(), pytest.raises(KeyboardInterrupt):
            chat._read("> ")

    def test_a_line_is_not_waited_for_once_claude_has_ended(self):
        chat = a_chat(self.host)
        chat._session_ended()
        with written(), pytest.raises(KeyboardInterrupt):
            chat._read("> ")
        assert not chat._reading

    def test_a_file_asked_about_is_outside_the_project_as_the_session_knows_it(self):
        chat = a_chat(self.host)
        asked: list[str] = []
        called: list[str] = []

        def ask(
            prompt: str, typed_since: bool = False, about: asking.About | None = None
        ) -> str | None:
            asked.append(prompt)
            assert about is not None
            called.append(about(0)[0])
            return "y"

        chat._parts.asker.ask = ask
        # The project is under the home of the container for the session,
        # whose paths these are, wherever it is on the host
        shown: list[str] = []
        for path in ("/home/sandbox/proj/a.py", "/etc/hosts"):
            edit = {"file_path": path, "old_string": "a", "new_string": "b"}
            with written() as lines:
                chat._parts.asker.decide({"tool_name": "Edit", "input": edit})
            shown += [line for line in lines if line.startswith("| file: ")]
        # Said by the question, which names no path: that is above it
        assert asked == [
            "allow this call of edit? [y/a/N] ",
            "allow this call of edit  OUTSIDE PROJECT? [y/a/N] ",
        ]
        assert shown == [
            "| file: /home/sandbox/proj/a.py",
            "| file: /etc/hosts  OUTSIDE PROJECT",
        ]
        # And again with it, by the first line of the call
        assert called == [
            "# edit        file: /home/sandbox/proj/a.py",
            "# edit        file: /etc/hosts  OUTSIDE PROJECT",
        ]

    def said_by(self, *messages: dict) -> list[str]:
        """What a chat writes of what claude says, the lines about what
        changed in it. Each within a turn, as claude says all of it: a
        result ends only a turn that runs."""
        chat = a_chat(self.host)
        with written() as lines:
            for message in messages:
                chat._parts.turns.begin()
                chat._listener.heard(message)
        return [line for line in lines if "CHANGED" in line]

    def test_a_chat_says_nothing_of_what_claude_says_as_it_reads_it(self):
        init = {"type": "system", "subtype": "init", "session_id": SESSION}
        init.update(model="claude-opus-5-5", permissionMode="default")
        init.update(claude_code_version="2.1.0", slash_commands=[], mcp_servers=[])
        usage = {"input_tokens": 10, "output_tokens": 5}
        limit = {"status": "allowed", "rateLimitType": "five_hour", "resetsAt": 9}
        windows = {"five_hour": {"utilization": 0.2}, "seven_day": {"utilization": 0.1}}
        over = {"type": "result", "subtype": "success", "is_error": False}
        changed = self.said_by(
            init,
            {"type": "system", "subtype": "status", "status": "compacting"},
            {"type": "keep_alive"},
            {"type": "stream_event", "event": {"type": "message_stop"}},
            # Of a subagent, whose pieces are not written
            {"type": "stream_event", "parent_tool_use_id": "t1"},
            {"type": "assistant", "message": {"content": [], "model": "<synthetic>"}},
            {
                "type": "assistant",
                "message": {"content": [], "model": "claude-opus-5-5", "usage": usage},
            },
            {"type": "user", "message": {"content": []}},
            {
                "type": "rate_limit_event",
                "rate_limit_info": {**limit, "utilization": 0.4},
            },
            {
                "type": "rate_limit_event",
                "rate_limit_info": {**limit, "unifiedWindows": windows},
            },
            # A window that is not shown says nothing of those that are
            {
                "type": "rate_limit_event",
                "rate_limit_info": {"status": "allowed", "rateLimitType": "overage"},
            },
            {
                **over,
                "usage": usage,
                "modelUsage": {"claude-opus-5-5": {"contextWindow": 200_000}},
            },
            # A command of Claude Code's, the model was not asked
            over,
            # Windows that are not shown say nothing of those that are
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "status": "allowed",
                    "unifiedWindows": {"overage": {"status": "allowed"}},
                },
            },
            # A turn that did not go well may not say what its model reads
            {"type": "result", "subtype": "error_during_execution", "usage": usage},
            {},
            # What claude says of the session that is said, or is known
            # and has no use here
            {"type": "system", "subtype": "memory_saved", "written_paths": []},
            {"type": "system", "subtype": "hook_started"},
            {"type": "system", "subtype": "turn_duration"},
            # How a call goes on, which says nothing more than how long it
            # ran but of a subagent's request to the API tried again
            {"type": "tool_progress", "tool_use_id": "t1", "elapsed_time_seconds": 3},
        )
        assert changed == []

    def test_a_request_of_a_subagent_to_the_api_tried_again_is_said(self):
        # No transcript has it, claude says it in the progress of the call
        # that started the subagent
        chat = a_chat(self.host)
        retry = {"agent_id": "a1", "attempt": 2, "max_retries": 10}
        progress = {
            "type": "tool_progress",
            "tool_use_id": "t1",
            "subagent_retry": {**retry, "error_category": "overloaded"},
        }
        with written() as lines:
            chat._listener.heard(progress)
        said = "agent    api         API error: overloaded (retry 2 of 10)"
        assert untimed(lines) == [said]

    def test_a_chat_says_what_changed_in_what_claude_says(self):
        usage = {"input_tokens": 10, "output_tokens": 5}
        for message, what in (
            ({"type": "new_thing"}, "a message line mode does not know, new_thing"),
            # What claude says of the session in a way of its own
            (
                {"type": "system", "subtype": "new_thing"},
                "a system message line mode does not know, new_thing",
            ),
            ({"type": "system"}, "a system message line mode does not know, none"),
            # As it came the day the status lost its limits
            (
                {
                    "type": "rate_limit_event",
                    "rate_limit_info": {
                        "status": "allowed",
                        "rateLimitType": "five_hour",
                    },
                },
                "no utilization in rate_limit_event",
            ),
            (
                {
                    "type": "rate_limit_event",
                    "rate_limit_info": {
                        "status": "allowed",
                        "unifiedWindows": {"seven_day": {"status": "allowed"}},
                    },
                },
                "no utilization in rate_limit_event",
            ),
            ({"type": "stream_event", "event": "x"}, "no event in stream_event"),
            ({"type": "stream_event", "event": {}}, "no event.type in stream_event"),
            ({"type": "assistant", "message": "x"}, "no message in assistant"),
            (
                {"type": "assistant", "message": {"content": [], "model": "claude-x"}},
                "no usage in assistant",
            ),
            (
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "usage": usage,
                },
                "no modelUsage in result success",
            ),
            (
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "usage": usage,
                    "modelUsage": {"m": {}},
                },
                "no contextWindow of a model in result success",
            ),
        ):
            # Twice, said once
            changed = self.said_by(message, message)
            assert len(changed) == 1, message
            assert what in changed[0]
        init = {"type": "system", "subtype": "init", "session_id": SESSION}
        init.update(model=7, claude_code_version="2.2.0", slash_commands=[])
        (line,) = self.said_by(init)
        assert "Claude Code 2.2.0" in line
        for missing in ("model", "permissionMode", "mcp_servers"):
            assert f"no {missing} in system init" in line
        assert "no slash_commands" not in line
        # The mode is also said in between, where the rest is not
        assert self.said_by({"type": "system", "subtype": "status"}) == []

    def test_a_chat_notes_what_changed_for_a_trace_of_the_session(self):
        host = self.host
        chat = a_chat(host)
        # A moment ago, as it is when claude first says something
        began = time.time() - 1
        mine = Follower(host, verbose=False, container="claude-test")
        others = Follower(host, verbose=False, container="claude-other")

        def followed(follower: Follower) -> list[Event]:
            found = Round()
            follower.network.poll_notes(found)
            return [event for _, event in found.events]

        # A note is of the thousandth of a second it was added in
        time.sleep(0.002)
        with written():
            for _ in range(2):
                chat._listener.heard({"type": "new_thing", "text": "secret"})
        rows, events = change_events(host, 0, float("inf"))
        assert rows == [
            (
                "claude code",
                "CHANGED what it says, 1 noted: line mode may have shown less",
            )
        ]
        (event,) = events
        assert (event.who, event.what) == (Who.CLAUDE, "changed")
        assert "a message line mode does not know, new_thing" in event.details[0]
        assert "secret" not in event.details[0]
        # Of that session, by its container
        assert change_events(host, 0, float("inf"), "claude-other")[1] == []
        assert len(change_events(host, 0, float("inf"), "claude-test")[1]) == 1
        # The chat said it itself, it is not written again as it follows
        assert following.told_over_the_pipe(event, began)
        # Nor is what was noted before a session is followed, a trace's
        time.sleep(0.002)
        assert followed(Follower(host, verbose=False)) == []
        with written():
            chat._listener.heard({"type": "another_thing"})
        assert [event.what for event in followed(mine)] == ["changed"] * 2
        assert followed(mine) + followed(others) == []

    def test_what_claude_says_whole_is_not_passed_over_for_pieces_forged(self):
        # As Claude Code says them over the pipe: the pieces of a reply,
        # after the message_start of its message, then the reply whole
        # under the id of that message. A reply a process of the session
        # starts and stops, and that never comes whole, does not have
        # what claude says whole next passed over
        chat = a_chat(self.host)

        def streamed(event: dict) -> dict:
            return {"type": "stream_event", "event": event, "parent_tool_use_id": None}

        def whole(text: str, of: str) -> dict:
            told = {"id": of, "content": [{"type": "text", "text": text}]}
            return {"type": "assistant", "message": told, "parent_tool_use_id": None}

        block = {"type": "text", "text": ""}
        start = {"type": "content_block_start", "index": 0, "content_block": block}
        delta = {"type": "text_delta", "text": "Done."}
        heard = [
            streamed({"type": "message_start", "message": {"id": "msg_01"}}),
            streamed(start),
            streamed({"type": "content_block_delta", "index": 0, "delta": delta}),
            streamed({"type": "content_block_stop", "index": 0}),
            whole("Done.", "msg_01"),
            streamed({"type": "message_stop"}),
            streamed(start),
            streamed({"type": "content_block_stop", "index": 0}),
            whole("API Error: 500 Internal server error", "0b6c3e1a-uuid"),
        ]
        with written() as lines:
            for said in heard:
                chat._listener.heard(said)
        replied = [
            line.split(" reply ", 1)[1].strip() for line in lines if " reply " in line
        ]
        assert replied == ["Done.", "API Error: 500 Internal server error"]


class FollowedTest(LauncherTest):
    def test_what_a_subagent_does_is_followed_with_its_session(self):
        session = self.write_transcript(SESSION, [])
        follower = Follower(self.host, False, session, container="claude-test")
        follower.poll()
        subagents = self.transcripts / SESSION / "subagents"
        subagents.mkdir(parents=True)
        entries = [
            {"type": "user", "isSidechain": True, "message": {"content": "do it"}},
            {
                "type": "assistant",
                "isSidechain": True,
                "message": {"content": [{"type": "text", "text": "done"}]},
            },
        ]
        text = "".join(json.dumps(entry) + "\n" for entry in entries)
        (subagents / "agent-a1.jsonl").write_text(text)
        # Not what is no transcript of a subagent, or is one through a link
        (subagents / "agent-a1.meta.json").write_text("{}")
        (subagents / "agent-a2.jsonl").symlink_to(subagents / "agent-a1.jsonl")
        events = [event for _ in range(4) for event in follower.poll().events]
        # What it was asked is in the call that started it, not a prompt
        assert [(path, e.who, e.what, e.details) for path, e in events] == [
            (session, Who.AGENT, "reply", ["done"])
        ]
        # Of the network, its own container alone
        assert follower.network.ours("claude-test")
        assert not follower.network.ours("claude-test-2")

    def test_the_row_of_a_subagent_starts_with_the_number_of_its_lines(self):
        self.write_transcript(SESSION, [])
        subagents = self.transcripts / SESSION / "subagents"
        subagents.mkdir(parents=True)
        chat = a_chat(self.host)
        parts = chat._parts
        reply = {
            "type": "assistant",
            "isSidechain": True,
            "message": {"content": [{"type": "text", "text": "reading"}]},
        }
        with written() as lines:
            chat._listener.heard(agent_started("a5e", "Map the code"))
            chat._listener.heard(agent_started("a6f", "Read the docs"))
            parts.followed.follow(SESSION)
            parts.followed.show(now=True)
            (subagents / "agent-a6f.jsonl").write_text(json.dumps(reply) + "\n")
            for _ in range(4):
                parts.followed.show(now=True)
        # Numbered when it first does something
        assert lines[-1].endswith("  agent    reply       [a1] reading")
        # Its row starts with that number, found by its id. One that did
        # nothing has none
        assert tasking.progress_rows(parts.tasks.running, None, 7) == [
            "agents      2 running",
            "  Map the code",
            "  [a1] Read the docs",
        ]

    def test_a_call_of_a_subagent_is_shown_whole_from_its_own_transcript(self):
        self.write_transcript(SESSION, [])
        subagents = self.transcripts / SESSION / "subagents"
        subagents.mkdir(parents=True)
        chat = a_chat(self.host)
        parts = chat._parts
        block = {"type": "tool_use", "id": "toolu_a", "name": "Bash"}
        block["input"] = {"command": "seq 1 30"}
        output = "\n".join(map(str, range(1, 31)))
        result = {"type": "tool_result", "tool_use_id": "toolu_a", "content": output}
        entries = [
            {
                "type": "assistant",
                "isSidechain": True,
                "timestamp": "2026-12-09T10:00:00Z",
                "message": {"content": [block]},
            },
            {
                "type": "user",
                "isSidechain": True,
                "timestamp": "2026-12-09T10:00:01Z",
                "message": {"content": [result]},
                "toolUseResult": {"stdout": output, "stderr": ""},
            },
        ]
        with written() as lines:
            chat._listener.heard(agent_started("a5e", "Map the code"))
            parts.followed.follow(SESSION)
            parts.followed.show(now=True)
            text = "".join(json.dumps(entry) + "\n" for entry in entries)
            (subagents / "agent-a5e.jsonl").write_text(text)
            for _ in range(4):
                parts.followed.show(now=True)
            shown = len(lines_now(lines).splitlines())
            whole.WholeCalls(self.host, parts.page, parts.seen).show(["a1.1"])
        said = lines[shown:]
        assert said[0] == "# chat        call a1.1 whole:"
        assert "[a1.1] $ seq 1 30" in said[1]
        assert sum(line.endswith(f"out: {n}") for line in said for n in (1, 30)) == 2

    def test_no_more_of_a_line_of_a_call_is_written_than_a_trace_has(self):
        # What the session did goes through no window, and the reason of
        # one call can be megabytes: thousands of rows, written on the
        # thread that listens while it acts on nothing else
        path = self.write_transcript(SESSION, [])
        reason = "x" * 200_000
        block = {"type": "tool_use", "id": "toolu_1", "name": "Bash"}
        block["input"] = {"command": "ls", "description": reason}
        entry = {
            "type": "assistant",
            "timestamp": "2026-12-09T10:00:00Z",
            "message": {"role": "assistant", "content": [block]},
        }
        for compact in (True, False):
            chat = a_chat(self.host)
            parts = chat._parts
            parts.page.layout = dataclasses.replace(parts.page.layout, compact=compact)
            parts.console.columns = lambda: 100
            path.write_text("")
            with written() as lines:
                parts.followed.follow(SESSION)
                parts.followed.show(now=True)
                path.write_text(json.dumps(entry) + "\n")
                for _ in range(4):
                    parts.followed.show(now=True)
                shown = len(lines_now(lines).splitlines())
                whole.WholeCalls(self.host, parts.page, parts.seen).show(["1"])
            call, again = lines[:shown], lines[shown:]
            assert any("[1] $ ls" in line for line in call)
            # As much of the line the reason is on as a trace lays out,
            # and how much more there is
            said = MOST_DETAIL - len("why: ")
            assert sum(map(len, re.findall("x{9,}", "\n".join(call)))) == said
            # Whatever row the terminal has each word of that on
            words = " ".join(" ".join(call).split())
            assert f"... {len(reason) - said:,} characters more" in words
            assert len(call) < (100 if compact else 5)
            # Whole where the user asks for it
            assert sum(line.count("x") for line in again) == len(reason)

    def test_a_reply_left_open_holds_back_what_the_session_did_for_a_while(self):
        # Its end never told, a reply that kept the launcher's own lines
        # back until it is over would hide them for as long as it likes
        shown = page(Layout(compact=True))
        turns = Turns()
        turns.begin()
        replies = replying.ReplyStream(shown, lambda: followed.show(now=True))
        followed = following.Followed(self.host, "claude-test", shown, turns, replies)
        rounds: list[Round] = []
        follower = unittest.mock.Mock()
        follower.poll.side_effect = lambda: rounds.pop(0) if rounds else Round()
        followed._follower = follower
        clock = [1000.0]

        def denied(host: str) -> Round:
            event = Event(time.time(), Who.CLAUDE, "net", [f"DENIED {host}"], {})
            return Round(events=[(None, event)])

        def said(text: str) -> None:
            replies.piece({"type": "content_block_delta", "delta": {"text": text}})

        start = {"type": "content_block_start", "content_block": {"type": "text"}}
        with (
            written() as lines,
            unittest.mock.patch.object(time, "monotonic", lambda: clock[0]),
        ):
            replies.piece(start)
            said("one\n")
            rounds.append(denied("a.example"))
            # Held while it goes on, written once it has for a while
            for _ in range(int(replying.HOLD_OPEN / following.POLL) - 1):
                clock[0] += following.POLL
                said("t")
                followed.show()
                assert "DENIED" not in lines_now(lines)
            clock[0] += following.POLL
            said("wo")
            followed.show()
            assert "DENIED a.example" in lines_now(lines)
            # Held again for a while, what comes of the reply since is
            # under a line of its own
            said("\nthree\n")
            rounds.append(denied("b.example"))
            clock[0] += following.POLL
            followed.show()
            assert "DENIED b.example" not in lines_now(lines)
            # Not once it is quiet for a moment
            clock[0] += replying.HOLD_QUIET
            followed.show()
            assert "DENIED b.example" in lines_now(lines)
            replies.piece({"type": "content_block_stop"})
        text = "\n".join(lines)
        said_in = ("one", "DENIED a.example", "ttttttttwo", "three", "DENIED b.example")
        places = [text.index(part) for part in said_in]
        assert places == sorted(places)
        assert sum(line.endswith("claude   reply") for line in lines) == 2
        # What was written of the reply ends there as a reply ends
        for host in ("a.example", "b.example"):
            at = next(n for n, line in enumerate(lines) if f"DENIED {host}" in line)
            assert lines[at - 1] == ""

    def test_a_call_never_shown_is_waited_for_once_and_not_past_ctrl_c(self):
        # A call claude said that the transcript, the session's to write,
        # never has: every wait for it would take its whole time, nothing
        # read meanwhile, Ctrl-C included
        turns = Turns()
        turns.begin()
        pressed = [False]
        followed = following.Followed(
            self.host,
            "claude-test",
            page(),
            turns,
            replying.ReplyStream(page(), lambda: None),
            interrupted=lambda: pressed[0],
        )
        turns.current.said = 1

        def waited(patience: float) -> float:
            started = time.monotonic()
            followed.settle(patience)
            return time.monotonic() - started

        assert waited(0.3) >= 0.3
        assert waited(5.0) < 0.3
        # A call said since is waited for, and Ctrl-C ends the wait
        turns.current.said = 2
        pressed[0] = True
        assert waited(5.0) < 0.3
        pressed[0] = False
        assert waited(0.3) >= 0.3
        # One shown at last is no call given up on
        turns.current.shown = 2
        assert waited(5.0) < 0.3

    def test_a_cleared_session_is_followed_in_its_new_transcript(self):
        chat = a_chat(self.host)
        other = SESSION.replace("3fa9", "4fa9")
        with written():
            for session in (SESSION, other, "../elsewhere"):
                chat._listener.heard(
                    {"type": "system", "subtype": "init", "session_id": session}
                )
        # What is not an id changes nothing
        tails = chat._parts.followed._follower.transcripts.tails
        assert [path.stem for path in tails] == [other]

    def test_a_reply_of_before_the_chat_is_history_one_since_is_told_by_the_pipe(self):
        began = time.time()
        told = following.told_over_the_pipe
        now = Event(began + 1, Who.CLAUDE, "reply", ["x"], {})
        assert told(now, began)
        assert not told(Event(1.0, Who.CLAUDE, "reply", ["x"], {}), began)
        # What a command said and what a subagent replied are the transcript's
        for who, what in ((Who.CLAUDE, "command"), (Who.AGENT, "reply")):
            assert not told(Event(now.when, who, what, [], {}), began)

    def test_what_a_chat_notes_as_it_starts_is_not_said_again(self):
        # Its notes are stamped down to the millisecond: a change found in
        # the one the chat started in is no history of the session
        moment = 1_765_590_434.1234567
        with (
            unittest.mock.patch.object(time, "time", return_value=moment),
            written() as lines,
        ):
            chat = a_chat(self.host)
            chat._listener.heard(system("init", session_id=SESSION))
            chat._parts.followed.show(now=True)
        assert sum("CHANGED in what" in line for line in lines) == 1

    def test_what_claude_says_of_the_session_live_is_not_said_again(self):
        began = time.time()
        told = following.told_over_the_pipe
        soon = began + 1
        # A retry, a compaction and a task that ended come over the pipe
        for what in ("api", "compact", "task"):
            assert told(Event(soon, Who.CLAUDE, what, ["x"], {}), began)
            assert not told(Event(1.0, Who.CLAUDE, what, ["x"], {}), began)
        # What only the transcript has is shown from it
        for what in ("context", "mode", "model", "prompt"):
            assert not told(Event(soon, Who.CLAUDE, what, ["x"], {}), began)
        # So are the memories saved, a call refused without asking and a
        # model fallen back on, which claude says too. Not the change of
        # mode or model, nor a request the model refused
        for what, fields in (
            ("memory", {}),
            ("mode", {"denied_tool": "Bash"}),
            ("model", {"trigger": "overloaded", "refused": False}),
        ):
            assert told(Event(soon, Who.CLAUDE, what, ["x"], fields), began)
        refused = {"trigger": "", "refused": True}
        assert not told(Event(soon, Who.CLAUDE, "model", ["x"], refused), began)
        # Nor a task of the schedule that fired, which claude says nothing of
        fired = {"task_id": "t1", "cron": "*/5 * * * *", "prompt": "look"}
        assert not told(Event(soon, Who.CLAUDE, "task", ["x"], fired), began)

    def test_what_a_trace_reads_of_what_claude_said_live_is_not_said_again(self):
        # As the transcript has them, read as a trace reads them (told.py):
        # a field renamed there would have the chat say one twice, or not
        # at all
        began = time.time()
        asides = telling.Asides(verbose=False, live=True)

        def told_live(entry: dict) -> list[bool]:
            made = asides.take(entry, began + 1)
            assert made, entry
            return [following.told_over_the_pipe(event, began) for event in made]

        def system(subtype: str, **more: object) -> dict:
            return {"type": "system", "subtype": subtype, **more}

        models = {
            "originalModel": "claude-opus-5-5",
            "fallbackModel": "claude-fable-5-2",
        }
        ended = "<task-notification><status>completed</status></task-notification>"
        said = [
            system(
                "api_error",
                error={"message": "Overloaded"},
                retryInMs=500,
                retryAttempt=1,
                maxRetries=10,
            ),
            system("compact_boundary", compactMetadata={"trigger": "auto"}),
            {
                "type": "attachment",
                "attachment": {
                    "type": "queued_command",
                    "commandMode": "task-notification",
                    "prompt": ended,
                },
            },
            system(
                "permission_denied",
                tool_name="Bash",
                tool_use_id="t1",
                decision_reason="denied by a rule",
            ),
            system("model_fallback", trigger="overloaded", **models),
            system("memory_saved", writtenPaths=["/home/sandbox/.claude/memory/a.md"]),
        ]
        for entry in said:
            assert told_live(entry) == [True], entry
        # What claude says nothing of, and a request the model refused,
        # which the chat leaves to the transcript
        unsaid = [
            system(
                "scheduled_task_fire", taskId="t1", cron="*/5 * * * *", prompt="look"
            ),
            system("model_fallback", trigger="refusal", **models),
            system("model_refusal_fallback", trigger="refusal", **models),
            # Nor that it is driven from claude.ai, which goes by whether
            # the chat has it so
            system("bridge_status", url="https://claude.ai/code/session_01AbCd"),
            {"type": "bridge-session", "bridgeSessionId": "cse_01AbCd"},
        ]
        for entry in unsaid:
            assert told_live(entry) == [False], entry
        # Nor a change of mode, of which a prompt says the mode it was in
        prompted = {"type": "user", "message": {"content": "hi"}}
        for mode in ("default", "plan"):
            made = asides.prompted({**prompted, "permissionMode": mode}, began + 1)
        assert [following.told_over_the_pipe(event, began) for event in made] == [False]


class SessionTest:
    def test_a_session_id_that_is_none_is_not_made_a_path_of(self):
        host = Host("/home/me", "/home/me/proj", "", "")
        for said in ("../../../etc/passwd", "x" * 36, None, 7, SESSION + "/.."):
            assert saying.transcript_of(host, said) is None
        found = saying.transcript_of(host, SESSION)
        assert found.name == f"{SESSION}.jsonl"
        assert Path("/home/me/.claude/projects") in found.parents

    def test_what_claude_says_of_the_session_is_taken_when_it_is_what_it_should(self):
        session = saying.Session()
        assert not session.heard({"subtype": "status", "permissionMode": "plan"})
        assert session.mode == "plan"
        # A mode is a name, as /mode takes one: what is none leaves the
        # one before, as there
        for mode in (7, ["acceptEdits"], {"x": 1}, ""):
            session.heard({"subtype": "status", "permissionMode": mode})
        assert session.mode == "plan"
        init = {
            "subtype": "init",
            "session_id": "../x",
            "model": "claude\x1b[2J-x",
            "slash_commands": [
                "compact",
                "/model",
                "a b",
                "x\x1b[2J",
                7,
                "plugin:skill",
            ],
            "mcp_servers": [{"name": "docs", "status": "connected"}, "x"],
        }
        assert session.heard(init)
        assert session.id == ""
        assert session.model == "claude[2J-x"
        assert session.commands == ["/compact", "/model", "/plugin:skill"]
        assert session.servers == [("docs", "connected")]
        session.heard({**init, "session_id": SESSION})
        assert session.id == SESSION
        # The last server that goes is gone
        session.heard({**init, "mcp_servers": []})
        assert session.servers == []

    def test_the_model_of_the_session_is_the_one_that_last_replied(self):
        session = saying.Session()
        session.heard({"subtype": "init", "model": "claude-fable-5-2"})
        # /model names the model it chose, the next reply is by it
        said = {
            "model": "<synthetic>",
            "content": [{"type": "text", "text": "Set model to `Opus 5.5` for now"}],
        }
        chose = {"local_command_run": {"command": "model", "args": "opus"}}
        session.replied({"message": said, **chose})
        assert (session.model, session.chosen) == ("claude-fable-5-2", "Opus 5.5")
        session.replied({"message": {"model": "claude-opus-5-5"}})
        assert (session.model, session.chosen) == ("claude-opus-5-5", "")
        for odd in ({"model": "<synthetic>"}, {"model": 7}, {}, "x"):
            session.replied({"message": odd})
        assert session.model == "claude-opus-5-5"
        # What another command says, or /model when it chose nothing
        session.replied({"message": said, "local_command_run": {"command": "cost"}})
        session.replied({"message": {"content": "Usage: /model"}, **chose})
        assert session.chosen == ""
        # The start of the next turn names it by its id
        session.replied({"message": said, **chose})
        session.heard({"subtype": "init", "model": "claude-opus-5-5"})
        assert (session.model, session.chosen) == ("claude-opus-5-5", "")
