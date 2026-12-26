"""Shared build facts: outcomes, artifact paths, history and source fingerprints.

The builds feature owns requests and execution. Other features also read the build
artifacts and source fingerprints here to locate pins and report document state.
Each function takes its document and settings explicitly (coding rule R5).
See docs/handbook/build-sync.md for the build lifecycle.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Protocol, TypeAlias, TypeGuard, TypeVar

from limn.builds import source_parse, typst_parse
from limn.builds.completion import render_progress
from limn.builds.contracts import MarkPieces
from limn.builds.figure_map import MAP_MAX_BYTES, FigureMap, MapRejected, parse_map
from limn.builds.png import INCH_M
from limn.builds.values import (
    BUILD_STATES as BUILD_STATES,
    AbortKind as AbortKind,
    BuildAborted as BuildAborted,
    BuildBusy as BuildBusy,
    BuildFailed as BuildFailed,
    BuildFailureKind as BuildFailureKind,
    BuildOk as BuildOk,
    BuildOkWithErrors as BuildOkWithErrors,
    BuildSkipped as BuildSkipped,
    BuildStarted as BuildStarted,
    BuildState as BuildState,
    BuildUnchanged as BuildUnchanged,
    CopyFailed as CopyFailed,
    Describe as Describe,
    FailedBuild as FailedBuild,
    FinishedBuild as FinishedBuild,
    FinishedState as FinishedState,
    Json as Json,
    LatexError as LatexError,
    OutputFailureKind as OutputFailureKind,
    PagesDrawn as PagesDrawn,
    PagesNotRendered as PagesNotRendered,
    RenderFailureKind as RenderFailureKind,
    ViewOnlyNoRebuild as ViewOnlyNoRebuild,
)
from limn.platform.effects import require_writer
from limn.platform.files import (
    PATH_MAX_CHARS,
    atomic_write,
    dot_named,
    in_state_folder,
    opened_below,
    read_below,
    resolve_below,
    state_in_source,
)
from limn.platform.lock_files import is_lock_file
from limn.platform.values import is_finite_num, is_int, is_num
from limn.runtime.documents import NO_APART, ApartPaths, FreshnessMemo, GivenVerdict, InputSetCache, MemoClock, RunPaths

PAGES_DIR_RE = re.compile(r"pages(-\d{14}(-\d+)?)?")
# Directories excluded from the build copy (rsync). The manuscript fingerprint and src_mtime use the same
# list - a latexdiff artifact changing must not turn on "manuscript modified" / location re-estimation
# when it isn't part of the build (observed: 17 PDFs under diff/).
BUILD_EXCLUDE_DIRS = ("diff", "diff_temporary")
BUILDS_KEEP = 200  # number of successful builds kept in builds.json (roughly 200 bytes each)

SRC_TEX_EXTS = (".tex", ".bib", ".sty", ".cls", ".bst")
SRC_FIG_EXTS = (".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg")
TYPST_DATA_EXTS = (".json", ".xml", ".yaml", ".yml", ".toml", ".csv", ".txt", ".cbor")
TYPST_STYLE_EXTS = (".csl", ".wasm", ".tmtheme", ".sublime-syntax")  # what cite, plugin and raw load
TYPST_EXTS = (".typ", ".bib", ".webp", ".gif") + SRC_FIG_EXTS + TYPST_DATA_EXTS + TYPST_STYLE_EXTS
FONT_EXTS = (".ttf", ".otf", ".ttc")  # the fonts a HWP or Word document brings in fonts/
SRC_MTIME_EXTS = SRC_TEX_EXTS + SRC_FIG_EXTS
# Build artifact directories (in case the state directory is placed inside the manuscript) + directories the build rsync excludes.
BUILD_OUTDIRS = ("build", "out") + BUILD_EXCLUDE_DIRS
RECORDER_MAX_BYTES = 8 * 1024 * 1024  # a latexmk recorder file (.fls) larger than this is not read

FIGMAP_NAME = "figmap.json"  # a figure document's element map, copied into every page directory next to its PDF


class BuildStateHolder(Protocol):
    """A document's build state as a reader outside the build sees it (the remote-main watch, limn.sync.run)."""

    @property
    def bstate(self) -> dict[str, Any]:
        """The build state GET /api/build reports (see state_snapshot); its "state" is a BuildState."""

    @property
    def bstate_lock(self) -> threading.Lock:
        """Guards bstate."""


class BuildDoc(BuildStateHolder, Protocol):
    """What the build needs from a document. server.Doc provides it; this module never imports the server.

    The paths say where the manuscript is and where this document's artifacts go; the rest are the document's
    own build resources - one build at a time (lock), the progress/error state the viewer polls (bstate and
    its lock, from BuildStateHolder), the builds.json read-modify-write lock (builds_lock), the holds.json one
    (holds_lock) and the 2-second src_mtime memo (mcache, a [key, value, measured-at] list) and its lock."""

    @property
    def src(self) -> Path:
        """Build root - the scope copied into the build copy. For view-only, the folder holding the PDF."""

    @property
    def main(self) -> Path:
        """The main .tex for LaTeX, or the PDF file for view-only."""

    @property
    def registered_main(self) -> Path:
        """main as startup resolved it: a link that comes in its place later leads to another file."""
        ...

    @property
    def registered_manuscript(self) -> Path:
        """The manuscript root as startup resolved it, the folder registered_main is below."""
        ...

    @property
    def paths(self) -> RunPaths:
        """The instance's run paths, its state folder among them."""
        ...

    @property
    def dir(self) -> Path:
        """Per-document state folder - page images, build history, built_at, etc."""

    @property
    def build(self) -> Path:
        """The build copy of the manuscript."""

    @property
    def out(self) -> Path:
        """The folder where latexmk runs and the PDF comes out."""

    @property
    def main_rel(self) -> Path:
        """The main file relative to src."""

    @property
    def pdf_name(self) -> str:
        """Name of the PDF copy inside the page directory."""

    @property
    def withheld_pages(self) -> tuple[str, Path] | None:
        """A previous registration's folder name and the empty page path to show in its place, if any."""

    @property
    def uses_typst(self) -> bool:
        """Whether the Typst compiler builds it."""
        ...

    @property
    def numbers_paragraphs(self) -> bool:
        """Whether it is a HWP or Word document, made from one file."""
        ...

    @property
    def has_line_map(self) -> bool:
        """Whether its builds record their inputs and a line map (limn.builds.typst_parse)."""
        ...

    @property
    def builds_from_source(self) -> bool:
        """latexmk builds it from the tree under src; False: its pages come from a file Limn only reads, not built
        from source (limn.runtime.documents.Doc.builds_from_source)."""

    @property
    def apart(self) -> ApartPaths:
        """What its source list leaves out because another document owns it - figure folders and view-only PDFs inside
        src (limn.runtime.documents.apart_paths); empty for a document that has none of them inside."""

    @property
    def input_sets(self) -> InputSetCache:
        """The memo of the recorder files parsed for this document (limn.runtime.documents.Doc.input_sets)."""

    @property
    def freshness(self) -> FreshnessMemo:
        """The memo of whether its PDF is outdated (limn.runtime.documents.Doc.freshness)."""
        ...

    @property
    def watches_files(self) -> bool:
        """The watch re-renders its pages when its file changes (limn.runtime.documents.Doc.watches_files)."""

    @property
    def renders_in_browser(self) -> bool:
        """The viewer draws it from its source: it has no PDF and no page images, so startup builds nothing for it
        (limn.runtime.documents.Doc.renders_in_browser)."""

    @property
    def lock(self) -> threading.Lock:
        """Held for the whole of one build of this document."""

    @property
    def builds_lock(self) -> threading.Lock:
        """Guards the read-modify-write of builds.json."""

    @property
    def holds_lock(self) -> threading.Lock:
        """Guards the read-modify-write of holds.json and the page-directory retention decided under it
        (limn.builds.holds)."""
        ...

    @property
    def mcache(self) -> list[Any]:
        """The src_mtime memo: [key, value, measured-at]."""

    @property
    def mcache_lock(self) -> threading.Lock:
        """Guards this document's src_mtime memo without serializing other documents."""

    mcache_epoch: int
    """How many times the src_mtime memo was expired (expire_src_mtime); changed only under mcache_lock."""

    mcache_clock: MemoClock
    """The clocks the memo is read against: wall() dates a measurement, steady() the asking and the watching."""

    mcache_asked: float
    """When a document summary last asked for the manuscript mtime (shown_src_mtime), on the steady clock; minus infinity
    until one has. Read and written only under mcache_lock."""

    mcache_watched: float
    """When the manuscript watch last finished a measurement that the memo kept (watch_src_mtime), on the steady clock;
    minus infinity when it has none - never measured, let go, or a page swap since. Only under mcache_lock."""

    mcache_measuring: threading.Lock
    """Held by the one measurement of this document's manuscript mtime that is walking its tree (src_mtime)."""


Doc = TypeVar("Doc", bound=BuildDoc)  # one document type through a call that hands the document back to its caller


@dataclass(frozen=True)
class BuildConfig:
    """The instance settings a LaTeX build reads. The composition root (server.py) makes one from its run arguments.

    state is the instance state folder: a state folder placed inside the manuscript is skipped when the build
    copies or scans the manuscript. dpi is the page-image resolution, timeout the latexmk limit in seconds."""

    state: Path
    dpi: int
    timeout: int
    remember_geometry: Callable[[Path, bytes], None] | None = None


class ManuscriptCopyError(Exception):
    """The build copy of the manuscript is incomplete or stale; the message says why (exit code, last error line)."""


# ---------------------------------------------------------------- Page-image version directories


def valid_build_name(v: object) -> TypeGuard[str]:
    """Is v the name of a page directory (pages, pages-<14 digits>, pages-<14 digits>-<n>)? The only names a client may send back."""
    return isinstance(v, str) and PAGES_DIR_RE.fullmatch(v) is not None


