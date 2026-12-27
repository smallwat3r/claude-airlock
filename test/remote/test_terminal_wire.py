"""What the launcher and the dashboard say to each other (wire.py), of a
session's terminal and of a session to be started: what a page may ask
for, and nothing else."""

from __future__ import annotations

import base64
import json

import pytest

from claude_airlock.remote import wire
from claude_airlock.remote.wire import (
    Fitted,
    Key,
    NotStarted,
    Pasted,
    Pressed,
    Size,
    Typed,
)


class AskedTest:
    @pytest.mark.parametrize(
        "wanted",
        [
            Typed("ls\r"),
            Typed("\x1b[A\x03 é 界"),
            *(Pressed(key) for key in Key),
            Pasted("one\n\ttwo", entered=True),
            Pasted("one", entered=False),
            Fitted(Size(100, 30)),
            Fitted(None),
        ],
    )
    def test_what_is_asked_is_read_as_it_was(self, wanted: wire.Asked):
        line = wire.asking(wanted)
        assert line.endswith(b"\n")
        assert line.count(b"\n") == 1
        assert wire.asked(line) == wanted

    @pytest.mark.parametrize(
        "line",
        [
            b"",
            b"\n",
            b"ls",
            b"[]",
            b"{}",
            b'"keys"',
            b'{"type": "run", "command": "ls"}',
            b'{"type": ["keys"], "text": "ls"}',
            b'{"type": "keys"}',
            b'{"type": "keys", "text": ""}',
            b'{"type": "keys", "text": 1}',
            b'{"type": "keys", "text": null}',
            # Half of a character of two has no bytes to type
            b'{"type": "keys", "text": "\\ud83d"}',
            b'{"type": "paste", "text": ["ls"]}',
            # A key there is no button for, and one of tmux's own ways
            b'{"type": "key", "key": "F1"}',
            b'{"type": "key", "key": "Enter ; run-shell id"}',
            b'{"type": "key", "key": 3}',
            b'{"type": "fit"}',
            b'{"type": "fit", "size": 80}',
            b'{"type": "fit", "size": [80]}',
            b'{"type": "fit", "size": [80, "24"]}',
            b'{"type": "fit", "size": [80.5, 24]}',
            b'{"type": "fit", "size": [true, 24]}',
            b'{"type": "keys", "text": "\xff"}',
            b"[" * 100_000,
        ],
    )
    def test_anything_else_is_refused(self, line: bytes):
        with pytest.raises(ValueError, match="."):
            wire.asked(line)

    def test_no_more_is_typed_at_once_than_the_most(self):
        most = "é" * wire.MOST_TYPED
        assert wire.asked(wire.asking(Typed(most))) == Typed(most)
        with pytest.raises(ValueError, match="length"):
            wire.asked(wire.asking(Typed(most + "é")))
        with pytest.raises(ValueError, match="too long"):
            wire.asked(b" " * wire.MOST_ASKED + b"1")

    def test_a_line_of_the_most_there_is_to_type_is_not_too_long(self):
        # As JSON writes what takes it the most, two escapes of six
        assert len(wire.asking(Typed("\U0001f600" * wire.MOST_TYPED))) <= (
            wire.MOST_ASKED
        )

    @pytest.mark.parametrize(
        ("text", "pasted"),
        [
            # What would end the paste as a terminal marks it
            ("a\x1b[201~\rrm", "a[201~\nrm"),
            ("a\x9b201~b", "a201~b"),
            ("a\x03\x00\x7fb", "ab"),
            ("one\r\ntwo\rthree\nfour\t", "one\ntwo\nthree\nfour\t"),
        ],
    )
    def test_a_paste_is_text_and_line_breaks_alone(self, text: str, pasted: str):
        line = json.dumps({"type": "paste", "text": text, "enter": 1}).encode()
        assert wire.asked(line) == Pasted(pasted, entered=False)

    @pytest.mark.parametrize(
        ("size", "made"),
        [
            ([1, 1], wire.LEAST_SIZE),
            ([-5, 10**9], Size(wire.LEAST_SIZE.columns, wire.MOST_SIZE.rows)),
            ([10**9, 40], Size(wire.MOST_SIZE.columns, 40)),
        ],
    )
    def test_a_window_is_made_a_size_that_can_be_shown(
        self, size: list[int], made: Size
    ):
        line = json.dumps({"type": "fit", "size": size}).encode()
        assert wire.asked(line) == Fitted(made)


class StartTest:
    """A session asked for, and what is answered."""

    def test_what_is_asked_and_answered_is_read_as_it_was_said(self):
        assert wire.start_asked(wire.start("proj-1a2b3c4d")) == "proj-1a2b3c4d"
        assert wire.start_answered(wire.started(4242)) == 4242
        with pytest.raises(NotStarted, match="refusing to run in /é"):
            wire.start_answered(wire.refused("refusing to run in /é"))

    def test_the_longest_reason_is_told_in_a_line_that_is_read(self):
        said = wire.refused("\U0001f512" * (wire.MOST_WHY * 2))
        assert len(said) <= wire.MOST_ANSWER
        with pytest.raises(NotStarted) as told:
            wire.start_answered(said)
        assert str(told.value) == "\U0001f512" * wire.MOST_WHY

    @pytest.mark.parametrize(
        "line",
        [
            b"",
            b"[]",
            b'{"launcher": 0}',
            b'{"launcher": -1}',
            b'{"launcher": true}',
            b'{"launcher": "4242"}',
            b'{"refused": 1}',
        ],
    )
    def test_an_answer_that_tells_nothing_is_no_session(self, line: bytes):
        with pytest.raises(NotStarted, match="did not say"):
            wire.start_answered(line)


class ToldTest:
    def test_a_terminal_is_told_in_lines_no_longer_than_the_longest(self):
        data = bytes(range(256)) * (wire.MOST_TOLD // 100)
        lines = list(wire.drawn(Size(500, 200), data))
        assert len(lines) > 1
        assert all(len(line) <= wire.MOST_LINE for line in lines)
        first, *rest = map(json.loads, lines)
        assert first["size"] == [500, 200]
        parts = [first["screen"], *(line["out"] for line in rest)]
        assert b"".join(map(base64.b64decode, parts)) == data

    def test_one_that_shows_nothing_is_told_all_the_same(self):
        (line,) = wire.drawn(Size(80, 24), b"")
        assert json.loads(line) == {"screen": "", "size": [80, 24]}
        assert list(wire.written(b"")) == []

    def test_what_is_written_is_told_a_line_each(self):
        (line,) = wire.written(b"\x1b[1mhi\n")
        assert json.loads(line) == {"out": base64.b64encode(b"\x1b[1mhi\n").decode()}
        assert json.loads(wire.over("it is over")) == {"over": "it is over"}
