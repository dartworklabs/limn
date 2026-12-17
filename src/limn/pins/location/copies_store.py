"""The lines each manuscript file had when its pins were last re-synced, kept in memory for one run (ADR-0063 D1).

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

    A version over version_chars is not kept, and the kept versions together stay within total_chars: past it the
    path used least recently goes first, all its versions with it. A key already held is never replaced - two
    writes within one clock tick share an mtime, and the version read first is the one the pins were synced
    against (a re-sync skips a pin whose synced_at is not older than the file). The run owns one
    (limn.runtime.resources.RuntimeResources.pin_copies); request threads share it under its lock."""

    def __init__(
        self, *, versions: int = VERSIONS, version_chars: int = VERSION_CHARS, total_chars: int = TOTAL_CHARS
    ) -> None:
        """Empty, keeping at most `versions` versions a path, each of at most version_chars, total_chars in all."""
        self._versions = versions
        self._version_chars = version_chars
        self._total_chars = total_chars
        self._paths: OrderedDict[str, OrderedDict[float, tuple[str, ...]]] = OrderedDict()
        self._sizes: dict[tuple[str, float], int] = {}
        self._total = 0
        self._lock = threading.Lock()

    def get(self, path: str, mtime: float | None) -> Sequence[str] | None:
        """The lines path had at mtime, or None when that version is not kept (or mtime is None)."""
        if mtime is None:
            return None
        with self._lock:
            kept = self._paths.get(path)
            if kept is None or mtime not in kept:
                return None
            self._paths.move_to_end(path)
            return kept[mtime]

    def put(self, path: str, mtime: float, lines: Sequence[str]) -> None:
        """Keep lines as path's version at mtime, unless that key is held or the version is over the cap. The
        oldest version of path goes past `versions`, then the least recently used paths past the total."""
        size = _chars(lines)
        if size > self._version_chars:
            return
        with self._lock:
            kept = self._paths.setdefault(path, OrderedDict())
            self._paths.move_to_end(path)
            if mtime in kept:
                return
            kept[mtime] = tuple(lines)
            self._sizes[(path, mtime)] = size
            self._total += size
            while len(kept) > self._versions:
                old, _ = kept.popitem(last=False)
                self._total -= self._sizes.pop((path, old))
            while self._total > self._total_chars and len(self._paths) > 1:
                first, versions = self._paths.popitem(last=False)
                for old in versions:
                    self._total -= self._sizes.pop((first, old))