def cur_pages(D: BuildDoc) -> Path:
    """The page directory to show, empty until a publication withheld at startup has been replaced.

    Nothing on disk is changed. A new pointer makes the new pages current in the same atomic swap as usual."""
    pages = published_pages(D)
    if D.withheld_pages is not None and pages.name == D.withheld_pages[0]:
        return D.withheld_pages[1]
    return pages


def published_pages(D: BuildDoc) -> Path:
    """The last folder published under this key, including a previous registration for retention purposes.

    If the pointer is absent or unusable, use the legacy layout (<state>/pages/)."""
    base = D.dir
    try:
        name = (base / "pages.cur").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        name = ""
    if name and PAGES_DIR_RE.fullmatch(name) and (base / name).is_dir():
        return base / name
    return base / "pages"


def pages_dir_for(D: BuildDoc, name: object) -> Path:
    """The page directory of the build the browser is currently looking at. Falls back to the current one if the name is wrong or already deleted.

    A drag made in the gap between a rebuild finishing and the viewer switching to the new view (a polling
    gap) uses coordinates from the old layout - mapping those onto the new PDF would point at a different
    line. Because the previous build directory is kept one generation back (commit_pages keeps current + previous),
    it can usually still be traced back using the same PDF the screen was showing."""
    base = D.dir
    if valid_build_name(name) and (base / name).is_dir():
        return base / name
    return cur_pages(D)


def _build_order(name: str) -> tuple[str, int]:
    """Where page directory `name` falls in time: its 14-digit stamp, then its -<n> suffix as a number (0 without one),
    so pages-<t>-10 comes after pages-<t>-9. The legacy name pages comes before every stamped one."""
    stamp, _, n = name.removeprefix("pages").removeprefix("-").partition("-")
    return stamp, int(n) if n else 0


def previous_build(names: Iterable[str], current: str) -> str | None:
    """The page directory shown just before `current`: of names (a document folder's entries), the latest page
    directory name (valid_build_name) older than current, or None when there is none. Pure.

    commit_pages keeps current and the one it replaced, so this is that replaced build. A directory newer than current
    - an import that has published its folder and not yet moved pages.cur - is never the previous build. Names are
    ordered by _build_order, the order _new_build_name gives them."""
    if not valid_build_name(current):
        return None
    now = _build_order(current)
    older = [n for n in names if valid_build_name(n) and _build_order(n) < now]
    return max(older, key=_build_order) if older else None


def previous_pages(D: BuildDoc) -> Path | None:
    """The page directory of the build D showed before the one on screen, or None when it is not kept or there was none:
    the last build the history lists before that one, and by the names (previous_build) when it lists none of those kept.
    The names follow the local clock, which may go back between two builds. A slimmed held directory (is_slimmed) is
    never the previous build: it kept only its reverse-mapping material, not its page images. Lists D.dir and checks
    each candidate for the marker."""
    try:
        names = [
            entry.name
            for entry in os.scandir(D.dir)
            if entry.is_dir(follow_symlinks=False) and not is_slimmed(Path(entry.path))
        ]
    except OSError:
        return None
    current = cur_pages(D).name
    recorded = source_parse.build_names(load_builds(D))
    before = recorded[: recorded.index(current)] if current in recorded else []
    name = next((n for n in reversed(before) if n in names), None) or previous_build(names, current)
    return None if name is None else D.dir / name


# A held page directory that is neither current nor previous is slimmed instead of deleted (engine.commit_pages,
# limn.builds.holds): its page images go, its PDF, SyncTeX, recorder files, source record (limn.builds.built_source)
# and figure map stay, so POST /api/pick and POST /api/pin still resolve against it. SLIM_NAME records the pixel size of every page image it had, written
# before the images are removed; its presence marks the directory as slimmed.
SLIM_NAME = "slim.json"


def is_slimmed(pdir: Path) -> bool:
    """Is pdir a slimmed held page directory (it holds SLIM_NAME)?"""
    return (pdir / SLIM_NAME).is_file()


def slim_pages(pdir: Path) -> None:
    """Slim page directory pdir: record each page image's pixel size in SLIM_NAME, then delete page-*.png. Everything
    else in the directory stays. The record is written once, while every image is there: a slimming cut short left some
    images, and only removing them is left to do. An image that cannot be measured is left out of the record, as
    page_list leaves it out."""
    images = sorted(pdir.glob("page-*.png"))
    if not is_slimmed(pdir):
        sizes: list[Json] = []
        for p in images:
            try:
                w, h = png_size(p)
            except (OSError, struct.error):
                continue
            sizes.append({"name": p.name, "w": w, "h": h})
        atomic_write(pdir / SLIM_NAME, json.dumps({"pages": sizes}))
    for p in images:
        with contextlib.suppress(OSError):
            p.unlink()


def page_sizes(pdir: Path, dpi: int) -> list[dict[str, Any]]:
    """The pages of pdir as page_list gives them ({name, pt_w, pt_h}); for a slimmed directory, whatever images it still
    has, the sizes SLIM_NAME recorded, converted at dpi the way page_list converts an image. Used where a request
    resolves against a named build (pick, a pin's page check), never for what the screen shows."""
    if not is_slimmed(pdir):
        return page_list(pdir, dpi)
    try:
        rec = json.loads((pdir / SLIM_NAME).read_text(encoding="utf-8"))
        rows = rec["pages"] if isinstance(rec, dict) and isinstance(rec.get("pages"), list) else []
    except (OSError, ValueError, RecursionError):
        return []
    out = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("name"), str) and is_int(row.get("w")) and is_int(row.get("h")):
            out.append({"name": row["name"], "pt_w": row["w"] * 72.0 / dpi, "pt_h": row["h"] * 72.0 / dpi})
    return out


def build_pdf(D: BuildDoc, name: object) -> Path | None:
    """The PDF GET /pdf?build=<name> serves - only the copy that matches that build's page images (pages-<build>/<main>.pdf).

    Unlike cur_pdf, this never falls back to build/. The one in build/ can be overwritten in place by a
    rebuild and drift out of sync with the on-screen page images - measuring coordinates against it would
    point at a different spot than the PNG. Returns None if there is none."""
    if name in (None, ""):
        pdir = cur_pages(D)
    elif valid_build_name(name) and (D.dir / name).is_dir():
        pdir = D.dir / name
    else:
        return None
    f = pdir / D.pdf_name
    return f if f.is_file() else None


# ---------------------------------------------------------------- Figure documents: the PDF and the per-build map
#
# A figure document's import (limn.builds.figure) publishes the map next to the PDF copy in every page
# directory. The pick and the pin input read it back per build; these readers live here, with the other shared build
# artifacts, so no feature imports another. Only the PDF a map names is placed here (figure_pdf: the import must know
# which file to read). A script a map names is placed by whoever reads it, when it reads it.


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


# The sidecar a build of a book split with \\include publishes in its page folder: the lines of its table of contents,
# which LaTeX leaves in the chapters' .aux files (limn.builds.warm.contents).
CONTENTS_NAME = "contents.txt"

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
    and a full cache is about 10 MB, 40 MB at worst. A parsed map has no such bound and needs a byte budget of its own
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


def _png_head(path: Path) -> tuple[int, int, int | None]:
    """(width, height) in pixels from a PNG's IHDR chunk (bytes 16-24) and the dpi it was drawn at, from the pHYs chunk
    right behind it (limn.builds.png.png_from_ppm truncates it to pixels per metre), None without one there. Raises
    OSError when the file cannot be read and struct.error when it is shorter than a PNG header."""
    with path.open("rb") as fh:
        head = fh.read(50)
    w, h = struct.unpack(">II", head[16:24])
    if head[37:41] != b"pHYs" or head[49:] != b"\x01":  # 1: the unit is the metre
        return w, h, None
    return w, h, round(int.from_bytes(head[41:45], "big") * INCH_M) or None


def png_size(path: Path) -> tuple[int, int]:
    """(width, height) in pixels of a PNG. Raises as _png_head does."""
    return _png_head(path)[:2]


@dataclass(frozen=True)
class FolderPages:
    """What one look at a page folder found: `count`, how many page-*.png names it holds, and `sized`, the
    (name, width, height in pixels) of every one whose size could be read, in name order. An image that cannot be
    read is counted and not sized, so count can exceed len(sized). `dpi` is what the images say they were drawn at - one
    render draws all of them - or None when they do not. Nothing here can be changed after it is made."""

    count: int
    sized: tuple[tuple[str, int, int], ...]
    dpi: int | None = None

    def rows(self, dpi: int) -> list[dict[str, str | float]]:
        """The sized pages as {name, pt_w, pt_h}, in points at the dpi the images were rendered at: their own, which an
        earlier run with another --dpi may have chosen, and the dpi given (the run's) when they name none. A new list
        of new dicts at every call: a caller may write into what it is given (BuildQueries.page_facts does)."""
        sizes = self.points(dpi)
        return [{"name": page[0], "pt_w": w, "pt_h": h} for page, (w, h) in zip(self.sized, sizes, strict=True)]

    def points(self, dpi: int) -> list[tuple[float, float]]:
        """The (width, height) of each sized page in points, at the dpi rows takes."""
        at = self.dpi or dpi
        return [(w * 72.0 / at, h * 72.0 / at) for _name, w, h in self.sized]


def read_folder_pages(pdir: Path) -> FolderPages:
    """The page images of page directory pdir: one listing, then each image's header (_png_head). A missing directory
    has no pages. An image that cannot be read (OSError) or is shorter than a PNG header is counted and not sized."""
    names = sorted(pdir.glob("page-*.png"))
    sized: list[tuple[str, int, int]] = []
    dpi = None
    for p in names:
        try:
            w, h, dpi = _png_head(p)
        except (OSError, struct.error):
            continue
        sized.append((p.name, w, h))
    return FolderPages(len(names), tuple(sized), dpi)


