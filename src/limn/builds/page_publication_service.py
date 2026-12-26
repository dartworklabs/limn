"""The page folder of one build: its PDF staged and drawn, put on screen in one step, and the commit it stands for."""

import contextlib
import hashlib
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import TypeAlias

from limn.builds import build_history_store, document_store, hold_store, page_folder_store
from limn.builds.build_history_parse import PAGES_DIR_RE
from limn.builds.document_store import BuildDoc
from limn.builds.file_identity_queries import stat_signature
from limn.builds.page_drawing_service import PART_DIR_RE, draw_pages, drawn_now, render_workers, same_pages
from limn.builds.values import Json, PagesNotRendered
from limn.platform.files import atomic_write, opened_below, settle_tree
from limn.platform.git import run_git

# The --git-pull step of a LaTeX build (the sync capability's checkout, injected by the composition root): entering it
# pulls and gives the pull record; until it is left, no other pull moves the checkout.
Checkout: TypeAlias = Callable[[], AbstractContextManager[Json]]


def _published_head(D: BuildDoc) -> str:
    """The short commit D's manuscript has checked out now, or '-' outside git."""
    try:
        head = run_git(["-C", str(D.src), "rev-parse", "--short", "HEAD"], D.src, 10)
        return head.stdout.strip() or "-"
    except (OSError, subprocess.SubprocessError):
        return "-"


def checked_out_head(D: BuildDoc) -> str:
    """The short commit D's manuscript has checked out now ('-' outside git): what head.txt records when pages are
    published or kept, and what a figure document's startup compares it with (run.command_due_at_startup)."""
    return _published_head(D)


def keep_head(D: BuildDoc, head: str | None = None) -> str:
    """Record that the pages on screen stand for commit head (head.txt; None: the one D's manuscript has checked out
    now), and answer that short commit ('-' outside git): what a build that kept its pages - an unchanged rebuild -
    publishes. A figure build command gives the commit its run started from (limn.builds.figure._import_built)."""
    short = _published_head(D) if head is None else head
    atomic_write(D.dir / "head.txt", short)
    return short


def new_build_name(D: BuildDoc, stamp: str | None = None) -> str:
    """A free page folder name at stamp (default now): pages-<YYYYmmddHHMMSS>, with the first free -<n> suffix when that folder
    exists or the build history still names it - a name is never given to two builds, so a URL that names a build
    always means the same images."""
    used = set(build_history_store.load_builds(D)["by"])
    bid = stamp or time.strftime("%Y%m%d%H%M%S")
    name = "pages-" + bid
    k = 1
    while (D.dir / name).exists() or name in used:
        name = "pages-%s-%d" % (bid, k)
        k += 1
    return name


@dataclass(frozen=True)
class PdfSnapshot:
    """The fingerprint of staged bytes and the version signature of their opened source file."""

    src_hash: str
    signature: str


def _stage_pdf(source: Path, target: Path, below: Path) -> PdfSnapshot:
    """Copy one opened PDF into staging and hash exactly those bytes; propagate read, write or metadata errors.

    source is a regular file named below the folder `below`, and no link below that folder is followed (opened_below).

    The signature is taken from that open descriptor before copying, so an atomic source replacement cannot
    make the captured PDF inherit the replacement's signature. The staged file keeps the opened source's
    mode and timestamps; later rendering and publication use only this private copy.
    """
    digest = hashlib.sha256()
    with opened_below(below, source) as opened, os.fdopen(opened, "rb", closefd=False) as original:
        captured = os.fstat(opened)
        with target.open("wb") as staged:
            for chunk in iter(lambda: original.read(1 << 20), b""):
                staged.write(chunk)
                digest.update(chunk)
    target.chmod(stat.S_IMODE(captured.st_mode))
    os.utime(target, ns=(captured.st_atime_ns, captured.st_mtime_ns))
    return PdfSnapshot(digest.hexdigest()[:32], stat_signature(captured))


