"""Whether the published pages still stand for the manuscript.

Judged from the recipe their folder holds: outdated for a manuscript that changed since, the startup check for pages of
another registration, and the pages a newer Limn draws otherwise."""

import contextlib
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from limn.builds import (
    build_history_store,
    build_inputs_queries,
    document_store,
    page_folder_store,
    source_list_queries,
    source_parse,
    source_scan_queries,
    warm,
)
from limn.builds.build_history_parse import publication_matches, published_for
from limn.builds.cold_recipe import KPSEWHICH_S, cold_digest, cold_digests, manuscript_cold_digest
from limn.builds.document_store import BuildConfig, BuildDoc
from limn.builds.file_identity_queries import file_digest, signature, small_regular, stat_token
from limn.builds.latexmk_service import magic_mode
from limn.builds.page_publication_service import new_build_name
from limn.builds.run_reads import (
    changed_after,
    files_there,
    new_files,
    reads_digest,
    sought_files,
    text_names,
    texts_of,
)
from limn.builds.tex_container_service import runs_in_container
from limn.platform import tex_names
from limn.platform.files import atomic_write
from limn.platform.json_parse import is_object
from limn.platform.pdf import Box, page_report, special_pages
from limn.runtime.documents import Doc as Manuscript, FileStamp, KeptFile


def latex_tools(D: BuildDoc, outside: Iterable[str]) -> bytes:
    """A signature of what compiles D on this machine now, besides its own files: the rc files and tools of the cold
    digest as D's last copy chose them, the lists TeX looks its files up in (ls-R, which installing a package writes
    anew), and the files outside the manuscript named in `outside`. Runs kpsewhich when there is one and latexmk runs on
    this machine: the files of a container are those of its image, which the cold digest knows."""
    lists: list[str] = []
    if not runs_in_container("latexmk"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            found = subprocess.run(["kpsewhich", "-all", "ls-R"], capture_output=True, timeout=KPSEWHICH_S, check=False)
            lists = os.fsdecode(found.stdout).split("\n")
    digest = hashlib.sha256(cold_digest(D, [], magic_mode(D)).encode())
    for name in (*lists, *sorted(outside)):
        digest.update(os.fsencode(name) + b"\0" + (stat_token(name) or b"-") + b"\0")
    return digest.digest()


SETTLED_S = 2.0  # a file changed less than this long ago is read again: a second save may leave the same stamp


def _stamp(f: Path) -> FileStamp | None:
    """What changes whenever the file f leads to is written or replaced; None when there is no plain file."""
    try:
        st = os.stat(f)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) if stat.S_ISREG(st.st_mode) else None


def _kept_file(D: BuildDoc, f: Path) -> KeptFile | None:
    """The digest of f and the names of files it asks for, read only when its stamp changed (D.freshness); None when it
    cannot be read."""
    stamp = _stamp(f)
    if stamp is None:
        return None
    kept = D.freshness.file(str(f))
    if kept is not None and kept.stamp == stamp:
        return kept
    digest = file_digest(f)
    if digest is None:
        return None
    now = KeptFile(stamp, digest, text_names(f) if f.name.lower().endswith(tex_names.TEXT_SUFFIXES) else None)
    if abs(time.time() - stamp[4] / 1e9) > SETTLED_S and _stamp(f) == stamp:
        D.freshness.keep_file(str(f), now)
    return now


def _files_came(D: BuildDoc, pages: Path, reads: warm.Reads, unread: warm.FilesThere | None) -> bool | None:
    """Is there a file in the manuscript now that the build of `pages` would have read, had it been there? That build
    recorded which of them it saw (unread). Without the record - the pages are an older Limn's - the files that changed
    since the pages were made count. None when there are too many to look for."""
    kept = (_kept_file(D, D.src / rel) for rel in texts_of(reads))
    texts = tuple(None if file is None else file.names for file in kept)
    wanted = D.freshness.sought(pages.name, texts, lambda: sought_files(D, reads, texts))
    if wanted is None:
        return None
    there = files_there(D.src, wanted)
    if unread is not None:
        return bool(new_files(unread, there))
    try:
        made = (pages / warm.RECIPE_NAME).stat().st_ctime_ns
    except OSError:
        return True
    return any(changed_after(str(D.src / rel), made) for rel in there)


