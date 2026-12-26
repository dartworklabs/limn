"""Request-local source and build facts for a selected runtime document."""

from collections.abc import Callable
from pathlib import Path

from limn.builds import artifacts
from limn.builds.figure_map import FigureMap, MapRejected
from limn.builds.values import Json
from limn.platform.files import ManuscriptFile, tex_lines
from limn.runtime.documents import Doc


class DocumentFacts:
    """limn.web.parse.DocumentFacts for document D: what the location parsers read from this machine's disk - the
    manuscript tree root and the state folder the tree never includes, a file's lines, the pages of a build of D
    (sized at dpi). The composition root makes one per
    request (server.document_facts); every method reads at call time."""

    def __init__(
        self,
        D: Doc,
        root: Path,
        state: Path,
        dpi: int,
        figure_map: Callable[[Doc, str], FigureMap | MapRejected | None] = artifacts.load_build_map,
        page_rows: Callable[[Doc, Path, int], list[Json]] = lambda doc, pages, dpi: artifacts.page_sizes(pages, dpi),
    ) -> None:
        """Bind the document, the manuscript root, the state folder and the dpi the page images were rendered at.
        figure_map reads the map of a build of a figure document by page directory name: the composition root hands in
        the run's cache (server.figure_map); the default parses the build's copy on every call. page_rows sizes the pages
        of a page directory (limn.builds.artifacts.page_sizes): the build queries hand in the run's memory of the one on
        screen (BuildQueries.page_rows); the default opens every page image on every call."""
        self._doc, self._root, self._state, self._dpi, self._figure_map = D, root, state, dpi, figure_map
        self._page_rows: Callable[[Doc, Path, int], list[Json]] = page_rows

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
        element map, the PDF named by the map of the build on screen (limn.builds.artifacts.build_figure_pdf, the map
        read through the lookup this was made with), or the map file itself before an import has published a loadable
        map."""
        if self._doc.has_element_map:
            named = artifacts.build_figure_pdf(self._doc, artifacts.cur_pages(self._doc).name, self._figure_map)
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
        """Pages of build `build` of D, or of the build on screen when build is None or gone (limn.builds.artifacts.pages_dir_for).
        A slimmed held build counts the pages it recorded (limn.builds.artifacts.page_sizes)."""
        return len(self._page_rows(self._doc, artifacts.pages_dir_for(self._doc, build), self._dpi))

    def current_build(self) -> str:
        """The name of D's page directory on screen."""
        return artifacts.cur_pages(self._doc).name

    def valid_build_name(self, value: object) -> bool:
        """Return whether ``value`` names a page directory."""
        return artifacts.valid_build_name(value)

    def pick_pages(self, build: str | None) -> tuple[Path, list[tuple[float, float]]] | None:
        """(page directory, [(width, height) in points]) of build `build` of D - or the one on screen for None - or None
        when build is a page directory of D that is gone. A slimmed held build answers the sizes it recorded
        (limn.builds.artifacts.page_sizes): its PDF and SyncTeX are still there."""
        if build is not None and not (self._doc.dir / build).is_dir():
            return None
        pdir = artifacts.pages_dir_for(self._doc, build) if build is not None else artifacts.cur_pages(self._doc)
        return pdir, [(p["pt_w"], p["pt_h"]) for p in self._page_rows(self._doc, pdir, self._dpi)]
