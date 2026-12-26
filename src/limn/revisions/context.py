"""What a revision request works with: the process's scope cache and comparison jobs, and the owners' answers that the
composition root injects (RevisionContext)."""

import contextlib
import threading
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from limn.revisions.comparison import BuildFailure
from limn.revisions.engine_service import AskedEngine, no_engine_asked
from limn.revisions.needs import PinQuery
from limn.revisions.scope import PinScope
from limn.revisions.window_service import WindowCache
from limn.runtime.documents import Doc

if TYPE_CHECKING:
    from limn.revisions.jobs import RunningComparison


SCOPE_CACHE_KEEP = 32  # entries: counts, block key and the two patches, each cut at REVISION_DIFF_MAX + 1 bytes
SCOPE_SLOTS = 2  # scope computations (cache misses) reading git at once; more wait, then show whole
SCOPE_SECONDS_MAX = 60  # reading one commit's files for scoping, all git calls together


class ScopeCache:
    """Pin scopes already decided, keyed by (repo, base, head, pin facts) - commits are immutable, so an entry stays
    right until evicted (oldest first beyond keep). Holds only complete answers: a commit that could not be read
    (timeout, size) is not stored, so the next request tries again. slot() bounds how many cache misses read git at
    once; waiting longer than SCOPE_SECONDS_MAX gives up (the caller shows the whole commit, uncached). The composition
    root makes the process's one instance."""

    def __init__(self, keep: int = SCOPE_CACHE_KEEP, slots: int = SCOPE_SLOTS) -> None:
        """An empty cache of at most keep entries with `slots` git-reading slots."""
        self._rows: dict[tuple[str, ...], PinScope] = {}
        self._lock: threading.Lock = threading.Lock()
        self._slots: threading.BoundedSemaphore = threading.BoundedSemaphore(slots)
        self.keep: int = keep

    def get(self, key: tuple[str, ...]) -> PinScope | None:
        """The stored scope for key, or None."""
        with self._lock:
            return self._rows.get(key)

    def put(self, key: tuple[str, ...], value: PinScope) -> None:
        """Stores value, evicting the oldest entry when full."""
        with self._lock:
            if key not in self._rows and len(self._rows) >= self.keep:
                self._rows.pop(next(iter(self._rows)))
            self._rows[key] = value

    @contextlib.contextmanager
    def slot(self) -> Generator[bool]:
        """Yields True while holding one of the git-reading slots, or False after waiting SCOPE_SECONDS_MAX."""
        got = self._slots.acquire(timeout=SCOPE_SECONDS_MAX)
        try:
            yield got
        finally:
            if got:
                self._slots.release()

    def values(self) -> list[PinScope]:
        """The stored scopes (tests and diagnostics)."""
        with self._lock:
            return list(self._rows.values())

    def clear(self) -> None:
        """Forgets every stored scope."""
        with self._lock:
            self._rows.clear()


class RevisionJobs:
    """The process's comparison builds in progress: a lock, the running jobs' statuses by cache folder (finished ones
    live only in the bounded cache) and the build slots. The composition root makes the one instance."""

    def __init__(self, slots: int = 2) -> None:
        """No job running, `slots` builds allowed at once."""
        self.lock: threading.RLock = threading.RLock()
        self.active: dict[str, RunningComparison] = {}
        self.slots: threading.BoundedSemaphore = threading.BoundedSemaphore(slots)

    def busy(self) -> bool:
        """Report a pending comparison or a contended jobs registry without delaying the accepting loop."""
        if not self.lock.acquire(blocking=False):
            return True
        try:
            return bool(self.active)
        finally:
            self.lock.release()


def no_history_apart(_doc: Doc) -> tuple[Path, ...]:
    """The history_apart of a context whose maker knows no build: no file of any document's folder is another's."""
    return ()


@dataclass(frozen=True)
class RevisionContext:
    """What a revision service needs from the instance, made per request by the composition root."""

    timeout: int  # --build-timeout; a comparison is bounded by min(180, it)
    pins: PinQuery  # the pin owner's read for one pin of a document, injected by the composition root
    cache: ScopeCache
    jobs: RevisionJobs
    describe: Callable[[BuildFailure], tuple[str, str]]  # (message, API reason) a failed build records
    # The build owner's answers, injected by the composition root: which files' history a figure or Markdown document's
    # changes are (None for a LaTeX document), and the two builds a figure document's overlay lays one over the other
    # (None for any other document).
    history_files: Callable[[Doc], tuple[Path, ...] | None]
    overlay: Callable[[Doc], Mapping[str, object] | None]
    windows: WindowCache  # the run's history windows per HEAD (revision_window), so a status poll does not walk the log
    # The build owner's answer for a LaTeX document: the files in its folder that are another LaTeX document's alone
    # (revision_scope leaves them out of its history); none for any other document.
    history_apart: Callable[[Doc], tuple[Path, ...]] = no_history_apart
    asked_engine: AskedEngine = no_engine_asked  # the build owner's reading of which engine a manuscript asks for