def outdated(D: BuildDoc, pages: Path) -> bool | None:
    """Does the manuscript of D differ now, in anything the build of page folder `pages` read, from what that build
    read (docs/handbook/build-sync.md §원고 변화 감지)? None when that build does not say what it read, or asks for more
    files than are looked for.

    The build left one digest of its reads (warm.reads_digest) and one of how latexmk ran; both are made again over the
    manuscript itself. So a deleted, renamed or replaced file counts whatever time it bears, and a file no build read
    does not. Then the files are asked for that TeX would have found first. The build copy is not asked: it may be a
    later build's, one that failed, was ended or is under way.

    A Typst, HWP or Word build makes no such record; this process remembers what the pages were made from."""
    if D.has_line_map:
        made = D.freshness.made_from(pages.name)
        return None if made is None else _mapped_outdated(D, made)
    if not (pages / (D.main.stem + ".fls")).is_file():
        return None
    stored = stored_recipe(pages)
    if stored is None or stored.reads is None:
        return None
    reads = stored.reads

    def digest(f: Path) -> bytes | None:
        """The digest of f's bytes."""
        kept = _kept_file(D, f)
        return None if kept is None else kept.digest

    D.freshness.keep_only({str(D.src / rel) for rel in reads.inside})
    if reads_digest(D.src, reads, digest=digest) != stored.digest:
        return True
    if warm.goes_cold(stored, manuscript_cold_digest(D, stored.styles)):
        return True
    return _files_came(D, pages, reads, stored.unread)


def _mapped_outdated(D: BuildDoc, made: Mapping[str, bytes]) -> bool:
    """Does the manuscript of a Typst, HWP or Word document hold other files now than `made`, those its pages were made
    from? A snapshot takes no file through a link, so one that became a link counts as gone. HWP and Word read all the
    files there are for them, so a font that came counts; Typst has no way to ask for a file that may be missing."""
    if D.numbers_paragraphs and set(made) != {
        name for name, _entry in source_list_queries.iter_sources(D, D.src, D.dir)
    }:
        return True
    root = os.path.realpath(D.src)
    D.freshness.keep_only({str(D.src / name) for name in made})
    for name, digest in made.items():
        kept = _kept_file(D, D.src / name)
        if kept is None or kept.digest != digest or os.path.realpath(D.src / name) != os.path.join(root, name):
            return True
    return False


RECIPE_CAP = (
    2 * build_inputs_queries.RECORDER_MAX_BYTES
)  # it names the files of a recorder file, and of the bibliography's tools


def stored_recipe(folder: Path) -> warm.Recipe | None:
    """The recipe a page folder holds, or None when it has none, it is not a small plain file, or it is no recipe
    (warm.parsed_recipe)."""
    data = small_regular(folder / warm.RECIPE_NAME, RECIPE_CAP)
    return None if data is None else warm.parsed_recipe(data)


@dataclass(frozen=True)
class RegisteredPages:
    """The published pages were made from the registered source, or there are none to judge: startup shows what there
    is, and --no-build keeps it."""

    restated: str | None = None
    """The digest to record for these pages when the one they hold does not name this registration (an older Limn's, or
    the same PDF's under another path). Without it, the next change to the tools or the text would leave the pages
    unattributed until a build succeeds."""


@dataclass(frozen=True)
class OutdatedPages:
    """The published pages were made from the registered source, but something no watch would report changed while the
    server was down: how latexmk runs (an rc file, a tool, a side tool's style), or the text of a Typst manuscript,
    whose watch starts from what it finds. Startup shows them and builds, with --no-build too. An edited LaTeX text
    alone is not this: --no-build leaves it to the person, who sees that the manuscript is newer."""

    restated: str | None = None
    """The digest to record for these pages, as RegisteredPages.restated: an older Limn recorded them, which ran
    latexmk with other switches (latexmk_service.EARLIER_SWITCHES)."""


@dataclass(frozen=True)
class UnattributedPages:
    """Nothing shows that the published pages were made from the registered source: startup withholds them."""


StartupPages: TypeAlias = RegisteredPages | OutdatedPages | UnattributedPages


