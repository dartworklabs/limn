"""Interpret build storage into consumer answers at the build-owned I/O boundary."""

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path, PurePosixPath

from limn.builds import (
    build_history_store,
    build_inputs_queries,
    built_source,
    document_store,
    freshness_queries,
    mark_store,
    page_folder_store,
    published_maps,
    source_mtime_store,
    typst_parse,
)
from limn.builds.build_history_parse import BuildEntry, content_entries
from limn.builds.contracts import (
    BuildHeading,
    BuiltVersion,
    DocumentBuild,
    DocumentBuildQueries,
    ElementFact,
    ElementFollower,
    ElementPosition,
    ElementSelection,
    EntryMarkComputation,
    EntryMarks,
    Frac,
    LineAnswer,
    LineBoxes,
    LinesHold,
    LineVia,
    MarkBinding,
    MarkBoxes,
    MarkComputation,
    MarkPieces,
    OutlineInput,
    PinBuildQueries,
    PositionHistory,
    Publication,
    References,
    RevisionBuildQueries,
    SelectionUnavailable,
)
from limn.builds.figure_map import (
    FigureMap,
    MapElement,
    MapPage,
    element_kind,
    figure_arrival,
    follow_element,
    ladder_scopes,
    map_source_files,
    pick_element,
)
from limn.builds.line_map_rules import Held, SourceFile, letters_in, lines_at_box
from limn.builds.values import Json
from limn.platform.files import PATH_MAX_CHARS, dot_named, read_below
from limn.platform.json_parse import is_object
from limn.platform.text import FreeText, PageNumber, SourceLine
from limn.runtime.documents import Doc
from limn.web.parse import DocumentFacts

AUX_MAX_BYTES = 4 * 1024 * 1024


def history_pdf(doc: Doc, figure_map: FigureMap) -> Path | None:
    """The PDF figure_map names, as the path whose Git history is figure document doc's PDF: placed lexically from the
    folder doc's map was registered in (doc.registered_main's parent) - '..' parts folded, nothing resolved - and kept
    only when it lies strictly inside doc.registered_src with no dot-named part below it (the manuscript tree's rule,
    limn.platform.files.dot_named). None for an empty, absolute or over-long path or one holding a backslash or a NUL,
    as published_maps.figure_pdf refuses them. figure_pdf, through which the import reads the file, resolves symlinks; this
    asks the filesystem nothing, so a folder replaced by a symlink after startup cannot make another file's commits
    the document's history. Pure."""
    rel = figure_map.pdf
    if not rel or len(rel) > PATH_MAX_CHARS or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    placed = Path(os.path.normpath(doc.registered_main.parent / rel))
    try:
        below = placed.relative_to(doc.registered_src)
    except ValueError:
        return None
    if not below.parts or any(map(dot_named, below.parts)):
        return None
    return placed


def _epoch(value: str | None) -> float | None:
    """Decode a published local/ISO timestamp; malformed or absent stamps remain unknown."""
    if not value or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace(" ", "T", 1))
        return (parsed.astimezone() if parsed.tzinfo is None else parsed).timestamp()
    except ValueError:
        return None


def _same_source(a: BuildEntry, b: BuildEntry) -> bool:
    """Prefer source hashes, falling back to recorded mtimes within the legacy tolerance."""
    hash_a, hash_b = a.get("src_hash"), b.get("src_hash")
    if hash_a and hash_b:
        return hash_a == hash_b
    ma, mb = a.get("src_mtime"), b.get("src_mtime")
    return ma is not None and mb is not None and abs(float(ma) - float(mb)) < 0.01


def position_basis(
    cur: str, history: Mapping[str, BuildEntry], mtime: float | None, built_at: float | None
) -> PositionHistory:
    """Interpret owned history without mutating it. A current build that the history does not have yet shares its source
    with no other: the pages are swapped before mtime (built_src_mtime.txt) and the history follow, so mtime may still
    be the build's before, which would then seem to be the same manuscript."""
    entry = history.get(cur)
    if entry is None:
        return PositionHistory(cur, frozenset() if mtime is None else frozenset({cur}), built_at, mtime)
    recorded = entry.get("src_mtime")
    if mtime is None and recorded is not None:
        mtime = float(recorded)
    exact = frozenset(name for name, other in history.items() if _same_source(other, entry))
    return PositionHistory(cur, exact, built_at, mtime)


