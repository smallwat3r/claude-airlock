#!/usr/bin/env python3
"""--line-mode at a terminal: what is typed as it is typed, and what is
written around the line being typed."""

from __future__ import annotations

import ast
import contextlib
import os
import re
import sys
import time
from collections.abc import Iterator

import pyte
import pytest
from chat_harness import (
    EDITLINE,
    NEW_ROW,
    PATIENCE,
    SESSION,
    LineModeTest,
    Paused,
    Resizable,
    editline,
    turns,
)
from harness import ROOT, Terminal

from claude_airlock.chat import asking, pipe
from claude_airlock.chat import questions as claude_questions
from claude_airlock.chat.commands import hosts
from claude_airlock.chat.terminal import console, plain
from claude_airlock.chat.terminal import screen as screens
from claude_airlock.report.layout import HEADER_INDENT
from claude_airlock.sandbox.net.asked_hosts import Destination

# Where a header line goes on in the row under it, see unwrapped
NEW_ROW_OF_HEADER = "\n" + HEADER_INDENT


def unwrapped(said: str) -> str:
    """What was written with each header line on one line again: at a
    terminal one longer than a row goes on in the rows under it, as far
    in as its text, cut where a space was."""
    return said.replace(NEW_ROW_OF_HEADER, " ")


# The question about the host the tests' proxy asks about
ASKED_ABOUT = hosts.question(Destination("example.com", 443))


