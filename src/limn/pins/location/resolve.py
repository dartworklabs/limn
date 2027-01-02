"""Resolve a PDF drag to a source range or a view-only region."""

import os
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from statistics import median
from typing import NamedTuple, Protocol, TypeAlias

from limn.pins.editing.values import PDF_QUOTE_MAX
from limn.pins.element import PinElement
from limn.pins.location import entry_service, figure, source
from limn.pins.location.box_lines_rules import (
    AmongLines,
    BoxLines,
    CalledOn,
    NotTold,
    OfAnotherFile,
    OfNoLine,
    OnLines,
    TracedWord,
    box_lines,
    is_number,
    sides,
)
from limn.pins.location.copies_store import SyncedCopies
from limn.pins.location.drag_edges import last_words_above, leaves_paragraph, said_once, whole_blocks
from limn.pins.location.entry_service import EntryMarks, EntryPlace, PrintedWord, entry_at, entry_read, named_bbl
from limn.pins.location.mark_boxes import (
    BOX_LIMIT,
    Box,
    BuiltRange,
    built_ranges,
    grown_boxes,
    line_map_mark,
    page_pad,
    range_pad,
)
from limn.pins.location.other_files import (
    InOtherFile,
    Weighed,
    bibliography_command,
    bibliography_commands,
    input_names,
    input_spans,
    other_file,
    prints_nothing,
    reads_files,
)
from limn.pins.location.overlaps import RangeOverlap
from limn.pins.location.pick_values import WEAK_SCORE, MarkPiece
from limn.pins.location.range import RangeBoxes, raw_rung
from limn.pins.location.range_choice import Traced, known_range, stands_beside, trace_range
from limn.pins.location.rotation_values import TurnedPage
from limn.pins.location.slides_rules import InputTag, slide_blocks, slides_of
from limn.pins.location.source import TokenCache
from limn.pins.location.synctex_lines import carry_range, reaching, synctex_range
from limn.pins.location.tex_blocks import again_lines, snippet
from limn.pins.location.tex_lines import norm
from limn.pins.location.tex_macros import NO_CALLS, MacroCalls, calling_lines, macro_calls
from limn.pins.location.tex_words import held_share, printed_words, prints_no_word
from limn.pins.needs import BuildAnswers, BuildOnScreen, LinesOfDrag, PrintedReferences
from limn.platform.files import (
    BadPath,
    ManuscriptFile,
    ManuscriptReadError,
    NotAFile,
    OutsideTree,
    TreePathRefusal,
    file_in_tree,
    tex_lines,
)
from limn.platform.row_ends import joined_rows
from limn.platform.synctex import PagesRecord
from limn.platform.tex_words import is_bare
from limn.platform.text import PageNumber, SourceLine, SyncTeXInputName, is_utf8, truncate_quote
from limn.platform.traced_pages import TracedPage, TracedPages
from limn.runtime.documents import Doc, to_source


class Selection(Protocol):
    """A validated drag (limn.pins.location.input.PickRequest): the page directory it is traced in, the page (1-based), the box
    (x0, y0, x1, y1) in points clamped to the page, the page size (width, height) in points, the viewer's frac as
    sent (None if absent), and every page of that build."""

    @property
    def pdir(self) -> Path:
        """The page directory on screen at drag time."""
        ...

    @property
    def page(self) -> int:
        """The page, 1-based."""
        ...

    @property
    def box(self) -> tuple[float, float, float, float]:
        """x0, y0, x1, y1 in points."""
        ...

    @property
    def size(self) -> tuple[float, float]:
        """The page's width and height in points."""
        ...

    @property
    def frac(self) -> list[float] | None:
        """The viewer's page-relative box, or None."""
        ...

    @property
    def pages(self) -> Sequence[tuple[float, float]]:
        """Every page of the build dragged on, (width, height) in points, page 1 first: the mark's pieces are
        measured against the page each one is on, which is not always the page dragged on."""
        ...


@dataclass(frozen=True)
class PickContext:
    """What resolving a selection needs from the instance: the manuscript root (a SyncTeX answer outside it is
    refused), the float environments of the range ladder (--float-envs), the state folder (for the "PDF older than the
    manuscript" check, and never part of the tree), the process's token-weight cache, the overlaps of a range with the
    stored open pins (file, lo, hi) -> [{"id", "lo", "hi", "rel"}], and build-owned queries for the requested
    publication's assets, status and detached figure selection - the run's injected bundle, required of every caller.
    The run's caches of each PDF version's page geometry, of the words its pages print and of the lines those came from
    may be left to a fresh, empty cache of the caller's own, and so may counted, the run's copies of the file versions
    whose line numbers it answered (RuntimeResources.counted_copies): every answer with lines puts the lines it was read
    from there."""

    root: Path
    envs: Sequence[str]
    state: Path
    tokens: TokenCache
    overlaps: Callable[[str, int, int], list[RangeOverlap]]
    builds: BuildAnswers
    geometry: source.PageGeometryCache = field(default_factory=source.PageGeometryCache)
    words: source.PageWordsCache = field(default_factory=source.PageWordsCache)
    counted: SyncedCopies = field(default_factory=lambda: SyncedCopies(versions=SyncedCopies.COUNTED_VERSIONS))
    traced: TracedPages = field(default_factory=TracedPages)


@dataclass(frozen=True)
class PageOnScreen:
    """The pages an answer measures its marks against: the name of the page directory on screen and every page of
    that build as (width, height) in points, page 1 first.

    A snippet names no page - it is a file and a line range - so it takes the build on screen with all of its pages
    and measures each piece of a mark against the page that piece is on. One size for the whole answer would misplace
    every mark on a document whose pages differ in size (a landscape appendix, an \\includepdf page) and would answer
    fractions a pick, which knows the page dragged on, does not. A document with no pages has none of this and
    answers no marks (limn.pins.location.http.snippet)."""

    build: str
    pages: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Picked:
    """A selection traced to lines of a manuscript file: the file (inside the tree), the page, the range the paths
    agreed on (limn.pins.location.range_choice.Traced), the file's line count and the chosen range's text, the viewer's frac as sent, the
    region's printed text as a short quote, the stored open pins that range overlaps, and the page directory it was
    traced in. stale: the manuscript was saved after the version that build compiled, and the answer is not SyncTeX's
    range read against that build's own lines and found standing whole in the file now - the one case where a rebuild
    and a second pick would answer the same lines; building: a LaTeX build is running now. boxes: where the chosen
    range prints on that build's pages (range_boxes), empty when there is no answer - the pin's mark is then the
    dragged rectangle, as it was before marks followed the range. src_mtime is the file's mtime when its lines were
    read: the version every line number here was counted in. The location feature's HTTP answer turns this into the
    pick body."""

    file: Path
    page: int
    traced: Traced
    n_lines: int
    snippet: str
    frac: list[float] | None
    quote: str
    overlaps: list[RangeOverlap]
    pdf_build: str
    stale: bool
    building: bool
    boxes: tuple[MarkPiece, ...] = ()
    src_mtime: float = field(kw_only=True)


@dataclass(frozen=True)
class PickedRegion:
    """A selection on a document whose pins are regions: its key, the page and page-relative box (frac), the PDF's
    path from the manuscript root and file name (for a document with an element map, the PDF the map of the drag's
    build names), the region's printed text as a quote and its length, and the page directory. blank: the region has
    no printed text (a figure or scan); redrawing: the pages are being redrawn now. el, path_names and fallback are set
    for a drag on a figure document that fell back to the region: the element it chose, if any, the names of that
    element's path, and why (figure.FigureFallback)."""

    doc: str
    page: int
    frac: list[float]
    pdf: str
    name: str
    quote: str
    n_chars: int
    blank: bool
    redrawing: bool
    pdf_build: str
    el: PinElement | None = None
    fallback: figure.FigureFallbackReason | None = None
    path_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class GeneratedFile:
    """SyncTeX points into a generated file (a .bbl or .bib, by its suffix) and no one entry of it is certain: the fix
    belongs in the .bib or the text."""

    suffix: str


