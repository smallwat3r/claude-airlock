"""Which of the sessions whose records a conversation's trace holds are its
own (see report/records/owners.py): by what their launchers noted as each
was over, the first transcript each saw written that a session begun
before it did not write first, and none while one of them is not noted
over. A plain --trace picks the latest session's by the same rule. And
whose an event of the trace is, by the container the launcher names."""

from __future__ import annotations

import itertools
import math
import time
import unittest.mock
from pathlib import Path

import pytest
from dashboard_harness import noted_start
from harness import LauncherTest, prompts_at

from claude_airlock import state
from claude_airlock.dashboard.trace import views
from claude_airlock.events import Event, Kind, Who
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.report import trace
from claude_airlock.report.records.owners import (
    container_of,
    of_another,
    own_containers,
)

# All the time there is, for the sessions that ran in it
ALL_ALONG = (0.0, math.inf)
FIRST, SECOND = "claude-proj", "claude-proj-2"


def test_an_event_is_another_sessions_by_the_container_the_launcher_names():
    def named(who: Who, what: str, container: str, call: bool = False) -> Event:
        return Event(1.0, who, what, ["x"], {"container": container}, call=call)

    own = frozenset({FIRST})
    # What the launcher recorded or noted in the other's container: of
    # the sandbox, and of its claude or a subagent of it
    for theirs in (
        named(Who.SANDBOX, Kind.EXEC, SECOND),
        named(Who.SANDBOX, Kind.REQUEST, SECOND),
        named(Who.CLAUDE, Kind.REQUEST, SECOND),
        named(Who.AGENT, Kind.REQUEST, SECOND),
        named(Who.CLAUDE, Kind.CHANGED, SECOND),
    ):
        assert of_another(theirs, own)
        # None where its own are not known, nor one of its own
        assert not of_another(theirs, None)
        assert not of_another(theirs, frozenset({FIRST, SECOND}))
    # What a transcript holds is the conversation's, whatever a session
    # has it name: a call of a tool named as a kind the launchers note is
    # of no kind
    for forged in (
        named(Who.CLAUDE, Kind.REQUEST, SECOND, call=True),
        named(Who.CLAUDE, Kind.REPLY, SECOND),
        named(Who.USER, Kind.PROMPT, SECOND),
    ):
        assert container_of(forged) == ""
        assert not of_another(forged, own)
    # So is what names no container, a line the launcher could not read
    unreadable = Event(1.0, Who.SANDBOX, Kind.TRANSCRIPT, ["x"], {})
    assert not of_another(unreadable, own)


class OwnersTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def ticking(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each note a second after the one before: two noted in one
        moment are of sessions that ran together, as far as the record
        tells, and a check notes them faster than its clock ticks."""
        ticks = itertools.count(state.stamp_now())
        monkeypatch.setattr(state, "stamp_now", lambda: next(ticks))

    def transcript(self, session: str) -> tuple[Path, str]:
        """A transcript of the project, and where it is below the directory
        of projects, as a launcher notes it."""
        path = self.write_transcript(session, [{"type": "user"}])
        return path, f"{transcript_dir_name(str(self.project))}/{path.name}"

    def test_of_two_sessions_side_by_side_each_conversation_is_its_own(self):
        noted_start(self, FIRST)
        noted_start(self, SECOND)
        first, first_named = self.transcript("aaaa")
        second, second_named = self.transcript("bbbb")
        # The second's launcher saw the first's transcript written before
        # its own, as each sees what the other writes
        started.note_end(self.host, SECOND, [first_named, second_named], 2)
        started.note_end(self.host, FIRST, [first_named, second_named], 2)
        assert own_containers(self.host, first, ALL_ALONG) == {FIRST}
        assert own_containers(self.host, second, ALL_ALONG) == {SECOND}

    def test_a_conversation_carried_on_in_a_later_session_is_the_own_of_both(self):
        path, named = self.transcript("aaaa")
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [named], 1)
        noted_start(self, SECOND)
        started.note_end(self.host, SECOND, [named], 1)
        assert own_containers(self.host, path, ALL_ALONG) == {FIRST, SECOND}

    def test_not_known_while_a_session_of_its_time_is_not_noted_over(self):
        path, named = self.transcript("aaaa")
        noted_start(self, FIRST)
        noted_start(self, SECOND)
        started.note_end(self.host, FIRST, [named], 1)
        assert own_containers(self.host, path, ALL_ALONG) is None
        # Over, its launcher killed: no word of what it wrote
        noted_start(self, SECOND)
        assert own_containers(self.host, path, ALL_ALONG) is None

    def test_only_the_sessions_of_its_time_count(self):
        path, named = self.transcript("aaaa")
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [named], 1)
        (stay,) = started.noted_stays(self.host)
        assert stay.over is not None
        # A session that runs now, after the conversation's time
        noted_start(self, SECOND)
        assert own_containers(self.host, path, (stay.start, stay.over)) == {FIRST}
        assert own_containers(self.host, path, None) is None

    def test_none_where_no_session_noted_it(self):
        path, _ = self.transcript("aaaa")
        _, other = self.transcript("bbbb")
        assert own_containers(self.host, path, ALL_ALONG) is None
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [other], 1)
        assert own_containers(self.host, path, ALL_ALONG) is None

    def test_a_session_whose_own_is_gone_is_passed_over_by_trace_and_view(self):
        noted_start(self, FIRST)
        first, first_named = self.transcript("aaaa")
        started.note_end(self.host, FIRST, [first_named], 1)
        noted_start(self, SECOND)
        gone, gone_named = self.transcript("bbbb")
        later, later_named = self.transcript("cccc")
        started.note_end(self.host, SECOND, [gone_named, later_named], 2)
        # Its own neither here nor copied: what it wrote after is not
        # taken for it
        gone.unlink()
        picked, _ = trace._latest(self.host, trace._traced_files(self.host))
        assert picked == first
        assert own_containers(self.host, first, ALL_ALONG) == {FIRST}
        assert own_containers(self.host, later, ALL_ALONG) is None

    def test_the_view_of_a_conversation_ties_by_its_own_sessions(self):
        began = time.time()
        noted_start(self, FIRST)
        path = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        named = f"{transcript_dir_name(str(self.project))}/{path.name}"
        started.note_end(self.host, FIRST, [named], 1)
        given: list[frozenset[str] | None] = []
        tied = views.tied

        def spied(events: list, own: frozenset[str] | None = None) -> object:
            given.append(own)
            return tied(events, own)

        with unittest.mock.patch.object(views, "tied", spied):
            views.made_trace(self.host, path)
        assert given == [{FIRST}]
