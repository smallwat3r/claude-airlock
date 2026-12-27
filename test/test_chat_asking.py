#!/usr/bin/env python3
"""--line-mode: the lines that answer what claude asks the user, and those
typed for something else."""

from __future__ import annotations

import contextlib
import os
import select
import sys
import threading
import time
import unittest.mock

from asking_harness import AskerTest, an_asker
from chat_harness import PATIENCE, WaitingHosts, before_the_user, page, written

from claude_airlock.chat import asking
from claude_airlock.chat import questions as claude_questions
from claude_airlock.chat import said as saying
from claude_airlock.chat.commands import hosts as asking_hosts
from claude_airlock.chat.commands.hosts import HostQuestions
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal import screen as screens
from claude_airlock.events import labelled
from claude_airlock.sandbox.net.asked_hosts import Destination


class AskingTest(AskerTest):
    def test_a_line_entered_before_a_question_could_be_read_is_no_answer(self):
        screen = console.Console("/nowhere")
        # A shell buffer of Emacs: someone types, and what is not known
        screen.interactive, screen._redrawn = True, False
        asker = an_asker(screen=screen)
        answers: list[str | None] = []
        asked = threading.Thread(target=lambda: answers.append(asker.ask("allow? ")))
        with written() as lines:
            asked.start()
            while not asker.asking:
                time.sleep(0.01)
            # Typed for claude and entered while nothing read: a command
            # of the user's ran, the question was not on the screen yet.
            # Done with all the same, a yes is no prompt for claude
            with unittest.mock.patch.object(asking, "TOO_SOON", 0.0):
                assert asker.take("yes")
            assert asker.asking
            # Then entered as the question came: counted from when it
            # could be read
            before_the_user(asker)
            assert asker.take("yes")
            assert asker.asking
            assert answers == []
            with unittest.mock.patch.object(asking, "TOO_SOON", 0.0):
                assert asker.take("y")
            asked.join(5)
        assert answers == ["y"]
        early = [line for line in lines if "came before the question" in line]
        assert early == [f"# {labelled('chat', asking.EARLY)}"] * 2

    def test_at_a_terminal_too_a_line_entered_before_a_question_is_read_is_none(self):
        asker, screen, out = self.at_a_terminal()
        clock = [100.0]
        answers: list[str | None] = []
        asked = threading.Thread(target=lambda: answers.append(asker.ask("allow? ")))
        with unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]):
            asked.start()
            while screen.asked_for() is None:
                time.sleep(0.01)
            # Enter pressed twice for the question before this one: the
            # second comes sooner than this one is read, and allows nothing
            assert asker.take("y")
            clock[0] += asking.SEEN_TOO_SOON / 2
            assert asker.take("y")
            assert (asker.asking, answers) == (True, [])
            # Read, it is answered
            clock[0] += asking.SEEN_TOO_SOON / 2
            assert asker.take("y")
            asked.join(PATIENCE)
        assert answers == ["y"]
        assert out.getvalue().count(asking.EARLY) == 2
        # Sooner than where the keys are not seen as they are typed
        assert 0 < asking.SEEN_TOO_SOON < asking.TOO_SOON

    def test_a_line_typed_for_a_question_that_went_is_no_prompt(self):
        asker, screen, out = self.at_a_terminal()
        clock = [100.0]

        def put(stale: str = "") -> asking.Question:
            """A question that is before the user, long enough to be
            read."""
            asker._question = question = asking.Question(stale)
            before_the_user(asker)
            clock[0] += asking.SEEN_TOO_SOON
            return question

        def gone(question: asking.Question, typed: str) -> None:
            """Have a question given up on, with that typed of a line."""
            with unittest.mock.patch.object(screen, "typed", lambda: typed):
                asker.give_up()
            assert question.went is not None
            clock[0] += 60

        with unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]):
            # Enter pressed twice for one question: the second line is
            # no prompt for claude
            first = put()
            assert asker.take("y")
            assert first.said == "y"
            clock[0] += asking.SEEN_TOO_SOON / 2
            assert asker.take("y")
            assert out.getvalue().count(asking.LATE) == 1
            # Nothing is made of a line with nothing on it, no prompt
            # either way, and a moment later a line is one
            put()
            assert asker.take("n")
            assert not asker.take("")
            put()
            assert asker.take("n")
            clock[0] += asking.SEEN_TOO_SOON
            assert not asker.take("fix the build")
            assert out.getvalue().count(asking.LATE) == 1
            # A y typed for a question that is given up on as it is
            # entered, a turn was stopped for what claude read: dropped
            # however late it is entered, and that line alone
            gone(put(), "y")
            assert asker.take("yes")
            assert not asker.take("yes, go on")
            # Not once Ctrl-C dropped what was typed
            gone(put(), "y")
            asker.line_dropped()
            assert not asker.take("yes, go on")
            # Nor the prompt that was being typed when the question came
            gone(put(stale="fix the"), "fix the bui")
            clock[0] -= 60
            assert not asker.take("fix the build")
            # What was typed for one that went is not sent as what was
            # being typed when the next one came either
            gone(put(), "y")
            put(stale="y")
            assert asker.take("y")
            assert asker.asking
        assert out.getvalue().count(asking.LATE) == 3
        assert asking.EARLY not in out.getvalue()
        assert "enter it again if it is a prompt" in asking.LATE

    def test_what_was_typed_while_nothing_read_is_dropped_when_a_question_comes(
        self, cleanup: contextlib.ExitStack
    ):
        # The user ran a command of theirs, claude asked meanwhile, and
        # they typed on: read as it is, the line would answer the
        # question in the moment it is put
        typing, terminal = os.openpty()
        cleanup.callback(os.close, typing)
        stdin = cleanup.enter_context(os.fdopen(terminal))
        cleanup.enter_context(unittest.mock.patch.object(sys, "stdin", stdin))
        screen = console.Console("/nowhere")
        screen.interactive = True

        def waits() -> bool:
            return bool(select.select([terminal], [], [], 0.2)[0])

        os.write(typing, b"yes\n")
        assert waits()
        # Without a question, what was typed ahead is the user's next line
        with screen._lock:
            screen._comes_before_the_user()
        assert waits()
        assert screen.asked_for() is None
        screen.ask(screens.as_prompt("allow? "))
        assert screen.asked_for() is None
        with screen._lock:
            screen._comes_before_the_user()
        assert not waits()
        assert screen.asked_for() is not None
        # What is typed from then on is read
        os.write(typing, b"y\n")
        with screen._lock:
            screen._comes_before_the_user()
        assert waits()
        # And the next question starts over
        screen.ask(None)
        screen.ask(screens.as_prompt("and this? "))
        assert screen.asked_for() is None

    def test_a_question_put_under_a_line_being_read_is_before_the_user_at_once(self):
        screen = console.Console("/nowhere")
        with written():
            screen._reading = "> "
            screen.ask(screens.as_prompt("allow? "))
            assert screen.asked_for() is not None
            screen.ask(None)
            assert screen.asked_for() is None

    def test_keys_that_wait_unread_as_a_question_comes_are_typed_before_it(
        self, cleanup: contextlib.ExitStack
    ):
        # Enter pressed twice for the question before: readline had not
        # got to the second y as claude asked again, the thread that
        # reads held up on a busy machine, and reads it with this one as
        # long after as it was held. Not its answer, however long that is
        typing, terminal = os.openpty()
        cleanup.callback(os.close, typing)
        stdin = cleanup.enter_context(os.fdopen(terminal))
        cleanup.enter_context(unittest.mock.patch.object(sys, "stdin", stdin))
        screen = console.Console("/nowhere")
        screen.interactive = True
        with written():
            screen._reading = "> "
            os.write(typing, b"y\n")
            assert select.select([terminal], [], [], PATIENCE)[0]
            screen.ask(screens.as_prompt("allow? "))
            assert screen.asked_for() is None
            # Read now, the line they make came before the question; the
            # next is read with it from when its prompt is set, and what
            # waits then was typed while nothing read, as above
            os.read(terminal, 64)
            with screen._lock:
                screen._comes_before_the_user()
            assert screen.asked_for() is not None
            # Where nothing waits, it is before the user once it is put
            screen.ask(None)
            screen._reading = "> "
            screen.ask(screens.as_prompt("and this? "))
            assert screen.asked_for() is not None

    def test_an_answer_names_options_by_number_or_is_taken_as_said(self):
        options = [{"label": "Red"}, {"label": "Blue"}]
        assert claude_questions.chosen("2", options) == "Blue"
        assert claude_questions.chosen("1, 2", options) == "Red, Blue"
        assert claude_questions.chosen("3", options) == "3"
        assert claude_questions.chosen(" green ", options) == "green"
        # Digits that are no number to int
        assert claude_questions.chosen("²", options) == "²"
        assert not saying.is_number("٢")
        # Nor a number pasted that int raises on, past 4300 digits
        long = "1" * 5000
        assert claude_questions.chosen(long, options) == long
        assert claude_questions.chosen(f"1, {long}", options) == f"1, {long}"

    def test_a_number_picked_is_one_of_those_there_are(self):
        assert [saying.picked(typed, 3) for typed in ("1", "3", "03")] == [1, 3, 3]
        for typed in ("", "0", "4", "-1", "1.0", " 1", "²", "٢", "x"):
            assert saying.picked(typed, 3) is None, typed
        # However many there are to pick from, no number longer than a
        # few digits is read
        assert saying.picked("9" * saying.MOST_DIGITS, 10**12) is not None
        assert saying.picked("9" * (saying.MOST_DIGITS + 1), 10**12) is None
        assert saying.picked("9" * 5000, 10**12) is None

    def test_a_question_is_answered_once_and_not_by_a_line_typed_before_it(self):
        asker = an_asker()
        assert not asker.take("hello")
        asker._question = stale = asking.Question(stale="fix the")
        before_the_user(asker)
        with written():
            # Meant as a prompt, typed on since
            assert not asker.take("fix the build")
            assert asker.take("y")
        assert not asker.asking
        stale.answer(None)
        assert stale.said == "y"
        # What was being typed dropped, the line entered then is typed
        # with the question to read: its answer, and no prompt for claude
        asker._question = dropped = asking.Question(stale="fix the")
        before_the_user(asker)
        with written():
            assert asker.take("y")
        assert dropped.said == "y"
        # Given up, it has no answer
        asker._question = left = asking.Question()
        asker.give_up()
        assert left.answered.is_set()
        assert left.said is None

    def test_a_line_does_not_take_the_place_of_the_next_question(self):
        # The one it was read for is given up on and the next put, by
        # another thread, between the look at the question and its end
        asker = an_asker()
        first = asking.Question()
        following = asking.Question()
        asker._question = first
        before_the_user(asker)

        def replaced(question: asking.Question) -> bool:
            first.answer(None)
            asker._question = following
            return let_go(question)

        let_go = asker._let_go
        with (
            written() as lines,
            unittest.mock.patch.object(asker, "_let_go", replaced),
        ):
            # Done with: typed for the one that went, it is said and
            # dropped, no answer to either and no prompt for claude
            assert asker.take("y")
        assert lines == [f"# {labelled('chat', asking.LATE)}"]
        assert asker._question is following
        assert not following.answered.is_set()
        assert first.said is None
        with written():
            assert asker.take("y")
        assert following.said == "y"
        assert [
            asking.said_yes(typed) for typed in (None, " Y ", "yes", "n", "", "yep")
        ] == [None, True, True, False, False, False]

    def test_a_question_without_anyone_to_ask_has_no_answer(self):
        asker = an_asker(gone=True)
        with written():
            assert asker.ask("allow? ") is None
        assert not asker.asking


