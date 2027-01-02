"""CPU budgets of the tests that say a reading does not go over its input again and again, counted in the speed of the
machine and the Python they run on."""

import contextlib
import functools
import gc
import time
from collections.abc import Iterator

# CPU seconds reference_read took where the CPU budgets of the tests were set (CPython 3.14): each budget is counted in
# it (cpu_budget), so a slower machine or Python is given longer, and a regression these tests catch there costs as many
# budgets anywhere.
REFERENCE_READ = 0.008


def read_now() -> float:
    """CPU seconds this interpreter takes to read 1,200,000 characters one at a time, the work the functions timed by
    the tests do: the least of three reads, so a busy moment counts less."""
    text = "ab\\{[ " * 200_000
    best = float("inf")
    for _ in range(3):
        start = time.thread_time()
        count = 0
        for char in text:
            if char == "\\":
                count += 1
        best = min(best, time.thread_time() - start)
    return best


@functools.cache
def reference_read() -> float:
    """read_now, once a test process."""
    return read_now()


def cpu_budget(seconds: float) -> float:
    """The CPU seconds a test may take here for one that took well under seconds where the budgets were set: seconds
    times how many times longer reference_read takes here than REFERENCE_READ, and never less than seconds (a test of
    3.10 on a CI runner read 5,000 runs of escaped brackets in 0.56 s against a fixed 0.5 s)."""
    return seconds * max(1.0, reference_read() / REFERENCE_READ)


@contextlib.contextmanager
def within_cpu(seconds: float) -> Iterator[None]:
    """What stands under `with` takes less than cpu_budget(seconds) of this thread's time. Python's collection of unused
    objects is held back meanwhile: a full one goes through all that the tests before this one left in the process, and
    took 0.4 s of a CI runner in the middle of a work of 10 ms. A work past its budget is held against the speed the
    machine has at that moment too, which another program on the same core can halve."""
    is_collecting = gc.isenabled()
    gc.disable()
    started = time.thread_time()
    try:
        yield
        spent = time.thread_time() - started
    finally:
        if is_collecting:
            gc.enable()
    budget = cpu_budget(seconds)
    if spent >= budget:
        budget = max(budget, seconds * read_now() / REFERENCE_READ)
    assert spent < budget, f"{spent:.3f} s of the processor's time, of {budget:.3f} s"
