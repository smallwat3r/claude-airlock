"""What a conversation changed in a file as one diff (see
dashboard/trace/composed.py), and the files of a view it is given for."""

from __future__ import annotations

import difflib
import itertools
import random

import pytest
from events_harness import a_view, prompt

from claude_airlock.budget import Budget
from claude_airlock.dashboard.trace import views
from claude_airlock.dashboard.trace.composed import (
    MOST_LENGTH,
    MOST_ROWS,
    Composed,
    How,
    Hunk,
    Step,
    composed,
    hunks_read,
    lines_of,
)
from claude_airlock.dashboard.trace.sections import changes as changes_section
from claude_airlock.events import Event, Who

FILE = [f"line {n}" for n in range(1, 41)]


def diffed(old: list[str], new: list[str]) -> list[str]:
    """A diff as the outcome of a call holds it, with both counts of each
    hunk, and the line of an empty side the one that comes next."""
    lines = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(3):
        low, high = group[0][1], group[-1][2]
        low_new, high_new = group[0][3], group[-1][4]
        lines.append(
            f"@@ -{low + 1},{high - low} +{low_new + 1},{high_new - low_new} @@"
        )
        for change, i, j, k, m in group:
            if change == "equal":
                lines += [" " + line for line in old[i:j]]
                continue
            lines += ["-" + line for line in old[i:j]]
            lines += ["+" + line for line in new[k:m]]
    return lines


def patched(
    old: list[str], new: list[str], *, makes: bool = False, removes: bool = False
) -> Step:
    hunks = hunks_read(diffed(old, new))
    return Step(How.PATCH, hunks, makes=makes, removes=removes)


def swap(old: str, new: str, *, every: bool = False) -> Step:
    return Step(How.SWAP, old=old, new=new, every=every)


def written(text: str, *, makes: bool = False) -> Step:
    return Step(How.WHOLE, new=text, makes=makes)


def review_of(*steps: Step) -> Composed:
    return composed(enumerate(steps))


def lines_in(made: Composed) -> list[str]:
    return [
        line for part in made.parts for hunk in part["hunks"] for line in hunk["lines"]
    ]


def applied(old: list[str], made: Composed) -> list[str]:
    """A file with a composed diff of one part applied, each hunk held to
    the lines it says it is at on both sides."""
    if not made.parts:
        return old
    (part,) = made.parts
    new: list[str] = []
    at = 0
    for hunk in part["hunks"]:
        new += old[at : hunk["old"] - 1]
        at = hunk["old"] - 1
        assert len(new) == hunk["new"] - 1
        for line in hunk["lines"]:
            if line[0] != "+":
                assert old[at] == line[1:]
                at += 1
            if line[0] != "-":
                new.append(line[1:])
    return new + old[at:]


def edited(file: list[str], chance: random.Random) -> list[str]:
    """A file with a few of its lines written over, removed or added to."""
    new = list(file)
    for _ in range(chance.randint(1, 3)):
        at = chance.randint(0, len(new))
        added = [f"new {chance.randint(0, 5)}" for _ in range(chance.randint(0, 3))]
        new[at : at + chance.randint(0, 3)] = added
    return new


@pytest.mark.parametrize("seed", range(60))
def test_the_diff_of_many_steps_takes_the_first_file_to_the_last(seed: int):
    chance = random.Random(seed)  # noqa: S311, a check's
    files = [FILE[: chance.randint(0, 40)]]
    for _ in range(chance.randint(1, 12)):
        files.append(edited(files[-1], chance))
    steps = [patched(old, new) for old, new in itertools.pairwise(files)]
    made = review_of(*steps)
    assert applied(files[0], made) == files[-1]
    said = [line[0] for line in lines_in(made)]
    assert (made.added, made.removed) == (said.count("+"), said.count("-"))


