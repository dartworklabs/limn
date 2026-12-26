"""The boxes a range of source lines takes on the pages of the PDF, padded and merged into the mark of a pin."""

from collections.abc import Callable, Mapping, Sequence
from typing import TypeAlias, TypedDict

from limn.pins.location.pick_values import MarkPiece
from limn.pins.location.synctex_lines import paired_lines
from limn.pins.location.tex_lines import BARE_RE, ITEM_RE, printable, strip_options

# One box on the PDF: (page, x, y, w, h) in PDF points from the page's top left, as SyncTeX's forward search gives it.
Box: TypeAlias = tuple[int, float, float, float, float]
# Reads one range of a file as it is today back into the lines a build read: (lo, hi) -> that build's line range, or
# None when the range no longer stands there whole (built_range). A caller bound to one file holds one of these
# (built_ranges), because it is what a mark's answer is a function of and so what a listing keys that answer by
# (limn.builds.mark_store.RangeBoxCache).
BuiltRange: TypeAlias = Callable[[int, int], tuple[int, int] | None]
# The most boxes a pin's mark is drawn with. A range that merges into more pieces than this is scattered over the
# document (a float's lines and its text far apart); one mark of many bits says less than none.
BOX_LIMIT = 8
# The most pieces the mark of a range that is one whole environment (a float) may have. Measured over 12 floats of a
# real manuscript with the range's own \\begin and \\end lines not asked (source.environment_delimiters), every float
# needs exactly one piece; two still admits a float split across a page break (structurally possible, not observed)
# and refuses scatter. The wider BOX_LIMIT never fired there: the two worst floats came within one piece of it while
# still answering a mark of 6 junk pieces and 1 real one, so 8 did not protect against the defect the rule removes.
ENV_BOX_LIMIT = 2
# The most lines of a range the forward pass asks SyncTeX about; a longer range gets no mark. The cost is one process
# per line and grows with the document: measured on a 35-page document, one call is 13 ms, a 5-line paragraph 64 ms and
# 40 lines 513 ms. A pick sits on the drag's critical path, so a 100-line float environment would stall it for over a
# second, and the drawn rectangle it falls back to is the answer the pin had before marks followed the range.
FORWARD_LINES_MAX = 40
# A box at least this tall, as a share of the page height, is the page or column body, not a line of text.
# Measured: the page body box is 65% of the page height and the tallest float box is 26.3% (a 221.67 pt graphic; four
# more figures sit at 20.6-24.0%), so 0.45 lies about 19 percentage points above the tallest float and 20 below the
# body box - the room either side of it. Raising it toward the body box's share risks letting a body box in; lowering
# it toward the tallest float's drops graphics. At the old 0.25 the 26.3% graphic was dropped and its pin's mark
# covered its caption alone.
BODY_HEIGHT_SHARE = 0.45
# With a single line there is no blank between lines to measure; the padding is this share of the line's height.
_LONE_LINE_PAD_SHARE = 0.175


def line_boxes(rows: Sequence[Box], page_h: float) -> list[Box]:
    """The boxes of rows that are lines of text, without the boxes that are the page or a column body.

    SyncTeX answers a line like \\end{document} or \\begin{table} with the boxes of the page body and of each column
    body it sits in (measured on an A4 two-column 10 pt article: 467 pt wide and 548 pt tall for the page body, and
    229 pt wide and 548 pt tall for each column body, on a 595 x 842 pt page). A mark drawn from one would cover a
    column or the page. Height alone tells them from text: a body text line is 8.86 pt high, 1.05% of the page height,
    and a body box is 65%, two orders of magnitude apart, so a box at least BODY_HEIGHT_SHARE of page_h high is dropped. Width cannot
    be the test: a column body is only 38% of the page width, so a width gate lets it through. Nor is the test a
    comparison among the range's own boxes: a table's cells differ wildly in size, so such a comparison drops real
    cells or keeps the body. The trade-off: a float box taller than BODY_HEIGHT_SHARE of the page is dropped too, and a
    pin on it falls back to the dragged rectangle, which the spec allows for floats. A box as wide as the page but short
    (a rule, a full-width one-line float) is ink of the range and stays, so the page width is not asked for.

    A box of no size is dropped at the other end, because it is ink of nothing. SyncTeX answers some lines with such
    boxes - measured on a deployed manuscript, 4 of the 34 boxes of one paragraph line had a zero width or height, one
    of them 35.4 pt wide and 0 pt high in the page's top margin - and a mark drawn from one is a stray sliver. The
    topmost box of the lowest page is the mark's first piece, where the number badge, the undo chip, [View] and the
    popover sit, so a sizeless box there put the pin's badge in the margin while the block of text the pin holds
    carried none. They also joined the steps range_pad reads its leading from, pulling the mean box height below that
    leading until the padding came out zero and the real lines stopped meeting."""
    return [row for row in rows if 0 < row[4] < BODY_HEIGHT_SHARE * page_h and row[3] > 0]


