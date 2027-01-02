"""Request-local source and build facts for a selected runtime document."""

from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

from limn.builds import build_history_parse, document_store, page_folder_store, published_maps
from limn.builds.figure_map import FigureMap, MapRejected
from limn.platform.files import ManuscriptFile, tex_lines
from limn.runtime.documents import Doc


def _read_sizes(_doc: Doc, pdir: Path, dpi: int) -> list[tuple[float, float]]:
    """The page sizes of pdir read from the disk now (limn.builds.page_folder_store.page_sizes): a DocumentFacts given no memory
    of them."""
    return [(page["pt_w"], page["pt_h"]) for page in page_folder_store.page_sizes(pdir, dpi)]


class DocumentFacts:
    """limn.web.parse.DocumentFacts for document D: what the location parsers read from this machine's disk - the
    manuscript tree root and the state folder the tree never includes, a file's lines, the pages of a build of D
    (sized at dpi). The composition root makes one per
    request (server.document_facts); every method answers for the time of its call."""

    def __init__(
        self,
        D: Doc,
        root: Path,
        state: Path,
        dpi: int,
        figure_map: Callable[[Doc, str], FigureMap | MapRejected | None] = published_maps.load_build_map,
        page_sizes: Callable[[Doc, Path, int], list[tuple[float, float]]] = _read_sizes,
    ) -> None:
        """Bind the document, the manuscript root, the state folder and the dpi the page images were rendered at.
        figure_map reads the map of a build of a figure document by page directory name: the composition root hands in
        the run's cache (server.figure_map); the default parses the build's copy on every call.
        page_sizes gives the (width, height) in points of each page of a page directory of D; the composition
        root hands in the run's memory of the pages on screen (PageFolderCache.sizes), so that a request that asks
        several times does not open every page image each time."""
        self._doc: Doc = D
        self._root: Path = root
        self._state: Path = state
        self._dpi: int = dpi
        self._figure_map: Callable[[Doc, str], FigureMap | MapRejected | None] = figure_map
        self._page_sizes: Callable[[Doc, Path, int], list[tuple[float, float]]] = page_sizes

    @property
    def key(self) -> str:
        """The document key."""
        return self._doc.key

    @property
    def has_element_map(self) -> bool:
        """The document is a figure with an element map (Doc.has_element_map): the location parsers keep a pin's el
        only there, and a body without file, lo or hi is a region pin on it."""
        return self._doc.has_element_map

    @property
    def has_line_map(self) -> bool:
        """A Typst selection without a unique source can still be a region."""
        return self._doc.has_line_map

    @property
    def view_only(self) -> bool:
        """True when D's pins are page regions only (Doc.view_only): the parsers refuse file/lo/hi and snippets."""
        return self._doc.view_only

    @property
    def renders_in_browser(self) -> bool:
        """D is drawn by the viewer from its source (Doc.renders_in_browser): it has no pages, so the parsers drop a line
        pin's page, frac and pdf_build there."""
        return self._doc.renders_in_browser

    @property
    def pdf(self) -> Path:
        """The PDF a region pin on D records: a view-only document's own PDF (its main file); for a document with an
        element map, the PDF named by the map of the build on screen (limn.builds.published_maps.build_figure_pdf, the map
        read through the lookup this was made with), or the map file itself before an import has published a loadable
        map."""
        if self._doc.has_element_map:
            named = published_maps.build_figure_pdf(
                self._doc, document_store.cur_pages(self._doc).name, self._figure_map
            )
            if named is not None:
                return named
        return self._doc.main

    @property
    def root(self) -> Path:
        """The manuscript tree."""
        return self._root

    @property
    def state(self) -> Path:
        """The instance's state folder (never part of the tree, limn.platform.files.tree_part)."""
        return self._state

    def lines(self, path: ManuscriptFile) -> list[str]:
        """The file's lines (limn.platform.files.tex_lines: [] when unreadable)."""
        return tex_lines(path)

    def snapshot(self, path: ManuscriptFile) -> tuple[list[str], float]:
        """The file's lines and the mtime they were read at (limn.platform.files.ManuscriptFile.snapshot: ([], 0.0)
        when unreadable)."""
        return path.snapshot()

    def page_count(self, build: str | None) -> int:
        """Pages of build `build` of D, or of the one on screen when it is None or gone (limn.builds.document_store.pages_dir_for).
        A slimmed held build counts the pages it recorded (limn.builds.page_folder_store.page_sizes)."""
        return len(self._page_sizes(self._doc, document_store.pages_dir_for(self._doc, build), self._dpi))

    def current_build(self) -> str:
        """The name of D's page directory on screen."""
        return document_store.cur_pages(self._doc).name

    def valid_build_name(self, value: object) -> TypeGuard[str]:
        """Return whether ``value`` names a page directory."""
        return build_history_parse.valid_build_name(value)

    def pick_pages(self, build: str | None) -> tuple[Path, list[tuple[float, float]]] | None:
        """(page directory, [(width, height) in points]) of build `build` of D - or the one on screen for None - or None
        when it is a page directory of D that is gone. A slimmed held build answers the sizes it recorded
        (limn.builds.page_folder_store.page_sizes): its PDF and SyncTeX are still there."""
        if build is not None and not (self._doc.dir / build).is_dir():
            return None
        pdir = (
            document_store.pages_dir_for(self._doc, build) if build is not None else document_store.cur_pages(self._doc)
        )
        return pdir, self._page_sizes(self._doc, pdir, self._dpi)