def _element(page: MapPage, el: MapElement) -> ElementFact:
    """Detach just the selected identity, source span and display-only implementation span, with the name a person
    reads for each element of its path (root first): its label, else its part, else ""."""
    source = None if el.src is None else (el.src.file, el.src.lo, el.src.hi)
    impl = None if el.impl is None else (el.impl.file, el.impl.lo, el.impl.hi)
    chain = tuple(reversed((el, *page.ancestors(el))))
    return ElementFact(
        el.id,
        tuple(e.id for e in chain),
        el.label or None,
        el.part or None,
        impl,
        el.frac,
        source,
        tuple(e.label or e.part or "" for e in chain),
    )


def select_element(fmap: FigureMap | None, page_no: int, frac: Frac) -> ElementSelection | SelectionUnavailable:
    """Select within an already-owned parsed map; return no graph or unrelated elements."""
    page = fmap.page(page_no) if fmap is not None else None
    if page is None:
        return SelectionUnavailable()
    pick = pick_element(page, frac)
    chosen = pick.chosen
    ladder = tuple(
        (level, _element(page, el)) for level, el in zip(ladder_scopes(pick.ladder), pick.ladder, strict=True)
    )
    return ElementSelection(
        _element(page, chosen),
        element_kind(chosen, chosen.id == page.root().id),
        pick.score,
        ladder,
        pick.fill,
        pick.rival,
    )


def element_follower(fmap: FigureMap | None, pages: int | None = None) -> ElementFollower | None:
    """Bind one published map privately; queries return only the completed element position. pages is how many pages the
    build has (None: not asked). A map can name a page its PDF does not have: an element there is nowhere on screen, so
    it is lost, like one the map does not name."""
    if fmap is None:
        return None

    def follow(identifier: str, page: int, frac: Frac) -> ElementPosition:
        """Follow one stored element without exposing the map or reading any source file."""
        got = follow_element(fmap, identifier, page, frac)
        if pages is not None and got.page is not None and got.page > pages:
            return ElementPosition(None, None, "lost")
        return ElementPosition(got.page, got.frac, got.sync)

    return follow


def no_marks(
    _doc: Doc,
    _file: Path,
    _built: Sequence[str] | None,
    _now: Sequence[str],
    _pdf: Path,
    _pages: Sequence[tuple[float, float]],
    _names: Sequence[str],
    _line_boxes: LineBoxes | None,
    _lines: Callable[[Path], Sequence[str] | None],
) -> MarkBinding:
    """The forward pass of a run whose composition root injected none (the standalone query bindings and the tests of
    other slices): no range is read back into the build's lines, so no answer carries a mark, nothing is kept and no
    process is run."""
    return (lambda _lo, _hi: None, lambda _lo, _hi: ())


def no_entry_marks(_references: References, _pdf: Path, _pages: Sequence[tuple[float, float]]) -> EntryMarks:
    """The EntryMarkComputation of a caller that supplies none: no entry prints anywhere."""
    return lambda _lines, _lo: None


def own_marks() -> Callable[[], mark_store.RangeBoxCache]:
    """A mark cache private to one query binding, for a caller that supplies no run-wide one."""
    cache = mark_store.RangeBoxCache()
    return lambda: cache


def own_pages() -> Callable[[], page_folder_store.PageFolderCache]:
    """A page folder memory private to one query binding, for a caller that supplies no run-wide one."""
    cache = page_folder_store.PageFolderCache()
    return lambda: cache


@dataclass(frozen=True)
class ShownBuild:
    """What one read of a document's build found, for its brief and its meta fragment alike: the brief's fields but
    its page count, in the contract's order; the page directory on screen; and the build state as memory held it."""

    fields: Json
    pages: Path
    state: Json