@dataclass(frozen=True)
class GeneratedIndex:
    """Index output without an editable manuscript counterpart."""


@dataclass(frozen=True)
class GeneratedGlossary:
    """Glossary, acronym or nomenclature output without an editable manuscript counterpart."""


@dataclass(frozen=True)
class GeneratedCode:
    """Highlighted code emitted by minted or Pygments in the build copy."""


def _build_output(name: str, build: Path) -> GeneratedIndex | GeneratedGlossary | GeneratedCode | None:
    """The tool output SyncTeX's file name `name` is, when that file lies inside the build copy `build`; None for any
    other file. Asked only after the manuscript lookup missed, so a manuscript's own .ind or _minted file is answered
    as itself. A relative name says nothing certain about which folder it is in, so it is no tool output here. Reads no
    file."""
    named = Path(name)
    if not named.is_absolute():
        return None
    try:
        relative = named.resolve().relative_to(build.resolve())
    except (ValueError, OSError, RuntimeError):
        return None
    if relative.suffix in (".idx", ".ind"):
        return GeneratedIndex()
    if relative.suffix in (".glo", ".gls", ".acn", ".acr", ".nlo", ".nls"):
        return GeneratedGlossary()
    if relative.suffix in (".minted", ".pygtex", ".pygstyle") or any(
        part == "_minted" or part.startswith("_minted-") for part in relative.parts[:-1]
    ):
        return GeneratedCode()
    return None


@dataclass(frozen=True)
class SynctexOutside:
    """SyncTeX points at a file that is not in the manuscript tree (path as mapped back from the build copy)."""

    path: Path


@dataclass(frozen=True)
class SourceUnreadable:
    """The source file the selection lands in has no readable UTF-8 lines."""

    path: Path


@dataclass(frozen=True)
class SourceNotNamed:
    """The source file the selection lands in has a name that is not UTF-8, so no answer and no pin can name it."""

    path: Path


@dataclass(frozen=True)
class NoSourceHere:
    """Neither SyncTeX nor the region's text leads to a line of the file."""


# Why a selection is not traced to manuscript lines; each is answered with its own 200 {"error", "reason"} body
# (limn.pins.location.http.PICK_REFUSALS).
PickRefusal: TypeAlias = (
    GeneratedFile
    | GeneratedIndex
    | GeneratedGlossary
    | GeneratedCode
    | SynctexOutside
    | SourceUnreadable
    | SourceNotNamed
    | NoSourceHere
)


def _outlived(built: Sequence[str], lines: Sequence[str], command: tuple[int, int], kept: tuple[int, int]) -> bool:
    """Whether the print commands in kept (lines today) are the build's (command, in built), each taken whole with its
    option (bibliography_commands) and none more often than the build had it: an option that moved to another command,
    or a copy inserted since, prints other entries or none the drag saw. Code, not the line diff: the diff can miss a
    line repeated all over the file (carry_range), and an edited comment changes nothing printed."""
    return not Counter(bibliography_commands(lines, kept)) - Counter(bibliography_commands(built, command))


def pick(D: Doc, request: Selection, ctx: PickContext) -> Picked | figure.PickedElement | PickedRegion | PickRefusal:
    """Dragged region -> source line range + range ladder, for document D and a selection parsed by
    limn.pins.location.input.parse_pick: the region of a document whose pins are regions (D.view_only;
    PickedRegion), the traced range (Picked), a figure element's lines (figure.PickedElement), or why the region cannot
    be traced to a manuscript line (PickRefusal).

    A figure document is traced through its build's element map first (location.figure.pick_figure, no pdftotext or
    SyncTeX); when that gives no lines, the region answer carries its element and reason. The map's lines are carried
    to the script as it is now the same way SyncTeX's are below, from that build's source record.

    This is the shell: it runs pdftotext and SyncTeX on the build's PDF, maps SyncTeX's file back to the checkout,
    reads the file and weighs the region's tokens, then lets limn.pins.location.range_choice.trace_range choose between the two paths.
    The build facts (a manuscript newer than the PDF, a running LaTeX build) and the overlaps are read after that.

    SyncTeX's lines are numbers in the file as that build read it. When the build kept those lines (its source record,
    BuildOnScreen.built_lines), the range is first carried over to the file as it is now (synctex_lines.carry_range), so an
    edit made since the build does not put the answer on whatever moved into those numbers. A range whose text is gone
    leaves SyncTeX without an answer: the text path may still find the words, and NoSourceHere is the answer when it
    does not. A build without the record (made by an older Limn) is answered with SyncTeX's numbers as they are.

    A drag on a bibliography is weighed against the entries that build printed before anything else is said of it, and
    answers the entry's lines in the .bib when one is certain (_entry_place).

    biblatex's entries are numbered by the .tex line that printed them, which holds none of their words. They are
    still answered as that line, so a reviewer can leave a note on an entry, but the text path does not compete: a
    sentence that repeats an entry's title would otherwise take the pin with a full score. The print command is
    recognized in the lines the build read and replaces SyncTeX's range before it is carried, so the line TeX read
    after it is not what the pin follows, and a command deleted since leaves no source.

    The page directory is the build on screen at drag time (pdf_build, META.pages_build). A drag made after a rebuild
    finishes but before the viewer switches pages uses coordinates from the old layout, so it's traced back
    against that build's PDF and returned as pdf_build in the response - the viewer carries that value
    through unchanged when saving the pin (/api/pin) to record "which build's coordinates these are" (§Position estimation).

    The last step runs SyncTeX the other way (range_boxes) and answers where the chosen range prints on that build's
    pages, so the mark the person sees covers the lines the agent receives (docs/adr/0049-pin-marks-follow-the-range.md)."""
    pdir, page, box, (pw, ph), frac = request.pdir, request.page, request.box, request.size, request.frac
    x0, y0, x1, y1 = box
    publication = ctx.builds.publication(D, pdir.name, ctx.state)
    fallback: figure.FigureFallback | None = None
    if D.has_element_map:
        on_map = figure.pick_figure(
            D,
            page,
            frac,
            pdir,
            ctx.builds.selection(D, pdir.name, page, figure.drag_frac(box, (pw, ph))),
            ctx.root,
            ctx.state,
            ctx.overlaps,
            publication.running,
            publication.built_lines,
            ctx.counted,
        )
        if isinstance(on_map, figure.PickedElement):
            return on_map
        fallback = on_map
    pdf = publication.pdf
    geometry = ctx.geometry.read(pdf)
    turned = source.rendered_turn(geometry, page, request.size)
    if fallback is not None:
        rtext = source.region_text(pdf, page, x0, y0, x1, y1, ctx.words, turned)
        region = _pick_region(D, pdir, page, box, (pw, ph), frac, rtext, ctx.root, publication)
        return replace(region, el=fallback.el, fallback=fallback.reason, path_names=fallback.path_names)
    if D.view_only:
        rtext = source.region_text(pdf, page, x0, y0, x1, y1, ctx.words, turned)
        return _pick_region(D, pdir, page, (x0, y0, x1, y1), (pw, ph), frac, rtext, ctx.root, publication)
    if D.has_line_map:
        rtext = source.region_text(pdf, page, x0, y0, x1, y1, ctx.words, turned)
        hit = publication.line_hit
        selected = hit(PageNumber(page), figure.drag_frac(box, (pw, ph))) if hit else None
        if selected is not None:
            placed = _line_map_pick(request, ctx, publication, selected, rtext)
            if placed is not None:
                return placed
        return _pick_region(D, pdir, page, box, (pw, ph), frac, rtext, ctx.root, publication)
    known, names = _box_lines(D, request, turned, publication, ctx)
    sure = False
    match known:
        case OfNoLine():
            return NoSourceHere()
        case OfAnotherFile(input=number, lines=read):
            references = publication.references()
            if references is not None and named_bbl(names[number], references):
                entry = entry_read(read, references, ctx.root, ctx.state)
                if entry is not None:
                    return _entry_pick(request, ctx, publication, turned, entry)
            return _pick_by_points(D, request, turned, publication, ctx)
        case NotTold():
            return _pick_by_points(D, request, turned, publication, ctx)
        case OnLines(also=also):
            sure = True
        case CalledOn(also=also):
            pass
        case AmongLines():
            also = None
    placed = _placed_known(D, names[known.input], known, also, request, publication, ctx)
    asked = None if sure and placed is not None else _pick_by_points(D, request, turned, publication, ctx)
    if asked is not None and (placed is None or _stands(asked, placed, known)):
        return asked
    assert placed is not None
    rtext = source.region_text(pdf, page, x0, y0, x1, y1, ctx.words, turned)
    return _picked(placed, rtext, request, publication, ctx)


