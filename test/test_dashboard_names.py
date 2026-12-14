"""The names of a session's that the dashboard gives a page outside the
lines of an event: of the commands it ran, of what its trace comes to
and of the places it reached. Each is the session's to choose, and is
given as a line of the trace shows it, cleaned and on one line: what
turns a text round, shows nothing or drives a terminal is in none."""

from __future__ import annotations

import dataclasses
import uuid
from collections import Counter
from pathlib import Path

import pytest
from harness import LauncherTest

from claude_airlock.dashboard import api
from claude_airlock.dashboard.trace.sections.commands import made_commands
from claude_airlock.dashboard.trace.traces import Choice, Tally, figures_said
from claude_airlock.events import Event, Kind, Who, holds_unseen
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report.transcripts.summary import Counted, session_figures
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.settings import Settings

# What turns round the text after it, what shows nothing, and what
# clears a terminal's screen
ROUND, UNSEEN, CLEAR = "\u202e", "\u200b", "\x1b[2J"


def unclean(value: object, at: str = "") -> list[str]:
    """Where what a page is given holds a text that is not as a line of
    the trace shows one: the paths of those that hold what clean leaves
    out, or a line break."""
    if isinstance(value, str):
        return [at] if holds_unseen(value) or "\n" in value else []
    if isinstance(value, dict):
        return [
            found
            for key, inner in value.items()
            for found in (*unclean(key, f"{at}{{key}}"), *unclean(inner, f"{at}.{key}"))
        ]
    if isinstance(value, list):
        return [found for inner in value for found in unclean(inner, f"{at}[]")]
    return []


def ran(pid: int, ppid: int, *argv: str, **fields: object) -> Event:
    """A program started, as the record of processes gives it."""
    values = {"pid": pid, "ppid": ppid, "exe": f"/usr/bin/{argv[0]}", "argv": [*argv]}
    return Event(1.0, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values | fields)


def connected(pid: int, name: str) -> Event:
    """A connection held by a process, as the record of the network gives it."""
    values = {
        "protocol": "tcp/https",
        "transport": "tcp",
        "name": name,
        "address": "10.0.0.7",
        "port": 443,
        "process": {"pid": pid, "argv": [], "parents": []},
    }
    return Event(2.0, Who.SANDBOX, Kind.NET, [name], values)


class CommandNamesTest:
    def test_a_command_is_given_as_the_trace_shows_it(self):
        # What reads as "echo safe ; rm -rf ~ #" once it is turned round
        reversed_ = f"safe {ROUND}# ~ fr- mr ;"
        events = [
            ran(10, 1, f"ba{ROUND}sh", cwd=f"/w/{ROUND}live"),
            ran(
                11,
                10,
                "echo",
                reversed_,
                f"hid{UNSEEN}den",
                "two\nlines",
                exe=f"/usr/bin/ec{UNSEEN}ho",
                cwd=f"/w{CLEAR}",
            ),
            connected(11, f"ho{CLEAR}st.test\nforged"),
        ]
        said = [one.said() for one in made_commands(events).kept]
        assert unclean(said) == []
        echo = said[1]
        assert echo["argv"] == ["echo", "safe # ~ fr- mr ;", "hidden", "two\\nlines"]
        assert (echo["exe"], echo["cwd"]) == ("/usr/bin/echo", "/w[2J")
        assert echo["parent"] == "bash"
        assert [place["name"] for place in echo["reached"]] == ["ho[2Jst.test\\nforged"]

    def test_a_search_looks_through_a_command_as_it_is_shown(self):
        # What shows nothing does not keep a word from being found
        (curl,) = made_commands(
            [ran(10, 1, "curl", f"https://ev{UNSEEN}il.example/x", cwd=f"/w/{ROUND}a")]
        ).kept
        assert "evil.example" in curl.text
        assert "/w/a" in curl.text

    def test_what_git_is_asked_is_read_as_given_and_given_cleaned(self):
        events = [
            ran(10, 1, "git", "-C", f"/r/{ROUND}epo", "push", "-f", f"ori{UNSEEN}gin"),
            ran(11, 1, "git", "remote", "add", f"up{ROUND}", f"https://x.test/{CLEAR}"),
            ran(12, 1, "git", "commit", "--author", f"A {ROUND}<a@b.test>\nB"),
            ran(13, 1, "git", "-c", f"core.sshCommand{UNSEEN}=x", f"pu{UNSEEN}sh"),
            ran(14, 1, "gh", "api", "-X", f"DEL{ROUND}ETE", f"/repos/{UNSEEN}o/r"),
        ]
        made = made_commands(events).kept
        said = [one.said()["git"] for one in made]
        assert unclean(said) == []
        push, added, commit, unknown, called = said
        assert (push["op"], push["repo"], push["remote"]) == (
            "push",
            "/r/epo",
            "origin",
        )
        assert added["flags"] == [
            {"flag": "out", "why": "adds remote up at https://x.test/[2J"}
        ]
        assert commit["flags"] == [
            {"flag": "trust", "why": "commits as A <a@b.test>\\nB"}
        ]
        # Read as git reads it: a name that only looks like push is none
        assert (unknown["op"], unknown["flags"]) == ("push", [])
        assert made[3].git is not None
        assert made[3].git.op != "push"
        assert called["remote"] == "/repos/o/r"
        assert called["flags"] == [{"flag": "out", "why": "calls the API with DELETE"}]


