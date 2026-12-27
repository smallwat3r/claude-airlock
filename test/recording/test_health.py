#!/usr/bin/env python3
"""How a session is doing, as its watcher notes it and as it is shown."""

from __future__ import annotations

import io
import json
import types
from pathlib import Path

import pytest
from fakes import GIB, FakeSession
from processes_harness import noted

from claude_airlock.recording import procwatch
from claude_airlock.recording.proc import health
from claude_airlock.recording.procwatch import watcher
from claude_airlock.report import tails
from claude_airlock.report.records import net_events


class HealthWatchTest:
    @pytest.fixture(autouse=True)
    def watch_of_a_session(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.session = FakeSession(tmp_path)
        self.out, self.aloud = io.StringIO(), io.StringIO()
        # Its tmpfs is a directory of this machine, whose disk is as full
        # as it is: a quarter of the 4 GiB the session's is said to have
        block = 4096
        tmpfs = types.SimpleNamespace(
            f_frsize=block, f_blocks=4 * GIB // block, f_bfree=3 * GIB // block
        )
        monkeypatch.setattr(procwatch.cgroup.os, "statvfs", lambda _place: tmpfs)
        self.watch = watcher.Watch(self.out, aloud=self.aloud)
        self.watch._processes[812] = (
            ("9", "/usr/bin/node", ["node", "build.js"]),
            0,
            0,
        )
        self.health = self.reader()
        self.session.run(1, 1)
        self.session.run(812, 900)
        self.pids = [1, 812]

    def reader(self) -> procwatch.cgroup.Health:
        return procwatch.cgroup.Health(
            self.watch.say, self.watch.name_of, str(self.session.proc)
        )

    def said(self) -> list[dict]:
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def shown(self) -> list[dict]:
        """What was said but for the lines of a quiet time, noted for the
        averages alone."""
        return [
            line for line in self.said() if not line.get("health", {}).get("unsaid")
        ]

    def test_how_the_session_is_doing_is_noted_every_so_often(self):
        self.health.look(self.pids, 100.0)
        # Nothing to compare with yet
        assert self.said() == []
        self.session.use(memory=2.0, cpu_seconds=3.0, throttled_seconds=0.5)
        self.health.look(self.pids, 102.0)
        (line,) = self.said()
        health = line["health"]
        # Without what the kernel keeps of files and gives back when asked
        assert health["mem"] == [2 * GIB, 16 * GIB]
        assert health["pids"] == [20, 512]
        assert (health["cpu"], health["cpus"]) == (150.0, 1.5)
        assert (health["throttled"], health["seconds"]) == (0.5, 2.0)
        assert health["stalled"] == {"memory": 0.0, "cpu": 0.0}
        # Of the tmpfs only the session's own, as large as it is
        assert health["tmpfs"] == {"/tmp": [GIB, 4 * GIB]}
        assert health["top"][0] == [812, 900 * 2**20, "node"]
        assert "rose" not in health
        # Not again before its time, then with what was used since
        self.session.use(memory=2.0, cpu_seconds=18.0)
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY - 1)
        assert len(self.said()) == 1
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY)
        assert self.said()[-1]["health"]["cpu"] == 50.0

    def test_the_processes_that_used_the_most_cpu_are_named(self):
        self.session.spend(812, 1.0)
        self.session.spend(1, 4.0)
        self.health.look(self.pids, 100.0)
        # Since the look before: two seconds, of which node used three of
        # CPU, the first process a fifth of one, and one that started
        # since all it used. Not one whose pid another took meanwhile
        self.session.spend(812, 4.0)
        self.session.spend(1, 4.2)
        self.session.spend(900, 1.0)
        self.session.spend(901, 0.0)
        self.health.look([*self.pids, 900, 901], 102.0)
        busy = self.said()[-1]["health"]["busy"]
        assert busy == [[812, 150.0, "node"], [900, 50.0, "?"], [1, 10.0, "?"]]
        # And from that line on
        self.session.spend(812, 4.5, started=200)
        self.health.look(self.pids, 102.0 + procwatch.HEALTH_EVERY)
        busy = self.said()[-1]["health"]["busy"]
        assert busy == [[812, round(450 / procwatch.HEALTH_EVERY, 1), "node"]]

    def test_coming_near_a_limit_is_noted_out_of_turn_and_not_over_and_over(self):
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        for second, memory in enumerate((12.0, 11.5, 12.5, 15.0, 15.2, 9.0, 12.0)):
            self.session.use(memory=memory)
            self.health.look(self.pids, 110.0 + 6 * second)
        rose = [line["health"].get("rose") for line in self.said()]
        # Near at 12, at it at 15, and near again only once well below
        assert rose == [None, ["memory"], ["memory"], ["memory"]]
        self.session.use(memory=12.0, processes=500)
        self.health.look(self.pids, 152.0)
        assert self.said()[-1]["health"]["rose"] == ["pids"]
        # Found at a limit, which the first line says. Then to just under
        # the mark below it and up again: near once more is not news, at
        # it is
        steady = self.reader()
        for second, memory in enumerate((15.0, 10.6, 12.0, 15.0)):
            self.session.use(memory=memory)
            steady.look(self.pids, 300.0 + 40 * second)
        assert [line["health"].get("rose") for line in self.said()[-3:]] == [
            ["memory"],
            None,
            ["memory"],
        ]
        # No more often than that, however the session goes up and down
        before = len(self.said())
        for second in range(4):
            self.session.use(memory=9.0 if second % 2 else 12.0)
            self.health.look(self.pids, 153.0 + second)
        assert len(self.said()) == before

    def test_a_rise_that_came_too_soon_after_another_is_said_when_it_can_be(self):
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        self.session.use(memory=12.0)
        self.health.look(self.pids, 102.0)
        self.session.use(memory=15.0)
        self.health.look(self.pids, 103.0)
        assert len(self.said()) == 2
        self.health.look(self.pids, 102.0 + procwatch.cgroup.OUT_OF_TURN_EVERY)
        assert self.said()[-1]["health"]["rose"] == ["memory"]
        assert len(self.said()) == 3

    def test_the_watcher_and_the_trace_agree_on_what_is_near_a_limit(self):
        # The watcher stands alone in its sidecar, so each has its own
        assert procwatch.NEAR_LIMIT == (health.NEAR_LIMIT, health.AT_LIMIT)

    def test_a_process_ended_for_want_of_memory_is_noted_with_what_is_gone(self):
        self.health.look(self.pids, 100.0)
        self.session.set("memory.events", "oom 1\noom_kill 1")
        self.health.look([1], 101.0)
        ended = [line for line in self.said() if "oom" in line]
        assert ended == [{**ended[0], "oom": 1, "gone": [[812, 900 * 2**20, "node"]]}]
        # Once, and of one that was already counted nothing
        self.health.look([1], 102.0)
        assert sum("oom" in line for line in self.said()) == 1

    def test_what_cannot_be_read_is_left_out_and_the_rest_still_told(self):
        for name in ("memory.current", "cpu.stat", "memory.pressure", "cpu.max"):
            (self.session.cgroup / name).unlink()
        (self.session.first / "mounts").unlink()
        self.health.look(self.pids, 100.0)
        self.health.look(self.pids, 101.0)
        (line,) = self.said()
        assert set(line["health"]) == {"pids", "seconds", "stalled", "top"}, line[
            "health"
        ]

    def test_it_is_said_aloud_too_for_who_follows_the_session(self):
        self.watch.say(health={"cpu": 1.0})
        self.watch.note(pid=5, argv=["quiet"])
        assert self.aloud.getvalue() == self.out.getvalue().splitlines(True)[0]

    def quiet(
        self, start: float, until: float, every: float = procwatch.HEALTH_EVERY
    ) -> None:
        """Look every so often from start until a time, the session using
        a tenth of a second of CPU in each HEALTH_EVERY from 100 on: a
        fifteenth of what counts as busy, see QUIET_CPU."""
        at = start
        while at <= until:
            self.session.use(cpu_seconds=0.1 * (at - 100.0) / procwatch.HEALTH_EVERY)
            self.health.look(self.pids, at)
            at += every

    def stop(self) -> int:
        """Look from 99 on until the lines stop for a quiet time, at 1000,
        see quiet: how many there were by then."""
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 1000.0)
        assert "quiet" in self.shown()[-1]["health"]
        return len(self.shown())

    def test_the_lines_stop_once_the_session_is_quiet_until_it_is_busy(self):
        stopped = self.stop()
        # One every HEALTH_EVERY from the second look on, until the session
        # had been quiet from the first for long enough, which the last says
        lines = [line["health"] for line in self.shown()]
        assert stopped == 1 + procwatch.QUIET_FOR / procwatch.HEALTH_EVERY
        assert all(line["cpu"] < procwatch.QUIET_CPU for line in lines)
        assert [line.get("quiet") for line in lines][-2:] == [None, True]
        self.quiet(1001.0, 2700.0, every=1.0)
        assert len(self.shown()) == stopped
        # But for one the averages alone have, every QUIET_FOR
        (kept,) = (line["health"] for line in self.said()[stopped:])
        assert (kept["unsaid"], kept["seconds"]) == (True, procwatch.QUIET_FOR)
        # Busy again, said at once, of the quiet time since that one: 94
        # seconds of CPU over 801
        self.session.use(cpu_seconds=100.0)
        self.health.look(self.pids, 2701.0)
        woken = self.shown()[-1]["health"]
        assert (woken["seconds"], woken["cpu"]) == (801.0, 11.7)
        assert "quiet" not in woken
        # Then as often as before
        self.session.use(cpu_seconds=100.1)
        self.health.look(self.pids, 2701.0 + procwatch.HEALTH_EVERY)
        assert len(self.shown()) == stopped + 2
        assert "quiet" not in self.shown()[-1]["health"]

    def test_a_session_that_ends_quiet_has_the_quiet_time_in_its_averages(self):
        # An hour at two CPUs, a night at its prompt, then the end, with no
        # line after the one with which they stopped
        hour, end = 3600, 9 * 3600
        for second in range(0, end + 1, 10):
            used = 2.0 * min(second, hour) + 0.005 * max(second - hour, 0)
            self.session.use(cpu_seconds=used)
            self.health.look(self.pids, 100.0 + second)
        lines = [line["health"] for line in self.said()]
        assert self.shown()[-1]["health"]["quiet"] is True
        covered = sum(line["seconds"] for line in lines)
        assert end - procwatch.QUIET_FOR < covered <= end
        samples = [health.Sample.read(0.0, line) for line in lines]
        (cpu,) = (
            line for line in health.health_summary(samples, []) if " cpu " in line
        )
        assert "cpu 23% on average, 200% at most" in cpu

    def test_busy_is_what_a_stretch_uses_as_it_goes(self):
        stopped = self.stop()
        # Just under what is busy in each stretch, however long that goes
        # on, from what the session had used by 1000
        budget = procwatch.QUIET_CPU / 100 * procwatch.HEALTH_EVERY
        used, at = 3.0, 1000.0
        for _ in range(40):
            used += budget * 0.9
            at += procwatch.HEALTH_EVERY
            self.session.use(cpu_seconds=used)
            self.health.look(self.pids, at)
        assert len(self.shown()) == stopped
        # What is busy wakes it within the stretch it is in
        self.session.use(cpu_seconds=used + budget / 2)
        self.health.look(self.pids, at + 1)
        assert len(self.shown()) == stopped
        self.session.use(cpu_seconds=used + budget * 1.01)
        self.health.look(self.pids, at + 2)
        assert len(self.shown()) == stopped + 1

    def idle_with_bursts(self, cpu_seconds: float, until: int) -> list[dict]:
        """The lines of a session looked at every five seconds from 100 on,
        that uses 1.2% of one CPU, about what an idle one under gVisor
        does, and so many seconds of it more at once every five minutes."""
        for at in range(100, until, 5):
            bursts = (at - 100) // 300
            self.session.use(cpu_seconds=0.012 * (at - 100) + cpu_seconds * bursts)
            self.health.look(self.pids, float(at))
        return [line["health"] for line in self.shown()]

    def test_a_short_burst_of_an_idle_session_does_not_keep_the_lines_coming(self):
        lines = self.idle_with_bursts(1.0, 100 + 3600)
        assert len(lines) == 1 + procwatch.QUIET_FOR / procwatch.HEALTH_EVERY
        assert [line.get("quiet") for line in lines][-2:] == [None, True]

    def test_a_longer_burst_is_said_and_the_lines_stop_again_with_the_next(self):
        hour = 3600
        lines = self.idle_with_bursts(2.0, 100 + hour)
        quiet = [line.get("quiet") for line in lines]
        # The first stop, then a line of each burst, and one after it with
        # which they stop again
        first = quiet.index(True)
        bursts = hour // 300 - 1 - first * procwatch.HEALTH_EVERY // 300
        assert quiet[first + 1 :] == [None, True] * int(bursts)

    def test_the_lines_come_for_a_while_once_the_session_worked(self):
        stopped = self.stop()
        # A minute of two CPUs, then nothing: as many lines as it takes for
        # that minute to be further back than what the average is of
        for second in range(5, 1201, 5):
            self.session.use(cpu_seconds=3.0 + 2.0 * min(second, 60))
            self.health.look(self.pids, 1000.0 + second)
        lines = [line["health"] for line in self.shown()][stopped:]
        assert [line.get("quiet") for line in lines][-2:] == [None, True]
        covered = sum(line["seconds"] for line in lines)
        assert procwatch.QUIET_FOR <= covered <= procwatch.QUIET_FOR + 90

    def works(self, working: bool) -> None:
        """What claude, the session's process 1, says of itself from now
        on, see at_work of cpu_reader.py."""
        sessions = Path(f"{self.session.first}/root{procwatch.cpu_reader.SESSIONS}")
        sessions.mkdir(parents=True, exist_ok=True)
        self.session.spend(1, 1.0, started=100)
        said = {"pid": 1, "procStart": "100", "status": "busy" if working else "idle"}
        (sessions / "1.json").write_text(json.dumps(said))

    def test_the_lines_do_not_stop_while_claude_is_at_work(self):
        # A turn of an hour that thinks, or waits for a command, uses no
        # more CPU than an idle session
        self.works(True)
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 3700.0)
        lines = [line["health"] for line in self.shown()]
        assert len(lines) == 1 + 3600 / procwatch.HEALTH_EVERY
        assert not any("quiet" in line for line in lines)
        # Once it is over, as long as they go on after any other work
        self.works(False)
        self.quiet(3705.0, 3700.0 + 2 * procwatch.QUIET_FOR, every=5.0)
        after = [line["health"] for line in self.shown()][len(lines) :]
        assert sum(line["seconds"] for line in after) == procwatch.QUIET_FOR
        assert [line.get("quiet") for line in after][-2:] == [None, True]

    def test_a_turn_between_two_lines_has_the_quiet_time_begin_again(self):
        self.works(False)
        self.health.look(self.pids, 99.0)
        self.quiet(100.0, 700.0, every=5.0)
        self.works(True)
        self.quiet(705.0, 710.0, every=5.0)
        self.works(False)
        self.quiet(715.0, 1600.0, every=5.0)
        assert not any("quiet" in line["health"] for line in self.shown())
        self.quiet(1605.0, 1660.0, every=5.0)
        assert self.shown()[-1]["health"]["quiet"] is True

    def test_the_lines_come_again_with_the_next_prompt(self):
        stopped = self.stop()
        self.quiet(1001.0, 1100.0, every=5.0)
        assert len(self.shown()) == stopped
        # However little it uses, at the next look
        self.works(True)
        self.quiet(1101.0, 1101.0)
        assert len(self.shown()) == stopped + 1
        assert "quiet" not in self.shown()[-1]["health"]

    def test_a_prompt_right_after_a_sample_of_the_quiet_time_has_its_line(self):
        stopped = self.stop()
        kept = 1000.0 + procwatch.QUIET_FOR
        self.quiet(1000.0 + procwatch.HEALTH_EVERY, kept)
        assert self.said()[-1]["health"]["unsaid"] is True
        self.works(True)
        self.quiet(kept + 1, kept + 1)
        assert len(self.shown()) == stopped + 1
        assert self.shown()[-1]["health"]["seconds"] == 1.0

    def test_what_is_wrong_is_said_while_the_lines_are_stopped(self):
        stopped = self.stop()
        # Near a limit, out of turn, and the lines stay stopped after it
        self.session.use(memory=12.0, cpu_seconds=3.0)
        self.health.look(self.pids, 1100.0)
        near = self.shown()[-1]["health"]
        assert (near["rose"], near["quiet"]) == (["memory"], True)
        self.quiet(1101.0, 2031.0)
        assert len(self.shown()) == stopped + 1
        # A process ended for want of memory, as it is found
        stopped = len(self.shown())
        self.session.set("memory.events", "oom 1\noom_kill 1")
        self.health.look([1], 2100.0)
        assert len(self.shown()) == stopped + 1
        assert self.shown()[-1]["oom"] == 1

    def test_the_cpu_that_cannot_be_read_keeps_the_lines_coming(self):
        (self.session.cgroup / "cpu.stat").unlink()
        self.health.look(self.pids, 99.0)
        every = int(procwatch.HEALTH_EVERY)
        looks = range(100, 100 + 2 * int(procwatch.QUIET_FOR), every)
        for at in looks:
            self.health.look(self.pids, float(at))
        lines = [line["health"] for line in self.shown()]
        assert len(lines) == len(looks)
        assert not any("quiet" in line for line in lines)


