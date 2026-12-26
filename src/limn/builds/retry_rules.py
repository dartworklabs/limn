"""Whether a build that failed is worth making again by itself (docs/adr/0094-a-failing-input-is-built-once.md).

A compiler's answer about its input stays the same until the input changes, so such a failure is settled. A failure of
the machine - no time, no memory, no disk, no container engine - passes, and is tried again after a pause that grows
with every failure of the same input.
"""

import re
from dataclasses import dataclass
from typing import TypeAlias

from limn.builds.values import BuildAborted, BuildFailed, CopyFailed, FailedBuild

FIRST_PAUSE_S = 60.0  # after the first passing failure of an input
LONGEST_PAUSE_S = 3600.0  # what the doubled pauses stop at

# What a compiler, its container or the system prints when the machine failed it, not the manuscript. A word of these in
# a manuscript's own text costs a build an hour, not a wrong page.
MACHINE_FAILED = re.compile(
    r"no space left on device|disk quota exceeded|\bfwrite\(\) failed|too many open files|resource temporarily unavailable"
    r"|cannot allocate memory|out of memory|bad_alloc|memory allocation of \d+ bytes failed"
    r"|^killed\s*$|\bsigkill\b|\bexit (?:-\d+|125|137)\b|gave return code 137\b"
    r"|cannot connect to the docker daemon|error response from daemon|error during connect",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class Settled:
    """The input failed by itself: only another input, or a person, has it built again."""


@dataclass(frozen=True)
class Passing:
    """The machine failed at `at` (seconds since the epoch); the same input is worth another try `pause` seconds later."""

    at: float
    pause: float


Verdict: TypeAlias = Settled | Passing


def judge(failure: FailedBuild, before: Verdict | None, now: float) -> Verdict:
    """What a build that failed at `now` says of its input. before is what the last build of the same input said, or
    None when this input is a new one: a passing failure after a passing one doubles its pause, up to LONGEST_PAUSE_S."""
    if not _machine_failed(failure):
        return Settled()
    match before:
        case Passing(pause=pause):
            return Passing(now, min(2 * pause, LONGEST_PAUSE_S))
        case Settled() | None:
            return Passing(now, FIRST_PAUSE_S)


def _machine_failed(failure: FailedBuild) -> bool:
    """Whether the machine, not the input, made this build fail. A copy that broke, a build that died of an exception
    and pages that could not be drawn from a PDF the compiler had just made are the machine's; a compiler's own failure
    is when its last words say so (MACHINE_FAILED)."""
    match failure:
        case CopyFailed() | BuildAborted():
            return True
        case BuildFailed(kind="timeout" | "render" | "pdf_copy"):
            return True
        case BuildFailed(detail=detail, output=output):
            return MACHINE_FAILED.search("%s\n%s" % (detail, output or "")) is not None


def pause_over(passing: Passing, now: float) -> bool:
    """Whether the pause has passed. A failure from the future - the clock was set back - has no known age: it has."""
    return not 0 <= now - passing.at < passing.pause