def count_folder_pages(pdir: Path) -> int:
    """How many page-*.png names page directory pdir holds, 0 for a missing one. A listing: no image is opened."""
    return sum(1 for _ in pdir.glob("page-*.png"))


def page_list(pdir: Path, dpi: int) -> list[dict[str, Any]]:
    """The page images of page directory pdir in name order as {name, pt_w, pt_h}: sizes in points at the dpi they
    were rendered at (FolderPages.rows). An unreadable image is left out; a missing directory has no pages."""
    return read_folder_pages(pdir).rows(dpi)


def has_images_at(pdir: Path, dpi: int) -> bool:
    """Whether page directory pdir has page images and they do not say they were drawn at another dpi."""
    pages = read_folder_pages(pdir)
    return bool(pages.sized) and pages.dpi in (None, dpi)


# Page rows kept per run, summed over the folders. A row is a page's name and two integers - about 200 bytes with
# its tuple - so the whole cache is bounded by about 4 MB. An instance shows one build per document and the cache
# holds one build per document, so 20,000 rows is a book of 1,600 pages in each of the twelve documents an instance may
# have; the documents past that are read from the disk each time, as every document was before.
PAGE_ROWS_MAX = 20_000


@dataclass
class PageFolderCache:
    """What the page folders on screen hold, so that the light poll (GET /api/meta?light=1, every few seconds per
    open viewer) does not list the folder and open every page image again to report the same pages. Each of those
    calls gives the interpreter up, and getting it back from a thread that is computing costs up to a switch
    interval: the poll's latency behind busy readers follows the number of calls.

    An entry is keyed by the document's state folder (Doc.dir, docs/<key>/) and the build's name, and holds that
    folder's FolderPages. No stat and no clock is part of the key, because nothing is checked: a stamped page folder
    (pages-<14 digits>[-<n>]) is written whole under a hidden name and renamed into place (engine.render_pages), its
    name is never given to another build (engine._new_build_name), and while it is on screen nothing writes to it.
    The same rule lets a browser keep /pages/<build>/<page> for a year (docs/handbook/api.md). So an entry is what a
    fresh read of the folder would give and a warm cache answers what a cold one does. Sizes are kept in pixels and
    turned into points at the dpi of the images or the one asked for, so the dpi is not part of the key either.

    A read is kept only when all three hold, and is answered either way:

    - the name is a stamped build name. The legacy folder <state>/pages is not: it is no name a rebuild cannot reuse.
    - the read was whole: at least one page name, and every image sized. An image that could not be read may be one
      failed read, which the next request should not inherit.
    - pages.cur still names that build after the read. A page swap during the read may be deleting the folder being
      read (engine.commit_pages), and half a listing must not be kept as the folder's.

    It is asked about the build on screen only: by the build queries' summaries, and by whatever resolves a request
    against that build's page sizes (sizes: a pick, a pin's page check, the marks of a range, a pair place). Another
    build named by a request may be a slimmed held folder and is read from the disk (page_sizes).

    What the product does not do it does not see: page images deleted or replaced by hand inside a published folder
    are answered as they were first read until the next build or restart - as a browser that holds those URLs shows
    them.

    At most max_rows rows (PAGE_ROWS_MAX unless the caller gives another budget). A document has one build on screen,
    so keeping a document's build lets go of the build of that document kept before it: what is held is what is on
    screen, however long the run. A folder that does not fit beside the others is not kept, and the others stay:
    dropping an older folder to make room would, once the pages on screen pass the budget, have every document evict
    another at every poll and none of them kept. Request threads share it: every read and write of
    the entries is under the lock, which is never held across the read of a folder or of the pointer, and what an
    entry holds is immutable. Two threads that miss the same folder at once both read it; each gets an equal answer
    and the later one is kept. `read` is the read a miss makes (read_folder_pages); a test gives one that acts
    between the read and its answer. The composition root makes one per run (server.new_runtime)."""

    max_rows: int = PAGE_ROWS_MAX
    read: Callable[[Path], FolderPages] = read_folder_pages
    _entries: dict[tuple[str, str], FolderPages] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def pages(self, doc: BuildDoc, pdir: Path) -> FolderPages:
        """The pages of pdir, the page directory doc has on screen (cur_pages(doc)): from the cache for a stamped
        build already read whole, else read now, and kept when the three conditions of the class hold."""
        name = pdir.name
        if not valid_build_name(name) or name == "pages":
            return self.read(pdir)
        key = (str(doc.dir), name)
        with self._lock:
            hit = self._entries.get(key)
        if hit is not None:
            return hit
        got = self.read(pdir)
        whole = 0 < got.count == len(got.sized)
        if whole and cur_pages(doc).name == name:
            with self._lock:
                for earlier in [held for held in self._entries if held[0] == key[0]]:
                    del self._entries[earlier]
                if sum(len(entry.sized) for entry in self._entries.values()) + len(got.sized) <= self.max_rows:
                    self._entries[key] = got
        return got

    def count(self, doc: BuildDoc, pdir: Path) -> int:
        """How many page-*.png names pdir, the page directory doc has on screen, holds - what a brief reports as
        n_pages. A stamped build is answered from the cache and, on a miss, read whole once so that it is kept; the
        legacy folder, which is never kept, is only listed."""
        if valid_build_name(pdir.name) and pdir.name != "pages":
            return self.pages(doc, pdir).count
        return count_folder_pages(pdir)

    def sizes(self, doc: BuildDoc, pdir: Path, dpi: int) -> list[tuple[float, float]]:
        """The (width, height) in points of each page of pdir, a page directory of doc: from this memory (pages) while
        pdir is the one on screen and holds its images, else read from the disk (page_sizes). One request can ask it
        many times."""
        if cur_pages(doc) != pdir or is_slimmed(pdir):
            return [(page["pt_w"], page["pt_h"]) for page in page_sizes(pdir, dpi)]
        return self.pages(doc, pdir).points(dpi)

    def held(self) -> int:
        """How many page rows the cache holds now, summed over its folders: at most max_rows."""
        with self._lock:
            return sum(len(entry.sized) for entry in self._entries.values())


def cur_pdf(D: BuildDoc, pdir: Path | None = None) -> Path:
    """The PDF matched to the page images. Uses the copy in the version directory if present; otherwise a document
    built from source reads latexmk's output in its build copy (the legacy layout's build/), and any other document
    its own main file (a view-only PDF before its first render).

    Why matching matters: even if a build fails, the screen still shows the old PDF - if pick read the
    newly broken PDF instead, it would point at a different spot than what's visible.
    A replacement awaiting its first publication must not fall back to the old build copy."""
    folder = pdir or cur_pages(D)
    f = folder / D.pdf_name
    if (D.withheld_pages is not None and folder == D.withheld_pages[1]) or f.exists():
        return f
    if not D.builds_from_source:  # nothing compiles it: its own file until pages are rendered
        return D.main
    return D.out / D.pdf_name


def build_ref_mtime(D: BuildDoc, name: str, shown: Path | None = None) -> float | None:
    """The manuscript src_mtime at the time that build started (looked up via build history -> built_src_mtime.txt -> PDF timestamp, in that order).

    shown is the page directory on screen when the caller has already read it (cur_pages) and `name` is its name:
    the page pointer is then not read again, neither to learn whether `name` is the build on screen nor to find its
    PDF."""
    ent = load_builds(D)["by"].get(name)
    if ent and is_num(ent.get("src_mtime")):
        return float(ent["src_mtime"])
    if shown is not None or name == cur_pages(D).name:
        v = read_built_src_mtime(D)
        if v is not None:
            return v
    try:
        return cur_pdf(D, shown if shown is not None else pages_dir_for(D, name)).stat().st_mtime
    except OSError:
        return None


MTIME_NOISE_S = 0.001  # built_src_mtime.txt keeps a baseline to the microsecond, and a float may round


def _edited_after(mtime: float, ref: float | None) -> float:
    """Seconds between a build's baseline ref and a manuscript mtime saved after it; 0.0 for the version the build
    compiled (within MTIME_NOISE_S), for an older one and without a baseline. Two saves may lie a fraction of a second
    apart, and a build that copied the first lacks the second: any later mtime is an edit."""
    return mtime - ref if ref is not None and mtime - ref > MTIME_NOISE_S else 0.0


def source_newer(D: BuildDoc, state_dir: Path, name: str | None = None) -> float:
    """If the manuscript is newer than that build (default: the build currently on screen), returns the difference in seconds; otherwise 0.0.

    If the screen shows a stale PDF, the dragged spot and the source text drift apart. Yet the text path
    can still find a similar-looking paragraph and just barely clear the warning threshold (0.3) - in one
    observed case, selecting the Nomenclature returned the introduction's contribution list at 0.32 with no
    warning. A score alone can't filter that out, so the fact itself is surfaced instead. The comparison
    baseline is "src_mtime at the moment the build started" - this also catches files edited mid-build, and
    src_mtime already excludes diff/, which isn't part of the build (the old implementation looked at every
    *.tex plus the PDF timestamp). state_dir is skipped when the manuscript is scanned (see iter_sources). The
    manuscript is measured as that build saw it: the figure-set files that build read count (build_inputs)."""
    ref = build_ref_mtime(D, name or cur_pages(D).name)
    if ref is None:
        return 0.0
    return _edited_after(src_mtime(D, state_dir, build=name), ref)


def shown_source_newer(D: BuildDoc, pages: Path, mtime: float) -> float:
    """source_newer for a summary, which has already read which page directory D has on screen (pages, from cur_pages)
    and D's manuscript mtime (mtime, from shown_src_mtime): how many seconds that mtime is newer than that build,
    else 0.0. The page pointer is not read again (build_ref_mtime with shown) and neither is the manuscript's mtime:
    the staleness a summary reports is judged on the very value it reports as src_mtime. Read a second time, the
    mtime could be another measurement - the manuscript watch stores one every second - and one answer would say
    "not modified since" beside a stale build, or the reverse."""
    return _edited_after(mtime, build_ref_mtime(D, pages.name, pages))


