"""Where the line ranges of the pins print, as a run remembers them (RangeBoxCache), and the ranges that a list of pins did not
wait for (MarkBacklog)."""

import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeAlias

from limn.builds.contracts import MarkPieces

# One answered question: the document's state folder (Doc.dir, docs/<key>/), the build's name, the manuscript file's
# path on this machine, the dpi its page sizes are read at, and the lo and hi of the range in the lines that build
# read (contracts.BuiltRange, not the range in the file as it is today).
MarkKey: TypeAlias = tuple[str, str, str, int, int, int]

# Mark answers kept per run. The viewer's pin list asks for every live pin of every document at once, the closed ones
# included (GET /api/pins?all=1), and asks again after every change, so the cache is worth having only if a whole
# instance's pins fit at once: with one more range than fits, asking them all in turn drops each answer before it is
# asked for again, and every read of the list computes every mark. The number is several times the live pins of the
# largest instance foreseen (thousands). A miss is what it is sized against, not a hit: it reads that build's source
# record - up to RECORD_MAX_BYTES, 33 MB of JSON (limn.builds.built_source) - and runs one `synctex view` process per
# line of text, each of which reads the SyncTeX file of the whole build, or of a few of its pages where the build has
# pieces that answer the line (limn.platform.synctex_pieces).
MARK_CACHE_MAX = 16384


@dataclass
class RangeBoxCache:
    """Where the line ranges of one run's pins print, so a listing does not run the forward SyncTeX pass again for a
    range it has already answered.

    An entry is keyed by MarkKey - the document, the build, the file, the dpi and the range **in the lines that build
    read** - and holds only that range's pieces. Everything the answer is computed from is named by that key. The
    build's PDF, its SyncTeX file, its page images and the lines it read are written into a page folder once and
    published with it, and the dpi is what those images are turned into points at; the one thing left is which of
    those lines the range is, and that is in the key. The file as it is today is not an input, though the answer is
    asked for by today's numbers: a range is answered only when every one of its lines pairs with an equal line of
    the build's, next to one another (contracts.BuiltRange), so the text the mark is measured from is the build's
    text either way. So an entry can never be stale against the filesystem and a warm cache answers what a cold one
    does.

    Keying it by the file's version instead - its (mtime_ns, size), which is what this cache held first - made the
    most ordinary event in this product a miss for every pin of the file. An agent editing the manuscript is what
    Limn is for, and one write changes the version, so every line pin of that file re-ran one process per line of
    text (13 ms each, measured on a 35-page document) although most of their ranges had not moved at all. Keyed by
    the build's lines, a pin whose range the edit did not touch hits.

    At most MARK_CACHE_MAX entries, the oldest dropped first (the newest always stays). The memory that holds: the
    ranges of one file in one listing share the key's strings, so an entry is its own tuple, two integers and at most
    the piece limit of a mark (eight) times five numbers - about 0.6 KB for the usual one piece, 2.5 KB for eight -
    and a full cache is about 10 MB, 40 MB at worst. In a deck of slides the limit counts for each overlay, 64 at most. A parsed map has no such bound and needs a byte budget of its own
    (BuildMapCache.max_bytes); this one is bounded by its count.

    A rebuild publishes a new page folder and so misses, which is right: the pages are redrawn and the coordinates
    are new. An edit misses only the ranges it moved, which is also right: those ranges either stand on other lines
    of the build now or stand on none.

    Request threads share it: every read and write of the entries is under the lock, and the tuples it holds are
    immutable, so an answer handed out stays usable while another thread evicts it. The computation runs outside the
    lock, and once at a time for a key: a thread that misses a key another one is computing waits for that answer. After
    a build every open viewer asks for the whole list at the same moment, and without the wait each of them would run
    every process of the list. The composition root makes one per run (builds.assemble_builds).
    """

    _entries: dict[MarkKey, MarkPieces] = field(default_factory=dict)
    _running: dict[MarkKey, threading.Event] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def answer(self, key: MarkKey, compute: Callable[[], MarkPieces]) -> MarkPieces:
        """The pieces of the range key names, from the cache or from compute(). A mark of no pieces is an answer like
        any other and is kept: finding out that a range prints nowhere costs the same read and the same processes.

        While another thread computes this key the call waits for it, and computes the key itself only when that one
        raised or its answer has been evicted already. What compute raises reaches its own caller alone. compute must
        not ask this cache for the same key."""
        while True:
            with self._lock:
                hit = self._entries.get(key)
                if hit is not None:
                    return hit
                other = self._running.get(key)
                if other is None:
                    done = self._running[key] = threading.Event()
                    break
            other.wait()
        try:
            got = compute()
            with self._lock:
                self._entries[key] = got
                while len(self._entries) > MARK_CACHE_MAX:
                    del self._entries[next(iter(self._entries))]
            return got
        finally:
            with self._lock:
                del self._running[key]
            done.set()

    def known(self, key: MarkKey) -> MarkPieces | None:
        """The pieces kept for key, () for a range that prints nowhere, or None when it was not measured yet. Never
        waits for a computation."""
        with self._lock:
            return self._entries.get(key)

    def held(self) -> int:
        """How many answers the cache holds now: at most MARK_CACHE_MAX."""
        with self._lock:
            return len(self._entries)


