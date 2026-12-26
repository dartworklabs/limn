"""limn.builds.mark_store.MarkBacklog: a list of pins waits a bounded time for marks nobody measured yet, the rest is
measured beside the requests, and the count the polled token carries goes up once they are all known.

Run: uv run pytest -q src/limn/builds/tests/test_mark_backlog.py
"""

import contextlib
import io
import threading
import time
import unittest

from limn.builds.mark_store import MarkBacklog, RangeBoxCache

PIECES = ((1, (0.1, 0.2, 0.3, 0.4)),)
PAST = 0.0  # a time.monotonic() long gone: nothing more may be measured for the answer


def key(lo, build="pages-1", folder="/state"):
    """The cache key of the range that starts on line lo."""
    return (folder, build, "/ms/main.tex", 150, lo, lo)


class MarkBacklogRounds(unittest.TestCase):
    """What a list went without is measured once, in the background, and announced once."""

    def setUp(self):
        """A backlog over a fresh cache, and the ranges measured so far."""
        self.cache = RangeBoxCache()
        self.backlog = MarkBacklog(lambda: self.cache)
        self.measured = []

    def measure(self, lo, gate=None):
        """A computation that records its range, after gate opened when there is one."""

        def once():
            """Wait for the gate, note the range and answer it."""
            if gate is not None:
                gate.wait(30)
            self.measured.append(lo)
            return PIECES

        return once

    def until(self, rounds):
        """Wait until the backlog has announced so many rounds."""
        end = time.monotonic() + 30
        while self.backlog.rounds() < rounds and time.monotonic() < end:
            time.sleep(0.002)
        self.assertEqual(self.backlog.rounds(), rounds)

    def test_a_list_in_time_measures_as_it_always_did_and_announces_nothing(self):
        """Before the deadline every range is measured for the answer itself, and no reader is told to read again."""
        later = time.monotonic() + 30
        self.assertEqual([self.backlog.answer(key(n), self.measure(n), later) for n in range(5)], [PIECES] * 5)
        self.assertEqual((self.measured, self.backlog.rounds()), ([0, 1, 2, 3, 4], 0))

    def test_ranges_past_the_deadline_are_measured_beside_the_list_and_announced_once(self):
        """The list has its answer while nothing is measured yet; when all are, one round is counted and the next list
        has every mark without measuring one."""
        gate = threading.Event()
        without = [self.backlog.answer(key(n), self.measure(n, gate), PAST) for n in range(20)]
        self.assertEqual((without, self.measured, self.backlog.rounds()), ([()] * 20, [], 0))
        gate.set()
        self.until(1)
        self.assertEqual(sorted(self.measured), list(range(20)))
        again = [self.backlog.answer(key(n), self.measure(n), PAST) for n in range(20)]
        self.assertEqual((again, len(self.measured), self.backlog.rounds()), ([PIECES] * 20, 20, 1))

    def test_a_second_list_during_the_work_does_not_wait_nor_measure_twice(self):
        """Another viewer asks for the same ranges, with time left, while the first round runs: it gets its answer at
        once, and each range is measured once all the same."""
        gate = threading.Event()
        for _viewer in range(2):
            for n in range(6):
                self.backlog.answer(key(n), self.measure(n, gate), PAST if _viewer == 0 else time.monotonic() + 30)
        gate.set()
        self.until(1)
        self.assertEqual(sorted(self.measured), list(range(6)))

    def test_one_range_asked_for_itself_is_waited_for(self):
        """Without a deadline the answer has its pieces, even while the backlog is at work on others."""
        gate = threading.Event()
        self.backlog.answer(key(1), self.measure(1, gate), PAST)
        self.assertEqual(self.backlog.answer(key(2), self.measure(2), None), PIECES)
        gate.set()
        self.until(1)

    def test_the_ranges_of_a_build_that_left_the_screen_are_dropped(self):
        """A rebuild lands while ranges of the build before it wait: those are not measured any more, another
        document's are."""
        gate = threading.Event()
        for n in range(10):
            self.backlog.answer(key(n), self.measure(("old", n), gate), PAST)
        self.backlog.answer(key(0, folder="/other"), self.measure("other", gate), PAST)
        self.backlog.answer(key(0, "pages-2"), self.measure("new", gate), PAST)
        gate.set()
        self.until(1)
        old = [name for name in self.measured if isinstance(name, tuple)]
        self.assertLess(len(old), 4, old)
        self.assertEqual({name for name in self.measured if isinstance(name, str)}, {"other", "new"})

    def test_a_range_that_cannot_be_measured_is_reported_and_brings_no_reader_back(self):
        """When all that waited raised, the count stays: a new count would make every viewer ask, fail and ask again."""

        def broken():
            """The machine has no room for a process."""
            raise OSError("no room")

        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.backlog.answer(key(1), broken, PAST)
            end = time.monotonic() + 30
            while "no room" not in said.getvalue() and time.monotonic() < end:
                time.sleep(0.002)
            time.sleep(0.02)
        self.assertIn("no room", said.getvalue())
        self.assertEqual(self.backlog.rounds(), 0)
        self.backlog.answer(key(1), self.measure(1), PAST)
        self.until(1)


if __name__ == "__main__":
    unittest.main()
