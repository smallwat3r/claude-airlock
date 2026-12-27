#!/usr/bin/env python3
"""The check of the instructions Claude follows in a project, and of what
they import."""

from __future__ import annotations

import json
import unittest.mock

import pytest
from tamper_harness import TamperedTest, a_look

from claude_airlock.sandbox.check import bounded, tamper
from claude_airlock.sandbox.check import fingerprint as watched


class InstructionsTest(TamperedTest):
    def test_changed_instructions_are_reported(self):
        result = self.launch(
            session="echo x > CLAUDE.md; mkdir -p .claude/skills/s;"
            ' echo x > .claude/skills/s/SKILL.md; echo x > "$HOME/.claude/CLAUDE.md"'
        )
        for path in (
            self.project / "CLAUDE.md",
            self.project / ".claude" / "skills" / "s" / "SKILL.md",
            self.home / ".claude" / "CLAUDE.md",
        ):
            assert f"  {path}\n" in result.stderr

    def test_what_else_claude_follows_in_a_project_is_reported(
        self, subtests: pytest.Subtests
    ):
        for written in (
            "AGENTS.md",
            ".claude/AGENTS.md",
            ".claude/scheduled_tasks.json",
            ".claude/loop.md",
            ".claude/output-styles/terse.md",
            ".claude/workflows/release.js",
            ".claude/routines/nightly.md",
            ".claude/launch.json",
        ):
            with subtests.test(written=written):
                made = f'mkdir -p "$(dirname {written})" && echo x >> {written}'
                result = self.launch(session=made)
                assert f"  {self.project}/{written}\n" in result.stderr
        # Not what Claude Code notes for itself of the routines it ran
        noted = "mkdir -p .claude/routines/.state && date > .claude/routines/.state/ran"
        assert ".state" not in self.launch(session=noted).stderr

    def test_a_link_where_claude_code_notes_its_routines_hides_nothing(
        self, subtests: pytest.Subtests
    ):
        # Into a directory mounted next to the project, whose commands are
        # then listed where they are
        extra = self.home / "extra"
        commands = extra / ".claude" / "commands"
        commands.mkdir(parents=True)
        state = ".claude/routines/.state"
        for number, linked in enumerate((f"{state}/a", state)):
            with subtests.test(linked=linked):
                written = commands / f"deploy-{number}.md"
                made = (
                    f"rm -rf {state} && mkdir -p {state} && rm -rf {linked}"
                    f' && ln -s "{commands}" {linked} && echo x > "{written}"'
                )
                result = self.launch("--add-dir", str(extra), session=made)
                assert f"  {written}\n" in result.stderr

    def test_a_file_the_instructions_have_claude_read_is_reported(self):
        # Changing it changes what claude is told, with the CLAUDE.md as
        # it was: by an @ and its path, the file that names it too
        docs = self.project / "docs"
        docs.mkdir()
        (self.project / "CLAUDE.md").write_text(
            "Follow @docs/style.md, and mail me@example.org about @docs/none.md.\n"
        )
        (docs / "style.md").write_text("See also @more.md\n")
        (docs / "more.md").write_text("Tabs.\n")
        (docs / "other.md").write_text("Not named.\n")
        result = self.launch(
            session="echo x >> docs/more.md; echo x >> docs/style.md;"
            " echo x >> docs/other.md"
        )
        for changed in ("style.md", "more.md"):
            assert f"  {docs / changed}\n" in result.stderr
        assert "other.md" not in result.stderr
        assert "CLAUDE.md" not in result.stderr

    def test_a_file_a_rule_has_claude_read_is_reported(self):
        # Claude Code reads what the Markdown files of .claude/rules
        # import as it does what the CLAUDE.md does, from where each is
        rules, docs = self.project / ".claude" / "rules", self.project / "docs"
        for directory in (rules / "go", docs):
            directory.mkdir(parents=True)
        (rules / "style.md").write_text("@../../docs/tabs.md\n")
        (rules / "go" / "names.md").write_text("@../../../docs/names.md\n")
        (rules / "notes.txt").write_text("@../../docs/other.md\n")
        for name in ("tabs.md", "names.md", "other.md"):
            (docs / name).write_text("As it was.\n")
        result = self.launch(session="for f in docs/*; do echo x >> $f; done")
        for changed in ("tabs.md", "names.md"):
            assert f"  {docs / changed}\n" in result.stderr
        assert "other.md" not in result.stderr
        assert "style.md" not in result.stderr

    def test_instructions_that_name_each_other_hold_no_check(self):
        first, second = self.project / "CLAUDE.md", self.project / "second.md"
        first.write_text("@second.md\n")
        second.write_text("@CLAUDE.md and @second.md\n")
        found = watched.imported_files(str(first), a_look())
        assert found == bounded.Bounded([str(second)])

    def test_more_files_than_are_followed_from_instructions_are_said(self):
        # What a session has a file name pushed out what another one next
        # to it names, which a later session then wrote unsaid
        docs = self.project / "docs"
        docs.mkdir()
        instructions = self.project / "CLAUDE.md"
        instructions.write_text("@docs/guide.md\n@docs/index.md\n")
        (docs / "guide.md").write_text("@rules.md\n")
        (docs / "rules.md").write_text("Never push to main.\n")
        names = [f"n{number}.md" for number in range(5)]
        for name in names:
            (docs / name).touch()
        (docs / "index.md").write_text(" ".join(f"@{name}" for name in names))
        whole = [str(docs / name) for name in ("guide.md", "index.md", "rules.md")]

        def taken() -> dict[str, str]:
            return watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )

        every = watched.imported_files(str(instructions), a_look())
        assert every == bounded.Bounded([*whole, *(str(docs / n) for n in names)])
        assert bounded.left_out(taken()) == []
        # As many as are followed are all of them
        with unittest.mock.patch.object(watched, "MOST_IMPORTED", len(every.found)):
            assert not watched.imported_files(str(instructions), a_look()).cut
        with unittest.mock.patch.object(watched, "MOST_IMPORTED", 4):
            found = watched.imported_files(str(instructions), a_look())
            fingerprint = taken()
        # The nearest first
        assert found.found == [*whole, str(docs / names[0])]
        rest = f"{instructions}: imports more than 4 files, the rest"
        assert bounded.left_out(fingerprint) == [rest]
        # And of one too long to be read, what it names is not known
        (docs / "guide.md").write_text("x" * watched.SETTINGS_BYTES + " @rules.md\n")
        rest = f"{instructions}: imports a file of more than 1 MB, the rest"
        assert bounded.left_out(taken()) == [rest]

    def test_what_instructions_name_is_told_there_or_not(self):
        first, second = self.project / "CLAUDE.md", self.project / "second.md"
        first.write_text("@second.md and @gone.md, and @second.md again\n")
        second.write_text("@~/deep.md\n")
        home = str(self.home)
        named = list(watched.NamedImports([str(first)], home, a_look()))
        deep = str(self.home / "deep.md")
        # With what ends the sentence as a part of the name too
        gone = str(self.project / "gone.md")
        # Each with the file that names it
        assert named == [
            (str(second), True, str(first)),
            (f"{gone},", False, str(first)),
            (gone, False, str(first)),
            (deep, False, str(second)),
        ]
        found = watched.imported_files(str(first), a_look())
        assert found == bounded.Bounded([str(second)])

    # How an import can be written, with the file of the project that Claude
    # Code 2.1.354 read by it
    IMPORTS = (
        ("@docs/a.md", "docs/a.md"),
        ("See @docs/a.md.", "docs/a.md"),
        ("@docs/coding\\ standards.md", "docs/coding standards.md"),
        ("@docs/a.md\\ ", "docs/a.md"),
        ("@docs/a\\b.md", "docs/a"),
        ("@docs/a.md\\[x\\] then", "docs/a.md"),
        # Without a space at its end, and with what else is there
        ("@docs/a(1)\\ \\ ", "docs/a(1)"),
        # A bracket in the text of a link, with the backslash it needs
        ("[@docs/\\[id\\].md](https://example.org)", "docs/[id].md"),
        ("[**@docs/a\\]\\[b.md**][x]\n\n[x]: y", "docs/a][b.md"),
        ("[see @./\\[id\\]\\ b.md][x]\n\n[x]: y", "[id] b.md"),
        ("@docs/@acme/a.md", "docs/@acme/a.md"),
        ("@docs/a.md#tabs", "docs/a.md"),
        ("@docs/my_own_notes.md", "docs/my_own_notes.md"),
        # After what Markdown is written with, and up to it
        ("**@docs/a.md**", "docs/a.md"),
        ("**see @docs/a.md**", "docs/a.md"),
        ("_@docs/a.md_", "docs/a.md"),
        ("**x**@docs/a.md", "docs/a.md"),
        ("*x*@docs/a.md", "docs/a.md"),
        ("[x](https://example.org)@docs/a.md", "docs/a.md"),
        ("@docs/a.md![x](https://example.org)", "docs/a.md"),
        ("`x`@docs/a.md", "docs/a.md"),
        ("[@docs/a.md](https://example.org)", "docs/a.md"),
        ("x <b>@docs/a.md</b>", "docs/a.md"),
        ("\\*@docs/a.md", "docs/a.md"),
        (">@docs/a.md", "docs/a.md"),
        ("**@docs/b.md**@docs/a.md", "docs/a.md"),
        # The spaces of JavaScript, which are not those of Python
        ("x \ufeff@docs/a.md", "docs/a.md"),
        ("@docs/a.md\u3000then", "docs/a.md"),
        ("@docs/a\x1cb.md", "docs/a\x1cb.md"),
        ("@docs/a\x85b.md", "docs/a\x85b.md"),
        # Without the comments, and what is ahead of them that is no text
        ("@docs/<!-- x -->a.md", "docs/a.md"),
        ("<!-- x --> @docs/a\\<!-- y --> b.md", "docs/a b.md"),
        ("<!-- x --> @docs/<!-- y -->a.md <!-- z", "docs/a.md"),
    )
    # Of a whole file: Claude Code takes the front matter off as it finds
    # its end, on a line of its own or not, and the comments of each piece
    # of Markdown apart, whatever looks like the start or the end of one
    # ahead of it
    WHOLE = (
        "---\npaths: src/**\n---@{}\n",
        "\ufeff---\r\na: b---@{}\r\n",
        "Start with `x<!--`.\n\n<!-- c --> @<!-- b -->{}\n",
        "---\na: <!--\n---\n<!-- c -->@<!-- b -->{}\n",
        "- x<!--\n- <!-- c -->@<!-- b -->{}\n",
        "<!-- c\nd --> @<!-- b -->{} <!--\n",
        "<?x --> y<!-- ?><!-- c -->@<!-- b -->{}\n",
        "<![CDATA[ --> y<!-- ]]><!-- c -->@<!-- b -->{}\n",
        "---\na: --> x<!-- ---<!-- c -->@<!-- b -->{}\n",
        "<!-- c --> @<!-- b\\-->{}<!--\n",
    )

    def test_an_import_is_found_as_claude_code_finds_it(
        self, subtests: pytest.Subtests
    ):
        instructions = self.project / "CLAUDE.md"
        for text, name in self.IMPORTS:
            with subtests.test(text=text):
                file = self.project / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
                instructions.write_text(f"First.\n\n{text}\n")
                found = watched.imported_files(str(instructions), a_look())
                assert found == bounded.Bounded([str(file)])
                file.unlink()
        for text in self.WHOLE:
            with subtests.test(text=text):
                instructions.write_text(text.format("docs/a.md"))
                (self.project / "docs" / "a.md").touch()
                found = watched.imported_files(str(instructions), a_look())
                assert found.found == [str(self.project / "docs" / "a.md")]

    def test_what_comes_after_a_letter_is_no_import(self):
        instructions = self.project / "CLAUDE.md"
        instructions.write_text("me@example.org, 1@example.org and é@example.org\n")
        assert list(watched.NamedImports([str(instructions)], "/", a_look())) == []

    # Of every other letter a start of a path, or every one an end
    MANY_NAMES = ("*@", "_@", "*@a", "@a*", "@_")

    def test_a_file_that_spells_more_names_than_are_tried_is_said(
        self, subtests: pytest.Subtests
    ):
        # Each start with each end after it: some kilobytes of those were
        # the work of the whole check, and a megabyte some hours of it.
        # What is written as ever next to them is followed all the same
        instructions, rules = self.project / "CLAUDE.md", self.project / "rules.md"
        rules.write_text("@tabs.md\n")
        (self.project / "tabs.md").touch()
        for part in self.MANY_NAMES:
            for size in (8000, 500_000):
                with subtests.test(part=part, size=size):
                    word = part * (size // len(part))
                    instructions.write_text(f"{word}\n@rules.md\n")
                    look = a_look()
                    found = watched.imported_files(str(instructions), look.imports)
                    assert found == bounded.Bounded(
                        [str(rules), str(self.project / "tabs.md")],
                        f"{instructions}: imports a file with more names in it than"
                        " are tried, the rest",
                    )
                    assert look.imports.going()

    def test_a_name_a_file_repeats_is_work_each_time(self):
        # There is no path to try for the second one on, but a megabyte of
        # them, read by each link to it, is half a minute gone
        (self.project / "CLAUDE.md").write_text("@x.md " * 2000)
        (self.project / "x.md").touch()
        with unittest.mock.patch.object(bounded, "MOST_IMPORT_STEPS", 1000):
            taken = watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        assert str(self.project / "x.md") in taken
        spent = "what instructions import, past its limit of 1,000 steps, the rest"
        assert bounded.left_out(taken) == [spent]

    def test_a_line_of_more_comments_in_imports_than_are_read_is_said(self):
        # Each is read to the end of the line, for where its path ends
        instructions = self.project / "CLAUDE.md"
        instructions.write_text("@docs/<!-- c -->n.md " * 5000 + "\n@rules.md\n")
        (self.project / "rules.md").touch()
        found = watched.imported_files(str(instructions), a_look())
        assert found == bounded.Bounded(
            [str(self.project / "rules.md")],
            f"{instructions}: imports a file with more names in it than are tried,"
            " the rest",
        )

    # A comment after an import and one within it, on a line as long as a
    # paragraph is, with no space in it or some
    LONG_LINES = (
        f"**@docs/a.md**<!-- c -->{'規則を読む。' * 2000}\n",
        f"@docs/a.md<!-- c --> {'and so on ' * 2000}\n",
        f"@docs/<!-- {'c' * 20_000} -->a.md\n",
    )

    def test_an_import_on_a_long_line_is_followed_whole(
        self, subtests: pytest.Subtests
    ):
        instructions, file = self.project / "CLAUDE.md", self.project / "docs" / "a.md"
        file.parent.mkdir()
        file.touch()
        for text in self.LONG_LINES:
            with subtests.test(text=text[:30]):
                instructions.write_text(text)
                found = watched.imported_files(str(instructions), a_look())
                assert found == bounded.Bounded([str(file)])

    def test_what_instructions_import_takes_no_work_from_the_rest_of_the_check(self):
        # As many links to one file of such names as spend all there is
        # for imports, and a hook with its script to be found after them
        spelt = self.project / "CLAUDE.md"
        spelt.write_text("@a*b*c*d " * 1000)
        for name in ("CLAUDE.local.md", "AGENTS.md"):
            (self.project / name).symlink_to(spelt)
        script, skill = self.project / "stop.sh", self.project / ".claude/skills/x.md"
        skill.parent.mkdir(parents=True)
        hook = {"type": "command", "command": "./stop.sh"}
        settings = {"hooks": {"Stop": [{"hooks": [hook]}]}}
        (self.project / ".claude/settings.json").write_text(json.dumps(settings))
        makefile = self.project / "app" / "Makefile"
        makefile.parent.mkdir()
        for file in (script, skill, makefile):
            file.write_text("true\n")
        with unittest.mock.patch.object(bounded, "MOST_IMPORT_STEPS", 5000):
            check = tamper.HostCheck.take([str(self.project)], "", [], "")
        assert {str(script), str(skill)} <= check.before.keys()
        assert check.build is not None
        assert str(makefile) in check.build
        spent = "what instructions import, past its limit of 5,000 steps, the rest"
        assert bounded.left_out(check.before) == [spent]
        with unittest.mock.patch.object(bounded, "MOST_IMPORT_BYTES", 10_000):
            taken = watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )
        spent = "what instructions import, past its limit of 10,000 bytes, the rest"
        assert bounded.left_out(taken) == [spent]
        assert str(skill) in taken

    # Two dozen imports in one word, as a list of them without spaces is
    LISTS = (
        ("、", "**@docs/{}.md**"),
        (",", "[@docs/{}.md](docs/{}.md)"),
        ("", "_@docs/{}.md_"),
        ("と", "`tabs`@docs/{}.md#top"),
    )

    def test_imports_with_no_space_between_them_are_all_followed(
        self, subtests: pytest.Subtests
    ):
        docs = self.project / "docs"
        docs.mkdir()
        instructions = self.project / "CLAUDE.md"
        names = [f"n{number}" for number in range(24)]
        for name in names:
            (docs / f"{name}.md").touch()
        for between, line in self.LISTS:
            with subtests.test(line=line):
                imports = between.join(line.replace("{}", name) for name in names)
                instructions.write_text(f"必読：{imports}。\n")
                found = watched.imported_files(str(instructions), a_look())
                assert found == bounded.Bounded([str(docs / f"{n}.md") for n in names])

    def test_what_linked_instructions_import_is_found_where_they_lead(self):
        # Claude Code takes a relative path from there, and one file is
        # often the instructions of several tools. Not an agents.md: where
        # case is folded that is the AGENTS.md of docs, and what it imports
        # is said with what is below the top of the project too
        docs, rules = self.project / "docs", self.project / ".claude" / "rules"
        rules.mkdir(parents=True)
        docs.mkdir()
        for name, text in (("shared", "@style.md"), ("rule", "@../docs/tabs.md")):
            (docs / f"{name}.md").write_text(text)
        for name in ("style.md", "tabs.md"):
            (docs / name).write_text("As it was.\n")
        (self.project / "CLAUDE.md").symlink_to("docs/shared.md")
        (rules / "rule.md").symlink_to("../../docs/rule.md")
        result = self.launch(
            session="for f in style tabs; do echo x >> docs/$f.md; done"
        )
        for name in ("style.md", "tabs.md"):
            assert result.stderr.count(f"  {docs / name}\n") == 1

    def test_what_a_file_of_two_names_imports_is_found_by_each(self):
        # Claude Code follows the one next to where the link leads, and the
        # other is the same file (a hard link) in another place
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "agents.md").write_text("@style.md\n")
        (docs / "style.md").write_text("@more.md\n")
        (docs / "more.md").touch()
        (self.project / "style.md").hardlink_to(docs / "style.md")
        instructions = self.project / "CLAUDE.md"
        instructions.symlink_to("docs/agents.md")
        found = watched.imported_files(str(instructions), a_look())
        named = [self.project / "style.md", docs / "style.md", docs / "more.md"]
        assert found.found == [str(file) for file in named]

    def test_linked_instructions_can_import_a_name_no_file_has(self):
        # As a session can write it for the launches after it
        (self.project / "docs").mkdir()
        shared = self.project / "docs" / "shared.md"
        shared.write_text("@a\0b.md and @tabs.md\n")
        (self.project / "docs" / "tabs.md").touch()
        (self.project / "CLAUDE.md").symlink_to("docs/shared.md")
        result = self.launch(session="echo x >> docs/tabs.md")
        assert result.stderr.count(f"  {self.project / 'docs' / 'tabs.md'}\n") == 1

    def test_two_names_that_are_one_path_beside_a_link_are_two_where_it_leads(self):
        docs, claude = self.project / "docs", self.project / ".claude"
        docs.mkdir()
        claude.mkdir()
        (docs / "agents.md").write_text("@../.claude/style.md and @style.md\n")
        (docs / "style.md").touch()
        (claude / "CLAUDE.md").symlink_to("../docs/agents.md")
        found = watched.imported_files(str(claude / "CLAUDE.md"), a_look())
        assert found.found == [str(docs / "style.md")]

    def test_each_part_of_where_an_import_leads_is_work(self):
        # Every one is looked at for a link: a few names down a thousand
        # directories were minutes of it
        docs, deep = self.project / "docs", "d/" * 100
        for directory in (docs, self.project):
            (directory / deep).mkdir(parents=True)
            for number in range(20):
                (directory / deep / f"n{number}.md").touch()
        every = " ".join(f"@{deep}n{number}.md" for number in range(20))
        (docs / "agents.md").write_text(every)
        (self.project / "CLAUDE.md").symlink_to("docs/agents.md")
        with unittest.mock.patch.object(bounded, "MOST_IMPORT_STEPS", 2000):
            look = a_look().imports
        found = watched.imported_files(str(self.project / "CLAUDE.md"), look)
        assert 2 <= len(found.found) < 20
        assert not look.going()

    def test_what_is_imported_through_a_linked_directory_is_found_once(self):
        docs, link = self.project / "docs", self.project / "link"
        docs.mkdir()
        (docs / "agents.md").write_text("@style.md, @../top.md and @../other/x.md")
        (docs / "style.md").touch()
        other = self.project / "deep" / "other"
        other.mkdir(parents=True)
        (self.project / "top.md").touch()
        (other / "x.md").touch()
        linked = self.project / "deep" / "link"
        linked.symlink_to("../docs")
        link.symlink_to("docs")
        found = watched.imported_files(str(link / "agents.md"), a_look())
        assert found.found == [str(link / "style.md"), str(self.project / "top.md")]
        # The way it is named, and from where it leads, each its own file
        found = watched.imported_files(str(linked / "agents.md"), a_look())
        assert found.found == [
            str(linked / "style.md"),
            str(self.project / "top.md"),
            str(other / "x.md"),
        ]

    def test_what_comes_after_a_mark_that_is_not_of_markdown_is_no_import(self):
        instructions = self.project / "CLAUDE.md"
        instructions.write_text(
            'https://example.org/@ann/post.md, file=@notes.md, "@lib/x.md",'
            " (@notes.md) and \\@notes.md\n"
        )
        assert list(watched.NamedImports([str(instructions)], "/", a_look())) == []

    def test_what_the_rules_of_a_project_name_is_read_once(self):
        rules, docs = self.project / ".claude" / "rules", self.project / "docs"
        for directory in (rules, docs):
            directory.mkdir(parents=True)
        for number in range(3):
            (docs / f"n{number}.md").touch()
            every = " ".join(f"@../../docs/n{n}.md" for n in range(number + 1))
            (rules / f"r{number}.md").write_text(every)
        named = [str(docs / f"n{number}.md") for number in range(3)]

        def taken() -> dict[str, str]:
            return watched.host_exec_fingerprint(
                [str(self.project)], work=bounded.check_budget()
            )

        opened = unittest.mock.Mock(wraps=watched.read_plain)
        with unittest.mock.patch.object(watched, "read_plain", opened):
            fingerprint = taken()
        assert set(named) <= fingerprint.keys()
        assert bounded.left_out(fingerprint) == []
        read = [call.args[0] for call in opened.call_args_list]
        assert [read.count(path) for path in named] == [1, 1, 1]
        # And no more than so many of all of them together
        with unittest.mock.patch.object(watched, "MOST_IMPORTED_OF_TREE", 2):
            fingerprint = taken()
        assert [path in fingerprint for path in named] == [True, True, False]
        rest = f"{rules}: imports more than 2 files, the rest"
        assert bounded.left_out(fingerprint) == [rest]
