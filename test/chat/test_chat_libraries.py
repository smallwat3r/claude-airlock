#!/usr/bin/env python3
"""--line-mode: what each library a line is read with does, of what the
console goes by."""

from __future__ import annotations

import ctypes

from claude_airlock.chat.terminal import libraries
from claude_airlock.chat.terminal import screen as screens
from claude_airlock.chat.terminal.libraries import Editline, GnuReadline, Read

HEAD = "\x1b[1m[claude-x]\x1b[0m\n"


class LibrariesTest:
    def test_each_is_told_the_keys_in_its_own_way(self):
        gnu, editline = GnuReadline().bindings(), Editline().bindings()
        assert gnu[:2] == ["tab: complete", "set enable-bracketed-paste on"]
        assert len(gnu) == 2 + len(libraries.NEW_LINE_KEYS)
        assert editline[:2] == ["bind ^I rl_complete", "bind ^R em-inc-search-prev"]
        assert len(editline) == 2 + len(libraries.EDITLINE_NEW_LINE_KEYS)
        assert all(binding.startswith("bind -s ") for binding in editline[2:])

    def test_gnu_readline_writes_the_head_and_the_prompt_itself(self):
        gnu = GnuReadline()
        assert gnu.given(HEAD, "> ", "") == screens.uncounted(HEAD + "> ")
        assert gnu.written_before(HEAD, "> ", "", 80) == ""

    def test_editline_has_the_head_and_all_rows_but_the_last_written_for_it(self):
        editline = Editline()
        assert editline.given(HEAD, "> ", "") == "> "
        assert editline.written_before(HEAD, "> ", "", 80) == HEAD
        # Of a start of several rows, the last is its prompt, the others
        # are written as it would, a row to the edge with one of its own
        begun = "x" * 8 + "\nab"
        assert editline.given(HEAD, "> ", begun) == "ab"
        assert editline.written_before(HEAD, "> ", begun, 10) == (
            HEAD + "> " + "x" * 8 + " \r\n"
        )

    def test_a_line_read_keeps_what_it_was_begun_with(self):
        # Also of GNU readline where it calls no hook, and the start of
        # the line is the console's to keep
        assert GnuReadline().read("one\n", "two", "") == Read("one\ntwo")
        assert Editline().read("one\n", "two", "") == Read("one\ntwo")

    def test_a_key_of_a_new_line_ends_an_editline_line_that_goes_on(self):
        new_line = libraries.EDITLINE_NEW_LINE
        editline = Editline()
        # Within the line, a line break of it
        assert editline.read("", f"a{new_line}b", "") == Read("a\nb")
        # At its end, the line goes on, shown with the key as editline
        # shows it where the cursor is
        went_on = editline.read("x\n", "a", f"a{new_line}")
        assert went_on == Read("x\na", "x\na^M")
        # GNU readline has the key in the line as a line break, and Enter
        # alone ends it
        assert GnuReadline().read("", "a\nb", "a\nb\n") == Read("a\nb")

    def test_what_is_being_typed_is_as_the_screen_has_it(self):
        new_line = libraries.EDITLINE_NEW_LINE
        assert GnuReadline().shown_buffer(f"a{new_line}b") == f"a{new_line}b"
        editline = Editline()
        assert editline.shown_buffer(f"a{new_line}b") == "a^Mb"
        # The line entered before, kept until a key of the next is typed
        assert editline.shown_buffer("before\n") == ""
        assert editline.shown_buffer(f"before{new_line}") == ""

    def test_the_cursor_is_where_gnu_readline_says_in_bytes(self):
        assert GnuReadline(point=lambda: 3).before_cursor("été") == "ét"
        assert GnuReadline(point=lambda: 2).before_cursor("été") == "é"
        # Not half of a character
        assert GnuReadline(point=lambda: 1).before_cursor("été") == ""
        assert GnuReadline(point=None).before_cursor("abc") == "abc"
        # Editline does not keep it while a line is typed
        assert Editline().before_cursor("abc") == "abc"

    def test_only_gnu_readline_can_be_had_to_end_a_line(self):
        done = ctypes.c_int(0)
        assert GnuReadline(done=done).end_line()
        assert done.value == 1
        assert not GnuReadline(done=None).end_line()
        assert not Editline().end_line()

    def test_only_gnu_readline_waits_for_a_key_where_a_signal_ends_it(self):
        assert GnuReadline(waits=lambda: True).within_key()
        assert not GnuReadline(waits=None).within_key()
        assert not Editline().within_key()
        # Nor does this one where no line is read
        assert not libraries.this_library().within_key()

    def test_enter_at_the_edge_leaves_the_cursor_where_each_has_it(self):
        line = "x" * 8
        assert GnuReadline().erased_entered("> ", line, 10) == "\x1b[1A\r\x1b[J"
        assert Editline().erased_entered("> ", line, 10) == "\x1b[1A\x1b[1A\r\x1b[J"

    def test_this_python_reads_with_the_library_it_is_made_with(self):
        library = libraries.this_library()
        assert isinstance(library, Editline if libraries.EDITLINE else GnuReadline)
        assert library.keeps_start is libraries.EDITLINE
        assert library.calls_pre_input_hook is not libraries.EDITLINE
