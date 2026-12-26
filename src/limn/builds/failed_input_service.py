"""The inputs that failed to build, kept so that none is built again and again (docs/handbook/build-sync.md §실패한 입력).

A build that nobody asked for - a round of the remote-main watch, the manuscript watch - asks here first. What an input
is made of is told without building: the commit, the files the build takes, and the tools it runs. A run of the server
starts with nothing kept, so the first round after a restart tries a failed commit once more.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from limn.builds.retry_rules import Passing, Settled, Verdict, judge, pause_over
from limn.builds.values import (
    BuildAborted,
    BuildFailed,
    BuildOk,
    BuildOkWithErrors,
    BuildUnchanged,
    CopyFailed,
    FinishedBuild,
)
from limn.runtime.documents import Doc

LOOK_EVERY_S = 60.0  # how often the manuscript watch, which comes every second, looks at a failed input again


@dataclass
class Attempt:
    """What one build took as its input, told by the build as it goes on (limn.builds.latex_build.compile_tex)."""

    taken: bytes = b""  # the commit and the files, as they were before the build read them
    outside: frozenset[str] = frozenset()  # the files outside the manuscript that a failed LaTeX run had read


@dataclass(frozen=True)
class FailedInput:
    """An input whose last build failed: what it was, and what the failure says of it."""

    taken: bytes
    tools: bytes
    outside: frozenset[str]
    verdict: Verdict


@dataclass
class FailedInputs:
    """The failed input of each document of this run, by document key. A document's entries are written under its build
    lock only; clock gives seconds since the epoch, which go on while the computer sleeps."""

    taken: Callable[[Doc], bytes]  # signs the commit and the files a build of a document takes, as they are now
    tools: Callable[[Doc, frozenset[str]], bytes]  # signs what builds it on this machine, and the files outside it
    clock: Callable[[], float] = time.time
    kept: dict[str, FailedInput] = field(default_factory=dict)
    looked: dict[str, float] = field(default_factory=dict)

    def finished(self, doc: Doc, attempt: Attempt, result: FinishedBuild) -> None:
        """Keep the input of a build that failed; forget the document's failed input after any other build."""
        match result:
            case CopyFailed() | BuildFailed() | BuildAborted() as failure:
                now, before = self.clock(), self.kept.get(doc.key)
                tools = self.tools(doc, attempt.outside)
                same = before is not None and (before.taken, before.tools) == (attempt.taken, tools)
                verdict = judge(failure, before.verdict if before is not None and same else None, now)
                self.kept[doc.key] = FailedInput(attempt.taken, tools, attempt.outside, verdict)
                self.looked[doc.key] = now
            case BuildOk() | BuildOkWithErrors() | BuildUnchanged():
                self.kept.pop(doc.key, None)

    def worth_building(self, doc: Doc) -> bool:
        """Whether a build nobody asked for may find anything new: False only while the input is the one whose build
        failed, and that failure is settled or its pause still runs."""
        failed = self.kept.get(doc.key)
        if failed is None:
            return True
        match failed.verdict:
            case Passing() as passing if pause_over(passing, self.clock()):
                return True
            case Passing() | Settled():
                return failed.taken != self.taken(doc) or failed.tools != self.tools(doc, failed.outside)

    def due(self, doc: Doc) -> bool:
        """Whether the manuscript watch should build a failed document again though none of its files changed: the pause
        of a passing failure is over, or its commit or tools are others. Looks once in LOOK_EVERY_S."""
        now = self.clock()
        if doc.key not in self.kept or 0 <= now - self.looked.get(doc.key, 0.0) < LOOK_EVERY_S:
            return False
        self.looked[doc.key] = now
        return self.worth_building(doc)