def _stands(asked: Picked | PickRefusal, placed: "_Placed", known: BoxLines) -> bool:
    """Whether the answer that SyncTeX's points and the drag's text gave (asked) stands beside what the page's record says
    of the box (known, placed): where the record cannot tell which of its lines the box is on, an answer within those;
    where a macro's text is in the box, any, as the text may be its definition's; and one in another file, which writes
    what is printed at those lines. A refusal or a weak match does not, nor do lines of the same file that set nothing: the
    end of an align, which SyncTeX names for each of its rows. A biblatex print command among the record's lines stands
    however weak its match is: none of its entries' words are in the manuscript (bibliography_command)."""
    match asked, known:
        case Picked(file=file, traced=Traced(raw_lo=lo, raw_hi=hi)), AmongLines() if (
            file == placed.file.path
            and placed.raw[0] <= lo <= hi <= placed.raw[1]
            and bibliography_command(placed.lines, (lo, hi)) == (lo, hi)
        ):
            return True
        case Picked(file=file, traced=Traced(raw_lo=lo, raw_hi=hi)), _known if file == placed.file.path and all(
            map(is_bare, placed.lines[lo - 1 : hi])
        ):
            return False
        case Picked(traced=Traced(weak=False)), CalledOn():
            return True
        case Picked(file=file, traced=Traced(weak=False, raw_lo=lo, raw_hi=hi)), _known:
            return file != placed.file.path or placed.raw[0] <= lo <= hi <= placed.raw[1]
        case Picked() | GeneratedFile() | GeneratedIndex() | GeneratedGlossary() | GeneratedCode(), _:
            return False
        case SynctexOutside() | SourceUnreadable() | SourceNotNamed() | NoSourceHere(), _:
            return False


def _file_named(src: Path, ctx: PickContext) -> ManuscriptFile | TreePathRefusal:
    """The file of the tree that SyncTeX names src, or why there is none. A .vrb is what beamer wrote a fragile frame in:
    one in the tree is left from a build run there, and no manuscript."""
    return NotAFile() if src.suffix == ".vrb" else file_in_tree(str(src), ctx.root, ctx.state)


def _pick_by_points(
    D: Doc, request: Selection, turned: TurnedPage | None, publication: BuildOnScreen, ctx: PickContext
) -> Picked | PickRefusal:
    """The lines of a drag from what SyncTeX names at points of its box, weighed against the drag's text (trace_range):
    the answer for a build without a record of the page or of what it read, and for a box whose words do not tell their
    lines."""
    page, pdf = request.page, publication.pdf
    x0, y0, x1, y1 = request.box
    answers: source.PointAnswers = {}
    told = _line_by_points(pdf, request, turned, answers, ctx)
    sy = None if told is None else told.hit
    src = to_source(D, sy[0]) if sy else D.main
    if src.suffix in (".bbl", ".bib"):
        entry = _entry_place(request, ctx, publication, turned, sy[0]) if sy else None
        return GeneratedFile(src.suffix) if entry is None else _entry_pick(request, ctx, publication, turned, entry)
    found = _file_named(src, ctx)
    if not is_utf8(str(src)) and sy and src != Path(sy[0]):
        return SourceNotNamed(src)
    if not isinstance(found, ManuscriptFile):
        if found in (NotAFile(), OutsideTree()) and sy:
            generated = _build_output(sy[0], D.build)
            if generated is not None:
                return generated
        return SynctexOutside(src)
    # The region's printed text is read only now - every refusal above is SyncTeX's answer alone, and GET
    # /api/pair-place asks up to nine points (#612) - but before the file's lines: the token cache keys their weights
    # by the file's identity read after them (_text_traced), so pdftotext must not run between the two while the file
    # may be saved.
    rtext = source.region_text(pdf, page, x0, y0, x1, y1, ctx.words, turned)
    # Read whichever path wins: the forward pass below needs that build's lines even when SyncTeX gave no range and
    # the region's words placed the drag.
    built = publication.built_lines(found.path)
    # Which lines of a range that leaves one paragraph the box is on, a display or a table that ends there or a text
    # beside what SyncTeX names its white space for, is told by the lines of what it prints. Asking for them starts tools
    # too, so it is done here, by the lines SyncTeX numbers, and not for a range within a paragraph.
    named: set[int] = set()
    numbered = tex_lines(found) if built is None else built
    ranged = dict(enumerate(numbered[sy[1] - 1 : sy[2]], sy[1])) if sy else {}
    if sy and len(ranged) > 1 and leaves_paragraph(ranged.values()):
        held = _held(ctx, pdf, page, request, turned)
        named = source.named_lines(pdf, page, answers, sy[0], dict(enumerate(numbered, 1)), held, (sy[1], sy[2]))
        sy = (sy[0], *reaching(sy[1], sy[2], named))
    lines, mtime = found.snapshot()
    if not lines:
        return SourceUnreadable(found.path)
    # SyncTeX numbers the lines that build read; everything below works on the file as it is now.
    synctex = (sy[1], sy[2]) if sy else None
    middle = source.middle_lines(answers, sy[0]) if sy else []
    stands = False
    command = None
    if sy is not None:
        words = partial(_held, ctx, pdf, page, request, turned)
        command = _print_command(
            lines if built is None else built, sy[1:], lambda: source.lines_of_words(pdf, page, sy[0], words())
        )
    # The one line named may only have ended the paragraph whose last word was dragged: that word is on the line above. A
    # print command is what its entries are named by, so there it is not asked.
    only = named or set(ranged)
    # A line TeX set a whole block at stands for all of it: the drag's words, short and common ones too, tell which line
    # of the block writes them.
    whole = whole_blocks(numbered, min(only)) if command is None and len(only) == 1 else []
    said = said_once(numbered, whole, rtext)
    if command is not None:
        entry = _entry_place(request, ctx, publication, turned)
        if entry is not None:
            return _entry_pick(request, ctx, publication, turned, entry)
        synctex = command
    elif said is not None:
        synctex, named, middle = said, set(range(said[0], said[1] + 1)), [said[0]]
    elif not whole and len(only) == 1 and (ended := last_words_above(numbered, min(only), rtext)) is not None:
        synctex, named, middle = (ended, ended), {ended}, [ended]
    if synctex is not None and built is not None:
        carried = carry_range(built, lines, synctex[0], synctex[1])
        stands = carried is not None and carried.whole
        now = {number: carry_range(built, lines, number, number) for number in set(middle)}
        middle = [place.lo for number in middle if (place := now[number]) is not None]
        # A range that stands whole moved as one piece; the lines of any other are not those SyncTeX named.
        named = {line + carried.lo - synctex[0] for line in named} if carried and carried.whole else set()
        synctex = None if carried is None else (carried.lo, carried.hi)
    # What survives of a print command's lines must still hold one: a \label left between two deleted commands is no
    # entry. A command that outlived the other's deletion answers alone, but only commands the build had: one inserted
    # since with other code, or one above the carried lines, printed other entries.
    if command is not None and synctex is not None:
        kept = bibliography_command(lines, synctex)
        if (
            kept is not None
            and built is not None
            and (kept[0] < synctex[0] or not _outlived(built, lines, command, kept))
        ):
            kept = None
        synctex = kept
    near = partial(
        _placed_near, D, found, lines, mtime, synctex, middle, stands, rtext, request, publication, ctx, named=named
    )
    placed = near(by_words=command is None)
    if placed is not None and placed.traced.by_macro:
        beside = source.text_beside(ctx.words.read(pdf, page, turned), x0, y0, x1, y1)
        if not stands_beside(placed.lines, *placed.raw, beside):
            # The drag is no part of the text that calls the macro (a page's header): the macro's text is left where it
            # is defined.
            placed = near(lend=False)
    if command is None and (x1 > x0 or y1 > y0) and not (found.path == D.main and not reads_files(lines)):
        elsewhere = _placed_elsewhere(D, placed, found.path, rtext, request, publication, ctx, answers, told, turned)
        placed = elsewhere or placed
    if placed is None:
        return NoSourceHere()
    if sy is not None and command is None and placed.file.path == found.path:
        # In the lines of the file as it is now, as the answer is.
        apart = source.lines_apart(
            pdf, page, answers, sy[0], (sy[1], sy[2]), partial(_held, ctx, pdf, page, request, turned)
        )
        if built is not None:
            carried_apart = (carry_range(built, lines, number, number) for number in apart)
            apart = [place.lo for place in carried_apart if place is not None]
        placed = _beside_far(placed, apart)
    answer = _picked(placed, rtext, request, publication, ctx)
    if said is not None and placed.file.path == found.path:
        # The drag's words are written on those lines and nowhere else TeX may have printed them from, however common they
        # are.
        share = held_share(rtext, placed.lines, *placed.raw) or 0.0
        score = max(answer.traced.score or 0.0, round(share, 2))
        answer = replace(answer, traced=replace(answer.traced, via="text", score=score, weak=score < WEAK_SCORE))
    return _as_sure_as(told, answer, found.path)