@dataclass(frozen=True)
class BuildQueries:
    """Build-owned implementation of purpose-specific query bindings for one run. pages is the run's memory of what
    the page folders on screen hold (page_folder_store.PageFolderCache)."""

    maps: Callable[[], published_maps.BuildMapCache]
    marks: Callable[[], mark_store.RangeBoxCache] = field(default_factory=own_marks)
    compute_marks: MarkComputation = no_marks
    pages: Callable[[], page_folder_store.PageFolderCache] = field(default_factory=own_pages)

    source_records: built_source.SourceRecordCache = field(default_factory=built_source.SourceRecordCache)
    compute_entry_marks: EntryMarkComputation = no_entry_marks
    judge: freshness_queries.Judge = freshness_queries.by_times_alone
    """Tells whether a build is outdated; the run gives limn.builds.page_validity.outdated."""
    # What a list of pins did not wait for, measured over the same cache of marks.
    backlog: mark_store.MarkBacklog = field(init=False)

    def __post_init__(self) -> None:
        """Give the run's cache of marks its one backlog."""
        object.__setattr__(self, "backlog", mark_store.MarkBacklog(self.marks))

    def published_head(self, doc: Doc) -> str:
        """Answer synchronization's publication identity; absent/unreadable markers are unknown."""
        return document_store.read_head(doc) or ""

    def heading(self, doc: Doc) -> BuildHeading:
        """Interpret optional stamps here so consumers never name marker files."""
        return BuildHeading(
            document_store.read_head(doc), document_store.read_built_at(doc), document_store.cur_pages(doc).name
        )

    def _shown(self, doc: Doc, state: Path) -> ShownBuild:
        """Read what a brief of doc holds, each fact once: the build state from memory, the page pointer (one read,
        handed on to the staleness check and to whoever counts or sizes the pages), the manuscript's mtime as the
        manuscript watch keeps it (source_mtime_store.shown_src_mtime: measured here only when the watch does not keep this
        document) and whether the build on screen is outdated. No stamp file is read - neither built_at.txt nor head.txt is
        in a brief - and built_src_mtime.txt only when the history does not name the build on screen."""
        b = document_store.build_state(doc)
        last = b.get("last")
        pages = document_store.cur_pages(doc)
        sm = source_mtime_store.shown_src_mtime(doc, state)
        stale = doc.builds_from_source and freshness_queries.shown_outdated(doc, pages, sm, self.judge)
        fields: Json = {
            "key": doc.key,
            "name": doc.name,
            "kind": doc.kind,
            "view_only": doc.view_only,
            "path": doc.rel_path(),
            "main": doc.main.name,
            "stale_build": stale,
            "src_mtime": sm,
            "building": doc.lock.locked(),
            "build": {"state": b["state"], "phase": b["phase"]},
            "build_seq": b.get("seq", 0),
            "last_state": last.get("state") if is_object(last) else None,
            "pages_build": pages.name,
        }
        return ShownBuild(fields, pages, b)

    def summary(self, doc: Doc, state: Path, dpi: int) -> DocumentBuild:
        """Complete the build-owned HTTP fragments without leaking internal state/history: the brief and the meta
        fragment of doc from one read of its build (_shown), so the two name the same build and no fact is read
        twice.

        The brief is read now. Its page count is asked of the run's page memory, which reads a stamped build's folder
        whole the first time - so that it is kept - and not at all after that. The meta fragment is read when the
        answer's meta is first asked for (_meta_fragment). A caller that reports only the brief therefore opens no
        stamp file."""
        shown = self._shown(doc, state)
        brief: Json = dict(shown.fields, n_pages=self.pages().count(doc, shown.pages))
        return DocumentBuild(brief, lambda: self._meta_fragment(doc, shown, dpi))

    def _meta_fragment(self, doc: Doc, shown: ShownBuild, dpi: int) -> Json:
        """The meta fragment of doc for the build `shown` found on screen: that folder's pages from the run's page
        memory, sized at dpi, with what a figure map says of each; the build stamps, read at every call and never
        kept; and the fields the fragment shares with the brief, from that same read."""
        b, pages = shown.state, shown.pages
        built_at, head = document_store.read_built_at(doc), document_store.read_head(doc)
        meta: Json = {
            "pages": self.page_facts(doc, pages.name, self.pages().pages(doc, pages).rows(dpi)),
            "built_at": built_at if built_at is not None else "?",
            "head": head if head is not None else "?",
            "building": shown.fields["building"],
            "stale_build": shown.fields["stale_build"],
            "src_mtime": shown.fields["src_mtime"],
            "build_src_mtime": document_store.read_built_src_mtime(doc),
            "pages_build": pages.name,
            "build_seq": b.get("seq", 0),
            "last_build": deepcopy(b.get("last") or {"state": None, "errors": [], "finished_at": None, "seq": 0}),
            "build": {"state": b["state"], "phase": b["phase"], "started_at": b.get("started_at")},
        }
        return meta

    def page_facts(self, doc: Doc, build: str, pages: Iterable[Mapping[str, object]]) -> list[Json]:
        """Meta's pages of build `build` with, on a figure document whose map for that build loads, what its map says of
        each page (in map order, after name and sizes): `figure` (the root element's id), `title` when the map has one,
        `verdict: false` when the page takes no verdict, and where the viewer arrives on a page with a figure body
        (figure_arrival): `figure_top`, and `figure_above` when an element ends above it. Pages the map does not name,
        and every page of any other document or of a map that does not load, keep {name, pt_w, pt_h}. Reads the map
        copy through the run's cache, and no file the map names."""
        facts: list[Json] = [dict(page) for page in pages]
        fmap = self._map(doc, build)
        if fmap is None:
            return facts
        for n, entry in enumerate(facts, 1):
            found = fmap.page(n)
            if found is None:
                continue
            entry["figure"] = found.figure
            if found.title is not None:
                entry["title"] = found.title
            if not found.takes_verdict:
                entry["verdict"] = False
            arrival = figure_arrival(found)
            if arrival is not None:
                entry["figure_top"] = arrival.top
                if arrival.above is not None:
                    entry["figure_above"] = arrival.above
        return facts

    def publication(self, doc: Doc, name: str, state: Path) -> Publication:
        """Bind pick assets and status to the requested publication, not pages.cur. Its built_lines reads that
        build's source record (built_source) for a manuscript file named by its checkout path."""
        pages = doc.dir / name

        sources = built_source.PublicationSources(doc.src, pages, self.source_records)
        pdf = document_store.cur_pdf(doc, pages)
        region = (
            published_maps.build_figure_pdf(doc, name, lambda d, n: self.maps().get(d, n))
            if doc.has_element_map
            else None
        )
        b = document_store.state_snapshot(doc)
        running = b["state"] == "running"
        spans = LineMapGeometry(doc.src, pages) if doc.has_line_map else None
        return Publication(
            name,
            pages,
            pdf,
            region or doc.main,
            freshness_queries.is_outdated(doc, state, pages, self.judge),
            running,
            running and b["phase"] == "latex",
            sources.lines,
            sources.names,
            spans.answer if spans else None,
            spans.boxes if spans else None,
            line_via_of(doc),
            lambda: built_source.references_of(doc, pages),
        )

    def position(self, doc: Doc) -> PositionHistory:
        """Normalize source equivalence inside builds; no history entry crosses the boundary. A view-only PDF's marks
        depend on its bytes alone, so its builds are compared without the registration bound to their src_hash."""
        history = build_history_store.load_builds(doc)
        return position_basis(
            document_store.cur_pages(doc).name,
            content_entries(history) if doc.view_only else history["by"],
            document_store.read_built_src_mtime(doc),
            _epoch(document_store.read_built_at(doc)),
        )

    def outline(self, doc: Doc) -> OutlineInput:
        """Read only the bounded, non-symlink auxiliary text paired with the current pages: the lines gathered from the
        chapters of a book split with \\include where its build kept them (page_folder_store.CONTENTS_NAME), else the main file's."""
        pages = document_store.cur_pages(doc)
        if doc.builds_from_source:
            for name in (page_folder_store.CONTENTS_NAME, doc.main.stem + ".aux"):
                aux = pages / name
                try:
                    if not aux.is_symlink() and aux.stat().st_size <= AUX_MAX_BYTES:
                        return OutlineInput(pages.name, aux.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
        return OutlineInput(pages.name, "")

    def _map(self, doc: Doc, build: str) -> FigureMap | None:
        """The map build `build` of figure document doc published, through the run's cache; None for a document without
        an element map, a build name that names no page directory and a build without a loadable map."""
        fmap = self.maps().get(doc, build) if doc.has_element_map else None
        return fmap if isinstance(fmap, FigureMap) else None

    def selection(self, doc: Doc, build: str, page: int, frac: Frac) -> ElementSelection | SelectionUnavailable:
        """Interpret a drag using exactly its build; cached maps do not authorize source reads."""
        return select_element(self._map(doc, build), page, frac)

    def page_root(self, doc: Doc, build: str, page: int, element: str) -> bool:
        """Whether element is the root - the figure - of page `page` (1-based) on the map build `build` of figure
        document doc published. False without a map (_map) and for a map without that page: an unconfirmed root is
        never taken for one. Reads the map copy through the run's cache, and no file the map names."""
        fmap = self._map(doc, build)
        found = None if fmap is None else fmap.page(page)
        return found is not None and found.root().id == element

    def built_versions(self, doc: Doc, file: Path) -> tuple[BuiltVersion, ...]:
        """The manuscript file `file` (its checkout path) as the build on screen read it, then as the one before it did:
        of each whose source record (built_source) holds the file, its lines and when the manuscript was last saved
        then. Empty for a document without builds. Reads the two records, and nothing of the manuscript."""
        found: list[BuiltVersion] = []
        for pages in (document_store.cur_pages(doc), build_history_store.previous_pages(doc)):
            sources = None if pages is None else built_source.PublicationSources(doc.src, pages, self.source_records)
            lines = None if sources is None else sources.lines(file)
            if pages is not None and lines is not None:
                found.append(BuiltVersion(lines, freshness_queries.build_ref_mtime(doc, pages.name)))
        return tuple(found)

    def built_documents(self, doc: Doc) -> tuple[Mapping[PurePosixPath, tuple[FreeText, ...]], ...]:
        """All source files of a document as the build on screen read them, then as the one before it did: of each that has
        a source record (built_source), the lines of its files by their paths below the document's folder. Pages that are
        withheld since the document's main file is another one count too: they tell what it said, and show nothing. Empty
        for a document without builds. Reads the two records, and nothing of the manuscript."""
        found: list[Mapping[PurePosixPath, tuple[FreeText, ...]]] = []
        for pages in (document_store.published_pages(doc), build_history_store.previous_pages(doc)):
            sources = None if pages is None else built_source.PublicationSources(doc.src, pages, self.source_records)
            files = {} if sources is None else sources.files()
            if files:
                found.append({PurePosixPath(name): lines for name, lines in files.items()})
        return tuple(found)

    def boxes(self, doc: Doc, dpi: int, by: float | None = None) -> MarkBoxes | None:
        """Where a line range of document doc prints on the build it has on screen, or None when nothing could print.

        None for a document whose pages no LaTeX build printed from the lines its pins point at - a figure document
        (its pins are lines of a drawing script and its marks come from its element map), a Markdown or text document
        (drawn in the browser, no pages at all), a view-only PDF (no lines) - and for a build that left no page to
        measure a mark against. The caller then answers the pins it always answered, without a single process.

        The build facts are read once here, for the whole answer: the page folder on screen, its PDF and its page
        sizes. What depends on the file - the lines that build read (its source record) and the file as it is today -
        is read on the first range of that file that is asked for, because the record can be tens of megabytes of
        JSON and a listing must read it once rather than once per pin. It is read even when the cache holds every
        range: a kept answer is keyed by the lines of the build the range is, and the file's own lines are what say
        which those are. That is the price of the key, and it is one read of the record per file per listing where
        the version-keyed cache could sometimes make none - but the viewer reads this route only when the pins file or
        the manuscript changed (viewer/js/documents/flow-polling.ts), and a changed manuscript missed every pin of
        the file before. A build that kept no record answers no mark: the range cannot be read back into the
        lines its numbers belong to, and half a range's boxes passed off as the range's would cover text the pin does
        not hold. A pick falls back to the build's numbers there; a stored pin does not, and such a build is replaced
        by the next rebuild (docs/adr/0049-pin-marks-follow-the-range.md).

        by is the time.monotonic() after which a range the cache does not hold is left to the backlog and answered
        without pieces (mark_store.MarkBacklog.answer); None waits for every range.
        """
        if not doc.builds_from_source:
            return None
        pages = document_store.cur_pages(doc)
        sizes = tuple(self.pages().sizes(doc, pages, dpi))
        if not sizes:
            return None
        pdf = document_store.cur_pdf(doc, pages)
        known, compute = self.backlog, self.compute_marks
        sources = built_source.PublicationSources(doc.src, pages, self.source_records)
        spans = LineMapGeometry(doc.src, pages) if doc.has_line_map else None
        askers: dict[str, tuple[Sequence[str], MarkBinding] | None] = {}
        entries = self._entry_boxes(doc, pages, pdf, sizes, dpi, by)

        def bind(file: str) -> tuple[Sequence[str], MarkBinding] | None:
            """The file as it is today and the computation bound to that file's two line lists, read once for this
            answer; None when the build kept no record of the file or the file itself cannot be read as text."""
            key = built_source.source_key(doc.src, Path(file))
            built = sources.lines(Path(file))
            if key is None or built is None:
                return None
            now = built_source.lines_below(doc.src, key)
            return (
                None
                if now is None
                else (
                    now,
                    compute(
                        doc,
                        Path(file),
                        built,
                        now,
                        pdf,
                        sizes,
                        sources.names(Path(file)),
                        spans.boxes if spans else None,
                        sources.lines,
                    ),
                )
            )

        def answer(file: str, lo: int, hi: int, holds: LinesHold) -> MarkPieces:
            """The run's answer for one range: nothing unless the caller's check holds for the file's lines as this
            answer read them - the same lines the range is measured on, so the check and the mark never see two
            versions of the file - then the lines of the build that range is, then the cache's answer for those
            lines, computed only where it has none. TeX reads no line of a .bib, so a range there is an entry's or
            nothing's."""
            if file.lower().endswith(".bib"):
                return entries(file, lo, hi, holds)
            if file not in askers:
                askers[file] = bind(file)
            bound = askers[file]
            if bound is None:
                return ()
            now, (in_build, pieces) = bound
            if not holds(now):
                return ()
            found = in_build(lo, hi)
            if found is None:
                return ()
            key = (str(doc.dir), pages.name, file, dpi, found[0], found[1])
            return known.answer(key, lambda: pieces(lo, hi), by)

        return answer

    def _entry_boxes(
        self, doc: Doc, pages: Path, pdf: Path, sizes: Sequence[tuple[float, float]], dpi: int, by: float | None
    ) -> MarkBoxes:
        """boxes for the entries of a .bib: where the entry that starts on line lo prints on the build of page folder
        pages. The bibliography is read on the first range asked for, a .bib once, and an answer is kept under the
        entry's key: the build is what it is computed from, and the file as it is today only says which key."""
        known, compute = self.backlog, self.compute_entry_marks
        askers: list[EntryMarks | None] = []
        read: dict[str, Sequence[str] | None] = {}

        def answer(file: str, lo: int, _hi: int, holds: LinesHold) -> MarkPieces:
            """The pieces of the entry on line lo, none unless holds takes the file's lines."""
            if not askers:
                references = built_source.references_of(doc, pages)
                askers.append(None if references is None else compute(references, pdf, sizes))
            ask = askers[0]
            if ask is None:
                return ()
            if file not in read:
                key = built_source.source_key(doc.src, Path(file))
                read[file] = None if key is None else built_source.lines_below(doc.src, key)
            now = read[file]
            found = ask(now, lo) if now is not None and holds(now) else None
            if found is None:
                return ()
            entry, pieces = found
            return known.answer((str(doc.dir), pages.name, "%s\n%s" % (file, entry), dpi, 0, 0), pieces, by)

        return answer

    def elements(self, doc: Doc) -> ElementFollower | None:
        """Snapshot one current map privately, or no lookup for a non-figure/invalid build."""
        if not doc.has_element_map:
            return None  # without asking the disk which build is on screen
        pages = document_store.cur_pages(doc)
        fmap = self._map(doc, pages.name)
        if fmap is None:
            return None
        # A page folder that cannot be listed at this moment says nothing about how many pages the PDF has.
        return element_follower(fmap, self.pages().count(doc, pages) or None)

    def history_files(self, doc: Doc) -> tuple[Path, ...] | None:
        """The files whose Git history is document doc's changes, chosen by what the document can do; None for a LaTeX
        document, whose history is its folder's manuscript suffixes instead
        (limn.revisions.pathspec_service.revision_scope).

        - A document with an element map (a figure document), in this order: its map file, the PDF the map of the build
          on screen names (history_pdf: placed lexically under the folder the document was registered with, only when
          it lies inside it), and every script and shared component that map names, joined to doc.src as the map gives
          them (figure_map.map_source_files). Just the map file when the build on screen has no loadable map. Reads the
          map copy through the run's cache, and no file the map names; nothing here resolves a symlink.
        - A document the browser draws (a Markdown or text document): its own file alone, so another document's file in the
          same folder - a LaTeX main beside it - never enters its history, nor its file a LaTeX document's.
        - A HWP or Word document: its own file alone, for the same reason.
        - Any other document: None."""
        if doc.renders_in_browser or doc.numbers_paragraphs:
            return (doc.main,)
        if not doc.has_element_map:
            return None
        fmap = self._map(doc, document_store.cur_pages(doc).name)
        if fmap is None:
            return (doc.main,)
        pdf = history_pdf(doc, fmap)
        named = tuple(doc.src / rel for rel in map_source_files(fmap))
        return (doc.main, *(() if pdf is None else (pdf,)), *named)

    def history_apart(self, doc: Doc) -> tuple[Path, ...]:
        """The files below LaTeX document doc's build root that are another LaTeX document's alone, as the build on
        screen saw the manuscript: each main file doc sets apart (doc.apart.mains) that this build did not read
        (build_inputs_queries.build_inputs - a build with no readable recorder file is taken to have read them all, so it leaves
        none out), joined to the folder doc was registered with (doc.registered_src). The same files doc's source list
        leaves out (source_list_queries.set_apart), so a tab's history and its stale badge agree on whose file an edit is. ()
        for a document that sets no main file apart, without touching the disk; nothing here resolves a symlink."""
        if not doc.apart.mains:
            return ()
        reads = build_inputs_queries.build_inputs(doc)
        return tuple(doc.registered_src.joinpath(*parts) for parts in doc.apart.mains if "/".join(parts) not in reads)

    def source_reads(self, doc: Doc) -> frozenset[str]:
        """The manuscript files the build doc has on screen is known to have read, as POSIX paths below its build root
        ('1st/intro.tex'): what the recorder file kept with its pages lists (build_inputs_queries.build_reads), parsed once per
        file through the document's own memo; empty for a build that kept none and for a document not built from
        source. A request that names only a file asks it to tell LaTeX documents on one folder apart
        (limn.runtime.documents.doc_for_file)."""
        return build_inputs_queries.build_reads(doc) if doc.builds_from_source else build_inputs_queries.NO_INPUTS

    def overlay(self, doc: Doc, dpi: int) -> Json | None:
        """The two builds figure document doc's changes view lays one over the other, as the JSON fragment
        {build, pages, prev_build, prev_pages}: the build on screen and its page images, and the build shown before it
        (build_history_store.previous_pages) with its page images, or None and [] when that is not kept. Pages are
        page_folder_store.page_list's {name, pt_w, pt_h} at dpi, as meta's pages are. None for a document without an element
        map."""
        if not doc.has_element_map:
            return None
        cur = document_store.cur_pages(doc)
        prev = build_history_store.previous_pages(doc)
        return {
            "build": cur.name,
            "pages": page_folder_store.page_list(cur, dpi),
            "prev_build": None if prev is None else prev.name,
            "prev_pages": [] if prev is None else page_folder_store.page_list(prev, dpi),
        }

    def revisions(self, dpi: Callable[[], int]) -> RevisionBuildQueries:
        """Bind only the changes view's completed queries; dpi is read on each overlay, as the run's settings give it."""
        return RevisionBuildQueries(self.history_files, lambda doc: self.overlay(doc, dpi()), self.history_apart)

    def documents(self) -> DocumentBuildQueries:
        """Bind only the document consumer's completed queries."""
        return DocumentBuildQueries(self.summary, self.outline)

    def pins(self) -> PinBuildQueries:
        """Bind only the pin consumer's completed queries."""
        return PinBuildQueries(
            self.publication,
            self.position,
            self.heading,
            self.selection,
            self.elements,
            self.document_facts,
            self.page_root,
            self.built_versions,
            self.built_documents,
        )

    def document_facts(self, doc: Doc, root: Path, state: Path, dpi: int) -> DocumentFacts:
        """Bind checked manuscript and published-page parsing without exposing marker layout."""
        from limn.builds.document_facts import DocumentFacts

        return DocumentFacts(
            doc,
            root,
            state,
            dpi,
            lambda d, b: self.maps().get(d, b),
            lambda d, pdir, at: self.pages().sizes(d, pdir, at),
        )


def document_build_queries() -> DocumentBuildQueries:
    """Create standalone document queries; server assembly supplies its per-run bindings."""
    cache = published_maps.BuildMapCache()
    return BuildQueries(lambda: cache).documents()


def pin_build_queries() -> PinBuildQueries:
    """Create standalone pin queries, with a cache private to this binding."""
    cache = published_maps.BuildMapCache()
    return BuildQueries(lambda: cache).pins()


def line_via_of(doc: Doc) -> LineVia:
    """What writes the document's line map, for a document that has one."""
    match doc.kind:
        case "hwp" | "word" as kind:
            return kind
        case "tex" | "typst" | "pdf" | "figure" | "markdown" | "text":
            return "typst"


@dataclass(frozen=True)
class LineMapGeometry:
    """Lazy, request-local queries bound to a specific page folder."""

    root: Path
    pages: Path

    @cached_property
    def marks(self) -> list[typst_parse.Mark]:
        """Unreadable geometry cannot supply line numbers or marks."""
        raw = read_below(self.pages, typst_parse.MAP_NAME, typst_parse.MAP_LIMIT)
        if raw is None:
            return []
        try:
            return typst_parse.parse(typst_parse.decode(raw))[1]
        except (ValueError, RecursionError, OverflowError):
            return []

    def hit(self, page: int, rect: Frac) -> tuple[Path, SourceLine, SourceLine] | None:
        """Ignore grazing edges. A selection across files has no single line range."""
        x, y, w, h = rect
        hits: list[typst_parse.Mark] = []
        for mark in self.marks:
            if mark.page != page:
                continue
            left, t, width, height = mark.rect
            dx = min(x + w, left + width) - max(x, left)
            dy = min(y + h, t + height) - max(y, t)
            if (dx > 0 or w == dx == 0) and (dy > 0 or h == dy == 0) and dy >= min(height, h) * 0.35:
                hits.append(mark)
        if not hits or len({m.file for m in hits}) != 1:
            return None
        lines = sorted({m.line for m in hits})
        if any(b - a > 8 for a, b in zip(lines, lines[1:], strict=False)):
            return None
        return self.root / hits[0].file, SourceLine(lines[0]), SourceLine(lines[-1])

    def held(self, page: PageNumber, rect: Frac) -> list[Held]:
        """The marks a drag is on, each with how many of its letters are in it."""
        out: list[Held] = []
        for mark in self.marks:
            if mark.page != page or mark.how is None:
                continue
            letters = letters_in(mark.rect, mark.letters, rect)
            if letters is not None:
                other = None if mark.other is None else (SourceFile(mark.other[0]), SourceLine(mark.other[1]))
                out.append(Held(SourceFile(mark.file), SourceLine(mark.line), mark.how, letters, mark.letters, other))
        return out

    def printed_between(self, file: SourceFile, low: SourceLine, high: SourceLine) -> float:
        """How many letters the lines between two lines of a file print; an image or a sign counts as one."""
        return sum(
            max(m.letters, 1) for m in self.marks if low < m.line < high and m.file == file and m.how != "beside"
        )

    def answer(self, page: PageNumber, rect: Frac) -> LineAnswer | None:
        """The lines a drag is on. A map that says how it found each line is asked by line_map_rules, which also tells
        what the answer leaves out; any other by hit."""
        if self.marks and self.marks[0].how is not None:
            at = lines_at_box(self.held(page, rect), self.printed_between)
            if at is None:
                return None
            also = None if at.also is None else SourceLine(at.also)
            return LineAnswer(self.root / at.file, SourceLine(at.lo), SourceLine(at.hi), at.share, also)
        found = self.hit(page, rect)
        return LineAnswer(*found) if found else None

    def boxes(self, file: Path, lo: int, hi: int) -> tuple[tuple[PageNumber, Frac], ...]:
        """Return all fragments for built lines in page order, including wrapped rows, and what those lines print that
        another wrote or write that another prints."""
        key = built_source.source_key(self.root, file)
        return tuple(
            (PageNumber(m.page), m.rect)
            for m in self.marks
            if (m.file == key and lo <= m.line <= hi)
            or (m.other is not None and m.other[0] == key and lo <= m.other[1] <= hi)
        )
