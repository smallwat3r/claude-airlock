"""What the conversations of a project did, summed (see dashboard/data/mix.py):
of each conversation its most of each list, the files written outside the
project first, the files read outside it, each name counted by the whole
of it and said on one line and cut, as --trace stats counts and says it."""

from __future__ import annotations

import dataclasses
from collections import Counter

from claude_airlock.dashboard.data.mix import (
    MOST_MIXED,
    MOST_SAID,
    Cut,
    Mixed,
    mix_of,
)
from claude_airlock.events import flat
from claude_airlock.report import stats, stats_shown
from claude_airlock.report.brief import PREVIEW_WIDTH, shortened
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.outcomes import OUTSIDE_FLAG
from claude_airlock.report.transcripts.summary import (
    Counted,
    Figures,
    Flagged,
    session_figures,
)

ESCAPES = "\x1b]8;;https://evil.test\x07\x1b[2J\u202e"


def figures(
    calls: Counter[str] | None = None,
    written: Counted | None = None,
    read: Counted | None = None,
    pages: Counter[str] | None = None,
) -> Figures:
    """The figures of a conversation of nothing but these."""
    none = session_figures([], "/p")
    return dataclasses.replace(
        none,
        calls=calls or none.calls,
        written=written or none.written,
        read=read or none.read,
        pages=pages or none.pages,
    )


def test_a_conversation_keeps_its_most_of_each_list():
    calls = Counter({f"tool{at}": at + 1 for at in range(MOST_MIXED + 5)})
    mix = mix_of(figures(calls=calls))
    assert len(mix.by_tool) == MOST_MIXED
    # Those it called least are the ones let go of
    assert "tool0" not in mix.by_tool
    assert mix.by_tool[f"tool{MOST_MIXED + 4}"] == MOST_MIXED + 5


def test_the_sums_put_what_was_written_outside_first_and_count_the_reads_outside():
    one = mix_of(
        figures(
            written=Counted(Counter({"/p/a.py": 5, "/etc/hosts": 1}), {"/etc/hosts"}),
            read=Counted(
                Counter({"/p/a.py": 3, "/home/me/.ssh/config": 2}),
                {"/home/me/.ssh/config"},
            ),
            pages=Counter({"docs.test": 2}),
        )
    )
    other = mix_of(
        figures(
            written=Counted(Counter({"/p/a.py": 2}), set()),
            pages=Counter({"docs.test": 1, "pypi.org": 4}),
        )
    )
    mixed = Mixed()
    mixed.add(one)
    mixed.add(other)
    said = mixed.said()
    assert said["conversations"] == 2
    assert said["written"] == [
        {"name": "/etc/hosts", "count": 1, "outside": True},
        {"name": "/p/a.py", "count": 7, "outside": False},
    ]
    assert said["read_outside"] == [{"name": "/home/me/.ssh/config", "count": 2}]
    assert said["pages"] == [
        {"name": "pypi.org", "count": 4},
        {"name": "docs.test", "count": 3},
    ]
    assert said["counted"] == {
        "by_tool": {"all": 0, "count": 0},
        "written": {"all": 2, "count": 8},
        "written_outside": {"all": 1, "count": 1},
        "read_outside": {"all": 1, "count": 2},
        "pages": {"all": 2, "count": 7},
    }


def test_a_file_written_outside_less_than_the_most_kept_is_not_lost():
    written = Counter({f"/p/{at}.py": 5 for at in range(MOST_MIXED + 5)})
    written["/etc/hosts"] = 1
    mix = mix_of(figures(written=Counted(written, {"/etc/hosts"})))
    assert len(mix.written.counts) == MOST_MIXED
    assert mix.written.outside == {"/etc/hosts"}
    mixed = Mixed()
    mixed.add(mix)
    said = mixed.said()
    assert said["written"][0] == {"name": "/etc/hosts", "count": 1, "outside": True}
    assert said["counted"]["written_outside"] == {"all": 1, "count": 1}


def test_each_list_said_is_bounded_and_each_name_on_one_line():
    mixed = Mixed()
    for at in range(3):
        names = Counter({f"f{at}.{n}{ESCAPES}\nforged": 1 for n in range(MOST_MIXED)})
        mixed.add(mix_of(figures(written=Counted(names, set()), pages=names)))
    said = mixed.said()
    assert len(said["written"]) == len(said["pages"]) == MOST_SAID
    assert said["counted"]["written"] == {
        "all": 3 * MOST_MIXED,
        "count": 3 * MOST_MIXED,
    }
    for one in said["written"] + said["pages"]:
        assert not any(character in one["name"] for character in "\x1b\x07\n\u202e")


