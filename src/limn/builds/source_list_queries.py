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
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from limn.builds import typst_parse
from limn.builds.build_inputs_queries import NO_INPUTS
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
LISTED_EXTS = frozenset(SRC_MTIME_EXTS + TYPST_EXTS)
FOLDER_SETTLED_NS = 2_000_000_000  # a folder changed no longer ago may change again within one tick of its clock
FOLDER_KEPT_S = (
    60.0  # a folder is read again after this long whatever its times say: some network disks keep them badly
)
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
    D: BuildDoc, root: Path, state_dir: Path, reads: frozenset[str] = NO_INPUTS, keep_apart: bool = False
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
    what every LaTeX document on that root, or every Typst one, chooses its own from. began is when the walk began, on
    the wall clock."""

    root: Path
    files: tuple[tuple[float, tuple[str, ...]], ...]
    began: float

    def newest(self, D: BuildDoc, reads: frozenset[str]) -> float:
        """The newest mtime of D's own files (iter_sources with the same reads); 0.0 when it has none."""
        main_pdf = (*D.main_rel.parent.parts, D.pdf_name)
        return next(
            (
                at
                for at, parts in self.files
                if parts != main_pdf
                and not set_apart(D.apart, parts, reads)
                and not (D.has_line_map and not typst_parse.valid_name("/".join(parts)))
            ),
            0.0,
        )


@dataclass(frozen=True)
class _Folder:
    """The names in one folder that a walk goes on with: its folders, and its plain files with a suffix of LISTED_EXTS.
    They hold until `until` on the steady clock while the folder still bears `mark`."""

    mark: tuple[int, int, int, int]
    until: float
    folders: tuple[str, ...]
    files: tuple[str, ...]


class KeptFolders:
    """The names in the folders that the manuscript watch walks, kept from one round to the next: a folder's own times
    move whenever a name in it comes, goes or is replaced, so a round reads only the folders that changed and asks the
    manuscript files for their times. Without it a paper beside 20,000 files of data has them all listed every second.
    Used by the thread of the watch alone."""

    def __init__(self) -> None:
        """No folder is known yet."""
        self._now: dict[str, _Folder] = {}
        self._before: dict[str, _Folder] = {}

    def next_round(self) -> None:
        """A round begins: a folder that the last one did not come to is forgotten."""
        self._before, self._now = self._now, {}

    def names(self, folder: str) -> _Folder:
        """The names in folder now. Raises OSError when it cannot be read."""
        st = os.stat(folder)
        mark = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)
        kept = self._now.get(folder) or self._before.get(folder)
        now = time.monotonic()
        if kept is None or kept.mark != mark or now >= kept.until:
            settled = max(st.st_mtime_ns, st.st_ctime_ns) + FOLDER_SETTLED_NS <= time.time_ns()
            folders: list[str] = []
            files: list[str] = []
            for e in os.scandir(folder):
                if e.is_dir(follow_symlinks=False):
                    folders.append(e.name)
                elif os.path.splitext(e.name)[1].lower() in LISTED_EXTS and e.is_file(follow_symlinks=False):
                    files.append(e.name)
            kept = _Folder(mark, now + FOLDER_KEPT_S if settled else now, tuple(folders), tuple(files))
        self._now[folder] = kept
        return kept


def _kept_walk(
    root: Path, state_dir: Path, extensions: tuple[str, ...], kept: KeptFolders
) -> Iterator[tuple[tuple[str, ...], os.stat_result]]:
    """The files with these extensions below root that iter_sources has for some document, by their path in parts, each
    with its times now. The names in the folders are the kept ones."""
    state_in_root = state_in_source(root, state_dir)
    folders: list[tuple[str, tuple[str, ...]]] = [(str(root), ())]
    while folders:
        folder, above = folders.pop()
        try:
            names = kept.names(folder)
        except OSError:
            continue
        folders += [
            (os.path.join(folder, name), (*above, name))
            for name in names.folders
            if not _excluded_dir(name) and (*above, name) not in state_in_root
        ]
        for name in names.files:
            if os.path.splitext(name)[1].lower() in extensions and not is_lock_file(name):
                with contextlib.suppress(OSError):
                    yield (*above, name), os.stat(os.path.join(folder, name), follow_symlinks=False)


def list_sources(
    root: Path,
    state_dir: Path,
    began: float,
    extensions: tuple[str, ...] = SRC_MTIME_EXTS,
    kept: KeptFolders | None = None,
) -> SourceListing:
    """Walk root once for all the documents built from it whose files have these extensions (SRC_MTIME_EXTS for LaTeX,
    TYPST_EXTS for Typst): the files iter_sources has for any of them. kept holds what earlier walks read."""
    walk = _kept_walk(root, state_dir, extensions, KeptFolders() if kept is None else kept)
    return SourceListing(root, tuple(sorted(((st.st_mtime, parts) for parts, st in walk), reverse=True)), began)


def snapshot_stats(D: BuildDoc, state_dir: Path, kept: KeptFolders | None = None) -> dict[str, os.stat_result]:
    """The files a snapshot of D, a document with a line map, would take now, by path ('a/b.typ'), with their stats.
    With kept the names in the folders of a Typst document come from there, so that a watch which asks every second
    lists no folder that stayed as it was."""
    if kept is None or D.numbers_paragraphs:
        entries = iter_sources(D, D.src, state_dir, keep_apart=True)
        return {name: entry.stat(follow_symlinks=False) for name, entry in entries}
    main_pdf = (*D.main_rel.parent.parts, D.pdf_name)
    found = {"/".join(parts): st for parts, st in _kept_walk(D.src, state_dir, TYPST_EXTS, kept) if parts != main_pdf}
    return {name: st for name, st in found.items() if typst_parse.valid_name(name)}