def _attribute_pages(doc: Manuscript, pages: Path, state: Path) -> StartupPages:
    """Were the pages published in `pages` made from the source doc is registered with now?

    Each build binds the registered root and main file to one digest it records (source_parse.bind_registration): a
    LaTeX build to its recipe's cold digest, a Typst or view-only one to its src_hash in the history. So the answer
    does not depend on what may change while the document stays the same - its text, a half-written PDF, the tools -
    nor on a later failure. A digest recorded before that binding answers only when it can be matched whole: Typst's
    and LaTeX's with nothing changed since, the oldest LaTeX recipe with the last successful build's text as well."""
    history = build_history_store.load_builds(doc)
    registered = source_scan_queries.registration(doc)
    if doc.view_only:
        # Equal bytes are the same document wherever they lie, and all that a digest without a registration can prove.
        if published_for(history, pages.name, registered):
            return RegisteredPages()
        digest = file_digest(doc.main)
        if digest is None or digest != file_digest(pages / doc.pdf_name):
            return UnattributedPages()
        return RegisteredPages(source_parse.bind_registration(registered, digest.hex()[:32]))
    main = doc.main_rel.as_posix()
    if doc.has_line_map:
        if main not in build_inputs_queries.build_reads(doc, pages.name):
            return UnattributedPages()
        # One scan for both forms: an edit saved between two would be recorded as what the pages show.
        scan = source_scan_queries.scan_sources(doc, doc.src, state, build_inputs_queries.build_inputs(doc))
        bound = source_scan_queries.fingerprint_of(scan, mapped=doc)
        if publication_matches(history, pages.name, bound):
            return RegisteredPages()
        # Only Typst builds were recorded before the binding.
        mixed = source_scan_queries.mixed_typst_fingerprint(doc, scan) if doc.uses_typst else None
        if mixed is not None and publication_matches(history, pages.name, mixed):
            return RegisteredPages(bound)
        return OutdatedPages() if published_for(history, pages.name, registered) else UnattributedPages()
    stored = stored_recipe(pages)
    if stored is None or stored.main != main:
        return UnattributedPages()
    cold = stored.cold
    now = cold_digests(doc, stored.styles, magic_mode(doc))
    if cold == now.bound:
        return RegisteredPages()
    if cold == now.mixed:
        return OutdatedPages(now.earlier)
    if source_parse.names_registration(cold, registered):
        return OutdatedPages()
    if cold == now.pathless and warm.keeps_pages(history, pages.name, source_scan_queries.doc_fingerprint(doc, state)):
        return OutdatedPages(now.earlier)
    return UnattributedPages()


def must_build(shown: StartupPages) -> bool:
    """Whether startup builds these pages anew with --no-build too, although it shows them (OutdatedPages)."""
    match shown:
        case OutdatedPages():
            return True
        case RegisteredPages() | UnattributedPages():
            return False


def restate_publication(doc: Manuscript, shown: StartupPages) -> None:
    """Record the digest check_startup_publication proved for the pages on screen (`restated` of its answer) where a
    build of doc records its own: the LaTeX recipe's cold digest in the page folder, any other document's src_hash in
    the history. Call it once seed_builds has put the build in the history, which may have been lost. A failed write
    only warns; the pages are shown either way."""
    match shown:
        case RegisteredPages(restated=str() as digest) | OutdatedPages(restated=str() as digest):
            pages = document_store.published_pages(doc)
        case RegisteredPages() | OutdatedPages() | UnattributedPages():
            return
    try:
        if doc.view_only or doc.has_line_map:
            build_history_store.restate_fingerprint(doc, pages.name, digest)
            return
        _restate_recipe(pages, "cold", digest)
    except (OSError, ValueError) as e:  # ValueError: a name or a damaged field that UTF-8 cannot hold
        print("warning: failed to restate the build on screen: %s" % e, file=sys.stderr)


_loads: Callable[[bytes], object] = json.loads


def _restate_recipe(pages: Path, field: str, value: str | None) -> None:
    """Write value in one field of the recipe page folder pages holds; without a recipe there is nothing to write."""
    raw = small_regular(pages / warm.RECIPE_NAME, RECIPE_CAP)
    try:
        stored = None if raw is None else _loads(raw)
    except (ValueError, RecursionError):
        return
    if is_object(stored):
        atomic_write(pages / warm.RECIPE_NAME, json.dumps({**stored, field: value}, ensure_ascii=False))