def test_a_line_added_then_rewritten_is_one_line_added():
    first = [*FILE[:10], "draft", *FILE[10:]]
    second = [*FILE[:10], "final", *FILE[10:]]
    made = review_of(patched(FILE, first), patched(first, second))
    assert (made.added, made.removed) == (1, 0)
    ((hunk,),) = [part["hunks"] for part in made.parts]
    assert hunk["lines"][3] == "+final"
    # Of the second alone: nothing of the first is left
    assert hunk["by"] == [1]


def test_what_was_put_back_is_no_change():
    other = [*FILE[:5], "other", *FILE[6:]]
    made = review_of(patched(FILE, other), patched(other, FILE))
    assert (made.parts, made.added, made.removed) == ([], 0, 0)


def test_a_change_by_something_else_starts_another_part():
    first = [*FILE[:10], "one", *FILE[10:]]
    # A formatter wrote the line over, which nothing told of
    unseen = [*FILE[:10], "formatted", *FILE[10:]]
    after = [*FILE[:10], "formatted", "two", *FILE[10:]]
    made = review_of(patched(FILE, first), patched(unseen, after))
    assert len(made.parts) == 2
    # And one that was told of, not what it changed
    made = review_of(patched(FILE, first), Step(How.UNSEEN), patched(first, FILE))
    assert len(made.parts) == 2


def test_tabs_noted_as_spaces_are_the_same_line():
    old = ["\tone", "two"]
    made = review_of(
        written("\tone\ntwo\n", makes=True),
        Step(How.PATCH, (Hunk(1, ("     one", "-two", "+three")),)),
    )
    assert len(made.parts) == 1
    assert lines_in(made) == ["+" + old[0], "+three"]


def test_a_file_made_then_edited_is_all_added():
    made = review_of(
        written("a\nb\nc\n", makes=True),
        swap("b", "B"),
        swap("c\n", "c\nd\n"),
    )
    assert lines_in(made) == ["+a", "+B", "+c", "+d"]
    assert made.parts[0]["hunks"][0]["old"] == 1


def test_a_file_written_whole_again_is_held_against_what_it_held():
    made = review_of(patched([], ["a", "b", "c"], makes=True), written("a\nc\n"))
    assert lines_in(made) == ["+a", "+c"]
    # Of one that was not known, all it holds is given and said to be
    made = review_of(written("a\nc\n"))
    assert made.parts[0]["rewritten"]
    assert lines_in(made) == ["+a", "+c"]


def test_a_file_removed_and_made_again_is_one_diff():
    made = review_of(
        patched(["a", "b"], [], removes=True),
        written("a\nz\n", makes=True),
    )
    assert lines_in(made) == [" a", "-b", "+z"]


def test_a_replacement_whose_line_is_not_known_says_none():
    made = review_of(swap("x = 1\ny = 2", "x = 1\ny = 3"))
    ((hunk,),) = [part["hunks"] for part in made.parts]
    assert (hunk["old"], hunk["new"]) == (None, None)
    assert hunk["lines"] == [" x = 1", "-y = 2", "+y = 3"]
    # One that goes on from it is told by its text, still at no line
    made = review_of(swap("y = 2", "y = 3"), swap("y = 3", "y = 4"))
    assert lines_in(made) == ["-y = 2", "+y = 4"]


def test_a_replacement_within_known_lines_is_placed():
    first = [*FILE[:9], "ten", *FILE[10:]]
    made = review_of(patched(FILE, first), swap("ten\nline 11", "ten\n11"))
    ((hunk,),) = [part["hunks"] for part in made.parts]
    assert hunk["old"] == 7
    assert "+11" in hunk["lines"]
    # Every one of a file is only known of one known whole
    whole = review_of(written("a\nb\na\n", makes=True), swap("a", "c", every=True))
    assert lines_in(whole) == ["+c", "+b", "+c"]
    part = review_of(patched(FILE, first), swap("line", "row", every=True))
    assert len(part.parts[0]["hunks"]) == 2


