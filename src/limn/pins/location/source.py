"""SyncTeX and printed-text samples, where a line range prints, and token weights cached per file version."""

import contextlib
import html
import os
import re
import subprocess
import threading
import unicodedata
from bisect import bisect_left
from collections.abc import Callable, Collection, Container, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import NamedTuple, TypeAlias, TypeVar

from limn.pins.location.mark_boxes import (
    ENV_BOX_LIMIT,
    FORWARD_LINES_MAX,
    Box,
    BuiltRange,
    built_range,
    line_boxes,
    merge_boxes,
    page_pad,
    range_pad,
    text_above_item,
    without_mirror,
    without_text_above,
)
from limn.pins.location.other_files import drawing_lines, sets_no_ink, sets_nothing
from limn.pins.location.pick_values import MarkPiece
from limn.pins.location.rotation_values import PageFrame, Rect, TurnedPage
from limn.pins.location.synctex_lines import LINE_GAP, synctex_range
from limn.pins.location.tex_lines import ENV_TOK_RE, strip_comment
from limn.pins.location.tex_words import TOKEN_RE, TokenWeights, text_candidate_lines
from limn.platform.files import ManuscriptFile
from limn.platform.pdf import page_report, special_pages
from limn.platform.right_to_left import as_read, has_leftward, in_reading_order, pieces_joined, plain
from limn.platform.synctex import PageShipped, PagesRecord, read_pages
from limn.platform.synctex_pieces import piece_of_line, piece_of_page
from limn.platform.tex_words import is_bare
from limn.platform.tool_route import run_text_tool, run_tool

FORWARD_EXTRA_ATTEMPTS = 8  # Extra subprocesses for duplicate input names, shared by the whole range.
# SyncTeX runs at one time for one answer: as many as a TeX container keeps sessions open for (builds.tex_sessions_service).
SYNCTEX_WORKERS = 4
# SyncTeX runs at one time in this process, whoever asks (_synctex): room for a second answer beside a long one, and no
# more for a dozen drags at once, each run being a process that reads the record of a part of the build or all of it.
SYNCTEX_PROCESSES = 8
_synctex_turns = threading.BoundedSemaphore(SYNCTEX_PROCESSES)
NUMBER_RE = re.compile(r"\d+\.\d+")
# A word token printed wholly in capitals: a class or font may print so a word the manuscript writes otherwise (acmart's
# author names and section headings, amsart's title, a running head).
CAPITALS_RE = re.compile(r"[A-Z]{4,}")
# One word of `pdftotext -bbox`, its box in points from the paper's top left: below zero where it runs over that edge.
DOCUMENT_WORDS_TIMEOUT_S = 30  # reading the words of every page of a PDF
WORD_BOX_RE = re.compile(r'<word xMin="(-?[\d.]+)" yMin="(-?[\d.]+)" xMax="(-?[\d.]+)" yMax="(-?[\d.]+)">(.*?)</word>')
# The letters and marks that pdftotext answers otherwise: those at the places 16 to 31 of TeX's T1 fonts, but for a part
# of a sign and a mark without ink.
_PLACED = {
    # the forms of stops and brackets in text that is set down a column, for the signs a keyboard gives
    **{sign: unicodedata.normalize("NFKC", chr(sign)) for sign in (*range(0xFE10, 0xFE1A), *range(0xFE30, 0xFE45))},
    0x10: "\u201c",
    0x11: "\u201d",
    0x12: "\u201e",
    0x13: "\u00ab",
    0x14: "\u00bb",
    0x15: "\u2013",
    0x16: "\u2014",
    0x19: "\u0131",
    0x1A: "\u0237",
    0x1B: "ff",
    0x1C: "fi",
    0x1D: "fl",
    0x1E: "ffi",
    0x1F: "ffl",
}


Asked = TypeVar("Asked")
Told = TypeVar("Told")


# ---------------------------------------------------------------- Reverse mapping 1: SyncTeX