_PAGE_IMAGE = re.compile(r"page-([0-9]+)\.png")


def shows_whole_papers(D: BuildDoc, cfg: BuildConfig) -> bool:
    """Whether a page image on screen shows the whole paper of a page of which a viewer shows a part (its CropBox), as
    Limn drew every page up to 0.5.2. Coordinates are measured on that part, so drags and marks miss on such an image.

    The image's own size tells, beside the boxes pdfinfo reads in the PDF published with it: nothing recorded says by
    which rule it was drawn. Asked once, at startup - only another run can have drawn it - and the report is handed on
    (cfg.remember_geometry), so the first drag on these pages need not ask for it. False when it cannot be told: no
    such PDF or no pdfinfo."""
    pages = document_store.cur_pages(D)
    pdf = pages / D.pdf_name
    if not pdf.is_file():
        return False
    try:
        done = page_report(pdf, 10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if done.returncode != 0:
        return False
    if cfg.remember_geometry is not None:
        cfg.remember_geometry(pdf, done.stdout)
    cropped = {page: boxes for page, boxes in special_pages(done.stdout).items() if boxes.cropped}
    if not cropped:
        return False
    images = page_folder_store.read_folder_pages(pages)
    dpi = images.dpi or cfg.dpi
    for name, width, height in images.sized:
        image = _PAGE_IMAGE.fullmatch(name)
        boxes = cropped.get(int(image[1])) if image else None
        if boxes is not None:
            sides = (height, width) if boxes.turn in (90, 270) else (width, height)
            if _drawn_at(boxes.paper, sides, dpi) and not _drawn_at(boxes.shown, sides, dpi):
                return True
    return False


def _drawn_at(box: Box, sides: tuple[int, int], dpi: int) -> bool:
    """Whether an image of this many pixels a side shows box at dpi. pdftoppm rounds a side up to whole pixels, and
    pdfinfo prints the box to a hundredth of a point."""
    left, bottom, right, top = box
    points = (right - left, top - bottom)
    return all(abs(side - length * dpi / 72) < 1.5 for side, length in zip(sides, points, strict=True))


def forget_drawing(D: BuildDoc) -> None:
    """Make the next build of D, a LaTeX document or a view-only PDF, draw its pages although D did not change: the
    recipe of the pages on screen no longer names a resolution (warm.recipe_matches), so the PDF latexmk finds up to
    date is drawn again, and no PDF counts as drawn (pdf_changed). Typst draws at every build. An older Limn reads
    either as pages to make again. A failed write only warns: the old pages stay."""
    try:
        if D.watches_files:
            (D.dir / "pdf_sig.txt").unlink(missing_ok=True)
        else:
            _restate_recipe(document_store.cur_pages(D), "dpi", None)
    except (OSError, ValueError) as e:
        print("warning: the pages on screen are not drawn again: %s" % e, file=sys.stderr)


def check_startup_publication(
    doc: Manuscript, state: Path, *, figure_matches: Callable[[BuildDoc, Path], bool]
) -> StartupPages:
    """Before seeding history or starting a build, withhold a different registration's pages for this run, and say
    what the pages on screen are. The caller records what was proved (restate_publication).

    The figure importer checks its published map and PDF together. A failed replacement leaves the old
    publication intact for a restart with the old settings. The unversioned
    pages/ of an original single-document instance has no recipe and keeps its existing migration path."""
    pages = document_store.published_pages(doc)
    if not pages.is_dir() or (doc.legacy and pages.name == "pages"):
        return RegisteredPages()
    found: StartupPages = UnattributedPages()
    try:
        if signature(pages / doc.pdf_name) is not None:
            if not doc.has_element_map:
                found = _attribute_pages(doc, pages, state)
            elif figure_matches(doc, pages):
                found = RegisteredPages()
    except (OSError, ValueError):
        pass  # The old publication cannot be attributed to this registration.
    if found == UnattributedPages():
        # Normally the empty legacy path means "no pages". If a previous generation still occupies it, choose an
        # unused name whose zero timestamp can never collide with a publication. No directory is created.
        empty = doc.dir / "pages"
        if empty.exists():
            empty = doc.dir / new_build_name(doc, "00000000000000")
        doc.withheld_pages = (pages.name, empty)
    return found