def migrate_pages(D: BuildDoc) -> None:
    """Turns the legacy layout (<state>/pages/ + build/<main>.pdf) into a version directory.

    The PDF/synctex copies must sit in pages/ so pick reads the same PDF as the on-screen pages - the one
    in build/ gets overwritten in place by a rebuild (and drifts if a build is in progress or fails partway). Only a
    document built from source has that layout; any other returns at once."""
    if not D.builds_from_source:  # only latexmk output has the legacy layout
        return
    legacy = D.dir / "pages"
    if not legacy.is_dir():
        return
    ptr = D.dir / "pages.cur"
    if not ptr.exists():
        atomic_write(ptr, "pages")
    if cur_pages(D) != legacy:
        return
    for suf in (".pdf", ".synctex.gz"):
        src, dst = D.out / (D.main.stem + suf), legacy / (D.main.stem + suf)
        if src.is_file() and not dst.exists():
            tmp = dst.with_name(dst.name + ".tmp")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, dst)
            except OSError as e:
                print("warning: failed to copy %s into the page directory: %s" % (src.name, e), file=sys.stderr)


# ---------------------------------------------------------------- Build state (progress chip / error panel)


def state_update(D: BuildDoc, **kw: Any) -> None:
    """Merge kw into the document's build state under its lock."""
    with D.bstate_lock:
        D.bstate.update(kw)


def state_snapshot(D: BuildDoc) -> dict[str, Any]:
    """The shape GET /api/build returns. If a build is running, elapsed_s is re-measured against the current time.
    The render's count of pages drawn (the state's "drawn", a PagesDrawn) is answered as `progress`, {done, total}
    while a running build renders and null otherwise (completion.render_progress).
    If the in-memory build time is absent, try the on-disk marker."""
    with D.bstate_lock:
        d = dict(D.bstate)
    t0 = d.pop("start_ts", None)
    d["progress"] = render_progress(d.get("state"), d.get("phase"), d.pop("drawn", None))
    d["elapsed_s"] = round(time.time() - t0, 1) if d.get("state") == "running" and t0 else d.get("elapsed_s") or 0.0
    if d.get("built_at") is None:
        d["built_at"] = read_built_at(D)
    return d


def build_state(D: BuildStateHolder) -> Json:
    """A copy of D's build state as it is kept in memory, taken under its lock. Unlike state_snapshot it reads no
    file and derives nothing (no progress, no elapsed time, no built_at.txt fallback): what the document summaries
    report of a build - state, phase, seq, last, started_at - is all there."""
    with D.bstate_lock:
        return dict(D.bstate)


def last_build_failed(D: BuildStateHolder) -> bool:
    """Did the last finished build fail? A running or never-run build has not failed."""
    with D.bstate_lock:
        state: BuildState = D.bstate.get("state", "idle")
    return state == "fail"


# ---------------------------------------------------------------- Source and build history


def _empty_builds() -> dict[str, Any]:
    """The history of a document that has never built: no seq, no builds, no last result."""
    return {"seq": 0, "builds": [], "last": None}


def _valid_build_entry(b: object) -> bool:
    """Is b a history entry the server can trust (a page-directory name, a numeric or absent src_mtime, a string or absent hash)?"""
    return (
        isinstance(b, dict)
        and valid_build_name(b.get("build"))
        and (b.get("src_mtime") is None or is_num(b.get("src_mtime")))
        and (b.get("src_hash") is None or isinstance(b.get("src_hash"), str))
    )


HISTORY_FILE = "builds.json"


@dataclass(frozen=True)
class HistoryMissing:
    """builds.json does not exist yet: the history starts empty and may be written."""


@dataclass(frozen=True)
class HistoryUnreadable:
    """builds.json exists but could not be read (an I/O error, no permission). The cause may pass, so nothing may write
    over it this time; ``error`` says why, for the warning."""

    error: OSError


@dataclass(frozen=True)
class HistoryBroken:
    """builds.json was read but is not a history (not JSON, or JSON that is not an object). ``raw`` is the bytes read,
    for the copy kept aside before a write replaces them."""

    raw: bytes


@dataclass(frozen=True)
class HistoryRead:
    """builds.json held a JSON object; ``data`` is the history parsed from it (_parsed_builds)."""

    data: Json


HistoryFile: TypeAlias = HistoryMissing | HistoryUnreadable | HistoryBroken | HistoryRead


def _read_history(D: BuildDoc) -> HistoryFile:
    """Read D's builds.json once and say which of the four cases it is. Never raises."""
    try:
        raw = (D.dir / HISTORY_FILE).read_bytes()
    except FileNotFoundError:
        return HistoryMissing()
    except OSError as e:
        return HistoryUnreadable(e)
    h = _parsed_builds(raw)
    return HistoryRead(h) if h is not None else HistoryBroken(raw)