def test_hunks_that_overlap_are_each_shown_as_they_are():
    twice = Step(How.PATCH, (Hunk(1, ("-a", "+b")), Hunk(1, ("-c", "+d"))))
    made = review_of(twice)
    assert [hunk["old"] for hunk in made.parts[0]["hunks"]] == [None, None]


def test_a_patch_that_says_it_made_the_file_from_a_later_line_is_no_whole_one():
    patch = Step(How.PATCH, (Hunk(5, (" a", "+b")),), makes=True)
    made = review_of(patch, written("c\n"))
    assert [part["rewritten"] for part in made.parts] == [False, True]


def test_many_hunks_are_each_at_their_lines():
    # Composed one by one they took a minute, all of them in one pass
    count = 20_000
    hunks = tuple(Hunk(1 + 3 * n, ("-a", "+b", "+c")) for n in range(count))
    made = review_of(Step(How.PATCH, hunks))
    assert (made.added, made.removed, made.left_out) == (2 * count, count, 0)
    last = made.parts[0]["hunks"][-1]
    assert (last["old"], last["new"]) == (3 * count - 2, 4 * count - 3)


@pytest.mark.parametrize("put", ["aa", "a\n"])
def test_replacements_that_double_a_file_end_at_the_most_of_it(put: str):
    # 40 of them would be a terabyte
    doubled = [swap("a", put * 2, every=True) for _ in range(40)]
    made = review_of(written("a\n", makes=True), *doubled)
    assert 0 < made.left_out < 40
    assert sum(map(len, lines_in(made))) <= MOST_LENGTH + 1


def test_past_the_time_there_is_the_rest_is_left_out():
    steps = [written("a\n", makes=True), swap("a", "b")]
    assert composed(enumerate(steps), Budget(0.0)).left_out == 2


def test_nothing_is_no_line_of_a_replacement():
    assert lines_in(review_of(swap("", "a\nb\n"))) == ["+a", "+b"]
    assert lines_in(review_of(swap("a\n", ""))) == ["-a"]


def test_steps_past_the_most_lines_are_counted():
    long = "x\n" * (MOST_ROWS + 1)
    made = review_of(written(long, makes=True), swap("y", "z"))
    assert made.left_out == 1


def test_what_is_no_line_of_a_diff_is_passed_over():
    (hunk,) = hunks_read(
        ["stray", "@@ -0,0 +1,1 @@", "+a\nb", "\\ No newline at end of file"]
    )
    assert hunk == Hunk(1, ("+a b",))
    assert lines_of("a\n\n") == ["a", ""]


def test_a_step_is_read_as_it_was_kept():
    step = Step(How.PATCH, (Hunk(3, ("-a", "+b")),), makes=True)
    kept = step.as_json()
    assert [(hunk.start, tuple(hunk.lines)) for hunk in Step.read(kept).hunks] == [
        (3, ("-a", "+b"))
    ]
    assert Step.read(kept).makes


def call(when: float, link: str, tool: str, asked: dict, **noted: object) -> Event:
    who = Who.AGENT if link.startswith("a") else Who.CLAUDE
    fields = {"tool": tool, "input": asked, "failed": False, **noted}
    return Event(when, who, tool.lower(), ["call"], fields, link, call=True)


def an_edit(when: float, link: str, old: list[str], new: list[str]) -> Event:
    asked = {"file_path": "/p/a.py", "old_string": "x", "new_string": "y"}
    return call(when, link, "Edit", asked, patch={"diff": diffed(old, new)})