def _print_command(
    lines: Sequence[str], synctex: tuple[int, int], printed: Callable[[], tuple[int, int] | None]
) -> tuple[int, int] | None:
    """The lines of the biblatex print command that a drag's points (synctex, the range they give of lines) belong to
    (bibliography_command), or None. Where the range holds lines of such a command and others, a point of the box may only
    have been in the blank beside the list, which is the text's there. Then the command still answers when the words of
    the box tell it and nothing else: printed asks SyncTeX for the lines of these."""
    command = bibliography_command(lines, synctex)
    if command is not None or not any(
        bibliography_command(lines, (number, number)) for number in range(synctex[0], synctex[1] + 1)
    ):
        return command
    told = printed()
    return None if told is None else bibliography_command(lines, told)


def _line_by_points(
    pdf: Path, request: Selection, turned: TurnedPage | None, answers: source.PointAnswers, ctx: PickContext
) -> source.BoxLine | None:
    """The lines SyncTeX names at points of request's box, which answers is filled with: those the box prints, and not
    the line its page was put out at (source.beside_blank); None when it names no line at any of them."""
    page = request.page
    hit = source.by_synctex(pdf, page, *request.box, turned, answers)
    if hit is None:
        return None
    height = request.size[1] if turned is None else turned.paper.height
    held = partial(_held, ctx, pdf, page, request, turned)
    return source.beside_blank(
        pdf, page, hit, answers, held, lambda: source.level_words(ctx.words.read(pdf, page, turned), turned), height
    )


def _picked(placed: "_Placed", rtext: str, request: Selection, publication: BuildOnScreen, ctx: PickContext) -> Picked:
    """The answer for the drag's text rtext placed in a manuscript file. Its lines are kept as the version counted in."""
    ctx.counted.put(str(placed.file), placed.mtime, placed.lines)
    traced = placed.traced
    return Picked(
        file=placed.file.path,
        page=request.page,
        traced=traced,
        n_lines=len(placed.lines),
        snippet=snippet(placed.lines, traced.lo, traced.hi),
        frac=request.frac,
        quote=truncate_quote(joined_rows(rtext, placed.lines, PDF_QUOTE_MAX), PDF_QUOTE_MAX),
        overlaps=ctx.overlaps(str(placed.file), traced.lo, traced.hi),
        pdf_build=request.pdir.name,
        stale=publication.stale and not (placed.stands and traced.via == "synctex"),
        building=publication.latex_running,
        boxes=placed.boxes,
        src_mtime=placed.mtime,
    )


@dataclass(frozen=True)
class _Placed:
    """An answer in one manuscript file: the file, its lines now and the mtime they were read at, the traced range,
    whether the build's own lines of that range stand whole in the file now, and where its default range prints on the
    build's pages."""

    file: ManuscriptFile
    lines: Sequence[str]
    mtime: float
    traced: Traced
    stands: bool
    boxes: tuple[MarkPiece, ...]

    @property
    def raw(self) -> tuple[int, int]:
        """The lines the answer's path gave, before the ladder."""
        return self.traced.raw_lo, self.traced.raw_hi

    def held(self, text: str) -> float | None:
        """The share of the drag's words and numbers the default range holds (tex_words.held_share)."""
        return held_share(text, self.lines, self.traced.lo, self.traced.hi)

    def on(self, request: Selection) -> float:
        """The share of the dragged box that the range's boxes cover, asked at 8 x 8 points."""
        (x0, y0, x1, y1), (width, height) = request.box, request.size
        here = [frac for page, frac in self.boxes if page == request.page]
        points = [
            ((x0 + (x1 - x0) * (i + 0.5) / 8) / width, (y0 + (y1 - y0) * (j + 0.5) / 8) / height)
            for i in range(8)
            for j in range(8)
        ]
        covered = sum(1 for px, py in points if any(x <= px <= x + w and y <= py <= y + h for x, y, w, h in here))
        return covered / len(points)


# Reads where the words of one page of one build came from: (page, that page as rendered) -> its words; None where the
# build kept no record of it (TracedPages.read).
_PageTracer: TypeAlias = Callable[[int, TurnedPage | None], TracedPage | None]