class TerminalTest(LineModeTest):
    def test_at_a_terminal_what_comes_while_a_line_is_typed_goes_above_it(self):
        said = self.at_a_terminal(
            ("> ", "slow\r"),
            # While the reply is written, the start of the next prompt
            ("two", "typ"),
            ("# turn", "ed\r"),
            ("first line", "\x04"),
        )
        # The reply line by line as it was made, once
        assert said.count("claude   reply") == 2
        # Each line under the gutter
        assert "claude   reply\n| one\n" in said
        # The line being typed was erased with the status above it, and
        # both written again under what came
        head = "[claude-proj] net:open\n"
        assert f"> typ\x1b[1A\r\x1b[J| three\n{head}> typ" in said
        assert re.search(r"# turn [^\n]*\n" + re.escape(head) + "> typ", said)
        assert re.search(r"user     prompt      typed\n", said)
        again = (
            "# chat        to go on with this session:\n"
            f"#   claude-airlock --line-mode --resume {SESSION}\n"
        )
        assert again in said

    def test_at_a_terminal_a_line_being_typed_is_not_the_answer_to_a_question(self):
        said = self.at_a_terminal(
            ("> ", "later\r"),
            # Typed before claude asks, entered after. Not an answer as it
            # is: a line that is one could be the answer typed in its place,
            # which is neither (see the next check)
            ("prompt      later", "yes, and also"),
            ("> yes, and also", self.let_ask),
            ("allow this call of bash", "\r"),
            ("sent, claude takes it up", Paused("y\r")),
            ("first line", "\x04"),
        )
        assert "what you were typing is not taken for the answer" in said
        # The question rang, and was put again under the line it was not for
        assert "\x07" in said
        assert "was told: allow" in said
        assert turns(said) == 2
        assert re.search(r"user     prompt      yes, and also\n", said)

    def test_a_line_typed_after_ctrl_c_interrupted_a_turn_is_seen_as_typed(self):
        # Editline sets the terminal back to its line mode as Ctrl-C comes,
        # which leaves the line be: a y typed then would be held by the
        # terminal, unseen, and taken for the answer to the next question
        said = self.at_a_terminal(
            ("> ", "later\r"),
            ("prompt      later", "\x03"),
            ("interrupting", "y"),
            ("> y", self.let_ask),
            ("allow this call of bash", Paused("\r")),
            ("enter the answer again", "\x04"),
        )
        assert "was told: allow" not in said

    def test_at_a_terminal_a_line_being_typed_that_is_an_answer_is_neither(self):
        said = self.at_a_terminal(
            ("> ", "later\r"),
            # A y typed before claude asks and entered after, or dropped
            # (Ctrl-U) and typed again for the question: nothing tells
            ("prompt      later", "y"),
            ("> y", self.let_ask),
            ("allow this call of bash", "\r"),
            ("enter the answer again", Paused("y\r")),
            ("was told: allow", "\x04"),
        )
        assert "was told: allow" in said
        assert turns(said) == 1
        assert not re.search(r"user     prompt      y\n", said)

    def test_at_a_terminal_enter_pressed_twice_answers_one_question(self):
        said = self.at_a_terminal(
            ("> ", "twice\r"),
            ("[y/a/N] ", Paused("y\r")),
            # The second y comes as claude asks again, or a moment before:
            # sooner than that question is read, and too soon after the
            # first for a prompt. Once the next line is read, whichever
            # of the two it is for: sooner it would be a paste that came
            # with the first, however slow the machine
            (("\n> ", "[y/a/N] "), "y\r"),
            ("it is dropped", ""),
            ("[y/a/N] ", Paused("n\r")),
            ("was told: allow, deny", "\x04"),
        )
        # It allowed nothing, and claude was not told y either
        assert "was told: allow, deny" in said
        assert "prompt      y\n" not in said
        assert "sent, claude takes it up" not in said
        assert turns(said) == 1

    def test_at_a_terminal_a_question_of_claude_stays_whole_above_the_prompt(self):
        last = "[a1] line 11 of what the subagent runs"
        waits = "# chat        1 more waits to be asked after question 3"
        said = self.at_a_terminal(
            ("> ", "questions\r"),
            (claude_questions.ONE_PICKED, self.let_ask),
            (waits, Paused("2\r")),
            (claude_questions.SEVERAL_PICKED, Paused("1, 3\r")),
            (claude_questions.IN_WORDS, Paused("fine\r")),
            ("allow this call of bash", Paused("n\r")),
            ("was told", "\x04"),
            LINES="30",
        )
        # As it was on the screen once the subagent's lines came and it
        # asked: they are above the question, its rows whole above the
        # prompt, and under them that one more waits
        shown = said[
            : said.index(claude_questions.ONE_PICKED, said.index(waits))
            + len(claude_questions.ONE_PICKED)
        ]
        terminal = pyte.Screen(100, 30)
        pyte.Stream(terminal).feed(shown.replace("\n", "\r\n"))
        rows = [row.rstrip() for row in terminal.display]
        end = rows.index(claude_questions.ONE_PICKED.rstrip())
        assert rows[end - 8 : end] == [
            f"| {last}",
            "# question    1 of 3, claude asks:",
            "| Auth method: Which auth method should the API use?",
            "|   1. OAuth",
            "|      Delegated login through a provider",
            "|   2. API keys",
            "|      Static keys in the environment",
            waits,
        ]
        # Each answered in turn, the options picked by their numbers, and
        # said back as it is taken. The one that reads as a line of the
        # chat's own is under the gutter, or after the chat's own words
        assert "# answer      question 1 of 3, Auth method: 2. API keys\n" in said
        assert (
            "# answer      question 2 of 3, Features: 1. Logging, 3. Tracing\n" in said
        )
        assert "# answer      question 3 of 3, 1 more waits: fine\n" in said
        replied = said.replace("\n| ", " ")
        assert '"Which auth method should the API use?": "API keys"' in replied
        assert '"Which features do you want?": "Logging, Tracing"' in replied
        assert 'in this session for every call": "fine"' in replied
        assert "the subagent: deny" in replied
        assert "\n| 1 more waits: # chat        a: not asked again" in said
        assert turns(said) == 1

    def test_a_terminal_resized_again_and_again_ends_no_chat(self):
        # Editline lays the line out again within its handler of the
        # signal, on whichever thread the signal comes to: two at once
        # left no handler, and the next resize ended the chat as a crash,
        # without a word. At the prompt, a line entered after each burst
        # for editline to take the signal over again, while claude's
        # questions wait and its subagent's lines come, and while an
        # answer is typed. The chat's threads alone: those the launcher
        # started before it are its to keep from the signal
        said = self.at_a_terminal(
            ("> ", lambda: self.resized_again_and_again(entered="\r", bursts=30)),
            ("", "questions\r"),
            (claude_questions.ONE_PICKED, self.let_ask),
            ("line 1 of what", self.resized_again_and_again),
            ("1 more waits", Paused("2\r")),
            (claude_questions.SEVERAL_PICKED, Paused("1, 3")),
            ("1, 3", self.resized_again_and_again),
            ("", "\r"),
            (claude_questions.IN_WORDS, Paused("fine\r")),
            ("allow this call of bash", Paused("n\r")),
            ("was told", "\x04"),
            lone=True,
        )
        replied = said.replace("\n| ", " ")
        assert '"Which auth method should the API use?": "API keys"' in replied
        assert '"Which features do you want?": "Logging, Tracing"' in replied
        assert "the subagent: deny" in replied
        assert "to go on with this session" in said

    def test_in_a_shell_buffer_of_emacs_a_question_of_claude_is_whole_once(self):
        said = self.at_a_terminal(
            ("> ", "questions\n"),
            (claude_questions.ONE_PICKED, self.let_ask),
            ("line 11 of what", Paused("2\n")),
            (claude_questions.SEVERAL_PICKED, Paused("1\n")),
            (claude_questions.IN_WORDS, Paused("fine\n")),
            ("press Enter for the question", Paused("\n")),
            ("allow this call of bash", Paused("y\n")),
            ("was told", "\x04"),
            term="dumb",
        )
        # Whole once, right above the prompt, then over each prompt that
        # comes while it waits what it is and its first row, and under
        # them once the subagent asked how many more wait
        assert said.count("|   1. OAuth\n") == 1
        heading = "# question    1 of 3, claude asks:\n"
        first = "| Auth method: Which auth method should the API use?\n"
        again = f"{heading}{first}{claude_questions.ONE_PICKED}"
        assert said.count(again) >= 2
        assert f"[a1] line 11 of what the subagent runs\n{again}" in said
        second = (
            "# question    2 of 3, claude asks:\n"
            "| Features: Which features do you want?\n"
            "# chat        1 more waits to be asked after question 3\n"
            f"{claude_questions.SEVERAL_PICKED}"
        )
        assert second in said
        assert "# answer      question 2 of 3, Features: 1. Logging\n" in said
        replied = said.replace("\n| ", " ")
        assert '"Which features do you want?": "Logging"' in replied
        assert "the subagent: allow" in replied

    def test_at_a_terminal_tab_completes_a_command(self):
        # The help is written: the line was entered as the command it is
        said = self.at_a_terminal(("> ", "/he\t\r"), ("drops the line", "\x04"))
        if not EDITLINE:
            # Editline writes the rest of the word where the cursor is
            assert "> /help" in said
        assert "prompt      /he" not in said

    def test_at_a_terminal_shift_enter_starts_a_new_line_of_the_prompt(self):
        said = self.at_a_terminal(
            ("> ", "one\x1b[13;2utwo\x1b[27;2;13~three\x1b\rfour\r"),
            ("first line", "\x04"),
        )
        # Each key a line of its own on the screen, all of them one prompt
        rows = NEW_ROW.replace("\r\n", "\n")
        assert f"> one{rows}two{rows}three{rows}four\n" in said
        assert said.count("user     prompt      one\n") == 1
        assert turns(said) == 1

    @editline
    def test_at_a_terminal_of_editline_a_new_line_within_a_line_is_one_too(self):
        # The cursor moved back two (Ctrl-B) before the key: shown as
        # ^M there, and a line break of the prompt once it is entered
        said = self.at_a_terminal(
            ("> ", "onetwo\x02\x02\x02\x1b[13;2u"),
            ("^Mtwo", "\r"),
            ("first line", "\x04"),
        )
        assert said.count("user     prompt      one\n") == 1
        assert turns(said) == 1

    @editline
    def test_at_a_terminal_of_editline_a_new_line_key_erases_nothing_above(self):
        # Editline stays on the row of the key, where Enter moves to the
        # next: erased from the row below, each key took a row above.
        # Typed on once editline writes the prompt again, not once it
        # shows the key: in between the terminal is not its, and echoes
        # what is typed where the cursor is, under the head
        said = self.at_a_terminal(
            ("> ", "one\x1b\r"),
            (f"> one{NEW_ROW}", "two\x1b[13;2u"),
            (f"> one{NEW_ROW}two{NEW_ROW}", "three"),
            ("three", "\x15\x04"),
        )
        head = "[claude-proj]"
        before = _screen(said[: said.index("> ")])
        after = _screen(said[: said.rindex("three") + len("three")])
        above = before[: before.index(next(r for r in before if r.startswith(head)))]
        assert after[: len(above)] == above
        assert after[len(above) :][:4] == [f"{head} net:open", "> one", "two", "three"]

    def test_at_a_terminal_lines_pasted_unmarked_are_one_prompt(self):
        # Without the escapes of a bracketed paste, as a terminal that
        # does not mark one sends it
        said = self.at_a_terminal(
            ("> ", "one\rtwo\rthree\r"),
            # It waits for Enter, the line break at its end or not
            (f"> one{NEW_ROW}two{NEW_ROW}three", " four\r"),
            ("first line", "\x04"),
        )
        rows = NEW_ROW.replace("\r\n", "\n")
        assert f"> one{rows}two{rows}three four\n" in said
        assert said.count("user     prompt      one\n") == 1
        assert turns(said) == 1

    def test_at_a_terminal_an_unfinished_paste_is_typed_on(self):
        said = self.at_a_terminal(
            ("> ", "one\rtw"),
            # Written again as the start of the line, not entered yet
            (f"> one{NEW_ROW}tw", "o\r"),
            ("first line", "\x04"),
        )
        assert said.count("user     prompt      one\n") == 1
        assert turns(said) == 1

    def test_at_a_terminal_a_paste_typed_on_keeps_what_is_above_it(self):
        # Its first row ends at the edge of the hundred columns, and has a
        # row of its own before its line break: written again without
        # it, what is written above would erase a line more each time
        row = "x" * 98
        said = self.at_a_terminal(
            ("> ", "slow\r"),
            # The reply's own row, not the "two" of a line about the network
            ("\x1b[J| two", f"{row}\rab"),
            ("three", "\r"),
            ("first line", "\x04"),
        )
        typed_on = _screen(said[: said.index("three") + len("three")])
        reply = next(
            at for at, r in enumerate(typed_on) if r.endswith("claude   reply")
        )
        assert typed_on[reply + 1 : reply + 4] == ["| one", "| two", "| three"]
        # Sent once, its line as long as the terminal is wide, less a column,
        # and the rest under the column of the details
        sent = f"user     prompt      {row[:68]}\n{' ' * 31}{row[68:]}\n"
        assert said.count(sent) == 1

    def test_at_a_terminal_a_paste_typed_on_is_written_as_it_is(self):
        # Its rows together reach the edge: editline, given them with the
        # prompt, would break the last where they do, and write the rest
        # of it over its start
        rows = ["> one", "y" * 97 + "z"]
        said = self.at_a_terminal(
            ("> ", f"one\r{'y' * 97}"),
            ("y" * 97, "z"),
            ("z", "\r"),
            ("first line", "\x04"),
        )
        typed_on = _screen(said[: said.index("first line")])
        assert any(typed_on[at : at + 2] == rows for at in range(len(typed_on)))
        assert said.count("user     prompt      one\n") == 1

    def test_in_a_shell_buffer_of_emacs_lines_sent_together_are_one_prompt(self):
        said = self.at_a_terminal(
            ("> ", "one\ntwo\nthree\n"), ("first line", "\x04"), term="dumb"
        )
        assert said.count("user     prompt      one\n") == 1
        assert turns(said) == 1

    def test_in_a_shell_buffer_of_emacs_a_long_input_sent_in_bunches_is_one_prompt(
        self,
    ):
        said = self.at_a_terminal(
            ("> ", ("one\ntw", "o\nthree\n")), ("first line", "\x04"), term="dumb"
        )
        assert said.count("user     prompt      one\n") == 1
        assert "user     prompt      o\n" not in said
        assert turns(said) == 1

    def test_in_a_shell_buffer_of_emacs_no_prompt_is_written_while_a_turn_runs(self):
        said = self.at_a_terminal(
            ("> ", "slow\n"),
            ("# ready", "run it\n"),
            (asking.ENTER_FIRST, Paused("\n")),
            ("[y/a/N]", "\x04"),
            term="dumb",
        )
        # The reply as it is made, no prompt among its lines
        assert "claude   reply\n| one\n| two\n| three\n" in said
        # One when the turn is over, under the status, and the question,
        # once Enter was pressed for it, under the rows of what it asks
        assert "waiting for your input\n[claude-proj] net:open\n> run it\n" in said
        assert said.count("> ") == 2, said
        assert "\n| $ make test\n" in said
        rows = (
            "# bash        $ make test\n"
            "# chat        a: not asked again in this session for every call of bash\n"
        )
        assert f"\n{rows}allow this call of bash? [y/a/N] " in said

    def test_the_first_prompt_has_the_sandbox_above_it(self):
        said = self.at_a_terminal(("> ", "\x04"), term="dumb")
        assert "[claude-proj] net:open\n> " in said

    def test_in_a_shell_buffer_of_emacs_the_first_prompt_waits_for_what_claude_goes_by(
        self,
    ):
        # Claude answers once it runs, a moment after the chat started
        said = self.at_a_terminal(
            ("> ", "\x04"),
            term="dumb",
            settled=True,
            FAKE_EFFORT="high",
            FAKE_MODEL="claude-fable-5-2",
            FAKE_SETTINGS_AFTER="0.3",
        )
        # One prompt, under the status as it is by then
        assert "\n[claude-proj] net:open  Fable 5.2 effort:high\n> " in said
        assert said.count("> ") == 1, said

    def test_in_a_shell_buffer_of_emacs_a_change_of_mode_writes_one_prompt_with_it(
        self,
    ):
        said = self.at_a_terminal(
            ("> ", "/mode plan\n"), ("mode:plan\r\n> ", "\x04"), term="dumb"
        )
        # What claude answered, then the status as it now is: not a
        # prompt before the answer, nor one for the status alone
        changed = "# chat        mode plan\n[claude-proj] net:open  mode:plan\n> "
        assert f"> /mode plan\n{changed}" in said
        assert said.count("> ") == 2, said

    def test_at_a_terminal_in_colour_the_status_has_a_row_of_its_own(self):
        said = self.at_a_terminal(
            ("> ", "hello\r"),
            ("# ready", ""),
            ("> ", "\x04"),
            NO_COLOR="",
            FAKE_EFFORT="high",
        )
        assert "\x1b[1;32m[claude-proj]\x1b[0m" in said
        plain = screens.SGR.sub("", said)
        # Its last part is in colour, which ends where the row does:
        # editline writes neither that nor the line break when given
        # them, the status would share a row with the prompt
        assert "net:open> " not in plain
        assert "effort:high> " not in plain
        # The line typed is under it, as it was by then: claude said
        # what it goes by a moment after the chat started, or before
        assert re.search(r"net:open(  effort:high)?\s+> hello", plain), plain
        # And so is the prompt once the turn is over
        assert re.search(r"net:open  effort:high\s+> ", plain), plain

    def test_at_a_terminal_a_line_entered_leaves_the_status_behind(self):
        said = self.at_a_terminal(
            ("> ", "hello\r"),
            ("# ready", ""),
            ("> ", "again\r"),
            ("# ready", ""),
            ("> ", "\x04"),
        )
        rows = _screen(said)
        head = "[claude-proj] net:open"
        # Each line under what came before it, not under the status it
        # was typed under: the prompt the user is at has it, alone
        for line in ("> hello", "> again"):
            assert not rows[rows.index(line) - 1].startswith(head), rows
        assert [row for row in rows if row.startswith(head)] == [head], rows
        assert rows.index(head) > rows.index("> again"), rows

    def test_at_a_terminal_live_thinking_is_above_the_status_alone(
        self,
    ):
        said = self.at_a_terminal(
            ("> ", "think\r"),
            ("# ready", ""),
            ("> ", "\x04"),
            CLAUDE_AIRLOCK_THINKING="live",
        )
        # Above the status while claude thought, and not among the lines
        assert "# thinking\n| Looked under summarized\n[claude-proj]" in said
        assert "claude   thinking" not in said
        rows = _screen(said)
        # The note it wrote after it is among them
        note = rows.index("| Noted under summarized")
        assert re.search(r"claude   progress$", rows[note - 1]), rows

    def test_at_a_terminal_the_subagents_are_counted_above_the_prompt(self):
        said = self.at_a_terminal(
            ("> ", "agents\r"),
            ("# ready", ""),
            ("> ", "\x04"),
            FAKE_AGENTS_RUN="1.5",
        )
        # How far each is, over the status that counts them, while they
        # ran: written again in its place with each thing claude said
        rows = (
            r"# agents      2 running: 2 calls, 1\.5k tokens\n"
            r"#   Map the code: 2 calls, 1\.5k tokens, Reading main\.py\n"
            r"#   Read the docs\n"
            r"\[claude-proj\] net:open  agents:2\n"
        )
        assert re.search(rows, said), said
        alone = r"# agent       Map the code\n\[claude-proj\] net:open  agents:1"
        assert re.search(alone, said), said
        # Not above the prompt once they have ended, the last thing written
        after = said[said.rindex("# ready") :]
        assert "agents" not in after
        assert "[claude-proj] net:open\n> " in after

    def test_a_stopped_turn_asks_whether_to_go_on_and_remembers_a_yes(self):
        question = "go on with it in the conversation? [y/N] "
        said = self.at_a_terminal(
            ("> ", "fetch\r"),
            (question, Paused("y\r")),
            ("not asked again for what it read", Paused("fetch\r")),
            ("was went on", "\x04"),
            CLAUDE_AIRLOCK_INJECTION_STOP="1",
        )
        assert said.count("STOPPED the turn") == 1, said
        assert "stays in the conversation" not in said
        # The turn was stopped: what comes next is the user's to type
        assert said.count("# chat        nothing runs, claude waits") == 1
        # Flagged each time all the same
        assert said.count("POSSIBLE INJECTION in https://") == 2, said
        # The turn that was stopped is not said to have finished, the one
        # that went on is
        assert said.count("# ready ") == 1, said
        assert said.index("was went on") < said.index("# ready ")

    def test_a_stopped_turn_that_is_not_gone_on_with_is_cleared_once_confirmed(self):
        clear = "clear the conversation, and what claude read with it? [y/N] "
        said = self.at_a_terminal(
            ("> ", "fetch\r"),
            ("go on with it in the conversation? [y/N] ", Paused("\r")),
            (clear, Paused("y\r")),
            ("# ready ", Paused("fetch\r")),
            ("go on with it in the conversation? [y/N] ", "\x04"),
            CLAUDE_AIRLOCK_INJECTION_STOP="1",
        )
        assert "clearing the conversation, what claude read with it" in said
        assert "prompt      /clear" in said
        assert "nothing runs, claude waits" not in said
        # Cleared, as claude said it was: not waited for in vain
        assert "a new conversation, the one before is cleared" in said
        assert "NOT cleared" not in said
        # Nothing is remembered of what was not gone on with
        assert said.count("STOPPED the turn") == 2, said

    def test_a_conversation_is_not_cleared_without_a_yes_to_that(self):
        clear = "clear the conversation, and what claude read with it? [y/N] "
        said = self.at_a_terminal(
            ("> ", "fetch\r"),
            ("go on with it in the conversation? [y/N] ", Paused("n\r")),
            (clear, Paused("\r")),
            ("nothing runs, claude waits for you", Paused("fetch\r")),
            ("go on with it in the conversation? [y/N] ", "\x04"),
            CLAUDE_AIRLOCK_INJECTION_STOP="1",
        )
        assert "# chat        not cleared: what it read stays in the" in said
        assert "clearing the conversation" not in said
        assert "prompt      /clear" not in said
        # Kept, and not gone on with: it stops the next turn too
        assert said.count("STOPPED the turn") == 2, said

    def test_a_yes_typed_for_what_a_stopped_turn_asked_is_no_prompt(self):
        go_on = "go on with it in the conversation? [y/N] "
        said = self.at_a_terminal(
            ("> ", "both\r"),
            # Typed for the call claude asks about, and entered as the
            # turn is stopped for what a subagent read: the question went
            ("allow this call of bash", "y"),
            (go_on, "\r"),
            ("it is dropped", ""),
            ("[y/N] ", Paused("y\r")),
            ("not asked again for what it read", "\x04"),
            CLAUDE_AIRLOCK_INJECTION_STOP="1",
        )
        assert "STOPPED the turn" in said
        assert "was stopped" in said
        assert "that line was typed for a question that is no longer asked" in said
        # Neither an answer to the question that came after it, nor told
        # to claude, which has just read what the turn was stopped for
        assert "prompt      y\n" not in said
        assert "sent, claude takes it up" not in said
        assert turns(said) == 1

    def test_a_host_the_filter_does_not_allow_goes_through_with_a_alone(self):
        said = self.at_a_terminal(
            ("> ", "reach\r"),
            (ASKED_ABOUT, Paused("a\r")),
            ("was let through", "\x04"),
            **self.asking(),
        )
        assert "network: filtered to the allowed domains, the user is" in said
        # What is asked about is above the question, which names none of it
        assert (
            f"# net         {hosts.WAITS}\n| example.com on port 443 (https)\n" in said
        )
        assert (
            "# net         allowed example.com on port 443 (https) until the session ends"
            in said
        )
        assert "net:ask" in said
        # What was allowed goes with the session
        assert list((self.state / "asked-hosts").iterdir()) == []
        # The question rings, for a user who looks elsewhere
        assert f"{ASKED_ABOUT}\a" in said

    def test_a_host_the_filter_does_not_allow_is_refused_by_a_yes(self):
        said = self.at_a_terminal(
            ("> ", "reach\r"),
            (ASKED_ABOUT, Paused("yes\r")),
            ("was refused", "\x04"),
            **self.asking(),
        )
        assert (
            "# net         REFUSED example.com on port 443 (https) until the session"
            f" ends{hosts.NOT_BY_YES}" in unwrapped(said)
        )

    def test_in_a_shell_buffer_a_host_is_answered_by_a_line_after_one_entered(self):
        # Nothing tells a line typed before the question from one typed
        # for it, where what is typed is not seen until it is entered
        said = self.at_a_terminal(
            ("> ", "reach\n"),
            (asking.ENTER_FIRST, Paused("a\n")),
            (ASKED_ABOUT, Paused("a\n")),
            ("was let through", "\x04"),
            term="dumb",
            **self.asking(),
        )
        # A shell buffer of Emacs would show a bell as ^G
        assert "\a" not in said
        said = unwrapped(said)
        assert asking.UNSEEN in said
        assert said.index(asking.NOT_SINCE) < said.index(ASKED_ABOUT)
        assert (
            "# net         allowed example.com on port 443 (https) until the session ends"
            in said
        )

    def reaching(self) -> None:
        """Have the docker of the checks run what a chat runs for its
        user (!COMMAND), in the place of the container it would run it
        in, and leave a script there that asks for a host as the proxy's
        helper does and says what became of the request. Not for long,
        whatever becomes of the chat."""
        fake = self.work / "bin" / "docker"
        played = fake.rename(self.work / "bin" / "docker-played")
        fake.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\n"
            "args = sys.argv[1:]\n"
            "if args[:1] == ['exec'] and 'setsid' in args:\n"
            "    os.execvp('bash', ['bash', '-c', args[-1]])\n"
            f"os.execv({str(played)!r}, [{str(played)!r}, *args])\n"
        )
        fake.chmod(0o755)
        (self.project / "reach.sh").write_text(
            'host="$FAKE_ASKED/waiting/example.com:443"\n'
            "looks=0\n"
            'until [ -d "${host%/*}" ] || [ $((looks += 1)) -gt 400 ]; do\n'
            "  sleep 0.05\n"
            "done\n"
            ': > "$host"\n'
            'while [ -e "$host" ] && [ $((looks += 1)) -le 400 ]; do sleep 0.05; done\n'
            'if [ -e "$FAKE_ASKED/allowed/example.com:443" ]; then\n'
            "  echo was let through\n"
            "else\n"
            "  echo was refused\n"
            "fi\n"
        )

    def test_a_host_a_command_of_the_users_asks_for_can_be_let_through(self):
        # The command waits for the answer, which is a line: one is read
        # while it runs
        self.reaching()
        said = self.at_a_terminal(
            ("> ", "!sh reach.sh\r"),
            (ASKED_ABOUT, Paused("a\r")),
            ("was let through", "\x04"),
            **self.asking(),
        )
        assert "# shell       $ sh reach.sh  (claude is not told)" in said
        assert (
            "# net         allowed example.com on port 443 (https) until the session ends"
            in said
        )
        assert "\n| was let through\n" in said

    def test_ctrl_c_at_a_host_that_is_asked_about_refuses_the_request(self):
        self.reaching()
        question = ASKED_ABOUT
        said = self.at_a_terminal(
            # Asked for by what the command left running: no turn runs,
            # and no command of the user's
            ("> ", "!sh reach.sh > reached 2>&1 &\r"),
            (question, "\x03"),
            (
                "not answered: the request for example.com on port 443 (https) is refused",
                "\x04",
            ),
            **self.asking(),
        )
        assert "# chat        Ctrl-C again leaves" in said
        assert "stopping the session" not in said
        # What asked was told so, a moment after the chat was
        reached = self.project / "reached"
        deadline = time.monotonic() + PATIENCE
        while not reached.read_text() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert reached.read_text() == "was refused\n"

    def test_a_line_and_the_turn_it_started_are_marked_for_the_terminal(self):
        ended = "\x1b]133;D;0\x1b\\"
        said = self.at_a_terminal(("> ", "hello\r"), (ended, "\x04"))
        # Where its prompt starts and ends and what came of it starts,
        # then that the turn went well, once it is over
        assert "\x1b]133;A\x1b\\> \x1b]133;B\x1b\\hello\n\x1b]133;C\x1b\\" in said
        assert said.index("first line") < said.index(ended)
        assert said.count("133;A") == 1

    def test_a_command_of_the_users_is_marked_and_over_with_it(self):
        ended = "\x1b]133;D;0\x1b\\"
        said = self.at_a_terminal(("> ", "!make\r"), (ended, "\x04"))
        assert "\x1b]133;A\x1b\\> \x1b]133;B\x1b\\!make\n\x1b]133;C\x1b\\" in said
        assert said.index("$ make") < said.index(ended)
        assert said.count("133;D") == 1

    def test_in_eat_a_line_and_its_turn_are_marked_as_eat_takes_them(self):
        ended = "\x1b]51;e;H;0\x1b\\"
        said = self.at_a_terminal(
            ("> ", "hello\r"), (ended, "\x04"), INSIDE_EMACS="31.1,eat"
        )
        assert "\x1b]51;e;B\x1b\\> \x1b]51;e;C\x1b\\hello\n\x1b]51;e;G\x1b\\" in said
        assert said.index("first line") < said.index(ended)
        assert "133;" not in said

    def test_ctrl_c_interrupts_the_turn_that_runs(self):
        said = self.at_a_terminal(
            # Claude is never let ask, the turn runs until it is stopped
            ("> ", "later\r"),
            ("prompt      later", "\x03"),
            ("interrupting", "\x03"),
            # The docker of the tests stops nothing: left the usual way
            ("stopping the session", "\x04"),
        )
        assert "# chat        interrupting, Ctrl-C again stops" in said
        # The second one stops the session, by its container
        assert "# chat        stopping the session" in said
        assert ["stop", "claude-proj"] in self.calls()

    def test_ctrl_c_interrupts_a_turn_whose_session_floods_its_errors(self):
        said = self.at_a_terminal(
            ("> ", "flood\r"),
            ("\x1b[J| y\r\n", "\x03"),
            ("was stopped", "/exit\r"),
        )
        assert "# chat        interrupting, Ctrl-C again stops" in said
        # No more of it is on the screen than can be read, the rest is
        # counted. However it got there: what the session left on its
        # errors as it ended is written past what counts, a few lines
        shown = re.findall(r"(?:^|\x1b\[J)\| y$", said, re.MULTILINE)
        assert 0 < len(shown) <= plain.MOST + plain.FEW + pipe.LAST_WORDS
        assert re.search(r"# chat        left out \d+ more lines of the session", said)

    def test_ctrl_c_twice_at_the_prompt_leaves(self):
        said = self.at_a_terminal(
            ("> ", "typed\x03"),
            ("Ctrl-C again leaves", "\x03"),
        )
        assert said.count("# chat        Ctrl-C again leaves") == 1
        # Left as Ctrl-D leaves, the session is not stopped
        assert "prompt      typed" not in said
        assert "stopping the session" not in said
        assert ["stop", "claude-proj"] not in self.calls()


