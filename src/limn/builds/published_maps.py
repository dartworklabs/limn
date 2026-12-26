"""The element map that every build of a figure document publishes with its pages: the PDF that a map names, the map of a
build, and the maps a run keeps parsed (BuildMapCache).

A figure document's import (limn.builds.figure) publishes the map next to the PDF copy in every page directory. The pick
and the pin input read it back per build. Only the PDF a map names is placed here (figure_pdf: the import must know which
file to read). A script a map names is placed by whoever reads it, when it reads it."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from limn.builds.build_history_parse import valid_build_name
from limn.builds.document_store import BuildDoc, Doc
from limn.builds.figure_map import MAP_MAX_BYTES, FigureMap, MapRejected, parse_map
from limn.platform.files import PATH_MAX_CHARS, dot_named, in_state_folder, resolve_below

FIGMAP_NAME = "figmap.json"  # a figure document's element map, copied into every page directory next to its PDF


def _inside_folder(base: Path, start: Path, rel: str) -> Path | None:
    """rel - the PDF path a figure map names, POSIX separators - resolved from the folder start, when it lies strictly
    inside base (already resolved) and no part below base is dot-named, the manuscript tree's rule for dot names
    (limn.platform.files.dot_named). None for an empty, absolute or over-long path, one holding a backslash or a NUL,
    the folder base itself, or a path that cannot be resolved. Symlinks are resolved, so a link that leads out of base
    is outside, and the path is spelled as base's folders list it (limn.platform.files.resolve_below). The file need not exist; only metadata is read."""
    if not rel or len(rel) > PATH_MAX_CHARS or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    try:
        real = resolve_below(start / rel, base)
        below = real.relative_to(base)
    except (ValueError, OSError, RuntimeError):
        return None
    if not below.parts or any(map(dot_named, below.parts)):
        return None
    return real


def figure_pdf(doc: BuildDoc, figure_map: FigureMap) -> Path | None:
    """The PDF figure_map names (figure_pdf_named with its pdf): the one path the import may read, or None."""
    return figure_pdf_named(doc, figure_map.pdf)


def figure_pdf_named(doc: BuildDoc, name: str) -> Path | None:
    """The PDF a map names by name (FigureMap.pdf), resolved from the folder holding doc's map (doc.main) and kept only
    when it lies inside doc.src (_inside_folder) and not in the instance's state folder, as every file of the manuscript
    tree (limn.platform.files.in_state_folder), or None. The file need not exist."""
    try:
        base = doc.src.resolve()
        in_state = in_state_folder(base, doc.paths.state.resolve())
    except (OSError, RuntimeError):
        return None
    placed = _inside_folder(base, doc.main.parent, name)
    return None if placed is None or in_state(placed) else placed


def load_build_map(doc: BuildDoc, build: str) -> FigureMap | MapRejected | None:
    """The element map published with page directory `build` of figure document doc (<doc.dir>/<build>/figmap.json),
    parsed from the copy's bytes alone (limn.builds.figure_map.parse_map asks the filesystem nothing), so the same copy
    is the same map on every read. None when build is not a page directory name or that directory has no readable copy.
    Reads at most MAP_MAX_BYTES + 1 bytes; a larger copy is MapRejected too_large."""
    if not valid_build_name(build):
        return None
    try:
        with open(doc.dir / build / FIGMAP_NAME, "rb") as fh:
            raw = fh.read(MAP_MAX_BYTES + 1)
    except OSError:
        return None
    return parse_map(raw)


def build_figure_pdf(
    doc: Doc, build: str, lookup: Callable[[Doc, str], FigureMap | MapRejected | None] = load_build_map
) -> Path | None:
    """The source PDF named by the map published with page directory `build` of figure document doc (the map lookup
    gives, then figure_pdf), or None when that build has no loadable map or its pdf lies outside doc.src. lookup is
    how the map is read: the composition root hands in the run's BuildMapCache, so a request does not parse the copy
    again; without one the copy is parsed on this call (load_build_map)."""
    found = lookup(doc, build)
    return figure_pdf(doc, found) if isinstance(found, FigureMap) else None


MAP_CACHE_MAX = 16  # parsed maps kept per run: the current and previous builds of a few figure documents
# Map copy bytes kept parsed per run, summed over the entries. A parse holds a few times its copy's bytes, so the count
# cap alone would let sixteen maps near MAP_MAX_BYTES hold close to a gigabyte; this keeps four of the largest.
MAP_CACHE_MAX_BYTES = 4 * MAP_MAX_BYTES


@dataclass
class BuildMapCache:
    """The parsed maps of one run's figure builds, so a pick, GET /api/pins and every pins.md render do not parse the
    same map copy again. An entry is keyed by the document's state folder (Doc.dir, docs/<key>/), the build name and
    the copy's (mtime_ns, size): the import writes a build's copy once, so an entry stays right, and a copy written
    again misses. At most MAP_CACHE_MAX entries whose copies come to at most max_bytes (MAP_CACHE_MAX_BYTES unless the
    caller gives another budget), the oldest dropped first (the newest always stays). What an entry holds is a function of the copy's bytes alone (the parse reads no
    other file), so an entry can never be stale against the filesystem and a warm cache answers what a cold one does.
    Whoever reads a file a map names decides then whether it may be read.

    Request threads share it: every read and write of the entries is under the lock. The entries are frozen
    dataclasses that nothing changes once parsed (FigureMap, MapRejected), so a map handed out stays usable while
    another thread evicts it. The parse runs outside the lock, so two threads that miss the same copy at once may
    both parse it; each gets an equal map and the later one is kept. A copy rewritten between the stat and the read
    is parsed under its older key, which the next read misses. The composition root makes one per run
    (server.Runtime.figure_maps)."""

    max_bytes: int = MAP_CACHE_MAX_BYTES
    _entries: dict[tuple[str, str, int, int], FigureMap | MapRejected] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def get(self, doc: BuildDoc, build: str) -> FigureMap | MapRejected | None:
        """The map of build `build` of figure document doc as load_build_map reads it - from the cache while the copy
        is unchanged. The verdict (a FigureMap or a MapRejected) depends on the copy's bytes only, never on the
        filesystem around it, so a cached one equals a fresh parse. None, without reading, when build is not a page
        directory name or the build has no map copy."""
        if not valid_build_name(build):
            return None
        try:
            st = (doc.dir / build / FIGMAP_NAME).stat()
        except OSError:
            return None
        key = (str(doc.dir), build, st.st_mtime_ns, st.st_size)
        with self._lock:
            hit = self._entries.get(key)
        if hit is not None:
            return hit
        got = load_build_map(doc, build)
        if got is None:
            return None
        with self._lock:
            self._entries[key] = got
            while len(self._entries) > 1 and (
                len(self._entries) > MAP_CACHE_MAX or sum(k[3] for k in self._entries) > self.max_bytes
            ):
                del self._entries[next(iter(self._entries))]
        return got

    def held(self) -> int:
        """How many parsed maps the cache holds now: at most MAP_CACHE_MAX, fewer when their copies pass max_bytes."""
        with self._lock:
            return len(self._entries)