def _page_tracer(
    D: Doc,
    pdf: Path,
    built_lines: Callable[[Path], Sequence[str] | None],
    page_words: source.PageWordsCache,
    traced: TracedPages,
) -> _PageTracer:
    """The reader of the pages of the build of D whose PDF is pdf, by the run's caches; built_lines gives a file's lines as
    that build read them."""
    built: dict[str, Sequence[str] | None] = {}

    def read(name: str) -> Sequence[str] | None:
        """The lines of an input as the build read them."""
        if name not in built:
            built[name] = built_lines(to_source(D, name))
        return built[name]

    def page_of(page: int, turned: TurnedPage | None) -> TracedPage | None:
        """The page's words where SyncTeX has them, with where each came from."""
        return traced.read(pdf, page, lambda: source.level_words(page_words.read(pdf, page, turned), turned), read)

    return page_of


def _box_lines(
    D: Doc, request: Selection, turned: TurnedPage | None, publication: BuildOnScreen, ctx: PickContext
) -> tuple[BoxLines, Mapping[int, str]]:
    """The lines the words in request's box came from, by the build's own record of the page, with the inputs' names by
    their number. NotTold for a build that kept no record of the page or of the lines it read, and for one that read a
    file whose name no record can hold: its paragraphs would be told by the ones most like them."""
    page = _page_tracer(D, publication.pdf, publication.built_lines, ctx.words, ctx.traced)(request.page, turned)
    if page is None or not all(map(is_utf8, page.names.values())):
        return NotTold(), {}
    box = request.box if turned is None else turned.source_rect(*request.box)
    words = [
        TracedWord(len(word.text), is_number(word), came, side)
        for word, came, side in zip(page.words, page.came, sides(page.words, *box), strict=True)
    ]
    return box_lines(words, page.order), page.names


def _line_now(built: Sequence[str], lines: Sequence[str], line: int) -> int | None:
    """Where a line the build read stands in the file now, None when it is gone."""
    place = carry_range(built, lines, line, line)
    return None if place is None else place.lo


def _placed_known(
    D: Doc,
    name: str,
    known: OnLines | AmongLines | CalledOn,
    other: SourceLine | None,
    request: Selection,
    publication: BuildOnScreen,
    ctx: PickContext,
) -> _Placed | None:
    """The answer on known's lines of the input `name`, as the build read it, with the line that they leave out and the box
    may be on (other); None when it is a generated bibliography or frame, no file of the tree, or those lines do not stand whole in
    the file now."""
    src = to_source(D, name)
    if src.suffix in (".bbl", ".bib", ".vrb"):
        return None
    match file_in_tree(str(src), ctx.root, ctx.state):
        case ManuscriptFile() as file:
            lines, mtime = file.snapshot()
        case BadPath() | NotAFile() | OutsideTree():
            return None
    built = publication.built_lines(file.path)
    carried = None if built is None or not lines else carry_range(built, lines, known.lo, known.hi)
    if built is None or carried is None or not carried.whole:
        return None
    now = {line: _line_now(built, lines, line) for share in known.shares for line in share.lines}
    also = None if other is None else _line_now(built, lines, other)

    def held(first: int, last: int) -> float:
        """The share of the drag's letters that came from lines first..last of the file now."""
        return sum(
            share.part
            for share in known.shares
            if any(at is not None and first <= at <= last for at in map(now.get, share.lines))
        )

    traced = known_range(lines, carried.lo, carried.hi, ctx.envs, held, also, known.is_part)
    return _placed(D, file, lines, mtime, traced, True, request, publication, ctx)


def _held(
    ctx: PickContext, pdf: Path, page: int, request: Selection, turned: TurnedPage | None
) -> Sequence[source.PageWord]:
    """The words request's box holds on the page (source.held_words)."""
    return source.held_words(ctx.words.read(pdf, page, turned), *request.box, turned)


def _beside_far(here: _Placed, apart: Sequence[int]) -> _Placed:
    """here, the answer in SyncTeX's file, with the first of the far lines the box prints too (apart, of the file as it is
    now) that the answer does not hold as its split: a box over both columns of a page is on two places, and the answer
    is one of them. An answer that carries a warning already keeps it."""
    traced = here.traced
    other = next((line for line in apart if not traced.lo <= line <= traced.hi), None)
    if other is None or traced.weak or traced.split is not None:
        return here
    return replace(here, traced=replace(traced, split=(traced.raw_lo, other)))


def _as_sure_as(told: source.BoxLine | None, answer: Picked, file: Path) -> Picked:
    """answer, as a 0% match when it is in the file SyncTeX named and that may be the next page's line (told): what of the
    drag's text those lines hold may be written where the drag is as well. An answer that carries that warning already
    keeps its score, and one in another file does not rest on what SyncTeX named."""
    if told is None or told.sure or answer.file != file or answer.traced.weak:
        return answer
    return replace(answer, traced=replace(answer.traced, score=0.0, weak=True, split=None))


def _placed(
    D: Doc,
    file: ManuscriptFile,
    lines: Sequence[str],
    mtime: float,
    traced: Traced,
    stands: bool,
    request: Selection,
    publication: BuildOnScreen,
    ctx: PickContext,
) -> _Placed:
    """traced in file, whose lines were read at mtime, with where its default range prints on that build
    (range_boxes)."""
    marks = range_boxes(
        D,
        file.path,
        publication.built_lines(file.path),
        lines,
        publication.pdf,
        request.pages,
        publication.input_names(file.path),
        built_lines=publication.built_lines,
        geometry_cache=ctx.geometry,
        page_words=ctx.words,
        traced_pages=ctx.traced,
    ).pieces
    return _Placed(file, lines, mtime, traced, stands, marks(traced.lo, traced.hi))


def _placed_near(
    D: Doc,
    found: ManuscriptFile,
    lines: Sequence[str],
    mtime: float,
    synctex: tuple[int, int] | None,
    middle: Sequence[int],
    stands: bool,
    rtext: str,
    request: Selection,
    publication: BuildOnScreen,
    ctx: PickContext,
    *,
    named: Collection[int],
    by_words: bool = True,
    lend: bool = True,
) -> _Placed | None:
    """The answer for the drag's text rtext in SyncTeX's file found, whose lines, read at mtime, are lines now and
    SyncTeX's range there synctex (stands: its own lines stand there whole; middle: the lines there the middle of the
    drag is on), or in a file read where that range lies; None when neither path gives a range. named and by_words as
    trace_range takes them, lend as macro_calls does.

    What SyncTeX's lines print without words of their own (\\maketitle, an externalized picture's \\end) may be written
    in a file read there; a print command's entries are no file's words (by_words=False). A macro those lines call may
    be defined in such a file as well: a name's text is then the calling line's words, and rows, a sentence or a name on
    a line of its own are picked where they are written (MacroCalls.kept)."""
    ranged = synctex if by_words else None  # SyncTeX's range where other lines may hold its words
    called = NO_CALLS if ranged is None else macro_calls(lines, ranged, middle=middle, lend=lend)
    traced = _text_traced(rtext, found, lines, synctex, ctx, by_words=by_words, called=called, named=named)
    if traced is None:
        return None
    if ranged is not None:
        wordless = prints_no_word(lines, *ranged)
        if wordless or ((traced.via == "text" or traced.weak) and calling_lines(lines, ranged)):
            match _inputs_read(D, found, lines, ranged, ctx):
                case NotAllRead():
                    pass
                case list() as read:
                    if read:
                        defined = [text for _file, text, _mtime in read]
                        called = macro_calls(lines, ranged, defined, middle=middle, lend=lend)
                        traced = _text_traced(rtext, found, lines, ranged, ctx, called=called, named=named) or traced
                    weighed = [
                        _weighed(rtext, file, text, ctx) for file, text, _mtime in read if wordless or called.kept
                    ]
                    match other_file(traced, lines, ranged, weighed, rtext, called.names):
                        case InOtherFile(index=index, traced=there):
                            found, lines, mtime = read[index]
                            traced = there
                        case Traced() as here:
                            traced = here
    return _placed(D, found, lines, mtime, traced, stands, request, publication, ctx)