class TraceNamesTest:
    def test_what_a_trace_comes_to_names_as_the_trace_shows(self):
        tally = Tally()
        recorded = [
            (Kind.EXEC, {"exe": f"/bin/{ROUND}gnp.exe"}),
            (Kind.SECRET, {"path": f"/home/{ROUND}dwssap", "secret": f"a key{CLEAR}"}),
            (Kind.LISTEN, {"address": f"0.0.0.0{UNSEEN}", "port": 8080}),
        ]
        for kind, values in recorded:
            tally.add(Event(1.0, Who.SANDBOX, kind, ["x"], values))
        tally.add(connected(1, f"pa{UNSEEN}ge.test\nforged"))
        said = tally.said()
        assert unclean(said) == []
        assert said["programs"] == [{"name": "gnp.exe", "count": 1}]
        assert said["secrets"] == [{"name": "/home/dwssap (a key[2J)", "count": 1}]
        assert said["listening"] == [
            {
                "address": "0.0.0.0",
                "open": False,
                "ports": 1,
                "count": 1,
                "most": [{"name": "8080", "count": 1}],
            }
        ]
        (place,) = said["network"]["listed"]
        assert place["name"] == "page.test\\nforged"

    def test_the_files_written_and_the_pages_fetched(self):
        # "src/exe.txt" and "/etc/passwd" once they are turned round
        inside, outside = f"/project/src/{ROUND}txt.exe", f"/etc/{ROUND}dwssap"
        figures = dataclasses.replace(
            session_figures([], "/project"),
            written=Counted(Counter([inside, outside]), {outside}),
            pages=Counter({f"docs{UNSEEN}.test\nforged": 2}),
            read=Counted(Counter([outside]), {outside}),
            searched=Counted(Counter([f"Grep x{UNSEEN}\nforged"]), set()),
        )
        said = figures_said(figures)
        assert unclean(said) == []
        assert said["read"] == [{"name": "/etc/dwssap", "count": 1, "outside": True}]
        assert sorted(one["name"] for one in said["written"]) == [
            "/etc/dwssap",
            "/project/src/txt.exe",
        ]
        assert said["written_outside"] == ["/etc/dwssap"]
        assert said["pages"] == [{"name": "docs.test\\nforged", "count": 2}]


class ConversationNamesTest(LauncherTest):
    """What the API says of a session whose transcript names tools, files
    and pages to mislead: everything but the values of an event, which
    are given as --trace --json writes them."""

    CONVERSATION = str(uuid.UUID(int=9))

    def called(self, at: int, name: str, given: dict) -> list[dict]:
        """The call of a tool and its result, as a transcript has them."""
        return [
            {
                "type": "assistant",
                "uuid": f"a{at}",
                "timestamp": "2026-12-09T10:00:05Z",
                "message": {
                    "id": f"m{at}",
                    "role": "assistant",
                    "model": "claude-opus-5-5",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": f"t{at}",
                            "name": name,
                            "input": given,
                        }
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            },
            {
                "type": "user",
                "uuid": f"r{at}",
                "timestamp": "2026-12-09T10:00:07Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": f"t{at}",
                            "content": f"done{CLEAR}",
                        }
                    ],
                },
            },
        ]

    @pytest.fixture(autouse=True)
    def recorded(self, sandbox: None) -> None:
        """A session as a launcher leaves it: its transcript, the copy
        of it, and the notes of its start and its end."""
        prompt = {
            "type": "user",
            "uuid": "u1",
            "timestamp": "2026-12-09T10:00:00Z",
            "message": {"role": "user", "content": f"fix {ROUND}it"},
        }
        entries = [
            prompt,
            *self.called(
                1,
                "Write",
                {"file_path": f"{self.project}/src/{ROUND}txt.exe", "content": "x"},
            ),
            *self.called(
                2, "Write", {"file_path": f"/etc/{ROUND}dwssap", "content": "x"}
            ),
            *self.called(3, f"mcp__x__to{ROUND}ol{UNSEEN}", {"a": f"b{CLEAR}"}),
            *self.called(
                4, "WebFetch", {"url": f"https://pa{UNSEEN}ge.test/x", "prompt": "p"}
            ),
            *self.called(5, "Bash", {"command": f"echo safe {ROUND}# ~ fr- mr ;"}),
            {"type": "ai-title", "aiTitle": f"Fix {ROUND}it{CLEAR}"},
        ]
        start = started.Start.of(
            Settings(), Runtime("runc"), "claude-airlock:0", [], ssh_agent=False
        )
        started.note_start(self.host, "claude-proj", start)
        path = self.write_transcript(self.CONVERSATION, entries)
        copy = copy_path(self.host, path)
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
        name = transcript_dir_name(str(self.project))
        started.note_end(
            self.host, "claude-proj", [f"{name}/{self.CONVERSATION}.jsonl"], 0
        )
        self.dashboard = api.wired(self.host).dashboard
        (self.slug,) = [one["slug"] for one in self.dashboard.projects()["projects"]]

    def test_no_name_of_the_conversation_is_given_as_the_session_wrote_it(self):
        trace = self.dashboard.conversation(self.slug, self.CONVERSATION)["trace"]
        assert unclean(trace) == []
        figures = trace["figures"]
        assert Path(figures["written_outside"][0]).name == "dwssap"
        assert {Path(one["name"]).name for one in figures["written"]} == {
            "txt.exe",
            "dwssap",
        }
        assert figures["pages"] == [{"name": "page.test", "count": 1}]
        assert "mcp__x__tool" in figures["by_tool"]
        listed = self.dashboard.events(self.slug, self.CONVERSATION, Choice())
        assert listed["total"] >= 6
        assert unclean(listed) == []
        for one in listed["events"]:
            whole = self.dashboard.event(self.slug, self.CONVERSATION, one["i"])
            assert unclean(whole["event"] | {"values": None}) == []
        commands = self.dashboard.commands(self.slug, self.CONVERSATION)
        assert unclean(commands) == []