def render_pages(
    D: BuildDoc,
    pdf: Path,
    extra: list[Path],
    dpi: int,
    workers: int | None = None,
    notes: Mapping[str, str] | None = None,
    on_snapshot: Callable[[PdfSnapshot], None] | None = None,
    remember_geometry: Callable[[Path, bytes], None] | None = None,
    beside: Callable[[Path], object] | None = None,
    below: Path | None = None,
) -> Path | PagesNotRendered:
    """Stage one immutable PDF input, render its pages and publish it with companions and notes.

    The PDF is a regular file, not a link; with `below`, a folder above it, no folder between the two is one either.

    The PDF is copied into the hidden folder before pdfinfo and every page worker open that same copy. Extra
    companions (SyncTeX, .aux, a figure map) and notes (text files by name: recipe.json, the source record
    source.json) join it before publication, and so does what `beside` writes into the hidden folder it is given: it runs
    on a thread of its own while the pages are drawn, and what it raises is raised here. on_snapshot, when supplied, receives the staged fingerprint and opened-source signature.
    D's build state turns to phase render with no count, then holds the count of pages drawn (draw_pages) as
    JSON under "drawn"; state_snapshot answers it as `progress` while the build runs (document_store.render_progress).
    A page that shows what a page of the last render showed keeps that image (D.drawn, page_drawing_service.same_pages).
    The others are drawn in parallel (draw_pages, at most `workers` at once, render_workers() by default) into a hidden
    folder (.<name>.part) that no client can name; only when every page and companion is in place does it get its
    pages-<build> name, in one rename. The screen keeps showing the old directory until commit_pages. Returns the new
    directory, or why there is none: render (a page could not be drawn; detail names it) or pdf_copy (the PDF or a
    companion could not be stored). The half-made folder is removed even when an unexpected error propagates.
    A half-made folder a killed process left is cleared first."""
    D.dir.mkdir(parents=True, exist_ok=True)
    for d in D.dir.iterdir():
        if d.is_dir() and PART_DIR_RE.fullmatch(d.name):
            shutil.rmtree(d, ignore_errors=True)
    name = new_build_name(D)
    part = D.dir / ("." + name + ".part")
    part.mkdir(parents=True)
    try:
        document_store.state_update(D, phase="render", drawn=None)
        staged_pdf = part / D.pdf_name
        try:
            snapshot = _stage_pdf(pdf, staged_pdf, pdf.parent if below is None else below)
        except OSError as e:
            return PagesNotRendered("pdf_copy", str(e))
        if on_snapshot is not None:
            on_snapshot(snapshot)
        reports: list[bytes] = []
        try:
            now = drawn_now(staged_pdf, name, dpi)
        except OSError as e:
            return PagesNotRendered("pdf_copy", str(e))
        with ThreadPoolExecutor(max_workers=1) as aside:
            written = None if beside is None else aside.submit(beside, part)
            why = draw_pages(
                staged_pdf,
                part,
                dpi,
                render_workers() if workers is None else workers,
                lambda c: document_store.state_update(D, drawn=asdict(c)),
                reports.append if remember_geometry is not None else None,
                same_pages(now, D.drawn.last, D.dir),
            )
        if written is not None:
            written.result()
        if why is not None:
            return PagesNotRendered("render", why)
        try:
            for f in extra:
                shutil.copy2(f, part / f.name)
            for note, text in (notes or {}).items():
                (part / note).write_text(text, encoding="utf-8")
        except OSError as e:
            return PagesNotRendered("pdf_copy", str(e))
        newdir = D.dir / name
        try:
            settle_tree(part)  # pages.cur will outlive a loss of power, so what it names must too (commit_pages)
            os.rename(part, newdir)
        except OSError as e:
            return PagesNotRendered("render", "page folder not published: %s" % e)
        D.drawn.last = now
        if reports and remember_geometry is not None:
            remember_geometry(newdir / D.pdf_name, reports[0])
        return newdir
    finally:
        shutil.rmtree(part, ignore_errors=True)


def commit_pages(D: BuildDoc, newdir: Path, on_swap: Callable[[], None] | None = None, head: str | None = None) -> str:
    """Swaps the pointer to the new page directory in one shot (atomically), keeps only current+previous, and writes built_at/head. head is the short hash.

    head.txt names head when it is given - a figure build command's pages stand for the commit its run started from
    (limn.builds.figure._import_built), even when a pull moved HEAD meanwhile - else the commit checked out now.

    Any other page directory is deleted unless it is held and unexpired (limn.builds.hold_store): a held one is slimmed
    instead (page_folder_store.slim_pages - its page images go, its PDF, SyncTeX, recorder files and source record stay), so a
    pick against it still resolves. A slimmed directory is never the current one (the pointer only ever names newdir) nor the
    previous one (build_history_store.previous_pages skips it).

    on_swap, when given, is called once, right after the pointer names the new directory and before anything else is
    done (the removal of old directories and the call to git can take seconds): the caller's caches that depend on the
    page on screen are dropped there."""
    prev = document_store.published_pages(D).name  # retain the previous folder even when startup withheld it
    atomic_write(D.dir / "pages.cur", newdir.name)  # a single atomic swap
    if on_swap is not None:
        on_swap()
    # under the holds lock, so a hold set meanwhile either sees its directory gone or is seen here
    # (hold_store.retention)
    with hold_store.retention(D) as held:
        for d in D.dir.iterdir():  # keep only current and previous, and slim what is held
            if d.is_dir() and PAGES_DIR_RE.fullmatch(d.name) and d.name not in (newdir.name, prev):
                if d.name in held:
                    with contextlib.suppress(OSError):
                        page_folder_store.slim_pages(d)
                else:
                    shutil.rmtree(d, ignore_errors=True)
    atomic_write(D.dir / "built_at.txt", datetime.now().astimezone().isoformat(timespec="seconds"))
    head_short = _published_head(D) if head is None else head
    atomic_write(D.dir / "head.txt", head_short)
    return head_short