def _placed_elsewhere(
    D: Doc,
    here: _Placed | None,
    home: Path,
    rtext: str,
    request: Selection,
    publication: BuildOnScreen,
    ctx: PickContext,
    answers: source.PointAnswers,
    told: source.BoxLine | None,
    turned: TurnedPage | None,
) -> _Placed | None:
    """The answer in another manuscript file than SyncTeX's (home), when here, the answer there, cannot be what was
    dragged; None when here stands.

    TeX sets a tabularx's X columns, and the strut of every row, with the file and line it is reading when the page is
    put out, long after the table's file was read: in a manuscript split with \\input, SyncTeX named the main file's
    \\end{document} for a table of another file. here cannot be what was dragged when its lines hold less than half of
    the words and numbers printed there (rtext), or print elsewhere on the page. The other files asked are those some
    of the drag's own points are in (answers), and when none of them holds it, those the words right beside the box
    are in (source.hits_beside, which goes past a word named for the line told.passed as well, though answers no longer
    has it: source.beside_blank). One is the answer only where it holds half of the drag's words or more and its lines
    print over half of the box or more: a file that merely repeats the words prints them somewhere else. Where none is,
    and here holds nothing of the drag on a line that prints nothing (prints_nothing), here is answered as a weak match:
    a row of numbers has no word whose absence would say so."""
    share = held_share(rtext, [], 1, 0) if here is None else here.held(rtext)
    if share is None or (here is not None and share >= MOST and (not here.boxes or here.on(request) > 0)):
        return None
    asked = {home}

    def best(hits: Sequence[tuple[str, int]], inside: bool) -> _Placed | None:
        """The best answer in the files hits name, not asked before: the one holding most of the drag, the file named
        most often first. inside: the hits are the drag's own points, so their lines are SyncTeX's range there."""
        named: dict[Path, list[int]] = {}
        for name, line in hits:
            named.setdefault(to_source(D, name), []).append(line)
        found: list[_Placed] = []
        for path, numbers in sorted(named.items(), key=lambda item: -len(item[1])):
            if path in asked or path.suffix in (".bbl", ".bib"):
                continue
            asked.add(path)
            placed = _placed_in(D, path, numbers if inside else [], rtext, request, publication, ctx)
            if placed is not None:
                found.append(placed)
        return max(found, key=lambda placed: placed.held(rtext) or 0.0, default=None)

    there = best([hit for hit in answers.values() if hit is not None], True)
    if there is None:
        words = ctx.words.read(publication.pdf, request.page, turned)
        own = {None if told is None else told.passed, *answers.values()}
        there = best(source.hits_beside(publication.pdf, request.page, *request.box, words, turned, own), False)
    if there is None and here is not None and share == 0 and prints_nothing(here.lines, *here.raw):
        return replace(here, traced=replace(here.traced, score=0.0, weak=True, split=None))
    return there


MOST = 0.5  # the share of a drag's words, and of its box, that an answer in another file accounts for


def _placed_in(
    D: Doc,
    path: Path,
    numbers: Sequence[int],
    rtext: str,
    request: Selection,
    publication: BuildOnScreen,
    ctx: PickContext,
) -> _Placed | None:
    """The answer for rtext in the manuscript file path, numbers being the lines of it SyncTeX named for the drag's
    points, or None when it is no file of the tree, does not hold MOST of the drag, or prints on less of the box. Lines
    that print too scattered to have boxes stand where SyncTeX named the file for the drag's own points."""
    match file_in_tree(str(path), ctx.root, ctx.state):
        case ManuscriptFile() as file:
            lines, mtime = file.snapshot()
        case BadPath() | NotAFile() | OutsideTree():
            return None
    if not lines:
        return None
    named = synctex_range([(str(path), number) for number in numbers])
    synctex = None if named is None else (named[1], named[2])
    built = publication.built_lines(file.path)
    stands = False
    if synctex is not None and built is not None:
        carried = carry_range(built, lines, *synctex)
        synctex = None if carried is None else (carried.lo, carried.hi)
        stands = carried is not None and carried.whole
    called = NO_CALLS if synctex is None else macro_calls(lines, synctex)
    traced = _text_traced(rtext, file, lines, synctex, ctx, called=called)
    if traced is None or (held_share(rtext, lines, traced.lo, traced.hi) or 0.0) < MOST:
        return None
    placed = _placed(D, file, lines, mtime, traced, stands, request, publication, ctx)
    return placed if placed.on(request) >= MOST or (numbers and not placed.boxes) else None


def synctex_answers(D: Doc, request: Selection, ctx: PickContext) -> bool:
    """Whether SyncTeX names any line for request's box on the PDF of the build it names (source.by_synctex, the same
    sampling pick runs) - for a caller that got NoSourceHere and must tell "no text here" from "text the manuscript no
    longer holds" (GET /api/pair-place). Runs SyncTeX; reads and writes nothing else."""
    pdf = ctx.builds.publication(D, request.pdir.name, ctx.state).pdf
    geometry = ctx.geometry.read(pdf)
    x0, y0, x1, y1 = request.box
    turned = source.rendered_turn(geometry, request.page, request.size)
    return source.by_synctex(pdf, request.page, x0, y0, x1, y1, turned) is not None


def _line_map_pick(
    request: Selection,
    ctx: PickContext,
    publication: BuildOnScreen,
    selected: LinesOfDrag,
    text: str,
) -> Picked | None:
    """Require a surviving range on the exact source snapshot that produced the drag. When another line wrote part of the
    drag, the answer says so: it names the line if the file has it, else it is weak."""
    name, first, last = selected.file, selected.lo, selected.hi
    match file_in_tree(str(name), ctx.root, ctx.state):
        case ManuscriptFile() as found:
            if found.path != name:
                return None
        case BadPath() | NotAFile() | OutsideTree():
            return None
    lines, mtime = found.snapshot()
    built = publication.built_lines(found.path)
    if not built or not lines or last > len(built):
        return None
    carried = carry_range(built, lines, first, last)
    if carried is None or not carried.whole:
        return None
    lo, hi = carried.lo, carried.hi
    also = None if selected.also is None else _line_now(built, lines, selected.also)
    split = None if also is None or lo <= also <= hi else (lo, also)
    weak = selected.share < 1 and split is None
    score = selected.share if weak else None
    rungs = [raw_rung(lines, lo, hi)]
    traced = Traced(publication.line_via, lo, hi, score, lo, hi, "lines", rungs, "raw", weak, split)
    boxes = publication.line_boxes
    ctx.counted.put(str(found), mtime, lines)
    return Picked(
        file=found.path,
        page=request.page,
        traced=traced,
        n_lines=len(lines),
        snippet=snippet(lines, lo, hi),
        frac=request.frac,
        quote=truncate_quote(joined_rows(text, lines, PDF_QUOTE_MAX), PDF_QUOTE_MAX),
        overlaps=ctx.overlaps(str(found), lo, hi),
        pdf_build=request.pdir.name,
        stale=False,
        building=publication.running,
        boxes=line_map_mark(boxes(found.path, first, last)) if boxes else (),
        src_mtime=mtime,
    )


def _boxed(words: Iterable[source.PageWord]) -> list[PrintedWord]:
    """Words as entry_service weighs them."""
    return [((word.left, word.top, word.right, word.bottom), word.text) for word in words]


