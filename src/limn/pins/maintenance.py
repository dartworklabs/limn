"""Request-independent pin upkeep at startup, on source changes and every sixty seconds."""

import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass, field
from pathlib import Path

from limn.pins.store import PinStore, TrashPruned
from limn.platform.diagnostics import diagnostics
from limn.platform.effects import require_writer

# A few metadata calls every two seconds keep saved positions fresh without idle content reads.
CHECK_INTERVAL = 2.0
PERIODIC_INTERVAL = 60.0
# The baseline of a file no stamp taken before its read covers: signature never gives it (a size and an inode are never
# negative), so the next check sees a change whether the file is there or deleted.
UNSTAMPED = (-1, -1, -1)


def signature(path: Path) -> tuple[int, int, int] | None:
    """Read only metadata, treating disappearance or stat failure as a change that can later recover."""
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except OSError:
        return None


@dataclass
class PinMaintenance:
    """One run's upkeep; overlapping passes do no work and idle checks only stat cached names."""

    store: Callable[[], PinStore]
    days: int
    sources: Callable[[], Iterable[Path]] = lambda: ()
    # Work done before the pin lock is taken, so what is drawn under it is about today's files: the translation pairs'
    # alignments (limn.pins.pairing.service.PairService.refresh). Its failure is reported and the pass goes on.
    before_lock: Callable[[], None] = lambda: None
    # Files before_lock reads (limn.pins.pairing.service.PairService.watched): stamped before it runs, so an edit made
    # while it reads them is seen by the next check, also on a run's first pass.
    before_lock_files: Callable[[], Iterable[Path]] = lambda: ()
    # One more reason for watch to run a pass with no file changed: work before_lock held back is due now (the lag list
    # a pair computes at most every 15 seconds, limn.pins.pairing.service.PairService.lag_due).
    due: Callable[[], bool] = lambda: False
    # While this says so no pass is run: the pins stay as they are, and the next check after it ends runs one.
    held_back: Callable[[], bool] = lambda: False
    _running: threading.Lock = field(default_factory=threading.Lock)
    _observed: dict[Path, tuple[int, int, int] | None] = field(default_factory=dict)
    _completed: float = 0.0

    def run(self) -> None:
        """Converge once, keeping originals and the last successful baseline on failure. before_lock runs first,
        outside the pin lock, once this pass holds the run.

        Capture source stamps before reading them, so a change during a pass is still pending next tick. That holds
        for before_lock too: the files it reads (before_lock_files) and every file the last pass watched are stamped
        before it runs, and a watched file keeps that earlier stamp, so an edit landing while before_lock reads is
        seen by the next check; a file before_lock reads for the first time in this pass has no stamp taken before its
        read, so it keeps UNSTAMPED, which no stat gives, and the next check runs a pass, also when the file was
        deleted meanwhile; any other file first watched by this pass is stamped under the lock.
        The JSONL stamp discovers pins added by POST without reading that file on idle ticks.
        """
        require_writer()
        if self.held_back() or not self._running.acquire(blocking=False):
            return
        try:
            early = {path: signature(path) for path in {*self._observed, *self.before_lock_files()}}
            try:
                self.before_lock()
            except Exception as error:  # noqa: BLE001 — the pass still converges the pin files
                text = "warning: pin maintenance could not prepare before the lock: %s" % error
                diagnostics.emit("pin maintenance before lock:" + type(error).__name__, lambda: text)
            late = {path for path in self.before_lock_files() if path not in early}
            store = self.store()
            with store.lock:
                observed = {path: self._baseline(path, early, late) for path in self.sources()}
                pruned = store.maintain(self.days, time.time())
                observed[store.files.pins_jsonl] = signature(store.files.pins_jsonl)
                self._observed = observed
                self._completed = time.monotonic()
            self._report(pruned)
        except Exception as error:  # noqa: BLE001 — upkeep must retry without stopping the listener
            message = "warning: pin maintenance failed: %s" % error
            diagnostics.emit("pin maintenance:" + type(error).__name__, lambda: message)
        finally:
            self._running.release()

    def _own_write_alone(self, moved: Set[Path]) -> bool:
        """Whether nothing but the run's own last pin write moved, which left no work: it matched the pins against the
        same files and wrote pins.md. Without this every write would be done twice, the second time by a pass that
        reads and draws every pin again under the lock the next write waits for. The stamps are then brought up to the
        file, unless a pin points into a file not watched yet, whose stamp only a pass can take in time."""
        store = self.store()
        if moved != {store.files.pins_jsonl} or not self._running.acquire(blocking=False):
            return False
        try:
            with store.lock:
                stamp, sources = store.own_write.stamp, set(self.sources())
                if stamp is None or signature(store.files.pins_jsonl) != stamp or not sources <= self._observed.keys():
                    return False
                self._observed = {path: self._observed[path] for path in sources} | {store.files.pins_jsonl: stamp}
                return True
        except OSError:  # a pass meets the same error and says so
            return False
        finally:
            self._running.release()

    def _report(self, pruned: TrashPruned) -> None:
        """Log what a pass took out of the Trash: the entries deleted for good for their age - nothing else records that
        they are gone - and, on a line of their own, the stale copies of live pins; and the entries it will delete, with
        the day the clock says it is, so that a wrong clock is seen in time. Nothing when there were none."""
        if pruned.expired:
            text = "trash: purged %d pin(s) deleted more than %d days ago" % (pruned.expired, self.days)
            print(text, file=sys.stderr, flush=True)
        if pruned.held is not None:
            today, until = (time.strftime("%Y-%m-%d", time.localtime(t)) for t in (time.time(), pruned.held.until))
            print(
                "trash: %d pin(s) are past their %d days, as this machine's clock says it is %s; they are deleted for good "
                "after %s. If the clock is wrong, correct it before then and they are back."
                % (pruned.held.entries, self.days, today, until),
                file=sys.stderr,
                flush=True,
            )
        if pruned.shadows:
            print("trash: reconciled %d live shadow(s)" % pruned.shadows, file=sys.stderr, flush=True)

    @staticmethod
    def _baseline(
        path: Path, early: Mapping[Path, tuple[int, int, int] | None], late: Set[Path]
    ) -> tuple[int, int, int] | None:
        """The stamp a pass keeps for path: the one taken before before_lock when there is one; UNSTAMPED for a file
        before_lock first read in this pass (late), which no stamp taken before its read covers, so the next check
        runs a pass that stamps it in time - also when it was deleted meanwhile, which a missing stamp (None) would
        match; else its stamp now, under the pin lock."""
        if path in early:
            return early[path]
        if path in late:
            return UNSTAMPED
        return signature(path)

    def watch(self, stop: threading.Event, every: float = PERIODIC_INTERVAL) -> None:
        """Check cached source/registry stamps without requests; stop promptly while waiting.

        A changed signature retries at the next tick until a pass completes. Periodic upkeep also refreshes
        time-derived Markdown and Trash when the manuscript is unchanged. A pin write of this run alone needs no pass
        (_own_write_alone). Work due (due) runs a pass at the next tick
        too.
        """
        while not stop.wait(min(CHECK_INTERVAL, every)):
            moved = {path for path, stamp in self._observed.items() if signature(path) != stamp}
            if (
                not self._observed
                or time.monotonic() - self._completed >= every
                or (moved and not self._own_write_alone(moved))
                or self.due()
            ):
                self.run()
