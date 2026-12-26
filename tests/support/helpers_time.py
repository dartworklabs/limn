"""Time in the tests that cannot do without it. A test waits for what it wants to see and not for a while; where the code
under test keeps a time of its own, a machine that stands still for a second must not decide what the test says. So a bound
is taken from the quickest of several runs (least_seconds), and a limit that the work under test needs a part of is tried
again, longer, until the work got that far (longer_limits)."""

import time
from collections.abc import Callable, Iterator


def least_seconds(work: Callable[[], bool], bound: float, tries: int = 5) -> float:
    """The wall time work takes at its quickest, of at most `tries` runs, no more of them once one stays under bound. For a
    wait that the code bounds itself: a busy machine only ever adds to it, so one run past the bound says nothing, and
    code that waits too long does so every time. Each run checks what the code answers, and says whether it got as far
    as the wait to be measured; one that did not is not counted."""
    quickest = float("inf")
    for _ in range(tries):
        began = time.monotonic()
        if work():
            quickest = min(quickest, time.monotonic() - began)
        if quickest < bound:
            break
    return quickest


def longer_limits(first: float) -> Iterator[float]:
    """Limits in seconds, `first` and then three times four times the one before, for a program that is to be stopped
    in the middle: the test leaves the loop at the first limit in which the program got to its middle. What is said of
    the stopped program holds for every limit. The last one is long enough for any machine, so a program that never
    gets there fails the test after the loop."""
    for step in range(4):
        yield first * 4**step
