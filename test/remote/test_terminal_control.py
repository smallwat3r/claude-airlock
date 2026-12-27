"""What tmux tells a client in its control mode, and the commands it is
given for the terminal of a pane (control.py)."""

from __future__ import annotations

import pytest

from claude_airlock.remote import control
from claude_airlock.remote.control import (
    Answered,
    Left,
    Notices,
    Paused,
    Resized,
    Shown,
    Written,
)
from claude_airlock.remote.wire import Key, Size

PANE = "%3"
MARK = "4f" * 16


def told(*lines: bytes) -> list[control.Notice]:
    return list(Notices().feed(b"".join(line + b"\n" for line in lines)))


class NoticesTest:
    def test_what_a_program_wrote_is_as_it_wrote_it(self):
        assert told(
            rb"%output %3 \033[1mhi\033[0m \134 caf" + "é".encode() + rb"\015\012",
            rb"%extended-output %3 12 : a : b\011",
        ) == [
            Written("%3", b"\x1b[1mhi\x1b[0m \\ caf\xc3\xa9\r\n"),
            Written("%3", b"a : b\t"),
        ]

    def test_what_else_happens_is_told(self):
        assert told(
            b"%layout-change @0 b25d,80x24,0,0,0 b25d,80x24,0,0,0 *",
            b"%pause %3",
            b"%exit server exited",
        ) == [Resized(), Paused("%3"), Left()]

    def test_what_says_nothing_of_the_terminal_is_passed_over(self):
        assert told(b"%session-changed $0 main", b"%window-add @1", b"", b"%x") == []

    def test_an_answer_has_its_lines_and_whether_tmux_did_it(self):
        assert told(
            b"%begin 1766000000 7 1",
            b"one",
            b"",
            b"%end 1766000000 7 1",
            b"%begin 1766000000 8 1",
            b"no such buffer",
            b"%error 1766000000 8 1",
        ) == [Answered(True, (b"one", b"")), Answered(False, (b"no such buffer",))]

    def test_a_session_cannot_end_the_answer_it_is_shown_in(self):
        # A screen can hold what looks like any of tmux's lines
        shown = (b"%end 1766000000 6 1", b"%end", b"%output %3 x", b"%exit")
        begun = b"1766000000 7 1"
        assert told(b"%begin " + begun, *shown, b"%end " + begun) == [
            Answered(True, shown)
        ]

    def test_read_the_same_however_it_comes(self):
        given = rb"%output %3 a\033b" + b"\n%begin 1 2 1\nx\n%end 1 2 1\n%exit\n"
        notices = Notices()
        apart = [
            notice
            for at in range(len(given))
            for notice in notices.feed(given[at : at + 1])
        ]
        assert apart == list(Notices().feed(given))
        assert len(apart) == 3


class CommandsTest:
    def test_each_leaves_the_mode_the_pane_is_in_first(self):
        # A key sent to a pane in a mode is one of tmux's: what the user's
        # config binds to it is run, on the host
        commands = [
            *control.typing(PANE, "a" * 2000),
            *(control.pressing(PANE, key) for key in Key),
            control.pasting(PANE, "airlock-1"),
        ]
        for command in commands:
            assert command.startswith(b"copy-mode -q -t '%3' ; ")
            assert command.count(b"\n") == 1
            assert command.endswith(b"\n")

    @pytest.mark.parametrize(
        "text",
        ["; kill-server\n", "'\"$(id) #{pane_id} \\", "\x02:run-shell id\r", "é"],
    )
    def test_no_letter_that_is_typed_is_in_a_command(self, text: str):
        (command,) = control.typing(PANE, text)
        typed = command.decode().split(" -H ")[1].split()
        assert bytes(int(one, 16) for one in typed) == text.encode()
        assert all(len(one) == 2 for one in typed)

    def test_a_long_text_is_typed_a_part_at_a_time(self):
        text = "é" * 1000
        commands = list(control.typing(PANE, text))
        parts = [command.decode().split(" -H ")[1].split() for command in commands]
        assert max(map(len, parts)) == control.TYPED_AT_ONCE
        assert bytes(int(one, 16) for part in parts for one in part).decode() == text


def an_answer(**said: int) -> Answered:
    """The first answer to showing, of a pane of 10 by 3."""
    given = {"pane_width": 10, "pane_height": 3, "cursor_flag": 1, **said}
    # As showing asks for them
    names = control.showing(PANE, MARK).decode().split("'")[3].split()[1:]
    values = [given.get(name[2:-1], 0) for name in names]
    return Answered(True, (f"{MARK} {' '.join(map(str, values))}".encode(),))


class ShownTest:
    def test_another_answer_is_not_the_first_to_it(self):
        assert Shown.asked(an_answer(), MARK) is not None
        assert Shown.asked(an_answer(), "00" * 16) is None
        assert Shown.asked(Answered(True, ()), MARK) is None
        assert Shown.asked(Answered(True, (f"{MARK} 80 24".encode(),)), MARK) is None
        ((line,),) = [an_answer().lines]
        assert Shown.asked(Answered(False, (line,)), MARK) is None

    def test_what_an_earlier_tmux_does_not_know_is_not_so(self):
        ((line,),) = [an_answer().lines]
        short = line[: line.rindex(b" ") + 1]
        shown = Shown.asked(Answered(True, (short,)), MARK)
        assert shown is not None
        assert shown.said["mouse_sgr_flag"] == 0

    def test_drawn_with_its_history_and_its_cursor(self):
        shown = Shown.asked(an_answer(cursor_x=2, cursor_y=1), MARK)
        assert shown is not None
        assert shown.size == Size(10, 3)
        drawn = shown.drawn((b"old", b"older", b"one", b"> ", b""))
        assert drawn == b"old\r\nolder\r\none\r\n> \r\n\x1b[0m\x1b[2;3H"

    def test_drawn_in_the_modes_its_program_asked_for(self):
        shown = Shown.asked(
            an_answer(cursor_flag=0, alternate_on=1, keypad_cursor_flag=1), MARK
        )
        assert shown is not None
        drawn = shown.drawn((b"before", b"a", b"b", b"c"))
        assert drawn == (
            b"before\r\n\x1b[?1049h\x1b[Ha\r\nb\r\nc\x1b[0m\x1b[?1h\x1b[?25l\x1b[1;1H"
        )

    def test_the_latest_of_a_long_history_is_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(control, "MOST_HISTORY", 10)
        shown = Shown.asked(an_answer(), MARK)
        assert shown is not None
        drawn = shown.drawn((b"first", b"abc", b"def", b"1", b"2", b"3"))
        assert drawn.startswith(b"abc\r\ndef\r\n1\r\n2\r\n3")