def _parsed_builds(raw: bytes) -> Json | None:
    """{seq, builds, last, by} from builds.json's bytes, dropping fields and entries the server cannot trust; None if
    the bytes are not a JSON object (or not UTF-8)."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        d = None
    out = _empty_builds()
    if isinstance(d, dict):
        if is_int(d.get("seq")) and d["seq"] >= 0:
            out["seq"] = d["seq"]
        if isinstance(d.get("builds"), list):
            out["builds"] = [b for b in d["builds"] if _valid_build_entry(b)]
        if isinstance(d.get("last"), dict):
            out["last"] = d["last"]
    else:
        return None
    out["by"] = {b["build"]: b for b in out["builds"]}
    return out


def _no_builds() -> Json:
    """The empty history, as load_builds and _history_for_write give it: no seq, no builds, no last, an empty index."""
    return dict(_empty_builds(), by={})


def load_builds(D: BuildDoc) -> Json:
    """{seq, builds, last, by} for reading. Empty history if the file is missing, unreadable or broken - the server
    still runs without history (estimation just stays conservative). Writers use _history_for_write instead, which
    never writes over a history it could not read."""
    match _read_history(D):
        case HistoryRead(data):
            return data
        case HistoryMissing() | HistoryUnreadable() | HistoryBroken():
            return _no_builds()


def _keep_aside(D: BuildDoc, raw: bytes) -> Path:
    """Write raw to a new <dir>/builds.json.corrupt-<local time>.bak (or -1, -2, ... if that name is taken), mode 0600,
    and return its path. The name is created exclusively, so an earlier copy is never overwritten. Raises OSError if
    the copy cannot be written whole; a partial copy is removed."""
    require_writer()
    stem = "%s.corrupt-%s" % (HISTORY_FILE, time.strftime("%Y%m%d-%H%M%S"))
    k = 0
    while True:
        path = D.dir / ("%s%s.bak" % (stem, "-%d" % k if k else ""))
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            k += 1
            continue
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            with contextlib.suppress(OSError):
                path.unlink()
            raise
        return path


def _history_for_write(D: BuildDoc) -> Json | None:
    """The history a writer starts from, or None when it must not write this time. Missing: the empty history. Read:
    that history. Unreadable: None, with a warning - the file is left for a later read. Broken: its bytes are kept
    aside first (_keep_aside) and the empty history is returned; if they cannot be kept, None, with a warning, so the
    only copy is never replaced. Callers hold D.builds_lock."""
    match _read_history(D):
        case HistoryMissing():
            return _no_builds()
        case HistoryRead(data):
            return data
        case HistoryUnreadable(error):
            print("warning: build history not updated, it could not be read: %s" % error, file=sys.stderr)
            return None
        case HistoryBroken(raw):
            try:
                kept = _keep_aside(D, raw)
            except OSError as e:
                print(
                    "warning: build history not updated, it is broken and could not be kept aside: %s" % e,
                    file=sys.stderr,
                )
                return None
            print("warning: build history was broken; kept it as %s and started a new one" % kept.name, file=sys.stderr)
            return _no_builds()


def _write_builds(D: BuildDoc, h: dict[str, Any]) -> None:
    """Write the history, keeping the last BUILDS_KEEP builds. A failed write only warns - the build itself already succeeded."""
    body = {"seq": h["seq"], "last": h["last"], "builds": h["builds"][-BUILDS_KEEP:]}
    try:
        atomic_write(D.dir / HISTORY_FILE, json.dumps(body, ensure_ascii=False, indent=1) + "\n")
    except OSError as e:
        print("warning: failed to write build history: %s" % e, file=sys.stderr)


def record_build(D: BuildDoc, last: dict[str, Any], ent: dict[str, Any] | None) -> int:
    """Add one finished build to the history and return the new seq. seq still advances (in memory) even if the
    history cannot be read or written; an unreadable history is left as it is (_history_for_write)."""
    with D.builds_lock:
        h = _history_for_write(D)
        with D.bstate_lock:
            seq: int = max(h["seq"] if h is not None else 0, int(D.bstate.get("seq") or 0)) + 1
        if h is None:
            return seq
        h["seq"] = seq
        h["last"] = dict(last, seq=seq, build=ent["build"] if ent else None)
        if ent:
            ent = dict(ent, seq=seq)
            h["builds"] = [b for b in h["builds"] if b["build"] != ent["build"]] + [ent]
        _write_builds(D, h)
        return seq


def confirm_build(D: BuildDoc, name: str, src_mtime: float) -> None:
    """A rebuild found build `name`'s manuscript unchanged at src_mtime (limn.builds.values.BuildUnchanged): move that
    build's history entry src_mtime there, so the "manuscript modified" badge (build_ref_mtime) measures from it. The
    content is the same, so the build stands for the manuscript as it is now. Nothing else in the history changes: no
    seq, no last. An entry that is gone (or a history that cannot be read or written) is left as it is."""
    with D.builds_lock:
        h = _history_for_write(D)
        if h is None:
            return
        ent = h["by"].get(name)
        if ent is None:
            return
        ent["src_mtime"] = src_mtime
        _write_builds(D, h)


def restate_fingerprint(D: BuildDoc, name: str, fingerprint: str) -> None:
    """Build `name` was proved to be made from this fingerprint (engine.RegisteredPages.restated): record it there and
    in its equals (source_parse.restated_builds). A history that cannot be read or written is left as it is."""
    with D.builds_lock:
        h = _history_for_write(D)
        if h is None:
            return
        _write_builds(D, dict(h, builds=source_parse.restated_builds(h, name, fingerprint)))


def _restored_last(last: object, seq: int) -> Json | None:
    """Parse a persisted terminal build into display state, discarding malformed fields from a damaged history file.

    A missing or unknown state has no result to restore. The sequence remains the history's validated sequence even
    when individual display fields are unusable; a bad field must not prevent the server from starting.
    """
    if not isinstance(last, dict) or last.get("state") not in ("ok", "ok_errors", "fail"):
        return None
    state = last["state"]
    saved_errors = last.get("errors")
    errors: list[LatexError] = []
    if isinstance(saved_errors, list):
        errors = [
            error
            for error in saved_errors
            if isinstance(error, dict)
            and isinstance(error.get("msg"), str)
            and (error.get("line") is None or is_int(error.get("line")))
        ][:5]
    log = last.get("log_tail")
    started = last.get("started_at")
    finished = last.get("finished_at")
    elapsed = last.get("elapsed_s")
    head = last.get("head")
    pull = last.get("pull")
    started = started if isinstance(started, str) else None
    finished = finished if isinstance(finished, str) else None
    elapsed = elapsed if is_finite_num(elapsed) else None
    head = head if isinstance(head, str) else None
    pull = pull if isinstance(pull, dict) else None
    return {
        "state": state,
        "errors": errors,
        "log_tail": log if isinstance(log, str) else "",
        "started_at": started,
        "finished_at": finished,
        "last_s": elapsed,
        "elapsed_s": elapsed,
        "head": head,
        "pull": pull,
        "last": {
            "state": state,
            "errors": errors,
            "finished_at": finished,
            "seq": seq,
            "head": head,
            "pull": pull,
        },
    }


def seed_builds(D: BuildDoc, state_dir: Path) -> None:
    """Add the current build (made by an earlier instance) to history once if it isn't already there, and restore the last build result into D's build state.

    The history keeps no page count, so the restored state counts the pages on screen; a failed build made none.
    Which manuscript that build was made from is unknown. But if the current manuscript's src_mtime is at or
    before that build's reference time (built_src_mtime.txt, or the PDF timestamp if absent), no file has
    been edited since, so the current manuscript's fingerprint is adopted as that build's fingerprint - this
    keeps the first pin placed after startup from being misjudged as estimated on a "rebuild that didn't
    change the manuscript". If it can't be determined, the fingerprint is left empty (that build's pins fall
    back to conservative estimation after the next build). A history that cannot be read is not written over, and a
    broken one is kept aside before the seed entry starts a new one (_history_for_write)."""
    with D.builds_lock:
        h = load_builds(D)
        cur = cur_pages(D)
        # Only a write needs the guarded read (it keeps a broken file aside); a startup that writes nothing reads plainly.
        seeding = cur.is_dir() and cur.name not in h["by"] and any(cur.glob("page-*.png"))
        w = _history_for_write(D) if seeding else None
        if w is not None:
            h = w
        # The guarded read decides: a first read that failed for a moment must not seed a build the history holds.
        if w is not None and cur.name not in h["by"]:
            bsm = read_built_src_mtime(D)
            ref = bsm
            if ref is None:
                try:
                    ref = cur_pdf(D, cur).stat().st_mtime
                except OSError:
                    ref = None
            ent = {
                "build": cur.name,
                "seq": h["seq"],
                "src_mtime": bsm,
                "src_hash": None,
                "finished_at": read_built_at(D),
                "seeded": True,
            }
            now_m = src_mtime(D, state_dir, force=True)
            if ref is not None and now_m <= ref + 1e-6:
                ent["src_hash"] = doc_fingerprint(D, state_dir)
                if ent["src_mtime"] is None:
                    ent["src_mtime"] = now_m
            h["builds"].append(ent)
            _write_builds(D, h)
    kw = {"seq": h["seq"]}
    restored = _restored_last(h.get("last"), h["seq"])
    if restored is not None:
        kw.update(restored, pages=0 if restored["state"] == "fail" else count_folder_pages(cur))
    state_update(D, **kw)


def read_built_at(D: BuildDoc) -> str | None:
    """When D's page images were last committed, or None if built_at.txt is absent or unreadable."""
    try:
        return (D.dir / "built_at.txt").read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def read_head(D: BuildDoc) -> str | None:
    """The short git hash of the manuscript D's page images came from ('-' outside git), or None if head.txt is absent or unreadable."""
    try:
        return (D.dir / "head.txt").read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------- Manuscript fingerprint and src_mtime
#
# One source list (iter_sources) feeds src_mtime and the fingerprint. A LaTeX document leaves out of it the files that
# another document owns inside its build root (D.apart) - the figure-set files of a figure document's folder, a
# view-only PDF, and the main file of another LaTeX document: that document's re-render or edit is not an edit of this
# manuscript. Such a file the build on screen actually read stays in: latexmk's recorder file (<main>.fls) lists what
# pdflatex opened, and each build keeps its own next to its pages (limn.builds.engine.compile_tex), so the answer needs
# no field of builds.json. The parsed recorder files are kept in the document's own memo (D.input_sets), never in a
# module global: two servers in one process share nothing.


NO_INPUTS: frozenset[str] = frozenset()  # no file: what the build of a document that sets nothing apart read

SRC_MEMO_S = 2.0  # seconds a measured manuscript mtime answers the reads that follow it (src_mtime)
# The manuscript watch (watch_src_mtime, limn.builds.service.BuildRequests.watch_sources). The reasons for the three
# values are in docs/handbook/build-sync.md §원고 변화 감지.
SRC_WATCH_EVERY_S = 1.0  # between the starts of two rounds: how much later than before an edit shows, as a rule
SRC_WATCH_ASKED_S = 15.0  # a document no summary asked about for this long is let go: three polls of one viewer
SRC_WATCH_TRUST_S = 10.0  # a summary answers the watch's value this long after the watch finished it: two polls
NEVER = float("-inf")  # asked-at and watched-at of a document nobody asked about, or the watch does not keep


def fls_inputs(text: str, cwd: Path, roots: Iterable[Path]) -> frozenset[str]:
    """The files of the manuscript a latexmk recorder file (.fls) lists as read: its `INPUT <path>` lines, each resolved
    against cwd - the folder pdflatex ran in - when relative, and kept, whatever their suffix, when they lie strictly
    below one of roots (the build copy as a path and with symlinks resolved), as 'a/b.pdf' or 'a/b.tex' below that
    root. Among them are the figure-set files, which another document may own as a folder or a PDF, the manuscript
    text, one file of which may be another LaTeX document's main file (set_apart), and any other file the build read
    (a .tikz, a .csv), which tells LaTeX documents on one folder apart for a file-only request
    (limn.runtime.documents.doc_for_file). Every consumer asks membership only, so a file of no source list (an .aux)
    changes nothing. The resolution is lexical (`.` and `..` folded, no file asked), so a file that is gone since is
    still named; TeX Live's own files, other lines (PWD, OUTPUT), a name with a NUL byte (no file has one; it would only
    ever be damage) and anything outside the copy are dropped."""
    bases = [os.path.normpath(str(r)) for r in roots]
    here = os.path.normpath(str(cwd))
    found: set[str] = set()
    for line in text.split("\n"):
        if not line.startswith("INPUT "):
            continue
        spelled = line[len("INPUT ") :].rstrip("\r")
        if "\x00" in spelled:
            continue
        full = os.path.normpath(spelled if os.path.isabs(spelled) else os.path.join(here, spelled))
        for base in bases:
            if full.startswith(base + os.sep):
                found.add(full[len(base) + 1 :].replace(os.sep, "/"))
                break
    return frozenset(found)


