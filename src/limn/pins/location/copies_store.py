"""Earlier versions of each manuscript file's lines, kept in memory for one run (ADR-0064 D1). A run owns two.

The re-sync (limn.pins.location.lookup.sync_all) and a save of a pin put the version of a file they read; the re-sync gets
the version a pin was synced against by the pin's synced_at, to follow the pin's lines by a line diff.

The other holds the versions whose line numbers an answer gave out (POST /api/pick, GET /api/snippet, GET /api/source):
a save that says which version its numbers were counted in (src_mtime) gets that version's lines, to follow the
numbers to the file as it is when the pin is saved (limn.pins.editing.service).

Nothing is written to disk: a restarted server starts without copies, takes the versions its pins were synced against
from git where a commit tells them (limn.pins.location.synced_service), finds the other pins by their anchors once, and
refuses a save counted in a version it never answered.
"""

import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import ClassVar, final

VERSIONS = 2
VERSION_CHARS = 4 * 2**20
TOTAL_CHARS = 32 * 2**20


def _chars(lines: Sequence[str]) -> int:
    """The size a copy of lines is counted at: its characters, one more per line for the line break."""
    return sum(len(line) + 1 for line in lines)


@final
class SyncedCopies:
    """Per file path, the last `versions` versions that were put, each under the file's mtime then.

    A version over version_chars is not kept. The kept versions together, each counted with its path, stay within
    total_chars: past it the path used least recently goes first, all its versions with it, and a path left alone
    gives up its older versions. A key read again with other lines is given up for good: two writes within one clock
    tick share an mtime, and which of the two the pins at that mtime were synced against - or a selection's numbers
    were counted in - is not known (the batch that read the first may have been dropped). The run owns one for the
    re-sync and one for answered line numbers (limn.runtime.resources.RuntimeResources.pin_copies, counted_copies);
    request threads share each under its lock."""

    # The versions a path kept for answered line numbers holds. A person can keep a selection open over several edits
    # of its file, and every pick or snippet another reader makes in between adds the version of its moment.
    COUNTED_VERSIONS: ClassVar[int] = 16

    def __init__(
        self, *, versions: int = VERSIONS, version_chars: int = VERSION_CHARS, total_chars: int = TOTAL_CHARS
    ) -> None:
        """Empty, keeping at most `versions` versions a path, each of at most version_chars, total_chars in all."""
        self._versions = versions
        self._version_chars = version_chars
        self._total_chars = total_chars
        self._paths: OrderedDict[str, OrderedDict[float, tuple[str, ...] | None]] = OrderedDict()  # None: given up
        self._sizes: dict[tuple[str, float], int] = {}
        self._total = 0
        self._lock = threading.Lock()

    def get(self, path: str, mtime: float | None) -> Sequence[str] | None:
        """The lines path had at mtime, or None when that version is not kept or was given up (or mtime is None)."""
        if mtime is None:
            return None
        with self._lock:
            kept = self._paths.get(path)
            if kept is None or mtime not in kept:
                return None
            self._paths.move_to_end(path)
            return kept[mtime]

    def given_up(self, path: str, mtime: float) -> bool:
        """Whether path was read at mtime with two different texts, so that the mtime names neither (put). False for a
        version that is kept, was never put, or has been dropped since."""
        with self._lock:
            kept = self._paths.get(path)
            return kept is not None and mtime in kept and kept[mtime] is None

    def put(self, path: str, mtime: float, lines: Sequence[str]) -> None:
        """Keep lines as path's version at mtime, unless the version is over the cap or past the total by itself.
        The same key with the same lines stays; with other lines, over the cap or not, it is given up. The oldest
        version of path goes past `versions`, then the least recently used paths past the total, then path's older
        versions."""
        chars = _chars(lines)
        size = len(path) + chars
        with self._lock:
            held_by = self._paths.get(path)
            if held_by is not None and mtime in held_by:
                held = held_by[mtime]
                if held is not None and held != tuple(lines):
                    held_by[mtime] = None
                    self._drop(path, mtime)
                    self._sizes[(path, mtime)] = len(path)
                    self._total += len(path)
                self._paths.move_to_end(path)
                return
            if chars > self._version_chars or size > self._total_chars:
                return
            kept = self._paths.setdefault(path, OrderedDict())
            self._paths.move_to_end(path)
            kept[mtime] = tuple(lines)
            self._sizes[(path, mtime)] = size
            self._total += size
            while len(kept) > self._versions:
                old, _ = kept.popitem(last=False)
                self._drop(path, old)
            while self._total > self._total_chars and len(self._paths) > 1:
                first, versions = self._paths.popitem(last=False)
                for old in versions:
                    self._drop(first, old)
            while self._total > self._total_chars and len(kept) > 1:
                old, _ = kept.popitem(last=False)
                self._drop(path, old)

    def _drop(self, path: str, mtime: float) -> None:
        """Stop counting the version path had at mtime (the caller holds the lock and has taken it out)."""
        self._total -= self._sizes.pop((path, mtime))