class HealthShownTest:
    def sample(self, **said) -> health.Sample:
        found = health.read_health(5.0, {"t": 5.0, "health": said})
        assert isinstance(found, health.Sample)
        return found

    def test_the_last_line_before_a_quiet_time_says_so(self):
        event = self.sample(cpu=0.3, seconds=30.0, quiet=True).event()
        assert event.details == ["cpu 0%  quiet, next line when busy again"]
        assert event.fields["quiet"] is True
        assert "quiet" not in self.sample(cpu=0.3).event().fields

    def test_a_sample_of_a_quiet_time_is_in_the_averages_alone(self):
        last = {"cpu": 1.0, "seconds": 900.0, "quiet": True}
        kept = {"cpu": 3.0, "seconds": 900.0, "unsaid": True}
        record = noted({"t": 5.0, "health": last}, {"t": 905.0, "health": kept})
        (cpu,) = health.health_summary(record.samples, record.ended)
        assert cpu == "  cpu 2% on average, 3% at most"
        # No line of a trace, nor of one that is followed
        shown = net_events._watched_events(record, verbose=True)
        assert [event.when for event in shown] == [5.0]
        tail = tails.ProcessTail("claude-proj", "/nowhere")
        tail.record = record
        assert [sample.when for sample in tail.health_since(0.0)] == [5.0]

    def test_a_sample_is_one_line_with_what_matters(self):
        sample = self.sample(
            mem=[3 * GIB + GIB // 10, 16 * GIB],
            pids=[87, 512],
            cpu=240.4,
            seconds=30.0,
            throttled=0.0,
            tmpfs={"/tmp": [GIB, 4 * GIB], "/home/sandbox/.npm": [GIB // 2, GIB]},
            stalled={"memory": 0.0, "cpu": 0.4, "io": 3.0},
            top=[[812, 2 * GIB, "node"], [7, GIB, "claude"]],
        )
        event = sample.event()
        assert (
            event.details[0] == "mem 3.1g of 16g (19%)  cpu 240%  pids 87 of 512"
            "  /home/sandbox/.npm 50%  waiting on the disk 3% of the time"
            "  top: [812] node 2g"
        )
        # Short of a CPU for some of the time, said with what it used
        busy = self.sample(cpu=348.0, stalled={"memory": 0.0, "cpu": 10.2}).event()
        assert busy.details == ["cpu 348%, short of it 10% of the time"]
        # And by its name when there is no figure of what was used
        bare = self.sample(stalled={"memory": 12.0, "cpu": 2.0}).event()
        assert bare.details[0].endswith(
            "short of memory 12% of the time  short of cpu 2% of the time"
        )
        assert event.what == "health"
        assert "flagged" not in event.fields
        assert event.fields["memory"] == {
            "used": 3 * GIB + GIB // 10,
            "limit": 16 * GIB,
        }
        assert event.fields["top"][0] == {"pid": 812, "rss": 2 * GIB, "name": "node"}

    def test_the_busiest_processes_are_said_after_the_cpu(self):
        sample = self.sample(
            cpu=519.0,
            seconds=30.0,
            pids=[40, 512],
            busy=[[34, 250.2, "python3.11"], [35, 240.0, "python3.11"], [7, 0.4, "x"]],
        )
        event = sample.event()
        # Not one that used less than a word's worth
        busiest = "busiest: [34] python3.11 250%, [35] python3.11 240%"
        assert event.details == [f"cpu 519%  {busiest}  pids 40 of 512"]
        assert event.fields["busiest"][0] == {
            "pid": 34,
            "cpu": 250.2,
            "name": "python3.11",
        }
        # A name is the session's to choose
        named = self.sample(cpu=90.0, busy=[[9, 90.0, "evil\x1b[31m\nname"]]).event()
        assert named.details == ["cpu 90%  busiest: [9] evil[31m\\nname 90%"]

    def test_a_reader_of_the_busiest_that_ended_is_said(self):
        # Under gVisor, the busiest are read inside the session, which can
        # end what reads them
        ended = self.sample(cpu=90.0, busy_unread=True).event()
        assert ended.details == [
            "cpu 90%  busiest NO LONGER READ, its reader in the session ended"
        ]
        assert ended.fields["busiest_unread"] is True
        # Only as the launcher writes it
        assert not self.sample(cpu=90.0, busy_unread="yes").busiest_unread

    def test_a_limit_that_is_near_and_one_that_is_reached_are_said(self):
        near = self.sample(mem=[12 * GIB, 16 * GIB], rose=["memory"]).event()
        assert near.details == ["running low on memory  mem 12g of 16g (75%)"]
        assert "flagged" not in near.fields
        reached = self.sample(
            mem=[15 * GIB, 16 * GIB],
            tmpfs={"/tmp": [39, 40]},
            stalled={"memory": 35.0},
            cpu=150.0,
            cpus=1.5,
            throttled=12.0,
            rose=["/tmp"],
        ).event()
        assert (
            reached.details[0]
            == "ALMOST OUT OF memory, /tmp, STALLED for want of memory"
            "  mem 15g of 16g (93%), short of it 35% of the time"
            "  cpu 150% of 1.5 cpus, held back 12.0s  /tmp 97%"
        )
        assert reached.fields["flagged"]

    def test_no_limit_is_no_share_and_a_name_is_the_sessions_to_choose(self):
        event = self.sample(
            mem=[GIB, None], pids=[5, None], top=[[9, GIB, "evil\x1b[31m\nname"]]
        ).event()
        assert event.details == ["mem 1g  pids 5  top: [9] evil[31m\\nname 1g"]

    def test_a_process_that_was_ended_is_said_with_the_likely_one(self):
        ended = health.read_health(
            7.0, {"t": 7.0, "oom": 2, "gone": [[812, 9 * GIB, "node"]]}
        )
        assert ended is not None
        assert ended.event().details == [
            "OUT OF MEMORY, a process was ended for it  gone since: [812] node 9g"
        ]
        unseen = health.read_health(7.0, {"t": 7.0, "oom": 3, "gone": []})
        assert unseen is not None
        assert "which one was not seen" in unseen.event().details[0]
        assert health.read_health(7.0, {"t": 7.0, "pid": 5}) is None

    def test_a_line_that_does_not_hold_up_is_passed_over(self):
        record = noted(
            {"t": 1, "health": {"mem": "lots"}},
            {"t": 1, "health": []},
            {"t": 1, "oom": "often"},
            {"t": 1, "health": {"top": [[1, 2]]}},
            {"t": 2, "health": {"mem": [1, 2]}},
        )
        assert [found.when for found in record.samples] == [2.0]
        assert record.ended == []

    def test_the_header_sums_it_up(self):
        samples = [
            self.sample(
                mem=[2 * GIB, 16 * GIB], cpu=100.0, seconds=30.0, pids=[10, 512]
            ),
            self.sample(
                mem=[9 * GIB, 16 * GIB],
                cpu=400.0,
                seconds=10.0,
                cpus=4,
                throttled=6.0,
                pids=[400, 512],
                tmpfs={"/tmp": [1, 100]},
                stalled={"memory": 22.0},
            ),
        ]
        ended = [health.Ended(8.0, 2)]
        assert health.health_summary(samples, ended) == [
            "  memory 9g of 16g (56%) at most",
            "  cpu 175% on average, 400% at most of 4 cpus, held back 6s in all",
            "  pids 78% of its limit at most",
            "  STALLED for want of memory, up to 22% of the time",
            "  OUT OF MEMORY, a process was ended for it 2 times",
        ]
        assert health.health_summary([], []) == []
