"""CPU budgets of the tests that say a reading does not go over its input again and again, counted in the speed of the
machine and the Python they run on."""

import functools
import time

# CPU seconds reference_read took where the CPU budgets of the tests were set (CPython 3.14): each budget is counted in
# it (cpu_budget), so a slower machine or Python is given longer, and a regression these tests catch there costs as many
# budgets anywhere.
REFERENCE_READ = 0.008


@functools.cache
def reference_read() -> float:
    """CPU seconds this interpreter takes to read 1,200,000 characters one at a time, the work the functions timed by
    the tests do: the least of three reads, so a busy moment counts less. It is read once a test process."""
    text = "ab\\{[ " * 200_000
    best = float("inf")
    for _ in range(3):
        start = time.process_time()
        count = 0
        for char in text:
            if char == "\\":
                count += 1
        best = min(best, time.process_time() - start)
    return best


def cpu_budget(seconds: float) -> float:
    """The CPU seconds a test may take here for one that took well under seconds where the budgets were set: seconds
    times how many times longer reference_read takes here than REFERENCE_READ, and never less than seconds (a test of
    3.10 on a CI runner read 5,000 runs of escaped brackets in 0.56 s against a fixed 0.5 s)."""
    return seconds * max(1.0, reference_read() / REFERENCE_READ)
