"""What pin placement and pin views need from the owners of builds and of documents, declared by this slice.

No module of limn.pins imports another feature. The composition root (server.py) passes the build owner's query
bundle, its asker for where a document's line ranges print and the document owner's verdict lookup to
assemble_pins(), and the type checker proves there that they and
every value they answer have the members named here. Only the members pins reads are declared, and every one is
read-only: pins consumes these facts and never rebuilds, stores or writes back the supplier's value. No element map,
build history, marker file or word file crosses.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias, runtime_checkable

from limn.pins.element import ElementFrac
from limn.runtime.documents import Doc

if TYPE_CHECKING:
    from limn.platform.text import BibliographyText, FreeText, PageNumber, SourceLine, SyncTeXInputName

    # Named only in an annotation: importing it at run time would load the HTTP parser and the file module with every
    # pure pin module that names a build fact.
    from limn.web.parse import DocumentFacts

# Lines lo..hi (1-based, inclusive) of a file named relative to the figure document's folder: (file, lo, hi).
SourceSpan: TypeAlias = tuple[str, int, int]

# The verdict keys a document declares now, in its word file's order, or () when it has no usable word file - read
# just before a new pin's store transaction takes the pin lock, and what its verdict is checked against inside it. The
# owner of documents reads and parses the word file (limn.documents.verdicts); pins sees only the keys.
VerdictKeys: TypeAlias = Callable[[Doc], tuple[str, ...]]


class PrintedReferences(Protocol):
    """The bibliography a build printed, as that build kept it."""

    @property
    def text(self) -> BibliographyText:
        """The .bbl, bounded; bytes that are not UTF-8 replaced."""
        ...

    @property
    def bbl(self) -> Path:
        """The name of that .bbl in the build copy, as SyncTeX names an entry's lines."""
        ...

    @property
    def files(self) -> tuple[Path, ...]:
        """The .bib files the build read, as checkout paths. Not yet checked against the manuscript tree."""
        ...


class LinesOfDrag(Protocol):
    """The lines a drag is on, on a build with a line map."""

    @property
    def file(self) -> Path:
        """The checkout path of the file."""
        ...

    @property
    def lo(self) -> SourceLine:
        """The first line, as that build read the file."""
        ...

    @property
    def hi(self) -> SourceLine:
        """The last line."""
        ...

    @property
    def share(self) -> float:
        """How much of the drag's letters come from the lines; 1.0 when no other line is known to have written any."""
        ...

    @property
    def also(self) -> SourceLine | None:
        """A line of the file that wrote some of the letters and is left out."""
        ...


class BuildOnScreen(Protocol):
    """The build a drag was made on - the one named in the request, not whichever is current now: the PDFs a pick
    reads and names, and what a pick reports about that build's freshness."""

    @property
    def pdf(self) -> Path:
        """The PDF of that build; the input of SyncTeX and of the region's text extraction."""
        ...

    @property
    def region_pdf(self) -> Path:
        """The PDF a region answer names: for a figure document the one that build's map names, else the document's
        main file."""
        ...

    @property
    def stale(self) -> bool:
        """Whether the manuscript was saved after the version that build compiled."""
        ...

    @property
    def running(self) -> bool:
        """Whether a build of the document is running now, so its pages are being redrawn."""
        ...

    @property
    def line_hit(self) -> Callable[[PageNumber, ElementFrac], LinesOfDrag | None] | None:
        """Project a drag onto one source file of this build."""
        ...

    @property
    def line_via(self) -> Literal["typst", "hwp", "word"]:
        """Which compiler wrote the line map line_hit reads."""
        ...

    @property
    def line_boxes(
        self,
    ) -> Callable[[Path, SourceLine, SourceLine], tuple[tuple[PageNumber, ElementFrac], ...]] | None:
        """Project a built line range back to this publication."""
        ...

    @property
    def latex_running(self) -> bool:
        """Whether that running build is in its LaTeX phase."""
        ...

    @property
    def input_names(self) -> Callable[[Path], Sequence[SyncTeXInputName]]:
        """Literal SyncTeX names of a source file when the selected build was published."""
        ...

    @property
    def built_lines(self) -> Callable[[Path], Sequence[str] | None]:
        """The lines of a manuscript file (its checkout path) as that build read them - the lines its SyncTeX numbers,
        or for a figure the lines of a script its element map numbers - or None when the build kept no record of the
        file (an older build, a file it did not read)."""
        ...

    @property
    def references(self) -> Callable[[], PrintedReferences | None]:
        """The bibliography that build printed, read when asked; None when it kept none."""
        ...


