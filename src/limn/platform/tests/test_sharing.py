"""limn.platform.sharing - which requests are given one computation's answer (docs/handbook/architecture.md §HTTP 읽기 능력과
유지 실행).

The clock is the test's own, and threads meet at events, never at a sleep.

Run: uv run pytest -q src/limn/platform/tests/test_sharing.py
"""

import threading
import unittest

from limn.platform.sharing import SharedAnswers


class Shared(unittest.TestCase):
    """SharedAnswers over a clock the test sets."""

    def setUp(self):
        """Time 10, nothing computed; self.made lists the computations in the order they ran."""
        self.now = 10
        self.made: list[str] = []
        self.shared = SharedAnswers(lambda: self.now)

    def ask(self, key, arrived, name) -> str:
        """The answer a request of this key and arrival is answered with; `name` is what its own computation says."""

        def compute():
            """Record that this request computed, and answer with its name."""
            self.made.append(name)
            return name

        return self.shared.answer(key, arrived, compute)

    def test_only_a_request_that_arrived_before_the_computation_began_is_given_it(self):
        """A computation began at 10. A request that arrived at 9 is told its answer; one that arrived at 10 - the
        same tick, so perhaps after it - or later computes its own, since something may have been written between."""
        self.assertEqual(self.ask("list", 5, "first"), "first")
        self.assertEqual(self.ask("list", 9, "second"), "first")
        self.now = 20
        self.assertEqual(self.ask("list", 10, "third"), "third")
        self.now = 30
        self.assertEqual(self.ask("list", 25, "fourth"), "fourth")
        self.assertEqual(self.made, ["first", "third", "fourth"])

    def test_another_key_is_another_answer(self):
        """A request that arrived in time for an answer of another key is not given it."""
        self.assertEqual(self.ask(("all", None), 5, "all"), "all")
        self.assertEqual(self.ask(("open", None), 5, "open"), "open")

    def test_a_request_without_an_arrival_shares_nothing(self):
        """GetRequest's default arrival is later than any computation: such a request always computes."""
        self.assertEqual(self.ask("list", 5, "first"), "first")
        self.assertEqual(self.ask("list", 2**63 - 1, "own"), "own")

    def start(self, arrived, compute):
        """A thread that asks for "list" with this arrival and computation; it puts the answer, or the exception, into
        self.got[arrived]."""

        def run():
            """Ask, and keep what came of it."""
            try:
                self.got[arrived] = self.shared.answer("list", arrived, compute)
            except RuntimeError as error:
                self.got[arrived] = error

        thread = threading.Thread(target=run)
        thread.start()
        return thread

    def running(self, outcome):
        """Start a computation that began at 10 and does not end before self.end is set, when it answers `outcome` or
        raises it. Returns its thread once it runs."""
        self.got: dict[int, object] = {}
        begun, self.end = threading.Event(), threading.Event()

        def compute():
            """Hold until the test lets go."""
            begun.set()
            assert self.end.wait(30)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        thread = self.start(5, compute)
        self.assertTrue(begun.wait(30))
        return thread

    def own(self, name):
        """A computation that records its name."""

        def compute():
            """One recorded computation."""
            self.made.append(name)
            return name

        return compute

    def test_those_who_arrived_too_late_share_the_next_one(self):
        """While a computation that began at 10 runs, one request that arrived before it and three that arrived
        after it ask. The early one is given that answer; the three wait for it and then share one computation."""
        self.made = []
        threads = [self.running("first")]
        self.now = 50
        threads += [self.start(arrived, self.own("next")) for arrived in (7, 21, 22, 23)]
        self.end.set()
        for thread in threads:
            thread.join(30)
        self.assertEqual(self.got, {5: "first", 7: "first", 21: "next", 22: "next", 23: "next"})
        self.assertEqual(self.made, ["next"])

    def test_a_failure_reaches_only_the_request_that_computed(self):
        """A computation that raises answers its own request with the error; the one that waited for it computes and is
        answered."""
        broken = RuntimeError("disk")
        threads = [self.running(broken)]
        self.now = 50
        threads.append(self.start(7, self.own("retry")))
        self.end.set()
        for thread in threads:
            thread.join(30)
        self.assertEqual(self.got, {5: broken, 7: "retry"})


if __name__ == "__main__":
    unittest.main()
