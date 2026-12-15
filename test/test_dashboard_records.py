"""Where the dashboard says what a run and a conversation left on the host:
each record with its path, what is there, and why where nothing is, the
records of a conversation with those of the runs it was written in. The
names below the directory of projects are a session's to choose."""

from __future__ import annotations

import dataclasses
import errno
import os
import time
import uuid
from pathlib import Path

import pytest
from dashboard_harness import SESSION, ServedTest, noted_start, recorded_session

from claude_airlock.dashboard.data import records, stored
from claude_airlock.dashboard.data.catalogue import Project, Run, Status
from claude_airlock.dashboard.data.records import (
    CUT,
    MOST_SHOWN,
    Found,
    What,
    Why,
    conversation_records,
    run_records,
    shown,
)
from claude_airlock.projects import MOST_SUBAGENT_DEPTH, SUBAGENTS_DIR
from claude_airlock.recording.net.capture import PARTS, CaptureSidecar
from claude_airlock.recording.records import TracedSession, record_traced_session
from claude_airlock.recording.started import Start
from claude_airlock.recording.transcripts.copies import SUBAGENTS_SUFFIX, copy_path
from claude_airlock.sandbox.runtime import Runtime
from claude_airlock.settings import Host, Settings

CONTAINER = "claude-proj"


def _by_what(shelf: dict) -> dict[str, dict]:
    return {record["what"]: record for record in shelf["records"]}


class RunRecordsTest(ServedTest):
    """The records of a run as its page is answered them, apart from the
    run: those of its conversations are theirs."""

    CONVERSATION = str(uuid.UUID(int=11))

    def _run(self) -> dict:
        (run,) = self.said("/runs")["runs"]
        return self.said(f"/runs/{run['id']}/records")

    def test_a_run_says_each_record_where_the_host_has_it(self):
        recorded_session(self, CONTAINER, self.CONVERSATION)
        (run,) = self.said("/runs")["runs"]
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True)
        name = f"{CaptureSidecar.name_for(CONTAINER)}-{int(run['start'])}.pcap"
        (captures / name).write_bytes(b"x" * 24)
        (captures / (name + PARTS[2].suffix)).write_bytes(b"y" * 8)
        for line in (
            TracedSession(CONTAINER, str(self.project), run["start"] - 1, capture=name),
            TracedSession(
                CONTAINER, str(self.project), run["start"] - 1, processes="gone.jsonl"
            ),
        ):
            end = time.time()
            record_traced_session(self.host, dataclasses.replace(line, end=end))
        assert "records" not in self.said(f"/runs/{run['id']}")
        sandbox, launcher = self.said(f"/runs/{run['id']}/records")["records"]
        found = _by_what(sandbox)
        assert found["capture"] == {
            "what": "capture",
            "path": str(captures / name),
            "altered": False,
            "volume": "",
            "found": "file",
            "size": 24,
            "written": (captures / name).stat().st_mtime,
            "note": "",
            "lines": None,
        }
        part = found[f"capture: {PARTS[2].name}"]
        assert (part["found"], part["size"]) == ("file", 8)
        # Those of the other parts are not there, and not said
        assert len(sandbox["records"]) == 4
        processes = found["process record"]
        assert processes["found"] == "missing"
        assert processes["note"] == Why.LET_GO
        assert processes["path"].endswith("/processes/gone.jsonl")
        assert found["api log"]["note"] == (
            "not recorded: CLAUDE_AIRLOCK_API_LOG was off"
        )
        lines = {one["what"]: one["lines"] for one in launcher["records"]}
        assert lines == {"starts": 2, "recorded": 2}
        assert launcher["records"][0]["path"] == self.host.state.starts.path

    def test_what_was_not_recorded_is_said_off(self):
        noted_start(self, CONTAINER, net_log=False, proc_log=False)
        self.write_transcript(self.CONVERSATION, list(SESSION))
        sandbox = self._run()["records"][0]
        notes = {one["what"]: one["note"] for one in sandbox["records"]}
        assert notes == {
            "capture": "not recorded: CLAUDE_AIRLOCK_NET_LOG was off",
            "process record": "not recorded: CLAUDE_AIRLOCK_PROC_LOG was off",
            "api log": "not recorded: CLAUDE_AIRLOCK_API_LOG was off",
        }
        # A path is still said, where the launcher would keep it
        paths = {one["what"]: one["path"] for one in sandbox["records"]}
        assert paths["capture"] == self.host.state.captures_dir