class EstimationFacts(Protocol):
    """What deciding `est` reads of one document's builds (limn.pins.location.estimation.EstContext), with source
    equivalence already decided by the supplier."""

    @property
    def cur(self) -> str:
        """The name of the build on screen."""
        ...

    @property
    def exact_builds(self) -> frozenset[str]:
        """The names of the builds made from the same source as cur, cur included."""
        ...

    @property
    def built_at(self) -> float | None:
        """When the build on screen finished, in epoch seconds; None when unknown."""
        ...

    @property
    def built_src_mtime(self) -> float | None:
        """The manuscript's mtime when that build started, in epoch seconds; None when unknown."""
        ...


class HeadingStamps(Protocol):
    """The stamps of the build a document has on screen, as pins.md's document heading and a new region pin record
    them."""

    @property
    def head(self) -> str | None:
        """The short git hash that build's page images came from ("-" outside git); None when never built."""
        ...

    @property
    def built_at(self) -> str | None:
        """When that build finished, as the text the heading prints; None when unknown."""
        ...

    @property
    def build(self) -> str:
        """The name of that build - what a region pin stores as pdf_build."""
        ...


class FigureElement(Protocol):
    """One element of a figure's map, detached from the map: what a pin records of it and where its code is."""

    @property
    def id(self) -> str:
        """The element's map id."""
        ...

    @property
    def path(self) -> tuple[str, ...]:
        """The ids from the page root down to this element, root first."""
        ...

    @property
    def label(self) -> str | None:
        """The element's label; None when the map gives none (never "")."""
        ...

    @property
    def part(self) -> str | None:
        """The element's part name; None when the map gives none (never "")."""
        ...

    @property
    def impl(self) -> SourceSpan | None:
        """The lines of the element's shared implementation, or None. Shown only; never read through this value."""
        ...

    @property
    def frac(self) -> ElementFrac:
        """The element's box on its page in that build."""
        ...

    @property
    def source(self) -> SourceSpan | None:
        """The lines that drew the element, or None for an element drawn without code. The path is as the map gives
        it: pins checks where it leads before reading it (limn.pins.location.figure.read_source)."""
        ...

    @property
    def names(self) -> tuple[str, ...]:
        """For each id of path, in the same order, the name the map gives that element - its label, else its part,
        else ""."""
        ...


class ElementChoice(Protocol):
    """A drag on a figure page interpreted by the supplier: the element it chose and the ladder around it."""

    @property
    def chosen(self) -> FigureElement:
        """The element the drag chose."""
        ...

    @property
    def kind(self) -> str:
        """The pin kind of the choice, answered as the pick's `kind`."""
        ...

    @property
    def score(self) -> float:
        """How much of the drag the chosen element covers, 0..1."""
        ...

    @property
    def fill(self) -> float:
        """How much of the chosen element the drag covers, 0..1."""
        ...

    @property
    def rival(self) -> bool:
        """Whether another candidate, neither ancestor nor descendant of the chosen element, covers the drag nearly
        as much as it does (the supplier's rule)."""
        ...

    @property
    def ladder(self) -> Sequence[tuple[str, FigureElement]]:
        """The rungs as (level name, element), nearest first: the chosen element, its ancestors, the whole figure."""
        ...


@runtime_checkable
class FigureMapUnavailable(Protocol):
    """The other answer to a drag on a figure page: that build has no usable map, or its map lacks the page.

    limn.pins.location.figure.pick_figure tells this answer from an ElementChoice at run time by isinstance, which
    for a Protocol asks only whether the value has a member named `reason`. An ElementChoice therefore must never
    have one; the location tests pass the supplier's two real values through pick_figure to hold that.
    """

    @property
    def reason(self) -> str:
        """The supplier's word for why there is no choice. Pins reads only its presence."""
        ...


class FollowedElement(Protocol):
    """Where a pinned element is on the map of the build on screen."""

    @property
    def page(self) -> int | None:
        """The page it is on now, 1-based; None when the map no longer has the element."""
        ...

    @property
    def frac(self) -> ElementFrac | None:
        """Its box on that page; None when the map no longer has the element."""
        ...

    @property
    def sync(self) -> str:
        """`ok` (same page and box as when pinned), `moved` or `lost` - answered as el_sync."""
        ...


# Follows one pinned element on one build's map, bound by the supplier: (element id, the page it was pinned on, its
# box then) -> where it is now. The caller never sees the map.
FollowElement: TypeAlias = Callable[[str, int, ElementFrac], FollowedElement]