class HostQuestionsTest:
    def test_a_host_answered_as_those_that_wait_are_listed_is_not_asked_again(self):
        com = Destination("example.com", 443)
        hosts = WaitingHosts(com)
        asked, asker = unittest.mock.Mock(), unittest.mock.Mock()
        asker.ask.return_value = asking.LET_THROUGH
        questions = HostQuestions(hosts, page(), asker, asked, True, lambda: None)
        questions.look()
        ((ask,), _) = asked.then.call_args
        listed = hosts.waiting

        def answered_meanwhile() -> list[Destination]:
            # Listed while its request still waits, then answered on the
            # thread of the questions before the list is gone through
            found = listed()
            ask()
            return found

        with (
            unittest.mock.patch.object(hosts, "waiting", answered_meanwhile),
            unittest.mock.patch.object(asking_hosts, "LOOKS_APART", 0.0),
        ):
            questions.look()
        assert hosts.answers == [(com, True)]
        assert asked.then.call_count == 1

    def test_the_answers_are_listed_and_one_is_taken_back_by_the_user(self):
        com, org = Destination("example.com", 443), Destination("example.org", 22)
        hosts = WaitingHosts(com, org)
        hosts.answer(com, True)
        hosts.answer(org, False)
        questions = HostQuestions(
            hosts, page(), an_asker(), unittest.mock.Mock(), True, lambda: None
        )
        with written() as lines:
            questions.command([])
            questions.command(["forget", "example.org:22"])
            questions.command(["forget", "example.org:22"])
            questions.command(["forget"])
        assert lines == [
            "# net         the hosts answered about, until the session ends:",
            "#   allowed  example.com:443",
            "#   REFUSED  example.org:22",
            f"# net         {asking_hosts.TAKE_BACK}",
            (
                "# net         forgot the answer about example.org:22, the next"
                " request for it is asked about: what it opened stays open"
            ),
            "# net         no answer about example.org:22 to forget, see /hosts",
            f"# net         {asking_hosts.TAKE_BACK}",
        ]
        assert hosts.answered() == [(com, True)]

    def test_the_hosts_that_wait_are_looked_at_no_more_often_than_so_much(self):
        # A look is had after each thing claude says, and lists a directory
        hosts = WaitingHosts()
        questions = HostQuestions(
            hosts, page(), an_asker(), unittest.mock.Mock(), True, lambda: None
        )
        clock = [100.0]
        with unittest.mock.patch.object(
            asking_hosts.time, "monotonic", lambda: clock[0]
        ):
            for _ in range(1000):
                questions.look()
            assert hosts.looks == 1
            clock[0] += 2 * asking_hosts.LOOKS_APART
            questions.look()
        assert hosts.looks == 2

    def test_a_host_is_let_through_by_the_letter_a_alone(self):
        # A y answers a tool, and what claude asks in words as a turn ends,
        # and the session chooses when a host is asked about
        com = Destination("example.com", 443)
        said = {"a": True, " A ": True, "y": False, "yes": False, "always": False}
        for typed, allowed in [*said.items(), ("", False), (None, None)]:
            hosts = WaitingHosts(com)
            asker = unittest.mock.Mock()
            asker.ask.return_value = typed
            questions = HostQuestions(
                hosts, page(), asker, unittest.mock.Mock(), True, lambda: None
            )
            with written() as lines:
                questions._ask(com)
            assert hosts.answers == [(com, allowed)]
            # The host is on the rows above the question, as the session's
            # word, and in its prompt: rows the session writes meanwhile can
            # push those out of sight. A line that could have been typed
            # before the question is no answer to it
            asker.ask.assert_called_once_with(
                "let the session reach example.com on port 443 (https)? [a/N] ",
                asking.ASKED_STYLE,
                typed_since=True,
            )
            assert lines[:3] == [
                f"# net         {asking_hosts.WAITS}",
                "| example.com on port 443 (https)",
                f"# net         {asking_hosts.ANSWERED_BY}",
            ]
            # A y refuses it as anything else does, and says what does not,
            # and a refusal says how the user takes it back
            by_yes = typed in ("y", "yes")
            assert (asking_hosts.NOT_BY_YES in lines[-1]) == by_yes
            taken_back = "/hosts forget example.com:443 takes it back"
            assert lines[-1].endswith(taken_back) == (allowed is False)