# Ranges measured at the same time beside the requests. Each runs up to four processes for its lines, and the whole
# server never runs more than eight (limn.pins.location.source.SYNCTEX_PROCESSES), so a drag still finds a free place.
BACKLOG_WORKERS = 3


@dataclass
class MarkBacklog:
    """The marks a list of pins did not wait for: measured beside the requests, and announced when they are all there.

    Where the lines of one pin print costs a `synctex view` process per line, and after a build or a start the run
    knows none of them. In a book with a thousand pins that is more than any browser waits for one answer. So a list
    gives the measuring a deadline: what is not known by then is left out of that answer and measured here, and when
    nothing is left to measure the round counts up. The count is part of the token the viewers poll
    (limn.pins.application.change_token), so each of them reads the list once more and finds every mark in the cache.

    Request threads share it. What waits is under the lock; the measuring runs outside it, on at most BACKLOG_WORKERS
    daemon threads that end when nothing waits. A document's ranges on a build that is no longer the one asked about
    are dropped: nobody will ask for them again."""

    cache: Callable[[], RangeBoxCache]
    _waiting: dict[MarkKey, Callable[[], MarkPieces]] = field(default_factory=dict)
    _builds: dict[str, str] = field(default_factory=dict)
    _workers: int = 0
    _news: bool = False
    _rounds: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def answer(self, key: MarkKey, compute: Callable[[], MarkPieces], by: float | None) -> MarkPieces:
        """The pieces of the range key names, or none when they are not known and there is no time to measure them.

        by is the time.monotonic() after which nothing more is measured for this answer; None measures whatever it
        takes, as an answer about one range does. A range left out here is measured by the backlog. While the backlog
        is at work a list measures nothing itself: it would only take the processes from the ones ahead of it."""
        if by is None:
            return self.cache().answer(key, compute)
        known = self.cache().known(key)
        if known is not None:
            return known
        if not self._workers and time.monotonic() < by:
            return self.cache().answer(key, compute)
        self._leave(key, compute)
        return ()

    def rounds(self) -> int:
        """How many times the backlog ran empty after it had measured something: 0 while every list was answered
        whole, and one more each time the marks a list went without are all known."""
        with self._lock:
            return self._rounds

    def _leave(self, key: MarkKey, compute: Callable[[], MarkPieces]) -> None:
        """Put one range at the end of what waits, unless it waits already, and see that there are threads for it."""
        folder, build = key[0], key[1]
        with self._lock:
            if self._builds.get(folder) != build:
                self._builds[folder] = build
                old = [other for other in self._waiting if other[0] == folder and other[1] != build]
                for other in old:
                    del self._waiting[other]
                self._news = self._news or bool(old)
            self._waiting.setdefault(key, compute)
            if self._workers >= min(BACKLOG_WORKERS, len(self._waiting)):
                return
            self._workers += 1
        threading.Thread(target=self._work, name="limn-marks", daemon=True).start()

    def _work(self) -> None:
        """Measure what waits, the first asked first, until nothing does. A range whose measuring raises is reported
        and left unknown, and does not count as news: were it, every reader would ask for it again at once, for ever."""
        while True:
            with self._lock:
                key = next(iter(self._waiting), None)
                if key is None:
                    self._workers -= 1
                    if not self._workers and self._news:
                        self._news = False
                        self._rounds += 1
                    return
                compute = self._waiting.pop(key)
            try:
                self.cache().answer(key, compute)
            except Exception as error:
                print("warning: a pin's place on the page could not be measured: %s" % error, file=sys.stderr)
            else:
                with self._lock:
                    self._news = True