# How far apart, in points, two numbers for one edge may stand: SyncTeX's forward search counts in single precision.
_SAME_EDGE = 0.02


def without_mirror(row: Box, from_right: Sequence[tuple[float, float, float]]) -> Box:
    """row, a box of SyncTeX's forward search, cut at the right edge of its line when the line is recorded there.

    from_right are the page's boxes recorded at their right edge, each as (lower edge, right edge, width)
    (PagesRecord.from_right). LuaTeX records a line of Hebrew or Arabic so, and the forward search, which takes the place
    for the left edge, answers the box from the line's first letter to as far right of the line's right edge as the line
    is wide: a mark drawn from it ran over the margin, or over the next column. A box that ends anywhere else is returned
    as it came."""
    page, x, y, w, h = row
    for low, right, wide in from_right:
        if abs(y + h - low) <= _SAME_EDGE and abs(x + w - right - wide) <= _SAME_EDGE and right - x > _SAME_EDGE:
            return page, x, y, right - x, h
    return row


def _median(values: Sequence[float]) -> float:
    """The middle of values (the mean of the two middle ones for an even count); values is not empty."""
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _overlaps_across(a: Box, b: Box) -> bool:
    """True when a and b lie on one page and their horizontal spans meet - one column, not two."""
    return a[0] == b[0] and a[1] <= b[1] + b[3] and b[1] <= a[1] + a[3]


def _gap_below(a: Box, b: Box) -> float:
    """The vertical blank between a and b: negative when they overlap."""
    return max(a[2], b[2]) - min(a[2] + a[4], b[2] + b[4])


def range_pad(rows: Sequence[Box]) -> float:
    """How far to grow a mark's boxes on every side: half the blank between the range's lines, to 2 decimals.

    A text line's box is about 8.86 pt high with about 11.96 pt between baselines in 10 pt body text, so the blank
    between two lines is about 3.10 pt. Half of it on each side makes the boxes of neighbouring lines meet exactly, so
    a range reads as one block with no stripes, and a mark never reaches into the line above or below it. The padding
    is measured from the range's own leading, never assumed, because the leading follows the font size and the line
    spacing: at line spacing 1.8 the blank is 12.66 pt and the padding 6.33 pt, in \\Large text 1.0 pt and 0.50 pt. The
    line advance is the middle of the steps down from one box to the next in the same column (so one big skip inside a
    long range does not move it); the blank is that advance less the mean box height. A step that is not downward means
    the boxes restarted at the top of a column or page, which is no leading, and is left out. With no step (a single
    line) the padding is a share of the line's height instead."""
    ordered = sorted(rows, key=lambda r: (r[0], r[2], r[1]))
    steps = [b[2] - a[2] for a, b in zip(ordered, ordered[1:], strict=False) if _overlaps_across(a, b) and b[2] > a[2]]
    if steps:
        mean_h = sum(row[4] for row in ordered) / len(ordered)
        return round(max(0.0, (_median(steps) - mean_h) / 2), 2)
    if not ordered:
        return 0.0
    return round(_median([row[4] for row in ordered]) * _LONE_LINE_PAD_SHARE, 2)


def page_pad(pad: float, line_gap: float | None) -> float:
    """How far a mark's piece grows on a page whose printed lines stand line_gap points apart (PagesRecord.line_gaps;
    None when unknown): pad, the range's own padding (range_pad), but no more than half that blank, to 2 decimals and
    never rounded up.

    The range's own boxes cannot always tell how near the next line of the page is: a single line shows no blank at all
    and takes a share of its height, and lines of uneven height show a blank between the middle ones only. In tightly set text
    the padding taken so reached into the lines above and below, and the marks of two neighbouring pins ran into each
    other. Half the blank on each side lets them meet at most."""
    return pad if line_gap is None else min(pad, int(line_gap * 50) / 100)


def _touch(a: Box, b: Box, pad: float) -> bool:
    """True when a and b are one block: the same column on one page, and the blank between them no wider than the
    one between two lines of this range - 2 * pad (the leading) plus the taller box."""
    return _overlaps_across(a, b) and _gap_below(a, b) <= 2 * pad + max(a[4], b[4])


def _union(a: Box, b: Box) -> Box:
    """The smallest box that holds both a and b (on one page)."""
    x0, y0 = min(a[1], b[1]), min(a[2], b[2])
    x1, y1 = max(a[1] + a[3], b[1] + b[3]), max(a[2] + a[4], b[2] + b[4])
    return a[0], x0, y0, x1 - x0, y1 - y0