# Reads two lines at a terminal, and says what readline has of the second
# once some of it is typed: the line and where the cursor is in it
TYPING = r"""
import threading, time
from claude_airlock.chat.terminal import between_keys, console, libraries

keys = between_keys.BetweenKeys()

def had():
    point = libraries.POINT() if libraries.POINT else None
    return console.readline.get_line_buffer(), point

def look():
    typed = ""
    # Editline has the line before, its line break at the end, until a
    # key of the next is typed
    while typed in ("", "abcdef\n"):
        time.sleep(0.05)
        typed, _ = keys.ask(had)
    # What is typed comes a key at a time
    time.sleep(0.3)
    print(f"\nhad {keys.ask(had)!r} in all", flush=True)

input("first> ")
threading.Thread(target=look, daemon=True).start()
with keys.reading():
    input("second> ")
"""
# Reads lines at a terminal as a chat reads them, the signal of a resize
# kept from it as a chat keeps it (see resizing.py), each after a prompt
# that says how many came before it
DRAGGED = r"""
import itertools
from claude_airlock.chat.terminal import libraries, resizing

library = libraries.this_library()
with resizing.kept_from_threads():
    for number in itertools.count():
        with resizing.taken_while_reading(library):
            input(f"{number}> ")
"""
# Reads a line at a terminal as a chat reads it, by a thread held up right
# before readline has the line, and has what the chat says and shows
# around the line come in that moment
HELD_UP = r"""
import builtins, sys, threading, time
from claude_airlock.chat.terminal import console, screen
from claude_airlock.report.layout import Shown

chat = console.Console(".", columns=lambda: 100)
came = threading.Event()
read = builtins.input

def held_up(prompt):
    came.set()
    time.sleep(0.3)
    return read(prompt)

def comes():
    came.wait()
    if "head" in sys.argv:
        chat.set_head(["status after"])
    if "working" in sys.argv:
        chat.set_working(["turn runs"])
    if "line" in sys.argv:
        chat.write([Shown("said meanwhile")])
    if "question" in sys.argv:
        chat.ask(screen.as_prompt("allow? "), ["what about"])
    print("\x1b]0;came\x07", end="", flush=True)

builtins.input = held_up
chat.set_head(["status before"])
threading.Thread(target=comes, daemon=True).start()
chat.read(screen.as_prompt("> "), headed=True)
"""
# Reads lines at a terminal with the console of a chat, while a thread asks
# it for what is typed without a pause, as the one that listens does each
# time it writes. Ctrl-C comes as a chat has it come
ASKED_ALL_ALONG = r"""
import signal, threading
from claude_airlock.chat.terminal import console, screen
from claude_airlock.report.layout import Shown

chat = console.Console(".", columns=lambda: 100)
typed = set()

def ask():
    while True:
        had = chat.typed()
        if had not in typed:
            typed.add(had)
            if had.endswith("?"):
                chat.write([Shown(f"typed {had!r}")])

def interrupted(_number, frame):
    chat.signalled()
    chat.interrupt(frame)

signal.signal(signal.SIGINT, interrupted)
threading.Thread(target=ask, daemon=True).start()
number = 0
while True:
    try:
        line = chat.read(screen.as_prompt(f"{number}> "))
    except KeyboardInterrupt:
        line = "Ctrl-C"
    number += 1
    chat.write([Shown(f"\nread {line!r}")])
"""
# Reads a line at a terminal with the console of a chat, and says what is
# typed of it once the file named is there, not before
ASKED_ONCE = r"""
import os, sys, threading, time
from claude_airlock.chat.terminal import console, screen
from claude_airlock.report.layout import Shown

chat = console.Console(".", columns=lambda: 100)

def ask():
    while not os.path.exists(sys.argv[1]):
        time.sleep(0.01)
    chat.write([Shown(f"typed {chat.typed()!r}")])

threading.Thread(target=ask, daemon=True).start()
line = chat.read(screen.as_prompt("> "))
chat.write([Shown(f"\nread {line!r}")])
"""
# How many lines are entered, and how many are left with Ctrl-C, while
# what is typed is asked for
ASKED_LINES = 40
INTERRUPTED_LINES = 20
# How many lines are entered while the window is dragged, each wider than
# the narrowest of its sizes
DRAGGED_LINES = 80
WIDE = " " * 60


