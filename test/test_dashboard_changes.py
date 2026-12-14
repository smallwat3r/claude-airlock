"""The files a conversation changed (see dashboard/trace/sections/changes.py):
each with the calls that changed it, when, in which turn, why, the lines
added and removed, and whether the call failed."""

from __future__ import annotations

from pathlib import Path

from claude_airlock.dashboard.trace.sections.changes import (
    MOST_CHANGES,
    MOST_FILES,
    Changes,
)
from claude_airlock.dashboard.trace.views import Section, TraceView, made_view
from claude_airlock.events import Event, Kind, Stage, Who
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def prompt(when: float) -> Event:
    return Event(when, Who.USER, Kind.PROMPT, ["go"], {})


def edit(
    when: float,
    link: str,
    path: str,
    added: int,
    removed: int,
    why: str = "",
    stage: Stage | None = None,
) -> Event:
    """An Edit call as the trace tells it, its diff among its lines."""
    lines = [f"file: {path}", "diff: @@ -1 +1 @@", "diff:  same"]
    lines += ["diff: +new"] * added + ["diff: -old"] * removed
    asked = {"file_path": path, "old_string": "old", "new_string": "new"}
    fields: dict = {"tool": "Edit", "id": f"toolu_{link}", "input": asked}
    if why:
        asked["description"] = why
    if stage is None:
        fields |= {"failed": False, "seconds": 0.1}
    else:
        fields["stage"] = stage
    return Event(when, Who.CLAUDE, "edit", lines, fields, link, call=True)


def write(when: float, link: str, path: str, content: str) -> Event:
    fields = {
        "tool": "Write",
        "id": f"toolu_{link}",
        "input": {"file_path": path, "content": content},
        "failed": True,
        "seconds": 0.1,
        "outside_project": True,
    }
    return Event(when, Who.CLAUDE, "write", [f"file: {path}"], fields, link, call=True)


def changes_of(*events: Event) -> dict:
    made = Changes()
    for place, event in enumerate(events):
        made.add(place, event)
    return made.said()


def test_each_file_is_said_with_the_calls_that_changed_it_in_turn_order():
    said = changes_of(
        prompt(0.0),
        edit(1.0, "1", "/p/a.py", 3, 1, why="Fix a"),
        prompt(5.0),
        write(6.0, "2", "/etc/b.conf", "one\ntwo\n"),
        edit(7.0, "3", "/p/a.py", 0, 2),
        Event(
            8.0, Who.CLAUDE, "read", ["file: /p/c.py"], {"tool": "Read"}, "4", call=True
        ),
    )
    first, second = said["files"]
    assert (first["path"], first["outside"]) == ("/p/a.py", False)
    assert [one["link"] for one in first["changes"]] == ["1", "3"]
    assert [one["turn"] for one in first["changes"]] == [1, 2]
    assert first["changes"][0] == {
        "i": 1,
        "link": "1",
        "t": 1.0,
        "turn": 1,
        "tool": "Edit",
        "why": "Fix a",
        "added": 3,
        "removed": 1,
        "failed": False,
    }
    assert (first["added"], first["removed"], first["failed"]) == (3, 3, 0)
    assert (first["first"], first["last"]) == (1.0, 7.0)
    # A write says the lines it put there, and this one failed
    assert (second["path"], second["outside"]) == ("/etc/b.conf", True)
    assert (second["added"], second["removed"], second["failed"]) == (2, 0, 1)
    assert (said["changes"], said["added"], said["removed"]) == (3, 5, 3)


def test_a_call_told_apart_from_its_result_is_undecided_until_it_comes():
    started = edit(1.0, "1", "/p/a.py", 1, 0, stage=Stage.CALL)
    said = changes_of(started)
    assert said["files"][0]["changes"][0]["failed"] is None
    result = Event(
        2.0,
        Who.CLAUDE,
        "edit",
        ["result"],
        {"stage": Stage.RESULT, "failed": True},
        "1",
        call=True,
    )
    said = changes_of(started, result)
    assert said["files"][0]["changes"][0]["failed"] is True
    # Of a trace read whole, one whose result has not come is undecided too
    whole = edit(1.0, "1", "/p/a.py", 1, 0)
    del whole.fields["failed"]
    assert changes_of(whole)["files"][0]["changes"][0]["failed"] is None


def test_a_path_is_said_on_one_line():
    said = changes_of(edit(1.0, "1", f"/p/{ESCAPES}.py", 1, 0))
    assert "\x1b" not in said["files"][0]["path"]


def test_files_and_calls_past_the_most_are_counted():
    many = [
        edit(float(at), str(at), f"/p/{at}.py", 1, 0) for at in range(MOST_FILES + 3)
    ]
    said = changes_of(*many)
    assert len(said["files"]) == MOST_FILES
    assert said["unlisted"] == 3
    often = [
        edit(float(at), str(at), "/p/a.py", 1, 0) for at in range(MOST_CHANGES + 2)
    ]
    (only,) = changes_of(*often)["files"]
    assert (len(only["changes"]), only["more"], only["added"]) == (
        MOST_CHANGES,
        2,
        MOST_CHANGES + 2,
    )


def a_view(*events: Event) -> TraceView:
    trace = SessionTrace(
        [], list(events), session_figures([], "/project"), "", 0, Flagged()
    )
    return made_view(Path("c.jsonl"), trace, 9.0)


def test_a_trace_s_summary_counts_its_changes_which_a_page_asks_for_apart():
    view = a_view(prompt(0.0), edit(1.0, "1", "/p/a.py", 3, 1))
    assert view.summary()["changes"] == {
        "files": 1,
        "unlisted": 0,
        "changes": 1,
        "added": 3,
        "removed": 1,
    }
    changed = view.section(Section.CHANGES)["files"]
    assert [one["path"] for one in changed] == ["/p/a.py"]
