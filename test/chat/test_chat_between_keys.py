#!/usr/bin/env python3
"""--line-mode: what looks at the line being typed, run by the thread that
reads it."""

from __future__ import annotations

import signal
import threading
import time
import unittest.mock
from concurrent.futures import Future, ThreadPoolExecutor

import pytest
from chat_harness import PATIENCE

from claude_airlock.chat.terminal import between_keys
from claude_airlock.chat.terminal.between_keys import LOOK, BetweenKeys


def came[T](answer: Future[T]) -> T:
    """What another thread was told, waited for as readline waits for a
    key: any signal is handled meanwhile, where a wait for a lock goes on
    after one that has reads go on."""
    until = time.monotonic() + PATIENCE
    while not answer.done():
        assert time.monotonic() < until, "the other thread was told nothing"
        time.sleep(0.001)
    return answer.result()


class BetweenKeysTest:
    def test_whoever_asks_looks_while_no_line_is_read(self):
        keys = BetweenKeys()
        with ThreadPoolExecutor(1) as other:
            here = other.submit(threading.get_ident).result()
            assert other.submit(keys.ask, threading.get_ident).result() == here

    def test_the_thread_that_reads_looks_while_it_does(self):
        keys = BetweenKeys()
        with ThreadPoolExecutor(1) as other, keys.reading():
            asked = other.submit(keys.ask, threading.get_ident)
            assert came(asked) == threading.get_ident()
            # And when it asks itself
            assert keys.ask(threading.get_ident) == threading.get_ident()

    def test_a_thread_within_a_key_that_is_not_done_is_not_waited_for_twice(self):
        # Stood in for by the signal kept from it: as within a search of
        # the lines typed with editline, its handler is not run. Whoever
        # asks looks itself then
        keys = BetweenKeys()

        def asked_late() -> int:
            time.sleep(0.02)
            return keys.ask(threading.get_ident)

        with ThreadPoolExecutor(1) as other, keys.reading():
            asks = came(other.submit(threading.get_ident))
            signal.pthread_sigmask(signal.SIG_BLOCK, {LOOK})
            try:
                with unittest.mock.patch.object(between_keys, "ANSWER_WAIT", 0.05):
                    assert came(other.submit(keys.ask, threading.get_ident)) == asks
                # However long the next would be asked for
                with unittest.mock.patch.object(between_keys, "ANSWER_WAIT", 1e9):
                    assert came(other.submit(keys.ask, threading.get_ident)) == asks
            finally:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {LOOK})
            # Once it is out of the key it is waited for as before: here
            # in a wait for a lock, which a signal does not end either
            asked = other.submit(asked_late)
            threading.Event().wait(0.1)
            assert came(asked) == threading.get_ident()

    def test_no_signal_is_sent_where_one_would_end_a_key(self):
        waits = threading.Event()
        waits.set()
        keys = BetweenKeys(waits.is_set)
        with ThreadPoolExecutor(1) as other, keys.reading():
            with unittest.mock.patch.object(signal, "pthread_kill") as sent:
                asked = other.submit(keys.ask, threading.get_ident)
                time.sleep(0.05)
                assert not sent.called
            assert not asked.done()
            # And it is asked once the key is done
            waits.clear()
            assert came(asked) == threading.get_ident()

    def test_the_signal_is_as_it_was_once_the_line_is_read(self):
        before = signal.getsignal(LOOK)
        with BetweenKeys().reading():
            assert signal.getsignal(LOOK) != before
        assert signal.getsignal(LOOK) == before

    def test_ctrl_c_that_comes_with_the_signal_is_ctrl_c(self):
        with pytest.raises(KeyboardInterrupt), BetweenKeys().reading():
            raise SystemError("a result with an exception set") from KeyboardInterrupt()
        # Not any other
        with pytest.raises(SystemError), BetweenKeys().reading():
            raise SystemError("a bug")