def merge_boxes(
    rows: Sequence[Box],
    pad: float,
    page_w: float,
    page_h: float,
    limit: int,
    *,
    grow: float | None = None,
    precision: int = 2,
) -> list[Box]:
    """The mark's pieces: line boxes joined into blocks, grown by `grow` (page_pad; pad when None) and cut to the page -
    or [] over limit boxes.

    Boxes join when they lie on one page, their horizontal spans meet and the blank between them is at most the one
    between two lines of the range (2 * pad plus the taller box). The lines of a paragraph become one block, while a
    range that runs from one column into the next stays two pieces, one per column, and one that crosses a page stays
    one per page. Touching is judged between the boxes as given and joins chain, so a tall block does not widen the
    threshold for what lies below it. Padding is added after joining and clipped to 0..page_w and 0..page_h, so a
    mark at the page's edge does not leave the page. More than limit pieces is a range scattered over the document,
    and there the mark gives up: [] means "draw nothing", not "nothing found". Pieces are rounded to 2 decimals by default and
    sorted by (page, y, x): the first is the topmost piece of the lowest page, which the viewer draws the pin's number
    badge on. In a single-column layout that is the head of the range. In two columns it is not: a paragraph running
    from the foot of column 1 into the head of column 2 answers the column 2 piece first, because that piece starts
    higher on the page. Reading order would need the columns told apart, which no box here says; the order is the one
    the viewer's pieces are pinned to, so changing it moves a badge and is a change of its own."""
    # `synctex view` answers one box once for each node in it: a display's last line gives each printed line many times over.
    rows = list(dict.fromkeys(rows))
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(rows):
        for j in range(i + 1, len(rows)):
            if _touch(a, rows[j], pad):
                parent[find(j)] = find(i)
    groups: dict[int, Box] = {}
    for i, row in enumerate(rows):
        root = find(i)
        groups[root] = _union(groups[root], row) if root in groups else row
    grown = grown_boxes(list(groups.values()), pad if grow is None else grow, page_w, page_h, precision)
    return [] if len(grown) > limit else grown


def grown_boxes(blocks: Sequence[Box], margin: float, page_w: float, page_h: float, precision: int = 2) -> list[Box]:
    """blocks, each grown by margin on every side and cut to its page of page_w x page_h, rounded to precision decimals and
    sorted by (page, y, x)."""
    grown: list[Box] = []
    for page, x, y, w, h in blocks:
        x0, y0 = max(0.0, x - margin), max(0.0, y - margin)
        x1, y1 = min(page_w, x + w + margin), min(page_h, y + h + margin)
        grown.append(
            (page, round(x0, precision), round(y0, precision), round(x1 - x0, precision), round(y1 - y0, precision))
        )
    return sorted(grown, key=lambda b: (b[0], b[2], b[1]))


def line_map_mark(pieces: Sequence[MarkPiece]) -> tuple[MarkPiece, ...]:
    """Apply the same block and scatter rules to the normalized fragments of a line map. Bound the pairwise join."""
    if len(pieces) > 256:
        return ()
    rows = [(page, *frac) for page, frac in pieces]
    blocks = merge_boxes(rows, 0, 1, 1, BOX_LIMIT, precision=8)
    return tuple((page, (x, y, w, h)) for page, x, y, w, h in blocks)


def text_above_item(lines: Sequence[str], first: int) -> int | None:
    """When line `first` (1-based) of lines starts a list item (ITEM_RE): the nearest line above it that may print a
    word, the text whose boxes the item's mark leaves out (without_text_above). None when `first` starts no item or
    no line above it may print one.

    LuaTeX's SyncTeX tags the last printed lines of a paragraph or an item with the line that ends them, and an \\item
    line ends the one before it, so `synctex view` answers the \\item line with those lines as well as its own.
    Measured: a build of a manuscript class answered a list's first item with the two printed lines of the paragraph
    above the list and its second item with the first item's line, and a plain article answers each later item with
    the last printed line of the item before it. A line may print a word when something is left of it without its
    comment, options, environment names and command names (printable, strip_options, BARE_RE), so a blank or comment
    line, the list's own \\begin with its options and the \\end of a list nested in the item before are passed over."""
    if ITEM_RE.match(lines[first - 1]) is None:
        return None
    return next(
        (k for k in range(first - 1, 0, -1) if BARE_RE.fullmatch(printable(strip_options(lines[k - 1]))) is None),
        None,
    )


