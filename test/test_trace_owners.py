"""Which of the sessions whose records a conversation's trace holds are its
own (see report/records/owners.py): those that wrote it, by what their
launchers noted as each was over and when it was first copied, never by
the order two sessions side by side were prompted in, and none while one
of them is not noted over. Whose an event of the trace is: of the session
that ran in the container the launcher names when it happened. And the
transcript a plain --trace picks for the latest session."""

from __future__ import annotations

import itertools
import math
import os
import time
import unittest.mock
from pathlib import Path

import pytest
from dashboard_harness import first_copied, noted_start
from harness import LauncherTest, prompts_at

from claude_airlock import state
from claude_airlock.dashboard.trace import views
from claude_airlock.events import Event, Kind, Who
from claude_airlock.projects import transcript_dir_name
from claude_airlock.recording import started
from claude_airlock.recording.started import NotedStay
from claude_airlock.recording.transcripts.copies import copy_path
from claude_airlock.report import trace
from claude_airlock.report.records.owners import Sessions, container_of, sessions_of

# All the time there is, for the sessions that ran in it
ALL_ALONG = (0.0, math.inf)
FIRST, SECOND = "claude-proj", "claude-proj-2"


def named(
    who: Who, what: str, container: str, when: float = 1.0, call: bool = False
) -> Event:
    """An event that names a container, at a time."""
    return Event(when, who, what, ["x"], {"container": container}, call=call)


def test_an_event_is_another_sessions_by_the_container_the_launcher_names():
    ours, theirs = NotedStay(FIRST, 0.0, 9.0), NotedStay(SECOND, 0.0, 9.0)
    known = Sessions((ours, theirs), frozenset({ours}))
    # What the launcher recorded or noted in the other's container: of
    # the sandbox, and of its claude or a subagent of it
    for of_theirs in (
        named(Who.SANDBOX, Kind.EXEC, SECOND),
        named(Who.SANDBOX, Kind.REQUEST, SECOND),
        named(Who.CLAUDE, Kind.REQUEST, SECOND),
        named(Who.AGENT, Kind.REQUEST, SECOND),
        named(Who.CLAUDE, Kind.CHANGED, SECOND),
    ):
        assert known.another(of_theirs)
        assert known.of(of_theirs) == theirs
        # None where its own are not known, nor one of its own
        assert not Sessions((ours, theirs)).another(of_theirs)
        assert not Sessions((ours, theirs), frozenset({ours, theirs})).another(
            of_theirs
        )
    # What a transcript holds is the conversation's, whatever a session
    # has it name: a call of a tool named as a kind the launchers note is
    # of no kind
    for forged in (
        named(Who.CLAUDE, Kind.REQUEST, SECOND, call=True),
        named(Who.CLAUDE, Kind.REPLY, SECOND),
        named(Who.USER, Kind.PROMPT, SECOND),
    ):
        assert container_of(forged) == ""
        assert not known.another(forged)
    # So is what names no container, a line the launcher could not read
    unreadable = Event(1.0, Who.SANDBOX, Kind.TRANSCRIPT, ["x"], {})
    assert not known.another(unreadable)


def test_a_container_s_name_is_not_a_session():
    # The sessions of a project one after another all take one name: the
    # conversation's own on Monday and on Wednesday, another's between
    monday, tuesday, wednesday = (
        NotedStay(FIRST, 10.0, 19.0),
        NotedStay(FIRST, 20.0, 29.0),
        NotedStay(FIRST, 30.0, 39.0),
    )
    known = Sessions((monday, tuesday, wednesday), frozenset({monday, wednesday}))
    ran = [named(Who.SANDBOX, Kind.EXEC, FIRST, when) for when in (10.0, 25.0, 39.0)]
    assert [known.of(event) for event in ran] == [monday, tuesday, wednesday]
    assert [known.another(event) for event in ran] == [False, True, False]
    # What is of the time of none of them is of the next to begin, a
    # capture is started before its start is noted, else of the last
    odd = [named(Who.SANDBOX, Kind.EXEC, FIRST, when) for when in (5.0, 19.5, 50.0)]
    assert [known.of(event) for event in odd] == [monday, tuesday, wednesday]
    # Of a container no session is noted of, none of its own
    stray = named(Who.SANDBOX, Kind.EXEC, SECOND, 25.0)
    assert known.another(stray)
    assert known.of(stray) not in known.ran
    assert not Sessions(known.ran).another(stray)