# A pin's mark: the pieces its line range draws, each the page (1-based) and that piece's box as fractions of that
# page, (x, y, w, h) from its top left. This is limn.pins.location.mark_boxes.MarkPiece spelled out, because a
# declaration module of this slice imports no other module of it; the supplier declares the same shape on its side.
MarkPieces: TypeAlias = tuple[tuple[int, tuple[float, float, float, float]], ...]

# A check on one manuscript file's lines - the whole file as the supplier read it for this answer, today's text - that
# says whether a range may be measured at all. A listing passes the check that a stored pin's anchor still stands on its
# lines (limn.pins.location.line_anchors.anchor_stands), so the check and the measurement read one snapshot of the file.
LinesHold: TypeAlias = Callable[[Sequence[str]], bool]

# Where lines lo..hi (1-based, inclusive) of one manuscript file print on the pages of the build a document has on
# screen, bound to that document by the supplier: (the file's path on this machine, lo, hi, the caller's LinesHold) ->
# the mark's pieces, empty when there is no answer or the check says no - then nothing is measured. The caller never
# sees a PDF, a page folder or the lines that build read.
BoxesFor: TypeAlias = Callable[[str, int, int, LinesHold], MarkPieces]

# The supplier's asker for one document, which the composition root passes to assemble_pins() as it passes the
# document owner's verdict lookup: None for a document whose line pins are not lines a LaTeX build printed - a figure
# document (its marks come from its element map), a Markdown or text document (no pages), a view-only PDF (no lines) -
# and for a build that left no page to measure a mark against. The cost of answering, and the cache that makes a
# listing of every open pin affordable, are the supplier's (docs/adr/0049-pin-marks-follow-the-range.md).
# The second argument is the time.monotonic() after which the asker measures nothing more: a range it does not know by
# then gets no pieces, is measured afterwards, and the supplier's count of such rounds goes up when all are known
# (assemble_pins' mark_rounds). None measures whatever is asked, however long it takes.
DocumentBoxes: TypeAlias = Callable[[Doc, float | None], BoxesFor | None]


class VersionBuilt(Protocol):
    """A version of a manuscript file that a build read."""

    @property
    def lines(self) -> Sequence[FreeText]:
        """The file's lines then; of a document whose lines are paragraphs, its paragraphs."""
        ...

    @property
    def src_mtime(self) -> float | None:
        """The newest mtime of the manuscript when that build started, in epoch seconds; None when unknown."""
        ...


class BuildAnswers(Protocol):
    """The nine questions pins asks the owner of builds. Each answers a completed fact; none hands out a map, a
    history entry or a marker path, and none writes."""

    @property
    def publication(self) -> Callable[[Doc, str, Path], BuildOnScreen]:
        """The build a drag was made on, given the document, that build's name and the state folder."""
        ...

    @property
    def position(self) -> Callable[[Doc], EstimationFacts]:
        """The estimation facts of a document's builds."""
        ...

    @property
    def heading(self) -> Callable[[Doc], HeadingStamps]:
        """The stamps of the build a document has on screen."""
        ...

    @property
    def selection(self) -> Callable[[Doc, str, int, ElementFrac], ElementChoice | FigureMapUnavailable]:
        """The element a drag chose, given the figure document, the name of the build dragged on, the page (1-based)
        and the drag box as page fractions - or that this build's map cannot answer."""
        ...

    @property
    def elements(self) -> Callable[[Doc], FollowElement | None]:
        """The follower bound to the map of the build a document has on screen; None for a document without an
        element map or a build without a loadable one."""
        ...

    @property
    def document_facts(self) -> Callable[[Doc, Path, Path, int], DocumentFacts]:
        """The request-parsing facts of a document, given the manuscript root, the state folder and the dpi."""
        ...

    @property
    def page_root(self) -> Callable[[Doc, str, int, str], bool]:
        """Whether an element id is the root - the figure - of a page on a build's map, given the figure document,
        the build's name, the page (1-based) and the id; False when that build's map cannot say so (none, unreadable,
        no such page). What a whole-figure verdict pin is checked against."""
        ...

    @property
    def built_versions(self) -> Callable[[Doc, Path], Sequence[VersionBuilt]]:
        """A document's manuscript file (its checkout path) as the builds whose pages are kept read it, the one on
        screen first; a build that kept no record of the file is left out."""
        ...

    @property
    def built_documents(self) -> Callable[[Doc], Sequence[Mapping[PurePosixPath, Sequence[FreeText]]]]:
        """A document's source files as the builds whose pages are kept read them, the one on screen first: the lines of
        each by its path below the document's folder. A build that kept no record is left out."""
        ...
