"""The 'build' of a view-only PDF document: its signature, and its pages drawn again when the file changes."""

import contextlib
import time
from collections.abc import Callable

from limn.builds import source_parse, source_scan_queries
from limn.builds.document_store import BuildConfig, BuildDoc, Doc
from limn.builds.file_identity_queries import stat_signature
from limn.builds.page_publication_service import PdfSnapshot, commit_pages, render_pages
from limn.builds.values import BuildAborted, BuildBusy, BuildFailed, BuildOk, BuildStarted, PagesNotRendered
from limn.platform.files import atomic_write, stat_below


def pdf_signature(D: BuildDoc) -> str | None:
    """stat_signature ("<mtime_ns>:<size>:<inode>") of view-only document D's PDF, or None when it cannot be read
    (missing). The document is the file registered at startup: a link that came in its place, or in a folder's on the way
    to it, leads to another file and counts as missing. pdf_sig.txt holds it as of the last render, and a value in the older "<mtime_ns>:<size>" format differs
    from every new one, so the first watch pass after an upgrade renders each view-only PDF once more."""
    try:
        return stat_signature(stat_below(D.registered_manuscript, D.registered_main))
    except OSError:
        return None


def render_pdf_doc(D: BuildDoc, cfg: BuildConfig) -> BuildOk | BuildFailed | BuildAborted:
    """The 'build' of view-only document D - renders its PDF into page images at cfg.dpi. No LaTeX, SyncTeX, or pull.
    Its fingerprint and recorded signature identify the staged input: page counting, every page renderer and the
    published companion use that same PDF even when the source advances. The signature is recorded (pdf_sig.txt)
    after a render, successful or not, so a failed version is retried only when the source changes. A missing PDF
    is BuildAborted pdf_missing naming it; a staging failure is BuildFailed pdf_copy and leaves the old pages."""
    t0 = time.time()
    sig = pdf_signature(D)
    if sig is None:
        return BuildAborted("pdf_missing", str(D.main))
    snapshot: PdfSnapshot | None = None

    def captured(value: PdfSnapshot) -> None:
        """Retain only facts from the PDF copy this render actually captured, its fingerprint bound to D's registration."""
        nonlocal snapshot
        snapshot = PdfSnapshot(
            source_parse.bind_registration(source_scan_queries.registration(D), value.src_hash), value.signature
        )

    newdir = render_pages(
        D,
        D.registered_main,
        [],
        cfg.dpi,
        on_snapshot=captured,
        remember_geometry=cfg.remember_geometry,
        below=D.registered_manuscript,
    )
    src_hash = None if snapshot is None else snapshot.src_hash
    if snapshot is not None:
        sig = snapshot.signature
    if isinstance(newdir, PagesNotRendered):
        failed = BuildFailed(newdir.kind, newdir.detail, None, [], round(time.time() - t0, 1), None, None, src_hash)
        # never retries the same file every 3 seconds - re-renders only when the file changes
        with contextlib.suppress(OSError):
            atomic_write(D.dir / "pdf_sig.txt", sig)
        return failed
    head = commit_pages(D, newdir)
    with contextlib.suppress(OSError):
        atomic_write(D.dir / "pdf_sig.txt", sig)
    return BuildOk(
        "", round(time.time() - t0, 1), None, None, src_hash, head, newdir.name, len(list(newdir.glob("page-*.png")))
    )


def pdf_changed(D: BuildDoc) -> bool:
    """Has view-only document D's PDF changed since its page images were last rendered (or have they never been
    rendered)? An unreadable signature counts as absent. False when the PDF is missing."""
    sig = pdf_signature(D)
    if sig is None:
        return False
    try:
        done = (D.dir / "pdf_sig.txt").read_text().strip()
    except (OSError, UnicodeDecodeError):
        done = ""
    return sig != done


def refresh_pdf_doc(D: Doc, start: Callable[[Doc], BuildStarted | BuildBusy]) -> bool:
    """If watched document D's PDF changed (pdf_changed), start its tracked re-render with `start` (the composition
    root's background build). True when a render started; False for a document the watch does not follow (not
    D.watches_files), an unchanged or missing PDF, or a render already running (start answered BuildBusy)."""
    if not D.watches_files or not pdf_changed(D):
        return False
    return isinstance(start(D), BuildStarted)