class OwnersTest(LauncherTest):
    @pytest.fixture(autouse=True)
    def ticking(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each note a second after the one before: two noted in one
        moment are of sessions that ran together, as far as the record
        tells, and a check notes them faster than its clock ticks."""
        ticks = itertools.count(state.stamp_now())
        monkeypatch.setattr(state, "stamp_now", lambda: next(ticks))

    def transcript(self, session: str, copied: bool = True) -> tuple[Path, str]:
        """A transcript of the project, and where it is below the directory
        of projects, as a launcher notes it. copied: with the copy a
        launcher made of it, first added to now, as the notes tick."""
        path = self.write_transcript(session, [{"type": "user"}])
        if copied:
            first_copied(self, path)
        return path, f"{transcript_dir_name(str(self.project))}/{path.name}"

    def own(
        self, path: Path, span: tuple[float, float] | None = ALL_ALONG
    ) -> set[str] | None:
        """The containers of the sessions known to have written a
        transcript, of those of a time, none where that is not known."""
        own = sessions_of(self.host, path, span).own
        return None if own is None else {stay.container for stay in own}

    def test_of_sessions_side_by_side_one_begun_while_a_session_ran_alone_is_its(self):
        noted_start(self, FIRST)
        first, first_named = self.transcript("aaaa")
        noted_start(self, SECOND)
        second, second_named = self.transcript("bbbb")
        # Each launcher saw what both wrote
        started.note_end(self.host, SECOND, [first_named, second_named], 2)
        started.note_end(self.host, FIRST, [first_named, second_named], 2)
        assert self.own(first) == {FIRST}
        # Begun while both ran: the second's own, or the first's next
        # after /clear, which no launcher can tell
        assert self.own(second) is None

    def test_the_order_two_sessions_were_prompted_in_tells_nothing(self):
        # Both started, the later one prompted first: each launcher saw
        # its transcript written, then the other's
        noted_start(self, FIRST)
        noted_start(self, SECOND)
        second, second_named = self.transcript("bbbb")
        first, first_named = self.transcript("aaaa")
        started.note_end(self.host, SECOND, [second_named, first_named], 2)
        started.note_end(self.host, FIRST, [second_named, first_named], 2)
        assert self.own(first) is None
        assert self.own(second) is None

    def test_a_session_on_its_next_conversation_as_another_starts_keeps_it(self):
        # The first is on its second conversation, after /clear, and at
        # work as the second starts and waits for its prompt: the
        # second's launcher sees that one written before its own
        noted_start(self, FIRST)
        early, early_named = self.transcript("cccc")
        first, first_named = self.transcript("aaaa")
        noted_start(self, SECOND)
        second, second_named = self.transcript("bbbb")
        started.note_end(self.host, SECOND, [first_named, second_named], 2)
        started.note_end(self.host, FIRST, [early_named, first_named, second_named], 3)
        assert self.own(early) == {FIRST}
        assert self.own(first) == {FIRST}
        assert self.own(second) is None

    def test_a_conversation_carried_on_in_a_later_session_is_the_own_of_both(self):
        path, named = self.transcript("aaaa", copied=False)
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [named], 1)
        noted_start(self, SECOND)
        started.note_end(self.host, SECOND, [named], 1)
        assert self.own(path) == {FIRST, SECOND}

    def test_one_carried_on_next_to_another_session_is_not_known(self):
        # The first wrote it alone. Carried on days later while another
        # session ran, whose launcher saw it written too: either did
        noted_start(self, FIRST)
        path, named = self.transcript("aaaa")
        started.note_end(self.host, FIRST, [named], 1)
        noted_start(self, FIRST)
        noted_start(self, SECOND)
        started.note_end(self.host, SECOND, [named], 1)
        started.note_end(self.host, FIRST, [named], 1)
        assert self.own(path) is None
        # Of the time of the first alone, it is that one's
        (alone, *_) = started.noted_stays(self.host)
        assert alone.over is not None
        assert self.own(path, (alone.start, alone.over)) == {FIRST}

    def test_what_a_session_alone_wrote_after_its_first_is_its_own_too(self):
        noted_start(self, FIRST)
        first, first_named = self.transcript("aaaa", copied=False)
        later, later_named = self.transcript("bbbb", copied=False)
        started.note_end(self.host, FIRST, [first_named, later_named], 2)
        assert self.own(first) == self.own(later) == {FIRST}

    def test_one_a_launcher_may_have_seen_written_past_those_it_named_is_not_known(
        self,
    ):
        noted_start(self, FIRST)
        first, first_named = self.transcript("aaaa", copied=False)
        unnamed, _ = self.transcript("bbbb", copied=False)
        started.note_end(self.host, FIRST, [first_named], 2)
        assert self.own(first) == {FIRST}
        assert self.own(unnamed) is None

    def test_one_carried_on_in_a_session_that_runs_alone_is_that_ones_too(self):
        noted_start(self, FIRST)
        path, named = self.transcript("aaaa")
        started.note_end(self.host, FIRST, [named], 1)
        # Begun again, nothing written yet: no word of this one
        noted_start(self, FIRST)
        first, again = started.noted_stays(self.host)
        assert sessions_of(self.host, path, ALL_ALONG).own == {first}
        # Its launcher adds to the copy: no other session to write it
        added = state.stamp_now()
        os.utime(copy_path(self.host, path), (added, added))
        assert sessions_of(self.host, path, ALL_ALONG).own == {first, again}
        # Next to another that runs, either may have
        noted_start(self, SECOND)
        assert self.own(path) is None

    def test_not_known_while_a_session_of_its_time_is_not_noted_over(self):
        path, named = self.transcript("aaaa", copied=False)
        noted_start(self, FIRST)
        noted_start(self, SECOND)
        started.note_end(self.host, FIRST, [named], 1)
        assert self.own(path) is None
        # Over, its launcher killed: no word of what it wrote
        noted_start(self, SECOND)
        assert self.own(path) is None

    def test_only_the_sessions_of_its_time_count(self):
        path, named = self.transcript("aaaa", copied=False)
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [named], 1)
        (stay,) = started.noted_stays(self.host)
        assert stay.over is not None
        # A session that runs now, after the conversation's time
        noted_start(self, SECOND)
        known = sessions_of(self.host, path, (stay.start, stay.over))
        assert (known.ran, known.own) == ((stay,), {stay})
        assert sessions_of(self.host, path, None) == Sessions()

    def test_none_where_no_session_noted_it(self):
        path, _ = self.transcript("aaaa", copied=False)
        _, other = self.transcript("bbbb", copied=False)
        assert self.own(path) is None
        noted_start(self, FIRST)
        started.note_end(self.host, FIRST, [other], 1)
        assert self.own(path) is None

    def test_a_session_whose_own_is_gone_is_passed_over_by_a_plain_trace(self):
        noted_start(self, FIRST)
        first, first_named = self.transcript("aaaa", copied=False)
        started.note_end(self.host, FIRST, [first_named], 1)
        noted_start(self, SECOND)
        gone, gone_named = self.transcript("bbbb", copied=False)
        later, later_named = self.transcript("cccc", copied=False)
        started.note_end(self.host, SECOND, [gone_named, later_named], 2)
        # Its own neither here nor copied: what it wrote after is not
        # picked for it, which is the session's all the same
        gone.unlink()
        picked, _ = trace._latest(self.host, trace._traced_files(self.host))
        assert picked == first
        assert self.own(first) == {FIRST}
        assert self.own(later) == {SECOND}

    def test_the_view_of_a_conversation_ties_by_its_own_sessions(self):
        began = time.time()
        noted_start(self, FIRST)
        path = self.write_transcript("aaaa", prompts_at(began, began + 3600))
        named = f"{transcript_dir_name(str(self.project))}/{path.name}"
        started.note_end(self.host, FIRST, [named], 1)
        given: list[Sessions | None] = []
        tied = views.tied

        def spied(events: list, sessions: Sessions | None = None) -> object:
            given.append(sessions)
            return tied(events, sessions)

        with unittest.mock.patch.object(views, "tied", spied):
            views.made_trace(self.host, path)
        (stay,) = started.noted_stays(self.host)
        assert given == [Sessions((stay,), frozenset({stay}))]
