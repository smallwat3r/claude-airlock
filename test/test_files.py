#!/usr/bin/env python3
"""The launcher's own files: written whole, locked between launchers, and
what a session can write read without trusting it."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
import resource
import signal
import threading
import time
import unittest.mock
from collections.abc import Iterator
from pathlib import Path
from typing import Self

import pytest
from harness import LauncherTest

from claude_airlock import background, files, paths


@contextlib.contextmanager
def file_size_limit(most: int) -> Iterator[None]:
    """No file is written past so many bytes for as long as the block
    lasts, as on a disk that fills: a write that goes past it is cut
    short there, and the next one fails."""
    held = resource.getrlimit(resource.RLIMIT_FSIZE)
    signalled = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (most, held[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, held)
        signal.signal(signal.SIGXFSZ, signalled)


class Pieces(io.BytesIO):
    """A file that keeps how much each read of a line gave."""

    def __init__(self, content: bytes) -> None:
        super().__init__(content)
        self.taken: list[int] = []

    def readline(self, size: int | None = -1) -> bytes:
        line = super().readline(size)
        self.taken.append(len(line))
        return line


class Sparse(Pieces):
    """A file with holes, as a system that tells where they are has it:
    each from its start to its end, where it reads as nothing but zeros.
    Where data goes on from a hole, and where the next one starts, the
    end of the file when none does."""

    def __init__(self, content: bytes, *holes: tuple[int, int]) -> None:
        super().__init__(content)
        self.holes = sorted(holes)

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence not in (files.SEEK_DATA, files.SEEK_HOLE):
            return super().seek(offset, whence)
        size = len(self.getbuffer())
        if offset >= size:
            raise OSError(errno.ENXIO, "No such device or address")
        inside = [(start, end) for start, end in self.holes if start <= offset < end]
        if whence == files.SEEK_HOLE:
            later = [start for start, _ in self.holes if start > offset]
            return super().seek(offset if inside else min([*later, size]))
        if inside:
            offset = inside[0][1]
            if offset >= size:
                raise OSError(errno.ENXIO, "No such device or address")
        return super().seek(offset)


class FilesTest(LauncherTest):
    def test_a_line_too_long_to_take_is_not_read_through_its_holes(self):
        hole = bytes(100_000)
        tail = b"y\n" + b'{"after": 1}\n'
        sparse = Sparse(b'{"a": 1}\n' + b"x" * 50 + hole + tail, (59, 100_059))
        assert list(files.bounded_lines(sparse, 30)) == [
            b'{"a": 1}\n',
            None,
            b'{"after": 1}\n',
        ]
        # The hole was not read, the data after it was
        assert sum(sparse.taken) < 200
        # Nor one that goes on to the end
        sparse = Sparse(b"x" * 50 + hole, (50, 100_050))
        assert list(files.bounded_lines(sparse, 30)) == [None]
        assert sum(sparse.taken) < 100
        # Where holes cannot be told, the line is read through
        with unittest.mock.patch.object(files, "SEEK_DATA", -1):
            dense = Pieces(b"x" * 50 + hole + tail)
            assert list(files.bounded_lines(dense, 30))[-1] == b'{"after": 1}\n'

    def test_a_line_with_a_hole_is_read_as_none_whatever_its_length(self):
        # Shorter than a line may be, as digested_lines has it: a line
        # Claude Code never writes, and the hole is not read as zeros
        line = b'{"a": 1}\n'
        holed = b'{"b": "' + bytes(1000) + b'"}\n'
        sparse = Sparse(line + holed + line, (16, 1016))
        assert list(files.bounded_lines(sparse, 2000)) == [line, None, line]
        assert sum(sparse.taken) < 100
        sparse = Sparse(line + holed + line, (16, 1016))
        found = [held for _, held in files.digested_lines(sparse, 2000)]
        assert found == [line, None, line]
        # And a last one without its end, a hole to the end of the file
        sparse = Sparse(line + b"x" + bytes(1000), (10, 1010))
        assert list(files.bounded_lines(sparse, 2000)) == [line, None]
        # Nor is a pipe asked where a hole is, it has none
        read, write = os.pipe()
        with os.fdopen(write, "wb") as written:
            written.write(holed + b"last")
        with os.fdopen(read, "rb") as piped:
            assert list(files.bounded_lines(piped, 2000)) == [holed, b"last"]

    def test_a_file_is_written_whole_and_for_the_user_alone(self):
        file = self.work / "record"
        for content in ("one", b"two"):
            assert files.write_whole(str(file), content, durable=True)
            assert list(self.work.glob("record*")) == [file]
        assert file.read_bytes() == b"two"
        assert file.stat().st_mode & 511 == 384

    def test_a_file_that_is_there_can_be_left_as_it_is(self):
        file = self.work / "record"
        assert files.write_whole(str(file), "first", replace=False)
        assert not files.write_whole(str(file), "second", replace=False)
        assert file.read_text() == "first"
        assert list(self.work.glob("record*")) == [file]

    def test_a_record_keeps_its_latest_lines(self):
        record = self.work / "state" / "record.jsonl"
        for number in range(5):
            files.append_kept(str(record), str(number), 3)
        assert record.read_text() == "2\n3\n4\n"
        assert list(record.parent.iterdir()) == [record]
        assert record.stat().st_mode & 511 == 384

    def test_a_tree_is_opened_up_without_following_a_link(self):
        top = self.work / "drop"
        (top / "a" / "b").mkdir(parents=True)
        for closed in (top / "a" / "b", top / "a", top):
            closed.chmod(0)
            self.cleanup.callback(closed.chmod, 0o700)
        files.open_up(str(top), 100)
        for opened in (top, top / "a", top / "a" / "b"):
            assert opened.stat().st_mode & 0o777 == 0o700
        # Listed as a directory, then a link in its place: what it leads
        # to is not opened up, nor anything in it
        elsewhere = self.work / "elsewhere"
        (elsewhere / "b").mkdir(parents=True)
        for kept in (elsewhere / "b", elsewhere):
            kept.chmod(0o500)
            self.cleanup.callback(kept.chmod, 0o700)
        (top / "c").mkdir()
        listed = files._subdirectories

        def swapped(directory: int, most: int) -> list[str]:
            names = listed(directory, most)
            if "c" in names:
                (top / "c").rename(top / "moved")
                (top / "c").symlink_to(elsewhere)
            return names

        with unittest.mock.patch.object(files, "_subdirectories", swapped):
            files.open_up(str(top), 100)
        assert elsewhere.stat().st_mode & 0o777 == 0o500
        assert (elsewhere / "b").stat().st_mode & 0o777 == 0o500

    def test_a_link_into_a_directory_is_in_it(self):
        inner = self.project / "inner"
        inner.mkdir()
        link = self.home / "link"
        link.symlink_to(inner)
        assert paths.leads_under(str(inner / "x"), str(self.project))
        assert paths.leads_under(str(link / "x"), str(self.project))
        # A directory reached through a link the same
        assert paths.leads_under(str(inner / "x"), str(link))
        assert not paths.leads_under(str(self.project), str(self.project))
        assert not paths.leads_under(str(self.home / "other"), str(self.project))

    def test_the_end_of_a_file_is_read_in_whole_lines(self):
        file = self.work / "lines"
        file.write_bytes(b"first\nsecond\nthird\n")
        with open(file, "rb") as read:
            # Starting in the middle of the second: it is not read
            assert list(files.last_lines(read, 9)) == [b"third\n"]
        with open(file, "rb") as read:
            assert list(files.last_lines(read, 100)) == [
                b"first\n",
                b"second\n",
                b"third\n",
            ]
        with open(file, "rb") as read:
            # A line too long is passed over as bounded_lines has it
            assert list(files.last_lines(read, 100, longest=5)) == [
                b"first\n",
                None,
                b"third\n",
            ]

    def test_a_record_that_cannot_be_cut_short_is_left_whole(self):
        record = self.work / "state" / "record.jsonl"
        for number in range(3):
            files.append_kept(str(record), str(number), 3)
        # A full disk as the lines that stay are written
        full = OSError(errno.ENOSPC, "No space left on device")
        with (
            unittest.mock.patch.object(files.os, "replace", side_effect=full),
            pytest.raises(OSError, match="No space"),
        ):
            files.append_kept(str(record), "3", 3)
        assert record.read_text() == "0\n1\n2\n3\n"
        assert list(record.parent.iterdir()) == [record]
        files.append_kept(str(record), "4", 3)
        assert record.read_text() == "2\n3\n4\n"

    def test_a_line_that_could_not_all_be_written_leaves_nothing_of_it(self):
        record = self.work / "state" / "record.jsonl"
        for number in range(2):
            files.append_kept(str(record), str(number), 9)
        # Room for the start of the line alone, as on a disk that fills
        with (
            file_size_limit(record.stat().st_size + 4),
            pytest.raises(OSError, match="too large"),
        ):
            files.append_kept(str(record), '{"name": "cut"}', 9)
        assert record.read_text() == "0\n1\n"
        files.append_kept(str(record), "2", 9)
        assert record.read_text() == "0\n1\n2\n"

    def test_a_line_is_not_glued_to_half_of_one(self):
        record = self.work / "state" / "record.jsonl"
        files.append_kept(str(record), "0", 9)
        # As a launcher killed while it wrote leaves it
        with open(record, "a", encoding="utf-8") as cut:
            cut.write('{"name": "c')
        files.append_kept(str(record), '{"name": "whole"}', 9)
        assert record.read_text().splitlines() == [
            "0",
            '{"name": "c',
            '{"name": "whole"}',
        ]

    def test_a_record_given_anothers_place_is_not_the_one_locked(self):
        record = self.work / "state" / "record.jsonl"
        files.append_kept(str(record), "0", 1)
        with files.open_locked(record, "a+") as held:
            waiting = threading.Thread(
                target=files.append_kept, args=(str(record), "2", 9)
            )
            waiting.start()
            time.sleep(0.2)
            # As append_kept does past its lines, under the lock
            files.write_whole(str(record), "1\n")
            assert held.fileno()
        waiting.join(10)
        assert record.read_text() == "1\n2\n"

    def test_work_that_fails_next_to_a_session_is_said(self, capsys):
        def keep_copying(_stop: threading.Event) -> None:
            raise ValueError("odd")

        def kept_up(stop: threading.Event) -> None:
            stop.wait()

        with background.in_background(keep_copying), background.in_background(kept_up):
            pass
        said = capsys.readouterr().err
        assert "FAILED (keep copying)" in said
        assert "ValueError('odd')" in said
        assert "kept up" not in said

    def test_a_lock_is_held_until_it_is_let_go_of(self):
        path = str(self.work / "lock")
        held = files.try_lock_file(path)
        assert held is not None
        assert files.try_lock_file(path) is None
        os.close(held)
        shared = [files.lock_file(path, shared=True) for _ in range(2)]
        # Shared among those who ask for it so, and with no one else
        assert files.try_lock_file(path) is None
        for descriptor in shared:
            os.close(descriptor)
        again = files.try_lock_file(path)
        assert again is not None
        os.close(again)

    def test_only_a_plain_file_is_opened(self):
        plain = self.work / "plain"
        plain.write_text("x")
        (self.work / "link").symlink_to(plain)
        os.mkfifo(self.work / "pipe")
        with files.open_plain(plain) as file:
            assert file.read() == b"x"
        for name in ("link", "pipe", "missing", "bin"):
            assert files.open_plain(self.work / name) is None, name

    def test_what_cannot_be_opened_is_told_from_what_is_not_there(self):
        top = self.work / "top"
        directory = top / "a" / "b"
        directory.mkdir(parents=True)
        plain = directory / "plain"
        plain.write_text("x")
        os.mkfifo(directory / "pipe")
        (directory / "link").symlink_to(plain)
        unopened = files.Unopened
        found = {
            name: files.plain_below(top, directory / name)
            for name in ("missing", "pipe", "link")
        }
        assert found == {
            "missing": unopened.GONE,
            "pipe": unopened.OTHER,
            "link": unopened.LINK,
        }
        assert files.plain_below(top, directory) is unopened.OTHER
        assert files.opened_below(top, plain) is unopened.OTHER
        # Closed, the file or a directory on its way
        self.cleanup.callback(directory.chmod, 0o700)
        for closed, mode in ((plain, 0o200), (directory, 0o300), (directory, 0o600)):
            closed.chmod(mode)
            assert files.plain_below(top, plain) is unopened.CLOSED
            closed.chmod(0o700 if closed is directory else 0o600)
        # A link in the place of a directory on the way, which leads to
        # what is there on the host too
        (top / "a").rename(top / "moved")
        (top / "a").symlink_to(top / "moved")
        assert files.plain_below(top, plain) is unopened.LINK
        assert files.opened_below(top, directory) is unopened.LINK
        assert files.plain_or_why(top / "a" / "b" / "plain").read() == b"x"

    def test_the_read_right_is_given_back_never_through_a_link(self):
        top = self.work / "top"
        directory = top / "a"
        directory.mkdir(parents=True)
        plain = directory / "plain"
        plain.write_text("x")
        self.cleanup.callback(directory.chmod, 0o700)
        for closed, mode in ((plain, 0o200), (directory, 0o300), (directory, 0o600)):
            closed.chmod(mode)
            with files.plain_below(top, plain, give_back=True) as file:
                assert file.read() == b"x"
            assert closed.stat().st_mode & 0o777 == (
                mode | 0o500 if closed is directory else 0o600
            )
        directory.chmod(0o000)
        opened = files.opened_below(top, directory, give_back=True)
        assert isinstance(opened, int)
        os.close(opened)
        assert directory.stat().st_mode & 0o777 == 0o500
        directory.chmod(0o700)
        # Not what a link leads to, in the place of the file or of a
        # directory on its way
        elsewhere = self.work / "elsewhere"
        elsewhere.mkdir()
        kept = elsewhere / "kept"
        kept.write_text("y")
        kept.chmod(0o200)
        self.cleanup.callback(kept.chmod, 0o600)
        (directory / "link").symlink_to(kept)
        found = files.plain_below(top, directory / "link", give_back=True)
        assert found is files.Unopened.LINK
        (top / "b").symlink_to(elsewhere)
        found = files.plain_below(top, top / "b" / "kept", give_back=True)
        assert found is files.Unopened.LINK
        assert kept.stat().st_mode & 0o777 == 0o200
        # Nor the directory gone from, the user's own
        top.chmod(0o300)
        self.cleanup.callback(top.chmod, 0o700)
        assert (
            files.opened_below(top, directory, give_back=True) is files.Unopened.CLOSED
        )
        assert top.stat().st_mode & 0o777 == 0o300

    def test_a_line_too_long_to_hold_still_has_what_stands_for_it(self):
        lines = [
            b"short\n",
            b"x" * 5000 + b"\n",
            # As long as a line may be, with its end
            b"y" * 1000 + b"\n",
            b"\n",
            b"z" * 3000,
        ]
        read = Pieces(b"".join(lines))
        with unittest.mock.patch.object(files, "PIECE", 64):
            found = list(files.digested_lines(read, 1000))
        # Not the last one, which has no end
        assert [line for _, line in found] == [lines[0], None, lines[2], lines[3]]
        assert [digest for digest, _ in found] == [
            hashlib.sha256(line).digest() for line in lines[:4]
        ]
        # Never more of a line at a time than may be held of one
        assert max(read.taken) == 1001

    def test_what_stands_for_a_line_is_had_without_reading_its_holes(self):
        # A line then a hole to the end, as truncate -s 16T leaves it
        line = b'{"a": 1}\n'
        sparse = Sparse(line + b"x" + bytes(100_000), (10, 100_010))
        assert list(files.digested_lines(sparse, 1000)) == [
            (hashlib.sha256(line).digest(), line)
        ]
        assert sum(sparse.taken) < 100
        # Holes each shorter than a line may be, any number of them: a
        # line with one is none Claude Code writes, it stands for itself
        # as the holes it has, and is not held
        holed = b"x" + bytes(1000) + b"\n"
        holes = [(at + 1, at + 1001) for at in range(0, 50 * 1002, 1002)]
        sparse = Sparse(holed * 50 + line, *holes)
        found = list(files.digested_lines(sparse, 2000))
        assert [line for _, line in found] == [None] * 50 + [line]
        assert sum(sparse.taken) < 200
        assert len({digest for digest, _ in found}) == 2
        assert found[0][0] != hashlib.sha256(holed).digest()
        # Where holes cannot be told, the same lines are read through
        with unittest.mock.patch.object(files, "SEEK_HOLE", -1):
            dense = Pieces(holed + line)
            assert list(files.digested_lines(dense, 2000)) == [
                (hashlib.sha256(holed).digest(), holed),
                (hashlib.sha256(line).digest(), line),
            ]

    def test_a_line_past_ascii_is_held_at_four_bytes_a_byte(self):
        # One character past the first 65536 has Python keep the whole
        # text at four bytes for each
        ascii_line = b'"' + b"x" * 1000 + b'"'
        wide_line = b'"' + "\U0001f600".encode() + b"x" * 996 + b'"'
        assert len(wide_line) == len(ascii_line)
        assert files.held_size(ascii_line) >= 2 * len(ascii_line)
        assert files.held_size(wide_line) >= 4 * len(wide_line)
        assert files.held_size(wide_line) > files.held_size(ascii_line)

    def test_only_a_json_object_is_one(self):
        assert files.json_object('{"a": 1}\n') == {"a": 1}
        assert files.json_object(b'{"a": "\xff"}') == {"a": "�"}
        for text in ("", "{", "[1]", "1", "null", "[" * 100_000):
            assert files.json_object(text) is None, text[:10]

    def test_what_a_line_of_a_transcript_cannot_hold_is_the_launchers_word(self):
        said = {"type": files.UNREADABLE, "text": files.TOO_LONG}
        written = files.line_entry(json.dumps(said).encode() + b"\n")
        assert written == said
        assert not isinstance(written, files.Unreadable)
        for line, text in ((None, files.TOO_LONG), (b"{half\n", "{half")):
            entry = files.line_entry(line)
            assert isinstance(entry, files.Unreadable)
            assert entry == {"type": files.UNREADABLE, "text": text}

    def test_a_leading_tilde_is_the_home_directory(self):
        home = "/home/me"
        for path, expanded in (
            ("~", home),
            ("~/x", f"{home}/x"),
            ("~other/x", "~other/x"),
            ("/abs/~", "/abs/~"),
            ("rel", "rel"),
        ):
            assert files.expand_home(path, home) == expanded


class ReadOnTest:
    def test_whole_lines_are_taken_and_a_line_still_written_is_left(self):
        read = b'{"a": 1}\n{"b": 2}\n{"c"'
        assert files.whole_lines(read, 64) == ([b'{"a": 1}', b'{"b": 2}'], 18)
        # Split at line feeds alone, what else ends a line is within one
        lines, _ = files.whole_lines(b"one\rtwo\xe2\x80\xa8three\n", 64)
        assert lines == [b"one\rtwo\xe2\x80\xa8three"]
        assert files.whole_lines(b"", 64) == ([], 0)
        assert files.whole_lines(b"not whole yet", 64) == ([], 0)
        # A read as long as is read at a time with no end of a line in
        # it is passed over, it would be read again without end
        assert files.whole_lines(b"x" * 64, 64) == ([], 64)

    def test_a_file_is_told_from_the_same_written_since(self, tmp_path):
        record = tmp_path / "record.jsonl"
        record.write_text("one\n")
        before = os.stat(record)
        assert files.stat_stamp(before) == files.stat_stamp(os.stat(record))
        assert files.file_id(before) == (before.st_dev, before.st_ino)
        # Written again to the same length and time: what the system
        # notes of it changed all the same
        record.write_text("two\n")
        os.utime(record, ns=(before.st_atime_ns, before.st_mtime_ns))
        now = os.stat(record)
        assert files.stat_stamp(now) != files.stat_stamp(before)
        # Only a stamp of a while ago is taken to tell it from what comes
        assert not files.stamp_settled(now)
        later = now.st_ctime_ns + 2 * files.STAMP_SETTLES_NS
        with unittest.mock.patch.object(time, "time_ns", return_value=later):
            assert files.stamp_settled(now)

    def test_a_text_past_ascii_is_held_wider(self):
        assert files.held_by("plain") == files.HELD_BY_BYTE
        assert files.held_by(b"plain") == files.HELD_BY_BYTE
        assert files.held_by("café") == files.HELD_BY_WIDE_BYTE
        assert files.held_by("café".encode()) == files.HELD_BY_WIDE_BYTE


class FromTheStart:
    """What has a LineTail read a file it found written anew from its
    start, and keeps how long the file was each time."""

    def __init__(self) -> None:
        self.sizes: list[int] = []

    def __call__(self, size: int) -> int:
        self.sizes.append(size)
        return 0


def append(path: Path, data: bytes) -> None:
    with open(path, "ab") as file:
        file.write(data)


class LineTailTest:
    def test_lines_are_read_as_they_grow_and_each_once_it_is_whole(self, tmp_path):
        path = tmp_path / "grows.jsonl"
        path.write_bytes(b"one\ntw")
        anew = FromTheStart()
        tail = files.LineTail(path, 100, anew)
        assert list(tail.new_lines(None)) == [b"one"]
        assert (tail.readable, tail.behind, tail.taken) == (True, False, 6)
        append(path, b"o\nthree\n")
        assert list(tail.new_lines(None)) == [b"two", b"three"]
        # No more at a look than asked for, the rest is for the next
        append(path, b"four\nfive\n")
        assert list(tail.new_lines(6)) == [b"four"]
        assert (tail.behind, tail.taken) == (True, 6)
        assert list(tail.new_lines(6)) == [b"five"]
        assert (tail.behind, tail.taken) == (False, 4)
        assert list(tail.new_lines(None)) == []
        assert tail.taken == 0
        assert anew.sizes == []

    def test_a_line_too_long_to_hold_is_none_and_let_go_of_to_its_end(self, tmp_path):
        path = tmp_path / "long.jsonl"
        path.write_bytes(b"x" * 50)
        with unittest.mock.patch.object(files, "READ_SIZE", 16):
            tail = files.LineTail(path, 20, FromTheStart())
            assert list(tail.new_lines(None)) == [None]
            # The rest of it, however long, is neither held nor said again
            append(path, b"x" * 50)
            assert list(tail.new_lines(None)) == []
            append(path, b"x\nafter\n")
            assert list(tail.new_lines(None)) == [b"after"]
        # One read whole at once is taken as it is, no longer than a read
        whole = tmp_path / "whole.jsonl"
        whole.write_bytes(b"y" * 30 + b"\n")
        assert list(files.LineTail(whole, 20, FromTheStart()).new_lines(None)) == [
            b"y" * 30
        ]

    def test_a_file_read_from_within_a_line_lets_that_line_go(self, tmp_path):
        path = tmp_path / "within.jsonl"
        path.write_bytes(b"one\ntwo\n")
        for offset, lines in ((0, [b"one", b"two"]), (2, [b"two"]), (4, [b"two"])):
            tail = files.LineTail(path, 100, FromTheStart(), offset)
            assert list(tail.new_lines(None)) == lines, offset

    def test_a_file_written_anew_is_read_from_where_its_reader_says(self, tmp_path):
        path = tmp_path / "anew.jsonl"
        path.write_bytes(b"one\ntwo\n")
        anew = FromTheStart()
        tail = files.LineTail(path, 100, anew)
        assert list(tail.new_lines(None)) == [b"one", b"two"]
        # Cut short
        path.write_bytes(b"new\n")
        assert list(tail.new_lines(None)) == [b"new"]
        # Written over where it was read, and longer than it was
        path.write_bytes(b"other\nlines\n")
        assert list(tail.new_lines(None)) == [b"other", b"lines"]
        # Another put in its place, which starts as it does
        other = tmp_path / "other"
        other.write_bytes(b"other\nlines\nmore\n")
        os.replace(other, path)
        assert list(tail.new_lines(None)) == [b"other", b"lines", b"more"]
        assert anew.sizes == [4, 12, 17]
        # Added to, it is read on
        append(path, b"last\n")
        assert list(tail.new_lines(None)) == [b"last"]
        assert anew.sizes == [4, 12, 17]

    def test_a_file_is_known_by_which_it_was_when_its_place_was_taken(self, tmp_path):
        path = tmp_path / "known.jsonl"
        path.write_bytes(b"one\ntwo\n")
        which = files.file_id(os.stat(path))
        anew = FromTheStart()
        tail = files.LineTail(path, 100, anew, offset=4, file=which)
        assert list(tail.new_lines(None)) == [b"two"]
        tail = files.LineTail(path, 100, anew, offset=4, file=(which[0], 0))
        assert list(tail.new_lines(None)) == [b"one", b"two"]
        assert anew.sizes == [8]

    def test_a_file_read_on_from_where_it_ends_lets_a_half_line_go(self, tmp_path):
        path = tmp_path / "ends.jsonl"
        path.write_bytes(b"one\n")
        tail = files.LineTail(path, 100, lambda size: size)
        assert list(tail.new_lines(None)) == [b"one"]
        # Written anew, and as it ends within a line: what is added to
        # that line is no line of its own, what comes after is
        path.write_bytes(b"other\nhalf")
        assert list(tail.new_lines(None)) == []
        append(path, b" of it\nnext\n")
        assert list(tail.new_lines(None)) == [b"next"]

    def test_only_a_plain_file_is_read(self, tmp_path):
        plain = tmp_path / "plain.jsonl"
        plain.write_bytes(b"one\n")
        link = tmp_path / "link.jsonl"
        link.symlink_to(plain)
        for path in (link, tmp_path / "missing.jsonl", tmp_path):
            tail = files.LineTail(path, 100, FromTheStart())
            assert list(tail.new_lines(None)) == [], path
            assert not tail.readable, path
        link.unlink()
        plain.rename(link)
        tail = files.LineTail(link, 100, FromTheStart())
        assert list(tail.new_lines(None)) == [b"one"]
        assert tail.readable

    def test_what_tails_hold_together_is_bounded_and_given_back(self, tmp_path):
        # A session can write as many files as are followed, each a line
        # that never ends: no line of one is too long, all of them are
        first, second = tmp_path / "first.jsonl", tmp_path / "second.jsonl"
        first.write_bytes(b"a" * 60)
        second.write_bytes(b"b" * 60)
        held = files.Held(100)
        ones = files.LineTail(first, 80, FromTheStart(), held=held)
        twos = files.LineTail(second, 80, FromTheStart(), held=held)
        assert list(ones.new_lines(None)) == []
        assert held.held == 60
        # No room for the second's, which is let go of to its end
        assert list(twos.new_lines(None)) == [None]
        assert twos.dropped is files.Dropped.NO_ROOM
        assert held.held == 60
        append(second, b"b" * 60)
        assert list(twos.new_lines(None)) == []
        # The end of a line gives back what was held of it
        append(first, b"\n" + b"c" * 30)
        assert list(ones.new_lines(None)) == [b"a" * 60]
        assert held.held == 30
        append(second, b"\nwhole\n" + b"d" * 50)
        assert list(twos.new_lines(None)) == [b"whole"]
        assert held.held == 80
        # As does one read anew, or no longer read
        twos.read_from(0)
        assert held.held == 30
        ones.let_go()
        assert held.held == 0
        # One too long for a tail is said as such, room or not
        append(first, b"e" * 90)
        assert list(ones.new_lines(None)) == [None]
        assert ones.dropped is files.Dropped.TOO_LONG
        assert held.held == 0

    def test_a_hole_is_passed_over_and_its_line_let_go_of(self, tmp_path):
        # A session can make a file a hole as large as the disk at no cost
        # of its own: where the system says where one is, it is not read
        # through as zeros, as Claude Code writes no line with one
        path = tmp_path / "holed.jsonl"
        path.write_bytes(b"one\nx" + bytes(1000) + b"rest\ntwo\n" + bytes(500))
        holes = ((5, 1005), (1014, 1514))

        def holed(name: str | Path) -> Holed:
            return Holed(open(name, "rb"), *holes)

        with unittest.mock.patch.object(files, "open_plain", holed):
            tail = files.LineTail(path, 100, FromTheStart())
            assert list(tail.new_lines(None)) == [b"one", None, b"two", None]
            assert tail.dropped is files.Dropped.HOLE
            # Neither hole was read
            assert tail.taken == 14
            assert not tail.behind
            # What comes after the last is the rest of the line it is in
            append(path, b"of it\nthree\n")
            assert list(tail.new_lines(None)) == [b"three"]
            # A hole is no more than a look is to take: one at its start
            # is passed over, and the look goes on to that many bytes
            path.write_bytes(b"one\n" + bytes(1000) + b"\nfour\nfive\n")
            holes = ((4, 1004),)
            anew = files.LineTail(path, 100, FromTheStart())
            assert list(anew.new_lines(10)) == [b"one", None]
            assert list(anew.new_lines(6)) == [b"four"]
            assert list(anew.new_lines(None)) == [b"five"]
        # Where no hole is told, the zeros are read as they are
        with unittest.mock.patch.object(files, "READ_SIZE", 64):
            tail = files.LineTail(path, 100, FromTheStart())
            assert list(tail.new_lines(None)) == [b"one", None, b"four", b"five"]
        assert tail.dropped is files.Dropped.TOO_LONG


class Holed:
    """A file of the disk, read as a system that tells where its holes are
    has it, see Sparse: each from its start to its end, where the file
    holds nothing but zeros, as it does here, where no hole is made."""

    def __init__(self, file: io.BufferedReader, *holes: tuple[int, int]) -> None:
        self._file = file
        self.holes = sorted(holes)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._file.close()

    def fileno(self) -> int:
        return self._file.fileno()

    def read(self, size: int = -1) -> bytes:
        return self._file.read(size)

    def tell(self) -> int:
        return self._file.tell()

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence not in (files.SEEK_DATA, files.SEEK_HOLE):
            return self._file.seek(offset, whence)
        size = os.fstat(self.fileno()).st_size
        if offset >= size:
            raise OSError(errno.ENXIO, "No such device or address")
        inside = [(start, end) for start, end in self.holes if start <= offset < end]
        if whence == files.SEEK_HOLE:
            later = [start for start, _ in self.holes if start > offset]
            return self._file.seek(offset if inside else min([*later, size]))
        if inside:
            offset = inside[0][1]
            if offset >= size:
                raise OSError(errno.ENXIO, "No such device or address")
        return self._file.seek(offset)