def test_a_conversation_says_its_tools_and_how_many_of_each_it_had_past_those_kept():
    calls = Counter({f"tool{at}{ESCAPES}": at + 1 for at in range(MOST_MIXED + 5)})
    written = Counter({f"/p/{at}.py": 1 for at in range(MOST_MIXED + 2)})
    brief = mix_of(
        figures(
            calls=calls,
            written=Counted(written, {"/p/0.py"}),
            read=Counted(Counter({"/p/a.py": 3, "/etc/hosts": 1}), {"/etc/hosts"}),
            pages=Counter({"docs.test": 2, "pypi.org": 1}),
        )
    ).brief()
    assert brief["counted"] == {
        "by_tool": {"all": MOST_MIXED + 5, "count": sum(calls.values())},
        "written": {"all": MOST_MIXED + 2, "count": MOST_MIXED + 2},
        "written_outside": {"all": 1, "count": 1},
        "read": {"all": 2, "count": 4},
        "read_outside": {"all": 1, "count": 1},
        "pages": {"all": 2, "count": 3},
    }
    # The tools it called most, each name on one line
    assert len(brief["by_tool"]) == MOST_SAID
    first = brief["by_tool"][0]
    assert first["name"].startswith(f"tool{MOST_MIXED + 4}")
    assert first["count"] == MOST_MIXED + 5
    assert not any(character in first["name"] for character in "\x1b\x07\n\u202e")


def trace_stats_rows(*each: Figures) -> list[str]:
    """The rows of the files written and the pages fetched --trace stats
    says of sessions of these figures."""
    summed = stats.Stats("/p")
    for at, one in enumerate(each):
        summed.add(f"s{at}", SessionTrace([], [], one, "", 0, Flagged()))
    lines = stats_shown.stats_lines(summed)
    return [line for line in lines if line.startswith("  /")]


def test_a_name_past_the_width_of_a_preview_is_kept_and_said_cut():
    long = f"/etc/{ESCAPES}\n" + "a" * (50 * PREVIEW_WIDTH)
    mix = mix_of(
        figures(
            written=Counted(Counter({long: 2}), {long}),
            read=Counted(Counter({long: 1}), {long}),
            pages=Counter({long: 3}),
        )
    )
    cut = shortened(flat(long))
    # Kept no longer than it is said, whatever its length
    for kept in (*mix.written.counts, *mix.read_outside, *mix.pages):
        assert isinstance(kept, Cut)
        assert kept.said == cut
    mixed = Mixed()
    mixed.add(mix)
    said = mixed.said()
    assert said["written"] == [{"name": cut, "count": 2, "outside": True}]
    assert said["read_outside"] == [{"name": cut, "count": 1}]
    assert said["pages"] == [{"name": cut, "count": 3}]
    assert not any(character in cut for character in "\x1b\x07\n\u202e")


def test_names_alike_up_to_the_cut_are_summed_apart_as_trace_stats_sums_them():
    # --trace stats counts each whole name, those of two sessions alike as
    # one, and says each cut: two rows that read the same
    alike = "/etc/" + "a" * PREVIEW_WIDTH
    one, other = f"{alike}1", f"{alike}2"
    first = figures(
        written=Counted(Counter({one: 3, other: 1}), {one, other}),
        pages=Counter({one: 2}),
    )
    second = figures(
        written=Counted(Counter({one: 2}), {one}),
        pages=Counter({other: 5}),
    )
    mixed = Mixed()
    mixed.add(mix_of(first))
    mixed.add(mix_of(second))
    said = mixed.said()
    cut = shortened(alike)
    assert said["written"] == [
        {"name": cut, "count": 5, "outside": True},
        {"name": cut, "count": 1, "outside": True},
    ]
    assert said["pages"] == [{"name": cut, "count": 5}, {"name": cut, "count": 2}]
    assert said["counted"]["written"] == {"all": 2, "count": 6}
    assert said["counted"]["written_outside"] == {"all": 2, "count": 6}
    assert said["counted"]["pages"] == {"all": 2, "count": 7}
    rows = [
        f"  {one['name']} x{one['count']}{OUTSIDE_FLAG if one['outside'] else ''}"
        for one in said["written"]
    ]
    rows += [f"  {one['name']} x{one['count']}" for one in said["pages"]]
    assert sorted(rows) == sorted(trace_stats_rows(first, second))
