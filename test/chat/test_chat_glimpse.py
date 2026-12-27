#!/usr/bin/env python3
"""--line-mode: the latest of claude's thinking above the prompt, for
/thinking live."""

from __future__ import annotations

import re

from chat_harness import written

from claude_airlock.chat import glimpse as glimpsing
from claude_airlock.chat import reply as replying
from claude_airlock.chat.terminal import console
from claude_airlock.chat.terminal.page import Page
from claude_airlock.report.layout import PLAIN, Layout
from claude_airlock.settings import ThinkingShown


class Clock:
    """What stands for time.monotonic, moved on by the test."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def terminal(columns: int = 61) -> tuple[console.Console, Page]:
    """A terminal whose rows above the prompt are written again in their
    place, as wide as given, and its page: a row is a column narrower."""
    screen = console.Console("/nowhere", columns=lambda: columns)
    screen._redrawn = True
    return screen, Page(screen, Layout(compact=True))


def shown(screen: console.Console) -> list[str]:
    """The rows above the head, without their colours."""
    return [re.sub(r"\x1b\[[0-9;]*m", "", row) for row in screen._working]


class GlimpseTest:
    def test_the_latest_sentences_that_fit_are_shown(self):
        screen, page = terminal()
        screen.height = lambda: 24
        clock = Clock()
        shows = glimpsing.Glimpse(page, "thinking", PLAIN, clock)
        with written():
            shows.start()
            shows.take("First I read the module.\n\nThen the tests, ")
            # Under a line of its own and the gutter, as among the lines
            assert shown(screen) == [
                "# thinking",
                "| First I read the module. Then the tests,",
            ]
            # Written again no more often than every so often: the rest
            # waits for the next time, or for the end
            shows.take("which all pass.")
            assert len(shown(screen)) == 2
            clock.now += glimpsing.EVERY
            shows.take(
                " Next the docs, which say less than the code does."
                " Then the README, with its table of settings and examples."
            )
            assert shown(screen) == [
                "# thinking",
                "| First I read the module. Then the tests, which all pass.",
                "| Next the docs, which say less than the code does. Then the",
                "| README, with its table of settings and examples.",
            ]
            # Three rows at most, of whole sentences, the earliest out
            clock.now += glimpsing.EVERY
            shows.take(" Last the changelog.")
            assert shown(screen) == [
                "# thinking",
                "| Then the tests, which all pass. Next the docs, which say",
                "| less than the code does. Then the README, with its table",
                "| of settings and examples. Last the changelog.",
            ]
            clock.now += glimpsing.EVERY
            shows.take(" " + "A long sentence goes on and on " * 7 + "to its end.")
            # One alone longer than the rows, whole in as many as it takes
            assert shown(screen) == [
                "# thinking",
                "| A long sentence goes on and on A long sentence goes on and",
                "| on A long sentence goes on and on A long sentence goes on",
                "| and on A long sentence goes on and on A long sentence goes",
                "| on and on A long sentence goes on and on to its end.",
            ]
            # As long as the terminal has the rows for it: no more than a
            # part of them, the usual rows at least
            screen.height = lambda: 9
            shows.stop()
        # Longer than that, its end, from a whole word on
        assert shown(screen) == [
            "# thinking",
            "| ...on A long sentence goes on and on A long sentence goes",
            "| on and on A long sentence goes on and on A long sentence",
            "| goes on and on A long sentence goes on and on to its end.",
        ]

    def test_it_goes_a_while_after_claude_stopped_thinking(self):
        screen, page = terminal()
        clock = Clock()
        shows = glimpsing.Glimpse(page, "thinking", PLAIN, clock)
        with written():
            shows.start()
            shows.take("Reading.")
            # Not while claude thinks, however long
            clock.now += glimpsing.LINGER * 2
            shows.look()
            assert shown(screen)
            shows.stop()
            clock.now += glimpsing.LINGER - 1
            shows.look()
            assert shown(screen)
            # Thinking again, the rows stay until the new thinking comes
            shows.start()
            clock.now += 2
            shows.look()
            assert shown(screen) == ["# thinking", "| Reading."]
            shows.take("Writing.")
            assert shown(screen) == ["# thinking", "| Writing."]
            shows.stop()
            clock.now += glimpsing.LINGER
            shows.look()
            assert shown(screen) == []
            # A block of thinking with nothing in it shows nothing
            shows.start()
            shows.stop()
            assert shown(screen) == []

    def test_it_is_cleaned_and_right_above_the_head(self):
        screen, page = terminal()
        shows = glimpsing.Glimpse(page, "thinking", PLAIN)
        with written():
            page.working("working     5s")
            page.progress(["agents      1 running"])
            shows.take("Clearing \x1b[2Jthe screen.")
        assert shown(screen) == [
            "# working     5s",
            "# agents      1 running",
            "# thinking",
            "| Clearing [2Jthe screen.",
        ]
        with written():
            shows.clear()
        assert shown(screen) == ["# working     5s", "# agents      1 running"]


def piece(kind: str, **more) -> dict:
    return {"type": kind, **more}


def told(*blocks: str) -> list[dict]:
    """The pieces of a message of blocks of thinking, as Claude Code tells
    them."""
    pieces = [piece("message_start", message={"id": "m1"})]
    for text in blocks:
        start = {"type": "thinking", "thinking": "", "signature": ""}
        delta = {"type": "thinking_delta", "thinking": text}
        pieces += [
            piece("content_block_start", content_block=start),
            piece("content_block_delta", delta=delta),
            piece("content_block_stop"),
        ]
    return [*pieces, piece("message_stop")]


def whole(text: str, display: str = "summarized", of: str = "m1") -> dict:
    """A block of thinking told whole, one at a time as Claude Code tells
    each block of a message."""
    block = {"type": "thinking", "thinking": text, "signature": "s"}
    message = {"id": of, "content": [block]}
    return {"type": "assistant", "message": message, "thinking_display": display}


class LiveThinkingTest:
    def test_live_thinking_is_shown_above_the_prompt_and_its_note_among_the_lines(
        self,
    ):
        screen, page = terminal()
        clock = Clock()
        shows = glimpsing.Glimpse(page, "thinking", PLAIN, clock)
        replies = replying.ReplyStream(page, lambda: None, glimpse=shows)
        replies.thinking = ThinkingShown.LIVE
        summary = "Reading the parser first."
        note = "Found the bug in parse(), fixing it next."
        with written() as lines:
            for event in told(summary, note):
                replies.piece(event, "summarized")
            # Told whole as well, which writes nothing more
            replies.whole(whole(summary))
            replies.whole(whole(note))
        assert shown(screen) == ["# thinking", f"| {summary}"]
        # The note comes right after the thinking: written, as with no
        # summary
        head = next(at for at, line in enumerate(lines) if "claude" in line)
        assert re.search(r"claude   progress$", lines[head])
        assert lines[head + 1 :] == [f"| {note}", ""]
        # Its while between the steps of a turn, the next message too
        with written():
            clock.now += glimpsing.LINGER - 1
            replies.look()
            replies.piece(piece("message_start", message={"id": "m2"}))
            assert shown(screen) == ["# thinking", f"| {summary}"]
            clock.now += 1
            replies.look()
        assert shown(screen) == []
        # Not once the turn is over: it goes at once
        with written():
            for event in told(summary):
                replies.piece(event, "summarized")
            assert shown(screen) == ["# thinking", f"| {summary}"]
            replies.turn_over()
        assert shown(screen) == []
        # Of a turn that ends while claude thinks, interrupted, too, and
        # the end of its block that comes late shows nothing again
        with written():
            clock.now += glimpsing.EVERY
            for event in told(summary)[:3]:
                replies.piece(event, "summarized")
            assert shown(screen) == ["# thinking", f"| {summary}"]
            replies.turn_over()
            assert shown(screen) == []
            replies.piece(piece("content_block_stop"))
            replies.look()
        assert shown(screen) == []
        # Nor shown any more once it is not to be shown live
        with written():
            for event in told(summary)[:3]:
                replies.piece(event, "summarized")
            replies.thinking = ThinkingShown.WHOLE
            replies.piece(piece("content_block_delta", delta={"thinking": " More."}))
        assert shown(screen) == []

    def test_a_note_after_a_summary_is_a_note_whole_or_in_pieces(self):
        _, page = terminal()
        replies = replying.ReplyStream(page, lambda: None)
        replies.thinking = ThinkingShown.WHOLE
        with written() as lines:
            for event in told("Reading.", "Found it."):
                replies.piece(event, "summarized")
        heads = [line.split()[-1] for line in lines if "claude" in line]
        assert heads == ["thinking", "progress"]
        # Told whole alone, each block of the message on its own
        file = Page(console.Console("/nowhere"), Layout())
        replies = replying.ReplyStream(file, lambda: None)
        replies.thinking = ThinkingShown.WHOLE
        with written() as lines:
            replies.whole(whole("Reading."))
            replies.whole(whole("Found it."))
            # Another message starts over
            replies.whole(whole("Writing.", of="m2"))
        said = [line[line.index("claude") :] for line in lines if "claude" in line]
        assert said == [
            "claude   thinking    Reading.",
            "claude   progress    Found it.",
            "claude   thinking    Writing.",
        ]