def each(ask: Callable[[Asked], Told], items: Sequence[Asked]) -> list[Told]:
    """What ask answers for each of items, in their order, SYNCTEX_WORKERS of them asked at one time. Every start of
    SyncTeX reads all of the record it is given, so the starts for one answer do not wait for each other. ask must be
    safe to call from several threads; the first of items it raises for raises here, once those running are done."""
    if len(items) < 2:
        return [ask(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(SYNCTEX_WORKERS, len(items))) as pool:
        return list(pool.map(ask, items))


def _synctex(*asked: str) -> str | None:
    """What SyncTeX prints when asked so, or None when it is missing or runs out of its 10 s. At most SYNCTEX_PROCESSES
    run at one time: a call waits for its turn first, which is not part of the 10 s. A turn is held for one run alone
    and nothing is asked during it, so every turn ends and no two calls wait for each other. The names in it are read as
    the file system's are (os.fsdecode), so one that is not UTF-8 still names its file."""
    with _synctex_turns:
        try:
            return os.fsdecode(run_tool(["synctex", *asked], 10).stdout)
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None


def synctex_edit(pdf: Path, page: int, x: float, y: float) -> tuple[str, int] | None:
    """The (input file, line) SyncTeX gives for one point of a page (in points), or None when it gives none, is
    missing or times out (10 s). It is asked about the piece of the build that holds the page, which answers as the whole
    does (synctex_pieces.piece_of_page)."""
    out = _synctex("edit", "-o", "%d:%.2f:%.2f:%s" % (page, x, y, piece_of_page(pdf, page)))
    if out is None:
        return None
    inp = line = None
    for ln in out.split("\n"):  # a name may hold a character that str.splitlines ends a line at
        if ln.startswith("Input:"):
            inp = ln[6:].strip()
        elif ln.startswith("Line:"):
            with contextlib.suppress(ValueError):
                line = int(ln[5:].strip())
        if inp and line:
            return inp, line
    return None


def synctex_view(pdf: Path, tex: str, line: int, *, page_hint: int | None = None) -> list[Box]:
    """The PDF boxes SyncTeX prints for one source line, as (page, x, y, w, h) in points from the page's top left,
    exactly as read and in printed order; empty when the line has none, the tool is missing or it times out (10 s).

    `tex` is passed to `-i` untouched: SyncTeX selects the file by that name, so the caller owns choosing it.
    The build is asked by the piece of it that answers this line as the whole does (synctex_pieces.piece_of_line).
    A record is the lines from one `Output:` to the next, and only `Page`, `h`, `v`, `W`, `H` are read (the
    lowercase `x`/`y` are a different pair, and the banner and `before:`/`offset:`/`middle:`/`after:` lines are
    ignored). `v` is the box's bottom reference and `H` its height, so its top edge is `v - H` (measured: `y` in
    the output is not that), rounded to the tool's six printed decimals to drop subtraction noise. A record missing one of the five or holding an unreadable number is skipped.
    Records come back out of document order, so the caller orders them; nothing is sorted or de-duplicated here.

    A record whose four coordinates are not all finite is skipped as well. float() takes "inf" and "nan", and the
    JSON a box leaves in is written with Python's defaults, so one such record puts NaN or Infinity in the body: the
    whole answer stops being JSON and the viewer's JSON.parse throws, which loses every pin of that read and not only
    this box. TeX dimensions are bounded, so the real tool prints no such record - and every other number on this
    wire is guarded the same way (limn.platform.values.wire_value for a stored one)."""
    asked = f"{line}:0:{tex}" if page_hint is None else f"{line}:0:{page_hint}:{tex}"
    out = _synctex("view", "-i", asked, "-o", str(piece_of_line(pdf, tex, line)))
    if out is None:
        return []
    records: list[dict[str, str]] = []
    for ln in out.split("\n"):
        key, _, value = ln.partition(":")
        if key == "Output":
            records.append({})
        elif records and key in ("Page", "h", "v", "W", "H"):
            records[-1][key] = value.strip()
    boxes: list[Box] = []
    for rec in records:
        if len(rec) < 5:
            continue
        try:
            page, h, v, w, ht = int(rec["Page"]), float(rec["h"]), float(rec["v"]), float(rec["W"]), float(rec["H"])
        except ValueError:
            continue
        if not all(isfinite(number) for number in (h, v, w, ht)):
            continue
        boxes.append((page, h, round(v - ht, 6), w, ht))
    return boxes


def _landscape_body(rows: Sequence[Box], page: int) -> Rect | None:
    """Identify lscape's quarter-turned output box among the shipout line's SyncTeX boxes.

    Its pivot is the outer box's lower right. The inner box shares its baseline, and its height is the
    distance from the outer left to that pivot. pdfTeX and LuaTeX report zero inner width, XeTeX includes
    the turned width in both the inner and the enclosing hbox. Use the CLI's point precision to compare
    their common edges. Ordinary article page and column boxes lack this pair.
    """
    boxes = [(x, y + h, w, h) for p, x, y, w, h in rows if p == page and h > 0]
    by_baseline: dict[tuple[float, float], set[tuple[float, float]]] = {}
    for x, bottom, w, h in boxes:
        by_baseline.setdefault((round(bottom, 6), w), set()).add((x, h))
    for x, bottom, w, h in sorted(boxes, key=lambda row: row[2] * row[3], reverse=True):
        for inner_w in (0.0, h):
            for pivot, body_h in by_baseline.get((round(bottom, 6), inner_w), ()):
                # The CLI prints floats: the sum of two edges need only agree within a thousandth of a point.
                if abs(pivot - x - body_h) < 0.001 and abs(body_h + inner_w - w) < 0.001:
                    return pivot, bottom - body_h, h, body_h
    return None


PageGeometry: TypeAlias = Callable[[int], TurnedPage | None]


def rendered_turn(geometry: PageGeometry | None, page: int, size: tuple[float, float]) -> TurnedPage | None:
    """Use the displayed image's edges for both the forward and inverse rotation.

    A PDF edge can land between pixels. The viewer and the pin API measure in points derived from
    whole pixels, so pivoting around the physical MediaBox would shift every reversed axis by the
    rounding remainder. Keep the cached PDF geometry independent of the rendering resolution.
    """
    turn = geometry(page) if geometry is not None else None
    if turn is None:
        return None
    angle = turn.paper.rotation
    width, height = size
    if angle in (90, 270):
        width, height = height, width
    return replace(turn, paper=replace(turn.paper, width=width, height=height))


def _reported_geometry(pdf: Path, report: bytes) -> PageGeometry | None:
    """Only turned pages, and pages whose CropBox leaves a part of the paper out, need geometry (special_pages). For
    /Rotate 90 resolve the landscape body on its first use."""
    papers: dict[int, TurnedPage] = {}
    for page, boxes in special_pages(report).items():
        x0, y0, x1, y1 = boxes.paper
        left, bottom, right, top = boxes.shown
        # SyncTeX measures from the paper's top left corner, on a turned page as on an upright one, and so from outside
        # the displayed page by what is cut off there. MediaBox does not give TeX's shipout height.
        west, north, east, south = left - x0, y1 - top, x1 - right, bottom - y0
        cut = {0: (west, north), 90: (south, west), 180: (east, south), 270: (north, east)}[boxes.turn]
        papers[page] = TurnedPage(PageFrame(right - left, top - bottom, boxes.turn, -west, -north), cut=cut)
    if not papers:
        return None

    @lru_cache(maxsize=256)
    def read(page: int) -> TurnedPage | None:
        """Resolve only a queried page, sharing its frame among picks, snippets and stored marks."""
        turn = papers.get(page)
        if turn is None or turn.paper.rotation != 90:
            return turn
        # The page margin belongs to the output routine. Ask for its boxes on this specific sheet.
        origin = synctex_edit(pdf, page, 0, 0)
        rows = [] if origin is None else synctex_view(pdf, origin[0], origin[1], page_hint=page)
        return replace(turn, body=_landscape_body(rows, page))

    return read


FileVersion: TypeAlias = tuple[Path, int, int, int, int]


def file_version(file: Path) -> FileVersion | None:
    """Distinguish a published PDF or SyncTeX file and replacements of a mutable legacy one at the same path; None when
    there is none."""
    try:
        st = file.stat()
    except OSError:
        return None
    return file, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


@dataclass
class PageGeometryCache:
    """One run's last 16 PDF versions; None records a successful report with no turned and no cropped page."""

    _entries: dict[FileVersion, PageGeometry | None] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _keep(self, key: FileVersion, report: bytes) -> PageGeometry | None:
        """Keep only parsed geometry, never the full report. Called under the cache lock."""
        geometry = _reported_geometry(key[0], report)
        self._entries[key] = geometry
        if len(self._entries) > 16:
            del self._entries[next(iter(self._entries))]
        return geometry

    def remember(self, pdf: Path, report: bytes) -> None:
        """Seed from the renderer's own pdfinfo call after its staged PDF acquires the published path."""
        key = file_version(pdf)
        if key is not None:
            with self._lock:
                self._keep(key, report)

    def read(self, pdf: Path) -> PageGeometry | None:
        """Read all pages once after a restart, eviction or legacy file change. Tool failures can be retried."""
        key = file_version(pdf)
        if key is None:
            return None
        with self._lock:
            if key in self._entries:
                return self._entries[key]
            try:
                report = page_report(pdf, 10)
            except (OSError, subprocess.TimeoutExpired):
                return None
            if report.returncode != 0 or file_version(pdf) != key:
                return None
            return self._keep(key, report.stdout)


# What SyncTeX answered at each point asked of one page: (input file, line), or None (synctex_edit).
PointAnswers: TypeAlias = dict[tuple[float, float], tuple[str, int] | None]


def by_synctex(
    pdf: Path,
    page: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    turned: TurnedPage | None = None,
    answers: PointAnswers | None = None,
) -> tuple[str, int, int] | None:
    """The SyncTeX candidate for a box: (file, lo, hi), or None when no sample point maps anywhere.

    Samples a grid over the box (2-5 columns, 2-6 rows by its size); synctex_lines.synctex_range chooses
    the file most samples land in and the densest cluster of their lines. Samples at one place - every sample of a
    box with no width and no height (a point, as GET /api/pair-place asks), the columns of a box with no width - start
    SyncTeX once for that place, and each sample still counts its answer in the choice. answers, when given, is filled
    with what each place answered, for a caller that asks where the box's points are and which other files they are in
    (resolve)."""
    if turned is not None:
        x0, y0, x1, y1 = turned.source_rect(x0, y0, x1, y1)
    w, h = x1 - x0, y1 - y0
    nx = max(2, min(5, int(w / 40) + 2))
    ny = max(2, min(6, int(h / 14) + 2))
    answers = {} if answers is None else answers
    samples = [(x0 + w * (i + 0.5) / nx, y0 + h * (j + 0.5) / ny) for i in range(nx) for j in range(ny)]
    places = [at for at in dict.fromkeys(samples) if at not in answers]
    answers.update(zip(places, each(lambda at: synctex_edit(pdf, page, *at), places), strict=True))
    return synctex_range([hit for at in samples if (hit := answers[at])])


ROW_ASKED = 4  # the words of a row asked whether the line a page was put out at printed it (_words_named)
WORDS_ASKED = 8  # the words of a box asked for its line where its points name none but that one (_line_of_words)
# How far above and below the boxes TeX set a word's middle may be and still count as in one (_rows_printed), in points.
# The box pdftotext gives a word is as tall as its font, a little taller than the one TeX gives the letters.
BOX_SLACK = 2.0


class BoxLine(NamedTuple):
    """The lines SyncTeX gives for a box, None when it names none the box prints, and whether what it printed there tells
    them from the next page's. passed is the line that put the page out, where the box's points name it and it printed
    nothing there."""

    hit: tuple[str, int, int] | None
    sure: bool
    passed: tuple[str, int] | None = None


def beside_blank(
    pdf: Path,
    page: int,
    chosen: tuple[str, int, int],
    answers: PointAnswers,
    held: Callable[[], Sequence["PageWord"]],
    printed: Callable[[], Sequence["PageWord"]],
    page_h: float,
) -> BoxLine:
    """chosen, by_synctex's candidate for a box, or what the rest of the box names when only the line the page was put out
    at speaks for chosen: no line when nothing in the box names another and that one prints nothing there.

    SyncTeX names the page's blank places by that line (named_lines), which is read after what the page prints: a
    formula of the next page, often of another file. The space between a formula and its number then counts for that
    line, outnumbers the formula's own points in its box, and may hold all of them. So SyncTeX is asked for the line at
    the page's corner, and when that line is in chosen's file the box is chosen for again without the points it names;
    where those are all of them, by the box's words (_line_of_words). Those points are no answers any more (None in
    answers), so nothing asked later takes the line for what the box is on (passed says which it was). chosen stands when
    the line printed the highest or the lowest row of the words the box holds (held, as held_words reads them, of
    printed, the page's; _rows_printed, page_h being the height of the page as SyncTeX has it): a paragraph that goes on
    on the next page, a display broken over two, a page of another PDF and LuaTeX's text are. It is not sure when one
    word in each such row tells so and some point names another line: LuaTeX gives that line to a letter of another
    display too.

    chosen stands as well, with nothing asked, for a box of one point and for lines of the one file its points name that
    are more than that line; and for a box that holds no word, one on a picture."""
    hits = [hit for hit in answers.values() if hit is not None]
    if len(answers) < 2 or (chosen[1] != chosen[2] and len({name for name, _ in hits}) < 2):
        return BoxLine(chosen, True)
    words = held()
    blank = synctex_edit(pdf, page, 0.0, 0.0) if words else None
    if blank is None or blank[0] != chosen[0]:
        return BoxLine(chosen, True)
    other = synctex_range([hit for hit in hits if hit != blank])
    if other is not None and other[0] == chosen[0] and chosen[1:] != (blank[1], blank[1]):
        return BoxLine(chosen, True)
    telling = _rows_printed(pdf, page, words, printed(), blank, page_h)
    if telling:
        return BoxLine(chosen, other is None or max(telling) > 1)
    answers.update({at: None for at, hit in answers.items() if hit == blank})
    return BoxLine(other or _line_of_words(pdf, page, words, blank), True, blank)


def _rows_printed(
    pdf: Path,
    page: int,
    words: Sequence["PageWord"],
    printed: Sequence["PageWord"],
    line: tuple[str, int],
    page_h: float,
) -> list[int]:
    """How many words tell that line printed them, for the highest and for the lowest row of the words of a box (words, one
    or more, of printed, the page's) that it did print: SyncTeX names it for the words and no other line (_words_named).

    Two words tell, and a longer word alone in its row does. A page of another PDF has no more than that to say so, as its
    text leaves no box of its own. One letter does not: SyncTeX names the nearest line for a blank place, and the blank
    before a row of an `aligned` for a letter alone in it. Nor does a number, which may be the page's. Either is asked with
    the longer word printed nearest to it in its row, and tells by itself only from within a box that the line set on the
    page (synctex_view). A line that prints on the next page has on this one no more than its head and its foot, boxes
    without a width or a height, and where the page has two columns the bodies of the page and of each, which hold every
    row (line_boxes)."""
    edges = _edge_words(words)
    rows = dict.fromkeys(tuple(_level(edges, word)) for word in _highest_and_lowest(edges))
    named = {row: _words_named(pdf, page, row, line) for row in rows}
    for row in rows:
        beside = _nearest_level(printed, row[0]) if named[row] == len(row) == 1 else None
        if beside is not None and _at_middle(pdf, page, beside)[1] == line:
            named[row] = 2
    unsure = [row for row in rows if named[row] == 1 and all(len(w.text) < 2 or w.text.isdigit() for w in row)]
    if unsure:
        boxes = line_boxes([box for box in synctex_view(pdf, *line, page_hint=page) if box[0] == page], page_h)
        named.update({row: 0 for row in unsure if not _is_in(row, boxes)})
    return [told for told in named.values() if told]


def _nearest_level(printed: Sequence["PageWord"], word: "PageWord") -> "PageWord | None":
    """The word of two characters or more of a page that is printed nearest to word on its left or its right, in the same
    row; None when there is none."""
    others = [w for w in _level(printed, word) if w != word and len(w.text) > 1]
    return min(others, key=lambda w: max(w.left - word.right, word.left - w.right), default=None)


def _is_in(row: Sequence["PageWord"], boxes: Sequence[Box]) -> bool:
    """Whether the middle of a word of row is in one of boxes, of its page, BOX_SLACK more above and below."""
    middles = [((word.left + word.right) / 2, (word.top + word.bottom) / 2) for word in row]
    return any(
        left <= x <= left + width and top - BOX_SLACK <= y <= top + height + BOX_SLACK
        for x, y in middles
        for _, left, top, width, height in boxes
    )


def _line_of_words(
    pdf: Path, page: int, words: Sequence["PageWord"], blank: tuple[str, int]
) -> tuple[str, int, int] | None:
    """The lines SyncTeX names at the middles of the words of a box (synctex_range), but for blank, the line of the page's
    blank places; None when it names no other. WORDS_ASKED of them are asked at most."""
    told = each(lambda word: _at_middle(pdf, page, word), _spread(words, WORDS_ASKED))
    return synctex_range([hit for _, hit in told if hit is not None and hit != blank])


def lines_of_words(pdf: Path, page: int, name: str, held: Sequence["PageWord"]) -> tuple[int, int] | None:
    """The first and the last line of the input file name that SyncTeX names at the middles of the words a box holds
    (held_words); None when it names no line of that file for one of them. WORDS_ASKED are asked at most, the highest, the
    lowest, the first and the last read among them: what is beside a list is read before or after it."""
    if not held:
        return None
    words = dict.fromkeys([*_highest_and_lowest(held), *_spread(held, WORDS_ASKED - 2)])
    told = [hit for _, hit in each(lambda word: _at_middle(pdf, page, word), list(words))]
    lines = [hit[1] for hit in told if hit is not None and hit[0] == name]
    return (min(lines), max(lines)) if lines and len(lines) == len(told) else None


def _words_named(pdf: Path, page: int, row: Sequence["PageWord"], line: tuple[str, int]) -> int:
    """How many of the words of a row SyncTeX names line for, none when it names another line for any of them: it names the
    blank before a row of an `aligned` for the row's first letter, and the row itself for its other words. At most
    ROW_ASKED are asked, spread from the first to the last."""
    words = _spread(sorted(row, key=lambda w: w.left), ROW_ASKED)
    named = [hit for _, hit in each(lambda word: _at_middle(pdf, page, word), words) if hit is not None]
    return len(named) if set(named) == {line} else 0


def _spread(words: Sequence["PageWord"], most: int) -> Sequence["PageWord"]:
    """At most most of words, two or more, spread from the first to the last."""
    if len(words) <= most:
        return words
    return [words[round(i * (len(words) - 1) / (most - 1))] for i in range(most)]


def middle_lines(answers: PointAnswers, name: str) -> list[int]:
    """The line of the file name (SyncTeX's spelling) that SyncTeX names for each point in the middle row of the points
    a box was sampled at (answers, as by_synctex fills them), or in the two rows about its middle when they are even in
    number. The rows at the edges of a box drawn a few points too large are in the texts above and below."""
    rows = sorted({y for _x, y in answers})
    middle = rows[(len(rows) - 1) // 2 : len(rows) // 2 + 1]
    return [hit[1] for (_x, y), hit in answers.items() if y in middle and hit is not None and hit[0] == name]


WORDS_BESIDE = 2  # the printed words asked on each side of a box (hits_beside)


def hits_beside(
    pdf: Path,
    page: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    words: Sequence["PageWord"],
    turned: TurnedPage | None,
    own: Collection[tuple[str, int] | None],
) -> list[tuple[str, int]]:
    """What SyncTeX names the words printed beside a box for: the WORDS_BESIDE nearest to its left and right, among
    those level with it, and above and below it, among those over or under it. words is the page's words
    (PageWordsCache.read), each asked at its middle, one SyncTeX run a word.

    Above and below, a word named for a line the box's own points are named for (own) says no more than they do: TeX
    named that line for all of a tabularx's cells, and the box is on an inner row. The side is then asked further out,
    twice as far each time and at last at its end, until a word is named for another line."""
    over = [w for w in words if w.left < x1 and x0 < w.right]
    level = [w for w in words if w.top < y1 and y0 < w.bottom]
    sides = (
        sorted((w for w in over if w.bottom <= y0), key=lambda w: y0 - w.bottom),
        sorted((w for w in over if w.top >= y1), key=lambda w: w.top - y1),
        sorted((w for w in level if w.right <= x0), key=lambda w: x0 - w.right),
        sorted((w for w in level if w.left >= x1), key=lambda w: w.left - x1),
    )
    hits: dict[PageWord, tuple[str, int] | None] = {}
    for side, reach in zip(sides, (True, True, False, False), strict=True):
        at = 0
        while at < len(side):
            word = side[at]
            if word not in hits:
                x, y = (word.left + word.right) / 2, (word.top + word.bottom) / 2
                if turned is not None:
                    x, y = turned.source_rect(x, y, x, y)[:2]
                hits[word] = synctex_edit(pdf, page, x, y)
            if at + 1 < WORDS_BESIDE:
                at += 1
            elif reach and at + 1 < len(side) and (hits[word] is None or hits[word] in own):
                at = min(2 * at + 1, len(side) - 1)
            else:
                break
    return [hit for hit in hits.values() if hit is not None]


# ---------------------------------------------------------------- Forward mapping: where a range prints
#
# SyncTeX the other way round: a pin's mark is the area its line range covers on the page, so an answer that
# carries a mark asks here (docs/adr/0049-pin-marks-follow-the-range.md).

# Reads the PDF boxes of one source line the way synctex_view does: (pdf, the name the build knows the file by, line)
# -> that line's boxes in points. boxes_for_range takes one so a caller can answer from lines it has already read -
# limn.pins.location.resolve.range_boxes memoizes one answer's lines this way, because the ladder's rungs nest and
# would otherwise ask the same line once per rung.
LineBoxes: TypeAlias = Callable[[Path, str, int], list[Box]]


def build_copy_name(build: Path, src: Path, file: Path) -> str:
    """The name `synctex view -i` selects the manuscript file `file` by: that file as it lies inside the build copy
    `build` of the build root `src`, absolute.

    SyncTeX knows the names the build recorded, which are the build copy's, and it really selects by the name: in a
    two-file document (main.tex with \\input{sections/part}) the relative name sections/part.tex and its absolute form
    each answer two boxes for line 1, while the basename part.tex and a name no file has answer nothing. A single-file
    document answers even for a name no file has, so that leniency is an accident of having one input and not
    something to lean on.

    Both sides of the prefix test are resolved, the way limn.builds.built_source.source_key resolves them: a build
    root registered through a symlink (a temporary folder under macOS's /var -> /private/var) otherwise fails the test
    though the file does lie below it, and SyncTeX is then asked for a name no build recorded - the mark vanishes with
    no signal while the source record lookup beside it still succeeds. A file that really does not lie below the build
    root has no name in the copy at all - the copy holds that root's tree - and there the checkout path is the closest
    name there is; losing a mark is the cost of being wrong about it, and failing the pick would be a far larger one.

    boxes_for_range always queries this canonical name. It also queries the same file's other recorded spellings
    from the publication's inputs (Publication.input_names) within FORWARD_EXTRA_ATTEMPTS."""
    try:
        return str(build / file.resolve().relative_to(src.resolve()))
    except (ValueError, OSError, RuntimeError):
        return str(file)


@lru_cache(maxsize=16)
def _read_pages(key: FileVersion) -> PagesRecord:
    """What a SyncTeX file records of its pages (read_pages), read once per version of the file."""
    return read_pages(key[0])


def pages_record(pdf: Path) -> PagesRecord:
    """What the .synctex.gz beside `pdf`, which the build published with it, records of the pages; nothing without one."""
    key = file_version(pdf.with_suffix(".synctex.gz"))
    return PagesRecord() if key is None else _read_pages(key)


def _pages_left(record: PagesRecord, spelled: Iterable[str]) -> dict[int, PageShipped]:
    """The pages of `record` that left while TeX was reading the file its build knows by the names `spelled`, by number.
    None of them for a name of the file that differs from every one of `spelled` in more than dots and slashes."""
    own = {os.path.normpath(name) for name in spelled}
    return {left.page: left for left in record.shipped if os.path.normpath(left.name) in own}


def _lines_with_text(now: Sequence[str], lines: range, own: Container[int], shift: int) -> list[int]:
    """The lines of the build, `shift` after those of `now`, that hold text beside a comment, but for the environments'
    own (own); none where they are more than FORWARD_LINES_MAX, which are not paid for."""
    held = [i + shift for i in lines if i not in own and strip_comment(now[i - 1]).strip()]
    return held if len(held) <= FORWARD_LINES_MAX else []


def _recorded_lines(record: PagesRecord, spelled: Iterable[str]) -> Sequence[int]:
    """The lines of the file its build knows by the names `spelled` that a record names, in order; none where the record
    holds nothing of it."""
    own = {os.path.normpath(name) for name in spelled}
    return sorted({line for name, lines in record.lines.items() if os.path.normpath(name) in own for line in lines})


def _lines_that_print(asked: Sequence[int], lines: Sequence[str], recorded: Sequence[int], last: int) -> list[int]:
    """The lines to ask for where the lines `asked` of `lines` print: each of the lines `recorded` itself, and for any
    other the next of these. TeX reads the rows of an align, and all that a macro is given, to the end before it prints
    them, and records that line; `synctex view` answers such a line with what is nearest, often the paragraph above. A line
    whose text stands past `last`, the end of the range, is left out where a line that was not asked prints there too:
    that box holds more than the range. All of them where nothing is recorded, which says nothing of any line."""

    def prints(line: int) -> bool:
        """Whether a line may put ink on the page: it holds more than an end of an environment and a declaration."""
        return not is_bare(lines[line - 1]) and not sets_no_ink(strip_comment(lines[line - 1]))

    if not recorded:
        return list(asked)
    own = set(asked)
    out: set[int] = set()
    for line in asked:
        at = bisect_left(recorded, line)
        if at == len(recorded) or recorded[at] in out:
            continue
        stands, above = recorded[at], recorded[at - 1] if at else 0
        if stands == line or (
            prints(line)
            and (
                stands <= last
                or not any(n not in own and prints(n) for n in range(above + 1, min(stands, len(lines)) + 1))
            )
        ):
            out.add(stands)
    return sorted(out)


def _page_size(pages: Sequence[tuple[float, float]], page: int) -> tuple[float, float] | None:
    """The (width, height) in points of page `page` (1-based) of a build, or None when the page list has no usable
    size for it: a page number beyond the pages that build left (a .synctex.gz older than the page images), or one the
    build's own manifest sized at zero. Its boxes are then dropped rather than divided by, which is how every other
    box path answers what it cannot place."""
    if not 1 <= page <= len(pages):
        return None
    page_w, page_h = pages[page - 1]
    return (page_w, page_h) if page_w > 0 and page_h > 0 else None


def _after_arguments(text: str, start: int) -> int:
    """Where the arguments of an environment's \\begin that ends at text[start] end: past the whitespace and the balanced
    {...} and [...] groups there, such as {@{}lcc@{}}, {p{3cm}c}, [htbp] or [t]{0.45\\textwidth}. A group that does not
    close is no argument, and the end is before it.

    A depth counter and not a pattern: a column spec nests braces to any depth (p{\\dimexpr\\linewidth-2cm}), and a
    pattern with a fixed number of levels would pass today's specs and fail on the next. A [...] group closes at the
    first ] outside braces; a \\-escaped character never opens or closes a group."""
    i, n = start, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        if text[i] not in "{[":
            return i
        opened = i
        closer = "}" if text[i] == "{" else "]"
        depth = 0  # braces open inside the group
        i += 1
        while i < n:
            ch = text[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}" and depth:
                depth -= 1
            elif ch == closer and not depth:
                break
            elif ch == "}":
                return opened  # a stray } inside a [...] group
            i += 1
        else:
            return opened  # the group never closed
        i += 1
    return n


def environment_delimiters(now: Sequence[str], lo: int, hi: int) -> frozenset[int]:
    """The lines of lo..hi that are the range's own \\begin and \\end, or none when it is not one whole environment.

    The range is one when its first line opens an environment as its first token and its last line closes the same
    environment as its last token, on two different lines: a float's default rung is exactly this, \\begin on lo and
    \\end on hi. Those two lines have no box of their own, so `synctex view` answers them through its ancestor
    search, as it does a blank line, with whatever stands where the environment stood in the source stream. Measured
    over 810 rows and 12 floats of a real manuscript, every box that lay outside its float came from these two lines and
    from no other (\\centering, \\caption, \\label, \\includegraphics and the tabular and booktabs lines gave
    none). It is read from the range itself and not from a list of float environments because a listing's binder has
    no such list. A one-line environment is not a pair of delimiters - its one line carries the content - and a range
    that opens one environment and closes another, or only one end, has no pair to drop.

    Each of the two lines is dropped only when it puts no ink on the page: \\begin{X} followed by at most its own
    [optional] and {mandatory} arguments, \\end{X} alone, and either beside commands that print nothing (sets_no_ink:
    \\begin{figure}[t]\\centering, \\label{fig:a}\\end{figure}), which have no box either. A line that also carries ink (a
    tabular's header row after its \\begin, a last row before its \\end) has a box of its own, so asking it is right and
    dropping it would leave the mark short of the range's ink."""
    if lo >= hi:
        return frozenset()
    top = strip_comment(now[lo - 1]).strip()
    bottom = strip_comment(now[hi - 1]).strip()
    first = list(ENV_TOK_RE.finditer(top))
    last = list(ENV_TOK_RE.finditer(bottom))
    if not first or not last:
        return frozenset()
    opens, closes = first[0], last[-1]
    if opens.group(1) != "begin" or opens.start() != 0 or closes.group(1) != "end":
        return frozenset()
    if opens.group(2).strip() != closes.group(2).strip():
        return frozenset()
    own: set[int] = set()
    if sets_no_ink(top[_after_arguments(top, opens.end()) :]):
        own.add(lo)
    if closes.end() == len(bottom) and sets_no_ink(bottom[: closes.start()]):
        own.add(hi)
    return frozenset(own)


def boxes_for_range(
    pdf: Path,
    tex: str,
    built: Sequence[str] | None,
    now: Sequence[str],
    lo: int,
    hi: int,
    pages: Sequence[tuple[float, float]],
    limit: int,
    view: LineBoxes | None = None,
    into_build: BuiltRange | None = None,
    geometry: PageGeometry | None = None,
    names: Sequence[str] = (),
) -> tuple[MarkPiece, ...]:
    """Where lines lo..hi (1-based, inclusive) of the file as it is today (now) print on the PDF of the build that
    read `built`: the mark's pieces as (page, frac) pairs, each frac a box in fractions of its own page. Empty when
    there is no answer, and the mark then falls back to the rectangle that was dragged.

    Every answer that carries a mark computes it here - a pick's default range and each rung of a snippet - so the
    same lines of the same file always draw the same box (docs/adr/0049-pin-marks-follow-the-range.md). `tex` is the
    name SyncTeX selects the file by (build_copy_name), `pages` every page of that build as (width, height) in points
    with page 1 first, `limit` the most pieces a mark may have, `view` an already-read answer for a line (LineBoxes;
    synctex_view itself when None), and `into_build` the reading of a range back into `built` with that file's line
    diff already read (mark_boxes.built_ranges of these same two line lists; mark_boxes.built_range, which reads the diff
    for each range asked, when None).

    Each page is measured by its own size: the body-box filter against that page's height, the joining and the clip
    against that page's box, and the fractions by that page's width and height. A document with a landscape appendix
    or an \\includepdf page has pages of different sizes, and one size for the whole answer would put every mark on
    such a page in the wrong place and clip it to the first page's box - and would answer a pick (which knows the
    page dragged on) and a snippet (which knows no page) different fractions for the same lines. Upright pages share
    the range's leading. A range with a turned page measures padding per page and frame, so differing coordinate
    origins never become line spacing. That padding joins the range's lines; a piece grows by no more than half the blank
    between the lines of its own page (page_pad). The piece count is the whole answer's, checked
    after the pages are joined, so a range that crosses a page cannot answer twice the limit; the pieces come page by
    page in ascending order, so the (page, y, x) order mark_boxes.merge_boxes gives inside a page is the order of the
    answer, and the first piece is still the topmost piece of the earliest page.

    The range is one the agent receives - a pick's default level, a rung of the ladder - not SyncTeX's own narrower
    range, and the text path has none at all. So it is read back into the lines that build read
    (mark_boxes.built_range) before SyncTeX is asked, and a range that no longer stands whole in those lines gets no
    mark: half a range's boxes passed off as the range's would place the mark on text the pin does not hold. A build
    that kept no record (made by an older Limn) leaves the numbers as they are, which is what SyncTeX's own answer
    already stands for.

    A range that is one whole environment is asked without its own \\begin and \\end lines (environment_delimiters),
    and its pieces are limited to ENV_BOX_LIMIT: with those lines gone every float measured is one piece.

    A range whose first line asked starts a list item takes out of that \\item line's answer what the text above the
    item answers as well (text_above_item, without_text_above): `synctex view` answers an \\item line with the last
    printed lines of the paragraph or item before it too, and drawn they would stretch an item's mark over the text
    above it. The range's later lines keep all they answer - what they share with the text above is their own printed
    line - and are the evidence of what is the range's own: a bare \\item line answers only the item above it. Only
    the boxes a mark draws (line_boxes) are weighed, so a box of no height in the page's margin is no such evidence. The
    text above is chosen in the lines the build read, as the range's own are, so the answer stays a function of the
    range in those lines - what builds.mark_store.RangeBoxCache keys it by - and it costs one call more.

    A line that answers a page which had left before TeX read it does not print there, and that page's boxes are taken out
    of its answer (_pages_left). TeX tags what it makes as a page leaves - the sheet, the head and the foot, in LuaTeX a
    kern inside each printed line - with the line it is reading then, and that is often the first line of the text the
    next page starts with: `synctex view` answers that line with the foot of the page before it, or with the whole of
    that page. Without a SyncTeX file beside the PDF every answer is kept. A box of a line that is recorded at its right
    edge is cut there (without_mirror).

    A line that no record names is not asked itself (_lines_that_print): what a row of an align or a table inside another command
    prints is recorded at the line that ends it. A range without that line has no mark of its own.

    A line with no text once its comment is stripped is skipped, which is correctness and not thrift: `synctex view`
    answers a blank line through its ancestor search, and measured on a two-column 10 pt A4 document a blank line
    answered 17 boxes which were the printed lines of the paragraph *before* it (another answered 44, the page and
    column bodies among them). They are ordinary text boxes, so the height filter leaves them, and the 3.12 pt between
    them and the real paragraph is inside the adjacency threshold - the mark would have become one piece covering both
    paragraphs. Over FORWARD_LINES_MAX lines of text the range is left unmarked rather than paid for. A build whose
    page list holds no usable size at all is a broken manifest rather than a mark to draw, and is answered like every
    other box path that has no answer: with none, and without running the tool."""
    if not any(page_w > 0 and page_h > 0 for page_w, page_h in pages):
        return ()
    lo, hi = max(1, lo), min(hi, len(now))
    if lo > hi:
        return ()
    if built is None:
        in_build = (lo, hi)
    else:
        in_build = built_range(built, now, lo, hi) if into_build is None else into_build(lo, hi)
    if in_build is None:
        return ()
    shift = in_build[0] - lo  # built_range answers a range of the same length, so one shift places every line of it
    own = environment_delimiters(now, lo, hi)
    asked = _lines_with_text(now, range(lo, hi + 1), own, shift)
    if not asked:
        return ()
    record = pages_record(pdf)
    lines = now if built is None else built
    asked = _lines_that_print(asked, lines, _recorded_lines(record, (tex, *names)), hi + shift)
    if not asked:
        return ()
    above = text_above_item(lines, asked[0])
    line_count = len(asked) + int(above is not None)
    aliases = tuple(dict.fromkeys(name for name in names if name != tex))
    if line_count * len(aliases) > FORWARD_EXTRA_ATTEMPTS:
        aliases = ()
    read = synctex_view if view is None else view
    left = _pages_left(record, (tex, *names))

    def gone(page: int, line: int) -> bool:
        """Whether `page` had left before any text of `line` could be set on it."""
        at = left.get(page)
        return at is not None and (line > at.line or (line == at.line and not at.holds_line))

    def occurrences(line: int) -> list[Box]:
        """The full canonical result, plus each distinct box contributed by affordable alias queries, each where it
        stands on the page (without_mirror)."""
        rows = read(pdf, tex, line)
        if aliases:
            distinct = dict.fromkeys(rows)
            for alias in aliases:
                distinct.update(dict.fromkeys(read(pdf, alias, line)))
            rows = list(distinct)
        return [without_mirror(row, record.from_right.get(row[0], ())) for row in rows]

    answers = each(occurrences, asked)
    # A line that has no box is answered with the next line's (an \appendix over its first \section): it stands there.
    stands = list(asked)
    for k in range(len(asked) - 2, -1, -1):
        if answers[k] == answers[k + 1]:
            stands[k] = stands[k + 1]
    printed = [[row for row in rows if not gone(row[0], line)] for line, rows in zip(stands, answers, strict=True)]
    first = printed[0]
    rest = [row for rows in printed[1:] for row in rows]
    # A page the build has no usable size for is left out: its boxes cannot become fractions of anything.
    sizes = {row[0]: size for row in [*first, *rest] if (size := _page_size(pages, row[0])) is not None}
    turned = {p: rendered_turn(geometry, p, size) for p, size in sizes.items()} if geometry is not None else {}

    has_turn = any(turned.values())

    def frame(row: Box) -> PageFrame:
        """Measure line height and join pieces in the coordinate frame of the line itself."""
        p, x, y, w, h = row
        page_turn = turned.get(p)
        return PageFrame(*sizes[p]) if page_turn is None else page_turn.frame(x + w / 2, y + h / 2)

    def drawable(rows: Sequence[Box]) -> list[Box]:
        """Ignore container boxes and rows on pages absent from the build."""
        if has_turn:
            return [r for r in rows if r[0] in sizes and line_boxes([r], frame(r).height)]
        return [r for r in rows if r[0] in sizes and line_boxes([r], sizes[r[0]][1])]

    first, rest = drawable(first), drawable(rest)
    if above is not None:
        first = without_text_above(first, occurrences(above), rest)
    rows = [*first, *rest]
    piece_limit = min(limit, ENV_BOX_LIMIT) if own else limit
    if not has_turn:
        by_page: dict[int, list[Box]] = {}
        for row in rows:
            by_page.setdefault(row[0], []).append(row)
        pad = range_pad([row for p in sorted(by_page) for row in by_page[p]])
        upright: list[MarkPiece] = []
        for p in sorted(by_page):
            page_w, page_h = sizes[p]
            here = by_page[p]
            grow = page_pad(pad, record.line_gaps.get(p))
            for _, x, y, w, h in merge_boxes(here, pad, page_w, page_h, len(here), grow=grow):
                upright.append((p, (x / page_w, y / page_h, w / page_w, h / page_h)))
        return () if len(upright) > piece_limit else tuple(upright)

    body_lines: dict[int, list[Rect]] = {}
    for p, x, y, w, h in rows:
        turn = turned.get(p)
        if turn is not None and turn.body is not None and turn.frame(x + w / 2, y + h / 2) != turn.paper:
            body_lines.setdefault(p, []).append((x, y, w, h))

    kept: dict[tuple[int, PageFrame], list[Box]] = {}
    for row in rows:
        p, x, y, w, h = row
        plane = frame(row)
        turn = turned.get(p)
        if (
            turn is not None
            and plane == turn.paper
            and any(
                # A lineno number ends at the body line's edge. CLI float rounding can leave a hairline gap.
                h <= line_h
                and w < line_w
                and y < top + line_h
                and top < y + h
                and (abs(x + w - left) < 0.001 or abs(left + line_w - x) < 0.001)
                for left, top, line_w, line_h in body_lines.get(p, ())
            )
        ):
            continue
        x, y = x + plane.dx, y + plane.dy
        # A line the CropBox cuts off is on no part of the displayed page.
        if x < plane.width and x + w > 0 and y < plane.height and y + h > 0:
            kept.setdefault((p, plane), []).append((p, x, y, w, h))
    pieces: list[MarkPiece] = []
    for (page, plane), here in kept.items():
        pad = range_pad(here)
        page_w, page_h = sizes[page]
        grow = page_pad(pad, record.line_gaps.get(page))
        for _, x, y, w, h in merge_boxes(here, pad, plane.width, plane.height, len(here), grow=grow):
            x, y, w, h = plane.display((x, y, w, h))
            pieces.append((page, (x / page_w, y / page_h, w / page_w, h / page_h)))
    pieces.sort(key=lambda piece: (piece[0], piece[1][1], piece[1][0]))
    return () if len(pieces) > piece_limit else tuple(pieces)


# ---------------------------------------------------------------- Reverse mapping 2: rendered text


@dataclass(frozen=True)
class PageWord:
    """One word as `pdftotext -bbox` prints it: its box in points from the page's top left (left, top, right, bottom)
    and its text, entities decoded."""

    left: float
    top: float
    right: float
    bottom: float
    text: str


CJK_FIRST = "\u2e80"  # the first of the Chinese, Japanese and Korean letters and signs


def printed_words(report: str) -> tuple[PageWord, ...]:
    """The words of `pdftotext -bbox`'s report, in its order. A TeX without the outlines of its T1 fonts makes fonts of
    bitmaps, whose PDF names a letter by its place in the font alone, and pdftotext answers that place: "first" as U+001C
    and "rst". No text on a page has such a character by right, so each is read as the letters that stand there. Words
    read from right to left are answered as they are read, and in that order (right_to_left). Letters set one under the
    other, as Japanese is, are words of one letter to pdftotext: those up to a stop are answered as one."""
    words = tuple(
        PageWord(float(m[1]), float(m[2]), float(m[3]), float(m[4]), html.unescape(m[5]).translate(_PLACED))
        for m in WORD_BOX_RE.finditer(report)
    )
    return _read_leftwards(words) if has_leftward(report) else _read_down(words)


def _read_down(words: tuple[PageWord, ...]) -> tuple[PageWord, ...]:
    """The words of a page, with the Chinese, Japanese and Korean letters that follow each other down a column put together
    up to the next sign. Letters of two rows do not reach over each other as those of a column do."""
    out: list[PageWord] = []
    before: PageWord | None = None  # the letter above, where the last of `out` goes on
    for word in words:
        single = len(word.text) == 1 and word.text >= CJK_FIRST
        if single and before is not None and abs(word.left - before.left) < 1 and before.top < word.top < before.bottom:
            above = out[-1]
            out[-1] = PageWord(above.left, above.top, above.right, word.bottom, above.text + word.text)
        else:
            out.append(word)
        before = word if single and word.text.isalnum() else None
    return tuple(out)


def _read_leftwards(words: Sequence[PageWord]) -> tuple[PageWord, ...]:
    """The words of a page that has some read from right to left, whole and in the order they are read."""
    whole = [
        PageWord(
            words[pieces[0]].left,
            min(words[at].top for at in pieces),
            max(words[at].right for at in pieces),
            max(words[at].bottom for at in pieces),
            as_read("".join(words[at].text for at in pieces)),
        )
        for pieces in pieces_joined(words)
    ]
    return tuple(whole[at] for at in in_reading_order(whole))


def shown_words(words: tuple[PageWord, ...], turned: TurnedPage | None) -> tuple[PageWord, ...]:
    """The words of the whole paper, as pdftotext places them, put on the page as displayed (turned, as rendered_turn
    answers it): moved by what is cut off, those wholly in a part cut off left out. A word the edge cuts stays whole."""
    if turned is None:
        return words
    left, top = turned.cut
    width, height = turned.shown_size
    moved = (PageWord(w.left - left, w.top - top, w.right - left, w.bottom - top, w.text) for w in words)
    return tuple(w for w in moved if w.left < width and w.right > 0 and w.top < height and w.bottom > 0)


def displayed_words(
    pdf: Path, pages: Sequence[tuple[float, float]], geometry_cache: PageGeometryCache
) -> list[tuple[PageWord, ...]]:
    """The words of every page of pdf as the page is displayed, read by one pdftotext; empty when it fails."""
    try:
        run = run_text_tool(["pdftotext", "-bbox", str(pdf), "-"], DOCUMENT_WORDS_TIMEOUT_S)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    if run.returncode != 0:
        return []
    turns = geometry_cache.read(pdf)
    return [
        shown_words(printed_words(page), rendered_turn(turns, number, size))
        for number, (page, size) in enumerate(zip(run.stdout.split("<page ")[1:], pages, strict=False), 1)
    ]


def touched_text(words: Sequence[PageWord], x0: float, y0: float, x1: float, y1: float) -> str:
    """The words of a page that the rectangle overlaps at all, one space apart in pdftotext's order (words, as
    PageWordsCache.read answers them); "" when there are none."""
    return " ".join(w.text for w in words if w.left < x1 and x0 < w.right and w.top < y1 and y0 < w.bottom)


ROW_REACH = 1.2  # how much further than the page's usual row a row above or below may be, to be the next (text_beside)


def text_beside(words: Sequence[PageWord], x0: float, y0: float, x1: float, y1: float) -> str:
    """The words of a page printed in the rows of text the rectangle touches, across the page, and in the row right
    above and below them, one space apart; "" when it touches no word.

    The next row is less than a word's height away, or as far as rows usually are over and under the rectangle
    (ROW_REACH): a manuscript set with double spacing leaves more than a word's height between the rows of one
    paragraph, and a page's header stands further off than that."""
    touched = [w for w in words if w.left < x1 and x0 < w.right and w.top < y1 and y0 < w.bottom]
    if not touched:
        return ""
    height = min(w.bottom - w.top for w in touched)
    tops = sorted(w.top for w in words if w.left < x1 and x0 < w.right)
    steps = sorted(low - high for high, low in pairwise(tops) if low - high >= height)
    usual = ROW_REACH * steps[(len(steps) - 1) // 2] - height if steps else 0.0
    reach = max(height, min(usual, 2 * height))
    top, bottom = min(w.top for w in touched) - reach, max(w.bottom for w in touched) + reach
    return " ".join(w.text for w in words if w.top < bottom and top < w.bottom)


def held_words(
    words: Sequence[PageWord], x0: float, y0: float, x1: float, y1: float, turned: TurnedPage | None = None
) -> list[PageWord]:
    """The words of a page (PageWordsCache.read) that a box holds at their middle height: those of a line it is drawn
    around, not of the next line, whose edge it cuts. On a page shown turned (turned) they, and the box, are put where
    SyncTeX has them: in a frame whose lines of text are level."""
    if turned is not None:
        x0, y0, x1, y1 = turned.source_rect(x0, y0, x1, y1)
    words = level_words(words, turned)
    return [w for w in words if w.left < x1 and x0 < w.right and y0 <= (w.top + w.bottom) / 2 <= y1]


def level_words(words: Sequence[PageWord], turned: TurnedPage | None) -> Sequence[PageWord]:
    """The words of a page as displayed, put where SyncTeX has them: the same but on a turned page."""
    if turned is None:
        return words
    return [PageWord(*turned.source_rect(w.left, w.top, w.right, w.bottom), w.text) for w in words]


def named_lines(
    pdf: Path,
    page: int,
    answers: PointAnswers,
    name: str,
    lines: Mapping[int, str],
    held: Sequence[PageWord],
    ranged: tuple[int, int] | None = None,
) -> set[int]:
    """The lines of the input file name that SyncTeX names for what a box prints, empty when it does not say what the
    box begins or ends on; answers is what it answered at each of the box's points (by_synctex), lines the file's lines
    by number, held the words the box holds (held_words), and ranged the range the points give, whose pictures are read
    (first and last line; None for all of lines).

    A point tells when it is level with a held word and between the outermost of those at that height: SyncTeX names
    white space for the text or the display on one side of it, not for what the box is around. SyncTeX is asked at the
    middle of the box's highest and lowest word as well, where no point level with them told, so a short line at the
    edge of the box tells too. The points of a wide box are far apart and miss a narrow table beside another, so it is
    asked at the middle of the first and the last word from the left as well, where no point as far out told. So it is
    at the first word of the highest row and the last of the lowest, where the text the box holds begins and ends: a
    paragraph of the box may print one word there, between its points. A line that sets nothing (sets_nothing) tells
    nothing at these words: SyncTeX names the side of a display by its \\begin line or the blank line below it too.

    A picture may print no word. SyncTeX names a line that draws it (drawing_lines) for the white space around it as
    well, beside a display next to it and in the gap between the two. So a point named so tells only where the box goes
    on into the picture: at two heights or more above the words it holds, or below them (_pictures). Words of digits
    alone do not count here, as the numbers on the axes of a plot are the picture's.

    One kind of white space reaches between words. SyncTeX names the page's blank places by the line TeX had read when
    it put the page out, wherever that line prints: a \\clearpage, or an equation that no longer fitted and is on the
    next page. The page's corner is such a place, so SyncTeX is asked for its line, and that line tells nothing. Some
    words are named by it too, in LuaTeX and in a display broken over two pages, and when the highest or the lowest word
    is one, the box may be on anything. So is the page's number, which says nothing of what the box is around: a word of
    digits alone is at no edge of the box while the box holds another."""
    if not held:
        return set()
    blank = synctex_edit(pdf, page, 0.0, 0.0)
    hits = {at: hit for at, hit in answers.items() if hit is not None and hit != blank}
    told = {at: hit for at, hit in hits.items() if _in_print(*at, held)}
    edges = _edge_words(held)
    highest, lowest = _highest_and_lowest(edges)
    for word in (highest, lowest):
        if not any(word.top <= y <= word.bottom for _, y in told):
            at, hit = _at_middle(pdf, page, word)
            if hit is None or hit == blank:
                return set()
            told[at] = hit
    first, last = min(edges, key=lambda w: w.left), max(edges, key=lambda w: w.right)
    missed = [first] if all(x > first.right for x, _ in told) else []
    missed += [last] if all(x < last.left for x, _ in told) else []
    ends = min(_level(edges, highest), key=lambda w: w.left), max(_level(edges, lowest), key=lambda w: w.right)
    missed += [w for w in ends if not any(w.left <= x <= w.right and w.top <= y <= w.bottom for x, y in told)]
    for at, hit in each(lambda word: _at_middle(pdf, page, word), list(dict.fromkeys(missed))):
        if hit is not None and hit != blank and not sets_nothing(lines.get(hit[1], "")):
            told[at] = hit
    near = lines if ranged is None else {n: lines[n] for n in range(ranged[0], ranged[1] + 1) if n in lines}
    into = _pictures([(y, line) for (_, y), (file, line) in hits.items() if file == name], drawing_lines(near), edges)
    return {line for file, line in told.values() if file == name} | into


def lines_apart(
    pdf: Path,
    page: int,
    answers: PointAnswers,
    name: str,
    ranged: tuple[int, int],
    held: Callable[[], Sequence[PageWord]],
) -> list[int]:
    """The lines of the input file name, in order, that a box's points name in its print far from ranged, the first and
    last line of its range: farther than LINE_GAP, the other column of the page or a float's text. A point in white
    space tells nothing, and neither does the line of the page's blank places (named_lines). held reads the words the box
    holds; it is asked, and SyncTeX for the blank places, only when a point is so far off."""
    first, last = ranged[0] - LINE_GAP, ranged[1] + LINE_GAP
    far = {at: hit for at, hit in answers.items() if hit and hit[0] == name and not first <= hit[1] <= last}
    if not far:
        return []
    words = held()
    told = {hit for at, hit in far.items() if _in_print(*at, words)}
    return sorted(line for _, line in told - {synctex_edit(pdf, page, 0.0, 0.0)}) if told else []


def _edge_words(held: Sequence[PageWord]) -> Sequence[PageWord]:
    """The words of a box (held) that may stand at its edges: those of digits alone, a page's number, only when it holds
    no other."""
    return [w for w in held if not w.text.isdigit()] or held


def _highest_and_lowest(words: Sequence[PageWord]) -> tuple[PageWord, PageWord]:
    """The word that reaches highest on the page and the one that reaches lowest, of one or more."""
    return min(words, key=lambda w: w.top), max(words, key=lambda w: w.bottom)


def _level(words: Sequence[PageWord], beside: PageWord) -> list[PageWord]:
    """The words printed in the row of beside, one of them: those whose middle is level with it."""
    return [w for w in words if beside.top <= (w.top + w.bottom) / 2 <= beside.bottom]


def _pictures(hits: Collection[tuple[float, int]], pictures: Collection[int], words: Sequence[PageWord]) -> set[int]:
    """The lines of the pictures a box goes on into from its words: of hits, the height of a point and the line named
    for it, those of pictures at two heights or more above the words, or below them."""
    top, bottom = min(w.top for w in words), max(w.bottom for w in words)
    drawn = [(y, line) for y, line in hits if line in pictures]
    sides = [(y, line) for y, line in drawn if y < top], [(y, line) for y, line in drawn if y > bottom]
    return {line for side in sides if len({y for y, _ in side}) > 1 for _, line in side}


def _at_middle(pdf: Path, page: int, word: PageWord) -> tuple[tuple[float, float], tuple[str, int] | None]:
    """The middle of a word of a page, and what SyncTeX answers there."""
    x, y = (word.left + word.right) / 2, (word.top + word.bottom) / 2
    return (x, y), synctex_edit(pdf, page, x, y)


def _in_print(x: float, y: float, words: Sequence[PageWord]) -> bool:
    """Whether a point is level with one of the words and between the outermost of those level with it."""
    level = [w for w in words if w.top <= y <= w.bottom]
    return bool(level) and min(w.left for w in level) <= x <= max(w.right for w in level)


@dataclass
class PageWordsCache:
    """The words of one run's last 16 pages read, each page of each PDF version (file_version) its own entry, as they stand
    on the whole paper. A point of
    GET /api/pair-place is traced at up to nine probe points of one page, and each probe that prints nothing reads the
    page's words: without the cache, nine starts of pdftotext on the whole page (#612)."""

    _entries: dict[tuple[FileVersion, int], tuple[PageWord, ...]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self, pdf: Path, page: int, turned: TurnedPage | None) -> tuple[PageWord, ...]:
        """The words of page as it is displayed (shown_words; turned as rendered_turn answers it, so None only for a page
        that is neither turned nor cropped), in pdftotext's order. pdftotext measures the whole paper:
        its -cropbox is missing before Poppler 21.03, and cuts a word at the edge of the crop."""
        return shown_words(self._on_paper(pdf, page), turned)

    def _on_paper(self, pdf: Path, page: int) -> tuple[PageWord, ...]:
        """page's words on the whole paper: kept ones, else read with `pdftotext -bbox` (15 s). A read that times
        out, finds no pdftotext or exits with a failure answers what it printed (no words when it printed nothing)
        and is not kept, nor is one whose PDF was replaced while it ran or cannot be stat'ed. The tool runs outside the
        lock, so another page is not kept waiting; two threads reading one page at once both run it."""
        key = file_version(pdf)
        if key is not None:
            with self._lock:
                kept = self._entries.get((key, page))
            if kept is not None:
                return kept
        try:
            run = run_text_tool(
                ["pdftotext", "-bbox", "-f", str(page), "-l", str(page), str(pdf), "-"],
                15,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return ()
        words = printed_words(run.stdout)
        if key is not None and run.returncode == 0 and file_version(pdf) == key:
            with self._lock:
                self._entries[key, page] = words
                if len(self._entries) > 16:
                    del self._entries[next(iter(self._entries))]
        return words


# The end of a line that holds one Chinese, Japanese or Korean letter, before another such line: text set down a column.
_SET_DOWN = re.compile(r"(?m)(?<=^[\u2e80-\uffff])\n+(?=[\u2e80-\uffff]$)")


def region_text(
    pdf: Path,
    page: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    words: PageWordsCache,
    turned: TurnedPage | None = None,
) -> str:
    """The characters printed inside the selection rectangle, "" when pdftotext is missing or times out (15 s).

    The rectangle is on the page as displayed. pdftotext measures its crop on the whole paper, so on a page with a
    smaller CropBox the crop is moved by what is cut off (turned, as rendered_turn answers it).

    pdftotext's crop takes a word only when the word's lower part lies inside the rectangle, so a drag along a line of
    text, a few points high, or one over the top of a line, gets nothing: 8 pt over the top of a 9.3 pt word gave "". Such
    a drag touches the words all the same, so it reads the words it touches (touched_text), from the page's words as
    words keeps them. A rectangle with no width and no height - a point, as GET /api/pair-place asks - is not cropped:
    the crop of its one-point square gives a letter at most, the one whose foot is in it, and the point reads the word
    it lies in (#612).

    Where text is read from right to left the crop leaves out the space beside a Latin word and puts a full stop on the
    other side of it, so the words the rectangle holds are answered as they are read (printed_words). Text set down a
    column comes with each letter on a line of its own and is put together."""
    if x1 > x0 or y1 > y0:
        left, top = (0, 0) if turned is None else turned.cut
        cropped = cropped_text(pdf, page, x0 + left, y0 + top, x1 + left, y1 + top).strip()
        if has_leftward(cropped):
            held = held_words(words.read(pdf, page, turned), x0, y0, x1, y1, turned)
            return " ".join(word.text for word in held) or plain(cropped)
        if cropped:
            return _SET_DOWN.sub("", cropped.translate(_PLACED))
    return touched_text(words.read(pdf, page, turned), x0, y0, x1, y1)


def cropped_text(pdf: Path, page: int, x0: float, y0: float, x1: float, y1: float) -> str:
    """pdftotext's text of the rectangle (1px = 1pt since -r 72); "" when pdftotext is missing or times out (15 s)."""
    try:
        return run_text_tool(
            [
                "pdftotext",
                "-f",
                str(page),
                "-l",
                str(page),
                "-r",
                "72",
                "-x",
                str(int(x0)),
                "-y",
                str(int(y0)),
                "-W",
                str(max(1, int(x1 - x0))),
                "-H",
                str(max(1, int(y1 - y0))),
                str(pdf),
                "-",
            ],
            15,
        ).stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return ""


def file_key(path: ManuscriptFile) -> tuple[str, int, int]:
    """Identify a checked source version without following replacement symlinks; zeros on refusal."""
    metadata = path.metadata()
    return (str(path), metadata.st_mtime_ns, metadata.st_size) if metadata is not None else (str(path), 0, 0)


@dataclass(frozen=True)
class _FileWords:
    """What weighing a drag reads of one file version (TokenCache): on how many eligible lines (text_candidate_lines)
    each word token is (df); for each Latin word in lower case, on how many lines it is in any case and the spellings
    the file writes it in (folded); the whole text, comments included (whole); and the line count past which a word
    names no place (limit, 5% of the eligible lines and at least 1)."""

    df: dict[str, int]
    folded: dict[str, tuple[int, tuple[str, ...]]]
    whole: str
    limit: int


def _tokens(text: str) -> list[str]:
    """The word tokens (TOKEN_RE) of text in order, repeats included."""
    return [m.group() for m in TOKEN_RE.finditer(text)]


def _file_words(lines: Sequence[str]) -> _FileWords:
    """Count lines' word tokens for _FileWords, reading each eligible line once."""
    df: dict[str, int] = {}
    folded_lines: dict[str, int] = {}
    spellings: dict[str, set[str]] = {}
    eligible_count = 0
    for _, ln, _ in text_candidate_lines(lines):
        eligible_count += 1
        tokens = set(_tokens(ln))
        for t in tokens:
            df[t] = df.get(t, 0) + 1
            if t.isascii() and t.isalpha():
                spellings.setdefault(t.lower(), set()).add(t)
        for word in {t.lower() for t in tokens if t.isascii() and t.isalpha()}:
            folded_lines[word] = folded_lines.get(word, 0) + 1
    folded = {word: (folded_lines[word], tuple(sorted(written))) for word, written in spellings.items()}
    return _FileWords(df, folded, "\n".join(lines), max(1, eligible_count // 20))


def _spellings(text: str, words: _FileWords) -> dict[str, str]:
    """Each word token of text printed wholly in capitals (CAPITALS_RE) that the file nowhere writes so, comments
    included, mapped to the one spelling the file writes it in - for those it writes in any case on no more lines than
    a word may be on and still name a place (words.limit). A word on more lines stays as printed, a word the file lacks:
    dropped as common, it would leave the drag with nothing to weigh, and SyncTeX's line on a short file with no
    measure where the word as printed gives it a 0% match and its warning.

    So does a word the file writes in two spellings (Introduction, introduction): either may be what was printed.
    Weighed as both, a line holding both outscores the line holding the one that was; weighed as one, a sentence
    holding that one takes the pin of a heading that wrote the other (\\section{sensor array} and a sentence's Sensor
    Array) with a full score."""
    found: dict[str, str] = {}
    for t in set(_tokens(text)):
        if CAPITALS_RE.fullmatch(t) and t not in words.whole and t.lower() in words.folded:
            count, written = words.folded[t.lower()]
            if count <= words.limit and len(written) == 1:
                found[t] = written[0]
    return found


@dataclass
class TokenCache:
    """The document frequencies of one file's word tokens, kept for the last file weighed (one entry).

    The composition root makes one per process; picks from several request threads share it under its lock."""

    _entry: dict[tuple[str, int, int], _FileWords] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _words(self, lines: Sequence[str], key: tuple[str, int, int]) -> _FileWords:
        """The counts of the file identified by key (file_key()), counted from lines when the cache holds another.

        The cache key is (path, mtime_ns, size) - id(lines) gets reused once the list is garbage-collected
        and can pick up another file's frequencies."""
        with self._lock:
            entry = self._entry.get(key)
        if entry is None:
            entry = _file_words(lines)
            with self._lock:
                self._entry.clear()
                self._entry[key] = entry
        return entry

    def spellings(self, text: str, lines: Sequence[str], key: tuple[str, int, int]) -> dict[str, str]:
        """The words of the region text printed in capitals that the file (lines, identified by key) lacks as printed,
        each mapped to the one spelling the file writes it in - the words weights() weighs as that spelling. A class
        that prints an author's name or a heading in capitals prints words the manuscript writes otherwise."""
        return _spellings(text, self._words(lines, key))

    def weights(self, text: str, lines: Sequence[str], key: tuple[str, int, int]) -> TokenWeights:
        """Weights the region text's word tokens by rarity in lines (the file identified by key, file_key()).

        Without weighting, common words like "target"/"data"/"training" dominate the score, so a selection that
        actually picked the Nomenclature can come out scoring high overlap with a body paragraph too (observed).
        A token on just one line stays eligible even in a short file. A word on multiple lines is dropped if it
        occurs on more than 5% of eligible lines. A number the file does not hold is dropped too: a \\ref printed it, no line can contain it, and weighed as
        the rarest of all "5.5" took a right place to 34%. Those it holds weigh together no more than the lightest word beside
        them: they can tell two rows with the same label apart, but a printed "3.2" matching an unrelated 3.2 outweighed every
        word and took a drag whose line held all of its words to another paragraph. A word the file lacks stays, because it says
        something: the drag may be on another file, which is what the score is there to catch.

        A word printed in capitals that the file lacks as printed but writes in one other case (spellings()) is
        weighed as the file writes it, by the lines holding it in any case. acmart prints \\author{Amber Vole} as AMBER
        VOLE, which matched no line and left the author's pin on \\maketitle at 0%. A word the file writes in capitals
        somewhere is that word (an acronym), one printed in mixed case is matched as printed, and one too common in any
        case to name a place or written in two spellings stays as printed (_spellings)."""
        words = self._words(lines, key)
        refolded = _spellings(text, words)
        # Each word with its line count: a word printed as the file writes it is itself; a refolded one its spelling.
        kept: dict[str, int] = {t: words.df.get(t, 0) for t in _tokens(text) if len(t) >= 2 and t not in refolded}
        for word, spelling in refolded.items():
            kept.setdefault(spelling, words.folded[word.lower()][0])
        # a word scattered across the whole manuscript names no place
        kept = {t: freq for t, freq in kept.items() if freq <= words.limit}
        kept = {t: freq for t, freq in kept.items() if freq or not NUMBER_RE.fullmatch(t) or t in words.whole}
        numbers = sum(1 for t in kept if NUMBER_RE.fullmatch(t))
        lightest = min((1.0 / (1.0 + freq) for t, freq in kept.items() if not NUMBER_RE.fullmatch(t)), default=numbers)
        share = lightest / max(1, numbers)
        return [
            (t, min(1.0 / (1.0 + freq), share) if NUMBER_RE.fullmatch(t) else 1.0 / (1.0 + freq))
            for t, freq in kept.items()
        ]
