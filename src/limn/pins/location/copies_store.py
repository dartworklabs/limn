"""The lines each manuscript file had when its pins were last re-synced, kept in memory for one run (ADR-0064 D1).

The re-sync (limn.pins.location.lookup.sync_all) puts the version of a file it read and, at the next edit, gets
the version a pin was synced against by the pin's synced_at, to follow the pin's lines by a line diff. Nothing is
written to disk: a restarted server starts without copies and finds its pins by their anchors once.
"""

import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import final

VERSIONS = 2
VERSION_CHARS = 4 * 2**20
TOTAL_CHARS = 32 * 2**20


def _chars(lines: Sequence[str]) -> int:
    """The size a copy of lines is counted at: its characters, one more per line for the line break."""
    return sum(len(line) + 1 for line in lines)


@final
class SyncedCopies:
    """Per file path, the last `versions` versions the re-sync read, each under the file's mtime then.

    A version over version_chars is not kept. The kept versions together, each counted with its path, stay within
    total_chars: past it the path used least recently goes first, all its versions with it, and a path left alone
    gives up its older versions. A key read again with other lines is given up for good: two writes within one clock
    tick share an mtime, and which of the two the pins at that mtime were synced against is not known (the batch that
    read the first may have been dropped). The run owns one (limn.runtime.resources.RuntimeResources.pin_copies);
    request threads share it under its lock."""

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