def read_recorder(path: Path) -> str | None:
    """The text of the recorder file at path, or None when it is not a plain file (a symlink, a folder), is larger than
    RECORDER_MAX_BYTES or cannot be read. Bytes that are not UTF-8 are replaced, so a damaged file lists what its intact
    lines list."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > RECORDER_MAX_BYTES:
            return None
        with open(path, "rb") as fh:
            raw = fh.read(RECORDER_MAX_BYTES + 1)
    except OSError:
        return None
    return None if len(raw) > RECORDER_MAX_BYTES else raw.decode("utf-8", errors="replace")


def unrecorded_inputs(D: BuildDoc) -> frozenset[str]:
    """What a build of D that left no readable recorder file is taken to have read, as 'a/b.tex' below the build root:
    the main files of the other LaTeX documents on that build root (D.apart.mains). Nothing says such a build did not \\input
    them, so they stay D's sources, as every .tex of the tree was before one document's main file could be set apart.
    The figure-set files another document owns are not taken as read: for those an unknown build reads nothing.
    NO_INPUTS for a document with no such main file."""
    return frozenset("/".join(parts) for parts in D.apart.mains) if D.apart.mains else NO_INPUTS


def recorded_inputs(D: BuildDoc, fls: Path) -> frozenset[str]:
    """The files of the manuscript the recorder file at `fls` lists for document D (fls_inputs: relative to D.out, inside
    D.build); unrecorded_inputs(D) when the file is absent or unreadable (read_recorder)."""
    text = read_recorder(fls)
    if text is None:
        return unrecorded_inputs(D)
    return fls_inputs(text, D.out, (D.build, D.build.resolve()))


def _kept_inputs(D: BuildDoc, name: str | None) -> frozenset[str] | None:
    """The files of the manuscript the recorder file kept with the pages of build `name` of D lists - the build on screen when
    name is None - parsed once per file through the document's own memo (D.input_sets). None when that build kept no
    recorder file Limn reads: a name that is not a page directory, a page directory already removed, a build made
    before the rule or with latexmk's recorder switched off, a file that is not plain or is larger than
    RECORDER_MAX_BYTES. Reads the page pointer (name None) and one lstat; the file itself only on a memo miss."""
    if name is None:
        pages = cur_pages(D)
    elif valid_build_name(name):
        pages = D.dir / name
    else:
        return None
    if D.has_line_map:
        raw = read_below(pages, typst_parse.INPUT_NAME, RECORDER_MAX_BYTES)
        try:
            return typst_parse.read_inputs(raw) if raw else None
        except (ValueError, RecursionError):
            return None
    fls = pages / (D.main.stem + ".fls")
    try:
        st = os.lstat(fls)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > RECORDER_MAX_BYTES:
        return None
    key = (str(fls), st.st_mtime_ns, st.st_size, str(D.out), str(D.build))
    return D.input_sets.get(key, lambda: recorded_inputs(D, fls))


def build_inputs(D: BuildDoc, name: str | None = None) -> frozenset[str]:
    """What build `name` of D read, for D's source list - the build on screen when name is None - as 'a/b.pdf' below the
    build root: the files of the manuscript its recorder file lists (_kept_inputs, kept with its pages as
    <D.dir>/<name>/<main>.fls). NO_INPUTS, without touching the disk, for a document that sets nothing apart (D.apart):
    what its build read changes nothing of its list. unrecorded_inputs(D) for a build with no readable recorder file:
    of the files another document owns, such a build read the other LaTeX documents' main files and nothing else."""
    if D.apart.empty:
        return NO_INPUTS
    kept = _kept_inputs(D, name)
    return unrecorded_inputs(D) if kept is None else kept


def build_reads(D: BuildDoc, name: str | None = None) -> frozenset[str]:
    """The files of the manuscript build `name` of D is known to have read - the build on screen when name is None - as
    'a/b.tex' below the build root, whether or not D sets anything apart: what its recorder file lists (_kept_inputs),
    and NO_INPUTS for a build with no readable one. Unlike build_inputs it assumes nothing for such a build: it answers
    which document's build read a file (limn.runtime.documents.doc_for_file), where an unknown build read none."""
    kept = _kept_inputs(D, name)
    return NO_INPUTS if kept is None else kept


def _excluded_dir(name: str) -> bool:
    """Directories never scanned as manuscript: dot folders and build artifacts / folders the build copy skips."""
    return name.startswith(".") or name in BUILD_OUTDIRS


def set_apart(apart: ApartPaths, parts: tuple[str, ...], reads: frozenset[str]) -> bool:
    """Is the file at `parts` (below the build root) left out of a LaTeX document's source list because another document
    owns it? Yes when it is not one of `reads`, the files ('a/b.pdf') the build read, and is either another LaTeX
    document's main file (apart.mains) or a file of a figure-set suffix (SRC_FIG_EXTS, any case) that lies in a
    set-apart folder or is a set-apart file. Any other .tex, and every .bib, .sty, .cls and .bst, is never set apart."""
    if not apart.covers(parts) or "/".join(parts) in reads:
        return False
    return apart.is_main(parts) or os.path.splitext(parts[-1])[1].lower() in SRC_FIG_EXTS


def _paragraph_sources(D: BuildDoc, root: Path) -> Iterator[tuple[str, os.DirEntry[str]]]:
    """What a HWP or Word document is made from: its one file, and the fonts in fonts/ beside it. No link is followed."""
    wanted = D.main_rel.as_posix()
    folder = D.main_rel.parent
    for below, suffixes in ((folder, None), (folder / "fonts", FONT_EXTS)):
        try:
            entries = sorted(os.scandir(root / below), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            rel = (below / e.name).as_posix()
            chosen = rel == wanted if suffixes is None else e.name.lower().endswith(suffixes)
            if chosen and not e.name.startswith(".") and e.is_file(follow_symlinks=False):
                yield rel, e


def iter_sources(
    D: BuildDoc, root: Path, state_dir: Path, reads: frozenset[str] = frozenset(), keep_apart: bool = False
) -> Iterator[tuple[str, os.DirEntry[str]]]:
    """Yields D's manuscript/figure-extension files under root as (relative path 'a/b.tex', os.DirEntry).

    src_mtime (badge / stale-PDF warning) and source_fingerprint (build fingerprint) look at the same list -
    if they saw different files, mismatches like "badge is off but estimation is on" would appear. Dot (.)
    directories, build artifacts / directories the build rsync excludes (BUILD_OUTDIRS), the state directory
    (state_dir) when placed inside the manuscript, the root's main PDF and the lock files of a word processor are all
    excluded; for a Typst document, so are the names its helper cannot take (typst_parse.valid_name), which no source of
    it can read. So are the files another document owns (D.apart, set_apart) - unless the build read them (reads, build_inputs(D)) or keep_apart is
    True, which the build asks for to hash everything once and choose after latexmk has said what it read. The paths of
    D.apart are relative to the build root, so the list is the same over D.src and over the build copy D.build."""
    if D.numbers_paragraphs:
        yield from _paragraph_sources(D, root)
        return
    extensions = TYPST_EXTS if D.uses_typst else SRC_MTIME_EXTS
    main_pdf = D.pdf_name
    # the PDF next to the main .tex (a build artifact / committed copy) is not part of the manuscript
    main_at = tuple(D.main_rel.parent.parts)
    state_in_root = state_in_source(root, state_dir)
    apart = NO_APART if keep_apart else D.apart

    def walk(d: Path, rel_parts: tuple[str, ...]) -> Iterator[tuple[str, os.DirEntry[str]]]:
        """Depth-first, name-sorted walk of d (rel_parts is d relative to root), yielding the manuscript files."""
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                if _excluded_dir(e.name):
                    continue
                parts = rel_parts + (e.name,)
                if parts in state_in_root:
                    continue
                yield from walk(Path(e.path), parts)
            elif e.is_file(follow_symlinks=False):
                if e.name == main_pdf and rel_parts == main_at:
                    continue
                if os.path.splitext(e.name)[1].lower() in extensions and not is_lock_file(e.name):
                    rel = "/".join(rel_parts + (e.name,))
                    if D.has_line_map and not typst_parse.valid_name(rel):
                        continue
                    if set_apart(apart, rel_parts + (e.name,), reads):
                        continue
                    yield rel, e

    yield from walk(root, ())


@dataclass(frozen=True)
class SourceListing:
    """The manuscript and picture files below one build root with their mtimes, newest first, as one walk found them:
    what every LaTeX document on that root chooses its own from. began is when the walk began, on the wall clock."""

    root: Path
    files: tuple[tuple[float, tuple[str, ...]], ...]
    began: float

    def newest(self, D: BuildDoc, reads: frozenset[str]) -> float:
        """The newest mtime of D's own files (iter_sources with the same reads); 0.0 when it has none."""
        main_pdf = (*D.main_rel.parent.parts, D.pdf_name)
        return next((at for at, parts in self.files if parts != main_pdf and not set_apart(D.apart, parts, reads)), 0.0)


def list_sources(root: Path, state_dir: Path, began: float) -> SourceListing:
    """Walk root once for all the LaTeX documents built from it: the files iter_sources has for any of them."""
    files: list[tuple[float, tuple[str, ...]]] = []
    state_in_root = state_in_source(root, state_dir)
    folders: list[tuple[str, tuple[str, ...]]] = [(str(root), ())]
    while folders:
        folder, above = folders.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                if not _excluded_dir(e.name) and (*above, e.name) not in state_in_root:
                    folders.append((e.path, (*above, e.name)))
            elif os.path.splitext(e.name)[1].lower() in SRC_MTIME_EXTS and not is_lock_file(e.name):
                with contextlib.suppress(OSError):
                    if e.is_file(follow_symlinks=False):
                        files.append((e.stat().st_mtime, (*above, e.name)))
    files.sort(reverse=True)
    return SourceListing(root, tuple(files), began)


def doc_fingerprint(D: BuildDoc, state_dir: Path) -> str:
    """The document's manuscript fingerprint: its source tree's (source_fingerprint) for a document built from source,
    else the hash of its main file's contents (a view-only PDF). A document built from source is fingerprinted as the
    build on screen saw it (build_inputs): the files another document owns that this build read are part of it."""
    if not D.builds_from_source:  # one file, hashed whole
        h = hashlib.sha256()
        with (
            opened_below(D.registered_manuscript, D.registered_main) as opened,
            os.fdopen(opened, "rb", closefd=False) as fh,
        ):
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return source_parse.bind_registration(registration(D), h.hexdigest()[:32])
    return source_fingerprint(D, D.src, state_dir, build_inputs(D))


class ScannedSource(NamedTuple):
    """One file of a scan of the manuscript: the SHA-256 of its content and its mtime, the mtime taken before the content
    was read, so a file written in between reads as newer than what was hashed - never older."""

    digest: bytes
    mtime: float


def source_mtime_of(path: Path, copied: float) -> float:
    """The mtime of the plain file at `path` (in the source tree) when `copied`, the mtime of its copy, is that mtime cut
    to a whole second; else `copied`. Some copy tools (the rsync of macOS) keep mtimes in whole seconds, so a copy
    can be up to a second older than its source, and a baseline taken from the copy would leave the source newer than the
    build that compiled it. A file with any other mtime has been written since the copy, however soon after it, and a
    missing file or a link is not the copied file: the copy's mtime, the one that belongs to the bytes hashed, stands."""
    try:
        st = os.lstat(path)
    except OSError:
        return copied
    if stat.S_ISREG(st.st_mode) and copied == st.st_mtime // 1:
        return st.st_mtime
    return copied


def scan_sources(
    D: BuildDoc,
    root: Path,
    state_dir: Path,
    reads: frozenset[str] = frozenset(),
    keep_apart: bool = False,
    mtimes_from: Path | None = None,
) -> dict[str, ScannedSource]:
    """Every file iter_sources yields (same arguments) as {relative path: ScannedSource}, in list order; a file that cannot
    be read is left out. The build scans its copy once with keep_apart=True before latexmk runs: that scan is both the
    fingerprint's input and the record of which files, with which mtimes, existed before latexmk could make any.

    The bytes are hashed from root. mtimes_from, a tree laid out like root (the build passes D.src when it scans the copy),
    gives each file the mtime of the same path there (source_mtime_of) so the mtimes do not depend on what the copy
    tool keeps; without it the mtime is root's own."""
    out: dict[str, ScannedSource] = {}
    for rel, e in iter_sources(D, root, state_dir, reads, keep_apart):
        try:
            mtime = e.stat(follow_symlinks=False).st_mtime
            if mtimes_from is not None:
                mtime = source_mtime_of(mtimes_from / rel, mtime)
            with open(e.path, "rb") as fh:
                out[rel] = ScannedSource(hashlib.sha256(fh.read()).digest(), mtime)
        except OSError:
            continue
    return out


def registration(D: BuildDoc) -> bytes:
    """The registered build root and main file as given, for source_parse.bind_registration: what a publication is
    bound to, so a restart can tell the same document from another one put under its key."""
    return os.fsencode(D.src) + b"\0" + os.fsencode(D.main)


def fingerprint_of(scan: Mapping[str, ScannedSource], *, mapped: BuildDoc | None = None) -> str:
    """Manuscript fingerprint - a hash of (relative path, content digest) in the order scan lists them. mtime is not
    included: a file whose content is unchanged but timestamp changed (e.g. via git checkout) should not change the
    layout. A build with a line map (mapped: its document) records the main alongside all included files, with no
    separate recipe. Bind its fingerprint to the registered root and entry point so a former include cannot stand in
    for the main on restart."""
    digest = _scan_digest(scan)
    return digest if mapped is None else source_parse.bind_registration(registration(mapped), digest)


def _scan_digest(scan: Mapping[str, ScannedSource], prefix: bytes = b"") -> str:
    """32 hex digits over prefix and scan's (relative path, content digest) pairs, in the order it lists them."""
    h = hashlib.sha256(prefix)
    for rel, f in scan.items():
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + f.digest)
    return h.hexdigest()[:32]


