"""A document as its builds see it: what they need of one (BuildDoc) and the settings of the instance (BuildConfig), the
page folder on screen with the PDF and the markers that belong to it, and the state its build is in."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Protocol, TypeVar

from limn.builds.build_history_parse import PAGES_DIR_RE, valid_build_name
from limn.builds.values import Json
from limn.platform.values import is_num
from limn.runtime.documents import ApartPaths, DrawnMemo, FreshnessMemo, GoodMemo, InputSetCache, MemoClock, RunPaths


class BuildStateHolder(Protocol):
    """A document's build state as a reader outside the build sees it (the remote-main watch, limn.sync.run)."""

    @property
    def bstate(self) -> Json:
        """The build state GET /api/build reports (see state_snapshot); its "state" is a limn.builds.values.BuildState."""
        ...

    @property
    def bstate_lock(self) -> threading.Lock:
        """Guards bstate."""
        ...


class BuildDoc(BuildStateHolder, Protocol):
    """What the build needs from a document. server.Doc provides it; this module never imports the server.

    The paths say where the manuscript is and where this document's artifacts go; the rest are the document's
    own build resources - one build at a time (lock), the progress/error state the viewer polls (bstate and
    its lock, from BuildStateHolder), the builds.json read-modify-write lock (builds_lock), the holds.json one
    (holds_lock) and the 2-second src_mtime memo (mcache, a [key, value, measured-at] list) and its lock."""

    @property
    def src(self) -> Path:
        """Build root - the scope copied into the build copy. For view-only, the folder holding the PDF."""
        ...

    @property
    def main(self) -> Path:
        """The main .tex for LaTeX, or the PDF file for view-only."""
        ...

    @property
    def registered_main(self) -> Path:
        """main as startup resolved it: a link that comes in its place later leads to another file."""
        ...

    @property
    def registered_manuscript(self) -> Path:
        """The manuscript root as startup resolved it, the folder registered_main is below."""
        ...

    def strays(self) -> bool:
        """Whether its folders lead out of the manuscript now (limn.runtime.documents.Doc.strays)."""
        ...

    @property
    def paths(self) -> RunPaths:
        """The instance's run paths, its state folder among them."""
        ...

    @property
    def dir(self) -> Path:
        """Per-document state folder - page images, build history, built_at, etc."""
        ...

    @property
    def build(self) -> Path:
        """The build copy of the manuscript."""
        ...

    @property
    def out(self) -> Path:
        """The folder where latexmk runs and the PDF comes out."""
        ...

    @property
    def main_rel(self) -> Path:
        """The main file relative to src."""
        ...

    @property
    def pdf_name(self) -> str:
        """Name of the PDF copy inside the page directory."""
        ...

    @property
    def withheld_pages(self) -> tuple[str, Path] | None:
        """A previous registration's folder name and the empty page path to show in its place, if any."""
        ...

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
        ...

    @property
    def apart(self) -> ApartPaths:
        """What its source list leaves out because another document owns it - figure folders and view-only PDFs inside
        src (limn.runtime.documents.apart_paths); empty for a document that has none of them inside."""
        ...

    @property
    def input_sets(self) -> InputSetCache:
        """The memo of the recorder files parsed for this document (limn.runtime.documents.Doc.input_sets)."""
        ...

    @property
    def drawn(self) -> DrawnMemo:
        """The pages its last render drew (limn.runtime.documents.Doc.drawn)."""
        ...

    @property
    def good(self) -> GoodMemo:
        """What a good build left, for the build after a failed one (limn.runtime.documents.Doc.good)."""
        ...

    @property
    def freshness(self) -> FreshnessMemo:
        """The memo of whether its PDF is outdated (limn.runtime.documents.Doc.freshness)."""
        ...

    @property
    def watches_files(self) -> bool:
        """The watch re-renders its pages when its file changes (limn.runtime.documents.Doc.watches_files)."""
        ...

    @property
    def renders_in_browser(self) -> bool:
        """The viewer draws it from its source: it has no PDF and no page images, so startup builds nothing for it
        (limn.runtime.documents.Doc.renders_in_browser)."""
        ...

    @property
    def lock(self) -> threading.Lock:
        """Held for the whole of one build of this document."""
        ...

    @property
    def builds_lock(self) -> threading.Lock:
        """Guards the read-modify-write of builds.json."""
        ...

    @property
    def holds_lock(self) -> threading.Lock:
        """Guards the read-modify-write of holds.json and the page-directory retention decided under it
        (limn.builds.hold_store)."""
        ...

    @property
    def mcache(self) -> list[object]:
        """The src_mtime memo: [key, value, measured-at]."""
        ...

    @property
    def mcache_lock(self) -> threading.Lock:
        """Guards this document's src_mtime memo without serializing other documents."""
        ...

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
    copies or scans the manuscript. dpi is the page-image resolution, timeout the latexmk limit in seconds. sealed is a
    run whose manuscript must reach nothing but its own build copy (docs/handbook/build-sync.md §봉인한 빌드)."""

    state: Path
    dpi: int
    timeout: int
    remember_geometry: Callable[[Path, bytes], None] | None = None
    sealed: bool = False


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


def state_update(D: BuildDoc, **kw: object) -> None:
    """Merge kw into the document's build state under its lock."""
    with D.bstate_lock:
        D.bstate.update(kw)


def render_progress(state: object, phase: object, drawn: object) -> object:
    """GET /api/build `progress` from a build state's state, phase and render count: {"done", "total"} - page images
    written of the PDF's pages - while a running build is in its page render and has counted its pages; None otherwise
    (docs/handbook/build-sync.md §진행 폴링). A TeX pass, the copy and the pull have no honest share (how many passes
    latexmk will run is not known ahead), a render has none until pdfinfo has counted the pages, and a finished build
    is not in progress - so a count an earlier render left in the state never shows. Pure."""
    return drawn if state == "running" and phase == "render" else None


def state_snapshot(D: BuildDoc) -> Json:
    """The shape GET /api/build returns. If a build is running, elapsed_s is re-measured against the current time.
    The render's count of pages drawn (the state's "drawn", a PagesDrawn as JSON) is answered as `progress`, {done, total}
    while a running build renders and null otherwise (render_progress).
    If the in-memory build time is absent, try the on-disk marker."""
    with D.bstate_lock:
        d = dict(D.bstate)
    t0 = d.pop("start_ts", None)
    d["progress"] = render_progress(d.get("state"), d.get("phase"), d.pop("drawn", None))
    if d.get("state") == "running" and is_num(t0):
        d["elapsed_s"] = round(time.time() - t0, 1)
    else:
        d["elapsed_s"] = d.get("elapsed_s") or 0.0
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
        return D.bstate.get("state") == "fail"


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


def read_built_src_mtime(D: BuildDoc) -> float | None:
    """The src_mtime of the manuscript D's current page images were built from (built_src_mtime.txt), or None if unknown:
    a number no answer can carry (nan, 1e400) is no time."""
    try:
        stamp = float((D.dir / "built_src_mtime.txt").read_text().strip())
    except (OSError, ValueError):
        return None
    return stamp if isfinite(stamp) else None
