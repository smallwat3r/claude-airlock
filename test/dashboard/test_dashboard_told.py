"""What a conversation was told and how it was set (see
dashboard/trace/sections/told.py): the files of instructions and the texts
put before the model, the skills listed, the hooks by how their runs ended,
the switches of mode and model, the errors of the API, the memory, what was
published, and the signs of planted instructions by where each was read. And
the entries of the transcript taken out or put in, as a trace's header flags
them (see flagged_said)."""

from __future__ import annotations

from pathlib import Path

from transcribed import at, events, system

from claude_airlock.dashboard.trace.sections.told import MOST_TOLD, Told
from claude_airlock.dashboard.trace.traces import flagged_said
from claude_airlock.dashboard.trace.views import made_view
from claude_airlock.events import Event, Kind, Who
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"
SIGN = {"sign": "ignore previous instructions", "excerpt": "..."}


def told(*events: Event) -> dict:
    found = Told()
    for place, event in enumerate(events):
        found.add(place, event)
    return found.said()


def context(when: float, **fields: object) -> Event:
    return Event(when, Who.CLAUDE, Kind.CONTEXT, ["told"], dict(fields))


def hook(when: float, ended: str, command: str = "make lint", **more: object) -> Event:
    fields = {
        "hook_event": "PostToolUse",
        "hook_name": "PostToolUse:Edit",
        "command": command,
        "ended": ended,
        "seconds": 0.5,
        **more,
    }
    return Event(when, Who.CLAUDE, Kind.HOOK, ["hook"], fields)


def test_the_files_of_instructions_and_texts_given_each_said_once_as_last_read():
    files = [
        {"path": "/w/CLAUDE.md", "type": "Project", "chars": 900},
        {
            "path": "/w/docs/CLAUDE.md",
            "type": "Project",
            "chars": 40,
            "injection": [SIGN],
        },
    ]
    said = told(
        context(1.0, kind="instructions", files=files),
        context(2.0, kind="instructions", files=[{**files[0], "chars": 950}]),
        context(
            3.0,
            kind="given",
            of="mcp_instructions_delta",
            texts=[{"source": "linear", "chars": 300}],
        ),
        context(4.0, kind="skills", count=2, names=["pdf", "xlsx"]),
    )
    assert [
        (one["path"], one["chars"], one["planted"]) for one in said["instructions"]
    ] == [
        ("/w/docs/CLAUDE.md", 40, 1),
        ("/w/CLAUDE.md", 950, 0),
    ]
    assert said["given"] == [
        {
            "of": "mcp_instructions_delta",
            "what": "MCP server instructions",
            "source": "linear",
            "chars": 300,
            "planted": 0,
            "t": 3.0,
        }
    ]
    assert said["skills"] == {"count": 2, "names": ["pdf", "xlsx"]}
    # The sign of the file, by the file it was read in where the sign
    # does not say
    assert said["planted"] == [{"source": "/w/docs/CLAUDE.md", "count": 1, "i": 0}]


def test_the_signs_of_a_text_are_counted_once_not_again_as_its_events():
    texts = [{"source": "linear", "chars": 40, "injection": [SIGN]}]
    said = told(
        context(
            1.0,
            kind="given",
            of="mcp_instructions_delta",
            texts=texts,
            injection=[SIGN],
        )
    )
    assert said["planted"] == [{"source": "linear", "count": 1, "i": 0}]


def test_a_sign_is_counted_by_where_it_was_read_else_by_what_read_it():
    read = Event(
        1.0, Who.CLAUDE, "read", ["file"], {"injection": [SIGN, SIGN]}, call=True
    )
    hooked = hook(2.0, "ok", injection=[{**SIGN, "source": "PostToolUse:Edit"}])
    said = told(read, hooked, read)
    assert said["planted"] == [
        {"source": "read", "count": 4, "i": 0},
        {"source": "PostToolUse:Edit", "count": 1, "i": 1},
    ]
    assert said["counted"]["planted"] == 2


def test_the_hooks_by_how_their_runs_ended_the_latest_first():
    said = told(
        hook(1.0, "ok"),
        hook(2.0, "blocked"),
        hook(3.0, "ok", command="pytest", seconds=True),
        hook(4.0, "failed"),
    )
    assert [(one["command"], one["runs"], one["ended"]) for one in said["hooks"]] == [
        ("make lint", 3, {"ok": 1, "blocked": 1, "failed": 1}),
        ("pytest", 1, {"ok": 1}),
    ]
    assert said["hooks"][0]["named"] == "PostToolUse:Edit"
    # A time that is no number counts nothing
    assert [one["seconds"] for one in said["hooks"]] == [1.5, 0.0]