class ConversationRecordsTest(ServedTest):
    """The records of a conversation, by its transcript, where its
    session named what it liked."""

    CONVERSATION = str(uuid.UUID(int=12))

    @pytest.fixture(autouse=True)
    def recorded(self, served: None) -> None:
        self.transcript = recorded_session(self, CONTAINER, self.CONVERSATION)
        self.subagents = self.transcript.with_suffix("") / SUBAGENTS_DIR
        self.subagents.mkdir(parents=True)

    def _records(self) -> dict:
        (project,) = self.said("/projects")["projects"]
        path = f"/projects/{project['slug']}/conversations/{self.CONVERSATION}"
        return self.said(f"{path}/records")

    def _shelves(self) -> dict[str, dict]:
        return {shelf["title"]: shelf for shelf in self._records()["records"]}

    def test_its_view_is_to_be_made_where_its_sessions_recorded_much(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        captures = Path(self.host.state.captures_dir)
        captures.mkdir(parents=True, exist_ok=True)
        (captures / "much.pcap").write_bytes(b"x" * 10)
        copied = copy_path(self.host, self.transcript).stat().st_mtime
        session = TracedSession(
            CONTAINER, self.host.project_dir, copied - 30, capture="much.pcap"
        )
        record_traced_session(self.host, dataclasses.replace(session, end=copied))
        monkeypatch.setattr(stored, "KEPT_FROM_RECORDED_BYTES", 10)
        (view,) = self._shelves()["its view"]["records"]
        assert (view["found"], view["note"]) == ("missing", Why.NOT_MADE)

    def test_its_own_and_those_of_the_runs_it_was_written_in_are_said(self):
        own = self._shelves()
        transcript = self.transcripts / f"{self.CONVERSATION}.jsonl"
        (said,) = own["transcripts"]["records"]
        assert (said["what"], said["path"]) == ("transcript", str(transcript))
        assert said["size"] == transcript.stat().st_size
        (copy,) = own["the launcher's copies"]["records"]
        assert copy["path"] == str(copy_path(self.host, transcript))
        assert copy["found"] == "file"
        # Of one too short for its view to be kept, its figures alone
        (figures,) = own["its view"]["records"]
        kept = stored.figures_file(self.host, transcript)
        assert (figures["what"], figures["path"]) == ("figures", str(kept))
        assert figures["found"] == "missing"
        assert figures["note"] == (
            "not made yet: a view is kept of a conversation of 5 MB or more, or"
            " whose sessions recorded 4 MB or more, of another its figures"
            " alone, which the next session of the project that starts the"
            " dashboard makes"
        )
        assert stored.store_figures(self.host, transcript)
        (figures,) = self._shelves()["its view"]["records"]
        assert figures["found"] == "file"
        (run,) = self.said("/runs")["runs"]
        (written,) = self._records()["runs"]
        assert written["run"]["id"] == run["id"]
        titles = [shelf["title"] for shelf in written["records"]]
        assert titles == [
            "recorded of its sandbox",
            "lines of it in the launcher's records",
        ]
        # Read apart, not with its trace, which a page reads again as it changes
        (project,) = self.said("/projects")["projects"]
        trace = self.said(
            f"/projects/{project['slug']}/conversations/{self.CONVERSATION}"
        )
        assert "records" not in trace

    def test_hostile_names_are_shown_as_text_and_a_link_is_not_followed(self):
        (self.subagents / "agent-plain.jsonl").write_text("{}\n")
        (self.subagents / "agent-a\nb\x1b[31m.jsonl").write_text("{}\n")
        (self.subagents / "agent-etc.jsonl").symlink_to("/etc/passwd")
        deeper = self.subagents / "workflows" / "run1"
        deeper.mkdir(parents=True)
        (deeper / "agent-w.jsonl").write_text("{}\n")
        (self.subagents / "notes.txt").write_text("not a transcript\n")
        transcripts = self._shelves()["transcripts"]
        own, *theirs = transcripts["records"]
        assert (own["what"], own["found"]) == ("transcript", "file")
        by_name = {Path(one["path"]).name: one for one in theirs}
        assert sorted(by_name) == [
            "agent-a\\nb[31m.jsonl",
            "agent-etc.jsonl",
            "agent-plain.jsonl",
            "agent-w.jsonl",
        ]
        hostile = by_name["agent-a\\nb[31m.jsonl"]
        assert hostile["altered"] is True
        assert hostile["found"] == "file"
        link = by_name["agent-etc.jsonl"]
        assert (link["found"], link["note"], link["size"]) == ("link", Why.LINK, None)
        assert by_name["agent-w.jsonl"]["path"] == str(deeper / "agent-w.jsonl")
        assert transcripts["more"] == 0

    def test_a_link_in_the_place_of_their_directory_is_said_and_not_followed(self):
        self.subagents.rmdir()
        self.subagents.symlink_to("/etc")
        transcripts = self._shelves()["transcripts"]
        assert len(transcripts["records"]) == 2
        directory = transcripts["records"][1]
        assert directory["path"] == str(self.subagents)
        assert (directory["found"], directory["note"]) == ("link", Why.LINK)

    def test_many_subagents_are_listed_the_first_and_counted(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(records, "MOST_LISTED", 5)
        for number in range(12):
            (self.subagents / f"agent-{number:02d}.jsonl").write_text("{}\n")
        transcripts = self._shelves()["transcripts"]
        names = [Path(one["path"]).name for one in transcripts["records"][1:]]
        assert names == [f"agent-{number:02d}.jsonl" for number in range(5)]
        assert (transcripts["more"], transcripts["counted"]) == (7, True)
        assert transcripts["more_of"] == "of subagents"
        # Past as many names as are looked at, those are counted alone
        monkeypatch.setattr(records, "MOST_COUNTED", 8)
        transcripts = self._shelves()["transcripts"]
        assert (transcripts["more"], transcripts["counted"]) == (3, False)

    def test_a_copy_of_a_subagent_a_session_removed_says_so(self):
        copies = copy_path(self.host, self.transcript).with_name(
            f"{self.CONVERSATION}{SUBAGENTS_SUFFIX}"
        )
        copies.mkdir(parents=True)
        (copies / "agent-kept.jsonl").write_text("{}\n")
        (self.subagents / "agent-kept.jsonl").write_text("{}\n")
        (copies / "agent-gone.jsonl").write_text("{}\n")
        (copies / "agent-gone.jsonl.17.was").write_text("{}\n")
        copied = self._shelves()["the launcher's copies"]
        own, *theirs = copied["records"]
        assert own["path"] == str(copy_path(self.host, self.transcript))
        said = {Path(one["path"]).name: (one["what"], one["note"]) for one in theirs}
        assert said == {
            "agent-gone.jsonl": (What.SUBAGENT_COPY, Why.COPY_OF_GONE),
            "agent-gone.jsonl.17.was": (What.SUBAGENT_EARLIER, ""),
            "agent-kept.jsonl": (What.SUBAGENT_COPY, ""),
        }

    def test_the_runs_it_was_written_in_are_named(self):
        (project,) = self.said("/projects")["projects"]
        said = self.said(
            f"/projects/{project['slug']}/conversations/{self.CONVERSATION}"
        )
        (run,) = self.said("/runs")["runs"]
        assert said["runs"] == [
            {
                "id": run["id"],
                "container": CONTAINER,
                "status": "ended",
                "start": run["start"],
                "over": run["over"],
            }
        ]


def test_a_path_shown_is_text_on_one_line_and_no_longer_than_most():
    assert shown("/home/u/a.jsonl") == ("/home/u/a.jsonl", False)
    assert shown("/p/agent-\n\x1b]0;x\x07\u202e.jsonl") == (
        "/p/agent-\\n]0;x.jsonl",
        True,
    )
    long, altered = shown("/p/" + "a" * 4096)
    assert len(long) == MOST_SHOWN
    assert long.endswith(CUT)
    assert altered


def _running(case: ServedTest, **given: object) -> Run:
    start = Start.of(
        Settings(**given),  # type: ignore[arg-type]
        Runtime("runc"),
        "claude-airlock:0",
        [],
        ssh_agent=False,
    )
    project = Project.at(str(case.project))
    return Run(project, CONTAINER, time.time() - 5, None, Status.RUNNING, start)


class RunningRecordsTest(ServedTest):
    """The records of a run that runs, made as it ends."""

    def test_what_is_made_as_it_ends_is_not_yet_and_the_drop_is_covered(self):
        run = _running(self, api_log=True)
        host = run.project.host(self.host)
        sandbox = run_records(host, run, time.time())[0]
        said = {(one.what, one.found, one.note) for one in sandbox.records}
        drop = os.path.join(self.host.state.api_drop_dir, CONTAINER)
        assert said == {
            (What.CAPTURE, Found.MISSING, Why.NOT_YET),
            (What.PROCESSES, Found.MISSING, Why.NOT_YET),
            (What.API_LOG, Found.MISSING, Why.NO_REQUEST_YET),
            (What.API_DROP, Found.UNSEEN, Why.COVERED),
        }
        (covered,) = [one for one in sandbox.records if one.found is Found.UNSEEN]
        assert covered.path == drop

    def test_the_egress_log_of_a_filtered_run_is_in_a_volume(self):
        run = _running(self, net_filter=True)
        host = run.project.host(self.host)
        sandbox = run_records(host, run, time.time())[0]
        (logged,) = [one for one in sandbox.records if one.volume]
        assert (logged.path, logged.volume) == ("access.log", "claude-egress-log")
        assert (logged.found, logged.note) == (Found.UNSEEN, Why.UNLOGGED)
        # Where the dashboard's container has it, as --proxy-log names it
        mounted = self.work / "squid" / "access.log"
        mounted.parent.mkdir()
        mounted.write_text("x" * 10)
        host = dataclasses.replace(host, egress_log=str(mounted))
        sandbox = run_records(host, run, time.time())[0]
        (logged,) = [one for one in sandbox.records if one.volume]
        assert (logged.path, logged.found, logged.size) == (
            "access.log",
            Found.FILE,
            10,
        )


def test_a_conversation_never_reads_through_a_link_on_the_way(tmp_path: Path):
    """The directory of a session's transcripts swapped for a link to
    another: nothing below it is looked at."""
    home = tmp_path / "home"
    projects = home / ".claude" / "projects"
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "s" / SUBAGENTS_DIR).mkdir(parents=True)
    (elsewhere / "s" / SUBAGENTS_DIR / "agent-x.jsonl").write_text("{}\n")
    (elsewhere / "s.jsonl").write_text("{}\n")
    projects.mkdir(parents=True)
    (projects / "-proj").symlink_to(elsewhere)
    host = Host(str(home), "/proj", str(home / ".config"), str(home / ".local/state"))
    shelves = conversation_records(host, projects / "-proj" / "s.jsonl")
    transcripts = shelves[0]
    assert [one.found for one in transcripts.records] == [Found.LINK, Found.LINK]
    assert {one.note for one in transcripts.records} == {Why.LINK_ON_THE_WAY}


def _subagents_of(tmp_path: Path) -> tuple[Host, Path, Path]:
    """A host with a conversation's transcript, and the directory of its
    subagents' made."""
    home = tmp_path / "home"
    project = home / ".claude" / "projects" / "-proj"
    subagents = project / "s" / SUBAGENTS_DIR
    subagents.mkdir(parents=True)
    (project / "s.jsonl").write_text("{}\n")
    host = Host(str(home), "/proj", str(home / ".config"), str(home / ".local/state"))
    return host, project / "s.jsonl", subagents


def _open_count() -> int:
    """The descriptors this process holds, the one that lists them among
    them: /dev/fd on Linux and macOS alike."""
    return len(os.listdir("/dev/fd"))


def test_directories_side_by_side_hold_a_descriptor_or_two_a_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A session makes many directories next to each other under its
    subagents': the walk goes into each as it meets it, and never holds
    one open for each, which the container's limit shares with every
    route and connection."""
    host, transcript, subagents = _subagents_of(tmp_path)
    side_by_side = 60
    for number in range(side_by_side):
        deeper = subagents / f"d{number:02d}"
        deeper.mkdir()
        (deeper / "agent-x.jsonl").write_text("{}\n")
    opened_in = records._opened_in
    peak = 0

    def counting(*given: object) -> int | None:
        nonlocal peak
        found = opened_in(*given)  # type: ignore[arg-type]
        peak = max(peak, _open_count())
        return found

    monkeypatch.setattr(records, "_opened_in", counting)
    before = _open_count()
    transcripts = conversation_records(host, transcript)[0]
    assert peak - before <= 2 * (MOST_SUBAGENT_DEPTH + 1)
    assert len(transcripts.records) - 1 + transcripts.more == side_by_side
    assert transcripts.counted
    assert _open_count() == before


def _failing_for(monkeypatch: pytest.MonkeyPatch, failures: dict[str, int]) -> None:
    """Opening a directory of one of the names fails as the system would,
    with the error given: of one a session removed or made a file of an
    instant after it was listed, or with every descriptor taken."""
    real = os.open

    def opening(path: str, *given: object, **named: object) -> int:
        if path in failures:
            raise OSError(failures[path], os.strerror(failures[path]), path)
        return real(path, *given, **named)  # type: ignore[arg-type]

    monkeypatch.setattr(records.os, "open", opening)


def test_a_directory_gone_since_it_was_listed_leaves_nothing_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    host, transcript, subagents = _subagents_of(tmp_path)
    for name in ("removed", "filed", "kept"):
        (subagents / name).mkdir()
        (subagents / name / "agent-x.jsonl").write_text("{}\n")
    _failing_for(monkeypatch, {"removed": errno.ENOENT, "filed": errno.ENOTDIR})
    transcripts = conversation_records(host, transcript)[0]
    listed = [Path(one.path).parent.name for one in transcripts.records[1:]]
    assert listed == ["kept"]
    assert transcripts.counted


def test_a_directory_that_could_not_be_gone_into_is_not_said_to_be_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Out of descriptors, or a directory the dashboard is denied: what is
    in it is not counted, and the shelf says at least so many."""
    host, transcript, subagents = _subagents_of(tmp_path)
    for name in ("full", "denied", "kept"):
        (subagents / name).mkdir()
        (subagents / name / "agent-x.jsonl").write_text("{}\n")
    for failure in ({"full": errno.EMFILE}, {"denied": errno.EACCES}):
        with monkeypatch.context() as patched:
            _failing_for(patched, failure)
            transcripts = conversation_records(host, transcript)[0]
        listed = {Path(one.path).parent.name for one in transcripts.records[1:]}
        assert "kept" in listed
        assert not listed & set(failure)
        assert not transcripts.counted