def mixed_typst_fingerprint(D: BuildDoc, scan: Mapping[str, ScannedSource]) -> str:
    """The fingerprint of Typst document D's scanned manuscript as Limn 0.4.84 to 0.5.1 recorded it: the registration
    hashed into the content, so it can only be matched whole."""
    return _scan_digest(scan, b"\0typst\0" + registration(D) + b"\0")


def source_fingerprint(D: BuildDoc, root: Path, state_dir: Path, reads: frozenset[str] = frozenset()) -> str:
    """Manuscript fingerprint over the files iter_sources yields (same arguments): fingerprint_of their scan."""
    return fingerprint_of(scan_sources(D, root, state_dir, reads), mapped=D if D.has_line_map else None)


def without_apart(D: BuildDoc, scan: Mapping[str, ScannedSource], reads: frozenset[str]) -> dict[str, ScannedSource]:
    """scan - made with keep_apart=True - narrowed to the list iter_sources gives with the same `reads`: the files
    another document owns drop out, except those the build read. The fingerprint of that equals source_fingerprint over
    the same tree, so a build can hash its copy before latexmk runs and choose after it has said what it read."""
    return {rel: f for rel, f in scan.items() if not set_apart(D.apart, tuple(rel.split("/")), reads)}


def read_in_scan(scan: Mapping[str, ScannedSource], recorded: frozenset[str]) -> frozenset[str]:
    """Of the files a recorder file lists, those the scan made before latexmk ran has: a file latexmk made itself (an
    epstopdf conversion, a generated figure) was not in the manuscript the build compiled, so it is not one of the
    build's sources however the recorder file lists it."""
    return frozenset(rel for rel in recorded if rel in scan)


def newest_copied(D: BuildDoc, scan: Mapping[str, ScannedSource], state_dir: Path, measured: float) -> float:
    """The mtime of the manuscript a build's copy holds: `measured`, taken right before the copy, or the newest mtime in
    `scan` (the copy's, made with keep_apart=True and mtimes_from) when a file was saved between the two. A second file
    may have been written in that moment after its own copy, with an mtime not newer than that one; raising the
    baseline would hide its edit, so then `measured` stands and the document reads as modified. The files another
    document owns are left out: newest_read_apart counts those the build read."""
    own = without_apart(D, scan, NO_INPUTS)
    newest = max((f.mtime for f in own.values()), default=0.0)
    if newest <= measured:
        return measured
    for rel, e in iter_sources(D, D.src, state_dir, NO_INPUTS):
        try:
            saved = e.stat().st_mtime
        except OSError:
            continue
        if measured < saved <= newest and (rel not in own or own[rel].mtime != saved):
            return measured
    return newest


def newest_read_apart(D: BuildDoc, scan: Mapping[str, ScannedSource], reads: frozenset[str]) -> float:
    """The newest mtime, as the scan made before latexmk ran recorded it, among the files of `reads` that D sets apart;
    0.0 when there is none: what a build that read them compiled. The mtimes come from before latexmk so that a file the
    run touches cannot move the baseline past an edit made while it ran, and (the build scans with mtimes_from) from the
    source tree so that a copy that keeps whole seconds cannot pull it below the source's mtime."""
    return max((scan[rel].mtime for rel in reads if rel in scan and D.apart.covers(tuple(rel.split("/")))), default=0.0)


def expire_src_mtime(D: BuildDoc) -> None:
    """Drop D's 2 second src_mtime memo, so the next read measures now, and make any measurement still in flight drop its
    answer instead of storing it (it was measured against the old build): the epoch counts expiries. A build that puts
    new pages on screen calls this right after it swaps the page pointer, because which recorder file the manuscript is
    measured against has just changed. What the manuscript watch measured is forgotten with it (D.mcache_watched), so
    the first summary after the swap does not answer a value from before it (shown_src_mtime)."""
    with D.mcache_lock:
        D.mcache_epoch += 1
        D.mcache[2] = 0.0
        D.mcache_watched = NEVER


def src_mtime(D: BuildDoc, state_dir: Path, force: bool = False, build: str | None = None) -> float:
    """Max mtime over manuscript/figure extensions under D.src (2-second memo in D.mcache). Build artifacts and the main PDF are excluded (iter_sources).
    A document not built from source measures its main file alone.

    The files another document owns are left out (D.apart) unless build `build` - the one on screen when it is
    None - read them (build_inputs). The memo is keyed by that build as the caller named it, so a read of it is a lock and
    a comparison: the page pointer and the recorder file are looked at only when the memo misses. A build that swaps
    the page pointer expires the memo at once (expire_src_mtime); a measurement that began before that expiry still
    returns what it measured but does not store it, so the first read after the swap is made against the new build. A
    document that sets nothing apart has one answer whatever the build, and one memo key.

    D.build, which the build populates via rsync, is normally under the state folder (i.e. outside D.src), but
    it is also excluded by name so that even the rare layout with the state directory inside the manuscript
    tree doesn't false-positive "manuscript changed" from build artifacts. D.src is included in the memo
    key so that if the manuscript path changes within the same process (tests, or a rare reconfiguration),
    the old path's value is never mistakenly returned for the new path.

    force=True skips the memo and measures now - if write_built_src_mtime() used the 2-second memo value
    as-is when recording the build-start mtime, then editing the manuscript within 2 seconds of the memo
    being filled and immediately rebuilding would wrongly record the pre-edit mtime as "the build start time".

    One measurement of a document runs at a time (D.mcache_measuring). A read that misses the memo waits for the
    measurement under way and then looks at the memo again, so of several misses only one walks the tree; a forced
    read waits too and then always measures. Without that order a measurement that walked the tree before an edit
    could store its answer after one that walked it later, and the memo would go back to the older manuscript.
    The memo and its leaf lock (D.mcache_lock) belong to D; the walk runs outside the leaf lock. While the measurement
    lock is held nothing is taken but leaf locks of D itself (the memo's, the recorder-file memo's): never a build
    lock, a history lock or another document's."""
    key = (str(D.src), None if D.apart.empty else build)
    if not force:
        hit = _memo_hit(D, key)
        if hit is not None:
            return hit
    with D.mcache_measuring:
        if not force:  # whoever held the lock may just have measured what this caller came for
            hit = _memo_hit(D, key)
            if hit is not None:
                return hit
        return _measure(D, state_dir, key, build)


def _memo_hit(D: BuildDoc, key: tuple[str, str | None], watch_now: float | None = None) -> float | None:
    """The value D's src_mtime memo holds under `key` when it may still be answered, else None: it was measured less
    than SRC_MEMO_S seconds ago, or - for a caller that takes the manuscript watch's word and passes watch_now, the
    reading of D's steady clock - the watch finished a measurement of D less than SRC_WATCH_TRUST_S seconds before
    watch_now and no page swap has come since. Takes D.mcache_lock for the look; asks the file system nothing."""
    with D.mcache_lock:
        val: float = D.mcache[1]
        if D.mcache[0] != key:
            return None
        if D.mcache_clock.wall() - D.mcache[2] < SRC_MEMO_S:
            return val
        if watch_now is not None and watch_now - D.mcache_watched < SRC_WATCH_TRUST_S:
            return val
    return None


