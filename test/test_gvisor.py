#!/usr/bin/env python3
"""What gVisor tells of what runs in a session: the messages of its sink
as the launcher reads them, the socket it listens on, the file a runtime
of gVisor reads, and what --trace makes of what was told."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import threading
import time
from contextlib import AbstractContextManager
from pathlib import Path
from unittest import mock

import pytest
from fakes import gvisor
from harness import LauncherTest, gvisor_socket

from claude_airlock import settings
from claude_airlock.events import Event, Kind, Who
from claude_airlock.recording import procwatch
from claude_airlock.recording.proc import gvisor as told
from claude_airlock.recording.proc import processes, secrets
from claude_airlock.report.records import net_events
from claude_airlock.sandbox import runtime

CONTAINER = "a" * 64
HOME = "/home/sandbox"
CLAUDE = secrets.CLAUDE_PROGRAM


def field(number: int, value: int | bytes | str) -> bytes:
    """A field as protobuf writes it: a number as a varint, below zero
    in 64 bits, text and messages by their length."""
    if isinstance(value, int):
        return varint(number << 3) + varint(value % (1 << 64))
    data = value.encode() if isinstance(value, str) else value
    return varint(number << 3 | 2) + varint(len(data)) + data


def varint(number: int) -> bytes:
    out = bytearray()
    while True:
        byte, number = number & 0x7F, number >> 7
        out.append(byte | (0x80 if number else 0))
        if not number:
            return bytes(out)


def message(*fields: bytes) -> bytes:
    return b"".join(fields)


def context(
    pid: int,
    thread: int | None = None,
    container: str = CONTAINER,
    cwd: str = "",
    parent: int = 0,
    when: float = 1000.0,
) -> bytes:
    """ContextData of common.proto."""
    said = [field(1, int(when * 1e9)), field(2, thread or pid), field(4, pid)]
    said += [field(6, container)] if container else []
    said += [field(8, cwd)] if cwd else []
    said += [field(10, parent)] if parent else []
    return field(1, message(*said))


def exited(result: int = 0, errno: int = 0) -> bytes:
    return field(2, message(field(1, result), field(2, errno)))


def execed(pid: int, program: str, *argv: str, parent: int = 0, **about) -> bytes:
    """ExecveInfo of sentry.proto."""
    return message(
        context(pid, parent=parent, **about),
        field(2, program),
        *(field(3, argument) for argument in argv),
    )


def cloned(parent: int, made: int, thread: int = 0, by: int | None = None) -> bytes:
    """CloneInfo of sentry.proto: made by a task of the parent, its first
    unless by says which."""
    return message(context(parent, thread=by), field(3, thread or made), field(4, made))


def task_exit(pid: int, thread: int | None = None, status: int = 0) -> bytes:
    """TaskExit of sentry.proto: a task of a process ended, its first
    unless thread says which, with the status wait gives."""
    return message(context(pid, thread=thread), field(2, status))


def opened(
    pid: int,
    pathname: str,
    fd: int = told.AT_FDCWD,
    cwd: str = "",
    fd_path: str = "",
    result: int = 3,
    errno: int = 0,
) -> bytes:
    """Open of syscall.proto."""
    said = [context(pid, cwd=cwd), exited(result, errno), field(3, 257), field(4, fd)]
    said += [field(5, fd_path)] if fd_path else []
    return message(*said, field(6, pathname))


def closed(pid: int, fd_path: str) -> bytes:
    """Close of syscall.proto."""
    return message(context(pid), exited(), field(3, 3), field(4, 3), field(5, fd_path))


def sockaddr(address: str, port: int) -> bytes:
    if ":" in address:
        packed = socket.inet_pton(socket.AF_INET6, address)
        return b"\x0a\x00" + port.to_bytes(2, "big") + bytes(4) + packed + bytes(4)
    packed = socket.inet_aton(address)
    return b"\x02\x00" + port.to_bytes(2, "big") + packed + bytes(8)


def connected(pid: int, to: bytes, errno: int = 0, when: float = 1000.0) -> bytes:
    """Connect of syscall.proto."""
    return message(
        context(pid, when=when),
        exited(0, errno),
        field(3, 42),
        field(4, 5),
        field(6, to),
    )


def listened(
    pid: int,
    at: bytes,
    family: int = told.AF_INET,
    kind: int = told.SOCK_STREAM,
    errno: int = 0,
) -> bytes:
    """Listen of syscall.proto, with the address the socket has then."""
    return message(
        context(pid),
        exited(0, errno),
        field(3, 50),
        field(4, 3),
        field(6, 128),
        field(7, at),
        field(8, family),
        field(9, kind),
    )


def started(*args: str, container: str = CONTAINER) -> bytes:
    """Start of container.proto."""
    return message(
        context(0, container=container),
        field(2, container),
        field(3, "/"),
        *(field(4, argument) for argument in args),
    )


def framed(kind: int, payload: bytes, dropped: int = 0) -> bytes:
    """A message of the sink: its header, then the message."""
    return told.HEADER.pack(told.HEADER.size, kind, dropped) + payload


def session_secrets() -> procwatch.Secrets:
    host = settings.Host("/home/me", "/home/me/proj", "/home/me/.config", "/s")
    return secrets.session_secrets(settings.Settings(), host, ["/home/me/proj"])


def said(lines: list[told.Line]) -> list[dict]:
    return [line for _, _, line in lines]


class MessageTest:
    def test_fields_are_read_by_their_number_as_protobuf_writes_them(self):
        read = told.Message.read(
            message(field(1, 7), field(2, -100), field(3, "text"), field(3, "more"))
        )
        assert read.number(1) == 7
        assert read.number(2) == -100
        assert read.text(3) == "more"
        assert read.texts(3) == [b"text", b"more"]
        # Not there, as protobuf has it
        assert (read.number(9), read.text(9)) == (0, "")
        assert (
            told.Message.read(field(1, message(field(4, 812)))).message(1).number(4)
            == 812
        )

    def test_a_message_that_does_not_hold_up_is_refused(self):
        for broken in (
            b"\x08",  # a number cut short
            b"\x08" + b"\xff" * 11,  # a number too long
            b"\x12\x05ab",  # a text longer than what is left
            b"\x0b",  # a group, which gVisor never writes
        ):
            with pytest.raises(told.NotThis):
                told.Message.read(broken)

    def test_an_address_is_read_of_ipv4_and_ipv6_alone(self):
        assert told.address(sockaddr("203.0.113.9", 443)) == ("203.0.113.9", 443)
        assert told.address(sockaddr("2001:db8::1", 22)) == ("2001:db8::1", 22)
        assert told.address(sockaddr("::ffff:203.0.113.9", 80)) == ("203.0.113.9", 80)
        assert told.address(b"\x01\x00/tmp/ssh-agent.sock") is None
        assert told.address(b"\x02") is None

    def test_a_path_is_read_from_where_the_process_named_it(self):
        assert told.opened_path("/etc/hosts", 5, "/x", "/y") == "/etc/hosts"
        assert (
            told.opened_path("hosts.yml", told.AT_FDCWD, "/c/gh", "")
            == "/c/gh/hosts.yml"
        )
        assert told.opened_path("id_rsa", 5, "/x", "/h/.ssh") == "/h/.ssh/id_rsa"
        assert told.opened_path("id_rsa", 5, "/x", "[err: FD not found]") == ""


class ToldTest:
    def told(self) -> told.Told:
        return told.Told(session_secrets())

    def test_a_process_made_is_the_program_its_parent_is_until_it_execs(self):
        sandbox = self.told()
        lines = sandbox.take(
            told.CONTAINER_START, started("/sbin/docker-init", "--", "claude")
        )
        lines += sandbox.take(told.SENTRY_EXEC, execed(2, CLAUDE, "claude", parent=1))
        lines += sandbox.take(told.SENTRY_CLONE, cloned(2, 40))
        # A thread is nothing new
        lines += sandbox.take(told.SENTRY_CLONE, cloned(40, 40, thread=41))
        lines += sandbox.take(
            told.SENTRY_EXEC, execed(40, "/usr/bin/curl", "curl", "x")
        )
        assert said(lines) == [
            {
                "pid": 1,
                "ppid": 0,
                "exe": "/sbin/docker-init",
                "argv": ["/sbin/docker-init", "--", "claude"],
            },
            {"pid": 2, "ppid": 1, "exe": CLAUDE, "argv": ["claude"]},
            {"pid": 40, "ppid": 2, "exe": CLAUDE, "argv": ["claude"]},
            {"pid": 40, "ppid": 2, "exe": "/usr/bin/curl", "argv": ["curl", "x"]},
        ]
        assert sandbox.container == CONTAINER
        # Each when the point was, of the part of the record of processes
        assert {(when, reserved) for when, reserved, _ in lines} == {(1000.0, False)}

    def test_a_program_started_is_told_with_the_directory_it_was_started_in(self):
        sandbox = self.told()
        git = execed(40, "/usr/bin/git", "git", "push", parent=2, cwd="/home/me/proj")
        deep = execed(41, "/usr/bin/ls", "ls", parent=2, cwd="/" + "d" * 600)
        made = cloned(40, 42)
        lines = sandbox.take(told.SENTRY_EXEC, git)
        lines += sandbox.take(told.SENTRY_EXEC, deep)
        lines += sandbox.take(told.SENTRY_CLONE, made)
        cwds = [line.get("cwd") for line in said(lines)]
        # Of a task made, not told: the directory is of a program started
        assert cwds == ["/home/me/proj", "/" + "d" * 511 + procwatch.CUT, None]

    def test_a_process_is_known_until_the_last_of_its_tasks_ends(self):
        sandbox = self.told()
        python = execed(50, "/usr/bin/python3", "python3", "x.py", parent=1)
        lines = sandbox.take(told.SENTRY_EXEC, python)
        sandbox.take(told.SENTRY_CLONE, cloned(50, 50, thread=51))
        # Its main thread ends (pthread_exit), the other forks
        assert sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50)) == []
        lines += sandbox.take(told.SENTRY_CLONE, cloned(50, 60, by=51))
        assert said(lines)[-1] == {
            "pid": 60,
            "ppid": 50,
            "exe": "/usr/bin/python3",
            "argv": ["python3", "x.py"],
        }
        assert sandbox.name_of(50) == "python3"
        # Let go of once none is left, a thread not told of is none of it
        sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50, thread=52))
        assert sandbox.name_of(50) == "python3"
        sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50, thread=51))
        assert sandbox.name_of(50) == "?"
        assert sandbox.name_of(60) == "python3"

    def test_a_process_is_noted_as_gone_with_how_it_ended(self):
        sandbox = self.told()
        for pid in (50, 60, 70):
            sandbox.take(told.SENTRY_EXEC, execed(pid, "/usr/bin/make", "make"))
        sandbox.take(told.SENTRY_CLONE, cloned(50, 50, thread=51))
        # Not with a thread of it, with the last
        assert sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50, status=2 << 8)) == []
        lines = sandbox.take(
            told.SENTRY_TASK_EXIT, task_exit(50, thread=51, status=2 << 8)
        )
        lines += sandbox.take(told.SENTRY_TASK_EXIT, task_exit(60, status=9))
        # Dumped its core
        lines += sandbox.take(told.SENTRY_TASK_EXIT, task_exit(70, status=0x80 | 11))
        assert said(lines) == [
            {"exit": 50, "code": 2},
            {"exit": 60, "signal": 9},
            {"exit": 70, "signal": 11},
        ]
        assert [reserved for _, reserved, _ in lines] == [False] * 3
        # One not kept track of, or already gone, is not noted again
        assert sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50)) == []
        assert sandbox.take(told.SENTRY_TASK_EXIT, task_exit(80)) == []

    def test_a_process_that_became_another_program_has_one_task_left(self):
        sandbox = self.told()
        sandbox.take(told.SENTRY_EXEC, execed(50, "/usr/bin/python3", "python3"))
        sandbox.take(told.SENTRY_CLONE, cloned(50, 50, thread=51))
        sandbox.take(told.SENTRY_EXEC, execed(50, "/usr/bin/curl", "curl"))
        # The thread the exec ended, told of after it, ends nothing more
        sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50, thread=51))
        assert sandbox.name_of(50) == "curl"
        sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50))
        assert sandbox.name_of(50) == "?"

    def test_a_process_with_more_threads_than_are_kept_is_never_let_go_of(self):
        sandbox = self.told()
        with mock.patch.object(told, "MOST_THREADS", 2):
            for pid in (50, 70):
                sandbox.take(told.SENTRY_EXEC, execed(pid, "/usr/bin/node", "node"))
            for thread in (51, 52):
                sandbox.take(told.SENTRY_CLONE, cloned(50, 50, thread=thread))
            sandbox.take(told.SENTRY_CLONE, cloned(70, 70, thread=71))
            for thread in (70, 71):
                sandbox.take(told.SENTRY_TASK_EXIT, task_exit(70, thread=thread))
            for thread in (50, 51, 52):
                sandbox.take(told.SENTRY_TASK_EXIT, task_exit(50, thread=thread))
        # One whose threads were all kept track of is let go of, one that
        # had one made past them is not
        assert sandbox.name_of(50) == "?"
        assert sandbox.name_of(70) == "node"
        # Its id told of again is another process, kept track of again
        sandbox.take(told.SENTRY_EXEC, execed(70, "/usr/bin/curl", "curl"))
        sandbox.take(told.SENTRY_TASK_EXIT, task_exit(70))
        assert sandbox.name_of(70) == "?"

    def test_a_process_whose_program_was_not_told_is_said_to_be_so(self):
        # Made by a process whose points gVisor dropped
        lines = self.told().take(told.SENTRY_CLONE, cloned(50, 60))
        record = processes.ProcessRecord()
        started = {"note": procwatch.Note.STARTED, "outside": "gVisor (gv)"}
        for when, _, line in [(999.0, True, started), *lines]:
            record.take(json.dumps({"t": when, **line}))
        (untold,) = record.processes
        assert (untold.name, untold.program) == ("?", "")
        assert untold.unknown_program == processes.UNTOLD_PROGRAM
        # As the trace says it
        (event,) = net_events._process_events(record)
        assert event.details[1] == "exe: " + processes.UNTOLD_PROGRAM
        # One a watcher could not read says what it says it is
        watched = processes.Process(1.0, 60, 50, "", ("git",))
        assert watched.unknown_program == processes.UNREADABLE_PROGRAM

    def test_the_launchers_reader_is_passed_over_and_the_rest_named(self):
        sandbox = self.told()
        reader = told.READER_ARGV
        lines = sandbox.take(told.SENTRY_EXEC, execed(2, CLAUDE, "claude", parent=1))
        lines += sandbox.take(told.SENTRY_EXEC, execed(7, reader[0], *reader))
        # The first to become it alone: one more that does is told
        lines += sandbox.take(told.SENTRY_EXEC, execed(9, reader[0], *reader))
        assert [line["pid"] for line in said(lines)] == [2, 9]
        # As the watcher names a process, by its program, ? for none told
        assert sandbox.name_of(2) == os.path.basename(CLAUDE)
        assert sandbox.name_of(9) == "python3"
        assert sandbox.name_of(7) == sandbox.name_of(40) == "?"

    def test_a_long_command_line_is_cut_as_the_watcher_cuts_one(self):
        argv = ["x" * 600, *map(str, range(100))]
        (line,) = said(self.told().take(told.SENTRY_EXEC, execed(9, "/bin/x", *argv)))
        assert line["argv"] == procwatch.command_line("\0".join(argv).encode())

    def test_no_more_of_a_command_line_is_read_than_is_kept(self):
        argv = [str(number) for number in range(100_000)]
        fields = told._field
        read: list[int] = []

        def counted(data: bytes | memoryview, at: int):
            read.append(at)
            return fields(data, at)

        with mock.patch.object(told, "_field", counted):
            (line,) = said(self.told().take(told.SENTRY_EXEC, execed(9, "/x", *argv)))
        kept = procwatch.proc.MOST_ARGUMENTS
        assert line["argv"] == [*argv[:kept], procwatch.CUT]
        # Its context, the four fields in it, its program, then the
        # arguments up to the one past those kept
        assert len(read) == 1 + 4 + 1 + kept + 1
        # As many as are kept, and no cut
        (line,) = said(
            self.told().take(told.SENTRY_EXEC, execed(9, "/x", *argv[:kept]))
        )
        assert line["argv"] == argv[:kept]
        # Of a field with no most, all
        many = message(*(field(3, "a") for _ in range(5)), field(4, 7))
        assert told.Message.read(many, most={4: 1}).texts(3) == [b"a"] * 5
        assert told.Message.read(many, most={3: 2}) == told.Message(
            {3: [b"a", b"a"]}, cut=True
        )

    def test_a_long_program_is_cut_as_the_watcher_cuts_one(self):
        deep = "/" + "d/" * 400 + "x"
        (line,) = said(self.told().take(told.SENTRY_EXEC, execed(9, deep, "x")))
        assert line["exe"] == deep[: procwatch.MOST_ARGUMENT] + procwatch.CUT
        assert line["exe"] == procwatch.kept_path(deep)

    def test_an_exec_cut_short_is_told_as_far_as_it_came(self):
        whole = execed(9, "/usr/bin/curl", "curl", "-d", "x" * 5000, "end")
        # In the last argument, which is passed over, then in the one before
        for cut, argv in (
            (len(whole) - 2, ["curl", "-d", "x" * 5000]),
            (len(whole) - 4000, ["curl", "-d"]),
        ):
            (line,) = said(self.told().take(told.SENTRY_EXEC, whole[:cut], cut=True))
            assert line["exe"] == "/usr/bin/curl"
            raw = "\0".join(argv).encode()
            assert line["argv"] == procwatch.command_line(raw, cut=True)
            assert line["argv"][-1] == procwatch.CUT
        assert procwatch.command_line(b"curl\0-d", cut=True) == ["curl", "-d", "..."]
        # Not one cut before its program, nor another kind of message
        cut = whole[: len(context(9)) + 3]
        with pytest.raises(told.NotThis):
            self.told().take(told.SENTRY_EXEC, cut, cut=True)
        login = opened(40, f"{HOME}/.claude/.credentials.json")
        with pytest.raises(told.NotThis):
            self.told().take(told.SYSCALL_OPEN, login[:-3], cut=True)
        # Cut between two fields, what came after is not known either
        (line,) = said(self.told().take(told.SENTRY_EXEC, whole, cut=True))
        assert line["argv"][-1] == procwatch.CUT
        (line,) = said(self.told().take(told.SENTRY_EXEC, execed(9, "/bin/x", "x")))
        assert line["argv"] == ["x"]

    def test_a_connection_is_told_by_where_it_went(self):
        sandbox = self.told()
        lines = [
            *sandbox.take(
                told.SYSCALL_CONNECT, connected(40, sockaddr("203.0.113.9", 443))
            ),
            # A socket that does not wait is connected later
            *sandbox.take(
                told.SYSCALL_CONNECT,
                connected(40, sockaddr("2001:db8::1", 22), errno=told.EINPROGRESS),
            ),
        ]
        assert said(lines) == [
            {"port": 0, "to": "203.0.113.9", "to_port": 443, "pids": [40]},
            {"port": 0, "to": "2001:db8::1", "to_port": 22, "pids": [40]},
        ]
        assert all(reserved for _, reserved, _ in lines)
        # Interrupted by a signal whose handler has it not made again, or
        # asked again while it is made: the connection is made all the same
        for errno in (4, 114, 106, 512, 516):
            (line,) = said(
                sandbox.take(
                    told.SYSCALL_CONNECT,
                    connected(41, sockaddr("203.0.113.9", 443), errno=errno),
                )
            )
            assert line["pids"] == [41], errno
        for passed in (
            connected(40, sockaddr("203.0.113.9", 443), errno=111),
            connected(40, sockaddr("127.0.0.1", 8080)),
            connected(40, sockaddr("::1", 8080)),
            connected(40, b"\x01\x00/tmp/ssh-agent.sock"),
        ):
            assert sandbox.take(told.SYSCALL_CONNECT, passed) == []

    def test_a_socket_that_waits_for_connections_is_told_as_the_watcher_notes_it(
        self,
    ):
        sandbox = self.told()
        lines = [
            *sandbox.take(told.SYSCALL_LISTEN, listened(40, sockaddr("0.0.0.0", 8080))),
            *sandbox.take(
                told.SYSCALL_LISTEN,
                listened(41, sockaddr("::", 9000), family=told.AF_INET6),
            ),
            *sandbox.take(
                told.SYSCALL_LISTEN, listened(42, sockaddr("127.0.0.1", 9229))
            ),
            *sandbox.take(
                told.SYSCALL_LISTEN,
                listened(43, sockaddr("::ffff:127.0.0.1", 3000), family=10),
            ),
        ]
        assert said(lines) == [
            {"listen": 8080, "on": "0.0.0.0", "pids": [40]},
            {"listen": 9000, "on": "::", "pids": [41]},
            {"listen": 9229, "on": "127.0.0.1", "pids": [42]},
            {"listen": 3000, "on": "127.0.0.1", "pids": [43]},
        ]
        # Of the part kept for connections where others can reach it
        assert [reserved for _, reserved, _ in lines] == [True, True, False, False]
        for passed in (
            listened(40, sockaddr("0.0.0.0", 8080), errno=98),
            # Not of TCP, not of the network
            listened(40, sockaddr("0.0.0.0", 8080), kind=2),
            listened(40, b"\x01\x00/tmp/s.sock", family=1),
            listened(40, b"", family=told.AF_INET),
        ):
            assert sandbox.take(told.SYSCALL_LISTEN, passed) == []

    def test_what_is_told_of_a_socket_that_waits_is_what_a_trace_reads(self):
        sandbox = self.told()
        record = processes.ProcessRecord()
        for kind, payload in (
            (told.SENTRY_EXEC, execed(40, "/usr/bin/node", "node", "server.js")),
            (told.SYSCALL_LISTEN, listened(40, sockaddr("0.0.0.0", 8080))),
            (told.SYSCALL_LISTEN, listened(40, sockaddr("127.0.0.1", 9229))),
        ):
            for when, _, line in sandbox.take(kind, payload):
                record.take(json.dumps({"t": when, **line}))
        opened, loopback = net_events.listener_events(record)
        assert opened.details == [
            "tcp 0.0.0.0:8080  OPEN to its network  by: [40] node server.js"
        ]
        assert loopback.details == ["tcp 127.0.0.1:9229  by: [40] node server.js"]

    def test_a_connection_is_said_to_be_one_of_those_that_connected_there(self):
        # gVisor tells neither the port a connection was made from nor the
        # kind of its socket: git connects a socket of UDP to the proxy,
        # which sends nothing, a moment before python's connection of TCP,
        # the one the capture has. Neither is named alone
        sandbox = self.told()
        record = processes.ProcessRecord()
        proxy = sockaddr("172.30.0.2", 3128)
        for kind, payload in (
            (told.SENTRY_EXEC, execed(50, "/usr/bin/python3", "python3", "x.py")),
            (told.SENTRY_EXEC, execed(51, "/usr/bin/git", "git", "fetch", "origin")),
            (told.SYSCALL_CONNECT, connected(51, proxy, when=1000.001)),
            (told.SYSCALL_CONNECT, connected(50, proxy, when=1000.030)),
        ):
            for when, _, line in sandbox.take(kind, payload):
                record.take(json.dumps({"t": when, **line}))
        fields = {"source_port": 41234, "address": "172.30.0.2", "port": 3128}
        made = Event(1000.0, Who.SANDBOX, Kind.NET, ["tcp"], fields)
        net_events.name_processes([made], record)
        assert made.notes == ["by: one of [51] git fetch origin, [50] python3"]
        assert made.fields["process"]["one_of"] == [
            {"pid": 50, "exe": "/usr/bin/python3", "argv": ["python3", "x.py"]}
        ]
        # Alone there then, it is named as no more than the clock says:
        # a connection made with no connect told (TCP Fast Open) has the
        # one that connected there about then
        to_ssh = {"source_port": 41235, "address": "172.30.0.2", "port": 22}
        alone = Event(1000.0, Who.SANDBOX, Kind.NET, ["tcp"], to_ssh)
        other = sockaddr("172.30.0.2", 22)
        for when, _, line in sandbox.take(told.SYSCALL_CONNECT, connected(50, other)):
            record.take(json.dumps({"t": when, **line}))
        net_events.name_processes([alone], record)
        assert alone.notes == [f"by: [50] python3 x.py, {net_events.BY_PLACE}"]

    def test_a_file_of_secrets_is_told_once_for_each_process(self):
        sandbox = self.told()
        login = f"{HOME}/.claude/.credentials.json"
        lines = [
            *sandbox.take(told.SYSCALL_OPEN, opened(40, login)),
            *sandbox.take(told.SYSCALL_OPEN, opened(40, login)),
            *sandbox.take(told.SYSCALL_CLOSE, closed(40, login)),
            # By the host's home, from the directory it is in
            *sandbox.take(
                told.SYSCALL_OPEN, opened(41, "hosts.yml", cwd="/home/me/.config/gh")
            ),
            # A key, by the directory it was opened from
            *sandbox.take(
                told.SYSCALL_OPEN,
                opened(41, "id_ed25519", fd=5, fd_path=f"{HOME}/.ssh"),
            ),
        ]
        assert said(lines) == [
            {"opened": login, "secret": "claude", "pids": [40]},
            {"opened": "/home/me/.config/gh/hosts.yml", "secret": "gh", "pids": [41]},
            {"opened": f"{HOME}/.ssh/id_ed25519", "secret": "ssh", "pids": [41]},
        ]
        # Again once the process is another program
        sandbox.take(told.SENTRY_EXEC, execed(40, "/bin/cat", "cat"))
        assert said(sandbox.take(told.SYSCALL_OPEN, opened(40, login))) == [
            {"opened": login, "secret": "claude", "pids": [40]}
        ]

    def test_a_file_named_with_more_than_one_slash_first_is_told(self):
        sandbox = self.told()
        # Two of them, which normpath keeps
        login = f"/{HOME}/.claude/.credentials.json"
        assert said(sandbox.take(told.SYSCALL_OPEN, opened(40, login))) == [
            {"opened": login, "secret": "claude", "pids": [40]}
        ]
        hosts = "//home/me/.config/gh/hosts.yml"
        assert said(sandbox.take(told.SYSCALL_OPEN, opened(41, hosts))) == [
            {"opened": hosts, "secret": "gh", "pids": [41]}
        ]

    def test_a_file_opened_through_a_link_is_told_as_it_is_closed(self):
        sandbox = self.told()
        assert sandbox.take(told.SYSCALL_OPEN, opened(40, "/tmp/x")) == []
        assert said(
            sandbox.take(told.SYSCALL_CLOSE, closed(40, "/home/me/proj/.env"))
        ) == [{"opened": "/home/me/proj/.env", "secret": "hidden", "pids": [40]}]

    def test_what_is_no_file_of_secrets_is_not_told(self):
        sandbox = self.told()
        for passed in (
            opened(40, f"{HOME}/.ssh/known_hosts"),
            opened(40, f"{HOME}/.ssh/id_ed25519.pub"),
            opened(40, f"{HOME}/proj/.env.example"),
            opened(40, f"{HOME}/.claude/.credentials.json", result=0, errno=2),
            opened(40, "relative/.env", fd=5, fd_path="[err: FD not found]"),
        ):
            assert sandbox.take(told.SYSCALL_OPEN, passed) == []
        assert sandbox.take(told.SYSCALL_CLOSE, closed(40, "socket:[812]")) == []

    def test_what_has_none_of_the_marks_of_a_secret_is_passed_over_unread(self):
        sandbox = self.told()
        # Not a message at all, it is not read
        assert sandbox.take(told.SYSCALL_OPEN, b"\xff/usr/lib/libc.so.6") == []
        # What has them, in any case, is read
        for named in (b"/home/me/.env", b"/home/me/.ENV", b"/home/me/.Netrc"):
            with pytest.raises(told.NotThis):
                sandbox.take(told.SYSCALL_OPEN, b"\xff" + named)

    def test_a_file_of_secrets_named_in_another_case_is_told(self):
        # As a filesystem that folds case opens it, the file of that name
        sandbox = self.told()
        assert said(
            sandbox.take(told.SYSCALL_OPEN, opened(40, "/home/me/proj/.ENV"))
        ) == [{"opened": "/home/me/proj/.ENV", "secret": "hidden", "pids": [40]}]

    def test_no_more_files_of_a_kind_are_told_than_are_kept(self):
        sandbox = self.told()
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            lines = [
                line
                for pid in range(4)
                for line in sandbox.take(
                    told.SYSCALL_OPEN, opened(pid, "/home/me/proj/.netrc")
                )
            ]
        assert said(lines)[-1] == {
            "note": procwatch.Note.TOO_MANY_OPENED,
            "secret": "hidden",
        }
        assert len(lines) == 3
        # Of processes that become others too, which are told of again
        sandbox = self.told()
        key = f"{HOME}/.ssh/id_ed25519"
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            for _ in range(4):
                sandbox.take(told.SENTRY_EXEC, execed(9, "/bin/cat", "cat"))
                lines = sandbox.take(told.SYSCALL_OPEN, opened(9, key))
        assert said(lines) == []
        assert sandbox.too_many_opened == {"ssh"}

    def test_a_test_runner_that_reads_the_env_leaves_the_logins_told(self):
        # Every open is told: a test runner that reads the project's .env
        # (hidden, it reads as empty) each time it runs is one program, it
        # is told once, and what opens a file of another kind after it is
        # told, as the files of each kind are up to their own bound
        sandbox = self.told()
        env = "/home/me/proj/.env"
        lines = []
        for pid in range(100, 110):
            run = execed(pid, "/usr/bin/python3", "python3", "-m", "pytest", parent=2)
            sandbox.take(told.SENTRY_EXEC, run)
            lines += sandbox.take(told.SYSCALL_OPEN, opened(pid, env))
        assert said(lines) == [{"opened": env, "secret": "hidden", "pids": [100]}]
        with mock.patch.object(procwatch.rules, "MOST_OPENED", 2):
            for pid in range(200, 210):
                sandbox.take(told.SENTRY_EXEC, execed(pid, f"/tmp/{pid}", "x"))
                lines += sandbox.take(told.SYSCALL_OPEN, opened(pid, env))
            login = opened(300, "/home/me/.config/gh/hosts.yml")
            lines += sandbox.take(told.SYSCALL_OPEN, login)
        assert [line.get("secret") for line in said(lines)] == [
            "hidden",
            "hidden",
            "hidden",
            "gh",
        ]
        assert said(lines)[-2]["note"] == procwatch.Note.TOO_MANY_OPENED
        assert sandbox.too_many_opened == {"hidden"}


class PodInitConfigTest:
    # The points runsc release-20261123.1 lists (runsc trace metadata)
    KNOWN = frozenset(
        {
            "container/start",
            "sentry/clone",
            "sentry/execve",
            "sentry/task_exit",
            "syscall/connect/exit",
            "syscall/listen/exit",
            "syscall/open/exit",
            "syscall/openat/exit",
            "syscall/close/exit",
        }
    )
    CONTEXT = frozenset(
        {
            "time",
            "thread_id",
            "task_start_time",
            "group_id",
            "thread_group_start_time",
            "container_id",
            "credentials",
            "cwd",
            "process_name",
            "parent_thread_group_id",
            "is_exec_session",
        }
    )

    def test_the_runtime_is_told_the_points_and_the_socket(self):
        config = told.pod_init_config("/s/gvisor/x.sock")
        session = config["trace_session"]
        assert session["name"] == "Default"
        assert session["ignore_missing"] is True
        assert {point["name"] for point in session["points"]} == self.KNOWN
        for point in session["points"]:
            assert set(point["context_fields"]) <= self.CONTEXT
        # Where a program was started
        (execve,) = (p for p in session["points"] if p["name"] == "sentry/execve")
        assert "cwd" in execve["context_fields"]
        (sink,) = session["sinks"]
        assert sink["name"] == "remote"
        assert sink["config"]["endpoint"] == "/s/gvisor/x.sock"
        # A sandbox whose socket is gone starts all the same
        assert sink["ignore_setup_error"] is True
        json.dumps(config)


class RuntimeTest:
    def test_gvisor_tells_what_runs_when_registered_to_read_the_launchers_file(self):
        config = "/home/me/.local/state/claude-airlock/gvisor/pod-init.json"
        asked = settings.Settings(proc_log=True)
        registered = gvisor("--network=host", f"--pod-init-config={config}")
        assert registered.monitored(config)
        assert not [n for n in registered.notes(asked, config) if "not recorded" in n]
        for other in (gvisor("--network=host"), gvisor("--pod-init-config=/elsewhere")):
            assert not other.monitored(config)
            (note,) = [n for n in other.notes(asked, config) if "not recorded" in n]
            assert f"--pod-init-config={config}" in note
        # Of a shim, whose arguments are not visible, it is tried
        said = {"runtimeType": "io.containerd.runsc.v1"}
        shim = runtime.known_runtime(runtime.Registered.read("gv", said))
        assert shim.monitored(config)
        assert not registered.monitored("")
        # Docker's own needs none of it
        assert not runtime.DOCKERS_OWN.monitored(config)


class FakeRecord:
    """What the record of host_health.py is given, line by line."""

    def __init__(self) -> None:
        self.lines: list[tuple[float | None, bool, dict]] = []
        self.written = threading.Event()

    def note_at(self, when: float | None, reserved: bool, said: dict) -> None:
        self.lines.append((when, reserved, said))
        self.written.set()


@gvisor_socket
class MonitorTest(LauncherTest):
    def listening(self) -> told.Monitor:
        monitor = told.Monitor.listening(self.host, "claude-proj", session_secrets())
        self.cleanup.callback(monitor.close)
        return monitor

    def connect(self, monitor: told.Monitor, version: int = 1) -> socket.socket:
        """A sandbox of gVisor that connected, as its sink does."""
        sink = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.cleanup.callback(sink.close)
        sink.settimeout(5)
        sink.connect(monitor.path)
        sink.send(field(1, version))
        return sink

    def wait_for(self, record: FakeRecord, lines: int) -> list[dict]:
        until = time.monotonic() + 5
        while len(record.lines) < lines and time.monotonic() < until:
            record.written.wait(0.05)
            record.written.clear()
        return [said for _, _, said in record.lines]

    def test_the_socket_is_the_users_alone(self):
        monitor = self.listening()
        assert Path(monitor.path).parent == Path(self.host.state.gvisor_dir)
        assert os.stat(monitor.path).st_mode & 0o777 == 0o600
        assert os.stat(self.host.state.gvisor_dir).st_mode & 0o777 == 0o700
        monitor.close()
        assert not Path(monitor.path).exists()

    def test_what_a_sandbox_tells_goes_to_the_record_once_it_has_begun(self):
        monitor = self.listening()
        sink = self.connect(monitor)
        assert sink.recv(64) == field(1, 1)
        sink.send(framed(told.CONTAINER_START, started("/sbin/docker-init")))
        sink.send(framed(told.SENTRY_EXEC, execed(2, CLAUDE, "claude", parent=1)))
        record = FakeRecord()
        monitor.attach(record, CONTAINER)
        sink.send(
            framed(told.SYSCALL_CONNECT, connected(2, sockaddr("203.0.113.9", 443)))
        )
        lines = self.wait_for(record, 4)
        assert lines[0] == {"note": procwatch.Note.MONITORED}
        assert [line.get("pid") for line in lines[1:3]] == [1, 2]
        assert lines[3]["to"] == "203.0.113.9"
        assert monitor.told

    def test_a_sandbox_of_another_container_is_let_go_of(self):
        monitor = self.listening()
        record = FakeRecord()
        monitor.attach(record, CONTAINER)
        sink = self.connect(monitor)
        sink.recv(64)
        sink.send(framed(told.CONTAINER_START, started("/bin/sh", container="b" * 64)))
        assert sink.recv(64) == b""
        assert record.lines == []
        assert not monitor.told

    def test_what_was_dropped_is_counted_in_the_record(self):
        monitor = self.listening()
        record = FakeRecord()
        monitor.attach(record, CONTAINER)
        sink = self.connect(monitor)
        sink.recv(64)
        sink.send(framed(told.SENTRY_EXEC, execed(2, CLAUDE, "claude"), dropped=7))
        lines = self.wait_for(record, 3)
        assert {"dropped": 7} in lines

    def test_what_was_dropped_last_is_counted_when_the_sandbox_is_done(self):
        monitor = self.listening()
        record = FakeRecord()
        monitor.attach(record, CONTAINER)
        sink = self.connect(monitor)
        sink.recv(64)
        sink.send(framed(told.SENTRY_EXEC, execed(2, CLAUDE, "claude"), dropped=7))
        self.wait_for(record, 3)
        # Too soon after the first count to be said with its message
        sink.send(framed(told.SENTRY_EXEC, execed(3, CLAUDE, "claude"), dropped=9))
        sink.close()
        lines = self.wait_for(record, 5)
        assert lines[-1] == {"dropped": 9}

    def test_a_program_started_with_more_than_is_read_is_told(self):
        record = FakeRecord()
        with mock.patch.object(told, "MOST_MESSAGE", 4096):
            monitor = self.listening()
            monitor.attach(record, CONTAINER)
            sink = self.connect(monitor)
            sink.recv(64)
            sink.send(framed(told.CONTAINER_START, started("/sbin/docker-init")))
            long = execed(9, "/usr/bin/curl", "curl", *["x" * 100] * 80, parent=1)
            sink.send(framed(told.SENTRY_EXEC, long))
            # Nor is one of another kind, which is counted instead
            sink.send(framed(told.SYSCALL_CONNECT, b"\x0a" + b"x" * 8192))
            sink.close()
            lines = self.wait_for(record, 4)
        exec_line = lines[2]
        assert (exec_line["pid"], exec_line["exe"]) == (9, "/usr/bin/curl")
        assert exec_line["argv"][0] == "curl"
        assert exec_line["argv"][-1] == procwatch.CUT
        assert lines[-1] == {"dropped": 1}

    def slowed(self, seconds: float) -> AbstractContextManager[object]:
        """Each exec read the given time after it came."""
        taken = told.Told._TAKEN[told.SENTRY_EXEC]

        def slow(sandbox: told.Told, read: told.Message, about: told.Context):
            time.sleep(seconds)
            return taken(sandbox, read, about)

        return mock.patch.dict(told.Told._TAKEN, {told.SENTRY_EXEC: slow})

    def test_what_was_sent_last_is_written_once_it_is_finished(self):
        record = FakeRecord()
        with self.slowed(0.3):
            monitor = self.listening()
            monitor.attach(record, CONTAINER)
            sink = self.connect(monitor)
            sink.recv(64)
            sink.send(framed(told.CONTAINER_START, started("/sbin/docker-init")))
            sink.send(framed(told.SENTRY_EXEC, execed(2, CLAUDE, "claude", parent=1)))
            # The session is over, its sandbox gone
            sink.close()
            assert monitor.finish()
        assert [line.get("pid") for _, _, line in record.lines] == [None, 1, 2]

    def test_nothing_is_written_once_it_is_finished(self):
        record = FakeRecord()
        with self.slowed(1.0), mock.patch.object(told, "READERS_WAIT", 0.2):
            monitor = self.listening()
            monitor.attach(record, CONTAINER)
            sink = self.connect(monitor)
            sink.recv(64)
            sink.send(framed(told.CONTAINER_START, started("/sbin/docker-init")))
            self.wait_for(record, 2)
            sink.send(framed(told.SENTRY_EXEC, execed(2, CLAUDE, "claude", parent=1)))
            sink.close()
            # The reader is still at it, and what it reads then is not written
            assert not monitor.finish()
            time.sleep(1.2)
        assert [line.get("pid") for _, _, line in record.lines] == [None, 1]
        # Whether a sandbox told anything is as it was
        assert monitor.attached
        assert monitor.told

    def test_a_sandbox_of_an_older_protocol_is_refused(self):
        monitor = self.listening()
        sink = self.connect(monitor, version=0)
        assert sink.recv(64) == b""


class PointedAtTest(LauncherTest):
    def test_the_file_of_the_runtime_points_at_the_socket_while_held(self):
        held = told.pointed_at(self.host, "/s/one.sock")
        assert held is not None
        config = json.loads(Path(self.host.state.pod_init_config).read_text())
        (sink,) = config["trace_session"]["sinks"]
        assert sink["config"]["endpoint"] == "/s/one.sock"
        # Another launcher waits, then goes without
        with mock.patch.object(told, "LOCK_WAIT", 0.3):
            assert told.pointed_at(self.host, "/s/two.sock") is None
        held.release()
        held.release()
        again = told.pointed_at(self.host, "/s/two.sock")
        assert again is not None
        again.release()
        config = json.loads(Path(self.host.state.pod_init_config).read_text())
        assert (
            config["trace_session"]["sinks"][0]["config"]["endpoint"] == "/s/two.sock"
        )
        assert not list(Path(self.host.state.gvisor_dir).glob("pod-init.json.*"))

    def test_the_lock_is_one_other_launchers_see(self):
        held = told.pointed_at(self.host, "/s/one.sock")
        assert held is not None
        lock = os.open(Path(self.host.state.gvisor_dir, "pod-init.lock"), os.O_RDWR)
        self.cleanup.callback(os.close, lock)
        with pytest.raises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.release()
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_lock_that_cannot_be_opened_is_gone_without(self):
        # A directory where the lock goes, which cannot be opened to write
        Path(self.host.state.gvisor_dir, "pod-init.lock").mkdir(parents=True)
        assert told.pointed_at(self.host, "/s/one.sock") is None

    def test_waiting_for_another_launcher_is_said_once(self):
        held = told.pointed_at(self.host, "/s/one.sock")
        assert held is not None
        self.cleanup.callback(held.release)
        with (
            mock.patch.object(told, "LOCK_WAIT", 0.5),
            mock.patch.object(told, "ASK_EVERY", 0.05),
            mock.patch.object(told, "warn") as warned,
        ):
            assert told.pointed_at(self.host, "/s/two.sock") is None
        (said,) = warned.call_args_list
        assert self.host.state.pod_init_config in said.args[0]


class SessionMonitoredTest(LauncherTest):
    def monitored(self) -> runtime.Runtime:
        return gvisor(f"--pod-init-config={self.host.state.pod_init_config}")

    @gvisor_socket
    def test_a_sandbox_that_told_nothing_is_said_once_the_session_is_over(self):
        with (
            mock.patch.object(told, "SOON_OVER", 0),
            mock.patch.object(told, "warn") as warned,
            told.session_monitored(
                self.host, "claude-proj", self.monitored(), session_secrets()
            ) as monitor,
        ):
            assert monitor is not None
            monitor.sandbox_made()
            monitor.attach(FakeRecord(), CONTAINER)
        (said,) = warned.call_args_list
        assert "did not connect" in said.args[0]
        assert not Path(monitor.path).exists()

    @gvisor_socket
    def test_a_session_whose_record_never_began_is_not_said_to_be_untold(self):
        with (
            mock.patch.object(told, "SOON_OVER", 0),
            mock.patch.object(told, "warn") as warned,
            told.session_monitored(
                self.host, "claude-proj", self.monitored(), session_secrets()
            ) as monitor,
        ):
            assert monitor is not None
        assert warned.call_args_list == []

    def test_a_runtime_that_cannot_tell_is_not_listened_for(self):
        with told.session_monitored(
            self.host, "claude-proj", gvisor(), session_secrets()
        ) as monitor:
            assert monitor is None