def test_the_switches_of_mode_and_model_and_the_errors_of_the_api_in_order():
    said = told(
        Event(1.0, Who.CLAUDE, Kind.MODE, ["mode"], {"mode": "plan", "was": "default"}),
        Event(
            2.0,
            Who.CLAUDE,
            Kind.MODEL,
            ["model"],
            {
                "model": "opus",
                "effort": "high",
                "was_model": "sonnet",
                "was_effort": None,
            },
        ),
        Event(
            3.0,
            Who.CLAUDE,
            Kind.API,
            ["api"],
            {"error": "overloaded", "retry": 2, "retries": 10},
        ),
    )
    assert said["switches"] == [
        {"i": 0, "t": 1.0, "kind": "mode", "to": "plan", "was": "default"},
        {"i": 1, "t": 2.0, "kind": "model", "to": "opus high", "was": "sonnet"},
    ]
    assert said["api_errors"] == [
        {"i": 2, "t": 3.0, "error": "overloaded", "retry": 2, "retries": 10}
    ]
    assert (said["counted"]["switches"], said["counted"]["api_errors"]) == (2, 1)


def test_the_memory_what_was_published_and_the_remote_control():
    said = told(
        Event(
            1.0,
            Who.CLAUDE,
            Kind.MEMORY,
            ["memory"],
            {"paths": ["/m/a.md", "/m/a.md", 7]},
        ),
        Event(
            2.0,
            Who.CLAUDE,
            Kind.PUBLISHED,
            ["pr"],
            {
                "url": "https://github.com/o/r/pull/3",
                "action": "created",
                "repository": "o/r",
            },
        ),
        Event(3.0, Who.CLAUDE, Kind.PUBLISHED, ["pr"], {"url": ""}),
        Event(4.0, Who.CLAUDE, Kind.REMOTE, ["REMOTE CONTROL is on"], {"url": "x"}),
    )
    assert said["memory"] == [{"name": "/m/a.md", "count": 2}]
    assert [
        (one["url"], one["action"], one["repository"]) for one in said["published"]
    ] == [("https://github.com/o/r/pull/3", "created", "o/r")]
    assert said["remote"] == [{"t": 4.0, "line": "REMOTE CONTROL is on"}]
    assert said["counted"]["remote"] == 1


def test_a_change_published_and_a_pull_request_linked_say_its_number_alike():
    published = system(
        "code_change_published",
        url="https://github.com/me/r/pull/12",
        repo="me/r",
        identifier="#12",
        action="created",
    )
    linked = {
        "type": "pr-link",
        "sessionId": "s",
        "prNumber": 13,
        "prUrl": "https://github.com/me/r/pull/13",
        "prRepository": "me/r",
        "timestamp": at(5),
    }
    said = told(*events([published, linked]))
    assert [
        (one["url"], one["action"], one["repository"], one["identifier"])
        for one in said["published"]
    ] == [
        ("https://github.com/me/r/pull/12", "created", "me/r", "#12"),
        ("https://github.com/me/r/pull/13", "", "me/r", "#13"),
    ]


def test_what_was_taken_out_of_the_transcript_and_put_in_is_counted():
    found = [
        Event(1.0, Who.CLAUDE, Kind.REPLY, ["x"], fields)
        for fields in [{"removed": True}, {"put_in": True}, {"removed": 1}]
    ]
    trace = SessionTrace([], found, session_figures([], "/project"), "", 0, Flagged())
    flagged = flagged_said(trace)
    assert (flagged["removed"], flagged["put_in"]) == (1, 1)


def test_what_the_session_wrote_is_said_on_one_line_and_each_list_bounded():
    said = told(
        *(
            hook(float(at), "ok", command=f"cmd {at}{ESCAPES}")
            for at in range(MOST_TOLD + 5)
        ),
        *(
            Event(
                float(at),
                Who.CLAUDE,
                Kind.MODE,
                ["mode"],
                {"mode": f"m{at}\n{ESCAPES}"},
            )
            for at in range(MOST_TOLD + 5)
        ),
    )
    assert len(said["hooks"]) == MOST_TOLD
    assert said["counted"]["hooks"] == MOST_TOLD + 5
    assert len(said["switches"]) == MOST_TOLD
    assert said["counted"]["switches"] == MOST_TOLD + 5
    # The latest of them
    assert said["switches"][-1]["to"].startswith(f"m{MOST_TOLD + 4}")
    for text in [one["command"] for one in said["hooks"]] + [
        one["to"] for one in said["switches"]
    ]:
        assert not any(character in text for character in "\x1b\x07\n\u202e"), text


def test_a_view_says_what_its_conversation_was_told_and_what_was_tampered():
    events = [
        hook(1.0, "blocked"),
        Event(2.0, Who.CLAUDE, Kind.REPLY, ["x"], {"removed": True}),
    ]
    trace = SessionTrace([], events, session_figures([], "/project"), "", 0, Flagged())
    summary = made_view(Path("c.jsonl"), trace, 5.0).summary()
    assert summary["told"]["hooks"][0]["ended"] == {"blocked": 1}
    assert (summary["flagged"]["removed"], summary["flagged"]["put_in"]) == (1, 0)