def entry_marks(
    references: PrintedReferences,
    pdf: Path,
    pages: Sequence[tuple[float, float]],
    *,
    geometry_cache: source.PageGeometryCache | None = None,
) -> EntryMarks:
    """The asker for where the entries of a .bib print on one build (builds.contracts.EntryMarkComputation)."""
    geometry = geometry_cache or source.PageGeometryCache()
    return entry_service.entry_marks(
        references, lambda: map(_boxed, source.displayed_words(pdf, pages, geometry)), pages
    )


def _entry_place(
    request: Selection, ctx: PickContext, publication: BuildOnScreen, turned: TurnedPage | None, bbl: str | None = None
) -> EntryPlace | None:
    """The .bib entry the drag is on, None when that is not certain (entry_service.entry_at). bbl is the .bbl SyncTeX
    named, where it named one: only the build's own is known. A point holds no line of print, so it asks for nothing:
    GET /api/pair-place traces up to nine of them (#612)."""
    if request.box[1] == request.box[3]:
        return None
    references = publication.references()
    if references is None or (bbl is not None and not named_bbl(bbl, references)):
        return None
    words = ctx.words.read(publication.pdf, request.page, turned)
    return entry_at(_boxed(words), request.box, references, ctx.root, ctx.state)


def _entry_pick(
    request: Selection, ctx: PickContext, publication: BuildOnScreen, turned: TurnedPage | None, entry: EntryPlace
) -> Picked:
    """The answer for a drag on that entry: its lines in the .bib as it is now, without a ladder. It is not stale,
    as the entry was found by its key today, and carries no boxes: the mark is the dragged rectangle."""
    lo, hi = entry.lo, entry.hi
    text = source.region_text(publication.pdf, request.page, *request.box, ctx.words, turned)
    ctx.counted.put(str(entry.file), entry.mtime, entry.lines)
    return Picked(
        file=entry.file.path,
        page=request.page,
        traced=Traced("bib", lo, hi, None, lo, hi, "lines", [raw_rung(entry.lines, lo, hi)], "raw", False, None),
        n_lines=len(entry.lines),
        snippet=snippet(entry.lines, lo, hi),
        frac=request.frac,
        quote=truncate_quote(joined_rows(text, entry.lines, PDF_QUOTE_MAX), PDF_QUOTE_MAX),
        overlaps=ctx.overlaps(str(entry.file), lo, hi),
        pdf_build=request.pdir.name,
        stale=False,
        building=publication.latex_running,
        src_mtime=entry.mtime,
    )


INPUTS_READ = 8  # the files read where SyncTeX's range lies that one pick weighs at most


@dataclass(frozen=True)
class NotAllRead:
    """Some file read where SyncTeX's range lies cannot be weighed (_inputs_read): there are more than INPUTS_READ, one
    is named outside the manuscript tree, or one cannot be read (not UTF-8). A file left unweighed may hold the words
    as well as the one weighed."""


def _text_traced(
    rtext: str,
    found: ManuscriptFile,
    lines: Sequence[str],
    synctex: tuple[int, int] | None,
    ctx: PickContext,
    *,
    by_words: bool = True,
    called: MacroCalls = NO_CALLS,
    named: Collection[int] = (),
) -> Traced | None:
    """trace_range over found's lines for the region's printed text rtext, its words weighed in that file (the
    process's token cache, keyed by the file's identity) and SyncTeX's range in that file, or None for the text path
    alone; called is what the macros that range calls print, named the lines SyncTeX names for what the box prints. None
    when neither path gives a range."""
    key = source.file_key(found)
    tw = ctx.tokens.weights(rtext, lines, key)
    printed = printed_words(rtext, ctx.tokens.spellings(rtext, lines, key))
    return trace_range(tw, lines, synctex, ctx.envs, printed, by_words=by_words, called=called, named=named)


def _weighed(rtext: str, found: ManuscriptFile, lines: Sequence[str], ctx: PickContext) -> Weighed:
    """found's lines with the region's printed text rtext weighed in that file (the process's token cache, keyed by
    the file's identity) and the text path's answer there, for other_file."""
    key = source.file_key(found)
    tw = ctx.tokens.weights(rtext, lines, key)
    printed = printed_words(rtext, ctx.tokens.spellings(rtext, lines, key))
    return Weighed(lines, tw, trace_range(tw, lines, None, ctx.envs, printed))


def _inputs_read(
    D: Doc, found: ManuscriptFile, lines: Sequence[str], synctex: tuple[int, int], ctx: PickContext
) -> list[tuple[ManuscriptFile, list[str], float]] | NotAllRead:
    """The manuscript files read where SyncTeX's range lies in found (input_names over input_spans) with their lines
    and the mtime those were read at, in source order: for each name, the first file TeX tries that is a file in the
    tree, relative to the main file's folder, where latexmk runs. Not found itself, none twice, none without readable
    lines. A name that is no file in the tree (glyphtounicode, which TeX finds in its own tree) reads nothing.

    NotAllRead when there are more names than INPUTS_READ, so a preamble that reads many files costs no reads, a
    name lies outside the tree, which the server does not read, or a file cannot be read. Reads those files."""
    names = input_names(lines, input_spans(lines, synctex))
    if len(names) > INPUTS_READ:
        return NotAllRead()
    read: list[tuple[ManuscriptFile, list[str], float]] = []
    seen = {found.path}
    for tried in names:
        for name in tried:
            match file_in_tree(str(D.main.parent / name), ctx.root, ctx.state):
                case ManuscriptFile() as file if file.path not in seen:
                    seen.add(file.path)
                    try:
                        text, mtime = file.snapshot_checked()
                    except ManuscriptReadError:
                        return NotAllRead()
                    if text:
                        read.append((file, text, mtime))
                    break
                case ManuscriptFile():
                    break
                case NotAFile():
                    continue
                case BadPath() | OutsideTree():
                    return NotAllRead()
    return read


def _plain(name: str) -> SyncTeXInputName:
    """An input's name without the dots and double slashes that spell one file in several ways."""
    return SyncTeXInputName(os.path.normpath(name))


@dataclass(frozen=True)
class _Slides:
    """The slides of a build of a deck, asked where a range of one file prints: what the build recorded of its pages, the
    reader of a page's words, the names (own) and the lines of the file as the build read it, every page as (width, height)
    in points and how each is shown."""

    record: PagesRecord
    tracer: _PageTracer
    own: Collection[SyncTeXInputName]
    lines: Sequence[str]
    pages: Sequence[tuple[float, float]]
    geometry: source.PageGeometry | None

    def pieces(self, lo: SourceLine, hi: SourceLine) -> Iterator[MarkPiece]:
        """The pieces of lines lo..hi of the build on the slides that print them, by the words of each (slide_blocks). A
        slide shown turned or cropped has none."""
        slides = slides_of(
            {PageNumber(at.page): (_plain(at.name), SourceLine(at.line)) for at in self.record.shipped},
            [PageNumber(before) for name, before in self.record.opened if _plain(name) in self.own],
            self.own,
            lo,
            hi,
            PageNumber(len(self.pages)),
            {SourceLine(line) for line in again_lines(self.lines, lo)},
        )
        for page in slides:
            width, height = size = self.pages[page - 1]
            if width <= 0 or height <= 0 or source.rendered_turn(self.geometry, page, size) is not None:
                continue
            slide = self.tracer(page, None)
            if slide is None:
                continue
            tags = {InputTag(tag) for tag, name in slide.names.items() if _plain(name) in self.own}
            rows = [(int(page), *place) for place in slide_blocks(slide.words, slide.came, tags, lo, hi)]
            letters = median(word.bottom - word.top for word in slide.words)
            pad = page_pad(range_pad([(int(page), 0, 0, 0, letters)]), self.record.line_gaps.get(page))
            for _, x, y, w, h in grown_boxes(rows, pad, width, height):
                yield page, (x / width, y / height, w / width, h / height)