@pytest.mark.skipif(not console.readline, reason="this Python has no readline")
class ReadlineTest:
    """What the console takes from readline for granted, whichever
    library it is made with."""

    def test_readline_says_what_is_typed_of_a_line_while_it_is_typed(self):
        # The console writes the line being typed again under what comes
        # meanwhile: as readline has it, the line before it left behind
        environment = {**os.environ, "TERM": "xterm", "PYTHONPATH": str(ROOT)}
        reader = Terminal([sys.executable, "-c", TYPING], environment, PATIENCE)
        with contextlib.closing(reader) as shell:
            shell.read_until("first> ")
            shell.type("abcdef\r")
            shell.read_until("second> ")
            shell.type("xy")
            start = shell.read_until("had ")
            end = shell.read_until(" in all", start) - len(" in all")
        typed, point = ast.literal_eval(shell.seen[start:end].decode())
        library = "editline" if EDITLINE else "GNU readline"
        assert typed == "xy", f"with {library}, the cursor at {point}"
        if point is not None and not EDITLINE:
            # In bytes from the start of the line, where it can be read.
            # Editline leaves it where it was, the console does not ask
            assert point == 2, f"with {library}"

    def test_a_window_dragged_as_wide_lines_are_read_ends_no_reading(self):
        # Editline lays the line out again within its handler of the
        # signal, taking and freeing memory: one that came to the thread
        # that reads as it drew a line corrupted its memory, and the chat
        # ended without a word. Lines wider than the narrowest window,
        # read as a chat reads them, each typed once its prompt is there,
        # while the window is dragged on without a pause
        environment = {**os.environ, "TERM": "xterm", "PYTHONPATH": str(ROOT)}
        reader = Resizable([sys.executable, "-c", DRAGGED], environment, PATIENCE)
        with contextlib.closing(reader) as window:
            place = window.dragged_until("0> ")
            for number in range(1, DRAGGED_LINES + 1):
                window.type(WIDE + "\r")
                place = window.dragged_until(f"{number}> ", place)

    @contextlib.contextmanager
    def asked(self, script: str, *names: str, **variables: str) -> Iterator[Terminal]:
        """A console at a terminal that is asked for what is typed, by one
        of the scripts above."""
        ours = {"TERM": "xterm", "PYTHONPATH": str(ROOT)}
        environment = {**os.environ, **ours, **variables}
        command = [sys.executable, "-c", script, *names]
        with contextlib.closing(Terminal(command, environment, PATIENCE)) as reader:
            yield reader

    def test_what_is_typed_is_asked_for_as_keys_come(self):
        # Asked of the library by another thread while a key was taken,
        # the line grew as it was decoded, and the interpreter was ended
        # for it within the first few lines
        with self.asked(ASKED_ALL_ALONG) as reader:
            place = 0
            for number in range(ASKED_LINES):
                place = reader.read_until(f"{number}> ", place)
                line = f"{number:02}" + "abcdefghij" * 6
                reader.type(line + "\r")
                place = reader.read_until(f"read {line!r}", place)
            # And it is what was typed, with nothing entered
            reader.read_until(f"{ASKED_LINES}> ", place)
            reader.type("été?")
            reader.read_until("typed 'été?'", place)

    def test_ctrl_c_ends_a_line_as_what_is_typed_is_asked_for(self):
        # Both come to the thread that reads, and at once here
        with self.asked(ASKED_ALL_ALONG) as reader:
            place = 0
            for number in range(INTERRUPTED_LINES):
                place = reader.read_until(f"{number}> ", place)
                reader.type("abc")
                place = reader.read_until("abc", place)
                reader.type("\x03")
                place = reader.read_until("read 'Ctrl-C'", place)

    def test_what_is_typed_before_a_key_that_is_not_done_is_known(self, tmp_path):
        # Editline waits within Esc for the key it goes with: what was
        # typed since it was last asked for was left off the screen
        now = tmp_path / "now"
        with self.asked(ASKED_ONCE, str(now)) as reader:
            place = reader.read_until("> ")
            reader.type("hello there\x1b")
            place = reader.read_until("hello there", place)
            # For the Esc to be taken
            reader.read_for(0.2)
            now.touch()
            place = reader.read_until("typed 'hello there'", place)
            reader.read_until("> hello there", place)

    def test_a_key_that_comes_in_parts_is_one_as_what_is_typed_is_asked_for(
        self, tmp_path
    ):
        # An arrow, as over a slow link. In its vi mode GNU readline waits
        # for the rest where a signal ends the wait, and took it for Esc
        # and what these letters do then: the text was gone
        now, vi = tmp_path / "now", tmp_path / "inputrc"
        vi.write_text("set editing-mode vi\nset keyseq-timeout 60000\n")
        with self.asked(ASKED_ONCE, str(now), INPUTRC=str(vi)) as reader:
            place = reader.read_until("> ")
            reader.type("hello\x1b")
            place = reader.read_until("hello", place)
            reader.read_for(0.2)
            now.touch()
            place = reader.read_until("typed 'hello'", place)
            reader.type("[DX\r")
            reader.read_until("read 'hellXo'", place)

    def test_a_search_of_the_lines_typed_goes_on_as_what_is_typed_is_asked_for(
        self, tmp_path
    ):
        # Editline waits for all of a search within the key that starts
        # it: it is not to take what asks for the end of the input. The
        # key as the editline of macOS has it, where it starts none
        (tmp_path / ".editrc").write_text("bind ^R ed-redisplay\n")
        with self.asked(ASKED_ALL_ALONG, HOME=str(tmp_path)) as reader:
            place = reader.read_until("0> ")
            reader.type("alpha one\r")
            place = reader.read_until("1> ", place)
            reader.type("\x12")
            place = reader.read_until("bck:" if EDITLINE else "search)", place)
            # For it to be asked for within the search
            reader.read_for(0.2)
            reader.type("alp")
            place = reader.read_until("one", place)
            # Ctrl-E ends it, with the line it found to be typed on.
            # Editline keeps an Enter that does for the next key
            reader.type("\x05?")
            reader.read_until("typed 'alpha one?'", place)

    @pytest.mark.parametrize(
        ("comes", "shown"),
        [
            ("head", ["status after", "> typed"]),
            ("working", ["turn runs", "status before", "> typed"]),
            ("line", ["said meanwhile", "status before", "> typed"]),
            ("question", ["what about", "allow? typed"]),
        ],
    )
    def test_what_comes_before_readline_wrote_the_prompt_leaves_one(self, comes, shown):
        # Written before it, the prompt was put under it and readline
        # wrote its own after that one: "> > typed"
        environment = {**os.environ, "TERM": "xterm", "PYTHONPATH": str(ROOT)}
        command = [sys.executable, "-c", HELD_UP, comes]
        with contextlib.closing(Terminal(command, environment, PATIENCE)) as reader:
            reader.read_until("\x1b]0;came\x07")
            # The prompt is there by then, or a moment after
            reader.read_for(0.5)
            reader.type("typed")
            reader.read_until("typed")
            assert _screen(reader.text) == shown


def _screen(written: str) -> list[str]:
    """The rows a terminal of the width a chat is run at shows of what was
    written, those that hold something, each without the blanks at its
    end: what was erased is not among them."""
    screen = pyte.Screen(100, 60)
    # A line feed starts the next row, as the terminal of the pty had it
    screen.set_mode(pyte.modes.LNM)
    pyte.Stream(screen).feed(written)
    return [row.rstrip() for row in screen.display if row.strip()]


class HarnessTest:
    def test_a_command_that_cannot_be_run_at_a_terminal_ends_its_child(self):
        # The child is a copy of the worker: else it would go on with the
        # checks at the terminal it was given
        missing = str(ROOT / "no-such-command")
        with contextlib.closing(Terminal([missing], {}, PATIENCE)) as terminal:
            terminal.read_until(f"cannot run {missing}")
            terminal.read_to_the_end()
        assert "passed" not in terminal.text