def _measure(
    D: BuildDoc,
    state_dir: Path,
    key: tuple[str, str | None],
    build: str | None,
    by_watch: bool = False,
    listing: SourceListing | None = None,
) -> float:
    """Measure D's manuscript mtime now, as build `build` saw the manuscript (the one on screen when None), store it in
    the memo under `key` and return it. The caller holds D.mcache_measuring, so no other measurement of D is under
    way. A measurement that an expiry cut across (expire_src_mtime) is returned but not stored: it was made against
    the build that has just left the screen. A document not built from source measures its main file alone; a tree
    that cannot be read measures as 0.0. by_watch marks a measurement of the manuscript watch: when it is stored,
    D.mcache_watched is set to now in the same step, so a value is never marked as the watch's without being in the
    memo. listing, a walk of D's build root already made, takes the place of the walk."""
    with D.mcache_lock:
        epoch = D.mcache_epoch
    reads = build_inputs(D, build) if D.builds_from_source else NO_INPUTS
    newest = _newest_source(D, state_dir, reads) if listing is None else listing.newest(D, reads)
    with D.mcache_lock:
        if D.mcache_epoch == epoch:  # not measured across an expiry: the answer is still about the build on screen
            D.mcache[0], D.mcache[1], D.mcache[2] = key, newest, D.mcache_clock.wall()
            if by_watch:
                D.mcache_watched = D.mcache_clock.steady()
    return newest


def _newest_source(D: BuildDoc, state_dir: Path, reads: frozenset[str]) -> float:
    """The newest mtime of D's manuscript under D.src as a build that read `reads` sees it (iter_sources): of the files
    another document owns, only those of reads count. A document not built from source measures its main file alone;
    a file or tree that cannot be read counts as 0.0."""
    newest = 0.0
    if not D.builds_from_source:  # not built from a tree: that one file is the manuscript
        with contextlib.suppress(OSError):
            newest = D.main.stat().st_mtime
        return newest
    for _rel, e in iter_sources(D, D.src, state_dir, reads):
        with contextlib.suppress(OSError):
            newest = max(newest, e.stat().st_mtime)
    return newest


def src_mtime_reading_none_apart(D: BuildDoc, state_dir: Path) -> tuple[float, dict[str, float]]:
    """src_mtime measured now as if the build had read none of the files another document owns (D.apart), and the mtime
    of each of those files by its path below the build root ('a/b.tex'): what a build starts its baseline from before
    latexmk has said which of them it read. The build then adds those it read - with the mtimes of the scan of its copy
    (newest_read_apart), or with these when the copy could not be scanned. Starting from the build on screen instead
    would keep in the baseline a file that build read and the new one no longer reads, newer than every file of the new
    list, and an edit made before that file's mtime would not show. Neither read from nor stored in the memo: it is no
    build's manuscript. For a document that sets nothing apart it is src_mtime(force=True) and no file."""
    if D.apart.empty or not D.builds_from_source:
        return src_mtime(D, state_dir, force=True), {}
    newest = 0.0
    apart: dict[str, float] = {}
    for rel, e in iter_sources(D, D.src, state_dir, NO_INPUTS, keep_apart=True):
        try:
            mtime = e.stat().st_mtime
        except OSError:
            continue
        if set_apart(D.apart, tuple(rel.split("/")), NO_INPUTS):
            apart[rel] = mtime
        else:
            newest = max(newest, mtime)
    return newest, apart


def shown_src_mtime(D: BuildDoc, state_dir: Path) -> float:
    """D's manuscript mtime for a document summary - what a poll reports - measured against the build on screen.

    For a document built from source this notes that a summary asked (D.mcache_asked), which is what makes the
    manuscript watch measure D (watch_src_mtime). While the watch keeps D - it finished a measurement less than
    SRC_WATCH_TRUST_S seconds ago, no page swap since, and the memo still holds a value for the build on screen - the
    memo's value is the answer and the file system is not asked: it is the latest measurement stored, the watch's or a
    later one. Otherwise, and for every other document, this is src_mtime(D, state_dir): the 2 second memo, else a
    measurement by the caller. So the watch makes the answer cheap and never is what makes it right: without it, or
    behind a watch that has fallen more than the limit behind, a summary measures as it always did.

    A build's baseline and a pick's staleness do not come through here (src_mtime with force, source_newer): they
    do not take a value that may be seconds old."""
    if not D.builds_from_source:
        return src_mtime(D, state_dir)
    now = D.mcache_clock.steady()
    with D.mcache_lock:
        D.mcache_asked = now
    hit = _memo_hit(D, (str(D.src), None), now)
    return src_mtime(D, state_dir) if hit is None else hit


def watch_src_mtime(D: BuildDoc, state_dir: Path, listings: dict[Path, SourceListing] | None = None) -> bool:
    """The manuscript watch's turn for D: measure its manuscript mtime against the build on screen and keep it for
    the summaries (shown_src_mtime). True when it measured.

    Nothing is measured, and the file system is not asked, for a document no summary asked about in the last
    SRC_WATCH_ASKED_S seconds, which is let go - what the watch kept of it is forgotten, so that no summary answers a
    value nobody is refreshing; and for one another thread is measuring right now, which fills the memo itself (the
    watch does not wait: the other documents are due). A document not built from source is never asked about
    (shown_src_mtime does not note it), so the watch has no turn for it. The watch only reads: folder listings,
    stats, and the recorder file of the build on screen.

    listings, one round's walks by build root, lets the LaTeX documents of one root share a walk: 20 documents of a
    repository would else walk it 20 times a second. A walk that began before D was last measured is not used: it would
    put an older manuscript in the memo. D's turn is over then, as the memo was filled a moment ago."""
    with D.mcache_lock:
        if D.mcache_clock.steady() - D.mcache_asked >= SRC_WATCH_ASKED_S:
            D.mcache_watched = NEVER
            return False
    if not D.mcache_measuring.acquire(blocking=False):
        return False
    try:
        listing: SourceListing | None = None
        if listings is not None and not D.has_line_map:
            listing = listings.get(D.src)
            if listing is None:
                listing = listings[D.src] = list_sources(D.src, state_dir, D.mcache_clock.wall())
            elif listing.began <= D.mcache[2] <= D.mcache_clock.wall():
                return True
        _measure(D, state_dir, (str(D.src), None), None, by_watch=True, listing=listing)
    finally:
        D.mcache_measuring.release()
    return True


Judge: TypeAlias = Callable[[BuildDoc, Path], bool | None]
"""Does the manuscript differ from what the build of a page folder read (limn.builds.engine.outdated)? None when that
build does not say what it read; times decide then."""


def by_times_alone(_doc: BuildDoc, _pages: Path) -> bool | None:
    """The Judge of queries that were given none."""
    return None


def is_outdated(D: BuildDoc, state_dir: Path, pages: Path, judge: Judge) -> bool:
    """Is the PDF of page folder `pages` of D older than its manuscript? Measured now, for a pick."""
    found = judge(D, pages)
    return source_newer(D, state_dir, pages.name) > 0 if found is None else found


def _verdict(D: BuildDoc, pages: Path) -> GivenVerdict | None:
    """The kept verdict on `pages` while a summary may answer it: as long as a kept mtime (_memo_hit)."""
    given = D.freshness.given(pages.name)
    if given is None:
        return None
    trust = SRC_WATCH_TRUST_S if given.by_watch else SRC_MEMO_S
    return given if D.mcache_clock.steady() - given.at < trust else None


def _judge_shown(D: BuildDoc, pages: Path, judge: Judge, by_watch: bool) -> bool | None:
    """Judge the build on screen and keep the answer for the summaries. The caller holds D.mcache_measuring. While a
    build of D runs, the answer given before it stands: the build is about to replace it, and the copy is in motion."""
    given = D.freshness.given(pages.name)
    if given is not None and D.lock.locked():
        return given.outdated
    epoch = D.freshness.epoch
    found = judge(D, pages)
    D.freshness.give(pages.name, found, D.mcache_clock.steady(), by_watch, epoch)
    return found


def shown_outdated(D: BuildDoc, pages: Path, mtime: float, judge: Judge) -> bool:
    """is_outdated for a summary, which has read which pages are on screen and the manuscript's mtime: the answer the
    manuscript watch keeps or one given in the last seconds, else measured now."""
    given = _verdict(D, pages)
    if given is None:
        with D.mcache_measuring:
            given = _verdict(D, pages)  # whoever held the lock may just have judged it
            found = _judge_shown(D, pages, judge, by_watch=False) if given is None else given.outdated
    else:
        found = given.outdated
    return shown_source_newer(D, pages, mtime) > 0 if found is None else found


def watch_outdated(D: BuildDoc, judge: Judge) -> None:
    """The manuscript watch's turn for D once its mtime was measured (watch_src_mtime)."""
    if not D.mcache_measuring.acquire(blocking=False):
        return
    try:
        _judge_shown(D, cur_pages(D), judge, by_watch=True)
    finally:
        D.mcache_measuring.release()


def read_built_src_mtime(D: BuildDoc) -> float | None:
    """The src_mtime of the manuscript D's current page images were built from (built_src_mtime.txt), or None if unknown."""
    try:
        return float((D.dir / "built_src_mtime.txt").read_text().strip())
    except (OSError, ValueError):
        return None


def write_built_src_mtime(D: BuildDoc, state_dir: Path, value: float | None = None) -> None:
    """If value is omitted, measures the current src_mtime(force=True) and records it (skipping the 2-second memo).

    The caller (run_tracked) passes the mtime of "the manuscript this build actually compiled" - after
    the pull with --git-pull (a fast-forward can bump the .tex mtime), otherwise the value measured right
    before the copy. This function is only called to commit that value when the build finished ok|ok_errors -
    a failed build still shows the old PDF on screen, so the "manuscript modified" badge must not turn off."""
    try:
        v = src_mtime(D, state_dir, force=True) if value is None else value
        atomic_write(D.dir / "built_src_mtime.txt", "%f" % v)
    except OSError:
        pass