class RangeAsker(NamedTuple):
    """Where the ranges of one file of one build print, bound to that build's facts (range_boxes).

    `built` is which lines of the build a range of the file as it is today is, or None when nothing can be measured
    for it; `pieces` is where those lines print. The two share one reading of the line diff between the build's lines
    and today's, so the range a caller keys a kept answer by is the range the pieces it keeps were measured from
    (limn.builds.queries.BuildQueries.boxes)."""

    built: BuiltRange
    pieces: RangeBoxes


def range_boxes(
    D: Doc,
    file: Path,
    built: Sequence[str] | None,
    now: Sequence[str],
    pdf: Path,
    pages: Sequence[tuple[float, float]],
    names: Sequence[str] = (),
    line_boxes: Callable[[Path, SourceLine, SourceLine], tuple[MarkPiece, ...]] | None = None,
    built_lines: Callable[[Path], Sequence[str] | None] | None = None,
    *,
    geometry_cache: source.PageGeometryCache | None = None,
    page_words: source.PageWordsCache | None = None,
    traced_pages: TracedPages | None = None,
) -> RangeAsker:
    """Where a range of manuscript file `file` prints on `pdf`, bound to the facts of one answer: an asker whose
    `pieces` takes (lo, hi) and gives the mark's pieces, empty when there is none, and whose `built` gives the lines
    of the build those are measured from (RangeAsker). `built` is the file as the build whose PDF this is read it
    (None when that build kept no record), `now` the file as it is today - the same order as source.boxes_for_range
    takes them, because both are lines of one file and a swap would type-check - and `pages` every page of that
    build, so each piece can be measured against the page it is on.

    Both answers that carry a mark bind it here - POST /api/pick for its default range (above) and GET /api/snippet
    once per rung (service.PinLocationService.snippet) - so the two cannot drift: the PDF, the name the build copy
    gives the file, the lines that build read and the page sizes are chosen once, in one place, and the computation
    itself is shared (source.boxes_for_range). Binding also keeps the cost to one read of the build's facts per
    answer, not one per rung. The mark's piece count is BOX_LIMIT for both; a reader that wants another cap calls the
    computation directly (docs/adr/0049-pin-marks-follow-the-range.md).

    A line is read from SyncTeX once per answer, not once per rung: the ladder's rungs nest, so a snippet's three
    rungs ask for the drag's own line three times and for the paragraph's lines twice, and each name tried costs a process
    (13 ms measured on a 35-page document). The line diff of the two line lists is read once for the binding too, for
    the same reason: it does not depend on the range, and a listing asks one range per pin of the file. Both memos
    live in this binding, so they are gone when the answer is - a GET changes nothing that outlives it, and a cache
    across requests is the pin listing's to add, not this route's.

    In a deck of slides (PagesRecord.is_deck) SyncTeX's forward search has no answer for a line inside a frame, and the
    mark is the words of that range on every overlay that prints them (slides_rules.slide_blocks). It takes the lines of
    every input as the build read them, by built_lines; without that the forward search is asked as for any document.
    page_words and traced_pages are the run's caches of the pages, empty ones of the answer's own when None."""
    geometry_cache = geometry_cache or source.PageGeometryCache()
    tex = source.build_copy_name(D.build, D.src, file)

    # SyncTeX ignores dot components, but repeated separators and ".." can identify distinct tags.
    def redundant(name: str) -> bool:
        absolute = os.path.join(D.out, name)
        return "/".join(part for part in absolute.split("/") if part != ".") == tex

    aliases = tuple(name for name in names if not redundant(name))
    into_build = None if built is None else built_ranges(built, now)
    seen: dict[tuple[str, int], list[Box]] = {}

    def view(on: Path, named: str, line: int) -> list[Box]:
        """Read each literal name and line once across this answer's ranges."""
        key = (named, line)
        if key not in seen:
            seen[key] = source.synctex_view(on, named, line)
        return seen[key]

    def in_build(lo: int, hi: int) -> tuple[int, int] | None:
        """Which lines of the build the range lo..hi of today's file is, by the rule and the diff `pieces` uses, or
        None where `pieces` would answer nothing because the range does not stand in those lines whole. With no
        record of the build's lines the numbers are the range's own, as source.boxes_for_range leaves them."""
        lo, hi = max(1, lo), min(hi, len(now))
        if lo > hi:
            return None
        return (lo, hi) if into_build is None else into_build(lo, hi)

    def pieces(lo: int, hi: int) -> tuple[MarkPiece, ...]:
        """The pieces of lines lo..hi, each as fractions of the page it prints on."""
        if D.has_line_map:
            bounds = in_build(lo, hi)
            return (
                line_map_mark(line_boxes(file, SourceLine(bounds[0]), SourceLine(bounds[1])))
                if bounds and line_boxes
                else ()
            )
        record = source.pages_record(pdf)
        if built_lines is not None and record.is_deck:
            bounds = in_build(lo, hi)
            if bounds is None:
                return ()
            slides = _Slides(
                record,
                _page_tracer(D, pdf, built_lines, page_words or source.PageWordsCache(), traced_pages or TracedPages()),
                frozenset(_plain(name) for name in (tex, *names)),
                now if built is None else built,
                pages,
                geometry_cache.read(pdf),
            )
            return tuple(slides.pieces(SourceLine(bounds[0]), SourceLine(bounds[1])))
        return source.boxes_for_range(
            pdf,
            tex,
            built,
            now,
            lo,
            hi,
            pages,
            BOX_LIMIT,
            view,
            into_build=into_build,
            geometry=geometry_cache.read(pdf),
            names=aliases,
        )

    return RangeAsker(in_build, pieces)


def _pick_region(
    D: Doc,
    pdir: Path,
    page: int,
    box: tuple[float, float, float, float],
    size: tuple[float, float],
    frac: list[float] | None,
    rtext: str,
    root: Path,
    publication: BuildOnScreen,
) -> PickedRegion:
    """pick for a document whose pins are regions - only page/region and the region's text (pdftotext), no SyncTeX.
    If frac wasn't sent (agent curl), it's built from the coordinates - for such a pin, the region is the whole
    location. The build owner supplies the display PDF, named relative to the manuscript root.
    This function does not interpret a map or choose another publication."""
    x0, y0, x1, y1 = box
    pw, ph = size
    if frac is None:
        frac = [x0 / pw, y0 / ph, (x1 - x0) / pw, (y1 - y0) / ph]
    text = norm(rtext)
    pdf, name = _region_pdf(D, root, publication)
    return PickedRegion(
        doc=D.key,
        page=page,
        frac=frac,
        pdf=pdf,
        name=name,
        quote=truncate_quote(text, PDF_QUOTE_MAX),
        n_chars=len(text),
        blank=not text,
        redrawing=publication.running,
        pdf_build=pdir.name,
    )


def _region_pdf(D: Doc, root: Path, publication: BuildOnScreen) -> tuple[str, str]:
    """Display the selected publication's region PDF without deriving artifact names."""
    named = publication.region_pdf
    if D.has_element_map and named != D.main:
        try:
            return str(named.relative_to(root.resolve())), named.name
        except (ValueError, OSError, RuntimeError):
            return str(named), named.name
    return D.rel_path(), D.main.name