def test_a_view_gives_each_file_with_what_all_or_one_turn_changed():
    first = ["zero", *FILE]
    second = [*first, "last"]
    view = a_view(
        prompt(0.0),
        an_edit(1.0, "1", FILE, first),
        prompt(5.0),
        an_edit(6.0, "2", first, second),
        call(
            7.0,
            "3",
            "Bash",
            {"command": "rm b"},
            changed=[
                {"path": "/p/b", "deleted": True, "diff": diffed(["b"], [])},
                {"path": "/q/c", "outside": True, "diff": []},
            ],
        ),
        call(8.0, "a1.1", "Write", {"file_path": "/p/d", "content": "d\n"}),
    )
    a, b, c, d = view.review()
    assert (a["path"], a["became"], a["added"], a["changes"]) == (
        "/p/a.py",
        "modified",
        2,
        2,
    )
    assert (b["became"], b["removed"]) == ("deleted", 1)
    assert (c["outside"], c["added"]) == (True, 0)
    assert d["added"] == 1
    assert [file["path"] for file in view.review(1)] == ["/p/a.py"]
    whole = view.reviewed(0)
    assert whole is not None
    assert [hunk["by"] for hunk in whole["parts"][0]["hunks"]] == [[0], [1]]
    assert whole["calls"]["1"]["link"] == "2"
    alone = view.reviewed(0, 2)
    assert alone is not None
    assert alone["added"] == 1
    unseen = view.reviewed(2)
    assert unseen is not None
    assert (unseen["parts"], unseen["unseen"]) == ([], 1)
    made = view.reviewed(3)
    assert made is not None
    assert made["calls"]["0"]["agent"]
    # A file the turn did not change, and one that is not there
    assert view.reviewed(1, 1) is None
    assert view.reviewed(9) is None


def test_a_failed_call_changed_nothing():
    asked = {"file_path": "/p/a", "old_string": "x", "new_string": "y"}
    view = a_view(call(1.0, "1", "Edit", asked, failed=True))
    (file,) = view.review()
    assert (file["added"], file["failed"]) == (0, 1)


def test_a_change_is_counted_by_the_diff_noted_with_it():
    asked = {"file_path": "/p/a", "content": "\n".join([*FILE, "last"])}
    noted = {"diff": diffed(FILE, [*FILE, "last"])}
    view = a_view(call(1.0, "1", "Write", asked, patch=noted))
    file = view.reviewed(0)
    assert file is not None
    (change,) = file["calls"].values()
    assert (change["added"], change["removed"]) == (1, 0)


def test_an_edit_that_replaces_nothing_made_the_file():
    asked = {"file_path": "/p/a", "old_string": "", "new_string": "a\nb\n"}
    view = a_view(call(1.0, "a1.1", "Edit", asked))
    (file,) = view.review()
    assert (file["became"], file["added"], file["removed"]) == ("added", 2, 0)


def test_a_notebook_cell_with_nothing_put_in_it_changed_unseen():
    asked = {"notebook_path": "/p/a.ipynb", "new_source": "", "edit_mode": "delete"}
    view = a_view(call(1.0, "1", "NotebookEdit", asked))
    file = view.reviewed(0)
    assert file is not None
    assert (file["parts"], file["unseen"]) == ([], 1)


def test_a_review_cut_short_is_made_again_when_asked_for(
    monkeypatch: pytest.MonkeyPatch,
):
    asked = {"file_path": "/p/a", "content": "a\n"}
    view = a_view(call(1.0, "1", "Write", asked, patch={"created": True}))
    monkeypatch.setattr(views, "COMPOSED_SECONDS", 0.0)
    assert view.review()[0]["added"] == 0
    monkeypatch.undo()
    assert view.review()[0]["added"] == 1


@pytest.mark.parametrize(
    ("most", "content"), [("MOST_OF_A_CALL", "x" * 20), ("MOST_ROWS", "\n" * 11)]
)
def test_a_change_too_long_to_keep_is_said_to_be_unseen(
    most: str, content: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(changes_section, most, 10)
    view = a_view(call(1.0, "1", "Write", {"file_path": "/p/a", "content": content}))
    file = view.reviewed(0)
    assert file is not None
    assert (file["parts"], file["unseen"]) == ([], 1)
