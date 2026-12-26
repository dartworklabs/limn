"""Which files are a document's manuscript: the suffixes, the folders left out, and the files that another document owns.

One source list (iter_sources) feeds the manuscript's mtime (limn.builds.source_mtime_store) and its fingerprint
(limn.builds.source_scan_queries). A LaTeX document leaves out of it the files that another document owns inside its
build root (D.apart) - the figure-set files of a figure document's folder, a view-only PDF, and the main file of another
LaTeX document: that document's re-render or edit is not an edit of this manuscript. Such a file the build on screen
actually read stays in: latexmk's recorder file (<main>.fls) lists what pdflatex opened, and each build keeps its own next
to its pages (limn.builds.latex_build.compile_tex), so the answer needs no field of builds.json
(limn.builds.build_inputs_queries)."""

import contextlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from limn.builds import typst_parse
from limn.builds.document_store import BuildDoc
from limn.platform.files import state_in_source
from limn.platform.lock_files import is_lock_file
from limn.runtime.documents import NO_APART, ApartPaths

# Directories excluded from the build copy (rsync). The manuscript fingerprint and src_mtime use the same
# list - a latexdiff artifact changing must not turn on "manuscript modified" / location re-estimation
# when it isn't part of the build (observed: 17 PDFs under diff/).
BUILD_EXCLUDE_DIRS = ("diff", "diff_temporary")

SRC_TEX_EXTS = (".tex", ".bib", ".sty", ".cls", ".bst")
SRC_FIG_EXTS = (".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg")
TYPST_DATA_EXTS = (".json", ".xml", ".yaml", ".yml", ".toml", ".csv", ".txt", ".cbor")
TYPST_STYLE_EXTS = (".csl", ".wasm", ".tmtheme", ".sublime-syntax")  # what cite, plugin and raw load
TYPST_EXTS = (".typ", ".bib", ".webp", ".gif") + SRC_FIG_EXTS + TYPST_DATA_EXTS + TYPST_STYLE_EXTS
FONT_EXTS = (".ttf", ".otf", ".ttc")  # the fonts a HWP or Word document brings in fonts/
SRC_MTIME_EXTS = SRC_TEX_EXTS + SRC_FIG_EXTS
# Build artifact directories (in case the state directory is placed inside the manuscript) + directories the build rsync excludes.
BUILD_OUTDIRS = ("build", "out") + BUILD_EXCLUDE_DIRS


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
