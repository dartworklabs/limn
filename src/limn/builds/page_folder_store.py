"""What a page folder holds of its pages: the images and their sizes, the record that a slimmed folder keeps in their place,
and the memory a run keeps of the folders on screen (PageFolderCache)."""

import contextlib
import json
import os
import shutil
import struct
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

from limn.builds.build_history_parse import valid_build_name
from limn.builds.document_store import BuildDoc, cur_pages
from limn.builds.values import INCH_M
from limn.platform.files import atomic_write
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int

# A held page directory that is neither current nor previous is slimmed instead of deleted
# (page_publication_service.commit_pages, limn.builds.hold_store): its page images go, its PDF, SyncTeX, recorder files,
# source record (limn.builds.built_source) and figure map stay, so POST /api/pick and POST /api/pin still resolve
# against it. SLIM_NAME records the pixel size of every page image it had, written before the images are removed; its
# presence marks the directory as slimmed.
SLIM_NAME = "slim.json"
PNG_SIDE_MAX = 2**31 - 1  # the most pixels a side of a PNG has


class PageRow(TypedDict):
    """A page image as the answers name it: its file name and its size in points."""

    name: str
    pt_w: float
    pt_h: float


class _SlimRow(TypedDict):
    """A page image as SLIM_NAME records it: its file name and its size in pixels."""

    name: str
    w: int
    h: int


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
        sizes: list[_SlimRow] = []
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


def page_sizes(pdir: Path, dpi: int) -> list[PageRow]:
    """The pages of pdir as page_list gives them ({name, pt_w, pt_h}); for a slimmed directory, whatever images it still
    has, the sizes SLIM_NAME recorded, converted at dpi the way page_list converts an image. Used where a request
    resolves against a named build (pick, a pin's page check), never for what the screen shows."""
    if not is_slimmed(pdir):
        return page_list(pdir, dpi)
    sized = _slim_sizes(pdir)
    return FolderPages(len(sized), sized).rows(dpi)


_loads: Callable[[str], object] = json.loads


def _slim_sizes(pdir: Path) -> tuple[tuple[str, int, int], ...]:
    """The (name, width, height in pixels) of the page images a slimmed directory had, as SLIM_NAME records them; without
    those that no PNG has. None for a record that cannot be read."""
    try:
        stored = _loads((pdir / SLIM_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return ()
    rows = stored.get("pages") if is_object(stored) else None
    sized: list[tuple[str, int, int]] = []
    for row in filter(is_object, rows if is_list(rows) else []):
        name, w, h = row.get("name"), row.get("w"), row.get("h")
        if is_text(name) and is_int(w) and is_int(h) and 0 < w <= PNG_SIDE_MAX and 0 < h <= PNG_SIDE_MAX:
            sized.append((name, w, h))
    return tuple(sized)


# The sidecar a build of a book split with \\include publishes in its page folder: the lines of its table of contents,
# which LaTeX leaves in the chapters' .aux files (limn.builds.warm.contents).
CONTENTS_NAME = "contents.txt"


def _png_head(path: Path) -> tuple[int, int, int | None]:
    """(width, height) in pixels from a PNG's IHDR chunk (bytes 16-24) and the dpi it was drawn at, from the pHYs chunk
    right behind it (limn.builds.png_parse.png_from_ppm truncates it to pixels per metre), None without one there.
    Raises OSError when the file cannot be read and struct.error when it is shorter than a PNG header."""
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

    def rows(self, dpi: int) -> list[PageRow]:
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


def page_list(pdir: Path, dpi: int) -> list[PageRow]:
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
    (pages-<14 digits>[-<n>]) is written whole under a hidden name and renamed into place
    (page_publication_service.render_pages), its name is never given to another build
    (page_publication_service.new_build_name), and while it is on screen nothing writes to it. The same rule lets a
    browser keep /pages/<build>/<page> for a year (docs/handbook/api.md). So an entry is what a fresh read of the folder
    would give and a warm cache answers what a cold one does. Sizes are kept in pixels and turned into points at the dpi
    of the images or the one asked for, so the dpi is not part of the key either.

    A read is kept only when all three hold, and is answered either way:

    - the name is a stamped build name. The legacy folder <state>/pages is not: it is no name a rebuild cannot reuse.
    - the read was whole: at least one page name, and every image sized. An image that could not be read may be one
      failed read, which the next request should not inherit.
    - pages.cur still names that build after the read. A page swap during the read may be deleting the folder being
      read (page_publication_service.commit_pages), and half a listing must not be kept as the folder's.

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
