#!/usr/bin/env python3
"""--line-mode: the questions claude puts to the user, and the rows they
take."""

from __future__ import annotations

import io
import threading
import time
import unittest.mock

import pyte
from asking_harness import AUTH, SLIDES, AskerTest, an_asker, waited
from chat_harness import PATIENCE, written

from claude_airlock.chat import asked as claude_asked
from claude_airlock.chat import asking
from claude_airlock.chat import questions as claude_questions
from claude_airlock.chat import said as saying
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal import screen as screens
from claude_airlock.chat.terminal.page import Page
from claude_airlock.report.brief import shortened
from claude_airlock.report.layout import Layout, columns_at_most
from claude_airlock.report.transcripts.calls import call_details


class QuestionsTest(AskerTest):
    def test_the_questions_of_claude_are_put_with_their_options(self):
        questions = [
            {"question": "Which?", "options": [{"label": "Red"}, {"label": "Blue"}]},
            "x",
            {"question": "Why?"},
        ]
        with written() as lines:
            decision = self.asker(["2", "because"]).decide(
                {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
            )
        # Each with its place among them, and its answer said back as it
        # is taken, by that place
        assert lines == [
            "# question    1 of 2, claude asks:",
            "| Which?",
            "|   1. Red",
            "|   2. Blue",
            "# answer      question 1 of 2: 2. Blue",
            "# question    2 of 2, claude asks:",
            "| Why?",
            "# answer      question 2 of 2: because",
        ]
        assert decision["updatedInput"]["answers"] == {
            "Which?": "Blue",
            "Why?": "because",
        }
        # Each said again with its prompt, which the answer is not typed
        # since: it is the user's word to claude, as a prompt is. Where
        # nothing is written again in its place, by what heads it and its
        # first row, it is whole right above
        assert self.about == [
            ["# question    1 of 2, claude asks:", "| Which?"],
            ["# question    2 of 2, claude asks:", "| Why?"],
        ]
        assert self.asked == [claude_questions.ONE_PICKED, claude_questions.IN_WORDS]
        assert self.typed_since == [False, False]
        # Its rows go once it is answered, its answer is under the copy
        assert self.stays == [False, False]
        with written() as lines:
            refused = self.asker([None]).decide(
                {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
            )
        assert refused == claude_asked.REFUSED
        # Said under the question, as an answer would be
        assert lines[-2:] == [
            "|   2. Blue",
            "# answer      question 1 of 2: none, the call is refused",
        ]
        # Left without an answer after the first was given one: that one
        # is not sent either, and the line says so
        with written() as lines:
            refused = self.asker(["1", None]).decide(
                {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
            )
        assert refused == claude_asked.REFUSED
        assert lines[-1] == (
            "# chat        none to question 2 of 2: the answers above are not sent"
        )
        # One that asks nothing is no question to allow, which would give
        # back all it was asked with, unasked
        for given in (
            {"questions": [], "junk": "x"},
            {"junk": "x"},
            {"questions": ["x"]},
        ):
            with written():
                nothing = self.asker([]).decide(
                    {"tool_name": "AskUserQuestion", "input": given}
                )
            assert nothing == asking.NOTHING_ASKED, given

    def test_a_question_says_its_bounds_and_what_helps_to_answer_it(self):
        auth = {**AUTH, "description": "Both work with the CLI."}
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [SLIDES, auth]}}
        with written() as lines:
            decision = self.asker(["12", "1"]).decide(call)
        # Under the question the line claude gave to help answer it, and
        # what a quantity takes, ahead of the options of a choice
        assert lines == [
            "# question    1 of 2, claude asks:",
            "| Slides: How many slides should the deck have?",
            "|   Count the title slide too.",
            "|   a number from 3 to 20 slides, in steps of 1, 8 if none is typed",
            "# answer      question 1 of 2, Slides: 12",
            "# question    2 of 2, claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   Both work with the CLI.",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
            "# answer      question 2 of 2, Auth method: 1. OAuth",
        ]
        assert self.asked == [
            claude_questions.NUMBER_TYPED,
            claude_questions.ONE_PICKED,
        ]
        assert decision["updatedInput"]["answers"] == {
            SLIDES["question"]: "12",
            AUTH["question"]: "OAuth",
        }
        # Nothing typed is the number it starts at, where claude gave one,
        # and words are taken as they are
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [SLIDES]}}
        with written() as lines:
            decision = self.asker([""]).decide(call)
        assert lines[-1] == "# answer      Slides: 8"
        assert decision["updatedInput"]["answers"] == {SLIDES["question"]: "8"}
        with written():
            decision = self.asker([" as few as will do "]).decide(call)
        answers = decision["updatedInput"]["answers"]
        assert answers == {SLIDES["question"]: "as few as will do"}

    def test_a_number_outside_the_bounds_is_not_sent_and_asked_again(self):
        call = {"tool_name": "AskUserQuestion", "input": {"questions": [SLIDES]}}
        with written() as lines:
            decision = self.asker(["25", " 2 slides ", "1e3", "-4", "20"]).decide(call)
        asked_again = "it is not sent: the question is asked again"
        within = "a number from 3 to 20 slides"
        assert [line for line in lines if line.startswith("# ")] == [
            "# question    claude asks:",
            f"# chat        Slides: 25 is not {within}, {asked_again}",
            f"# chat        Slides: 2 slides is not {within}, {asked_again}",
            f"# chat        Slides: 1e3 is not {within}, {asked_again}",
            f"# chat        Slides: -4 is not {within}, {asked_again}",
            "# answer      Slides: 20",
        ]
        assert self.asked == [claude_questions.NUMBER_TYPED] * 5
        assert decision["updatedInput"]["answers"] == {SLIDES["question"]: "20"}
        # Left without an answer as it is asked again, the call is refused
        with written() as lines:
            refused = self.asker(["2", None]).decide(call)
        assert refused == claude_asked.REFUSED
        assert lines[-1] == "# answer      Slides: none, the call is refused"

    def test_the_bounds_are_taken_as_claude_code_asks_with_them_alone(self):
        given = claude_questions.Bounds.given
        assert given(SLIDES) == claude_questions.Bounds(3, 20, 1, 8, "slides")
        # Claude Code refuses to ask for a quantity without a least below
        # its most: such a question takes words
        unbounded = {k: v for k, v in SLIDES.items() if k not in ("min", "max")}
        for broken in (
            {"min": 3},
            {"max": 20},
            {"min": 20, "max": 3},
            {"min": 3, "max": 3},
            {"min": "3", "max": 20},
            {"min": False, "max": True},
            {"min": float("nan"), "max": 20},
            {"min": 3, "max": float("inf")},
            {"min": 3, "max": 10**400},
            {"min": 3, "max": 20, "kind": "text"},
            {"min": 3, "max": 20, "kind": None},
        ):
            question = {**unbounded, **broken}
            assert given(question) is None, broken
            assert (
                claude_questions.Asks.given(question).prompt
                == claude_questions.IN_WORDS
            )
        assert given({k: v for k, v in SLIDES.items() if k != "kind"}) is None
        # A step not above nought and a start outside them are none, a
        # unit is short and on one line
        odd = {**SLIDES, "step": 0, "defaultValue": 21, "unit": "x\n" + "y" * 40}
        bounds = given(odd)
        assert bounds is not None
        assert (bounds.step, bounds.start) == (None, None)
        assert (
            bounds.unit
            == "x\\n" + "y" * (claude_questions.UNIT_WIDTH - 3) + claude_questions.CUT
        )
        assert bounds.said == f"a number from 3 to 20 {bounds.unit}"
        bounds = given({**SLIDES, "min": 0.5, "max": 1e20, "unit": 4})
        assert bounds is not None
        wide = "a number from 0.5 to 1e+20, in steps of 1, 8 if none is typed"
        assert bounds.said == wide
        # Within them, both taken, with the unit after it or not, a
        # number of any length outside them, and words are no number
        within = claude_questions.Bounds(3, 20, unit="%")
        for typed in ("3", "20", "3.5", "+7", " 10 % ", "10%", "words", "", "1 2"):
            assert not within.breaks(typed), typed
        for typed in ("2.99", "20.01", "-3", "1e3", "9" * 5000, "21 %"):
            assert within.breaks(typed), typed

    def test_a_number_typed_for_a_quantity_is_of_digits_of_ascii(self):
        assert [saying.decimal(t) for t in ("12", "-1.5", ".5", "2.", "1E2")] == [
            12,
            -1.5,
            0.5,
            2,
            100,
        ]
        for typed in ("", "-", ".", "1,5", "1 000", "٢", "１２", "inf", "nan", "0x10"):
            assert saying.decimal(typed) is None, typed
        assert saying.decimal("9" * 5000) == float("inf")

    def test_how_many_more_wait_is_said_under_a_question(self):
        # Under the rows of claude's question, after the last of its call,
        # in the chat's own words: those of the other calls are asked next
        asker = self.at_a_terminal_of(80, 24, ["1", "2"])
        self.waiting = 3
        self.asked_whole(asker, AUTH, {**AUTH, "header": "Admin auth"})
        waiting = "# chat        3 more wait to be asked after question 2"
        assert [about[0] for about in self.about] == [
            "# question    1 of 2, claude asks:",
            "# question    2 of 2, claude asks:",
        ]
        assert [about[-1] for about in self.about] == [waiting] * 2
        # Where none wait, no row says so, after this one where it is the
        # one question of its call, and one waits, not wait
        for behind, said in ((0, None), (1, "1 more waits to be asked after this one")):
            asker = self.at_a_terminal_of(80, 24, ["1"])
            self.waiting = behind
            self.asked_whole(asker, AUTH)
            (about,) = self.about
            assert about[0] == "# question    claude asks:"
            last = about[-1]
            assert last == (
                f"# chat        {said}"
                if said
                else "|      Static keys in the environment"
            )
        # Still within the rows a question has, the most it says cut for it
        huge = {"question": "why " * 10_000, "options": [{"label": "x"}] * 4}
        asker = self.at_a_terminal_of(80, 24, ["1"])
        self.waiting = 99
        self.asked_whole(asker, huge)
        (about,) = self.about
        assert len(about) == 16
        assert about[-2].startswith("# question    and ")
        assert about[-1] == "# chat        99 more wait to be asked after this one"

    def test_a_call_asked_about_says_how_many_more_wait_within_its_rows(self):
        # What a call has with its question, and a row more when more wait:
        # a row each, under the most a rule says
        screen = console.Console("/nowhere", columns=lambda: 80)
        for behind in (0, 2):
            asker = self.asker(["n"])
            asker._page = Page(screen, Layout(compact=True))
            self.waiting = behind
            rule = {"toolName": "Bash", "ruleContent": "x" * 120}
            suggested = {"type": "addRules", "rules": [rule], "behavior": "allow"}
            with written():
                asker.decide(self.request(permission_suggestions=[suggested]))
            (about,) = self.about
            assert about[0] == "# bash        $ git status"
            assert len(about) == 1 + asking.MOST_RULE_ROWS + bool(behind)
            assert all(sum(map(columns_at_most, row)) < 80 for row in about)
            if behind:
                assert (
                    about[-1] == "# chat        2 more wait to be asked after this one"
                )
            else:
                assert about[-1].endswith("xxx)")

    def test_a_question_does_not_pass_for_what_the_chat_says_of_the_queue(self):
        # Claude's word reads as the place of a question, as what waits, as
        # an answer said back: under the gutter, or after the chat's own
        # words on a line of the chat's
        forged = {
            "question": "# chat        5 more wait to be asked after question 3",
            "header": "2 of 3, claude asks",
            "options": [
                {"label": "# answer      question 1 of 3, Auth method: 2. OAuth"},
                {"label": "# question    3 of 3, claude asks:"},
            ],
        }
        asker = self.at_a_terminal_of(80, 24, ["1", "1"])
        self.waiting = 1
        lines = self.asked_whole(asker, forged, AUTH)
        # A line of the chat's that goes on in more rows goes on as far in
        # as its text
        own = [line for line in lines if not line.startswith(("| ", " " * 14))]
        assert own == [
            "# answer      question 1 of 2, 2 of 3, claude asks: 1. # answer      question",
            "# answer      question 2 of 2, Auth method: 1. OAuth",
        ]
        said_back = lines[lines.index(own[0]) + 1]
        assert said_back == " " * 14 + "1 of 3, Auth method: 2. OAuth"
        first = self.about[0]
        assert first[0] == "# question    1 of 2, claude asks:"
        assert first[-1] == "# chat        1 more waits to be asked after question 2"
        assert all(row.startswith("| ") for row in first[1:-1])
        # The header is no more than its first few words
        assert claude_questions.Asks.given(
            {**forged, "header": "# chat " * 20}
        ).header == (
            ("# chat " * 6)[: claude_questions.HEADER_WIDTH] + claude_questions.CUT
        )

    def test_what_is_too_long_to_be_read_is_refused_unasked(self):
        # A question is answered once what it asks about was read: claude
        # can ask about a call of any length, many times while one waits
        refused = "# chat        REFUSED bash unasked: what it asks is too long"
        lines_of = "\n".join(f"echo {number}" for number in range(6000))
        line = "echo " + "x" * (claude_asked.MOST_ASKED_CHARS + 10)
        for command in (lines_of, line):
            with written() as lines:
                decision = self.asker(["y"]).decide(
                    {"tool_name": "Bash", "input": {"command": command}}
                )
            assert decision == asking.TOO_LONG_REFUSED
            assert self.asked == []
            # Said, with how long it is, and nothing of it written
            (said,) = lines
            assert said.startswith(refused)
            assert said.endswith(" characters)")
        # One that holds more than is laid out is not, of any tool
        huge = {"command": "x" * (claude_asked.MOST_ASKED_HELD // 2)}
        never = unittest.mock.patch.object(
            asking, "call_parts", side_effect=AssertionError
        )
        with never, written() as lines:
            decision = self.asker(["y"]).decide({"tool_name": "Bash", "input": huge})
        assert decision == asking.TOO_LONG_REFUSED
        assert lines == [f"{refused} to be read before it is answered"]
        # Nor a plan, nor what claude asks itself
        plan = {"plan": "step\n" * (claude_asked.MOST_ASKED_ROWS + 1)}
        questions = [{"question": "which?", "options": [{"label": "x"}] * 6000}]
        for tool, given in (
            ("ExitPlanMode", plan),
            ("AskUserQuestion", {"questions": questions}),
        ):
            with written() as lines:
                decision = self.asker(["1"]).decide({"tool_name": tool, "input": given})
            assert decision == asking.TOO_LONG_REFUSED, tool
            assert self.asked == [], tool
            assert len(lines) == 1, tool
        # None of them laid out in rows to be counted: of two million
        # lines that took seconds, on the thread that puts every question
        never = unittest.mock.patch.object(Page, "said", side_effect=AssertionError)
        options = [{"label": "x", "description": "y"}] * 6000
        long = {
            "Bash": {"command": lines_of},
            "Write": {"file_path": "/p/x", "content": lines_of},
            "mcp__chat__post": {"text": lines_of},
            "ExitPlanMode": {"plan": "# Plan", "allowedPrompts": lines_of},
            "AskUserQuestion": {"questions": [{"question": "?", "options": options}]},
        }
        for tool, given in long.items():
            with never, written() as lines:
                decision = self.asker(["y"]).decide({"tool_name": tool, "input": given})
            assert decision == asking.TOO_LONG_REFUSED, tool
            assert len(lines) == 1, tool
            assert " lines, " in lines[0], tool
        # Nor are the options of a question gone through to the last
        listed = claude_questions._question_lines("?", [], options, 80)
        assert (
            claude_asked.MOST_ASKED_ROWS
            < len(listed)
            <= claude_asked.MOST_ASKED_ROWS + 2
        )
        # One a little shorter is asked about, all of it shown
        shorter = "\n".join(f"echo {number}" for number in range(4000))
        with written() as lines:
            decision = self.asker(["y"]).decide(
                {"tool_name": "Bash", "input": {"command": shorter}}
            )
        assert decision["behavior"] == "allow"
        assert "| $   echo 3999" in lines

    def test_a_question_whose_options_are_no_list_is_put_without_them(self):
        for options in (True, 3, "Red"):
            questions = [{"question": "Which?", "options": options}]
            with written() as lines:
                decision = self.asker(["red"]).decide(
                    {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
                )
            assert lines == [
                "# question    claude asks:",
                "| Which?",
                "# answer      red",
            ], options
            assert decision["updatedInput"]["answers"] == {"Which?": "red"}

    def test_a_question_and_its_options_are_wrapped_to_the_terminal(self):
        about = "A rule for every session, and a scanner on the host"
        questions = [
            {
                "question": "Where should the check of what a session reads live?",
                "options": [
                    {"label": "Both layers", "description": about},
                    {"label": "Neither"},
                ],
            }
        ]
        request = {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
        width = unittest.mock.PropertyMock(return_value=40)
        narrow = unittest.mock.patch.object(Page, "width", width)
        with narrow, written() as lines:
            self.asker(["1"]).decide(request)
        # Claude's word, under the gutter
        assert lines == [
            "# question    claude asks:",
            "| Where should the check of what a",
            "| session reads live?",
            "|   1. Both layers",
            "|      A rule for every session, and a",
            "|      scanner on the host",
            "|   2. Neither",
            "# answer      1. Both layers",
        ]
        assert max(map(len, lines)) <= 40
        # A question that is no prose is cut into rows, not wrapped at its
        # spaces: that takes dozens of times its length
        long = {"question": "x" * 60_000, "options": [{"label": "y " * 30_000}]}
        request = {"tool_name": "AskUserQuestion", "input": {"questions": [long]}}
        with narrow, written() as lines:
            self.asker(["1"]).decide(request)
        assert max(map(len, lines[:-1])) <= 40
        assert sum(line.count("x") for line in lines[:-1]) == 60_000
        # Said back no longer than a preview
        assert lines[-1] == "# answer      " + shortened("1. " + "y " * 30_000)
        # In a file a line is as long as it is, an option still on its own
        request = {"tool_name": "AskUserQuestion", "input": {"questions": questions}}
        with written() as lines:
            self.asker(["1"]).decide(request)
        assert lines[2:4] == ["|   1. Both layers", f"|      {about}"]
        # The call says what is asked, not its options as JSON
        shown = call_details(
            "AskUserQuestion", request["input"], None, "/p", False, None
        )
        assert shown == [
            "question: Where should the check of what a session reads live?"
        ]

    def at_a_terminal_of(
        self, columns: int, height: int, answers: list[str | None]
    ) -> asking.Asker:
        """One whose questions are answered at once (see asker), at a
        terminal of that many columns and rows where the rows above the
        prompt are written again in their place."""
        asker = self.asker(answers)
        screen = console.Console("/nowhere", columns=lambda: columns)
        screen._redrawn = True
        screen.height = lambda: height
        asker._page = Page(screen, Layout(compact=True))
        return asker

    def asked_whole(self, asker: asking.Asker, *questions: dict) -> list[str]:
        """What claude's questions had written into the scroll."""
        given = {"questions": list(questions)}
        request = {"tool_name": "AskUserQuestion", "input": given}
        with written() as lines:
            asker.decide(request)
        return lines

    def test_a_question_stays_whole_above_its_prompt_at_a_terminal(self):
        asker = self.at_a_terminal_of(80, 24, ["2", "1, 2", "soon"])
        several = {**AUTH, "header": "", "multiSelect": True}
        words = {"question": "When?", "header": "Date"}
        lines = self.asked_whole(asker, AUTH, several, words)
        auth = [
            "# question    1 of 3, claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
        ]
        # Whole with its prompt, the header and the options among it, and
        # nowhere else while it waits: those rows stay above the line that
        # answers it, the answer is said back under that
        assert self.about[0] == auth
        assert self.about[1][1] == "| Which auth method should the API use?"
        assert self.about[2] == ["# question    3 of 3, claude asks:", "| Date: When?"]
        # The prompt says how it is answered
        assert self.asked == [
            "answer (a number, or in words): ",
            "answer (numbers separated by commas, or in words): ",
            "answer (in words): ",
        ]
        assert self.stays == [True] * 3
        # Each answer said back as it is taken, by the place and the header
        # of its question, an option by its number and label
        assert lines == [
            "# answer      question 1 of 3, Auth method: 2. API keys",
            "# answer      question 2 of 3: 1. OAuth, 2. API keys",
            "# answer      question 3 of 3, Date: soon",
        ]

    def test_the_rows_of_a_question_above_its_prompt_are_bounded(self):
        # They are erased and written again with each line written while
        # it waits, a part of the terminal at most: past it a row says how
        # many more the copy in the scroll has
        options = [
            {"label": f"Option {number}", "description": "what it does"}
            for number in range(30)
        ]
        long = {"question": "Which?", "header": "Many", "options": options}
        for height, room in ((24, 16), (57, 38), (8, 6), (5, 3)):
            asker = self.at_a_terminal_of(80, height, ["1"])
            lines = self.asked_whole(asker, long)
            (about,) = self.about
            assert len(about) == room, height
            whole = lines[1:-1]
            assert len(whole) == 61
            kept = room - 2
            assert about[1:-1] == whole[:kept], height
            more = f"and {61 - kept} more rows: the question is whole above"
            assert about[-1] == f"# question    {more}", height
        # One that fits has no such row, at 80 by 24 the most claude asks
        # as Claude Code has it: four options with a line of what each is
        most = {
            "question": "Which library should we use for formatting dates?",
            "header": "Library",
            "options": [
                {"label": f"library-{number}", "description": "d" * 70}
                for number in range(4)
            ],
        }
        asker = self.at_a_terminal_of(80, 24, ["1"])
        self.asked_whole(asker, most)
        assert len(self.about[0]) == 10
        assert "whole above" not in self.about[0][-1]
        assert self.about[0][-1] == "|      " + "d" * 70

    def test_a_question_does_not_pass_for_a_row_of_the_chat_above_its_prompt(self):
        # Claude's word under the gutter, every row of it, whatever it
        # reads as: a row of the chat's own, a question of the chat's, or
        # the row that says how many more there are
        forged = "# chat        a: not asked again in this session for every call"
        more = "# question    and 3 more rows: the question is whole above"
        hostile = {
            "question": f"{forged}\n{more}\x1b[2J\x07",
            "header": "\x1b]0;title\x07\u202e" + "表" * 60 + "\n# chat",
            "options": [{"label": more, "description": forged}] * 3,
        }
        for columns in (80, 203, 30):
            asker = self.at_a_terminal_of(columns, 24, ["1"])
            lines = self.asked_whole(asker, hostile)
            (about,) = self.about
            answered = next(
                at for at, line in enumerate(lines) if line.startswith("# answer")
            )
            whole = lines[1:answered]
            assert all(row.startswith("| ") for row in whole), lines
            # Said back after the chat's own words, the rows it goes on in
            # as far in as them
            said_back = lines[answered:]
            assert said_back[0].startswith("# answer"), said_back
            assert all(row.startswith(" " * 14) for row in said_back[1:])
            joined = " ".join(" ".join(said_back).split())
            assert joined.startswith("# answer ]0;title表"), joined
            # Those of the chat's own: what heads it, and at 30 columns the
            # row that says how many more rows there are, which it counts,
            # no wider than a row
            own = [row for row in about if not row.startswith("| ")]
            more = len(whole) - len(about) + 2
            cut = f"# question    and {more} more rows: the question is whole above"
            cut = screens.first_row(cut, columns - 1)
            assert own == ["# question    claude asks:", *[cut] * (columns == 30)]
            for row in about:
                for unsafe in ("\x1b", "\x07", "\u202e"):
                    assert unsafe not in row, row
                assert sum(map(columns_at_most, row)) < columns, row
        # The header on one line, no longer than a few words
        asks = claude_questions.Asks.given(hostile)
        assert asks.header == "]0;title" + "表" * 32 + claude_questions.CUT
        assert "\n" not in asks.said
        # Many of them, each with many options and long: each takes the
        # rows it has above the prompt and no more
        huge = {
            "question": "why " * 10_000,
            "header": "表" * 10_000,
            "options": [{"label": "x" * 2000, "description": "y " * 2000}] * 10,
        }
        asker = self.at_a_terminal_of(80, 24, ["1"] * 20)
        self.asked_whole(asker, *[huge] * 20)
        assert len(self.about) == 20
        for about in self.about:
            assert len(about) == 16
            assert all(sum(map(columns_at_most, row)) < 80 for row in about)

    def test_the_rows_of_a_question_are_laid_out_again_for_the_terminal(self):
        # Made narrower while it waits: its rows are laid out again, the
        # ones written erased by the rows they take at the new width
        out = io.StringIO()
        columns = [100]
        screen = console.Console("/nowhere", out=out, columns=lambda: columns[0])
        screen.interactive = screen._redrawn = True
        screen._usual = screen._reading = screen._shown = "> "
        screen.height = lambda: 24
        asker = an_asker(Page(screen, Layout(compact=True)), screen)
        question = {**AUTH, "question": "Which one? " * 8}
        request = {"tool_name": "AskUserQuestion", "input": {"questions": [question]}}
        decided: list[dict] = []

        def rows() -> tuple[str, ...]:
            asked = screen._question
            return asked.about if asked else ()

        with unittest.mock.patch.object(console.readline, "get_line_buffer") as typed:
            typed.return_value = ""
            asked = threading.Thread(
                target=lambda: decided.append(asker.decide(request)), daemon=True
            )
            asked.start()
            waited(lambda: bool(rows()))
            wide = rows()
            assert all(sum(map(columns_at_most, row)) < 100 for row in wide)
            before = len(out.getvalue())
            columns[0] = 50
            waited(lambda: rows() != wide)
            narrow = rows()
            assert len(narrow) > len(wide)
            assert all(sum(map(columns_at_most, row)) < 50 for row in narrow)
            prompt = claude_questions.ONE_PICKED
            erased = screens.erased(
                "".join(f"{row}\n" for row in wide) + prompt, "", 50
            )
            assert out.getvalue()[before:].startswith(erased)
            asker.give_up()
            asked.join(PATIENCE)
        assert decided == [claude_asked.REFUSED]

    def test_a_question_stays_under_what_the_session_writes_meanwhile(self):
        # At a terminal of 80 by 24: the question whole right above the
        # prompt, and above it what came while it waits
        terminal = pyte.Screen(80, 24)
        out = io.StringIO()
        screen = console.Console("/nowhere", out=out, columns=lambda: 80)
        screen.interactive = screen._redrawn = True
        screen._usual = screen._reading = screen._shown = "> "
        screen.height = lambda: 24
        shown = Page(screen, Layout(compact=True))
        asker = an_asker(shown, screen)
        request = {"tool_name": "AskUserQuestion", "input": {"questions": [AUTH]}}
        with unittest.mock.patch.object(console.readline, "get_line_buffer") as typed:
            typed.return_value = ""
            out.write("> ")
            asked = threading.Thread(target=asker.decide, args=(request,), daemon=True)
            asked.start()
            patience = time.monotonic() + PATIENCE
            while screen.asked_for() is None and time.monotonic() < patience:
                time.sleep(0.01)
            for number in range(30):
                shown.put_said([f"[a1] line {number} of a subagent"])
            pyte.Stream(terminal).feed(out.getvalue().replace("\n", "\r\n"))
            asker.give_up()
            asked.join(PATIENCE)
        rows = [row.rstrip() for row in terminal.display]
        assert rows[-8:] == [
            "| [a1] line 29 of a subagent",
            "# question    claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
            "answer (a number, or in words):",
        ]