def without_text_above(first: Sequence[Box], above: Sequence[Box], rest: Sequence[Box]) -> list[Box]:
    """first - what the \\item line that starts a range answers - without the boxes that the text above the item
    (text_above_item) answers as well; first as it came when that would not leave the range's own. rest is what the
    range's later lines answer, all of it the range's own. first and rest hold only boxes a mark draws (the caller
    drops the rest first): a box drawn nowhere, such as one of no height in the page's top margin, is no evidence of
    where the range prints, and as the range's earliest box it would keep the text above in the mark.

    An item starts a printed line of its own below the text above it, so none of that text's boxes is the item's. The
    shared boxes go only when every one of them prints before every box that is the range's own - the rest of first,
    and rest - on an earlier page or higher on the same page, and there is such a box. That guards the item's own
    lines against a line read as the text above that answers them too (a list's \\begin line answers its first item's
    lines under enumitem's topsep=0pt, measured, and a line of list settings written beside it may as well): a shared
    box a later line answers too is one of the range's own, and none prints before itself. It keeps first as it came
    where the text above prints lower than the item, in the column before it. rest also tells a bare \\item line,
    which answers only the item above it, from the item whose words stand on the line below it."""
    theirs = set(above)
    shared = [row for row in first if row in theirs]
    own = [row for row in first if row not in theirs] + list(rest)
    if not shared or not own or max((r[0], r[2]) for r in shared) >= min((r[0], r[2]) for r in own):
        return list(first)
    return [row for row in first if row not in theirs]


class PieceWire(TypedDict):
    """One piece of a mark as an answer carries it: the page (1-based) and the box as [x, y, w, h], fractions of it."""

    page: int
    frac: list[float]


def mark_wire(pieces: Sequence[MarkPiece]) -> list[PieceWire]:
    """A mark on the wire: [{"page": <1-based>, "frac": [x, y, w, h]}, ...] in the order the pieces came.

    Every answer that carries a mark sends this one shape - a pick's default rung (limn.pins.location.http) and each
    rung of a snippet (limn.pins.location.range) - so the two agree by construction and the viewer has one shape to
    read. An empty mark is not shaped at all: the callers leave the key out, because an absent key says "no mark for
    this range" where [] would say "a mark of no pieces"."""
    return [{"page": page, "frac": [x, y, w, h]} for page, (x, y, w, h) in pieces]


def built_range(built: Sequence[str], now: Sequence[str], lo: int, hi: int) -> tuple[int, int] | None:
    """The lines of built - a file as a build read it - that hold today's lines lo..hi (1-based, inclusive) of now, or
    None when they are not there whole.

    This is carry_range turned around: SyncTeX numbers the lines of the file the build read, so a range chosen in
    today's file must be read back into that file before its boxes are asked for. "Whole" is carry_range's
    (Carried.whole): every line of lo..hi pairs with a line of built and the paired lines stand next to one another.
    A range that is only partly there - a line edited or added inside it - would get a box for some of its text and
    pass it off as the range's, so it gets none. The same rule on both paths, a fresh pick and a stored pin's listing,
    is what makes them draw the same box instead of flickering between two. A range of blank lines alone is no text
    either, as in carry_range. lo and hi are cut to 1..len(now) first.

    A caller with several ranges of one file takes built_ranges, which reads the line diff of the two lists once."""
    return _in_built(_built_at(built, now), now, lo, hi)


def built_ranges(built: Sequence[str], now: Sequence[str]) -> BuiltRange:
    """built_range for every range of one file, with the line diff of built and now read once.

    A pin listing asks for one range per pin of the file, and the diff does not depend on the range: read per range it
    walks the whole file once per pin, and the listing of a manuscript with dozens of pins pays that for every one of
    them. Range for range the answer is built_range's."""
    at = _built_at(built, now)
    return lambda lo, hi: _in_built(at, now, lo, hi)


def _built_at(built: Sequence[str], now: Sequence[str]) -> Mapping[int, int]:
    """For each line of now (0-based) that the line diff pairs with a line of built, that line's 0-based index in
    built - paired_lines read the other way round."""
    return {j: i for i, j in enumerate(paired_lines(built, now)) if j is not None}


def _in_built(at: Mapping[int, int], now: Sequence[str], lo: int, hi: int) -> tuple[int, int] | None:
    """built_range from the pairing it has already read (_built_at)."""
    lo, hi = max(1, lo), min(hi, len(now))
    if lo > hi:
        return None
    places = [at.get(j) for j in range(lo - 1, hi)]
    if None in places:
        return None
    found = [i for i in places if i is not None]
    if found[-1] - found[0] != hi - lo or not any(now[j].strip() for j in range(lo - 1, hi)):
        return None
    return found[0] + 1, found[-1] + 1
